"""The whole job flow against a stand-in for Photos, with a quick stand-in for Gigapixel on the PC."""

import io
import os
import time

import pytest
from PIL import Image

from photos_worker import pipeline as pl
from tests.conftest import photo, picture



def add_file(ctx, path, mode="upscale_reduce", album=None, album_name=""):
    jid = ctx.jobs.add(mode=mode, album_id=album, album_name=album_name, filename=os.path.basename(path))
    with open(path, "rb") as src, open(os.path.join(ctx.pipeline.dir_for({"id": jid}), "original"), "wb") as f:
        f.write(src.read())
    return jid


def gigapixel(ctx, tmp_path, fmt="PNG"):
    """What Harrbor on the PC does with one waiting picture. Returns what it was asked for."""
    job = ctx.pipeline.pc_next()
    if job:
        with Image.open(os.path.join(ctx.pipeline.work, str(job["id"]), "original")) as im:
            im = im.resize((round(im.width * job["factor"]), round(im.height * job["factor"])))
            im.save(tmp_path / "result", fmt)
        ctx.pipeline.pc_result(job["id"], str(tmp_path / "result"))
    return job


def in_photos(photos, tmp_path, name, w=400, h=300, album=None):
    """A picture that is in Photos already."""
    pid = photos.put(name, open(photo(tmp_path / name, w, h), "rb").read(), when="2026-01-02")["id"]
    if album:
        photos.albums[album]["inside"].add(pid)
    return pid


def ordered(ctx, photos, tmp_path, pid, mode, album=None, drop=False):
    """Harrbor orders work on it and it is seen through to the end. Returns the job."""
    album = album and {"id": album, "name": photos.albums[album]["name"]}
    assert ctx.pipeline.order([{"id": pid, "name": photos.pictures[pid]["name"]}], mode, album, drop) == 1
    for _ in range(3):
        ctx.pipeline.tick()
        gigapixel(ctx, tmp_path)
    return ctx.jobs.work_on(pid)


def opened(photos, aid):
    return Image.open(io.BytesIO(photos.pictures[aid]["data"]))


def test_save_goes_into_the_album_as_it_is(ctx, photos, tmp_path):
    p = picture(tmp_path / "a.png", 300, 200)
    jid = add_file(ctx, p, "save", "alb-1", "Artwork")
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["state"] == "finished" and photos.pictures[j["orig_asset"]]["data"] == open(p, "rb").read()
    assert photos.albums["alb-1"]["inside"] == {j["orig_asset"]} and ctx.pipeline.pc_next() is None


@pytest.mark.parametrize("mode", ["upscale", "upscale_reduce"])
def test_upscaling_on_the_pc(ctx, photos, tmp_path, mode):
    jid = add_file(ctx, photo(tmp_path / "Amagi(CV).png", 500, 400), mode, "alb-2", "Wallpapers")
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["state"] == "waiting"
    asked = gigapixel(ctx, tmp_path)
    # Wonder 4 and 6x unless you change it; the picture is never made smaller first
    assert (asked["model"], asked["factor"], asked["filename"]) == ("Wonder 4", 6, "Amagi(CV).png")
    big = os.path.getsize(os.path.join(ctx.pipeline.work, str(jid), "upscaled"))
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    fin = photos.pictures[j["final_asset"]]
    with opened(photos, j["final_asset"]) as im:
        assert im.size == (3000, 2400) and im.format == ("PNG" if mode == "upscale" else "WEBP")
    assert fin["name"] == "Amagi(CV)-Upscaled" + (".png" if mode == "upscale" else ".webp")
    assert len(fin["data"]) == big if mode == "upscale" else len(fin["data"]) < big / 3
    assert photos.stacks == [[j["final_asset"], j["orig_asset"]]]
    assert {j["orig_asset"], j["final_asset"]} <= photos.albums["alb-2"]["inside"]
    assert fin["when"] == photos.pictures[j["orig_asset"]]["when"]
    assert not os.path.exists(os.path.join(ctx.pipeline.work, str(jid)))


