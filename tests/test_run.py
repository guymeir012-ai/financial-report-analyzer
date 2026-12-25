"""Lesson 17, step 4, the third slice: type 2 of a run (a share that at least doubled after a weak report).

The known case of the lesson, AMC after the first quarter of 2021, is in test_short_candidate.py with
the other recorded quarters. Here: the measurement of the share after the reaction day, the rule one
condition at a time, what a stored line may say, the headlines of the days of the rise, and the line
on the summary page from end to end with the reader's choice about the news.
"""
import copy
import itertools
import re
from datetime import date, datetime, timedelta

import pytest

from backend import market_calendar, sec_client
from backend import news as news_module
from backend import short_candidate as sc
from backend.app import create_app
from backend.prices import PriceError
from backend.reaction import measure_after
from backend.sec_client import SecClient
from backend.views import build_run_news_view
from tests.conftest import LATEST_ACCN, NVDA_CIK, FakeResponse, FakeSession, StubSupabase, TEST_SECRET, TEST_UA, TICKERS
from tests.test_accounts import BrowserClient, main_of, saved_page, sign_up
from tests.test_guidance_page import EXHIBIT, HIGHER, INDEX, LOWER, index_of, release
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, text_of
from tests.test_reaction_page import ANNOUNCED, Finnhub, Tiingo, bars, frozen_today, submissions_with  # noqa: F401
from tests.test_short_candidate import (EARLY, HOSTILE, NOT_GIVEN, STAGE_3_FELL, WEAK, candidate, comparison, cross, found,
                                        guidance_of, kind, plain, reaction_of, reading_of, run_of)

SETTLED = date(2026, 12, 17)
DAY = "2026-08-26"                      # the reaction day of the fixture: a Wednesday


# ---------- the share after the reaction day ----------

def trading_days(first: str, count: int) -> list[str]:
    """The `count` trading days after `first`."""
    out, day = [], date.fromisoformat(first)
    while len(out) < count:
        day = market_calendar.on_or_after(day + timedelta(days=1))
        out.append(day.isoformat())
    return out


def closes(*values, first=DAY):
    return [(day, value, 1.0) for day, value in zip(trading_days(first, len(values)), values)]


def test_the_highest_close_after_the_day_its_rise_and_the_trading_days_it_took():
    rows = closes(110.0, 150.0, 250.0, 250.0, 180.0)
    out = measure_after(rows, DAY, 100.0, SETTLED)
    assert out == {"status": "ok", "base_day": DAY, "base_close": 100.0, "peak_day": "2026-08-31", "peak_close": 250.0,
                   "rise": 1.5, "days": 3, "last_day": "2026-09-02", "last_close": 180.0,
                   "split_adjusted": False}                                  # the first day of the highest close
    # the order the provider sent them in changes nothing, and neither do the closes up to the day itself
    earlier = [("2026-08-25", 999.0, 1.0), (DAY, 100.0, 1.0)]
    assert measure_after(list(reversed(rows)) + earlier, DAY, 100.0, SETTLED) == out


def test_a_share_that_only_fell_after_the_day_is_measured_too():
    out = measure_after(closes(90.0, 80.0, 85.0), DAY, 100.0, SETTLED)
    assert (out["status"], out["peak_close"], out["days"], out["last_close"]) == ("ok", 90.0, 1, 85.0) and round(out["rise"], 3) == -0.1


def test_no_final_close_after_the_day_is_nothing_to_measure():
    assert measure_after([(DAY, 100.0, 1.0)], DAY, 100.0, SETTLED) == {"status": "none"}
    assert measure_after([], DAY, 100.0, SETTLED) == {"status": "none"}
    # a close of a day that is not final yet is not read
    rows = closes(110.0, 300.0)
    assert measure_after(rows, DAY, 100.0, date(2026, 8, 26)) == {"status": "none"}
    assert measure_after(rows, DAY, 100.0, date(2026, 8, 27))["peak_close"] == 110.0


def test_a_holiday_is_not_a_hole_and_a_missing_trading_day_is():
    days = trading_days(DAY, 9)
    assert "2026-09-07" not in days and "2026-09-08" in days                 # Labor Day
    rows = [(day, 100.0 + n, 1.0) for n, day in enumerate(days)]
    assert measure_after(rows, DAY, 100.0, SETTLED)["status"] == "ok"
    for hole in (0, 4, 7):                                                   # a hole could hide a higher close, or a split
        assert measure_after(rows[:hole] + rows[hole + 1:], DAY, 100.0, SETTLED) == {"status": "gaps"}
    assert measure_after(rows + [("2026-09-07", 500.0, 1.0)], DAY, 100.0, SETTLED) == {"status": "gaps"}   # a close on a day with no trading
    assert measure_after(rows + [rows[2]], DAY, 100.0, SETTLED) == {"status": "gaps"}                      # the same day twice


def test_a_split_after_the_day_is_not_read_as_a_move():
    # four for one on the third day: the unadjusted close drops to a quarter, and nothing happened to the share
    rows = closes(110.0, 120.0, 30.0, 32.5, 31.0)
    rows[2] = (rows[2][0], 30.0, 4.0)
    out = measure_after(rows, DAY, 100.0, SETTLED)
    assert (out["peak_day"], out["peak_close"], out["days"], out["split_adjusted"]) == (rows[3][0], 130.0, 4, True)
    assert round(out["rise"], 3) == 0.3 and out["last_close"] == 124.0     # the last close, on the share count of the day too
    # a reverse split, one for ten: the close jumps tenfold and the share did not
    rows = closes(1.1, 12.0, 9.0, first=DAY)
    rows[1] = (rows[1][0], 12.0, 0.1)
    out = measure_after(rows, DAY, 1.0, SETTLED)
    assert round(out["rise"], 3) == 0.2 and out["days"] == 2 and out["split_adjusted"] is True


@pytest.mark.parametrize("rows, day, close", [
    (None, DAY, 100.0), ("x", DAY, 100.0), ([("2026-08-27", 110.0)], DAY, 100.0), ([("2026-08-27", "110", 1.0)], DAY, 100.0),
    ([("2026-08-27", -1.0, 1.0)], DAY, 100.0), ([("2026-08-27", 110.0, 0.0)], DAY, 100.0), ([("x", 110.0, 1.0)], DAY, 100.0),
    ([("2026-08-27", float("nan"), 1.0)], DAY, 100.0), (closes(110.0), "x", 100.0), (closes(110.0), None, 100.0),
    (closes(110.0), DAY, 0.0), (closes(110.0), DAY, None), (closes(110.0), DAY, float("inf")),
])
def test_bars_that_cannot_be_read_measure_nothing(rows, day, close):
    assert measure_after(rows, day, close, SETTLED) == {"status": "gaps"}


# ---------- the rule ----------

def run(c=WEAK, guidance=NOT_GIVEN, news=None, **kwargs):
    reaction = kwargs.pop("reaction", None) or run_of()
    return candidate(c, reaction=reaction, guidance=guidance, news=news, **kwargs)


@pytest.mark.parametrize("news, status", [(sc.NO_NEWS, sc.TYPE_2), (sc.HAS_NEWS, sc.UNDECIDED), (None, sc.UNDECIDED),
                                          ("x", sc.UNDECIDED), ("", sc.UNDECIDED), (["none"], sc.UNDECIDED), (True, sc.UNDECIDED)])
