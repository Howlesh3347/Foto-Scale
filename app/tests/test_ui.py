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
    ids["queued"] = j.add(mode="upscale", filename="new.png")
    ids["waiting"] = j.add(mode="upscale_reduce", filename="waiting.png", state="waiting")
    j.update(ids["waiting"], orig_asset="a1", factor=6, width=10)
    ids["upscaling"] = j.add(mode="upscale", filename="in-gigapixel.png", state="upscaling")
    j.update(ids["upscaling"], orig_asset="a2", factor=6, note="Cloud render", width=10)
    ids["finished"] = j.add(mode="reduce", filename="done.png", state="finished", album_name="Artwork")
    ids["save"] = j.add(mode="save", filename="saved.jpg", state="finished")
    ids["failed"] = j.add(mode="upscale_reduce", filename="broken.png", state="failed")
    j.update(ids["failed"], error="Gigapixel did not take the picture", orig_asset="a3", factor=6, width=10)
    return ids


def view(page, name):
    page.click('[data-view="%s"]' % name)
    page.wait_for_function("n => window.FotoScale.state.status.view === n", arg=name)


def card(page, jid):
    return page.locator('[data-job="%d"]' % jid)


def steps(page, jid):
    out = {}
    for s in card(page, jid).locator(".fs-step").all():
        out[s.inner_text()] = s.get_attribute("class").split("is-")[1]
    return out


# -- what shows
def test_loads_clean_with_version(page):
    open_page(page)
    assert page.get_by_test_id("version").inner_text().startswith("v")
    assert page.errors == []


def test_tabs_switch(page):
    open_page(page)
    for tab in ("add", "settings", "devices", "queue"):
        page.click('[data-tab="%s"]' % tab)
        assert page.locator('[data-pane="%s"]' % tab).is_visible()
        assert page.locator(".fs-pane.is-on").count() == 1
    open_page(page, "#settings")
    assert page.locator('[data-pane="settings"]').is_visible()


def test_queue_cards_show_each_step(page):
    ids = seed(page.ctx_app)
    open_page(page)
    assert steps(page, ids["queued"]) == {"Saving": "now", "Upscale": "todo", "Finish": "todo"}
    assert steps(page, ids["waiting"]) == {"Saved": "done", "Waiting to upscale": "now", "Reduce size": "todo", "Finish": "todo"}
    assert steps(page, ids["upscaling"]) == {"Saved": "done", "Upscaling": "now", "Finish": "todo"}
    assert "Cloud render" in card(page, ids["upscaling"]).inner_text()
    assert card(page, ids["waiting"]).locator(".fs-pill", has_text="Upscale and reduce size").count() == 1
    view(page, "finished")
    assert steps(page, ids["finished"]) == {"Read": "done", "Reduced": "done", "Finished": "done"}
    assert steps(page, ids["save"]) == {"Saved": "done"}
    assert card(page, ids["finished"]).locator(".fs-pill", has_text="Artwork").count() == 1
    view(page, "failed")
    assert steps(page, ids["failed"]) == {"Saved": "done", "Not upscaled": "bad", "Reduce size": "todo", "Finish": "todo"}
    assert "did not take" in card(page, ids["failed"]).inner_text()


def test_only_the_current_step_pulses_and_never_jumps(page):
    ids = seed(page.ctx_app)
    open_page(page)
    pulse = lambda: page.evaluate("() => [...document.querySelectorAll('.fs-step')].filter(e => getComputedStyle(e).animationName !== 'none').map(e => e.textContent).sort()")
    assert pulse() == ["Saving", "Upscaling", "Waiting to upscale"]
    # Nothing new: the cards are not drawn again, so the pulse goes on.
    card(page, ids["waiting"]).evaluate("e => { e.same = true; }")
    page.evaluate("window.FotoScale.refresh()")
    page.wait_for_timeout(300)
    assert card(page, ids["waiting"]).evaluate("e => e.same") is True
    page.ctx_app.jobs.update(ids["waiting"], state="upscaled")
    page.evaluate("window.FotoScale.refresh()")
    page.wait_for_function("() => [...document.querySelectorAll('.fs-step')].some(e => e.textContent === 'Reducing size')")
    assert steps(page, ids["waiting"]) == {"Saved": "done", "Upscaled": "done", "Reducing size": "now", "Finish": "todo"}
    page.ctx_app.jobs.update(ids["waiting"], reduced_from_mb=88.94, reduced_mb=3)
    page.evaluate("window.FotoScale.refresh()")
    page.wait_for_function("() => [...document.querySelectorAll('.fs-step')].some(e => e.textContent === 'Finishing')")
    assert steps(page, ids["waiting"]) == {"Saved": "done", "Upscaled": "done", "Reduced from 88.9 MB to 3.0 MB": "done", "Finishing": "now"}
    page.evaluate("() => scrollTo(0, 0)")
    page.screenshot(path=os.path.join(SHOTS, "steps.png"), animations="disabled")
    page.ctx_app.settings.update({"paused": True})
    page.evaluate("window.FotoScale.refresh()")
    page.wait_for_function("() => document.querySelector('.fs-jobs').classList.contains('is-paused')")
    assert pulse() == [], "nothing is going on while it is paused"


