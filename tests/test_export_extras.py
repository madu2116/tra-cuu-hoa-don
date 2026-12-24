"""
Tải XML hàng loạt, xuất bảng kê, huỷ tìm kiếm. Dữ liệu giả hoàn toàn.
"""

import asyncio
import io
import os
import sys
import zipfile

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pdf_export  # noqa: E402
import server  # noqa: E402
from api_search import CaptchaCancelled  # noqa: E402
from pathlib import Path  # noqa: E402
from excel_export import LIST_COLUMNS, generate_list_excel  # noqa: E402


@pytest.fixture
def client():
    return TestClient(server.app)


def _inv(shdon="1", **extra):
    return {"nbmst": "0100000000", "khhdon": "C26TAA", "shdon": shdon, "khmshdon": "1",
            "tdlap": "2026-12-02T17:00:00Z", **extra}


def _gdt_zip(xml=b"<HDon>x</HDon>", name="invoice.xml"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, xml)
        zf.writestr("invoice.html", "<html></html>")
    return buf.getvalue()


# ── XML ─────────────────────────────────────────────────────────────────────

class TestXmlName:

    def test_uses_vietnam_date_and_series(self):
        assert pdf_export.invoice_file_stem(_inv("15")) == "2026-12-03_0100000000_1C26TAA_15"

    def test_no_date(self):
        assert pdf_export.invoice_file_stem(_inv("15", tdlap="")) == "0100000000_1C26TAA_15"

    def test_unsafe_chars_removed(self):
        name = pdf_export.invoice_file_stem(_inv("../..\\a:b"))
        assert "/" not in name and "\\" not in name and ":" not in name


def _run_xml(monkeypatch, invoices, results):
    """results: shdon → (zip_bytes, error)."""
    calls = []

    async def fake_fetch(client, token, inv, tab, invoice_type, log_tag="PDF"):
        calls.append(inv["shdon"])
        return results[inv["shdon"]]

    async def no_sleep(_):
        pass

    monkeypatch.setattr(pdf_export, "_fetch_zip", fake_fetch)
    monkeypatch.setattr(pdf_export.asyncio, "sleep", no_sleep)
    out = asyncio.new_event_loop().run_until_complete(pdf_export.generate_xml_zip("t", {}, invoices))
    return out, calls


class TestGenerateXmlZip:

    def test_keeps_xml_bytes(self, monkeypatch):
        xml = "<HDon>Đơn vị\r\n</HDon>".encode("utf-8")
        (data, count, failed), _ = _run_xml(monkeypatch, [_inv("1")], {"1": (_gdt_zip(xml), None)})
        zf = zipfile.ZipFile(io.BytesIO(data))
        assert zf.namelist() == ["2026-12-03_0100000000_1C26TAA_1.xml"]
        assert zf.read(zf.namelist()[0]) == xml
        assert (count, failed) == (1, [])

    def test_partial_failure_is_listed_in_zip(self, monkeypatch):
        (data, count, failed), _ = _run_xml(
            monkeypatch, [_inv("1"), _inv("2"), _inv("3"), _inv("4")],
            {"1": (_gdt_zip(), None), "2": (None, "HTTP 500: x"),
             "3": (b"not a zip", None), "4": (_gdt_zip(name="other.txt"), None)})
        assert count == 1
        assert failed == ["C26TAA/2", "C26TAA/3", "C26TAA/4"]
        note = zipfile.ZipFile(io.BytesIO(data)).read("_hoa_don_thieu.txt").decode("utf-8")
        assert "C26TAA/2" in note and "C26TAA/4" in note

    def test_all_failed_returns_none(self, monkeypatch):
        (data, count, failed), _ = _run_xml(monkeypatch, [_inv("1")], {"1": (None, "HTTP 500")})
        assert data is None and count == 0 and failed == ["C26TAA/1"]

    def test_expired_token_stops_at_once(self, monkeypatch):
        with pytest.raises(RuntimeError, match="401"):
            _run_xml(monkeypatch, [_inv("1"), _inv("2")],
                     {"1": (None, "HTTP 401: expired"), "2": (_gdt_zip(), None)})

    def test_duplicate_names_do_not_overwrite(self, monkeypatch):
        (data, count, _), _ = _run_xml(monkeypatch, [_inv("1"), _inv("1")], {"1": (_gdt_zip(), None)})
        assert count == 2
        assert len(set(zipfile.ZipFile(io.BytesIO(data)).namelist())) == 2


def _ws_until_end(ws):
    while True:
        m = ws.receive_json()
        if m["type"] in ("done", "error", "cancelled"):
            return m


