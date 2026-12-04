"""The whole job flow against the Immich stand-in, with a quick in-memory Topaz (the real browser driver is tested
against the Topaz stand-in in test_topaz_browser.py)."""

import os
import time

import pytest
from PIL import Image

from fotoscale import pipeline as pl
from fotoscale.topaz import NotSignedIn, TopazError
from tests.conftest import make_ctx, picture

ROOT = "Foto Scale/"


class QuickTopaz:
    """Behaves like TopazDriver: submit -> processing for `polls` checks -> done -> download (picture x factor)."""

    url = "https://topaz.test/"

    def __init__(self, polls=1, fail=None, signed_in=True):
        self.polls, self.fail, self.ok = polls, fail, signed_in
        self.visited = []
        self.runs, self.submitted, self.stopped = {}, [], False

    def start(self):
        pass

    def _goto(self, url):
        self.visited.append(url)
        self.on = url

    def show(self):
        if getattr(self, "on", None):
            return False
        self._goto(self.url)
        return True

    def submit(self, path, factor, family, model):
        if not self.ok:
            raise NotSignedIn("not signed in")
        if self.fail == "submit":
            raise TopazError("upload button not found")
        rid = "run-%d" % (len(self.runs) + 1)
        self.runs[rid] = {"path": path, "factor": factor, "left": self.polls, "model": model, "family": family}
        self.submitted.append((os.path.basename(path), factor, family, model))
        return "https://topaz.test/run/" + rid

    def check(self, url):
        r = self.runs[url.rsplit("/", 1)[1]]
        if self.fail == "run":
            return {"state": "failed", "percent": None}
        if r["left"] > 0:
            r["left"] -= 1
            return {"state": "processing", "percent": 40}
        return {"state": "done", "percent": 100}

    def download(self, url, dst_dir):
        r = self.runs[url.rsplit("/", 1)[1]]
        out = os.path.join(dst_dir, "topaz-out.png")
        with Image.open(r["path"]) as im:
            im.resize((im.width * r["factor"], im.height * r["factor"]), Image.BICUBIC).save(out)
        return out

    def signed_in(self):
        return self.ok

    def models(self):
        return {"Wonder": ["Wonder 4", "Wonder 3.5"], "Bloom 2": ["Bloom 2"]}

    def stop(self):
        self.stopped = True


def run_until(ctx, jid, state, limit=40):
    for _ in range(limit):
        ctx.pipeline.tick()
        j = ctx.jobs.get(jid)
        if j["state"] == state:
            return j
        time.sleep(0.02)
    raise AssertionError("job stuck in %s (%s)" % (j["state"], j.get("error")))


def add_file(ctx, path, mode="process", album=None, name=None):
    jid = ctx.jobs.add(mode=mode, album_id=album, album_name="Artwork" if album else "", filename=name or os.path.basename(path))
    d = ctx.pipeline.dir_for({"id": jid})
    with open(path, "rb") as s, open(os.path.join(d, "original"), "wb") as o:
        o.write(s.read())
    return jid


@pytest.fixture
def quick(ctx):
    t = QuickTopaz()
    ctx.pipeline.topaz_factory = lambda s: t
    return t


# -- send
def test_send_goes_to_library_and_is_finished(ctx, immich, tmp_path):
    jid = add_file(ctx, picture(tmp_path / "Albion.png", 400, 300), mode="send")
    j = run_until(ctx, jid, "finished")
    a = immich.assets[j["orig_asset"]]
    assert a["name"] == "Albion.png"
    assert immich.tag_names(j["orig_asset"]) == [ROOT + "Finished"]
    assert not os.path.exists(os.path.join(ctx.pipeline.work, str(jid)))     # work files cleaned up


def test_send_to_album(ctx, immich, tmp_path):
    jid = add_file(ctx, picture(tmp_path / "x.jpg", 300, 200), mode="send", album="alb-1")
    j = run_until(ctx, jid, "finished")
    assert j["orig_asset"] in immich.albums["alb-1"]["assets"]


