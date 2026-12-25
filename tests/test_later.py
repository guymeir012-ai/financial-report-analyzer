"""Where the share went after the results: a week and a month after the reaction day, in the "market reaction" block.

The known cases are four reports of the teacher's archive, with the closes recorded from the price provider:
the archive tells of each what the share did in the week or the month after it, and the block has to say the same.
Then the measurement on made-up closes (what is left out and when), the rows on the page, and the stored page.
"""
import json
import random
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from backend import market_calendar
from backend.reaction import measure_later
from backend.views import _later_rows, build_reaction_view, clean_reaction_view, format_date, format_price
from tests.conftest import TEST_SECRET, StubSupabase
from tests.test_accounts import BrowserClient, main_of, saved_page, sign_up
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, text_of
from tests.test_reaction import reaction_of
from tests.test_reaction_page import Tiingo, app_of, bars, block, frozen_today, plain, summary  # noqa: F401

RECORDED = json.loads((Path(__file__).parent / "fixtures" / "reaction_later_cases.json").read_text(encoding="utf-8"))
HOSTILE = '<img src=x onerror=alert(1)>'


def recorded(name, settled="2099-01-01"):
    case = RECORDED[name]
    return measure_later([tuple(b) for b in case["bars"]], case["reaction_day"], case["previous_close"], date.fromisoformat(settled))


def said(rows):
    return [(r["key"], r["day"], r["close"], round(r["change"] * 100, 1)) for r in rows]


# ---------- the reports of the archive ----------

@pytest.mark.parametrize("name, week, month", [
    # the archive: "about a week after the report the investors react badly and the share falls 20%"
    ("blnk_q2_2021", ("2021-08-19", 29.82, -17.2), ("2021-09-10", 30.65, -14.9)),       # 12.9.2021 was a Sunday
    # the archive: the share doubled after the report; an order of 10.8 million dollars came on 19.7
    ("aehr_q4_fy2021", ("2021-07-23", 6.1, 117.1), ("2021-08-16", 5.23, 86.1)),
    # the archive: "through the month of the report the share rises more than 50%"
    ("blnk_q1_2021", ("2021-05-21", 34.09, 30.0), ("2021-06-14", 41.05, 56.6)),
    # a fall of 7.1% on the day, and more than a doubling within the week
    ("blnk_q3_2020", ("2020-11-20", 22.67, 117.1), ("2020-12-11", 27.24, 160.9)),       # 13.12.2020 was a Sunday
])
def test_the_week_and_the_month_after_a_report_of_the_archive(name, week, month):
    assert said(recorded(name)) == [("week", *week), ("month", *month)]


def test_the_figures_are_against_the_close_before_the_results_and_not_the_reaction_day():
    case = RECORDED["blnk_q2_2021"]
    week = recorded("blnk_q2_2021")[0]
    reaction_close = dict((b[0], b[1]) for b in case["bars"])[case["reaction_day"]]
    assert (case["previous_close"], reaction_close) == (36.0, 34.09)
    assert week["change"] == pytest.approx(29.82 / 36.0 - 1) and week["change"] != pytest.approx(29.82 / 34.09 - 1)


@pytest.mark.parametrize("settled, keys", [
    ("2021-08-12", []), ("2021-08-18", []),                 # the week is not over
    ("2021-08-19", ["week"]), ("2021-09-09", ["week"]),     # the week is, the month is not
    ("2021-09-10", ["week", "month"]), ("2021-09-12", ["week", "month"]),
])
def test_a_window_is_given_only_when_its_last_session_has_ended(settled, keys):
    assert [r["key"] for r in recorded("blnk_q2_2021", settled)] == keys


# ---------- what is left out ----------

DAY = "2026-08-26"          # a Wednesday; the week ends on 2.9.2026, the month on Friday 25.9.2026 (26.9 is a Saturday)


def closes(until="2026-10-02", **changes):
    """Every trading day after DAY up to `until` at 110.0; `changes` are (close, factor) or None for a missing day."""
    rows, day = {}, date.fromisoformat(DAY)
    while True:
        day = market_calendar.on_or_after(day + timedelta(days=1))
        if day.isoformat() > until:
            break
        rows[day.isoformat()] = (110.0, 1.0)
    for key, value in changes.items():
        iso = key.replace("_", "-")[1:]
        assert iso in rows, iso
        if value is None:
            del rows[iso]
        else:
            rows[iso] = value
    return [(day, close, factor) for day, (close, factor) in sorted(rows.items())]


