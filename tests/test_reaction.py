"""The reaction of the share price to a results announcement, on real EDGAR rows and real closing prices.

The cases in `fixtures/reaction_cases.json` were recorded from data.sec.gov (the 8-K and the report of
each quarter, as the submissions document lists them) and from Tiingo (unadjusted closes with split factors).
"""
import json
from datetime import date
from urllib.parse import urlencode

import pytest

from backend import prices
from backend.filings import Filing, filing_url, list_periodic_filings, list_results_announcements
from backend.prices import FinnhubClient, PriceError, TiingoClient
from backend.reaction import (
    acceptance_times, build_reaction, first_possible_day, measure, pick_event, session_of, split_adjusted,
)
from tests.conftest import FIXTURES, FakeResponse, FakeSession

CASES = json.loads((FIXTURES / "reaction_cases.json").read_text(encoding="utf-8"))
FAR_FUTURE = date(2026, 12, 17)


class Bars:
    """A Tiingo stand-in that serves recorded bars and remembers what it was asked."""

    def __init__(self, bars=(), error=None, later=None):
        self._bars, self._later, self.error, self.calls = list(bars), later, error, []

    def daily_bars(self, symbol, start, end=None, max_age=prices.TTL_DAY):
        self.calls.append((symbol, start, end, max_age))
        if self.error:
            raise self.error
        bars = self._later if self._later is not None and len(self.calls) > 1 else self._bars
        return {"bars": [tuple(b) for b in bars], "fetched_at": 1_800_000_000.0}


class Calendar:
    def __init__(self, entries=(), error=None):
        self._entries, self.error, self.calls = list(entries), error, []

    def earnings_times(self, symbol, start, end):
        self.calls.append((symbol, start, end))
        if self.error:
            raise self.error
        return {"entries": list(self._entries), "fetched_at": 1_800_000_000.0}


def submissions_of(*rows):
    columns = ("form", "accessionNumber", "filingDate", "reportDate", "acceptanceDateTime", "items", "primaryDocument")
    return {"filings": {"recent": {c: [r.get(c, "") for r in rows] for c in columns}}}


def company(case, with_announcement=True, extra=()):
    """What `ratios.load_company` returns for one recorded quarter (without the XBRL facts)."""
    rows = list(extra) + ([case["announcement"]] if with_announcement else []) + [case["report"]]
    submissions = submissions_of(*rows)
    periodic = list_periodic_filings(submissions, case["cik"])
    loaded = {"ticker": case["ticker"], "cik": case["cik"], "company": case["company"], "periodic": periodic,
              "announcements": list_results_announcements(submissions, case["cik"]),
              "accepted": acceptance_times(submissions)}
    report = next(f for f in periodic if f.accession == case["report"]["accessionNumber"])
    return loaded, report.to_dict()


def reaction_of(name, **kwargs):
    case = CASES[name]
    loaded, report = company(case)
    return build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE, **kwargs)


def pct(value):
    return round(value * 100, 1)


# ---- when the market could first react ----

@pytest.mark.parametrize("accepted, day, after_close, clock", [
    ("2023-08-01T20:11:58.000Z", "2023-08-02", True, "16:11"),    # summer time, minutes after the close
    ("2021-12-16T21:02:49.000Z", "2021-12-17", True, "16:02"),    # winter time
    ("2021-12-17T01:47:07.000Z", "2021-12-17", True, "20:47"),    # the evening before, already tomorrow in UTC
    ("2024-05-02T12:30:00.000Z", "2024-05-02", False, "08:30"),   # before the open
    ("2024-05-02T17:45:00.000Z", "2024-05-02", False, "13:45"),   # during the session
    ("2024-05-02T19:59:59.000Z", "2024-05-02", False, "15:59"),   # the last second of the session
    ("2024-05-02T20:00:00.000Z", "2024-05-03", True, "16:00"),    # the close itself
    ("2024-01-10T21:00:00Z", "2024-01-11", True, "16:00"),        # no fraction of a second
])
def test_first_possible_day_follows_the_new_york_close(accepted, day, after_close, clock):
    first, late, local = first_possible_day(accepted)
    assert (first.isoformat(), late, local.strftime("%H:%M")) == (day, after_close, clock)


@pytest.mark.parametrize("accepted", [None, "", "2023-08-01", "2023-08-01 20:11:58", "2023-08-01T20:11:58",
                                      "2023-13-01T20:11:58.000Z", "2023-08-01T25:11:58.000Z", 20230801, "soon"])
def test_first_possible_day_refuses_anything_but_a_utc_moment(accepted):
    assert first_possible_day(accepted) is None


@pytest.mark.parametrize("accepted, day, after_close, session", [
    ("2022-11-25T19:00:00.000Z", "2022-11-28", True, "after"),     # 14:00 on the day after Thanksgiving, which closed at 13:00
    ("2022-11-25T17:30:00.000Z", "2022-11-25", False, "during"),   # 12:30 on that short day
    ("2023-04-07T15:00:00.000Z", "2023-04-10", False, "closed"),   # Good Friday at 11:00: no session that day
    ("2026-08-22T15:00:00.000Z", "2026-08-24", False, "closed"),   # a Saturday
    ("2021-12-23T21:30:00.000Z", "2021-12-27", True, "after"),     # after the close before Christmas kept on Friday
    ("2024-05-02T13:29:00.000Z", "2024-05-02", False, "before"),   # a minute before the open
    ("2024-05-02T13:30:00.000Z", "2024-05-02", False, "during"),
    ("2024-12-24T18:00:00.000Z", "2024-12-26", True, "after"),     # 13:00 on Christmas Eve is the close
])
def test_the_first_day_follows_the_exchange_calendar(accepted, day, after_close, session):
    first, late, local = first_possible_day(accepted)
    assert (first.isoformat(), late, session_of(local)) == (day, after_close, session)