def test_reduce_only_makes_the_file_smaller(ctx, photos, tmp_path):
    jid = add_file(ctx, photo(tmp_path / "Big.png", 900, 700), "reduce")
    ctx.pipeline.tick()
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    with opened(photos, j["final_asset"]) as im:
        assert im.size == (900, 700) and im.format == "WEBP"
    assert photos.pictures[j["final_asset"]]["name"] == "Big-Reduced.webp"
    # doing it again gains nothing: there is one file
    with open(tmp_path / "s.webp", "wb") as f:
        f.write(photos.pictures[j["final_asset"]]["data"])
    n = len(photos.pictures)
    again = add_file(ctx, str(tmp_path / "s.webp"), "reduce")
    ctx.settings.update({"webp_quality": 100})
    ctx.pipeline.tick(); ctx.pipeline.tick()
    j = ctx.jobs.get(again)
    assert j["state"] == "finished" and "nothing changed" in j["note"] and len(photos.pictures) == n


@pytest.mark.parametrize("mode", ["upscale", "upscale_reduce", "reduce"])
def test_work_on_a_picture_in_photos(ctx, photos, tmp_path, mode):
    pid = in_photos(photos, tmp_path, "IMG_1.png", album="alb-1")
    j = ordered(ctx, photos, tmp_path, pid, mode)
    assert (j["mode"], j["state"], j["orig_asset"]) == (mode, "finished", pid)
    assert len(photos.pictures) == 2 and photos.stacks == [[j["final_asset"], pid]], "the original is not sent again"
    assert photos.albums["alb-1"]["inside"] == {pid, j["final_asset"]}
    assert photos.pictures[j["final_asset"]]["when"] == "2026-01-02"


def test_one_on_its_way_is_left_alone(ctx, photos, tmp_path):
    pid = in_photos(photos, tmp_path, "a.png")
    a = [{"id": pid, "name": "a.png"}]
    assert (ctx.pipeline.order(a, "upscale"), ctx.pipeline.order(a, "reduce")) == (1, 0)


@pytest.mark.parametrize("mode", ["upscale_reduce", "reduce"])
def test_only_the_album_it_was_saved_into_is_left(ctx, photos, tmp_path, mode):
    photos.albums["alb-3"] = {"name": "Family", "inside": set()}
    jid = add_file(ctx, photo(tmp_path / "a.png", 400, 300), "save", "alb-1", "Artwork")
    ctx.pipeline.tick()
    pid = ctx.jobs.get(jid)["orig_asset"]
    photos.albums["alb-3"]["inside"].add(pid)
    j = ordered(ctx, photos, tmp_path, pid, mode, "alb-2")
    pair = {pid, j["final_asset"]}
    assert photos.albums["alb-2"]["inside"] == pair and photos.stacks == [[j["final_asset"], pid]]
    assert photos.albums["alb-1"]["inside"] == set() and photos.albums["alb-3"]["inside"] == {pid}
    assert "Moved from Artwork to Wallpapers" in [e["text"] for e in ctx.jobs.events(j["id"])]


def test_already_small_still_goes_to_the_album_and_is_never_deleted(ctx, photos, tmp_path, monkeypatch):
    monkeypatch.setattr(pl.imaging, "optimize", lambda big, out, *a: __import__("shutil").copyfile(big, out + ".webp"))
    pid = in_photos(photos, tmp_path, "a.png")
    j = ordered(ctx, photos, tmp_path, pid, "reduce", "alb-2", drop=True)
    assert j["final_asset"] is None and photos.albums["alb-2"]["inside"] == {pid} and not photos.trash


def test_the_original_goes_to_the_trash_when_asked(ctx, photos, tmp_path):
    pid = in_photos(photos, tmp_path, "a.png")
    j = ordered(ctx, photos, tmp_path, pid, "upscale_reduce", "alb-2", drop=True)
    assert photos.trash == {pid} and photos.albums["alb-2"]["inside"] == {j["final_asset"]} and photos.stacks == []


def test_the_original_stays_when_there_is_no_finished_picture(ctx, photos, tmp_path):
    pid = in_photos(photos, tmp_path, "a.png")
    ctx.pipeline.order([{"id": pid, "name": "a.png"}], "upscale", None, True)
    ctx.pipeline.tick()
    j = ctx.jobs.work_on(pid)
    assert ctx.pipeline.drop_original(j) is False
    ctx.jobs.update(j["id"], final_asset="gone")
    assert ctx.pipeline.drop_original(ctx.jobs.get(j["id"])) is False and not photos.trash


