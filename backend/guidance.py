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

9. What the company guided a quarter ago (the card "what we will check in the next report"): the
   results announcement of the quarter before is read the same way, for the quarter that has now been
   reported, and set against the revenue that was reported: above the range, inside it or under it,
   measured from the nearer end. The quarter before is the report whose period ends the day before
   this quarter begins. Every results announcement filed for that quarter is read, and those that
   give a figure must agree. Nothing is said when anything is in doubt: no such report, two figures,
   a single figure whose sentence speaks of a spread or a midpoint (the range was not read), a single
   figure that may be the revenue that announcement reported, or revenue of the same quarter a year
   earlier that was restated since (the company changed how it presents revenue, and the old
   guidance was given on the old basis). A company may have changed its guidance during the quarter:
   this is what it said when it reported the quarter before: the card says "in the previous report" and
   links to that announcement. With it goes the rise or fall that guidance stood for when it was given,
   against the revenue that announcement reported (`_revenue_then`), when the report gives it. It classifies nothing.

10. The guidance for the full year (Guy, 25.12.2026: shown under its own title, beside the guidance for
   the next quarter when both exist). The same announcement is read by `read_year_guidance`: the
   fiscal year the reported quarter belongs to, and the next one after a fourth quarter. The figure
   is shown only when the filings bear it out (`annual_guidance`): it is above the revenue already
   reported since the fiscal year began, and worth at least two quarters like the one reported
   (after a fourth quarter nothing of the guided year has been reported, and a quarter's figure
   would pass for a year); what it leaves for the quarters that remain is, per quarter, within the
   same multiples of the reported quarter that item 5 uses; it is within those multiples of the
   full year before; and a single figure is not that year's revenue itself. The year before is the
   one an annual report states under the quarter's own revenue tag, and it is not used when the
   year-ago quarter was restated since (the year would be on the old basis; after a fourth quarter the
   year before is the one just reported, which is on the new basis already). With
   any of these missing or failing nothing is shown and nothing is said: the reader finds only part
   of the annual guidance that companies give, so its silence is not a finding. The comparison with
   the full year before is ours, not the method's, and it classifies nothing.

