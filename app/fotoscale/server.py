"""The web page and API.

Behind the Harrbor sign-in:  /  /api/*
For Harrbor on the PC, through Harrbor's own server: /api/pc*
With a Foto Scale token instead (browser extension, phone share sheet; let through by harrbor-routes.yml in the Harrbor repo):
  /api/ext/ping  /api/ext/albums  /api/ext/capture  /api/ext/jobs  /api/ext/jobs/<id>/thumb
"""

import hmac
import os
import time

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.responses import FileResponse, Response, JSONResponse, PlainTextResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import VERSION
from .config import (CHOICES, FACTORS, MODELS, MODES, OLD_MODES, ORDERS, OUTPUT_FORMATS, SHARE, SettingsError,
                     album_label)
from .db import ACTIVE, STATES, to_json
from .immich import ImmichError
from .pipeline import safe_name

STATIC = os.path.join(os.path.dirname(__file__), "static")
# 0.2.0: the browser extension (Chrome, Edge, Firefox), next to the app in the image (/app/extension)
EXTENSION = os.environ.get("FOTOSCALE_EXTENSION") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "extension")


# 0.2.1: Mozilla's signed copy for Firefox, put next to the app by the release build (empty settings: you connect it
# from the Devices page). Signed files cannot be changed, so it is served exactly as it is.
EXTENSION_SIGNED = os.environ.get("FOTOSCALE_EXTENSION_SIGNED") or os.path.join(os.path.dirname(EXTENSION), "extension-signed")


def signed_firefox():
    f = os.path.join(EXTENSION_SIGNED, "foto-scale-firefox.xpi")
    return f if os.path.isfile(f) and os.path.getsize(f) > 0 else None


def extension_zip(kind, address, token):
    """The extension as a download, set up for this Foto Scale (address and token in config.json).
    chrome: a .zip holding one folder, for "Load unpacked" in Chrome and Edge. firefox: an .xpi (manifest at the top)."""
    import io, json, zipfile
    buf = io.BytesIO()
    top = "foto-scale-extension/" if kind == "chrome" else ""
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(EXTENSION):
            dirs.sort()
            for n in sorted(files):
                full = os.path.join(root, n)
                rel = os.path.relpath(full, EXTENSION).replace(os.sep, "/")
                if rel == "config.json" or n.startswith("."):
                    continue
                z.write(full, top + rel)
        z.writestr(top + "config.json", json.dumps({"address": address, "token": token}, indent=1) + "\n")
    return buf.getvalue()
MAX_UPLOAD = 200 * 1024 * 1024


def err(msg, status=400):
    return JSONResponse({"error": msg}, status_code=status)


