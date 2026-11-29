"""Finnhub and Tiingo clients: keys only in headers, cache, retries, stale copies, validation."""
import hashlib
import json
import logging
from urllib.parse import urlencode

import pytest
import requests

from backend import prices
from backend.config import ConfigError
from backend.prices import FinnhubClient, PriceError, TiingoClient
from backend.sec_client import InvalidTicker
from tests.conftest import FakeResponse, FakeSession

KEY = "sekrit-token-123"
HOUR = 3600.0


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class Sleeper:
    def __init__(self):
        self.calls = []

    def __call__(self, seconds):
        self.calls.append(seconds)


def finnhub_url(path, **params):
    return f"{prices.FINNHUB_BASE}{path}?{urlencode(sorted(params.items()))}"


QUOTE_URL = finnhub_url("/quote", symbol="NVDA")
PEERS_URL = finnhub_url("/stock/peers", symbol="NVDA")
METRIC_URL = finnhub_url("/stock/metric", metric="all", symbol="NVDA")
TIINGO_URL = f"{prices.TIINGO_BASE}/tiingo/daily/NVDA/prices?{urlencode([('columns', 'date,close'), ('startDate', '2021-01-01')])}"
QUOTE = {"c": 203.48, "pc": 206.69, "t": 1793814988, "h": 0, "l": 0, "o": 0}
METRIC = {"metric": {"peTTM": 25.2472, "epsTTM": 7.9108, "marketCapitalization": 4981228.94},
          "series": {}, "symbol": "NVDA"}
DAILY = [
    {"date": "2026-07-24T00:00:00.000Z", "close": 206.84},
    {"date": "2026-07-23T00:00:00.000Z", "close": 208.76},
    {"date": "2026-07-27T00:00:00.000Z", "close": 196.51},
]


def finnhub(routes, tmp_path=None, clock=None, **kwargs):
    session = FakeSession(routes)
    sleeper = Sleeper()
    client = FinnhubClient(KEY, session=session, cache_dir=tmp_path / "cache" if tmp_path else None,
                           wall_clock=clock or Clock(), sleep=sleeper, **kwargs)
    return client, session, sleeper


def tiingo(routes, tmp_path=None, clock=None, **kwargs):
    session = FakeSession(routes)
    client = TiingoClient(KEY, session=session, cache_dir=tmp_path / "cache" if tmp_path else None,
                          wall_clock=clock or Clock(), sleep=Sleeper(), **kwargs)
    return client, session


# ---- authentication and request shape ----

def test_finnhub_token_only_in_header():
    client, session, _ = finnhub({QUOTE_URL: FakeResponse(200, QUOTE)})
    client.quote("NVDA")
    url, kwargs = session.calls[0]
    assert KEY not in url and url == QUOTE_URL
    assert kwargs["headers"] == {"X-Finnhub-Token": KEY, "Accept": "application/json"}
    assert kwargs["timeout"] == 10 and kwargs["allow_redirects"] is False


def test_tiingo_token_only_in_header():
    client, session = tiingo({TIINGO_URL: FakeResponse(200, DAILY)})
    client.daily_closes("NVDA", "2021-01-01")
    url, kwargs = session.calls[0]
    assert KEY not in url and url == TIINGO_URL
    assert kwargs["headers"] == {"Authorization": f"Token {KEY}", "Accept": "application/json"}


@pytest.mark.parametrize("key", ["", "   ", None])
def test_missing_key_is_a_config_error(key):
    with pytest.raises(ConfigError):
        FinnhubClient(key)
    with pytest.raises(ConfigError):
        TiingoClient(key)


@pytest.mark.parametrize("bad", ["", "nv da", "../etc", "<x>", "A" * 11])
def test_invalid_symbol_rejected_before_any_request(bad):
    client, session, _ = finnhub({})
    for call in (client.quote, client.peers, client.metrics):
        with pytest.raises(InvalidTicker):
            call(bad)
    t, s2 = tiingo({})
    with pytest.raises(InvalidTicker):
        t.daily_closes(bad, "2021-01-01")
    assert session.calls == [] and s2.calls == []


