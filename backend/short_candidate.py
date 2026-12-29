"""Lesson 17, steps 3 and 4: does the report explain the market reaction, and is the company a short candidate
of type 1, or of type 2: when its value rests on expectations, or after a run with nothing behind it.

The page already holds three separate things: how the share price reacted (`reaction.py`), what the
report says (`niv_method.py`, read here and never changed) and what the company guides to
(`guidance.py`). This module only puts them side by side, in the order of the lesson:

1. A weak report and a fall: the report is the reason. A candidate of type 1 ("a bad report or lowered
   guidance" is Niv's definition of bad news for a stock).
2. A report that looks strong and a fall: a contradiction, and it is not allowed to end there. The
   guidance is read. Guidance that breaks the growth assumption (either emphasis of `guidance.py`) is
   the reason: type 1. Otherwise expenses that rose faster than revenue are the reason (our
   inference from the lesson: today even fast growth is punished when the expenses rise). Otherwise
   a range of guidance that has the reported quarter inside it (Guy, 22.12.2026) is written beside
   the fall as a light to follow in the next report, and decides nothing. Otherwise
   guidance under the reported quarter of a company that is not growing by a double digit is written
   beside the fall and decides nothing: the growth-assumption test is for growth companies only.
   Otherwise nothing was found, and the answer is "cannot decide": no reason is made up.
3. A weak report and a rise: when the guidance is above the reported quarter, and above the same
   quarter a year earlier, it explains the rise and the company is not a candidate (Nvidia, the
   first quarter of fiscal 2024).
4. A company at the start of its road (stages 1 to 3, and it did not fall there from a higher
   stage): losses and rising expenses are not a weak report there. Guidance that breaks the growth
   assumption, after a fall, gives type 1.
4a. Step 4, the first slice (Rivian, the third quarter of 2021). When such a company fell on the
   reaction day, a year ago it was still before its revenue (stage 1 or 2, as the method places the
   comparable period), and it did not lower its guidance (it gave none, or the one it gave was read
   and is not under the reported quarter), its value rests on expectations and the state of the
   market decides: in a market that
   is weak for a reason, or in a crisis, it is a candidate of type 2; in a bull market it is not a
   candidate ("the same report in a bull market: not a short"); in a correction the state of the
   market is not clear and nothing is decided yet (the owner's decision, 25.12.2026: the source
   does not say); and while nobody has said what the market is, the answer is "cannot decide". The state of the market is what the user chose on the
   page (`MARKETS`). It is never read from prices and never guessed. Everywhere else in these
   stages the page says what it said before this slice. A company that stood at stage 3 a year ago
   as well is not known to be valued on expectations: the method places there every loss whose
   expenses did not improve (AMC with revenue 84% down, Intel with revenue 0.2% up). A stage a year
   ago that is not known may have been a higher one. A guidance under the reported quarter keeps
   its own line, whatever the market; one that could not be read leaves the page silent, because
   "the company lowered it" is type 1 and nobody checked.
4b. Step 4, the third slice (AMC, the first quarter of 2021): the other form of type 2, a run with
   nothing behind it. It is read only when none of the lines above was given. The share at least
   doubled after the reaction day (`RUN_RISE_PCT`: the owner's line of 25.12.2026, "from a doubling
   and up"; Niv gave no number), the report is weak, and the guidance does not support the rise
   (none was given, or the one that was read is not above the reported quarter). By the lesson the
   news comes first: the page lists the headlines of the days of the rise, and the reader says
   whether they hold a reason (`NEWS_CHOICES`). "No reason" is a candidate of type 2; "a reason"
   and no answer are "cannot decide". The tool never judges a headline. The state of the market
   has no part in it ("not related", by the lesson). At the start of the road only revenue that
   fell is a weak report: a company before its revenue may rise like this in its own right.
5. Lesson 18, case 6 (the owner, 25.12.2026: "the card says it"): a report that is not weak and a share that
   did not fall on the reaction day. No rule here gives a candidate then: type 1 asks for a fall, and type 2
   for a value that rests on expectations or for a run after a weak report. The card says "not a short
   candidate" and names what it rests on. It is said only where all of it was checked: a company past the
   start of its road that went up a stage, or that is at the top stage (a company standing at a lower stage
   "may be looked at for a short" by the method, so nothing is said of it), whose revenue did not fall and
   that did not turn from a profit to a loss, with no part of its guidance pointing down. A guidance under the reported quarter, or one that
   breaks the growth assumption, is a sign of its own that the method does not weigh on a day without a
   fall: the page stays silent. A guidance that was not given, or not checked, is written as such.
6. Anything else says nothing here: the page stays as it was.

What is deliberately not here:
- No threshold for the size of the reaction. Niv gave none, and Guy decided on 19.12.2026 that none
  is added: any fall counts, and the line always states its size and what came before it.
- "A weak report" is our reading of the lesson, in three plain signs: the company went down a stage,
  its revenue fell, or it moved from a net profit to a net loss.
- No type 3: by lesson 18 it is a short on a correction of an index or a commodity, never of a stock,
  so the classification of a report has no place for it.
- No threshold of any kind tells one state of the market from another: the user says which it is.
- No recommendation. The output is a classification by the method, with one reason and what would
  cancel it. Entering a trade is a matter for the chart, and is not decided here.

The guidance is a reason only as the page shows it: the line reads the guidance block's own status
and emphasis, so it never names a number or a reason that the block beside it does not show.

Every number is computed in Python from the three results; no language model is involved.
"""
import re
from datetime import date, datetime, timedelta
from typing import Any

from backend import guidance as g
from backend import market_calendar
from backend.conclusions import primary_comparison
from backend.niv_method import DOUBLE_DIGIT_GROWTH_PCT
from backend.views import (_SHOWN_DATE, _SHOWN_MOVE, _SHOWN_PRICE, _finite, _one_of, _shown, format_date, format_move,
                           format_price)

TYPE_1, TYPE_2, UNDECIDED, NOT_A_CANDIDATE = "type1", "type2", "undecided", "not_candidate"
STATUSES = frozenset({TYPE_1, TYPE_2, UNDECIDED, NOT_A_CANDIDATE})

# The state of the market, as the user chose it on the page. The four are the lesson's own; None is "not known".
BULL, CORRECTION, WEAK, CRISIS = "bull", "correction", "weak", "crisis"
MARKETS = (BULL, CORRECTION, WEAK, CRISIS)
# What it makes of a company whose value rests on expectations. A correction: the source does not say, and the
# owner decided (25.12.2026) that in a correction the state of the market is not clear, so nothing is decided yet.
BY_MARKET = {BULL: NOT_A_CANDIDATE, CORRECTION: UNDECIDED, WEAK: TYPE_2, CRISIS: TYPE_2, None: UNDECIDED}

STAGE_DROP, REVENUE_FELL, TURNED_TO_LOSS = "report_stage", "report_revenue", "report_loss"
REPORT_REASONS = frozenset({STAGE_DROP, REVENUE_FELL, TURNED_TO_LOSS})
GUIDANCE_FALL, GUIDANCE_SLOWER, EXPENSES_ROSE = "guidance_fall", "guidance_slower", "efficiency"
NONE_FOUND, GUIDANCE_LOWER, GUIDANCE_EXPLAINS = "none_found", "guidance_lower", "guidance_explains"
NO_SIGN = "no_sign"                     # a report that is not weak, and a share that did not fall on it (lesson 18, case 6)
GUIDANCE_NEAR = "guidance_near"         # the reported quarter lies inside the range of the guidance (Guy, 22.12.2026)
GUIDANCE_YEAR_LOWER = "guidance_year_lower"     # the guidance for the full year is under the revenue of the year before
EXPECTATIONS = "expectations"           # the value rests on expectations: the state of the market decides
RUN = "run"                             # the share at least doubled after a report that does not support the rise
# What the reader found in the news of the days of the rise; None is "not known". The tool brings the headlines
# and never judges them: an article about the rise itself is not a reason for it.
NO_NEWS, HAS_NEWS = "none", "found"
NEWS_CHOICES = (NO_NEWS, HAS_NEWS)
BY_NEWS = {NO_NEWS: TYPE_2, HAS_NEWS: UNDECIDED, None: UNDECIDED}
# From where the question of a run is raised. Niv said "hundreds of percent in days" and gave no number; the owner
# set the line on 25.12.2026: "from a doubling and up". It only opens the question, the report decides the rest.
RUN_RISE_PCT = 100.0
MAX_RUN_DAYS = 400                      # more trading days than any stretch between two reports
REASONS = {
    TYPE_1: REPORT_REASONS | {GUIDANCE_FALL, GUIDANCE_SLOWER},
    TYPE_2: frozenset({EXPECTATIONS, RUN}),
    UNDECIDED: frozenset({NONE_FOUND, GUIDANCE_LOWER, GUIDANCE_NEAR, GUIDANCE_YEAR_LOWER, EXPENSES_ROSE, EXPECTATIONS, RUN}),
    NOT_A_CANDIDATE: frozenset({GUIDANCE_EXPLAINS, EXPECTATIONS, NO_SIGN}),
}
READ, NOT_GIVEN, NOT_CHECKED = "read", "none", "unchecked"     # what became of the guidance when no reason was found
GUIDANCE_STATES = frozenset({READ, NOT_GIVEN, NOT_CHECKED})
EXPECTATION_STAGES = (1, 2, 3)          # the value of the company rests on expectations, not on its report
BEFORE_REVENUE = (1, 2)                 # no product that brings money in yet, or the first revenue is still awaited
TOP_STAGE = 7
BEFORE_WINDOWS = ("quarter", "year")    # what came before the reaction: the three months and the year up to it
BASES = frozenset({"quarter", "announced", "year_to_date", "annual"})


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _pair(comparison: dict[str, Any], key: str) -> tuple[Any, Any]:
    pair = (comparison.get("values") or {}).get(key)
    return (pair[0], pair[1]) if isinstance(pair, (list, tuple)) and len(pair) == 2 else (None, None)