class TestDownloadXmlWs:

    def test_done_then_download_once(self, client, monkeypatch):
        async def fake(token, cookies, invoices, tab, invoice_type):
            return b"PK-data", 2, ["C26TAA/3"]

        monkeypatch.setattr(server, "generate_xml_zip", fake)
        with client.websocket_connect("/ws/download-xml") as ws:
            ws.send_json({"token": "t", "invoices": [_inv("1"), _inv("2")]})
            m = _ws_until_end(ws)
        assert (m["type"], m["count"], m["failed"]) == ("done", 2, ["C26TAA/3"])
        url = f"/api/download-xml/download/{m['download_id']}"
        res = client.get(url)
        assert res.content == b"PK-data" and "hoa_don_xml.zip" in res.headers["content-disposition"]
        assert client.get(url).status_code == 404

    def test_nothing_downloaded_is_error(self, client, monkeypatch):
        async def fake(*a):
            return None, 0, ["C26TAA/1"]

        monkeypatch.setattr(server, "generate_xml_zip", fake)
        with client.websocket_connect("/ws/download-xml") as ws:
            ws.send_json({"token": "t", "invoices": [_inv()]})
            assert _ws_until_end(ws)["type"] == "error"

    def test_cancel(self, client, monkeypatch):
        state = {"cancelled": False}

        async def slow(*a):
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                state["cancelled"] = True
                raise

        monkeypatch.setattr(server, "generate_xml_zip", slow)
        with client.websocket_connect("/ws/download-xml") as ws:
            ws.send_json({"token": "t", "invoices": [_inv()]})
            ws.send_json({"type": "cancel"})
            assert _ws_until_end(ws)["type"] == "cancelled"
        assert state["cancelled"]


# ── Huỷ tìm kiếm ────────────────────────────────────────────────────────────

class TestSearchCancel:

    def test_cancel_while_searching(self, client, monkeypatch):
        state = {"cancelled": False}

        async def slow(params, ask_captcha):
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                state["cancelled"] = True
                raise

        monkeypatch.setattr(server, "run_search", slow)
        with client.websocket_connect("/ws/search") as ws:
            ws.send_json({"token": "t"})
            ws.send_json({"type": "cancel"})
            assert _ws_until_end(ws)["type"] == "cancelled"
        assert state["cancelled"]

    def test_captcha_answer_still_reaches_search(self, client, monkeypatch):
        async def search(params, ask_captcha):
            first = await ask_captcha("<svg/>", "a")
            second = await ask_captcha("<svg/>", "b")
            return [{"first": first, "second": second}], 1

        monkeypatch.setattr(server, "run_search", search)
        with client.websocket_connect("/ws/search") as ws:
            ws.send_json({"token": "t"})
            assert ws.receive_json()["type"] == "captcha"
            ws.send_json({"type": "captcha_refresh"})
            assert ws.receive_json()["type"] == "captcha"
            ws.send_json({"type": "captcha_answer", "cvalue": "ABC123"})
            m = _ws_until_end(ws)
        assert m["results"] == [{"first": None, "second": "ABC123"}]

    def test_captcha_cancel_still_reports_error(self, client, monkeypatch):
        async def search(params, ask_captcha):
            await ask_captcha("<svg/>", "a")

        monkeypatch.setattr(server, "run_search", search)
        with client.websocket_connect("/ws/search") as ws:
            ws.send_json({"token": "t"})
            ws.receive_json()
            ws.send_json({"type": "captcha_cancel"})
            m = _ws_until_end(ws)
        assert m["type"] == "error" and "huỷ" in m["text"].lower()

    def test_cancel_while_captcha_dialog_open(self, client, monkeypatch):
        async def search(params, ask_captcha):
            await ask_captcha("<svg/>", "a")
            raise CaptchaCancelled("không được tới đây")

        monkeypatch.setattr(server, "run_search", search)
        with client.websocket_connect("/ws/search") as ws:
            ws.send_json({"token": "t"})
            ws.receive_json()
            ws.send_json({"type": "cancel"})
            assert _ws_until_end(ws)["type"] == "cancelled"


# ── Bảng kê ─────────────────────────────────────────────────────────────────

HEADERS = [c[0] for c in LIST_COLUMNS]


def _sheet(invoices, tab="mua_vao"):
    data = generate_list_excel(invoices, "01/12/2026", "24/12/2026", tab)
    return load_workbook(io.BytesIO(data)).active


def _cell(ws, row, header):
    return ws.cell(row=row, column=HEADERS.index(header) + 1)


