"""A stand-in for the parts of the Immich API Foto Scale uses (same paths, bodies and answers as Immich v2/v3)."""

import hashlib
import io
import uuid

from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

KEY = "test-immich-key"


class FakeImmich:
    def __init__(self):
        self.assets = {}          # id -> {name, data, created, device_asset_id, checksum}
        self.albums = {"alb-1": {"albumName": "Artwork", "assets": set()}, "alb-2": {"albumName": "Wallpapers", "assets": set()}}
        self.tags = {}            # id -> value
        self.tagged = {}          # tag id -> set(asset ids)
        self.trash = set()
        self.stacks = []          # [asset ids], first on top
        self.calls = []           # (method, path)
        self.fail_next = {}       # path prefix -> status, to test error handling

    # -- helpers for tests
    def tag_names(self, aid):
        return sorted(self.tags[t] for t, ids in self.tagged.items() if aid in ids)

    def by_name(self, name):
        return [a for a in self.assets.values() if a["name"] == name]

    def app(self):
        def auth(request):
            return request.headers.get("x-api-key") == KEY

        def guard(fn):
            async def wrapped(request):
                self.calls.append((request.method, request.url.path))
                for prefix, status in list(self.fail_next.items()):
                    if request.url.path.startswith(prefix):
                        del self.fail_next[prefix]
                        return JSONResponse({"message": "forced failure"}, status_code=status)
                if not auth(request):
                    return JSONResponse({"message": "Invalid API key"}, status_code=401)
                return await fn(request)
            return wrapped

        async def ping(request):
            return JSONResponse({"res": "pong"})

        async def albums(request):
            return JSONResponse([{"id": k, "albumName": v["albumName"], "assetCount": len(v["assets"])}
                                 for k, v in self.albums.items()])

        async def upload(request):
            form = await request.form()
            f = form.get("assetData")
            for req in ("deviceAssetId", "deviceId", "fileCreatedAt", "fileModifiedAt"):
                if not form.get(req):
                    return JSONResponse({"message": [req + " should not be empty"]}, status_code=400)
            data = await f.read()
            chk = hashlib.sha1(data).hexdigest()
            for aid, a in self.assets.items():
                if a["checksum"] == chk:
                    return JSONResponse({"id": aid, "status": "duplicate"}, status_code=200)
            aid = str(uuid.uuid4())
            self.assets[aid] = {"id": aid, "name": f.filename, "data": data, "created": form.get("fileCreatedAt"),
                                "device_asset_id": form.get("deviceAssetId"), "checksum": chk}
            return JSONResponse({"id": aid, "status": "created"}, status_code=201)

        async def asset(request):
            a = self.assets.get(request.path_params["aid"])
            if not a:
                return JSONResponse({"message": "Not found"}, status_code=400)
            return JSONResponse({"id": a["id"], "originalFileName": a["name"], "fileCreatedAt": a["created"],
                                 "isTrashed": a["id"] in self.trash})

        async def assets_delete(request):
            b = await request.json()
            assert b["force"] is False, "nothing is ever deleted for good"
            self.trash.update(b["ids"])
            return Response(status_code=204)

        async def album_create(request):
            aid = "alb-%d" % (len(self.albums) + 1)
            self.albums[aid] = {"albumName": (await request.json())["albumName"], "assets": set()}
            return JSONResponse({"id": aid, "albumName": self.albums[aid]["albumName"]}, status_code=201)

        async def album_remove(request):
            al = self.albums.get(request.path_params["aid"])
            if not al:
                return JSONResponse({"message": "Not found"}, status_code=400)
            ids = (await request.json())["ids"]
            al["assets"].difference_update(ids)
            return JSONResponse([{"id": i, "success": True} for i in ids])

        async def original(request):
            a = self.assets.get(request.path_params["aid"])
            if not a:
                return JSONResponse({"message": "Not found"}, status_code=400)
            return Response(a["data"], media_type="application/octet-stream")

        async def thumbnail(request):
            a = self.assets.get(request.path_params["aid"])
            if not a:
                return JSONResponse({"message": "Not found"}, status_code=400)
            self.thumb_calls = getattr(self, "thumb_calls", 0) + 1
            import io
            from PIL import Image
            with Image.open(io.BytesIO(a["data"])) as im:
                im = im.convert("RGB")
                im.thumbnail((250, 250))
                buf = io.BytesIO()
                im.save(buf, "WEBP")
            return Response(buf.getvalue(), media_type="image/webp")

        async def album_add(request):
            al = self.albums.get(request.path_params["aid"])
            if not al:
                return JSONResponse({"message": "Not found"}, status_code=400)
            ids = (await request.json())["ids"]
            out = []
            for i in ids:
                out.append({"id": i, "success": i not in al["assets"]})
                al["assets"].add(i)
            return JSONResponse(out)

        async def copy(request):
            b = await request.json()
            if b.get("albums"):
                for al in self.albums.values():
                    if b["sourceId"] in al["assets"]:
                        al["assets"].add(b["targetId"])
            return Response(status_code=204)

        async def stacks(request):
            ids = (await request.json())["assetIds"]
            if len(ids) < 2:
                return JSONResponse({"message": ["assetIds must contain at least 2 elements"]}, status_code=400)
            self.stacks = [s for s in self.stacks if not set(s) & set(ids)]
            self.stacks.append(list(ids))
            return JSONResponse({"id": str(uuid.uuid4()), "primaryAssetId": ids[0], "assets": [{"id": i} for i in ids]})

        async def tags_upsert(request):
            out = []
            for name in (await request.json())["tags"]:
                parts = name.split("/")
                for i in range(1, len(parts) + 1):        # Immich creates the parents too
                    v = "/".join(parts[:i])
                    tid = next((k for k, x in self.tags.items() if x == v), None)
                    if not tid:
                        tid = str(uuid.uuid4())
                        self.tags[tid] = v
                        self.tagged[tid] = set()
                    if i == len(parts):
                        out.append({"id": tid, "name": parts[-1], "value": v})
            return JSONResponse(out)

        async def tags_list(request):
            return JSONResponse([{"id": k, "name": v.split("/")[-1], "value": v} for k, v in self.tags.items()])

        async def tag_delete(request):
            self.tags.pop(request.path_params["tid"])
            self.tagged.pop(request.path_params["tid"])
            return Response(status_code=204)

        async def tag_assets(request):
            tid = request.path_params["tid"]
            if tid not in self.tags:
                return JSONResponse({"message": "Not found"}, status_code=400)
            ids = (await request.json())["ids"]
            if request.method == "PUT":
                self.tagged[tid].update(ids)
            else:
                self.tagged[tid].difference_update(ids)
            return JSONResponse([{"id": i, "success": True} for i in ids])

        async def search(request):
            b = await request.json()
            def below(t):                    # like Immich: a tag also finds what has a tag below it
                v = self.tags.get(t, "?")
                return set().union(*[self.tagged[k] for k, x in self.tags.items() if x == v or x.startswith(v + "/")])
            ids = set.intersection(*[below(t) for t in b["tagIds"]]) - self.trash
            return JSONResponse({"assets": {"items": [
                {"id": i, "originalFileName": self.assets[i]["name"], "type": self.assets[i].get("type", "IMAGE"),
                 "fileCreatedAt": self.assets[i]["created"]} for i in sorted(ids)][:b["size"]], "nextPage": None}})

        routes = [
            Route("/api/search/metadata", guard(search), methods=["POST"]),
            Route("/api/server/ping", guard(ping)),
            Route("/api/albums", guard(albums)),
            Route("/api/albums", guard(album_create), methods=["POST"]),
            Route("/api/assets", guard(assets_delete), methods=["DELETE"]),
            Route("/api/albums/{aid}/assets", guard(album_remove), methods=["DELETE"]),
            Route("/api/assets", guard(upload), methods=["POST"]),
            Route("/api/assets/copy", guard(copy), methods=["PUT"]),
            Route("/api/assets/{aid}", guard(asset)),
            Route("/api/assets/{aid}/original", guard(original)),
            Route("/api/assets/{aid}/thumbnail", guard(thumbnail)),
            Route("/api/albums/{aid}/assets", guard(album_add), methods=["PUT"]),
            Route("/api/stacks", guard(stacks), methods=["POST"]),
            Route("/api/tags", guard(tags_upsert), methods=["PUT"]),
            Route("/api/tags", guard(tags_list)),
            Route("/api/tags/{tid}", guard(tag_delete), methods=["DELETE"]),
            Route("/api/tags/{tid}/assets", guard(tag_assets), methods=["PUT", "DELETE"]),
        ]
        return Starlette(routes=routes)
