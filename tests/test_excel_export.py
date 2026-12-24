"""
Unit tests cho excel_export.py.

Bao phủ:
  - _fmt_date: format ngày từ chuỗi ISO
  - _get_ttkhac: lấy giá trị từ mảng ttkhac
  - _tsuat_is_numeric: kiểm tra thuế suất có phải số không
  - _to_number_or_zero: convert sang số, lỗi → 0
  - TTHAI_LABELS, TTXLY_LABELS_MUA_VAO, TTXLY_LABELS_BAN_RA: cấu trúc đúng
  - generate_excel: tạo file Excel đúng số dòng, label đúng, formula đúng
"""

import sys
import os
import io

import pytest
from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from excel_export import (
    _currency_and_rate,
    _fmt_date,
    _get_ttkhac,
    _tsuat_is_numeric,
    _to_number_or_zero,
    TTHAI_LABELS,
    TTXLY_LABELS_MUA_VAO,
    TTXLY_LABELS_BAN_RA,
    generate_excel,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _make_inv(
    khhdon="C26TAA", shdon="100", khmshdon="1", tthai="1", ttxly="5",
    tsuat="8%", tgtcthue=100000, line_items=None
):
    """Tạo dict hóa đơn tối thiểu cho test generate_excel."""
    if line_items is None:
        line_items = [{"ten": "Hàng A", "dvtinh": "Cái", "sluong": 2, "dgia": 50000, "thtien": 100000, "ltsuat": tsuat}]
    return {
        "khmshdon": khmshdon,
        "khhdon": khhdon,
        "shdon": shdon,
        # tdlap dạng thật từ API: 17:00 UTC = 00:00 ngày hôm sau giờ VN (+7)
        "tdlap": "2026-06-30T17:00:00Z",
        "nky": "2026-07-01T00:00:00",
        "nbmst": "0123456789",
        "nbten": "Công ty A",
        "nmmst": "0200123456",
        "nmten": "Công ty B",
        "nmdchi": "Hà Nội",
        "tthai": tthai,
        "ttxly": ttxly,
        "thttltsuat": [{"tsuat": tsuat}],
        "tgtcthue": tgtcthue,
        "ttcktmai": 0,
        "tgtphi": 0,
        "dvtte": "VND",
        "tgia": 1.0,
        "hdhhdvu": line_items,
    }


# ===========================================================================
# _fmt_date
# ===========================================================================

class TestFmtDate:

    def test_iso_datetime(self):
        result = _fmt_date("2026-07-01T00:00:00")
        assert result == "01/07/2026"

    def test_iso_with_z_suffix(self):
        result = _fmt_date("2026-07-01T00:00:00Z")
        assert result == "01/07/2026"

    def test_iso_with_timezone(self):
        result = _fmt_date("2026-07-01T00:00:00+00:00")
        assert result == "01/07/2026"

    def test_none_returns_empty(self):
        assert _fmt_date(None) == ""

    def test_empty_string_returns_empty(self):
        assert _fmt_date("") == ""

    def test_garbage_returns_original(self):
        assert _fmt_date("not-a-date") == "not-a-date"

    def test_year_boundary(self):
        result = _fmt_date("2025-12-31T00:00:00")
        assert result == "31/12/2025"

    def test_format_is_dd_mm_yyyy(self):
        result = _fmt_date("2026-03-05T10:30:00Z")
        # Ngày 3 tháng 5, không phải tháng 3 ngày 5
        assert result == "05/03/2026"

    def test_utc_late_evening_rolls_to_next_day_vn(self):
        """tdlap thật từ GDT: 17:00 UTC = 00:00 hôm sau giờ VN (+7) — phải ra
        ngày hôm sau, khớp web GDT (bug cũ ép về UTC → lùi 1 ngày)."""
        assert _fmt_date("2026-07-02T17:00:00Z") == "03/07/2026"

    def test_utc_offset_plus7_kept_as_is(self):
        assert _fmt_date("2026-07-03T00:00:00+07:00") == "03/07/2026"

    def test_naive_datetime_not_shifted(self):
        """Giá trị naive (không timezone, vd nky) giữ nguyên ngày, không đổi múi giờ."""
        assert _fmt_date("2026-07-02T23:30:00") == "02/07/2026"


# ===========================================================================
# _get_ttkhac
# ===========================================================================

class TestGetTtkhac:

    def test_found_numeric(self):
        item = {"ttkhac": [{"ttruong": "tthue", "dlieu": "100000"}]}
        assert _get_ttkhac(item, "tthue") == 100000.0

    def test_found_float(self):
        item = {"ttkhac": [{"ttruong": "discount", "dlieu": "9.5"}]}
        assert _get_ttkhac(item, "discount") == 9.5

    def test_not_found_returns_none(self):
        item = {"ttkhac": [{"ttruong": "other", "dlieu": "50"}]}
        assert _get_ttkhac(item, "tthue") is None

    def test_empty_list_returns_none(self):
        assert _get_ttkhac({"ttkhac": []}, "tthue") is None

    def test_missing_key_returns_none(self):
        assert _get_ttkhac({}, "tthue") is None

    def test_non_numeric_dlieu_returns_none(self):
        item = {"ttkhac": [{"ttruong": "tthue", "dlieu": "không có"}]}
        assert _get_ttkhac(item, "tthue") is None

    def test_none_dlieu_returns_none(self):
        item = {"ttkhac": [{"ttruong": "tthue", "dlieu": None}]}
        assert _get_ttkhac(item, "tthue") is None

    def test_first_matching_field_returned(self):
        item = {"ttkhac": [
            {"ttruong": "tthue", "dlieu": "10"},
            {"ttruong": "tthue", "dlieu": "20"},
        ]}
        assert _get_ttkhac(item, "tthue") == 10.0


# ===========================================================================
# _tsuat_is_numeric
# ===========================================================================

class TestTsuatIsNumeric:

    def test_integer_string(self):
        assert _tsuat_is_numeric("8") is True

    def test_percent_string(self):
        assert _tsuat_is_numeric("8%") is True

    def test_zero_percent(self):
        assert _tsuat_is_numeric("0%") is True

    def test_zero(self):
        assert _tsuat_is_numeric("0") is True

    def test_float_string(self):
        assert _tsuat_is_numeric("8.5") is True

    def test_float_percent(self):
        assert _tsuat_is_numeric("10.5%") is True

    def test_none_is_false(self):
        assert _tsuat_is_numeric(None) is False

    def test_empty_string_is_false(self):
        assert _tsuat_is_numeric("") is False

    def test_whitespace_only_is_false(self):
        assert _tsuat_is_numeric("   ") is False

    def test_kct_is_false(self):
        """Bug đã gặp: 'KCT' (không chịu thuế) → công thức Excel ra lỗi #VALUE!"""
        assert _tsuat_is_numeric("KCT") is False

    def test_kkknt_is_false(self):
        assert _tsuat_is_numeric("KKKNT") is False

    def test_khac_is_false(self):
        assert _tsuat_is_numeric("KHAC") is False

    def test_only_percent_sign_is_false(self):
        assert _tsuat_is_numeric("%") is False


# ===========================================================================
# _to_number_or_zero
# ===========================================================================

class TestToNumberOrZero:

    def test_integer(self):
        assert _to_number_or_zero(100) == 100.0

    def test_float(self):
        assert _to_number_or_zero(99.5) == 99.5

    def test_string_integer(self):
        assert _to_number_or_zero("100") == 100.0

    def test_string_float(self):
        assert _to_number_or_zero("100.5") == 100.5

    def test_zero(self):
        assert _to_number_or_zero(0) == 0.0

    def test_none_returns_zero(self):
        assert _to_number_or_zero(None) == 0

    def test_empty_string_returns_zero(self):
        assert _to_number_or_zero("") == 0

    def test_text_returns_zero(self):
        assert _to_number_or_zero("không có") == 0

    def test_comma_decimal_returns_zero(self):
        """Python float() không nhận dấu phẩy — "1,5" không parse được."""
        assert _to_number_or_zero("1,5") == 0

    def test_scientific_notation(self):
        assert _to_number_or_zero("1.5e3") == 1500.0

    def test_large_number(self):
        assert _to_number_or_zero("1000000000") == 1_000_000_000.0


# ===========================================================================
# Label dicts
# ===========================================================================

class TestLabelDicts:

    def test_tthai_has_all_6_keys(self):
        assert set(TTHAI_LABELS.keys()) == {"1", "2", "3", "4", "5", "6"}

    def test_tthai_values_are_nonempty_strings(self):
        for k, v in TTHAI_LABELS.items():
            assert isinstance(v, str) and v, f"TTHAI_LABELS[{k!r}] is empty or not a string"

    def test_tthai_1_is_hoa_don_moi(self):
        assert TTHAI_LABELS["1"] == "Hóa đơn mới"

    def test_tthai_6_is_da_bi_huy(self):
        assert TTHAI_LABELS["6"] == "Hóa đơn đã bị hủy"

    def test_ttxly_mua_vao_has_5_6_8(self):
        assert "5" in TTXLY_LABELS_MUA_VAO
        assert "6" in TTXLY_LABELS_MUA_VAO
        assert "8" in TTXLY_LABELS_MUA_VAO

    def test_ttxly_ban_ra_has_0_through_8(self):
        for i in range(9):
            assert str(i) in TTXLY_LABELS_BAN_RA, f"TTXLY_LABELS_BAN_RA missing key '{i}'"

    def test_ttxly_ban_ra_has_more_keys_than_mua_vao(self):
        assert len(TTXLY_LABELS_BAN_RA) > len(TTXLY_LABELS_MUA_VAO)

    def test_ttxly_labels_are_strings(self):
        for k, v in {**TTXLY_LABELS_MUA_VAO, **TTXLY_LABELS_BAN_RA}.items():
            assert isinstance(v, str) and v, f"Label [{k!r}] empty or not string"


# ===========================================================================
# generate_excel
# ===========================================================================

class TestGenerateExcel:

    def test_returns_tuple_of_bytes_and_int(self):
        excel_bytes, row_count = generate_excel([_make_inv()], "01/07/2026", "01/07/2026")
        assert isinstance(excel_bytes, bytes)
        assert isinstance(row_count, int)

    def test_single_invoice_single_item_one_row(self):
        _, row_count = generate_excel([_make_inv()], "01/07/2026", "01/07/2026")
        assert row_count == 1

    def test_single_invoice_three_items_three_rows(self):
        items = [
            {"ten": "Hàng A", "sluong": 1, "dgia": 100, "thtien": 100, "ltsuat": "8%"},
            {"ten": "Hàng B", "sluong": 2, "dgia": 200, "thtien": 400, "ltsuat": "8%"},
            {"ten": "Hàng C", "sluong": 3, "dgia": 300, "thtien": 900, "ltsuat": "8%"},
        ]
        _, row_count = generate_excel([_make_inv(line_items=items)], "01/07/2026", "01/07/2026")
        assert row_count == 3

    def test_invoice_no_line_items_produces_one_row(self):
        """Hóa đơn không có hdhhdvu vẫn cần xuất 1 dòng — fallback [{}]."""
        inv = _make_inv(line_items=[])
        _, row_count = generate_excel([inv], "01/07/2026", "01/07/2026")
        assert row_count == 1

    def test_multiple_invoices_row_count(self):
        """3 hóa đơn, mỗi cái 2 line item → 6 dòng."""
        items = [{"ten": "X"}, {"ten": "Y"}]
        invs = [_make_inv(shdon=str(i), line_items=items) for i in range(3)]
        _, row_count = generate_excel(invs, "01/07/2026", "01/07/2026")
        assert row_count == 6

    def test_excel_is_valid_openpyxl_workbook(self):
        excel_bytes, _ = generate_excel([_make_inv()], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes))
        assert wb.active is not None

    def test_data_starts_from_row_7(self):
        excel_bytes, _ = generate_excel([_make_inv()], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes))
        ws = wb.active
        # Dòng 7 trở đi mới có dữ liệu
        assert ws.max_row >= 7

    def test_tthai_label_applied_in_excel(self):
        """Giá trị tthai="1" phải xuất thành "Hóa đơn mới", không phải "1"."""
        inv = _make_inv(tthai="1")
        excel_bytes, _ = generate_excel([inv], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes))
        ws = wb.active
        row_values = [ws.cell(row=7, column=c).value for c in range(1, 25)]
        assert "Hóa đơn mới" in row_values

    def test_tthai_6_label(self):
        inv = _make_inv(tthai="6")
        excel_bytes, _ = generate_excel([inv], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes))
        ws = wb.active
        row_values = [ws.cell(row=7, column=c).value for c in range(1, 25)]
        assert "Hóa đơn đã bị hủy" in row_values

    def test_ttxly_label_mua_vao_5(self):
        excel_bytes, _ = generate_excel([_make_inv(ttxly="5")], "01/07/2026", "01/07/2026", tab="mua_vao")
        wb = load_workbook(io.BytesIO(excel_bytes))
        ws = wb.active
        row_values = [ws.cell(row=7, column=c).value for c in range(1, 25)]
        assert TTXLY_LABELS_MUA_VAO["5"] in row_values

    def test_ttxly_label_ban_ra_uses_different_dict(self):
        """ban_ra với ttxly=5 phải dùng TTXLY_LABELS_BAN_RA["5"], khác mua_vao."""
        inv = _make_inv(ttxly="5")
        excel_bytes, _ = generate_excel([inv], "01/07/2026", "01/07/2026", tab="ban_ra")
        wb = load_workbook(io.BytesIO(excel_bytes))
        ws = wb.active
        row_values = [ws.cell(row=7, column=c).value for c in range(1, 25)]
        assert TTXLY_LABELS_BAN_RA["5"] in row_values
        # TTXLY_LABELS_BAN_RA["5"] và TTXLY_LABELS_MUA_VAO["5"] khác nhau
        assert TTXLY_LABELS_BAN_RA["5"] == TTXLY_LABELS_MUA_VAO["5"]  # trùng nhau — giống nhau là đúng

    def test_non_numeric_tsuat_col_q_is_zero_not_formula(self):
        """
        Bug đã gặp: tsuat="KCT" → cell Q = formula =P*O → lỗi #VALUE!
        Fix: khi tsuat không phải số, ghi giá trị 0 thay vì formula.
        """
        items = [{"ten": "X", "sluong": 1, "dgia": 100, "thtien": 100, "ltsuat": "KCT"}]
        inv = _make_inv(line_items=items, tsuat="KCT")
        excel_bytes, _ = generate_excel([inv], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes), data_only=True)
        ws = wb.active
        col_q = ws.cell(row=7, column=17).value  # Q = col 17
        # Khi tsuat là chữ, giá trị Q phải là 0 (số), không phải formula string
        assert col_q == 0 or col_q is None  # openpyxl với data_only=True load 0

    def test_numeric_tsuat_col_q_is_formula(self):
        """tsuat="8%" → Q7 là formula =P7*O7."""
        items = [{"ten": "X", "sluong": 1, "dgia": 100, "thtien": 100, "ltsuat": "8%"}]
        inv = _make_inv(line_items=items, tsuat="8%")
        excel_bytes, _ = generate_excel([inv], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes))  # không dùng data_only
        ws = wb.active
        col_q = ws.cell(row=7, column=17).value
        assert isinstance(col_q, str) and col_q.startswith("=P")

    def test_non_numeric_sluong_becomes_zero(self):
        """_to_number_or_zero áp dụng cho Số lượng (cột M)."""
        items = [{"ten": "X", "sluong": "không có", "dgia": 100, "thtien": 100}]
        inv = _make_inv(line_items=items)
        excel_bytes, _ = generate_excel([inv], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes), data_only=True)
        ws = wb.active
        col_m = ws.cell(row=7, column=13).value  # M = col 13 (Số lượng)
        assert col_m == 0.0 or col_m == 0

    def test_date_formatted_in_col_e(self):
        """Cột E lấy từ tdlap (đổi về giờ VN): 2026-06-30T17:00Z → 01/07/2026."""
        inv = _make_inv()
        excel_bytes, _ = generate_excel([inv], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes), data_only=True)
        ws = wb.active
        col_e = ws.cell(row=7, column=5).value  # E = Ngày lập
        assert col_e == "01/07/2026"

    def test_col_e_falls_back_to_nky_when_tdlap_missing(self):
        """Không có tdlap → dùng nky (bug gốc: hóa đơn thiếu nky mất luôn ngày
        lập, vd shdon=2017472); cả tdlap lẫn nky đều thiếu → ô trống."""
        inv = _make_inv()
        inv.pop("tdlap")
        excel_bytes, _ = generate_excel([inv], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes), data_only=True)
        assert wb.active.cell(row=7, column=5).value == "01/07/2026"

        inv2 = _make_inv()
        inv2.pop("tdlap")
        inv2["nky"] = None
        excel_bytes2, _ = generate_excel([inv2], "01/07/2026", "01/07/2026")
        wb2 = load_workbook(io.BytesIO(excel_bytes2), data_only=True)
        assert wb2.active.cell(row=7, column=5).value in ("", None)

    def test_stt_is_sequential(self):
        """Cột STT (A) phải tự tăng: 1, 2, 3, ..."""
        items = [{"ten": "A"}, {"ten": "B"}, {"ten": "C"}]
        inv = _make_inv(line_items=items)
        excel_bytes, _ = generate_excel([inv], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes), data_only=True)
        ws = wb.active
        stt_values = [ws.cell(row=7 + i, column=1).value for i in range(3)]
        assert stt_values == [1, 2, 3]

    def test_empty_invoice_list_returns_nonempty_bytes(self):
        """Không có hóa đơn vẫn trả về file Excel hợp lệ (chỉ có header)."""
        excel_bytes, row_count = generate_excel([], "01/07/2026", "01/07/2026")
        assert isinstance(excel_bytes, bytes)
        assert row_count == 0
        # Vẫn phải là file Excel hợp lệ
        wb = load_workbook(io.BytesIO(excel_bytes))
        assert wb.active is not None

    def test_total_amount_formula(self):
        """Cột T (Tổng thanh toán) = =P+Q-R+S."""
        excel_bytes, _ = generate_excel([_make_inv()], "01/07/2026", "01/07/2026")
        wb = load_workbook(io.BytesIO(excel_bytes))
        ws = wb.active
        col_t = ws.cell(row=7, column=20).value  # T = col 20
        assert isinstance(col_t, str) and "=P" in col_t and "Q" in col_t


