#!/usr/bin/env python3
"""Make the App Store screenshots (howlesh-foto-scale/gallery/*.jpg, 1440x900) from the real page with sample jobs.
Run from the repo root: python3 tools/make_gallery.py"""

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))

from PIL import Image  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from tests.conftest import BROWSER, Server, make_ctx  # noqa: E402
from tests.fakes.fake_immich import FakeImmich  # noqa: E402
from fotoscale.server import create_app  # noqa: E402

OUT = os.path.join(ROOT, "howlesh-foto-scale", "gallery")


def main():
    os.makedirs(OUT, exist_ok=True)
    fake = FakeImmich()
    with Server(fake.app()) as im, tempfile.TemporaryDirectory() as d:
        ctx = make_ctx(d, im.url)
        j = ctx.jobs
        a = j.add(mode="process", filename="AlsaceNinja.png", state="upscaling", album_name="Artwork")
        j.update(a, orig_asset="x", factor=4, note="Topaz 62%")
        b = j.add(mode="process", filename="Amagi(CV)Summer.png", state="finished", album_name="Artwork")
        j.update(b, orig_asset="y", factor=4)
        c = j.add(mode="process", filename="AlbionHome_Relaxation.png", state="downscaled")
        j.update(c, orig_asset="z", factor=4)
        j.add(mode="send", filename="Admiral_ZenkerSpecial_Exercise.png", state="finished", album_name="Wallpapers")
        j.add(mode="process", filename="AdventureRPG.png")
        with Server(create_app(ctx)) as srv, sync_playwright() as pw:
            br = pw.chromium.launch(executable_path=BROWSER) if BROWSER else pw.chromium.launch()
            page = br.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
            for n, tab in enumerate(("queue", "topaz", "settings"), 1):
                page.goto(srv.url + "/#" + tab)
                page.wait_for_selector("body[data-ready='1']")
                page.evaluate("() => { document.querySelector('[data-testid=banner]').hidden = true; }")
                if tab == "settings":
                    page.fill('[data-testid="immich-url"]', "http://immich_server_1:2283")
                tmp = os.path.join(d, "shot.png")
                page.screenshot(path=tmp)
                Image.open(tmp).convert("RGB").save(os.path.join(OUT, "%d.jpg" % n), quality=88)
                print("wrote gallery/%d.jpg (%s)" % (n, tab))
            br.close()
        ctx.pipeline.stop()


if __name__ == "__main__":
    main()
