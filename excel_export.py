"""
Tạo file Excel theo template "Danh Sách hóa đơn.xlsx".
Mỗi dòng = 1 line item (hàng hóa) trong hóa đơn.
"""

import io
from copy import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

TEMPLATE_PATH = Path(__file__).parent / "invoice_template.xlsx"

TTHAI_LABELS = {
    "1": "Hóa đơn mới",
    "2": "Hóa đơn thay thế",
    "3": "Hóa đơn điều chỉnh",
    "4": "Hóa đơn đã bị thay thế",
    "5": "Hóa đơn đã bị điều chỉnh",
    "6": "Hóa đơn đã bị hủy",
}

# HĐ "Đã bị thay thế" (4) / "Đã bị hủy" (6): không còn giá trị — HĐ thay thế đã
# nằm riêng trong kết quả tìm kiếm, cộng cả 2 là tính trùng. Cột "Chênh lệch"
# KHÔNG bắt được lỗi này (từng HĐ vẫn khớp GDT) → ghi 0 mọi cột tiền + cột tổng
# GDT; GIỮ Số lượng / Đơn giá / Thuế suất để còn xem HĐ cũ gồm những gì.
# End user + user chốt 2026-10-27. HĐ "Đã bị điều chỉnh" (5) vẫn cộng: HĐ điều
# chỉnh chỉ ghi phần chênh lệch (đã kiểm tra 8 HĐ thật).
TTHAI_KHONG_CON_GIA_TRI = {"4", "6"}

# Tô ô "Chênh lệch" khi |Z| > ngưỡng (bỏ qua ±1–4đ người bán làm tròn thuế) —
# để người dùng tự thấy HĐ tính lệch (vd kiểu chiết khấu chưa gặp) thay vì cố
# viết quy tắc cho từng kiểu. Chỉ vài ô bị tô nên nổi bật.
DIFF_HIGHLIGHT_THRESHOLD = 5

TTXLY_LABELS_MUA_VAO = {
    "5": "Đã cấp mã hóa đơn",
    "6": "Cục Thuế đã nhận không mã",
    "8": "Cục Thuế đã nhận hóa đơn có mã khởi tạo từ máy tính tiền",
}

TTXLY_LABELS_BAN_RA = {
    "0": "Cục Thuế đã nhận",
    "1": "Đang tiến hành kiểm tra điều kiện cấp mã",
    "2": "CQT từ chối hóa đơn theo từng lần phát sinh",
    "3": "Hóa đơn đủ điều kiện cấp mã",
    "4": "Hóa đơn không đủ điều kiện cấp mã",
    "5": "Đã cấp mã hóa đơn",
    "6": "Cục Thuế đã nhận không mã",
    "7": "Đã kiểm tra định kỳ HĐĐT không có mã",
    "8": "Cục Thuế đã nhận hóa đơn có mã khởi tạo từ máy tính tiền",
}


# GDT lưu tdlap là nửa đêm ngày lập theo giờ VN quy đổi sang UTC (vd
# "2026-07-02T17:00:00Z" = 00:00 ngày 03/07 giờ VN) — phải đổi về UTC+7 trước
# khi lấy phần ngày, nếu không sẽ lùi 1 ngày so với web GDT.
TZ_VN = timezone(timedelta(hours=7))


def _fmt_date(val: str | None) -> str:
    if not val:
        return ""
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(TZ_VN)
        return dt.strftime("%d/%m/%Y")
    except Exception:
        return str(val)


def _get_ttkhac(item: dict, field: str) -> float | None:
    """Lấy giá trị từ mảng ttkhac theo tên trường."""
    for t in item.get("ttkhac", []):
        if t.get("ttruong") == field:
            try:
                return float(t["dlieu"])
            except (TypeError, ValueError):
                return None
    return None


def _row_border() -> Border:
    thin = Side(border_style="thin", color="000000")
    return Border(left=thin, right=thin, top=thin, bottom=thin)


def _line_amount(inv: dict, item: dict) -> float:
    """Thành tiền chưa thuế của một dòng; dòng chiết khấu (tchat=3) mang dấu âm."""
    amount = _to_number_or_zero(item.get("thtien") if item else inv.get("tgtcthue", ""))
    return -amount if str(item.get("tchat", "")) == TCHAT_CHIET_KHAU else amount


