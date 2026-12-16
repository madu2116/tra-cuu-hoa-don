"""
Unit tests cho các hàm helper thuần túy trong pdf_export.py.

Bao phủ (không cần Playwright / network):
  - _extract_dvtte_from_xml: lấy <DVTTe> từ file XML
  - _is_qrcode_content_empty: kiểm tra qrcodeContent rỗng trong HTML
  - _patch_html_assets: patch QR, đơn vị tiền tệ, background, JS inline
  - _merge_pdfs: gộp nhiều PDF thành 1 bằng pypdf
  - _fetch_zip: endpoint HDDT/SCO, header chống 403, retry 429/lỗi mạng (mock httpx)

Không test:
  - _html_to_pdf_bytes, _process_one, generate_and_merge_pdfs
    (yêu cầu Playwright + mạng)
"""

import asyncio
import io
import os
import shutil
import tempfile
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import unquote

import httpx
import pytest
from pypdf import PdfWriter, PdfReader

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from pdf_export import (
    _extract_dvtte_from_xml,
    _fetch_zip,
    _is_qrcode_content_empty,
    _patch_html_assets,
    _merge_pdfs,
    SHARED_ASSETS_DIR,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_minimal_pdf() -> bytes:
    """Tạo PDF hợp lệ tối thiểu (1 trang trắng A4) bằng pypdf."""
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_tmpdir():
    """Tạo thư mục tạm, trả về path — caller chịu trách nhiệm cleanup."""
    return tempfile.mkdtemp(prefix="test_pdf_")


# HTML tối thiểu có đủ các element cần test
_MINIMAL_HTML = """\
<!DOCTYPE html>
<html>
<head><title>Test</title></head>
<body>
<div id="qrcodeTable">
  <input id="qrcodeContent" value="" />
</div>
<ul>
  <li><div class="data-item"><div class="di-label">
    <span>H&igrave;nh thức thanh to&aacute;n:</span></div>
    <div class="di-value"><div>Chuyển khoản</div></div>
  </div></li>
</ul>
<script src="details.js"></script>
</body>
</html>
"""

_HTML_QR_HAS_VALUE = """\
<!DOCTYPE html>
<html><body>
<input id="qrcodeContent" value="00020101023826..." />
<script src="details.js"></script>
</body></html>
"""


# ===========================================================================
# _extract_dvtte_from_xml
# ===========================================================================

class TestExtractDvtteFromXml:

    def test_found_uppercase(self):
        tmp = _make_tmpdir()
        try:
            Path(tmp, "invoice.xml").write_text(
                "<HoaDon><DVTTe>VND</DVTTe></HoaDon>", encoding="utf-8"
            )
            assert _extract_dvtte_from_xml(tmp) == "VND"
        finally:
            shutil.rmtree(tmp)

    def test_found_lowercase_tag(self):
        """Regex có re.IGNORECASE — tag viết thường cũng match."""
        tmp = _make_tmpdir()
        try:
            Path(tmp, "invoice.xml").write_text(
                "<HoaDon><dvtte>USD</dvtte></HoaDon>", encoding="utf-8"
            )
            assert _extract_dvtte_from_xml(tmp) == "USD"
        finally:
            shutil.rmtree(tmp)

    def test_whitespace_stripped(self):
        tmp = _make_tmpdir()
        try:
            Path(tmp, "invoice.xml").write_text(
                "<HoaDon><DVTTe>  EUR  </DVTTe></HoaDon>", encoding="utf-8"
            )
            assert _extract_dvtte_from_xml(tmp) == "EUR"
        finally:
            shutil.rmtree(tmp)

    def test_missing_tag_returns_none(self):
        tmp = _make_tmpdir()
        try:
            Path(tmp, "invoice.xml").write_text(
                "<HoaDon><NoThere>X</NoThere></HoaDon>", encoding="utf-8"
            )
            assert _extract_dvtte_from_xml(tmp) is None
        finally:
            shutil.rmtree(tmp)

    def test_empty_tag_returns_none(self):
        tmp = _make_tmpdir()
        try:
            Path(tmp, "invoice.xml").write_text(
                "<HoaDon><DVTTe></DVTTe></HoaDon>", encoding="utf-8"
            )
            assert _extract_dvtte_from_xml(tmp) is None
        finally:
            shutil.rmtree(tmp)

    def test_no_xml_file_returns_none(self):
        tmp = _make_tmpdir()
        try:
            assert _extract_dvtte_from_xml(tmp) is None
        finally:
            shutil.rmtree(tmp)


# ===========================================================================
# _is_qrcode_content_empty
# ===========================================================================

class TestIsQrcodeContentEmpty:

    def _write_html(self, content: str) -> str:
        tmp = _make_tmpdir()
        html_path = os.path.join(tmp, "invoice.html")
        Path(html_path).write_text(content, encoding="utf-8")
        return html_path, tmp

    def test_empty_double_quotes(self):
        html = '<input id="qrcodeContent" value="">'
        path, tmp = self._write_html(html)
        try:
            assert _is_qrcode_content_empty(path) is True
        finally:
            shutil.rmtree(tmp)

    def test_empty_single_quotes(self):
        html = "<input id='qrcodeContent' value=''>"
        path, tmp = self._write_html(html)
        try:
            assert _is_qrcode_content_empty(path) is True
        finally:
            shutil.rmtree(tmp)

    def test_nonempty_value_returns_false(self):
        html = '<input id="qrcodeContent" value="00020101...">'
        path, tmp = self._write_html(html)
        try:
            assert _is_qrcode_content_empty(path) is False
        finally:
            shutil.rmtree(tmp)

    def test_no_qrcode_input_returns_false(self):
        html = '<input id="otherField" value="">'
        path, tmp = self._write_html(html)
        try:
            assert _is_qrcode_content_empty(path) is False
        finally:
            shutil.rmtree(tmp)

    def test_attributes_in_different_order(self):
        """id và value có thể đổi thứ tự."""
        html = '<input type="hidden" id="qrcodeContent" name="qrc" value="">'
        path, tmp = self._write_html(html)
        try:
            assert _is_qrcode_content_empty(path) is True
        finally:
            shutil.rmtree(tmp)

    def test_nonexistent_file_returns_false(self):
        assert _is_qrcode_content_empty("/nonexistent/path/invoice.html") is False


# ===========================================================================
# _patch_html_assets
# ===========================================================================

class TestPatchHtmlAssets:
    """
    Test _patch_html_assets với temp dir chứa invoice.html và fake assets.
    SHARED_ASSETS_DIR (invoice_assets/) có sẵn details.js và viewinvoice-bg.jpg
    nên các test dùng fallback từ shared dir — không cần copy assets vào tmp.
    """

    def _setup_tmp(self, html_content: str) -> tuple[str, str]:
        """Tạo tmp dir + invoice.html, trả về (html_path, tmp_dir)."""
        tmp = _make_tmpdir()
        html_path = os.path.join(tmp, "invoice.html")
        Path(html_path).write_text(html_content, encoding="utf-8")
        return html_path, tmp

    # --- Fix 3: QR override ---

    def test_qr_override_patches_empty_value(self):
        """Khi qrcodeContent rỗng và có override → điền giá trị vào."""
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            result = _patch_html_assets(html_path, qrcode_override="QRDATA123")
            assert result["qr_patched"] is True
            content = Path(html_path).read_text(encoding="utf-8")
            assert 'value="QRDATA123"' in content
        finally:
            shutil.rmtree(tmp)

    def test_qr_override_no_op_when_value_nonempty(self):
        """Nếu qrcodeContent đã có value → không patch, không ghi đè."""
        html_path, tmp = self._setup_tmp(_HTML_QR_HAS_VALUE)
        try:
            result = _patch_html_assets(html_path, qrcode_override="NEW_QR")
            assert result["qr_patched"] is False
            content = Path(html_path).read_text(encoding="utf-8")
            assert "NEW_QR" not in content
            assert "00020101023826..." in content  # giá trị gốc giữ nguyên
        finally:
            shutil.rmtree(tmp)

    def test_no_qr_override_qr_patched_false(self):
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            result = _patch_html_assets(html_path)
            assert result["qr_patched"] is False
        finally:
            shutil.rmtree(tmp)

    # --- Fix 4: currency override ---

    def test_currency_override_injects_li_when_missing(self):
        """Khi HTML không có 'Đơn vị tiền tệ' + có pattern → inject <li>."""
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            result = _patch_html_assets(html_path, currency_override="VND")
            assert result["currency_patched"] is True
            content = Path(html_path).read_text(encoding="utf-8")
            assert "Đơn vị tiền tệ" in content
            assert "VND" in content
        finally:
            shutil.rmtree(tmp)

    def test_currency_no_op_when_already_present(self):
        html_with_currency = _MINIMAL_HTML.replace(
            "</ul>",
            '<li><span>Đơn vị tiền tệ:</span> USD</li></ul>'
        )
        html_path, tmp = self._setup_tmp(html_with_currency)
        try:
            result = _patch_html_assets(html_path, currency_override="VND")
            assert result["currency_patched"] is False
            content = Path(html_path).read_text(encoding="utf-8")
            assert "USD" in content   # giá trị gốc giữ nguyên
        finally:
            shutil.rmtree(tmp)

    def test_no_currency_override_currency_patched_false(self):
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            result = _patch_html_assets(html_path)
            assert result["currency_patched"] is False
        finally:
            shutil.rmtree(tmp)

    def test_currency_li_contains_correct_value(self):
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            _patch_html_assets(html_path, currency_override="EUR")
            content = Path(html_path).read_text(encoding="utf-8")
            assert "EUR" in content
        finally:
            shutil.rmtree(tmp)

    # --- Fix 1: background injection ---

    def test_background_div_injected_after_body_tag(self):
        """Khi viewinvoice-bg.jpg tồn tại (dùng SHARED_ASSETS_DIR), phải inject div."""
        if not (SHARED_ASSETS_DIR / "viewinvoice-bg.jpg").exists():
            pytest.skip("viewinvoice-bg.jpg không có trong shared assets")
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            _patch_html_assets(html_path)
            content = Path(html_path).read_text(encoding="utf-8")
            assert "position:fixed" in content
            assert "background-image:url(" in content
            assert "viewinvoice-bg.jpg" in content
        finally:
            shutil.rmtree(tmp)

    def test_background_uses_file_uri(self):
        """Background URL phải là file:// absolute path để Chromium load được."""
        if not (SHARED_ASSETS_DIR / "viewinvoice-bg.jpg").exists():
            pytest.skip("viewinvoice-bg.jpg không có trong shared assets")
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            _patch_html_assets(html_path)
            content = Path(html_path).read_text(encoding="utf-8")
            assert "file://" in content
        finally:
            shutil.rmtree(tmp)

    # --- Fix 2: JS inline ---

    def test_js_inlined_from_shared_assets(self):
        """Script src='details.js' phải được thay bằng nội dung inline."""
        if not (SHARED_ASSETS_DIR / "details.js").exists():
            pytest.skip("details.js không có trong shared assets")
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            _patch_html_assets(html_path)
            content = Path(html_path).read_text(encoding="utf-8")
            assert 'src="details.js"' not in content
            assert "<script>" in content   # inline script đã thay thế
        finally:
            shutil.rmtree(tmp)

    def test_js_inlined_from_local_dir(self):
        """Nếu details.js có ngay trong html_dir → dùng file đó (ưu tiên hơn shared).

        _JS_INLINE_CACHE là module-level dict — phải clear trước khi test để tránh
        bị ảnh hưởng bởi cache từ bài test trước (test_js_inlined_from_shared_assets
        đã load shared details.js vào cache với key "details.js", che mất local file).
        """
        import pdf_export
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        saved_cache = dict(pdf_export._JS_INLINE_CACHE)
        pdf_export._JS_INLINE_CACHE.clear()
        try:
            Path(tmp, "details.js").write_text("var FAKE_JS = 1;", encoding="utf-8")
            _patch_html_assets(html_path)
            content = Path(html_path).read_text(encoding="utf-8")
            assert "FAKE_JS" in content
        finally:
            pdf_export._JS_INLINE_CACHE.clear()
            pdf_export._JS_INLINE_CACHE.update(saved_cache)
            shutil.rmtree(tmp)

    # --- Return dict structure ---

    def test_returns_dict_with_expected_keys(self):
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            result = _patch_html_assets(html_path)
            assert "qr_patched" in result
            assert "currency_patched" in result
        finally:
            shutil.rmtree(tmp)

    def test_all_patches_applied_together(self):
        """Tất cả 4 fix chạy cùng lúc và không xung đột."""
        if not (SHARED_ASSETS_DIR / "details.js").exists():
            pytest.skip("details.js không có trong shared assets")
        html_path, tmp = self._setup_tmp(_MINIMAL_HTML)
        try:
            result = _patch_html_assets(
                html_path,
                qrcode_override="QRDATA",
                currency_override="VND",
            )
            assert result["qr_patched"] is True
            assert result["currency_patched"] is True
            content = Path(html_path).read_text(encoding="utf-8")
            assert "QRDATA" in content
            assert "Đơn vị tiền tệ" in content
            assert "<script>" in content  # JS inlined
        finally:
            shutil.rmtree(tmp)


# ===========================================================================
# _merge_pdfs
# ===========================================================================

class TestMergePdfs:

    def test_single_pdf_returns_same_pages(self):
        pdf = _make_minimal_pdf()
        merged = _merge_pdfs([pdf])
        reader = PdfReader(io.BytesIO(merged))
        assert len(reader.pages) == 1

    def test_two_pdfs_pages_combined(self):
        pdf1 = _make_minimal_pdf()
        pdf2 = _make_minimal_pdf()
        merged = _merge_pdfs([pdf1, pdf2])
        reader = PdfReader(io.BytesIO(merged))
        assert len(reader.pages) == 2

    def test_five_pdfs_page_count(self):
        pdfs = [_make_minimal_pdf() for _ in range(5)]
        merged = _merge_pdfs(pdfs)
        reader = PdfReader(io.BytesIO(merged))
        assert len(reader.pages) == 5

    def test_returns_bytes(self):
        merged = _merge_pdfs([_make_minimal_pdf()])
        assert isinstance(merged, bytes)

    def test_output_is_valid_pdf(self):
        """Output phải là file PDF hợp lệ — PdfReader không raise exception."""
        merged = _merge_pdfs([_make_minimal_pdf()])
        reader = PdfReader(io.BytesIO(merged))
        assert reader.pages is not None

    def test_merge_preserves_order(self):
        """Không test thứ tự nội dung (blank pages), nhưng tổng số trang đúng."""
        pdfs = [_make_minimal_pdf() for _ in range(10)]
        merged = _merge_pdfs(pdfs)
        reader = PdfReader(io.BytesIO(merged))
        assert len(reader.pages) == 10


# ===========================================================================
# _fetch_zip
# ===========================================================================

_SAMPLE_INV = {"nbmst": "0123456789", "khhdon": "C26MTT", "shdon": "5007", "khmshdon": "1"}
_NO_SLEEP = AsyncMock()


def _resp(status: int, content: bytes = b"", text: str = "") -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.content = content
    r.text = text
    return r


def _client(*responses) -> AsyncMock:
    client = AsyncMock(spec=httpx.AsyncClient)
    client.get.side_effect = list(responses)
    return client


def _run(client, invoice_type="hddt", tab="mua_vao"):
    with patch("asyncio.sleep", _NO_SLEEP):
        return asyncio.run(_fetch_zip(client, "tok", _SAMPLE_INV, tab, invoice_type))


class TestFetchZip:

    def test_hddt_calls_query_export_xml(self):
        client = _client(_resp(200, b"PK"))
        _run(client, "hddt")
        url = client.get.call_args[0][0]
        assert "/api/query/invoices/export-xml?" in url
        assert "/sco-query/" not in url

    def test_sco_calls_sco_query_export_xml(self):
        client = _client(_resp(200, b"PK"))
        _run(client, "may_tinh_tien")
        assert "/api/sco-query/invoices/export-xml?" in client.get.call_args[0][0]

    def test_query_params_in_url(self):
        client = _client(_resp(200, b"PK"))
        _run(client)
        url = client.get.call_args[0][0]
        for k, v in _SAMPLE_INV.items():
            assert f"{k}={v}" in url

    def test_headers_have_priority_and_request_id(self):
        """Bug đã gặp (2026-10-27): export-xml qua Playwright context.request chỉ
        gửi 4 header, thiếu priority/request-id → 403 "hành vi không hợp lệ" —
        In PDF hỏng hoàn toàn trong khi search/Excel (đã có 2 header) vẫn chạy."""
        client = _client(_resp(200, b"PK"))
        _run(client, "may_tinh_tien")
        headers = client.get.call_args.kwargs["headers"]
        assert headers["priority"] == "u=1, i"
        assert headers["request-id"]
        assert headers["Authorization"] == "Bearer tok"
        assert unquote(headers["Action"]) == "Xuất xml (hóa đơn máy tính tiền mua vào)"
        assert headers["sec-fetch-site"] == "same-origin"

    @pytest.mark.parametrize("tab,itype,label", [
        ("mua_vao", "hddt",          "Xuất xml (hóa đơn mua vào)"),
        ("mua_vao", "may_tinh_tien", "Xuất xml (hóa đơn máy tính tiền mua vào)"),
        ("ban_ra",  "hddt",          "Xuất xml (hóa đơn bán ra)"),
        ("ban_ra",  "may_tinh_tien", "Xuất xml (hóa đơn máy tính tiền bán ra)"),
    ])
    def test_action_matches_web_label(self, tab, itype, label):
        """Action khớp đúng nhãn web GDT gửi (encodeURIComponent, giữ ngoặc)."""
        client = _client(_resp(200, b"PK"))
        _run(client, itype, tab)
        action = client.get.call_args.kwargs["headers"]["Action"]
        assert unquote(action) == label
        assert "(" in action and "%20" in action

    def test_headers_all_ascii(self):
        """Header phải ASCII thuần (bài học "kết-xuất-xml" → Invalid character)."""
        client = _client(_resp(200, b"PK"))
        _run(client)
        for k, v in client.get.call_args.kwargs["headers"].items():
            assert v.isascii(), k

    def test_200_returns_bytes(self):
        data, err = _run(_client(_resp(200, b"PKzip")))
        assert data == b"PKzip"
        assert err is None

    def test_403_returns_reason_without_retry(self):
        client = _client(_resp(403, text="Hệ thống phát hiện hành vi không hợp lệ"))
        data, err = _run(client)
        assert data is None
        assert err.startswith("HTTP 403")
        assert "không hợp lệ" in err
        assert client.get.call_count == 1

    def test_429_then_200_retries(self):
        client = _client(_resp(429), _resp(200, b"PK"))
        data, err = _run(client)
        assert data == b"PK"
        assert client.get.call_count == 2

    def test_429_three_times_gives_up(self):
        client = _client(_resp(429), _resp(429), _resp(429))
        data, err = _run(client)
        assert data is None
        assert "429" in err
        assert client.get.call_count == 3

    def test_cassandra_timeout_500_retried(self):
        """Lỗi tạm thời phía GDT (gặp lại trong test thật 2026-10-27) → thử lại."""
        cass = _resp(500, text='{"message":"Cassandra timeout during read query at consistency LOCAL_ONE"}')
        client = _client(cass, _resp(200, b"PK"))
        data, err = _run(client)
        assert data == b"PK" and client.get.call_count == 2

    def test_other_500_not_retried(self):
        client = _client(_resp(500, text='{"message":"Không có quyền xem hóa đơn này"}'))
        data, err = _run(client)
        assert data is None and client.get.call_count == 1

    def test_transport_error_retries_then_succeeds(self):
        client = _client(httpx.TransportError("reset"), _resp(200, b"PK"))
        data, err = _run(client)
        assert data == b"PK"
        assert client.get.call_count == 2

    def test_transport_error_three_times_gives_up(self):
        client = _client(*(httpx.TransportError("reset") for _ in range(3)))
        data, err = _run(client)
        assert data is None
        assert "Lỗi mạng" in err
