"""The exchange calendar: which days New York trades, and when a session ends."""
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from backend import market_calendar as mc

CASES = json.loads((Path(__file__).parent / "fixtures" / "reaction_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_calendar_names_exactly_the_days_the_recorded_prices_have(name):
    """Five real price series, 2020 to 2024: every weekday without a close is a holiday here, and no other day is."""
    days = {bar[0] for bar in CASES[name]["bars"]}
    day, last = date.fromisoformat(min(days)), date.fromisoformat(max(days))
    while day <= last:
        assert mc.is_trading_day(day) == (day.isoformat() in days), day
        day += timedelta(days=1)


@pytest.mark.parametrize("day, open_", [
    ("2021-12-24", False),      # Christmas on a Saturday is kept on Friday
    ("2021-12-31", True),       # New Year's Day on a Saturday is not kept: the Friday before is a full session
    ("2022-01-03", True),
    ("2023-01-02", False),      # New Year's Day on a Sunday is kept on Monday
    ("2022-06-20", False),      # Juneteenth on a Sunday, kept on Monday
    ("2021-06-18", True),       # before Juneteenth became an exchange holiday
    ("2027-06-18", False),      # Juneteenth on a Saturday, kept on Friday
    ("2020-07-03", False),      # Independence Day on a Saturday
    ("2026-07-03", False),
    ("2023-04-07", False), ("2024-03-29", False), ("2026-04-03", False),     # Good Friday
    ("2024-01-15", False), ("2024-02-19", False), ("2024-05-27", False), ("2024-09-02", False),
    ("2026-11-26", False), ("2026-11-27", True),                              # Thanksgiving and the day after
    ("2012-10-29", False), ("2012-10-30", False), ("2018-12-05", False), ("2025-01-09", False),   # closed by decision
    ("2026-08-22", False), ("2026-08-23", False), ("2026-08-24", True),      # a weekend
])
def test_known_days(day, open_):
    assert mc.is_trading_day(date.fromisoformat(day)) is open_


@pytest.mark.parametrize("day, close", [
    ("2022-11-25", (13, 0)), ("2026-11-27", (13, 0)),       # the day after Thanksgiving
    ("2024-12-24", (13, 0)), ("2026-12-24", (13, 0)),       # Christmas Eve
    ("2023-07-03", (13, 0)), ("2024-07-03", (13, 0)),       # the eve of Independence Day
    ("2026-07-02", (16, 0)), ("2024-12-23", (16, 0)), ("2026-08-25", (16, 0)),
])
def test_short_sessions(day, close):
    assert mc.close_time(date.fromisoformat(day)) == close


def test_neighbours_skip_weekends_and_holidays():
    assert mc.on_or_after(date(2026, 8, 22)) == date(2026, 8, 24)
    assert mc.on_or_after(date(2026, 8, 25)) == date(2026, 8, 25)
    assert mc.on_or_after(date(2023, 4, 7)) == date(2023, 4, 10)             # Good Friday to Monday
    assert mc.before(date(2026, 8, 24)) == date(2026, 8, 21)
    assert mc.before(date(2023, 4, 10)) == date(2023, 4, 6)
    assert mc.before(date(2024, 1, 2)) == date(2023, 12, 29)                 # across New Year's Day
    assert mc.before(date(2025, 1, 10)) == date(2025, 1, 8)                  # across the day of mourning


def test_every_year_has_the_usual_number_of_sessions():
    for year in range(2009, 2031):
        sessions = sum(mc.is_trading_day(date(year, 1, 1) + timedelta(days=i)) for i in range(366)
                       if (date(year, 1, 1) + timedelta(days=i)).year == year)
        assert 249 <= sessions <= 253, (year, sessions)


def test_years_before_the_rules_here_are_not_covered():
    assert mc.covers(date(2009, 1, 2)) and not mc.covers(date(2008, 12, 31))