def test_a_filing_from_before_the_calendar_rules_gets_no_day():
    assert first_possible_day("2008-11-05T21:10:00.000Z") is None


def test_acceptance_times_keeps_only_well_formed_moments():
    submissions = submissions_of(
        {"accessionNumber": "a-1", "acceptanceDateTime": "2023-08-01T20:11:58.000Z"},
        {"accessionNumber": "a-2", "acceptanceDateTime": "yesterday"},
        {"accessionNumber": "", "acceptanceDateTime": "2023-08-01T20:11:58.000Z"},
        {"accessionNumber": "a-3", "acceptanceDateTime": None},
    )
    assert acceptance_times(submissions) == {"a-1": "2023-08-01T20:11:58.000Z"}


@pytest.mark.parametrize("submissions", [None, {}, {"filings": None}, {"filings": {"recent": []}},
                                         {"filings": {"recent": {"accessionNumber": "x", "acceptanceDateTime": "y"}}},
                                         {"filings": {"recent": {"accessionNumber": ["a"]}}}])
def test_acceptance_times_of_a_broken_document_is_empty(submissions):
    assert acceptance_times(submissions) == {}


# ---- the recorded quarters ----

def test_solaredge_q2_2023_fell_18_percent_the_day_after_the_announcement():
    r = reaction_of("sedg_q2_2023")
    assert r["status"] == "ok" and r["basis"] == "announcement"
    assert r["filing"]["accession"] == "0001178913-23-002658" and r["filing"]["form"] == "8-K"
    assert r["accepted_local"] == "2023-08-01T16:11:58" and r["after_close"] is True
    assert (r["previous_day"], r["previous_close"]) == ("2023-08-01", 239.47)
    assert (r["day"], r["close"]) == ("2023-08-02", 195.51)
    assert pct(r["change"]) == -18.4
    assert r["split_adjusted"] is False and r["provider"] == "Tiingo"


def test_solaredge_came_down_all_year_before_the_announcement():
    r = reaction_of("sedg_q2_2023")
    month, quarter, year = r["before"]
    assert (month["key"], month["day"], month["close"]) == ("month", "2023-06-30", 269.05)   # 1.7.2023 was a Saturday
    assert (quarter["key"], quarter["day"], quarter["close"]) == ("quarter", "2023-05-01", 276.0)
    assert (year["key"], year["day"], year["close"]) == ("year", "2022-08-01", 358.59)
    assert [pct(w["change"]) for w in r["before"]] == [-11.0, -13.2, -33.2]
    assert r["high"] == {"day": "2022-08-02", "close": 365.41, "change": pytest.approx(239.47 / 365.41 - 1),
                         "since": "2022-08-01", "full_year": True}
    assert r["series"][0] == ("2022-08-01", 358.59) and r["series"][-1] == ("2023-08-02", 195.51)


def test_rivian_q3_2021_fell_10_percent_and_has_a_month_of_history():
    r = reaction_of("rivn_q3_2021")
    assert r["status"] == "ok"
    assert (r["previous_day"], r["previous_close"], r["day"], r["close"]) == ("2021-12-16", 108.87, "2021-12-17", 97.7)
    assert pct(r["change"]) == -10.3
    month, quarter, year = r["before"]
    assert (month["day"], month["close"], pct(month["change"])) == ("2021-11-16", 172.01, -36.7)
    assert quarter["day"] is None and quarter["close"] is None and quarter["change"] is None
    assert year["day"] is None and year["change"] is None
    # the stock began trading on 10.11.2021: the high is of that month, and the result says the year is not full
    assert r["high"]["day"] == "2021-11-16" and r["high"]["since"] == "2021-11-10" and r["high"]["full_year"] is False
    assert pct(r["high"]["change"]) == -36.7


def test_amc_q1_2021_rose_after_a_year_that_more_than_doubled_it():
    r = reaction_of("amc_q1_2021")
    assert (r["previous_day"], r["previous_close"], r["day"], r["close"]) == ("2021-05-06", 9.0, "2021-05-07", 9.51)
    assert pct(r["change"]) == 5.7
    year = r["before"][2]
    assert (year["day"], year["close"], pct(year["change"])) == ("2020-05-06", 3.92, 129.6)
    assert (r["high"]["day"], r["high"]["close"], pct(r["high"]["change"])) == ("2021-01-27", 19.9, -54.8)


def test_nvidia_q1_fiscal_2024_jumped_24_percent():
    r = reaction_of("nvda_q1_fy2024")
    assert (r["previous_day"], r["previous_close"], r["day"], r["close"]) == ("2023-05-24", 305.38, "2023-05-25", 379.8)
    assert pct(r["change"]) == 24.4


def test_a_split_inside_the_year_is_not_read_as_a_fall():
    # NVDA split 10 for 1 on 10.6.2024; the announcement of 28.8.2024 looks back across it
    r = reaction_of("nvda_q2_fy2025_after_split")
    assert r["split_adjusted"] is True
    assert (r["previous_day"], r["previous_close"], r["day"], r["close"]) == ("2024-08-28", 125.61, "2024-08-29", 117.59)
    assert pct(r["change"]) == -6.4
    year = r["before"][2]
    assert year["day"] == "2023-08-28" and year["close"] == pytest.approx(46.835)   # 468.35 before the split
    assert pct(year["change"]) == 168.2
    assert r["high"]["close"] < 200 and r["series"][0][1] < 100                    # nothing is left at the old scale


