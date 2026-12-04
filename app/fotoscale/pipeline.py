"""The worker: moves each job through its steps and keeps the Immich tags in step with it.

send:    queued -> (download, put in Immich) -> finished
process: queued -> downloaded -> downscaled -> upscaling -> upscaled -> finished
         (pictures already at the target size go downloaded -> upscaled, skipping Topaz)
The original keeps the progress tag (Downloaded, Downscaled, Upscaled). When the finished file is in Immich
it gets "Finished", the original loses its progress tag, and the two are stacked with the finished one on top.
"""

import datetime
import os
import random
import re
import shutil
import threading
import time
import traceback
import urllib.parse
import urllib.request

from . import imaging
from .config import TAGS
from .immich import Immich, ImmichError
from .topaz import NotSignedIn, TopazError, human_gap

IDLE_CLOSE = 300                             # seconds without use before the Topaz browser closes (0.1.6)
RETRY_WAIT = [30, 120, 600]              # seconds before the 2nd, 3rd and 4th try
SAFE = re.compile(r"[^\w.\- ()\[\]]+", re.U)


def safe_name(name, default="picture"):
    name = SAFE.sub("_", os.path.basename(name or "")).strip(" ._") or default
    return name[:150]


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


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
    def __init__(self, jobs, settings, data_dir, topaz_factory=None, immich_factory=None, rng=None):
        self.jobs = jobs
        self.settings = settings
        self.data_dir = data_dir
        self.work = os.path.join(data_dir, "work")
        os.makedirs(self.work, exist_ok=True)
        self.thumbs = os.path.join(data_dir, "thumbs")       # 0.2.6: a small preview per picture, kept after it is done
        os.makedirs(self.thumbs, exist_ok=True)
        self.topaz_factory = topaz_factory
        self.immich_factory = immich_factory or (lambda s: Immich(s["immich_url"], s["immich_key"]))
        self.rng = rng or random.Random()
        self.topaz = None
        self.topaz_used = 0.0                # 0.1.6: when the browser was last needed (it closes after IDLE_CLOSE)
        self.viewers = 0                     # browser views (noVNC) connected right now
        self.topaz_state = {"signed_in": None, "error": "", "checked": 0}
        self.next_submit = 0.0
        self.stop_flag = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.gap = (4.0, 14.0)
        self.commands = []                   # ("signin_check" | "refresh_models" | "open_signin") run in the worker thread
        self.cmd_lock = threading.Lock()

    def command(self, name):
        with self.cmd_lock:
            if name not in self.commands:
                self.commands.append(name)
        self.wake.set()

    def run_commands(self):
        with self.cmd_lock:
            todo, self.commands = self.commands, []
        for name in todo:
            try:
                t = self.get_topaz()
                if name == "signin_check":
                    ok = t.signed_in()
                    self.topaz_state.update(signed_in=bool(ok), error="" if ok else "not signed in", checked=time.time())
                elif name == "open_signin":          # show Topaz in the browser so it can be signed in to
                    t.show()                         # 0.1.4: never reloads a page that is already there
                    self.topaz_state.update(error="", checked=time.time())
                elif name == "refresh_models":
                    self.topaz_state.update(reading=True)          # 0.2.3: the page says so while it reads
                    try:
                        found = t.models()
                    finally:
                        self.topaz_state.update(reading=False)
                    if found:
                        self.settings.update({"topaz_models": found})
                    self.topaz_state.update(signed_in=True, error="", checked=time.time(), models_read=time.time())
            except NotSignedIn as e:
                self.topaz_state.update(signed_in=False, error=str(e), checked=time.time())
            except Exception as e:
                self.topaz_state.update(error="%s: %s" % (type(e).__name__, e), checked=time.time())
                self.close_topaz()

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

    def immich(self):
        return self.immich_factory(self.settings.get())

    def set_tag(self, im, job, asset, new_state, old_state=None):
        root = self.settings.get("tag_root")
        if old_state and old_state in TAGS:
            try:
                im.untag("%s/%s" % (root, TAGS[old_state]), [asset])
            except ImmichError:
                pass
        if new_state in TAGS:
            im.tag("%s/%s" % (root, TAGS[new_state]), [asset])

    def fail(self, job, err, permanent=False):
        attempts = (job.get("attempts") or 0) + 1
        msg = str(err)[:400]
        self.jobs.event(job["id"], "Problem: " + msg)
        if permanent or attempts > len(RETRY_WAIT):
            self.jobs.update(job["id"], state="failed", error=msg, attempts=attempts)
            if job.get("orig_asset"):
                try:
                    im = self.immich()
                    self.set_tag(im, job, job["orig_asset"], "failed", self.tag_state(job))
                except Exception:
                    pass
        else:
            self.jobs.update(job["id"], error=msg, attempts=attempts, next_try=time.time() + RETRY_WAIT[attempts - 1])

    @staticmethod
    def tag_state(job):
        return {"downloaded": "downloaded", "downscaled": "downscaled", "upscaling": "downscaled",
                "upscaled": "upscaled"}.get(job["state"])

    # -- steps
    def step_queued(self, job):
        d = self.dir_for(job)
        src = os.path.join(d, "original")
        if not os.path.exists(src):                 # the extension sends the file; a link is downloaded here
            if not job.get("source_url"):
                raise RuntimeError("no picture and no link to download it from")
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
        im = self.immich()
        taken = job.get("taken") or imaging.taken_date(src) or now_iso()
        up = im.upload(src, "fotoscale-%d-original" % job["id"], taken, filename=name)
        aid = up["id"]
        if job.get("album_id"):
            im.add_to_album(job["album_id"], [aid])
        final_state = "finished" if job["mode"] == "send" else "downloaded"
        self.set_tag(im, job, aid, final_state)
        self.jobs.update(job["id"], orig_asset=aid, filename=name, width=info["w"], height=info["h"], fmt=info["fmt"],
                         alpha=int(info["alpha"]), taken=taken, state=final_state, error="", attempts=0,
                         finished=time.time() if final_state == "finished" else None)
        self.jobs.event(job["id"], "In Immich%s%s" % (" (already there)" if up.get("status") == "duplicate" else "",
                                                      (", album " + job["album_name"]) if job.get("album_name") else ""))
        if final_state == "finished":
            self.cleanup(job)

    def step_downloaded(self, job):
        s = self.settings.get()
        d = self.dir_for(job)
        src = os.path.join(d, "original")
        p = imaging.plan(job["width"], job["height"], s["min_mp"], s["target_mp"], s["max_mp"])
        if p["skip"]:
            shutil.copyfile(src, os.path.join(d, "upscaled"))
            self.jobs.update(job["id"], skip_topaz=1, factor=1, tw=job["width"], th=job["height"], state="upscaled",
                             error="", attempts=0)
            self.jobs.event(job["id"], "Already %.1f MP: Topaz skipped" % (job["width"] * job["height"] / 1e6))
            return
        imaging.downscale(src, os.path.join(d, "downscaled.png"), p["tw"], p["th"], s["downscaler"])
        im = self.immich()
        self.set_tag(im, job, job["orig_asset"], "downscaled", "downloaded")
        self.jobs.update(job["id"], factor=p["factor"], tw=p["tw"], th=p["th"], state="downscaled", error="",
                         attempts=0)
        self.jobs.event(job["id"], "Downscaled to %dx%d (%s), Topaz %dx gives %.1f MP" % (
            p["tw"], p["th"], s["downscaler"], p["factor"], p["result_mp"]))

    def step_downscaled(self, job):
        s = self.settings.get()
        if self.jobs.count("upscaling") >= s["max_in_flight"] or time.time() < self.next_submit:
            return False
        t = self.get_topaz()
        run = t.submit(os.path.join(self.dir_for(job), "downscaled.png"), job["factor"], s["topaz_family"],
                       s["topaz_model"])
        self.next_submit = time.time() + human_gap(self.rng, *self.gap)
        self.jobs.update(job["id"], topaz_run=run, state="upscaling", model=s["topaz_model"], error="", attempts=0)
        self.jobs.event(job["id"], "Sent to Topaz (%s, %dx)" % (s["topaz_model"], job["factor"]))
        return True

    def step_upscaling(self, job):
        t = self.get_topaz()
        st = t.check(job["topaz_run"])
        if st["state"] == "processing":
            if st.get("percent") is not None:
                self.jobs.update(job["id"], note="Topaz %d%%" % st["percent"])
            return False
        if st["state"] == "failed":
            raise TopazError("Topaz says the run failed")
        d = self.dir_for(job)
        got = t.download(job["topaz_run"], d)
        os.replace(got, os.path.join(d, "upscaled"))
        im = self.immich()
        self.set_tag(im, job, job["orig_asset"], "upscaled", "downscaled")
        self.jobs.update(job["id"], state="upscaled", note="", error="", attempts=0)
        self.jobs.event(job["id"], "Upscaled by Topaz and downloaded")
        return True

    def step_upscaled(self, job):
        s = self.settings.get()
        d = self.dir_for(job)
        base = os.path.splitext(job["filename"] or "picture")[0] + ("-Optimized" if job.get("skip_topaz") else "-Upscaled")
        out = imaging.optimize(os.path.join(d, "upscaled"), os.path.join(d, safe_name(base)), s["output_format"],
                               job.get("fmt") or "", s["webp_quality"], s["jpegli_distance"])
        im = self.immich()
        up = im.upload(out, "fotoscale-%d-final" % job["id"], job.get("taken") or now_iso(),
                       filename=os.path.basename(out))
        fid = up["id"]
        if job.get("album_id"):
            im.add_to_album(job["album_id"], [fid])
        else:
            try:
                im.copy_albums(job["orig_asset"], fid)
            except ImmichError:
                pass
        self.set_tag(im, job, fid, "finished")
        prev = "upscaled" if not job.get("skip_topaz") else "downloaded"
        try:
            im.untag("%s/%s" % (s["tag_root"], TAGS[prev]), [job["orig_asset"]])
        except ImmichError:
            pass
        if s["stack_original"] and fid != job["orig_asset"]:
            try:
                im.stack([fid, job["orig_asset"]])
            except ImmichError as e:
                self.jobs.event(job["id"], "Could not stack: %s" % e)
        self.jobs.update(job["id"], final_asset=fid, state="finished", finished=time.time(), error="", attempts=0)
        self.jobs.event(job["id"], "Finished: %s (%.1f MB)" % (os.path.basename(out), os.path.getsize(out) / 1e6))
        self.cleanup(job)

    def cleanup(self, job):
        shutil.rmtree(os.path.join(self.work, str(job["id"])), ignore_errors=True)

    # -- Topaz browser
    def get_topaz(self):
        self.topaz_used = time.time()
        if self.topaz is None:
            if not self.topaz_factory:
                raise TopazError("Topaz is not set up")
            self.topaz = self.topaz_factory(self.settings.get())
        return self.topaz

    def close_topaz(self):
        if self.topaz is not None:
            try:
                self.topaz.stop()
            except Exception:
                pass
            self.topaz = None

    # -- one pass over everything waiting
    def tick(self):
        """Do the work that is ready now. Returns True if anything moved."""
        self.run_commands()
        if self.settings.get("paused"):
            return False
        moved = False
        order = [("queued", self.step_queued), ("downloaded", self.step_downloaded),
                 ("upscaled", self.step_upscaled), ("upscaling", self.step_upscaling),
                 ("downscaled", self.step_downscaled)]
        for state, fn in order:
            for job in self.jobs.ready(state):
                if self.stop_flag.is_set():
                    return moved
                try:
                    r = fn(job)
                    moved = moved or r is not False
                    if state == "downscaled" and r is False:
                        break                        # Topaz is full or a pause between runs is due
                    if state in ("upscaling", "downscaled"):
                        self.topaz_state.update(signed_in=True, error="")
                except NotSignedIn as e:
                    self.topaz_state.update(signed_in=False, error=str(e))
                    self.jobs.update(job["id"], note="Waiting for Topaz sign-in")
                    break
                except (TopazError, ImmichError, OSError, RuntimeError, ValueError) as e:
                    self.fail(job, e)
                    if isinstance(e, TopazError):
                        self.close_topaz()           # start the browser afresh next time
                except Exception as e:                # anything unexpected: keep the worker alive
                    self.fail(job, "%s: %s" % (type(e).__name__, e))
                    traceback.print_exc()
                    if state in ("upscaling", "downscaled"):
                        # 0.2.5: a browser that closed or crashed (TargetClosedError) is started afresh next time;
                        # before, every retry reused the dead one and failed the same way
                        self.close_topaz()
        return moved

    def idle_close(self, now=None):
        """0.1.6: with the Topaz page open, Chromium keeps one processor core about 60% busy even when nothing happens
        (the server has no graphics card, so it draws everything itself). Close it after IDLE_CLOSE seconds without
        use, unless pictures are waiting for Topaz or someone is looking at it; it opens again when needed, still
        signed in (the browser profile is kept)."""
        if self.topaz is None or self.viewers > 0:
            return False
        if self.jobs.count("downscaled") or self.jobs.count("upscaling"):
            return False
        if (now or time.time()) - self.topaz_used < IDLE_CLOSE:
            return False
        self.close_topaz()
        return True

    def run(self):
        while not self.stop_flag.is_set():
            moved = self.tick()
            try:
                self.idle_close()
            except Exception:
                pass
            self.wake.wait(2 if moved else 8)
            self.wake.clear()
        self.close_topaz()

    def start(self):
        self.thread = threading.Thread(target=self.run, name="pipeline", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_flag.set()
        self.wake.set()
        if self.thread:
            self.thread.join(30)
