"""The image fits Harrbor's server: arm64, private parts closed, versions in step."""

import importlib
import os
import re

from fotoscale import VERSION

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
    assert "EXPOSE 8765" in d and "FOTOSCALE_PORT=8765" in d
    pw = re.search(r"playwright/python:v([\d.]+)", d).group(1)
    req = open(os.path.join(APP_DIR, "requirements.txt")).read()
    assert "playwright==" + pw in req, "the browser image and the Python package must be the same Playwright version"
    for tool in ("xvfb", "x11vnc", "novnc", "websockify", "libvips42"):
        assert tool in d
    e = open(os.path.join(APP_DIR, "entrypoint.sh")).read()
    assert "-localhost" in e and "127.0.0.1:6080" in e, "the VNC server must never listen outside the container"
    assert "x86_64" not in d, "the server is arm64"


def test_token_routes_are_exactly_the_open_ones():
    """Everything under /api/ext/ skips the Harrbor sign-in, so it must check the Foto Scale token."""
    from fotoscale.server import create_app

    class Dummy:
        pass
    app = create_app(Dummy())
    paths = [r.path for r in app.routes if hasattr(r, "path")]
    ext = [p for p in paths if p.startswith("/api/ext/")]
    assert set(ext) == {"/api/ext/ping", "/api/ext/albums", "/api/ext/capture", "/api/ext/jobs", "/api/ext/jobs/{jid:int}/thumb"}
    src = open(os.path.join(APP_DIR, "fotoscale", "server.py")).read()
    for name in ("ext_ping", "ext_albums", "ext_capture", "ext_jobs", "ext_thumb"):
        body = src.split("async def %s" % name)[1].split("async def ")[0]
        assert "token_ok(request)" in body


def test_page_uses_relative_addresses():
    """The page works at any address (its harrbor.com name, a local IP): no fixed hosts."""
    for f in ("index.html", "app.js"):
        s = open(os.path.join(APP_DIR, "fotoscale", "static", f)).read()
        hosts = set(re.findall(r"https?://([\w.-]+)", s)) - {"www.w3.org", "pbs.twimg.com", "i.pximg.net"}
        assert not hosts, "fixed addresses in %s: %s" % (f, hosts)
        assert "localhost" not in s and "127.0.0.1" not in s
    js = open(os.path.join(APP_DIR, "fotoscale", "static", "app.js")).read()
    assert all(p.startswith("/api/") for p in re.findall(r'api\("(?:GET|POST|PUT|DELETE)", "([^"]+)"', js))


def test_immich_address(monkeypatch):
    """Immich is reached inside the server, never through its public name (that is behind the sign-in)."""
    from fotoscale import config
    try:
        assert importlib.reload(config).DEFAULTS["immich_url"] == "http://immich_migrated-immich-1:2283"
        monkeypatch.setenv("FOTOSCALE_IMMICH_URL", "http://other:2283")
        assert importlib.reload(config).DEFAULTS["immich_url"] == "http://other:2283"
    finally:
        monkeypatch.delenv("FOTOSCALE_IMMICH_URL", raising=False)
        importlib.reload(config)