def test_the_news_decides_and_only_no_reason_makes_a_candidate(news, status):
    out = run(news=news)
    assert (out["status"], out["reason"], out["asks_news"]) == (status, sc.RUN, True)
    assert out["news"] == (news if news in sc.NEWS_CHOICES else None)             # anything else is "not known"
    assert out["weak"] == {"reason": sc.REVENUE_FELL, "fall_pct": 13.2}
    assert out["run"] == {"rise": 5.5773, "days": 17, "from_day": "2021-05-07", "from_close": 9.51, "peak_day": "2021-06-02",
                          "peak_close": 9.51 * 6.5773, "last_close": 32.7, "last_day": "2021-08-06"}


def test_the_tool_never_decides_about_the_news_by_itself():
    assert sc.BY_NEWS == {sc.NO_NEWS: sc.TYPE_2, sc.HAS_NEWS: sc.UNDECIDED, None: sc.UNDECIDED}
    assert set(sc.NEWS_LABELS_HE) == set(sc.BY_NEWS) and sc.news_of("NONE") is None and sc.news_of(None) is None


@pytest.mark.parametrize("rise, said", [(0.9994, None), (0.5, None), (0.0, None), (-0.3, None), (0.9996, "100.0%"),
                                        (1.0, "100.0%"), (1.004, "100.4%"), (7.5, "750.0%")])
def test_the_question_is_raised_from_a_doubling_and_up(rise, said):
    # the owner's line of 25.12.2026, read on the figure as the page writes it; it only opens the question
    assert sc.RUN_RISE_PCT == 100.0
    out = run(reaction=run_of(rise=rise), news=sc.NO_NEWS)
    assert (out is None) == (said is None)
    if said:
        assert sc.build_candidate_view(out)["run"]["rise"] == said


@pytest.mark.parametrize("c, weak", [
    (comparison(start=6, end=5, growth=12.0, net=(50.0, -10.0)), {"reason": sc.STAGE_DROP, "from": 6, "to": 5}),
    (comparison(start=None, end=4, growth=3.0, net=(20.0, -5.0)), {"reason": sc.TURNED_TO_LOSS}),
    (comparison(start=7, end=7, growth=-4.26), {"reason": sc.REVENUE_FELL, "fall_pct": 4.3}),
])
def test_each_sign_of_a_weak_report_does_not_support_the_rise(c, weak):
    out = run(c, news=sc.NO_NEWS)
    assert (out["status"], out["reason"], out["weak"]) == (sc.TYPE_2, sc.RUN, weak)


@pytest.mark.parametrize("c", [comparison(), comparison(start=7, end=7, growth=3.0), comparison(start=4, end=5, growth=0.0)])
def test_a_report_that_is_not_weak_is_never_a_run_whatever_the_rise(c):
    # the share did not fall on the day either (5.7% up), so the card says what lesson 18 expects: not a candidate
    for out in (run(c, news=sc.NO_NEWS), run(c, reaction=run_of(rise=20.0), news=sc.NO_NEWS)):
        assert (out["status"], out["reason"]) == (sc.NOT_A_CANDIDATE, sc.NO_SIGN) and "run" not in out
    for out in (run(c, reaction=run_of(change=-0.03), news=sc.NO_NEWS), run(c, reaction=run_of(rise=20.0, change=-0.03), news=sc.NO_NEWS)):
        assert out["reason"] != sc.RUN and "run" not in out          # after a fall the cross-check speaks, never a run


def test_at_the_start_of_the_road_only_revenue_that_fell_is_a_weak_report():
    # a company before its revenue can rise like this in its own right: its losses are not a weak report
    assert run(EARLY, news=sc.NO_NEWS) is None
    growing = comparison(start=3, end=3, growth=40.0, net=(-10.0, -40.0), efficiency=(1.2, 1.9))
    assert sc.at_the_start(3, 3) and run(growing, news=sc.NO_NEWS) is None
    out = run(STAGE_3_FELL, news=sc.NO_NEWS)                                   # a cinema chain whose revenue fell 84%
    assert (out["status"], out["weak"]) == (sc.TYPE_2, {"reason": sc.REVENUE_FELL, "fall_pct": 84.2})
    # a lower stage inside the start of the road is not the sign either: the revenue that fell is, and it is the one named
    shut = run(comparison(start=3, end=1, growth=-100.0, net=(-10.0, -40.0)), news=sc.NO_NEWS)
    assert (shut["status"], shut["weak"]) == (sc.TYPE_2, {"reason": sc.REVENUE_FELL, "fall_pct": 100.0})
    assert run(comparison(start=3, end=2, growth=5.0, net=(-10.0, -40.0)), news=sc.NO_NEWS) is None


def test_a_company_that_made_a_profit_a_year_ago_is_not_at_the_start_of_the_road():
    # the stage it came from is not known, and it is known to have been a high one: a profit that turned into a loss counts
    c = comparison(start=None, end=3, growth=3.0, net=(20.0, -5.0))
    assert run(c, news=sc.NO_NEWS) is None                                     # nothing known of where it came from
    c["stage"]["from_at_least"] = 7
    assert run(c, news=sc.NO_NEWS)["weak"] == {"reason": sc.TURNED_TO_LOSS}


def test_a_split_after_the_reaction_day_raises_no_question():
    # the closes of the measurement are then not the prices the share trades at, and the page shows the price of today
    assert run(reaction=run_of(after={"split_adjusted": True}), news=sc.NO_NEWS) is None
    for unknown in (None, "no", 0):
        assert run(reaction=run_of(after={"split_adjusted": unknown}), news=sc.NO_NEWS) is None


def test_a_run_is_measured_over_four_hundred_trading_days_at_most():
    assert sc.MAX_RUN_DAYS == 400 and sc.RUN_RISE_PCT == 100.0
    assert run(reaction=run_of(days=400), news=sc.NO_NEWS)["run"]["days"] == 400
    assert run(reaction=run_of(days=401), news=sc.NO_NEWS) is None


@pytest.mark.parametrize("guidance, line", [
    (NOT_GIVEN, True),                                                         # the announcement was read: no guidance
    (guidance_of(change=-3.0, growth=None), True), (guidance_of(change=0.0, growth=None), True),
    (guidance_of(change=-0.04, growth=None), True),                            # written 0.0%: not above the quarter
    (guidance_of(change=0.06, growth=None), False), (guidance_of(change=5.0), False),      # above the reported quarter
    (guidance_of(change=-3.0, growth=None, floor=True), False),                # a floor does not say where the revenue goes
    (None, False), ({"status": "unclear"}, False),                             # nobody read it: nobody knows what it supports
])
def test_a_guidance_above_the_quarter_or_one_nobody_read_leaves_the_rise_alone(guidance, line):
    out = run(guidance=guidance, news=sc.NO_NEWS, reaction=run_of(change=0.0))
    assert (out is not None) == line
    if out:
        assert (out["status"], out["reason"]) == (sc.TYPE_2, sc.RUN)


def test_a_guidance_that_the_page_does_not_show_is_not_read():
    assert run(guidance=guidance_of(change=-3.0, growth=None), shown={"status": "unchecked"}, news=sc.NO_NEWS) is None
    assert run(guidance=NOT_GIVEN, shown=None, news=sc.NO_NEWS) is None