# -- process
def test_process_full_flow(ctx, immich, quick, tmp_path):
    jid = add_file(ctx, picture(tmp_path / "Amagi(CV)Summer.png", 2048, 1317), album="alb-2")
    seen = []
    real = ctx.pipeline.set_tag

    def spy(im, job, asset, new, old=None):
        real(im, job, asset, new, old)
        seen.append((asset, tuple(immich.tag_names(asset))))
    ctx.pipeline.set_tag = spy
    j = run_until(ctx, jid, "finished")
    orig = j["orig_asset"]
    # the original's tag moved Downloaded -> Downscaled -> Upscaled, one at a time
    assert [t for a, t in seen if a == orig] == [(ROOT + "Downloaded",), (ROOT + "Downscaled",), (ROOT + "Upscaled",)]
    # the finished picture: WebP, ~31 MP, in the album, tagged Finished, stacked on top of the original
    fin = immich.assets[j["final_asset"]]
    assert fin["name"] == "Amagi(CV)Summer-Upscaled.webp"
    import io
    with Image.open(io.BytesIO(fin["data"])) as im:
        assert im.format == "WEBP" and 30.0 <= im.width * im.height / 1e6 <= 32.0
    assert immich.tag_names(j["final_asset"]) == [ROOT + "Finished"]
    assert immich.tag_names(j["orig_asset"]) == []
    assert immich.stacks == [[j["final_asset"], j["orig_asset"]]]
    assert {j["orig_asset"], j["final_asset"]} <= immich.albums["alb-2"]["assets"]
    assert fin["created"] == immich.assets[j["orig_asset"]]["created"]       # same date, sits beside it
    # one Topaz run for this picture, with its own scale, Wonder 4 by default
    assert quick.submitted == [("downscaled.png", 4, "Wonder", "Wonder 4")]


def test_large_picture_skips_topaz(ctx, immich, quick, tmp_path):
    jid = add_file(ctx, picture(tmp_path / "Big.jpg", 7000, 4500))
    j = run_until(ctx, jid, "finished")
    assert quick.submitted == [] and j["skip_topaz"] == 1
    assert immich.assets[j["final_asset"]]["name"] == "Big-Optimized.webp"
    assert immich.stacks == [[j["final_asset"], j["orig_asset"]]]


def test_each_picture_gets_its_own_scale(ctx, quick, tmp_path):
    a = add_file(ctx, picture(tmp_path / "small.png", 1000, 800))      # 0.8 MP -> 6x
    b = add_file(ctx, picture(tmp_path / "mid.png", 3000, 2000))       # 6 MP  -> 4x
    c = add_file(ctx, picture(tmp_path / "big.png", 4000, 3000))       # 12 MP -> 2x
    for j in (a, b, c):
        run_until(ctx, j, "finished", 80)
    assert sorted(f for _, f, _, _ in quick.submitted) == [2, 4, 6]


def test_in_flight_limit_and_downloads_as_they_finish(ctx, quick, tmp_path):
    quick.polls = 3
    ctx.settings.update({"max_in_flight": 1})
    a = add_file(ctx, picture(tmp_path / "a.png", 1500, 1000))
    b = add_file(ctx, picture(tmp_path / "b.png", 1600, 1000))
    for _ in range(4):
        ctx.pipeline.tick()
    states = {ctx.jobs.get(a)["state"], ctx.jobs.get(b)["state"]}
    assert states == {"upscaling", "downscaled"}                       # only one in Topaz at a time
    run_until(ctx, a, "finished", 60)
    run_until(ctx, b, "finished", 60)


def test_model_setting_is_used(ctx, quick, tmp_path):
    ctx.settings.update({"topaz_family": "Bloom 2", "topaz_model": "Bloom 2"})
    run_until(ctx, add_file(ctx, picture(tmp_path / "a.png", 1500, 1000)), "finished")
    assert quick.submitted[0][2:] == ("Bloom 2", "Bloom 2")


def test_no_stack_when_turned_off(ctx, immich, quick, tmp_path):
    ctx.settings.update({"stack_original": False})
    run_until(ctx, add_file(ctx, picture(tmp_path / "a.png", 1500, 1000)), "finished")
    assert immich.stacks == []


def test_match_format_keeps_jpg(ctx, immich, quick, tmp_path):
    ctx.settings.update({"output_format": "match"})
    j = run_until(ctx, add_file(ctx, picture(tmp_path / "photo.jpg", 1500, 1000)), "finished")
    assert immich.assets[j["final_asset"]]["name"] == "photo-Upscaled.jpg"


# -- problems
def test_topaz_problem_retries_then_fails_with_tag(ctx, immich, quick, tmp_path):
    quick.fail = "submit"
    jid = add_file(ctx, picture(tmp_path / "a.png", 1500, 1000))
    run_until(ctx, jid, "downscaled")
    for i in range(4):
        ctx.jobs.update(jid, next_try=0)
        ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["state"] == "failed" and "upload button" in j["error"]
    assert immich.tag_names(j["orig_asset"]) == [ROOT + "Failed"]


