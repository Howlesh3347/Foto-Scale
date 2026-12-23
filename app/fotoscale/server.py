"""The web page and API.

Behind the Harrbor sign-in:  /  /api/*
With a Foto Scale token instead (browser extension, phone share sheet; let through by harrbor-routes.yml in the Harrbor repo):
  /api/ext/ping  /api/ext/albums  /api/ext/capture  /api/ext/jobs  /api/ext/jobs/<id>/thumb
"""

import asyncio
import hmac
import os
import time

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.responses import FileResponse, Response, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles

from . import VERSION
from .config import DOWNSCALERS, OUTPUT_FORMATS, SettingsError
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
        if mode not in ("send", "process"):
            return err("mode must be send or process")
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
        s = ctx.settings.public()
        return JSONResponse({
            "version": VERSION, "counts": ctx.jobs.counts(), "states": STATES, "active": ACTIVE,
            "jobs": [dict(to_json(j), thumb=has_thumb(j)) for j in ctx.jobs.list(int(request.query_params.get("limit", 60)))],
            "topaz": ctx.pipeline.topaz_state, "paused": s["paused"],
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
        back = "queued"
        if j.get("orig_asset"):
            back = "downloaded"
            d = os.path.join(ctx.pipeline.work, str(jid))
            if os.path.exists(os.path.join(d, "upscaled")):
                back = "upscaled"
            elif os.path.exists(os.path.join(d, "downscaled.png")):
                back = "downscaled"
            if not os.path.exists(os.path.join(d, "original")):
                os.makedirs(d, exist_ok=True)
                try:
                    ctx.pipeline.immich().download(j["orig_asset"], os.path.join(d, "original"))
                except ImmichError as e:
                    return err(str(e), 502)
        ctx.jobs.update(jid, state=back, attempts=0, error="", next_try=0)
        ctx.jobs.event(jid, "Retry from: " + back)
        ctx.pipeline.wake.set()
        return JSONResponse({"ok": True, "state": back})

    async def job_delete(request):
        jid = int(request.path_params["jid"])
        j = ctx.jobs.get(jid)
        if not j:
            return err("no such job", 404)
        if j["state"] == "upscaling":
            return err("this picture is in Topaz right now; wait for it to finish")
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
        return JSONResponse({"settings": ctx.settings.public(), "downscalers": DOWNSCALERS,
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

    async def topaz_cmd(request):
        name = request.path_params["cmd"]
        if name not in ("signin_check", "refresh_models", "open_signin"):
            return err("unknown command", 404)
        ctx.pipeline.command(name)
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

    novnc = os.environ.get("FOTOSCALE_NOVNC", "/usr/share/novnc")
    have_vnc = os.path.exists(os.path.join(novnc, "vnc.html"))

    async def vnc_index(request):
        if not have_vnc:
            return HTMLResponse("<p style='font-family:system-ui'>The Topaz browser view is only available inside the "
                                "Foto Scale app on your server.</p>", status_code=404)
        ctx.pipeline.command("open_signin")      # 0.1.4: opening the view opens the browser (see vnc_ws)
        return RedirectResponse("/vnc/vnc.html?path=vnc/websockify&autoconnect=1&resize=scale&reconnect=1"
                                "&show_dot=1&quality=6&compression=6", status_code=302)

    async def vnc_html(request):
        """0.1.5: noVNC's page opened without its settings (a reload, a bookmark, going back) showed a Connect button
        that tried the wrong address. Send it through /vnc/, which adds them and opens the Topaz browser."""
        if "path" not in request.query_params:
            return RedirectResponse("/vnc/", status_code=302)
        return FileResponse(os.path.join(novnc, "vnc.html"), media_type="text/html")

    async def vnc_ws(ws):
        """noVNC's connection, passed to the VNC server inside the container (never reachable from outside)."""
        try:
            import websockets
        except ImportError:
            await ws.close(code=1011)
            return
        sub = "binary" if "binary" in (ws.scope.get("subprotocols") or []) else None
        await ws.accept(subprotocol=sub)
        # 0.1.4: the view connecting is what opens the browser. The button's own request used to do it, but Harrbor
        # (and other app windows) open the view in the same tab, which cut that request off: a black screen.
        ctx.pipeline.command("open_signin")
        ctx.pipeline.viewers += 1                # 0.1.6: the browser stays open while someone is looking at it
        try:
            async with websockets.connect("ws://127.0.0.1:%s" % os.environ.get("FOTOSCALE_VNC_WS", "6080"),
                                          subprotocols=["binary"], max_size=None, open_timeout=10) as up:
                async def to_vnc():
                    while True:
                        m = await ws.receive()
                        if m["type"] == "websocket.disconnect":
                            return
                        if m.get("bytes") is not None:
                            await up.send(m["bytes"])
                        elif m.get("text") is not None:
                            await up.send(m["text"])

                async def to_page():
                    async for m in up:
                        if isinstance(m, bytes):
                            await ws.send_bytes(m)
                        else:
                            await ws.send_text(m)
                tasks = [asyncio.create_task(to_vnc()), asyncio.create_task(to_page())]
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in tasks:
                    t.cancel()
        except Exception:
            pass
        try:
            await ws.close()
        except Exception:
            pass
        finally:
            ctx.pipeline.viewers = max(0, ctx.pipeline.viewers - 1)
            ctx.pipeline.topaz_used = time.time()     # five more minutes after the view closes

    routes = [
        Route("/", index),
        Route("/vnc/", vnc_index),
        WebSocketRoute("/vnc/websockify", vnc_ws),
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
        Route("/api/topaz/{cmd}", topaz_cmd, methods=["POST"]),
        Route("/api/extension", extension_info),
        Route("/api/extension/{kind}", extension_download),
        Route("/api/ext/ping", ext_ping),
        Route("/api/ext/albums", ext_albums),
        Route("/api/ext/capture", ext_capture, methods=["POST"]),
        Route("/api/ext/jobs", ext_jobs),
        Route("/api/ext/jobs/{jid:int}/thumb", ext_thumb),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ]
    if have_vnc:
        routes.append(Route("/vnc/vnc.html", vnc_html))
        routes.append(Mount("/vnc", StaticFiles(directory=novnc), name="vnc"))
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
