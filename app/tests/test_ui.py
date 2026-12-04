"""The Foto Scale page in a real browser: what shows, what the buttons do, and how it looks on desktop and phone.

Screenshots are compared with saved ones (tests/baselines/<platform>/). Missing baselines are created on the first run;
set UPDATE_BASELINES=1 to accept an intended change of look."""

import os
import platform

import pytest
from PIL import Image, ImageChops, ImageStat

from tests.conftest import BROWSER, picture

BASE = os.path.join(os.path.dirname(__file__), "baselines", platform.system().lower() + "-" + (os.environ.get("BASELINE_SET") or "local"))
SHOTS = os.path.join(os.path.dirname(__file__), "screenshots")


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    b = pw.chromium.launch(headless=True, executable_path=BROWSER) if BROWSER else pw.chromium.launch(headless=True)
    yield b
    b.close()
    pw.stop()


@pytest.fixture
def page(browser, app_server):
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    p = ctx.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.on("console", lambda m: p.errors.append(m.text) if m.type == "error" else None)
    p.base = app_server.url
    p.ctx_app = app_server.ctx
    yield p
    ctx.close()


def open_page(page, hash_=""):
    page.goto(page.base + "/" + hash_)
    page.wait_for_selector("body[data-ready='1']", timeout=10000)


def seed(ctx):
    j = ctx.jobs
    ids = {}
    ids["queued"] = j.add(mode="process", filename="waiting.png")
    ids["downscaled"] = j.add(mode="process", filename="shrunk.png", state="downscaled")
    j.update(ids["downscaled"], orig_asset="a1", factor=4)
    ids["upscaling"] = j.add(mode="process", filename="in-topaz.png", state="upscaling")
    j.update(ids["upscaling"], orig_asset="a2", factor=4, note="Topaz 40%")
    ids["finished"] = j.add(mode="process", filename="done.png", state="finished", album_name="Artwork")
    ids["send"] = j.add(mode="send", filename="sent.jpg", state="finished")
    ids["failed"] = j.add(mode="process", filename="broken.png", state="failed")
    j.update(ids["failed"], error="Topaz says the run failed", orig_asset="a3", factor=4)
    return ids


def card(page, jid):
    return page.locator('[data-job="%d"]' % jid)


def steps(page, jid):
    out = {}
    for s in card(page, jid).locator(".fs-step").all():
        cls = s.get_attribute("class")
        out[s.inner_text()] = "done" if "is-done" in cls else "now" if "is-now" in cls else "bad" if "is-bad" in cls else "-"
    return out


# -- what shows
def test_loads_clean_with_version(page):
    open_page(page)
    assert page.get_by_test_id("version").inner_text().startswith("v")
    assert page.errors == []


def test_tabs_switch(page):
    open_page(page)
    for tab in ("add", "topaz", "settings", "devices", "queue"):
        page.click('[data-tab="%s"]' % tab)
        assert page.locator('[data-pane="%s"]' % tab).is_visible()
        assert page.locator(".fs-pane.is-on").count() == 1
    open_page(page, "#settings")
    assert page.locator('[data-pane="settings"]').is_visible()


def test_queue_cards_show_each_step(page):
    ids = seed(page.ctx_app)
    open_page(page)
    assert steps(page, ids["queued"]) == {"Downloaded": "now", "Downscaled": "-", "Upscaled": "-", "Finished": "-"}
    assert steps(page, ids["downscaled"]) == {"Downloaded": "done", "Downscaled": "done", "Upscaled": "now", "Finished": "-"}
    assert steps(page, ids["upscaling"])["Upscaled"] == "now"
    assert "Topaz 40%" in card(page, ids["upscaling"]).inner_text()
    assert set(steps(page, ids["finished"]).values()) == {"done"}
    assert steps(page, ids["send"]) == {"Downloaded": "done", "Finished": "done"}       # Send skips the middle steps
    assert steps(page, ids["failed"]) == {"Downloaded": "done", "Downscaled": "done", "Upscaled": "bad", "Finished": "-"}
    assert "Topaz says the run failed" in card(page, ids["failed"]).inner_text()
    assert card(page, ids["finished"]).locator(".fs-pill", has_text="Artwork").count() == 1
    assert card(page, ids["send"]).locator(".fs-pill", has_text="Library").count() == 1