def _discount_to_subtract(inv: dict, line_items: list) -> float:
    """Chiết khấu cấp hóa đơn (ttcktmai) có phải trừ thêm vào tiền các dòng không.

    Người bán ghi 2 kiểu, chỉ số của GDT phân biệt được:
      - tổng các dòng = tiền chưa thuế           → dòng đã trừ sẵn, KHÔNG trừ
      - tổng các dòng - chiết khấu = tiền chưa thuế → trừ TRƯỚC thuế
    Không khớp kiểu nào → giữ số theo dòng, cột Chênh lệch sẽ tô màu.
    """
    discount = _to_number_or_zero(inv.get("ttcktmai"))
    base = inv.get("tgtcthue")
    if base in (None, ""):
        # HĐ bán hàng không có thuế: tiền hàng = tổng thanh toán - phí
        total = inv.get("tgtttbso")
        if total in (None, "") or _to_number_or_zero(inv.get("tgtthue")):
            return 0
        base = _to_number_or_zero(total) - _to_number_or_zero(inv.get("tgtphi"))
    lines = sum(_line_amount(inv, item) for item in line_items)
    gap_after = abs(lines - discount - _to_number_or_zero(base))
    gap_before = abs(lines - _to_number_or_zero(base))
    return discount if gap_after <= DIFF_HIGHLIGHT_THRESHOLD and gap_after < gap_before else 0


def _tsuat_is_numeric(tsuat) -> bool:
    """Thuế suất đôi khi là mã chữ (KCT, KKKNT, KHAC... — không chịu thuế/không
    kê khai) thay vì số (vd "8%", "10"). Công thức Thành tiền thuế = P*O sẽ ra
    lỗi #VALUE! nếu O là chữ — cần biết trước để thay bằng giá trị 0 cố định."""
    if tsuat is None:
        return False
    s = str(tsuat).strip().rstrip("%").strip()
    if not s:
        return False
    try:
        float(s)
        return True
    except ValueError:
        return False


def _currency_and_rate(inv: dict) -> tuple[str, float]:
    """(U Đơn vị tiền tệ, V Tỷ giá). GDT bỏ trống → mặc định VND / 1.

    JSON /detail của HĐ máy tính tiền KHÔNG có dvtte/tgia (243/243 HĐ tháng
    9/2026 + 200/200 tháng 10) → Excel cũ hiện U trống, V = 0 — trông như tỷ giá
    sai. invoice.xml (export-xml) của chính các HĐ này vẫn có <DVTTe> và tổng
    tiền GDT tính bằng đồng → mặc định VND là đúng. HĐ thường đôi khi có
    dvtte="VND" nhưng tgia=None (57/1.084) → cũng ghi 1. Ngoại tệ thiếu tỷ giá
    thì giữ như cũ (0) — không đoán tỷ giá. User chốt 2026-10-27.
    """
    dvtte = str(inv.get("dvtte") or "").strip() or "VND"
    tgia = inv.get("tgia")
    if tgia in (None, "") and dvtte == "VND":
        return dvtte, 1.0
    return dvtte, _to_number_or_zero(tgia)


def _to_number_or_zero(value):
    """Các cột số (Số lượng, Đơn giá, Thành tiền, Chiết khấu, Phí, Tỷ giá...)
    đôi khi nhận dữ liệu chữ/rác từ API GDT. Trả về 0 nếu không parse được
    thành số, để cell không hiển thị chữ sai định dạng và các công thức Excel
    phụ thuộc (Thành tiền thuế, Tổng thanh toán) không bị lỗi #VALUE!."""
    if value is None or value == "":
        return 0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0


# hdhhdvu[].tchat = 3: dòng "chiết khấu thương mại" (một số hãng gọi xe...). GDT
# lưu thtien DƯƠNG nhưng tổng hóa đơn (tgtttbso) đã TRỪ dòng này — phải đổi
# dấu, nếu không Tổng thanh toán bị cộng thừa 2 lần khoản chiết khấu. Không
# dùng tên hàng/mhhdvu để nhận diện (có hãng để mhhdvu = mã chuyến, không phải
# "DISCOUNT") và không dùng "tchat != 1" (dòng thường của các hãng này là
# tchat=5). Xem CLAUDE.md 2026-09-29.
TCHAT_CHIET_KHAU = "3"

# Cột Y/Z đối chiếu với GDT — thêm bằng code, không sửa template. Cả 2 chỉ
# ghi ở DÒNG ĐẦU mỗi hóa đơn (giá trị cấp hóa đơn, không phải từng dòng hàng
# như cột T — đặt cạnh nhau theo dòng sẽ trông như lệch, xem CLAUDE.md).
GDT_TOTAL_COL    = 25   # Y
DIFF_COL         = 26   # Z
EXTRA_HEADERS = {
    GDT_TOTAL_COL: "Tổng thanh toán cả hóa đơn (GDT)",
    DIFF_COL:      "Chênh lệch (Excel − GDT)",
}


