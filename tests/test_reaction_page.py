"""The "market reaction" block on the summary page: what it shows, what it never shows, and how it is stored.

The company is the NVDA fixture with a results announcement added on 25.8.2026 after the close; the
prices are made up for these tests (round numbers, every weekday a trading day), so each figure on
the page can be checked by hand. The real recorded quarters are in test_reaction.py.
"""
import copy
import json
import logging
import re
from datetime import date, timedelta

import pytest

from backend import reaction as reaction_module
from backend.accounts import pack_snapshot, unpack_snapshot
from backend.app import create_app
from backend.prices import PriceError
from backend.reaction import build_reaction
from backend.views import build_reaction_view, clean_reaction_view, format_move
from tests.conftest import (
    CLOSES, LATEST_ACCN, PEER_METRICS, QUOTE, StubFinnhub, StubSupabase, StubTiingo, TEST_SECRET,
)
from tests.test_accounts import BrowserClient, main_of, saved_page, sign_up
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, make_client, text_of
from tests.test_reaction import CASES, reaction_of

ANNOUNCED = {"form": "8-K", "filingDate": "2026-08-25", "reportDate": "2026-08-25", "items": "2.02,9.01",
             "accessionNumber": "0001045810-26-000070", "primaryDocument": "nvda-20260825.htm",
             "acceptanceDateTime": "2026-08-25T20:20:00.000Z"}
REPORT_ACCEPTED = "2026-08-26T20:31:00.000Z"       # the 10-Q of the fixture, filed on 26.8.2026


def weekdays(start: date, end: date):
    day = start
    while day <= end:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


def bars(reaction_close=180.0, until="2026-08-28", split=None):
    """160 until 25.5.2026, then 220, one close of 250 on 10.6, 210 from 27.7, 200 on 25.8, then the reaction."""
    rows = []
    for day in weekdays(date(2025, 8, 1), date.fromisoformat(until)):
        iso = day.isoformat()
        close = 160.0 if iso <= "2026-05-25" else 220.0 if iso <= "2026-07-24" else 210.0
        close = {"2026-06-10": 250.0, "2026-08-25": 200.0, "2026-08-26": reaction_close}.get(iso, close)
        if iso > "2026-08-26":
            close = reaction_close + 5
        factor = 1.0
        if split and iso < split[0]:
            close *= split[1]             # the unadjusted price before a split is that many times higher
        elif split and iso == split[0]:
            factor = split[1]
        rows.append((iso, close, factor))
    return rows


class Tiingo(StubTiingo):
    def __init__(self, rows=None, error=None):
        super().__init__(CLOSES)
        self._rows, self.bars_error, self.bar_calls = bars() if rows is None else rows, error, []

    def daily_bars(self, symbol, start, end=None, max_age=None):
        self.bar_calls.append((symbol, start, end, max_age))
        if self.bars_error:
            raise self.bars_error
        return {"bars": list(self._rows), "fetched_at": 1_800_000_000.0}


class Finnhub(StubFinnhub):
    def __init__(self, times=(), **kwargs):
        super().__init__(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=PEER_METRICS, **kwargs)
        self._times = list(times)

    def earnings_times(self, symbol, start, end):
        return {"entries": [dict(t) for t in self._times], "fetched_at": 1_800_000_000.0}


def submissions_with(nvda_submissions, *rows, report_accepted=REPORT_ACCEPTED):
    """The fixture's filings with acceptance times, and extra filings on top."""
    out = copy.deepcopy(nvda_submissions)
    recent = out["filings"]["recent"]
    count = len(recent["form"])
    recent["items"] = [""] * count
    recent["acceptanceDateTime"] = [report_accepted if a == LATEST_ACCN else "" for a in recent["accessionNumber"]]
    for n, row in enumerate(rows):
        for column in recent:
            recent[column].insert(n, row.get(column, ""))
    return out


def app_of(nvda_submissions, nvda_facts, rows=(ANNOUNCED,), tiingo=None, finnhub=None, **kwargs):
    client = make_client(submissions_with(nvda_submissions, *rows), nvda_facts)
    return create_app(client, finnhub=finnhub or Finnhub(), tiingo=tiingo or Tiingo(), **kwargs)


def summary(nvda_submissions, nvda_facts, **kwargs):
    resp = app_of(nvda_submissions, nvda_facts, **kwargs).test_client().get("/summary/NVDA")
    assert resp.status_code == 200
    return text_of(resp)


def block(html: str) -> str:
    found = re.search(r'<section class="panel reaction".*?</section>', html, re.S)
    assert found, "the reaction block is not on the page"
    return found.group(0)


def plain(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html)).strip()


