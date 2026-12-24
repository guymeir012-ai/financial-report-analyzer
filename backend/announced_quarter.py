"""A newly announced quarter: read from the results announcement, shown only when every gate passes.

A company announces its quarter in an 8-K (item 2.02) and files the full report later. The numbers of
the new quarter exist only in the announcement's HTML until then. `announcement_reader` reads them;
this module decides whether they may be shown. Nothing is shown on a doubt: the page then stays as it is.

The gates (spec.md, "ניתוח הרבעון החדש מתוך הודעת התוצאות"):
1. structure: the reader's own rules (a column is known only by the period in its header, and so on).
2. year ago: the year-ago column of the announcement must reproduce the official figures of that
   quarter, which are already on EDGAR, for revenue, operating income and net income.
3. after the last report: the quarter that was read ends after the period of the last filed report,
   and not after the day the announcement was filed.
4. provider revenue: when the provider's earnings calendar has the revenue of the announced quarter,
   it equals the revenue that was read.
5. year to date: when the announcement also shows the year to date and EDGAR has the previous year
   to date, "previous year to date + the new quarter = the announced year to date".
"""
import hashlib
import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from typing import Any

from backend import filings as f
from backend import niv_method as niv
from backend import stage_history
from backend.announcement import announced_revenue
from backend.announcement_reader import LINE_KEYS, Reading, Refusal, read_announcement
from backend.sec_client import SecError

log = logging.getLogger(__name__)

STRUCTURE, YEAR_AGO, AFTER_LAST_REPORT, PROVIDER_REVENUE, YEAR_TO_DATE = (
    "structure", "year_ago", "after_last_report", "provider_revenue", "year_to_date")

# Tolerances, in units of the table's scale (a table in millions is rounded to the million).
EXACT_UNITS = 0.51            # one rounded number against an exact one
DERIVED_UNITS = 1.6           # the official quarter is a full year minus nine months
YEAR_TO_DATE_UNITS = 1.01     # two rounded numbers against an exact one
PROVIDER_FLOOR_USD = 0.51e6   # the provider rounds to the million
# The date in a header and the period end on EDGAR may differ by a few days (52/53-week years).
DATE_SLACK_DAYS = 6
# The next quarter ends this many days after the previous one.
NEXT_QUARTER_DAYS = (75, 125)
# Duration (days) of the year to date that precedes a quarter, by its length in months.
YEAR_TO_DATE_BANDS = {3: f.PERIOD_BANDS["10-Q"], **f.YEAR_TO_DATE_BANDS}

ANNOUNCEMENT_KIND = "announcement"
LINE_NAMES_EN = {"revenue": "Revenue", "operating_income": "Operating income", "net_income": "Net income"}
ROLE_OFFICIAL_HE = "הנתון הרשמי של אותו רבעון, לאימות"
BASIS_HE = "ברבעון החדש, לפי הודעת התוצאות"


@dataclass(frozen=True)
class Official:
    """What EDGAR already holds on the day a quarter is announced."""
    year_ago: niv.PeriodPL | None                              # the same quarter a year earlier
    last_report_end: date | None                               # period of the last filed report
    previous_year_to_date: dict[str, f.SourcedValue] | None    # by line; None when not applicable
    previous_quarter: dict[str, Any] | None                    # revenue of the quarter right before
    history: dict[str, Any] | None = None                      # `stage_history.announced_history()`; None = not looked for


@dataclass(frozen=True)
class Verdict:
    passed: bool
    failed: str | None            # the gate that failed
    applied: tuple[str, ...]      # the gates that were checked and passed
    lines: tuple[str, ...]        # the lines that were verified and may be shown


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def _filing_ending_near(filings: list[f.Filing], day: date) -> f.Filing | None:
    best: tuple[int, f.Filing] | None = None
    for filing in filings:
        end = _day(filing.report_date)
        if end is None or abs((end - day).days) > DATE_SLACK_DAYS:
            continue
        if best is None or abs((end - day).days) < best[0]:
            best = (abs((end - day).days), filing)
    return best[1] if best else None


def _concept(period: niv.PeriodPL, key: str) -> str | None:
    values = (period.sources.get(key) or {}).get("values") or []
    return values[0].get("concept") if values else None


