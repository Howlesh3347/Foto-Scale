"""Settings and the jobs database."""

import json
import os
import sqlite3
import time

import pytest

from fotoscale.config import DEFAULTS, Settings, SettingsError, validate
from fotoscale.db import COLUMNS, STATES, Jobs


def test_defaults_match_decisions(data_dir):
    s = Settings(data_dir).get()
    assert s["output_format"] == "webp" and s["webp_quality"] == 90
    assert (s["upscale_model"], s["upscale_factor"]) == ("Wonder 4", 6)
    assert s["stack_original"] is True and s["from_immich"] is True
    assert not [k for k in s if "mp" in k.split("_") or "topaz" in k]          # no 32 MP limit any more


def test_token_is_made_once_and_kept(data_dir):
    t = Settings(data_dir).get("capture_token")
    assert t.startswith("fs_") and len(t) > 30
    assert Settings(data_dir).get("capture_token") == t
    s = Settings(data_dir)
    new = s.new_token()
    assert new != t and Settings(data_dir).get("capture_token") == new


def test_settings_file_is_private(data_dir):
    Settings(data_dir).update({"immich_key": "secret"})
    assert oct(os.stat(os.path.join(data_dir, "settings.json")).st_mode & 0o777) == "0o600"


def test_key_is_masked_and_mask_does_not_overwrite(data_dir):
    s = Settings(data_dir)
    s.update({"immich_key": "abcdefgh1234"})
    pub = s.public()
    assert pub["immich_key"].endswith("1234") and "abcdefgh" not in pub["immich_key"]
    s.update({"immich_key": pub["immich_key"]})          # the page sends the mask back unchanged
    assert s.get("immich_key") == "abcdefgh1234"


@pytest.mark.parametrize("bad", [
    {"immich_url": "immich:2283"}, {"output_format": "gif"}, {"webp_quality": 20},
    {"upscale_model": "Wonder 9"}, {"upscale_factor": 3}, {"tag_root": " "}, {"jpegli_distance": "x"},
])
def test_bad_settings_are_refused(data_dir, bad):
    s = Settings(data_dir)
    with pytest.raises(SettingsError):
        s.update(bad)
    assert s.get() == Settings(data_dir).get()            # nothing half-saved


def test_unknown_keys_and_token_cannot_be_set(data_dir):
    s = Settings(data_dir)
    tok = s.get("capture_token")
    s.update({"nonsense": 1, "capture_token": "fs_mine"})
    assert "nonsense" not in s.get() and s.get("capture_token") == tok


def test_old_settings_file_gets_new_defaults(data_dir):
    with open(os.path.join(data_dir, "settings.json"), "w") as f:
        json.dump({"immich_key": "k", "removed_option": True}, f)
    s = Settings(data_dir).get()
    assert s["immich_key"] == "k" and "removed_option" not in s and s["webp_quality"] == 90


def test_urls_are_normalised(data_dir):
    s = Settings(data_dir)
    s.update({"immich_url": "http://immich_server_1:2283/"})
    assert s.get("immich_url") == "http://immich_server_1:2283"


# -- jobs
def test_job_lifecycle(data_dir):
    j = Jobs(data_dir)
    a = j.add(mode="upscale", filename="x.png")
    assert j.get(a)["state"] == "queued"
    j.update(a, state="waiting", width=10)
    assert j.get(a)["width"] == 10 and j.counts()["waiting"] == 1
    assert [e["text"] for e in j.events(a)][-1].startswith("Added")
    j.delete(a)
    assert j.get(a) is None and j.events(a) == []


def test_retry_wait_is_respected(data_dir):
    j = Jobs(data_dir)
    a = j.add(mode="save")
    j.update(a, next_try=time.time() + 60)
    assert j.ready("queued") == []
    assert len(j.ready("queued", now=time.time() + 61)) == 1


def test_counts_cover_all_states(data_dir):
    c = Jobs(data_dir).counts()
    assert set(STATES) <= set(c) and all(v == 0 for v in c.values())


def test_old_database_is_upgraded_in_place(data_dir):
    path = os.path.join(data_dir, "jobs.db")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT, state TEXT, filename TEXT)")
    con.execute("INSERT INTO jobs (mode, state, filename) VALUES ('send', 'finished', 'old.png')")
    con.commit()
    con.close()
    j = Jobs(data_dir)
    old = j.get(1)
    assert old["filename"] == "old.png" and old["state"] == "finished"
    assert set(COLUMNS) <= set(old)


# -- 0.2.3: the model list and the chosen model stay sensible
def test_jobs_from_before_gigapixel_go_on(data_dir):
    j = Jobs(data_dir)
    a = j.add(mode="upscale", state="queued"); b = j.add(mode="save")
    j.conn.execute("UPDATE jobs SET mode='process', state='downscaled' WHERE id=?", (a,))
    j.conn.execute("UPDATE jobs SET mode='send' WHERE id=?", (b,))
    j.conn.commit(); j.close()
    j = Jobs(data_dir)
    assert (j.get(a)["mode"], j.get(a)["state"], j.get(b)["mode"]) == ("upscale_reduce", "waiting", "save")


def test_the_queue_shows_everything_that_is_still_to_do(ctx):
    done = [ctx.jobs.add(mode="save", filename="d%d" % i) for i in range(70)]
    for j in done:
        ctx.jobs.update(j, state="finished")
    waiting = [ctx.jobs.add(mode="upscale", filename="w%d" % i) for i in range(124)]
    for j in waiting:
        ctx.jobs.update(j, state="waiting")
    ctx.jobs.update(waiting[5], state="failed")
    ctx.jobs.update(waiting[9], state="upscaling")
    ids = [j["id"] for j in ctx.jobs.queue(60)]
    assert ids[0] == waiting[9]
    assert ids[1:123] == [w for i, w in enumerate(waiting) if i not in (5, 9)]      # the next one first
    assert ids[123] == waiting[5]
    assert ids[124:] == done[::-1][:60]


def test_last_progress_counts_upscaling_only(ctx):
    j = ctx.jobs
    j.add(mode="save", state="finished")
    assert j.last_progress() == 0
    waits = j.add(mode="upscale", state="waiting")
    came = j.last_progress()
    assert came == j.get(waits)["created"]
    j.update(waits, note="only a note")
    assert j.last_progress() == came
    j.update(waits, state="upscaling")
    assert j.last_progress() > came
