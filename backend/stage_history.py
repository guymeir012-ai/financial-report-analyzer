"""Where the company stood a year ago, and in the quarters since: read from its own earlier reports.

`niv_method` places the current period against the comparable period of a year earlier. The stage
the company came *from* needs one more step back: a profit a year ago is stage 6 or stage 7 by how
that period itself compared with the year before it. Until 21.12.2026 the comparable period was
placed from its own numbers, so a profitable company always "rose from stage 6" (Guy: a company that
was at 7 all along stayed at 7). Here the comparable period gets the stage that its own report gives
it, by the same rules and with no new ones:

- the report of a year ago is found among the company's periodic filings by its period end and form,
- its comparison of the same kind (the quarter, the year to date of the same length, the year) is
  placed by `niv_method.classify_transition`, and that stage is where the company came from,
- without that report nothing is guessed: `niv_method.origin_stage` tells a stage only where one
  period is enough.

The quarters in between are placed the same way, each by its own report, and written as one
sentence under the quarterly comparison (`niv_method.note_between`): a dip to a lower stage and back, or a rise that already
happened, is on the page (Guy, 21.12.2026). The sentence is written only when all of them were placed
and they follow one another a quarter apart (after a change of fiscal year they do not: FedEx, 2026).

The same earlier reports tell how long the expenses have been moving one way (Guy on Apple, 20.12.2026:
one quarter of slightly higher expenses means little before the earlier quarters are seen).
`efficiency_before` gives the expenses for a dollar of revenue in each earlier quarter, against the same
quarter a year before it, as that quarter's own report gave them. It stops at the first quarter that is
missing or does not begin where the one before it ended: a run is never counted across a gap.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from backend import filings as f
from backend import niv_method as niv

log = logging.getLogger(__name__)

DATE_SLACK_DAYS = 6          # a fiscal year of 52 or 53 weeks moves a period end by up to a week
QUARTERS_BETWEEN = 3         # between a quarter and the same quarter a year earlier
QUARTER_DAYS = (75, 125)     # one quarter ends this many days after the one before it (12 to 16 weeks, as Costco's)
EFFICIENCY_QUARTERS = 8      # how many quarters back the expenses are read: a run of two years, and the quarter that ended it
_BASES = ("quarter", "year_to_date", "annual")


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _report_ending(filings: list[f.Filing], day: date, form: str | None = None) -> f.Filing | None:
    """The report whose period ends on `day`, give or take the slack; the nearest one when there are two."""
    best: tuple[int, f.Filing] | None = None
    for filing in filings:
        end = _day(filing.report_date)
        if end is None or (form is not None and filing.form != form):
            continue
        gap = abs((end - day).days)
        if gap <= DATE_SLACK_DAYS and (best is None or gap < best[0]):
            best = (gap, filing)
    return best[1] if best else None


def _same_period(then: tuple[niv.PeriodPL, niv.PeriodPL] | None, prior: niv.PeriodPL) -> bool:
    """The earlier report's current period is the comparable period of this one."""
    if then is None:
        return False
    a, b = _day(then[1].end), _day(prior.end)
    return a is not None and b is not None and abs((a - b).days) <= DATE_SLACK_DAYS


def _then(facts_json: dict[str, Any], reports: list[f.Filing], form: str, basis: str,
          prior: niv.PeriodPL, months: int | None) -> tuple[niv.PeriodPL, niv.PeriodPL] | None:
    """The comparison of the same kind in the report of the comparable period, or None."""
    day = _day(prior.end)
    report = _report_ending(reports, day, form) if day else None
    if report is None:
        return None
    periods = niv.filing_periods(facts_json, report)
    if basis == "year_to_date" and periods.get("year_to_date_months") != months:
        return None
    then = periods.get(basis)
    return then if _same_period(then, prior) else None


def quarter_stage(facts_json: dict[str, Any], report: f.Filing) -> int | None:
    """The stage a report gives its own quarter, against the same quarter a year earlier."""
    quarter = niv.filing_periods(facts_json, report).get("quarter")
    return niv.placed_stage(*quarter) if quarter else None


def stages_between(facts_json: dict[str, Any], reports: list[f.Filing], after: Any, before: Any) -> list[int] | None:
    """The stage of each quarter that ended between the two days, oldest first; None unless all three are known."""
    start, end = _day(after), _day(before)
    if start is None or end is None:
        return None
    inside = sorted(((day, report) for report in reports
                     if (day := _day(report.report_date)) is not None
                     and (day - start).days > DATE_SLACK_DAYS and (end - day).days > DATE_SLACK_DAYS),
                    key=lambda found: found[0])
    if len(inside) != QUARTERS_BETWEEN:
        return None
    ends = [start, *(day for day, _ in inside), end]
    if any(not QUARTER_DAYS[0] <= (later - earlier).days <= QUARTER_DAYS[1] for earlier, later in zip(ends, ends[1:])):
        return None                          # a changed fiscal year: these are not the quarters of this year
    stages = [quarter_stage(facts_json, report) for _, report in inside]
    return stages if all(isinstance(stage, int) for stage in stages) else None


def _begins(period: niv.PeriodPL) -> date | None:
    """The first day of a quarter, from the revenue it was read from."""
    return _day(niv._quarter_start((period.sources or {}).get("revenue")))