@pytest.mark.parametrize("change", [0.057, 0.0, 0.3])
def test_the_reaction_day_itself_may_have_gone_up_or_nowhere(change):
    out = run(reaction=run_of(change=change), news=sc.NO_NEWS)
    assert (out["status"], out["reason"], out["reaction"]) == (sc.TYPE_2, sc.RUN, change)


def test_the_first_rule_that_fits_decides_and_the_cross_check_of_the_day_comes_first():
    # a weak report and a fall on the day is type 1, whatever the share did later and whatever the news says
    for news in (None, *sc.NEWS_CHOICES):
        out = run(reaction=run_of(change=-0.12), news=news)
        assert (out["status"], out["reason"]) == (sc.TYPE_1, sc.REVENUE_FELL) and "asks_news" not in out
    # a rise on the day that the guidance explains stays "not a candidate"
    out = run(guidance=guidance_of(change=52.9, growth=None, year_ago=60.0), reaction=run_of(change=0.24), news=sc.NO_NEWS)
    assert (out["status"], out["reason"]) == (sc.NOT_A_CANDIDATE, sc.GUIDANCE_EXPLAINS)


@pytest.mark.parametrize("market", [None, *sc.MARKETS, "x"])
def test_the_state_of_the_market_has_no_part_in_a_run(market):
    assert run(news=sc.NO_NEWS, market=market) == run(news=sc.NO_NEWS)
    assert run(STAGE_3_FELL, news=sc.NO_NEWS, market=market)["status"] == sc.TYPE_2


@pytest.mark.parametrize("edit", [
    {"status": "none"}, {"status": "gaps"}, {"status": "x"}, {"rise": None}, {"rise": "5.5"}, {"rise": float("nan")},
    {"rise": float("inf")}, {"days": 0}, {"days": -3}, {"days": True}, {"days": "17"}, {"days": 17.0}, {"days": None},
    {"days": sc.MAX_RUN_DAYS + 1}, {"last_close": None}, {"last_close": 0.0}, {"last_close": "32.7"}, {"last_close": float("nan")},
])
def test_a_measurement_that_is_not_whole_raises_no_question(edit):
    assert run(reaction=run_of(after=edit), news=sc.NO_NEWS) is None


@pytest.mark.parametrize("after", [None, "x", [], {}, 5])
def test_without_the_measurement_there_is_no_line(after):
    assert run(reaction=reaction_of(change=0.057, after=after), news=sc.NO_NEWS) is None
    assert run(reaction=reaction_of(change=0.057), news=sc.NO_NEWS) is None
    assert run(reaction={**run_of(), "status": "waiting"}, news=sc.NO_NEWS) is None


def test_the_run_and_the_report_must_be_about_the_same_results():
    newer = run_of(filing={"filing_date": "2026-11-20"})
    assert run(reaction=newer, news=sc.NO_NEWS) is None
    assert run(reaction=run_of(basis="report", filing={"filing_date": "2026-11-20"}), news=sc.NO_NEWS)["status"] == sc.TYPE_2


# ---------- the words ----------

def test_the_sentence_of_a_run_under_each_answer_about_the_news():
    said = {name: kind(name)[0] for name in ("run_unknown", "run_no_reason", "run_reason", "run_at_the_start")}
    text = ("המניה עלתה 557.7% ב-17 ימי מסחר אחרי הדוח, מ-9.51 דולר ב-07.05.2021 ל-62.55 דולר ב-02.06.2021, "
            "ומאז ירדה ל-32.70 דולר בסגירה של 06.08.2021. ההכנסות ירדו ב-13.2% מול הרבעון המקביל אשתקד.")
    assert all(said[name]["text"] == text for name in ("run_unknown", "run_no_reason", "run_reason"))
    assert (said["run_unknown"]["lead"], said["run_unknown"]["join"], said["run_unknown"]["title"], said["run_unknown"]["note"]) == (
        "המניה זינקה אחרי דוח חלש, ולא ידוע אם יש לזה סיבה בחדשות, ולכן", " ", "אי אפשר להכריע לשורט", None)
    assert (said["run_reason"]["lead"], said["run_reason"]["join"], said["run_reason"]["title"], said["run_reason"]["note"]) == (
        "המניה זינקה אחרי דוח חלש, ויש לזה סיבה בחדשות, ולכן", " ", "אי אפשר להכריע לשורט", None)
    assert (said["run_no_reason"]["lead"], said["run_no_reason"]["join"], said["run_no_reason"]["title"]) == (
        "המניה זינקה אחרי דוח חלש, בלי סיבה בחדשות", ": ", "מועמדת לשורט, סוג 2 (תמחור יתר)")
    assert said["run_no_reason"]["note"] == "סיווג בלבד, לא כניסה לעסקה. כשמתפרסמת סיבה לעלייה הוא מתבטל."
    # a share that stands at its highest close has nothing to add about where it went since
    at_the_top = said["run_at_the_start"]["run"]
    assert (at_the_top["last_close"], at_the_top["last_day"]) == (None, None) and "ומאז" not in said["run_at_the_start"]["text"]
    still_there = sc.build_candidate_view(run(reaction=run_of(after={"last_close": 9.51 * 6.5773 - 0.001}), news=sc.NO_NEWS))
    assert still_there["run"]["last_close"] is None and "ומאז" not in still_there["text"]          # the same price in cents
    assert (still_there["run"]["last_day"], said["run_no_reason"]["run"]["last_day"]) == (None, "06.08.2021")
    # one trading day is written as one, and the fall of the stage and the move to a loss as the page writes them elsewhere
    assert said["run_at_the_start"]["text"].startswith("המניה עלתה 100.0% ביום מסחר אחד אחרי הדוח, מ-9.51 דולר ב-07.05.2021 ל-19.02 דולר ב-10.05.2021. ")
    dropped = sc.build_candidate_view(run(comparison(start=6, end=5, growth=12.0, net=(50.0, -10.0)), news=sc.NO_NEWS))
    assert dropped["text"].endswith("החברה ירדה משלב 6 לשלב 5.")
    lost = sc.build_candidate_view(run(comparison(start=None, end=4, growth=3.0, net=(20.0, -5.0)), news=sc.NO_NEWS))
    assert lost["text"].endswith("החברה עברה מרווח נקי להפסד נקי.")


def test_results_that_were_only_announced_are_called_results_in_a_run_too():
    first = {"comparisons": [{"basis": "announced"}]}
    newer = run_of(filing={"filing_date": "2026-11-20"})           # the reaction to the announcement of the newer quarter
    view = sc.build_candidate_view(run(None, reaction=newer, reading=first, announced={"comparison": WEAK}, news=sc.NO_NEWS))
    assert view["lead"] == "המניה זינקה אחרי תוצאות חלשות, בלי סיבה בחדשות" and "אחרי התוצאות, מ-9.51 דולר" in view["text"]
    assert "דוח" not in view["lead"] + view["text"]


@pytest.mark.parametrize("edit", [
    {"rise": 0.5}, {"rise": None}, {"days": 0}, {"days": True}, {"from_close": 0.0}, {"from_close": None},
    {"peak_close": 9.51}, {"peak_close": 1.0}, {"from_day": "x"}, {"peak_day": None}, {"peak_day": 20210602},
    {"last_close": None}, {"last_close": 0.0}, {"last_close": 70.0}, {"last_close": "32.70"},      # above the highest close
    {"last_day": None}, {"last_day": 20210806}, {"last_day": "x"}, {"last_day": "2021-06-01"},     # before the highest close
])
def test_a_run_whose_numbers_are_not_a_run_is_no_line(edit):
    result = run(news=sc.NO_NEWS)
    result["run"].update(edit)
    assert sc.build_candidate_view(result) is None