def later(rows, settled="2026-12-01", base=100.0):
    return said(measure_later(rows, DAY, base, date.fromisoformat(settled)))


BOTH = [("week", "2026-09-02", 110.0, 10.0), ("month", "2026-09-25", 110.0, 10.0)]


def test_the_whole_series_gives_both_windows_in_any_order_of_the_bars():
    rows = closes()
    assert later(rows) == BOTH and later(list(reversed(rows))) == BOTH
    earlier = [("2026-08-25", 100.0, 1.0), (DAY, 90.0, 1.0), ("2026-08-24", 400.0, 0.25)]       # the day and before it are not read
    assert later(rows + earlier) == BOTH


def test_the_close_of_the_window_is_the_one_that_is_read():
    assert later(closes(d2026_09_02=(121.0, 1.0), d2026_09_25=(55.0, 1.0), d2026_09_03=(300.0, 1.0))) == [
        ("week", "2026-09-02", 121.0, 21.0), ("month", "2026-09-25", 55.0, -45.0)]


@pytest.mark.parametrize("changes, expected", [
    ({"d2026_08_28": None}, []),                                    # a hole before the week: nothing is told
    ({"d2026_09_02": None}, []),                                    # the day of the week itself is missing
    ({"d2026_09_10": None}, BOTH[:1]),                              # a hole after the week: the month is left out
    ({"d2026_09_25": None}, BOTH[:1]),
    ({"d2026_08_31": (55.0, 2.0)}, []),                             # a split on the way: the closes are on another share count
    ({"d2026_09_02": (55.0, 2.0)}, []),
    ({"d2026_09_15": (55.0, 2.0)}, BOTH[:1]),
    ({"d2026_09_25": (55.0, 2.0)}, BOTH[:1]),
    ({"d2026_09_28": (55.0, 2.0)}, BOTH),                           # a split after the month changes nothing
    ({"d2026_09_28": None}, BOTH),
])
def test_a_hole_or_a_split_on_the_way_leaves_the_window_out(changes, expected):
    assert later(closes(**changes)) == expected


def test_a_closed_weekday_on_the_way_is_not_a_hole():
    rows = closes()
    assert "2026-09-07" not in [r[0] for r in rows] and later(rows) == BOTH       # Labor Day


@pytest.mark.parametrize("extra", [("2026-09-07", 110.0, 1.0), ("2026-09-07", 55.0, 2.0), ("2026-09-05", 110.0, 1.0),
                                   ("2026-09-10", 110.0, 1.0)])
def test_a_bar_the_calendar_does_not_expect_leaves_the_window_out(extra):
    # a close on a closed day, a split dated on one, a Saturday, the same day twice: the series and the calendar disagree
    assert later(closes() + [extra]) == BOTH[:1]
    assert later(closes() + [("2026-08-29", 110.0, 1.0)]) == []


@pytest.mark.parametrize("day, week, month", [
    ("2021-11-18", "2021-11-24", "2021-12-17"),        # 25.11.2021 was Thanksgiving; 18.12 a Saturday
    ("2023-01-31", "2023-02-07", "2023-02-28"),        # a month after the 31st of January is the end of February
    ("2024-01-31", "2024-02-07", "2024-02-29"),
    ("2026-12-24", "2026-12-31", "2027-01-22"),        # 24.1.2027 is a Sunday
])
def test_the_wanted_day_is_the_last_trading_day_on_or_before_it(day, week, month):
    rows, at = [], date.fromisoformat(day)
    for _ in range(40):
        at = market_calendar.on_or_after(at + timedelta(days=1))
        rows.append((at.isoformat(), 50.0, 1.0))
    out = measure_later(rows, day, 40.0, date(2099, 1, 1))
    assert [(r["key"], r["day"]) for r in out] == [("week", week), ("month", month)]


@pytest.mark.parametrize("rows, day, base", [
    (None, DAY, 100.0), ("bars", DAY, 100.0), ([("2026-09-02", "110", 1.0)], DAY, 100.0), ([("2026-09-02", 110.0)], DAY, 100.0),
    ([("2026-09-02", -1.0, 1.0)], DAY, 100.0), ([("2026-09-02", float("nan"), 1.0)], DAY, 100.0),
    (closes(), "soon", 100.0), (closes(), None, 100.0), (closes(), DAY, 0.0), (closes(), DAY, -5.0),
    (closes(), DAY, float("nan")), (closes(), DAY, None), (closes(), DAY, "100"), (closes(), "2008-08-26", 100.0),
])
def test_what_cannot_be_measured_gives_no_rows(rows, day, base):
    assert measure_later(rows, day, base, date(2099, 1, 1)) == []


