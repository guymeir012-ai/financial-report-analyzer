"""The company's own revenue guidance for the next quarter, beside the quarter it has just reported.

The second step of reading a report from the short side (lesson 17): after the chart, the guidance.
`guidance_reader` reads the figure out of the results announcement; this module decides which
announcement to read, whether the figure may be shown, and what it is compared with.

0. Banks are left out, as they are when a new quarter is read from an announcement: their revenue line
   is not the one the method reads.
1. The announcement is the one the market reaction is measured on (`reaction.pick_event`): the newest
   results announcement (8-K, item 2.02). When the report itself reached SEC first, by minutes or by
   days, the announcement of the same results that followed it is read. Without one there is no
   guidance to read.
2. The quarter that announcement reports is known from the filings: the fiscal quarter of the report
   on the page, or the one after it when the announcement is newer than that report. The reader takes
   only a figure for the quarter that follows, and is told the day the reported quarter ended and the
   day the announcement was filed: a quarter named with the day it ends must end one quarter later.
3. Every exhibit of the announcement is read. Two exhibits with different figures, or one exhibit
   whose own figures disagree, mean nothing is shown.
4. The comparison is Niv's: the middle of the range against the revenue of the quarter just reported
   (`niv_method.guidance_growth_pct`). The same quarter a year earlier is a second, separate
   comparison, added here for seasonality; it is not part of the method.
5. A figure far from the reported quarter (under a quarter of it or over three times it), or a single
   figure that is the reported revenue itself, rounded as it was written, is not shown. Neither is a
   figure that cannot be checked this way, because the revenue of the reported quarter is missing
   ("unchecked").
6. The growth assumption (lesson 17): a company whose revenue grew by double digits and that guides
   to less revenue than it has just reported. Niv gave no threshold for the size of the fall, and
   none is added ("it is not a matter of much or little"). What counts as guiding to less is Guy's
   ruling of 22.12.2026, which replaced the middle of the range as the only test: the whole range is
   at or under the reported quarter. "The middle of the range can mislead, because the guidance
   aims higher too."
7. A range that the reported quarter lies inside (the middle is under it and the top is above it) is
   "very moderate growth, perhaps standing still, nothing drastic" (Guy, on Texas Instruments): it
   does not break the assumption and decides nothing. It is a light to follow in the next report
   (`near_reported`). Whether a company is a growth company is decided by the growth rate alone; the
   sector is not looked at.
8. The same assumption without a fall (our inference from the lesson, approved by Guy on 19.12.2026):
   a company whose revenue grew by double digits, whose guidance is not below the reported quarter,
   and whose guidance is less than double-digit growth over the same quarter a year earlier. The threshold is the one Niv uses for a growth company
   (`niv_method.DOUBLE_DIGIT_GROWTH_PCT`); the comparison with a year earlier is ours. It does not
   cover a range the reported quarter lies inside: that range is item 7 and decides nothing. Whether
   single-digit growth over a year earlier should decide there too is a question for Guy, not ours.

Nothing is estimated. A figure that was found and is in doubt is not shown, and the page says that
no clear guidance was found ("unclear"), which is not the same as finding none ("none").
"""
import hashlib
import logging
import threading
from collections import OrderedDict
from datetime import date, timedelta
from typing import Any

from backend import filings as f
from backend import niv_method as niv
from backend.guidance_reader import (
    DISAGREE, Guidance, NOT_FOUND, QUARTER_UNCLEAR, Refusal, TOO_LARGE, read_guidance, same_when_rounded,
)
from backend.reaction import QUARTER_DAYS, REPORT_LEAD_DAYS, pick_event
from backend.sec_client import SecError

log = logging.getLogger(__name__)

# The middle of the guidance must sit within these multiples of the revenue of the reported quarter.
PLAUSIBLE_RATIO = (0.25, 3.0)
TWIN_START_SLACK_DAYS = 7           # the quarter after a quarter starts within this many days of its end
NINE_MONTH_START_SLACK_DAYS = 3

