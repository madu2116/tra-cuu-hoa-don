"""
Unit tests cho captcha tìm kiếm hóa đơn máy tính tiền (GDT bắt buộc từ 10/2026).

Bao phủ (mock httpx, không gọi GDT, không mở browser):
  - vote_captcha: lọc 6 ký tự A-Z0-9 + lấy đa số (dữ liệu OCR thật 9 mẫu)
  - _is_captcha_error: 401 "Mã captcha không đúng." ≠ 401 token hết hạn
  - CaptchaSolver: OCR trước → hết lượt thì hỏi người dùng, refresh, huỷ
  - _fetch_page: gắn ckey/cvalue, mã sai → captcha mới, 429 → captcha mới,
    HĐ thường không gọi /captcha
  - search_invoices_api: chỉ tạo solver cho SCO / ttxly=8, luôn đóng reader
"""

import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import api_search  # noqa: E402
from api_search import (  # noqa: E402
    CAPTCHA_MAX_ATTEMPTS,
    CAPTCHA_OCR_FETCHES,
    CAPTCHA_OCR_SUBMITS,
    CaptchaCancelled,
    CaptchaSolver,
    _fetch_page,
    _is_captcha_error,
    search_invoices_api,
)
from captcha import vote_captcha  # noqa: E402

_NO_SLEEP = AsyncMock()
_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="40"></svg>'
_WRONG_CAPTCHA = '{"timestamp":"27/10/2026 19:07:58","message":"Mã captcha không đúng.","details":"","path":"uri=/invoices/purchase"}'


def _resp(status: int, json_data=None, text: str = "") -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.text = text
    r.json.return_value = json_data if json_data is not None else {}
    r.headers = {}
    return r


def _captcha_resp(n: int) -> MagicMock:
    return _resp(200, {"key": f"key{n}", "content": _SVG})


def _page_resp(rows=None, total=None, state=None) -> MagicMock:
    rows = rows if rows is not None else [{"id": "a"}]
    return _resp(200, {"datas": rows, "total": total if total is not None else len(rows), "state": state})


class _Client:
    """Mock httpx client: /captcha → captcha mới mỗi lần; URL tìm kiếm → lấy
    lần lượt từ search_responses. Ghi lại mọi URL đã gọi."""

    def __init__(self, search_responses):
        self.search_responses = list(search_responses)
        self.urls: list[str] = []
        self.captcha_headers: list[dict] = []
        self._n = 0

    async def get(self, url, headers=None):
        self.urls.append(url)
        if url.endswith("/captcha"):
            self._n += 1
            self.captcha_headers.append(headers)
            return _captcha_resp(self._n)
        r = self.search_responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    @property
    def search_urls(self):
        return [u for u in self.urls if not u.endswith("/captcha")]

    @property
    def captcha_calls(self):
        return sum(u.endswith("/captcha") for u in self.urls)


class _Reader:
    """Mock SvgCaptchaReader: trả lần lượt các kết quả OCR cho trước."""

    def __init__(self, results):
        self.results = list(results)
        self.closed = False

    async def read(self, svg):
        return self.results.pop(0) if self.results else "OCR000"

    async def close(self):
        self.closed = True


def _demanding(ask, reader):
    """Solver khi GDT đang đòi captcha."""
    solver = CaptchaSolver("tok", ask, reader)
    solver.required = True
    return solver


_NO_CKEY = '{"message":"Required request parameter \'ckey\' for method parameter type String is not present"}'
_TOO_LONG = '{"message":"Khoảng thời gian tìm kiếm không được lớn hơn 10 ngày."}'


def _ctx(client, solver=None):
    return {"url": api_search.API_BASE + "/sco-query/invoices/purchase",
            "headers": {"Authorization": "Bearer tok"}, "search": "tdlap=ge=01/09/2026T00:00:00",
            "size": 50, "client": client, "captcha": solver}


def _run(coro):
    with patch("asyncio.sleep", _NO_SLEEP):
        return asyncio.run(coro)


