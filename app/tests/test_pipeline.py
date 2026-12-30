"""The whole job flow against the Immich stand-in, with a quick stand-in for Gigapixel on the PC."""

import io
import os
import time

import pytest
from PIL import Image

from fotoscale import pipeline as pl
from tests.conftest import photo, picture

ROOT = "Foto Scale/"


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


def order(ctx, immich, name, tag, tmp_path, w=400, h=300, fmt="JPEG"):
    """A picture already in Immich gets a tag there."""
    im = ctx.pipeline.immich()
    aid = im.upload(photo(tmp_path / name, w, h), "phone-" + name, "2026-01-02T03:04:05.000Z", filename=name)["id"]
    im.tag(ROOT + tag, [aid])
    ctx.pipeline.orders_at = 0
    return aid


def opened(immich, aid):
    return Image.open(io.BytesIO(immich.assets[aid]["data"]))


def test_save_goes_into_the_album_as_it_is(ctx, immich, tmp_path):
    p = picture(tmp_path / "a.png", 300, 200)
    jid = add_file(ctx, p, "save", "alb-1", "Artwork")
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["state"] == "finished" and immich.assets[j["orig_asset"]]["data"] == open(p, "rb").read()
    assert immich.albums["alb-1"]["assets"] == {j["orig_asset"]} and ctx.pipeline.pc_next() is None


@pytest.mark.parametrize("mode", ["upscale", "upscale_reduce"])
def test_upscaling_on_the_pc(ctx, immich, tmp_path, mode):
    jid = add_file(ctx, photo(tmp_path / "Amagi(CV).png", 500, 400), mode, "alb-2", "Wallpapers")
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["state"] == "waiting" and immich.tag_names(j["orig_asset"]) == [ROOT + "Waiting"]
    asked = gigapixel(ctx, tmp_path)
    # Wonder 4 and 6x unless you change it; the picture is never made smaller first
    assert (asked["model"], asked["factor"], asked["filename"]) == ("Wonder 4", 6, "Amagi(CV).png")
    big = os.path.getsize(os.path.join(ctx.pipeline.work, str(jid), "upscaled"))
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    fin = immich.assets[j["final_asset"]]
    with opened(immich, j["final_asset"]) as im:
        assert im.size == (3000, 2400) and im.format == ("PNG" if mode == "upscale" else "WEBP")
    assert fin["name"] == "Amagi(CV)-Upscaled" + (".png" if mode == "upscale" else ".webp")
    assert len(fin["data"]) == big if mode == "upscale" else len(fin["data"]) < big / 3
    assert immich.tag_names(j["final_asset"]) == [ROOT + "Finished"] and immich.tag_names(j["orig_asset"]) == []
    assert immich.stacks == [[j["final_asset"], j["orig_asset"]]]
    assert {j["orig_asset"], j["final_asset"]} <= immich.albums["alb-2"]["assets"]
    assert fin["created"] == immich.assets[j["orig_asset"]]["created"]
    assert not os.path.exists(os.path.join(ctx.pipeline.work, str(jid)))


def test_reduce_only_makes_the_file_smaller(ctx, immich, tmp_path):
    jid = add_file(ctx, photo(tmp_path / "Big.png", 900, 700), "reduce")
    ctx.pipeline.tick()
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    with opened(immich, j["final_asset"]) as im:
        assert im.size == (900, 700) and im.format == "WEBP"
    assert immich.assets[j["final_asset"]]["name"] == "Big-Reduced.webp"
    # doing it again gains nothing: Immich keeps one file
    with open(tmp_path / "s.webp", "wb") as f:
        f.write(immich.assets[j["final_asset"]]["data"])
    n = len(immich.assets)
    again = add_file(ctx, str(tmp_path / "s.webp"), "reduce")
    ctx.settings.update({"webp_quality": 100})
    ctx.pipeline.tick(); ctx.pipeline.tick()
    j = ctx.jobs.get(again)
    assert j["state"] == "finished" and "nothing changed" in j["note"] and len(immich.assets) == n


