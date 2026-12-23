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
    assert set(j) >= {"version", "counts", "jobs", "topaz", "paused", "immich_ready", "states"}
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
                          data={"mode": "process", "album": "alb-1"}, files={"file": ("Pic.png", f, "image/png")})
    assert r.status_code == 201, r.text
    job = app_server.ctx.jobs.get(r.json()["job"])
    assert job["mode"] == "process" and job["album_id"] == "alb-1" and job["album_name"] == "Artwork"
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
    bad = [{"mode": "upscale", "url": "https://a/b.png"}, {"mode": "send"}, {"mode": "send", "url": "ftp://a/b"},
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
    assert "lanczos3" in j["downscalers"] and j["output_formats"] == ["webp", "match"]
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
    jobs.update(a, state="upscaling")
    assert requests.delete(app_server.url + "/api/jobs/%d" % a).status_code == 400          # in Topaz now
    jobs.update(a, state="finished")
    assert requests.delete(app_server.url + "/api/jobs/%d" % a).status_code == 200 and jobs.get(a) is None
    assert requests.get(app_server.url + "/api/jobs/999").status_code == 404


def test_immich_test_route(app_server, immich):
    assert requests.post(app_server.url + "/api/immich/test").json() == {"ok": True, "albums": 2}
    app_server.ctx.settings.update({"immich_key": "wrong"})
    r = requests.post(app_server.url + "/api/immich/test").json()
    assert r["ok"] is False and "401" in r["error"]


def test_topaz_commands(app_server):
    assert requests.post(app_server.url + "/api/topaz/signin_check").json()["ok"]
    assert "signin_check" in app_server.ctx.pipeline.commands
    assert requests.post(app_server.url + "/api/topaz/format_disk").status_code == 404


def test_vnc_page_when_not_in_container(app_server):
    r = requests.get(app_server.url + "/vnc/", allow_redirects=False)
    assert r.status_code == 404 and "your server" in r.text


def test_vnc_page_in_container(ctx, tmp_path, monkeypatch):
    from fotoscale.server import create_app
    from tests.conftest import Server
    nv = tmp_path / "novnc"
    nv.mkdir()
    (nv / "vnc.html").write_text("<html>noVNC</html>")
    monkeypatch.setenv("FOTOSCALE_NOVNC", str(nv))
    with Server(create_app(ctx)) as srv:
        r = requests.get(srv.url + "/vnc/", allow_redirects=False)
        assert r.status_code == 302 and "path=vnc/websockify" in r.headers["location"] and "autoconnect=1" in r.headers["location"]
        assert "quality=6" in r.headers["location"] and "compression=6" in r.headers["location"]   # 0.1.6: lighter stream
        assert requests.get(srv.url + r.headers["location"]).text == "<html>noVNC</html>"
        # 0.1.4: opening the view is enough to open the Topaz browser (no separate request needed)
        assert "open_signin" in ctx.pipeline.commands
        # 0.1.5: the page without its settings goes back through /vnc/ (its own Connect button used the wrong address)
        bare = requests.get(srv.url + "/vnc/vnc.html", allow_redirects=False)
        assert bare.status_code == 302 and bare.headers["location"] == "/vnc/"
        full = requests.get(srv.url + "/vnc/vnc.html?path=vnc/websockify&autoconnect=1")
        assert full.status_code == 200 and full.text == "<html>noVNC</html>"
        assert requests.get(srv.url + "/vnc/vnc.html", allow_redirects=True).url.startswith(srv.url + "/vnc/vnc.html?path=")


def test_vnc_connection_opens_the_browser(ctx, tmp_path, monkeypatch):
    """Harrbor opens the view in the same tab, which cut off the button's request: the connection itself must ask."""
    pytest.importorskip("websockets")                    # uvicorn needs it to accept the connection (CI and the app have it)
    import base64, os as _os, socket
    from urllib.parse import urlparse
    from fotoscale.server import create_app
    from tests.conftest import Server
    nv = tmp_path / "novnc"
    nv.mkdir()
    (nv / "vnc.html").write_text("<html>noVNC</html>")
    monkeypatch.setenv("FOTOSCALE_NOVNC", str(nv))
    monkeypatch.setenv("FOTOSCALE_VNC_WS", "1")          # nothing there: the view connects, then closes
    with Server(create_app(ctx)) as srv:
        u = urlparse(srv.url)
        s = socket.create_connection((u.hostname, u.port), timeout=5)
        key = base64.b64encode(_os.urandom(16)).decode()
        s.sendall(("GET /vnc/websockify HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: binary\r\n\r\n"
                   % (u.hostname, u.port, key)).encode())
        head = s.recv(4096).decode("latin-1")
        s.close()
    assert head.startswith("HTTP/1.1 101"), head
    assert "open_signin" in ctx.pipeline.commands
    import time as _t
    for _ in range(50):                                  # 0.1.6: the view going away is counted (browser may close)
        if ctx.pipeline.viewers == 0:
            break
        _t.sleep(0.1)
    assert ctx.pipeline.viewers == 0


def test_open_signin_command(app_server):
    assert requests.post(app_server.url + "/api/topaz/open_signin").json()["ok"]
    assert "open_signin" in app_server.ctx.pipeline.commands