Nothing is estimated. A figure that was found and is in doubt is not shown, and the page says that
no clear guidance was found ("unclear"), which is not the same as finding none ("none").
"""
import hashlib
import logging
import re
import threading
from collections import OrderedDict
from datetime import date, timedelta
from typing import Any

from backend import filings as f
from backend import niv_method as niv
from backend.guidance_reader import (
    DISAGREE, Guidance, NOT_FOUND, QUARTER_UNCLEAR, Refusal, TOO_LARGE, read_guidance, read_year_guidance, same_when_rounded,
)
from backend.reaction import QUARTER_DAYS, REPORT_LEAD_DAYS, _as_dict, _field, pick_event
from backend.sec_client import SecError

log = logging.getLogger(__name__)

# The middle of the guidance must sit within these multiples of the revenue of the reported quarter.
PLAUSIBLE_RATIO = (0.25, 3.0)
TWIN_START_SLACK_DAYS = 7           # the quarter after a quarter starts within this many days of its end
NINE_MONTH_START_SLACK_DAYS = 3
QUARTER_APART_DAYS = (75, 125)      # between the ends of two quarters that follow one another

FOUND, NONE, UNCLEAR, NO_ANNOUNCEMENT, UNAVAILABLE = "found", "none", "unclear", "no_announcement", "unavailable"
UNCHECKED = "unchecked"       # a figure was read and the revenue of the reported quarter, to check it against, is missing
FAR_FROM_REPORTED = "the figure is far from the revenue of the reported quarter"
EQUALS_REPORTED = "the figure equals the revenue of the reported quarter"
EXHIBITS_DISAGREE = "two exhibits give different figures"
SPREAD_UNREAD = "a single figure beside a spread that was not read"
RESTATED_SHARE = 0.001        # a year-ago quarter filed again with an amount this far from the first was restated, not rounded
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


def _read_once(document: str, reported: int | None, period_end: str | None = None, filed: str | None = None,
               year: bool = False) -> Guidance | Refusal:
    """`read_guidance` (`read_year_guidance` for the full year), remembered by the content of the document:
    a filed document never changes."""
    key = ("year:" if year else "") + f"{reported}:{period_end}:{filed}:" + hashlib.sha256(
        document.encode("utf-8", errors="replace")).hexdigest()
    with _READINGS_LOCK:
        if key in _READINGS:
            _READINGS.move_to_end(key)
            return _READINGS[key]
    result = (read_year_guidance if year else read_guidance)(document, reported, period_end, filed)
    with _READINGS_LOCK:
        _READINGS[key] = result
        while len(_READINGS) > _READINGS_KEPT:
            _READINGS.popitem(last=False)
    return result


class _Once:
    """SEC as one page sees it: a list of exhibits or a document asked for twice is fetched once, and so is
    a failure. The announcement is read twice, for the next quarter and for the full year."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._kept: dict[tuple[Any, ...], tuple[Any, Exception | None]] = {}

    def _keep(self, key: tuple[Any, ...], fetch: Any) -> Any:
        if key not in self._kept:
            try:
                self._kept[key] = (fetch(), None)
            except (SecError, ValueError) as exc:
                self._kept[key] = (None, exc)
        value, error = self._kept[key]
        if error is not None:
            raise error
        return value

    def results_exhibits(self, cik: Any, accession: str) -> Any:
        return self._keep(("exhibits", cik, accession), lambda: self._client.results_exhibits(cik, accession))

    def filing_document(self, url: str) -> Any:
        return self._keep(("document", url), lambda: self._client.filing_document(url))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


