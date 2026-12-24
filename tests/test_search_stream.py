"""Tìm kiếm nhiều trang: không cắt ở 10.000, trả từng trang, tải tiếp đúng chỗ."""
import asyncio
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import api_search
import server


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    real = asyncio.sleep

    async def fast(_s, *a):
        await real(0)

    monkeypatch.setattr(api_search.asyncio, "sleep", fast)


def fake_pages(totals, fail_at=None, calls=None):
    """totals: {(ttxly, tu_ngay): số HĐ}. state = vị trí dòng kế tiếp."""
    async def page(ctx, state=None):
        search = ctx["search"]
        key = next(k for k in totals if k[1] in search and (k[0] is None or f"ttxly=={k[0]}" in search))
        start = int(state or 0)
        if calls is not None:
            calls.append((key, start))
        if fail_at and fail_at.pop((key, start), None):
            raise RuntimeError("429 hết lượt")
        n, end = totals[key], min(start + 50, totals[key])
        rows = [{"id": f"{key}-{i}", "shdon": i} for i in range(start, end)]
        return rows, n, str(end) if end < n else None

    return page


def run(params, totals, fail_at=None, calls=None, resume=None):
    got, events = [], []

    async def on_rows(rows, total, known, ck, part):
        got.extend(rows)
        events.append((total, known, json.loads(json.dumps(ck))))

    async def go():
        return await api_search.search_invoices_api("tok", params, on_rows=on_rows, resume=resume)

    with patch("api_search._fetch_page", side_effect=fake_pages(totals, fail_at, calls)):
        try:
            result = asyncio.run(go())
        except RuntimeError as e:
            result = e
    return result, got, events


BAN_RA = {"tab": "ban_ra", "tu_ngay": "01/12/2026", "den_ngay": "24/12/2026"}
MUA_VAO = {"tab": "mua_vao", "ttxly": "", "tu_ngay": "01/11/2026", "den_ngay": "24/12/2026"}


def mua_totals(sizes):
    keys = [(v, d) for v in api_search.MUA_VAO_TTXLY_VALUES["hddt"] for d in ("01/11/2026", "01/12/2026")]
    return dict(zip(keys, sizes))


def test_more_than_10000_is_not_cut():
    (rows, total), got, events = run(BAN_RA, {(None, "01/12/2026"): 12887})
    assert (len(rows), total, len(got)) == (12887, 12887, 12887)
    assert len(events) == 258 and events[0][:2] == (12887, True)


def test_total_known_after_first_page_of_every_part():
    totals = {(None, "01/11/2026"): 60, (None, "01/12/2026"): 170}
    calls = []
    _, _, events = run({**BAN_RA, "tu_ngay": "01/11/2026"}, totals, calls=calls)
    assert [(t, k) for t, k, _ in events][:2] == [(60, False), (230, True)]
    assert [(key[1][3:5], start) for key, start in calls] == [("11", 0), ("12", 0), ("11", 50), ("12", 50), ("12", 100), ("12", 150)]


def test_request_count_same_as_without_streaming():
    totals = mua_totals([120, 80, 130, 40])
    plain, streamed = [], []
    with patch("api_search._fetch_page", side_effect=fake_pages(totals, calls=plain)):
        asyncio.run(api_search.search_invoices_api("tok", MUA_VAO))
    run(MUA_VAO, totals, calls=streamed)
    assert sorted(plain) == sorted(streamed)


@pytest.mark.parametrize("group,month,offset", [(0, 0, 50), (0, 1, 0), (1, 0, 0), (1, 0, 100)])
def test_resume_after_error_gets_exactly_the_rest(group, month, offset):
    sizes = [120, 80, 130, 40, 60, 175]
    totals = mua_totals(sizes[: 2 * len(api_search.MUA_VAO_TTXLY_VALUES["hddt"])])
    keys = list(totals)
    bad = (keys[group * 2 + month], offset)
    error, first, events = run(MUA_VAO, totals, fail_at={bad: True})
    assert isinstance(error, RuntimeError) and first

    calls = []
    (_, total), rest, after = run(MUA_VAO, totals, calls=calls, resume=events[-1][2])
    ids = [r["id"] for r in first + rest]
    assert len(ids) == len(set(ids)) == sum(totals.values())
    assert after[-1][:2] == (sum(totals.values()), True)
    assert calls[0] == bad                      # không gọi lại trang đã có


def test_resume_past_the_end_fetches_nothing():
    totals = {(None, "01/12/2026"): 30}
    _, _, events = run(BAN_RA, totals)
    calls = []
    _, got, _ = run(BAN_RA, totals, calls=calls, resume=events[-1][2])
    assert got == [] and calls == []


def test_429_reports_waiting():
    class R:
        def __init__(self, code):
            self.status_code, self.text, self.headers = code, "", {}

        def json(self):
            return {"datas": [], "total": 0}

    replies, waits = [R(429), R(429), R(200)], []

    async def get(ctx, url):
        return replies.pop(0)

    async def on_wait(s):
        waits.append(s)

    with patch("api_search._get_with_retry", side_effect=get):
        asyncio.run(api_search._fetch_page({"url": "u", "size": 50, "search": "s", "on_wait": on_wait}))
    assert waits == [5, 10]