# ---------- the rows as the page prints them ----------

def test_the_rows_are_printed_as_the_other_moves_of_the_block():
    rows = _later_rows(recorded("blnk_q2_2021"))
    assert rows == [{"key": "week", "change": "17.2%", "direction": "down", "arrow": "▼", "day": "19.08.2021", "close": "29.82"},
                    {"key": "month", "change": "14.9%", "direction": "down", "arrow": "▼", "day": "10.09.2021", "close": "30.65"}]
    assert _later_rows(recorded("aehr_q4_fy2021"))[0] == {"key": "week", "change": "117.1%", "direction": "up", "arrow": "▲",
                                                         "day": "23.07.2021", "close": "6.10"}


@pytest.mark.parametrize("measured", [None, "x", [], {}, [None], [{"key": "month", "day": "2021-09-10", "close": 30.65, "change": -0.149}],
                                      [{"key": "week", "day": "2021-08-19", "close": 29.82, "change": float("nan")}],
                                      [{"key": "week", "day": "soon", "close": 29.82, "change": -0.17}],
                                      [{"key": "week", "day": "2021-08-19", "close": None, "change": -0.17}]])
def test_a_month_is_never_shown_without_its_week_and_a_broken_row_ends_the_list(measured):
    assert _later_rows(measured) == []


def test_the_recorded_quarter_of_amc_carries_its_rows_and_they_survive_storage():
    view = build_reaction_view(reaction_of("amc_q1_2021"))
    assert [(r["key"], r["day"], r["direction"]) for r in view["later"]] == [("week", "14.05.2021", "up"), ("month", "07.06.2021", "up")]
    assert clean_reaction_view(json.loads(json.dumps(view))) == view


# ---------- a stored page ----------

def stored(*changes):
    """The view of the recorded AMC quarter after a trip through storage, with `changes` made to its later rows."""
    view = json.loads(json.dumps(build_reaction_view(reaction_of("amc_q1_2021"))))
    for change in changes:
        change(view)
    return view


def kept(view):
    return [r["key"] for r in clean_reaction_view(view)["later"]]


def test_a_stored_block_keeps_its_rows():
    assert kept(stored()) == ["week", "month"]


@pytest.mark.parametrize("change, keys", [
    (lambda v: v["later"][0].update(change="55.0%"), []),                       # not what its own close gives
    (lambda v: v["later"][0].update(direction="down"), []),
    (lambda v: v["later"][0].update(close="1.00"), []),
    (lambda v: v["later"][1].update(change="1.0%"), ["week"]),
    (lambda v: v["later"][1].update(direction="flat"), ["week"]),
    (lambda v: v["later"][0].update(day=v["day"]), []),                         # not after the reaction day
    (lambda v: v["later"][0].update(day="01.01.2021"), []),
    (lambda v: v["later"][0].update(day="15.05.2021"), []),                     # a Saturday
    (lambda v: v["later"][0].update(day="31.02.2021"), []),                     # no such day
    (lambda v: v["later"][1].update(day=v["later"][0]["day"]), ["week"]),       # not after the row before it
    (lambda v: v["later"][1].update(day="31.05.2021"), ["week"]),               # Memorial Day
    (lambda v: v["later"][0].update(change=HOSTILE), []), (lambda v: v["later"][0].update(day=HOSTILE), []),
    (lambda v: v["later"][0].update(close=HOSTILE), []), (lambda v: v["later"][0].update(direction=HOSTILE), []),
    (lambda v: v["later"][0].update(key=HOSTILE), []), (lambda v: v["later"][1].update(key="week"), ["week"]),
    (lambda v: v["later"].reverse(), ["week", "month"]),                        # the page orders them itself
    (lambda v: v["later"].pop(0), []),                                          # a month without its week
    (lambda v: v["later"].insert(0, {"key": "week"}), []),
    (lambda v: v["later"].extend([dict(v["later"][0])] * 50), ["week", "month"]),
    (lambda v: v.update(later=None), []), (lambda v: v.update(later="week"), []), (lambda v: v.update(later={"week": 1}), []),
    (lambda v: v.update(later=[1, "x", None, []]), []), (lambda v: v.pop("later"), []),
    (lambda v: v.update(previous_close="1,000.00"), []),                        # another base: the rows no longer follow from it
])
def test_a_stored_row_that_does_not_follow_from_its_block_is_dropped_and_the_block_stands(change, keys):
    view = clean_reaction_view(stored(change))
    assert view is not None and view["status"] == "ok" and [r["key"] for r in view["later"]] == keys
    assert HOSTILE not in json.dumps(view, ensure_ascii=False)


