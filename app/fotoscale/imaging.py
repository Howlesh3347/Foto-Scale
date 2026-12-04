"""Measuring, shrinking and optimising pictures."""

import math
import re
import os
import shutil
import subprocess

from PIL import Image, ImageCms

Image.MAX_IMAGE_PIXELS = None
WEBP_MAX_SIDE = 16383                     # WebP can't store a side longer than this

try:                                       # libvips gives Magic Kernel Sharp; Pillow covers the rest
    import pyvips                          # noqa: F401
    HAVE_VIPS = True
except Exception:
    HAVE_VIPS = False

PIL_FILTERS = {"lanczos3": Image.LANCZOS, "catmull-rom": Image.BICUBIC, "area": Image.BOX}


def probe(path):
    """{w, h, fmt, alpha}: alpha is True only if some pixel is actually see-through."""
    with Image.open(path) as im:
        fmt = (im.format or "").upper()
        w, h = im.size
        alpha = False
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            a = im.convert("RGBA").getchannel("A")
            alpha = a.getextrema()[0] < 255
    return {"w": w, "h": h, "fmt": {"JPEG": "jpg", "MPO": "jpg"}.get(fmt, fmt.lower()), "alpha": alpha}


THUMB_SIDE = 480                           # 0.2.6: queue cards and Harrbor's notifications


