"""A stand-in for what Harrbor's Photos answers the worker (server/harrbor-api/worker_library.py in Harrbor's repo)."""

import hashlib
import io
import uuid

from PIL import Image
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

TOKEN = "worker-token"


class FakePhotos:
    def __init__(self):
        self.pictures = {}        # id -> {name, data, when, checksum}
        self.albums = {"alb-1": {"name": "Artwork", "inside": set()}, "alb-2": {"name": "Wallpapers", "inside": set()}}
        self.trash = set()
        self.stacks = []          # [ids], first on top
        self.fail_next = {}       # path prefix -> status
        self.small_calls = 0

    def put(self, name, data, when="now"):
        check = hashlib.sha1(data).hexdigest()
        for pid, p in self.pictures.items():
            if p["checksum"] == check:
                return {"id": pid, "new": False}
        pid = str(uuid.uuid4())
        self.pictures[pid] = {"name": name, "data": data, "when": when, "checksum": check}
        return {"id": pid, "new": True}

    def app(self):
        def guard(fn):
            async def wrapped(request):
                path = request.url.path.replace("/api/v1/worker", "")
                for prefix, status in list(self.fail_next.items()):
                    if path.startswith(prefix):
                        del self.fail_next[prefix]
                        return JSONResponse({"detail": "forced failure"}, status_code=status)
                if request.headers.get("x-worker-token") != TOKEN:
                    return JSONResponse({"detail": "Not for you."}, status_code=401)
                pid = request.path_params.get("pid")
                if pid and pid not in self.pictures and request.method == "GET" and not path.endswith(pid):
                    return JSONResponse({"detail": "This picture is not there any more."}, status_code=404)
                return await fn(request)
            return wrapped

        async def albums(request):
            return JSONResponse({"albums": [{"id": k, "name": a["name"]} for k, a in self.albums.items()]})

        async def album(request):
            a = self.albums.get(request.path_params["aid"])
            if not a:
                return JSONResponse({"detail": "There is no such album."}, status_code=404)
            b = await request.json()
            (a["inside"].update if b["on"] else a["inside"].difference_update)(b["pictures"])
            return JSONResponse({"done": True})

        async def add(request):
            like = self.pictures.get(request.query_params.get("like"))
            return JSONResponse(self.put(request.query_params["name"], await request.body(), like["when"] if like else "now"))

        async def there(request):
            pid = request.path_params["pid"]
            return JSONResponse({"there": pid in self.pictures and pid not in self.trash})

        async def file(request):
            return Response(self.pictures[request.path_params["pid"]]["data"])

        async def small(request):
            self.small_calls += 1
            with Image.open(io.BytesIO(self.pictures[request.path_params["pid"]]["data"])) as im:
                im = im.convert("RGB")
                im.thumbnail((250, 250))
                out = io.BytesIO()
                im.save(out, "WEBP")
            return Response(out.getvalue())

        async def copy(request):
            for a in self.albums.values():
                if request.path_params["pid"] in a["inside"]:
                    a["inside"].update((await request.json())["pictures"])
            return JSONResponse({"done": True})

        async def stacks(request):
            ids = (await request.json())["pictures"]
            self.stacks = [s for s in self.stacks if not set(s) & set(ids)] + [ids]
            return JSONResponse({"done": True})

        async def trash(request):
            self.trash.update((await request.json())["pictures"])
            return JSONResponse({"done": True})

        w = "/api/v1/worker"
        return Starlette(routes=[
            Route(w + "/albums", guard(albums)),
            Route(w + "/albums/{aid}", guard(album), methods=["POST"]),
            Route(w + "/pictures", guard(add), methods=["PUT"]),
            Route(w + "/pictures/{pid}", guard(there)),
            Route(w + "/pictures/{pid}/file", guard(file)),
            Route(w + "/pictures/{pid}/small", guard(small)),
            Route(w + "/pictures/{pid}/albums", guard(copy), methods=["POST"]),
            Route(w + "/stacks", guard(stacks), methods=["POST"]),
            Route(w + "/trash", guard(trash), methods=["POST"]),
        ])
