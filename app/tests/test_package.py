"""The image fits Harrbor's server: arm64, private parts closed, versions in step."""

import os
import re

from photos_worker import VERSION

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP_DIR = os.path.join(REPO, "app")


def test_versions_agree():
    top = re.search(r"^## (\d+\.\d+\.\d+)", open(os.path.join(REPO, "CHANGELOG.md")).read(), re.M).group(1)
    assert top == VERSION, "add a CHANGELOG entry for " + VERSION
    assert '"version": "%s"' % VERSION in open(os.path.join(APP_DIR, "extension", "manifest.json")).read()


def test_image_is_built_on_arm64():
    w = open(os.path.join(REPO, ".github/workflows/ci.yml")).read()
    image = w.split("\n  image:\n")[1]
    assert "runs-on: ubuntu-24.04-arm" in image and "cjpegli /tmp/t.png" in image


def test_dockerfile_matches():
    d = open(os.path.join(APP_DIR, "Dockerfile")).read()
    assert "EXPOSE 8765" in d and "PHOTOS_WORKER_PORT=8765" in d
    assert "playwright" not in d and "novnc" not in d, "no browser runs on the server any more"
    assert "x86_64" not in d, "the server is arm64"


def test_token_routes_are_exactly_the_open_ones():
    """Everything under /api/ext/ skips the Harrbor sign-in, so it must check the extension's token."""
    from photos_worker.server import create_app

    class Dummy:
        pass
    app = create_app(Dummy())
    paths = [r.path for r in app.routes if hasattr(r, "path")]
    ext = [p for p in paths if p.startswith("/api/ext/")]
    assert set(ext) == {"/api/ext/ping", "/api/ext/albums", "/api/ext/capture", "/api/ext/jobs", "/api/ext/jobs/{jid:int}/thumb"}
    src = open(os.path.join(APP_DIR, "photos_worker", "server.py")).read()
    for name in ("ext_ping", "ext_albums", "ext_capture", "ext_jobs", "ext_thumb"):
        body = src.split("async def %s" % name)[1].split("async def ")[0]
        assert "token_ok(request)" in body


def test_the_names_from_before_are_gone():
    for folder, _, files in os.walk(APP_DIR):
        for f in files:
            if "tests" in folder or "__pycache__" in folder or not f.endswith((".py", ".js", ".html", ".css", ".json", "Dockerfile")):
                continue
            for line in open(os.path.join(folder, f), encoding="utf-8"):
                known = ("foto-scale@howlesh", "x-foto-scale-token", "in_immich")       # the id Firefox knows it by, and what is from before
                assert not re.search(r"foto.?scale|immich", line, re.I) or any(k in line for k in known), (f, line)