@pytest.fixture
def frozen_today(monkeypatch):
    """The reaction is measured as if today were well after the announcement."""
    real = reaction_module.build_reaction.__defaults__

    def set_today(day: date):
        monkeypatch.setattr(reaction_module.build_reaction, "__defaults__", (real[0], day))
    set_today(date(2026, 12, 17))
    return set_today


# ---------- what the block shows ----------

def test_the_reaction_is_stated_in_one_sentence_with_both_closes(nvda_submissions, nvda_facts, frozen_today):
    part = block(summary(nvda_submissions, nvda_facts))
    text = plain(part)
    assert 'data-status="ok"' in part and "תגובת השוק" in text
    assert "המניה ירדה 10.0% ביום המסחר הראשון אחרי הודעת התוצאות." in text
    assert "מ-200.00 דולר בסגירה של 25.08.2026 ל-180.00 דולר בסגירה של 26.08.2026." in text


def test_where_the_stock_came_from_before_the_announcement(nvda_submissions, nvda_facts, frozen_today):
    part = block(summary(nvda_submissions, nvda_facts))

    def window(key):
        return plain(re.search(rf'<li class="say-item" data-window="{key}">.*?</li>', part, re.S).group(0))

    assert "מאיפה היא הגיעה" in plain(part)
    assert window("month") == "בחודש שלפני מ-220.00 דולר ב-24.07.2026 ▼ 9.1%ירידה"       # 25.7.2026 was a Saturday
    assert window("quarter") == "בשלושת החודשים שלפני מ-160.00 דולר ב-25.05.2026 ▲ 25.0%עלייה"
    assert window("year") == "בשנה שלפני מ-160.00 דולר ב-25.08.2025 ▲ 25.0%עלייה"
    assert window("high") == "משיא הסגירה של השנה 250.00 דולר ב-10.06.2026 ▼ 20.0%ירידה"


def test_the_source_line_names_the_filing_its_time_and_the_price_provider(nvda_submissions, nvda_facts, frozen_today):
    part = block(summary(nvda_submissions, nvda_facts))
    source = re.search(r'<p class="react-source">.*?</p>', part, re.S).group(0)
    assert ("הודעת התוצאות התקבלה ב-SEC ב-25.08.2026 בשעה 16:20 שעון ניו יורק, אחרי סגירת המסחר. "
            "יום התגובה נקבע לפי SEC בלבד. מחירי הסגירה הם של Tiingo.") in plain(source)
    assert ('href="https://www.sec.gov/Archives/edgar/data/1045810/000104581026000070/nvda-20260825.htm" '
            'target="_blank" rel="noopener noreferrer"') in source
    assert "פיצול" not in source


def test_the_chart_is_a_line_that_ends_on_the_reaction_day(nvda_submissions, nvda_facts, frozen_today):
    part = block(summary(nvda_submissions, nvda_facts))
    chart = re.search(r'<svg class="react-chart".*?</svg>', part, re.S).group(0)
    points = re.search(r'<polyline class="price-line" points="([^"]+)"', chart).group(1).split(" ")
    assert len(points) == len([b for b in bars() if "2025-08-25" <= b[0] <= "2026-08-26"])
    xs, ys = zip(*[(float(x), float(y)) for x, y in (p.split(",") for p in points)])
    assert list(xs) == sorted(xs) and 0 <= min(xs) and max(xs) <= 640 and 0 <= min(ys) and max(ys) <= 210
    now = re.search(r'<circle class="dot-now" cx="([^"]+)" cy="([^"]+)"', chart).groups()
    assert (float(now[0]), float(now[1])) == (xs[-1], ys[-1])
    assert min(xs) == 70.0                                                      # the prices stand left of the line
    assert re.findall(r'<text class="col-label"[^>]*>([^<]+)</text>', chart) == ["25.08.2025", "26.08.2026"]
    # the scale: the highest and the lowest close of the line, so the height of the picture can be read
    assert re.findall(r'<text class="col-label price-label"[^>]*>([^<]+)</text>', chart) == ["250.00", "160.00"]
    assert 'role="img"' in chart and 'aria-label="מחיר הסגירה עד יום התגובה, בדולרים"' in chart


def test_the_block_comes_before_the_conclusions_and_the_report(nvda_submissions, nvda_facts, frozen_today):
    html = summary(nvda_submissions, nvda_facts)
    order = [html.index(f'<section class="panel {name}') for name in ("summary-head", "reaction", "conclusions", "reading")]
    assert order == sorted(order)


def test_a_rise_and_an_unchanged_close_read_as_what_they_are(nvda_submissions, nvda_facts, frozen_today):
    up = plain(block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(bars(reaction_close=249.0)))))
    assert "המניה עלתה 24.5% ביום המסחר הראשון אחרי הודעת התוצאות." in up
    flat = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(bars(reaction_close=200.0))))
    assert "המניה נסגרה בלי שינוי ביום המסחר הראשון אחרי הודעת התוצאות." in plain(flat)
    assert "0.0%" not in re.search(r'<p class="say-lead">.*?</p>', flat, re.S).group(0)