def test_split_adjustment_divides_only_the_days_before_the_split():
    bars = [("2024-06-06", 1200.0, 1.0), ("2024-06-07", 1210.0, 1.0), ("2024-06-10", 121.0, 10.0), ("2024-06-11", 120.0, 1.0)]
    closes, had_split = split_adjusted(bars)
    assert closes == [("2024-06-06", 120.0), ("2024-06-07", 121.0), ("2024-06-10", 121.0), ("2024-06-11", 120.0)]
    assert had_split is True


def test_two_splits_and_a_reverse_split_compound():
    bars = [("2020-01-02", 100.0, 1.0), ("2020-01-03", 50.0, 2.0), ("2020-01-06", 500.0, 0.1), ("2020-01-07", 510.0, 1.0)]
    closes, had_split = split_adjusted(list(reversed(bars)))          # any order in, oldest first out
    assert closes == [("2020-01-02", 500.0), ("2020-01-03", 500.0), ("2020-01-06", 500.0), ("2020-01-07", 510.0)]
    assert had_split is True
    assert split_adjusted([("2020-01-02", 100.0, 1.0)]) == ([("2020-01-02", 100.0)], False)


@pytest.mark.parametrize("bars", [
    "junk", None, [None], [("2024-06-06", 100.0)], [("2024-06-06", "100", 1.0)], [("2024-06-06", 100.0, 0.0)],
    [("2024-06-06", -1.0, 1.0)], [("06.06.2024", 100.0, 1.0)], [("2024-06-06", float("nan"), 1.0)],
    [("2024-06-06", 100.0, True)],
])
def test_a_series_with_a_broken_day_is_refused_not_repaired(bars):
    with pytest.raises(PriceError):
        split_adjusted(bars)


# ---- which day takes the reaction ----

WEEK = [("2024-05-01", 100.0), ("2024-05-02", 102.0), ("2024-05-03", 104.0), ("2024-05-06", 96.0), ("2024-05-07", 97.0)]


def test_an_announcement_before_the_open_is_measured_on_the_same_day():
    m = measure(WEEK, date(2024, 5, 2), FAR_FUTURE)
    assert (m["status"], m["previous_day"], m["day"]) == ("ok", "2024-05-01", "2024-05-02")
    assert m["change"] == pytest.approx(0.02)


def test_an_announcement_on_friday_evening_is_measured_on_monday():
    m = measure(WEEK, date(2024, 5, 4), FAR_FUTURE)     # Saturday is the first possible day
    assert (m["status"], m["previous_day"], m["day"]) == ("ok", "2024-05-03", "2024-05-06")
    assert m["change"] == pytest.approx(96 / 104 - 1)


def test_a_reaction_day_that_has_not_closed_yet_is_awaited_not_guessed():
    for today in (date(2024, 5, 7), date(2024, 5, 8), date(2024, 5, 13)):
        assert measure(WEEK, date(2024, 5, 8), today) == {"status": "waiting", "first_day": "2024-05-08"}


def test_a_reaction_day_missing_long_after_is_missing_prices():
    assert measure(WEEK, date(2024, 5, 8), date(2024, 5, 15))["status"] == "no_prices"


def test_a_hole_in_the_prices_around_the_day_is_not_bridged():
    late = [("2024-05-01", 100.0), ("2024-05-09", 90.0)]
    assert measure(late, date(2024, 5, 3), FAR_FUTURE)["status"] == "no_prices"        # next close is 6 days on
    stale = [("2024-04-20", 100.0), ("2024-05-02", 90.0)]
    assert measure(stale, date(2024, 5, 2), FAR_FUTURE)["status"] == "no_prices"       # previous close is 12 days old


@pytest.mark.parametrize("missing, first_day", [
    ("2024-05-06", date(2024, 5, 6)),      # the reaction day itself: the next close is not the reaction
    ("2024-05-03", date(2024, 5, 6)),      # the day before it: an older close is not "the close before"
    ("2024-05-06", date(2024, 5, 4)),      # the same, reached from a Saturday
])
def test_one_missing_trading_day_is_enough_to_stop_the_number(missing, first_day):
    holed = [point for point in WEEK if point[0] != missing]
    assert measure(holed, first_day, FAR_FUTURE) == {"status": "no_prices", "first_day": "2024-05-06"}


def test_a_holiday_is_not_a_hole():
    # Good Friday 2023: Thursday's close is the close before Monday's
    easter = [("2023-04-05", 100.0), ("2023-04-06", 110.0), ("2023-04-10", 99.0), ("2023-04-11", 98.0)]
    m = measure(easter, date(2023, 4, 7), FAR_FUTURE)
    assert (m["status"], m["previous_day"], m["day"]) == ("ok", "2023-04-06", "2023-04-10")
    assert m["change"] == pytest.approx(99 / 110 - 1)


def test_a_close_the_provider_dates_on_a_holiday_stops_the_number():
    odd = [("2023-04-05", 100.0), ("2023-04-06", 110.0), ("2023-04-07", 111.0), ("2023-04-10", 99.0)]
    assert measure(odd, date(2023, 4, 7), FAR_FUTURE)["status"] == "no_prices"


