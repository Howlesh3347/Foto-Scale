"""The extension in a real Chromium, installed the way you would: downloaded from Harrbor, unzipped,
loaded as an unpacked extension. Its menu, a real send from a web page, and its settings page (look and test)."""

import io
import os
import zipfile

import pytest
import requests
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, Response
from starlette.routing import Route

from tests.conftest import BROWSER, Server, picture

SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "screenshots")


@pytest.fixture
def site(tmp_path):
    data = open(picture(tmp_path / "art.png", 800, 500), "rb").read()

    async def page(request):
        return HTMLResponse('<!doctype html><title>Art</title><img id="art" src="/media/art.png" width="400">')

    async def img(request):
        return Response(data, media_type="image/png")

    with Server(Starlette(routes=[Route("/post/1", page), Route("/media/art.png", img)])) as srv:
        srv.data = data
        yield srv


@pytest.fixture
def browser_with_extension(app_server, tmp_path):
    pw_api = pytest.importorskip("playwright.sync_api")
    r = requests.get(app_server.url + "/api/extension/chrome", params={"address": app_server.url})
    zipfile.ZipFile(io.BytesIO(r.content)).extractall(tmp_path / "unzipped")
    ext = str(tmp_path / "unzipped" / "harrbor-photos-extension")
    p = pw_api.sync_playwright().start()
    opts = dict(headless=True, args=["--disable-extensions-except=" + ext, "--load-extension=" + ext])
    chrome = os.environ.get("PHOTOS_WORKER_EXT_BROWSER") or BROWSER    # CI: Chrome for Testing, as here (see ci.yml)
    if chrome:
        opts["executable_path"] = chrome
    else:
        opts["channel"] = "chromium"           # the full Chromium: Playwright's headless shell cannot load extensions
    ctx = p.chromium.launch_persistent_context(str(tmp_path / "profile"), **opts)
    try:
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15000)
    except Exception:
        why = ""
        try:                                   # what the browser says about it
            pg = ctx.new_page(); pg.goto("chrome://extensions-internals")
            why = pg.inner_text("body")[:1500]
        except Exception as e:
            why = str(e)
        ctx.close(); p.stop()
        if os.environ.get("CI"):
            pytest.fail("the extension did not load in CI's browser (%s):\n%s" % (chrome or "Playwright Chromium", why))
        pytest.skip("this Chrome does not load unpacked extensions (branded Chrome 137+)")
    yield ctx, sw, sw.url.split("/")[2]
    ctx.close()
    p.stop()


def wait_menus(sw):
    for _ in range(50):
        n = sw.evaluate("() => globalThis.__harrborPhotos.state.menus.length")
        if n >= 10:
            return sw.evaluate("() => globalThis.__harrborPhotos.state.menus")
        sw.evaluate("() => new Promise(r => setTimeout(r, 200))")
    raise AssertionError("the menu was never built with the albums")


def test_menu_in_a_real_chrome(browser_with_extension):
    ctx, sw, ext_id = browser_with_extension
    m = wait_menus(sw)
    assert [x["title"] for x in m if "parentId" not in x] == ["Save to Harrbor", "Upscale with Harrbor", "Upscale and reduce size with Harrbor"]
    assert [x["title"] for x in m if x.get("parentId") == "upscale_reduce" and x.get("type") != "separator"] == \
        ["Library (no album)", "Artwork", "Wallpapers"]


def test_send_a_picture_from_a_web_page(browser_with_extension, app_server, site):
    ctx, sw, ext_id = browser_with_extension
    wait_menus(sw)
    page = ctx.new_page()
    page.goto(site.url + "/post/1")
    src = page.eval_on_selector("#art", "e => e.src")
    # what the browser hands the extension when you pick "Upscale and reduce size with Harrbor > Artwork" on that picture
    r = sw.evaluate("""([src, pageUrl]) => globalThis.__harrborPhotos.onMenuClick(
        {menuItemId: "upscale_reduce|alb-1", srcUrl: src, pageUrl: pageUrl}, {id: 1, url: pageUrl})""", [src, page.url])
    assert r["how"] == "file" and r["albumName"] == "Artwork"
    (j,) = app_server.ctx.jobs.list(5)
    assert (j["mode"], j["album_name"], j["filename"], j["page_url"]) == ("upscale_reduce", "Artwork", "art.png", site.url + "/post/1")
    with open(os.path.join(app_server.ctx.pipeline.dir_for({"id": j["id"]}), "original"), "rb") as f:
        assert f.read() == site.data


@pytest.mark.parametrize("w,h", [(1280, 800), (390, 760)])
def test_settings_page_comes_filled_in_and_tests_the_connection(browser_with_extension, app_server, w, h):
    ctx, sw, ext_id = browser_with_extension
    page = ctx.new_page()
    page.set_viewport_size({"width": w, "height": h})
    page.goto("chrome-extension://%s/options.html" % ext_id)
    page.wait_for_function("() => document.getElementById('code').value !== ''")
    code = app_server.url + "#" + app_server.ctx.settings.get("capture_token")
    assert page.input_value("#code") == code and page.get_attribute("#code", "type") == "password"
    page.click("#show")
    assert page.get_attribute("#code", "type") == "text" and page.inner_text("#show") == "Hide"
    for bad in ("nonsense", "https://x.example", "ftp://x.example#hp_12345678", app_server.url + "#short"):
        page.fill("#code", bad)
        page.click("#save")
        assert "not a connection code" in page.inner_text("#status")
    page.fill("#code", "  " + code + " ")
    page.click("#save")
    page.wait_for_function("() => /Connected|did not|reachable/.test(document.getElementById('status').textContent)")
    assert page.inner_text("#status") == "Connected. 2 albums in the menu."
    page.fill("#code", app_server.url + "#hp_wrongwrongwrong")
    page.click("#save")
    page.wait_for_function("() => /did not accept/.test(document.getElementById('status').textContent)")
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    box = page.locator("#save").bounding_box()
    assert box and box["x"] + box["width"] <= w
    os.makedirs(SHOTS, exist_ok=True)
    page.screenshot(path=os.path.join(SHOTS, "extension-settings-%dx%d.png" % (w, h)), full_page=True)
