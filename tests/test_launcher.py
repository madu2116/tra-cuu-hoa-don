"""
Unit tests cho windows-portable/templates/launcher.py + /api/app-info.

Bug đã gặp (2026-10-27): mở TraCuuHoaDon.vbs → trình duyệt mở udemy-transcript
(Docker, cổng 8096 nằm trong dải quét 8087–8096) vì launcher chỉ check "có key
portable" trong /api/app-info → mở nhầm app VÀ không bao giờ tự update.
"""

import importlib.util
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, ROOT)

_spec = importlib.util.spec_from_file_location(
    "launcher_tpl", os.path.join(ROOT, "windows-portable", "templates", "launcher.py"))
launcher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launcher)


class TestIsOurAppInfo:

    def test_current_server(self):
        assert launcher._is_our_app_info({"app": "tra-cuu-hoa-don", "portable": True})

    def test_legacy_server_without_app_key(self):
        """Server trước bản này chỉ trả {"portable": …} — vẫn phải nhận."""
        assert launcher._is_our_app_info({"portable": True})
        assert launcher._is_our_app_info({"portable": False})

    def test_udemy_transcript_rejected(self):
        """Đúng response thật của udemy-transcript trên cổng 8096."""
        assert not launcher._is_our_app_info({"app": "udemy-transcript", "portable": False, "data_dir": None})

    @pytest.mark.parametrize("data", [
        {"detail": "Not Found"},                 # FastAPI app khác (8087/8092/8095 trên máy dev)
        {"portable": True, "data_dir": "x"},     # app khác có portable + key lạ
        {"app": "other"},
        [], "html", None, 1,
    ])
    def test_other_responses_rejected(self, data):
        assert not launcher._is_our_app_info(data)

    def test_app_id_matches_server(self):
        import server
        assert launcher.APP_ID == server.APP_ID


class TestAppInfoEndpoint:

    def test_returns_app_id(self):
        from fastapi.testclient import TestClient
        import server
        info = TestClient(server.app).get("/api/app-info").json()
        assert info["app"] == "tra-cuu-hoa-don"
        assert "portable" in info
        assert launcher._is_our_app_info(info)


class TestLoadingPage:
    """Trang chờ mở ngay khi khởi động (trước đây vài giây đầu không có phản hồi gì)."""

    def test_port_injected(self):
        html = launcher._render_loading_page(8089)
        assert "http://localhost:8089/" in html
        assert "__PORT__" not in html

    def test_polls_app_info_then_redirects(self):
        html = launcher._render_loading_page(8087)
        assert "api/app-info" in html
        assert "location.replace" in html

    def test_vietnamese_utf8(self):
        html = launcher._render_loading_page(8087)
        assert '<meta charset="utf-8">' in html
        assert "Đang khởi động" in html

    def test_open_writes_file(self, tmp_path, monkeypatch):
        page = tmp_path / "loading.html"
        opened = []
        monkeypatch.setattr(launcher, "LOADING_PAGE", page)
        monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url) or True)
        assert launcher._open_loading_page(8090) is True
        assert "localhost:8090" in page.read_text(encoding="utf-8")
        assert opened == [page.as_uri()]

    def test_open_failure_falls_back(self, tmp_path, monkeypatch):
        monkeypatch.setattr(launcher, "LOADING_PAGE", tmp_path / "missing-dir" / "loading.html")
        assert launcher._open_loading_page(8087) is False