def test_an_announcement_before_the_open_is_measured_on_its_own_day(nvda_submissions, nvda_facts, frozen_today):
    morning = dict(ANNOUNCED, acceptanceDateTime="2026-08-25T11:05:00.000Z")       # 07:05 in New York
    text = plain(block(summary(nvda_submissions, nvda_facts, rows=(morning,))))
    assert "ביום הודעת התוצאות." in text and "ביום המסחר הראשון" not in text
    assert "מ-210.00 דולר בסגירה של 24.08.2026 ל-200.00 דולר בסגירה של 25.08.2026." in text
    assert "בשעה 07:05 שעון ניו יורק, לפני פתיחת המסחר." in text


def test_without_a_separate_announcement_the_block_says_it_measures_from_the_report(nvda_submissions, nvda_facts, frozen_today):
    text = plain(block(summary(nvda_submissions, nvda_facts, rows=())))
    # the report was accepted on 26.8.2026 at 16:31 New York time: the first trading day after it is 27.8
    assert "ביום המסחר הראשון אחרי הגשת הדוח." in text
    assert ("לא נמצאה הודעת תוצאות שהוגשה לפני הדוח, ולכן התגובה נמדדת מהגשת הדוח. "
            "הדוח התקבל ב-SEC ב-26.08.2026 בשעה 16:31 שעון ניו יורק, אחרי סגירת המסחר.") in text
    assert "הדוח באתר SEC" in text


def test_a_split_in_the_year_is_adjusted_and_said(nvda_submissions, nvda_facts, frozen_today):
    text = plain(block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(bars(split=("2026-03-02", 10.0))))))
    assert "בשנה שלפני מ-160.00 דולר ב-25.08.2025 ▲ 25.0%" in text           # 1,600 on the old share count
    assert "מחירי הסגירה הם של Tiingo, והם מותאמים לפיצול מניות." in text


def test_a_short_history_says_from_when_there_are_prices(nvda_submissions, nvda_facts, frozen_today):
    short = [b for b in bars() if b[0] >= "2026-07-01"]
    part = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(short)))
    text = plain(part)
    assert "בחודש שלפני מ-220.00 דולר ב-24.07.2026" in text
    assert text.count("אין מחירים לפני 01.07.2026") == 2                       # three months and a year
    assert "משיא הסגירה מאז 01.07.2026 220.00 דולר" in text and "משיא הסגירה של השנה" not in text


# ---------- what it says when there is no number ----------

def test_a_reaction_day_that_has_not_closed_yet(nvda_submissions, nvda_facts, frozen_today):
    frozen_today(date(2026, 8, 25))
    tiingo = Tiingo(bars(until="2026-08-25"))
    part = block(summary(nvda_submissions, nvda_facts, tiingo=tiingo))
    assert 'data-status="waiting"' in part and "התגובה תוצג אחרי סגירת המסחר ב-26.08.2026." in plain(part)
    assert "%" not in plain(part) and "react-chart" not in part
    assert "הודעת התוצאות התקבלה ב-SEC ב-25.08.2026 בשעה 16:20" in plain(part)
    assert [c[3] for c in tiingo.bar_calls] == [None, 900]                      # asked again with a short cache


def test_missing_prices_around_the_day(nvda_submissions, nvda_facts, frozen_today):
    part = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(bars(until="2026-08-25"))))
    assert 'data-status="no_prices"' in part
    assert "חסרים מחירי סגירה סביב יום התגובה, ולכן התגובה לא מחושבת." in plain(part) and "%" not in plain(part)


@pytest.mark.parametrize("tiingo", [Tiingo(error=PriceError(status=503)), Tiingo(error=PriceError(status=401))])
def test_prices_unavailable(nvda_submissions, nvda_facts, frozen_today, tiingo):
    part = block(summary(nvda_submissions, nvda_facts, tiingo=tiingo))
    assert 'data-status="unavailable"' in part and "לא זמין כרגע" in plain(part) and "%" not in plain(part)


def test_without_a_price_key_the_block_is_unavailable_and_the_page_stands(nvda_submissions, nvda_facts, frozen_today):
    client = make_client(submissions_with(nvda_submissions, ANNOUNCED), nvda_facts)
    resp = create_app(client, finnhub=None, tiingo=None).test_client().get("/summary/NVDA")
    assert resp.status_code == 200 and 'data-status="unavailable"' in block(text_of(resp))


