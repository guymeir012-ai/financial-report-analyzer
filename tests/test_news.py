"""News of the report's period: the dates, the link rule, untrusted text, and the list as received."""
from datetime import date, datetime, timezone

import pytest

from backend import news
from backend.news import (
    build_news, calls_for_action, clean_text, mixes_scripts, news_period, plain_text, prepare_articles,
    quarter_start, safe_news_url, unavailable_news,
)
from backend.prices import PriceError
from backend.views import NEWS_OPEN_COUNT, build_news_view
from tests.conftest import StubFinnhub
from tests.test_pages import FORBIDDEN_WORDS

FILING = {"form": "10-Q", "report_date": "2026-07-26", "filing_date": "2026-08-26"}
START, END = "2026-04-27", "2026-08-26"


def ts(day: str, hour: int = 12, minute: int = 0) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour:02d}:{minute:02d}:00+00:00").timestamp())


def article(ident=1, headline="NVIDIA Announces Financial Results", source="Yahoo",
            url="https://finance.yahoo.com/news/nvidia-results.html", day="2026-08-26", hour=20, **extra):
    return {"id": ident, "headline": headline, "source": source, "url": url, "timestamp": ts(day, hour), **extra}


# ---- the period ----

@pytest.mark.parametrize("end, start", [
    ("2026-06-30", "2026-04-01"),   # calendar quarter
    ("2026-03-31", "2026-01-01"),
    ("2026-12-31", "2026-10-01"),
    ("2026-05-31", "2026-03-01"),   # month end, shifted fiscal year
    ("2026-02-28", "2025-12-01"),   # crosses the year
    ("2024-02-29", "2023-12-01"),   # leap day
    ("2026-07-26", "2026-04-27"),   # 52/53-week calendar (NVDA)
    ("2026-01-25", "2025-10-26"),
    ("2026-05-30", "2026-03-01"),   # 30.02 does not exist
])
def test_quarter_start(end, start):
    assert quarter_start(date.fromisoformat(end)).isoformat() == start


def test_period_runs_from_quarter_start_to_filing_day():
    assert news_period(FILING) == (START, END)
    annual = {"form": "10-K", "report_date": "2026-01-25", "filing_date": "2026-02-25"}
    assert news_period(annual) == ("2025-10-26", "2026-02-25")     # the last quarter, not the whole year


@pytest.mark.parametrize("filing_date", [None, "", "not-a-date", "2026-07-01", 20260826])
def test_period_without_a_usable_filing_date_ends_with_the_report(filing_date):
    assert news_period({"report_date": "2026-07-26", "filing_date": filing_date}) == (START, "2026-07-26")


@pytest.mark.parametrize("report_date", [None, "", "2026-13-01", "26.07.2026", 20260726, "2026-07-26T00:00",
                                         "2026-W30-7", "٢٠٢٦-٠٧-٢٦"])
def test_no_period_without_a_report_date(report_date):
    assert news_period({"report_date": report_date, "filing_date": "2026-08-26"}) is None


# ---- links ----

@pytest.mark.parametrize("url, host", [
    ("https://finance.yahoo.com/news/nvidia-results.html", "finance.yahoo.com"),
    ("https://finnhub.io/api/news?id=4f5a9c1b2d&x=1", "finnhub.io"),
    ("https://www.sec.gov/Archives/edgar/data/1045810/x.htm", "www.sec.gov"),
    ("https://WWW.Reuters.com/markets/", "www.reuters.com"),
    ("https://example.co.uk/a%20b?q=%22x%22#part", "example.co.uk"),
])
def test_ordinary_https_links_are_allowed(url, host):
    assert safe_news_url(url) == (url, host)


