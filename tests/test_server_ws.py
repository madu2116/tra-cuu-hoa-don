"""
Tests cho thanh tiến độ + nút Hủy của Xuất Excel / In PDF (server.py).

- Dòng "[PROGRESS] i/n" in ra trong lúc chạy → client nhận {"type":"progress"}.
- Client gửi {"type":"cancel"} → công việc bị hủy ngay (không gọi GDT tiếp),
  client nhận {"type":"cancelled"}.
"""

import asyncio
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import server  # noqa: E402
from api_search import report_progress  # noqa: E402


@pytest.fixture
def client():
    return TestClient(server.app)


def _route_print_to_ws(monkeypatch):
    """pytest đặt lại sys.stdout ở đầu mỗi test để bắt output → bọc lại như
    server.py làm lúc import, để print() trong coroutine vào queue log của ws.
    Phải gọi TRONG thân test (đặt ở fixture sẽ bị pytest ghi đè)."""
    monkeypatch.setattr(sys, "stdout", server._ContextAwareWriter(sys.stdout))


class TestLogToMessage:

    def test_progress_line(self):
        assert server._log_to_message("[PROGRESS] 3/40") == {"type": "progress", "done": 3, "total": 40}

    def test_plain_log(self):
        assert server._log_to_message("[Detail] (1/2) ✓ C26TAA/1") == {
            "type": "log", "text": "[Detail] (1/2) ✓ C26TAA/1"}

    def test_malformed_progress_falls_back_to_log(self):
        assert server._log_to_message("[PROGRESS] abc")["type"] == "log"


def _excel_body(n=3):
    return {
        "token": "t", "cookies": {}, "tab": "mua_vao", "invoice_type": "hddt",
        "tu_ngay": "01/10/2026", "den_ngay": "31/10/2026",
        "invoices": [{"nbmst": "1", "khhdon": "C26TAA", "shdon": str(i), "khmshdon": "1"} for i in range(n)],
    }


class TestExportExcelProgress:

    def test_progress_then_done(self, client, monkeypatch):
        _route_print_to_ws(monkeypatch)
        async def fake_fetch(token, cookies, invoices, tab, invoice_type):
            for i, _ in enumerate(invoices, 1):
                print(f"[Detail] ({i}/{len(invoices)}) ✓ x")
                report_progress(i, len(invoices))
            return [{}] * len(invoices), []

        monkeypatch.setattr(server, "fetch_all_invoice_details", fake_fetch)
        monkeypatch.setattr(server, "generate_excel", lambda *a: (b"xlsx", 3))

        with client.websocket_connect("/ws/export-excel") as ws:
            ws.send_json(_excel_body(3))
            msgs = []
            while True:
                m = ws.receive_json()
                msgs.append(m)
                if m["type"] in ("done", "error", "cancelled"):
                    break

        progress = [m for m in msgs if m["type"] == "progress"]
        assert [(m["done"], m["total"]) for m in progress] == [(1, 3), (2, 3), (3, 3)]
        assert not any(m["type"] == "log" and "[PROGRESS]" in m["text"] for m in msgs)
        assert msgs[-1]["type"] == "done"
        assert msgs[-1]["total_detail"] == 3


class TestExportExcelCancel:

    def test_cancel_stops_work(self, client, monkeypatch):
        _route_print_to_ws(monkeypatch)
        calls = {"n": 0, "finished": False}

        async def slow_fetch(token, cookies, invoices, tab, invoice_type):
            for i, _ in enumerate(invoices, 1):
                calls["n"] += 1
                report_progress(i, len(invoices))
                await asyncio.sleep(0.2)
            calls["finished"] = True
            return [], []

        monkeypatch.setattr(server, "fetch_all_invoice_details", slow_fetch)

        with client.websocket_connect("/ws/export-excel") as ws:
            ws.send_json(_excel_body(50))
            first = ws.receive_json()
            assert first["type"] == "progress"
            ws.send_json({"type": "cancel"})
            while True:
                m = ws.receive_json()
                if m["type"] != "progress":
                    break
            assert m["type"] == "cancelled"

        assert not calls["finished"]
        assert calls["n"] < 50


class TestPrintPdfCancel:

    def test_cancel(self, client, monkeypatch):
        _route_print_to_ws(monkeypatch)
        finished = {"v": False}

        async def slow_pdf(token, cookies, invoices, tab, invoice_type, missing=None):
            for i in range(len(invoices)):
                report_progress(i + 1, len(invoices))
                await asyncio.sleep(0.2)
            finished["v"] = True
            return [b"pdf"]

        monkeypatch.setattr(server, "generate_and_merge_pdfs", slow_pdf)

        with client.websocket_connect("/ws/print-pdf") as ws:
            ws.send_json(_excel_body(50))
            assert ws.receive_json()["type"] == "progress"
            ws.send_json({"type": "cancel"})
            while True:
                m = ws.receive_json()
                if m["type"] != "progress":
                    break
            assert m["type"] == "cancelled"
        assert not finished["v"]