def read_exhibits(client: Any, cik: Any, accession: str, reported: int | None, period_end: str | None = None,
                  filed: str | None = None, year: bool = False) -> tuple[Guidance, str] | Refusal | None:
    """(the guidance, the address of the exhibit it was read from), why there is none, or None when SEC cannot be reached.

    `period_end` is the day the reported quarter ended and `filed` the day the announcement was filed, when known.
    With `year` the guidance is the one for the full year.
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
        reading = _read_once(document, reported, period_end, filed, year)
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


# ---------- the guidance for the full year, and what the filings say it must agree with ----------

YEAR_SPANS = {1: f.PERIOD_BANDS["10-Q"], 2: f.YEAR_TO_DATE_BANDS[6], 3: f.YEAR_TO_DATE_BANDS[9],
              4: f.PERIOD_BANDS["10-K"]}                # days in so many quarters of one fiscal year
YEAR_END_SLACK_DAYS = 25            # the end of a fiscal year, counted back in whole quarters from the end of another period
SAME_DAY_SLACK_DAYS = 7             # two ends of one period, as two filings date it
TRANSITION_DAYS = 35                # the short period a company reports between two fiscal years when it moves its year-end
QUARTER_LENGTH_DAYS = 91.3
UNDER_TO_DATE = "the figure is not above the revenue already reported this fiscal year"
FAR_FROM_REST = "what the figure leaves for the rest of the year is far from the reported quarter"
FAR_FROM_YEAR = "the figure is far from the revenue of the full year before"
UNDER_TWO_QUARTERS = "the figure is under two quarters like the one reported"
LEAST_QUARTERS = 2                  # a year that is not worth this many quarters like the reported one is a quarter's figure
EQUALS_YEAR = "the figure equals the revenue of the full year before"
NO_YEAR_FIGURES = "the revenue of the fiscal year so far, or of the year before, is missing"
RESTATED_BASIS = "the year-ago quarter was restated: the year before is on another basis"
LEAST_DIGITS = 2                    # "about $2 billion" is held to be written to the tenth of a billion


def _span(facts_json: Any, concepts: list[str], ends: date, slack: int, days: tuple[int, int], known_by: str,
          not_after: bool = False, annual: bool = False) -> dict[str, Any] | None:
    """The revenue fact of a period that is `days` long and ends within `slack` days of `ends` (with `not_after`,
    on `ends` or up to `slack` days before it); the one that ends nearest. With `annual` it is a year as an
    annual report states it, not twelve months that another filing happens to add up.

    Only the concepts the reported quarter itself is tagged with are read: revenue under another tag may be
    another measure (revenue from contracts beside total revenue). Two periods that end together and begin on
    different days, or an amount that is not positive, leave it unknown which one the year is: None.
    """
    for concept in concepts:
        matches = []
        for fact in _facts(facts_json, concept):
            start, end = _day(fact.get("start")), _day(fact.get("end"))
            if start is None or end is None or not days[0] <= (end - start).days <= days[1]:
                continue
            if annual and not str(fact.get("form") or "").startswith("10-K"):
                continue
            if abs((end - ends).days) <= slack and not (not_after and end > ends):
                matches.append(fact)
        if not matches:
            continue
        nearest = min(abs((_day(fact["end"]) - ends).days) for fact in matches)
        same_end = [fact for fact in matches if abs((_day(fact["end"]) - ends).days) == nearest]
        starts = [_day(fact["start"]) for fact in same_end]
        if (max(starts) - min(starts)).days > SAME_DAY_SLACK_DAYS or len({fact["end"] for fact in same_end}) > 1:
            return None
        known = _known(same_end, known_by)
        return known if known is not None and known["val"] > 0 else None
    return None


def _year_before(facts_json: Any, concepts: list[str], begins: date, known_by: str) -> dict[str, Any] | None:
    """The full fiscal year that ended before the one that begins on `begins`: on the day before, or up to
    `TRANSITION_DAYS` earlier when the company moved the end of its year and a short period lies between the two."""
    return _span(facts_json, concepts, begins - timedelta(days=1), TRANSITION_DAYS, YEAR_SPANS[4], known_by,
                 not_after=True, annual=True)


def year_figures(facts_json: Any, concepts: list[str], reported: int, ended: date, known_by: str, newer: bool,
                 quarter_revenue: float) -> dict[str, Any] | None:
    """What a figure for the full year is held against, from the filings; None when any of it is missing.

    "to_date": revenue from the start of the fiscal year being guided to the end of the reported quarter
    (nothing after a fourth quarter: the guided year has not begun). "quarters_left": the quarters of that
    year still to be reported. "previous", "previous_end": revenue of the full year before the guided one, and
    the day it ended. `newer` says the filings do not hold the reported quarter yet (the announcement came
    before its report): its revenue is `quarter_revenue`, and the filings give the year up to the quarter before.

    The fiscal year begins where the filings say the period since its start begins, and the year before is
    the full year that ended there: a quarter number that is not this company's finds no such year.
    """
    quarter_back = ended - timedelta(days=round(QUARTER_LENGTH_DAYS))
    if reported == 4:                                        # the year just reported is the year before the guided one
        if not newer:
            year = _span(facts_json, concepts, ended, SAME_DAY_SLACK_DAYS, YEAR_SPANS[4], known_by, annual=True)
            return None if year is None else {"to_date": 0.0, "quarters_left": 4, "previous": float(year["val"]), "previous_end": year["end"]}
        nine = _span(facts_json, concepts, quarter_back, YEAR_END_SLACK_DAYS, YEAR_SPANS[3], known_by)
        if nine is None or not YEAR_SPANS[4][0] <= (ended - _day(nine["start"])).days <= YEAR_SPANS[4][1]:
            return None
        return {"to_date": 0.0, "quarters_left": 4, "previous": float(nine["val"]) + quarter_revenue, "previous_end": ended.isoformat()}
    held = reported - 1 if newer else reported               # the quarters of this year the filings hold
    to_date = quarter_revenue if newer else 0.0
    if held:
        so_far = _span(facts_json, concepts, quarter_back if newer else ended, YEAR_END_SLACK_DAYS if newer else SAME_DAY_SLACK_DAYS,
                       YEAR_SPANS[held], known_by)
        if so_far is None:
            return None
        begins = _day(so_far["start"])
        to_date += float(so_far["val"])
        if not newer and to_date < quarter_revenue * (1 - RESTATED_SHARE):
            return None                                      # the year so far holds the quarter itself
    else:
        begins = quarter_back + timedelta(days=1)            # a first quarter the filings do not hold yet
    before = (_year_before(facts_json, concepts, begins, known_by) if held
              else _span(facts_json, concepts, quarter_back, YEAR_END_SLACK_DAYS, YEAR_SPANS[4], known_by, annual=True))
    if before is None or not YEAR_SPANS[reported][0] <= (ended - _day(before["end"])).days <= YEAR_SPANS[reported][1] + TRANSITION_DAYS:
        return None
    return {"to_date": to_date, "quarters_left": 4 - reported, "previous": float(before["val"]), "previous_end": before["end"]}


_AMOUNT_WRITTEN = re.compile(r"[0-9][0-9,]{0,20}(?:\.[0-9]{1,6})?")
_WRITTEN_SCALES = (1.0, 1e3, 1e6, 1e9)


def _digits_written(quote: str | None, value: float) -> int | None:
    """With how many digits the quoted line writes `value` ("$4.0 billion": two), or None when it is not in the line."""
    most = None
    for token in _AMOUNT_WRITTEN.findall(quote or "")[:60]:
        plain = token.replace(",", "")
        try:
            number = float(plain)
        except ValueError:
            continue
        if number > 0 and any(abs(number * scale - value) <= 1e-9 * value for scale in _WRITTEN_SCALES):
            most = max(most or 0, len(plain.replace(".", "").lstrip("0")))
    return most


def _is_the_year_before(guidance: Guidance, previous: float) -> bool:
    """Is a single figure the revenue of the year before, as a line would write it: the same amount, to half of
    the last digit the figure is written with. A figure the quote does not show is judged by its own digits."""
    value = guidance.low
    digits = _digits_written(guidance.quote, value)
    if digits is None:
        return same_when_rounded(value, previous)
    step = 10.0 ** (len(str(round(value))) - max(digits, LEAST_DIGITS))
    return abs(previous - value) * 2 <= step


def annual_guidance(loaded: dict[str, Any], client: Any, announcement: dict[str, Any], reported: int | None,
                    figures: dict[str, Any] | None, period_end: Any, newer: bool,
                    comparison: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The revenue guidance for the full year, when the announcement gives one and the filings bear it out; else None.

    "previous" is the full year before the guided one, "change_pct" the middle of the guidance against it.
    None says nothing about the company: the figure was not found, or it was found and is in doubt.
    """
    ended = _day(period_end)
    if reported not in (1, 2, 3, 4) or ended is None or not figures:
        return None
    accession = announcement.get("accession")
    read = read_exhibits(client, announcement.get("cik"), accession, reported, period_end, announcement.get("filing_date"), year=True)
    if read is None or isinstance(read, Refusal):
        if isinstance(read, Refusal) and read.reason not in (NOT_FOUND, TOO_LARGE):
            log.info("Annual guidance of %s not shown: %s", accession, read.reason)
        return None
    guidance, exhibit_url = read
    middle = (guidance.low + guidance.high) / 2
    held = year_figures(loaded.get("facts_json"), figures["concepts"], reported, ended, announcement.get("filing_date") or "",
                        newer, figures["revenue"])
    low, high = PLAUSIBLE_RATIO
    doubt = (SPREAD_UNREAD if _spread_unread(guidance)
             else RESTATED_BASIS if reported != 4 and _restated(loaded.get("facts_json"), comparison)
             else NO_YEAR_FIGURES if held is None
             else UNDER_TO_DATE if guidance.low <= held["to_date"]
             else UNDER_TWO_QUARTERS if guidance.low < LEAST_QUARTERS * figures["revenue"]
             else FAR_FROM_REST if not low <= (middle - held["to_date"]) / held["quarters_left"] / figures["revenue"] <= high
             else FAR_FROM_YEAR if not low <= middle / held["previous"] <= high
             else EQUALS_YEAR if guidance.low == guidance.high and _is_the_year_before(guidance, held["previous"])
             else None)
    change = None if doubt else niv.revenue_growth_pct(middle, held["previous"])
    if doubt is None and not _number(change):
        doubt = NO_YEAR_FIGURES
    if doubt:
        log.info("Annual guidance of %s not shown: %s", accession, doubt)
        return None
    return {"low": guidance.low, "high": guidance.high, "middle": middle, "floor": guidance.floor, "quote": guidance.quote,
            "exhibit_url": exhibit_url, "next_year": reported == 4, "to_date": held["to_date"],
            "previous": {"revenue": held["previous"], "end": held["previous_end"]}, "change_pct": change}