FOUND, NONE, UNCLEAR, NO_ANNOUNCEMENT, UNAVAILABLE = "found", "none", "unclear", "no_announcement", "unavailable"
UNCHECKED = "unchecked"       # a figure was read and the revenue of the reported quarter, to check it against, is missing
FAR_FROM_REPORTED = "the figure is far from the revenue of the reported quarter"
EQUALS_REPORTED = "the figure equals the revenue of the reported quarter"
EXHIBITS_DISAGREE = "two exhibits give different figures"
NO_REPORTED = "the revenue of the reported quarter is missing"

_FISCAL_PERIODS = {"Q1": 1, "Q2": 2, "Q3": 3}


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _facts(facts_json: Any, concept: str) -> list[dict[str, Any]]:
    node: Any = facts_json
    for key in ("facts", "us-gaap", concept, "units", "USD"):
        node = node.get(key) if isinstance(node, dict) else None
    return [x for x in node if isinstance(x, dict) and _number(x.get("val"))] if isinstance(node, list) else []


def fiscal_quarter(facts_json: Any, filing: dict[str, Any]) -> int | None:
    """The fiscal quarter (1 to 4) a report covers: 4 for an annual report, otherwise what its own facts state."""
    if filing.get("form") == "10-K":
        return 4
    stated = {_FISCAL_PERIODS.get(fact.get("fp")) for concept in f.REVENUE_TAGS + f.NET_INCOME_TAGS
              for fact in _facts(facts_json, concept) if fact.get("accn") == filing.get("accession")}
    stated.discard(None)
    return stated.pop() if len(stated) == 1 else None


# ---------- which announcement, and which quarter it reports ----------

def _event(loaded: dict[str, Any], filing: dict[str, Any], reaction: dict[str, Any] | None) -> dict[str, Any] | None:
    """The results announcement to read: the one the reaction was measured on, or None when there is none."""
    if isinstance(reaction, dict) and reaction.get("basis") == "announcement" and isinstance(reaction.get("filing"), dict):
        return dict(reaction["filing"])
    event = pick_event(loaded, filing)
    if event["basis"] == "announcement":
        return dict(event["filing"])
    # the report reached SEC first: the announcement of the same results that followed it carries the guidance
    report_filed = _day(filing.get("filing_date"))
    for announcement in event["others"]:
        filed = _day(announcement.get("filing_date"))
        if (report_filed is not None and filed is not None and not _is_newer(announcement, filing)
                and 0 <= (filed - report_filed).days <= REPORT_LEAD_DAYS):
            return dict(announcement)
    return None


def _is_newer(announcement: dict[str, Any], filing: dict[str, Any]) -> bool:
    """Does the announcement report a quarter after the one of the report on the page (the rule of `pick_event`)."""
    filed, period_end = _day(announcement.get("filing_date")), _day(filing.get("report_date"))
    return filed is not None and period_end is not None and filed > period_end + timedelta(days=QUARTER_DAYS)


def _quarter_figures(comparison: dict[str, Any] | None) -> dict[str, Any] | None:
    """Revenue of a quarter, its growth and where the same quarter a year earlier ended, from one comparison."""
    if not comparison:
        return None
    revenue = (comparison.get("values") or {}).get("revenue") or (None, None)
    ends = comparison.get("period_ends") or (None, None)
    if not _number(revenue[1]) or revenue[1] <= 0:
        return None
    concepts = [value.get("concept") for side in ("current", "prior")
                for value in ((comparison.get("sources") or {}).get(side, {}).get("revenue") or {}).get("values") or []
                if value.get("concept")]
    return {"revenue": float(revenue[1]), "end": ends[1], "year_ago_end": ends[0],
            "growth_pct": comparison.get("revenue_growth_pct"), "concepts": list(dict.fromkeys(concepts))}


# ---------- the same quarter a year earlier than the guided one ----------

def _known(matches: list[dict[str, Any]], known_by: str) -> dict[str, Any] | None:
    """Among equivalent facts from several filings: the latest one filed up to `known_by`."""
    if not matches:
        return None
    then = [x for x in matches if (x.get("filed") or "") <= known_by]
    return max(then or matches, key=lambda x: x.get("filed") or "")