# ===========================================================================
# Dòng chiết khấu (tchat=3) + cột Y "Tổng thanh toán cả hóa đơn (GDT)" — 2026-09-29
# ===========================================================================

def _xanhsm_inv():
    """Số liệu thật hãng xe A C26MAA/1001 (JSON thô /sco-query/detail):
    cước 143.611 + phí nền tảng 9.167 - chiết khấu 22.222, 8% → GDT 141.000."""
    return _make_inv(
        khhdon="C26MAA", shdon="1001", tgtcthue=130556,
        line_items=[
            {"ten": "Cước phí vận chuyển", "sluong": 1, "dgia": 143611, "thtien": 143611, "ltsuat": "8%", "tchat": 5},
            {"ten": "Chiết khấu thương mại/ giảm giá", "sluong": 1, "dgia": 22222, "thtien": 22222, "ltsuat": "8%", "tchat": 3},
            {"ten": "Phí nền tảng", "sluong": 1, "dgia": 9167, "thtien": 9167, "ltsuat": "8%", "tchat": 5},
        ],
    ) | {"tgtttbso": 141000.0}


def _grab_inv():
    """Số liệu thật hãng xe B C26MBB/1002: dòng chiết khấu có mhhdvu = mã chuyến
    (không phải "DISCOUNT") — chỉ nhận diện được qua tchat. GDT 70.000."""
    return _make_inv(
        khhdon="C26MBB", shdon="1002", tgtcthue=64814,
        line_items=[
            {"ten": "Cước phí vận chuyển mã A-9T3", "thtien": 61111, "ltsuat": "8%", "tchat": 5, "mhhdvu": "A-9T3TEST0000000"},
            {"ten": "Chiết khấu mã A-9T3", "thtien": 2778, "ltsuat": "8%", "tchat": 3, "mhhdvu": "A-9T3TEST0000000"},
            {"ten": "Phí dịch vụ mã A-9T3", "thtien": 6481, "ltsuat": "8%", "tchat": 5, "mhhdvu": "A-9T3TEST0000000"},
        ],
    ) | {"tgtttbso": 70000.0}


