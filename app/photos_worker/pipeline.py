"""The worker: moves each job through its steps.

save:             queued -> finished
reduce:           queued -> upscaled -> finished                    (nothing to upscale, only a smaller file)
upscale(_reduce): queued -> waiting -> upscaling -> upscaled -> finished

Upscaling happens in Topaz Gigapixel on your PC: Harrbor there takes what is "waiting" and brings the result back
(pc_* below). Pictures come from outside, or are in Photos already: Harrbor orders those (order). The finished file is
stacked on top of the original, or the original goes to the trash if that was asked for.
"""

import os
import re
import shutil
import threading
import time
import traceback
import urllib.parse
import urllib.request

from . import imaging
from .config import LONGEST_SIDE
from .library import LibraryError

RETRY_WAIT = [30, 120, 600]              # seconds before the 2nd, 3rd and 4th try
PC_RETRY_WAIT = [30]                     # Gigapixel gets a picture twice, then it counts as failed
SAFE = re.compile(r"[^\w.\- ()\[\]]+", re.U)


def safe_name(name, default="picture"):
    name = SAFE.sub("_", os.path.basename(name or "")).strip(" ._") or default
    return name[:150]


def original_url(url):
    """The full-size address for X and Pixiv pictures."""
    u = urllib.parse.urlsplit(url)
    if u.netloc == "pbs.twimg.com":
        q = dict(urllib.parse.parse_qsl(u.query))
        path = u.path
        m = re.match(r"^(.*?)(?::(?:small|medium|large|orig|thumb|\w+))?$", path)
        path = m.group(1)
        if "." in path.rsplit("/", 1)[-1]:              # /media/x.jpg:large -> format from the name
            base, ext = path.rsplit(".", 1)
            path, q["format"] = base, ext
        q["name"] = "orig"
        return urllib.parse.urlunsplit((u.scheme, u.netloc, path, urllib.parse.urlencode(q), ""))
    if u.netloc == "i.pximg.net":
        m = re.match(r"^/(?:c/[^/]+/)?img-master/(img/.+?_p\d+)_(?:master|square)1200\.\w+$", u.path)
        if m:                                       # the original's extension is unknown: try jpg, then png
            return urllib.parse.urlunsplit((u.scheme, u.netloc, "/img-original/" + m.group(1) + ".jpg", "", ""))
    return url


def fetch(url, dst, page_url=None, timeout=120):
    """Download a picture. Pixiv needs its own site as the referrer; originals may be .png instead of .jpg."""
    tries = [url]
    if "i.pximg.net/img-original/" in url and url.endswith(".jpg"):
        tries.append(url[:-4] + ".png")
    last = None
    for u in tries:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                                 "Chrome/131.0 Safari/537.36", "Accept": "image/avif,image/webp,image/*,*/*;q=0.8"}
        if "pximg.net" in u:
            headers["Referer"] = "https://www.pixiv.net/"
        elif page_url:
            headers["Referer"] = page_url
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=headers), timeout=timeout) as r, \
                    open(dst, "wb") as f:
                shutil.copyfileobj(r, f)
                ctype = r.headers.get("Content-Type", "")
            return u, ctype
        except Exception as e:
            last = e
    raise RuntimeError("could not download the picture (%s)" % last)