def _sourced(cik: Any, concept: str, fact: dict[str, Any], role_he: str) -> dict[str, Any]:
    accession = fact.get("accn") or ""
    value = f.SourcedValue(concept=concept, value=fact["val"], unit="USD", start=fact.get("start"), end=fact["end"],
                           accession=accession, form=fact.get("form") or "", filed=fact.get("filed") or "",
                           url=f.filing_url(cik, accession, "") if isinstance(cik, int) and accession else "")
    return {"role_he": role_he, **value.to_dict()}


def quarter_after(facts_json: Any, cik: Any, concepts: list[str], ended: date, known_by: str) -> dict[str, Any] | None:
    """Revenue of the quarter that began right after `ended`, from any filing; None when EDGAR does not have it.

    Reported directly when that quarter had its own 10-Q. A fourth quarter is the full year minus its
    first nine months, as everywhere else on the page.
    """
    def span(fact: dict[str, Any]) -> tuple[date, date] | None:
        start, end = _day(fact.get("start")), _day(fact.get("end"))
        return (start, end) if start and end else None

    def begins_after(start: date) -> bool:
        return abs((start - ended).days - 1) <= TWIN_START_SLACK_DAYS

    low, high = f.PERIOD_BANDS["10-Q"]
    for concept in [*concepts, *(tag for tag in f.REVENUE_TAGS if tag not in concepts)]:
        facts = [(fact, *se) for fact in _facts(facts_json, concept) if (se := span(fact))]
        direct = _known([fact for fact, start, end in facts if begins_after(start) and low <= (end - start).days <= high],
                        known_by)
        if direct:
            return {"revenue": float(direct["val"]), "end": direct["end"],
                    "source": {"derived": None, "values": [_sourced(cik, concept, direct, niv.ROLE_PERIOD_HE)]}}
        year_low, year_high = f.PERIOD_BANDS["10-K"]
        nine_low, nine_high = f.NINE_MONTH_BAND
        years = [fact for fact, start, end in facts if fact.get("form") == "10-K" and year_low <= (end - start).days <= year_high
                 and low <= (end - ended).days <= high + TWIN_START_SLACK_DAYS]
        annual = _known(years, known_by)
        if annual is None:
            continue
        year_start = _day(annual["start"])
        nine = _known([fact for fact, start, end in facts
                       if abs((start - year_start).days) <= NINE_MONTH_START_SLACK_DAYS
                       and nine_low <= (end - start).days <= nine_high and begins_after(end + timedelta(days=1))], known_by)
        if nine is not None:
            return {"revenue": float(annual["val"]) - float(nine["val"]), "end": annual["end"],
                    "source": {"derived": niv.Q4_DERIVED_HE,
                               "values": [_sourced(cik, concept, annual, niv.ROLE_FULL_YEAR_HE),
                                          _sourced(cik, concept, nine, niv.ROLE_NINE_MONTHS_HE)]}}
    return None


# ---------- reading the exhibits ----------

_READINGS: "OrderedDict[str, Guidance | Refusal]" = OrderedDict()
_READINGS_LOCK = threading.Lock()
_READINGS_KEPT = 64


def _read_once(document: str, reported: int | None, period_end: str | None = None, filed: str | None = None) -> Guidance | Refusal:
    """`read_guidance`, remembered by the content of the document: a filed document never changes."""
    key = f"{reported}:{period_end}:{filed}:" + hashlib.sha256(document.encode("utf-8", errors="replace")).hexdigest()
    with _READINGS_LOCK:
        if key in _READINGS:
            _READINGS.move_to_end(key)
            return _READINGS[key]
    result = read_guidance(document, reported, period_end, filed)
    with _READINGS_LOCK:
        _READINGS[key] = result
        while len(_READINGS) > _READINGS_KEPT:
            _READINGS.popitem(last=False)
    return result