def test_a_calendar_that_puts_the_results_on_another_day_stops_the_number(nvda_submissions, nvda_facts, frozen_today):
    finnhub = Finnhub(times=[{"date": "2026-08-25", "hour": "bmo"}])
    part = block(summary(nvda_submissions, nvda_facts, finnhub=finnhub))
    text = plain(part)
    assert 'data-status="disputed"' in part
    assert "מועד הפרסום שונה בין SEC ל-Finnhub, ולכן התגובה לא מחושבת." in text
    assert "לפי Finnhub: 25.08.2026, לפני פתיחת המסחר." in text
    assert "הודעת התוצאות התקבלה ב-SEC ב-25.08.2026 בשעה 16:20 שעון ניו יורק, אחרי סגירת המסחר." in text
    assert "%" not in text and "react-chart" not in part and "ירדה" not in text


def test_a_calendar_that_agrees_is_named_and_changes_nothing_else(nvda_submissions, nvda_facts, frozen_today):
    finnhub = Finnhub(times=[{"date": "2026-08-25", "hour": "amc"}])
    confirmed, alone = block(summary(nvda_submissions, nvda_facts, finnhub=finnhub)), block(summary(nvda_submissions, nvda_facts))
    assert "יום התגובה תואם גם ללוח הדוחות של Finnhub." in plain(confirmed)
    assert "יום התגובה נקבע לפי SEC בלבד." in plain(alone)
    assert confirmed.replace("יום התגובה תואם גם ללוח הדוחות של Finnhub.", "יום התגובה נקבע לפי SEC בלבד.") == alone


def test_an_announcement_that_reached_sec_a_day_after_its_date_is_not_measured(nvda_submissions, nvda_facts, frozen_today):
    # dated 24.8, received on 25.8 after the close: when the results became public is not known from SEC
    late = dict(ANNOUNCED, reportDate="2026-08-24")
    part = block(summary(nvda_submissions, nvda_facts, rows=(late,)))
    text = plain(part)
    assert 'data-status="late"' in part
    assert "הודעת התוצאות מתוארכת ל-24.08.2026 והגיעה ל-SEC ב-25.08.2026, ולכן התגובה לא מחושבת." in text
    assert "%" not in text and "react-chart" not in part and "ירדה" not in text
    # the calendar provider settles it: results after the close of 24.8 are measured on 25.8
    confirmed = block(summary(nvda_submissions, nvda_facts, rows=(late,), finnhub=Finnhub(times=[{"date": "2026-08-24", "hour": "amc"}])))
    assert 'data-status="disputed"' in confirmed                     # SEC says 26.8, the calendar says 25.8


def test_a_second_announcement_of_the_same_results_is_named_and_the_first_is_measured(nvda_submissions, nvda_facts, frozen_today):
    second = dict(ANNOUNCED, filingDate="2026-09-02", reportDate="2026-09-02", items="2.02,8.01",
                  accessionNumber="0001045810-26-000079", acceptanceDateTime="2026-09-02T20:30:00.000Z")
    text = plain(block(summary(nvda_submissions, nvda_facts, rows=(second, ANNOUNCED))))
    assert "מ-200.00 דולר בסגירה של 25.08.2026 ל-180.00 דולר בסגירה של 26.08.2026." in text
    assert "הודעת תוצאות נוספת הוגשה ב-02.09.2026." in text


def test_a_report_that_reached_sec_before_the_announcement_is_the_event(nvda_submissions, nvda_facts, frozen_today):
    # the fixture's report was received on 26.8.2026 at 16:31; the announcement only on 27.8 after the close
    after_report = dict(ANNOUNCED, filingDate="2026-08-27", reportDate="2026-08-27", acceptanceDateTime="2026-08-27T20:20:00.000Z")
    text = plain(block(summary(nvda_submissions, nvda_facts, rows=(after_report,))))
    assert "ביום המסחר הראשון אחרי הגשת הדוח." in text
    assert "לא נמצאה הודעת תוצאות שהוגשה לפני הדוח, ולכן התגובה נמדדת מהגשת הדוח. הדוח התקבל ב-SEC ב-26.08.2026" in text
    assert "הודעת תוצאות נוספת הוגשה ב-27.08.2026." in text and "הדוח באתר SEC" in text


def test_several_other_announcements_are_listed_by_date(nvda_submissions, nvda_facts, frozen_today):
    def other(day, number):
        return dict(ANNOUNCED, filingDate=day, reportDate=day, accessionNumber=f"0001045810-26-0000{number}",
                    acceptanceDateTime=f"{day}T20:30:00.000Z")
    rows = (other("2026-09-10", 81), other("2026-09-02", 80), ANNOUNCED, other("2026-08-05", 60))
    text = plain(block(summary(nvda_submissions, nvda_facts, rows=rows)))
    assert "הודעות תוצאות נוספות הוגשו ב-05.08.2026, ב-02.09.2026 וב-10.09.2026." in text
    assert "מ-200.00 דולר בסגירה של 25.08.2026 ל-180.00 דולר בסגירה של 26.08.2026." in text


