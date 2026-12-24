"""Nhận ra bookmark đăng nhập đã cũ: khác phiên bản hoặc khác cổng."""
import os
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import server  # noqa: E402

JWT = "h.e30.s"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_BOOKMARK_STATE", tmp_path / "out" / "bookmark.json")
    monkeypatch.setattr(server, "_PENDING_CAPTURE", None)
    monkeypatch.setattr(server, "IS_PORTABLE", True)
    return TestClient(server.app, base_url="http://localhost:8087")


def _send(client, **extra):
    r = client.post("/api/capture-session", json={"cookies": f"jwt={JWT}", **extra})
    assert r.json()["ok"]
    return client.get("/api/capture-session/poll").json()


def test_current_bookmark_is_not_flagged(client):
    assert _send(client, v=server.BOOKMARK_VERSION)["outdated_bookmark"] is False


@pytest.mark.parametrize("extra", [{}, {"v": 1}, {"v": "2"}])
def test_old_bookmark_is_flagged_but_still_accepted(client, extra):
    data = _send(client, **extra)
    assert data["token"] == JWT
    assert data["outdated_bookmark"] is True


def test_port_of_last_capture_is_remembered(client):
    assert client.get("/api/bookmark-info").json() == {"port": None}
    _send(client, v=2)
    assert client.get("/api/bookmark-info").json() == {"port": 8087}


def test_rejected_capture_does_not_change_port(client):
    r = client.post("/api/capture-session", json={"cookies": "a=b"})
    assert r.status_code == 400
    assert client.get("/api/bookmark-info").json() == {"port": None}


def test_broken_state_file_is_ignored(client):
    server._BOOKMARK_STATE.parent.mkdir()
    for junk in ("{", "[1]"):
        server._BOOKMARK_STATE.write_text(junk)
        assert client.get("/api/bookmark-info").json() == {"port": None}


def test_not_reported_outside_portable(client, monkeypatch):
    _send(client, v=2)
    monkeypatch.setattr(server, "IS_PORTABLE", False)
    assert client.get("/api/bookmark-info").json() == {"port": None}


def test_app_info_shape_unchanged_for_old_launchers(client):
    assert set(client.get("/api/app-info").json()) == {"app", "portable"}


def test_page_bookmarklet_sends_current_version():
    page = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    assert int(re.search(r"JSON\.stringify\(\{v:(\d+),cookies", page).group(1)) == server.BOOKMARK_VERSION
