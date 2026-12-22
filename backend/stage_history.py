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
"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend import filings as f
from backend import niv_method as niv

DATE_SLACK_DAYS = 6          # a fiscal year of 52 or 53 weeks moves a period end by up to a week
QUARTERS_BETWEEN = 3         # between a quarter and the same quarter a year earlier
QUARTER_DAYS = (75, 125)     # one quarter ends this many days after the one before it (12 to 16 weeks, as Costco's)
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


def build_history(facts_json: dict[str, Any], periodic: list[f.Filing], filing: f.Filing,
                  periods: dict[str, Any]) -> dict[str, Any]:
    """What `niv_method.report_analysis` needs to place the comparable periods of one report.

    `periodic` is the company's periodic filings and `periods` is `niv_method.filing_periods()` of
    `filing`. Returns {"origins": {basis: stage or None}, "between": the three stages or None}.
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
    return {"origins": origins, "between": between}


def announced_history(facts_json: dict[str, Any], periodic: list[f.Filing], year_ago_end: date,
                      quarter_end: date) -> dict[str, Any]:
    """The same for a quarter that was only announced: {"then": the year-ago report's quarter, "between"}."""
    reports = f.filings_with_facts(facts_json, periodic)
    report = _report_ending(reports, year_ago_end)
    then = niv.filing_periods(facts_json, report).get("quarter") if report else None
    ends = _day(then[1].end) if then else None
    if ends is None or abs((ends - year_ago_end).days) > DATE_SLACK_DAYS:
        then = None                          # not the same quarter: nothing is said about where it stood
    between = stages_between(facts_json, reports, year_ago_end.isoformat(), quarter_end.isoformat())
    return {"then": then, "between": between}
