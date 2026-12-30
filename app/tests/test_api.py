"""The web API, over real HTTP."""

import pytest
import requests

from tests.conftest import picture


def tok(srv):
    return srv.ctx.settings.get("capture_token")


def test_health_and_page(app_server):
    r = requests.get(app_server.url + "/api/health")
    assert r.json()["ok"] and r.headers["cache-control"] == "no-store"
    page = requests.get(app_server.url + "/")
    assert page.status_code == 200 and "Foto Scale" in page.text and "/static/app.js" in page.text
    for f in ("app.js", "app.css", "icon.svg"):
        assert requests.get(app_server.url + "/static/" + f).status_code == 200


def test_status_shape(app_server):
    j = requests.get(app_server.url + "/api/status").json()
    assert set(j) >= {"version", "counts", "jobs", "pc", "paused", "immich_ready", "states"}
    assert j["immich_ready"] is True


# -- token routes for the extension / phone
def test_ext_routes_need_token(app_server):
    for path, method in (("/api/ext/ping", "get"), ("/api/ext/albums", "get"), ("/api/ext/capture", "post")):
        r = getattr(requests, method)(app_server.url + path)
        assert r.status_code == 401
        r = getattr(requests, method)(app_server.url + path, headers={"X-Foto-Scale-Token": "fs_wrong"})
        assert r.status_code == 401


def test_ext_ping_and_albums(app_server):
    h = {"X-Foto-Scale-Token": tok(app_server)}
    assert requests.get(app_server.url + "/api/ext/ping", headers=h).json()["app"] == "Foto Scale"
    names = [a["name"] for a in requests.get(app_server.url + "/api/ext/albums", headers=h).json()["albums"]]
    assert names == ["Artwork", "Wallpapers"]


def test_capture_file_creates_job_with_album(app_server, tmp_path):
    p = picture(tmp_path / "Pic.png", 200, 100)
    with open(p, "rb") as f:
        r = requests.post(app_server.url + "/api/ext/capture", headers={"X-Foto-Scale-Token": tok(app_server)},
                          data={"mode": "upscale", "album": "alb-1"}, files={"file": ("Pic.png", f, "image/png")})
    assert r.status_code == 201, r.text
    job = app_server.ctx.jobs.get(r.json()["job"])
    assert job["mode"] == "upscale" and job["album_id"] == "alb-1" and job["album_name"] == "Artwork"
    assert job["filename"] == "Pic.png"


def test_capture_link(app_server):
    r = requests.post(app_server.url + "/api/ext/capture", headers={"X-Foto-Scale-Token": tok(app_server)},
                      json={"mode": "send", "url": "https://pbs.twimg.com/media/X.jpg", "page": "https://x.com/a/status/1"})
    assert r.status_code == 201
    job = app_server.ctx.jobs.get(r.json()["job"])
    assert job["source_url"].startswith("https://pbs.twimg.com") and job["album_id"] is None


def test_capture_token_in_query_works(app_server):
    r = requests.post(app_server.url + "/api/ext/capture?token=" + tok(app_server), json={"mode": "send", "url": "https://a.b/c.png"})
    assert r.status_code == 201


def test_capture_validation(app_server):
    h = {"X-Foto-Scale-Token": tok(app_server)}
    bad = [{"mode": "delete", "url": "https://a/b.png"}, {"mode": "save"}, {"mode": "send", "url": "ftp://a/b"},
           {"mode": "send", "url": "https://a/b.png", "album": "no-such-album"}]
    for b in bad:
        assert requests.post(app_server.url + "/api/ext/capture", headers=h, json=b).status_code in (400, 404), b
    assert app_server.ctx.jobs.list() == []


def test_new_token_stops_old_one(app_server):
    old = tok(app_server)
    new = requests.post(app_server.url + "/api/settings/token").json()["token"]
    assert new != old
    assert requests.get(app_server.url + "/api/ext/ping", headers={"X-Foto-Scale-Token": old}).status_code == 401
    assert requests.get(app_server.url + "/api/ext/ping", headers={"X-Foto-Scale-Token": new}).status_code == 200


