"""The real Topaz driver (a real Chromium) against the Topaz stand-in, laid out like the real page."""

import os
import random
import time

import pytest
from PIL import Image

from fotoscale.topaz import NotSignedIn, TopazDriver, TopazError
from tests.conftest import BROWSER, picture


@pytest.fixture
def driver(topaz_site, data_dir):
    d = TopazDriver(data_dir, topaz_site.url, delay=(0.1, 0.15), headless=True, browser_path=BROWSER,
                    rng=random.Random(7))
    yield d
    d.stop()


def wait_done(driver, run, limit=20):
    for _ in range(limit):
        st = driver.check(run)
        if st["state"] == "done":
            return st
        time.sleep(0.4)
    raise AssertionError("run never finished")


def test_signed_in(driver, topaz_site):
    assert driver.signed_in() is True
    topaz_site.signed_in = False
    assert driver.signed_in() is False


def test_tools_shown_to_visitors_are_not_a_sign_in(driver, topaz_site, tmp_path):
    """Topaz shows New, Upload and every model without a sign-in: that was read as signed in (0.3.1)."""
    topaz_site.guest = True
    assert driver.signed_in() is False
    with pytest.raises(NotSignedIn):
        driver.models()
    with pytest.raises(NotSignedIn):
        driver.submit(picture(tmp_path / "a.png", 300, 200), 2, "Wonder", "Wonder 4")
    topaz_site.guest = False
    assert driver.signed_in() is True


def test_one_picture_one_run(driver, topaz_site, tmp_path):
    src = picture(tmp_path / "down.png", 400, 250)
    run = driver.submit(src, 4, "Wonder", "Wonder 4")
    assert "/run/" in run
    r = list(topaz_site.runs.values())[0]
    assert (r["family"], r["model"], r["scale"], r["size"]) == ("Wonder", "Wonder 4", 4, (400, 250))
    assert driver.check(run)["state"] in ("processing", "done")
    wait_done(driver, run)
    out = driver.download(run, str(tmp_path))
    with Image.open(out) as im:
        assert im.size == (1600, 1000)


def test_download_never_uses_the_browsers_downloader(driver, topaz_site, tmp_path):
    """0.2.5: on the server Chromium crashed (signal 11) a moment after any download started, closing the browser
    (TargetClosedError on Download.save_as, 4 Dec 2026). The picture is now taken over from Topaz's file address and
    written by Foto Scale; the browser must not start a download of its own."""
    run = driver.submit(picture(tmp_path / "w.png", 320, 200), 2, "Wonder", "Wonder 4")
    wait_done(driver, run)
    out = driver.download(run, str(tmp_path))
    # the browser's own attempt (if it starts one) is turned down; Foto Scale fetched the picture, signed in
    assert topaz_site.file_requests in (1, 2) and topaz_site.file_cookie is True
    first = topaz_site.file_requests
    assert os.path.basename(out) == "topaz-w-Wonder_4-2x.png" and not os.path.exists(out + ".part")
    with Image.open(out) as im:
        assert im.size == (640, 400)
    assert driver.page.url == run and not driver.page.is_closed()       # still on the run's page, browser alive
    out2 = driver.download(run, str(tmp_path))                            # and it works again on the same page
    assert os.path.getsize(out2) == os.path.getsize(out) and topaz_site.file_requests == 2 * first


def test_download_refused_by_topaz_is_an_error(driver, topaz_site, tmp_path):
    run = driver.submit(picture(tmp_path / "w.png", 200, 120), 2, "Wonder", "Wonder 4")
    wait_done(driver, run)
    topaz_site.file_status = 403
    with pytest.raises(TopazError, match="403"):
        driver.download(run, str(tmp_path))
    assert not any(f.startswith("topaz-") for f in os.listdir(tmp_path))
    topaz_site.file_status = 200
    assert os.path.exists(driver.download(run, str(tmp_path)))           # the next try works


def test_download_that_never_comes_times_out(driver, topaz_site, tmp_path):
    run = driver.submit(picture(tmp_path / "w.png", 200, 120), 2, "Wonder", "Wonder 4")
    wait_done(driver, run)
    driver.page.goto(run)
    driver.page.evaluate("document.getElementById('dl').onclick = () => {}")      # the button does nothing
    driver.page.evaluate("document.getElementById('dla').onclick = () => {}")
    t0 = time.time()
    with pytest.raises(TopazError, match="did not offer the picture"):
        driver.download(run, str(tmp_path), wait=3)
    assert time.time() - t0 < 15