def test_a_filing_received_on_a_day_without_trading_says_so(nvda_submissions, nvda_facts, frozen_today):
    saturday = dict(ANNOUNCED, filingDate="2026-08-24", reportDate="2026-08-22", acceptanceDateTime="2026-08-22T15:00:00.000Z")
    weekend = dict(saturday, reportDate="2026-08-22")
    text = plain(block(summary(nvda_submissions, nvda_facts, rows=(weekend,))))
    assert "בשעה 11:00 שעון ניו יורק, ביום שאין בו מסחר." in text and "במהלך המסחר" not in text
    assert "מ-210.00 דולר בסגירה של 21.08.2026 ל-210.00 דולר בסגירה של 24.08.2026." in text
    assert "המניה נסגרה בלי שינוי ביום המסחר הראשון אחרי הודעת התוצאות." in text


def test_a_close_that_moved_a_little_is_never_called_unchanged(nvda_submissions, nvda_facts, frozen_today):
    part = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(bars(reaction_close=199.92))))
    assert "המניה ירדה 0.04% ביום המסחר הראשון" in plain(part) and "בלי שינוי" not in plain(part)


def test_one_missing_close_beside_the_reaction_day_stops_the_number(nvda_submissions, nvda_facts, frozen_today):
    for hole in ("2026-08-26", "2026-08-25"):
        part = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo([b for b in bars() if b[0] != hole])))
        assert 'data-status="no_prices"' in part and "%" not in plain(part), hole


def test_a_crash_in_the_reaction_never_breaks_the_page(nvda_submissions, nvda_facts, monkeypatch, caplog):
    from backend import app as app_module

    def boom(*args, **kwargs):
        raise RuntimeError("internal detail that must not leak")

    monkeypatch.setattr(app_module, "build_reaction", boom)
    with caplog.at_level(logging.ERROR):
        html = summary(nvda_submissions, nvda_facts)
    assert 'class="panel reaction"' not in html and "internal detail" not in html
    assert 'id="reading"' in html and 'id="conclusions"' in html
    assert any("Reaction failed" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("rows", [
    [], "junk", [("2026-08-25", 200.0, 1.0)], [("2026-08-25", "x", 1.0), ("2026-08-26", 180.0, 1.0)],
    [("2026-08-25", 200.0, 0.0), ("2026-08-26", 180.0, 1.0)], [None, None, None],
])
def test_strange_price_answers_never_break_the_page(nvda_submissions, nvda_facts, frozen_today, rows):
    html = summary(nvda_submissions, nvda_facts, tiingo=Tiingo(rows))
    assert 'id="reading"' in html and not any(leak in html for leak in LEAKS)
    found = re.search(r'<section class="panel reaction".*?</section>', html, re.S)
    assert found is None or 'data-status="ok"' not in found.group(0)


# ---------- what the block never shows ----------

STATES = {
    "fall": {}, "rise": {"tiingo": Tiingo(bars(reaction_close=249.0))}, "flat": {"tiingo": Tiingo(bars(reaction_close=200.0))},
    "report": {"rows": ()}, "unavailable": {"tiingo": Tiingo(error=PriceError(status=503))},
    "disputed": {"finnhub": Finnhub(times=[{"date": "2026-08-25", "hour": "bmo"}])},
    "no_prices": {"tiingo": Tiingo(bars(until="2026-08-25"))},
}
# words of a verdict or of advice: this block states a price move and nothing else
STATES["late"] = {"rows": (dict(ANNOUNCED, reportDate="2026-08-24"),)}
STATES["second"] = {"rows": (dict(ANNOUNCED, filingDate="2026-09-02", reportDate="2026-09-02", accessionNumber="0001045810-26-000079",
                                  acceptanceDateTime="2026-09-02T20:30:00.000Z"), ANNOUNCED)}
STATES["confirmed"] = {"finnhub": Finnhub(times=[{"date": "2026-08-25", "hour": "amc"}])}
JUDGMENT_WORDS = ("שורט", "מועמד", "חד", "קריסה", "צניחה", "זינוק", "התרסק", "טוב", "רע", "חזק", "חלש", "אזהרה",
                  "סיכון", "הזדמנות", "כדאי", "מומלץ", "להיכנס", "לקנות", "למכור", "short", "Short")


@pytest.mark.parametrize("state", sorted(STATES))
def test_no_verdict_no_advice_and_no_colour_of_good_or_bad(nvda_submissions, nvda_facts, frozen_today, state):
    part = block(summary(nvda_submissions, nvda_facts, **STATES[state]))
    text = plain(part)
    assert not any(word in text for word in JUDGMENT_WORDS + FORBIDDEN_WORDS), state
    assert not re.search(r'class="[^"]*\b(good|bad)\b', part)
    assert "—" not in part and "–" not in part and " style=" not in part and "<script" not in part


def test_no_threshold_is_applied_a_small_move_is_shown_like_a_large_one(nvda_submissions, nvda_facts, frozen_today):
    small = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(bars(reaction_close=199.4))))
    large = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(bars(reaction_close=100.0))))
    assert "המניה ירדה 0.3%" in plain(small) and "המניה ירדה 50.0%" in plain(large)
    strip = lambda part: re.sub(r"[0-9][0-9.,]*%?", "N", re.sub(r'<svg.*?</svg>', "", part, flags=re.S))  # noqa: E731
    assert strip(small) == strip(large)


