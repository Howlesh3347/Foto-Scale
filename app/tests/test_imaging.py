"""Scales and the finished file."""

import io
import os

import pytest
from PIL import Image, ImageCms

from photos_worker import imaging
from tests.conftest import photo, picture


# -- probing
def test_probe_formats_and_alpha(tmp_path):
    assert imaging.probe(picture(tmp_path / "a.jpg", 300, 200))["fmt"] == "jpg"
    p = imaging.probe(picture(tmp_path / "b.png", 300, 200, "RGBA", alpha_hole=True))
    assert p == {"w": 300, "h": 200, "fmt": "png", "alpha": True}
    # an alpha channel that is fully opaque is not "see-through"
    assert imaging.probe(picture(tmp_path / "c.png", 300, 200, "RGBA"))["alpha"] is False
    assert imaging.probe(picture(tmp_path / "d.webp", 300, 200))["fmt"] == "webp"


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
    exif[0x010E] = "a test"
    Image.new("RGB", (300, 200), (100, 100, 100)).save(src, icc_profile=icc, exif=exif.tobytes())
    out = imaging.optimize(src, str(tmp_path / "e"), "webp", "png")
    with Image.open(out) as im:
        assert im.info.get("icc_profile") == icc
        assert im.getexif().get(0x010E) == "a test"



@pytest.mark.parametrize("w,h,wanted,got", [
    (565, 800, 6, 6), (1000, 800, 2, 2), (2560, 1600, 6, 4.94), (3312, 4368, 6, 2.62), (1680, 1260, 6, 6), (6000, 40, 6, 5.33),
    (9000, 9000, 6, 1.11), (9200, 9200, 6, None), (12000, 10000, 6, None), (30000, 10, 6, None)])
def test_the_largest_scale_that_fits(w, h, wanted, got):
    assert imaging.factor_for(w, h, wanted, 32000, 100) == got


def test_the_result_is_just_below_the_limit():
    for w in range(1700, 9000, 137):
        for h in (w, w * 2 // 3, w // 2 + 1):
            f = imaging.factor_for(w, h, 6, 32000, 100)
            mp = lambda x: round(w * x) * round(h * x) / 1e6
            assert mp(f) <= 100 and (f == 6 or mp(f + 0.0101) > 99.99), (w, h, f, mp(f))