def test_a_close_of_a_session_that_has_not_ended_is_not_used():
    m = measure(WEEK, date(2024, 5, 7), date(2024, 5, 7), settled=date(2024, 5, 6))
    assert m == {"status": "waiting", "first_day": "2024-05-07"}
    assert measure(WEEK, date(2024, 5, 7), date(2024, 5, 7), settled=date(2024, 5, 7))["status"] == "ok"


def test_an_empty_or_stale_series_is_missing_prices_not_a_wait():
    assert measure([], date(2024, 5, 8), date(2024, 5, 8))["status"] == "no_prices"
    assert measure(WEEK[:2], date(2024, 5, 14), date(2024, 5, 14))["status"] == "no_prices"     # newest close is 12 days old


def test_no_close_before_the_reaction_day_is_missing_prices():
    assert measure(WEEK, date(2024, 4, 30), FAR_FUTURE)["status"] == "no_prices"
    assert measure([], date(2024, 5, 2), FAR_FUTURE)["status"] == "no_prices"


# ---- which filing is the event ----

def test_the_event_is_the_announcement_of_the_report():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    event = pick_event(loaded, report)
    assert event["basis"] == "announcement" and event["filing"]["accession"] == case["announcement"]["accessionNumber"]
    assert event["filing"]["url"].startswith("https://www.sec.gov/Archives/edgar/data/1419612/")


def test_a_newer_announcement_whose_report_is_not_filed_yet_is_the_event():
    case = CASES["sedg_q2_2023"]
    newer = {"form": "8-K", "accessionNumber": "0001178913-23-003400", "filingDate": "2023-11-01",
             "reportDate": "2023-11-01", "acceptanceDateTime": "2023-11-01T20:15:00.000Z", "items": "2.02,9.01",
             "primaryDocument": "x.htm"}
    loaded, report = company(case, extra=[newer])
    assert pick_event(loaded, report)["filing"]["accession"] == "0001178913-23-003400"


def test_without_an_announcement_after_the_period_the_event_is_the_report_itself():
    case = CASES["sedg_q2_2023"]
    older = dict(case["announcement"], filingDate="2023-05-03", reportDate="2023-05-03",
                 accessionNumber="0001178913-23-001500", acceptanceDateTime="2023-05-03T20:10:00.000Z")
    for extra, with_announcement in (([], False), ([older], False)):
        loaded, report = company(case, with_announcement=with_announcement, extra=extra)
        r = build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)
        assert r["basis"] == "report" and r["filing"]["accession"] == case["report"]["accessionNumber"]
        # the 10-Q was accepted on 7.8.2023 at 15:31 New York time, during the session
        assert r["status"] == "ok" and r["after_close"] is False and r["day"] == "2023-08-07"


def announcement(case, accession, filed, accepted, dated=None, items="2.02,9.01"):
    return dict(case["announcement"], accessionNumber=accession, filingDate=filed, reportDate=dated or filed,
                acceptanceDateTime=accepted, items=items)


def test_a_later_announcement_of_the_same_results_does_not_replace_the_first():
    case = CASES["sedg_q2_2023"]
    again = announcement(case, "0001178913-23-002900", "2023-08-21", "2023-08-21T20:30:00.000Z", items="2.02,8.01")
    loaded, report = company(case, extra=[again])
    event = pick_event(loaded, report)
    assert event["basis"] == "announcement" and event["filing"]["accession"] == case["announcement"]["accessionNumber"]
    assert [o["accession"] for o in event["others"]] == ["0001178913-23-002900"]
    r = build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)
    assert (r["day"], pct(r["change"]), r["others"]) == ("2023-08-02", -18.4, ["2023-08-21"])


def test_of_two_announcements_on_one_day_the_first_to_reach_sec_is_the_event():
    case = CASES["sedg_q2_2023"]
    morning = announcement(case, "0001178913-23-002650", "2023-08-01", "2023-08-01T11:00:00.000Z")
    for flip in (False, True):          # whichever order the document lists the two in
        loaded, report = company(case, extra=[morning])
        if flip:
            loaded["announcements"] = loaded["announcements"][::-1]
        event = pick_event(loaded, report)
        assert event["filing"]["accession"] == "0001178913-23-002650" and len(event["others"]) == 1
    loaded, report = company(case, extra=[morning])
    r = build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)
    assert (r["session"], r["day"], r["previous_day"]) == ("before", "2023-08-01", "2023-07-31")


@pytest.mark.parametrize("filed, accepted", [
    ("2023-08-08", "2023-08-08T20:30:00.000Z"),      # the day after the report
    ("2023-08-16", "2023-08-16T20:30:00.000Z"),      # nine days after it
    ("2023-09-20", "2023-09-20T20:30:00.000Z"),      # in the middle of the next quarter
])
def test_with_no_announcement_before_the_report_the_report_is_the_event(filed, accepted):
    case = CASES["sedg_q2_2023"]            # the 10-Q was accepted on 7.8.2023 at 15:31 New York time
    after_report = announcement(case, "0001178913-23-002800", filed, accepted)
    loaded, report = company(case, with_announcement=False, extra=[after_report])
    event = pick_event(loaded, report)
    assert event["basis"] == "report" and event["filing"]["accession"] == case["report"]["accessionNumber"]
    r = build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)
    assert (r["basis"], r["day"], r["others"]) == ("report", "2023-08-07", [filed])