@pytest.mark.parametrize("tag,mode", [("Upscale", "upscale"), ("Upscale and reduce size", "upscale_reduce"), ("Reduce size", "reduce")])
def test_a_tag_in_immich_starts_the_work(ctx, immich, tmp_path, tag, mode):
    aid = order(ctx, immich, "IMG_1.png", tag, tmp_path)
    immich.albums["alb-1"]["assets"].add(aid)
    before = len(immich.assets)
    for _ in range(3):
        ctx.pipeline.tick()
        gigapixel(ctx, tmp_path)
    jobs = ctx.jobs.list()
    assert len(jobs) == 1 and jobs[0]["mode"] == mode and jobs[0]["state"] == "finished", jobs
    assert jobs[0]["orig_asset"] == aid and len(immich.assets) == before + 1          # the original is not sent again
    assert immich.tag_names(aid) == [] and immich.stacks == [[jobs[0]["final_asset"], aid]]
    assert jobs[0]["final_asset"] in immich.albums["alb-1"]["assets"]
    assert immich.assets[jobs[0]["final_asset"]]["created"].startswith("2026-01-02T03:04:05")


def processed(ctx, immich, tmp_path, name, *tags, album=None, w=400):
    """A picture saved from the phone, tagged in Immich and seen through to the end. Returns the job."""
    jid = add_file(ctx, photo(tmp_path / name, w, 300), "save", album, album and immich.albums[album]["albumName"])
    ctx.pipeline.tick()
    aid = ctx.jobs.get(jid)["orig_asset"]
    for t in tags:
        ctx.pipeline.immich().tag(ROOT + t, [aid])
    ctx.pipeline.orders_at = 0
    ctx.pipeline.tick()
    ctx.pipeline.tick()
    if gigapixel(ctx, tmp_path):
        ctx.pipeline.tick()
    return ctx.jobs.work_on(aid)


@pytest.mark.parametrize("tag", ["Upscale and reduce size", "Upscale", "Reduce size"])
def test_a_tag_named_after_an_album_moves_the_finished_pair_there(ctx, immich, tmp_path, tag):
    j = processed(ctx, immich, tmp_path, "a.png", tag + "/wallpapers", album="alb-1")
    assert j["state"] == "finished" and j["album_name"] == "Wallpapers", j
    pair = {j["orig_asset"], j["final_asset"]}
    assert immich.albums["alb-2"]["assets"] == pair and immich.stacks == [[j["final_asset"], j["orig_asset"]]]
    assert immich.albums["alb-1"]["assets"] == set(), "out of the album it was saved in"
    assert immich.tag_names(j["orig_asset"]) == [ROOT + "Finished"] and not immich.trash
    assert "Moved from Artwork to Wallpapers" in [e["text"] for e in ctx.jobs.events(j["id"])]


def test_only_the_album_it_was_saved_into_is_left(ctx, immich, tmp_path):
    ctx.pipeline.immich().add_album("Family")
    aid = order(ctx, immich, "a.png", "Reduce size/Wallpapers", tmp_path)
    immich.albums["alb-3"]["assets"].add(aid)
    ctx.pipeline.tick()
    j = ctx.jobs.work_on(aid)
    assert immich.albums["alb-3"]["assets"] == {aid} and immich.albums["alb-2"]["assets"] == {aid, j["final_asset"]}
    ctx.settings.update({"leave_album": False})
    j = processed(ctx, immich, tmp_path, "b.png", "Reduce size/Wallpapers", album="alb-1")
    assert immich.albums["alb-1"]["assets"] == {j["orig_asset"]}


def test_an_album_that_is_not_there_is_made_and_two_tags_mean_two_albums(ctx, immich, tmp_path):
    immich.albums["alb-1"]["albumName"] = "Trees / Leaves"
    j = processed(ctx, immich, tmp_path, "a.png", "Reduce size/A Scene to Remember", "Reduce size/Trees - Leaves")
    pair = {j["orig_asset"], j["final_asset"]}
    assert [(a["albumName"], a["assets"]) for a in immich.albums.values()] == [
        ("Trees / Leaves", pair), ("Wallpapers", set()), ("A Scene to Remember", pair)]


def test_already_small_still_goes_to_the_album_and_is_never_deleted(ctx, immich, tmp_path, monkeypatch):
    monkeypatch.setattr(pl.imaging, "optimize", lambda big, out, *a: __import__("shutil").copyfile(big, out + ".webp"))
    j = processed(ctx, immich, tmp_path, "a.png", "Reduce size/Wallpapers", "Delete original", album="alb-1")
    assert j["final_asset"] is None and immich.albums["alb-2"]["assets"] == {j["orig_asset"]}
    assert not immich.albums["alb-1"]["assets"] and not immich.trash
    assert ROOT + "Delete original" not in immich.tag_names(j["orig_asset"])