def test_every_number_in_the_block_is_left_to_right(nvda_submissions, nvda_facts, frozen_today):
    part = re.sub(r"<svg.*?</svg>", "", block(summary(nvda_submissions, nvda_facts)), flags=re.S)
    outside = re.sub(r'<bdi dir="ltr"[^>]*>.*?</bdi>', "", part, flags=re.S)
    assert not re.search(r"\d", re.sub(r"<[^>]+>", "", outside))


def test_the_page_keeps_its_rules_with_the_block_on_it(nvda_submissions, nvda_facts, frozen_today):
    resp = app_of(nvda_submissions, nvda_facts).test_client().get("/summary/NVDA")
    html = text_of(resp)
    assert "script-src 'none'" in resp.headers["Content-Security-Policy"]
    assert "<script" not in html and " style=" not in html and "<style" not in html
    assert not any(word in html for word in FORBIDDEN_WORDS) and not any(leak in html for leak in LEAKS)
    assert "—" not in html and "–" not in html


# ---------- the view ----------

@pytest.mark.parametrize("value, expected", [
    (-0.18357, ("18.4%", "down")), (0.2437, ("24.4%", "up")), (0.0, ("0.0%", "flat")), (-0.0004, ("0.04%", "down")),
    (0.00036, ("0.04%", "up")), (-0.00004, ("0.0%", "flat")), (0.00049, ("0.05%", "up")),
    (0.0005, ("0.1%", "up")), (-0.5, ("50.0%", "down")), (12.3456, ("1,234.6%", "up")),
    (None, (None, None)), (float("nan"), (None, None)), (float("inf"), (None, None)), ("0.1", (None, None)), (True, (None, None)),
])
def test_format_move_keeps_the_sign_in_the_direction(value, expected):
    assert format_move(value) == expected


def test_the_view_of_a_real_quarter():
    view = build_reaction_view(reaction_of("sedg_q2_2023"))
    assert (view["status"], view["direction"], view["change"], view["arrow"]) == ("ok", "down", "18.4%", "▼")
    assert (view["previous_day"], view["previous_close"], view["day"], view["close"]) == (
        "01.08.2023", "239.47", "02.08.2023", "195.51")
    assert view["same_day"] is False and view["history_from"] is None and view["high"]["since"] is None
    assert view["source"] == {"date": "01.08.2023", "time": "16:11", "session": "after", "provider": "Tiingo", "split": False,
                              "checked": False, "calendar": "", "others": [],
                              "url": "https://www.sec.gov/Archives/edgar/data/1419612/000117891323002658/zk2330076.htm"}
    assert [w["change"] for w in view["before"]] == ["11.0%", "13.2%", "33.2%"]
    assert view["chart"]["first"] == "01.08.2022" and view["chart"]["last"] == "02.08.2023"


def test_the_view_of_a_stock_with_a_month_of_history():
    view = build_reaction_view(reaction_of("rivn_q3_2021"))
    assert (view["direction"], view["change"]) == ("down", "10.3%")
    assert view["history_from"] == "10.11.2021" and view["high"]["since"] == "10.11.2021"
    assert [(w["key"], w["change"], w["day"]) for w in view["before"]] == [
        ("month", "36.7%", "16.11.2021"), ("quarter", None, None), ("year", None, None)]


@pytest.mark.parametrize("result", [None, {}, {"status": "no_time"}, {"status": "nonsense"}, {"status": None}])
def test_nothing_to_show_is_no_block(result):
    assert build_reaction_view(result) is None


def test_a_series_too_short_to_draw_has_no_chart():
    result = reaction_of("sedg_q2_2023")
    result["series"] = result["series"][-2:]
    view = build_reaction_view(result)
    assert view["chart"] is None and view["change"] == "18.4%"


# ---------- a saved analysis ----------