def _add_extra_headers(ws) -> None:
    """Thêm header cột Y/Z, copy style từ header cột X, nới merge tiêu đề A3/A4."""
    src = ws.cell(row=6, column=GDT_TOTAL_COL - 1)
    for col, header in EXTRA_HEADERS.items():
        dst = ws.cell(row=6, column=col, value=header)
        dst.font, dst.fill, dst.border = copy(src.font), copy(src.fill), copy(src.border)
        dst.alignment = copy(src.alignment)
        ws.column_dimensions[get_column_letter(col)].width = ws.column_dimensions["X"].width
    last_col = max(EXTRA_HEADERS)
    for rng in list(ws.merged_cells.ranges):
        if rng.min_row in (3, 4) and rng.max_col == GDT_TOTAL_COL - 1:
            ws.unmerge_cells(str(rng))
            ws.merge_cells(start_row=rng.min_row, start_column=rng.min_col,
                           end_row=rng.max_row, end_column=last_col)


def generate_excel(
    details: list[dict],
    tu_ngay: str,
    den_ngay: str,
    tab: str = "mua_vao",
) -> tuple[bytes, int]:
    """
    Tạo Excel từ danh sách chi tiết hóa đơn (có hdhhdvu).

    Args:
        details:  List dict từ detail API (mỗi dict = 1 hóa đơn với hdhhdvu).
        tu_ngay:  Chuỗi "dd/MM/yyyy" (hiển thị trong tiêu đề).
        den_ngay: Chuỗi "dd/MM/yyyy".
        tab:      "mua_vao" hoặc "ban_ra".

    Returns:
        (excel_bytes, row_count) — row_count để đối chiếu với số hóa đơn/detail,
        phát hiện sớm nếu có chênh lệch (1 hóa đơn có thể ra nhiều dòng nếu có
        nhiều line item, nên row_count >= len(details) là bình thường).
    """
    wb = load_workbook(TEMPLATE_PATH)
    ws = wb.active

    # Cập nhật dòng ngày tháng
    ws["A4"] = f"Từ ngày {tu_ngay} đến ngày {den_ngay}"

    # Xoá dữ liệu cũ (từ dòng 7 trở đi)
    if ws.max_row >= 7:
        ws.delete_rows(7, ws.max_row - 6)
    _add_extra_headers(ws)

    border = _row_border()
    ttxly_labels = TTXLY_LABELS_BAN_RA if tab == "ban_ra" else TTXLY_LABELS_MUA_VAO
    stt = 0

    for inv in details:
        line_items = inv.get("hdhhdvu") or []
        if not line_items:
            line_items = [{}]   # Vẫn xuất 1 dòng dù không có line item

        dvtte, tgia = _currency_and_rate(inv)
        inv_tthai = TTHAI_LABELS.get(str(inv.get("tthai", "")), str(inv.get("tthai", "")))
        inv_ttxly = ttxly_labels.get(str(inv.get("ttxly", "")), str(inv.get("ttxly", "")))

        tsuat_list = inv.get("thttltsuat") or []
        inv_tsuat  = tsuat_list[0].get("tsuat", "") if tsuat_list else ""

        # Tổng thanh toán chính thức của GDT — chỉ ghi ở dòng đầu mỗi hóa đơn
        # để SUM(cột Y) không bị nhân theo số line item. Cột Z = tổng cột T của
        # mọi dòng thuộc hóa đơn trừ Y → ~0 (±1đ làm tròn thuế) là khớp GDT.
        # Thiếu dữ liệu → để trống cả Y/Z (ghi 0 sẽ trông như lệch thật).
        gdt_total = inv.get("tgtttbso")
        gdt_total = _to_number_or_zero(gdt_total) if gdt_total not in (None, "") else None
        no_value = str(inv.get("tthai", "")) in TTHAI_KHONG_CON_GIA_TRI
        if no_value and gdt_total is not None:
            gdt_total = 0
        first_row = ws.max_row + 1
        last_row  = first_row + len(line_items) - 1
        diff_formula = (
            f"=SUM(T{first_row}:T{last_row})-Y{first_row}" if gdt_total is not None else None
        )

        tru_ck = 0 if no_value else _discount_to_subtract(inv, line_items)

        for line_no, item in enumerate(line_items):
            stt += 1

            # tthue per line item: ưu tiên field tthue, fallback ttkhac
            item_tthue = item.get("tthue")
            if item_tthue is None:
                item_tthue = _get_ttkhac(item, "tthue")

            row_idx = ws.max_row + 1

            tsuat_value = item.get("ltsuat") or inv_tsuat
            # Chiết khấu và phí là số của cả hóa đơn → chỉ ghi ở dòng đầu
            chiet_khau = _to_number_or_zero(inv.get("ttcktmai")) if line_no == 0 else 0
            tru_dong_nay = bool(tru_ck) and line_no == 0
            thue_tren = f"(P{row_idx}-R{row_idx})" if tru_dong_nay else f"P{row_idx}"
            thanhtien_thue = (
                f"={thue_tren}*O{row_idx}" if _tsuat_is_numeric(tsuat_value) else 0
            )

            thanhtien = _line_amount(inv, item)   # dòng chiết khấu âm → Q, T tự trừ
            phi        = _to_number_or_zero(inv.get("tgtphi")) if line_no == 0 else 0
            if no_value:                 # Q = P*O và T tự về 0 theo P
                thanhtien = chiet_khau = phi = 0

            row_data = [
                stt,                                                # A STT
                str(inv.get("khmshdon", "")),                       # B Ký hiệu mẫu số
                inv.get("khhdon", ""),                              # C Ký hiệu hóa đơn
                str(inv.get("shdon", "")),                          # D Số hóa đơn
                # tdlap = ngày lập (luôn có, khớp web GDT); nky = ngày ký, có
                # thể null với một số hóa đơn → chỉ dùng làm fallback.
                _fmt_date(inv.get("tdlap") or inv.get("nky", "")),  # E Ngày lập
                inv.get("nbmst", ""),                               # F MST người bán
                inv.get("nbten", ""),                               # G Tên người bán
                inv.get("nmmst", ""),                               # H MST người mua
                inv.get("nmten", ""),                               # I Tên người mua
                inv.get("nmdchi", ""),                              # J Địa chỉ người mua
                item.get("ten", ""),                                # K Tên hàng hóa
                item.get("dvtinh", ""),                             # L Đơn vị tính
                _to_number_or_zero(item.get("sluong", "")),         # M Số lượng
                _to_number_or_zero(item.get("dgia", "")),           # N Đơn giá
                tsuat_value,                                         # O Thuế suất
                thanhtien,                                           # P Thành tiền chưa thuế
                thanhtien_thue,                                      # Q Thành tiền thuế
                # R chỉ bị trừ khi _discount_to_subtract() thấy dòng chưa trừ
                chiet_khau,                                         # R Chiết khấu
                phi,                                                # S Phí
                f"=P{row_idx}+Q{row_idx}{f'-R{row_idx}' if tru_dong_nay else ''}+S{row_idx}",   # T Tổng thanh toán
                dvtte,                                              # U Đơn vị tiền tệ
                tgia,                                               # V Tỷ giá
                inv_tthai,                                          # W Trạng thái hóa đơn
                inv_ttxly,                                          # X Kết quả kiểm tra
                gdt_total if line_no == 0 else None,                 # Y Tổng thanh toán cả HĐ (GDT)
                diff_formula if line_no == 0 else None,              # Z Chênh lệch (Excel − GDT)
            ]
            # Text-align left cho cột G, I, J, K
            left_cols = {7, 9, 10, 11}
            for col_idx, val in enumerate(row_data, 1):
                cell = ws.cell(row=row_idx, column=col_idx, value=val)
                cell.border = border
                h_align = "left" if col_idx in left_cols else "center"
                cell.alignment = Alignment(
                    horizontal=h_align, vertical="center", wrap_text=True
                )

    if stt:
        z = get_column_letter(DIFF_COL)
        ws.conditional_formatting.add(
            f"{z}7:{z}{ws.max_row}",
            FormulaRule(
                formula=[f"AND(ISNUMBER({z}7),ABS({z}7)>{DIFF_HIGHLIGHT_THRESHOLD})"],
                fill=PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid"),
                font=Font(color="9C0006", bold=True),
            ),
        )

    print(f"[Excel] Tạo xong: {len(details)} hóa đơn -> {stt} dòng.")

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.read(), stt