def test_says_when_the_pc_is_needed(page):
    seed(page.ctx_app)
    open_page(page)
    assert "1 picture waits for Gigapixel" in page.get_by_test_id("banner").inner_text()
    page.ctx_app.pipeline.pc_seen = __import__("time").time()
    page.evaluate("window.FotoScale.refresh()")
    page.wait_for_function("() => document.querySelector('[data-testid=banner]').hidden")
    assert "ready" in page.get_by_test_id("pc-status").text_content()


def test_queue_cards_show_a_preview(page, tmp_path):
    """0.2.6: each card shows a small preview of its picture, enough to recognise it; none yet: a quiet placeholder."""
    ctx = page.ctx_app
    ids = seed(ctx)
    from fotoscale import imaging
    red = picture(tmp_path / "red.png", 900, 600)
    imaging.thumbnail(red, ctx.pipeline.thumb_path(ids["finished"]))
    imaging.thumbnail(red, ctx.pipeline.thumb_path(ids["queued"]))
    open_page(page)
    view(page, "finished")
    card = page.locator('[data-job="%d"]' % ids["finished"])
    img = card.locator("[data-testid=job-thumb] img")
    img.wait_for()
    page.wait_for_function("e => e.complete && e.naturalWidth > 0", arg=img.element_handle())
    box = card.locator("[data-testid=job-thumb]").bounding_box()
    empty = page.locator('[data-job="%d"] [data-testid=job-thumb]' % ids["save"]).bounding_box()
    assert (box["width"], box["height"]) == (empty["width"], empty["height"])
    assert img.evaluate("e => e.naturalWidth") == 480
    none = page.locator('[data-job="%d"] [data-testid=job-thumb]' % ids["save"])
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
    jid = ctx.jobs.add(mode="save", filename="ghost.png", state="finished", orig_asset="no-such-asset")
    open_page(page)
    view(page, "finished")
    thumb = page.locator('[data-job="%d"] [data-testid=job-thumb]' % jid)
    page.wait_for_function("t => !t.querySelector('img')", arg=thumb.element_handle(), timeout=5000)
    page.evaluate("window.FotoScale.refresh()")
    page.wait_for_timeout(500)
    assert thumb.locator("img").count() == 0                                # not asked again straight away


def test_counts(page):
    seed(page.ctx_app)
    open_page(page)
    c = {e.get_attribute("data-view"): e.locator("b").inner_text() for e in page.locator("[data-view]").all()}
    assert c == {"todo": "3", "finished": "2", "failed": "1"}
    assert page.get_by_test_id("counts").inner_text() == "1 waiting for Gigapixel, 1 in Gigapixel, 1 being saved or reduced"
    view(page, "failed")
    assert not page.get_by_test_id("counts").is_visible()


def test_the_two_at_work_and_those_behind_them(page):
    ids = [page.ctx_app.jobs.add(mode="upscale", filename="g%d.png" % i, state="upscaling", width=10) for i in range(4)]
    open_page(page)
    assert [steps(page, i) for i in ids] == [{"Saved": "done", "Upscaling": "now", "Finish": "todo"}] * 2 + [
        {"Saved": "done", "In Gigapixel's queue": "next", "Finish": "todo"}] * 2
    assert [j["id"] for j in __import__("requests").get(page.base + "/api/pc").json()["taken"]] == ids


@pytest.mark.parametrize("w,h", [(300, 900), (900, 300), (400, 600), (600, 400), (500, 500)])
@pytest.mark.parametrize("wide", [1280, 390])
def test_the_whole_picture_is_in_the_thumbnail(page, tmp_path, w, h, wide):
    from fotoscale import imaging
    from PIL import Image
    ctx = page.ctx_app
    jid = ctx.jobs.add(mode="save", filename="a.png", state="finished", width=w, height=h)
    Image.new("RGB", (w, h), (200, 80, 80)).save(tmp_path / "a.png")
    imaging.thumbnail(str(tmp_path / "a.png"), ctx.pipeline.thumb_path(jid))
    page.set_viewport_size({"width": wide, "height": 900})
    open_page(page)
    page.get_by_role("tab", name="Finished").click()
    img = page.locator('[data-job="%d"] [data-testid=job-thumb] img' % jid)
    img.wait_for()
    page.wait_for_function("i => i.naturalWidth > 0", arg=img.element_handle())
    b, box = img.bounding_box(), page.locator('[data-job="%d"] [data-testid=job-thumb]' % jid).bounding_box()
    assert abs(b["width"] / b["height"] - w / h) < .06, b
    assert b["width"] <= box["width"] + .5 and b["height"] <= box["height"] + .5
    assert max(b["width"] / box["width"], b["height"] / box["height"]) > .95, "as large as fits"