def _measured(facts_json: dict[str, Any], report: f.Filing, day: date) -> tuple[float, float, date] | None:
    """(expenses for a dollar of revenue a year earlier, in that quarter, the quarter's first day) from one report."""
    quarter = niv.filing_periods(facts_json, report).get("quarter")
    ends = _day(quarter[1].end) if quarter else None
    if ends is None or abs((ends - day).days) > DATE_SLACK_DAYS:
        return None                              # the quarter this report gives is not the one that ended on its day
    was = niv.efficiency(quarter[0].costs, quarter[0].revenue)
    then = niv.efficiency(quarter[1].costs, quarter[1].revenue)
    begins = _begins(quarter[1])
    return None if was is None or then is None or begins is None else (was, then, begins)


def efficiency_before(facts_json: dict[str, Any], reports: list[f.Filing], before: Any, started: Any) -> list[tuple[float, float]]:
    """Expenses for a dollar of revenue in the quarters that ended before the day, the latest first.

    Each is (the same quarter a year earlier, that quarter), read from the report of that quarter.
    `before` is the last day of the quarter the page speaks about and `started` is its first day.

    A quarter is taken only when the one after it begins the day after it ends (give or take the
    slack): the length of a quarter alone does not tell a long quarter from a quarter and a month
    that no report covers (FedEx, after it moved its fiscal year in 2026). The list ends at the
    first quarter that does not follow this way or cannot be measured: what lies behind a gap is
    not known, and is not counted.
    """
    last, begins = _day(before), _day(started)
    if last is None or begins is None:
        return []
    earlier = sorted(((day, report) for report in reports if (day := _day(report.report_date)) is not None and day < last),
                     key=lambda found: found[0], reverse=True)
    found: list[tuple[float, float]] = []
    for day, report in earlier:
        if (last - day).days <= DATE_SLACK_DAYS:
            continue                             # another filing for the quarter already read
        follows = abs((begins - day).days - 1) <= DATE_SLACK_DAYS and QUARTER_DAYS[0] <= (last - day).days <= QUARTER_DAYS[1]
        if len(found) == EFFICIENCY_QUARTERS or not follows:
            break
        measured = _measured(facts_json, report, day)
        if measured is None:
            continue                             # another filing for the same quarter may be measured; an earlier quarter does not follow
        was, then, begins = measured
        found.append((was, then))
        last = day
    return found


def _trail(facts_json: dict[str, Any], reports: list[f.Filing], before: Any, started: Any) -> list[tuple[float, float]] | None:
    """`efficiency_before`, kept from harming what stands beside it: a problem in it leaves the run unsaid, nothing else."""
    try:
        return efficiency_before(facts_json, reports, before, started)
    except Exception:  # noqa: BLE001 - logged; the stage the company came from does not depend on this sentence
        log.exception("Reading the expenses of the earlier quarters failed")
        return None


def build_history(facts_json: dict[str, Any], periodic: list[f.Filing], filing: f.Filing,
                  periods: dict[str, Any]) -> dict[str, Any]:
    """What `niv_method.report_analysis` needs to place the comparable periods of one report.

    `periodic` is the company's periodic filings and `periods` is `niv_method.filing_periods()` of
    `filing`. Returns {"origins": {basis: stage or None}, "between": the three stages or None,
    "efficiency_before": `efficiency_before()` of the quarter, or None without a quarter}.
    """
    reports = f.filings_with_facts(facts_json, periodic)
    origins: dict[str, int | None] = {}
    for basis in _BASES:
        pair = periods.get(basis)
        if pair is None:
            continue
        then = _then(facts_json, reports, filing.form, basis, pair[0], periods.get("year_to_date_months"))
        origins[basis] = niv.origin_stage(pair[0], then)
    quarter = periods.get("quarter")
    between = stages_between(facts_json, reports, quarter[0].end, quarter[1].end) if quarter else None
    trail = _trail(facts_json, reports, quarter[1].end, niv._quarter_start(quarter[1].sources.get("revenue"))) if quarter else None
    return {"origins": origins, "between": between, "efficiency_before": trail}


def announced_history(facts_json: dict[str, Any], periodic: list[f.Filing], year_ago_end: date,
                      quarter_end: date) -> dict[str, Any]:
    """The same for a quarter that was only announced: {"then": the year-ago report's quarter, "between", "efficiency_before"}."""
    reports = f.filings_with_facts(facts_json, periodic)
    report = _report_ending(reports, year_ago_end)
    then = niv.filing_periods(facts_json, report).get("quarter") if report else None
    ends = _day(then[1].end) if then else None
    if ends is None or abs((ends - year_ago_end).days) > DATE_SLACK_DAYS:
        then = None                          # not the same quarter: nothing is said about where it stood
    between = stages_between(facts_json, reports, year_ago_end.isoformat(), quarter_end.isoformat())
    # the announcement gives the last day of its quarter only: it began where the same quarter a year earlier did
    first = _begins(then[1]) if then else None
    started = None if first is None else date.fromordinal(quarter_end.toordinal() - (ends - first).days)
    trail = _trail(facts_json, reports, quarter_end.isoformat(), None if started is None else started.isoformat())
    return {"then": then, "between": between, "efficiency_before": trail}