class Pipeline:
    def __init__(self, jobs, settings, data_dir, library):
        self.jobs = jobs
        self.settings = settings
        self.data_dir = data_dir
        self.work = os.path.join(data_dir, "work")
        os.makedirs(self.work, exist_ok=True)
        self.thumbs = os.path.join(data_dir, "thumbs")       # 0.2.6: a small preview per picture, kept after it is done
        os.makedirs(self.thumbs, exist_ok=True)
        self.library = library
        self.pc_seen = 0.0                   # when Harrbor on the PC last asked for work
        self.pc_problem = ""
        self.stop_flag = threading.Event()
        self.wake = threading.Event()
        self.thread = None

    # -- helpers
    def dir_for(self, job):
        d = os.path.join(self.work, str(job["id"]))
        os.makedirs(d, exist_ok=True)
        return d

    def thumb_path(self, jid):
        return os.path.join(self.thumbs, "%d.jpg" % int(jid))

    def make_thumb(self, jid, src):
        """Best effort: a picture without a preview still goes through."""
        try:
            if not os.path.exists(self.thumb_path(jid)):
                imaging.thumbnail(src, self.thumb_path(jid))
            return True
        except Exception:
            return False

    def drop_thumb(self, jid):
        try:
            os.remove(self.thumb_path(jid))
        except OSError:
            pass

    def fail(self, job, err, permanent=False, waits=RETRY_WAIT):
        attempts = (job.get("attempts") or 0) + 1
        msg = str(err)[:400]
        self.jobs.event(job["id"], "Problem: " + msg)
        if permanent or attempts > len(waits):
            self.jobs.update(job["id"], state="failed", error=msg, attempts=attempts)
        else:
            self.jobs.update(job["id"], error=msg, attempts=attempts, next_try=time.time() + waits[attempts - 1])

    # -- pictures already in Photos
    def order(self, pictures, mode, album=None, drop_original=False):
        """Starts work for pictures ({id, name}) in Photos. One that is already on its way is left alone. How many."""
        taken = 0
        for p in pictures:
            if self.jobs.busy_with(p["id"]):
                continue
            jid = self.jobs.add(mode=mode, filename=safe_name(p.get("name")), orig_asset=p["id"], in_library=1,
                                album_id=album["id"] if album else None, album_name=album["name"] if album else "",
                                drop_original=int(bool(drop_original)))
            self.jobs.event(jid, "Asked for in Photos" + (", for " + album["name"] if album else ""))
            taken += 1
        self.wake.set()
        return taken

    def drop_original(self, job):
        """The original to the trash, only when the finished picture is really in Photos."""
        orig, final = job["orig_asset"], job["final_asset"]
        if not orig or orig == final or not self.library.is_there(final):
            return False
        if self.library.is_there(orig):
            self.library.trash([orig])
            self.jobs.event(job["id"], "Original moved to the trash")
        return True

    # -- the PC with Gigapixel
    def pc_next(self):
        """The oldest picture that waits for Gigapixel, now on its way there. None when there is nothing."""
        self.pc_seen = time.time()
        if self.settings.get("paused"):
            return None
        for job in self.jobs.ready("waiting"):
            # Worked out now, so a changed setting also counts for what already waits.
            factor = self.scale_of(job)
            if not factor:
                self.already_large(job)
                continue
            self.jobs.update(job["id"], factor=factor)
            self.jobs.update(job["id"], state="upscaling", note="On your PC")
            self.jobs.event(job["id"], "Taken by your PC")
            return self.pc_job(self.jobs.get(job["id"]))
        return None

    def scale_of(self, job):
        s = self.settings.get()
        return imaging.factor_for(job["width"], job["height"], s["upscale_factor"], LONGEST_SIDE, s["max_megapixels"])

    def already_large(self, job):
        """Nothing for Gigapixel to do. With "reduce size" the rest is still done."""
        size = "%.0f MP" % (job["width"] * job["height"] / 1e6)
        if job["mode"] != "upscale_reduce":
            return self.fail(self.jobs.get(job["id"]), "Already %s, too large to upscale within your limit" % size, permanent=True)
        d = self.dir_for(job)
        shutil.copyfile(os.path.join(d, "original"), os.path.join(d, "upscaled"))
        self.jobs.update(job["id"], mode="reduce", state="upscaled", factor=None, note="", error="", attempts=0)
        self.jobs.event(job["id"], "Already %s, so only its size is reduced" % size)
        self.wake.set()

    def pc_job(self, job):
        s = self.settings.get()
        return {"id": job["id"], "filename": job["filename"], "fmt": job["fmt"], "factor": job["factor"],
                "model": s["upscale_model"]}

    def pc_result(self, jid, path):
        """Gigapixel's finished picture is at `path`."""
        job = self.jobs.get(jid)
        info = imaging.probe(path)
        # The same picture, larger, and not more than asked for: the PC may have to take a smaller step. A phone's photo
        # may come back turned upright.
        (short, long), (s, l) = sorted((job["width"], job["height"])), sorted((info["w"], info["h"]))
        by = l / long
        if not 1 < by <= job["factor"] + 0.02 + 2 / long or abs(s - short * by) > 2 + by:
            raise ValueError("expected %dx%d times %s, got %dx%d" % (job["width"], job["height"], job["factor"], info["w"], info["h"]))
        original = os.path.join(self.dir_for(job), "original")
        if os.path.exists(original) and not imaging.same_picture(original, path):
            raise ValueError("this is a different picture")
        os.replace(path, os.path.join(self.dir_for(job), "upscaled"))
        self.jobs.update(jid, state="upscaled", note="", error="", attempts=0, reduced_from_mb=None, reduced_mb=None)
        self.jobs.event(jid, "Upscaled to %dx%d" % (info["w"], info["h"]))
        self.wake.set()

    def pc_failed(self, jid, why):
        self.jobs.update(jid, state="waiting", note="")
        self.fail(self.jobs.get(jid), why, waits=PC_RETRY_WAIT)

    # -- steps
    def step_queued(self, job):
        d = self.dir_for(job)
        src = os.path.join(d, "original")
        if not os.path.exists(src):                 # the extension sends the file; a link is downloaded here
            if job.get("in_library"):
                self.library.download(job["orig_asset"], src)
            elif not job.get("source_url"):
                raise RuntimeError("no picture and no link to download it from")
            else:
                used, _ = fetch(original_url(job["source_url"]), src, job.get("page_url"))
                if not job.get("filename"):
                    self.jobs.update(job["id"], filename=safe_name(urllib.parse.urlsplit(used).path))
                    job = self.jobs.get(job["id"])
        info = imaging.probe(src)
        self.make_thumb(job["id"], src)
        name = safe_name(job.get("filename") or "picture")
        ext = {"jpg": ".jpg", "png": ".png", "webp": ".webp", "gif": ".gif"}.get(info["fmt"], "")
        if ext and not name.lower().endswith(ext) and not (ext == ".jpg" and name.lower().endswith(".jpeg")):
            name = os.path.splitext(name)[0] + ext
        if job.get("in_library"):
            aid, where = job["orig_asset"], "Read from Photos"
        else:
            added = self.library.add(src, name)
            aid = added["id"]
            where = "In Photos" + ("" if added["new"] else " (already there)")
            if job.get("album_id"):
                self.library.add_to_album(job["album_id"], [aid])
                where += ", album %s" % job["album_name"]
        self.jobs.update(job["id"], orig_asset=aid, filename=name, width=info["w"], height=info["h"], fmt=info["fmt"],
                         alpha=int(info["alpha"]))
        self.jobs.event(job["id"], where)
        if job["mode"] == "save":
            self.jobs.update(job["id"], state="finished", error="", attempts=0, finished=time.time())
            self.cleanup(job)
        elif job["mode"] == "reduce":
            shutil.copyfile(src, os.path.join(d, "upscaled"))
            self.jobs.update(job["id"], state="upscaled", error="", attempts=0)
        else:
            factor = self.scale_of(self.jobs.get(job["id"]))
            if not factor:
                return self.already_large(self.jobs.get(job["id"]))
            self.jobs.update(job["id"], state="waiting", factor=factor, error="", attempts=0)

    def step_upscaled(self, job):
        s = self.settings.get()
        d = self.dir_for(job)
        big = os.path.join(d, "upscaled")
        upscaled = job["mode"] != "reduce"
        base = safe_name(os.path.splitext(job["filename"] or "picture")[0] + ("-Upscaled" if upscaled else "-Reduced"))
        if job["mode"] == "upscale":
            fmt = imaging.probe(big)["fmt"]
            out = os.path.join(d, "%s.%s" % (base, {"tiff": "tif"}.get(fmt, fmt)))
            shutil.copyfile(big, out)
        else:
            out = imaging.optimize(big, os.path.join(d, base), s["output_format"], job.get("fmt") or "",
                                   s["webp_quality"], s["jpegli_distance"])
            before, after = os.path.getsize(big), os.path.getsize(out)
            if not upscaled and after >= before:
                self.jobs.update(job["id"], state="finished", note="Already small, nothing changed", error="",
                                 finished=time.time(), attempts=0)
                self.jobs.event(job["id"], "A reduced file would not be smaller")
                self.place(job, [job["orig_asset"]])
                return self.cleanup(job)
            self.jobs.update(job["id"], reduced_from_mb=round(before / 1e6, 1), reduced_mb=round(after / 1e6, 1))
            self.jobs.event(job["id"], "Reduced from %.1f to %.1f MB" % (before / 1e6, after / 1e6))
        fid = self.library.add(out, os.path.basename(out), like=job["orig_asset"])["id"]
        if job.get("album_id"):
            self.place(job, [fid])
        else:
            try:
                self.library.copy_albums(job["orig_asset"], fid)
            except LibraryError:
                pass
        self.jobs.update(job["id"], final_asset=fid)
        if job["drop_original"] and self.drop_original(self.jobs.get(job["id"])):
            pass
        elif s["stack_original"] and fid != job["orig_asset"]:
            try:
                self.library.stack([fid, job["orig_asset"]])
            except LibraryError as e:
                self.jobs.event(job["id"], "Could not stack: %s" % e)
        self.jobs.update(job["id"], final_asset=fid, state="finished", finished=time.time(), error="", attempts=0)
        self.jobs.event(job["id"], "Finished: %s (%.1f MB)" % (os.path.basename(out), os.path.getsize(out) / 1e6))
        self.cleanup(job)

    def place(self, job, ids):
        """Into the albums asked for. A picture that was in Photos moves there with its original, out of the album
        it was once saved into; its other albums stay as they are."""
        if not job.get("album_id"):
            return
        orig = job["orig_asset"]
        if job.get("in_library") and not job["drop_original"]:
            ids = list(dict.fromkeys(ids + [orig]))
        self.library.add_to_album(job["album_id"], ids)
        before = self.jobs.saved_into(orig) if job.get("in_library") else None
        if before and before[0] != job["album_id"]:
            try:
                self.library.remove_from_album(before[0], [orig])
                self.jobs.event(job["id"], "Moved from %s to %s" % (before[1], job["album_name"]))
            except LibraryError as e:         # that album may be gone
                self.jobs.event(job["id"], "Still in %s: %s" % (before[1], e))

    def cleanup(self, job):
        shutil.rmtree(os.path.join(self.work, str(job["id"])), ignore_errors=True)

    # -- one pass over everything waiting
    def tick(self):
        """Do the work that is ready now. Returns True if anything moved."""
        if self.settings.get("paused"):
            return False
        moved = False
        for state, fn in (("queued", self.step_queued), ("upscaled", self.step_upscaled)):
            for job in self.jobs.ready(state):
                if self.stop_flag.is_set():
                    return moved
                try:
                    fn(job)
                    moved = True
                except (LibraryError, OSError, RuntimeError, ValueError) as e:
                    self.fail(job, e)
                except Exception as e:                # anything unexpected: keep the worker alive
                    self.fail(job, "%s: %s" % (type(e).__name__, e))
                    traceback.print_exc()
        return moved

    def run(self):
        while not self.stop_flag.is_set():
            moved = self.tick()
            self.wake.wait(2 if moved else 8)
            self.wake.clear()

    def start(self):
        self.thread = threading.Thread(target=self.run, name="pipeline", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_flag.set()
        self.wake.set()
        if self.thread:
            self.thread.join(30)