@pytest.mark.parametrize("url", [
    None, 5, "", " ", "finance.yahoo.com/news", "//evil.example/x",
    "http://finance.yahoo.com/news",                    # not https
    "HTTPS://finance.yahoo.com/news",                   # only the plain lowercase scheme
    "javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,<script>alert(1)</script>",
    "vbscript:msgbox(1)", "file:///etc/passwd", "ftp://example.com/x", "mailto:a@example.com",
    "https://user@example.com/", "https://user:pass@example.com/",
    "https://finance.yahoo.com@evil.example/",          # looks like yahoo, is evil.example
    "https://example.com:8443/x", "https://example.com:/x",
    "https://127.0.0.1/x", "https://2130706433/x", "https://[::1]/x", "https://localhost/x",
    "https://example/x", "https://.example.com/x", "https://example..com/x", "https://example.com./x",
    "https://-example.com/x", "https://exa_mple.com/x",
    "https://xn--80ak6aa92e.com/",                      # punycode look-alike of apple.com
    "https://аррӏе.com/",                               # the same in Cyrillic letters
    "https://example.com/a b", "https://example.com/\tx", "https://example.com/\nx",
    "https://example.com/\x00x", "https://example.com/\x7fx", "https://example.com/\u202ex",
    "https://example.com\\@evil.example/", "https://example.com/\"onmouseover=\"alert(1)",
    "https://example.com/'x", "https://example.com/<script>", "https://example.com/x>y",
    "https://example.com/`x`", "https:/example.com/x", "https:example.com",
    "https://example.com/" + "a" * 2000,
])
def test_anything_else_is_not_a_link(url):
    assert safe_news_url(url) is None


@pytest.mark.parametrize("word", FORBIDDEN_WORDS)
def test_a_link_holding_a_guard_word_is_not_rendered(word):
    assert safe_news_url(f"https://example.com/news/{word}-now") is None


def test_a_lowercase_slug_keeps_its_link():
    url = "https://example.com/news/should-you-buy-or-sell-nvidia"
    assert safe_news_url(url) == (url, "example.com")


# ---- text ----

def test_clean_text_is_one_plain_line():
    assert clean_text("  NVIDIA\n\tAnnounces \x00 Results\u200b ", 300) == "NVIDIA Announces Results"
    assert clean_text("AT&amp;T &#38; Verizon&#39;s deal", 300) == "AT&T & Verizon's deal"
    assert clean_text("NVI\u200bDIA\u00ad Corp", 300) == "NVIDIA Corp"      # zero-width characters vanish
    assert clean_text("evil\u202egnp.exe", 300) == "evilgnp.exe"        # no direction override survives
    assert clean_text("a\u2066b\u2069c\ufeff\u061c", 300) == "abc"
    assert clean_text(None, 300) == "" and clean_text(7, 300) == "" and clean_text(["x"], 300) == ""


def test_clean_text_is_cut_with_an_ellipsis():
    cut = clean_text("x" * 500, 300)
    assert len(cut) == 300 and cut.endswith("…")
    assert clean_text("x" * 300, 300) == "x" * 300


@pytest.mark.parametrize("headline", [
    "3 Stocks to Buy Now", "Time to Sell Nvidia?", "STRONG BUY: Nvidia", "should you buy nvidia stock",
    "Insiders sell shares", "Nvidia Announces $50B Buyback", "Tech Selloff Deepens", "Best Buy Reports Results",
    "המלצה חדשה על המניה", "קנייה חזקה", "מכירה של מניות",
    "Is it a B&#117;y?", "Time to B\u200buy",                            # entity and zero-width tricks
])
def test_headlines_that_call_for_action(headline):
    assert calls_for_action(clean_text(headline, 300))
    (item,) = prepare_articles([article(headline=headline)], START, END)
    assert item["headline"] is None and item["headline_hidden"] is True
    assert item["url"] and item["source"] == "Yahoo"                    # the article itself stays


@pytest.mark.parametrize("headline", [
    "NVIDIA Announces Financial Results", "Nvidia sells record number of chips", "Chip buyers return",
    "Nvidia announces share buyback", "Bestselling GPU of the quarter", "Analysts raise price target",
])
def test_ordinary_headlines_are_shown(headline):
    (item,) = prepare_articles([article(headline=headline)], START, END)
    assert item["headline"] == headline and item["headline_hidden"] is False


def test_guard_words_match_the_page_tests():
    assert set(FORBIDDEN_WORDS) <= set(news.RECOMMENDATION_WORDS)


# ---- the list ----

def test_articles_are_newest_first_and_keep_the_provider_fields():
    raw = [article(1, "Older", day="2026-05-01"), article(2, "Newest", day="2026-08-26"),
           article(3, "Middle", day="2026-07-01")]
    items = prepare_articles(raw, START, END)
    assert [a["headline"] for a in items] == ["Newest", "Middle", "Older"]
    assert items[0] == {
        "headline": "Newest", "headline_hidden": False, "source": "Yahoo",
        "published": "2026-08-26T20:00:00+00:00",
        "url": "https://finance.yahoo.com/news/nvidia-results.html", "host": "finance.yahoo.com",
    }