def test_symbol_is_normalized_and_share_classes_kept():
    client, session, _ = finnhub({finnhub_url("/quote", symbol="BRK-B"): FakeResponse(200, QUOTE)})
    assert client.quote(" brk-b ")["price"] == 203.48


@pytest.mark.parametrize("base", ["http://finnhub.io/api/v1", "https://evil.example/api/v1", "https://finnhub.io.evil/api"])
def test_disallowed_base_url_never_requested(base):
    client, session, _ = finnhub({}, base_url=base)
    with pytest.raises(PriceError):
        client.quote("NVDA")
    assert session.calls == []


# ---- Finnhub parsing ----

def test_quote_values_and_timestamp():
    client, _, _ = finnhub({QUOTE_URL: FakeResponse(200, QUOTE)})
    q = client.quote("NVDA")
    assert q["price"] == 203.48 and q["previous_close"] == 206.69 and q["timestamp"] == 1793814988
    assert q["fetched_at"] == 1_800_000_000.0


@pytest.mark.parametrize("body", [
    {"c": 0, "pc": 0, "t": 0}, {"c": None}, {}, [], {"c": "203"}, {"c": -1, "t": 5}, {"c": True, "t": 5},
])
def test_quote_without_a_real_price_is_none(body):
    client, _, _ = finnhub({QUOTE_URL: FakeResponse(200, body)})
    assert client.quote("NVDA") is None


def test_peers_validated_deduped_without_self():
    raw = ["NVDA", "AVGO", "MU", "../etc", "MRVL", "MRVL", 123, None, "bad symbol", "brk-b", "AMD"]
    client, _, _ = finnhub({PEERS_URL: FakeResponse(200, raw)})
    p = client.peers("NVDA")
    assert p["peers"] == ["AVGO", "MU", "MRVL", "BRK-B", "AMD"]


@pytest.mark.parametrize("body", [[], {}, "x", 0])
def test_peers_empty_or_wrong_shape_is_empty_list(body):
    client, _, _ = finnhub({PEERS_URL: FakeResponse(200, body)})
    assert client.peers("NVDA")["peers"] == []


def test_metrics_fields():
    client, _, _ = finnhub({METRIC_URL: FakeResponse(200, METRIC)})
    m = client.metrics("NVDA")
    assert m == {"pe_ttm": 25.2472, "eps_ttm": 7.9108, "market_cap": 4981228.94, "latest_quarter": None,
                 "fetched_at": 1_800_000_000.0}


@pytest.mark.parametrize("metric", [
    {"peTTM": None, "epsTTM": -2.58, "marketCapitalization": 19399.361},
    {"peTTM": "25", "epsTTM": float("nan"), "marketCapitalization": True},
    {},
])
def test_metrics_missing_or_bad_numbers_are_none(metric):
    client, _, _ = finnhub({METRIC_URL: FakeResponse(200, {"metric": metric, "series": {}})})
    m = client.metrics("NVDA")
    assert m["pe_ttm"] is None
    assert m["eps_ttm"] == (-2.58 if metric.get("epsTTM") == -2.58 else None)
    assert m["market_cap"] == (19399.361 if metric.get("marketCapitalization") == 19399.361 else None)


def test_metrics_without_metric_block():
    client, _, _ = finnhub({METRIC_URL: FakeResponse(200, {"symbol": "ZZZZQQ", "series": {}})})
    assert client.metrics("NVDA") == {"pe_ttm": None, "eps_ttm": None, "market_cap": None, "latest_quarter": None,
                                      "fetched_at": 1_800_000_000.0}


# ---- Tiingo parsing ----

def test_daily_closes_sorted_and_cleaned():
    rows = DAILY + [{"date": "bad", "close": 1}, {"date": "2026-07-28T00:00:00.000Z", "close": None},
                    {"close": 5}, "junk", {"date": "2026-07-29T00:00:00.000Z", "close": "197"}]
    client, _ = tiingo({TIINGO_URL: FakeResponse(200, rows)})
    out = client.daily_closes("NVDA", "2021-01-01")
    assert out["closes"] == [("2026-07-23", 208.76), ("2026-07-24", 206.84), ("2026-07-27", 196.51)]
    assert out["fetched_at"] == 1_800_000_000.0