def weak_report(comparison: dict[str, Any]) -> dict[str, Any] | None:
    """The first sign of a weak report in one comparison, or None when it shows none of the three."""
    stage = comparison.get("stage") or {}
    start, end = stage.get("from_stage"), stage.get("to_stage")
    if _whole(start) and _whole(end) and end < start:
        return {"reason": STAGE_DROP, "from": start, "to": end}
    fell = _revenue_fell(comparison)
    if fell:
        return fell
    prior, current = _pair(comparison, "net_income")
    if _finite(prior) and _finite(current) and prior > 0 and current < 0:
        return {"reason": TURNED_TO_LOSS}
    return None


def _revenue_fell(comparison: dict[str, Any]) -> dict[str, Any] | None:
    """Revenue that fell, by the figure the page writes."""
    growth = comparison.get("revenue_growth_pct")
    if _finite(growth) and round(growth, 1) < 0:
        return {"reason": REVENUE_FELL, "fall_pct": abs(round(growth, 1))}
    return None


def looks_strong(start: Any, end: Any) -> bool:
    """Said only of a report that climbed a stage, or that stayed at the top one.

    A report at the top stage is one of the two wherever the company came from, also when that is not known.
    """
    if not _whole(end):
        return False
    return end == TOP_STAGE if not _whole(start) else end > start or end == start == TOP_STAGE


def at_the_start(start: Any, end: Any, floor: Any = None) -> bool:
    """A company whose value rests on expectations: at stages 1 to 3, and not one that fell there from a higher stage.

    `floor` is what is known of the stage it came from when that stage itself is not (`from_at_least` of
    the method): a company that made a profit a year ago was above these stages, whichever of them it was at.
    """
    higher = max(EXPECTATION_STAGES)
    fell = (_whole(start) and start > higher) or (not _whole(start) and _whole(floor) and floor > higher)
    return _whole(end) and end in EXPECTATION_STAGES and not fell


def _expenses_rose(comparison: dict[str, Any]) -> dict[str, Any] | None:
    prior, current = comparison.get("efficiency_prior"), comparison.get("efficiency_current")
    if not _finite(prior) or not _finite(current):
        return None
    was, now = round(prior * 100, 1), round(current * 100, 1)
    return {"reason": EXPENSES_ROSE, "was": was, "now": now} if now > was else None


def _emphasised(shown: dict[str, Any]) -> bool:
    return shown.get("flag") is True or (shown.get("year_ago") or {}).get("flag") is True


def _read_guidance(guidance: dict[str, Any] | None, shown: dict[str, Any] | None) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """(what became of the guidance, the result, the block as the page shows it); the last two are empty unless it was read.

    A figure counts only when the block on the page shows it. A result the block could not write, or
    an emphasis of the result that the block does not carry, is a guidance that was not checked.
    """
    guidance = guidance if isinstance(guidance, dict) else {}
    shown = shown if isinstance(shown, dict) else {}
    if guidance.get("status") == g.NONE and shown.get("status") == "none":
        return NOT_GIVEN, {}, {}
    change = guidance.get("change_pct")
    if guidance.get("status") != g.FOUND or shown.get("status") != "found" or not _finite(change):
        return NOT_CHECKED, {}, {}
    if shown.get("flag") is not (guidance.get("breaks_growth") is True and round(change, 1) < 0):
        return NOT_CHECKED, {}, {}
    return READ, guidance, shown


def _broken_assumption(guidance: dict[str, Any], shown: dict[str, Any]) -> dict[str, Any] | None:
    """What the guidance says against the growth assumption: the two emphases of the guidance block, in its numbers."""
    if shown.get("flag") is True:
        return {"reason": GUIDANCE_FALL, "fall_pct": guidance["change_pct"]}
    year_ago, growth = (guidance.get("year_ago") or {}).get("change_pct"), guidance.get("growth_pct")
    if ((shown.get("year_ago") or {}).get("flag") is True and guidance.get("slows_growth") is True
            and _finite(year_ago) and _finite(growth) and round(year_ago, 1) < DOUBLE_DIGIT_GROWTH_PCT):
        return {"reason": GUIDANCE_SLOWER, "year_ago_pct": year_ago, "growth_pct": round(growth, 1)}
    return None


def _near_reported(guidance: dict[str, Any], shown: dict[str, Any]) -> dict[str, Any] | None:
    """A growth company whose range has the reported quarter inside it: written, a light to follow, and decides nothing.

    Guy, 22.12.2026, on a middle 0.1% under the reported quarter with a top 4.0% above it: "the middle
    of the range can mislead, because the guidance aims higher too... nothing drastic, so for now it
    cannot be decided; it lights a lamp and we follow it in the next report".
    """
    low, top = guidance.get("low_pct"), guidance.get("top_pct")
    if not shown or shown.get("near") is not True or _emphasised(shown) or shown.get("floor"):
        return None
    if guidance.get("near_reported") is not True or not _finite(low) or not _finite(top):
        return None
    if round(guidance["change_pct"], 1) >= 0 or round(low, 1) >= 0 or round(top, 1) <= 0:
        return None
    return {"reason": GUIDANCE_NEAR, "low_pct": low, "top_pct": top}


def _lower_without_growth(guidance: dict[str, Any], shown: dict[str, Any]) -> dict[str, Any] | None:
    """Guidance under the reported quarter that the growth-assumption test does not cover: written, and decides nothing."""
    if not shown or _emphasised(shown) or shown.get("floor") or (shown.get("change") or {}).get("direction") != "down":
        return None
    if round(guidance["change_pct"], 1) >= 0:
        return None
    growth = guidance.get("growth_pct")
    growth = round(growth, 1) if _finite(growth) else None
    if growth is not None and growth >= DOUBLE_DIGIT_GROWTH_PCT:
        return None                     # a growth company: the emphasis decides, and it is not there
    return {"reason": GUIDANCE_LOWER, "fall_pct": guidance["change_pct"], "growth_pct": growth}


def _explains_a_rise(guidance: dict[str, Any], shown: dict[str, Any]) -> dict[str, Any] | None:
    """Guidance above the quarter that was just reported and above the same quarter a year earlier.

    The second comparison keeps a seasonal jump from being read as growth: a retailer that guides its
    holiday quarter a third above the autumn one, and under last year's holiday quarter, explains
    nothing. Without the quarter a year earlier that cannot be told apart, so nothing is said. A
    floor ("at least") is not a figure to compare.
    """
    if not shown or _emphasised(shown) or shown.get("floor"):
        return None
    if (shown.get("change") or {}).get("direction") != "up" or (shown.get("year_ago") or {}).get("direction") != "up":
        return None
    year_ago = (guidance.get("year_ago") or {}).get("change_pct")
    if round(guidance["change_pct"], 1) <= 0 or not _finite(year_ago) or round(year_ago, 1) <= 0:
        return None                     # a figure that rounds to "the same" is not above
    return {"rise_pct": guidance["change_pct"]}


def _annual_beside(shown: Any) -> dict[str, Any] | None:
    """The company's guidance for the full year as the guidance block beside the line shows it, or None.

    `change` and `direction` are the block's own: the middle of a range, or the single figure, against the
    revenue of the year before. `under` says that some part of it points down, however small: the change itself,
    or the low end of a range that is under the year before, as the two amounts are written. A floor ("at
    least") under the year before points nowhere that is known, and counts as pointing down. `around` is a
    range that holds the year before: its low end is under it and its middle is not.
    """
    annual = shown.get("annual") if isinstance(shown, dict) else None
    if not isinstance(annual, dict):
        return None
    move = _clean_shown_move(annual.get("change"))
    previous = annual.get("previous") if isinstance(annual.get("previous"), dict) else {}
    low, year_before = _float_or_none(annual.get("low")), _float_or_none(previous.get("revenue"))
    if move is None or low is None or year_before is None or not 0 < low or not 0 < year_before:
        return None
    ranged = annual.get("high") is not None
    reaches_under = ranged and low < year_before
    return {"change": move["change"], "direction": move["direction"], "floor": annual.get("floor") is True and not ranged,
            "under": move["direction"] == "down" or reaches_under, "around": reaches_under and move["direction"] != "down"}


def _annual_part(annual: Any) -> dict[str, Any] | None:
    """What the line writes of the guidance for the year: its change against the year before, as the block shows it."""
    if not isinstance(annual, dict):
        return None
    move = _clean_shown_move(annual)
    if move is None:
        return None
    floor, around = annual.get("floor") is True, annual.get("around") is True
    return move | {"floor": floor and not around, "around": around and move["direction"] != "down"}


def _year_is_lower(annual: dict[str, Any] | None) -> bool:
    """The guidance for the year is under the year before by a change the rules count; a floor says no such thing."""
    return bool(annual) and annual["direction"] == "down" and not annual["floor"] and _counts(annual)


def _same_event(reaction: dict[str, Any], filing: dict[str, Any], basis: str | None) -> bool:
    """The reaction was measured on the results that the comparison on the page is about."""
    event = reaction.get("filing")
    if not isinstance(event, dict):
        return False
    newer = reaction.get("basis") == "announcement" and g._is_newer(event, filing)
    return newer == (basis == "announced")


def market_of(chosen: Any) -> str | None:
    """The state of the market as the user chose it, or None: anything that is not one of the four is "not known"."""
    return chosen if isinstance(chosen, str) and chosen in MARKETS else None


def on_expectations(start: Any, end: Any, floor: Any, revenue_fell: bool) -> bool:
    """A company whose value rests on expectations, as far as the report can say: the state of the market decides for it.

    At the start of its road, and a year ago it was still before its revenue (`BEFORE_REVENUE`: the stage the
    method gives the comparable period, which today is stage 1, no revenue in that period). Stage 3 a year ago
    is not enough: the method places there every loss whose expenses did not improve, a carmaker in its first
    year of deliveries and a forty-year-old chip maker alike. With no revenue a year ago there is no growth to
    measure, so `revenue_fell` cannot be true on the page's own path; it is kept as a guard for any other caller.
    """
    return at_the_start(start, end, floor) and _whole(start) and start in BEFORE_REVENUE and not revenue_fell


