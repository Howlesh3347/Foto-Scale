"""The app package fits umbrelOS: store layout, manifest, compose file, app proxy, versions, and how Umbrel Studio's
app router (in front of every *.harrbor.com app address) reads the login rules."""

import os
import re

import pytest
import yaml

from fotoscale import VERSION

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP_DIR = os.path.join(REPO, "app")
STORE = yaml.safe_load(open(os.path.join(REPO, "umbrel-app-store.yml")))
APPS = sorted(d for d in os.listdir(REPO) if os.path.isfile(os.path.join(REPO, d, "umbrel-app.yml")))
CATEGORIES = {"files", "bitcoin", "finance", "media", "networking", "social", "automation", "ai", "developer", "crypto"}
TAKEN_PORTS = {80, 443, 2283, 8080, 8791, 18790, 3000, 8888}     # Umbrel, Immich, Studio and common app ports
REQUIRED = ["manifestVersion", "id", "category", "name", "version", "tagline", "description", "developer", "website",
            "dependencies", "repo", "support", "port", "gallery", "path", "defaultUsername", "defaultPassword",
            "submitter", "submission", "releaseNotes"]


def manifest(app):
    return yaml.safe_load(open(os.path.join(REPO, app, "umbrel-app.yml")))


def compose(app):
    return yaml.safe_load(open(os.path.join(REPO, app, "docker-compose.yml")))


def test_store_file():
    assert re.fullmatch(r"[a-z0-9]+", STORE["id"]) and STORE["name"]
    assert APPS == ["howlesh-foto-scale"]


@pytest.mark.parametrize("app", APPS)
def test_manifest(app):
    m = manifest(app)
    missing = [k for k in REQUIRED if k not in m]
    assert not missing, missing
    assert m["id"] == app and app.startswith(STORE["id"] + "-")          # Umbrel requires the store prefix
    assert m["manifestVersion"] in (1, 1.1)
    assert m["category"] in CATEGORIES
    assert re.fullmatch(r"\d+\.\d+\.\d+", str(m["version"]))
    assert isinstance(m["port"], int) and 1024 < m["port"] < 65535 and m["port"] not in TAKEN_PORTS
    assert m["dependencies"] == ["immich"]
    assert isinstance(m["gallery"], list) and m["path"] == ""
    assert len(m["tagline"]) <= 80


@pytest.mark.parametrize("app", APPS)
def test_compose(app):
    c = compose(app)
    svc = c["services"]
    proxy = svc["app_proxy"]["environment"]
    assert proxy["APP_HOST"] == "%s_web_1" % app and "web" in svc        # Umbrel names containers <app>_<service>_1
    assert int(proxy["APP_PORT"]) == manifest(app)["port"] == int(svc["web"]["environment"]["FOTOSCALE_PORT"])
    assert proxy["PROXY_AUTH_WHITELIST"] == "/api/ext/*"
    web = svc["web"]
    assert web["image"].startswith("ghcr.io/howlesh3347/foto-scale:") and not web["image"].endswith(":latest")
    assert web.get("restart") in ("on-failure", "unless-stopped", "always")
    for v in web.get("volumes", []):
        assert v.startswith("${APP_DATA_DIR}/"), "only the app's own data folder may be mounted: " + v
    assert not web.get("privileged") and web.get("network_mode") != "host"
    assert "/var/run/docker.sock" not in str(c)


def _v(s):
    return tuple(int(x) for x in str(s).split("."))


@pytest.mark.parametrize("app", APPS)
def test_versions_agree(app):
    """The listing and its image tag always agree. During a release the listing may trail the app by one push (the
    image is published first, then the listing moves to it), but it never points at an image newer than the app."""
    m, c = manifest(app), compose(app)
    tag = c["services"]["web"]["image"].split(":")[-1].split("@")[0]
    assert str(m["version"]) == tag
    assert _v(tag) <= _v(VERSION), "the listing points at %s, newer than the app (%s)" % (tag, VERSION)
    top = re.search(r"^## (\d+\.\d+\.\d+)", open(os.path.join(REPO, "CHANGELOG.md")).read(), re.M).group(1)
    assert top == VERSION, "add a CHANGELOG entry for " + VERSION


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


def test_token_routes_are_exactly_the_whitelisted_ones():
    """Everything the app proxy lets through without the Umbrel login must check the Foto Scale token."""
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