@pytest.mark.parametrize("body", [{}, "x", 0, {"detail": "Error"}])
def test_daily_closes_wrong_shape_is_empty(body):
    client, _ = tiingo({TIINGO_URL: FakeResponse(200, body)})
    assert client.daily_closes("NVDA", "2021-01-01")["closes"] == []


@pytest.mark.parametrize("start", ["2021-1-1", "yesterday", "2021-01-01T00:00", "", "2021-13-01", "'; DROP"])
def test_daily_closes_rejects_bad_start_date(start):
    client, session = tiingo({})
    with pytest.raises(ValueError):
        client.daily_closes("NVDA", start)
    assert session.calls == []


def test_tiingo_404_unknown_ticker_raises():
    client, _ = tiingo({TIINGO_URL: FakeResponse(404, {"detail": "Error: Ticker 'NVDA' not found"})})
    with pytest.raises(PriceError) as exc:
        client.daily_closes("NVDA", "2021-01-01")
    assert exc.value.status == 404


# ---- failures, retries and never leaking the key ----

def test_retries_once_on_transient_then_succeeds():
    client, session, sleeper = finnhub({QUOTE_URL: [FakeResponse(429), FakeResponse(200, QUOTE)]})
    assert client.quote("NVDA")["price"] == 203.48
    assert len(session.calls) == 2 and sleeper.calls == [1.0]


@pytest.mark.parametrize("failure, status", [
    (FakeResponse(429), 429), (FakeResponse(503), 503), (requests.ConnectionError("down"), None),
    (requests.Timeout("slow"), None),
])
def test_gives_up_after_one_retry(failure, status):
    client, session, _ = finnhub({QUOTE_URL: failure})
    with pytest.raises(PriceError) as exc:
        client.quote("NVDA")
    assert exc.value.status == status and len(session.calls) == 2


@pytest.mark.parametrize("failure, status", [
    (FakeResponse(401, {"error": "Invalid API key."}), 401), (FakeResponse(403), 403),
    (FakeResponse(404), 404), (FakeResponse(200, None), 200), (FakeResponse(302), 302),
])
def test_non_transient_failures_do_not_retry(failure, status):
    client, session, sleeper = finnhub({QUOTE_URL: failure})
    with pytest.raises(PriceError) as exc:
        client.quote("NVDA")
    assert exc.value.status == status and len(session.calls) == 1 and sleeper.calls == []
    assert exc.value.message_he == prices.UNAVAILABLE_HE


def test_invalid_key_logged_without_the_key(caplog):
    client, _, _ = finnhub({QUOTE_URL: FakeResponse(401, {"error": "Invalid API key."})})
    with caplog.at_level(logging.WARNING):
        with pytest.raises(PriceError) as exc:
            client.quote("NVDA")
    assert "key" in caplog.text.lower() and KEY not in caplog.text and KEY not in str(exc.value)


def test_oversized_body_rejected():
    big = FakeResponse(200, {"c": 1, "t": 1}, content=b"x" * (prices.MAX_BODY_BYTES + 1))
    client, _, _ = finnhub({QUOTE_URL: big})
    with pytest.raises(PriceError):
        client.quote("NVDA")


# ---- disk cache ----

def test_cache_hit_needs_no_network_and_file_has_no_token(tmp_path):
    clock = Clock()
    first, s1, _ = finnhub({QUOTE_URL: FakeResponse(200, QUOTE)}, tmp_path, clock)
    assert first.quote("NVDA")["price"] == 203.48 and len(s1.calls) == 1
    second, s2, _ = finnhub({}, tmp_path, clock)
    assert second.quote("NVDA")["price"] == 203.48 and s2.calls == []
    (path,) = sorted((tmp_path / "cache").iterdir())
    assert path.name == hashlib.sha256(QUOTE_URL.encode()).hexdigest() + ".json"
    assert KEY not in path.read_text(encoding="utf-8")