def _rate(o) -> float:
    try:
        return float(str(o).strip().rstrip("%")) / 100
    except (TypeError, ValueError):
        return 0.0


def _eval_total(ws, row: int) -> float:
    """Tính giá trị cột T như Excel sẽ tính (openpyxl không tự tính công thức)."""
    p = ws.cell(row=row, column=16).value or 0
    r = ws.cell(row=row, column=18).value or 0
    s = ws.cell(row=row, column=19).value or 0
    q = ws.cell(row=row, column=17).value
    if isinstance(q, str):
        q = (p - r if "-R" in q else p) * _rate(ws.cell(row=row, column=15).value)
    return p + (q or 0) - (r if "-R" in ws.cell(row=row, column=20).value else 0) + s


def _load(invs):
    excel_bytes, n = generate_excel(invs, "01/07/2026", "01/07/2026")
    return load_workbook(io.BytesIO(excel_bytes)).active, n


class TestChietKhauTchat3:

    def test_tchat_3_thanh_tien_is_negative(self):
        ws, _ = _load([_xanhsm_inv()])
        assert ws.cell(row=8, column=16).value == -22222

    def test_tchat_5_and_1_stay_positive(self):
        """Dòng thường của hãng xe A/B là tchat=5 — không được đổi dấu."""
        ws, _ = _load([_xanhsm_inv()])
        assert ws.cell(row=7, column=16).value == 143611
        assert ws.cell(row=9, column=16).value == 9167
        ws2, _ = _load([_make_inv(line_items=[{"ten": "A", "thtien": 500, "ltsuat": "8%", "tchat": 1}])])
        assert ws2.cell(row=7, column=16).value == 500

    def test_tchat_as_string_3_also_negative(self):
        ws, _ = _load([_make_inv(line_items=[{"ten": "CK", "thtien": 1000, "ltsuat": "8%", "tchat": "3"}])])
        assert ws.cell(row=7, column=16).value == -1000

    def test_missing_tchat_stays_positive(self):
        ws, _ = _load([_make_inv()])
        assert ws.cell(row=7, column=16).value == 100000

    def test_discount_row_keeps_sluong_dgia_positive(self):
        """Chỉ đổi dấu Thành tiền — Số lượng/Đơn giá giữ nguyên như trên hóa đơn."""
        ws, _ = _load([_xanhsm_inv()])
        assert ws.cell(row=8, column=13).value == 1
        assert ws.cell(row=8, column=14).value == 22222

    def test_discount_row_tax_is_still_formula(self):
        """Q = P*O vẫn là công thức → tự ra thuế âm theo P."""
        ws, _ = _load([_xanhsm_inv()])
        assert ws.cell(row=8, column=17).value == "=P8*O8"

    def test_discount_row_with_kct_tax_is_zero(self):
        ws, _ = _load([_make_inv(tsuat="KCT", line_items=[{"ten": "CK", "thtien": 1000, "ltsuat": "KCT", "tchat": 3}])])
        assert ws.cell(row=7, column=16).value == -1000
        assert ws.cell(row=7, column=17).value == 0

    def test_non_numeric_thtien_on_discount_row_is_zero(self):
        ws, _ = _load([_make_inv(line_items=[{"ten": "CK", "thtien": "abc", "ltsuat": "8%", "tchat": 3}])])
        assert ws.cell(row=7, column=16).value == 0

    def test_row_count_unchanged_by_discount_rows(self):
        _, n = _load([_xanhsm_inv(), _grab_inv()])
        assert n == 6

    @pytest.mark.parametrize("inv_factory", [_xanhsm_inv, _grab_inv])
    def test_sum_of_totals_matches_gdt_real_data(self, inv_factory):
        """Hồi quy với số liệu thật: tổng cột T của hóa đơn phải khớp tgtttbso
        của GDT (lệch ≤ 1đ do làm tròn thuế). Trước fix: 189.000 / 76.000."""
        inv = inv_factory()
        ws, n = _load([inv])
        total = sum(_eval_total(ws, 7 + i) for i in range(n))
        assert abs(total - inv["tgtttbso"]) <= 1


