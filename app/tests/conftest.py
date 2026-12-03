import os
import socket
import sys
import threading
import time

import pytest
import uvicorn

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from tests.fakes.fake_immich import KEY, FakeImmich  # noqa: E402
from tests.fakes.fake_topaz import FakeTopaz  # noqa: E402

BROWSER = os.environ.get("FOTOSCALE_TEST_BROWSER") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Server:
    """Runs an ASGI app on a free port in a background thread."""

    def __init__(self, app):
        self.port = free_port()
        self.url = "http://127.0.0.1:%d" % self.port
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        for _ in range(200):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                return self
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("server did not start")

    def __exit__(self, *a):
        self.server.should_exit = True
        self.thread.join(5)


@pytest.fixture
def immich():
    fake = FakeImmich()
    with Server(fake.app()) as srv:
        fake.url = srv.url
        yield fake


@pytest.fixture
def topaz_site():
    fake = FakeTopaz(process_seconds=1.5)
    with Server(fake.app()) as srv:
        fake.url = srv.url + "/"
        yield fake


@pytest.fixture
def data_dir(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    return str(d)


def make_ctx(data_dir, immich_url=None, topaz_factory=None):
    from fotoscale.__main__ import Context
    ctx = Context(data_dir, topaz_factory=topaz_factory)
    upd = {"human_delay": [0.1, 0.15]}
    if immich_url:
        upd.update(immich_url=immich_url, immich_key=KEY)
    ctx.settings.update(upd)
    ctx.pipeline.gap = (0.0, 0.0)
    return ctx


@pytest.fixture
def ctx(data_dir, immich):
    c = make_ctx(data_dir, immich.url)
    yield c
    c.pipeline.stop()
    c.jobs.close()


@pytest.fixture
def app_server(ctx):
    from fotoscale.server import create_app
    with Server(create_app(ctx)) as srv:
        srv.ctx = ctx
        yield srv


def picture(path, w, h, mode="RGB", fmt=None, alpha_hole=False, icc=None):
    """A test picture with detail (so compression and resizing have something to work on)."""
    from PIL import Image, ImageDraw
    im = Image.new(mode, (w, h), (30, 60, 90, 255) if mode == "RGBA" else (30, 60, 90))
    d = ImageDraw.Draw(im)
    for i in range(0, w, max(4, w // 60)):
        d.line([(i, 0), (w - i, h)], fill=(200, (i * 3) % 255, 120) + ((255,) if mode == "RGBA" else ()), width=2)
    for j in range(0, h, max(6, h // 40)):
        d.ellipse([j % w, j, j % w + h // 10, j + h // 10], outline=(250, 220, 40) + ((255,) if mode == "RGBA" else ()))
    if alpha_hole and mode == "RGBA":
        d.rectangle([0, 0, w // 4, h // 4], fill=(0, 0, 0, 0))
    kw = {}
    if icc:
        kw["icc_profile"] = icc
    im.save(path, fmt or ("JPEG" if str(path).lower().endswith((".jpg", ".jpeg")) else None), **kw)
    return str(path)


def photo(path, w, h):
    """A photo-like picture (smooth gradients plus grain), where lossy formats are much smaller than PNG."""
    from PIL import Image
    noise = Image.effect_noise((w, h), 40).convert("RGB")
    grad = Image.linear_gradient("L").resize((w, h)).convert("RGB")
    im = Image.blend(Image.merge("RGB", (grad.getchannel(0), noise.getchannel(0), grad.getchannel(0).rotate(90))), noise, 0.35)
    im.save(path)
    return str(path)