def test_queue_cards_show_a_preview(page, tmp_path):
    """0.2.6: each card shows a small preview of its picture, enough to recognise it; none yet: a quiet placeholder."""
    ctx = page.ctx_app
    ids = seed(ctx)
    from fotoscale import imaging
    red = picture(tmp_path / "red.png", 900, 600)
    imaging.thumbnail(red, ctx.pipeline.thumb_path(ids["finished"]))
    imaging.thumbnail(red, ctx.pipeline.thumb_path(ids["queued"]))
    open_page(page)
    card = page.locator('[data-job="%d"]' % ids["finished"])
    img = card.locator("[data-testid=job-thumb] img")
    img.wait_for()
    page.wait_for_function("e => e.complete && e.naturalWidth > 0", arg=img.element_handle())
    box = card.locator("[data-testid=job-thumb]").bounding_box()
    assert 50 <= box["width"] <= 70 and abs(box["width"] - box["height"]) < 1
    assert img.evaluate("e => e.naturalWidth") == 480
    none = page.locator('[data-job="%d"] [data-testid=job-thumb]' % ids["send"])
    assert none.locator("img").count() == 0 and none.is_visible()         # placeholder keeps the cards lined up
    # the queue is drawn again every few seconds: the same <img> is kept, so it does not load or flicker again
    page.evaluate("e => { e.dataset.mark = 'kept'; }", img.element_handle())
    page.evaluate("window.FotoScale.refresh()")
    page.wait_for_timeout(500)
    assert card.locator("img[data-mark=kept]").count() == 1
    # the seeded pictures point at Immich assets that do not exist: their previews answer 404 (the placeholder stays)
    assert [e for e in page.errors if "404" not in e] == []
    os.makedirs(SHOTS, exist_ok=True)
    page.screenshot(path=os.path.join(SHOTS, "queue-previews.png"))


def test_preview_that_fails_to_load_leaves_the_placeholder(page):
    ctx = page.ctx_app
    jid = ctx.jobs.add(mode="send", filename="ghost.png", state="finished", orig_asset="no-such-asset")
    open_page(page)
    thumb = page.locator('[data-job="%d"] [data-testid=job-thumb]' % jid)
    page.wait_for_function("t => !t.querySelector('img')", arg=thumb.element_handle(), timeout=5000)
    page.evaluate("window.FotoScale.refresh()")
    page.wait_for_timeout(500)
    assert thumb.locator("img").count() == 0                                # not asked again straight away


def test_counts(page):
    seed(page.ctx_app)
    open_page(page)
    c = {e.get_attribute("data-count"): e.locator("b").inner_text() for e in page.locator(".fs-count").all()}
    assert c == {"queued": "1", "working": "1", "upscaling": "1", "finished": "2", "failed": "1"}


def test_buttons_on_cards(page):
    ids = seed(page.ctx_app)
    page.ctx_app.jobs.update(ids["failed"], orig_asset=None)        # failed before reaching Immich: retry starts over
    open_page(page)
    assert card(page, ids["failed"]).locator('[data-action="retry"]').count() == 1
    assert card(page, ids["finished"]).locator('[data-action="retry"]').count() == 0
    assert card(page, ids["upscaling"]).locator('[data-action="remove"]').count() == 0   # can't remove while in Topaz
    card(page, ids["failed"]).locator('[data-action="retry"]').click()
    page.wait_for_function("() => !document.querySelector('[data-job=\"%d\"].is-failed')" % ids["failed"])
    assert page.ctx_app.jobs.get(ids["failed"])["state"] != "failed"
    card(page, ids["send"]).locator('[data-action="remove"]').click()
    page.wait_for_function("() => !document.querySelector('[data-job=\"%d\"]')" % ids["send"])


def test_job_details_dialog(page):
    ids = seed(page.ctx_app)
    open_page(page)
    card(page, ids["queued"]).click()
    d = page.get_by_test_id("dialog")
    d.wait_for(state="visible")
    assert "Added" in d.inner_text()
    page.keyboard.press("Escape")
    assert d.is_hidden()


def test_empty_queue_message(page):
    open_page(page)
    assert page.get_by_test_id("empty").is_visible()


def test_banner_when_immich_key_missing(page):
    page.ctx_app.settings.update({"immich_key": ""})
    open_page(page)
    assert "Immich API key" in page.get_by_test_id("banner").inner_text()


def test_pause_and_resume(page):
    open_page(page)
    page.get_by_test_id("pause").click()
    page.wait_for_function("() => document.querySelector('[data-testid=pause]').textContent === 'Resume'")
    assert page.ctx_app.settings.get("paused") is True
    assert "Paused" in page.get_by_test_id("banner").inner_text()
    page.get_by_test_id("pause").click()
    page.wait_for_function("() => document.querySelector('[data-testid=pause]').textContent === 'Pause'")


