"""How the share price reacted to a results announcement, and where it came from before it.

The first step of reading a report from the short side: before the report itself, look at the chart.
Everything here is arithmetic on dated closing prices; there is no threshold and no judgment.

1. The event is the filing that made the newest results public. Results announcements (8-K item 2.02)
   filed after the period of the report the page shows are sorted by the calendar of quarters: up to
   QUARTER_DAYS after the period end they speak of that report's results, later ones of a newer quarter.
   The newer quarter wins when it has an announcement. Of several announcements of the same results,
   the one whose day the earnings calendar confirms is the event; without such a confirmation it is the
   last one filed before the report (a sales update or early figures often come first), and the page
   names the others. With no announcement before the report, the event is the report's own filing.
2. The reaction day is the first trading day whose close could reflect the event: the day SEC accepted
   the filing when that was before the close of that day's session in New York, otherwise the next
   trading day. Trading days come from the exchange calendar (`market_calendar`), never from the price
   series, so a day the price provider failed to deliver is not mistaken for a holiday.
3. The reaction is the close of that day against the close of the trading day before it. Both closes
   must be in the series; nothing is bridged. "Before" is measured up to that earlier close: one, three
   and twelve months back, and the distance from the highest close of the twelve months. The three
   lengths are a choice made here, not part of the method.
4. Prices are adjusted for splits (never for dividends) up to the reaction day, so a split inside the
   year is not read as a fall and a later split does not change what the closes of those days were.
5. SEC states when it received a filing, not when the company published. Two checks stand guard: an
   announcement dated earlier than the day SEC received it is not measured unless the earnings
   calendar confirms the day, and a calendar that puts the results on another trading day stops the
   number. The result says whether the calendar confirmed the day.

A number that cannot be established is not estimated: the result carries a status that says what is missing.
"""
import logging
import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from backend import market_calendar
from backend.prices import TTL_QUOTE, PriceError

log = logging.getLogger(__name__)

PRICE_PROVIDER = "Tiingo"
CALENDAR_PROVIDER = "Finnhub"
NEW_YORK = ZoneInfo("America/New_York")
HISTORY_DAYS = 380              # a year of closes before the event, with room for a long weekend
MAX_PRICE_GAP = 7               # in the look back, a close this many days before the wanted day still stands for it
WAIT_DAYS = 6                   # for this long a missing reaction day is "not closed yet", after it the price is missing
CLUSTER_DAYS = 45               # announcements this close to the newest one speak of the same results
QUARTER_DAYS = 84               # the shortest quarter: results of the next one cannot be public sooner after a period end
REPORT_LEAD_DAYS = 7            # a report filed this shortly before the announcement made the results public first
MAX_OTHERS = 3
CALENDAR_MARGIN_DAYS = 3
WINDOWS = (("month", 1), ("quarter", 3), ("year", 12))
YEAR_MONTHS = 12
LATER_WINDOWS = (("week", 7, 0), ("month", 0, 1))      # after the reaction day: a calendar week, a calendar month

_ACCEPTED = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z")
# when the provider says the results came out: before the open, during the session, after the close
_HOUR_SHIFT = {"bmo": 0, "dmh": 0, "amc": 1}


def acceptance_times(submissions: dict[str, Any]) -> dict[str, str]:
    """Accession number -> the moment SEC accepted the filing (UTC, as the submissions document states it)."""
    recent = (submissions.get("filings") or {}).get("recent") if isinstance(submissions, dict) else None
    recent = recent if isinstance(recent, dict) else {}
    accessions, moments = recent.get("accessionNumber"), recent.get("acceptanceDateTime")
    found: dict[str, str] = {}
    if not isinstance(accessions, list) or not isinstance(moments, list):
        return found
    for accession, moment in zip(accessions, moments):
        if isinstance(accession, str) and accession and isinstance(moment, str) and _ACCEPTED.fullmatch(moment):
            found.setdefault(accession, moment)
    return found


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def _field(filing: Any, name: str) -> Any:
    return filing.get(name) if isinstance(filing, dict) else getattr(filing, name, None)


def _as_dict(filing: Any) -> dict[str, Any]:
    return dict(filing) if isinstance(filing, dict) else filing.to_dict()