def test_an_announcement_in_the_middle_of_the_next_quarter_is_named_and_is_not_the_event():
    case = CASES["sedg_q2_2023"]
    for filed in ("2023-08-21", "2023-09-20"):      # both before the next quarter can have results
        extra = announcement(case, "0001178913-23-003000", filed, f"{filed}T20:30:00.000Z", items="2.02,8.01")
        loaded, report = company(case, extra=[extra])
        r = build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)
        assert (r["filing"]["accession"], r["day"], pct(r["change"]), r["others"]) == (
            case["announcement"]["accessionNumber"], "2023-08-02", -18.4, [filed])


def test_a_sales_update_before_the_results_is_not_the_event():
    """A company that files its quarterly sales figures under the same item weeks before the results."""
    case = CASES["sedg_q2_2023"]
    update = announcement(case, "0001178913-23-002300", "2023-07-05", "2023-07-05T13:05:00.000Z")
    loaded, report = company(case, extra=[update])
    event = pick_event(loaded, report)
    assert event["filing"]["accession"] == case["announcement"]["accessionNumber"]
    assert [a["filing_date"] for a in event["group"]] == ["2023-07-05", "2023-08-01"]
    r = build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)
    assert (r["day"], pct(r["change"]), r["others"]) == ("2023-08-02", -18.4, ["2023-07-05"])
    # the same while the report is not filed yet: the page still shows the report of the quarter before
    earlier = dict(report, report_date="2023-03-31", filing_date="2023-05-09", accession="0001178913-23-001700")
    r = build_reaction(loaded, earlier, Bars(case["bars"]), today=FAR_FUTURE)
    assert (r["basis"], r["day"], r["others"]) == ("announcement", "2023-08-02", ["2023-07-05"])


def test_the_earnings_calendar_picks_the_announcement_among_several():
    case = CASES["sedg_q2_2023"]
    # early figures on 18.7 after the close, the results on 1.8, and a third filing on 3.8, all before the report of 7.8
    early = announcement(case, "0001178913-23-002400", "2023-07-18", "2023-07-18T20:10:00.000Z")
    third = announcement(case, "0001178913-23-002700", "2023-08-03", "2023-08-03T20:10:00.000Z", items="2.02,7.01")
    loaded, report = company(case, extra=[third, early])
    alone = build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)
    assert (alone["filing"]["accession"], alone["checked"]) == ("0001178913-23-002700", False)     # the last before the report
    calendar = Calendar([{"date": "2023-08-01", "hour": "amc"}])
    r = build_reaction(loaded, report, Bars(case["bars"]), calendar, today=FAR_FUTURE)
    assert r["filing"]["accession"] == case["announcement"]["accessionNumber"]
    assert (r["status"], r["day"], pct(r["change"]), r["checked"]) == ("ok", "2023-08-02", -18.4, True)
    assert r["others"] == ["2023-07-18", "2023-08-03"]
    assert calendar.calls == [("SEDG", "2023-07-15", "2023-08-06")]         # one question for the whole group


def test_an_announcement_of_the_period_filed_before_a_late_report_stays_the_event():
    case = CASES["sedg_q2_2023"]
    # results on 1.8, the report only on 14.9, and another filing under the same item three days after it
    late_report = dict(case["report"], filingDate="2023-09-14", acceptanceDateTime="2023-09-14T20:30:00.000Z")
    after = announcement(case, "0001178913-23-003100", "2023-09-17", "2023-09-17T20:30:00.000Z")
    loaded, report = company(dict(case, report=late_report), extra=[after])
    r = build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)
    assert (r["basis"], r["filing"]["accession"], r["day"]) == ("announcement", case["announcement"]["accessionNumber"], "2023-08-02")


def test_a_report_filed_after_its_quarter_was_long_over_just_before_its_announcement_is_the_event():
    case = CASES["sedg_q2_2023"]            # period end 30.6.2023: 84 days later is 22.9
    late_report = dict(case["report"], filingDate="2023-09-27", acceptanceDateTime="2023-09-27T20:30:00.000Z")
    after = announcement(case, "0001178913-23-003200", "2023-09-28", "2023-09-28T11:00:00.000Z")
    loaded, report = company(dict(case, report=late_report), with_announcement=False, extra=[after])
    assert pick_event(loaded, report)["basis"] == "report"
    next_quarter = announcement(case, "0001178913-23-003400", "2023-11-01", "2023-11-01T20:15:00.000Z")
    loaded, report = company(dict(case, report=late_report), with_announcement=False, extra=[next_quarter])
    assert pick_event(loaded, report)["filing"]["accession"] == "0001178913-23-003400"


def test_a_report_without_a_period_still_finds_its_announcement():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    event = pick_event(loaded, dict(report, report_date=""))
    assert event["basis"] == "announcement" and event["filing"]["accession"] == case["announcement"]["accessionNumber"]
    assert pick_event(loaded, dict(report, report_date="", filing_date=""))["basis"] == "report"


# ---- when SEC received the announcement later than it was published ----

def test_an_announcement_dated_before_the_day_sec_received_it_is_not_measured_on_its_own_word():
    case = CASES["sedg_q2_2023"]
    # published on 1.8 after the close, received by SEC only on 2.8 at 16:30: by SEC alone the day would be 3.8
    late = announcement(case, case["announcement"]["accessionNumber"], "2023-08-02", "2023-08-02T20:30:00.000Z", dated="2023-08-01")
    loaded, report = company(dict(case, announcement=late))
    r = build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)
    assert r["status"] == "late" and r["dated"] == "2023-08-01" and r["accepted_local"] == "2023-08-02T16:30:00"
    assert "change" not in r and "day" not in r and "series" not in r
    for calendar in (Calendar(error=PriceError(status=429)), Calendar([{"date": "2023-08-01", "hour": ""}]), Calendar([])):
        assert build_reaction(loaded, report, Bars(case["bars"]), calendar, today=FAR_FUTURE)["status"] == "late"


