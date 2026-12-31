"""The web API, over real HTTP."""

import pytest
import requests

from tests.conftest import picture


def tok(srv):
    return srv.ctx.settings.get("capture_token")


def test_status_shape(app_server):
    j = requests.get(app_server.url + "/api/status").json()
    assert set(j) >= {"version", "counts", "jobs", "pc", "paused", "states"}
    r = requests.get(app_server.url + "/api/health")
    assert r.json()["ok"] and r.headers["cache-control"] == "no-store"
    assert requests.get(app_server.url + "/").status_code == 404, "no page of its own"


# -- token routes for the extension / phone
def test_ext_routes_need_token(app_server):
    for path, method in (("/api/ext/ping", "get"), ("/api/ext/albums", "get"), ("/api/ext/capture", "post")):
        r = getattr(requests, method)(app_server.url + path)
        assert r.status_code == 401
        r = getattr(requests, method)(app_server.url + path, headers={"X-Harrbor-Token": "fs_wrong"})
        assert r.status_code == 401


def test_ext_ping_and_albums(app_server):
    h = {"X-Harrbor-Token": tok(app_server)}
    assert requests.get(app_server.url + "/api/ext/ping", headers=h).json()["app"] == "Harrbor Photos"
    names = [a["name"] for a in requests.get(app_server.url + "/api/ext/albums", headers=h).json()["albums"]]
    assert names == ["Artwork", "Wallpapers"]


def test_capture_file_creates_job_with_album(app_server, tmp_path):
    p = picture(tmp_path / "Pic.png", 200, 100)
    with open(p, "rb") as f:
        r = requests.post(app_server.url + "/api/ext/capture", headers={"X-Harrbor-Token": tok(app_server)},
                          data={"mode": "upscale", "album": "alb-1"}, files={"file": ("Pic.png", f, "image/png")})
    assert r.status_code == 201, r.text
    job = app_server.ctx.jobs.get(r.json()["job"])
    assert job["mode"] == "upscale" and job["album_id"] == "alb-1" and job["album_name"] == "Artwork"
    assert job["filename"] == "Pic.png"


def test_capture_link(app_server):
    r = requests.post(app_server.url + "/api/ext/capture", headers={"X-Harrbor-Token": tok(app_server)},
                      json={"mode": "send", "url": "https://pbs.twimg.com/media/X.jpg", "page": "https://x.com/a/status/1"})
    assert r.status_code == 201
    job = app_server.ctx.jobs.get(r.json()["job"])
    assert job["source_url"].startswith("https://pbs.twimg.com") and job["album_id"] is None


def test_capture_token_in_query_works(app_server):
    r = requests.post(app_server.url + "/api/ext/capture?token=" + tok(app_server), json={"mode": "send", "url": "https://a.b/c.png"})
    assert r.status_code == 201


def test_capture_validation(app_server):
    h = {"X-Harrbor-Token": tok(app_server)}
    bad = [{"mode": "delete", "url": "https://a/b.png"}, {"mode": "save"}, {"mode": "send", "url": "ftp://a/b"},
           {"mode": "send", "url": "https://a/b.png", "album": "no-such-album"}]
    for b in bad:
        assert requests.post(app_server.url + "/api/ext/capture", headers=h, json=b).status_code in (400, 404), b
    assert app_server.ctx.jobs.list() == []


# -- page routes
def test_settings_without_the_token(app_server):
    j = requests.get(app_server.url + "/api/settings").json()
    assert tok(app_server) not in str(j) and requests.get(app_server.url + "/api/settings/token").json() == {"token": tok(app_server)}
    assert j["models"][0] == "Wonder 4" and j["factors"] == [2, 4, 6] and j["output_formats"] == ["webp", "match"]
    r = requests.put(app_server.url + "/api/settings", json={"webp_quality": 5})
    assert r.status_code == 400 and "WebP quality" in r.json()["error"]
    r = requests.put(app_server.url + "/api/settings", json={"webp_quality": 85})
    assert r.status_code == 200
    assert app_server.ctx.settings.get("webp_quality") == 85