def test_a_picture_too_large_for_six_gets_what_fits(ctx, tmp_path):
    a = add_file(ctx, picture(tmp_path / "wide.png", 6000, 40))
    b = add_file(ctx, picture(tmp_path / "huge.png", 16100, 40))
    ctx.pipeline.tick()
    assert (ctx.jobs.get(a)["factor"], ctx.jobs.get(b)["factor"]) == (5.33, 1.98)


def test_results_stay_below_the_megapixels_you_chose(ctx, photos, tmp_path):
    jid = add_file(ctx, picture(tmp_path / "a.png", 2000, 1500))
    ctx.pipeline.tick()
    assert ctx.jobs.get(jid)["factor"] == 5.77
    # Changed while it waits, or left over from a version without the limit.
    ctx.settings.update({"max_megapixels": 20})
    ctx.jobs.update(jid, factor=6)
    assert gigapixel(ctx, tmp_path)["factor"] == 2.58 and ctx.jobs.get(jid)["state"] == "upscaled"
    assert ctx.jobs.get(jid)["reduced_mb"] is None
    ctx.pipeline.tick()
    assert ctx.jobs.get(jid)["state"] == "finished" and ctx.jobs.get(jid)["reduced_mb"] is not None
    assert ctx.jobs.get(jid)["reduced_from_mb"] >= ctx.jobs.get(jid)["reduced_mb"]


def test_pictures_from_before_get_both_sizes(tmp_path):
    from photos_worker.db import Jobs
    jobs = Jobs(str(tmp_path))
    jid, other = jobs.add(mode="upscale_reduce", state="finished"), jobs.add(mode="save", state="finished")
    jobs.event(jid, "Reduced from 88.9 to 3.0 MB")
    jobs.conn.execute("ALTER TABLE jobs DROP COLUMN reduced_from_mb")
    jobs.conn.commit()
    jobs.conn.close()
    jobs = Jobs(str(tmp_path))
    assert (jobs.get(jid)["reduced_from_mb"], jobs.get(jid)["reduced_mb"]) == (88.9, 3.0)
    assert jobs.get(other)["reduced_from_mb"] is None


def test_a_picture_that_is_large_already(ctx, photos, tmp_path):
    ctx.settings.update({"max_megapixels": 10})
    a = add_file(ctx, picture(tmp_path / "a.png", 4000, 2400), album="alb-1", album_name="Artwork")
    b = add_file(ctx, picture(tmp_path / "b.png", 4000, 2400), mode="upscale")
    ctx.pipeline.tick()
    ctx.pipeline.tick()
    assert ctx.pipeline.pc_next() is None
    j = ctx.jobs.get(a)
    assert j["state"] == "finished" and "Already 10 MP, so only its size is reduced" in [e["text"] for e in ctx.jobs.events(a)], j
    assert ctx.jobs.get(b)["state"] == "failed" and "Already 10 MP" in ctx.jobs.get(b)["error"]


@pytest.mark.parametrize("w,h,ok", [(800, 600, True), (600, 800, True), (2400, 1800, True), (400, 300, False), (2440, 1830, False), (800, 800, False)])
def test_a_smaller_step_is_fine_but_only_of_the_same_picture(ctx, tmp_path, w, h, ok):
    jid = add_file(ctx, picture(tmp_path / "a.png", 400, 300))
    ctx.pipeline.tick()
    ctx.pipeline.pc_next()
    from PIL import Image
    im = Image.open(tmp_path / "a.png")
    (im if w >= h else im.transpose(Image.ROTATE_90)).resize((w, h)).save(tmp_path / "r.png")
    if ok:
        ctx.pipeline.pc_result(jid, str(tmp_path / "r.png"))
        assert ctx.jobs.get(jid)["state"] == "upscaled"
    else:
        with pytest.raises(ValueError):
            ctx.pipeline.pc_result(jid, str(tmp_path / "r.png"))


def test_the_pc_gets_them_in_order_and_can_give_back(ctx, tmp_path):
    ids = [add_file(ctx, picture(tmp_path / n, 200, 100)) for n in ("a.png", "b.png")]
    ctx.pipeline.tick()
    assert [ctx.pipeline.pc_next()["id"], ctx.pipeline.pc_next()["id"], ctx.pipeline.pc_next()] == ids + [None]
    assert ctx.pipeline.pc_seen > time.time() - 5
    ctx.pipeline.pc_failed(ids[0], "Gigapixel did not take the picture")
    j = ctx.jobs.get(ids[0])
    assert j["state"] == "waiting" and j["attempts"] == 1 and ctx.pipeline.pc_next() is None     # a pause first
    for _ in range(3):
        ctx.pipeline.pc_failed(ids[0], "again")
    assert ctx.jobs.get(ids[0])["state"] == "failed"