# ---------- what the company guided a quarter ago, against what it has now reported ----------

ABOVE, TOP, INSIDE, BOTTOM, BELOW, MET = "above", "top", "inside", "bottom", "below", "met"
MAX_EARLIER_ANNOUNCEMENTS = 4       # results announcements within one quarter; more than this is not a company the rule fits
# a single figure whose own sentence speaks of a spread or of a midpoint was a range, and the range was not read
_SPREAD_UNREAD = re.compile(r"plus\s+or\s+minus|plus\s?/\s?minus|\+\s?/\s?-|\+\s?or\s?-|±|\bmid[- ]?point\b", re.I)


def _spread_unread(guidance: Guidance) -> bool:
    return guidance.low == guidance.high and _SPREAD_UNREAD.search(guidance.quote or "") is not None


def against_guidance(low: float, high: float, actual: float) -> tuple[str, float | None]:
    """Where the reported revenue ended against what was guided, and by how many percent of the nearer end.

    A distance the page would write as 0.0% is not written as a distance: the quarter ended at that
    end of the range ("top", "bottom"), or at the single figure that was guided ("met").
    """
    over, under = (actual / high - 1) * 100, (1 - actual / low) * 100
    if round(over, 1) > 0:
        return ABOVE, over
    if round(under, 1) > 0:
        return BELOW, under
    if high > low:
        return (TOP if actual > high else BOTTOM if actual < low else INSIDE), None
    return MET, None