def test_quote_expires_after_15_minutes(tmp_path):
    clock = Clock()
    client, session, _ = finnhub({QUOTE_URL: [FakeResponse(200, QUOTE), FakeResponse(200, {**QUOTE, "c": 210.0})]},
                                 tmp_path, clock)
    client.quote("NVDA")
    clock.now += 15 * 60 - 1
    assert client.quote("NVDA")["price"] == 203.48 and len(session.calls) == 1
    clock.now += 2
    assert client.quote("NVDA")["price"] == 210.0 and len(session.calls) == 2


def test_peers_metrics_and_history_expire_after_24_hours(tmp_path):
    clock = Clock()
    client, session, _ = finnhub({PEERS_URL: FakeResponse(200, ["AMD"]), METRIC_URL: FakeResponse(200, METRIC)},
                                 tmp_path, clock)
    t_client, t_session = tiingo({TIINGO_URL: FakeResponse(200, DAILY)}, tmp_path, clock)
    client.peers("NVDA"), client.metrics("NVDA"), t_client.daily_closes("NVDA", "2021-01-01")
    clock.now += 24 * HOUR - 1
    client.peers("NVDA"), client.metrics("NVDA"), t_client.daily_closes("NVDA", "2021-01-01")
    assert len(session.calls) == 2 and len(t_session.calls) == 1
    clock.now += 2
    client.peers("NVDA"), client.metrics("NVDA"), t_client.daily_closes("NVDA", "2021-01-01")
    assert len(session.calls) == 4 and len(t_session.calls) == 2


def test_fetched_at_comes_from_the_cached_copy(tmp_path):
    clock = Clock()
    client, _, _ = finnhub({METRIC_URL: FakeResponse(200, METRIC)}, tmp_path, clock)
    client.metrics("NVDA")
    clock.now += HOUR
    assert client.metrics("NVDA")["fetched_at"] == 1_800_000_000.0


@pytest.mark.parametrize("failure", [FakeResponse(503), FakeResponse(429), requests.ConnectionError("down")])
def test_stale_copy_only_on_transient_failure(tmp_path, failure, caplog):
    clock = Clock()
    finnhub({METRIC_URL: FakeResponse(200, METRIC)}, tmp_path, clock)[0].metrics("NVDA")
    clock.now += 30 * HOUR
    client, _, _ = finnhub({METRIC_URL: failure}, tmp_path, clock)
    with caplog.at_level(logging.WARNING):
        assert client.metrics("NVDA")["pe_ttm"] == 25.2472
    assert "stale" in caplog.text


@pytest.mark.parametrize("failure, status", [
    (FakeResponse(401), 401), (FakeResponse(403), 403), (FakeResponse(404), 404), (FakeResponse(200, None), 200),
])
def test_non_transient_failure_never_serves_stale_copy(tmp_path, failure, status):
    clock = Clock()
    finnhub({METRIC_URL: FakeResponse(200, METRIC)}, tmp_path, clock)[0].metrics("NVDA")
    clock.now += 30 * HOUR
    client, _, _ = finnhub({METRIC_URL: failure}, tmp_path, clock)
    with pytest.raises(PriceError) as exc:
        client.metrics("NVDA")
    assert exc.value.status == status


def test_only_parsed_200_is_stored(tmp_path):
    client, _, _ = finnhub({QUOTE_URL: FakeResponse(404)}, tmp_path)
    with pytest.raises(PriceError):
        client.quote("NVDA")
    assert not (tmp_path / "cache").exists() or list((tmp_path / "cache").iterdir()) == []


def test_cache_disabled_by_default():
    client, session, _ = finnhub({QUOTE_URL: FakeResponse(200, QUOTE)})
    client.quote("NVDA")
    client.quote("NVDA")
    assert len(session.calls) == 2


def test_cache_entry_format_is_shared_with_sec_cache(tmp_path):
    clock = Clock()
    client, _, _ = finnhub({QUOTE_URL: FakeResponse(200, QUOTE)}, tmp_path, clock)
    client.quote("NVDA")
    (path,) = (tmp_path / "cache").iterdir()
    assert json.loads(path.read_text(encoding="utf-8")) == {"url": QUOTE_URL, "fetched_at": clock.now, "data": QUOTE}


# ---- company news ----