def test_other_model_version_and_scale(driver, topaz_site, tmp_path):
    driver.submit(picture(tmp_path / "a.png", 300, 200), 6, "Standard Upscaler", "High Fidelity V2")
    r = list(topaz_site.runs.values())[0]
    assert (r["family"], r["model"], r["scale"]) == ("Standard Upscaler", "High Fidelity V2", 6)


def test_scale_chip_updates_late(driver, topaz_site, tmp_path):
    """The real page shows the new scale a moment after the click (seen 4 Dec 2026); the run must still be 2x."""
    topaz_site.scale_lag = 1200
    driver.submit(picture(tmp_path / "a.png", 300, 200), 2, "Wonder", "Wonder 4")
    assert list(topaz_site.runs.values())[0]["scale"] == 2


def test_missed_scale_pick_is_tried_again(driver, topaz_site, tmp_path):
    """On the real page a click made while the scale list slid in did nothing (4 Dec 2026): one more try."""
    topaz_site.scale_miss = 1
    driver.submit(picture(tmp_path / "a.png", 300, 200), 4, "Wonder", "Wonder 4")
    assert list(topaz_site.runs.values())[0]["scale"] == 4


def test_scale_that_does_not_stick_stops_the_run(driver, topaz_site, tmp_path):
    topaz_site.scale_stuck = True
    with pytest.raises(TopazError, match="scale did not change"):
        driver.submit(picture(tmp_path / "a.png", 300, 200), 4, "Wonder", "Wonder 4")
    assert topaz_site.runs == {}


def test_model_without_versions(driver, topaz_site, tmp_path):
    """Bloom 2 on the real page has no version chip (creativity settings sit there instead)."""
    driver.submit(picture(tmp_path / "a.png", 300, 200), 4, "Bloom 2", "Bloom 2")
    r = list(topaz_site.runs.values())[0]
    assert (r["family"], r["model"], r["scale"]) == ("Bloom 2", "Bloom 2", 4)


def test_asking_a_version_of_a_model_without_versions_is_a_clear_error(driver, tmp_path):
    with pytest.raises(TopazError) as e:
        driver.submit(picture(tmp_path / "a.png", 300, 200), 2, "Bloom 2", "Bloom 1")
    assert "no versions" in str(e.value)


def test_wonder_versions(driver, topaz_site, tmp_path):
    for i, v in enumerate(["Wonder 3.5", "Wonder 3"]):
        driver.submit(picture(tmp_path / ("w%d.png" % i), 300, 200), 2, "Wonder", v)
    assert [r["model"] for r in topaz_site.runs.values()] == ["Wonder 3.5", "Wonder 3"]


def test_model_under_more(driver, topaz_site, tmp_path):
    driver.submit(picture(tmp_path / "a.png", 300, 200), 2, "Super Focus v3", "Super Focus v2")
    driver.submit(picture(tmp_path / "b.png", 300, 200), 2, "Autopilot", "Autopilot")
    runs = list(topaz_site.runs.values())
    assert [(r["family"], r["model"]) for r in runs] == [("Super Focus v3", "Super Focus v2"), ("Autopilot", "Autopilot")]


def test_unknown_model_is_a_clear_error(driver, tmp_path):
    with pytest.raises(TopazError) as e:
        driver.submit(picture(tmp_path / "a.png", 300, 200), 2, "Wonder", "Wonder 9")
    assert "Wonder 9" in str(e.value)


def test_reads_models_from_page(driver):
    """0.2.3: what the real page has (found when "Read models from Topaz" saved Wonder: [Wonder])."""
    m = driver.models()
    assert m["Wonder"] == ["Wonder 4", "Wonder 3.5", "Wonder 3"]                  # the list's rows are not buttons
    assert m["Bloom 2"] == ["Bloom 2"]                                            # no version chip
    assert m["Standard Upscaler"] == ["Standard V2", "High Fidelity V2"]
    assert m["Super Focus v3"] == ["Super Focus v3", "Super Focus v2"]           # under More
    assert m["Autopilot"] == ["Autopilot"] and m["Unblur"] == ["Unblur"]
    assert "More" not in m and not any(k.endswith("K") or "Does something" in k for k in m)   # not descriptions or counts
    assert list(m)[:5] == ["Wonder", "Bloom 2", "Standard Upscaler", "Denoise Max", "Photo Restoration"]