@pytest.mark.parametrize("edit", [{"asks_news": False}, {"asks_news": None}, {"news": sc.HAS_NEWS}, {"news": None},
                                  {"status": sc.NOT_A_CANDIDATE}, {"status": sc.TYPE_1}, {"weak": {}}, {"weak": None},
                                  {"run": None}, {"run": "x"}])
def test_a_run_line_that_the_rules_do_not_give_is_no_line(edit):
    assert sc.build_candidate_view(run(news=sc.NO_NEWS) | edit) is None


# ---------- a line read back from a saved analysis ----------

@pytest.mark.parametrize("edit", [
    {"news": sc.HAS_NEWS}, {"news": None}, {"news": "x"}, {"news": [sc.NO_NEWS]},          # not the classification of that answer
    {"status": sc.UNDECIDED}, {"status": sc.NOT_A_CANDIDATE}, {"status": sc.TYPE_1},
    {"weak": None}, {"weak": {}}, {"weak": {"reason": sc.STAGE_DROP, "from": 6, "to": 5}}, {"weak": {"reason": "x"}},
    {"weak": {"reason": sc.REVENUE_FELL, "fall": HOSTILE}}, {"run": None}, {"run": "x"}, {"run": {}},
])
def test_a_stored_run_line_that_was_changed_is_not_shown(edit):
    view, reaction, guidance, reading = kind("run_no_reason")
    assert sc.clean_candidate_view(copy.deepcopy(view) | edit, reaction, guidance, reading) is None


@pytest.mark.parametrize("edit", [
    {"rise": "99.9%"}, {"rise": "560.0%"}, {"rise": "100.0%"}, {"rise": "557.7"}, {"rise": HOSTILE}, {"rise": 557.7},
    {"days": 16}, {"days": 18}, {"days": True}, {"days": "17"}, {"days": 0},              # not the trading days between the two dates
    {"from_day": "06.05.2021"}, {"from_day": HOSTILE}, {"from_close": "9.50"}, {"from_close": HOSTILE},     # not the block above
    {"peak_close": "9.00"}, {"peak_close": "9.51"}, {"peak_close": "70.00"}, {"peak_close": HOSTILE},
    {"peak_day": "05.06.2021"}, {"peak_day": "31.05.2021"},                               # a Saturday, and Memorial Day
    {"peak_day": "06.05.2021"}, {"peak_day": "07.05.2021"}, {"peak_day": "02.06.2031"}, {"peak_day": "2021-06-02"},
    {"last_close": "62.55"}, {"last_close": "70.00"}, {"last_close": "0.00"}, {"last_close": HOSTILE}, {"last_close": 32.7},
    {"last_close": None}, {"last_day": None}, {"last_day": HOSTILE}, {"last_day": "2021-08-06"},   # one without the other
    {"last_day": "02.06.2021"}, {"last_day": "01.06.2021"}, {"last_day": "07.08.2021"}, {"last_day": "06.08.2031"},
])
def test_the_numbers_of_a_stored_run_must_be_ones_a_run_can_have(edit):
    view, reaction, guidance, reading = kind("run_no_reason")
    stored = copy.deepcopy(view)
    stored["run"].update(edit)
    assert sc.clean_candidate_view(stored, reaction, guidance, reading) is None


def test_a_stored_run_may_stand_at_its_highest_close_or_under_it():
    view, reaction, guidance, reading = kind("run_no_reason")
    for now, day, said in ((None, None, "ב-02.06.2021. "),
                           ("10.00", "03.06.2021", "ב-02.06.2021, ומאז ירדה ל-10.00 דולר בסגירה של 03.06.2021. ")):
        stored = copy.deepcopy(view)
        stored["run"].update({"last_close": now, "last_day": day})
        assert said in sc.clean_candidate_view(stored, reaction, guidance, reading)["text"]


def test_a_stored_run_starts_at_the_close_that_the_reaction_block_shows():
    view, reaction, guidance, reading = kind("run_no_reason")
    for other in ({"day": "06.05.2021"}, {"close": "9.52"}, {"day": None}, {"close": None}):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction | other, guidance, reading) is None
    # the day itself may have gone any way: the run is measured after it
    for direction, size in (("down", "2.0%"), ("up", "30.0%"), ("flat", "0.0%")):
        moved = reaction | {"change": size, "direction": direction}
        stored = copy.deepcopy(view) | {"reaction": {"change": size, "direction": direction}}
        assert sc.clean_candidate_view(stored, moved, guidance, reading)["status"] == sc.TYPE_2


def test_a_stored_run_needs_a_guidance_beside_it_that_does_not_support_the_rise():
    view, reaction, _, reading = kind("run_no_reason")
    for guidance in (None, {"status": "unchecked"}, {"status": "unclear"}, found("5.0%", "up"), found("3.0%", "down", floor=True)):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    # a rise too small for the rules to count (the page writes it with two decimals) supports nothing
    for guidance in ({"status": "none"}, found("3.0%", "down"), found("0.0%", "flat"), found("0.04%", "up")):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) == view
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, found("0.1%", "up"), reading) is None


@pytest.mark.parametrize("stage, went, stands", [
    ((6, 6), "down", True), ((3, 3), "down", True), ((1, 3), "down", True), ((None, 6), "down", True),
    ((6, 6), "up", False), ((6, 6), "flat", False), ((6, 6), None, False),              # the page does not show revenue that fell
    ((6, 5), "down", False),                                                            # a fall of a stage says it all
])
def test_a_stored_run_needs_the_weak_report_on_the_page(stage, went, stands):
    view, reaction, guidance, _ = kind("run_no_reason")
    reading = {"comparisons": [{"basis": "quarter", "stage": {"from": stage[0], "to": stage[1]},
                                "rows": [{"key": "revenue", "change": {"direction": went, "text": "-13.2%"}}]}]}
    assert (sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) == view) == stands


@pytest.mark.parametrize("written, stands", [
    ("-13.2%", True), ("−13.2%", True), ("-13.24%", True), ("-13.3%", False), ("-99.9%", False), ("-1.3%", False),
    ("13.2", True), (None, False), ("אין נתון", False), (13.2, False), ("", False),
])
def test_the_fall_of_a_stored_run_is_the_one_the_table_of_the_page_shows(written, stands):
    view, reaction, guidance, reading = kind("run_no_reason")
    reading = copy.deepcopy(reading)
    reading["comparisons"][0]["rows"][0]["change"]["text"] = written
    assert (sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) == view) == stands
    # and a fall that the line itself was given is not the one of the table
    for fall in ("99.9%", "557.7%", "13.3%"):
        stored = copy.deepcopy(view) | {"weak": {"reason": sc.REVENUE_FELL, "fall": fall}}
        assert sc.clean_candidate_view(stored, reaction, guidance, kind("run_no_reason")[3]) is None


