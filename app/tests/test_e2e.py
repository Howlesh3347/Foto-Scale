"""Everything together: capture over HTTP -> worker thread -> real browser in the Topaz stand-in -> Immich stand-in."""

import io
import random
import time

import requests
from PIL import Image

from fotoscale.server import create_app
from fotoscale.topaz import TopazDriver
from tests.conftest import BROWSER, Server, make_ctx, picture


def test_capture_to_finished(immich, topaz_site, data_dir, tmp_path):
    def factory(s):
        return TopazDriver(data_dir, s["topaz_url"], tuple(s["human_delay"]), headless=True, browser_path=BROWSER,
                           rng=random.Random(3))
    ctx = make_ctx(data_dir, immich.url, topaz_factory=factory)
    ctx.settings.update({"topaz_url": topaz_site.url})
    with Server(create_app(ctx)) as srv:
        ctx.pipeline.start()
        try:
            h = {"X-Foto-Scale-Token": ctx.settings.get("capture_token")}
            with open(picture(tmp_path / "AlsaceNinja.png", 2048, 1213), "rb") as f:
                r = requests.post(srv.url + "/api/ext/capture", headers=h, data={"mode": "process", "album": "alb-1"},
                                  files={"file": ("AlsaceNinja.png", f, "image/png")})
            jid = r.json()["job"]
            with open(picture(tmp_path / "Sent.jpg", 300, 200), "rb") as f:
                sid = requests.post(srv.url + "/api/ext/capture", headers=h, data={"mode": "send"},
                                    files={"file": ("Sent.jpg", f, "image/jpeg")}).json()["job"]
            deadline = time.time() + 150
            while time.time() < deadline:
                j = ctx.jobs.get(jid)
                if j["state"] in ("finished", "failed"):
                    break
                time.sleep(0.5)
            assert j["state"] == "finished", (j, ctx.jobs.events(jid))
            assert ctx.jobs.get(sid)["state"] == "finished"
            run = list(topaz_site.runs.values())[0]
            assert (run["model"], run["scale"], run["size"]) == ("Wonder 4", 4, (1809, 1071))
            fin = immich.assets[j["final_asset"]]
            with Image.open(io.BytesIO(fin["data"])) as im:
                assert im.format == "WEBP" and im.size == (1809 * 4, 1071 * 4)
            assert immich.tag_names(j["final_asset"]) == ["Foto Scale/Finished"]
            assert immich.tag_names(j["orig_asset"]) == []
            assert immich.stacks == [[j["final_asset"], j["orig_asset"]]]
            assert {j["orig_asset"], j["final_asset"]} <= immich.albums["alb-1"]["assets"]
            st = requests.get(srv.url + "/api/status").json()
            assert st["counts"]["finished"] == 2 and st["topaz"]["signed_in"] is True
        finally:
            ctx.pipeline.stop()