# ===========================================================================
# vote_captcha
# ===========================================================================

class TestVoteCaptcha:

    # Kết quả OCR thật (std1, beta1, std2, beta2) của 5 mẫu captcha GDT 2026-10-27
    @pytest.mark.parametrize("candidates,expected", [
        (["QPJRV4", "QPJRW4", "QPJRVV4", "QPJRW4"], "QPJRW4"),
        (["S734PM", "S734RM", "S734RM", "S734RM"], "S734RM"),
        (["9NBKC8", "9BKC8", "9NBKC8", "9BKC8"],   "9NBKC8"),
        (["PSARFJ", "PSARFJ", "PSARFJ", "PSARFJ"], "PSARFJ"),
    ])
    def test_real_ocr_samples(self, candidates, expected):
        assert vote_captcha(candidates) == expected

    def test_lowercase_normalized_to_upper(self):
        """Mẫu thật: model thường trả 'qpjrv4' — captcha GDT chỉ có chữ HOA."""
        assert vote_captcha(["qpjrW4", "qpjrW4"]) == "QPJRW4"

    def test_no_valid_length_returns_none(self):
        """Không bản nào đủ 6 ký tự → None (không gửi đoán bừa lên GDT)."""
        assert vote_captcha(["TSJYM", "TSJYMXX", ""]) is None

    def test_rejects_non_alnum(self):
        assert vote_captcha(["AB-123", "AB 123"]) is None

    def test_empty_list(self):
        assert vote_captcha([]) is None


# ===========================================================================
# _is_captcha_error
# ===========================================================================

class TestIsCaptchaError:

    def test_wrong_captcha_401(self):
        assert _is_captcha_error(_resp(401, text=_WRONG_CAPTCHA))

    def test_token_expired_401_is_not_captcha(self):
        assert not _is_captcha_error(_resp(401, text='{"message":"Unauthorized"}'))

    def test_200_is_not_captcha(self):
        assert not _is_captcha_error(_resp(200, text="captcha"))


# ===========================================================================
# CaptchaSolver
# ===========================================================================

class TestCaptchaSolver:

    def test_ocr_result_returned_with_key(self):
        client = _Client([])
        solver = CaptchaSolver("tok", None, _Reader(["ABC123"]))
        assert _run(solver.get(client)) == ("key1", "ABC123")

    def test_captcha_request_has_no_authorization(self):
        """Web gọi /api/captcha không kèm JWT."""
        client = _Client([])
        _run(CaptchaSolver("tok", None, _Reader(["ABC123"])).get(client))
        h = client.captcha_headers[0]
        assert "Authorization" not in h
        assert h["priority"] == "u=1, i" and h["request-id"]

    def test_unsure_ocr_fetches_new_image_without_submitting(self):
        """OCR không chắc (None) → lấy ảnh khác, không trả về mã đoán bừa."""
        client = _Client([])
        solver = CaptchaSolver("tok", None, _Reader([None, None, "XYZ789"]))
        assert _run(solver.get(client)) == ("key3", "XYZ789")

    def test_ocr_only_gives_up_after_fetch_limit(self):
        client = _Client([])
        solver = CaptchaSolver("tok", None, _Reader([None] * 10))
        with pytest.raises(RuntimeError, match="captcha"):
            _run(solver.get(client))
        assert client.captcha_calls == CAPTCHA_OCR_FETCHES

    def test_falls_back_to_user_after_ocr_submits_used(self):
        ask = AsyncMock(return_value=" abc123 ")
        solver = CaptchaSolver("tok", ask, _Reader(["OCR111", "OCR222"]))
        client = _Client([])
        for _ in range(CAPTCHA_OCR_SUBMITS):
            _run(solver.get(client))
            solver.wrong()
        key, value = _run(solver.get(client))
        assert value == "ABC123"            # strip + upper
        assert ask.await_args.args[0] == _SVG
        assert "Tự động giải captcha không thành công" in ask.await_args.args[1]

    def test_user_wrong_then_message_says_retry(self):
        ask = AsyncMock(side_effect=["AAAAAA", "BBBBBB"])
        solver = CaptchaSolver("tok", ask, reader=None)
        client = _Client([])
        _run(solver.get(client))
        solver.wrong()
        _run(solver.get(client))
        assert "không đúng" in ask.await_args_list[1].args[1]

    def test_user_refresh_fetches_new_image(self):
        ask = AsyncMock(side_effect=[None, "CCCCCC"])
        client = _Client([])
        key, value = _run(CaptchaSolver("tok", ask, None).get(client))
        assert (key, value) == ("key2", "CCCCCC")

    def test_user_cancel_propagates(self):
        ask = AsyncMock(side_effect=CaptchaCancelled("huỷ"))
        with pytest.raises(CaptchaCancelled):
            _run(CaptchaSolver("tok", ask, None).get(_Client([])))

    def test_accepted_resets_ocr_budget_for_next_page(self):
        """Mỗi trang mới được thử OCR lại từ đầu."""
        ask = AsyncMock(return_value="USER11")
        solver = CaptchaSolver("tok", ask, _Reader(["OCR111", "OCR222", "OCR333"]))
        client = _Client([])
        _run(solver.get(client)); solver.wrong()
        _run(solver.get(client)); solver.accepted()
        assert _run(solver.get(client))[1] == "OCR333"
        ask.assert_not_awaited()