def revenue_fell(comparison: dict[str, Any]) -> bool:
    """The revenue of the period is under the comparable one, as the page writes it (one decimal)."""
    growth = comparison.get("revenue_growth_pct")
    return _finite(growth) and round(growth, 1) < 0


def news_of(chosen: Any) -> str | None:
    """What the reader found in the news, as chosen on the page, or None: anything else is "not known"."""
    return chosen if isinstance(chosen, str) and chosen in NEWS_CHOICES else None


def build_candidate(reaction: dict[str, Any] | None, guidance: dict[str, Any] | None,
                    shown_guidance: dict[str, Any] | None, reading_view: dict[str, Any] | None,
                    result: dict[str, Any] | None, announced: dict[str, Any] | None,
                    filing: dict[str, Any], market: Any = None, news: Any = None) -> dict[str, Any] | None:
    """The line of the short classification, or None when there is nothing to say.

    The cross-check of the report with the reaction day comes first, and the first that fits decides (`_by_the_reaction`,
    same arguments). Only when it says nothing is the test of a run read: what the share did after the day.
    `news` is what the reader found in the news of the days of the rise (`NEWS_CHOICES`), or None.
    """
    found = _by_the_reaction(reaction, guidance, shown_guidance, reading_view, result, announced, filing, market)
    if found is None:
        found = _after_a_run(reaction, guidance, shown_guidance, reading_view, result, announced, filing, news)
    if found is None:
        found = _no_sign(reaction, guidance, shown_guidance, reading_view, result, announced, filing)
    return found


def _no_sign(reaction: dict[str, Any] | None, guidance: dict[str, Any] | None,
             shown_guidance: dict[str, Any] | None, reading_view: dict[str, Any] | None,
             result: dict[str, Any] | None, announced: dict[str, Any] | None,
             filing: dict[str, Any]) -> dict[str, Any] | None:
    """A report that is not weak and a share that did not fall on it: not a candidate, and the line says what it rests on.

    Read last, after the two tests above said nothing. Every part has to be known: a company that went up a
    stage past the start of the road, or that is at the top stage (`_sound_stages`), revenue that did not fall,
    and no move from a profit to a loss. A guidance with any part that points down (`_guidance_not_down`) is a
    sign the method does not weigh without a fall, so nothing is said of it here.
    """
    if not reaction or reaction.get("status") != "ok" or not _finite(reaction.get("change")):
        return None
    basis, comparison = primary_comparison(reading_view, result, announced)
    if not comparison or basis not in BASES or not _same_event(reaction, filing, basis):
        return None
    _, direction = format_move(reaction["change"])
    if direction not in ("up", "flat"):
        return None
    stage = comparison.get("stage") or {}
    start, end = stage.get("from_stage"), stage.get("to_stage")
    if not _report_is_not_weak(comparison, reading_view):
        return None
    growth = comparison["revenue_growth_pct"]
    state, read, shown = _read_guidance(guidance, shown_guidance)
    if state == READ and (_broken_assumption(read, shown) or read["change_pct"] < 0 or not _guidance_not_down(shown)):
        return None
    annual = _annual_beside(shown_guidance)
    if annual and annual["under"]:
        return None                     # a guidance for the year that points down is a sign as well: nothing is said
    before = {w["key"]: w["change"] for w in reaction.get("before") or []
              if isinstance(w, dict) and w.get("key") in BEFORE_WINDOWS and _finite(w.get("change"))}
    return {"basis": basis, "reaction": reaction["change"], "before": before, "strong_report": False,
            "status": NOT_A_CANDIDATE, "reason": NO_SIGN, "from": start, "to": end,
            "revenue": "up" if round(growth, 1) > 0 else "flat", "guidance": state, "annual": _annual_part(annual)}


def _after_a_run(reaction: dict[str, Any] | None, guidance: dict[str, Any] | None,
                 shown_guidance: dict[str, Any] | None, reading_view: dict[str, Any] | None,
                 result: dict[str, Any] | None, announced: dict[str, Any] | None,
                 filing: dict[str, Any], news: Any) -> dict[str, Any] | None:
    """The other form of type 2: the share at least doubled after a report that does not support the rise.

    The lesson's order (AMC): news first, then the report. The tool knows the size of the rise and what the report
    says; whether the news gives a reason is the reader's to say, and until then nothing is decided. The state of
    the market has no part here ("not related", by the lesson). Nothing is said when the guidance was not read,
    when it is above the reported quarter, or when the report is not weak: a company before its revenue can rise
    like this in its own right.
    """
    if not reaction or reaction.get("status") != "ok" or not _finite(reaction.get("change")):
        return None
    after = reaction.get("after")
    if not isinstance(after, dict) or after.get("status") != "ok":
        return None
    if after.get("split_adjusted") is not False:
        # after a split the closes of the measurement are not the prices the share trades at, and the page shows
        # the price of today beside them: nothing is said
        return None
    rise, days = after.get("rise"), after.get("days")
    if not _finite(rise) or round(rise * 100, 1) < RUN_RISE_PCT or not _whole(days) or not 1 <= days <= MAX_RUN_DAYS:
        return None
    last = after.get("last_close")
    if not _finite(last) or last <= 0:
        return None                     # where the share stands now is part of the line: without it nothing is said
    basis, comparison = primary_comparison(reading_view, result, announced)
    if not comparison or basis not in BASES or not _same_event(reaction, filing, basis):
        return None
    stage = comparison.get("stage") or {}
    if at_the_start(stage.get("from_stage"), stage.get("to_stage"), stage.get("from_at_least")):
        # at the start of the road losses and a lower stage are not a weak report; revenue that fell is (a cinema
        # chain, not a start-up), whatever else the report shows
        weak = _revenue_fell(comparison)
    else:
        weak = weak_report(comparison)
    if not weak:
        return None
    state, read, shown = _read_guidance(guidance, shown_guidance)
    # a guidance supports a rise only when it is above the reported quarter: none given, or one read that is not above it
    held_down = state == NOT_GIVEN or (state == READ and not shown.get("floor") and round(read["change_pct"], 1) <= 0)
    if not held_down:
        return None
    before = {w["key"]: w["change"] for w in reaction.get("before") or []
              if isinstance(w, dict) and w.get("key") in BEFORE_WINDOWS and _finite(w.get("change"))}
    news = news_of(news)
    return {"basis": basis, "reaction": reaction["change"], "before": before, "strong_report": False,
            "status": BY_NEWS[news], "reason": RUN, "asks_news": True, "news": news, "weak": weak,
            "run": {"rise": rise, "days": days, "from_day": after.get("base_day"), "from_close": after.get("base_close"),
                    "peak_day": after.get("peak_day"), "peak_close": after.get("peak_close"), "last_close": last,
                    "last_day": after.get("last_day")}}


def _report_is_not_weak(comparison: dict[str, Any], reading_view: dict[str, Any] | None) -> bool:
    """Whether the page may write "the report is not weak": every part of it is known, and none speaks against it.

    The company went up a stage past the start of its road or is at the top stage (`_sound_stages`), no other
    comparison of the same report stands or falls (the page would write "may be looked at for a short" beside
    the line), and the revenue and the two net incomes are numbers that show no weak sign.
    """
    stage = comparison.get("stage") or {}
    start, end, floor = stage.get("from_stage"), stage.get("to_stage"), stage.get("from_at_least")
    if not _sound_stages(start, end, stage.get("returned")) or at_the_start(start, end, floor):
        return False
    if _another_comparison_stands_or_falls(reading_view):
        return False
    growth, (prior, current) = comparison.get("revenue_growth_pct"), _pair(comparison, "net_income")
    # a sign that could not be checked is not a sign that is absent
    return _finite(growth) and _finite(prior) and _finite(current) and not weak_report(comparison)


def _by_the_reaction(reaction: dict[str, Any] | None, guidance: dict[str, Any] | None,
                     shown_guidance: dict[str, Any] | None, reading_view: dict[str, Any] | None,
                     result: dict[str, Any] | None, announced: dict[str, Any] | None,
                     filing: dict[str, Any], market: Any = None) -> dict[str, Any] | None:
    """The cross-check of the report with the reaction, or None when there is nothing to say.

    `reaction` is `reaction.build_reaction()` output, `guidance` is `guidance.build_guidance()` output
    and `shown_guidance` is its view (`views.build_guidance_view()`), `reading_view`, `result` and
    `announced` are what the report reading returned (as for `conclusions.build_conclusions`), and
    `filing` is the report the page is computed from. `market` is the state of the market the user chose
    (`MARKETS`), or None when it is not known: it decides only for a company whose value rests on expectations.
    """
    if not reaction or reaction.get("status") != "ok" or not _finite(reaction.get("change")):
        return None
    basis, comparison = primary_comparison(reading_view, result, announced)
    if not comparison or basis not in BASES or not _same_event(reaction, filing, basis):
        return None
    _, direction = format_move(reaction["change"])
    if direction not in ("up", "down"):
        return None                     # a flat day: the page stays as it was
    before = {w["key"]: w["change"] for w in reaction.get("before") or []
              if isinstance(w, dict) and w.get("key") in BEFORE_WINDOWS and _finite(w.get("change"))}
    stage = comparison.get("stage") or {}
    start, end, floor = stage.get("from_stage"), stage.get("to_stage"), stage.get("from_at_least")
    out = {"basis": basis, "reaction": reaction["change"], "before": before, "strong_report": False}
    state, read, shown = _read_guidance(guidance, shown_guidance)
    broken = _broken_assumption(read, shown) if state == READ else None
    lower = _lower_without_growth(read, shown) if state == READ else None
    lower = (_near_reported(read, shown) if state == READ else None) or lower
    if at_the_start(start, end, floor):
        # losses and rising expenses are not a weak report here; after a fall the company's own guidance comes first
        if direction == "down" and broken:
            return out | {"status": TYPE_1, **broken}
        if direction != "down":
            return None                 # a rise: the test of a run is a later slice
        if lower:
            return out | {"status": UNDECIDED, **lower}     # written, and decides nothing, whatever the market: as before step 4
        # "the company lowered it = type 1; it did not = the market": only a guidance known not to be lowered goes on.
        # None was given, or the one that was read is not under the reported quarter (a floor under it is not known either)
        held = state == NOT_GIVEN or (state == READ and round(read["change_pct"], 1) >= 0)
        if not held or not on_expectations(start, end, floor, revenue_fell(comparison)):
            return None                 # as before step 4
        # the value rests on expectations: whether they can be realised is a matter of the market, and the page offers the choice
        market = market_of(market)
        return out | {"status": BY_MARKET[market], "reason": EXPECTATIONS, "stage": end, "asks_market": True, "market": market}
    weak = weak_report(comparison)
    if weak:
        if direction == "down":
            return out | {"status": TYPE_1, **weak}
        explained = _explains_a_rise(read, shown) if state == READ else None
        return out | {"status": NOT_A_CANDIDATE, "reason": GUIDANCE_EXPLAINS, **explained, "weak": weak} if explained else None
    if not _whole(end) or direction == "up":
        return None                     # a report that cannot be placed, or a rise after a report that is not weak
    out["strong_report"] = looks_strong(start, end)
    if broken:
        return out | {"status": TYPE_1, **broken}
    expenses = _expenses_rose(comparison)
    if expenses:
        # written, and decides nothing (Guy, 20.12.2026): one quarter of expenses does not tell a decline from a habit
        return out | {"status": UNDECIDED, **expenses}
    if lower:
        return out | {"status": UNDECIDED, **lower}     # written, and decides nothing
    annual = _annual_part(_annual_beside(shown_guidance))
    if _year_is_lower(annual):
        # the line says "the report is not weak" against the guidance (owner, 29.12.2026): of a report the page cannot
        # call so, nothing is said, and the block of the guidance and the conclusions speak for themselves
        if not _report_is_not_weak(comparison, reading_view):
            return None
        # written, and decides nothing: the guidance for the year is shown beside the line, and classifies nothing
        return out | {"status": UNDECIDED, "reason": GUIDANCE_YEAR_LOWER, "guidance": state, "annual": annual,
                      "quarter_holds": state == READ and _guidance_not_down(shown)}
    return out | {"status": UNDECIDED, "reason": NONE_FOUND, "guidance": state, "annual": annual}