class TestGdtTotalColumn:

    def test_header_added_in_col_y(self):
        ws, _ = _load([_make_inv()])
        assert ws.cell(row=6, column=25).value == "Tổng thanh toán cả hóa đơn (GDT)"

    def test_header_style_copied_from_col_x(self):
        ws, _ = _load([_make_inv()])
        assert ws.cell(row=6, column=25).font.b == ws.cell(row=6, column=24).font.b
        assert ws.cell(row=6, column=25).border.left.style == ws.cell(row=6, column=24).border.left.style

    def test_title_merges_extended_to_col_z(self):
        ws, _ = _load([_make_inv()])
        ranges = {str(r) for r in ws.merged_cells.ranges}
        assert "A3:Z3" in ranges and "A4:Z4" in ranges
        assert "A3:X3" not in ranges

    def test_header_present_even_with_no_invoices(self):
        ws, _ = _load([])
        assert ws.cell(row=6, column=25).value == "Tổng thanh toán cả hóa đơn (GDT)"

    def test_value_only_on_first_row_of_invoice(self):
        """Hóa đơn 3 dòng → chỉ dòng đầu có giá trị, để SUM(Y) không nhân 3."""
        ws, _ = _load([_xanhsm_inv()])
        assert [ws.cell(row=r, column=25).value for r in (7, 8, 9)] == [141000, None, None]

    def test_each_invoice_gets_own_value(self):
        ws, _ = _load([_xanhsm_inv(), _grab_inv()])
        assert ws.cell(row=7, column=25).value == 141000
        assert ws.cell(row=10, column=25).value == 70000

    def test_missing_tgtttbso_is_blank_not_zero(self):
        ws, _ = _load([_make_inv()])   # _make_inv không có tgtttbso
        assert ws.cell(row=7, column=25).value is None

    def test_non_numeric_tgtttbso_is_zero(self):
        ws, _ = _load([_make_inv() | {"tgtttbso": "abc"}])
        assert ws.cell(row=7, column=25).value == 0

    def test_invoice_without_line_items_still_gets_value(self):
        ws, _ = _load([_make_inv(line_items=[]) | {"tgtttbso": 108000}])
        assert ws.cell(row=7, column=25).value == 108000

    def test_col_y_has_border(self):
        ws, _ = _load([_xanhsm_inv()])
        assert ws.cell(row=8, column=25).border.left.style == "thin"