def test_the_calendar_decides_a_late_announcement_and_never_moves_the_day_itself():
    case = CASES["sedg_q2_2023"]
    # received the next morning before the open: SEC says 2.8, and the calendar says the same
    morning = announcement(case, case["announcement"]["accessionNumber"], "2023-08-02", "2023-08-02T11:00:00.000Z", dated="2023-08-01")
    loaded, report = company(dict(case, announcement=morning))
    agreed = Calendar([{"date": "2023-08-01", "hour": "amc"}])
    r = build_reaction(loaded, report, Bars(case["bars"]), agreed, today=FAR_FUTURE)
    assert (r["status"], r["day"], pct(r["change"]), r["checked"]) == ("ok", "2023-08-02", -18.4, True)
    assert agreed.calls == [("SEDG", "2023-07-29", "2023-08-05")]           # from its own date to the day SEC received it
    before_open = Calendar([{"date": "2023-08-01", "hour": "bmo"}])
    assert build_reaction(loaded, report, Bars(case["bars"]), before_open, today=FAR_FUTURE)["status"] == "disputed"


def test_an_announcement_dated_days_before_it_was_published_is_confirmed_by_the_day_sec_received_it():
    case = CASES["sedg_q2_2023"]
    # a filing that also reports an event of 27.7 carries that date, though the results came out on 1.8
    dated_early = announcement(case, case["announcement"]["accessionNumber"], "2023-08-01", "2023-08-01T20:11:58.000Z", dated="2023-07-27")
    loaded, report = company(dict(case, announcement=dated_early))

    class Window(Calendar):                 # like the provider: only entries inside the days asked for
        def earnings_times(self, symbol, start, end):
            answer = super().earnings_times(symbol, start, end)
            return {**answer, "entries": [e for e in answer["entries"] if start <= e["date"] <= end]}

    r = build_reaction(loaded, report, Bars(case["bars"]), Window([{"date": "2023-08-01", "hour": "amc"}]), today=FAR_FUTURE)
    assert (r["status"], r["day"], pct(r["change"]), r["checked"]) == ("ok", "2023-08-02", -18.4, True)
    assert build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)["status"] == "late"


def test_a_missing_reaction_day_with_later_closes_is_missing_prices_at_once():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    holed = [b for b in case["bars"] if b[0] != "2023-08-02"]
    tiingo = Bars(holed)
    r = build_reaction(loaded, report, tiingo, today=date(2023, 8, 7))
    assert r["status"] == "no_prices" and len(tiingo.calls) == 1            # nothing to wait for, nothing asked again
    assert measure(WEEK[:3], date(2024, 5, 6), date(2024, 5, 7), later=True)["status"] == "no_prices"
    assert measure(WEEK[:3], date(2024, 5, 6), date(2024, 5, 7))["status"] == "waiting"


def test_the_result_says_whether_the_calendar_confirmed_the_day():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    assert build_reaction(loaded, report, Bars(case["bars"]), today=FAR_FUTURE)["checked"] is False
    assert build_reaction(loaded, report, Bars(case["bars"]), Calendar([]), today=FAR_FUTURE)["checked"] is False
    confirmed = build_reaction(loaded, report, Bars(case["bars"]), Calendar([{"date": "2023-08-01", "hour": "amc"}]), today=FAR_FUTURE)
    assert confirmed["checked"] is True


def test_a_missing_day_in_real_prices_stops_the_number_even_when_the_calendar_agrees():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    calendar = Calendar([{"date": "2023-08-01", "hour": "amc"}])
    for hole in ("2023-08-02", "2023-08-01"):
        holed = [b for b in case["bars"] if b[0] != hole]
        r = build_reaction(loaded, report, Bars(holed), calendar, today=FAR_FUTURE)
        assert r["status"] == "no_prices" and "change" not in r, hole


def test_a_split_after_the_reaction_day_does_not_rewrite_the_closes_of_that_day():
    case = CASES["nvda_q1_fy2024"]
    loaded, report = company(case)
    later_split = [list(b) for b in case["bars"]] + [["2023-06-05", 39.1, 10.0], ["2023-06-06", 38.6, 1.0]]
    r = build_reaction(loaded, report, Bars(later_split), today=FAR_FUTURE)
    assert (r["previous_close"], r["close"], pct(r["change"])) == (305.38, 379.8, 24.4)
    assert r["split_adjusted"] is False


def test_a_filing_without_an_acceptance_time_gets_no_reaction_day():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    loaded["accepted"] = {}
    tiingo = Bars(case["bars"])
    r = build_reaction(loaded, report, tiingo, today=FAR_FUTURE)
    assert r["status"] == "no_time" and "day" not in r and "change" not in r and tiingo.calls == []


# ---- providers ----

def test_prices_are_asked_from_a_year_before_the_announcement():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    tiingo = Bars(case["bars"])
    build_reaction(loaded, report, tiingo, today=FAR_FUTURE)
    assert tiingo.calls == [("SEDG", "2022-07-17", None, prices.TTL_DAY)]