# ---------- the words ----------

_WHO = {
    False: {"explains": "הדוח מסביר", "strong": "אחרי דוח שנראה חזק", "in": "בדוח", "weak": "אחרי דוח חלש", "after": "אחרי הדוח",
            "sound": "הדוח לא חלש", "after_it": "אחריו", "itself": "הדוח עצמו לא חלש", "no_support": "והדוח לא תומך בו"},
    True: {"explains": "התוצאות מסבירות", "strong": "אחרי תוצאות שנראות חזקות", "in": "בתוצאות", "weak": "אחרי תוצאות חלשות",
           "after": "אחרי התוצאות", "sound": "התוצאות לא חלשות", "after_it": "אחריהן", "itself": "התוצאות עצמן לא חלשות",
           "no_support": "והתוצאות לא תומכות בו"},
}
_AGAINST = {"quarter": "מול הרבעון המקביל אשתקד", "announced": "מול הרבעון המקביל אשתקד",
            "year_to_date": "מול התקופה המקבילה אשתקד", "annual": "מול השנה הקודמת"}
_YEAR_AGO_HE = {"quarter": "ברבעון המקביל אשתקד", "announced": "ברבעון המקביל אשתקד",
                "year_to_date": "בתקופה המקבילה אשתקד", "annual": "בשנה הקודמת"}
_REPORTED_HE = {"quarter": "ברבעון שדווח", "announced": "ברבעון שדווח",
                "year_to_date": "בתקופה שדווחה", "annual": "בשנה שדווחה"}
# A verdict names what it is a verdict of, and a type never stands alone: the product goes to the public (owner, 25.12.2026)
TITLES = {TYPE_1: "מועמדת לשורט, סוג 1 (דוח או צפי חלשים)", TYPE_2: "מועמדת לשורט, סוג 2 (תמחור יתר)",
          UNDECIDED: "אי אפשר להכריע לשורט",
          NOT_A_CANDIDATE: "לא מועמדת לשורט"}
MARKET_LABELS_HE = {None: "לא ידוע", BULL: "שורי", CORRECTION: "תיקון", WEAK: "חלש עם סיבה", CRISIS: "משבר"}
# The reason, in the words of the method: a value that rests on expectations, and whether the market lets them be realised.
_MARKET_LEAD_HE = {None: "השווי נשען על ציפיות ומצב השוק לא ידוע, ולכן",
                   BULL: "השווי נשען על ציפיות, והשוק תומך בהן",
                   CORRECTION: "השווי נשען על ציפיות ומצב השוק לא ברור, ולכן",
                   WEAK: "השווי נשען על ציפיות שהשוק לא מאפשר לממש",
                   CRISIS: "השווי נשען על ציפיות שהשוק לא מאפשר לממש"}
NEWS_LABELS_HE = {None: "לא ידוע", NO_NEWS: "אין סיבה", HAS_NEWS: "יש סיבה"}
# The reason of a run: the rise, the report behind it, and what the reader found in the news
_NEWS_LEAD_HE = {None: "המניה זינקה {weak}, ולא ידוע אם יש לזה סיבה בחדשות, ולכן",
                 HAS_NEWS: "המניה זינקה {weak}, ויש לזה סיבה בחדשות, ולכן",
                 NO_NEWS: "המניה זינקה {weak}, בלי סיבה בחדשות"}
NOT_YET_HE = "לא ניתן להכריע לשורט בשלב זה"        # the verdict in a correction, in the owner's words
STRONGER_MARKET_HE = "כשהשוק מתחזק הוא מתבטל."
NOT_AN_ENTRY_HE = "סיווג בלבד, לא כניסה לעסקה."
A_REASON_APPEARS_HE = "כשמתפרסמת סיבה לעלייה הוא מתבטל."
CANCELS_HE = {
    STAGE_DROP: "כשדוח מחזיר את החברה לשלב שממנו ירדה הוא מתבטל.",
    TURNED_TO_LOSS: "כשדוח מחזיר את החברה לרווח נקי הוא מתבטל.",
}
RESTORES_GROWTH_HE = "כשדוח או צפי מחזירים את הצמיחה הוא מתבטל."
UNDECIDED_HE = "זו יכולה להיות הזדמנות, או בעיה שלא רואים במספרים. ייתכן שהסיבה בחדשות או בשיחת המשקיעים."
# a fall after a climb can also be people taking their profit (lesson 15); said whenever the price rose before, with no threshold
AFTER_A_RISE_HE = ("זו יכולה להיות הזדמנות, בעיה שלא רואים במספרים, או מימוש רווחים אחרי העלייה. "
                   "ייתכן שהסיבה בחדשות או בשיחת המשקיעים.")
LOWER_HE = "ייתכן שיש סיבה נוספת בחדשות או בשיחת המשקיעים."
LOWER_AFTER_A_RISE_HE = "זה יכול להיות גם מימוש רווחים אחרי העלייה. ייתכן שיש סיבה נוספת בחדשות או בשיחת המשקיעים."
_NO_REASON_HE = {READ: "לא נמצאה סיבה לירידה {where} או בצפי",
                 NOT_GIVEN: "לא נמצאה סיבה לירידה {where}, ולא נמצא צפי לרבעון הבא",
                 NOT_CHECKED: "לא נמצאה סיבה לירידה {where}, והצפי לרבעון הבא לא נבדק"}
# what became of the guidance, beside a report that is not weak: said as it is, and never more than was checked
_GUIDANCE_BESIDE_HE = {READ: " הצפי לרבעון הבא לא נמוך מההכנסות של הרבעון שדווח.",
                       NOT_GIVEN: " לא נמצא צפי לרבעון הבא.",
                       NOT_CHECKED: " הצפי לרבעון הבא לא נבדק."}
# beside a guidance for the year, "the guidance" in the title is named as the one for the quarter
_NO_REASON_BESIDE_YEAR_HE = "לא נמצאה סיבה לירידה {where} או בצפי לרבעון הבא"
_YEAR_BEFORE_HE = "מההכנסות של השנה הקודמת"
_BEFORE_HE = {"quarter": "ברבעון הקודם", "year": "ב-12 החודשים האחרונים"}
_MOVED_HE = {"up": "עלתה", "down": "ירדה"}
_DIRECTIONS = frozenset({"up", "down", "flat"})
_SHOWN_PCT = re.compile(r"[0-9]{1,3}(,[0-9]{3})*\.[0-9]%")
_SHOWN_PER_100 = re.compile(r"[0-9]{1,3}(,[0-9]{3})*\.[0-9]")


def cancel_note(reason: str) -> str:
    return f"{NOT_AN_ENTRY_HE} {CANCELS_HE.get(reason, RESTORES_GROWTH_HE)}"


def _pct(value: float) -> str:
    return f"{abs(value):,.1f}%"


def _weak_words(view: dict[str, Any], against: str, as_noun: bool) -> str:
    reason = view["reason"]
    if reason == STAGE_DROP:
        move = f"משלב {view['from']} לשלב {view['to']}"
        return f"ירידה {move}" if as_noun else f"החברה ירדה {move}"
    if reason == REVENUE_FELL:
        return (f"ירידה של {view['fall']} בהכנסות {against}" if as_noun
                else f"ההכנסות ירדו ב-{view['fall']} {against}")
    return "מעבר מרווח נקי להפסד נקי" if as_noun else "החברה עברה מרווח נקי להפסד נקי"


def _slower_words(view: dict[str, Any]) -> str:
    twin = "מההכנסות של הרבעון המקביל אשתקד"
    pace = "אחרי שההכנסות יותר מהוכפלו ברבעון שדווח" if view["doubled"] else f"אחרי צמיחה של {view['growth']} ברבעון שדווח"
    if view["year_ago_direction"] == "up":
        return f"והצפי לרבעון הבא גבוה רק ב-{view['year_ago']} {twin}, {pace}"
    if view["year_ago_direction"] == "down":
        return f"והצפי לרבעון הבא נמוך ב-{view['year_ago']} {twin}, {pace}"
    return f"והצפי לרבעון הבא זהה להכנסות של הרבעון המקביל אשתקד, {pace}"


