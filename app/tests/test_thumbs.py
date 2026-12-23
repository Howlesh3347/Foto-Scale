"""0.2.6: a small preview per picture (queue cards, Harrbor's notifications) and the job status Harrbor follows.
  /api/jobs/<id>/thumb          behind the Harrbor sign-in (the page)
  /api/ext/jobs?ids=1,2         with the device token: how each picture is getting on
  /api/ext/jobs/<id>/thumb      with the device token: its preview"""

import io
import os

import pytest
import requests
from PIL import Image

from fotoscale import imaging
from tests.conftest import picture


def token(srv):
    return {"X-Foto-Scale-Token": srv.ctx.settings.get("capture_token")}


def capture(srv, path, mode="send", album=""):
    with open(path, "rb") as f:
        r = requests.post(srv.url + "/api/ext/capture", headers=token(srv),
                          data={"mode": mode, "album": album, "filename": os.path.basename(path)},
                          files={"file": (os.path.basename(path), f, "image/png")})
    assert r.status_code == 201, r.text
    return r.json()["job"]


def jpeg_size(raw):
    with Image.open(io.BytesIO(raw)) as im:
        assert im.format == "JPEG"
        return im.size


# -- the preview itself

def test_thumbnail_is_small_upright_and_flat(tmp_path):
    src = str(tmp_path / "big.jpg")
    im = Image.new("RGB", (4000, 1000), (200, 30, 30))
    exif = Image.Exif()
    exif[0x0112] = 6                                    # "turn 90 degrees": the photo is really standing up
    im.save(src, "JPEG", exif=exif)
    out = imaging.thumbnail(src, str(tmp_path / "t.jpg"))
    with Image.open(out) as t:
        assert t.size == (120, 480) and t.mode == "RGB"
    assert not os.path.exists(out + ".part")


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P", "L", "CMYK", "I;16"])
def test_thumbnail_of_any_kind_of_picture(tmp_path, mode):
    src = str(tmp_path / "p.png" if mode not in ("CMYK",) else tmp_path / "p.jpg")
    Image.new(mode, (900, 600)).save(src)
    with Image.open(imaging.thumbnail(src, str(tmp_path / "t.jpg"))) as t:
        assert t.size == (480, 320) and t.mode == "RGB"


def test_thumbnail_of_a_small_picture_is_not_blown_up(tmp_path):
    src = picture(tmp_path / "s.png", 120, 80)
    with Image.open(imaging.thumbnail(src, str(tmp_path / "t.jpg"))) as t:
        assert t.size == (120, 80)


def test_thumbnail_of_a_broken_file_fails_without_leftovers(tmp_path):
    bad = tmp_path / "bad.jpg"
    bad.write_bytes(b"not a picture")
    with pytest.raises(Exception):
        imaging.thumbnail(str(bad), str(tmp_path / "t.jpg"))
    assert not os.path.exists(tmp_path / "t.jpg") and not os.path.exists(str(tmp_path / "t.jpg") + ".part")


# -- made when the picture comes in, served to the page and to Harrbor

def test_preview_ready_as_soon_as_a_picture_is_sent(app_server, tmp_path):
    app_server.ctx.settings.update({"paused": True})            # nothing processed: the preview comes with the upload
    jid = capture(app_server, picture(tmp_path / "wave.png", 1600, 900), mode="process")
    r = requests.get(app_server.url + "/api/ext/jobs/%d/thumb" % jid, headers=token(app_server))
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert jpeg_size(r.content) == (480, 270)
    page = requests.get(app_server.url + "/api/jobs/%d/thumb" % jid)
    assert page.status_code == 200 and page.content == r.content
    assert "max-age" in page.headers.get("cache-control", "")


def test_previews_need_the_token(app_server, tmp_path):
    app_server.ctx.settings.update({"paused": True})
    jid = capture(app_server, picture(tmp_path / "a.png", 300, 200))
    assert requests.get(app_server.url + "/api/ext/jobs/%d/thumb" % jid).status_code == 401
    assert requests.get(app_server.url + "/api/ext/jobs/%d/thumb" % jid,
                        headers={"X-Foto-Scale-Token": "fs_" + "0" * 48}).status_code == 401
    assert requests.get(app_server.url + "/api/ext/jobs?ids=%d" % jid).status_code == 401


