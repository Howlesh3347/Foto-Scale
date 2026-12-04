"""Sizing for Topaz, downscaling and the finished file."""

import io
import os

import pytest
from PIL import Image, ImageCms

from fotoscale import imaging
from tests.conftest import photo, picture


# -- the size plan (2x, 4x, 6x, landing in 30-32 MP)
@pytest.mark.parametrize("w,h", [(2048, 1123), (2048, 1416), (1200, 800), (3000, 2000), (4000, 3000), (800, 600),
                                 (1500, 4000), (5000, 5000), (2500, 1406), (640, 480), (3840, 2160), (1080, 1920)])
def test_plan_lands_in_range(w, h):
    p = imaging.plan(w, h)
    mp = w * h / 1e6
    if mp >= 30:
        assert p["skip"] and p["factor"] == 1
        return
    assert p["factor"] in (2, 4, 6)
    out = p["tw"] * p["th"] * p["factor"] ** 2 / 1e6
    assert out <= 32.0
    if mp * 36 >= 30:                              # reachable: must land between 30 and 32
        assert 30.0 <= out <= 32.0, (w, h, p)
    assert p["tw"] <= w and p["th"] <= h           # never enlarged before Topaz
    assert abs(p["tw"] / p["th"] - w / h) < 0.01   # shape kept


def test_plan_picks_smallest_factor():
    assert imaging.plan(3000, 2000)["factor"] == 4     # 6 MP: 2x gives 24 MP (too small), 4x is enough
    assert imaging.plan(4000, 3000)["factor"] == 2     # 12 MP: 2x gives 48 MP, shrink a little
    assert imaging.plan(1000, 800)["factor"] == 6      # 0.8 MP: only 6x reaches 30 MP


def test_plan_skips_large_pictures():
    p = imaging.plan(7000, 4500)
    assert p["skip"] and (p["tw"], p["th"]) == (7000, 4500)


def test_plan_tiny_picture_uses_6x_without_shrinking():
    p = imaging.plan(500, 400)
    assert p["factor"] == 6 and (p["tw"], p["th"]) == (500, 400)


def test_plan_follows_custom_sizes():
    p = imaging.plan(3000, 2000, min_mp=20, target_mp=24, max_mp=25)
    assert p["factor"] == 2 and 20 <= p["result_mp"] <= 25


# -- probing
def test_probe_formats_and_alpha(tmp_path):
    assert imaging.probe(picture(tmp_path / "a.jpg", 300, 200))["fmt"] == "jpg"
    p = imaging.probe(picture(tmp_path / "b.png", 300, 200, "RGBA", alpha_hole=True))
    assert p == {"w": 300, "h": 200, "fmt": "png", "alpha": True}
    # an alpha channel that is fully opaque is not "see-through"
    assert imaging.probe(picture(tmp_path / "c.png", 300, 200, "RGBA"))["alpha"] is False
    assert imaging.probe(picture(tmp_path / "d.webp", 300, 200))["fmt"] == "webp"


# -- downscaling
@pytest.mark.parametrize("method", ["lanczos3", "catmull-rom", "area", "magic-kernel-sharp"])
def test_downscale_size_and_lossless_png(tmp_path, method):
    src = picture(tmp_path / "s.jpg", 1000, 700)
    dst = str(tmp_path / ("d-%s.png" % method))
    imaging.downscale(src, dst, 900, 630, method)
    with Image.open(dst) as im:
        assert im.format == "PNG" and im.size == (900, 630) and im.mode == "RGB"


def test_downscale_keeps_transparency(tmp_path):
    src = picture(tmp_path / "s.png", 800, 600, "RGBA", alpha_hole=True)
    dst = str(tmp_path / "d.png")
    imaging.downscale(src, dst, 700, 525)
    with Image.open(dst) as im:
        assert im.mode == "RGBA" and im.getchannel("A").getextrema()[0] == 0


def test_downscale_keeps_colour_profile(tmp_path):
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    src = picture(tmp_path / "s.png", 400, 300, icc=icc)
    dst = str(tmp_path / "d.png")
    imaging.downscale(src, dst, 300, 225)
    with Image.open(dst) as im:
        assert im.info.get("icc_profile") == icc


def test_lanczos_differs_from_area(tmp_path):
    """The methods really are different (a setting that silently does nothing would pass the other tests)."""
    src = picture(tmp_path / "s.png", 1000, 700)
    a, b = str(tmp_path / "a.png"), str(tmp_path / "b.png")
    imaging.downscale(src, a, 870, 609, "lanczos3")
    imaging.downscale(src, b, 870, 609, "area")
    with Image.open(a) as x, Image.open(b) as y:
        assert x.tobytes() != y.tobytes()


# -- finished file
def test_optimize_webp_default(tmp_path):
    src = photo(tmp_path / "u.png", 1200, 800)
    out = imaging.optimize(src, str(tmp_path / "pic-Upscaled"), "webp", "png", 90)
    assert out.endswith("pic-Upscaled.webp")
    with Image.open(out) as im:
        assert im.format == "WEBP" and im.size == (1200, 800)
    assert os.path.getsize(out) < os.path.getsize(src)