def _growth_words(view: dict[str, Any]) -> str:
    """The growth of the reported quarter, beside a guidance that the growth-assumption test does not cover."""
    if view["growth"] is None:
        return ""
    if view["growth_direction"] == "flat":
        return " ההכנסות כמעט לא השתנו מול הרבעון המקביל אשתקד."
    if view["growth_direction"] == "down":
        return f" ההכנסות ירדו ב-{view['growth']} מול הרבעון המקביל אשתקד."
    return f" ההכנסות גדלו ב-{view['growth']} מול הרבעון המקביל אשתקד, פחות מצמיחה דו-ספרתית."


def _annual_words(annual: dict[str, Any] | None) -> str:
    """The guidance for the full year in one sentence that names it as such, or nothing.

    A range that holds the year before is said to move around it: its middle alone would say more than the
    company did. A change too small for the rules to count is "almost the same", in either direction. A floor
    ("at least") is said only when it is above the year before: under it, it says nothing of where the year is
    going. A year under the year before by a change that counts is never said here: it has a line of its own.
    """
    if not annual:
        return ""
    if annual["around"]:
        return " הצפי השנתי של החברה נע סביב ההכנסות של השנה הקודמת."
    if annual["floor"]:
        return f" הצפי השנתי של החברה גבוה לפחות ב-{annual['change']} {_YEAR_BEFORE_HE}." if annual["direction"] == "up" else ""
    if not _counts(annual):
        return " הצפי השנתי של החברה כמעט זהה להכנסות של השנה הקודמת."
    return f" הצפי השנתי של החברה גבוה ב-{annual['change']} {_YEAR_BEFORE_HE}." if annual["direction"] == "up" else ""


def _quarter_beside_a_lower_year(view: dict[str, Any]) -> str:
    """What became of the guidance for the quarter, beside a year that is lower. One that was read is said only
    when no part of its block points down; otherwise its own block says what it is, and the line adds nothing."""
    if view["guidance"] == READ:
        return _GUIDANCE_BESIDE_HE[READ] if view["quarter_holds"] else ""
    return _GUIDANCE_BESIDE_HE[view["guidance"]]


def _before_words(before: list[dict[str, str]]) -> str:
    """What the share price did before the reaction day, in one sentence, or nothing."""
    parts = []
    for index, window in enumerate(before):
        did = "כמעט לא זזה" if window["direction"] == "flat" else f"{_MOVED_HE[window['direction']]} {window['change']}"
        parts.append(f"{_BEFORE_HE[window['key']]} {'המניה ' if index == 0 else ''}{did}")
    return f" {', ו'.join(parts)}." if parts else ""


def words(view: dict[str, Any]) -> dict[str, str | None]:
    """The sentences of a view whose parts are already in the shapes the page prints.

    `lead` is the reason and `title` is the classification: the page writes them as one line that
    opens with the reason, with `join` between them (a colon, or a space after "ולכן": the verdict is said once). `text` is the reaction, the numbers behind the reason and what came before.
    `head` and `tail` are `text` cut at the place where the page links to its conclusions, or None when the line has no such place.
    """
    who, against = _WHO[view["basis"] == "announced"], _AGAINST[view["basis"]]
    status, reason = view["status"], view["reason"]
    if reason == RUN:
        run = view["run"]
        took = "ביום מסחר אחד" if run["days"] == 1 else f"ב-{run['days']} ימי מסחר"
        # the run is not where the share stands: the last close is written with its day, beside the price of today
        since = f", ומאז ירדה ל-{run['last_close']} דולר בסגירה של {run['last_day']}" if run["last_close"] else ""
        text = (f"המניה עלתה {run['rise']} {took} {who['after']}, מ-{run['from_close']} דולר ב-{run['from_day']} "
                f"ל-{run['peak_close']} דולר ב-{run['peak_day']}{since}. {_weak_words(view['weak'], against, as_noun=False)}.")
        lead = _NEWS_LEAD_HE[view["news"]].format(weak=who["weak"])
        return {"title": TITLES[status], "lead": lead, "join": " " if lead.endswith("ולכן") else ": ", "text": text, "head": None, "tail": None,
                "note": f"{NOT_AN_ENTRY_HE} {A_REASON_APPEARS_HE}" if status == TYPE_2 else None}
    if reason == NO_SIGN:
        rose = view["reaction"]["direction"] == "up"
        went = f"עלתה {view['reaction']['change']}" if rose else "נסגרה בלי שינוי"
        stood = (f"בשלב {view['to']}" if view["from"] is None else f"נשארה בשלב {view['to']}" if view["from"] == view["to"]
                 else f"עלתה משלב {view['from']} לשלב {view['to']}")         # staying is said of the top stage only
        revenue = "גדלו" if view["revenue"] == "up" else "כמעט לא השתנו"
        return {"title": TITLES[status], "lead": f"{who['sound']} והמניה {'עלתה' if rose else 'לא ירדה'} {who['after_it']}",
                "join": ": ", "note": None, "head": None, "tail": None,
                "text": (f"המניה {went} ביום התגובה. החברה {stood} במודל שבעת השלבים, וההכנסות {revenue} {against}."
                         f"{_GUIDANCE_BESIDE_HE[view['guidance']]}{_annual_words(view['annual'])}")}
    moved = f"המניה {_MOVED_HE[view['reaction']['direction']]} {view['reaction']['change']}"
    opening = f"{moved} {who['strong']}" if view["strong_report"] else f"{moved} ביום התגובה"
    head = None                         # the words of the text after which the page points at the conclusions, when it has them
    lower = f"והצפי לרבעון הבא נמוך ב-{view.get('fall')} מההכנסות של הרבעון שדווח"
    if reason == EXPECTATIONS:
        lead = _MARKET_LEAD_HE[view["market"]]
        chosen = f" מצב השוק שנבחר הוא {MARKET_LABELS_HE[view['market']]}." if view["market"] else ""
        # the fact the line rests on: stage 3 alone is also where an old company that loses money stands. It is said
        # of the period only: a company may have had revenue in an earlier one (AST SpaceMobile, Joby)
        origin = (f"בלי הכנסות {_REPORTED_HE[view['basis']]}" if view["stage"] == 1
                  else f"ו{_YEAR_AGO_HE[view['basis']]} לא היו לה הכנסות")
        text = f"{moved} ביום התגובה. החברה בשלב {view['stage']} במודל שבעת השלבים, {origin}.{chosen}"
    elif status == NOT_A_CANDIDATE:
        lead = "הצפי מסביר את העלייה"
        text = (f"{moved} ביום התגובה למרות {_weak_words(view['weak'], against, as_noun=True)}, "
                f"והצפי לרבעון הבא גבוה ב-{view['rise']} מההכנסות של הרבעון שדווח.")
    elif reason == NONE_FOUND:
        year = _annual_words(view["annual"])
        lead = (_NO_REASON_BESIDE_YEAR_HE if year and view["guidance"] == READ else _NO_REASON_HE[view["guidance"]]).format(where=who["in"])
        text = f"{opening}.{year}"
    elif reason == GUIDANCE_YEAR_LOWER:
        # two signs that pull apart, and neither is named as the cause (owner, 29.12.2026): the report is not called strong
        # beside a year that is guided down, the stage it rests on is one click away, and the line also says what it is not
        lead = f"{who['sound']}, אבל הצפי השנתי נמוך"
        head = f"{moved} ביום התגובה. {who['itself']}"
        text = (f"{head}, אבל הצפי השנתי של החברה נמוך ב-{view['annual']['change']} {_YEAR_BEFORE_HE}."
                f"{_quarter_beside_a_lower_year(view)} הצפי השנתי הנמוך הוא סימן לשורט, {who['no_support']}."
                f" עם צפי שנתי כזה היא גם לא מעניינת ללונג.")
    elif reason == GUIDANCE_LOWER:
        lead = "הצפי נמוך מהרבעון שדווח, ולכן"
        text = f"{opening}, {lower}.{_growth_words(view)}"
    elif reason == GUIDANCE_NEAR:
        lead = "הצפי נע סביב הרבעון שדווח, ולכן"
        text = (f"{opening}, והצפי לרבעון הבא נע בין ירידה של {view['low']} לעלייה של {view['top']} "
                f"מול ההכנסות של הרבעון שדווח.")
    elif reason in REPORT_REASONS:
        lead = f"{who['explains']} את הירידה"
        text = f"{opening}, ו{_weak_words(view, against, as_noun=False)}."
    elif reason == EXPENSES_ROSE:
        lead = "ההוצאות עלו מהר יותר מההכנסות, ולכן"
        text = f"{opening}, וההוצאות עלו מ-{view['was']} ל-{view['now']} דולר על כל 100 דולר הכנסות."
    else:
        lead = "הצפי שובר את הנחת הצמיחה"
        text = f"{opening}, {lower if reason == GUIDANCE_FALL else _slower_words(view)}."
    rose_before = any(window["direction"] == "up" for window in view["before"])
    if reason in (GUIDANCE_LOWER, GUIDANCE_NEAR, GUIDANCE_YEAR_LOWER, EXPENSES_ROSE):
        undecided = LOWER_AFTER_A_RISE_HE if rose_before else LOWER_HE
    else:
        undecided = AFTER_A_RISE_HE if rose_before else UNDECIDED_HE
    note = {TYPE_1: cancel_note(reason), UNDECIDED: undecided, TYPE_2: f"{NOT_AN_ENTRY_HE} {STRONGER_MARKET_HE}"}.get(status)
    if reason == EXPECTATIONS and status == UNDECIDED:
        note = None                     # nothing is missing from the numbers: the choice of the market stands under the line
    title = NOT_YET_HE if reason == EXPECTATIONS and view["market"] == CORRECTION else TITLES[status]
    text += _before_words(view["before"])
    return {"title": title, "lead": lead, "join": " " if lead.endswith("ולכן") else ": ", "text": text,
            "head": head, "tail": text[len(head):] if head else None, "note": note}