@pytest.mark.parametrize("tiingo", [None, Bars(error=PriceError(status=503)), Bars(error=PriceError(status=404))])
def test_without_prices_the_reaction_is_unavailable_and_carries_no_number(tiingo):
    loaded, report = company(CASES["sedg_q2_2023"])
    r = build_reaction(loaded, report, tiingo, today=FAR_FUTURE)
    assert r["status"] == "unavailable" and "change" not in r and "day" not in r
    assert r["accepted_local"] == "2023-08-01T16:11:58" and r["filing"]["form"] == "8-K"


def test_while_the_reaction_day_is_awaited_prices_are_asked_again_with_a_short_cache():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    until_announcement = [b for b in case["bars"] if b[0] <= "2023-08-01"]
    tiingo = Bars(until_announcement)
    r = build_reaction(loaded, report, tiingo, today=date(2023, 8, 2))
    assert r["status"] == "waiting" and r["first_day"] == "2023-08-02" and "change" not in r
    assert [call[3] for call in tiingo.calls] == [prices.TTL_DAY, prices.TTL_QUOTE]
    arrived = Bars(until_announcement, later=case["bars"])
    r = build_reaction(loaded, report, arrived, today=date(2023, 8, 2))
    assert r["status"] == "ok" and pct(r["change"]) == -18.4


def test_the_calendar_provider_agreeing_on_the_day_changes_nothing():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    calendar = Calendar([{"date": "2023-08-01", "hour": "amc"}])
    r = build_reaction(loaded, report, Bars(case["bars"]), calendar, today=FAR_FUTURE)
    assert r["status"] == "ok" and pct(r["change"]) == -18.4
    assert r["calendar"] == {"provider": "Finnhub", "date": "2023-08-01", "hour": "amc", "first_day": "2023-08-02"}
    assert calendar.calls == [("SEDG", "2023-07-29", "2023-08-04")]


def test_the_calendar_provider_putting_the_results_on_another_day_stops_the_number():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    calendar = Calendar([{"date": "2023-08-01", "hour": "bmo"}])     # before the open: the reaction would be 1.8
    r = build_reaction(loaded, report, Bars(case["bars"]), calendar, today=FAR_FUTURE)
    assert r["status"] == "disputed"
    assert "change" not in r and "day" not in r and "series" not in r
    assert r["calendar"]["date"] == "2023-08-01" and r["accepted_local"] == "2023-08-01T16:11:58"


@pytest.mark.parametrize("calendar", [
    Calendar(error=PriceError(status=503)), Calendar([]), Calendar([{"date": "2023-08-01", "hour": ""}]),
    Calendar([{"date": "nonsense", "hour": "amc"}, "junk"]), None,
])
def test_a_calendar_that_says_nothing_usable_is_ignored(calendar):
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    r = build_reaction(loaded, report, Bars(case["bars"]), calendar, today=FAR_FUTURE)
    assert r["status"] == "ok" and r["calendar"] is None and pct(r["change"]) == -18.4


def test_the_calendar_entry_nearest_to_the_announcement_is_the_one_compared():
    case = CASES["sedg_q2_2023"]
    loaded, report = company(case)
    calendar = Calendar([{"date": "2023-08-04", "hour": "bmo"}, {"date": "2023-08-01", "hour": "amc"}])
    r = build_reaction(loaded, report, Bars(case["bars"]), calendar, today=FAR_FUTURE)
    assert r["status"] == "ok" and r["calendar"]["date"] == "2023-08-01"


# ---- the two provider methods this needs ----

KEY = "sekrit-token-123"


def bars_url(symbol="NVDA", **params):
    query = {"columns": "date,close,splitFactor", "startDate": "2024-06-06", **params}
    return f"{prices.TIINGO_BASE}/tiingo/daily/{symbol}/prices?{urlencode(sorted(query.items()))}"


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def tiingo_client(routes, tmp_path=None, clock=None):
    session = FakeSession(routes)
    client = TiingoClient(KEY, session=session, cache_dir=tmp_path / "cache" if tmp_path else None,
                          wall_clock=clock or Clock(), sleep=lambda s: None)
    return client, session


ROWS = [
    {"date": "2024-06-10T00:00:00.000Z", "close": 121.79, "splitFactor": 10.0},
    {"date": "2024-06-07T00:00:00.000Z", "close": 1208.88, "splitFactor": 1.0},
    {"date": "2024-06-06T00:00:00.000Z", "close": 1209.98, "splitFactor": 1},
]


def test_daily_bars_request_and_fields():
    client, session = tiingo_client({bars_url(): FakeResponse(200, ROWS)})
    out = client.daily_bars("nvda", "2024-06-06")
    (url, kwargs), = session.calls
    assert url == bars_url() and KEY not in url and kwargs["headers"]["Authorization"] == f"Token {KEY}"
    assert out == {"bars": [("2024-06-06", 1209.98, 1.0), ("2024-06-07", 1208.88, 1.0), ("2024-06-10", 121.79, 10.0)],
                   "fetched_at": 1_800_000_000.0}


def test_daily_bars_with_an_end_date():
    url = bars_url(endDate="2024-06-10")
    client, session = tiingo_client({url: FakeResponse(200, ROWS)})
    assert len(client.daily_bars("NVDA", "2024-06-06", "2024-06-10")["bars"]) == 3 and session.calls[0][0] == url


@pytest.mark.parametrize("start, end", [("2024-6-6", None), ("yesterday", None), ("", None), ("2024-06-06", "soon"),
                                        ("2024-06-06", "2024-06-05"), ("2024-06-06T00:00", None), ("'; DROP", None)])
