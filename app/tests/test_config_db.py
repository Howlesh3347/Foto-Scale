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
    assert s["downscaler"] == "lanczos3"
    assert s["output_format"] == "webp" and s["webp_quality"] == 90
    assert s["topaz_family"] == "Wonder" and s["topaz_model"] == "Wonder 4"
    assert s["min_mp"] == 30 and s["max_mp"] == 32
    assert s["stack_original"] is True
    assert "Wonder 3.5" in s["topaz_models"]["Wonder"] and "Bloom 2" in s["topaz_models"]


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
    {"immich_url": "immich:2283"}, {"downscaler": "bilinear"}, {"output_format": "gif"}, {"webp_quality": 20},
    {"max_in_flight": 9}, {"min_mp": 33}, {"human_delay": [3, 1]}, {"topaz_model": " "}, {"jpegli_distance": "x"},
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
    s.update({"immich_url": "http://immich_server_1:2283/", "topaz_url": "https://app.topazlabs.com"})
    assert s.get("immich_url") == "http://immich_server_1:2283"
    assert s.get("topaz_url") == "https://app.topazlabs.com/"


# -- jobs
def test_job_lifecycle(data_dir):
    j = Jobs(data_dir)
    a = j.add(mode="process", filename="x.png")
    assert j.get(a)["state"] == "queued"
    j.update(a, state="downloaded", width=10)
    assert j.get(a)["width"] == 10 and j.counts()["downloaded"] == 1
    assert [e["text"] for e in j.events(a)][-1].startswith("Added")
    j.delete(a)
    assert j.get(a) is None and j.events(a) == []


def test_retry_wait_is_respected(data_dir):
    j = Jobs(data_dir)
    a = j.add(mode="send")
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
def test_misread_model_list_is_repaired_on_start(tmp_path):
    """What 0.2.1 saved on the real server after "Read models from Topaz": Wonder with only itself as version."""
    import json
    from fotoscale.config import Settings
    (tmp_path / "settings.json").write_text(json.dumps({"topaz_family": "Wonder", "topaz_model": "Wonder",
                                                         "topaz_models": {"Wonder": ["Wonder"], "Bloom 2": ["Bloom 2"]},
                                                         "capture_token": "fs_keepkeepkeepkeep"}))
    s = Settings(str(tmp_path)).get()
    assert s["topaz_models"]["Wonder"] == ["Wonder 4", "Wonder 3.5", "Wonder 3"]
    assert (s["topaz_family"], s["topaz_model"]) == ("Wonder", "Wonder 4")
    assert s["capture_token"] == "fs_keepkeepkeepkeep"
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["topaz_model"] == "Wonder 4"                                    # written back, so it sticks


def test_read_models_are_kept(tmp_path):
    from fotoscale.config import Settings
    st = Settings(str(tmp_path))
    found = {"Wonder": ["Wonder 4", "Wonder 3.5", "Wonder 3"], "Bloom 2": ["Bloom 2"], "Autopilot": ["Autopilot"],
             "Super Focus v3": ["Super Focus v3", "Super Focus v2"]}
    st.update({"topaz_models": found})
    assert st.get()["topaz_models"] == found
    st.update({"topaz_family": "Super Focus v3", "topaz_model": "Super Focus v2"})
    assert (st.get()["topaz_family"], st.get()["topaz_model"]) == ("Super Focus v3", "Super Focus v2")


def test_chosen_model_follows_the_family(tmp_path):
    from fotoscale.config import Settings
    st = Settings(str(tmp_path))
    st.update({"topaz_family": "Bloom 2"})                                       # the version was still Wonder 4
    assert st.get()["topaz_model"] == "Bloom 2"
    st.update({"topaz_family": "Wonder", "topaz_model": "Wonder 9"})             # not a real version
    assert st.get()["topaz_model"] == "Wonder 4"
    st.update({"topaz_family": "Gone Model"})                                    # not on the list at all
    assert (st.get()["topaz_family"], st.get()["topaz_model"]) == ("Wonder", "Wonder 4")
