"""The trading days of the New York stock exchanges (NYSE and Nasdaq keep the same calendar).

Used to decide which day's close is the first that could reflect a filing. A price series alone cannot
tell a holiday from a day the provider failed to deliver, so the days come from the exchange rules:

1. Saturdays and Sundays are closed.
2. Nine holidays a year, and Juneteenth from 2022. A holiday on a Sunday is kept on Monday. A holiday on
   a Saturday is kept on Friday, except New Year's Day, which is then not kept at all.
3. Three short sessions that end at 13:00: the day after Thanksgiving, Christmas Eve, and 3 July.
4. Days the exchange closed by a one-time decision are listed by hand in UNSCHEDULED_CLOSURES.

The rules are those in force since 2009, the first year the reports this tool reads go back to.
"""
from datetime import date, timedelta
from functools import lru_cache

FIRST_YEAR = 2009
REGULAR_CLOSE = (16, 0)
EARLY_CLOSE = (13, 0)
OPEN = (9, 30)

# Hurricane Sandy (two days), and the days of mourning for presidents Bush and Carter
UNSCHEDULED_CLOSURES = frozenset({date(2012, 10, 29), date(2012, 10, 30), date(2018, 12, 5), date(2025, 1, 9)})


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    """Easter Sunday of the Gregorian calendar (the anonymous algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def _observed(day: date) -> date:
    """A fixed-date holiday as the exchange keeps it: Friday for a Saturday, Monday for a Sunday."""
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


@lru_cache(maxsize=64)
def holidays(year: int) -> frozenset[date]:
    """The scheduled full-day closures that fall in `year`."""
    days = {
        _nth_weekday(year, 1, 0, 3),            # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),            # Washington's Birthday
        _easter(year) - timedelta(days=2),      # Good Friday
        _last_weekday(year, 5, 0),              # Memorial Day
        _observed(date(year, 7, 4)),            # Independence Day
        _nth_weekday(year, 9, 0, 1),            # Labor Day
        _nth_weekday(year, 11, 3, 4),           # Thanksgiving
        _observed(date(year, 12, 25)),          # Christmas
    }
    new_year = date(year, 1, 1)
    if new_year.weekday() != 5:                 # on a Saturday it is not kept: the Friday before is a full session
        days.add(_observed(new_year))
    if year >= 2022:
        days.add(_observed(date(year, 6, 19)))  # Juneteenth
    return frozenset(days)


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in holidays(day.year) and day not in UNSCHEDULED_CLOSURES


def close_time(day: date) -> tuple[int, int]:
    """(hour, minute) in New York at which the regular session of a trading day ends."""
    early = (
        day == _nth_weekday(day.year, 11, 3, 4) + timedelta(days=1)      # the day after Thanksgiving
        or (day.month, day.day) == (12, 24)
        or (day.month, day.day) == (7, 3)
    )
    return EARLY_CLOSE if early else REGULAR_CLOSE


def on_or_after(day: date) -> date:
    """The first trading day that is `day` or later."""
    while not is_trading_day(day):
        day += timedelta(days=1)
    return day


def before(day: date) -> date:
    """The last trading day earlier than `day`."""
    day -= timedelta(days=1)
    while not is_trading_day(day):
        day -= timedelta(days=1)
    return day


def covers(day: date) -> bool:
    """Whether the rules here are the ones that were in force on `day`."""
    return day.year >= FIRST_YEAR