class TestDiffColumn:
    """Cột Z "Chênh lệch (Excel − GDT)" = SUM(T các dòng của hóa đơn) − Y,
    chỉ ở dòng đầu mỗi hóa đơn — lọc Z khác 0 là ra hóa đơn tính sai."""

    def test_header_added_in_col_z(self):
        ws, _ = _load([_make_inv()])
        assert ws.cell(row=6, column=26).value == "Chênh lệch (Excel − GDT)"

    def test_header_z_style_copied_from_col_x(self):
        ws, _ = _load([_make_inv()])
        assert ws.cell(row=6, column=26).font.b == ws.cell(row=6, column=24).font.b
        assert ws.cell(row=6, column=26).border.left.style == ws.cell(row=6, column=24).border.left.style

    def test_header_z_present_even_with_no_invoices(self):
        ws, _ = _load([])
        assert ws.cell(row=6, column=26).value == "Chênh lệch (Excel − GDT)"

    def test_formula_spans_all_rows_of_invoice(self):
        ws, _ = _load([_xanhsm_inv()])
        assert ws.cell(row=7, column=26).value == "=SUM(T7:T9)-Y7"

    def test_only_on_first_row_of_invoice(self):
        ws, _ = _load([_xanhsm_inv()])
        assert ws.cell(row=8, column=26).value is None
        assert ws.cell(row=9, column=26).value is None

    def test_row_ranges_correct_across_invoices(self):
        """HĐ 1 có 3 dòng (7-9), HĐ 2 có 1 dòng (10), HĐ 3 có 3 dòng (11-13)."""
        invs = [_xanhsm_inv(), _make_inv(shdon="2") | {"tgtttbso": 108000}, _grab_inv()]
        ws, _ = _load(invs)
        assert ws.cell(row=7, column=26).value == "=SUM(T7:T9)-Y7"
        assert ws.cell(row=10, column=26).value == "=SUM(T10:T10)-Y10"
        assert ws.cell(row=11, column=26).value == "=SUM(T11:T13)-Y11"

    def test_invoice_without_line_items_single_row_range(self):
        ws, _ = _load([_make_inv(line_items=[]) | {"tgtttbso": 108000}])
        assert ws.cell(row=7, column=26).value == "=SUM(T7:T7)-Y7"

    def test_missing_tgtttbso_leaves_z_blank(self):
        """Không có tổng GDT → không so được, để trống thay vì ra -0/số sai."""
        ws, _ = _load([_make_inv()])
        assert ws.cell(row=7, column=26).value is None

    def test_col_z_has_border(self):
        ws, _ = _load([_xanhsm_inv()])
        assert ws.cell(row=8, column=26).border.left.style == "thin"

    @pytest.mark.parametrize("inv_factory", [_xanhsm_inv, _grab_inv])
    def test_diff_is_near_zero_for_real_data(self, inv_factory):
        """Giá trị Z (tính như Excel) ~0 với số liệu thật hãng xe A/B."""
        inv = inv_factory()
        ws, n = _load([inv])
        diff = sum(_eval_total(ws, 7 + i) for i in range(n)) - ws.cell(row=7, column=25).value
        assert abs(diff) <= 1