# ---------- the view, and the view read back from a saved analysis ----------

def _move(value: Any) -> dict[str, str] | None:
    size, direction = format_move(value)
    return {"change": size, "direction": direction} if size and direction else None


def _weak_view(weak: dict[str, Any]) -> dict[str, Any] | None:
    if weak.get("reason") == STAGE_DROP:
        return {"reason": STAGE_DROP, "from": weak["from"], "to": weak["to"]}
    if weak.get("reason") == REVENUE_FELL:
        return {"reason": REVENUE_FELL, "fall": _pct(weak["fall_pct"])}
    return {"reason": TURNED_TO_LOSS} if weak.get("reason") == TURNED_TO_LOSS else None


def _run_view(run: dict[str, Any]) -> dict[str, Any] | None:
    """The numbers of a run as the page writes them, or None when one of them is not a number of a run."""
    rise, days = run.get("rise"), run.get("days")
    start, peak, last = run.get("from_close"), run.get("peak_close"), run.get("last_close")
    named = ("from_day", "peak_day", "last_day")
    if not all(isinstance(run.get(key), str) for key in named):
        return None
    first, top, latest = (format_date(run[key]) for key in named)
    if (not _finite(rise) or round(rise * 100, 1) < RUN_RISE_PCT or not _whole(days) or not 1 <= days <= MAX_RUN_DAYS
            or not _finite(start) or not _finite(peak) or not 0 < start < peak or not _finite(last) or not 0 < last <= peak
            or not all(_shown(day, _SHOWN_DATE) for day in (first, top, latest))
            or not run["from_day"] < run["peak_day"] <= run["last_day"]):
        return None
    high, now = format_price(peak), format_price(last)
    # the close the share stands at is written only when it is under the highest one, as the page writes the two,
    # and then on a later day
    fell = now != high and run["peak_day"] < run["last_day"]
    return {"rise": _pct(rise * 100), "days": days, "from_day": first, "from_close": format_price(start),
            "peak_day": top, "peak_close": high, "last_close": now if fell else None, "last_day": latest if fell else None}


def _clean_run(block: Any, shown_reaction: dict[str, Any]) -> dict[str, Any] | None:
    """The numbers of a stored run: each in the shape the page writes, in a sense a run can have, and starting at
    the close of the reaction day that the block above the line shows."""
    if not isinstance(block, dict):
        return None
    rise, days = _shown(block.get("rise"), _SHOWN_PCT), block.get("days")
    first, last = _shown(block.get("from_day"), _SHOWN_DATE), _shown(block.get("peak_day"), _SHOWN_DATE)
    start, peak = _shown(block.get("from_close"), _SHOWN_PRICE), _shown(block.get("peak_close"), _SHOWN_PRICE)
    if not (rise and first and last and start and peak) or not _whole(days) or not 1 <= days <= MAX_RUN_DAYS:
        return None
    try:
        took = _trading_days(_shown_day(first), _shown_day(last))
    except ValueError:
        return None
    low, high, percent = _price(start), _price(peak), _percent(rise)
    if percent < RUN_RISE_PCT or not 0.005 < low < high or took != days:
        return None
    # the rise is the one the two prices give, as far as two prices written in cents can tell
    least, most = ((high - 0.005) / (low + 0.005) - 1) * 100 - 0.05, ((high + 0.005) / (low - 0.005) - 1) * 100 + 0.05
    if not least <= percent <= most or (shown_reaction.get("day"), shown_reaction.get("close")) != (first, start):
        return None
    now, latest = block.get("last_close"), block.get("last_day")
    if now is None:
        if latest is not None:
            return None
    else:
        # where the share went since: under its highest close, at the close of a trading day after it
        if _shown(now, _SHOWN_PRICE) is None or not 0 < _price(now) < high or _shown(latest, _SHOWN_DATE) is None:
            return None
        try:
            since = _trading_days(_shown_day(last), _shown_day(latest))
        except ValueError:
            return None
        if since is None or since > MAX_RUN_DAYS:
            return None
    return {"rise": rise, "days": days, "from_day": first, "from_close": start, "peak_day": last, "peak_close": peak,
            "last_close": now, "last_day": latest}


