"""Harrbor's Photos, as the worker sees it (standard library only).

Harrbor's server answers under /api/v1/worker. Where the pictures are really kept is its business.
"""

import json
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request


class LibraryError(Exception):
    def __init__(self, msg, status=0):
        super().__init__(msg)
        self.status = status


class Library:
    def __init__(self, url, token_file, timeout=600):
        self.url = url.rstrip("/") + "/api/v1/worker"
        self.token_file = token_file
        self.timeout = timeout

    def _open(self, method, path, body=None, data=None, length=None):
        try:
            with open(self.token_file, encoding="utf-8") as f:
                headers = {"X-Worker-Token": f.read().strip()}
        except OSError:
            raise LibraryError("Photos has not started yet", 503)
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        elif data is not None:
            headers["Content-Type"] = "application/octet-stream"
            headers["Content-Length"] = str(length)
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=headers)
        try:
            return urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            try:
                detail = str(json.loads(e.read()).get("detail") or "")
            except Exception:
                detail = ""
            raise LibraryError(detail or "Photos answered %s" % e.code, e.code)
        except (urllib.error.URLError, OSError) as e:
            raise LibraryError("Photos is not reachable (%s)" % getattr(e, "reason", e))

    def _ask(self, method, path, body=None):
        with self._open(method, path, body) as r:
            return json.loads(r.read() or b"null")

    def albums(self):
        return sorted(self._ask("GET", "/albums")["albums"], key=lambda a: a["name"].lower())

    def add(self, path, name, like=None):
        """A new picture: {id, new}. `like`: with the date of this one."""
        q = urllib.parse.urlencode({"name": name, **({"like": like} if like else {})})
        with open(path, "rb") as f, self._open("PUT", "/pictures?" + q, data=f, length=os.path.getsize(path)) as r:
            return json.loads(r.read())

    def download(self, picture, dst):
        with self._open("GET", "/pictures/%s/file" % picture) as r, open(dst, "wb") as f:
            shutil.copyfileobj(r, f, 1024 * 1024)
        return dst

    def thumbnail(self, picture):
        with self._open("GET", "/pictures/%s/small" % picture) as r:
            return r.read()

    def is_there(self, picture):
        """Whether it exists and is not in the trash."""
        return self._ask("GET", "/pictures/%s" % picture)["there"]

    def add_to_album(self, album, pictures):
        self._ask("POST", "/albums/%s" % album, {"pictures": list(pictures), "on": True})

    def remove_from_album(self, album, pictures):
        self._ask("POST", "/albums/%s" % album, {"pictures": list(pictures), "on": False})

    def copy_albums(self, source, target):
        """`target` into every album `source` is in."""
        self._ask("POST", "/pictures/%s/albums" % source, {"pictures": [target]})

    def stack(self, pictures):
        """A stack with the first one on top."""
        self._ask("POST", "/stacks", {"pictures": list(pictures)})

    def trash(self, pictures):
        """Into the trash, where they can be restored."""
        self._ask("POST", "/trash", {"pictures": list(pictures)})