def create_app(ctx):
    """ctx: object with .settings, .jobs, .pipeline, .data_dir"""
    albums_cache = {"at": 0, "list": [], "error": ""}

    def get_albums(force=False):
        if force or time.time() - albums_cache["at"] > 60:
            try:
                albums_cache.update(list=ctx.pipeline.immich().albums(), error="", at=time.time())
            except ImmichError as e:
                albums_cache.update(error=str(e), at=time.time())
        return albums_cache

    def token_ok(request):
        tok = request.headers.get("x-foto-scale-token") or request.query_params.get("token") or ""
        return bool(tok) and hmac.compare_digest(tok, ctx.settings.get("capture_token"))

    async def new_job(request, mode, album_id, filename, url, page_url, data=None):
        mode = OLD_MODES.get(mode, mode)
        if mode not in MODES:
            return err("mode must be one of " + ", ".join(MODES))
        if not data and not url:
            return err("send a picture or a link to one")
        if url and not str(url).startswith(("http://", "https://")):
            return err("the link must start with http:// or https://")
        album_name = ""
        if album_id:
            match = [a for a in get_albums()["list"] if a["id"] == album_id]
            if not match:
                match = [a for a in get_albums(force=True)["list"] if a["id"] == album_id]
            if not match:
                return err("no album with that id", 404)
            album_name = match[0]["name"]
        jid = ctx.jobs.add(mode=mode, album_id=album_id or None, album_name=album_name, source_url=url or None,
                           page_url=page_url or None, filename=safe_name(filename) if filename else None)
        if data:
            d = ctx.pipeline.dir_for({"id": jid})
            with open(os.path.join(d, "original"), "wb") as f:
                f.write(data)
            await run_in_threadpool(ctx.pipeline.make_thumb, jid, os.path.join(d, "original"))   # 0.2.6: preview now
        ctx.pipeline.wake.set()
        return JSONResponse({"ok": True, "job": jid, "album": album_name or None}, status_code=201)

    async def read_capture(request):
        ctype = request.headers.get("content-type", "")
        if ctype.startswith("multipart/form-data"):
            form = await request.form(max_part_size=MAX_UPLOAD)
            f = form.get("file")
            data = await f.read() if f is not None and hasattr(f, "read") else None
            name = form.get("filename") or (getattr(f, "filename", None) if f is not None else None)
            return (form.get("mode"), form.get("album") or "", name, form.get("url"), form.get("page"), data)
        try:
            j = await request.json()
        except Exception:
            return None
        return (j.get("mode"), j.get("album") or "", j.get("filename"), j.get("url"), j.get("page"), None)

    # -- token routes
    async def ext_ping(request):
        if not token_ok(request):
            return err("wrong or missing token", 401)
        return JSONResponse({"ok": True, "app": "Foto Scale", "version": VERSION})

    async def ext_albums(request):
        if not token_ok(request):
            return err("wrong or missing token", 401)
        a = get_albums()
        return JSONResponse({"albums": a["list"], "error": a["error"] or None})

    async def ext_capture(request):
        if not token_ok(request):
            return err("wrong or missing token", 401)
        args = await read_capture(request)
        if args is None:
            return err("send JSON or a form")
        return await new_job(request, *args)

    # 0.2.6: how pictures are getting on (Harrbor's notifications) and their previews
    def job_brief(j):
        return {"id": j["id"], "state": j["state"], "mode": j["mode"], "note": j.get("note") or "",
                "error": j.get("error") or "", "album": j.get("album_name") or "", "filename": j.get("filename") or "",
                "thumb": has_thumb(j)}

    def has_thumb(j):
        return os.path.exists(ctx.pipeline.thumb_path(j["id"])) or bool(
            (j.get("final_asset") or j.get("orig_asset")) and ctx.settings.get("immich_key"))

    def thumb_file(j):
        """The job's preview: kept from when it came in, else made once from Immich's own preview (pictures from
        before 0.2.6), else None."""
        path = ctx.pipeline.thumb_path(j["id"])
        if os.path.exists(path):
            return path
        for aid in (j.get("final_asset"), j.get("orig_asset")):
            if not aid:
                continue
            try:
                raw = ctx.pipeline.immich().thumbnail(aid)
                tmp = path + ".src"
                with open(tmp, "wb") as f:
                    f.write(raw)
                try:
                    ok = ctx.pipeline.make_thumb(j["id"], tmp)
                finally:
                    os.remove(tmp)
                if ok:
                    return path
            except ImmichError:
                continue
        return None

    async def send_thumb(jid):
        j = ctx.jobs.get(jid)
        if not j:
            return err("no such job", 404)
        path = await run_in_threadpool(thumb_file, j)
        if not path:
            return err("no preview yet", 404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    async def ext_jobs(request):
        if not token_ok(request):
            return err("wrong or missing token", 401)
        ids = []
        for part in (request.query_params.get("ids") or "").split(","):
            if part.strip().isdigit() and len(ids) < 100:
                ids.append(int(part))
        out = []
        for jid in ids:
            j = ctx.jobs.get(jid)
            out.append(job_brief(j) if j else {"id": jid, "state": "gone"})
        return JSONResponse({"jobs": out})

    async def ext_thumb(request):
        if not token_ok(request):
            return err("wrong or missing token", 401)
        return await send_thumb(int(request.path_params["jid"]))

    async def job_thumb(request):
        return await send_thumb(int(request.path_params["jid"]))

    # -- page routes (Harrbor sign-in)
    async def index(request):
        return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})

    async def health(request):
        return JSONResponse({"ok": True, "version": VERSION})

    async def status(request):
        """?view=todo|finished|failed&page=2 gives one page; without a view, ?limit= says how many finished ones."""
        s = ctx.settings.public()
        view = request.query_params.get("view")
        if view in ctx.jobs.VIEWS:
            number = request.query_params.get("page") or "1"
            jobs, page, pages = ctx.jobs.page(view, int(number) if number.isdigit() else 1, s["per_page"])
        else:
            view, page, pages, jobs = "", 1, 1, ctx.jobs.queue(int(request.query_params.get("limit", 60)))
        return JSONResponse({
            "view": view, "page": page, "pages": pages, "progress": ctx.jobs.last_progress(), "remind_hours": s["remind_hours"],
            "version": VERSION, "counts": ctx.jobs.counts(), "states": STATES, "active": ACTIVE,
            "jobs": [dict(to_json(j), thumb=has_thumb(j)) for j in jobs],
            "pc": {"seen": ctx.pipeline.pc_seen, "problem": ctx.pipeline.pc_problem}, "paused": s["paused"],
            "immich_ready": bool(ctx.settings.get("immich_key")),
        })

    async def job_detail(request):
        j = ctx.jobs.get(int(request.path_params["jid"]))
        if not j:
            return err("no such job", 404)
        j = to_json(j)
        j["events"] = ctx.jobs.events(j["id"])
        return JSONResponse(j)

    async def job_retry(request):
        jid = int(request.path_params["jid"])
        j = ctx.jobs.get(jid)
        if not j:
            return err("no such job", 404)
        if j["state"] != "failed":
            return err("only failed jobs can be retried")
        # carry on from the last step that finished
        d = os.path.join(ctx.pipeline.work, str(jid))
        back = "queued"
        if j.get("orig_asset"):
            if os.path.exists(os.path.join(d, "upscaled")):
                back = "upscaled"
            elif j.get("factor") and os.path.exists(os.path.join(d, "original")):
                back = "waiting"
            else:                            # read it back from Immich
                ctx.jobs.update(jid, in_immich=1)
        ctx.jobs.update(jid, state=back, attempts=0, error="", next_try=0)
        ctx.jobs.event(jid, "Retry from: " + back)
        ctx.pipeline.wake.set()
        return JSONResponse({"ok": True, "state": back})

    async def job_delete(request):
        jid = int(request.path_params["jid"])
        j = ctx.jobs.get(jid)
        if not j:
            return err("no such job", 404)
        if j.get("orig_asset") and ctx.pipeline.tag_state(j):
            try:                                 # it no longer waits in Immich either
                await run_in_threadpool(lambda: ctx.pipeline.set_tag(ctx.pipeline.immich(), j, j["orig_asset"], None, "waiting"))
            except ImmichError:
                pass
        ctx.pipeline.cleanup(j)
        ctx.pipeline.drop_thumb(jid)
        ctx.jobs.delete(jid)
        return JSONResponse({"ok": True})

    async def upload(request):
        args = await read_capture(request)
        if args is None:
            return err("send a form")
        return await new_job(request, *args)

    async def settings_get(request):
        return JSONResponse({"settings": ctx.settings.public(), "models": MODELS, "factors": FACTORS,
                             "output_formats": OUTPUT_FORMATS})

    async def settings_put(request):
        try:
            body = await request.json()
            ctx.settings.update(body if isinstance(body, dict) else {})
        except SettingsError as e:
            return err(str(e))
        except ValueError:
            return err("send JSON")
        ctx.pipeline.wake.set()
        return JSONResponse({"ok": True, "settings": ctx.settings.public()})

    async def settings_token(request):
        return JSONResponse({"ok": True, "token": ctx.settings.new_token()})

    async def albums(request):
        a = get_albums(force=request.query_params.get("refresh") == "1")
        return JSONResponse({"albums": a["list"], "error": a["error"] or None})

    async def immich_test(request):
        try:
            ctx.pipeline.immich().ping()
            n = len(get_albums(force=True)["list"])
        except ImmichError as e:
            return JSONResponse({"ok": False, "error": str(e)})
        return JSONResponse({"ok": True, "albums": n})

    async def choices(request):
        s = ctx.settings.get()
        return JSONResponse({"choices": CHOICES, "share": [c for c in CHOICES if c["id"] in SHARE],
                             # What the phone does without asking; None when it should ask.
                             "direct": None if s["share_ask"] else {"choice": s["share_mode"], "album": s["share_album"]}})

    # -- tags in Immich that name an album. They live in Immich only, so both sides always show the same.
    def list_album_tags():
        root = ctx.settings.get("tag_root")
        out = []
        for full, tid in sorted(ctx.pipeline.immich().all_tags().items(), key=lambda t: t[0].lower()):
            for label, mode in ORDERS.items():
                below = "%s/%s/" % (root, label)
                if full.startswith(below):
                    out.append({"id": tid, "mode": mode, "album": full[len(below):], "tag": full})
        return out

    async def album_tags(request):
        try:
            if request.method == "POST":
                b = await request.json()
                label = next((k for k, v in ORDERS.items() if v == b.get("mode")), None)
                album = next((a for a in get_albums(force=True)["list"] if a["id"] == b.get("album")), None)
                if not label or not album:
                    return err("choose what to do and an album")
                name = "%s/%s/%s" % (ctx.settings.get("tag_root"), label, album_label(album["name"]))
                await run_in_threadpool(lambda: ctx.pipeline.immich().tag_id(name))
                ctx.jobs.keep_album_tag(album["id"], b["mode"], album_label(album["name"]))
            elif request.method == "DELETE":
                tid = request.path_params["tid"]
                gone = next((t for t in await run_in_threadpool(list_album_tags) if t["id"] == tid), None)
                if not gone:
                    return err("no such tag", 404)
                for t in ctx.jobs.album_tags():      # so it is not made again
                    if (t["mode"], t["label"]) == (gone["mode"], gone["album"]):
                        ctx.jobs.keep_album_tag(t["album"], t["mode"], t["label"], removed=1)
                await run_in_threadpool(lambda: ctx.pipeline.immich().delete_tag(tid))
            return JSONResponse({"tags": await run_in_threadpool(list_album_tags)})
        except ImmichError as e:
            return err(str(e), 502)

    # -- Harrbor on the PC, which works Gigapixel
    async def pc_state(request):
        """What waits, and what this PC already took (after a restart it goes on with those)."""
        ctx.pipeline.pc_seen = time.time()
        return JSONResponse({"waiting": ctx.jobs.count("waiting"), "paused": ctx.settings.get("paused"),
                             "problem": ctx.pipeline.pc_problem,
                             "taken": [ctx.pipeline.pc_job(j) for j in reversed(ctx.jobs.list(5000, ["upscaling"]))]})

    async def pc_next(request):
        return JSONResponse({"job": ctx.pipeline.pc_next()})

    def taken(request):
        j = ctx.jobs.get(int(request.path_params["jid"]))
        return j if j and j["state"] == "upscaling" else None

    async def pc_picture(request):
        j = taken(request)
        path = j and os.path.join(ctx.pipeline.work, str(j["id"]), "original")
        if not path or not os.path.exists(path):
            return err("not one of yours", 404)
        return FileResponse(path, media_type="application/octet-stream")

    async def pc_note(request):
        """{"note": "..."} while it works, {"failed": "..."} when it did not, {"back": true} to give it back."""
        b = await request.json()
        ctx.pipeline.pc_seen = time.time()
        if "problem" in b:                       # about Gigapixel itself, not one picture
            ctx.pipeline.pc_problem = str(b["problem"])[:200]
            return JSONResponse({"ok": True})
        j = taken(request)
        if not j:
            return err("not one of yours", 404)
        if b.get("back"):
            ctx.jobs.update(j["id"], state="waiting", note="")
        elif b.get("failed"):
            await run_in_threadpool(ctx.pipeline.pc_failed, j["id"], str(b["failed"])[:300])
        else:
            ctx.jobs.update(j["id"], note=str(b.get("note") or "")[:100])
        return JSONResponse({"ok": True})

    async def pc_result(request):
        j = taken(request)
        if not j:
            return err("not one of yours", 404)
        part = os.path.join(ctx.pipeline.dir_for(j), "result.part")
        with open(part, "wb") as f:
            async for piece in request.stream():
                f.write(piece)
        try:
            await run_in_threadpool(ctx.pipeline.pc_result, j["id"], part)
        except Exception as e:                   # not a picture, or not the one expected
            if os.path.exists(part):
                os.remove(part)
            return err("this is not the finished picture: %s" % e)
        return JSONResponse({"ok": True})

    async def extension_download(request):
        kind = request.path_params["kind"]
        if kind not in ("chrome", "firefox"):
            return err("unknown extension", 404)
        if not os.path.exists(os.path.join(EXTENSION, "manifest.json")):
            return err("the extension is not part of this copy of Foto Scale", 404)
        address = (request.query_params.get("address") or "").strip().rstrip("/")
        if not address:
            address = "%s://%s" % (request.headers.get("x-forwarded-proto") or request.url.scheme,
                                   request.headers.get("x-forwarded-host") or request.headers.get("host") or "")
        if not address.startswith(("http://", "https://")) or any(c in address for c in " \"'<>"):
            return err("the address must start with http:// or https://")
        if kind == "firefox" and signed_firefox():
            with open(signed_firefox(), "rb") as f:
                data = f.read()
        else:
            data = extension_zip(kind, address, ctx.settings.get("capture_token"))
        name = "foto-scale-%s-%s.%s" % ("chrome-edge" if kind == "chrome" else "firefox", VERSION,
                                        "zip" if kind == "chrome" else "xpi")
        # 0.2.3: ?install=1 (desktop Firefox): no "attachment", so Firefox offers to install it instead of saving it
        how = "inline" if kind == "firefox" and request.query_params.get("install") == "1" else "attachment"
        return Response(data, media_type="application/zip" if kind == "chrome" else "application/x-xpinstall",
                        headers={"Content-Disposition": '%s; filename="%s"' % (how, name), "Cache-Control": "no-store"})

    async def extension_info(request):
        return JSONResponse({"version": VERSION, "firefox_signed": bool(signed_firefox())})

    async def capture_token(request):
        return JSONResponse({"token": ctx.settings.get("capture_token")})

    routes = [
        Route("/", index),
        Route("/api/health", health),
        Route("/api/status", status),
        Route("/api/jobs/{jid:int}", job_detail),
        Route("/api/jobs/{jid:int}/retry", job_retry, methods=["POST"]),
        Route("/api/jobs/{jid:int}/thumb", job_thumb),
        Route("/api/jobs/{jid:int}", job_delete, methods=["DELETE"]),
        Route("/api/upload", upload, methods=["POST"]),
        Route("/api/settings", settings_get),
        Route("/api/settings", settings_put, methods=["PUT"]),
        Route("/api/settings/token", settings_token, methods=["POST"]),
        Route("/api/settings/token", capture_token),
        Route("/api/albums", albums),
        Route("/api/immich/test", immich_test, methods=["POST"]),
        Route("/api/choices", choices),
        Route("/api/album-tags", album_tags, methods=["GET", "POST"]),
        Route("/api/album-tags/{tid}", album_tags, methods=["DELETE"]),
        Route("/api/pc", pc_state),
        Route("/api/pc", pc_note, methods=["POST"]),
        Route("/api/pc/next", pc_next, methods=["POST"]),
        Route("/api/pc/jobs/{jid:int}/picture", pc_picture),
        Route("/api/pc/jobs/{jid:int}", pc_note, methods=["POST"]),
        Route("/api/pc/jobs/{jid:int}/result", pc_result, methods=["PUT"]),
        Route("/api/extension", extension_info),
        Route("/api/extension/{kind}", extension_download),
        Route("/api/ext/ping", ext_ping),
        Route("/api/ext/albums", ext_albums),
        Route("/api/ext/capture", ext_capture, methods=["POST"]),
        Route("/api/ext/jobs", ext_jobs),
        Route("/api/ext/jobs/{jid:int}/thumb", ext_thumb),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ]
    app = Starlette(routes=routes, middleware=[Middleware(NoStore)])
    app.state.ctx = ctx
    return app


class NoStore:
    """API answers are never cached (the page polls them)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/") or scope["path"].endswith("/thumb"):
            return await self.app(scope, receive, send)          # 0.2.6: previews may be kept by the browser

        async def wrapped(msg):
            if msg["type"] == "http.response.start":
                headers = [(k, v) for k, v in msg.get("headers", []) if k.lower() != b"cache-control"]
                headers.append((b"cache-control", b"no-store"))
                msg = dict(msg, headers=headers)
            await send(msg)
        return await self.app(scope, receive, wrapped)


def text(msg, status=200):
    return PlainTextResponse(msg, status_code=status)