def test_a_saved_page_shows_the_block_exactly_as_it_was_seen(nvda_submissions, nvda_facts, frozen_today):
    stub = StubSupabase()
    app = app_of(nvda_submissions, nvda_facts, supabase=stub, session_secret=TEST_SECRET)
    app.test_client_class = BrowserClient
    http = app.test_client()
    sign_up(http)
    seen = block(text_of(http.get("/summary/NVDA")))
    assert 'data-status="ok"' in seen and stub.rows[0]["snapshot"]["r"]["change"] == "10.0%"
    resp = saved_page(http, stub)
    assert resp.status_code == 200 and block(main_of(text_of(resp))) == seen


@pytest.mark.parametrize("name", ["sedg_q2_2023", "rivn_q3_2021", "nvda_q2_fy2025_after_split"])
def test_a_view_survives_storage_unchanged(name):
    view = build_reaction_view(reaction_of(name))
    assert clean_reaction_view(json.loads(json.dumps(view))) == view


def test_views_without_a_number_survive_storage_unchanged():
    case = CASES["sedg_q2_2023"]
    from tests.test_reaction import Bars, Calendar, company

    loaded, report = company(case)
    waiting = build_reaction_view(build_reaction(loaded, report, Bars([b for b in case["bars"] if b[0] <= "2023-08-01"]),
                                                 today=date(2023, 8, 2)))
    disputed = build_reaction_view(build_reaction(loaded, report, Bars(case["bars"]),
                                                  Calendar([{"date": "2023-08-01", "hour": "bmo"}]), today=date(2026, 1, 1)))
    unavailable = build_reaction_view(build_reaction(loaded, report, None))
    assert [v["status"] for v in (waiting, disputed, unavailable)] == ["waiting", "disputed", "unavailable"]
    for view in (waiting, disputed, unavailable):
        assert clean_reaction_view(json.loads(json.dumps(view))) == view


def test_an_older_saved_analysis_without_the_block_still_opens():
    row = {"snapshot_version": 1, "snapshot": {"s": {"latest": {}, "rows": []}, "v": {}, "n": {}, "w": {}, "a": None}}
    assert unpack_snapshot(row)["r"] is None


def test_the_block_is_stored_only_when_the_page_showed_it():
    views = {"s": {"rows": []}, "v": {}, "n": {}, "w": {}, "a": None, "k": None}
    assert "r" not in pack_snapshot({**views, "r": None}) and "r" not in pack_snapshot(views)
    assert pack_snapshot({**views, "r": {"status": "waiting"}})["r"] == {"status": "waiting"}


HOSTILE = '<img src=x onerror=alert(1)>'


def stored(**changes):
    view = json.loads(json.dumps(build_reaction_view(reaction_of("sedg_q2_2023"))))
    for path, value in changes.items():
        node, keys = view, path.split("__")
        for key in keys[:-1]:
            node = node[int(key)] if key.isdigit() else node[key]
        node[int(keys[-1]) if keys[-1].isdigit() else keys[-1]] = value
    return view


@pytest.mark.parametrize("changes", [
    {"change": HOSTILE}, {"change": "18.4"}, {"change": 18.4}, {"direction": "sideways"}, {"direction": None},
    {"day": HOSTILE}, {"day": "2023-08-02"}, {"close": "abc"}, {"close": 195.51}, {"previous_day": HOSTILE},
    {"previous_close": "1e9"}, {"high": None}, {"high": "x"}, {"high__change": HOSTILE}, {"high__close": HOSTILE},
    {"high__day": "soon"}, {"high__direction": "up<"},
])
def test_a_stored_block_with_a_part_the_page_does_not_print_is_dropped_whole(changes):
    assert clean_reaction_view(stored(**changes)) is None


@pytest.mark.parametrize("block_", [None, "x", 5, [], {}, {"status": "ok"}, {"status": "no_time"}, {"status": HOSTILE},
                                    {"status": ["ok"]}])
def test_a_stored_block_of_the_wrong_shape_is_dropped(block_):
    assert clean_reaction_view(block_) is None


def test_stored_details_that_do_not_fit_are_removed_one_by_one():
    view = clean_reaction_view(stored(
        source__url="javascript:alert(1)", source__time="25:99<", source__split="yes",
        chart__line=HOSTILE, before__0__change=HOSTILE, before__1__day="yesterday", high__since=HOSTILE,
        same_day="true", basis=HOSTILE,
    ))
    assert view["status"] == "ok" and view["change"] == "18.4%"
    assert view["source"] == {"date": None, "time": None, "session": None, "url": None, "provider": "Tiingo", "split": False,
                              "checked": False, "calendar": "", "others": []}
    assert view["chart"] is None and view["high"]["since"] is None and view["history_from"] is None
    assert view["same_day"] is False and view["basis"] == "announcement"
    assert [w["change"] for w in view["before"]] == [None, None, "33.2%"]
    assert HOSTILE not in json.dumps(view)