def test_delete_original_together_with_the_work(ctx, immich, tmp_path):
    j = processed(ctx, immich, tmp_path, "a.png", "Upscale and reduce size/Wallpapers", "Delete original", album="alb-1")
    assert immich.trash == {j["orig_asset"]} and immich.albums["alb-2"]["assets"] == {j["final_asset"]}
    assert immich.stacks == []


@pytest.mark.parametrize("which", ["orig_asset", "final_asset"])
def test_delete_original_afterwards_on_either_of_the_pair(ctx, immich, tmp_path, which):
    j = processed(ctx, immich, tmp_path, "a.png", "Reduce size")
    ctx.pipeline.immich().tag(ROOT + "Delete original", [j[which]])
    ctx.pipeline.orders_at = 0
    ctx.pipeline.tick()
    assert immich.trash == {j["orig_asset"]}
    assert ROOT + "Delete original" not in immich.tag_names(j[which])


def test_delete_original_never_takes_the_only_picture(ctx, immich, tmp_path):
    # Not worked on yet: the tag waits.
    aid = order(ctx, immich, "a.png", "Delete original", tmp_path)
    ctx.pipeline.tick()
    assert not immich.trash and ROOT + "Delete original" in immich.tag_names(aid)
    # The finished picture was thrown away in Immich.
    j = processed(ctx, immich, tmp_path, "b.png", "Reduce size", w=420)
    immich.trash = {j["final_asset"]}
    ctx.pipeline.immich().tag(ROOT + "Delete original", [j["orig_asset"]])
    ctx.pipeline.orders_at = 0
    ctx.pipeline.tick()
    assert immich.trash == {j["final_asset"]}
    # It never got through.
    j = processed(ctx, immich, tmp_path, "c.png", "Upscale", w=440)
    ctx.jobs.update(j["id"], state="failed", final_asset=None)
    ctx.pipeline.immich().tag(ROOT + "Delete original", [j["orig_asset"]])
    ctx.pipeline.orders_at = 0
    ctx.pipeline.tick()
    assert j["orig_asset"] not in immich.trash


def album_tags(immich):
    return sorted(v[len(ROOT):] for v in immich.tags.values() if v.count("/") > 1)


def look(ctx):
    ctx.pipeline.orders_at = ctx.pipeline.albums_at = 0
    ctx.pipeline.tick()


def test_every_album_has_its_tag_by_itself(ctx, immich, tmp_path):
    look(ctx)
    all_ = "Upscale and reduce size/"
    assert album_tags(immich) == [all_ + "Artwork", all_ + "Wallpapers"]
    im = ctx.pipeline.immich()
    new = im.add_album("A Scene to Remember")
    look(ctx)
    assert all_ + "A Scene to Remember" in album_tags(immich)
    # Renamed: the tag follows, and the old name makes no new album.
    immich.albums[new["id"]]["albumName"] = "Scenes"
    aid = order(ctx, immich, "a.png", all_ + "A Scene to Remember", tmp_path)
    ctx.pipeline.tick()
    assert len(immich.albums) == 3 and ctx.jobs.work_on(aid)["album_id"] == new["id"]
    look(ctx)
    assert album_tags(immich) == [all_ + "Artwork", all_ + "Scenes", all_ + "Wallpapers"]
    # Deleted: so is the tag.
    del immich.albums[new["id"]]
    look(ctx)
    assert album_tags(immich) == [all_ + "Artwork", all_ + "Wallpapers"] and len(immich.albums) == 2


def test_albums_of_the_same_name_share_a_tag(ctx, immich):
    im = ctx.pipeline.immich()
    second = im.add_album("Artwork")
    look(ctx)
    del immich.albums[second["id"]]
    look(ctx)
    assert "Upscale and reduce size/Artwork" in album_tags(immich)


def test_tags_cleared_in_immich_come_back_and_your_own_stay(ctx, immich):
    ctx.pipeline.immich().tag_id(ROOT + "Upscale/Not yet an album")
    look(ctx)
    for t in [k for k, v in immich.tags.items() if v.endswith("/Artwork")]:
        del immich.tags[t], immich.tagged[t]
    look(ctx)
    assert {"Upscale and reduce size/Artwork", "Upscale/Not yet an album"} <= set(album_tags(immich))


def test_no_tags_by_themselves_when_turned_off(ctx, immich):
    ctx.settings.update({"auto_tags": False})
    look(ctx)
    assert album_tags(immich) == []