class TestSocket:

    def _messages(self, params):
        out = []
        with TestClient(server.app).websocket_connect("/ws/search") as ws:
            ws.send_json(params)
            while True:
                m = ws.receive_json()
                if m["type"] != "log":
                    out.append(m)
                if m["type"] in ("done", "error"):
                    return out

    def test_stream_sends_pages_then_done_without_rows(self):
        with patch("api_search._fetch_page", side_effect=fake_pages({(None, "01/12/2026"): 120})):
            out = self._messages({**BAN_RA, "token": "t", "stream": True})
        assert [m["type"] for m in out] == ["rows", "rows", "rows", "done"]
        assert [len(m["rows"]) for m in out[:3]] == [50, 50, 20]
        assert out[-1] == {"type": "done", "total": 120}

    def test_resume_is_passed_through(self):
        with patch("api_search._fetch_page", side_effect=fake_pages({(None, "01/12/2026"): 120})):
            first = self._messages({**BAN_RA, "token": "t", "stream": True})
            again = self._messages({**BAN_RA, "token": "t", "stream": True, "resume": first[0]["resume"]})
        assert [len(m["rows"]) for m in again[:-1]] == [50, 20]

    def test_error_keeps_pages_already_sent(self):
        key = (None, "01/12/2026")
        with patch("api_search._fetch_page", side_effect=fake_pages({key: 120}, {(key, 100): True})):
            out = self._messages({**BAN_RA, "token": "t", "stream": True})
        assert [m["type"] for m in out] == ["rows", "rows", "error"]


def sco_gdt(max_days=10**6, calls=None):
    """GDT giả cho HĐ máy tính tiền: 1 HĐ mỗi đợt, từ chối đợt dài hơn max_days."""
    async def page(ctx, state=None):
        a, b = [v.split("T")[0] for v in (ctx["search"].split("tdlap=ge=")[1], ctx["search"].split("tdlap=le=")[1])]
        if calls is not None:
            calls.append((a, b))
        if api_search._span_days(a, b) > max_days:
            raise api_search.RangeTooLong("API lỗi 400: khoảng dài")
        return [{"id": a, "shdon": 1}], 1, None

    return page


SCO = {"tab": "ban_ra", "invoice_type": "may_tinh_tien", "tu_ngay": "28/11/2026", "den_ngay": "24/12/2026"}


def sco_run(page, params=SCO, resume=None):
    got, events = [], []

    async def on_rows(rows, total, known, ck, part):
        got.extend(rows)
        events.append((total, known, ck, part))

    with patch("api_search._fetch_page", side_effect=page):
        result = asyncio.run(api_search.search_invoices_api("tok", params, on_rows=on_rows, resume=resume))
    return result, got, events


def test_sco_stream_searches_whole_months_longest_first():
    calls = []
    (rows, total), got, events = sco_run(sco_gdt(calls=calls))
    assert calls == [("01/12/2026", "24/12/2026"), ("28/11/2026", "30/11/2026")]
    assert [e[3] for e in events] == [1, 0] and events[-1][2]["split"] is False


def test_sco_stream_falls_back_to_10_day_parts_without_duplicate_rows():
    calls = []
    (rows, total), got, events = sco_run(sco_gdt(max_days=10, calls=calls))
    assert calls[0] == ("01/12/2026", "24/12/2026")
    assert [r["id"] for r in got] == ["28/11/2026", "01/12/2026", "11/12/2026", "21/12/2026"]
    assert total == 4 and events[-1][2]["split"] is True

    # tải tiếp dùng lại đúng cách chia, không gọi lại khoảng dài
    again = []
    checkpoint = events[1][2]
    _, got2, _ = sco_run(sco_gdt(max_days=10, calls=again), resume=checkpoint)
    assert again == [("11/12/2026", "20/12/2026"), ("21/12/2026", "24/12/2026")]


@pytest.mark.parametrize("extra, expected", [
    ({"tab": "mua_vao", "invoice_type": "may_tinh_tien"}, True),
    ({"tab": "mua_vao", "invoice_type": "may_tinh_tien", "ttxly": "8"}, True),
    ({"tab": "mua_vao", "invoice_type": "hddt", "ttxly": "8"}, True),
    ({"tab": "mua_vao", "invoice_type": "hddt"}, False),
    ({"tab": "mua_vao", "invoice_type": "hddt", "ttxly": "5"}, False),
    ({"tab": "ban_ra", "invoice_type": "may_tinh_tien"}, False),
    ({"tab": "ban_ra", "invoice_type": "may_tinh_tien", "ttxly": "8"}, True),
    ({"tab": "ban_ra", "invoice_type": "hddt", "ttxly": "5"}, False),
])
def test_cccd_search_keeps_ttxly_only_for_cash_register_invoices(extra, expected):
    search = api_search._build_search_string({"nmcccd": "001000000001", **extra})
    assert "nmcccd==001000000001" in search
    assert ("ttxly==8" in search) is expected
    assert search.count("ttxly") == int(expected)


@pytest.mark.parametrize("tab", ["ban_ra", "mua_vao"])
@pytest.mark.parametrize("stream", [True, False])
def test_delegated_cash_register_search_is_empty_without_calling_gdt(tab, stream):
    async def on_rows(*a):
        raise AssertionError("không được trả dòng nào")

    with patch("api_search._fetch_page") as page:
        result = asyncio.run(api_search.search_invoices_api(
            "tok", {**SCO, "tab": tab, "uynhiem": 1}, on_rows=on_rows if stream else None))
    assert result == ([], 0) and not page.called


def test_delegated_electronic_search_still_calls_gdt():
    params = {**BAN_RA, "invoice_type": "hddt", "uynhiem": 1}
    (rows, _), _, _ = run(params, {(None, "01/12/2026"): 3})
    assert len(rows) == 3
