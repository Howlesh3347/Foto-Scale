#!/usr/bin/env python3
"""Mozilla-signed Firefox copy of the Foto Scale extension, for the release build (0.2.1).

    python3 tools/firefox-sign.py            (in GitHub Actions; reads AMO_JWT_ISSUER, AMO_JWT_SECRET, GH_TOKEN)

Writes app/extension-signed/foto-scale-firefox.xpi, which the image carries and Foto Scale > Devices offers.
  1. The GitHub release "firefox-v<version>" already holds it: that copy is used (each version is signed once).
  2. Otherwise Mozilla signs it, unlisted (private to you, not in the public add-ons site, no review wait),
     with web-ext, and it is kept in that release for the next builds.
  3. Mozilla already has this version but the release does not (a run stopped halfway): fetched back from Mozilla.
Without the two secrets nothing is signed and Foto Scale offers the unsigned file, as before.
The extension inside has empty settings: you connect it from Foto Scale > Devices (a signed file cannot change)."""
import base64
import hashlib
import hmac
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = os.path.join(ROOT, "app", "extension")
OUT = os.path.join(ROOT, "app", "extension-signed", "foto-scale-firefox.xpi")
AMO = os.environ.get("AMO_URL", "https://addons.mozilla.org")


def log(m):
    print("firefox-sign: " + m, flush=True)


def manifest():
    with open(os.path.join(EXT, "manifest.json")) as f:
        return json.load(f)


def source_dir(tmp):
    """The extension as Mozilla gets it: everything in app/extension, settings empty."""
    d = os.path.join(tmp, "src")
    for root, dirs, files in os.walk(EXT):
        for n in files:
            if n.startswith("."):
                continue
            src = os.path.join(root, n)
            dst = os.path.join(d, os.path.relpath(src, EXT))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(src, "rb") as a, open(dst, "wb") as b:
                b.write(a.read())
    with open(os.path.join(d, "config.json"), "w") as f:
        f.write("{}\n")
    return d


def jwt(issuer, secret):
    """The token Mozilla's API wants: HS256, valid for a minute."""
    def b64(b):
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    now = int(time.time())
    head = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = b64(json.dumps({"iss": issuer, "jti": os.urandom(8).hex(), "iat": now, "exp": now + 60}).encode())
    sig = b64(hmac.new(secret.encode(), (head + "." + body).encode(), hashlib.sha256).digest())
    return head + "." + body + "." + sig


def from_mozilla(issuer, secret, guid, version):
    """A version Mozilla signed before: its file, or None."""
    url = "%s/api/v5/addons/addon/%s/versions/v%s/" % (AMO, guid, version)
    try:
        req = urllib.request.Request(url, headers={"Authorization": "JWT " + jwt(issuer, secret)})
        v = json.load(urllib.request.urlopen(req, timeout=30))
        f = v.get("file") or {}
        if f.get("status") != "public" or not f.get("url"):
            return None
        req = urllib.request.Request(f["url"], headers={"Authorization": "JWT " + jwt(issuer, secret)})
        return urllib.request.urlopen(req, timeout=120).read()
    except Exception as e:
        log("not on Mozilla yet (%s)" % e)
        return None


def gh(*args, check=True):
    return subprocess.run(["gh"] + list(args), capture_output=True, text=True, check=check)


def from_release(tag, tmp):
    p = gh("release", "download", tag, "--pattern", "foto-scale-firefox-*.xpi", "--dir", tmp, "--clobber", check=False)
    if p.returncode != 0:
        return None
    files = [f for f in os.listdir(tmp) if f.endswith(".xpi")]
    return open(os.path.join(tmp, files[0]), "rb").read() if files else None


def keep_in_release(tag, version, data, tmp):
    f = os.path.join(tmp, "foto-scale-firefox-%s.xpi" % version)
    with open(f, "wb") as o:
        o.write(data)
    if gh("release", "view", tag, check=False).returncode != 0:
        gh("release", "create", tag, "--title", "Foto Scale extension %s (Firefox, signed)" % version,
           "--notes", "Mozilla-signed Firefox copy of the Foto Scale extension %s. Foto Scale > Devices offers it." % version,
           "--target", os.environ.get("GITHUB_SHA", "main"))
    gh("release", "upload", tag, f, "--clobber")


def is_signed(data):
    """A Mozilla-signed add-on carries META-INF signature files and the same extension inside."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        names = z.namelist()
        return any(n.startswith("META-INF/") for n in names) and \
            json.loads(z.read("manifest.json"))["version"] == manifest()["version"]
    except Exception:
        return False


def main():
    issuer, secret = os.environ.get("AMO_JWT_ISSUER", "").strip(), os.environ.get("AMO_JWT_SECRET", "").strip()
    m = manifest()
    version, guid = m["version"], m["browser_specific_settings"]["gecko"]["id"]
    tag = "firefox-v" + version
    if not issuer or not secret:
        log("AMO_JWT_ISSUER / AMO_JWT_SECRET not set: no signed Firefox copy (Foto Scale offers the unsigned one)")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        data = from_release(tag, tmp)
        if data and is_signed(data):
            log("using the signed %s from the release %s" % (version, tag))
        else:
            data = None
            src = source_dir(tmp)
            art = os.path.join(tmp, "artifacts")
            log("asking Mozilla to sign %s (unlisted)" % version)
            p = subprocess.run(["npx", "--yes", "web-ext@8", "sign", "--source-dir", src, "--artifacts-dir", art,
                                "--channel", "unlisted", "--api-key", issuer, "--api-secret", secret,
                                "--approval-timeout", "900000"], capture_output=True, text=True)
            print(p.stdout[-3000:], p.stderr[-3000:], sep="\n")
            got = [f for f in os.listdir(art)] if os.path.isdir(art) else []
            got = [f for f in got if f.endswith(".xpi")]
            if got:
                data = open(os.path.join(art, got[0]), "rb").read()
            else:
                data = from_mozilla(issuer, secret, guid, version)
            if not data or not is_signed(data):
                log("could not get a signed copy of %s" % version)
                return 1
            keep_in_release(tag, version, data, tmp)
            log("signed and kept in the release %s" % tag)
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "wb") as f:
            f.write(data)
        log("wrote %s (%d bytes)" % (os.path.relpath(OUT, ROOT), len(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