def _moment(filing: dict[str, Any], accepted: dict[str, str]) -> str:
    """When a filing reached SEC, for putting filings in order (the end of its filing day when no time is stated)."""
    return accepted.get(filing.get("accession")) or f"{filing.get('filing_date') or '9999-12-31'}T23:59:59Z"


def _last_group(filings: list[dict[str, Any]], accepted: dict[str, str]) -> list[dict[str, Any]]:
    """The newest of `filings` and those filed within CLUSTER_DAYS before it, in the order they reached SEC."""
    newest = max(_day(f.get("filing_date")) for f in filings)
    near = [f for f in filings if (newest - _day(f.get("filing_date"))).days <= CLUSTER_DAYS]
    return sorted(near, key=lambda f: _moment(f, accepted))


def pick_event(loaded: dict[str, Any], filing: dict[str, Any]) -> dict[str, Any]:
    """What the market reacted to.

    {"basis": "announcement" | "report", "filing": the event as a dictionary,
     "group": the announcements of the same results the event was chosen from, oldest first,
     "others": other results announcements filed after the period, oldest first}

    `filing` is the report the page is computed from. Without knowing more, the event is the last
    announcement of the group (the earliest of its day); `build_reaction` may prefer another member of
    the group that the earnings calendar confirms.
    """
    report = dict(filing)
    accepted = loaded.get("accepted") if isinstance(loaded.get("accepted"), dict) else {}
    period_end, report_filed = _day(report.get("report_date")), _day(report.get("filing_date"))
    floor = period_end or (report_filed - timedelta(days=CLUSTER_DAYS) if report_filed else None)
    after = []
    for announcement in loaded.get("announcements") or []:
        filed = _day(_field(announcement, "filing_date"))
        if floor is not None and filed is not None and filed > floor:
            after.append(_as_dict(announcement))
    after.sort(key=lambda a: _moment(a, accepted))

    def chosen(group: list[dict[str, Any]]) -> dict[str, Any]:
        last_day = group[-1].get("filing_date")
        event = next(a for a in group if a.get("filing_date") == last_day)
        return {"basis": "announcement", "filing": event, "group": group,
                "others": [a for a in after if a is not event]}

    def the_report() -> dict[str, Any]:
        return {"basis": "report", "filing": report, "group": [], "others": after}

    if not after:
        return the_report()
    quarter_over = floor + timedelta(days=QUARTER_DAYS)
    newer = [a for a in after if _day(a.get("filing_date")) > quarter_over]
    own = [a for a in after if _day(a.get("filing_date")) <= quarter_over]
    report_moment = _moment(report, accepted)
    if newer:
        group = _last_group(newer, accepted)
        first_filed = _day(group[0].get("filing_date"))
        late_report = (report_filed is not None and report_filed > quarter_over and not own
                       and 0 <= (first_filed - report_filed).days <= REPORT_LEAD_DAYS
                       and report_moment < _moment(group[0], accepted))
        return the_report() if late_report else chosen(group)
    before_report = [a for a in own if _moment(a, accepted) <= report_moment]
    if before_report:
        return chosen(_last_group(before_report, accepted))
    return the_report()


def session_of(local: datetime) -> str:
    """Where a New York moment falls: "before" the open, "during" the session, "after" the close, or a "closed" day."""
    day = local.date()
    if not market_calendar.is_trading_day(day):
        return "closed"
    clock = (local.hour, local.minute)
    if clock >= market_calendar.close_time(day):
        return "after"
    return "before" if clock < market_calendar.OPEN else "during"


def first_possible_day(accepted: str) -> tuple[date, bool, datetime] | None:
    """(the first trading day whose close can reflect a filing, was it after that day's close, the New York time)."""
    if not isinstance(accepted, str) or not _ACCEPTED.fullmatch(accepted):
        return None
    try:
        moment = datetime.fromisoformat(accepted[:19]).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    local = moment.astimezone(NEW_YORK)
    if not market_calendar.covers(local.date()):
        return None
    after_close = session_of(local) == "after"
    return market_calendar.on_or_after(local.date() + timedelta(days=1 if after_close else 0)), after_close, local