# ===========================================================================
# _fetch_page với captcha
# ===========================================================================

class TestFetchPageCaptcha:

    def test_sco_url_has_ckey_and_cvalue(self):
        client = _Client([_page_resp()])
        solver = _demanding(None, _Reader(["ABC123"]))
        rows, total, _ = _run(_fetch_page(_ctx(client, solver)))
        assert rows == [{"id": "a"}]
        assert client.search_urls[0].endswith("&ckey=key1&cvalue=ABC123")

    def test_state_kept_before_captcha_params(self):
        client = _Client([_page_resp()])
        _run(_fetch_page(_ctx(client, _demanding(None, _Reader(["ABC123"]))), state="ST1"))
        assert "&state=ST1&ckey=key1&cvalue=ABC123" in client.search_urls[0]

    def test_wrong_captcha_retries_with_new_captcha(self):
        client = _Client([_resp(401, text=_WRONG_CAPTCHA), _page_resp()])
        solver = _demanding(None, _Reader(["WRONG1", "RIGHT1"]))
        rows, _, _ = _run(_fetch_page(_ctx(client, solver)))
        assert rows
        assert client.search_urls[0].endswith("ckey=key1&cvalue=WRONG1")
        assert client.search_urls[1].endswith("ckey=key2&cvalue=RIGHT1")

    def test_wrong_captcha_is_not_reported_as_token_expired(self):
        """Bẫy: GDT trả 401 cho captcha sai — không được báo "Token hết hạn"."""
        ask = AsyncMock(return_value="USER11")
        client = _Client([_resp(401, text=_WRONG_CAPTCHA)] * 2 + [_page_resp()])
        solver = _demanding(ask, _Reader(["OCR111", "OCR222"]))
        rows, _, _ = _run(_fetch_page(_ctx(client, solver)))
        assert rows
        ask.assert_awaited_once()

    def test_real_token_expired_still_raises(self):
        client = _Client([_resp(401, text='{"message":"Unauthorized"}')])
        with pytest.raises(RuntimeError, match="Token hết hạn"):
            _run(_fetch_page(_ctx(client, _demanding(None, _Reader(["ABC123"])))))

    def test_gives_up_after_max_attempts(self):
        ask = AsyncMock(return_value="USER11")
        client = _Client([_resp(401, text=_WRONG_CAPTCHA)] * CAPTCHA_MAX_ATTEMPTS)
        with pytest.raises(RuntimeError, match=str(CAPTCHA_MAX_ATTEMPTS)):
            _run(_fetch_page(_ctx(client, _demanding(ask, None))))

    def test_429_retry_uses_new_captcha(self):
        """Bản cũ retry 429 bằng URL thiếu captcha → chắc chắn lỗi với SCO."""
        client = _Client([_resp(429), _page_resp()])
        _run(_fetch_page(_ctx(client, _demanding(None, _Reader(["AAA111", "BBB222"])))))
        assert client.search_urls[1].endswith("ckey=key2&cvalue=BBB222")

    def test_429_several_times_waits_longer_each_time(self):
        client = _Client([_resp(429)] * 3 + [_page_resp()])
        ctx = _ctx(client, None)
        ctx["url"] = api_search.API_BASE + "/query/invoices/purchase"
        sleep = AsyncMock()
        with patch("asyncio.sleep", sleep):
            rows, _, _ = asyncio.run(_fetch_page(ctx))
        assert rows == [{"id": "a"}]
        assert [c.args[0] for c in sleep.await_args_list] == [5, 10, 20]

    def test_429_forever_gives_up_with_vietnamese_message(self):
        client = _Client([_resp(429)] * 5)
        ctx = _ctx(client, None)
        ctx["url"] = api_search.API_BASE + "/query/invoices/purchase"
        with patch("asyncio.sleep", AsyncMock()):
            with pytest.raises(RuntimeError, match="giới hạn tần suất"):
                _run(_fetch_page(ctx))
        assert len(client.search_urls) == 5

    def test_hddt_does_not_call_captcha(self):
        client = _Client([_page_resp()])
        ctx = _ctx(client, None)
        ctx["url"] = api_search.API_BASE + "/query/invoices/purchase"
        _run(_fetch_page(ctx))
        assert client.captcha_calls == 0
        assert "ckey" not in client.search_urls[0]