def studio_router_reads(text):
    """The plain-text reader Umbrel Studio's app router falls back to (kit 2.18.x, app_router._app_proxy_settings)."""
    env, inside, in_env = {}, False, False
    for line in text.splitlines():
        if re.match(r"^  app_proxy:\s*$", line):
            inside, in_env = True, False
            continue
        if inside and re.match(r"^  \S", line):
            break
        if inside and re.match(r"^    environment:\s*$", line):
            in_env = True
            continue
        if inside and in_env:
            if re.match(r"^    \S", line):
                in_env = False
                continue
            m = re.match(r"^\s+-?\s*([A-Z_]+)\s*[:=]\s*(.*?)\s*$", line)
            if m:
                env[m.group(1)] = m.group(2).strip("'\"")
    return env


@pytest.mark.parametrize("app", APPS)
def test_studio_router_sees_the_login_rule(app):
    text = open(os.path.join(REPO, app, "docker-compose.yml")).read()
    env = studio_router_reads(text)
    assert env.get("PROXY_AUTH_WHITELIST") == "/api/ext/*" and env.get("APP_PORT") == "8765"


def test_page_uses_relative_addresses():
    """The page works at any address (app proxy, harrbor.com app address, local IP): no fixed hosts."""
    for f in ("index.html", "app.js"):
        s = open(os.path.join(APP_DIR, "fotoscale", "static", f)).read()
        hosts = set(re.findall(r"https?://([\w.-]+)", s)) - {"www.w3.org", "pbs.twimg.com", "i.pximg.net"}
        assert not hosts, "fixed addresses in %s: %s" % (f, hosts)
        assert "localhost" not in s and "127.0.0.1" not in s
    js = open(os.path.join(APP_DIR, "fotoscale", "static", "app.js")).read()
    assert all(p.startswith("/api/") for p in re.findall(r'api\("(?:GET|POST|PUT|DELETE)", "([^"]+)"', js))


def test_immich_default_address_is_the_umbrel_container():
    from fotoscale.config import DEFAULTS
    assert DEFAULTS["immich_url"] == "http://immich_server_1:2283"


RAW = "https://raw.githubusercontent.com/Howlesh3347/Foto-Scale/main/"


@pytest.mark.parametrize("app", APPS)
def test_icon_and_gallery(app):
    """The App Store page shows gallery[0] and the icon: an empty gallery crashed the store page (0.1.1)."""
    m = manifest(app)
    assert m.get("icon", "").startswith(RAW + app + "/")
    assert isinstance(m["gallery"], list) and len(m["gallery"]) >= 1
    for url in [m["icon"]] + m["gallery"]:
        assert url.startswith(RAW), "community stores need full addresses: " + url
        local = os.path.join(REPO, url[len(RAW):])
        assert os.path.isfile(local), "missing file in the repo: " + url
    from PIL import Image
    with Image.open(os.path.join(REPO, m["icon"][len(RAW):])) as ic:   # a square PNG works in every Umbrel view
        assert ic.format == "PNG" and ic.size[0] == ic.size[1] >= 128
    for url in m["gallery"]:
        with Image.open(os.path.join(REPO, url[len(RAW):])) as im:
            assert im.size == (1440, 900) and im.format == "JPEG"


@pytest.mark.parametrize("app", APPS)
def test_manifest_passes_umbrelos_rules(app):
    """The same rules as umbreld's AppManifestSchema (umbrelOS 1.x, modules/apps/schema.ts)."""
    m = manifest(app)
    url = re.compile(r"^https?://[^\s/$.?#].[^\s]*$")
    assert re.fullmatch(r"\d+(\.\d+){0,2}", str(m["manifestVersion"]))
    for k in ("id", "name", "tagline", "category", "version", "description", "support"):
        assert isinstance(m[k], str) and m[k]
    assert isinstance(m["port"], int)
    assert url.match(m["website"]) and url.match(m["submission"])
    assert m["repo"] == "" or url.match(m["repo"])
    assert all(isinstance(g, str) for g in m["gallery"])
    for k in ("dependencies", "permissions", "widgets", "backupIgnore", "implements"):
        assert k not in m or isinstance(m[k], list)
    for k in ("path", "defaultUsername", "defaultPassword", "releaseNotes", "icon"):
        assert k not in m or isinstance(m[k], str)
    STORE_ID = STORE["id"]
    assert m["id"].startswith(STORE_ID)            # umbreld drops apps whose id lacks the store id