def test_pages_of_the_queue(page):
    """What is worked on first, then the rest in the order Gigapixel gets it, a page at a time."""
    ctx = page.ctx_app
    ids = [ctx.jobs.add(mode="upscale", filename="p%03d.png" % i, state="waiting", width=10) for i in range(23)]
    ctx.jobs.update(ids[4], state="upscaling")
    ctx.settings.update({"per_page": 5})
    open_page(page)
    shown = lambda: [int(e.get_attribute("data-job")) for e in page.locator("[data-job]").all()]
    assert shown() == [ids[4], ids[0], ids[1], ids[2], ids[3]]
    top, bottom = page.get_by_test_id("pages-top"), page.get_by_test_id("pages-bottom")
    for nav in (top, bottom):
        assert nav.locator("[data-page]").all_inner_texts() == ["1", "2", "3", "5"]
        assert nav.get_by_label("Previous page").is_disabled()
    bottom.locator('[data-page="5"]').click()
    page.wait_for_function("() => window.FotoScale.state.status.page === 5")
    assert shown() == ids[20:] and page.evaluate("scrollY") == 0 and bottom.get_by_label("Next page").is_disabled()
    top.get_by_label("Previous page").click()
    page.wait_for_function("() => window.FotoScale.state.status.page === 4")
    assert shown() == ids[15:20]
    # The page went away meanwhile: the last one there is.
    for i in ids[5:]:
        ctx.jobs.update(i, state="finished")
    page.evaluate("window.FotoScale.refresh()")
    page.wait_for_function("() => window.FotoScale.state.status.pages === 1")
    assert not top.is_visible() and len(shown()) == 5
    view(page, "finished")
    assert shown() == ids[:17:-1]
    for w, name in ((1280, "desktop"), (390, "phone")):
        page.set_viewport_size({"width": w, "height": 900})
        assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
        page.evaluate("scrollTo(0, 0)")
        page.screenshot(path=os.path.join(SHOTS, "pages-%s.png" % name))
    assert page.errors == []


def test_buttons_on_cards(page):
    ids = seed(page.ctx_app)
    page.ctx_app.jobs.update(ids["failed"], orig_asset=None)        # failed before reaching Immich: retry starts over
    open_page(page)
    # Gigapixel has it: Harrbor on the PC sees that it is gone, and cancels it there.
    card(page, ids["upscaling"]).locator('[data-action="remove"]').click()
    page.wait_for_function("() => !document.querySelector('[data-job=\"%d\"]')" % ids["upscaling"])
    view(page, "failed")
    assert card(page, ids["failed"]).locator('[data-action="retry"]').count() == 1
    card(page, ids["failed"]).locator('[data-action="retry"]').click()
    page.wait_for_function("() => !document.querySelector('[data-job=\"%d\"].is-failed')" % ids["failed"])
    assert page.ctx_app.jobs.get(ids["failed"])["state"] != "failed"
    view(page, "finished")
    assert card(page, ids["finished"]).locator('[data-action="retry"]').count() == 0
    card(page, ids["save"]).locator('[data-action="remove"]').click()
    page.wait_for_function("() => !document.querySelector('[data-job=\"%d\"]')" % ids["save"])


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
    page.get_by_test_id("mode").select_option("save")
    page.get_by_test_id("album").select_option(label="Wallpapers")
    page.get_by_test_id("add-go").click()
    page.wait_for_function("() => /Added 1/.test(document.querySelector('[data-testid=add-msg]').textContent)")
    job = page.ctx_app.jobs.list()[0]
    assert (job["filename"], job["mode"], job["album_name"]) == ("Mine.png", "save", "Wallpapers")


def test_add_needs_something(page):
    open_page(page, "#add")
    page.get_by_test_id("add-go").click()
    assert "Choose a picture" in page.get_by_test_id("add-msg").inner_text()