def test_every_run_line_that_the_rules_give_comes_back_as_it_was_written():
    lines = 0
    stages = (None, 1, 2, 3, 4, 5, 6, 7)
    for start, end, growth, net, floor in itertools.product(
            stages, stages[1:], (None, -100.0, -84.2, -13.24, -0.06, -0.04, 0.0, 3.0),
            ((None, None), (20.0, -5.0), (-20.0, -5.0), (20.0, 5.0), (0.04, -0.04), (None, -5.0)), (None, 3, 7)):
        c = comparison(start=start, end=end, growth=growth, net=net)
        c["stage"]["from_at_least"] = floor
        for news in (None, sc.NO_NEWS, sc.HAS_NEWS):
            out = run(c, news=news)
            if out is None or out["reason"] != sc.RUN:
                continue
            lines += 1
            view = sc.build_candidate_view(out)
            reading = reading_of(c)
            reading["comparisons"][0]["stage"]["from_min"] = floor
            assert sc.clean_candidate_view(copy.deepcopy(view), kind("run_no_reason")[1], {"status": "none"}, reading) == view
    assert lines > 10_000


def test_a_stored_run_on_a_profit_that_turned_into_a_loss_needs_it_in_the_table():
    c = comparison(start=None, end=4, growth=3.0, net=(20.0, -5.0))
    view = sc.build_candidate_view(run(c, news=sc.NO_NEWS))
    reaction, guidance = kind("run_no_reason")[1:3]
    assert view["weak"] == {"reason": sc.TURNED_TO_LOSS}
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading_of(c)) == view
    # the table shows two losses, two profits, nothing, or revenue that fell (which the rules name first)
    for other in (comparison(start=None, end=4, growth=3.0, net=(-20.0, -5.0)), comparison(start=None, end=4, growth=3.0),
                  comparison(start=None, end=4, growth=3.0, net=(None, -5.0)), comparison(start=None, end=4, growth=-3.0, net=(20.0, -5.0))):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading_of(other)) is None
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, {"comparisons": [{"basis": "quarter", "stage": {
        "from": None, "to": 4}, "rows": [{"key": "revenue", "change": {"direction": "up"}}, {"key": "net_income", "prior": "20", "current": "-5"}]}]}) is None


def test_at_the_start_a_stored_run_stands_only_on_revenue_that_fell():
    view, reaction, guidance, reading = kind("run_at_the_start")
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) == view
    for weak in ({"reason": sc.TURNED_TO_LOSS}, {"reason": sc.STAGE_DROP, "from": 3, "to": 3}):
        assert sc.clean_candidate_view(copy.deepcopy(view) | {"weak": weak}, reaction, guidance, reading) is None


# ---------- the headlines of the days of the rise ----------

def stamp(day: str, hour: int = 12) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").timestamp())


def article(n, day, headline, url=None, source="Reuters"):
    return {"id": n, "timestamp": stamp(day), "headline": headline, "source": source,
            "url": f"https://www.reuters.com/a{n}" if url is None else url}


NEWS = [article(1, "2026-09-01", "Nvidia shares surge again"), article(2, "2026-09-07", "Why is Nvidia stock up today"),
        article(3, "2026-08-20", "Before the results"), article(4, "2026-09-20", "After the highest close")]
TODAY = date(2026, 12, 17)


def test_the_headlines_are_those_of_the_days_of_the_rise_newest_first():
    finnhub = Finnhub(news=NEWS)
    out = news_module.build_run_news("NVDA", "2026-08-26", "2026-09-08", finnhub, today=TODAY)
    assert (out["status"], out["provider"], out["period"]) == ("ok", "Finnhub", {"start": "2026-08-26", "end": "2026-09-08"})
    assert [a["headline"] for a in out["articles"]] == ["Why is Nvidia stock up today", "Nvidia shares surge again"]
    assert finnhub.calls == [("company_news", "NVDA", "2026-08-26", "2026-09-08")]
    view = build_run_news_view(out)
    assert (view["status"], view["period"]) == ("ok", {"start": "26.08.2026", "end": "08.09.2026"})
    assert [a["headline"] for a in view["top"]] == ["Why is Nvidia stock up today", "Nvidia shares surge again"] and view["more"] == []


def test_days_further_back_than_the_source_keeps_are_not_asked_for():
    finnhub = Finnhub(news=NEWS)
    out = news_module.build_run_news("AMC", "2021-05-07", "2021-06-02", finnhub, today=TODAY)
    assert (out["status"], out["articles"], finnhub.calls) == ("old", [], [])
    assert build_run_news_view(out)["status_he"] == "לימים האלה אין כותרות: המקור שומר כתבות של השנה האחרונה בלבד."
    edge = TODAY - timedelta(days=news_module.RUN_NEWS_KEPT_DAYS)
    assert news_module.build_run_news("NVDA", edge.isoformat(), TODAY.isoformat(), Finnhub(), today=TODAY)["status"] == "empty"
    before = (edge - timedelta(days=1)).isoformat()
    assert news_module.build_run_news("NVDA", before, TODAY.isoformat(), Finnhub(), today=TODAY)["status"] == "old"


def test_no_articles_and_a_source_that_failed_are_said_as_they_are():
    empty = news_module.build_run_news("NVDA", "2026-08-26", "2026-09-08", Finnhub(news=[NEWS[2]]), today=TODAY)
    assert (empty["status"], empty["status_he"]) == ("empty", "לא התקבלו כתבות לימים האלה.")
    failed = news_module.build_run_news("NVDA", "2026-08-26", "2026-09-08", Finnhub(news_error=PriceError(status=429)), today=TODAY)
    assert failed["status"] == "unavailable" and failed["articles"] == []
    assert news_module.build_run_news("NVDA", "2026-08-26", "2026-09-08", None, today=TODAY)["status"] == "unavailable"
    for start, end in (("x", "2026-09-08"), (None, None), ("2026-09-08", "2026-08-26"), (20260826, "2026-09-08")):
        assert news_module.build_run_news("NVDA", start, end, Finnhub(news=NEWS), today=TODAY)["status"] == "unavailable"


def test_the_headlines_pass_the_same_rules_as_the_news_section():
    hostile = [article(1, "2026-09-01", f"Up {HOSTILE}"), article(2, "2026-09-02", "Buy Nvidia now before it doubles"),
               article(3, "2026-09-03", "A plain headline", url="javascript:alert(1)"), {"headline": "no time"},
               article(5, "2026-09-04", "")]
    out = news_module.build_run_news("NVDA", "2026-08-26", "2026-09-08", Finnhub(news=hostile), today=TODAY)
    view = build_run_news_view(out)
    rows = view["top"]
    assert len(rows) == 3 and view["any_hidden"] is True
    assert rows[0]["headline"] == "A plain headline" and rows[0]["url"] is None
    assert rows[1]["hidden"] is True and rows[1]["headline"] is None                    # a headline that calls for action
    assert rows[2]["headline"].startswith("Up ") and rows[2]["url"] == "https://www.reuters.com/a1"     # escaped by the page


def test_five_headlines_are_open_and_the_rest_are_folded():
    many = [article(n, "2026-09-01", f"Headline number {n}") for n in range(1, 13)]
    view = build_run_news_view(news_module.build_run_news("NVDA", "2026-08-26", "2026-09-08", Finnhub(news=many), today=TODAY))
    assert len(view["top"]) == 5 and len(view["more"]) == 7 and view["capped"] is False