# ---------------------------------------------------------------------------
# Bảng kê: mỗi hóa đơn 1 dòng, lấy từ kết quả tìm kiếm (không gọi GDT)
# ---------------------------------------------------------------------------

# (tiêu đề, độ rộng cột, là cột tiền)
LIST_COLUMNS = [
    ("STT", 6, False), ("Ký hiệu mẫu số", 9, False), ("Ký hiệu hóa đơn", 12, False),
    ("Số hóa đơn", 12, False), ("Ngày lập", 12, False),
    ("MST người bán", 16, False), ("Tên người bán", 40, False), ("Địa chỉ người bán", 45, False),
    ("MST người mua", 16, False), ("Tên người mua", 40, False), ("Căn cước công dân", 16, False),
    ("Tiền chưa thuế", 17, True), ("Tiền thuế", 15, True), ("Chiết khấu", 13, True),
    ("Tiền phí", 12, True), ("Tổng thanh toán", 17, True),
    ("Đơn vị tiền tệ", 9, False), ("Tỷ giá", 10, False),
    ("Trạng thái hóa đơn", 22, False), ("Kết quả kiểm tra", 34, False),
]
_LIST_MONEY_KEYS = ("tgtcthue", "tgtthue", "ttcktmai", "tgtphi", "tgtttbso")