def thumbnail(src, dst, side=THUMB_SIDE, quality=78):
    """A small JPEG of the picture (longest side `side`), turned upright, see-through parts on dark grey. Written
    whole or not at all. Returns dst."""
    from PIL import ImageOps
    with Image.open(src) as im:
        try:
            im.draft("RGB", (side * 2, side * 2))           # JPEG: decode at a fraction of the size (fast for big ones)
        except Exception:
            pass
        im = ImageOps.exif_transpose(im)
        im.thumbnail((side, side), Image.LANCZOS)
        if im.mode in ("RGBA", "LA", "PA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (28, 29, 34))
            bg.paste(im, mask=im.getchannel("A"))
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        tmp = dst + ".part"
        im.save(tmp, "JPEG", quality=quality, optimize=True)
    os.replace(tmp, dst)
    return dst


def taken_date(path):
    """When the picture was taken, from its own photo information (EXIF DateTimeOriginal, else DateTime), as ISO 8601;
    None if it has none. 0.1.6: both copies in Immich get this date, so the finished one sorts next to its original
    instead of under the day it was made."""
    try:
        with Image.open(path) as im:
            ex = im.getexif()
            sub = ex.get_ifd(0x8769) if hasattr(ex, "get_ifd") else {}
            raw = sub.get(36867) or sub.get(36868) or ex.get(306)
            off = sub.get(36881) or sub.get(36882) or ""
    except Exception:
        return None
    if not raw:
        return None
    m = re.match(r"^\s*(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})", str(raw))
    if not m or m.group(1) == "0000":
        return None
    off = str(off).strip()
    tz = off if re.match(r"^[+-]\d{2}:\d{2}$", off) else "Z"
    return "%s-%s-%sT%s:%s:%s.000%s" % (m.group(1), m.group(2), m.group(3), m.group(4), m.group(5), m.group(6), tz)


def plan(w, h, min_mp=30.0, target_mp=31.0, max_mp=32.0):
    """How to size a picture for Topaz (2x, 4x or 6x only).
    Pictures already at min_mp or more skip Topaz. Otherwise the smallest factor that reaches min_mp is used,
    and the picture is shrunk only as much as needed to land on target_mp (never above max_mp)."""
    mp = w * h / 1e6
    if mp >= min_mp:
        return {"skip": True, "factor": 1, "tw": w, "th": h, "result_mp": round(mp, 2)}
    factor = next((f for f in (2, 4, 6) if mp * f * f >= min_mp), 6)
    s = min(1.0, math.sqrt(target_mp / (factor * factor) / mp))
    tw, th = max(1, round(w * s)), max(1, round(h * s))
    while tw * th * factor * factor > max_mp * 1e6 and tw > 1 and th > 1:   # rounding pushed it over: trim
        if tw >= th:
            tw -= 1
            th = max(1, round(tw * h / w))
        else:
            th -= 1
            tw = max(1, round(th * w / h))
    return {"skip": False, "factor": factor, "tw": tw, "th": th,
            "result_mp": round(tw * th * factor * factor / 1e6, 2)}


def _rgb_or_rgba(im):
    if im.mode in ("RGB", "RGBA"):
        return im
    if im.mode in ("LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        return im.convert("RGBA")
    if im.mode in ("I;16", "I;16B", "I;16L", "I"):
        return im.point(lambda v: v / 256).convert("RGB")
    return im.convert("RGB")


def downscale(src, dst, tw, th, method="lanczos3"):
    """Shrink to tw x th and save a lossless PNG (for Topaz). Colour profile kept."""
    if method == "magic-kernel-sharp" and HAVE_VIPS:
        import pyvips
        # libvips 8.16+ has the 2021 version; Ubuntu 24.04 ships 8.15, which has the 2013 one
        for kernel in ("mks2021", "mks2013"):
            try:
                im = pyvips.Image.new_from_file(src, access="sequential")
                im.resize(tw / im.width, vscale=th / im.height, kernel=kernel).pngsave(dst, compression=1)
                return dst
            except pyvips.Error:
                continue
        method = "lanczos3"                       # very old libvips: nearest match
    with Image.open(src) as im:
        icc = im.info.get("icc_profile")
        im = _rgb_or_rgba(im)
        if (tw, th) != im.size:
            im = im.resize((tw, th), PIL_FILTERS.get(method, Image.LANCZOS), reducing_gap=None)
        im.save(dst, "PNG", compress_level=1, icc_profile=icc) if icc else im.save(dst, "PNG", compress_level=1)
    return dst


def _cjpegli():
    for p in (os.environ.get("CJPEGLI"), shutil.which("cjpegli"), "/usr/local/bin/cjpegli"):
        if p and os.path.exists(p):
            return p
    return None


def optimize(src, dst_base, out_format="webp", orig_fmt="", quality=90, distance=1.2):
    """Save the finished picture. Returns the written path.
    webp: WebP at `quality` (transparency kept). match: JPG originals become jpegli JPG, others WebP.
    A side longer than WebP allows falls back to JPG."""
    with Image.open(src) as im:
        icc = im.info.get("icc_profile")
        exif = im.info.get("exif")
        im = _rgb_or_rgba(im)
        use_jpg = (out_format == "match" and orig_fmt == "jpg") or max(im.size) > WEBP_MAX_SIDE
        if not use_jpg:
            dst = dst_base + ".webp"
            kw = {"quality": int(quality), "method": 4}
            if icc:
                kw["icc_profile"] = icc
            if exif:
                kw["exif"] = exif
            im.save(dst, "WEBP", **kw)
            return dst
        dst = dst_base + ".jpg"
        if im.mode == "RGBA":                      # JPG has no transparency: flatten on white
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.getchannel("A"))
            im = bg
        tool = _cjpegli()
        if tool:
            tmp = dst_base + ".jpegli-in.png"
            im.save(tmp, "PNG", compress_level=1)
            try:
                subprocess.run([tool, tmp, dst, "-d", str(distance)], check=True, capture_output=True, timeout=600)
                return dst
            finally:
                os.remove(tmp)
        im.save(dst, "JPEG", quality=95, subsampling=0, optimize=True, icc_profile=icc) if icc else \
            im.save(dst, "JPEG", quality=95, subsampling=0, optimize=True)
        return dst


def is_srgb_like(path):
    """True if the picture has no profile or an sRGB one (used by tests and the job log)."""
    with Image.open(path) as im:
        icc = im.info.get("icc_profile")
    if not icc:
        return True
    try:
        import io
        return "srgb" in ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(icc))).lower()
    except Exception:
        return False