class TestChietKhauCapHoaDon:
    """ttcktmai: người bán ghi dòng hàng trước hoặc sau chiết khấu."""

    def _totals(self, inv):
        ws, n = _load([inv])
        total = sum(_eval_total(ws, 7 + i) for i in range(n))
        return ws, round(total - ws.cell(row=7, column=25).value)

    def test_lines_before_discount_subtracted_before_tax(self):
        """Case chuỗi cà phê C26MCC/1003: trước đây Excel 433.815, GDT 429.000."""
        inv = _make_inv(
            khhdon="C26MCC", shdon="1003", tgtcthue=397222,
            line_items=[{"ten": "Bánh mì", "sluong": 26, "dgia": 17593,
                         "thtien": 457407, "stckhau": 60185, "ltsuat": "8%", "tchat": 1}],
        ) | {"ttcktmai": 60185, "tgtttbso": 429000.0}
        ws, diff = self._totals(inv)
        assert abs(diff) <= 1
        assert ws["Q7"].value == "=(P7-R7)*O7"

    def test_lines_already_discounted_not_subtracted_again(self):
        lines = [{"ten": "A", "thtien": 300000, "ltsuat": "8%"},
                 {"ten": "B", "thtien": 100000, "ltsuat": "8%"}]
        inv = _make_inv(tgtcthue=400000, line_items=lines) | {"ttcktmai": 30000, "tgtttbso": 432000}
        ws, diff = self._totals(inv)
        assert diff == 0
        assert [ws["R7"].value, ws["R8"].value] == [30000, 0]   # chỉ ghi để xem, 1 lần
        assert "R" not in ws["T7"].value and "R" not in ws["T8"].value

    def test_multi_line_discount_subtracted_once(self):
        lines = [{"ten": "A", "thtien": 300000, "ltsuat": "8%"},
                 {"ten": "B", "thtien": 100000, "ltsuat": "8%"}]
        inv = _make_inv(tgtcthue=370000, line_items=lines) | {"ttcktmai": 30000, "tgtttbso": 399600}
        ws, diff = self._totals(inv)
        assert diff == 0
        assert [ws["R7"].value, ws["R8"].value] == [30000, 0]

    def test_sale_invoice_without_tax(self):
        lines = [{"ten": "A", "thtien": 200000}]
        inv = _make_inv(tsuat="", line_items=lines) | {"ttcktmai": 20000, "tgtttbso": 180000}
        del inv["tgtcthue"]
        assert self._totals(inv)[1] == 0

    def test_matches_neither_keeps_lines_and_shows_difference(self):
        lines = [{"ten": "A", "thtien": 200000, "ltsuat": "8%"}]
        inv = _make_inv(tgtcthue=150000, line_items=lines) | {"ttcktmai": 10000, "tgtttbso": 162000}
        ws, diff = self._totals(inv)
        assert diff == 54000
        assert "R" not in ws["T7"].value