def _report_before(loaded: dict[str, Any], begins: date) -> dict[str, Any] | None:
    """The periodic report whose period ended the day before `begins`, give or take the slack."""
    for report in loaded.get("periodic") or []:
        ended = _day(_field(report, "report_date"))
        if ended is not None and abs((begins - ended).days - 1) <= TWIN_START_SLACK_DAYS:
            return _as_dict(report)
    return None


def _announcements_of(loaded: dict[str, Any], report: dict[str, Any], current: dict[str, Any]) -> list[dict[str, Any]]:
    """Every results announcement that can speak of the quarter `report` covers, the oldest first.

    Filed after that quarter ended, within the time an announcement speaks of the quarter before it
    (`reaction.QUARTER_DAYS`), and before `current`, the announcement of the quarter after. Too many
    of them and none is read.
    """
    ended, before = _day(report.get("report_date")), current.get("filing_date") or ""
    if ended is None:
        return []
    own = [_as_dict(a) for a in loaded.get("announcements") or []
           if (filed := _day(_field(a, "filing_date"))) is not None and ended < filed <= ended + timedelta(days=QUARTER_DAYS)
           and _field(a, "filing_date") < before]
    own.sort(key=lambda a: a.get("filing_date") or "")
    return own if len(own) <= MAX_EARLIER_ANNOUNCEMENTS else []