def official_figures(facts_json: dict[str, Any], periodic: list[f.Filing], reading: Reading) -> Official:
    """The official numbers the gates compare with. `periodic` = the reports filed so far, newest first."""
    with_facts = f.filings_with_facts(facts_json, periodic)
    year_ago = None
    filing = _filing_ending_near(with_facts, reading.year_ago_end)
    if filing is not None:
        quarter = niv.filing_periods(facts_json, filing)["quarter"]
        year_ago = quarter[1] if quarter else None
    last = periodic[0] if periodic else None
    last_end = _day(last.report_date) if last else None
    previous_ytd = previous_quarter = None
    adjacent = (last_end is not None
                and NEXT_QUARTER_DAYS[0] <= (reading.quarter_end - last_end).days <= NEXT_QUARTER_DAYS[1])
    if adjacent and last in with_facts:
        ytd = reading.year_to_date
        band = YEAR_TO_DATE_BANDS.get(ytd.months - 3) if ytd else None
        if band and year_ago is not None and last.form == "10-Q":
            facts = f.FilingFacts(facts_json, last)
            found = {key: value for key in LINE_KEYS
                     if (concept := _concept(year_ago, key))
                     and (value := facts.ending_at_report((concept,), band)) is not None}
            previous_ytd = found or None
        quarter = niv.filing_periods(facts_json, last)["quarter"]
        if quarter and quarter[1].revenue is not None and quarter[1].sources.get("revenue"):
            previous_quarter = {"revenue": quarter[1].revenue, "end": quarter[1].end,
                                "source": quarter[1].sources["revenue"]}
    try:
        history = stage_history.announced_history(facts_json, periodic, reading.year_ago_end, reading.quarter_end)
    except Exception:  # noqa: BLE001 - logged; the stage the company came from is then written as not known
        log.exception("Stage history of the announced quarter failed")
        history = {"then": None, "between": None}
    return Official(year_ago, last_end, previous_ytd, previous_quarter, history)


def check_gates(reading: Reading, official: Official, announced: date | None,
                provider_revenue: float | None) -> Verdict:
    """Every gate that applies must pass; the first failure ends the check."""
    applied = [STRUCTURE]

    def fail(gate: str) -> Verdict:
        return Verdict(False, gate, tuple(applied), ())

    year_ago = official.year_ago
    if year_ago is None or year_ago.revenue is None or year_ago.net_income is None:
        return fail(YEAR_AGO)
    official_end = _day(year_ago.end)
    if official_end is None or abs((official_end - reading.year_ago_end).days) > DATE_SLACK_DAYS:
        return fail(YEAR_AGO)
    lines = []
    for key in LINE_KEYS:
        truth = getattr(year_ago, key)
        if truth is None:
            continue                  # EDGAR has no such line for this company: it is not shown at all
        derived = bool((year_ago.sources.get(key) or {}).get("derived"))
        read = reading.year_ago[key]
        if read is None or abs(read - truth) > reading.scale * (DERIVED_UNITS if derived else EXACT_UNITS):
            return fail(YEAR_AGO)
        if reading.current[key] is not None:
            lines.append(key)
    if "revenue" not in lines or "net_income" not in lines:
        return fail(YEAR_AGO)
    applied.append(YEAR_AGO)

    if official.last_report_end is None or reading.quarter_end <= official.last_report_end:
        return fail(AFTER_LAST_REPORT)
    if announced is None or reading.quarter_end > announced:
        return fail(AFTER_LAST_REPORT)
    applied.append(AFTER_LAST_REPORT)

    if provider_revenue is not None:
        tolerance = max(reading.scale * EXACT_UNITS, PROVIDER_FLOOR_USD)
        if abs(reading.current["revenue"] - provider_revenue) > tolerance:
            return fail(PROVIDER_REVENUE)
        applied.append(PROVIDER_REVENUE)

    if reading.year_to_date is not None and official.previous_year_to_date:
        checked = 0
        for key in lines:
            previous = official.previous_year_to_date.get(key)
            announced_ytd = reading.year_to_date.values.get(key)
            if previous is None or announced_ytd is None:
                continue
            if abs(previous.value + reading.current[key] - announced_ytd) > reading.scale * YEAR_TO_DATE_UNITS:
                return fail(YEAR_TO_DATE)
            checked += 1
        if checked:
            applied.append(YEAR_TO_DATE)
    return Verdict(True, None, tuple(applied), tuple(lines))


# ---------- the comparison, in the same shape the report-reading section already shows ----------

def _announced_value(value: float, end: date, announcement: f.Filing, exhibit_url: str) -> dict[str, Any]:
    return {"kind": ANNOUNCEMENT_KIND, "role_he": niv.ROLE_PERIOD_HE, "concept": "", "value": value, "unit": "USD",
            "start": None, "end": end.isoformat(), "accession": announcement.accession, "form": announcement.form,
            "filed": announcement.filing_date, "url": exhibit_url}