def generate_list_excel(invoices: list[dict], tu_ngay: str, den_ngay: str,
                        tab: str = "mua_vao") -> bytes:
    """HĐ đã bị thay thế / hủy ghi 0 ở cột tiền (cùng quy tắc với Excel chi
    tiết). Hóa đơn không có số tiền nào đó thì để trống như file web GDT. Dòng tổng chỉ ghi khi mọi HĐ cùng đơn vị tiền tệ."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Bảng kê"
    last = get_column_letter(len(LIST_COLUMNS))
    title = "BẢNG KÊ HÓA ĐƠN " + ("BÁN RA" if tab == "ban_ra" else "MUA VÀO")
    for row, text, font in ((1, title, Font(bold=True, size=14)),
                            (2, f"Từ ngày {tu_ngay} đến ngày {den_ngay}", Font(italic=True))):
        ws.cell(row=row, column=1, value=text).font = font
        ws.cell(row=row, column=1).alignment = Alignment(horizontal="center")
        ws.merge_cells(f"A{row}:{last}{row}")

    border = _row_border()
    for col, (header, width, _) in enumerate(LIST_COLUMNS, 1):
        cell = ws.cell(row=4, column=col, value=header)
        cell.font = Font(bold=True)
        cell.fill = PatternFill(start_color="DDEBF7", end_color="DDEBF7", fill_type="solid")
        cell.border = border
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col)].width = width

    ttxly_labels = TTXLY_LABELS_BAN_RA if tab == "ban_ra" else TTXLY_LABELS_MUA_VAO
    currencies: set[str] = set()
    for stt, inv in enumerate(invoices, 1):
        dvtte, tgia = _currency_and_rate(inv)
        currencies.add(dvtte)
        tthai = str(inv.get("tthai", ""))
        money = [None if inv.get(k) in (None, "")
                 else 0 if tthai in TTHAI_KHONG_CON_GIA_TRI else _to_number_or_zero(inv.get(k))
                 for k in _LIST_MONEY_KEYS]
        values = [
            stt, str(inv.get("khmshdon") or ""), str(inv.get("khhdon") or ""),
            str(inv.get("shdon") or ""), _fmt_date(inv.get("tdlap") or inv.get("nky")),
            str(inv.get("nbmst") or ""), str(inv.get("nbten") or ""),
            str(inv.get("nbdchi") or ""),
            str(inv.get("nmmst") or ""), str(inv.get("nmten") or ""), str(inv.get("nmcccd") or ""),
            *money, dvtte, tgia,
            TTHAI_LABELS.get(tthai, tthai),
            ttxly_labels.get(str(inv.get("ttxly", "")), str(inv.get("ttxly") or "")),
        ]
        for col, val in enumerate(values, 1):
            cell = ws.cell(row=4 + stt, column=col, value=val)
            if isinstance(val, str):
                cell.data_type = "s"   # tên bắt đầu bằng "=" không được thành công thức
            cell.border = border
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            if LIST_COLUMNS[col - 1][2] and val is not None:
                cell.number_format = "#,##0.##" if val != int(val) else "#,##0"

    end = 4 + len(invoices)
    if invoices and len(currencies) == 1:
        ws.cell(row=end + 1, column=1, value="Tổng").font = Font(bold=True)
        for col, (_, _, is_money) in enumerate(LIST_COLUMNS, 1):
            cell = ws.cell(row=end + 1, column=col)
            cell.border = border
            if is_money:
                letter = get_column_letter(col)
                cell.value = f"=SUM({letter}5:{letter}{end})"
                cell.number_format = "#,##0"
                cell.font = Font(bold=True)

    ws.freeze_panes = "E5"
    ws.auto_filter.ref = f"A4:{last}{end}"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