def _restated(facts_json: Any, comparison: dict[str, Any] | None) -> bool:
    """Was the revenue of the same quarter a year earlier filed before with another amount.

    A company that changes how it presents revenue (Bill, 2026: revenue net of rewards) restates the
    year-ago quarter in the new report. What it guided a quarter ago was said on the old basis, and
    is not set against revenue on the new one.
    """
    values = ((((comparison or {}).get("sources") or {}).get("prior") or {}).get("revenue") or {}).get("values") or []
    for value in values:
        if not isinstance(value, dict) or not _number(value.get("value")):
            continue
        for fact in _facts(facts_json, value.get("concept") or ""):
            if (fact.get("start") == value.get("start") and fact.get("end") == value.get("end")
                    and abs(fact["val"] - value["value"]) > RESTATED_SHARE * abs(value["value"])):
                return True
    return False


def _revenue_then(loaded: dict[str, Any], before: dict[str, Any]) -> float | None:
    """The revenue of the quarter `before` reports, as that report gives it; None when it does not."""
    for report in loaded.get("periodic") or []:
        if _field(report, "accession") != before.get("accession") or isinstance(report, dict):
            continue
        quarter = niv.filing_periods(loaded.get("facts_json"), report).get("quarter")
        ended, said = (_day(quarter[1].end), _day(before.get("report_date"))) if quarter else (None, None)
        if ended is None or said is None or abs((ended - said).days) > TWIN_START_SLACK_DAYS:
            return None
        return quarter[1].revenue if _number(quarter[1].revenue) and quarter[1].revenue > 0 else None
    return None