def read_exhibits(client: Any, cik: Any, accession: str, reported: int | None, period_end: str | None = None,
                  filed: str | None = None) -> tuple[Guidance, str] | Refusal | None:
    """(the guidance, the address of the exhibit it was read from), why there is none, or None when SEC cannot be reached.

    `period_end` is the day the reported quarter ended and `filed` the day the announcement was filed, when known.
    """
    try:
        exhibits = client.results_exhibits(cik, accession)
    except (SecError, ValueError) as exc:
        log.warning("Announcement exhibits unavailable (%s)", getattr(exc, "status", None))
        return None
    found: list[tuple[Guidance, str]] = []
    for exhibit in exhibits:
        try:
            document = client.filing_document(exhibit["url"])
        except SecError as exc:
            log.warning("Announcement exhibit unavailable (status=%s)", exc.status)
            if exc.status == 404:
                continue
            return None
        reading = _read_once(document, reported, period_end, filed)
        if isinstance(reading, Guidance):
            found.append((reading, exhibit["url"]))
        elif reading.reason in (DISAGREE, QUARTER_UNCLEAR):
            return reading                         # one unclear exhibit is a doubt about them all
        elif reading.reason == TOO_LARGE:
            log.info("An exhibit of announcement %s is too large to read", accession)
    if not found:
        return Refusal(NOT_FOUND)
    if len({(g.low, g.high) for g, _ in found}) > 1:
        return Refusal(EXHIBITS_DISAGREE)
    guidance, url = found[0]
    return Guidance(guidance.low, guidance.high, guidance.quote, floor=any(g.floor for g, _ in found)), url


# ---------- the block ----------

def _grower(growth_pct: Any) -> bool:
    return _number(growth_pct) and round(growth_pct, 1) >= niv.DOUBLE_DIGIT_GROWTH_PCT


def breaks_growth(growth_pct: Any, change_pct: Any, top_pct: Any, floor: bool) -> bool:
    """Lesson 17: a company growing by double digits whose guidance is below the revenue it has just reported.

    `change_pct` is the middle of the range (or the single figure) and `top_pct` the top of the range
    (the same figure when there is one), each against the reported quarter, in percent. The whole
    range is at or under the reported quarter: a range that aims above it is `near_reported`.
    """
    if floor or not _number(change_pct) or not _number(top_pct):
        return False
    return _grower(growth_pct) and round(change_pct, 1) < 0 and round(top_pct, 1) <= 0


def near_reported(growth_pct: Any, change_pct: Any, top_pct: Any, floor: bool) -> bool:
    """A double-digit grower whose range has the reported quarter inside it: the middle under, the top above.

    Guy, 22.12.2026: it decides nothing, and it is a light to follow in the next report.
    `breaks_growth` and this one are never both true.
    """
    if floor or not _number(change_pct) or not _number(top_pct):
        return False
    return _grower(growth_pct) and round(change_pct, 1) < 0 and round(top_pct, 1) > 0


def slows_growth(growth_pct: Any, change_pct: Any, year_ago_pct: Any, floor: bool) -> bool:
    """A double-digit grower whose guidance is no fall from the reported quarter, and is under double-digit growth
    over the same quarter a year earlier.

    `year_ago_pct` is the middle of the range (or the single figure) against that quarter, in percent.
    A middle under the reported quarter is `breaks_growth` or `near_reported`: no two of the three are ever both true.
    """
    if floor or not all(_number(value) for value in (change_pct, year_ago_pct)):
        return False
    return (_grower(growth_pct) and round(change_pct, 1) >= 0
            and round(year_ago_pct, 1) < niv.DOUBLE_DIGIT_GROWTH_PCT)