def test_failed_run_is_retried(ctx, quick, tmp_path):
    quick.fail = "run"
    jid = add_file(ctx, picture(tmp_path / "a.png", 1500, 1000))
    run_until(ctx, jid, "upscaling")
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["attempts"] == 1 and j["next_try"] > time.time()


def test_not_signed_in_waits_without_using_retries(ctx, tmp_path):
    t = QuickTopaz(signed_in=False)
    ctx.pipeline.topaz_factory = lambda s: t
    jid = add_file(ctx, picture(tmp_path / "a.png", 1500, 1000))
    run_until(ctx, jid, "downscaled")
    for _ in range(3):
        ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["state"] == "downscaled" and j["attempts"] == 0 and "sign-in" in j["note"]
    assert ctx.pipeline.topaz_state["signed_in"] is False
    t.ok = True
    run_until(ctx, jid, "finished")


def test_immich_down_is_retried(ctx, immich, tmp_path):
    immich.fail_next["/api/assets"] = 503
    jid = add_file(ctx, picture(tmp_path / "a.png", 300, 200), mode="send")
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["state"] == "queued" and j["attempts"] == 1 and "503" in j["error"]
    ctx.jobs.update(jid, next_try=0)
    run_until(ctx, jid, "finished")


def test_paused_does_nothing(ctx, tmp_path):
    ctx.settings.update({"paused": True})
    jid = add_file(ctx, picture(tmp_path / "a.png", 300, 200), mode="send")
    assert ctx.pipeline.tick() is False and ctx.jobs.get(jid)["state"] == "queued"


def test_unexpected_error_does_not_stop_the_worker(ctx, monkeypatch, tmp_path):
    a = add_file(ctx, picture(tmp_path / "a.png", 300, 200), mode="send")
    b = add_file(ctx, picture(tmp_path / "b.png", 310, 200), mode="send")
    real = pl.imaging.probe
    calls = {"n": 0}

    def flaky(p):
        calls["n"] += 1
        if calls["n"] == 1:
            raise KeyError("boom")
        return real(p)
    monkeypatch.setattr(pl.imaging, "probe", flaky)
    ctx.pipeline.tick()
    assert ctx.jobs.get(a)["attempts"] == 1 and ctx.jobs.get(b)["state"] == "finished"


def test_topaz_browser_restarted_after_error(ctx, quick, tmp_path):
    quick.fail = "submit"
    jid = add_file(ctx, picture(tmp_path / "a.png", 1500, 1000))
    run_until(ctx, jid, "downscaled")
    ctx.pipeline.tick()
    assert quick.stopped and ctx.pipeline.topaz is None


def test_closed_browser_is_started_afresh_and_the_picture_still_arrives(ctx, immich, tmp_path):
    """0.2.5 (seen on the real server, 4 Dec 2026): Chromium crashed while downloading, Playwright raised
    TargetClosedError (not a TopazError), and every retry reused the dead browser ("Retrying: TargetClosedError:
    Mouse.move ..."). Now the browser is started afresh and the retry finishes the picture."""
    class TargetClosedError(Exception):
        pass
    made = []

    def factory(s):
        t = QuickTopaz()
        if not made:                                   # the first browser dies while downloading
            t.runs = shared_runs
            real = t.download

            def dead(url, dst):
                t.dead = True
                raise TargetClosedError("Download.save_as: Target page, context or browser has been closed")
            t.download = dead
            t._real = real
        else:
            t.runs = shared_runs                       # Topaz still has the finished run
        made.append(t)
        return t
    shared_runs = {}
    ctx.pipeline.topaz_factory = factory
    jid = add_file(ctx, picture(tmp_path / "a.png", 1500, 1000))
    run_until(ctx, jid, "upscaling")
    for _ in range(3):
        ctx.pipeline.tick()
        if ctx.jobs.get(jid)["attempts"]:
            break
    j = ctx.jobs.get(jid)
    assert j["state"] == "upscaling" and j["attempts"] == 1 and "TargetClosedError" in j["error"]
    assert made[0].stopped and ctx.pipeline.topaz is None            # the dead browser is let go
    ctx.jobs.update(jid, next_try=0)
    run_until(ctx, jid, "finished")
    assert len(made) == 2                                              # a fresh browser did the retry


def test_open_signin_shows_topaz(ctx, quick):
    ctx.pipeline.command("open_signin")
    ctx.pipeline.tick()
    assert quick.visited == ["https://topaz.test/"]


def test_open_signin_twice_does_not_reload(ctx, quick):
    # 0.1.4: the view reconnecting asks again; a sign-in in progress must not be thrown away
    for _ in range(3):
        ctx.pipeline.command("open_signin")
        ctx.pipeline.tick()
    assert quick.visited == ["https://topaz.test/"]