def block_of(base, week, month, day="2026-08-26"):
    """A stored block with the rows the page itself would print for these closes."""
    measured = [{"key": "week", "day": "2026-09-02", "close": week, "change": week / base - 1},
                {"key": "month", "day": "2026-09-25", "close": month, "change": month / base - 1}]
    return {"status": "ok", "source": {"provider": "Tiingo"}, "change": "1.0%", "direction": "up",
            "day": format_date(day), "close": "1.00", "previous_day": "25.08.2026", "previous_close": format_price(base),
            "high": {"change": "1.0%", "direction": "down", "day": "01.01.2026", "close": "1.00"},
            "later": _later_rows(measured)}


def test_the_rows_the_page_prints_are_never_read_as_wrong_whatever_the_prices():
    # prices are printed to the cent and the change to a tenth of a percent: the check has to allow for both
    draw = random.Random(20261225)
    for low, high in ((0.01, 0.1), (0.1, 1.0), (1.0, 10.0), (10.0, 1000.0), (1000.0, 9000.0)):
        for _ in range(1500):
            base = draw.uniform(low, high)
            week, month = base * draw.uniform(0.2, 4.0), base * draw.uniform(0.2, 4.0)
            if format_price(base) == "0.00":
                continue
            stored_block = block_of(base, week, month)
            assert [r["key"] for r in clean_reaction_view(stored_block)["later"]] == ["week", "month"], (base, week, month)
    assert [r["direction"] for r in clean_reaction_view(block_of(50.0, 50.0, 50.001))["later"]] == ["flat", "flat"]


@pytest.mark.parametrize("change, direction, kept_rows", [
    ("10.0%", "up", 1), ("10.1%", "up", 0), ("9.9%", "up", 0), ("10.0%", "down", 0), ("10.0%", "flat", 0),
    ("0.0%", "flat", 0), ("0.0%", "up", 0), ("55.0%", "flat", 0),
])
def test_a_figure_is_kept_only_when_the_two_printed_prices_give_it(change, direction, kept_rows):
    stored_block = block_of(100.0, 110.0, 110.0)
    stored_block["later"] = [{**stored_block["later"][0], "change": change, "direction": direction}]
    assert len(clean_reaction_view(stored_block)["later"]) == kept_rows


def test_a_row_that_says_no_change_says_it_with_a_zero():
    stored_block = block_of(100.0, 100.0, 100.0)
    assert [r["change"] for r in clean_reaction_view(stored_block)["later"]] == ["0.0%", "0.0%"]
    stored_block["later"][0]["change"] = "55.0%"
    assert clean_reaction_view(stored_block)["later"] == []


@pytest.mark.parametrize("day", ["03.09.2026", "01.09.2026", "02.09.2031", "31.12.9999", "25.09.2026", "02.10.2026"])
def test_the_day_of_a_row_is_the_one_its_window_ends_on(day):
    stored_block = block_of(100.0, 110.0, 110.0)
    assert [r["day"] for r in clean_reaction_view(stored_block)["later"]] == ["02.09.2026", "25.09.2026"]
    stored_block["later"][0]["day"] = day
    assert clean_reaction_view(stored_block)["later"] == []


HUGE = "9" + ",999" * 133             # a number of four hundred digits, written as the page writes numbers


@pytest.mark.parametrize("base", ["0.00", HUGE + ".00", "0.01"])
def test_a_base_that_is_no_price_keeps_no_row_and_nothing_breaks(base):
    stored_block = block_of(100.0, 110.0, 110.0)
    stored_block["previous_close"] = base
    assert clean_reaction_view(stored_block)["later"] == []
    huge = block_of(100.0, 110.0, 110.0)
    huge["later"][0].update(close=HUGE + ".00", change=HUGE + ".0%")
    assert clean_reaction_view(huge)["later"] == []


def test_the_recorded_reports_survive_storage():
    for name, case in RECORDED.items():
        rows = recorded(name)
        stored_block = block_of(case["previous_close"], rows[0]["close"], rows[1]["close"], day=case["reaction_day"])
        stored_block["later"] = _later_rows(rows)
        assert [r["key"] for r in clean_reaction_view(stored_block)["later"]] == ["week", "month"], name