def test_looking_at_tags_asks_immich_little(ctx, immich, tmp_path):
    for i in range(20):
        ctx.pipeline.immich().tag_id(ROOT + "Upscale/Album %d" % i)
    ctx.pipeline.tick()
    immich.calls.clear()
    ctx.pipeline.orders_at = 0
    ctx.pipeline.tick()
    assert len(immich.calls) == 5, immich.calls


def test_tags_are_looked_at_calmly_and_only_when_wanted(ctx, immich, tmp_path):
    aid = order(ctx, immich, "a.png", "Upscale", tmp_path)
    assert ctx.pipeline.take_orders(now=100) == 1
    ctx.pipeline.immich().tag(ROOT + "Upscale", [aid])
    assert ctx.pipeline.take_orders(now=105) == 0                                     # not every moment
    assert ctx.pipeline.take_orders(now=111) == 0 and len(ctx.jobs.list()) == 1       # still busy with it: not twice
    ctx.settings.update({"from_immich": False})
    order(ctx, immich, "b.png", "Reduce size", tmp_path)
    assert ctx.pipeline.take_orders() == 0
    ctx.settings.update({"from_immich": True})
    immich.fail_next["/api/search"] = 503
    assert ctx.pipeline.take_orders(now=1e10) == 0                                    # Immich is away: next time
    assert ctx.pipeline.take_orders(now=1e10 + 11) == 1


def test_tags_from_before_are_cleared_away_once(ctx, immich, tmp_path):
    im = ctx.pipeline.immich()
    aid = order(ctx, immich, "old.png", "Downscaled", tmp_path)
    for t in ("Foto Scale/Finished", "Mine/Downscaled"):
        im.tag(t, [aid])
    ctx.pipeline.tick()
    assert immich.tag_names(aid) == ["Foto Scale/Finished", "Mine/Downscaled"] and aid in immich.assets
    assert {"Foto Scale/Upscale", "Foto Scale/Reduce size"} <= set(immich.tags.values())
    im.tag_id("Foto Scale/Downscaled")
    ctx.pipeline.orders_at = 0
    ctx.pipeline.tick()
    assert "Foto Scale/Downscaled" in immich.tags.values(), "looked for once, not every ten seconds"


def test_a_picture_too_large_for_six_gets_what_fits(ctx, tmp_path):
    a = add_file(ctx, picture(tmp_path / "wide.png", 6000, 40))
    b = add_file(ctx, picture(tmp_path / "huge.png", 16100, 40))
    ctx.pipeline.tick()
    assert (ctx.jobs.get(a)["factor"], ctx.jobs.get(b)["factor"]) == (5.33, 1.98)


def test_results_stay_below_the_megapixels_you_chose(ctx, immich, tmp_path):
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
    from fotoscale.db import Jobs
    jobs = Jobs(str(tmp_path))
    jid, other = jobs.add(mode="upscale_reduce", state="finished"), jobs.add(mode="save", state="finished")
    jobs.event(jid, "Reduced from 88.9 to 3.0 MB")
    jobs.conn.execute("ALTER TABLE jobs DROP COLUMN reduced_from_mb")
    jobs.conn.commit()
    jobs.conn.close()
    jobs = Jobs(str(tmp_path))
    assert (jobs.get(jid)["reduced_from_mb"], jobs.get(jid)["reduced_mb"]) == (88.9, 3.0)
    assert jobs.get(other)["reduced_from_mb"] is None


def test_a_picture_that_is_large_already(ctx, immich, tmp_path):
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


def test_no_stack_when_turned_off_and_jpg_stays_jpg(ctx, immich, tmp_path):
    ctx.settings.update({"stack_original": False, "output_format": "match"})
    jid = add_file(ctx, picture(tmp_path / "photo.jpg", 300, 200))
    ctx.pipeline.tick(); gigapixel(ctx, tmp_path); ctx.pipeline.tick()
    assert immich.stacks == [] and immich.assets[ctx.jobs.get(jid)["final_asset"]]["name"] == "photo-Upscaled.jpg"


def test_immich_down_is_retried(ctx, immich, tmp_path):
    immich.fail_next["/api/assets"] = 503
    jid = add_file(ctx, picture(tmp_path / "a.png", 300, 200), mode="save")
    ctx.pipeline.tick()
    j = ctx.jobs.get(jid)
    assert j["state"] == "queued" and j["attempts"] == 1 and "503" in j["error"]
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