def _positive(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def _is_bar(bar: Any) -> bool:
    return (isinstance(bar, (tuple, list)) and len(bar) == 3 and _day(bar[0]) is not None
            and _positive(bar[1]) and _positive(bar[2]))


def split_adjusted(bars: list[tuple[str, float, float]]) -> tuple[list[tuple[str, float]], bool]:
    """Closes on the share count of the last day in the series, oldest first, and whether a split was applied.

    A bar is (day, close, split factor); the factor is other than 1 on the day a split took effect
    and applies to every earlier day.
    """
    if not isinstance(bars, list) or not all(_is_bar(bar) for bar in bars):
        raise PriceError()          # a series with a broken day is not a series to measure on
    ordered = sorted(bars)
    closes: list[tuple[str, float]] = []
    factor, had_split = 1.0, False
    for day, close, split in reversed(ordered):
        closes.append((day, close / factor if factor != 1.0 else close))
        if split != 1.0:
            factor *= split
            had_split = True
    closes.reverse()
    return closes, had_split


def _months_back(day: date, months: int) -> date:
    """The same day of the month, `months` earlier (the last day of that month when it is shorter)."""
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    for last in (day.day, 30, 29, 28):
        try:
            return date(year, month, last)
        except ValueError:
            continue
    raise ValueError("no such month")


def _on_or_before(closes: list[tuple[str, float]], target: date) -> tuple[str, float] | None:
    """The last close on or before `target`, unless it is older than MAX_PRICE_GAP days."""
    wanted = target.isoformat()
    best: tuple[str, float] | None = None
    for day, close in closes:
        if day > wanted:
            break
        best = (day, close)
    if best is None or (target - date.fromisoformat(best[0])).days > MAX_PRICE_GAP:
        return None
    return best


def measure(closes: list[tuple[str, float]], first_day: date, today: date, settled: date | None = None,
            later: bool = False) -> dict[str, Any]:
    """The reaction and what came before it, from split-adjusted closes (oldest first).

    `settled` is the last day whose session has ended (`today` when not given): a close dated later is
    not final and is not used. `later` says the provider has closes after the reaction day that are not
    in `closes`. "status" is "ok", "waiting" (the reaction day has not closed yet) or "no_prices" (the
    close of the reaction day or of the trading day before it is not in the series).
    """
    reaction_day = market_calendar.on_or_after(first_day)
    wanted = reaction_day.isoformat()
    missing = {"status": "no_prices", "first_day": wanted}
    settled = today if settled is None else settled
    index = next((i for i, (day, _) in enumerate(closes) if day == wanted), None)
    if index is None or reaction_day > settled:
        newest = _day(closes[-1][0]) if closes else None
        fresh = (newest is not None and newest < reaction_day and (reaction_day - newest).days <= MAX_PRICE_GAP
                 and not later)          # a close after the day means the day itself will not come any more
        recent = (today - reaction_day).days <= WAIT_DAYS
        if reaction_day > settled or (fresh and recent):
            return {"status": "waiting", "first_day": wanted}
        return missing
    if index == 0:
        return missing
    day, close = closes[index]
    previous_day, previous_close = closes[index - 1]
    if previous_day != market_calendar.before(reaction_day).isoformat() or previous_close <= 0 or close <= 0:
        return missing          # a day is missing from the series: two closes that are not neighbours are not compared
    previous = date.fromisoformat(previous_day)

    earlier = closes[:index]            # everything up to the close before the reaction
    before = []
    for key, months in WINDOWS:
        found = _on_or_before(earlier, _months_back(previous, months))
        before.append({
            "key": key, "months": months,
            "day": found[0] if found else None, "close": found[1] if found else None,
            "change": previous_close / found[1] - 1 if found and found[1] > 0 else None,
        })
    year_start = _months_back(previous, YEAR_MONTHS)
    history_from = date.fromisoformat(closes[0][0])
    full_year = (history_from - year_start).days <= MAX_PRICE_GAP
    year = [(d, c) for d, c in earlier if d >= year_start.isoformat()]
    high_day, high_close = max(year, key=lambda point: (point[1], point[0]))
    return {
        "status": "ok", "first_day": wanted,
        "day": day, "close": close, "previous_day": previous_day, "previous_close": previous_close,
        "change": close / previous_close - 1,
        "before": before,
        "high": {"day": high_day, "close": high_close, "change": previous_close / high_close - 1,
                 "since": year[0][0], "full_year": full_year},
        "series": year + [(day, close)],
    }


def measure_after(bars: list[tuple[str, float, float]], reaction_day: str, reaction_close: float,
                  settled: date) -> dict[str, Any]:
    """What the share did after the reaction day, up to the last close that is final: for the test of a run.

    `bars` are the provider's bars (day, unadjusted close, split factor), any order; `reaction_close` is the
    close of the reaction day. Later closes are put on the share count of the reaction day, so a split after
    it is not read as a move. "status": "ok" with the highest close after the day ("peak_day", "peak_close"),
    its rise over the reaction close ("rise"), the number of trading days it took ("days") and the last final
    close ("last_day", "last_close"); "none" when no
    final close after the day exists yet; "gaps" when a trading day is missing from the series or cannot be
    told (a hole could hide a split or a higher close, so nothing is measured).
    """
    start = _day(reaction_day)
    if start is None or not _positive(reaction_close) or not isinstance(bars, list) or not all(_is_bar(b) for b in bars):
        return {"status": "gaps"}
    later = sorted((b[0], b[1], b[2]) for b in bars if reaction_day < b[0] <= settled.isoformat())
    if not later:
        return {"status": "none"}
    expected, day = [], start
    last = date.fromisoformat(later[-1][0])
    while True:
        day = market_calendar.on_or_after(day + timedelta(days=1))
        if day > last:
            break
        if not market_calendar.covers(day):
            return {"status": "gaps"}
        expected.append(day.isoformat())
    if [b[0] for b in later] != expected:
        return {"status": "gaps"}
    factor, had_split = 1.0, False
    peak: tuple[float, str, int] | None = None
    value = reaction_close
    for index, (its_day, close, split) in enumerate(later, start=1):
        if split != 1.0:
            factor *= split             # from this day on the closes are on a new share count
            had_split = True
        value = close * factor
        if peak is None or value > peak[0]:
            peak = (value, its_day, index)          # the first day of the highest close
    return {"status": "ok", "base_day": reaction_day, "base_close": reaction_close,
            "peak_day": peak[1], "peak_close": peak[0], "rise": peak[0] / reaction_close - 1, "days": peak[2],
            "last_day": later[-1][0], "last_close": value, "split_adjusted": had_split}


def later_day(start: date, key: str) -> date | None:
    """The day the window `key` ("week", "month") after the reaction day `start` ends on: the last trading day
    on or before a calendar week, or a calendar month, after it. None when the calendar cannot tell."""
    span = next(((days, months) for name, days, months in LATER_WINDOWS if name == key), None)
    if span is None or not market_calendar.covers(start):
        return None
    wanted = _months_back(start, -span[1]) + timedelta(days=span[0])
    if not market_calendar.covers(wanted):
        return None
    last = wanted if market_calendar.is_trading_day(wanted) else market_calendar.before(wanted)
    return last if last > start else None


def measure_later(bars: list[tuple[str, float, float]], reaction_day: str, previous_close: float,
                  settled: date) -> list[dict[str, Any]]:
    """Where the share stood a week and a month after the reaction day, against the close before the results.

    The base is the one the reaction itself is measured from, so each figure is what the share did since the
    results came out, the reaction day included. `bars` are the provider's bars (day, unadjusted close, split
    factor), any order. The close of a window is that of the last trading day on or before the wanted day
    (`later_day`). A row is given only when that session has ended and the bars from the reaction day to it
    are exactly the trading days of the calendar, none with a split: a hole could hide a split, a bar on a
    day the calendar calls closed means the two do not agree, and after a split the closes are on another
    share count than the base. A window that cannot be told is left out, never guessed.
    """
    start = _day(reaction_day)
    if start is None or not _positive(previous_close) or not isinstance(bars, list) or not all(_is_bar(b) for b in bars):
        return []
    after = sorted((b[0], b[1], b[2]) for b in bars if b[0] > reaction_day)
    rows: list[dict[str, Any]] = []
    for key, _, _ in LATER_WINDOWS:
        last = later_day(start, key)
        if last is None or last > settled:
            break               # the windows grow: when the shorter one is not over, the longer one is not either
        expected, day = [], start
        while day < last:
            day = market_calendar.on_or_after(day + timedelta(days=1))
            expected.append(day.isoformat())
        window = [bar for bar in after if bar[0] <= last.isoformat()]
        if [bar[0] for bar in window] != expected or any(bar[2] != 1.0 for bar in window):
            break               # nothing from here on is surely on the base's share count
        close = window[-1][1]
        rows.append({"key": key, "day": last.isoformat(), "close": close, "change": close / previous_close - 1})
    return rows


def _calendar_entries(finnhub: Any, ticker: str, first: date, last: date) -> list[dict[str, Any]]:
    """The provider's own dates and times of day for results between two days, each with the day it would be measured on."""
    if finnhub is None:
        return []
    try:
        answer = finnhub.earnings_times(ticker, first.isoformat(), last.isoformat())
    except PriceError as exc:
        log.warning("%s earnings calendar unavailable (status=%s)", CALENDAR_PROVIDER, exc.status)
        return []
    entries = answer.get("entries") if isinstance(answer, dict) else None
    found = []
    for entry in entries if isinstance(entries, list) else []:
        day = _day(entry.get("date")) if isinstance(entry, dict) else None
        if day is None or entry.get("hour") not in _HOUR_SHIFT or not market_calendar.covers(day):
            continue
        measured = market_calendar.on_or_after(day + timedelta(days=_HOUR_SHIFT[entry["hour"]]))
        found.append({"provider": CALENDAR_PROVIDER, "date": entry["date"], "hour": entry["hour"],
                      "first_day": measured.isoformat()})
    return found


def _timing(filing: dict[str, Any], accepted: dict[str, str], basis: str) -> dict[str, Any] | None:
    """When a filing reached SEC and what follows from it, or None when SEC states no time for it."""
    timing = first_possible_day(accepted.get(filing.get("accession")))
    if timing is None:
        return None
    first_day, after_close, local = timing
    # an announcement carries the date of the event it reports: earlier than the day SEC received it
    # means the results may have been public before the moment measured here
    dated = _day(filing.get("report_date")) if basis == "announcement" else None
    late = dated is not None and dated < local.date()
    return {"first_day": first_day, "after_close": after_close, "local": local, "late": late,
            "dated": dated if late else None, "from": dated if late else local.date(), "to": local.date()}


def _calendar_for(entries: list[dict[str, Any]], timing: dict[str, Any]) -> dict[str, Any] | None:
    """The calendar entry that speaks of this filing: the nearest one around its dates, or None."""
    low = timing["from"] - timedelta(days=CALENDAR_MARGIN_DAYS)
    high = timing["to"] + timedelta(days=CALENDAR_MARGIN_DAYS)
    near = [e for e in entries if low <= _day(e["date"]) <= high]
    return min(near, key=lambda e: abs((_day(e["date"]) - timing["from"]).days)) if near else None


def _iso_utc(epoch: Any) -> str | None:
    if isinstance(epoch, bool) or not isinstance(epoch, (int, float)):
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(timespec="seconds")


def _settled_day(now: datetime) -> date:
    """The last New York day whose session has ended at `now`."""
    today = now.date()
    if market_calendar.is_trading_day(today) and (now.hour, now.minute) < market_calendar.close_time(today):
        return today - timedelta(days=1)
    return today


def _until(answer: Any, last_day: str) -> tuple[list[tuple[str, float, float]], bool]:
    """(the bars of a provider answer up to `last_day`, are there later ones); one bar that is not a dated positive close refuses them all."""
    bars = answer.get("bars") if isinstance(answer, dict) else None
    if not isinstance(bars, list) or not all(_is_bar(bar) for bar in bars):
        raise PriceError()
    return [tuple(bar) for bar in bars if bar[0] <= last_day], any(bar[0] > last_day for bar in bars)


def build_reaction(loaded: dict[str, Any], filing: dict[str, Any], tiingo: Any, finnhub: Any = None,
                   today: date | None = None) -> dict[str, Any]:
    """The reaction to the newest results of the company in `loaded` (from `ratios.load_company`).

    `filing` is the report the page is computed from. `today` is the current day in New York, taken as
    over when it is given. "status": "ok", "waiting", "no_prices", "no_time" (SEC gives no acceptance
    time for the filing), "late" (the announcement is dated before the day SEC received it, and nothing
    confirms the day), "disputed" (the calendar provider puts the results on another trading day) or
    "unavailable". "checked" says whether the calendar provider confirmed the day.
    """
    accepted = loaded.get("accepted") if isinstance(loaded.get("accepted"), dict) else {}
    event = pick_event(loaded, filing)
    basis, chosen = event["basis"], event["filing"]
    timing = _timing(chosen, accepted, basis)
    entries: list[dict[str, Any]] = []
    if timing is not None and tiingo is not None:
        timed = [(a, _timing(a, accepted, basis)) for a in event["group"]]
        timed = [(a, t) for a, t in timed if t is not None] or [(chosen, timing)]
        entries = _calendar_entries(finnhub, loaded["ticker"],
                                    min(t["from"] for _, t in timed) - timedelta(days=CALENDAR_MARGIN_DAYS),
                                    max(t["to"] for _, t in timed) + timedelta(days=CALENDAR_MARGIN_DAYS))
        # of several announcements of the same results, the one the earnings calendar points at is the event
        for candidate, its_timing in reversed(timed):
            theirs = _calendar_for(entries, its_timing)
            if theirs is not None and theirs["first_day"] == its_timing["first_day"].isoformat():
                chosen, timing = candidate, its_timing
                break
    others = {a.get("accession"): a.get("filing_date") for a in event["others"] + event["group"]
              if a.get("accession") != chosen.get("accession")}
    result: dict[str, Any] = {"status": "unavailable", "basis": basis, "filing": chosen,
                              "others": sorted(d for d in others.values() if _day(d))[-MAX_OTHERS:],
                              "provider": PRICE_PROVIDER, "checked": False}
    if timing is None:
        result["status"] = "no_time"
        return result
    first_day, local = timing["first_day"], timing["local"]
    result.update({"accepted": local.astimezone(timezone.utc).isoformat(timespec="seconds"),
                   "accepted_local": local.replace(tzinfo=None).isoformat(timespec="seconds"),
                   "after_close": timing["after_close"], "session": session_of(local),
                   "first_day": first_day.isoformat()})
    if timing["late"]:
        result["dated"] = timing["dated"].isoformat()
    if tiingo is None:
        return result
    if today is None:
        now = datetime.now(NEW_YORK)
        today, settled = now.date(), _settled_day(now)
    else:
        settled = today
    start = (local.date() - timedelta(days=HISTORY_DAYS)).isoformat()

    def measured_on(answer: Any) -> tuple[dict[str, Any], bool]:
        # closes on the share count of the reaction day: a split after it must not rewrite them
        until, later = _until(answer, first_day.isoformat())
        closes, had_split = split_adjusted(until)
        return measure(closes, first_day, today, settled, later), had_split

    try:
        answer = tiingo.daily_bars(loaded["ticker"], start)
        measured, had_split = measured_on(answer)
        if measured["status"] == "waiting":
            # the close may have arrived since the day's copy was stored: ask again, at most every few minutes
            answer = tiingo.daily_bars(loaded["ticker"], start, max_age=TTL_QUOTE)
            measured, had_split = measured_on(answer)
    except PriceError as exc:
        log.warning("%s prices unavailable (status=%s)", PRICE_PROVIDER, exc.status)
        return result
    result.update(measured)
    result.update({"split_adjusted": had_split, "fetched_at": _iso_utc(answer.get("fetched_at")), "calendar": None})
    if measured["status"] != "ok":
        return result
    kept = ("basis", "filing", "others", "provider", "checked", "accepted", "accepted_local", "after_close", "session",
            "first_day", "dated", "calendar")
    calendar = _calendar_for(entries, timing)
    if calendar is not None:
        result["calendar"] = calendar
        if calendar["first_day"] != measured["day"]:
            # two sources disagree on the day: no number is better than a number for the wrong day
            return {key: result[key] for key in kept if key in result} | {"status": "disputed"}
        result["checked"] = True
    elif timing["late"]:
        return {key: result[key] for key in kept if key in result} | {"status": "late"}
    # what came after the day, from the same answer of the provider: the test of a run reads it
    result["after"] = measure_after(answer.get("bars"), measured["day"], measured["close"], settled)
    # and where it stood a week and a month later, against the same close the reaction is measured from
    result["later"] = measure_later(answer.get("bars"), measured["day"], measured["previous_close"], settled)
    return result