class TestListExcel:

    def test_page_sends_every_field_the_list_needs(self):
        """Lỗi 24/12: thêm cột ở excel_export mà quên LIST_KEYS → cột trống."""
        import inspect
        import re
        import excel_export
        page = (Path(excel_export.__file__).parent / "templates" / "index.html").read_text(encoding="utf-8")
        sent = set(re.findall(r"'(\w+)'", re.search(r"const LIST_KEYS = \[(.*?)\];", page, re.S).group(1)))
        source = inspect.getsource(excel_export.generate_list_excel)
        needed = set(re.findall(r'inv\.get\("(\w+)"', source)) | set(excel_export._LIST_MONEY_KEYS)
        assert needed - sent == set()


    def test_values_and_total(self):
        ws = _sheet([_inv("1", tgtcthue=100, tgtthue=8, tgtttbso=108, tthai=1, ttxly=5),
                     _inv("2", tgtcthue=200, tgtthue=16, tgtttbso=216, tthai=1, ttxly=5)])
        assert _cell(ws, 5, "Số hóa đơn").value == "1"
        assert _cell(ws, 5, "MST người bán").value == "0100000000"
        assert _cell(ws, 5, "Ngày lập").value == "03/12/2026"
        assert _cell(ws, 6, "Tổng thanh toán").value == 216
        assert _cell(ws, 7, "Tổng thanh toán").value.startswith("=SUM(")
        assert ws.cell(row=7, column=1).value == "Tổng"

    def test_void_invoice_has_zero_money(self):
        ws = _sheet([_inv("1", tgtcthue=100, tgtttbso=108, tthai=4),
                     _inv("2", tgtttbso=50, tthai=6)])
        assert _cell(ws, 5, "Tổng thanh toán").value == 0
        assert _cell(ws, 5, "Tiền chưa thuế").value == 0
        assert _cell(ws, 6, "Tổng thanh toán").value == 0

    def test_address_and_citizen_id_columns_keep_leading_zeros(self):
        ws = _sheet([_inv("1", nbdchi="Số 1 phố Thử", nmcccd="001000000001"), _inv("2")])
        assert _cell(ws, 5, "Địa chỉ người bán").value == "Số 1 phố Thử"
        assert _cell(ws, 5, "Căn cước công dân").value == "001000000001"
        assert _cell(ws, 5, "Căn cước công dân").data_type == "s"
        assert _cell(ws, 6, "Căn cước công dân").value in ("", None)

    def test_missing_money_is_blank_not_zero(self):
        ws = _sheet([_inv("1", tgtttbso=420000, ttcktmai=0),
                     _inv("2", tgtcthue=None, tgtthue="", tgtttbso=10, tthai=6)])
        for row in (5, 6):
            assert _cell(ws, row, "Tiền chưa thuế").value is None
            assert _cell(ws, row, "Tiền thuế").value is None
        assert _cell(ws, 5, "Chiết khấu").value == 0
        assert _cell(ws, 6, "Tổng thanh toán").value == 0

    def test_formula_like_name_stays_text(self):
        ws = _sheet([_inv("1", nbten="=HYPERLINK(\"http://x\")", nmten=None)])
        assert _cell(ws, 5, "Tên người bán").data_type == "s"
        assert _cell(ws, 5, "Tên người mua").value in ("", None)

    def test_mixed_currencies_have_no_total(self):
        ws = _sheet([_inv("1", tgtttbso=10, dvtte="USD", tgia=25000), _inv("2", tgtttbso=10)])
        assert ws.cell(row=7, column=1).value is None

    def test_sales_title(self):
        assert "BÁN RA" in _sheet([_inv()], tab="ban_ra")["A1"].value

    def test_endpoint(self, client):
        res = client.post("/api/export-list", json={"invoices": [_inv("1", tgtttbso=1)],
                                                    "tu_ngay": "01/12/2026", "den_ngay": "24/12/2026"})
        assert res.status_code == 200
        assert load_workbook(io.BytesIO(res.content)).active["A1"].value.startswith("BẢNG KÊ")

    def test_endpoint_empty(self, client):
        assert client.post("/api/export-list", json={"invoices": []}).status_code == 400


# ── Xem / tải 1 hóa đơn ─────────────────────────────────────────────────────

STEM = "2026-12-03_0100000000_1C26TAA_7"


def _export_id(client, path, invoices):
    with client.websocket_connect(path) as ws:
        ws.send_json({"token": "t", "invoices": invoices})
        return _ws_until_end(ws)["download_id"]