def test_reads_models_without_more(driver):
    assert "Autopilot" not in driver.models(include_more=False)


def test_more_menu_names():
    from fotoscale.topaz import TopazDriver
    text = "Creative Upscaler\nAI Creative Upscaling\n224.2K\nAutopilot\nAuto enhance images\n222.9K\nUnblur\nFix image blur\n79.4K"
    assert TopazDriver._entry_names(text) == ["Creative Upscaler", "Autopilot", "Unblur"]
    assert TopazDriver._entry_names("Super Focus v3\n68.4K") == ["Super Focus v3"]
    assert TopazDriver._entry_names("") == []


def test_signed_out_is_reported(driver, topaz_site, tmp_path):
    topaz_site.signed_in = False
    with pytest.raises(NotSignedIn):
        driver.submit(picture(tmp_path / "a.png", 300, 200), 2, "Wonder", "Wonder 4")


def test_acts_like_a_person(driver, topaz_site, tmp_path):
    """Every click is a real (trusted) mouse click inside the button, reached by a mouse movement,
    with pauses between steps: no instant, script-made clicks."""
    driver.submit(picture(tmp_path / "a.png", 300, 200), 4, "Standard Upscaler", "High Fidelity V2")
    time.sleep(0.5)
    # the page itself opens the file picker with a script click on its hidden <input>: that one is the page's, not ours
    clicks = [c for c in topaz_site.clicks if c.get("tag") != "INPUT"]
    assert len(clicks) >= 5
    assert all(c["trusted"] for c in clicks)
    assert all(c["inside"] for c in clicks)
    assert all(c["moves"] >= 10 for c in clicks), [c["moves"] for c in clicks]
    gaps = [b["at"] - a["at"] for a, b in zip(clicks, clicks[1:])]
    assert min(gaps) >= 100                                   # at least the shortest pause (ms)
    assert len(set(round(g, -1) for g in gaps)) > 1           # and not a fixed rhythm


# -- 0.1.4: the browser view opens the browser; reconnecting never reloads what is on screen
def test_show_opens_topaz_once(driver, topaz_site):
    assert driver.show() is True
    assert driver.page.url.rstrip("/") == topaz_site.url.rstrip("/")


def test_show_again_keeps_the_page_as_it_is(driver, topaz_site):
    driver.show()
    driver.page.evaluate("() => { window.__halfTyped = 'me@example.com'; }")   # gone if the page were reloaded
    assert driver.show() is False
    assert driver.page.evaluate("() => window.__halfTyped") == "me@example.com"


def test_show_reopens_a_closed_tab(driver, topaz_site):
    driver.show()
    driver.page.close()
    assert driver.show() is True
    assert not driver.page.is_closed() and driver.page.url.rstrip("/") == topaz_site.url.rstrip("/")


def test_show_reopens_a_closed_window(driver, topaz_site):
    driver.show()
    driver.ctx.close()                     # the whole browser window closed in the view
    assert driver.show() is True
    assert driver.page.url.rstrip("/") == topaz_site.url.rstrip("/")


# -- 0.1.6: what the real page does (found on the first real run, 4 Dec 2026)
def test_attached_text_with_a_line_break(driver, topaz_site, tmp_path):
    """The real page writes "1\\n         image attached"; the driver used to wait for it for two minutes, then fail."""
    run = driver.submit(picture(tmp_path / "a.png", 300, 200), 2, "Wonder", "Wonder 4")
    assert "/run/" in run and len(topaz_site.runs) == 1


def test_proceeds_past_the_credit_estimate_question(driver, topaz_site, tmp_path):
    topaz_site.ask_estimate = True
    run = driver.submit(picture(tmp_path / "a.png", 300, 200), 4, "Wonder", "Wonder 4")
    assert "/run/" in run and len(topaz_site.runs) == 1


def test_send_button_found_without_its_testid(driver, topaz_site, tmp_path):
    topaz_site.testid = False                  # if Topaz drops the marker, the button after "ctrl + enter" still works
    run = driver.submit(picture(tmp_path / "a.png", 300, 200), 2, "Wonder", "Wonder 4")
    assert "/run/" in run and len(topaz_site.runs) == 1