def build_candidate_view(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """View model of the cross-check line; `result` is `build_candidate()` output or None."""
    if not result or result.get("status") not in STATUSES or result.get("reason") not in REASONS[result["status"]]:
        return None
    reaction = _move(result.get("reaction"))
    reason, stored_before = result["reason"], result.get("before") or {}
    # a run is measured after the reaction day: the day itself may have been flat
    if reaction is None or (reaction["direction"] == "flat" and reason not in (RUN, NO_SIGN)) or result.get("basis") not in BASES:
        return None
    before = [{"key": key, **_move(stored_before[key])} for key in BEFORE_WINDOWS if _finite(stored_before.get(key))]
    view: dict[str, Any] = {"status": result["status"], "reason": reason, "basis": result["basis"], "reaction": reaction,
                            "before": before, "strong_report": result.get("strong_report") is True}
    if reason == RUN:
        news, run, weak = news_of(result.get("news")), result.get("run"), _weak_view(result.get("weak") or {})
        shown_run = _run_view(run) if isinstance(run, dict) else None
        if result.get("asks_news") is not True or BY_NEWS[news] != result["status"] or weak is None or shown_run is None:
            return None
        # the page offers the choice of the news under this line, and under no other
        view.update({"asks_news": True, "news": news, "weak": weak, "run": shown_run})
    elif reason == EXPECTATIONS:
        market, stage = market_of(result.get("market")), result.get("stage")
        if (result.get("asks_market") is not True or BY_MARKET[market] != result["status"] or reaction["direction"] != "down"
                or not _whole(stage) or stage not in EXPECTATION_STAGES):
            return None
        # the page offers the choice of the market under this line, and under no other
        view.update({"stage": stage, "asks_market": True, "market": market})
    elif reason in REPORT_REASONS:
        view.update(_weak_view(result) or {})
    elif reason in (GUIDANCE_FALL, GUIDANCE_LOWER):
        # written exactly as the guidance block writes the same number
        view["fall"] = format_move(result["fall_pct"] / 100)[0]
        if reason == GUIDANCE_LOWER:
            growth = result.get("growth_pct")
            view.update({"growth": None if growth is None else _pct(growth),
                         "growth_direction": None if growth is None else "down" if growth < 0 else "up" if growth > 0 else "flat"})
    elif reason == GUIDANCE_NEAR:
        # written exactly as the guidance block writes the two ends of its range
        view.update({"low": format_move(result["low_pct"] / 100)[0], "top": format_move(result["top_pct"] / 100)[0]})
    elif reason == GUIDANCE_SLOWER:
        year_ago, direction = format_move(result["year_ago_pct"] / 100)
        view.update({"year_ago": year_ago, "year_ago_direction": direction,
                     "growth": _pct(result["growth_pct"]), "doubled": result["growth_pct"] > 100})
    elif reason == EXPENSES_ROSE:
        view.update({"was": f"{result['was']:,.1f}", "now": f"{result['now']:,.1f}"})
    elif reason in (NONE_FOUND, GUIDANCE_YEAR_LOWER):
        annual = _annual_part(result.get("annual"))
        if _year_is_lower(annual) != (reason == GUIDANCE_YEAR_LOWER):
            return None                 # a year under the year before has its own line, and that line needs such a year
        if reason == GUIDANCE_YEAR_LOWER and reaction["direction"] != "down":
            return None                 # it is the line of a fall
        state = result.get("guidance") if result.get("guidance") in GUIDANCE_STATES else NOT_CHECKED
        view.update({"guidance": state, "annual": annual})
        if reason == GUIDANCE_YEAR_LOWER:
            view["quarter_holds"] = state == READ and result.get("quarter_holds") is True
    elif reason == NO_SIGN:
        start, end, annual = result.get("from"), result.get("to"), _annual_part(result.get("annual"))
        if (reaction["direction"] not in _NOT_DOWN or not _sound_stages(start, end) or result.get("revenue") not in _NOT_DOWN
                or result.get("guidance") not in GUIDANCE_STATES or (annual and (annual["direction"] == "down" or annual["around"]))):
            return None
        view.update({"from": start, "to": end, "revenue": result["revenue"], "guidance": result["guidance"], "annual": annual})
    else:
        weak = _weak_view(result.get("weak") or {})
        if weak is None:
            return None
        view.update({"rise": format_move(result["rise_pct"] / 100)[0], "weak": weak})
    return view | words(view)


def _clean_weak(block: Any, stage: tuple[Any, Any]) -> dict[str, Any] | None:
    if not isinstance(block, dict):
        return None
    reason = block.get("reason")
    if reason == STAGE_DROP:
        start, end = block.get("from"), block.get("to")
        ok = _whole(start) and _whole(end) and 1 <= end < start <= TOP_STAGE and (start, end) == stage
        return {"reason": reason, "from": start, "to": end} if ok else None
    if reason == REVENUE_FELL:
        fall = _shown(block.get("fall"), _SHOWN_PCT)
        return {"reason": reason, "fall": fall} if fall else None
    return {"reason": reason} if reason == TURNED_TO_LOSS else None


def _clean_shown_move(block: Any) -> dict[str, str] | None:
    if not isinstance(block, dict):
        return None
    change, direction = _shown(block.get("change"), _SHOWN_MOVE), _one_of(block.get("direction"), _DIRECTIONS)
    return {"change": change, "direction": direction} if change and direction else None


def _clean_before(stored: Any, shown: dict[str, Any]) -> list[dict[str, str]] | None:
    """The windows of the reaction block, when the stored line names exactly those; None when it does not."""
    if not isinstance(stored, list):
        return None
    on_page = {w.get("key"): _clean_shown_move(w) for w in shown.get("before") or [] if isinstance(w, dict)}
    expected = [{"key": key, **on_page[key]} for key in BEFORE_WINDOWS if on_page.get(key)]
    named = [{"key": w.get("key"), **(_clean_shown_move(w) or {})} if isinstance(w, dict) else None for w in stored]
    return expected if named == expected else None


_NOT_DOWN = ("up", "flat")


def _sound_stages(start: Any, end: Any, returned: Any = False) -> bool:
    """The company went up a stage past the start of its road, or it is at the top stage.

    A company that stands at the same stage under the top is left out: of it the method says "may be looked at
    for a short", so this line would speak against the page. At the top stage the one a year ago may be unknown
    (wherever the company came from, it did not go down to it), but a company that went down during the year
    and came back (`returned`) is left out as well.
    """
    if not _whole(end) or not 1 <= end <= TOP_STAGE:
        return False
    if end == TOP_STAGE and (start is None or start == end):
        return returned is not True and (start is None or _whole(start))
    return _whole(start) and 1 <= start < end and not at_the_start(start, end)


def _guidance_not_down(shown: Any) -> bool:
    """No part of the guidance block points down: the figure against the reported quarter (however small the
    fall), the low end of a range, the figure against the same quarter a year earlier, or an emphasis."""
    if not isinstance(shown, dict):
        return False
    change, ends, twin = shown.get("change"), shown.get("range"), shown.get("year_ago")
    if not isinstance(change, dict) or change.get("direction") not in _NOT_DOWN or (twin is not None and not isinstance(twin, dict)):
        return False
    if _emphasised(shown) or shown.get("near"):
        return False
    if ends is not None and (not isinstance(ends, dict) or not isinstance(ends.get("low"), dict)
                             or ends["low"].get("direction") not in _NOT_DOWN):
        return False
    return twin is None or (isinstance(twin, dict) and twin.get("direction") in _NOT_DOWN)


def _counts(move: Any) -> bool:
    """A change the rules count: one that the page writes with one decimal (a smaller one is written with two)."""
    return isinstance(move, dict) and _shown(move.get("change"), _SHOWN_PCT) is not None and move.get("direction") != "flat"


def _may_stand(status: str, reason: str, weak: Any, stage: tuple[Any, Any], floor: Any = None) -> bool:
    """The reason is one that the rules give for a report at the stage the page shows."""
    start, end = stage
    carried = (status == NOT_A_CANDIDATE or reason == RUN) and isinstance(weak, dict)
    told = weak.get("reason") if carried else None if reason == RUN else reason
    if at_the_start(start, end, floor):
        if reason == RUN:
            return told == REVENUE_FELL                 # at the start only revenue that fell is a weak report
        return reason in (GUIDANCE_FALL, GUIDANCE_SLOWER, GUIDANCE_LOWER, GUIDANCE_NEAR, EXPECTATIONS)
    if reason == RUN and told is None:
        return False
    if reason == EXPECTATIONS:
        return False                                    # said only of a company at the start of the way
    if _whole(start) and _whole(end) and end < start:
        return told == STAGE_DROP                       # a fall of a stage is the first sign: nothing else is said of it
    if not _whole(end):
        return told in (REVENUE_FELL, TURNED_TO_LOSS)   # a report that cannot be placed speaks only through a plain sign
    return told != STAGE_DROP


def _percent(shown: str) -> float:
    return float(shown.rstrip("%").replace(",", ""))


def _price(shown: str) -> float:
    return float(shown.replace(",", ""))


def _shown_day(shown: str) -> date:
    return datetime.strptime(shown, "%d.%m.%Y").date()


def _trading_days(first: date, last: date) -> int | None:
    """How many trading days after `first` the day `last` is, or None when it is not a trading day after it
    that the calendar knows, or is further than a run can be."""
    if not first < last or (last - first).days > 2 * MAX_RUN_DAYS or not market_calendar.covers(first):
        return None
    if not market_calendar.covers(last) or not market_calendar.is_trading_day(last):
        return None
    return sum(market_calendar.is_trading_day(first + timedelta(days=n)) for n in range(1, (last - first).days + 1))


_NO_MEASURE = "none"


def _row_on(reading_view: Any, key: str) -> dict[str, Any]:
    """One row of the comparison the page shows first, or an empty one."""
    shown = reading_view.get("comparisons") if isinstance(reading_view, dict) else None
    first = shown[0] if isinstance(shown, list) and shown and isinstance(shown[0], dict) else {}
    rows = first.get("rows") if isinstance(first.get("rows"), list) else []
    return next((row for row in rows if isinstance(row, dict) and row.get("key") == key), {})


def _weak_is_on_the_page(weak: dict[str, Any], reading_view: Any) -> bool:
    """The weak report of a stored run is the one the table of the page shows (a fall of a stage is checked
    against the stage of the page, before this): revenue that fell by the figure of the table, or a profit that
    turned into a loss while the revenue did not fall (the rules name the revenue first)."""
    went = _revenue_on(reading_view)
    if weak["reason"] == REVENUE_FELL:
        change = _row_on(reading_view, "revenue").get("change")
        written = change.get("text") if isinstance(change, dict) else None
        try:
            table = abs(_percent(written.replace("−", "-"))) if isinstance(written, str) else None
        except ValueError:
            return False
        # the table may write a small change with two decimals where the line writes one
        return went == "down" and table is not None and abs(table - _percent(weak["fall"])) <= 0.0501
    if weak["reason"] == TURNED_TO_LOSS:
        row = _row_on(reading_view, "net_income")
        prior, current = (row.get(side).get("text") if isinstance(row.get(side), dict) else None for side in ("prior", "current"))
        if not isinstance(prior, str) or not isinstance(current, str):
            return False
        # (a loss too small for the table is written there as 0.0)
        return went != "down" and prior[:1].isdigit() and (current.startswith(("-", "−")) or current == "0.0")
    return True


def _profit_kept_on(reading_view: Any) -> bool | None:
    """True when the table of the page shows no move from a net profit to a net loss; None when it cannot be told
    (no row, a figure that is not a number, or one too small for the table, which writes a small profit or
    loss as 0.0)."""
    row = _row_on(reading_view, "net_income")
    prior, current = (_float_or_none(row.get(side).get("text")) if isinstance(row.get(side), dict) else None
                      for side in ("prior", "current"))
    if prior is None or current is None:
        return None
    if prior < 0:
        return True                     # a loss a year ago: whatever came, it is no move from a profit
    if current > 0:
        return True
    return False if prior > 0 and current < 0 else None


_SHOWN_AMOUNT = re.compile(r"[-−]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-−]?\d+(?:\.\d+)?")


def _float_or_none(text: Any) -> float | None:
    """An amount as the table writes it, or None for anything else."""
    if not isinstance(text, str) or len(text) > 40 or not _SHOWN_AMOUNT.fullmatch(text):
        return None
    return float(text.replace(",", "").replace("−", "-"))


def _revenue_on(reading_view: Any) -> str | None:
    """Where the revenue went in the comparison the page shows first: up, down, flat, or "none" when the page has
    no growth to write (no revenue a year ago). None when the page has no revenue row at all: then nothing is known."""
    shown = reading_view.get("comparisons") if isinstance(reading_view, dict) else None
    first = shown[0] if isinstance(shown, list) and shown and isinstance(shown[0], dict) else {}
    rows = first.get("rows") if isinstance(first.get("rows"), list) else []
    revenue = next((row for row in rows if isinstance(row, dict) and row.get("key") == "revenue"), None)
    change = revenue.get("change") if revenue else None
    if not isinstance(change, dict) or "direction" not in change:
        return None
    direction = change["direction"]
    return _NO_MEASURE if direction is None else _one_of(direction, _DIRECTIONS)


def _not_weak_on(stage: tuple[Any, Any], floor: Any, reading_view: Any) -> bool:
    """`_report_is_not_weak`, read from the page itself: the two stages, where the revenue went and the two net incomes."""
    return (_sound_stages(*stage, _returned_on(reading_view)) and not at_the_start(*stage, floor)
            and _revenue_on(reading_view) in _NOT_DOWN and _profit_kept_on(reading_view) is True
            and not _another_comparison_stands_or_falls(reading_view))


def _another_comparison_stands_or_falls(reading_view: Any) -> bool:
    """One of the comparisons of the same report (the quarter, the year to date, the year) went down a stage or
    stands at the same stage under the top: under it the page writes the method's "may be looked at for a short".

    When the page reads announced results first, the comparisons under them are of the older report, the one
    before the results the line is about, and they are not weighed.
    """
    shown = reading_view.get("comparisons") if isinstance(reading_view, dict) else None
    shown = shown if isinstance(shown, list) else []
    if shown and isinstance(shown[0], dict) and shown[0].get("basis") == "announced":
        shown = shown[:1]
    for comparison in shown:
        stage = comparison.get("stage") if isinstance(comparison, dict) else None
        if not isinstance(stage, dict):
            continue
        start, end = stage.get("from"), stage.get("to")
        if _whole(start) and _whole(end) and (end < start or (end == start and end != TOP_STAGE)):
            return True
    return False


def _returned_on(reading_view: Any) -> bool:
    """The page says that the company came back to its stage during the year ("חזרה לשלב")."""
    shown = reading_view.get("comparisons") if isinstance(reading_view, dict) else None
    first = shown[0] if isinstance(shown, list) and shown and isinstance(shown[0], dict) else {}
    stage = first.get("stage") if isinstance(first.get("stage"), dict) else {}
    return stage.get("returned") is not False and stage.get("returned") is not None


def _first_comparison(reading_view: Any) -> tuple[str | None, tuple[Any, Any], Any]:
    """(basis, (from stage, to stage), the least the stage it came from can be) of the comparison the stored page shows first."""
    shown = reading_view.get("comparisons") if isinstance(reading_view, dict) else None
    first = shown[0] if isinstance(shown, list) and shown and isinstance(shown[0], dict) else {}
    stage = first.get("stage") if isinstance(first.get("stage"), dict) else {}
    return _one_of(first.get("basis"), BASES), (stage.get("from"), stage.get("to")), stage.get("from_min")


def clean_candidate_view(block: Any, reaction_view: dict[str, Any] | None, guidance_view: dict[str, Any] | None,
                         reading_view: dict[str, Any] | None) -> dict[str, Any] | None:
    """A line as the page may show it, or None: for a saved analysis, and as the last check of a new one.

    Nothing stored is printed as it is: every part is checked against the shape the page writes, the
    sentences are written again from the parts, and the line is kept only while the reaction, the
    guidance and the report reading beside it still say what it says. What has no twin on the page
    (the two expense figures, the growth of the reported quarter, and outside a run the size of a
    revenue fall) is checked for its shape and its sense only. A line about expectations also reads
    the direction of the revenue from the page, and a run reads its whole weak report from the table
    (`_weak_is_on_the_page`).
    """
    if not isinstance(block, dict):
        return None
    status, basis = _one_of(block.get("status"), STATUSES), _one_of(block.get("basis"), BASES)
    first_basis, stage, floor = _first_comparison(reading_view)
    if status is None or basis is None or basis != first_basis:
        return None
    reason = _one_of(block.get("reason"), REASONS[status])
    reaction = _clean_shown_move(block.get("reaction"))
    if reason is None or reaction is None or not _may_stand(status, reason, block.get("weak"), stage, floor):
        return None
    # the line speaks about the reaction of the block above it: without that same reaction it says nothing
    shown = reaction_view if isinstance(reaction_view, dict) and reaction_view.get("status") == "ok" else {}
    if (shown.get("change"), shown.get("direction")) != (reaction["change"], reaction["direction"]):
        return None
    if reason == NO_SIGN:
        if reaction["direction"] not in _NOT_DOWN:
            return None                 # the line is about a share that did not fall
    elif reason != RUN and reaction["direction"] != ("up" if status == NOT_A_CANDIDATE and reason != EXPECTATIONS else "down"):
        return None                     # a run is measured after the day: the day itself may have gone any way
    before = _clean_before(block.get("before"), shown)
    if before is None:
        return None
    # "looks strong" is read from the stage on the page, never from the stored line
    # (a run is raised only after a weak report: a top stage whose revenue fell is not one that looks strong)
    strong = (looks_strong(*stage) and not at_the_start(*stage, floor) and reason not in REPORT_REASONS
              and reason != RUN and status != NOT_A_CANDIDATE)
    view: dict[str, Any] = {"status": status, "reason": reason, "basis": basis, "reaction": reaction, "before": before,
                            "strong_report": strong}
    found = guidance_view if isinstance(guidance_view, dict) and guidance_view.get("status") == "found" else {}
    change = found.get("change") if isinstance(found.get("change"), dict) else {}
    if reason == RUN:
        # the weak report, the guidance beside it and the close the rise starts from are read from the page. The
        # reader's choice, the peak, and the last close with its day have no twin there: they are checked for their
        # shape and their sense. The classification is the one the rules give for the stored choice
        news, weak, run = block.get("news"), _clean_weak(block.get("weak"), stage), _clean_run(block.get("run"), shown)
        if not (news is None or (isinstance(news, str) and news in NEWS_CHOICES)) or BY_NEWS[news] != status:
            return None
        if weak is None or run is None:
            return None
        if not _weak_is_on_the_page(weak, reading_view):
            return None
        beside = guidance_view.get("status") if isinstance(guidance_view, dict) else None
        if not (beside == "none" or (found and change)):
            return None                 # a guidance that was not read: nobody knows whether it supports the rise
        if found.get("floor") or (change.get("direction") == "up" and _counts(change)):
            return None                 # a guidance above the reported quarter, or a floor: nothing is said
        view.update({"asks_news": True, "news": news, "weak": weak, "run": run})
    elif reason == EXPECTATIONS:
        # everything but the chosen market is read from the page: the stage, where the company stood a year ago, and
        # where its revenue went. The classification is the one the rules give for the stored choice
        market, revenue = block.get("market"), _revenue_on(reading_view)
        if not (market is None or (isinstance(market, str) and market in MARKETS)) or BY_MARKET[market] != status:
            return None
        if revenue is None or not on_expectations(*stage, floor, revenue == "down"):
            return None
        # the guidance beside it is one known not to be lowered: none was given, or a figure that is not under the quarter
        beside = guidance_view.get("status") if isinstance(guidance_view, dict) else None
        if not (beside == "none" or (found and change)):
            return None                 # a guidance that was not read: "lowered" is type 1, and nobody checked
        if _emphasised(found) or found.get("near") or (change.get("direction") == "down" and _counts(change)):
            return None                 # a guidance under the quarter has its own line, whatever the market
        view.update({"stage": stage[1], "asks_market": True, "market": market})
    elif reason in REPORT_REASONS:
        weak = _clean_weak(block, stage)
        if weak is None:
            return None
        view.update(weak)
    elif reason in (GUIDANCE_FALL, GUIDANCE_LOWER):
        fall = _shown(block.get("fall"), _SHOWN_PCT)
        # the fall of the guidance block is what the line names: the two must be the same number
        if fall is None or change.get("direction") != "down" or change.get("change") != fall:
            return None
        if (found.get("flag") is True) != (reason == GUIDANCE_FALL):
            return None
        view["fall"] = fall
        if reason == GUIDANCE_LOWER:
            growth, direction = block.get("growth"), block.get("growth_direction")
            if growth is None and direction is None:
                view.update({"growth": None, "growth_direction": None})
            elif (_shown(growth, _SHOWN_PCT) and _one_of(direction, _DIRECTIONS) and (direction == "flat") == (_percent(growth) == 0)
                  and (direction != "up" or _percent(growth) < DOUBLE_DIGIT_GROWTH_PCT)):
                view.update({"growth": growth, "growth_direction": direction})
            else:
                return None
            if found.get("floor") or _emphasised(found) or found.get("near"):
                return None                 # a range around the reported quarter has its own line
    elif reason == GUIDANCE_NEAR:
        low, top = _shown(block.get("low"), _SHOWN_PCT), _shown(block.get("top"), _SHOWN_PCT)
        ends = found.get("range") or {}
        # the two ends of the range in the guidance block are what the line names, and that block says "inside the range"
        if (low is None or top is None or found.get("near") is not True or _emphasised(found) or found.get("floor")
                or ((ends.get("low") or {}).get("change"), (ends.get("low") or {}).get("direction")) != (low, "down")
                or ((ends.get("top") or {}).get("change"), (ends.get("top") or {}).get("direction")) != (top, "up")):
            return None
        view.update({"low": low, "top": top})
    elif reason == GUIDANCE_SLOWER:
        year_ago, growth = _shown(block.get("year_ago"), _SHOWN_MOVE), _shown(block.get("growth"), _SHOWN_PCT)
        direction = _one_of(block.get("year_ago_direction"), _DIRECTIONS)
        twin = found.get("year_ago") or {}
        if (year_ago is None or growth is None or direction is None or twin.get("flag") is not True
                or (twin.get("change"), twin.get("direction")) != (year_ago, direction)
                or _percent(growth) < DOUBLE_DIGIT_GROWTH_PCT):
            return None
        view.update({"year_ago": year_ago, "year_ago_direction": direction, "growth": growth, "doubled": _percent(growth) > 100})
    elif reason == EXPENSES_ROSE:
        was, now = _shown(block.get("was"), _SHOWN_PER_100), _shown(block.get("now"), _SHOWN_PER_100)
        if was is None or now is None or not _percent(now) > _percent(was):
            return None
        if _emphasised(found):
            return None                 # a guidance that breaks the growth assumption comes before the expenses
        view.update({"was": was, "now": now})
    elif reason in (NONE_FOUND, GUIDANCE_YEAR_LOWER):
        state = _one_of(block.get("guidance"), GUIDANCE_STATES)
        beside = guidance_view.get("status") if isinstance(guidance_view, dict) else None
        if state is None or (state == READ) != bool(found) or (state == NOT_GIVEN) != (beside == "none"):
            return None
        if _emphasised(found) or (change.get("direction") == "down" and not found.get("floor") and _counts(change)):
            return None
        # the guidance for the year is read from the block beside the line, never from the stored line; a year
        # under the year before has its own line, and that line needs such a year beside it
        annual = _annual_part(_annual_beside(guidance_view))
        if _year_is_lower(annual) != (reason == GUIDANCE_YEAR_LOWER):
            return None
        view.update({"guidance": state, "annual": annual})
        if reason == GUIDANCE_YEAR_LOWER:
            # the line says "the report is not weak": what that rests on is read from the page, as for "not a candidate"
            if not _not_weak_on(stage, floor, reading_view):
                return None
            view["quarter_holds"] = state == READ and _guidance_not_down(found)
    elif reason == NO_SIGN:
        # everything the line rests on is read from the page: the two stages, where the revenue went, the two net
        # incomes, and the guidance block beside it. Only what became of a guidance that is not on the page is stored
        revenue, state = _revenue_on(reading_view), _one_of(block.get("guidance"), GUIDANCE_STATES)
        beside = guidance_view.get("status") if isinstance(guidance_view, dict) else None
        if not _not_weak_on(stage, floor, reading_view):
            return None
        if state is None or (state == READ) != bool(found) or (state == NOT_GIVEN) != (beside == "none"):
            return None
        if state == READ and not _guidance_not_down(found):
            return None                 # a guidance that points down is a sign of its own: nothing is said
        annual = _annual_beside(guidance_view)
        if annual and annual["under"]:
            return None                 # and so is a guidance for the year that points down
        view.update({"from": stage[0], "to": stage[1], "revenue": revenue, "guidance": state, "annual": _annual_part(annual)})
    else:
        rise, weak = _shown(block.get("rise"), _SHOWN_PCT), _clean_weak(block.get("weak"), stage)
        twin = found.get("year_ago") or {}
        if (rise is None or weak is None or change.get("direction") != "up" or change.get("change") != rise
                or twin.get("direction") != "up" or _emphasised(found) or found.get("floor")
                or not _counts(change) or not _counts(twin)):
            return None
        view.update({"rise": rise, "weak": weak})
    return view | words(view)