def test_link_picture_gets_its_preview_when_it_is_fetched(app_server, tmp_path):
    ctx = app_server.ctx
    jid = ctx.jobs.add(mode="send", source_url="https://example.com/x.png")
    assert requests.get(app_server.url + "/api/jobs/%d/thumb" % jid).status_code == 404     # nothing yet
    d = ctx.pipeline.dir_for({"id": jid})
    with open(picture(tmp_path / "x.png", 800, 800), "rb") as s, open(os.path.join(d, "original"), "wb") as o:
        o.write(s.read())
    ctx.pipeline.tick()
    assert ctx.jobs.get(jid)["state"] == "finished"
    r = requests.get(app_server.url + "/api/jobs/%d/thumb" % jid)
    assert r.status_code == 200 and jpeg_size(r.content) == (480, 480)
    assert not os.path.exists(d)                                    # the work folder is cleaned, the preview stays


def test_older_pictures_get_a_preview_from_immich_once(app_server, immich, tmp_path):
    ctx = app_server.ctx
    jid = capture(app_server, picture(tmp_path / "old.png", 1000, 500))
    ctx.pipeline.tick()
    assert ctx.jobs.get(jid)["state"] == "finished"
    os.remove(ctx.pipeline.thumb_path(jid))                         # as if it went through before 0.2.6
    immich.thumb_calls = 0
    st = requests.get(app_server.url + "/api/status").json()
    assert [j["thumb"] for j in st["jobs"] if j["id"] == jid] == [True]
    for _ in range(3):
        r = requests.get(app_server.url + "/api/jobs/%d/thumb" % jid)
        assert r.status_code == 200 and jpeg_size(r.content) == (250, 125)
    assert immich.thumb_calls == 1                                  # made once, then kept


def test_no_preview_anywhere_is_a_404(app_server):
    jid = app_server.ctx.jobs.add(mode="send", source_url="https://example.com/x.png")
    st = requests.get(app_server.url + "/api/status").json()
    assert [j["thumb"] for j in st["jobs"] if j["id"] == jid] == [False]
    assert requests.get(app_server.url + "/api/jobs/%d/thumb" % jid).status_code == 404
    assert requests.get(app_server.url + "/api/jobs/999/thumb").status_code == 404


def test_removing_a_picture_removes_its_preview(app_server, tmp_path):
    app_server.ctx.settings.update({"paused": True})
    jid = capture(app_server, picture(tmp_path / "a.png", 300, 200))
    path = app_server.ctx.pipeline.thumb_path(jid)
    assert os.path.exists(path)
    assert requests.delete(app_server.url + "/api/jobs/%d" % jid).status_code == 200
    assert not os.path.exists(path)


# -- the status Harrbor follows

def test_job_status_for_harrbor(app_server, tmp_path):
    ctx = app_server.ctx
    ctx.settings.update({"paused": True})
    a = capture(app_server, picture(tmp_path / "a.png", 300, 200), mode="process")
    b = ctx.jobs.add(mode="send", source_url="https://x.com/a/status/1")
    ctx.jobs.update(a, state="upscaling", note="Topaz 40%")
    r = requests.get(app_server.url + "/api/ext/jobs?ids=%d,%d,999,abc,,-3" % (a, b), headers=token(app_server))
    assert r.status_code == 200
    got = {j["id"]: j for j in r.json()["jobs"]}
    assert set(got) == {a, b, 999}
    assert got[a]["state"] == "upscaling" and got[a]["note"] == "Topaz 40%" and got[a]["mode"] == "process"
    assert got[a]["thumb"] is True and got[a]["filename"] == "a.png"
    assert got[b]["state"] == "queued" and got[b]["thumb"] is False
    assert got[999] == {"id": 999, "state": "gone"}
    assert set(got[a]) == {"id", "state", "mode", "note", "error", "album", "filename", "thumb"}   # nothing private


def test_job_status_asks_for_at_most_100(app_server):
    ids = ",".join(str(i) for i in range(1, 300))
    r = requests.get(app_server.url + "/api/ext/jobs?ids=" + ids, headers=token(app_server))
    assert r.status_code == 200 and len(r.json()["jobs"]) == 100
