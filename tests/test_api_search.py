"""
Unit tests cho api_search.py.

Bao phủ tất cả các bug đã gặp trong thực tế:
  - RSQL field name sai (nmcmnd → nmcccd)
  - ttxly mặc định cho mua_vao
  - ttxly bị loại khi có nmcccd (Cassandra ALLOW FILTERING)
  - unhiem==1 bị gửi lên SCO endpoint (không hỗ trợ)
  - Endpoint sai: ttxly=8 dùng /query thay vì /sco-query
  - Detail endpoint sai: hóa đơn SCO dùng /query/invoices/detail
  - MUA_VAO_TTXLY_VALUES không tách theo invoice_type
  - _split_monthly: chia khoảng thời gian > 1 tháng

Chạy:
    pip install pytest
    pytest tests/ -v
"""

import asyncio
import base64
import json
import sys
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import httpx

# Đảm bảo import được module từ thư mục gốc project
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from api_search import (
    _build_search_string,
    _split_monthly,
    _decode_jwt_mst,
    _make_headers,
    _ACTION_LABELS,
    fetch_invoice_detail,
    fetch_all_invoice_details,
    search_invoices_api,
    _fetch_range,
    MUA_VAO_TTXLY_VALUES,
    API_BASE,
    ENDPOINTS,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_jwt(payload: dict) -> str:
    """Tạo JWT giả (không ký) để test _decode_jwt_mst."""
    header  = base64.urlsafe_b64encode(b'{"alg":"HS256"}').rstrip(b"=").decode()
    body    = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"{header}.{body}.fakesig"


def _parts(rsql: str) -> set[str]:
    """Tách RSQL thành set các điều kiện để assert không phụ thuộc thứ tự."""
    return set(rsql.split(";")) if rsql else set()


# ===========================================================================
# _build_search_string
# ===========================================================================

class TestBuildSearchString:

    # --- Khoảng ngày ---

    def test_date_range(self):
        s = _build_search_string({"tu_ngay": "01/06/2026", "den_ngay": "30/06/2026"})
        assert "tdlap=ge=01/06/2026T00:00:00" in s
        assert "tdlap=le=30/06/2026T23:59:59" in s

    def test_no_date(self):
        s = _build_search_string({"tab": "mua_vao", "ttxly": "5"})
        assert "tdlap" not in s

    # --- ttxly defaults ---

    def test_mua_vao_no_ttxly_defaults_to_5(self):
        """Lỗi đã gặp: thiếu ttxly cho mua_vao → server 500 "is invalid"."""
        s = _build_search_string({"tab": "mua_vao"})
        assert "ttxly==5" in s

    def test_mua_vao_explicit_ttxly_6(self):
        s = _build_search_string({"tab": "mua_vao", "ttxly": "6"})
        assert "ttxly==6" in s
        assert "ttxly==5" not in s

    def test_ban_ra_no_ttxly_not_added(self):
        """ban_ra cho phép bỏ qua ttxly."""
        s = _build_search_string({"tab": "ban_ra"})
        assert "ttxly" not in s

    def test_ban_ra_explicit_ttxly(self):
        s = _build_search_string({"tab": "ban_ra", "ttxly": "5"})
        assert "ttxly==5" in s

    # --- nmcccd (CCCD người mua) ---

    def test_nmcccd_present_removes_ttxly(self):
        """
        Bug đã gặp: gửi nmcccd + ttxly lên GDT → Cassandra 'ALLOW FILTERING' error.
        Web thực tế bỏ ttxly khi có nmcccd.
        """
        s = _build_search_string({"tab": "mua_vao", "nmcccd": "012345678901"})
        assert "nmcccd==012345678901" in s
        assert "ttxly" not in s

    def test_nmcccd_correct_field_name(self):
        """Bug đã gặp: dùng nhầm field name 'nmcmnd' thay vì 'nmcccd'."""
        s = _build_search_string({"tab": "mua_vao", "nmcccd": "999"})
        assert "nmcccd==999" in s
        assert "nmcmnd" not in s

    def test_nmcccd_with_explicit_ttxly_still_removes_ttxly(self):
        """Dù user chọn ttxly=5 cụ thể nhưng vẫn phải bỏ ttxly khi có nmcccd."""
        s = _build_search_string({"tab": "mua_vao", "ttxly": "5", "nmcccd": "123"})
        assert "nmcccd==123" in s
        assert "ttxly" not in s

    def test_no_nmcccd_keeps_ttxly(self):
        s = _build_search_string({"tab": "mua_vao", "ttxly": "5"})
        assert "ttxly==5" in s
        assert "nmcccd" not in s

    # --- unhiem (ủy nhiệm) ---

    def test_uynhiem_hddt_adds_unhiem(self):
        s = _build_search_string({"tab": "mua_vao", "invoice_type": "hddt", "uynhiem": True})
        assert "unhiem==1" in s

    def test_uynhiem_sco_does_not_add_unhiem(self):
        """Bug đã gặp: gửi unhiem==1 lên SCO endpoint → 500 'is invalid'."""
        s = _build_search_string({
            "tab": "mua_vao", "invoice_type": "may_tinh_tien", "uynhiem": True
        })
        assert "unhiem==1" not in s

    def test_uynhiem_default_invoice_type_adds_unhiem(self):
        """invoice_type mặc định là hddt → unhiem được thêm."""
        s = _build_search_string({"tab": "mua_vao", "uynhiem": True})
        assert "unhiem==1" in s

    def test_no_uynhiem_no_unhiem(self):
        s = _build_search_string({"tab": "mua_vao"})
        assert "unhiem" not in s

    # --- Các filter khác ---

    def test_nbmst(self):
        s = _build_search_string({"tab": "mua_vao", "nbmst": "0123456789"})
        assert "nbmst==0123456789" in s

    def test_nmmst(self):
        s = _build_search_string({"tab": "ban_ra", "nmmst": "0123456789"})
        assert "nmmst==0123456789" in s

    def test_tthai(self):
        s = _build_search_string({"tab": "mua_vao", "ttxly": "5", "tthai": "1"})
        assert "tthai==1" in s

    def test_khhdon_shdon_khmshdon(self):
        s = _build_search_string({
            "tab": "mua_vao", "ttxly": "5",
            "khhdon": "C26TAA", "shdon": "100", "khmshdon": "1"
        })
        assert "khhdon==C26TAA" in s
        assert "shdon==100" in s
        assert "khmshdon==1" in s

    # --- Kịch bản thực tế đầy đủ ---

    def test_full_mua_vao_hddt(self):
        """Kịch bản search thông thường: mua_vao, HDDT, tất cả filter."""
        s = _build_search_string({
            "tab":          "mua_vao",
            "invoice_type": "hddt",
            "tu_ngay":      "01/07/2026",
            "den_ngay":     "01/07/2026",
            "ttxly":        "5",
            "nbmst":        "0123456789",
            "uynhiem":      True,
        })
        parts = _parts(s)
        assert "tdlap=ge=01/07/2026T00:00:00" in parts
        assert "tdlap=le=01/07/2026T23:59:59" in parts
        assert "ttxly==5" in parts
        assert "nbmst==0123456789" in parts
        assert "unhiem==1" in parts

    def test_full_mua_vao_sco_no_unhiem_no_nmcccd(self):
        """SCO tab, ttxly=8: không có unhiem (SCO không hỗ trợ)."""
        s = _build_search_string({
            "tab":          "mua_vao",
            "invoice_type": "may_tinh_tien",
            "tu_ngay":      "01/07/2026",
            "den_ngay":     "01/07/2026",
            "ttxly":        "8",
            "uynhiem":      True,
        })
        assert "ttxly==8" in s
        assert "unhiem==1" not in s

    def test_full_cccd_search(self):
        """Search theo CCCD: không có ttxly, có nmcccd."""
        s = _build_search_string({
            "tab":      "mua_vao",
            "tu_ngay":  "01/07/2026",
            "den_ngay":  "01/07/2026",
            "nmcccd":   "012345678901",
        })
        assert "nmcccd==012345678901" in s
        assert "ttxly" not in s


# ===========================================================================
# _split_monthly
# ===========================================================================

class TestSplitMonthly:

    def test_same_month_single_chunk(self):
        chunks = _split_monthly("01/07/2026", "31/07/2026")
        assert chunks == [("01/07/2026", "31/07/2026")]

    def test_partial_month_single_chunk(self):
        chunks = _split_monthly("10/07/2026", "25/07/2026")
        assert chunks == [("10/07/2026", "25/07/2026")]

    def test_single_day(self):
        chunks = _split_monthly("15/07/2026", "15/07/2026")
        assert chunks == [("15/07/2026", "15/07/2026")]

    def test_two_months(self):
        chunks = _split_monthly("01/06/2026", "31/07/2026")
        assert len(chunks) == 2
        assert chunks[0] == ("01/06/2026", "30/06/2026")
        assert chunks[1] == ("01/07/2026", "31/07/2026")

    def test_cross_month_mid(self):
        """Khoảng bắt đầu giữa tháng, kết thúc giữa tháng tiếp theo."""
        chunks = _split_monthly("15/06/2026", "15/07/2026")
        assert len(chunks) == 2
        assert chunks[0] == ("15/06/2026", "30/06/2026")
        assert chunks[1] == ("01/07/2026", "15/07/2026")

    def test_three_months(self):
        chunks = _split_monthly("01/05/2026", "31/07/2026")
        assert len(chunks) == 3

    def test_full_year(self):
        chunks = _split_monthly("01/01/2026", "31/12/2026")
        assert len(chunks) == 12
        assert chunks[0][0]  == "01/01/2026"
        assert chunks[-1][1] == "31/12/2026"

    def test_year_boundary_dec_jan(self):
        """Khoảng qua năm mới: tháng 12/2025 → tháng 1/2026."""
        chunks = _split_monthly("15/12/2025", "15/01/2026")
        assert len(chunks) == 2
        assert chunks[0] == ("15/12/2025", "31/12/2025")
        assert chunks[1] == ("01/01/2026", "15/01/2026")

    def test_chunks_are_contiguous(self):
        """Kiểm tra không có ngày bị bỏ sót giữa các chunk."""
        from datetime import datetime, timedelta as td
        chunks = _split_monthly("01/01/2026", "30/06/2026")
        for i in range(len(chunks) - 1):
            end_cur   = datetime.strptime(chunks[i][1],   "%d/%m/%Y")
            start_next = datetime.strptime(chunks[i+1][0], "%d/%m/%Y")
            assert start_next - end_cur == td(days=1), \
                f"Chunk {i} và {i+1} không liên tiếp: {chunks[i][1]} → {chunks[i+1][0]}"


# ===========================================================================
# _decode_jwt_mst
# ===========================================================================

class TestDecodeJwtMst:

    def test_mst_field(self):
        token = _make_jwt({"mst": "0123456789"})
        assert _decode_jwt_mst(token) == "0123456789"

    def test_sub_field_fallback(self):
        token = _make_jwt({"sub": "0123456789"})
        assert _decode_jwt_mst(token) == "0123456789"

    def test_username_field_fallback(self):
        token = _make_jwt({"username": "admin"})
        assert _decode_jwt_mst(token) == "admin"

    def test_taxcode_field_fallback(self):
        token = _make_jwt({"taxCode": "0123456789"})
        assert _decode_jwt_mst(token) == "0123456789"

    def test_mst_takes_priority_over_sub(self):
        token = _make_jwt({"mst": "mst_value", "sub": "sub_value"})
        assert _decode_jwt_mst(token) == "mst_value"

    def test_invalid_token_returns_none(self):
        assert _decode_jwt_mst("not.a.valid.jwt") is None

    def test_empty_token_returns_none(self):
        assert _decode_jwt_mst("") is None

    def test_no_known_field_returns_none(self):
        token = _make_jwt({"iat": 1234567, "exp": 9999999})
        assert _decode_jwt_mst(token) is None


# ===========================================================================
# MUA_VAO_TTXLY_VALUES — cấu trúc đúng
# ===========================================================================

class TestMuaVaoTtxlyValues:

    def test_hddt_contains_5_and_6(self):
        """HDDT: ttxly=5 (cấp mã) và ttxly=6 (nhận không mã)."""
        assert "5" in MUA_VAO_TTXLY_VALUES["hddt"]
        assert "6" in MUA_VAO_TTXLY_VALUES["hddt"]

    def test_hddt_does_not_contain_8(self):
        """Bug đã gặp: ttxly=8 trên HDDT endpoint trả kết quả sai."""
        assert "8" not in MUA_VAO_TTXLY_VALUES["hddt"]

    def test_sco_contains_only_8(self):
        """SCO: chỉ có ttxly=8 (hóa đơn máy tính tiền)."""
        assert MUA_VAO_TTXLY_VALUES["may_tinh_tien"] == ["8"]

    def test_sco_does_not_contain_5_or_6(self):
        assert "5" not in MUA_VAO_TTXLY_VALUES["may_tinh_tien"]
        assert "6" not in MUA_VAO_TTXLY_VALUES["may_tinh_tien"]


# ===========================================================================
# Endpoint selection logic
# ===========================================================================

class TestEndpointSelection:

    def _endpoint_for(self, tab: str, invoice_type: str, ttxly: str = "") -> str:
        """
        Mô phỏng logic chọn endpoint trong _fetch_range, không cần gọi HTTP.
        """
        effective_type = invoice_type
        if ttxly == "8":
            effective_type = "may_tinh_tien"
        if effective_type == "may_tinh_tien":
            key = f"{tab}_sco"
        else:
            key = tab
        return API_BASE + ENDPOINTS.get(key, ENDPOINTS["mua_vao"])

    def test_hddt_mua_vao(self):
        url = self._endpoint_for("mua_vao", "hddt", "5")
        assert url == f"{API_BASE}/query/invoices/purchase"

    def test_hddt_ban_ra(self):
        url = self._endpoint_for("ban_ra", "hddt", "5")
        assert url == f"{API_BASE}/query/invoices/sold"

    def test_sco_mua_vao(self):
        url = self._endpoint_for("mua_vao", "may_tinh_tien", "8")
        assert url == f"{API_BASE}/sco-query/invoices/purchase"

    def test_sco_ban_ra(self):
        url = self._endpoint_for("ban_ra", "may_tinh_tien", "8")
        assert url == f"{API_BASE}/sco-query/invoices/sold"

    def test_ttxly_8_auto_switches_to_sco(self):
        """
        Bug đã gặp: chọn ttxly=8 trên HDDT tab → dùng HDDT endpoint
        → server trả 12 kết quả sai (phải là 0 như web thực tế).
        """
        url = self._endpoint_for("mua_vao", "hddt", "8")
        assert "/sco-query/" in url, "ttxly=8 phải dùng SCO endpoint"

    def test_ttxly_5_stays_hddt(self):
        url = self._endpoint_for("mua_vao", "hddt", "5")
        assert "/query/" in url and "/sco-query/" not in url

    def test_ttxly_6_stays_hddt(self):
        url = self._endpoint_for("mua_vao", "hddt", "6")
        assert "/query/" in url and "/sco-query/" not in url


# ===========================================================================
# Detail endpoint selection
# ===========================================================================

class TestDetailEndpointSelection:

    def _detail_url_for(self, invoice_type: str, inv: dict) -> str:
        """Mô phỏng logic URL trong fetch_invoice_detail."""
        qs_parts = {
            "nbmst":    inv.get("nbmst", ""),
            "khhdon":   inv.get("khhdon", ""),
            "shdon":    inv.get("shdon", ""),
            "khmshdon": inv.get("khmshdon", ""),
        }
        qs = "&".join(f"{k}={v}" for k, v in qs_parts.items() if v)
        path = "/sco-query/invoices/detail" if invoice_type == "may_tinh_tien" \
               else "/query/invoices/detail"
        return f"{API_BASE}{path}?{qs}"

    def test_hddt_uses_query_detail(self):
        """Bug đã gặp: hóa đơn SCO dùng /query/invoices/detail → 500 'Không có quyền'."""
        url = self._detail_url_for("hddt", {"khhdon": "C26TAA", "shdon": "100"})
        assert "/query/invoices/detail" in url
        assert "/sco-query/" not in url

    def test_sco_uses_sco_query_detail(self):
        url = self._detail_url_for("may_tinh_tien", {"khhdon": "C26MTT", "shdon": "4627"})
        assert "/sco-query/invoices/detail" in url
        assert "/api/query/" not in url  # không dùng HDDT endpoint

    def test_detail_url_contains_params(self):
        inv = {"nbmst": "0123456789", "khhdon": "C26TAA", "shdon": "100", "khmshdon": "1"}
        url = self._detail_url_for("hddt", inv)
        assert "nbmst=0123456789" in url
        assert "khhdon=C26TAA" in url
        assert "shdon=100" in url
        assert "khmshdon=1" in url

    def test_detail_url_skips_empty_params(self):
        """Param rỗng không được append vào URL."""
        inv = {"khhdon": "C26TAA", "shdon": "100"}  # không có nbmst, khmshdon
        url = self._detail_url_for("hddt", inv)
        assert "nbmst=" not in url
        assert "khmshdon=" not in url


# ===========================================================================
# _make_headers
# ===========================================================================

class TestMakeHeaders:

    def test_bearer_token_format(self):
        headers = _make_headers("my_token_123")
        assert headers["Authorization"] == "Bearer my_token_123"

    def test_accept_language_is_vi(self):
        headers = _make_headers("tok")
        assert headers["Accept-Language"].startswith("vi")

    def test_all_required_keys_present(self):
        headers = _make_headers("tok", "mua_vao")
        for key in ("Authorization", "Accept", "Accept-Language", "Action", "End-Point", "Origin", "Referer", "User-Agent"):
            assert key in headers, f"Thiếu header: {key}"

    def test_end_point_is_correct(self):
        headers = _make_headers("tok")
        assert headers["End-Point"] == "/tra-cuu/tra-cuu-hoa-don"

    def test_origin_is_gdt(self):
        headers = _make_headers("tok")
        assert headers["Origin"] == "https://hoadondientu.gdt.gov.vn"

    def test_priority_and_request_id_present(self):
        """priority + request-id là nguyên nhân THẬT của 403 "hành vi không
        hợp lệ" — thiếu 2 header này thì WAF chặn dù token/cookie hợp lệ
        (xem CLAUDE.md 2026-09-24 "TÌM RA NGUYÊN NHÂN THẬT CỦA 403")."""
        headers = _make_headers("tok")
        assert headers["priority"] == "u=1, i"
        assert headers["request-id"]

    def test_request_id_is_unique_per_call(self):
        h1 = _make_headers("tok")
        h2 = _make_headers("tok")
        assert h1["request-id"] != h2["request-id"]

    def test_mua_vao_action_differs_from_ban_ra(self):
        h_mv = _make_headers("tok", "mua_vao")
        h_br = _make_headers("tok", "ban_ra")
        assert h_mv["Action"] != h_br["Action"]

    def test_mua_vao_action_encodes_mua_vao(self):
        """Action header cho mua_vao phải chứa encoding của 'mua vào'."""
        h = _make_headers("tok", "mua_vao")
        assert "mua%20v%C3%A0o" in h["Action"]

    def test_ban_ra_action_encodes_ban_ra(self):
        """Action header cho ban_ra phải chứa encoding của 'bán ra'."""
        h = _make_headers("tok", "ban_ra")
        assert "b%C3%A1n%20ra" in h["Action"]

    def test_unknown_tab_falls_back_to_mua_vao(self):
        """Tab không xác định → dùng Action của mua_vao (không raise error)."""
        h = _make_headers("tok", "unknown_tab")
        assert h["Action"] == _ACTION_LABELS["mua_vao"]

    def test_all_values_are_ascii_only(self):
        """
        Bug đã gặp: Action header với ký tự non-ASCII gây 'Invalid character in
        header content' khi gửi qua httpx. Mọi giá trị header phải ASCII-safe.
        """
        for tab in ("mua_vao", "ban_ra"):
            headers = _make_headers("tok", tab)
            for k, v in headers.items():
                assert v.isascii(), (
                    f"Header '{k}' (tab={tab}) chứa ký tự non-ASCII: {v!r}"
                )


# ===========================================================================
# fetch_invoice_detail — mock HTTP
# ===========================================================================

_SAMPLE_INV = {
    "nbmst": "0123456789",
    "khhdon": "C26TAA",
    "shdon": "100",
    "khmshdon": "1",
}

_NO_SLEEP = AsyncMock()  # asyncio.sleep mock — không sleep thật


def _make_mock_client(status: int = 200, json_data: dict = None, exc=None):
    """Tạo AsyncMock httpx.AsyncClient với hành vi cố định."""
    mock_resp = MagicMock()
    mock_resp.status_code = status
    if json_data is not None:
        mock_resp.json.return_value = json_data

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    if exc:
        mock_client.get.side_effect = exc
    else:
        mock_client.get.return_value = mock_resp
    return mock_client


class TestFetchInvoiceDetailMock:

    def test_hddt_calls_query_detail_endpoint(self):
        """HDDT: URL phải chứa /query/invoices/detail (không phải sco-query)."""
        client = _make_mock_client(json_data={"khhdon": "C26TAA"})
        with patch("asyncio.sleep", _NO_SLEEP):
            result = asyncio.run(
                fetch_invoice_detail("tok", _SAMPLE_INV, client, "mua_vao", "hddt")
            )
        url_called = client.get.call_args[0][0]
        assert "/query/invoices/detail" in url_called
        assert "/sco-query/" not in url_called

    def test_sco_calls_sco_query_detail_endpoint(self):
        """
        Bug đã gặp: hóa đơn SCO gọi /query/invoices/detail → HTTP 500
        'Không có quyền xem hóa đơn này'.
        """
        client = _make_mock_client(json_data={"khhdon": "C26MTT"})
        with patch("asyncio.sleep", _NO_SLEEP):
            result = asyncio.run(
                fetch_invoice_detail("tok", _SAMPLE_INV, client, "mua_vao", "may_tinh_tien")
            )
        url_called = client.get.call_args[0][0]
        assert "/sco-query/invoices/detail" in url_called

    def test_success_200_returns_json(self):
        json_data = {"khhdon": "C26TAA", "hdhhdvu": [{"ten": "Hàng A"}]}
        client = _make_mock_client(status=200, json_data=json_data)
        with patch("asyncio.sleep", _NO_SLEEP):
            result = asyncio.run(
                fetch_invoice_detail("tok", _SAMPLE_INV, client, "mua_vao", "hddt")
            )
        assert result is not None
        assert result["khhdon"] == "C26TAA"

    def test_non_200_returns_none(self):
        """HTTP 404/500 → trả None, không raise exception."""
        client = _make_mock_client(status=500)
        with patch("asyncio.sleep", _NO_SLEEP):
            result = asyncio.run(
                fetch_invoice_detail("tok", _SAMPLE_INV, client, "mua_vao", "hddt")
            )
        assert result is None

    def test_404_returns_none(self):
        client = _make_mock_client(status=404)
        with patch("asyncio.sleep", _NO_SLEEP):
            result = asyncio.run(
                fetch_invoice_detail("tok", _SAMPLE_INV, client, "mua_vao", "hddt")
            )
        assert result is None

    def test_429_then_200_retries_and_succeeds(self):
        """HTTP 429 → retry → 200: cuối cùng trả được dữ liệu."""
        resp_429 = MagicMock()
        resp_429.status_code = 429
        resp_200 = MagicMock()
        resp_200.status_code = 200
        resp_200.json.return_value = {"khhdon": "C26TAA"}

        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.side_effect = [resp_429, resp_200]

        with patch("asyncio.sleep", _NO_SLEEP):
            result = asyncio.run(
                fetch_invoice_detail("tok", _SAMPLE_INV, client, "mua_vao", "hddt")
            )
        assert result is not None
        assert client.get.call_count == 2

    def test_transport_error_retries_then_succeeds(self):
        """Lỗi mạng thoáng qua (TransportError) → retry → thành công."""
        resp_200 = MagicMock()
        resp_200.status_code = 200
        resp_200.json.return_value = {"khhdon": "C26TAA"}

        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.side_effect = [
            httpx.TransportError("connection reset"),
            resp_200,
        ]

        with patch("asyncio.sleep", _NO_SLEEP):
            result = asyncio.run(
                fetch_invoice_detail("tok", _SAMPLE_INV, client, "mua_vao", "hddt")
            )
        assert result is not None
        assert client.get.call_count == 2

    def test_transport_error_all_3_attempts_returns_none(self):
        """
        Bug đã gặp: không có retry → 1 lần mạng giật giữa 162 request tuần tự
        là mất hẳn 1 hóa đơn khỏi Excel. Sau khi fix: retry 3 lần, tất cả fail
        → trả None (log ✗), không crash server.
        """
        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.side_effect = httpx.TransportError("persistent error")

        with patch("asyncio.sleep", _NO_SLEEP):
            result = asyncio.run(
                fetch_invoice_detail("tok", _SAMPLE_INV, client, "mua_vao", "hddt")
            )
        assert result is None
        assert client.get.call_count == 3

    def test_429_all_3_attempts_returns_none(self):
        """429 liên tục 3 lần → trả None (không retry vô hạn)."""
        resp_429 = MagicMock()
        resp_429.status_code = 429

        client = AsyncMock(spec=httpx.AsyncClient)
        client.get.return_value = resp_429

        with patch("asyncio.sleep", _NO_SLEEP):
            result = asyncio.run(
                fetch_invoice_detail("tok", _SAMPLE_INV, client, "mua_vao", "hddt")
            )
        assert result is None
        assert client.get.call_count == 3

    def test_url_contains_invoice_params(self):
        """URL phải chứa đủ nbmst, khhdon, shdon, khmshdon."""
        client = _make_mock_client(json_data={})
        inv = {"nbmst": "0123456789", "khhdon": "C26TAA", "shdon": "999", "khmshdon": "1"}
        with patch("asyncio.sleep", _NO_SLEEP):
            asyncio.run(fetch_invoice_detail("tok", inv, client, "mua_vao", "hddt"))
        url = client.get.call_args[0][0]
        assert "nbmst=0123456789" in url
        assert "khhdon=C26TAA" in url
        assert "shdon=999" in url
        assert "khmshdon=1" in url

    def test_bearer_token_in_request_headers(self):
        """Authorization: Bearer <token> phải được gửi kèm mọi request."""
        client = _make_mock_client(json_data={})
        with patch("asyncio.sleep", _NO_SLEEP):
            asyncio.run(fetch_invoice_detail("mytoken123", _SAMPLE_INV, client))
        headers_sent = client.get.call_args[1].get("headers", {})
        assert "Authorization" in headers_sent
        assert "mytoken123" in headers_sent["Authorization"]


# ===========================================================================
# search_invoices_api — điều phối toàn bộ luồng search
# ===========================================================================

_SAMPLE_INVS = [
    {"khhdon": "C26TAA", "shdon": "100", "nbmst": "0123456789", "khmshdon": "1"},
    {"khhdon": "C26TAA", "shdon": "101", "nbmst": "0123456789", "khmshdon": "1"},
    {"khhdon": "C26TAA", "shdon": "102", "nbmst": "0123456789", "khmshdon": "1"},
]


class TestSearchInvoicesApi:
    """
    search_invoices_api là hàm điều phối chính: xử lý "Tất cả" (ttxly=""),
    chia tháng, dedup, và chọn endpoint theo invoice_type.
    Mock _fetch_range để tránh HTTP thật.
    """

    def _run(self, params, fetch_range_fn):
        with patch("api_search._fetch_range", side_effect=fetch_range_fn), \
             patch("asyncio.sleep", _NO_SLEEP):
            return asyncio.run(search_invoices_api("tok", params))

    # --- "Tất cả" branching ---

    def test_tat_ca_hddt_calls_ttxly_5_then_6(self):
        """
        "Tất cả" (ttxly="") + HDDT → gọi đệ quy với ttxly=5 rồi ttxly=6.
        Không bao giờ gọi _fetch_range với ttxly="" (server mua_vao bắt buộc
        phải có ttxly cụ thể — thiếu thì HTTP 500 "is invalid").
        """
        called = []

        async def track(token, params, t1, t2, client, seen_ids, captcha=None):
            called.append(str(params.get("ttxly", "")))
            ttxly = str(params.get("ttxly", ""))
            row = {"id": f"inv_{ttxly}"}
            seen_ids.add(row["id"])
            return [row], 1

        self._run(
            {"tab": "mua_vao", "invoice_type": "hddt", "ttxly": "",
             "tu_ngay": "01/07/2026", "den_ngay": "01/07/2026"},
            track,
        )
        assert "5" in called
        assert "6" in called
        assert "" not in called  # không truyền ttxly rỗng xuống

    def test_tat_ca_sco_calls_only_ttxly_8(self):
        """
        "Tất cả" + SCO → chỉ gọi với ttxly=8.
        MUA_VAO_TTXLY_VALUES["may_tinh_tien"] = ["8"], không có 5 hay 6.
        """
        called = []

        async def track(token, params, t1, t2, client, seen_ids, captcha=None):
            called.append(str(params.get("ttxly", "")))
            row = {"id": "inv_8"}
            seen_ids.add(row["id"])
            return [row], 1

        results, _ = self._run(
            {"tab": "mua_vao", "invoice_type": "may_tinh_tien", "ttxly": "",
             "tu_ngay": "01/07/2026", "den_ngay": "01/07/2026"},
            track,
        )
        assert called == ["8"]
        assert len(results) == 1

    def test_tat_ca_ban_ra_does_not_recurse(self):
        """
        ban_ra + ttxly="" → không đệ quy (server ban_ra cho phép bỏ ttxly),
        gọi thẳng _fetch_range đúng 1 lần.
        """
        call_count = [0]

        async def count(token, params, t1, t2, client, seen_ids, captcha=None):
            call_count[0] += 1
            return [{"id": "br1"}], 1

        self._run(
            {"tab": "ban_ra", "ttxly": "",
             "tu_ngay": "01/07/2026", "den_ngay": "01/07/2026"},
            count,
        )
        assert call_count[0] == 1

    def test_tat_ca_bypassed_when_nmcccd_present(self):
        """
        Bug đã gặp: nmcccd + ttxly="" + mua_vao → Cassandra ALLOW FILTERING error
        khi có cả nmcccd + ttxly + tdlap. Web thực tế bỏ ttxly → code phải
        skip recursion và gọi 1 request duy nhất (không có ttxly trong RSQL).
        """
        call_count = [0]

        async def count(token, params, t1, t2, client, seen_ids, captcha=None):
            call_count[0] += 1
            return [{"id": "cccd_inv"}], 1

        self._run(
            {"tab": "mua_vao", "ttxly": "", "nmcccd": "012345678901",
             "tu_ngay": "01/07/2026", "den_ngay": "01/07/2026"},
            count,
        )
        assert call_count[0] == 1  # không đệ quy theo ttxly_values

    # --- Deduplication ---

    def test_dedup_invoice_appearing_in_both_ttxly_batches(self):
        """
        Invoice trùng id xuất hiện ở cả ttxly=5 và ttxly=6
        → kết quả cuối chỉ còn 1 bản (outer dedup trong search_invoices_api).
        total vẫn cộng dồn cả 2 (không deduplicate total).
        """
        async def same_inv(token, params, t1, t2, client, seen_ids, captcha=None):
            row = {"id": "SAME_ID", "shdon": "999"}
            return [row], 1  # total=1 mỗi batch

        results, total = self._run(
            {"tab": "mua_vao", "invoice_type": "hddt", "ttxly": "",
             "tu_ngay": "01/07/2026", "den_ngay": "01/07/2026"},
            same_inv,
        )
        assert len(results) == 1   # deduplicated về 1 bản
        assert total == 2          # 2 batch × total=1 = cộng dồn 2

    # --- grand_total ---

    def test_grand_total_sums_all_sub_calls(self):
        """grand_total = tổng total báo về từ mỗi ttxly sub-call."""
        async def total_100(token, params, t1, t2, client, seen_ids, captcha=None):
            ttxly = str(params.get("ttxly", ""))
            row = {"id": f"inv_{ttxly}"}
            seen_ids.add(row["id"])
            return [row], 100  # mỗi batch báo total=100

        _, total = self._run(
            {"tab": "mua_vao", "invoice_type": "hddt", "ttxly": "",
             "tu_ngay": "01/07/2026", "den_ngay": "01/07/2026"},
            total_100,
        )
        assert total == 200  # HDDT: 2 batch (ttxly=5, 6) × 100

    # --- Non-recursive path ---

    def test_specific_ttxly_calls_fetch_range_exactly_once(self):
        """ttxly="5" cụ thể → không đệ quy, gọi _fetch_range đúng 1 lần."""
        call_count = [0]

        async def count(token, params, t1, t2, client, seen_ids, captcha=None):
            call_count[0] += 1
            return [{"id": "inv5"}], 1

        self._run(
            {"tab": "mua_vao", "ttxly": "5",
             "tu_ngay": "01/07/2026", "den_ngay": "01/07/2026"},
            count,
        )
        assert call_count[0] == 1

    def test_multi_month_range_calls_fetch_range_per_month(self):
        """Khoảng 2 tháng → _fetch_range được gọi 2 lần (mỗi chunk 1 tháng)."""
        call_count = [0]

        async def count(token, params, t1, t2, client, seen_ids, captcha=None):
            call_count[0] += 1
            row = {"id": f"inv{call_count[0]}"}
            seen_ids.add(row["id"])
            return [row], 1

        self._run(
            {"tab": "mua_vao", "ttxly": "5",
             "tu_ngay": "01/06/2026", "den_ngay": "31/07/2026"},
            count,
        )
        assert call_count[0] == 2

    def test_empty_api_response(self):
        async def empty(token, params, t1, t2, client, seen_ids, captcha=None):
            return [], 0

        results, total = self._run(
            {"tab": "mua_vao", "ttxly": "5",
             "tu_ngay": "01/07/2026", "den_ngay": "01/07/2026"},
            empty,
        )
        assert results == []
        assert total == 0


# ===========================================================================
# fetch_all_invoice_details — batch fetch /detail
# ===========================================================================

class TestFetchAllInvoiceDetails:
    """
    Batch fetch /detail cho danh sách hóa đơn.
    Mock fetch_invoice_detail để tránh HTTP thật.
    """

    def _run(self, invoices, detail_fn, invoice_type="hddt"):
        with patch("api_search.fetch_invoice_detail", side_effect=detail_fn), \
             patch("asyncio.sleep", _NO_SLEEP):
            return asyncio.run(
                fetch_all_invoice_details("tok", {}, invoices, invoice_type=invoice_type)
            )

    def test_all_success(self):
        async def ok(token, inv, client, tab, invoice_type):
            return {"shdon": inv["shdon"], "hdhhdvu": []}

        details, failed = self._run(_SAMPLE_INVS, ok)
        assert len(details) == 3
        assert failed == []

    def test_partial_failure(self):
        async def second_fails(token, inv, client, tab, invoice_type):
            return None if inv["shdon"] == "101" else {"shdon": inv["shdon"]}

        details, failed = self._run(_SAMPLE_INVS, second_fails)
        assert len(details) == 2
        assert len(failed) == 1

    def test_failed_label_format(self):
        """Label trong failed list phải có format 'khhdon/shdon'."""
        async def fail_all(token, inv, client, tab, invoice_type):
            return None

        _, failed = self._run([_SAMPLE_INVS[0]], fail_all)
        assert failed[0] == "C26TAA/100"

    def test_all_fail(self):
        async def fail_all(token, inv, client, tab, invoice_type):
            return None

        details, failed = self._run(_SAMPLE_INVS, fail_all)
        assert details == []
        assert len(failed) == 3

    def test_empty_invoices(self):
        async def never_called(*args):
            raise AssertionError("Không nên gọi khi không có hóa đơn")

        details, failed = self._run([], never_called)
        assert details == [] and failed == []

    def test_count_integrity(self):
        """len(details) + len(failed) == len(invoices) trong mọi trường hợp."""
        async def half_fail(token, inv, client, tab, invoice_type):
            return {"shdon": inv["shdon"]} if int(inv["shdon"]) % 2 == 0 else None

        details, failed = self._run(_SAMPLE_INVS, half_fail)
        assert len(details) + len(failed) == len(_SAMPLE_INVS)

    def test_returns_tuple_of_two_lists(self):
        async def ok(token, inv, client, tab, invoice_type):
            return {"shdon": inv["shdon"]}

        result = self._run(_SAMPLE_INVS, ok)
        assert isinstance(result, tuple) and len(result) == 2
        assert isinstance(result[0], list) and isinstance(result[1], list)

    def test_invoice_type_passed_through(self):
        """invoice_type phải được truyền đúng xuống từng lần gọi."""
        received = []

        async def capture(token, inv, client, tab, invoice_type):
            received.append(invoice_type)
            return {"shdon": inv["shdon"]}

        self._run([_SAMPLE_INVS[0]], capture, invoice_type="may_tinh_tien")
        assert received == ["may_tinh_tien"]

    def test_sco_invoice_type_passed_to_each_call(self):
        """Khi invoice_type=may_tinh_tien → mọi request đều dùng SCO."""
        received = []

        async def capture(token, inv, client, tab, invoice_type):
            received.append(invoice_type)
            return {"shdon": inv["shdon"]}

        self._run(_SAMPLE_INVS, capture, invoice_type="may_tinh_tien")
        assert all(t == "may_tinh_tien" for t in received)
        assert len(received) == 3


# ===========================================================================
# _fetch_range — endpoint selection (actual function, không phải simulate)
# ===========================================================================

class TestFetchRangeEndpointActual:
    """
    Gọi _fetch_range thật với _fetch_page mocked — xác nhận ctx["url"]
    được chọn đúng theo invoice_type và ttxly.
    Bổ sung cho TestEndpointSelection (vốn chỉ simulate logic, không gọi hàm thật).
    """

    def _get_ctx(self, params: dict) -> dict:
        captured = {}

        async def capture_ctx(ctx, state=None):
            captured.update(ctx)
            return [], 0, None  # (rows, total, next_cursor)

        with patch("api_search._fetch_page", side_effect=capture_ctx), \
             patch("asyncio.sleep", _NO_SLEEP):
            asyncio.run(
                _fetch_range(
                    "tok", params,
                    "01/07/2026", "01/07/2026",
                    MagicMock(), set(),
                )
            )
        return captured

    def test_hddt_mua_vao_url(self):
        url = self._get_ctx({"tab": "mua_vao", "invoice_type": "hddt", "ttxly": "5"})["url"]
        assert url.endswith("/query/invoices/purchase")

    def test_hddt_ban_ra_url(self):
        url = self._get_ctx({"tab": "ban_ra", "invoice_type": "hddt", "ttxly": "5"})["url"]
        assert url.endswith("/query/invoices/sold")

    def test_sco_mua_vao_url(self):
        url = self._get_ctx({"tab": "mua_vao", "invoice_type": "may_tinh_tien", "ttxly": "8"})["url"]
        assert url.endswith("/sco-query/invoices/purchase")

    def test_sco_ban_ra_url(self):
        url = self._get_ctx({"tab": "ban_ra", "invoice_type": "may_tinh_tien", "ttxly": "8"})["url"]
        assert url.endswith("/sco-query/invoices/sold")

    def test_ttxly_8_forces_sco_endpoint(self):
        """
        Bug đã gặp: ttxly=8 trên HDDT tab → vẫn phải dùng SCO endpoint.
        Không có safety net này → trả 12 kết quả sai (phải là 0 như web thực tế).
        """
        url = self._get_ctx({"tab": "mua_vao", "invoice_type": "hddt", "ttxly": "8"})["url"]
        assert "/sco-query/" in url

    def test_rsql_in_ctx_contains_date_and_ttxly(self):
        """ctx['search'] phải chứa RSQL đúng — ttxly và date range."""
        ctx = self._get_ctx({"tab": "mua_vao", "invoice_type": "hddt", "ttxly": "5"})
        search = ctx.get("search", "")
        assert "ttxly==5" in search
        assert "tdlap=ge=01/07/2026" in search
        assert "tdlap=le=01/07/2026" in search

    def test_rsql_no_ttxly_when_nmcccd_present(self):
        """Khi nmcccd có mặt, ttxly bị bỏ khỏi RSQL (Cassandra ALLOW FILTERING)."""
        ctx = self._get_ctx({
            "tab": "mua_vao", "invoice_type": "hddt",
            "ttxly": "", "nmcccd": "012345678901",
        })
        search = ctx.get("search", "")
        assert "nmcccd==012345678901" in search
        assert "ttxly" not in search