def test_daily_bars_rejects_bad_dates_before_any_request(start, end):
    client, session = tiingo_client({})
    with pytest.raises(ValueError):
        client.daily_bars("NVDA", start, end)
    assert session.calls == []


@pytest.mark.parametrize("row", [
    {"date": "2024-06-11T00:00:00.000Z", "close": 120.0},                         # no split factor
    {"date": "2024-06-11T00:00:00.000Z", "close": 120.0, "splitFactor": None},
    {"date": "2024-06-11T00:00:00.000Z", "close": 120.0, "splitFactor": 0},
    {"date": "2024-06-11T00:00:00.000Z", "close": 120.0, "splitFactor": -2},
    {"date": "2024-06-11T00:00:00.000Z", "close": 120.0, "splitFactor": 1e9},
    {"date": "2024-06-11T00:00:00.000Z", "close": 120.0, "splitFactor": "10"},
    {"date": "2024-06-11T00:00:00.000Z", "close": None, "splitFactor": 1.0},
    {"date": "2024-06-11T00:00:00.000Z", "close": 0, "splitFactor": 1.0},
    {"date": "2024-06-11T00:00:00.000Z", "close": -5, "splitFactor": 1.0},
    {"date": "11.06.2024", "close": 120.0, "splitFactor": 1.0},
    {"close": 120.0, "splitFactor": 1.0},
    "junk",
])
def test_one_unusable_day_makes_the_whole_series_unusable(row):
    client, _ = tiingo_client({bars_url(): FakeResponse(200, ROWS + [row])})
    with pytest.raises(PriceError):
        client.daily_bars("NVDA", "2024-06-06")


@pytest.mark.parametrize("body", [{}, "x", 0, {"detail": "Error"}, []])
def test_daily_bars_wrong_shape_is_empty(body):
    client, _ = tiingo_client({bars_url(): FakeResponse(200, body)})
    assert client.daily_bars("NVDA", "2024-06-06")["bars"] == []


def test_daily_bars_cache_is_a_day_unless_a_shorter_age_is_asked(tmp_path):
    clock = Clock()
    client, session = tiingo_client({bars_url(): FakeResponse(200, ROWS)}, tmp_path, clock)
    client.daily_bars("NVDA", "2024-06-06")
    clock.now += 20 * 60
    client.daily_bars("NVDA", "2024-06-06")
    assert len(session.calls) == 1
    client.daily_bars("NVDA", "2024-06-06", max_age=prices.TTL_QUOTE)      # 20 minutes old is too old for this caller
    assert len(session.calls) == 2
    client.daily_bars("NVDA", "2024-06-06", max_age=prices.TTL_QUOTE)      # the new copy is fresh
    assert len(session.calls) == 2
    client.daily_bars("NVDA", "2024-06-06", max_age=10 ** 9)               # never longer than a day
    clock.now += 24 * 3600 + 1
    client.daily_bars("NVDA", "2024-06-06", max_age=10 ** 9)
    assert len(session.calls) == 3


def test_daily_bars_rejects_a_bad_symbol_before_any_request():
    from backend.sec_client import InvalidTicker

    client, session = tiingo_client({})
    with pytest.raises(InvalidTicker):
        client.daily_bars("../x", "2024-06-06")
    assert session.calls == []


CALENDAR_URL = (f"{prices.FINNHUB_BASE}/calendar/earnings?"
                + urlencode([("from", "2026-11-14"), ("symbol", "NVDA"), ("to", "2026-11-20")]))


def finnhub_client(routes):
    session = FakeSession(routes)
    return FinnhubClient(KEY, session=session, wall_clock=Clock(), sleep=lambda s: None), session


def test_earnings_times_request_and_fields():
    body = {"earningsCalendar": [
        {"date": "2026-11-17", "hour": "amc", "epsActual": 2.68, "symbol": "NVDA"},
        {"date": "2026-11-18", "hour": "whenever"}, {"date": "2026-11-16"}, {"date": "17.11.2026", "hour": "bmo"},
        None, 5,
    ]}
    client, session = finnhub_client({CALENDAR_URL: FakeResponse(200, body)})
    out = client.earnings_times("nvda", "2026-11-14", "2026-11-20")
    (url, kwargs), = session.calls
    assert url == CALENDAR_URL and KEY not in url and kwargs["headers"]["X-Finnhub-Token"] == KEY
    assert out == {"entries": [{"date": "2026-11-18", "hour": ""}, {"date": "2026-11-17", "hour": "amc"},
                               {"date": "2026-11-16", "hour": ""}], "fetched_at": 1_800_000_000.0}


@pytest.mark.parametrize("body", [None, [], {}, "x", {"earningsCalendar": None}, {"earningsCalendar": "x"}])
def test_earnings_times_wrong_shape_is_empty(body):
    client, _ = finnhub_client({CALENDAR_URL: FakeResponse(200, body) if body is not None else FakeResponse(200, {})})
    assert client.earnings_times("NVDA", "2026-11-14", "2026-11-20")["entries"] == []


@pytest.mark.parametrize("start, end", [("2026-11-20", "2026-11-14"), ("soon", "2026-11-20"), ("2026-11-14", "")])
def test_earnings_times_rejects_bad_dates_before_any_request(start, end):
    client, session = finnhub_client({})
    with pytest.raises(ValueError):
        client.earnings_times("NVDA", start, end)
    assert session.calls == []
