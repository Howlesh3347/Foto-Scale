"""The extension in a real Chromium, installed the way you would: downloaded from Foto Scale > Devices, unzipped,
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
    ext = str(tmp_path / "unzipped" / "foto-scale-extension")
    p = pw_api.sync_playwright().start()
    opts = dict(headless=True, args=["--disable-extensions-except=" + ext, "--load-extension=" + ext])
    chrome = os.environ.get("FOTOSCALE_EXT_BROWSER") or BROWSER    # CI: Chrome for Testing, as here (see ci.yml)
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
        n = sw.evaluate("() => globalThis.__fotoScale.state.menus.length")
        if n >= 10:
            return sw.evaluate("() => globalThis.__fotoScale.state.menus")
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
    r = sw.evaluate("""([src, pageUrl]) => globalThis.__fotoScale.onMenuClick(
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
    page.wait_for_function("() => document.getElementById('address').value !== ''")
    assert page.input_value("#address") == app_server.url
    assert page.input_value("#token") == app_server.ctx.settings.get("capture_token")
    assert page.get_attribute("#token", "type") == "password"
    page.click("#show")
    assert page.get_attribute("#token", "type") == "text" and page.inner_text("#show") == "Hide"
    page.click("#save")
    page.wait_for_function("() => /Connected|not|answer|token/.test(document.getElementById('status').textContent)")
    assert page.inner_text("#status") == "Connected. 2 albums in the menu."
    assert "good" in page.get_attribute("#status", "class")
    # fits the window: nothing sticks out sideways, the button is on screen
    assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    box = page.locator("#save").bounding_box()
    assert box and box["x"] + box["width"] <= w
    os.makedirs(SHOTS, exist_ok=True)
    page.screenshot(path=os.path.join(SHOTS, "extension-settings-%dx%d.png" % (w, h)), full_page=True)


def test_settings_page_says_what_is_wrong(browser_with_extension):
    ctx, sw, ext_id = browser_with_extension
    page = ctx.new_page()
    page.goto("chrome-extension://%s/options.html" % ext_id)
    page.wait_for_function("() => document.getElementById('address').value !== ''")
    page.fill("#address", "not an address at all")
    page.click("#save")
    assert "Enter the Foto Scale address" in page.inner_text("#status")
    page.fill("#address", "foto-scale.harrbor.com")            # no https:// — it is added
    page.fill("#token", "abc")
    page.click("#save")
    assert "starts with fs_" in page.inner_text("#status")
    assert page.input_value("#address") == "foto-scale.harrbor.com"
    page.fill("#token", "fs_wrongwrongwrongwrongwrong")
    page.fill("#address", "http://127.0.0.1:9")
    page.click("#save")
    page.wait_for_function("() => document.getElementById('status').className === 'bad'")
    assert "not reachable" in page.inner_text("#status")


# -- 0.2.1: connect from Foto Scale > Devices (how the signed Firefox copy gets its settings)
OLD = {"address": "https://old.example", "token": "fs_oldoldoldoldold"}


def fresh_extension(ctx, sw):
    """Set up for some other Foto Scale (the Chrome download comes preset, so storage is never really empty)."""
    wait_menus(sw)                              # its first start (which reads the preset) is over
    sw.evaluate("(old) => chrome.storage.local.clear().then(() => chrome.storage.local.set(old))", OLD)


def test_connect_from_the_devices_page(browser_with_extension, app_server):
    ctx, sw, ext_id = browser_with_extension
    fresh_extension(ctx, sw)
    page = ctx.new_page()
    page.goto(app_server.url + "/#devices")
    page.wait_for_function("() => document.documentElement.getAttribute('data-foto-scale-extension')")
    with ctx.expect_page() as opened:
        page.get_by_test_id("ext-connect").click()
    opts = opened.value
    assert opts.url.startswith("chrome-extension://%s/options.html" % ext_id)
    opts.wait_for_selector("#pending:not([hidden])")
    assert opts.inner_text("#pending-address") == app_server.url
    assert sw.evaluate("() => chrome.storage.local.get(['address','token'])") == OLD     # not before you say yes
    assert "press Connect there" in page.get_by_test_id("ext-msg").inner_text()
    os.makedirs(SHOTS, exist_ok=True)
    opts.screenshot(path=os.path.join(SHOTS, "extension-connect.png"))
    opts.click("#pending-yes")
    opts.wait_for_function("() => document.getElementById('status').className === 'good'")
    assert opts.inner_text("#status") == "Connected. 2 albums in the menu."
    got = sw.evaluate("() => chrome.storage.local.get(['address','token','pending'])")
    assert got == {"address": app_server.url, "token": app_server.ctx.settings.get("capture_token")}


def test_connect_can_be_ignored(browser_with_extension, app_server):
    ctx, sw, ext_id = browser_with_extension
    fresh_extension(ctx, sw)
    page = ctx.new_page()
    page.goto(app_server.url + "/#devices")
    page.wait_for_function("() => document.documentElement.getAttribute('data-foto-scale-extension')")
    with ctx.expect_page() as opened:
        page.get_by_test_id("ext-connect").click()
    opts = opened.value
    opts.wait_for_selector("#pending:not([hidden])")
    opts.click("#pending-no")
    assert opts.inner_text("#status") == "Not connected." and opts.is_hidden("#pending")
    assert sw.evaluate("() => chrome.storage.local.get(['address','token','pending'])") == OLD


def test_another_site_cannot_connect_it(browser_with_extension, app_server, site):
    """A page elsewhere posting a connect message for your Foto Scale's address (or its own) gets nowhere quietly."""
    ctx, sw, ext_id = browser_with_extension
    fresh_extension(ctx, sw)
    page = ctx.new_page()
    page.goto(site.url + "/post/1")
    page.wait_for_function("() => document.documentElement.getAttribute('data-foto-scale-extension')")
    tok = app_server.ctx.settings.get("capture_token")
    page.evaluate("([a, t]) => window.postMessage({type: 'foto-scale-connect', address: a, token: t}, '*')", [app_server.url, tok])
    page.wait_for_timeout(800)
    assert sw.evaluate("() => chrome.storage.local.get(['pending','address'])") == {"address": OLD["address"]}
    assert len(ctx.pages) == 1 + sum(1 for p in ctx.pages if p is not page and p.url == "about:blank")
    # its own address: it may ask, but only you can say yes, and you see where it would go
    page.evaluate("([a, t]) => window.postMessage({type: 'foto-scale-connect', address: a, token: t}, '*')", [site.url, tok])
    page.wait_for_timeout(800)
    got = sw.evaluate("() => chrome.storage.local.get(['pending','address'])")
    assert got["address"] == OLD["address"] and got.get("pending", {}).get("address") == site.url


def test_devices_page_without_the_extension(app_server, tmp_path):
    pw_api = pytest.importorskip("playwright.sync_api")
    with pw_api.sync_playwright() as p:
        b = p.chromium.launch(**({"executable_path": BROWSER} if BROWSER else {}))
        page = b.new_page()
        page.goto(app_server.url + "/#devices")
        page.wait_for_selector("body[data-ready='1']")
        page.get_by_test_id("ext-connect").click()
        assert "not in this browser yet" in page.get_by_test_id("ext-msg").inner_text()
        b.close()


# -- 0.2.2: Foto Scale shown inside the dashboard (a frame), and "already connected" on the Devices page
@pytest.fixture
def dashboard(app_server):
    """A page like a dashboard on another address, showing Foto Scale's Devices tab in a window (iframe)."""
    async def page(request):
        return HTMLResponse('<!doctype html><title>Dashboard</title><iframe id="win" src="%s/#devices" '
                            'style="width:1200px;height:800px"></iframe>' % app_server.url)
    with Server(Starlette(routes=[Route("/", page)])) as srv:
        yield srv


def test_connect_from_foto_scale_inside_the_dashboard(browser_with_extension, app_server, dashboard):
    ctx, sw, ext_id = browser_with_extension
    fresh_extension(ctx, sw)
    page = ctx.new_page()
    page.goto(dashboard.url + "/")
    win = page.frame_locator("#win")
    frame = [f for f in page.frames if f.url.startswith(app_server.url)][0]
    frame.wait_for_function("() => document.documentElement.getAttribute('data-foto-scale-extension')")
    with ctx.expect_page() as opened:
        win.get_by_test_id("ext-connect").click()
    opts = opened.value
    opts.wait_for_selector("#pending:not([hidden])")
    assert opts.inner_text("#pending-address") == app_server.url        # Foto Scale's own address, not the dashboard's
    opts.click("#pending-yes")
    opts.wait_for_function("() => document.getElementById('status').className === 'good'")
    frame.wait_for_function("() => document.documentElement.getAttribute('data-foto-scale-connected') === 'yes'")
    assert "extension is connected" in win.get_by_test_id("ext-msg").inner_text()


def test_devices_page_says_when_already_connected(browser_with_extension, app_server):
    ctx, sw, ext_id = browser_with_extension
    fresh_extension(ctx, sw)                                            # set up for another Foto Scale
    page = ctx.new_page()
    page.goto(app_server.url + "/#devices")
    page.wait_for_function("() => document.documentElement.getAttribute('data-foto-scale-connected') === 'no'")
    assert page.get_by_test_id("ext-msg").inner_text() == ""
    sw.evaluate("(s) => chrome.storage.local.set(s)", {"address": app_server.url, "token": app_server.ctx.settings.get("capture_token")})
    page.wait_for_function("() => document.documentElement.getAttribute('data-foto-scale-connected') === 'yes'")
    assert page.get_by_test_id("ext-msg").inner_text() == "This browser's extension is connected. Right-click a picture to send it."
    assert page.evaluate("() => document.documentElement.outerHTML.includes('fs_')") is False   # the token never shows in the page
