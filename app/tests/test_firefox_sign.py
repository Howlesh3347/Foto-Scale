"""tools/firefox-sign.py: the release build's Mozilla signing, with stand-ins for Mozilla's API, gh and web-ext."""
import base64
import hashlib
import hmac
import importlib.util
import json
import os
import stat
import zipfile

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from tests.conftest import Server
from tests.test_extension import fake_signed_xpi, manifest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def fs(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("firefox_sign", os.path.join(ROOT, "tools", "firefox-sign.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "OUT", str(tmp_path / "out" / "foto-scale-firefox.xpi"))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    m.bin_dir, m.calls = bin_dir, tmp_path / "calls.log"
    monkeypatch.setenv("CALLS", str(m.calls))
    return m


def tool(fs, name, body):
    p = fs.bin_dir / name
    p.write_text("#!/bin/sh\necho \"%s $*\" >> \"$CALLS\"\n%s\n" % (name, body))
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


def calls(fs):
    return fs.calls.read_text().splitlines() if fs.calls.exists() else []


def test_without_the_secrets_nothing_is_signed(fs, monkeypatch):
    monkeypatch.delenv("AMO_JWT_ISSUER", raising=False)
    monkeypatch.delenv("AMO_JWT_SECRET", raising=False)
    assert fs.main() == 0 and not os.path.exists(fs.OUT) and calls(fs) == []


def test_jwt_is_what_mozilla_checks(fs):
    t = fs.jwt("user:1:2", "s3cret")
    head, body, sig = t.split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)
    assert json.loads(base64.urlsafe_b64decode(pad(head))) == {"alg": "HS256", "typ": "JWT"}
    b = json.loads(base64.urlsafe_b64decode(pad(body)))
    assert b["iss"] == "user:1:2" and b["exp"] - b["iat"] == 60 and b["jti"]
    want = base64.urlsafe_b64encode(hmac.new(b"s3cret", (head + "." + body).encode(), hashlib.sha256).digest()).rstrip(b"=")
    assert sig == want.decode()


def test_what_mozilla_gets_has_empty_settings(fs, tmp_path):
    d = fs.source_dir(str(tmp_path))
    assert json.load(open(os.path.join(d, "config.json"))) == {}
    for f in ("manifest.json", "background.js", "connect.js", "options.html", "icons/128.png"):
        assert os.path.exists(os.path.join(d, f)), f


def test_uses_the_copy_already_in_the_release(fs, monkeypatch, tmp_path):
    monkeypatch.setenv("AMO_JWT_ISSUER", "user:1:2")
    monkeypatch.setenv("AMO_JWT_SECRET", "s3cret")
    keep = fake_signed_xpi(str(tmp_path / "kept.xpi"))
    tool(fs, "gh", 'case "$1 $2" in "release download") for a; do last=$a; done; '
                   'd=$(echo "$*" | sed "s/.*--dir \\([^ ]*\\).*/\\1/"); cp %s "$d/foto-scale-firefox-x.xpi";; esac' % keep)
    tool(fs, "npx", "exit 9")
    assert fs.main() == 0
    assert open(fs.OUT, "rb").read() == open(keep, "rb").read()
    assert not [c for c in calls(fs) if c.startswith("npx")]                    # not signed again


def test_signs_with_web_ext_unlisted_and_keeps_it(fs, monkeypatch, tmp_path):
    monkeypatch.setenv("AMO_JWT_ISSUER", "user:1:2")
    monkeypatch.setenv("AMO_JWT_SECRET", "s3cret")
    made = fake_signed_xpi(str(tmp_path / "made.xpi"))
    tool(fs, "gh", 'case "$1 $2" in "release download") exit 1;; "release view") exit 1;; esac; exit 0')
    tool(fs, "npx", 'a=$(echo "$*" | sed "s/.*--artifacts-dir \\([^ ]*\\).*/\\1/"); mkdir -p "$a"; cp %s "$a/foto_scale-1.xpi"' % made)
    assert fs.main() == 0
    assert open(fs.OUT, "rb").read() == open(made, "rb").read()
    c = calls(fs)
    npx = [x for x in c if x.startswith("npx")][0]
    assert "web-ext@8 sign" in npx and "--channel unlisted" in npx and "--api-key user:1:2" in npx
    v = manifest()["version"]
    assert any(x.startswith("gh release create firefox-v%s" % v) for x in c)
    assert any(x.startswith("gh release upload firefox-v%s" % v) and x.endswith("foto-scale-firefox-%s.xpi --clobber" % v)
               for x in c)


def test_fetched_back_from_mozilla_when_it_already_has_the_version(fs, monkeypatch, tmp_path):
    monkeypatch.setenv("AMO_JWT_ISSUER", "user:1:2")
    monkeypatch.setenv("AMO_JWT_SECRET", "s3cret")
    data = open(fake_signed_xpi(str(tmp_path / "amo.xpi")), "rb").read()
    seen = []

    async def version(request):
        seen.append(request.headers.get("authorization", ""))
        return JSONResponse({"file": {"status": "public", "url": str(request.base_url) + "file.xpi"}})

    async def file(request):
        seen.append(request.headers.get("authorization", ""))
        return Response(data)

    v = manifest()["version"]
    app = Starlette(routes=[Route("/api/v5/addons/addon/foto-scale@howlesh/versions/v%s/" % v, version),
                            Route("/file.xpi", file)])
    with Server(app) as srv:
        monkeypatch.setattr(fs, "AMO", srv.url)
        tool(fs, "gh", 'case "$1 $2" in "release download") exit 1;; "release view") exit 1;; esac; exit 0')
        tool(fs, "npx", 'echo "Version already exists" >&2; exit 1')
        assert fs.main() == 0
    assert open(fs.OUT, "rb").read() == data
    assert len(seen) == 2 and all(s.startswith("JWT ") for s in seen)


def test_nothing_signed_means_a_red_job(fs, monkeypatch):
    monkeypatch.setenv("AMO_JWT_ISSUER", "user:1:2")
    monkeypatch.setenv("AMO_JWT_SECRET", "s3cret")
    monkeypatch.setattr(fs, "AMO", "http://127.0.0.1:9")
    tool(fs, "gh", 'case "$1 $2" in "release download") exit 1;; esac; exit 0')
    tool(fs, "npx", "exit 1")
    assert fs.main() == 1 and not os.path.exists(fs.OUT)


def test_unsigned_or_other_version_is_not_taken(fs, tmp_path):
    good = open(fake_signed_xpi(str(tmp_path / "g.xpi")), "rb").read()
    old = open(fake_signed_xpi(str(tmp_path / "o.xpi"), version="0.0.1"), "rb").read()
    with zipfile.ZipFile(tmp_path / "u.xpi", "w") as z:
        z.writestr("manifest.json", json.dumps(manifest()))
    assert fs.is_signed(good) and not fs.is_signed(old) and not fs.is_signed(open(tmp_path / "u.xpi", "rb").read())
    assert not fs.is_signed(b"junk")
