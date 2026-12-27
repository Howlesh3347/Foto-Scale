"""Everything together over HTTP: capture, the PC with Gigapixel, the worker, Immich."""

import io
import time

import requests
from PIL import Image

from tests.conftest import picture


def wait(ctx, jid, state):
    end = time.time() + 60
    while time.time() < end and ctx.jobs.get(jid)["state"] not in (state, "failed"):
        time.sleep(0.1)
    assert ctx.jobs.get(jid)["state"] == state, (ctx.jobs.get(jid), ctx.jobs.events(jid))


def test_capture_to_finished(app_server, immich, tmp_path):
    ctx, url = app_server.ctx, app_server.url
    ctx.pipeline.start()
    h = {"X-Foto-Scale-Token": ctx.settings.get("capture_token")}
    # an extension from before 0.4.0 still says "process"
    with open(picture(tmp_path / "Ninja.png", 512, 300), "rb") as f:
        jid = requests.post(url + "/api/ext/capture", headers=h, data={"mode": "process", "album": "alb-1"},
                            files={"file": ("Ninja.png", f, "image/png")}).json()["job"]
    wait(ctx, jid, "waiting")
    assert requests.get(url + "/api/pc").json() == {"waiting": 1, "paused": False, "taken": []}
    assert requests.get(url + "/api/pc/jobs/%d/picture" % jid).status_code == 404            # not taken yet
    job = requests.post(url + "/api/pc/next").json()["job"]
    assert (job["id"], job["factor"], job["model"], job["cloud"]) == (jid, 6, "Wonder 4", True)
    assert requests.get(url + "/api/pc").json()["taken"] == [job]                            # after a restart of the PC
    src = requests.get(url + "/api/pc/jobs/%d/picture" % jid).content
    assert src == open(tmp_path / "Ninja.png", "rb").read()
    assert requests.post(url + "/api/pc/jobs/%d" % jid, json={"note": "Cloud render"}).status_code == 200
    assert requests.get(url + "/api/jobs/%d" % jid).json()["note"] == "Cloud render"
    put = lambda b: requests.put(url + "/api/pc/jobs/%d/result" % jid, data=b)  # noqa: E731
    assert put(b"not a picture").status_code == 400
    buf = io.BytesIO()
    Image.open(io.BytesIO(src)).resize((512 * 6, 300 * 6)).save(buf, "PNG")
    assert put(buf.getvalue()).status_code == 200
    wait(ctx, jid, "finished")
    with Image.open(io.BytesIO(immich.assets[ctx.jobs.get(jid)["final_asset"]]["data"])) as im:
        assert im.format == "WEBP" and im.size == (3072, 1800)
    assert put(b"late").status_code == 404
    st = requests.get(url + "/api/status").json()
    assert st["counts"]["finished"] == 1 and st["pc"]["seen"] > time.time() - 60


def test_giving_back_and_problems(app_server, tmp_path):
    ctx, url = app_server.ctx, app_server.url
    with open(picture(tmp_path / "a.png", 100, 80), "rb") as f:
        jid = requests.post(url + "/api/upload", data={"mode": "upscale", "album": ""}, files={"file": ("a.png", f, "image/png")}).json()["job"]
    ctx.pipeline.tick()
    say = lambda path, b: requests.post(url + path, json=b).status_code  # noqa: E731
    requests.post(url + "/api/pc/next")
    assert say("/api/pc/jobs/%d" % jid, {"back": True}) == 200 and ctx.jobs.get(jid)["state"] == "waiting"
    assert say("/api/pc/jobs/%d" % jid, {"note": "x"}) == 404
    requests.post(url + "/api/pc/next")
    assert say("/api/pc/jobs/%d" % jid, {"failed": "No connection"}) == 200 and ctx.jobs.get(jid)["error"] == "No connection"
    assert say("/api/pc", {"problem": "Sign in to Gigapixel."}) == 200
    assert requests.get(url + "/api/status").json()["pc"]["problem"] == "Sign in to Gigapixel."


def test_choices(app_server):
    c = requests.get(app_server.url + "/api/choices").json()
    assert [x["title"] for x in c["choices"]] == ["Save", "Upscale", "Upscale and reduce size", "Reduce size"]
    assert [x["id"] for x in c["share"]] == ["save", "upscale", "upscale_reduce"]