# ---------- the page ----------

def open_days(**kwargs):
    """The made-up closes of the page tests, on the days the exchange was open (the fixture has every weekday)."""
    return [bar for bar in bars(**kwargs) if market_calendar.is_trading_day(date.fromisoformat(bar[0]))]


def later_list(html):
    found = re.search(r'<h3>לאן היא המשיכה</h3>\s*<ul class="say-list react-list" data-list="later">.*?</ul>', html, re.S)
    return found.group(0) if found else None


def row(html, key):
    return plain(re.search(rf'<li class="say-item" data-later="{key}">.*?</li>', html, re.S).group(0))


def test_the_block_says_where_the_share_went_a_week_and_a_month_after(nvda_submissions, nvda_facts, frozen_today):  # noqa: F811
    # 200 before the results, 180 on the reaction day (26.8.2026), 185 on every day after it
    html = summary(nvda_submissions, nvda_facts, tiingo=Tiingo(rows=open_days(until="2026-10-02")))
    part = block(html)
    assert later_list(part) is not None and part.index("מאיפה היא הגיעה") < part.index("לאן היא המשיכה")
    assert row(part, "week") == "שבוע אחרי הדוח 185.00 דולר ב-02.09.2026 ▼ 7.5%ירידה"
    assert row(part, "month") == "חודש אחרי הדוח 185.00 דולר ב-25.09.2026 ▼ 7.5%ירידה"          # 26.9.2026 is a Saturday
    assert "המניה ירדה 10.0% ביום המסחר הראשון אחרי הודעת התוצאות." in plain(part)
    assert not any(word in html for word in (*FORBIDDEN_WORDS, *LEAKS)) and "<script" not in html and "style=" not in part


@pytest.mark.parametrize("until, keys", [("2026-08-28", []), ("2026-09-01", []), ("2026-09-02", ["week"]), ("2026-09-24", ["week"]),
                                         ("2026-09-25", ["week", "month"])])
def test_a_row_appears_when_its_window_is_over_and_the_heading_only_with_a_row(nvda_submissions, nvda_facts, frozen_today,  # noqa: F811
                                                                              until, keys):
    part = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(rows=open_days(until=until))))
    assert re.findall(r'data-later="(\w+)"', part) == keys
    assert ("לאן היא המשיכה" in part) == bool(keys)


def test_today_decides_and_not_the_closes_the_provider_already_has(nvda_submissions, nvda_facts, frozen_today):  # noqa: F811
    frozen_today(date(2026, 9, 10))
    part = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(rows=open_days(until="2026-10-02"))))
    assert re.findall(r'data-later="(\w+)"', part) == ["week"]


def test_a_split_after_the_reaction_day_leaves_the_rows_out_and_the_block_stands(nvda_submissions, nvda_facts, frozen_today):  # noqa: F811
    part = block(summary(nvda_submissions, nvda_facts, tiingo=Tiingo(rows=open_days(until="2026-10-02", split=("2026-08-31", 4.0)))))
    assert 'data-status="ok"' in part and later_list(part) is None


def test_a_saved_page_shows_the_rows_as_they_were_seen(nvda_submissions, nvda_facts, frozen_today):  # noqa: F811
    stub = StubSupabase()
    app = app_of(nvda_submissions, nvda_facts, tiingo=Tiingo(rows=open_days(until="2026-10-02")), supabase=stub, session_secret=TEST_SECRET)
    app.test_client_class = BrowserClient
    http = app.test_client()
    sign_up(http)
    seen = block(text_of(http.get("/summary/NVDA")))
    assert [r["key"] for r in stub.rows[0]["snapshot"]["r"]["later"]] == ["week", "month"]
    assert block(main_of(text_of(saved_page(http, stub)))) == seen and later_list(seen) is not None
    stub.rows[0]["snapshot"]["r"]["later"][0]["change"] = "75.0%"                  # the stored figure was changed
    again = block(main_of(text_of(saved_page(http, stub))))
    assert later_list(again) is None and 'data-status="ok"' in again
    stub.rows[0]["snapshot"]["r"]["later"] = [{"key": "week", "change": HOSTILE, "direction": "up", "day": HOSTILE, "close": HOSTILE}]
    hostile = text_of(saved_page(http, stub))
    assert "onerror" not in hostile and later_list(block(main_of(hostile))) is None