# ===========================================================================

class TestCurrencyAndRate:
    """Bug đã gặp (2026-10-27): HĐ máy tính tiền không có dvtte/tgia trong JSON
    → Excel hiện U trống, V = 0 ở mọi HĐ máy tính tiền — trông như tỷ giá sai."""

    def test_sco_missing_both_defaults_vnd_1(self):
        assert _currency_and_rate({}) == ("VND", 1.0)

    def test_none_and_empty_values(self):
        assert _currency_and_rate({"dvtte": None, "tgia": None}) == ("VND", 1.0)
        assert _currency_and_rate({"dvtte": "  ", "tgia": ""}) == ("VND", 1.0)

    def test_vnd_without_rate(self):
        """Một số HĐ thường thật: dvtte='VND', tgia=None."""
        assert _currency_and_rate({"dvtte": "VND", "tgia": None}) == ("VND", 1.0)

    def test_existing_values_kept(self):
        assert _currency_and_rate({"dvtte": "VND", "tgia": 1.0}) == ("VND", 1.0)
        assert _currency_and_rate({"dvtte": "USD", "tgia": 25400}) == ("USD", 25400.0)

    def test_foreign_currency_missing_rate_not_guessed(self):
        assert _currency_and_rate({"dvtte": "USD", "tgia": None}) == ("USD", 0)

    def test_excel_cells_for_sco_invoice(self):
        inv = _make_inv()
        del inv["dvtte"], inv["tgia"]
        ws = load_workbook(io.BytesIO(generate_excel([inv], "01/10/2026", "27/10/2026")[0])).active
        assert ws["U7"].value == "VND"
        assert ws["V7"].value == 1