def test_optimize_webp_keeps_transparency(tmp_path):
    src = picture(tmp_path / "u.png", 600, 400, "RGBA", alpha_hole=True)
    out = imaging.optimize(src, str(tmp_path / "t"), "webp", "png", 90)
    with Image.open(out) as im:
        assert im.mode == "RGBA" and im.getchannel("A").getextrema()[0] == 0


def test_optimize_quality_changes_size(tmp_path):
    src = photo(tmp_path / "u.png", 1200, 800)
    lo = imaging.optimize(src, str(tmp_path / "lo"), "webp", "png", 60)
    hi = imaging.optimize(src, str(tmp_path / "hi"), "webp", "png", 98)
    assert os.path.getsize(lo) < os.path.getsize(hi)


def test_optimize_match_keeps_jpg_for_jpg(tmp_path):
    src = picture(tmp_path / "u.png", 800, 600)
    out = imaging.optimize(src, str(tmp_path / "m"), "match", "jpg", 90, 1.2)
    assert out.endswith(".jpg")
    with Image.open(out) as im:
        assert im.format == "JPEG"
    assert imaging.optimize(src, str(tmp_path / "n"), "match", "png").endswith(".webp")


def test_optimize_too_wide_for_webp_falls_back_to_jpg(tmp_path):
    src = str(tmp_path / "wide.png")
    Image.new("RGB", (17000, 40), (10, 20, 30)).save(src)
    out = imaging.optimize(src, str(tmp_path / "w"), "webp", "png")
    assert out.endswith(".jpg")


def test_optimize_keeps_exif_and_profile(tmp_path):
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    src = str(tmp_path / "u.png")
    exif = Image.Exif()
    exif[0x010E] = "from Foto Scale test"
    Image.new("RGB", (300, 200), (100, 100, 100)).save(src, icc_profile=icc, exif=exif.tobytes())
    out = imaging.optimize(src, str(tmp_path / "e"), "webp", "png")
    with Image.open(out) as im:
        assert im.info.get("icc_profile") == icc
        assert im.getexif().get(0x010E) == "from Foto Scale test"


def test_magic_kernel_falls_back_on_older_libvips(tmp_path, monkeypatch):
    """Ubuntu 24.04's libvips has no mks2021: the 2013 kernel is used instead, then Lanczos3."""
    if not imaging.HAVE_VIPS:
        pytest.skip("no libvips here")
    import pyvips
    real = pyvips.Image.resize
    tried = []

    def resize(self, scale, **kw):
        tried.append(kw.get("kernel"))
        if kw.get("kernel") == "mks2021":
            raise pyvips.Error("no value mks2021 in gtype VipsKernel")
        return real(self, scale, **kw)
    monkeypatch.setattr(pyvips.Image, "resize", resize)
    src = picture(tmp_path / "s.png", 500, 300)
    dst = imaging.downscale(src, str(tmp_path / "d.png"), 400, 240, "magic-kernel-sharp")
    assert tried[:2] == ["mks2021", "mks2013"]
    with Image.open(dst) as im:
        assert im.size == (400, 240)


def test_magic_kernel_without_libvips_uses_lanczos(tmp_path, monkeypatch):
    monkeypatch.setattr(imaging, "HAVE_VIPS", False)
    src = picture(tmp_path / "s.png", 500, 300)
    a = imaging.downscale(src, str(tmp_path / "a.png"), 400, 240, "magic-kernel-sharp")
    b = imaging.downscale(src, str(tmp_path / "b.png"), 400, 240, "lanczos3")
    with Image.open(a) as x, Image.open(b) as y:
        assert x.tobytes() == y.tobytes()


# -- 0.1.6: the date the picture was taken (both Immich copies get it)
def _with_exif(path, tags, sub=None):
    from PIL import Image
    im = Image.new("RGB", (64, 48), (10, 20, 30))
    ex = Image.Exif()
    for k, v in tags.items():
        ex[k] = v
    if sub:
        ifd = ex.get_ifd(0x8769)
        for k, v in sub.items():
            ifd[k] = v
    im.save(path, exif=ex.tobytes())
    return str(path)


def test_taken_date_from_exif(tmp_path):
    from fotoscale.imaging import taken_date
    assert taken_date(_with_exif(tmp_path / "a.jpg", {}, {36867: "2011:09:14 12:14:41"})) == "2011-09-14T12:14:41.000Z"
    assert taken_date(_with_exif(tmp_path / "b.jpg", {}, {36867: "2019:01:02 03:04:05", 36881: "+05:00"})) == \
        "2019-01-02T03:04:05.000+05:00"
    assert taken_date(_with_exif(tmp_path / "c.jpg", {306: "2020:05:06 07:08:09"})) == "2020-05-06T07:08:09.000Z"


def test_taken_date_missing_or_nonsense(tmp_path):
    from fotoscale.imaging import taken_date
    from tests.conftest import picture
    assert taken_date(picture(tmp_path / "plain.png", 50, 40)) is None
    assert taken_date(_with_exif(tmp_path / "zero.jpg", {}, {36867: "0000:00:00 00:00:00"})) is None
    assert taken_date(_with_exif(tmp_path / "junk.jpg", {}, {36867: "yesterday"})) is None
    (tmp_path / "broken.jpg").write_bytes(b"not a picture")
    assert taken_date(str(tmp_path / "broken.jpg")) is None