# -- add
def test_add_picture_to_album(page, tmp_path):
    open_page(page, "#add")
    page.wait_for_function("() => document.querySelectorAll('[data-testid=album] option').length === 3")
    page.get_by_test_id("file").set_input_files(picture(tmp_path / "Mine.png", 200, 100))
    assert "1 picture chosen" in page.get_by_test_id("drop").inner_text()
    page.get_by_test_id("mode").select_option("send")
    page.get_by_test_id("album").select_option(label="Wallpapers")
    page.get_by_test_id("add-go").click()
    page.wait_for_function("() => /Added 1/.test(document.querySelector('[data-testid=add-msg]').textContent)")
    job = page.ctx_app.jobs.list()[0]
    assert (job["filename"], job["mode"], job["album_name"]) == ("Mine.png", "send", "Wallpapers")


def test_add_needs_something(page):
    open_page(page, "#add")
    page.get_by_test_id("add-go").click()
    assert "Choose a picture" in page.get_by_test_id("add-msg").inner_text()


# -- settings
def test_settings_show_and_save(page):
    open_page(page, "#settings")
    assert page.get_by_test_id("downscaler").input_value() == "lanczos3"
    assert page.get_by_test_id("output-format").input_value() == "webp"
    assert page.get_by_test_id("webp-q").input_value() == "90"
    assert page.get_by_test_id("immich-key").input_value().startswith("•")
    page.get_by_test_id("downscaler").select_option("area")
    page.get_by_test_id("webp-q").fill("85")
    page.get_by_test_id("save").click()
    page.wait_for_function("() => document.querySelector('[data-testid=save-msg]').textContent === 'Saved.'")
    s = page.ctx_app.settings.get()
    assert s["downscaler"] == "area" and s["webp_quality"] == 85 and s["immich_key"] == "test-immich-key"


def test_settings_error_is_shown(page):
    open_page(page, "#settings")
    page.locator('[data-key="min_mp"]').fill("40")
    page.get_by_test_id("save").click()
    page.wait_for_function("() => document.querySelector('[data-testid=save-msg]').classList.contains('is-bad')")
    assert page.ctx_app.settings.get("min_mp") == 30


def test_immich_test_button(page):
    open_page(page, "#settings")
    page.get_by_test_id("immich-test").click()
    page.wait_for_function("() => /Connected/.test(document.querySelector('[data-testid=immich-msg]').textContent)")
    assert "2 albums" in page.get_by_test_id("immich-msg").inner_text()


# -- Topaz
def test_topaz_model_lists(page):
    open_page(page, "#topaz")
    fam, model = page.get_by_test_id("family"), page.get_by_test_id("model")
    assert fam.input_value() == "Wonder" and model.input_value() == "Wonder 4"
    assert [o.inner_text() for o in model.locator("option").all()] == ["Wonder 4", "Wonder 3.5", "Wonder 3"]
    fam.select_option("Bloom 2")
    page.wait_for_function("() => document.querySelector('[data-testid=model]').value === 'Bloom 2'")
    page.wait_for_timeout(400)
    assert page.ctx_app.settings.get("topaz_family") == "Bloom 2"
    fam.select_option("Wonder")
    model.select_option("Wonder 3.5")
    page.wait_for_timeout(400)
    assert page.ctx_app.settings.get("topaz_model") == "Wonder 3.5"


def test_topaz_sign_in_link(page):
    open_page(page, "#topaz")
    assert page.get_by_test_id("topaz-view").get_attribute("href") == "/vnc/"


# -- devices
def test_token_hidden_then_shown_then_renewed(page):
    open_page(page, "#devices")
    t = page.get_by_test_id("token")
    real = page.ctx_app.settings.get("capture_token")
    assert t.get_attribute("type") == "password" and t.input_value() != real
    page.get_by_test_id("token-show").click()
    page.wait_for_function("() => document.querySelector('[data-testid=token]').type === 'text'")
    assert t.input_value() == real
    page.get_by_test_id("token-new").click()
    page.get_by_test_id("dialog").wait_for(state="visible")
    assert t.input_value() == page.ctx_app.settings.get("capture_token") != real


