"""The Immich client against a stand-in with Immich's own paths and answers."""

import pytest

from fotoscale.immich import Immich, ImmichError
from tests.conftest import KEY, picture


def client(immich, key=KEY):
    return Immich(immich.url, key, timeout=5)


def test_ping_and_albums(immich):
    c = client(immich)
    assert c.ping() == {"res": "pong"}
    assert [a["name"] for a in c.albums()] == ["Artwork", "Wallpapers"]


def test_wrong_key_is_reported(immich):
    with pytest.raises(ImmichError) as e:
        client(immich, "wrong").albums()
    assert e.value.status == 401 and "401" in str(e.value)


def test_missing_key_is_reported_without_calling(immich):
    with pytest.raises(ImmichError):
        Immich(immich.url, "").albums()
    assert immich.calls == []


def test_unreachable_immich():
    with pytest.raises(ImmichError) as e:
        Immich("http://127.0.0.1:9", KEY, timeout=2).ping()
    assert "can't reach" in str(e.value)


def test_upload_dates_name_and_duplicates(immich, tmp_path):
    c = client(immich)
    p = picture(tmp_path / "Art (1).png", 120, 80)
    r = c.upload(p, "dev-1", "2026-06-25T19:02:57.000Z", filename="Art (1).png")
    assert r["status"] == "created"
    a = immich.assets[r["id"]]
    assert a["name"] == "Art (1).png" and a["created"] == "2026-06-25T19:02:57.000Z"
    assert c.upload(p, "dev-2", "2026-06-25T19:02:57.000Z")["status"] == "duplicate"


def test_download_original(immich, tmp_path):
    c = client(immich)
    p = picture(tmp_path / "a.png", 50, 40)
    aid = c.upload(p, "d", "2026-01-01T00:00:00.000Z")["id"]
    out = c.download(aid, str(tmp_path / "back"))
    assert open(out, "rb").read() == open(p, "rb").read()


def test_tags_are_created_once_and_follow_assets(immich, tmp_path):
    c = client(immich)
    aid = c.upload(picture(tmp_path / "a.png", 50, 40), "d", "2026-01-01T00:00:00.000Z")["id"]
    c.tag("Foto Scale/Downloaded", [aid])
    c.tag("Foto Scale/Downloaded", [aid])
    assert immich.tag_names(aid) == ["Foto Scale/Downloaded"]
    assert list(immich.tags.values()).count("Foto Scale/Downloaded") == 1
    assert "Foto Scale" in immich.tags.values()           # parent tag exists too
    c.untag("Foto Scale/Downloaded", [aid])
    assert immich.tag_names(aid) == []


def test_album_copy_and_stack(immich, tmp_path):
    c = client(immich)
    a = c.upload(picture(tmp_path / "a.png", 50, 40), "a", "2026-01-01T00:00:00.000Z")["id"]
    b = c.upload(picture(tmp_path / "b.png", 60, 40), "b", "2026-01-01T00:00:00.000Z")["id"]
    c.add_to_album("alb-1", [a])
    c.copy_albums(a, b)
    assert {a, b} <= immich.albums["alb-1"]["assets"]
    c.stack([b, a])
    assert immich.stacks == [[b, a]]


def test_immich_error_message_is_readable(immich, tmp_path):
    immich.fail_next["/api/albums"] = 500
    with pytest.raises(ImmichError) as e:
        client(immich).albums()
    assert "500" in str(e.value) and "forced failure" in str(e.value)