NEWS_URL = finnhub_url("/company-news", symbol="NVDA", to="2026-08-26", **{"from": "2026-04-27"})
NEWS = [
    {"category": "company", "datetime": 1787947200, "headline": "NVIDIA Announces Financial Results", "id": 7001,
     "image": "https://static.example.com/x.png", "related": "NVDA", "source": "Yahoo",
     "summary": "A summary the page never shows.", "url": "https://finance.yahoo.com/news/nvidia-results.html"},
    {"category": "company", "datetime": 1787860800.0, "headline": "Second story", "id": "abc",
     "source": "Reuters", "url": "https://www.reuters.com/x"},
]


def test_company_news_request_and_fields():
    client, session, _ = finnhub({NEWS_URL: FakeResponse(200, NEWS)})
    result = client.company_news("nvda", "2026-04-27", "2026-08-26")
    (url, kwargs), = session.calls
    assert url == NEWS_URL and "from=2026-04-27" in url and "to=2026-08-26" in url
    assert KEY not in url and kwargs["headers"]["X-Finnhub-Token"] == KEY and kwargs["allow_redirects"] is False
    assert result["fetched_at"] == 1_800_000_000.0
    assert result["articles"] == [
        {"id": 7001, "headline": "NVIDIA Announces Financial Results", "source": "Yahoo",
         "url": "https://finance.yahoo.com/news/nvidia-results.html", "timestamp": 1787947200},
        {"id": "abc", "headline": "Second story", "source": "Reuters", "url": "https://www.reuters.com/x",
         "timestamp": 1787860800},
    ]


def test_company_news_keeps_the_text_as_received():
    """The client checks shape only; cleaning and the link rule belong to backend.news."""
    raw = [{"datetime": 1787947200, "headline": "<script>alert(1)</script>", "source": "<b>x</b>",
            "url": "javascript:alert(1)", "id": 1}]
    client, _, _ = finnhub({NEWS_URL: FakeResponse(200, raw)})
    (item,) = client.company_news("NVDA", "2026-04-27", "2026-08-26")["articles"]
    assert item["headline"] == "<script>alert(1)</script>" and item["url"] == "javascript:alert(1)"


@pytest.mark.parametrize("item", [
    None, "text", 7, [], {}, {"headline": "No time"}, {"datetime": 1787947200},
    {"headline": 5, "datetime": 1787947200}, {"headline": "Zero", "datetime": 0},
    {"headline": "Negative", "datetime": -5}, {"headline": "Text time", "datetime": "1787947200"},
    {"headline": "Bool time", "datetime": True}, {"headline": "NaN", "datetime": float("nan")},
    {"headline": "Huge time", "datetime": 10 ** 400},      # too large for a float: skipped, not a crash
])
def test_company_news_skips_malformed_items(item):
    good = {"datetime": 1787947200, "headline": "Good", "id": 1, "source": 9, "url": None}
    client = FinnhubClient(KEY, session=FakeSession({}), wall_clock=Clock(), sleep=Sleeper())
    client._get = lambda path, params, ttl: ([item, good], 1.0)
    assert client.company_news("NVDA", "2026-04-27", "2026-08-26")["articles"] == [
        {"id": 1, "headline": "Good", "source": "", "url": "", "timestamp": 1787947200}]


@pytest.mark.parametrize("body", [None, {}, {"error": "x"}, "text", 5, []])
def test_company_news_wrong_shape_is_empty_list(body):
    client, _, _ = finnhub({NEWS_URL: FakeResponse(200, body if body is not None else [])})
    assert client.company_news("NVDA", "2026-04-27", "2026-08-26")["articles"] == []


@pytest.mark.parametrize("start, end", [
    ("2026-4-27", "2026-08-26"), ("27.04.2026", "2026-08-26"), ("2026-04-27", "2026-08-26T00:00"),
    ("2026-04-27", "2026-13-01"), ("2026-04-27&token=x", "2026-08-26"), ("", "2026-08-26"),
    (None, "2026-08-26"), ("2026-08-27", "2026-08-26"), ("2026-W18-1", "2026-08-26"),
    ("٢٠٢٦-٠٤-٢٧", "2026-08-26"),
])
def test_company_news_rejects_bad_dates_before_any_request(start, end):
    client, session, _ = finnhub({})
    with pytest.raises((ValueError, TypeError)):
        client.company_news("NVDA", start, end)
    assert session.calls == []