@pytest.mark.parametrize("count, capped", [(news_module.PROVIDER_FULL_ANSWER - 1, False), (news_module.PROVIDER_FULL_ANSWER, True)])
def test_an_answer_as_long_as_the_source_gives_may_be_missing_the_first_days(count, capped):
    # the source answers from the newest back: a full answer may have stopped before the first days of the rise
    full = [article(n, "2026-09-08", f"Headline number {n}") for n in range(1, count + 1)]
    out = news_module.build_run_news("NVDA", "2026-08-26", "2026-09-08", Finnhub(news=full), today=TODAY)
    assert out["provider_capped"] is capped and build_run_news_view(out)["capped"] is capped
    elsewhere = [article(n, "2026-10-08", f"Headline number {n}") for n in range(1, count + 1)]     # none of them in the days
    out = news_module.build_run_news("NVDA", "2026-08-26", "2026-09-08", Finnhub(news=elsewhere), today=TODAY)
    assert (out["status"], build_run_news_view(out)["capped"]) == ("empty", capped)


@pytest.mark.parametrize("block", [None, "x", [], {}, {"status": "x"}, {"status": ["ok"]}])
def test_anything_that_is_not_a_list_of_headlines_shows_no_list(block):
    assert build_run_news_view(block) is None


# ---------- the line on the page ----------

NO_GUIDANCE = release("Gross margin is expected to be 72.0%.")


def fallen(nvda_facts):
    """The fixture company with revenue well under the same quarter a year earlier, and still at a profit."""
    facts = copy.deepcopy(nvda_facts)
    for fact in facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]:
        if fact["accn"] == LATEST_ACCN and (fact.get("start"), fact["end"]) == ("2025-04-28", "2025-07-27"):
            fact["val"] = fact["val"] * 5
    return facts


def ran(peak=3.0, reaction_close=230.0):
    """The fixture's closes, and after the reaction day (26.8.2026) one and a half times its close, with one close of
    `peak` times it on 8.9.2026: eight trading days later, Labor Day between them."""
    rows = []
    for day, close, factor in bars(reaction_close=reaction_close, until="2026-09-18"):
        if day > DAY:
            if not market_calendar.is_trading_day(date.fromisoformat(day)):
                continue
            close = reaction_close * (peak if day == "2026-09-08" else 1.5)
        rows.append((day, close, factor))
    return rows


def run_site(nvda_submissions, nvda_facts, nvda_announced, document=NO_GUIDANCE, rows=None, news=NEWS, finnhub=None, weak=True,
             **kwargs):
    """(the app, the news source): the company whose revenue fell, a share that tripled after the day, and headlines."""
    facts = fallen(nvda_facts) if weak else copy.deepcopy(nvda_facts)
    gaap = facts["facts"]["us-gaap"]
    for tag, entries in nvda_announced["year_ago_facts"].items():
        gaap.setdefault(tag, {"units": {}})["units"].setdefault("USD", []).extend(copy.deepcopy(entries))
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, submissions_with(nvda_submissions, ANNOUNCED)),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, facts),
        INDEX: FakeResponse(200, content=index_of("q2fy27pr.htm").encode()),
        EXHIBIT: FakeResponse(200, content=document.encode("utf-8"))})
    finnhub = finnhub or Finnhub(news=news)
    app = create_app(SecClient(TEST_UA, session=session, min_interval=0), finnhub=finnhub,
                     tiingo=Tiingo(ran() if rows is None else rows), **kwargs)
    return app, finnhub


@pytest.fixture
def today(monkeypatch, frozen_today):  # noqa: F811
    """The reaction and the age of the headlines are both read as of 17.12.2026."""
    def set_today(day: date):
        frozen_today(day)
        monkeypatch.setattr(news_module, "_today", lambda: day)
    set_today(TODAY)
    return set_today


def get(app, query=""):
    resp = app.test_client().get("/summary/NVDA" + query)
    assert resp.status_code == 200
    return text_of(resp)


def chooser(html: str) -> str | None:
    card = cross(html) or ""
    asked = re.search(r'<nav class="market" aria-label="סיבה לעלייה בחדשות">.*?</nav>', card, re.S)
    return asked.group(0) if asked else None


def chips(html: str) -> list[tuple[str, str, bool]]:
    return [(href, label, bool(current)) for href, current, label in
            re.findall(r'<a class="market-chip" href="([^"]*)"( aria-current="true")?>([^<]*)</a>', chooser(html) or "")]


TEXT = ("המניה עלתה 200.0% ב-8 ימי מסחר אחרי הדוח, מ-230.00 דולר ב-26.08.2026 ל-690.00 דולר ב-08.09.2026, "
        "ומאז ירדה ל-345.00 דולר בסגירה של 18.09.2026. ההכנסות ירדו ב-58.8% מול הרבעון המקביל אשתקד.")


def test_a_run_after_a_weak_report_asks_about_the_news_and_decides_nothing_until_answered(nvda_submissions, nvda_facts,
                                                                                         nvda_announced, today):
    app, finnhub = run_site(nvda_submissions, nvda_facts, nvda_announced)
    html = get(app)
    shown = cross(html)
    assert 'data-status="undecided" data-reason="run"' in shown and '<h2 class="say-label">סיווג לשורט</h2>' in shown
    assert ('<p class="say-lead">המניה זינקה אחרי דוח חלש, ולא ידוע אם יש לזה סיבה בחדשות, ולכן '
            '<mark>אי אפשר להכריע לשורט</mark></p>') in shown
    assert TEXT in plain(shown) and 'class="cross-note"' not in shown and plain(shown).count("להכריע") == 1
    assert chips(html) == [("/summary/NVDA?news=none#candidate", "אין סיבה", False),
                           ("/summary/NVDA?news=found#candidate", "יש סיבה", False),
                           ("/summary/NVDA#candidate", "לא ידוע", True)]
    assert 'aria-label="מצב השוק"' not in html                                  # the market has no part in a run
    # the headlines of the days of the rise, in the card, from the reaction day to the day of the highest close
    assert "כותרות מימי העלייה, 26.08.2026 עד 08.09.2026 מקור Finnhub" in plain(shown)
    assert shown.index("Why is Nvidia stock up today") < shown.index("Nvidia shares surge again")
    assert "Before the results" not in shown and "After the highest close" not in shown
    assert ("company_news", "NVDA", "2026-08-26", "2026-09-08") in finnhub.calls
    assert shown.index('class="run-news"') < shown.index('class="market"')
    assert html.index('id="reaction"') < html.index('id="candidate"') < html.index('id="conclusions"')


@pytest.mark.parametrize("query, status, lead, note", [
    ("?news=none", "type2", "המניה זינקה אחרי דוח חלש, בלי סיבה בחדשות: <mark>מועמדת לשורט, סוג 2 (תמחור יתר)</mark>",
     "סיווג בלבד, לא כניסה לעסקה. כשמתפרסמת סיבה לעלייה הוא מתבטל."),
    ("?news=found", "undecided", "המניה זינקה אחרי דוח חלש, ויש לזה סיבה בחדשות, ולכן <mark>אי אפשר להכריע לשורט</mark>", None),
])
def test_the_answer_about_the_news_decides_on_the_page(nvda_submissions, nvda_facts, nvda_announced, today, query, status, lead, note):
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced)
    shown = cross(get(app, query))
    assert f'data-status="{status}" data-reason="run"' in shown and f'<p class="say-lead">{lead}</p>' in shown
    assert TEXT in plain(shown)
    assert (f'<p class="cross-note">{note}</p>' in shown) if note else ('class="cross-note"' not in shown)
    assert [current for _, _, current in chips(shown)] == [query == "?news=none", query == "?news=found", False]
    assert "Why is Nvidia stock up today" in shown                              # the headlines stay beside the answer