def test_nothing_is_ranked_or_dropped_for_importance():
    raw = [article(i, f"Headline {i}", day="2026-06-01", hour=i % 24) for i in range(1, 61)]
    assert len(prepare_articles(raw, START, END)) == 60


def test_only_exact_duplicates_are_listed_once():
    raw = [article(7, "Same"), article(7, "Same"), article(8, "Same"), article(None, "No id"), article(None, "No id"),
           article(7, "Another story under the same id")]
    assert sorted(a["headline"] for a in prepare_articles(raw, START, END)) == [
        "Another story under the same id", "No id", "Same", "Same"]


@pytest.mark.parametrize("day, hour, kept", [
    ("2026-04-27", 12, True), ("2026-04-26", 12, False),
    ("2026-04-26", 20, False), ("2026-04-26", 21, True),      # 21:00 UTC is midnight in Israel (summer time)
    ("2026-08-26", 12, True), ("2026-08-26", 20, True), ("2026-08-26", 21, False),
    ("2026-08-27", 12, False), ("2025-08-26", 12, False), ("2027-01-01", 12, False),
])
def test_only_articles_published_inside_the_period_in_israel_time(day, hour, kept):
    """The rows show Israel time, so no row can carry a date outside the period the section states."""
    assert bool(prepare_articles([article(day=day, hour=hour)], START, END)) is kept


@pytest.mark.parametrize("item", [
    None, "text", 5, [], {}, {"headline": "No time"}, {"headline": "Bad time", "timestamp": "yesterday"},
    {"headline": "Bool time", "timestamp": True}, {"headline": "Huge", "timestamp": 10 ** 20},
    {"headline": "NaN", "timestamp": float("nan")}, {"headline": "Inf", "timestamp": float("inf")},
    {"headline": "", "timestamp": ts("2026-08-01")}, {"headline": "   \n", "timestamp": ts("2026-08-01")},
    {"headline": None, "timestamp": ts("2026-08-01")}, {"headline": ["x"], "timestamp": ts("2026-08-01")},
])
def test_malformed_items_are_skipped(item):
    assert prepare_articles([item], START, END) == []


@pytest.mark.parametrize("raw", [None, "text", 5, {}, {"articles": []}])
def test_wrong_shape_is_an_empty_list(raw):
    assert prepare_articles(raw, START, END) == []


def test_an_unsafe_link_leaves_the_article_without_a_link():
    (item,) = prepare_articles([article(url="javascript:alert(1)")], START, END)
    assert item["headline"] == "NVIDIA Announces Financial Results" and item["url"] is None and item["host"] is None


def test_a_source_that_calls_for_action_is_blank():
    (item,) = prepare_articles([article(source="Buy Sell Daily")], START, END)
    assert item["source"] == "" and item["headline"]


def test_long_text_is_cut():
    (item,) = prepare_articles([article(headline="H" * 1000, source="S" * 500)], START, END)
    assert len(item["headline"]) == news.MAX_HEADLINE and len(item["source"]) == news.MAX_SOURCE


# ---- build_news ----

def test_build_news_asks_for_the_period_and_reports_what_arrived():
    fh = StubFinnhub(news=[article(1, "A", day="2026-08-01"), article(2, "B", day="2026-08-20")])
    result = build_news("NVDA", FILING, fh)
    assert fh.calls == [("company_news", "NVDA", START, END)]
    assert result["status"] == "ok" and result["received"] == 2
    assert result["period"] == {"start": START, "end": END}
    assert (result["provider"], result["endpoint"]) == ("Finnhub", "company-news")
    assert result["fetched_at"] == "2027-01-15T08:00:00+00:00"
    assert [a["headline"] for a in result["articles"]] == ["B", "A"]
    assert (result["first"], result["last"]) == ("2026-08-01T20:00:00+00:00", "2026-08-20T20:00:00+00:00")


def test_build_news_without_a_key_is_unavailable():
    result = build_news("NVDA", FILING, None)
    assert (result["status"], result["status_he"]) == ("unavailable", "לא זמין כרגע")
    assert result["articles"] == [] and result["period"] == {"start": START, "end": END}


@pytest.mark.parametrize("status", [None, 401, 403, 429, 500, 503])
def test_build_news_provider_failure_is_unavailable(status, caplog):
    result = build_news("NVDA", FILING, StubFinnhub(news_error=PriceError(status=status)))
    assert result["status"] == "unavailable" and result["articles"] == []
    assert "news unavailable" in caplog.text