# ===========================================================================
# search_invoices_api — tạo solver đúng loại, đóng reader
# ===========================================================================

class TestSearchInvoicesApiCaptcha:

    def _search(self, params, pages):
        reader = _Reader(["ABC123"] * 10)
        client = _Client(pages)

        class _AsyncClientCM:
            def __init__(self, *a, **kw): pass
            async def __aenter__(self): return client
            async def __aexit__(self, *a): return False

        with patch.object(api_search, "_new_captcha_reader", return_value=reader), \
             patch.object(api_search.httpx, "AsyncClient", _AsyncClientCM):
            result = _run(search_invoices_api("tok", params))
        return result, client, reader

    _BASE = {"tab": "mua_vao", "tu_ngay": "01/09/2026", "den_ngay": "10/09/2026"}

    _SCO = {"invoice_type": "may_tinh_tien", "ttxly": "8"}

    def test_sco_no_captcha_while_gdt_does_not_ask(self):
        pages = [_page_resp([{"id": "1"}], total=2, state="S2"), _page_resp([{"id": "2"}], total=2)]
        (rows, _), client, reader = self._search({**self._BASE, **self._SCO}, pages)
        assert len(rows) == 2 and client.captcha_calls == 0
        assert not any("ckey=" in u for u in client.search_urls)
        assert reader.closed

    @pytest.mark.parametrize("refusal", [_resp(500, text=_NO_CKEY), _resp(401, text=_WRONG_CAPTCHA)])
    def test_sco_solves_captcha_once_gdt_asks_and_keeps_doing_it(self, refusal):
        pages = [refusal, _page_resp([{"id": "1"}], total=2, state="S2"), _page_resp([{"id": "2"}], total=2)]
        (rows, _), client, _ = self._search({**self._BASE, **self._SCO}, pages)
        assert len(rows) == 2 and client.captcha_calls == 2
        assert ["ckey=" in u for u in client.search_urls] == [False, True, True]

    def test_sco_other_500_is_not_taken_as_captcha_demand(self):
        with pytest.raises(RuntimeError, match="500"):
            self._search({**self._BASE, **self._SCO}, [_resp(500, text="boom")])

    def test_hddt_no_captcha(self):
        (rows, _), client, reader = self._search({**self._BASE, "invoice_type": "hddt", "ttxly": "5"}, [_page_resp()])
        assert rows and client.captcha_calls == 0

    def test_ban_ra_ttxly_8_switches_to_sco(self):
        """ttxly=8 tự chuyển endpoint SCO (_fetch_range)."""
        params = {**self._BASE, "tab": "ban_ra", "invoice_type": "hddt", "ttxly": "8"}
        (rows, _), client, reader = self._search(params, [_page_resp()])
        assert "/sco-query/" in client.search_urls[0]

    def test_sco_month_searched_in_one_request(self):
        params = {**self._BASE, "den_ngay": "30/09/2026", **self._SCO}
        (_, _), client, _ = self._search(params, [_page_resp()])
        assert len(client.search_urls) == 1
        assert "tdlap=ge=01/09/2026T00:00:00;tdlap=le=30/09/2026T23:59:59" in client.search_urls[0]

    def test_sco_month_split_only_when_gdt_refuses(self):
        """GDT 400 "không được lớn hơn 10 ngày" → tìm lại theo đợt."""
        params = {**self._BASE, "den_ngay": "30/09/2026", **self._SCO}
        pages = [_resp(400, text=_TOO_LONG)] + [_page_resp([{"id": str(i)}]) for i in range(3)]
        (rows, total), client, _ = self._search(params, pages)
        assert len(rows) == 3 and total == 3
        bounds = [u.split("search=")[1].split(";ttxly")[0] for u in client.search_urls[1:]]
        assert bounds == [
            "tdlap=ge=01/09/2026T00:00:00;tdlap=le=10/09/2026T23:59:59",
            "tdlap=ge=11/09/2026T00:00:00;tdlap=le=20/09/2026T23:59:59",
            "tdlap=ge=21/09/2026T00:00:00;tdlap=le=30/09/2026T23:59:59",
        ]

    def test_sco_refused_even_after_split_raises(self):
        params = {**self._BASE, "den_ngay": "30/09/2026", **self._SCO}
        with pytest.raises(RuntimeError, match="10 ngày"):
            self._search(params, [_resp(400, text=_TOO_LONG)] * 2)

    def test_hddt_month_not_split(self):
        params = {**self._BASE, "den_ngay": "30/09/2026", "invoice_type": "hddt", "ttxly": "5"}
        (_, _), client, _ = self._search(params, [_page_resp()])
        assert len(client.search_urls) == 1

    def test_sco_cassandra_timeout_retried_with_new_captcha(self):
        cass = _resp(500, text='{"message":"Cassandra timeout during read query at consistency LOCAL_ONE"}')
        (rows, _), client, _ = self._search({**self._BASE, "invoice_type": "may_tinh_tien", "ttxly": "8"},
                                            [cass, _page_resp()])
        assert rows and len(client.search_urls) == 2

    def test_reader_closed_on_error(self):
        pages = [_resp(500, text="boom")]
        reader = _Reader(["ABC123"])
        client = _Client(pages)

        class _AsyncClientCM:
            def __init__(self, *a, **kw): pass
            async def __aenter__(self): return client
            async def __aexit__(self, *a): return False

        with patch.object(api_search, "_new_captcha_reader", return_value=reader), \
             patch.object(api_search.httpx, "AsyncClient", _AsyncClientCM):
            with pytest.raises(RuntimeError, match="500"):
                _run(search_invoices_api("tok", {**self._BASE, "invoice_type": "may_tinh_tien", "ttxly": "8"}))
        assert reader.closed