@pytest.mark.parametrize("query", ["?news=x", "?news=", "?news=NONE", "?news=none&news=found&x=1", "?market=weak", "?news[]=none"])
def test_an_answer_that_is_not_one_of_the_two_is_not_known(nvda_submissions, nvda_facts, nvda_announced, today, query):
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced)
    plain_page, asked = cross(get(app)), cross(get(app, query))
    if query.startswith("?news=none"):
        assert 'data-status="type2"' in asked                                   # the first value is the one that is read
    else:
        assert asked == plain_page


def test_the_market_changes_nothing_under_a_run(nvda_submissions, nvda_facts, nvda_announced, today):
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced)
    assert cross(get(app, "?news=none&market=bull")) == cross(get(app, "?news=none"))


def test_a_guidance_above_the_quarter_explains_the_rise_and_no_headlines_are_asked_for(nvda_submissions, nvda_facts,
                                                                                       nvda_announced, today):
    app, finnhub = run_site(nvda_submissions, nvda_facts, nvda_announced, document=HIGHER)
    html = get(app, "?news=none")
    shown = cross(html)
    assert 'data-status="not_candidate" data-reason="guidance_explains"' in shown
    assert chooser(html) is None and 'class="run-news"' not in html
    assert [call for call in finnhub.calls if call[0] == "company_news" and call[2] == "2026-08-26"] == []


def test_a_guidance_under_the_quarter_does_not_support_the_rise(nvda_submissions, nvda_facts, nvda_announced, today):
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    assert 'data-status="type2" data-reason="run"' in cross(get(app, "?news=none"))


def test_a_share_that_did_not_double_and_a_report_that_is_not_weak_leave_the_page_as_it_was(nvda_submissions, nvda_facts,
                                                                                            nvda_announced, today):
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced, rows=ran(peak=1.99))
    html = get(app, "?news=none")
    assert cross(html) is None and 'class="run-news"' not in html and "כותרות מימי העלייה" not in html
    # the same tripling after a report whose revenue doubled: a rise that the report supports. Nothing about a run,
    # and since 25.12.2026 the card says that the share is not a candidate (tests/test_no_sign.py)
    strong, finnhub = run_site(nvda_submissions, nvda_facts, nvda_announced, weak=False)
    html = get(strong, "?news=none")
    shown = cross(html)
    assert 'data-status="not_candidate" data-reason="no_sign"' in shown and chooser(shown) is None
    assert "המניה עלתה" in html and 'class="run-news"' not in html and "כותרות מימי העלייה" not in html
    assert [call for call in finnhub.calls if call[0] == "company_news" and call[2] == "2026-08-26"] == []


def test_a_fall_on_the_day_after_a_weak_report_is_type_1_whatever_came_later(nvda_submissions, nvda_facts, nvda_announced, today):
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced, rows=ran(reaction_close=180.0))
    shown = cross(get(app, "?news=none"))
    assert 'data-status="type1"' in shown and chooser(shown) is None and 'class="run-news"' not in shown


def test_a_hole_in_the_closes_after_the_day_raises_no_question(nvda_submissions, nvda_facts, nvda_announced, today):
    rows = [row for row in ran() if row[0] != "2026-09-02"]
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced, rows=rows)
    html = get(app, "?news=none")
    assert cross(html) is None and 'id="reaction"' in html


CAPPED_HE = "Finnhub מחזיר עד כ- 250 כתבות בבקשה, מהחדשה לישנה. ייתכן שכתבות מהימים הראשונים של העלייה לא התקבלו."


@pytest.mark.parametrize("day, status", [("2026-09-08", "ok"), ("2026-10-08", "empty")])
def test_a_list_that_may_be_cut_says_so_under_the_headlines(nvda_submissions, nvda_facts, nvda_announced, today, day, status):
    squeeze = lambda text: re.sub(r"\s+", "", text)                                      # noqa: E731
    full = [article(n, day, f"Headline number {n}") for n in range(1, news_module.PROVIDER_FULL_ANSWER + 1)]
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced, news=full)
    shown = cross(get(app, "?news=none"))
    assert f'class="run-news" data-status="{status}"' in shown and squeeze(CAPPED_HE) in squeeze(plain(shown))
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced, news=full[:-1])
    assert "לא התקבלו." not in plain(cross(get(app, "?news=none"))).replace("לא התקבלו כתבות לימים האלה.", "")


def test_a_split_after_the_reaction_day_leaves_the_page_as_it_was(nvda_submissions, nvda_facts, nvda_announced, today):
    rows = ran()
    cut = next(i for i, row in enumerate(rows) if row[0] == "2026-09-10")
    rows[cut] = (rows[cut][0], rows[cut][1] / 10, 10.0)                                 # ten shares for one, after the peak
    rows[cut + 1:] = [(day, close / 10, factor) for day, close, factor in rows[cut + 1:]]
    app, finnhub = run_site(nvda_submissions, nvda_facts, nvda_announced, rows=rows)
    html = get(app, "?news=none")
    assert 'data-reason="run"' not in html and chips(html) == []
    assert [call for call in finnhub.calls if call[0] == "company_news" and call[2] == "2026-08-26"] == []


def test_old_days_show_no_headlines_and_the_choice_stays(nvda_submissions, nvda_facts, nvda_announced, today):
    app, finnhub = run_site(nvda_submissions, nvda_facts, nvda_announced)
    today(date(2027, 12, 1))
    html = get(app, "?news=none")
    shown = cross(html)
    assert 'data-status="type2" data-reason="run"' in shown and len(chips(html)) == 3
    assert 'class="run-news" data-status="old"' in shown and "מקור Finnhub" not in plain(shown)
    assert "לימים האלה אין כותרות: המקור שומר כתבות של השנה האחרונה בלבד." in plain(shown)
    assert [call for call in finnhub.calls if call[0] == "company_news" and call[2] == "2026-08-26"] == []


@pytest.mark.parametrize("finnhub, status, said", [
    (Finnhub(news=[NEWS[2]]), "empty", "לא התקבלו כתבות לימים האלה."),
    (Finnhub(news_error=PriceError(status=500)), "unavailable", None),
])
def test_no_headlines_and_a_source_that_failed_leave_the_line_and_the_choice(nvda_submissions, nvda_facts, nvda_announced, today,
                                                                             finnhub, status, said):
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced, finnhub=finnhub)
    html = get(app, "?news=none")
    shown = cross(html)
    assert 'data-status="type2" data-reason="run"' in shown and len(chips(html)) == 3
    assert f'class="run-news" data-status="{status}"' in shown and '<ul class="news-list">' not in shown
    if said:
        assert said in plain(shown)
    assert not any(leak in html for leak in LEAKS)


def test_a_crash_in_the_headlines_never_breaks_the_page(nvda_submissions, nvda_facts, nvda_announced, today, monkeypatch, caplog):
    import backend.app as app_module

    def boom(*args, **kwargs):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(app_module, "build_run_news", boom)
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced)
    html = get(app, "?news=none")
    shown = cross(html)
    assert 'data-status="type2" data-reason="run"' in shown and len(chips(html)) == 3 and 'class="run-news"' not in shown
    assert "secret detail" not in html and not any(leak in html for leak in LEAKS)
    assert "The headlines of a run failed" in caplog.text