# -- page routes
def test_settings_get_masks_key_and_put_validates(app_server):
    j = requests.get(app_server.url + "/api/settings").json()
    assert "test-immich-key" not in str(j) and j["settings"]["immich_key"].startswith("•")
    assert j["models"][0] == "Wonder 4" and j["factors"] == [2, 4, 6] and j["output_formats"] == ["webp", "match"]
    r = requests.put(app_server.url + "/api/settings", json={"webp_quality": 5})
    assert r.status_code == 400 and "WebP quality" in r.json()["error"]
    r = requests.put(app_server.url + "/api/settings", json={"webp_quality": 85, "immich_key": j["settings"]["immich_key"]})
    assert r.status_code == 200 and app_server.ctx.settings.get("immich_key") == "test-immich-key"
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


def test_immich_test_route(app_server, immich):
    assert requests.post(app_server.url + "/api/immich/test").json() == {"ok": True, "albums": 2}
    app_server.ctx.settings.update({"immich_key": "wrong"})
    r = requests.post(app_server.url + "/api/immich/test").json()
    assert r["ok"] is False and "401" in r["error"]


def test_what_the_phone_does_without_asking(app_server):
    ask = lambda: requests.get(app_server.url + "/api/choices").json()["direct"]
    put = lambda **s: requests.put(app_server.url + "/api/settings", json=s)
    assert ask() == {"choice": "save", "album": "last"}
    put(share_mode="upscale_reduce", share_album="alb-2")
    assert ask() == {"choice": "upscale_reduce", "album": "alb-2"}
    assert put(share_mode="nonsense").status_code == 400
    put(share_ask=True)
    assert ask() is None


def test_album_tags_are_made_and_removed_in_immich(app_server, immich):
    url = app_server.url + "/api/album-tags"
    immich.albums["alb-1"]["albumName"] = "Trees / Leaves"
    r = requests.post(url, json={"mode": "upscale_reduce", "album": "alb-1"}).json()["tags"]
    assert [(t["mode"], t["album"]) for t in r] == [("upscale_reduce", "Trees - Leaves")]
    assert "Foto Scale/Upscale and reduce size/Trees - Leaves" in immich.tags.values()
    # One made in Immich shows here too; "Upscale" itself is no such tag and cannot be removed here.
    app_server.ctx.pipeline.immich().tag_id("Foto Scale/Upscale/Wallpapers")
    assert len(requests.get(url).json()["tags"]) == 2
    own = next(k for k, v in immich.tags.items() if v == "Foto Scale/Upscale")
    assert requests.delete(url + "/" + own).status_code == 404 and own in immich.tags
    assert [t["mode"] for t in requests.delete(url + "/" + r[0]["id"]).json()["tags"]] == ["upscale"]
    assert requests.post(url, json={"mode": "save", "album": "alb-1"}).status_code == 400
    immich.fail_next["/api/tags"] = 500
    assert requests.get(url).status_code == 502


def test_a_removed_album_tag_stays_away_until_added_again(app_server, immich):
    url, p = app_server.url + "/api/album-tags", app_server.ctx.pipeline

    def tags():
        p.orders_at = p.albums_at = 0
        p.take_orders()
        return requests.get(url).json()["tags"]
    first = tags()
    assert [t["album"] for t in first] == ["Artwork", "Wallpapers"]
    requests.delete(url + "/" + first[0]["id"])
    assert [t["album"] for t in tags()] == ["Wallpapers"]
    requests.post(url, json={"mode": "upscale_reduce", "album": "alb-1"})
    requests.post(url, json={"mode": "upscale", "album": "alb-1"})
    immich.albums["alb-1"]["albumName"] = "Drawings"
    assert sorted((t["mode"], t["album"]) for t in tags()) == [
        ("upscale", "Drawings"), ("upscale_reduce", "Drawings"), ("upscale_reduce", "Wallpapers")]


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