def test_upload_from_page(app_server, tmp_path):
    p = picture(tmp_path / "Drop.jpg", 200, 100)
    with open(p, "rb") as f:
        r = requests.post(app_server.url + "/api/upload", data={"mode": "send", "album": ""},
                          files={"file": ("Drop.jpg", f, "image/jpeg")})
    assert r.status_code == 201 and app_server.ctx.jobs.get(r.json()["job"])["filename"] == "Drop.jpg"


def test_job_detail_retry_delete(app_server):
    jobs = app_server.ctx.jobs
    a = jobs.add(mode="send", source_url="https://a/b.png")
    d = requests.get(app_server.url + "/api/jobs/%d" % a).json()
    assert d["id"] == a and d["events"][0]["text"].startswith("Added")
    assert requests.post(app_server.url + "/api/jobs/%d/retry" % a).status_code == 400     # not failed
    jobs.update(a, state="failed", error="x")
    r = requests.post(app_server.url + "/api/jobs/%d/retry" % a)
    assert r.json()["state"] == "queued" and jobs.get(a)["state"] == "queued"
    jobs.update(a, state="upscaling")                  # Harrbor on the PC cancels it in Gigapixel
    assert requests.delete(app_server.url + "/api/jobs/%d" % a).status_code == 200 and jobs.get(a) is None
    assert requests.get(app_server.url + "/api/jobs/999").status_code == 404


def test_what_the_phone_does_without_asking(app_server):
    ask = lambda: requests.get(app_server.url + "/api/choices").json()["direct"]
    put = lambda **s: requests.put(app_server.url + "/api/settings", json=s)
    assert ask() == {"choice": "save", "album": "last"}
    put(share_mode="upscale_reduce", share_album="alb-2")
    assert ask() == {"choice": "upscale_reduce", "album": "alb-2"}
    assert put(share_mode="nonsense").status_code == 400
    put(share_ask=True)
    assert ask() is None


def test_a_picture_gets_a_second_chance_in_gigapixel_then_fails(app_server):
    ctx, url = app_server.ctx, app_server.url
    a = ctx.jobs.add(mode="upscale", filename="a.png", state="waiting", width=100, height=50, fmt="png", factor=6)
    for state in ("waiting", "failed"):
        ctx.jobs.update(a, next_try=0)
        assert requests.post(url + "/api/pc/next").json()["job"]["id"] == a
        requests.post(url + "/api/pc/jobs/%d" % a, json={"failed": "It never came back."})
        assert ctx.jobs.get(a)["state"] == state
    st = requests.get(url + "/api/status?view=failed").json()
    assert [j["id"] for j in st["jobs"]] == [a] and (st["page"], st["pages"]) == (1, 1) and st["remind_hours"] == 3
    assert requests.get(url + "/api/status?view=todo&page=9").json()["jobs"] == []


def test_the_extension_from_before_still_gets_in(app_server):
    assert requests.get(app_server.url + "/api/ext/ping", headers={"X-Foto-Scale-Token": tok(app_server)}).status_code == 200


def test_orders_from_photos(app_server):
    url, one = app_server.url, {"id": "p1", "name": "a.png"}
    app_server.ctx.settings.update({"paused": True})
    r = requests.post(url + "/api/orders", json={"pictures": [one, {"id": "p2", "name": "b.png"}], "mode": "upscale", "drop_original": True,
                                                 "album": {"id": "alb-1", "name": "Artwork"}})
    assert (r.status_code, r.json()) == (201, {"taken": 2})
    j = app_server.ctx.jobs.work_on("p1")
    assert (j["filename"], j["album_name"], j["drop_original"], j["in_library"]) == ("a.png", "Artwork", 1, 1)
    assert requests.post(url + "/api/orders", json={"pictures": [one], "mode": "reduce"}).json() == {"taken": 0}
    for bad in ({"pictures": [one], "mode": "save"}, {"pictures": [one], "mode": "x"}, {"pictures": [], "mode": "upscale"}):
        assert requests.post(url + "/api/orders", json=bad).status_code == 400
    state = lambda p: requests.get(url + "/api/pictures/" + p).json()["state"]
    assert (state("p1"), state("other")) == ("waiting", "")
    app_server.ctx.jobs.update(j["id"], state="finished", final_asset="f1")
    assert (state("p1"), state("f1")) == ("finished", "finished")