def test_commands_run_in_worker(ctx, quick):
    ctx.pipeline.command("refresh_models")
    ctx.pipeline.command("signin_check")
    ctx.pipeline.tick()
    assert ctx.settings.get("topaz_models") == {"Wonder": ["Wonder 4", "Wonder 3.5"], "Bloom 2": ["Bloom 2"]}
    assert ctx.pipeline.topaz_state["signed_in"] is True
    assert ctx.pipeline.topaz_state["reading"] is False and ctx.pipeline.topaz_state["models_read"] > 0   # 0.2.3


# -- links from X and Pixiv
@pytest.mark.parametrize("url,want", [
    ("https://pbs.twimg.com/media/GxAbC.jpg:large", "https://pbs.twimg.com/media/GxAbC?format=jpg&name=orig"),
    ("https://pbs.twimg.com/media/GxAbC?format=png&name=small", "https://pbs.twimg.com/media/GxAbC?format=png&name=orig"),
    ("https://i.pximg.net/img-master/img/2026/06/25/18/34/18/12345_p1_master1200.jpg",
     "https://i.pximg.net/img-original/img/2026/06/25/18/34/18/12345_p1.jpg"),
    ("https://i.pximg.net/c/540x540_70/img-master/img/2026/06/25/18/34/18/12345_p0_master1200.jpg",
     "https://i.pximg.net/img-original/img/2026/06/25/18/34/18/12345_p0.jpg"),
    ("https://example.com/a.png", "https://example.com/a.png"),
])
def test_original_url(url, want):
    assert pl.original_url(url) == want


def test_safe_names():
    assert pl.safe_name("../../etc/passwd") == "passwd"
    assert pl.safe_name("Amagi(CV)Summer.png") == "Amagi(CV)Summer.png"
    assert pl.safe_name("a/b\\c:d*e.png").endswith(".png") and "/" not in pl.safe_name("a/b")
    assert pl.safe_name("") == "picture"



def test_both_copies_get_the_date_the_picture_was_taken(ctx, immich, quick, tmp_path):
    """0.1.6: the finished WebP has no photo information of its own; it used to get today's date and sort away from
    its original (seen with the Great Wave on the real Immich)."""
    from PIL import Image
    src = picture(tmp_path / "w.png", 1500, 1000)
    with Image.open(src) as im:
        ex = Image.Exif()
        ex.get_ifd(0x8769)[36867] = "2011:09:14 07:14:41"
        im.save(tmp_path / "w.jpg", exif=ex.tobytes(), quality=92)
    jid = add_file(ctx, str(tmp_path / "w.jpg"))
    j = run_until(ctx, jid, "finished")
    assert immich.assets[j["orig_asset"]]["created"].startswith("2011-09-14T07:14:41")
    assert immich.assets[j["final_asset"]]["created"].startswith("2011-09-14T07:14:41")


# -- 0.1.6: the Topaz browser closes when nothing needs it (it keeps a processor core busy while open)
def test_idle_browser_closes_after_five_minutes(ctx, quick):
    from fotoscale.pipeline import IDLE_CLOSE
    p = ctx.pipeline
    p.get_topaz()
    now = p.topaz_used
    assert p.idle_close(now + IDLE_CLOSE - 5) is False and p.topaz is not None
    assert p.idle_close(now + IDLE_CLOSE + 1) is True and p.topaz is None and quick.stopped


def test_browser_stays_open_while_someone_watches(ctx, quick):
    from fotoscale.pipeline import IDLE_CLOSE
    p = ctx.pipeline
    p.get_topaz(); p.viewers = 1
    assert p.idle_close(p.topaz_used + IDLE_CLOSE * 10) is False and p.topaz is not None


def test_browser_stays_open_while_pictures_wait_for_topaz(ctx, quick, tmp_path):
    from fotoscale.pipeline import IDLE_CLOSE
    for state in ("downscaled", "upscaling"):
        jid = ctx.jobs.add(mode="process", album_id=None, album_name="", filename="a.png")
        ctx.jobs.update(jid, state=state)
        p = ctx.pipeline
        p.get_topaz()
        assert p.idle_close(p.topaz_used + IDLE_CLOSE * 10) is False and p.topaz is not None, state
        ctx.jobs.update(jid, state="finished")
    assert p.idle_close(p.topaz_used + IDLE_CLOSE * 10) is True and p.topaz is None    # all done: now it closes


def test_nothing_to_close(ctx, quick):
    assert ctx.pipeline.idle_close(10 ** 12) is False