def test_extension_downloads_carry_this_address(page):
    """0.2.0: the buttons download the extension set up with the address this page is open at."""
    open_page(page, "#devices")
    import urllib.parse
    origin = page.evaluate("location.origin")
    for kind in ("chrome", "firefox"):
        href = page.get_by_test_id("ext-" + kind).get_attribute("href")
        assert href == "/api/extension/%s?address=%s" % (kind, urllib.parse.quote(origin, safe=""))
    with page.expect_download() as dl:
        page.get_by_test_id("ext-chrome").click()
    from fotoscale import VERSION
    assert dl.value.suggested_filename == "foto-scale-chrome-edge-%s.zip" % VERSION
    with page.expect_download() as dl:
        page.get_by_test_id("ext-firefox").click()
    assert dl.value.suggested_filename == "foto-scale-firefox-%s.xpi" % VERSION


def test_firefox_button_installs_directly_in_desktop_firefox(browser_type_page_firefox_ua):
    page = browser_type_page_firefox_ua
    href = page.get_by_test_id("ext-firefox").get_attribute("href")
    assert href.endswith("&install=1") and page.get_by_test_id("ext-firefox").get_attribute("download") is None
    assert "long-press menu" in page.get_by_test_id("ext-phones").inner_text()


def test_extension_install_steps_open_and_close(page):
    open_page(page, "#devices")
    for which in ("how-chrome", "how-firefox"):
        d = page.get_by_test_id(which)
        assert d.evaluate("e => e.open") is False
        d.locator("summary").click()
        assert d.evaluate("e => e.open") is True
    assert "Load unpacked" in page.get_by_test_id("how-chrome").inner_text()
    assert "Load Temporary Add-on" in page.get_by_test_id("how-firefox").inner_text()


def test_firefox_steps_follow_the_signed_copy(page, tmp_path, monkeypatch):
    """0.2.1: with Mozilla's signed copy in the image, Firefox gets install-and-connect steps, not the temporary ones."""
    import fotoscale.server as srv
    from tests.test_extension import fake_signed_xpi
    open_page(page, "#devices")
    assert page.get_by_test_id("how-firefox-signed").is_hidden() and page.get_by_test_id("ext-firefox").inner_text() == "Firefox (.xpi)"
    fake_signed_xpi(str(tmp_path / "foto-scale-firefox.xpi"))
    monkeypatch.setattr(srv, "EXTENSION_SIGNED", str(tmp_path))
    page.reload()
    page.wait_for_function("() => document.querySelector('[data-testid=ext-firefox]').textContent.includes('signed')")
    page.get_by_test_id("how-firefox").locator("summary").click()
    assert page.get_by_test_id("how-firefox-signed").is_visible() and page.get_by_test_id("how-firefox-temp").is_hidden()
    assert page.get_by_test_id("how-firefox-note").is_hidden()


# -- looks
def no_overflow(page):
    return page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")


@pytest.mark.parametrize("w,h,name", [(1280, 900, "desktop"), (390, 844, "phone")])
@pytest.mark.parametrize("tab", ["queue", "add", "topaz", "settings", "devices"])
def test_layout_fits(page, w, h, name, tab):
    seed(page.ctx_app)
    page.set_viewport_size({"width": w, "height": h})
    open_page(page, "#" + tab)
    assert no_overflow(page), "page is wider than the screen"
    for b in page.locator(".fs-pane.is-on button:visible, .fs-tab").all():
        box = b.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= w + 1, b.inner_text()
        assert box["height"] >= 24                                       # big enough to tap
    os.makedirs(SHOTS, exist_ok=True)
    page.screenshot(path=os.path.join(SHOTS, "%s-%s.png" % (name, tab)), full_page=True)


def test_colours_and_type(page):
    open_page(page, "#settings")
    gold = page.get_by_test_id("save").evaluate("e => getComputedStyle(e).backgroundColor")
    assert gold == "rgb(255, 209, 102)"
    bg = page.evaluate("() => getComputedStyle(document.body).backgroundColor")
    assert bg == "rgb(14, 15, 19)"
    assert page.locator(".fs-card").first.evaluate("e => getComputedStyle(e).borderRadius") == "16px"


def compare(shot, name):
    os.makedirs(BASE, exist_ok=True)
    ref = os.path.join(BASE, name)
    if os.environ.get("UPDATE_BASELINES") or not os.path.exists(ref):
        Image.open(shot).save(ref)
        return None
    a, b = Image.open(shot).convert("RGB"), Image.open(ref).convert("RGB")
    if a.size != b.size:
        return 100.0
    diff = ImageChops.difference(a, b)
    return sum(ImageStat.Stat(diff).mean) / 3 / 255 * 100