def test_company_news_rejects_bad_symbol_before_any_request():
    client, session, _ = finnhub({})
    with pytest.raises(InvalidTicker):
        client.company_news("NVDA&from=x", "2026-04-27", "2026-08-26")
    assert session.calls == []


def test_company_news_is_cached_for_a_day_without_the_token(tmp_path):
    clock = Clock()
    client, session, _ = finnhub({NEWS_URL: FakeResponse(200, NEWS)}, tmp_path, clock)
    client.company_news("NVDA", "2026-04-27", "2026-08-26")
    clock.now += 24 * HOUR - 1
    assert len(client.company_news("NVDA", "2026-04-27", "2026-08-26")["articles"]) == 2 and len(session.calls) == 1
    clock.now += 2
    client.company_news("NVDA", "2026-04-27", "2026-08-26")
    assert len(session.calls) == 2
    (path,) = sorted((tmp_path / "cache").iterdir())
    assert path.name == hashlib.sha256(NEWS_URL.encode()).hexdigest() + ".json"
    assert KEY not in path.read_text(encoding="utf-8")


def test_company_news_failure_raises_and_stale_copy_serves_transient_failures(tmp_path):
    client, _, _ = finnhub({NEWS_URL: FakeResponse(403)})
    with pytest.raises(PriceError) as caught:
        client.company_news("NVDA", "2026-04-27", "2026-08-26")
    assert caught.value.status == 403
    clock = Clock()
    cached, session, _ = finnhub({NEWS_URL: [FakeResponse(200, NEWS), FakeResponse(503)]}, tmp_path, clock)
    cached.company_news("NVDA", "2026-04-27", "2026-08-26")
    clock.now += 25 * HOUR
    assert len(cached.company_news("NVDA", "2026-04-27", "2026-08-26")["articles"]) == 2


def test_one_huge_number_never_poisons_the_cached_answer(tmp_path):
    """Review finding: a huge integer raised OverflowError after the answer was cached, hiding the news for a day."""
    body = b'[{"id":1,"headline":"Bad","datetime":1' + b"0" * 400 + b'},{"id":2,"headline":"Good","datetime":1787947200}]'
    client, session, _ = finnhub({NEWS_URL: FakeResponse(200, json.loads(body), content=body)}, tmp_path)
    for _ in range(2):
        assert [a["headline"] for a in client.company_news("NVDA", "2026-04-27", "2026-08-26")["articles"]] == ["Good"]
    assert len(session.calls) == 1


def test_huge_numbers_in_quote_and_metrics_are_none():
    client, _, _ = finnhub({QUOTE_URL: FakeResponse(200, {**QUOTE, "pc": 10 ** 400}),
                            METRIC_URL: FakeResponse(200, {"metric": {"peTTM": 10 ** 400}})})
    assert client.quote("NVDA")["previous_close"] is None and client.metrics("NVDA")["pe_ttm"] is None


# ---- the newest quarter in Finnhub's numbers, and the earnings calendar ----

SERIES = {"quarterly": {"eps": [
    {"period": "2026-07-26", "v": 2.4578}, {"period": "2026-10-25", "v": 2.6994}, {"period": "2026-04-26", "v": 2.3911},
]}}
CALENDAR_URL = finnhub_url("/calendar/earnings", symbol="NVDA", to="2026-11-20", **{"from": "2026-11-14"})
CALENDAR_BODY = {"earningsCalendar": [
    {"symbol": "NVDA", "date": "2026-11-17", "hour": "amc", "quarter": 3, "year": 2027, "epsEstimate": 2.5252,
     "epsActual": 2.68, "revenueEstimate": 111294878734, "revenueActual": 115844000000},
]}


def test_metrics_latest_quarter_is_the_newest_period_whatever_the_order():
    client, _, _ = finnhub({METRIC_URL: FakeResponse(200, {**METRIC, "series": SERIES})})
    assert client.metrics("NVDA")["latest_quarter"] == {"period": "2026-10-25", "eps": 2.6994}