def _period(label: str, values: dict[str, float | None], end: date, lines: tuple[str, ...],
            announcement: f.Filing, exhibit_url: str, official: niv.PeriodPL | None = None) -> niv.PeriodPL:
    """One column of the announcement as a P&L period; `official` adds the figures it was verified against."""
    shown = {key: values[key] if key in lines else None for key in LINE_KEYS}
    read = {key: _announced_value(value, end, announcement, exhibit_url)
            for key, value in shown.items() if value is not None}
    sources: dict[str, dict[str, Any]] = {}
    for key, entry in read.items():
        checked = []
        if official is not None:
            checked = [{**v, "role_he": ROLE_OFFICIAL_HE} for v in (official.sources.get(key) or {}).get("values") or []]
        sources[key] = {"derived": None, "values": [entry] + checked}
    costs = None
    if shown["revenue"] is not None and shown["operating_income"] is not None:
        costs = shown["revenue"] - shown["operating_income"]
        sources["costs"] = {"derived": niv.COSTS_DERIVED_HE, "values": [read["revenue"], read["operating_income"]]}
    return niv.PeriodPL(label=label, revenue=shown["revenue"], costs=costs, operating_income=shown["operating_income"],
                        net_income=shown["net_income"], sources=sources, end=end.isoformat())


def assemble(reading: Reading, official: Official, verdict: Verdict, announcement: f.Filing,
             exhibit_url: str) -> dict[str, Any]:
    """The new quarter against the same quarter a year earlier, both as read from the announcement."""
    prior = _period("prior", reading.year_ago, reading.year_ago_end, verdict.lines, announcement, exhibit_url,
                    official=official.year_ago)
    current = _period("current", reading.current, reading.quarter_end, verdict.lines, announcement, exhibit_url)
    history = official.history
    comparison = niv.compare(prior, current,
                             niv.ALONE if history is None else niv.origin_stage(prior, history.get("then")))
    niv.note_between(comparison["stage"], (history or {}).get("between"))
    comparison["efficiency_before"] = (history or {}).get("efficiency_before")
    if official.previous_quarter:
        comparison["previous_quarter"] = {
            **official.previous_quarter,
            "revenue_growth_pct": niv.revenue_growth_pct(current.revenue, official.previous_quarter["revenue"]),
        }
    highlights = [{**line, "basis": "announced", "text_he": f"{line['text_he']} {BASIS_HE}."}
                  for line in niv.turning_lines(prior, current)]
    return {
        "filing": announcement.to_dict(), "exhibit_url": exhibit_url,
        "quarter_end": reading.quarter_end.isoformat(), "comparison": comparison,
        "highlights": highlights, "gates": list(verdict.applied),
    }


_READINGS: "OrderedDict[str, Reading | Refusal]" = OrderedDict()
_READINGS_LOCK = threading.Lock()
_READINGS_KEPT = 64


def _read_once(document: str) -> Reading | Refusal:
    """`read_announcement`, remembered by the content of the document: a filed document never changes,
    and a page that cannot show the new quarter would otherwise parse the same exhibits on every view."""
    key = hashlib.sha256(document.encode("utf-8", errors="replace")).hexdigest()
    with _READINGS_LOCK:
        if key in _READINGS:
            _READINGS.move_to_end(key)
            return _READINGS[key]
    result = read_announcement(document)
    with _READINGS_LOCK:
        _READINGS[key] = result
        while len(_READINGS) > _READINGS_KEPT:
            _READINGS.popitem(last=False)
    return result


def build_announced_quarter(loaded: dict[str, Any], announcement: f.Filing | None, client: Any,
                            finnhub: Any) -> dict[str, Any] | None:
    """The analysis of the quarter in a pending announcement, or None: then the page stays as it is.

    `announcement` is `pending_announcement(loaded)`: results announced after the last filed report.
    """
    if announcement is None or f.is_bank_sic(loaded.get("sic")):
        return None
    announced = _day(announcement.filing_date)
    try:
        exhibits = client.results_exhibits(announcement.cik, announcement.accession)
    except (SecError, ValueError) as exc:
        log.warning("Announcement exhibits unavailable (%s)", getattr(exc, "status", None))
        return None
    provider_known, provider_revenue = False, None
    for exhibit in exhibits:
        try:
            document = client.filing_document(exhibit["url"])
        except SecError as exc:
            log.warning("Announcement exhibit unavailable (status=%s)", exc.status)
            if exc.status == 404:
                continue
            return None               # SEC is failing or the document is refused: no point in asking for more
        reading = _read_once(document)
        if isinstance(reading, Refusal):
            log.info("Announcement %s %s not read: %s", announcement.accession, exhibit["type"], reading.reason)
            continue
        official = official_figures(loaded["facts_json"], loaded.get("periodic") or [], reading)
        if not provider_known and finnhub is not None and announced is not None:
            provider_known, provider_revenue = True, announced_revenue(finnhub, loaded["ticker"], announced)
        verdict = check_gates(reading, official, announced, provider_revenue)
        if verdict.passed:
            return assemble(reading, official, verdict, announcement, exhibit["url"])
        log.info("Announcement %s %s refused by the gate: %s", announcement.accession, exhibit["type"], verdict.failed)
    return None