def test_hostile_headlines_cannot_reach_the_page(nvda_submissions, nvda_facts, nvda_announced, today):
    hostile = [article(1, "2026-09-01", f"Up {HOSTILE}", source=HOSTILE),
               article(2, "2026-09-02", "Buy Nvidia now before it doubles"),
               article(3, "2026-09-03", "A plain headline", url="javascript:alert(1)"),
               article(4, "2026-09-04", "Another one", url="http://evil.example/x")]
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced, news=hostile)
    html = get(app, "?news=none")
    shown = cross(html)
    assert "<img" not in html and "javascript:" not in html and "evil.example" not in html
    assert "Up &lt;img src=x onerror=alert(1)&gt;" in shown                   # written as text, never as a tag
    assert "Buy Nvidia" not in html and "הכותרת לא מוצגת" in shown
    assert "כותרת שקוראת לפעולה במניה לא מוצגת. הקישור לכתבה נשאר." in plain(shown)
    assert not any(word in html for word in FORBIDDEN_WORDS)


def test_the_page_keeps_its_rules_with_a_run_on_it(nvda_submissions, nvda_facts, nvda_announced, today):
    many = NEWS + [article(n, "2026-09-02", f"Headline number {n}") for n in range(10, 20)]
    app, _ = run_site(nvda_submissions, nvda_facts, nvda_announced, news=many)
    for query in ("", "?news=none", "?news=found"):
        resp = app.test_client().get("/summary/NVDA" + query)
        html = text_of(resp)
        shown = cross(html)
        assert shown and "style=" not in shown and "<script" not in html
        assert "script-src 'none'" in resp.headers["Content-Security-Policy"]
        assert not any(word in html for word in FORBIDDEN_WORDS) and not any(leak in html for leak in LEAKS)
        assert "—" not in shown and "–" not in shown and "None" not in plain(shown)
        # five headlines are open and the rest are folded; every link out of the page is a checked news link
        assert shown.count('<li class="news-item"') == 12 and "עוד 7 כתבות" in plain(shown)
        for tag in re.findall(r"<a [^>]*>", shown):
            href = re.search(r'href="([^"]+)"', tag).group(1)
            if href.startswith("/summary/NVDA"):
                assert 'class="market-chip"' in tag
            else:
                assert href.startswith("https://www.reuters.com/") and 'rel="noopener noreferrer nofollow"' in tag


# ---------- the line in a saved analysis ----------

def signed_in(nvda_submissions, nvda_facts, nvda_announced, **kwargs):
    stub = StubSupabase()
    app, finnhub = run_site(nvda_submissions, nvda_facts, nvda_announced, supabase=stub, session_secret=TEST_SECRET, **kwargs)
    app.test_client_class = BrowserClient
    http = app.test_client()
    sign_up(http)
    return http, stub, finnhub


def line_of(html: str) -> str:
    """The card without the headlines and the choice: what a saved analysis keeps of it."""
    card = cross(html) or ""
    card = re.sub(r'<div class="run-news".*?</div>\s*(?=<nav|</section>)', "", card, flags=re.S)
    return re.sub(r">\s+<", "><", re.sub(r'<nav class="market".*?</nav>', "", card, flags=re.S))


@pytest.mark.parametrize("query, status, news", [("?news=none", "type2", "none"), ("?news=found", "undecided", "found"),
                                                 ("", "undecided", None)])
def test_a_saved_page_keeps_the_line_and_the_answer_and_offers_no_choice(nvda_submissions, nvda_facts, nvda_announced, today,
                                                                         query, status, news):
    http, stub, _ = signed_in(nvda_submissions, nvda_facts, nvda_announced)
    seen = text_of(http.get("/summary/NVDA" + query))
    stored = stub.rows[0]["snapshot"]
    assert (stored["c"]["status"], stored["c"]["reason"], stored["c"]["news"]) == (status, "run", news)
    assert "h" not in stored and "Why is Nvidia" not in str(stored)             # the headlines are not part of a saved analysis
    resp = saved_page(http, stub)
    saved = main_of(text_of(resp))
    assert resp.status_code == 200 and line_of(saved) == line_of(seen) and TEXT in plain(cross(saved))
    assert chooser(saved) is None and 'class="run-news"' not in saved and "/summary/NVDA?news=" not in saved


def test_a_hostile_stored_run_cannot_reach_the_page(nvda_submissions, nvda_facts, nvda_announced, today):
    http, stub, _ = signed_in(nvda_submissions, nvda_facts, nvda_announced)
    seen = text_of(http.get("/summary/NVDA?news=none"))
    stored = stub.rows[0]["snapshot"]["c"]
    stored.update(title=HOSTILE, lead="Sell everything now", text="<script>alert(1)</script>", note=f"{HOSTILE} קנייה",
                  url="https://evil.example/", href="javascript:alert(1)")
    html = main_of(text_of(saved_page(http, stub)))
    assert "onerror" not in html and "evil.example" not in html and "<script" not in html and "javascript:" not in html
    assert not any(word in html for word in FORBIDDEN_WORDS) and line_of(html) == line_of(seen)
    stored["run"]["rise"] = HOSTILE
    assert cross(main_of(text_of(saved_page(http, stub)))) is None


@pytest.mark.parametrize("change", [
    lambda snap: snap["c"].update(news="found"),                             # an answer that does not give this classification
    lambda snap: snap["c"]["run"].update(rise="900.0%"),                     # not the rise of the two prices
    lambda snap: snap["c"]["run"].update(days=3),
    lambda snap: snap["c"]["run"].update(from_close="100.00"),               # not the close of the reaction block
    lambda snap: snap["r"].update(close="231.00"),
    lambda snap: snap["r"].update(day="25.08.2026"),
    lambda snap: snap.pop("r"),
    lambda snap: snap["n"]["comparisons"][0].update(basis="annual"),
    lambda snap: snap["c"].update(status="type3"),
])
def test_a_stored_run_that_lost_its_ground_is_dropped_and_the_page_stands(nvda_submissions, nvda_facts, nvda_announced, today, change):
    http, stub, _ = signed_in(nvda_submissions, nvda_facts, nvda_announced)
    http.get("/summary/NVDA?news=none")
    change(stub.rows[0]["snapshot"])
    resp = saved_page(http, stub)
    html = main_of(text_of(resp))
    assert resp.status_code == 200 and cross(html) is None and 'id="conclusions"' in html


def test_a_page_opened_from_another_site_is_not_saved_and_the_save_link_keeps_the_answer(nvda_submissions, nvda_facts,
                                                                                         nvda_announced, today):
    http, stub, _ = signed_in(nvda_submissions, nvda_facts, nvda_announced)
    html = text_of(http.get("/summary/NVDA?news=none", headers={"Sec-Fetch-Site": "cross-site"}))
    assert stub.rows == [] and 'data-status="type2"' in cross(html)
    assert 'data-state="skipped"' in html and '<a href="/summary/NVDA?news=none">שמירה</a>' in html
    plain_page = text_of(http.get("/summary/NVDA?news=x", headers={"Sec-Fetch-Site": "cross-site"}))
    assert '<a href="/summary/NVDA">שמירה</a>' in plain_page and stub.rows == []