@pytest.mark.parametrize("series", [
    None, {}, [], "x", {"quarterly": None}, {"quarterly": {}}, {"quarterly": {"eps": None}},
    {"quarterly": {"eps": "x"}}, {"quarterly": {"eps": [None, 5, "x", {}]}},
    {"quarterly": {"eps": [{"period": "2026-10-25"}, {"v": 2.7}, {"period": "25.10.2026", "v": 2.7},
                           {"period": "2026-10-25", "v": "2.7"}, {"period": "2026-10-25", "v": float("nan")},
                           {"period": "2026-10-25", "v": True}, {"period": 20261025, "v": 2.7}]}},
])
def test_metrics_latest_quarter_is_none_for_missing_or_bad_series(series):
    client, _, _ = finnhub({METRIC_URL: FakeResponse(200, {**METRIC, "series": series})})
    assert client.metrics("NVDA")["latest_quarter"] is None


def test_earnings_calendar_request_and_fields():
    client, session, _ = finnhub({CALENDAR_URL: FakeResponse(200, CALENDAR_BODY)})
    result = client.earnings_calendar("nvda", "2026-11-14", "2026-11-20")
    (url, kwargs), = session.calls
    assert url == CALENDAR_URL and KEY not in url and kwargs["headers"]["X-Finnhub-Token"] == KEY
    assert result == {"entries": [{"date": "2026-11-17", "revenue": 115844000000.0, "eps": 2.68}],
                      "fetched_at": 1_800_000_000.0}


@pytest.mark.parametrize("body", [None, [], {}, "x", {"earningsCalendar": None}, {"earningsCalendar": "x"},
                                  {"earningsCalendar": [None, 5, {}, {"date": "17.11.2026"}, {"date": None}]}])
def test_earnings_calendar_wrong_shape_is_empty(body):
    client, _, _ = finnhub({CALENDAR_URL: FakeResponse(200, body if body is not None else {})})
    assert client.earnings_calendar("NVDA", "2026-11-14", "2026-11-20")["entries"] == []


def test_earnings_calendar_newest_first_and_bad_numbers_are_none():
    body = {"earningsCalendar": [
        {"date": "2026-08-26", "revenueActual": 96_221_000_000, "epsActual": 2.46},
        {"date": "2026-11-17", "revenueActual": "115844000000", "epsActual": None},
        {"date": "2026-11-18", "revenueActual": 10 ** 400, "epsActual": float("nan")},
    ]}
    client, _, _ = finnhub({CALENDAR_URL: FakeResponse(200, body)})
    assert client.earnings_calendar("NVDA", "2026-11-14", "2026-11-20")["entries"] == [
        {"date": "2026-11-18", "revenue": None, "eps": None}, {"date": "2026-11-17", "revenue": None, "eps": None},
        {"date": "2026-08-26", "revenue": 96_221_000_000.0, "eps": 2.46}]


@pytest.mark.parametrize("start, end", [("2026-11-20", "2026-11-14"), ("14.11.2026", "2026-11-20"),
                                        ("2026-11-14&x=1", "2026-11-20"), (None, "2026-11-20")])
def test_earnings_calendar_rejects_bad_dates_before_any_request(start, end):
    client, session, _ = finnhub({})
    with pytest.raises((ValueError, TypeError)):
        client.earnings_calendar("NVDA", start, end)
    assert session.calls == []


def test_earnings_calendar_is_cached_for_a_day(tmp_path):
    clock = Clock()
    client, session, _ = finnhub({CALENDAR_URL: FakeResponse(200, CALENDAR_BODY)}, tmp_path, clock)
    client.earnings_calendar("NVDA", "2026-11-14", "2026-11-20")
    clock.now += 24 * HOUR - 1
    client.earnings_calendar("NVDA", "2026-11-14", "2026-11-20")
    assert len(session.calls) == 1
    clock.now += 2
    client.earnings_calendar("NVDA", "2026-11-14", "2026-11-20")
    assert len(session.calls) == 2