class TestSingleInvoice:

    @pytest.fixture(autouse=True)
    def fakes(self, monkeypatch):
        async def pdf(*a, **kw):
            return [b"%PDF-fake"]

        async def xml(*a):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("a.xml", b"<HDon/>")
            return buf.getvalue(), 1, []

        monkeypatch.setattr(server, "generate_and_merge_pdfs", pdf)
        monkeypatch.setattr(server, "generate_xml_zip", xml)

    @pytest.mark.parametrize("query,kind", [("", "attachment"), ("?inline=1", "inline")])
    def test_pdf_named_after_invoice(self, client, query, kind):
        i = _export_id(client, "/ws/print-pdf", [_inv("7")])
        res = client.get(f"/api/print-pdf/download/{i}{query}")
        assert res.headers["content-disposition"] == f"{kind}; filename*=UTF-8''{STEM}.pdf"

    def test_xml_is_returned_unzipped(self, client):
        i = _export_id(client, "/ws/download-xml", [_inv("7")])
        res = client.get(f"/api/download-xml/download/{i}")
        assert res.content == b"<HDon/>"
        assert res.headers["content-disposition"] == f"attachment; filename*=UTF-8''{STEM}.xml"

    def test_bulk_keeps_old_names(self, client):
        two = [_inv("7"), _inv("8")]
        pdf = client.get(f"/api/print-pdf/download/{_export_id(client, '/ws/print-pdf', two)}")
        xml = client.get(f"/api/download-xml/download/{_export_id(client, '/ws/download-xml', two)}")
        assert 'filename="hoa_don.pdf"' in pdf.headers["content-disposition"]
        assert 'filename="hoa_don_xml.zip"' in xml.headers["content-disposition"]


# ── PDF báo hóa đơn thiếu ───────────────────────────────────────────────────

class TestPdfMissing:

    def _run(self, client, monkeypatch, batches, lost):
        async def pdf(token, cookies, invoices, tab, invoice_type, missing=None):
            missing.extend(lost)
            return batches

        monkeypatch.setattr(server, "generate_and_merge_pdfs", pdf)
        with client.websocket_connect("/ws/print-pdf") as ws:
            ws.send_json({"token": "t", "invoices": [_inv("1"), _inv("2"), _inv("3")]})
            return _ws_until_end(ws)

    def test_done_message_lists_missing(self, client, monkeypatch):
        m = self._run(client, monkeypatch, [b"%PDF"], ["C26TAA/2"])
        assert (m["count"], m["failed"]) == (2, ["C26TAA/2"])

    def test_zip_contains_missing_list(self, client, monkeypatch):
        m = self._run(client, monkeypatch, [b"%PDF-1", b"%PDF-2"], ["C26TAA/2"])
        zf = zipfile.ZipFile(io.BytesIO(client.get(f"/api/print-pdf/download/{m['download_id']}").content))
        assert "C26TAA/2" in zf.read("_hoa_don_thieu.txt").decode("utf-8")

    def test_zip_without_missing_has_no_note(self, client, monkeypatch):
        m = self._run(client, monkeypatch, [b"%PDF-1", b"%PDF-2"], [])
        zf = zipfile.ZipFile(io.BytesIO(client.get(f"/api/print-pdf/download/{m['download_id']}").content))
        assert zf.namelist() == ["hoa_don_batch_1.pdf", "hoa_don_batch_2.pdf"]

    def test_generator_fills_missing(self, monkeypatch):
        async def one(sem, context, token, inv, client, tab, invoice_type):
            if inv["shdon"] == "2":
                return {"label": "C26TAA/2", "ok": False, "pdf": None, "error": "x", "warning": None}
            raise RuntimeError("boom")

        class _Ctx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            @property
            def chromium(self):
                return self

            async def launch(self, **kw):
                return self

            async def new_context(self):
                return self

            async def close(self):
                pass

        monkeypatch.setattr(pdf_export, "_process_one", one)
        monkeypatch.setattr(pdf_export, "async_playwright", _Ctx)
        lost = []
        out = asyncio.new_event_loop().run_until_complete(
            pdf_export.generate_and_merge_pdfs("t", {}, [_inv("2"), _inv("3")], missing=lost))
        assert out == [] and lost == ["C26TAA/2", "C26TAA/3"]


def test_invoice_fee_is_counted_once_across_lines():
    """Lỗi 24/12: hóa đơn 2 dòng hàng, phí 20.000 bị cộng thành 40.000."""
    from openpyxl import load_workbook
    from excel_export import generate_excel

    lines = [{"ten": "A", "thtien": 100000}, {"ten": "B", "thtien": 50000}]
    invoices = [_inv("1", tgtphi=20000, tgtttbso=170000, hdhhdvu=lines),
                _inv("2", tgtphi=5000, tgtttbso=155000, hdhhdvu=lines),
                _inv("3", tgtphi=20000, tgtttbso=108, tthai=6, hdhhdvu=lines)]
    data, _ = generate_excel(invoices, "01/12/2026", "24/12/2026")
    ws = load_workbook(io.BytesIO(data)).active
    assert [ws.cell(row=r, column=19).value for r in range(7, 13)] == [20000, 0, 5000, 0, 0, 0]