def test_a_wrong_result_is_not_taken(ctx, tmp_path):
    jid = add_file(ctx, picture(tmp_path / "a.png", 200, 100))
    ctx.pipeline.tick()
    ctx.pipeline.pc_next()
    with pytest.raises(ValueError):
        ctx.pipeline.pc_result(jid, picture(tmp_path / "other.png", 800, 500))
    assert ctx.jobs.get(jid)["state"] == "upscaling"
    ctx.pipeline.pc_result(jid, picture(tmp_path / "turned.png", 600, 1200))                     # a phone photo, upright
    assert ctx.jobs.get(jid)["state"] == "upscaled"


def test_the_result_of_another_picture_is_not_taken(ctx, tmp_path):
    from PIL import Image, ImageDraw
    def scene(name, w, h, spots, mode="RGB"):
        im = Image.new(mode, (w, h), (40, 60, 90) if mode == "RGB" else (0, 0, 0, 0))
        for x, y, r, c in spots:
            ImageDraw.Draw(im).ellipse([(x - r) * w, y * h - r * w, (x + r) * w, y * h + r * w], fill=c)
        im.save(tmp_path / name)
        return str(tmp_path / name)
    one, two = [(.3, .3, .2, (240, 200, 120)), (.7, .7, .1, (10, 10, 10))], [(.7, .3, .2, (240, 200, 120)), (.3, .7, .15, (200, 30, 30))]
    for mode in ("RGB", "RGBA"):
        jid = add_file(ctx, scene("a.png", 300, 400, one, mode))
        ctx.pipeline.tick()
        ctx.pipeline.pc_next()
        with pytest.raises(ValueError, match="different picture"):
            ctx.pipeline.pc_result(jid, scene("b.png", 1200, 1600, two, mode))
        assert ctx.jobs.get(jid)["state"] == "upscaling"
        ctx.pipeline.pc_result(jid, scene("c.png", 1200, 1600, one, mode))
        assert ctx.jobs.get(jid)["state"] == "upscaled"


def test_no_stack_when_turned_off_and_jpg_stays_jpg(ctx, photos, tmp_path):
    ctx.settings.update({"stack_original": False, "output_format": "match"})
    jid = add_file(ctx, picture(tmp_path / "photo.jpg", 300, 200))
    ctx.pipeline.tick(); gigapixel(ctx, tmp_path); ctx.pipeline.tick()
    assert photos.stacks == [] and photos.pictures[ctx.jobs.get(jid)["final_asset"]]["name"] == "photo-Upscaled.jpg"


def test_photos_down_is_retried(ctx, photos, tmp_path):
    photos.fail_next["/pictures"] = 503
    jid = add_file(ctx, picture(tmp_path / "a.png", 300, 200), mode="save")
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["state"] == "queued" and j["attempts"] == 1 and "forced failure" in j["error"]
    ctx.jobs.update(jid, next_try=0)
    ctx.pipeline.tick()
    assert ctx.jobs.get(jid)["state"] == "finished"


def test_paused_does_nothing(ctx, tmp_path):
    jid = add_file(ctx, picture(tmp_path / "a.png", 300, 200))
    ctx.pipeline.tick()
    ctx.settings.update({"paused": True})
    assert ctx.pipeline.tick() is False and ctx.pipeline.pc_next() is None
    assert ctx.jobs.get(jid)["state"] == "waiting"


def test_unexpected_error_does_not_stop_the_worker(ctx, monkeypatch, tmp_path):
    a = add_file(ctx, picture(tmp_path / "a.png", 300, 200), mode="save")
    b = add_file(ctx, picture(tmp_path / "b.png", 310, 200), mode="save")
    real, calls = pl.imaging.probe, []

    def flaky(p):
        calls.append(p)
        if len(calls) == 1:
            raise KeyError("boom")
        return real(p)
    monkeypatch.setattr(pl.imaging, "probe", flaky)
    ctx.pipeline.tick()
    assert ctx.jobs.get(a)["attempts"] == 1 and ctx.jobs.get(b)["state"] == "finished"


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



