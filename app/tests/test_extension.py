"""The browser extension (0.2.0): its real background.js run in Node against a real Foto Scale (and a real Immich
stand-in), with Chrome's chrome.* and Firefox's browser.* APIs; its manifest for Chrome, Edge and Firefox; and the
downloads in Foto Scale > Devices. The extension in a real Chrome is in test_extension_chrome.py."""

import base64
import io
import json
import os
import shutil
import subprocess
import zipfile
from fnmatch import fnmatch

import pytest
import requests
from PIL import Image
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from tests.conftest import Server, picture

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(APP, "extension")
HARNESS = os.path.join(APP, "tests", "ext", "harness.js")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node is not installed")


@pytest.fixture
def pics(tmp_path):
    png = picture(tmp_path / "pic.png", 640, 400)
    data = open(png, "rb").read()

    async def pic(request):
        return Response(data, media_type="image/png")

    async def missing(request):
        return PlainTextResponse("gone", status_code=404)

    async def text(request):
        return PlainTextResponse("not a picture")

    app = Starlette(routes=[Route("/art/pic.png", pic), Route("/missing.png", missing), Route("/text.png", text)])
    with Server(app) as srv:
        srv.data = data
        yield srv


def run(app_server, ns="chrome", token=None, address=None, storage=None, preset=None, click=None, tab=None,
        blob=None, message=None, action=False, sender=None):
    token = app_server.ctx.settings.get("capture_token") if token is None else token
    address = app_server.url if address is None else address
    cfg = {"ns": ns, "ext": EXT}
    if storage is None and preset is None:
        storage = {"address": address, "token": token}
    if storage is not None:
        cfg["storage"] = storage
    if preset is not None:
        cfg["preset"] = preset
    for k, v in (("click", click), ("tab", tab), ("blobData", blob), ("message", message), ("sender", sender)):
        if v is not None:
            cfg[k] = v
    if action:
        cfg["action"] = True
    p = subprocess.run([NODE, HARNESS, json.dumps(cfg)], capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr[-2000:]
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert "crash" not in out, out.get("crash")
    return out


def jobs(ctx):
    return ctx.jobs.list(50)


def original(ctx, jid):
    f = os.path.join(ctx.pipeline.dir_for({"id": jid}), "original")
    return open(f, "rb").read() if os.path.exists(f) else None


def click(mode, album="", src="", page="https://example.com/post/1"):
    return {"menuItemId": "%s|%s" % (mode, album), "srcUrl": src, "pageUrl": page}


# -- the menu
@needs_node
def test_menu_with_albums_from_the_preset_download(app_server):
    out = run(app_server, preset={"address": app_server.url, "token": app_server.ctx.settings.get("capture_token")})
    assert out["storage"]["address"] == app_server.url and out["storage"]["token"] == "set"
    m = out["menus"]
    tops = [x for x in m if "parentId" not in x]
    assert [t["title"] for t in tops] == ["Download and Send to Harrbor", "Download and Process with Harrbor"]
    assert all(x["contexts"] == ["image"] for x in m)
    for mode in ("send", "process"):
        kids = [x for x in m if x.get("parentId") == mode]
        assert kids[0] == {"id": mode + "|", "parentId": mode, "title": "Library (no album)", "contexts": ["image"]}
        assert kids[1]["type"] == "separator"
        assert [k["title"] for k in kids[2:]] == ["Artwork", "Wallpapers"]
        assert [k["id"] for k in kids[2:]] == [mode + "|alb-1", mode + "|alb-2"]
    assert out["storage"]["albums"] == ["Artwork", "Wallpapers"]


@needs_node
def test_settings_saved_win_over_the_preset(app_server):
    out = run(app_server, storage={"address": app_server.url, "token": app_server.ctx.settings.get("capture_token")},
              preset={"address": "https://other.example", "token": "fs_otherotherother"})
    assert out["storage"]["address"] == app_server.url


@needs_node
def test_not_set_up_yet(app_server, pics):
    out = run(app_server, storage={}, preset={}, click=click("send", src=pics.url + "/art/pic.png"))
    assert [x["title"] for x in out["menus"] if x.get("parentId") == "send"] == ["Library (no album)"]
    assert out["notifications"][-1]["title"] == "Foto Scale: not sent"
    assert "settings" in out["notifications"][-1]["message"] and out["badges"][0] == "!"
    assert jobs(app_server.ctx) == []


# -- sending
@needs_node
def test_send_to_library_uploads_the_picture_itself(app_server, pics):
    src = pics.url + "/art/pic.png"
    out = run(app_server, click=click("send", src=src))
    assert out["last"]["how"] == "file" and out["badges"][0] == "✓"
    assert out["notifications"][-1] == {"title": "Sent to Immich", "message": "Foto Scale is putting it in your library.",
                                        "icon": "ext://icons/128.png"}
    (j,) = jobs(app_server.ctx)
    assert (j["mode"], j["album_id"], j["filename"], j["source_url"], j["page_url"]) == \
        ("send", None, "pic.png", src, "https://example.com/post/1")
    assert original(app_server.ctx, j["id"]) == pics.data
    pic_fetch = [f for f in out["fetches"] if f["url"] == src][0]
    fs_fetch = [f for f in out["fetches"] if "/api/ext/capture" in f["url"]][0]
    assert pic_fetch["credentials"] == "include" and not pic_fetch["token"]     # your sign-in on that site, no token
    assert fs_fetch["credentials"] == "omit" and fs_fetch["token"]              # the token, no cookies to Foto Scale


@needs_node
def test_process_into_an_album(app_server, pics):
    out = run(app_server, click=click("process", "alb-1", pics.url + "/art/pic.png"))
    (j,) = jobs(app_server.ctx)
    assert (j["mode"], j["album_id"], j["album_name"]) == ("process", "alb-1", "Artwork")
    assert out["notifications"][-1]["title"] == "Sent for processing"
    assert out["notifications"][-1]["message"] == "Foto Scale will upscale it and put it in album Artwork."


@needs_node
def test_x_and_pixiv_send_the_link_for_the_original(app_server):
    for src in ("https://pbs.twimg.com/media/GxAbC?format=jpg&name=small",
                "https://i.pximg.net/img-master/img/2026/06/25/18/34/18/12345_p0_master1200.jpg"):
        out = run(app_server, click=click("process", "", src))
        assert out["last"]["how"] == "link"
        assert not [f for f in out["fetches"] if "twimg" in f["url"] or "pximg" in f["url"]]   # never read in the browser
    got = sorted(j["source_url"] for j in jobs(app_server.ctx))
    assert got == sorted(["https://pbs.twimg.com/media/GxAbC?format=jpg&name=small",
                          "https://i.pximg.net/img-master/img/2026/06/25/18/34/18/12345_p0_master1200.jpg"])
    assert all(original(app_server.ctx, j["id"]) is None for j in jobs(app_server.ctx))   # Foto Scale fetches them


@needs_node
@pytest.mark.parametrize("path", ["/missing.png", "/text.png"])
def test_unreadable_picture_falls_back_to_the_link(app_server, pics, path):
    out = run(app_server, click=click("send", src=pics.url + path))
    assert out["last"]["how"] == "link"
    (j,) = jobs(app_server.ctx)
    assert j["source_url"] == pics.url + path and original(app_server.ctx, j["id"]) is None


@needs_node
def test_data_url_picture(app_server, tmp_path):
    raw = open(picture(tmp_path / "d.png", 120, 80), "rb").read()
    src = "data:image/png;base64," + base64.b64encode(raw).decode()
    out = run(app_server, click=click("send", src=src))
    (j,) = jobs(app_server.ctx)
    assert out["last"]["how"] == "file" and j["source_url"] is None and original(app_server.ctx, j["id"]) == raw


@needs_node
def test_blob_picture_is_read_inside_its_page(app_server, tmp_path):
    raw = open(picture(tmp_path / "b.png", 100, 60), "rb").read()
    out = run(app_server, click=click("send", src="blob:https://example.com/1234-abcd"), tab={"id": 42, "url": "https://example.com/"},
              blob="data:image/png;base64," + base64.b64encode(raw).decode())
    assert out["scripting"] == [{"tabId": 42, "arg": "blob:https://example.com/1234-abcd"}]
    (j,) = jobs(app_server.ctx)
    assert original(app_server.ctx, j["id"]) == raw


@needs_node
def test_blob_picture_that_cannot_be_read(app_server):
    out = run(app_server, click=click("send", src="blob:https://example.com/gone"), tab={"id": 1}, blob=None)
    assert out["notifications"][-1]["title"] == "Foto Scale: not sent"
    assert "could not be read" in out["notifications"][-1]["message"]
    assert jobs(app_server.ctx) == []


# -- when it goes wrong
@needs_node
def test_wrong_token(app_server, pics):
    out = run(app_server, token="fs_wrongwrongwrongwrong", click=click("send", src=pics.url + "/art/pic.png"))
    assert "did not accept the token" in out["notifications"][-1]["message"] and out["badges"][-1] == "!"
    assert jobs(app_server.ctx) == []


@needs_node
def test_foto_scale_not_reachable(app_server, pics):
    from tests.conftest import free_port
    dead = "http://127.0.0.1:%d" % free_port()
    out = run(app_server, address=dead, click=click("send", src=pics.url + "/art/pic.png"))
    assert out["notifications"][-1]["message"] == "Foto Scale is not reachable at %s." % dead


@needs_node
def test_menu_entries_that_send_nothing(app_server, pics):
    for mid in ("send", "process", "send-sep", "other|x"):
        out = run(app_server, click={"menuItemId": mid, "srcUrl": pics.url + "/art/pic.png", "pageUrl": ""})
        assert out["result"] is None and out["notifications"] == []
    assert jobs(app_server.ctx) == []


# -- the settings page's test, the icon, the 30-minute album refresh
@needs_node
def test_settings_page_refresh(app_server):
    out = run(app_server, message={"type": "refresh"})
    assert out["reply"] == {"ok": True, "albums": 2, "error": None}
    bad = run(app_server, token="fs_wrongwrongwrongwrong", message={"type": "refresh"})
    assert bad["reply"]["ok"] is False and "token" in bad["reply"]["error"]


@needs_node
def test_icon_opens_settings_and_albums_refresh_every_30_minutes(app_server):
    out = run(app_server, action=True)
    assert out["optionsOpened"] is True
    assert out["alarm"] == {"name": "albums", "period": 30} and out["alarmListeners"] == 1


@needs_node
def test_firefox_api_namespace(app_server, pics):
    """Firefox gives the same functions as browser.*; nothing in the extension needs chrome.*"""
    out = run(app_server, ns="browser", click=click("process", "alb-2", pics.url + "/art/pic.png"))
    (j,) = jobs(app_server.ctx)
    assert j["album_name"] == "Wallpapers" and original(app_server.ctx, j["id"]) == pics.data
    assert [t["title"] for t in out["menus"] if "parentId" not in t] == \
        ["Download and Send to Harrbor", "Download and Process with Harrbor"]


# -- the manifest: one extension for Chrome, Edge and Firefox
def manifest():
    return json.load(open(os.path.join(EXT, "manifest.json")))


def test_manifest_for_all_three_browsers():
    from fotoscale import VERSION
    m = manifest()
    assert m["manifest_version"] == 3 and m["version"] == VERSION
    assert m["background"] == {"service_worker": "background.js", "scripts": ["background.js"]}   # Chrome/Edge, Firefox
    g = m["browser_specific_settings"]["gecko"]
    assert g["id"] == "foto-scale@howlesh" and g["data_collection_permissions"] == {"required": ["none"]}
    assert set(m["permissions"]) == {"contextMenus", "storage", "notifications", "alarms", "scripting"}
    assert m["host_permissions"] == ["<all_urls>"]
    assert m["options_ui"]["page"] == "options.html"
    for size, f in m["icons"].items():
        with Image.open(os.path.join(EXT, f)) as im:
            assert im.size == (int(size), int(size)) and im.mode == "RGBA"
    assert m["content_scripts"] == [{"matches": ["<all_urls>"], "js": ["connect.js"], "run_at": "document_idle",
                                     "all_frames": True}]
    for f in ["background.js", "options.html", "options.js", "options.css", "config.json", "connect.js"]:
        assert os.path.exists(os.path.join(EXT, f)), f


def test_no_code_from_elsewhere():
    """Extension stores refuse pages that load scripts from the internet or run inline scripts."""
    html = open(os.path.join(EXT, "options.html")).read()
    assert "<script src=\"options.js\"></script>" in html and html.count("<script") == 1
    assert "http://" not in html.split("<body>")[1].split("placeholder")[0]
    for f in ("background.js", "options.js", "connect.js"):
        src = open(os.path.join(EXT, f)).read()
        assert "eval(" not in src and "new Function" not in src and "importScripts(\"http" not in src


def test_the_preset_file_in_the_source_is_empty():
    assert json.load(open(os.path.join(EXT, "config.json"))) == {}     # no token ever ends up in the repository


# -- the downloads in Foto Scale > Devices
def test_chrome_download_is_set_up(app_server):
    r = requests.get(app_server.url + "/api/extension/chrome", params={"address": "https://howlesh-foto-scale.harrbor.com/"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    from fotoscale import VERSION
    assert r.headers["content-disposition"] == 'attachment; filename="foto-scale-chrome-edge-%s.zip"' % VERSION
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert all(n.startswith("foto-scale-extension/") for n in names)           # one folder, for "Load unpacked"
    assert "foto-scale-extension/manifest.json" in names and "foto-scale-extension/icons/128.png" in names
    c = json.loads(z.read("foto-scale-extension/config.json"))
    assert c == {"address": "https://howlesh-foto-scale.harrbor.com", "token": app_server.ctx.settings.get("capture_token")}
    assert names.count("foto-scale-extension/config.json") == 1


def test_firefox_download_is_an_xpi(app_server):
    r = requests.get(app_server.url + "/api/extension/firefox", params={"address": "https://fs.example"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/x-xpinstall"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert "manifest.json" in z.namelist()                                        # at the top, as Firefox wants
    assert json.loads(z.read("config.json"))["address"] == "https://fs.example"
    assert json.loads(z.read("manifest.json")) == manifest()


def test_download_without_address_uses_the_request(app_server):
    r = requests.get(app_server.url + "/api/extension/firefox")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert json.loads(z.read("config.json"))["address"] == app_server.url


@pytest.mark.parametrize("addr", ["javascript:alert(1)", "ftp://x", "https://a b", 'https://x"y'])
def test_download_refuses_odd_addresses(app_server, addr):
    assert requests.get(app_server.url + "/api/extension/chrome", params={"address": addr}).status_code == 400


def test_download_unknown_kind(app_server):
    assert requests.get(app_server.url + "/api/extension/safari").status_code == 404


def test_downloads_need_the_umbrel_login():
    """They hold the token: Umbrel's login guards them (only /api/ext/* is open to the token)."""
    import yaml
    c = yaml.safe_load(open(os.path.join(os.path.dirname(APP), "howlesh-foto-scale", "docker-compose.yml")))
    pattern = c["services"]["app_proxy"]["environment"]["PROXY_AUTH_WHITELIST"]
    assert fnmatch("/api/ext/capture", pattern) and fnmatch("/api/ext/albums", pattern)
    assert not fnmatch("/api/extension/chrome", pattern) and not fnmatch("/api/extension/firefox", pattern)


def test_image_carries_the_extension():
    d = open(os.path.join(APP, "Dockerfile")).read()
    assert "COPY extension ./extension" in d


# -- 0.2.1: connecting from Foto Scale > Devices (needed for the signed Firefox copy, which cannot carry settings)
@needs_node
def test_connect_request_waits_for_your_yes(app_server):
    tok = app_server.ctx.settings.get("capture_token")
    out = run(app_server, storage={}, preset={}, message={"type": "connect", "address": app_server.url, "token": tok},
              sender={"url": app_server.url + "/#devices", "tab": {"id": 3}})
    assert out["reply"] == {"ok": True} and out["optionsOpened"] is True
    assert out["storage"]["pending"] == {"address": app_server.url, "token": "set"}
    assert out["storage"]["address"] is None and out["storage"]["token"] is None       # nothing saved yet


@needs_node
@pytest.mark.parametrize("sender_url", ["https://evil.example/fake-devices", "", "not a url"])
def test_connect_request_from_another_site_is_ignored(app_server, sender_url):
    tok = app_server.ctx.settings.get("capture_token")
    out = run(app_server, storage={}, preset={}, message={"type": "connect", "address": app_server.url, "token": tok},
              sender={"url": sender_url})
    assert out["reply"] == {"ok": False} and out["storage"]["pending"] is None and "optionsOpened" not in out


@needs_node
def test_connect_request_with_a_bad_token_is_ignored(app_server):
    out = run(app_server, storage={}, preset={}, message={"type": "connect", "address": app_server.url, "token": "nope"},
              sender={"url": app_server.url + "/"})
    assert out["reply"] == {"ok": False} and out["storage"]["pending"] is None


# -- 0.2.1: the signed Firefox copy
def fake_signed_xpi(path, version=None):
    from fotoscale import VERSION
    m = manifest()
    m["version"] = version or VERSION
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("manifest.json", json.dumps(m))
        z.writestr("config.json", "{}\n")
        z.writestr("META-INF/mozilla.rsa", b"signature")
        z.writestr("META-INF/manifest.mf", "Manifest-Version: 1.0\n")
    return path


def test_signed_firefox_copy_is_served_as_it_is(app_server, tmp_path, monkeypatch):
    import fotoscale.server as srv
    signed = tmp_path / "signed"
    signed.mkdir()
    fake_signed_xpi(str(signed / "foto-scale-firefox.xpi"))
    assert requests.get(app_server.url + "/api/extension").json()["firefox_signed"] is False
    monkeypatch.setattr(srv, "EXTENSION_SIGNED", str(signed))
    assert requests.get(app_server.url + "/api/extension").json() == {"version": __import__("fotoscale").VERSION,
                                                                      "firefox_signed": True}
    r = requests.get(app_server.url + "/api/extension/firefox", params={"address": "https://fs.example"})
    assert r.content == open(signed / "foto-scale-firefox.xpi", "rb").read()        # untouched: the signature holds
    assert json.loads(zipfile.ZipFile(io.BytesIO(r.content)).read("config.json")) == {}
    chrome = zipfile.ZipFile(io.BytesIO(requests.get(app_server.url + "/api/extension/chrome").content))
    assert json.loads(chrome.read("foto-scale-extension/config.json"))["token"]     # Chrome still comes set up


def test_empty_signed_file_is_not_used(app_server, tmp_path, monkeypatch):
    import fotoscale.server as srv
    (tmp_path / "foto-scale-firefox.xpi").write_bytes(b"")
    monkeypatch.setattr(srv, "EXTENSION_SIGNED", str(tmp_path))
    r = requests.get(app_server.url + "/api/extension/firefox")
    assert json.loads(zipfile.ZipFile(io.BytesIO(r.content)).read("config.json"))["token"]


def test_image_has_a_place_for_the_signed_copy():
    d = open(os.path.join(APP, "Dockerfile")).read()
    assert "COPY extension-signed ./extension-signed" in d
    assert os.path.exists(os.path.join(APP, "extension-signed", ".gitkeep"))


def test_release_build_signs_for_firefox():
    import yaml
    wf = yaml.safe_load(open(os.path.join(os.path.dirname(APP), ".github", "workflows", "ci.yml")))
    ff = wf["jobs"]["firefox"]
    assert ff["needs"] == "test" and ff["permissions"] == {"contents": "write"}
    step = [s for s in ff["steps"] if s.get("run") == "python3 tools/firefox-sign.py"][0]
    assert step["env"]["AMO_JWT_ISSUER"] == "${{ secrets.AMO_JWT_ISSUER }}"
    assert step["env"]["AMO_JWT_SECRET"] == "${{ secrets.AMO_JWT_SECRET }}"
    img = wf["jobs"]["image"]
    assert img["needs"] == ["test", "firefox"] and "needs.test.result == 'success'" in img["if"]
    dl = [s for s in img["steps"] if s.get("uses", "").startswith("actions/download-artifact")][0]
    assert dl["with"]["path"] == "app/extension-signed/" and dl["continue-on-error"] is True


def test_firefox_install_link_is_not_an_attachment(app_server):
    """0.2.3: desktop Firefox installs straight from the link when the answer is not marked as a download."""
    r = requests.get(app_server.url + "/api/extension/firefox", params={"install": "1"})
    assert r.headers["content-type"] == "application/x-xpinstall" and r.headers["content-disposition"].startswith("inline;")
    r = requests.get(app_server.url + "/api/extension/firefox")
    assert r.headers["content-disposition"].startswith("attachment;")
    r = requests.get(app_server.url + "/api/extension/chrome", params={"install": "1"})
    assert r.headers["content-disposition"].startswith("attachment;")            # Chrome's zip is always a download