def previous_guidance(loaded: dict[str, Any], filing: dict[str, Any], client: Any, announcement: dict[str, Any],
                      newer: bool, reported: int | None, figures: dict[str, Any] | None,
                      comparison: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the announcement of the quarter before guided for the reported quarter, set against its revenue.

    `announcement` is the one that reports the quarter, `figures` its revenue (`_quarter_figures`) and
    `comparison` the comparison they came from. None whenever the quarter before, its announcement or
    the figure in it is missing or in doubt.
    """
    ended = _day((figures or {}).get("end"))
    if not figures or ended is None or reported is None or _restated(loaded.get("facts_json"), comparison):
        return None
    if newer:                                    # the report on the page is the quarter before the announced one
        before = dict(filing)
    else:
        begins = _day(niv._quarter_start((((comparison or {}).get("sources") or {}).get("current") or {}).get("revenue")))
        before = _report_before(loaded, begins) if begins is not None else None
    before_ended = _day((before or {}).get("report_date"))
    if before_ended is None or not QUARTER_APART_DAYS[0] <= (ended - before_ended).days <= QUARTER_APART_DAYS[1]:
        return None
    quarter = fiscal_quarter(loaded.get("facts_json"), before)
    if quarter is None or quarter % 4 + 1 != reported:
        return None                              # the filings do not say it is the quarter right before
    found: list[tuple[Guidance, str, dict[str, Any]]] = []
    for earlier in _announcements_of(loaded, before, announcement):
        read = read_exhibits(client, earlier.get("cik"), earlier.get("accession"), quarter, before.get("report_date"),
                             earlier.get("filing_date"))
        if read is None:
            return None                          # one of them could not be read: they are not known to agree
        if isinstance(read, Refusal):
            if read.reason in (DISAGREE, EXHIBITS_DISAGREE):
                return None
            continue                             # it gives no figure for that quarter: an announcement of something else
        found.append((*read, earlier))
    if not found or len({(guidance.low, guidance.high) for guidance, _, _ in found}) > 1:
        return None                              # no figure, or two announcements that say different things
    guidance, exhibit_url, earlier = found[0]
    revenue, single = figures["revenue"], guidance.low == guidance.high
    then = _revenue_then(loaded, before)         # what that announcement reported: the guidance was said beside it
    doubt = None
    if not PLAUSIBLE_RATIO[0] <= (guidance.low + guidance.high) / 2 / revenue <= PLAUSIBLE_RATIO[1]:
        doubt = FAR_FROM_REPORTED
    elif _spread_unread(guidance):
        doubt = SPREAD_UNREAD
    elif single and (then is None or same_when_rounded(guidance.low, then)):
        doubt = EQUALS_REPORTED                  # it may be the revenue of the quarter that announcement reported
    if doubt:
        log.info("The guidance of a quarter ago (%s) is not shown: %s", earlier.get("accession"), doubt)
        return None
    place, by_pct = against_guidance(guidance.low, guidance.high, revenue)
    # the rise or fall that guidance stood for when it was given, as Niv computes it: against the quarter then reported
    low_pct, top_pct = niv.guidance_growth_pct(guidance.low, then), niv.guidance_growth_pct(guidance.high, then)
    known = then is not None and _number(low_pct) and _number(top_pct)
    return {"low": guidance.low, "high": guidance.high, "floor": any(g.floor for g, _, _ in found), "quote": guidance.quote,
            "exhibit_url": exhibit_url, "filing": earlier, "revenue": revenue, "place": place, "by_pct": by_pct,
            "then": then if known else None, "low_pct": low_pct if known else None, "top_pct": top_pct if known else None,
            # and what the quarter did in the end, against the same revenue: beside a wide range it says where it came in
            "actual_pct": niv.revenue_growth_pct(revenue, then) if known else None}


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
    With "found", "before" is `previous_guidance()`: what was guided a quarter ago for this quarter, or None.
    "annual" is `annual_guidance()`: the guidance for the full year, whatever was found for the quarter, or None.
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
    client = _Once(client)
    newer = _is_newer(announcement, filing)
    report_quarter = fiscal_quarter(loaded.get("facts_json"), filing)
    reported = None if report_quarter is None else report_quarter % 4 + 1 if newer else report_quarter
    source = (announced or {}).get("comparison") if newer else ((result or {}).get("comparisons") or {}).get("quarter")
    figures = _quarter_figures(source)
    out: dict[str, Any] = {"status": NONE, "filing": announcement, "reported_quarter": reported}

    period_end = figures["end"] if figures else None if newer else filing.get("report_date")
    read = read_exhibits(client, announcement.get("cik"), announcement.get("accession"), reported,
                         period_end if isinstance(period_end, str) else None, announcement.get("filing_date"))
    if read is None:
        return out | {"status": UNAVAILABLE}
    try:
        out["annual"] = annual_guidance(loaded, client, announcement, reported, figures,
                                        period_end if isinstance(period_end, str) else None, newer, source)
    except Exception:  # noqa: BLE001 - logged; the guidance for the next quarter stands without the one for the year
        log.exception("Reading the guidance for the full year failed")
        out["annual"] = None
    if isinstance(read, Refusal):
        log.info("Guidance of %s not shown: %s", announcement.get("accession"), read.reason)
        return out | {"status": NONE if read.reason in (NOT_FOUND, TOO_LARGE) else UNCLEAR, "reason": read.reason}
    guidance, exhibit_url = read
    if _spread_unread(guidance):         # "1.75 billion plus or minus 50 million" read as 1.75 billion: the range is not known
        log.info("Guidance of %s not shown: %s", announcement.get("accession"), SPREAD_UNREAD)
        return out | {"status": UNCLEAR, "reason": SPREAD_UNREAD}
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
    try:
        out["before"] = previous_guidance(loaded, filing, client, announcement, newer, reported, figures, source)
    except Exception:  # noqa: BLE001 - logged; the guidance for the next quarter stands without the one before it
        log.exception("Reading the guidance of a quarter ago failed")
        out["before"] = None
    return out