@pytest.mark.parametrize("w,h,name", [(1280, 900, "desktop"), (390, 844, "phone")])
def test_looks_unchanged(page, w, h, name):
    ids = seed(page.ctx_app)
    for j in ids.values():                       # fixed times so the picture is the same every run
        page.ctx_app.jobs.update(j, created=1, updated=1)
    page.set_viewport_size({"width": w, "height": h})
    open_page(page)
    page.evaluate("() => { document.querySelector('[data-testid=version]').textContent = 'v0.0.0'; }")
    os.makedirs(SHOTS, exist_ok=True)
    shot = os.path.join(SHOTS, "look-%s.png" % name)
    page.screenshot(path=shot, full_page=True, animations="disabled")
    d = compare(shot, "look-%s.png" % name)
    assert d is None or d < 1.5, "the %s queue looks different from the saved picture (%.2f%%)" % (name, d)


def test_open_topaz_browser_asks_worker_and_opens_tab(page):
    open_page(page, "#topaz")
    with page.context.expect_page() as newtab:
        page.get_by_test_id("topaz-view").click()
    assert newtab.value.url.endswith("/vnc/")
    page.wait_for_timeout(300)
    assert "open_signin" in page.ctx_app.pipeline.commands



@pytest.fixture
def browser_type_page_firefox_ua(browser, app_server):
    """The Devices tab as desktop Firefox sees it (its user agent), in this file's browser."""
    ctx = browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:150.0) Gecko/20100101 Firefox/150.0")
    page = ctx.new_page()
    page.goto(app_server.url + "/#devices")
    page.wait_for_selector("body[data-ready='1']")
    yield page
    ctx.close()


# -- 0.2.4: Share to Harrbor (Harrbor for Android 2.18.24+ takes pictures and links shared from any app)

HARRBOR_UA = "Mozilla/5.0 (Android 15; Mobile; rv:150.0) Gecko/150.0 Firefox/150.0 Harrbor/%s HarrborEdge/24"


def devices_as(browser, app_server, ua):
    ctx = browser.new_context(user_agent=ua, viewport={"width": 412, "height": 900})
    page = ctx.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.goto(app_server.url + "/#devices")
    page.wait_for_selector("body[data-ready='1']")
    page.evaluate("window.went = []; window.FotoScaleHarrbor.go = u => window.went.push(u); 0")
    return ctx, page


def test_connect_harrbor_hands_over_address_and_token(browser, app_server):
    ctx, page = devices_as(browser, app_server, HARRBOR_UA % "2.18.24-9")
    try:
        assert page.get_by_test_id("harrbor-actions").is_visible()
        page.get_by_test_id("harrbor-connect").click()
        page.wait_for_function("window.went.length === 1")
        url = page.evaluate("window.went[0]")
        import urllib.parse
        q = urllib.parse.parse_qs(url.split("?", 1)[1])
        assert url.startswith("harrbor:fotoscale?")
        assert q["address"] == [app_server.url] and q["token"] == [app_server.ctx.settings.get("capture_token")]
        page.get_by_test_id("harrbor-disconnect").click()
        assert page.evaluate("window.went[1]") == "harrbor:fotoscale?address="
        assert page.errors == []
    finally:
        ctx.close()


def test_connect_harrbor_after_new_token_uses_the_new_one(browser, app_server):
    ctx, page = devices_as(browser, app_server, HARRBOR_UA % "2.19.0-1")
    try:
        old = app_server.ctx.settings.get("capture_token")
        new = app_server.ctx.settings.new_token()
        assert new != old
        page.get_by_test_id("harrbor-connect").click()
        page.wait_for_function("window.went.length === 1")
        assert new in page.evaluate("window.went[0]") and old not in page.evaluate("window.went[0]")
    finally:
        ctx.close()


@pytest.mark.parametrize("ua,shown,says", [
    (HARRBOR_UA % "2.18.23-8", False, "too old"),
    (HARRBOR_UA % "2.18.3-2", False, "too old"),
    (HARRBOR_UA % "3.0.0-1", True, "confirm"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:150.0) Gecko/20100101 Firefox/150.0 Harrbor/2.18.24-9", False, "Android phone"),
    ("Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Mobile Safari/537.36", False, "Android phone"),
])
def test_harrbor_card_says_what_to_do(browser, app_server, ua, shown, says):
    ctx, page = devices_as(browser, app_server, ua)
    try:
        assert page.get_by_test_id("harrbor-actions").is_visible() is shown
        assert says in page.get_by_test_id("harrbor-msg").inner_text()
        assert page.errors == []
    finally:
        ctx.close()