def test_build_news_with_nothing_for_the_period_is_empty():
    result = build_news("NVDA", FILING, StubFinnhub(news=[]))
    assert (result["status"], result["status_he"]) == ("empty", "לא התקבלו כתבות לתקופה הזו.")
    out_of_range = build_news("NVDA", FILING, StubFinnhub(news=[article(day="2024-01-01")]))
    assert out_of_range["status"] == "empty"


def test_build_news_without_a_report_date_never_calls_the_provider():
    fh = StubFinnhub(news=[article()])
    assert build_news("NVDA", {"report_date": None}, fh)["status"] == "unavailable" and fh.calls == []


def test_build_news_caps_the_list_and_says_how_many_arrived():
    raw = [article(i, f"Headline {i}", day="2026-06-01", hour=i % 24) for i in range(1, news.MAX_ARTICLES + 51)]
    result = build_news("NVDA", FILING, StubFinnhub(news=raw))
    assert len(result["articles"]) == news.MAX_ARTICLES and result["received"] == news.MAX_ARTICLES + 50


def test_the_dates_of_a_capped_list_describe_everything_that_arrived():
    raw = [article(i, f"June {i}", day="2026-06-01", hour=10) for i in range(1, 251)]
    raw += [article(1000 + i, f"May {i}", day="2026-05-01", hour=10) for i in range(30)]
    result = build_news("NVDA", FILING, StubFinnhub(news=raw))
    assert result["received"] == 280 and all(a["headline"].startswith("June") for a in result["articles"])
    view = build_news_view(result)
    assert (view["shown"], view["received"]) == (250, 280)
    assert (view["first"], view["last"]) == ("01.05.2026", "01.06.2026")     # not only the 250 shown


def test_unexpected_errors_are_left_to_the_caller():
    with pytest.raises(RuntimeError):
        build_news("NVDA", FILING, StubFinnhub(news_error=RuntimeError("boom")))


def test_unavailable_news_block():
    assert unavailable_news()["status"] == "unavailable" and unavailable_news()["period"] is None
    assert unavailable_news(FILING)["period"] == {"start": START, "end": END}


# ---- the view model ----

def test_view_formats_dates_in_israel_time_and_splits_the_list():
    raw = [article(i, f"Headline {i}", day="2026-06-01", hour=i % 24) for i in range(1, 31)]
    raw.append(article(99, "Results", day="2026-08-26", hour=20))
    view = build_news_view(build_news("NVDA", FILING, StubFinnhub(news=raw)))
    assert view["status"] == "ok" and view["period"] == {"start": "27.04.2026", "end": "26.08.2026"}
    assert len(view["top"]) == NEWS_OPEN_COUNT and len(view["more"]) == 31 - NEWS_OPEN_COUNT
    assert (view["received"], view["shown"]) == (31, 31)
    assert (view["first"], view["last"]) == ("01.06.2026", "26.08.2026")
    late = build_news_view(build_news("NVDA", FILING, StubFinnhub(news=[article(day="2026-06-15", hour=22)])))
    assert late["top"][0]["time"] == "16.06.2026 01:00" and late["first"] == late["last"] == "16.06.2026"
    assert view["top"][0] == {
        "headline": "Results", "hidden": False, "source": "Yahoo", "time": "26.08.2026 23:00",
        "url": "https://finance.yahoo.com/news/nvidia-results.html", "host": "finance.yahoo.com",
    }
    assert view["fetched_at"] == "15.01.2027 10:00" and view["any_hidden"] is False


def test_view_marks_withheld_headlines():
    view = build_news_view(build_news("NVDA", FILING, StubFinnhub(news=[article(headline="Time to Buy")])))
    assert view["any_hidden"] is True and view["top"][0]["hidden"] is True and view["top"][0]["headline"] is None


@pytest.mark.parametrize("result", [None, {}, {"status": "unavailable"}, {"status": "ok", "articles": []}])
def test_view_of_nothing_is_unavailable(result):
    view = build_news_view(result)
    assert (view["status"], view["status_he"]) == ("unavailable", "לא זמין כרגע")
    assert view["top"] == [] and view["more"] == []


def test_view_of_an_empty_period():
    view = build_news_view(build_news("NVDA", FILING, StubFinnhub(news=[])))
    assert view["status"] == "empty" and view["status_he"] == "לא התקבלו כתבות לתקופה הזו." and view["top"] == []