# ===========================================================================
# _split_max_days
# ===========================================================================

class TestSplitMaxDays:
    from api_search import _split_max_days as split

    def test_month_30_days(self):
        assert TestSplitMaxDays.split("01/09/2026", "30/09/2026", 10) == [
            ("01/09/2026", "10/09/2026"), ("11/09/2026", "20/09/2026"), ("21/09/2026", "30/09/2026")]

    def test_month_31_days_has_single_day_tail(self):
        assert TestSplitMaxDays.split("01/10/2026", "31/10/2026", 10)[-1] == ("31/10/2026", "31/10/2026")

    def test_short_range_unchanged(self):
        assert TestSplitMaxDays.split("05/09/2026", "14/09/2026", 10) == [("05/09/2026", "14/09/2026")]

    def test_single_day(self):
        assert TestSplitMaxDays.split("15/09/2026", "15/09/2026", 10) == [("15/09/2026", "15/09/2026")]

    def test_each_chunk_at_most_max_days_inclusive(self):
        from datetime import date
        for a, b in TestSplitMaxDays.split("03/02/2026", "28/02/2026", 10):
            da = date(*map(int, reversed(a.split("/")))); db = date(*map(int, reversed(b.split("/"))))
            assert (db - da).days + 1 <= 10


# ===========================================================================
# split_char_paths — tách ký tự / bỏ nhiễu từ SVG GDT
# ===========================================================================

