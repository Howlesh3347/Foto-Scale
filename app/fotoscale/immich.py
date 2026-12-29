"""A small Immich API client (standard library only)."""

import json
import mimetypes
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request


class ImmichError(Exception):
    def __init__(self, msg, status=0):
        super().__init__(msg)
        self.status = status


class Immich:
    def __init__(self, url, key, timeout=60):
        self.url = url.rstrip("/")
        self.key = key
        self.timeout = timeout
        self._tags = {}

    def _req(self, method, path, body=None, raw=None, ctype=None, accept="application/json"):
        if not self.key:
            raise ImmichError("no Immich API key set (Settings)", 401)
        headers = {"x-api-key": self.key, "Accept": accept}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            data = raw
            headers["Content-Type"] = ctype
        req = urllib.request.Request(self.url + "/api" + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                out = r.read()
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = json.loads(e.read() or b"{}").get("message", "")
            except Exception:
                pass
            if isinstance(detail, list):
                detail = "; ".join(map(str, detail))
            raise ImmichError("Immich said %s%s" % (e.code, (": " + detail) if detail else ""), e.code)
        except (urllib.error.URLError, OSError) as e:
            raise ImmichError("can't reach Immich at %s (%s)" % (self.url, getattr(e, "reason", e)))
        if accept != "application/json":
            return out
        return json.loads(out) if out else None

    # -- basics
    def ping(self):
        return self._req("GET", "/server/ping")

    def albums(self):
        a = self._req("GET", "/albums") or []
        return sorted(({"id": x["id"], "name": x.get("albumName", ""), "count": x.get("assetCount", 0)} for x in a),
                      key=lambda x: x["name"].lower())

    def asset(self, aid):
        return self._req("GET", "/assets/" + aid)

    def upload(self, path, device_asset_id, created, modified=None, filename=None):
        """Upload a file. Returns {id, status} (status "created" or "duplicate")."""
        b = "----fotoscale" + secrets.token_hex(12)
        name = filename or os.path.basename(path)
        fields = {"deviceAssetId": device_asset_id, "deviceId": "foto-scale",
                  "fileCreatedAt": created, "fileModifiedAt": modified or created}
        parts = []
        for k, v in fields.items():
            parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode())
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        with open(path, "rb") as f:
            data = f.read()
        parts.append(('--%s\r\nContent-Disposition: form-data; name="assetData"; filename="%s"\r\n'
                      'Content-Type: %s\r\n\r\n' % (b, name.replace('"', "'"), ctype)).encode() + data + b"\r\n")
        parts.append(("--%s--\r\n" % b).encode())
        return self._req("POST", "/assets", raw=b"".join(parts), ctype="multipart/form-data; boundary=" + b)

    def download(self, aid, dst):
        data = self._req("GET", "/assets/%s/original" % aid, accept="application/octet-stream")
        with open(dst, "wb") as f:
            f.write(data)
        return dst

    def thumbnail(self, aid):
        """Immich's own small preview of an asset (bytes, JPEG or WebP)."""
        return self._req("GET", "/assets/%s/thumbnail" % aid, accept="application/octet-stream")

    def add_to_album(self, album_id, ids):
        return self._req("PUT", "/albums/%s/assets" % album_id, {"ids": list(ids)})

    def remove_from_album(self, album_id, ids):
        return self._req("DELETE", "/albums/%s/assets" % album_id, {"ids": list(ids)})

    def add_album(self, name):
        a = self._req("POST", "/albums", {"albumName": name})
        return {"id": a["id"], "name": a["albumName"]}

    def is_there(self, aid):
        """Whether this picture exists and is not in the trash."""
        try:
            return not self.asset(aid).get("isTrashed")
        except ImmichError as e:
            if e.status in (400, 404):
                return False
            raise

    def trash(self, ids):
        """Into Immich's trash, where they can be restored for as long as Immich keeps them."""
        return self._req("DELETE", "/assets", {"ids": list(ids), "force": False})

    def copy_albums(self, source, target):
        """Put `target` in every album `source` is in."""
        return self._req("PUT", "/assets/copy", {"sourceId": source, "targetId": target, "albums": True,
                                                 "sharedLinks": False, "stack": False, "favorite": False,
                                                 "sidecar": False})

    def stack(self, ids):
        """A stack with ids[0] on top."""
        return self._req("POST", "/stacks", {"assetIds": list(ids)})

    # -- tags ("Foto Scale/Downloaded" etc.)
    def tag_id(self, name):
        if name not in self._tags:
            out = self._req("PUT", "/tags", {"tags": [name]}) or []
            for t in out:
                self._tags[t.get("value") or t.get("name")] = t["id"]
            if name not in self._tags and out:
                self._tags[name] = out[-1]["id"]
        return self._tags[name]

    def all_tags(self):
        """{full name: id}, remembered for the calls that follow."""
        self._tags = {t["value"]: t["id"] for t in self._req("GET", "/tags") or []}
        return dict(self._tags)

    def delete_tag(self, tid):
        return self._req("DELETE", "/tags/" + tid)

    def tag(self, name, ids):
        return self._req("PUT", "/tags/%s/assets" % self.tag_id(name), {"ids": list(ids)})

    def tagged(self, name, most=50):
        """Pictures with this tag or one below it: [{id, name, taken}]."""
        found = self._req("POST", "/search/metadata", {"tagIds": [self.tag_id(name)], "size": most}) or {}
        return [{"id": a["id"], "name": a.get("originalFileName") or "", "taken": a.get("fileCreatedAt")}
                for a in (found.get("assets") or {}).get("items") or [] if a.get("type", "IMAGE") == "IMAGE"]

    def drop_tags(self, names):
        """Removes these tags altogether. The pictures stay as they are."""
        for t in self._req("GET", "/tags") or []:
            if t.get("value") in names:
                self._req("DELETE", "/tags/" + t["id"])
                self._tags.pop(t["value"], None)

    def untag(self, name, ids):
        return self._req("DELETE", "/tags/%s/assets" % self.tag_id(name), {"ids": list(ids)})