# ---- findings of the security review ----

@pytest.mark.parametrize("headline", ["Nvidia rallies \ud83d", "\udc00 Nvidia rallies", "Nvidia \ud83d\ud83d rallies"])
def test_a_lone_surrogate_never_reaches_the_page(headline):
    """A lone surrogate cannot be encoded as UTF-8; left in, one headline took the whole page down."""
    assert plain_text(headline) == "Nvidia rallies"
    (item,) = prepare_articles([article(headline=headline, source="Yahoo \udc00")], START, END)
    (item["headline"] + item["source"]).encode("utf-8")
    assert item["source"] == "Yahoo"


@pytest.mark.parametrize("headline", [
    "B\u034fuy Nvidia now",            # combining grapheme joiner
    "B\ufe0fuy Nvidia now",            # variation selector
    "B\U000e0020uy Nvidia now",        # tag character
    "B\u180euy Nvidia now",            # Mongolian vowel separator
    "B&#x34f;uy Nvidia now",            # the same through an entity
    "\uff22\uff55\uff59 Nvidia now",   # fullwidth letters
    "\u0412uy Nvidia now",             # Cyrillic B with Latin uy
    "S\u0435ll Nvidia now",            # Cyrillic e inside Latin
    "\u0392\u03c5\u0443 Nvidia now",   # Greek and Cyrillic look-alikes, no Latin letter at all
    "Nvidia: buy_now says analyst",    # an underscore is not part of the word
    "BUY-NOW: Nvidia", "Time to sell.", "buy/sell signals",
    "\u05e7\u05e0\u05d9\u05d9\u05b8\u05d4 \u05d7\u05d6\u05e7\u05d4",   # Hebrew guard word with a vowel point inside
])
def test_disguised_words_are_still_recognized(headline):
    (item,) = prepare_articles([article(headline=headline)], START, END)
    assert item["headline"] is None and item["headline_hidden"] is True


def test_the_whole_headline_is_checked_before_it_is_cut():
    (item,) = prepare_articles([article(headline="x" * 297 + " Buy")], START, END)
    assert item["headline_hidden"] is True and item["headline"] is None
    (item,) = prepare_articles([article(headline="word " * 900 + "Sell")], START, END)
    assert item["headline_hidden"] is True


@pytest.mark.parametrize("text, mixed", [
    ("NVIDIA Announces Results", False), ("AT&T and Verizon", False), ("Caf\u00e9 chain grows", False),
    ("Nvidia \u05d5\u05d0\u05d9\u05e0\u05d8\u05dc", False),      # two alphabets, each in its own word
    ("\u0412uy", True), ("N\u03bdidia", True), ("", False), ("2026 Q2 10-Q", False),
    ("\u05d4-Nvidia", False),                                    # a Hebrew prefix joined by a hyphen
])
def test_mixes_scripts(text, mixed):
    assert mixes_scripts(text) is mixed


def test_known_limit_other_phrasings_are_not_recognized():
    """Recorded in spec.md: the check knows the words, not the meaning."""
    for headline in ("Why I am buying Nvidia stock", "Analyst buys more", "Insiders sold shares"):
        (item,) = prepare_articles([article(headline=headline)], START, END)
        assert item["headline"] == headline


# ---- the provider's own limit (measured live: about 250 articles per request, newest first) ----

@pytest.mark.parametrize("count, capped", [(1, False), (239, False), (240, True), (249, True), (300, True)])
def test_a_full_answer_is_marked_as_capped_by_the_provider(count, capped):
    raw = [article(i, f"Headline {i}", day="2026-08-20", hour=i % 24) for i in range(1, count + 1)]
    result = build_news("NVDA", FILING, StubFinnhub(news=raw))
    assert result["provider_capped"] is capped and build_news_view(result)["capped"] is capped


def test_capped_is_judged_on_what_the_provider_sent_not_on_what_is_shown():
    raw = [article(i, f"Outside {i}", day="2024-01-01") for i in range(1, 246)]      # all outside the period
    result = build_news("NVDA", FILING, StubFinnhub(news=raw))
    assert (result["status"], result["provider_capped"]) == ("empty", True)
    assert build_news("NVDA", FILING, None)["provider_capped"] is False
    assert build_news_view(None)["capped"] is False


def test_everything_the_provider_can_send_in_one_answer_is_shown():
    assert news.MAX_ARTICLES >= 250 > news.PROVIDER_FULL_ANSWER