# -- settings
def test_settings_show_and_save(page):
    open_page(page, "#settings")
    assert page.get_by_test_id("model").input_value() == "Wonder 4" and page.get_by_test_id("factor").input_value() == "6"
    assert page.get_by_test_id("output-format").input_value() == "webp"
    assert page.get_by_test_id("webp-q").input_value() == "90"
    assert page.get_by_test_id("immich-key").input_value().startswith("•")
    page.get_by_test_id("factor").select_option("4")
    assert page.get_by_test_id("megapixels").input_value() == "100"
    page.get_by_test_id("megapixels").fill("80")
    page.get_by_test_id("webp-q").fill("85")
    assert (page.get_by_test_id("per-page").input_value(), page.get_by_test_id("remind").input_value()) == ("50", "3")
    page.get_by_test_id("per-page").fill("20")
    page.get_by_test_id("remind").select_option("0")
    page.get_by_test_id("save").click()
    page.wait_for_function("() => document.querySelector('[data-testid=save-msg]').textContent === 'Saved.'")
    s = page.ctx_app.settings.get()
    assert (s["upscale_factor"], s["max_megapixels"]) == (4, 80) and (s["per_page"], s["remind_hours"]) == (20, 0) and s["webp_quality"] == 85 and s["immich_key"] == "test-immich-key"


def test_sharing_from_the_phone_is_set_here(page):
    open_page(page, "#settings")
    album, mode = page.get_by_test_id("share-album"), page.get_by_test_id("share-mode")
    assert (mode.input_value(), album.input_value()) == ("save", "last")
    mode.select_option("upscale")
    album.select_option(label="Wallpapers")
    page.get_by_test_id("save").click()
    page.wait_for_function("() => document.querySelector('[data-testid=save-msg]').textContent === 'Saved.'")
    open_page(page, "#settings")
    assert (mode.input_value(), album.input_value()) == ("upscale", "alb-2")
    page.get_by_test_id("share-ask").check()
    assert not page.get_by_test_id("share-direct").is_visible()
    page.get_by_test_id("save").click()
    page.wait_for_function("() => document.querySelector('[data-testid=save-msg]').textContent === 'Saved.'")
    assert page.ctx_app.settings.get("share_ask") is True and not page.errors


def test_the_chosen_album_survives_saving_while_immich_is_away(page, immich):
    page.ctx_app.settings.update({"share_album": "alb-2"})
    immich.fail_next.update({"/api/albums": 500, "/api/tags": 500})
    open_page(page, "#settings")
    page.get_by_test_id("save").click()
    page.wait_for_function("() => document.querySelector('[data-testid=save-msg]').textContent === 'Saved.'")
    assert page.ctx_app.settings.get("share_album") == "alb-2"


def test_album_tags_are_added_and_removed(page, immich):
    open_page(page, "#settings")
    rows = page.get_by_test_id("album-tags").locator(".fs-item")
    assert rows.count() == 0 and page.get_by_test_id("tag-mode").input_value() == "upscale_reduce"
    page.get_by_test_id("tag-album").select_option(label="Wallpapers")
    page.get_by_test_id("tag-add").click()
    rows.first.wait_for()
    assert rows.locator(".fs-item-name").all_inner_texts() == ["Upscale and reduce size \u2192 Wallpapers"]
    assert "Foto Scale/Upscale and reduce size/Wallpapers" in immich.tags.values()
    for w, name in ((1280, "desktop"), (390, "phone")):
        page.set_viewport_size({"width": w, "height": 900})
        assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=os.path.join(SHOTS, "settings-%s.png" % name), full_page=True)
    rows.first.get_by_role("button").click()
    page.wait_for_function("() => !document.querySelector('.fs-item')")
    assert "Foto Scale/Upscale and reduce size/Wallpapers" not in immich.tags.values() and not page.errors


def test_settings_error_is_shown(page):
    open_page(page, "#settings")
    page.get_by_test_id("tag-root").fill(" ")
    page.get_by_test_id("save").click()
    page.wait_for_function("() => document.querySelector('[data-testid=save-msg]').classList.contains('is-bad')")
    assert page.ctx_app.settings.get("tag_root") == "Foto Scale"


def test_immich_test_button(page):
    open_page(page, "#settings")
    page.get_by_test_id("immich-test").click()
    page.wait_for_function("() => /Connected/.test(document.querySelector('[data-testid=immich-msg]').textContent)")
    assert "2 albums" in page.get_by_test_id("immich-msg").inner_text()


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
@pytest.mark.parametrize("tab", ["queue", "add", "settings", "devices"])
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


@pytest.fixture
def browser_type_page_firefox_ua(browser, app_server):
    """The Devices tab as desktop Firefox sees it (its user agent), in this file's browser."""
    ctx = browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:150.0) Gecko/20100101 Firefox/150.0")
    page = ctx.new_page()
    page.goto(app_server.url + "/#devices")
    page.wait_for_selector("body[data-ready='1']")
    yield page
    ctx.close()