@pytest.mark.parametrize("provider", [HOSTILE, "SEC. Sell now. Short it", "tiingo", "Finnhub", "", None, 5, ["Tiingo"]])
def test_a_stored_block_naming_a_price_source_this_code_does_not_know_is_dropped(provider):
    assert clean_reaction_view(stored(source__provider=provider)) is None


def test_a_stored_claim_of_a_confirmed_day_needs_the_name_of_the_calendar():
    assert clean_reaction_view(stored(source__checked=True))["source"]["checked"] is False
    assert clean_reaction_view(stored(source__checked=True, source__calendar="Sell now"))["source"]["checked"] is False
    kept = clean_reaction_view(stored(source__checked=True, source__calendar="Finnhub"))["source"]
    assert (kept["checked"], kept["calendar"]) == (True, "Finnhub")
    others = clean_reaction_view(stored(source__others=["02.09.2026", HOSTILE, 5, "03.09.2026", "04.09.2026", "05.09.2026"]))
    assert others["source"]["others"] == ["02.09.2026"]


@pytest.mark.parametrize("number", [10 ** 400, -10 ** 400, 10 ** 30, float("inf"), float("nan"), -1, 641, True, "5", None, [1]])
def test_a_stored_chart_coordinate_of_any_size_is_refused_without_an_error(number):
    view = clean_reaction_view(stored(chart__x=number))
    assert view["status"] == "ok" and view["chart"] is None


def test_states_without_a_number_are_dropped_when_their_own_facts_do_not_fit():
    base = {"source": {"date": "25.08.2026", "time": "16:20", "session": "after", "provider": "Tiingo"}}
    late = {**base, "status": "late", "dated": "24.08.2026"}
    assert clean_reaction_view(late)["dated"] == "24.08.2026"
    assert clean_reaction_view({**late, "dated": HOSTILE}) is None
    assert clean_reaction_view({**late, "source": {}}) is None
    disputed = {**base, "status": "disputed", "calendar": {"provider": "Finnhub", "date": "25.08.2026", "hour": "bmo"}}
    assert clean_reaction_view(disputed)["calendar"]["provider"] == "Finnhub"
    for part, value in (("provider", "Sell now"), ("provider", ""), ("date", "soon"), ("hour", "noon")):
        assert clean_reaction_view({**disputed, "calendar": {**disputed["calendar"], part: value}}) is None
    waiting = {**base, "status": "waiting", "wait_day": HOSTILE}
    assert clean_reaction_view(waiting)["wait_day"] is None


@pytest.mark.parametrize("chart", [
    {"line": "1,2 3,4"}, {"line": "1,2 3,4 5,6", "x": 9999}, {"line": "1,2 3,4 5,6 " * 500},
    {"line": "1,2 3,4 5,6", "x": "5"}, {"line": "M0 0 L1 1"}, {"line": '1,2 3,4 5,6" onload="x'}, "x", None, [],
    {"points": "1,2 3,4 5,6"}, {"line": "1,2 3,4 5,6", "high": '<b>'},
])
def test_a_stored_chart_that_is_not_plain_geometry_is_not_drawn(chart):
    view = clean_reaction_view(stored(chart=chart))
    assert view["status"] == "ok" and view["chart"] is None


def test_extra_keys_in_a_stored_block_never_reach_the_page():
    view = clean_reaction_view(stored(extra=HOSTILE, source__extra=HOSTILE, chart__extra=HOSTILE, high__extra=HOSTILE))
    assert HOSTILE not in json.dumps(view)


def test_a_tampered_saved_row_never_carries_markup_to_the_page(nvda_submissions, nvda_facts, frozen_today):
    stub = StubSupabase()
    app = app_of(nvda_submissions, nvda_facts, supabase=stub, session_secret=TEST_SECRET)
    app.test_client_class = BrowserClient
    http = app.test_client()
    sign_up(http)
    http.get("/summary/NVDA")
    saved = stub.rows[0]["snapshot"]["r"]
    saved["source"]["url"] = "https://evil.example/x"
    saved["chart"]["line"] = '0,0 1,1 2,2"><script>alert(1)</script>'
    saved["before"][0]["close"] = HOSTILE
    saved["calendar"] = {"provider": HOSTILE}
    saved["source"]["calendar"] = HOSTILE
    saved["chart"]["x"] = 10 ** 400
    html = text_of(saved_page(http, stub))
    part = block(html)
    assert "evil.example" not in html and "<script" not in html and "onerror" not in html
    assert "react-chart" not in part and "המניה ירדה" in plain(part)