def build_guidance(loaded: dict[str, Any], filing: dict[str, Any], client: Any, reaction: dict[str, Any] | None = None,
                   result: dict[str, Any] | None = None,
                   announced: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The revenue guidance for the next quarter of the company in `loaded` (from `ratios.load_company`).

    `filing` is the report the page is computed from, `reaction` is `build_reaction()` output (it names
    the announcement), `result` is `report_analysis()` output and `announced` is
    `build_announced_quarter()` output. Any of the last three may be None.
    "status": "found", "none" (no such figure was found in the announcement), "unclear" (one was found
    and is in doubt, or the quarter of the announcement is), "unchecked" (one was found and the revenue
    of the reported quarter is missing), "no_announcement" or "unavailable" (SEC could not be reached).
    None for a bank: nothing is read.
    """
    if f.is_bank_sic(loaded.get("sic")):
        return None
    announcement = _event(loaded, filing, reaction)
    if announcement is None:
        return {"status": NO_ANNOUNCEMENT}
    newer = _is_newer(announcement, filing)
    report_quarter = fiscal_quarter(loaded.get("facts_json"), filing)
    reported = None if report_quarter is None else report_quarter % 4 + 1 if newer else report_quarter
    if newer:
        figures = _quarter_figures((announced or {}).get("comparison"))
    else:
        figures = _quarter_figures(((result or {}).get("comparisons") or {}).get("quarter"))
    out: dict[str, Any] = {"status": NONE, "filing": announcement, "reported_quarter": reported}

    period_end = figures["end"] if figures else None if newer else filing.get("report_date")
    read = read_exhibits(client, announcement.get("cik"), announcement.get("accession"), reported,
                         period_end if isinstance(period_end, str) else None, announcement.get("filing_date"))
    if read is None:
        return out | {"status": UNAVAILABLE}
    if isinstance(read, Refusal):
        log.info("Guidance of %s not shown: %s", announcement.get("accession"), read.reason)
        return out | {"status": NONE if read.reason in (NOT_FOUND, TOO_LARGE) else UNCLEAR, "reason": read.reason}
    guidance, exhibit_url = read
    middle = (guidance.low + guidance.high) / 2
    if not figures:                      # nothing to check the figure against: it is not shown
        log.info("Guidance of %s not shown: %s", announcement.get("accession"), NO_REPORTED)
        return out | {"status": UNCHECKED, "reason": NO_REPORTED}
    if not PLAUSIBLE_RATIO[0] <= middle / figures["revenue"] <= PLAUSIBLE_RATIO[1]:
        log.info("Guidance of %s not shown: %s", announcement.get("accession"), FAR_FROM_REPORTED)
        return out | {"status": UNCLEAR, "reason": FAR_FROM_REPORTED}
    if guidance.low == guidance.high and same_when_rounded(guidance.low, figures["revenue"]):
        log.info("Guidance of %s not shown: %s", announcement.get("accession"), EQUALS_REPORTED)
        return out | {"status": UNCLEAR, "reason": EQUALS_REPORTED}
    top = niv.guidance_growth_pct(guidance.high, figures["revenue"])
    bottom = niv.guidance_growth_pct(guidance.low, figures["revenue"])
    change = niv.guidance_growth_pct(middle, figures["revenue"])
    if not _number(top) or not _number(bottom) or not _number(change):
        return out | {"status": UNCHECKED, "reason": NO_REPORTED}
    out.update({"status": FOUND, "low": guidance.low, "high": guidance.high, "middle": middle, "floor": guidance.floor,
                "quote": guidance.quote, "exhibit_url": exhibit_url, "year_ago": None,
                "reported": {"revenue": figures["revenue"], "end": figures["end"]},
                "change_pct": change, "top_pct": top, "low_pct": bottom, "growth_pct": figures["growth_pct"],
                "breaks_growth": breaks_growth(figures["growth_pct"], change, top, guidance.floor),
                "near_reported": near_reported(figures["growth_pct"], change, top, guidance.floor), "slows_growth": False})
    year_ago_end = _day(figures["year_ago_end"])
    if year_ago_end is not None:
        twin = quarter_after(loaded.get("facts_json"), loaded.get("cik"), figures["concepts"], year_ago_end,
                             announcement.get("filing_date") or "")
        if twin and twin["revenue"] > 0:
            out["year_ago"] = {**twin, "change_pct": niv.revenue_growth_pct(middle, twin["revenue"])}
            out["slows_growth"] = slows_growth(figures["growth_pct"], change, out["year_ago"]["change_pct"], guidance.floor)
    return out