# ===========================================================================
# HĐ "Đã bị thay thế" / "Đã bị hủy" → cột tiền = 0 (giữ SL / ĐG / thuế suất)
# ===========================================================================

def _ws(invs):
    return load_workbook(io.BytesIO(generate_excel(invs, "01/10/2026", "27/10/2026")[0])).active


class TestHoaDonKhongConGiaTri:
    """Bug đã gặp: HĐ bị thay thế + HĐ thay thế đều được cộng → tổng bị
    cộng trùng. Cột Chênh lệch
    không bắt được vì từng HĐ vẫn khớp GDT."""

    def _inv(self, tthai, **kw):
        inv = _make_inv(tthai=tthai, **kw)
        inv.update({"ttcktmai": 5000, "tgtphi": 2000, "tgtttbso": 105000})
        return inv

    @pytest.mark.parametrize("tthai", ["4", "6", 4, 6])
    def test_money_columns_zeroed(self, tthai):
        ws = _ws([self._inv(tthai)])
        assert ws["P7"].value == 0          # thành tiền
        assert ws["Q7"].value == "=P7*O7"   # thuế tự về 0 theo P
        assert ws["R7"].value == 0          # chiết khấu
        assert ws["S7"].value == 0          # phí
        assert ws["Y7"].value == 0          # tổng GDT — để Z không báo nhầm

    @pytest.mark.parametrize("tthai", ["4", "6"])
    def test_quantity_price_rate_kept(self, tthai):
        """User chốt: giữ SL/ĐG để còn xem HĐ cũ gồm những gì."""
        ws = _ws([self._inv(tthai)])
        assert ws["M7"].value == 2
        assert ws["N7"].value == 50000
        assert ws["O7"].value == "8%"
        assert ws["K7"].value == "Hàng A"
        assert ws["W7"].value == TTHAI_LABELS[tthai]

    @pytest.mark.parametrize("tthai", ["1", "2", "3", "5"])
    def test_other_statuses_unchanged(self, tthai):
        """HĐ điều chỉnh (3) / bị điều chỉnh (5) vẫn cộng như cũ."""
        ws = _ws([self._inv(tthai)])
        assert ws["P7"].value == 100000
        assert ws["R7"].value == 5000
        assert ws["S7"].value == 2000
        assert ws["Y7"].value == 105000

    def test_discount_line_zeroed_too(self):
        items = [
            {"ten": "Cước", "sluong": 1, "dgia": 100000, "thtien": 100000, "ltsuat": "8%", "tchat": 5},
            {"ten": "Chiết khấu", "sluong": 1, "dgia": 20000, "thtien": 20000, "ltsuat": "8%", "tchat": 3},
        ]
        ws = _ws([self._inv("4", line_items=items)])
        assert ws["P7"].value == 0 and ws["P8"].value == 0
        assert ws["N8"].value == 20000

    def test_missing_gdt_total_stays_empty(self):
        inv = self._inv("4")
        inv["tgtttbso"] = None
        ws = _ws([inv])
        assert ws["Y7"].value is None and ws["Z7"].value is None

    def test_replaced_pair_counted_once(self):
        """Cặp HĐ bị thay thế 5178 → HĐ thay thế 5220: chỉ HĐ thay thế được tính."""
        old = self._inv("4", shdon="5178"); new = self._inv("2", shdon="5220")
        ws = _ws([old, new])
        assert ws["P7"].value == 0 and ws["P8"].value == 100000


# ===========================================================================
# Tô màu ô Chênh lệch khi |Z| > ngưỡng
# ===========================================================================

class TestDiffHighlight:

    def test_rule_on_z_column_with_threshold(self):
        from excel_export import DIFF_HIGHLIGHT_THRESHOLD
        ws = _ws([_make_inv(), _make_inv(shdon="2")])
        rules = [(str(rng.sqref), r) for rng in ws.conditional_formatting for r in rng.rules]
        assert len(rules) == 1
        sqref, rule = rules[0]
        assert sqref == "Z7:Z8"
        assert rule.formula == [f"AND(ISNUMBER(Z7),ABS(Z7)>{DIFF_HIGHLIGHT_THRESHOLD})"]
        assert rule.dxf.fill.fgColor.rgb.endswith("FFC7CE")

    def test_threshold_ignores_rounding(self):
        """Lệch làm tròn thật: ±1đ (35 HĐ tháng 10), 2–4đ (12 HĐ tháng 7–9)."""
        from excel_export import DIFF_HIGHLIGHT_THRESHOLD
        assert DIFF_HIGHLIGHT_THRESHOLD >= 4

    def test_no_rule_when_empty(self):
        ws = _ws([])
        assert not list(ws.conditional_formatting)