from captcha import split_char_paths, _char_viewbox  # noqa: E402

# Cấu trúc thật (rút gọn toạ độ): 6 path fill = ký tự, xen 2 path stroke = nhiễu
_SVG_REAL_SHAPE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="40" viewBox="0,0,200,40">'
    '<path fill="#111" d="M51.02 14.46L50.98 14.43Q51.78 18.62 58.27 20.88Z"/>'
    '<path fill="#111" d="M150.10 10.00L160.20 30.00Z"/>'
    '<path fill="#111" d="M20.50 12.00L28.00 30.00Z"/>'
    '<path d="M8 25 C68 8,130 30,192 12" stroke="#777" fill="none"/>'
    '<path d="M5 30 C70 20,140 5,195 22" stroke="#333" fill="none"/>'
    '<path fill="#222" d="M120.00 11.00L130.00 30.00Z"/>'
    '<path fill="#333" d="M84.00 9.00L95.00 31.00Z"/>'
    '<path fill="#222" d="M175.00 10.00L185.00 30.00Z"/>'
    '</svg>'
)


class TestSplitCharPaths:

    def test_keeps_only_fill_paths(self):
        paths = split_char_paths(_SVG_REAL_SHAPE)
        assert len(paths) == 6
        assert all('fill="none"' not in p and "stroke" not in p for p in paths)

    def test_sorted_left_to_right(self):
        """Path trong SVG KHÔNG theo thứ tự ký tự (mẫu thật) → phải sắp theo x."""
        firsts = [float(p.split('d="M')[1].split(" ")[0]) for p in split_char_paths(_SVG_REAL_SHAPE)]
        assert firsts == sorted(firsts)
        assert firsts[0] == 20.50

    def test_sort_uses_min_x_not_first_point(self):
        """Nét đầu của 1 ký tự có thể không phải điểm trái nhất (vd chữ J)."""
        svg = ('<path fill="#111" d="M40.00 10.00L10.00 30.00Z"/>'
               '<path fill="#111" d="M25.00 10.00L30.00 30.00Z"/>')
        assert split_char_paths(svg)[0].startswith('<path fill="#111" d="M40.00')

    def test_char_viewbox_pads_bbox(self):
        x, y, w, h = _char_viewbox('<path fill="#111" d="M20.00 12.00L28.00 30.00Z"/>')
        assert (x, y, w, h) == (17.0, 0, 14.0, 40)

    def test_no_fill_paths_returns_empty(self):
        """GDT đổi định dạng → reader thấy ≠ 6 path và quay về OCR cả ảnh."""
        assert split_char_paths('<svg><path d="M0 0" stroke="#000" fill="none"/></svg>') == []


class TestVoteTieOrder:

    def test_tie_prefers_first_candidate(self):
        """Reader xếp cách đọc từng ký tự (chính xác nhất) lên đầu → thắng khi hoà."""
        assert vote_captcha(["AAAAAA", "BBBBBB"]) == "AAAAAA"
        assert vote_captcha(["AAAAAA", "BBBBBB", "BBBBBB"]) == "BBBBBB"
