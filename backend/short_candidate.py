"""Lesson 17, step 3: does the report explain the market reaction, and is the company a short candidate of type 1.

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
4. A company whose value rests on expectations (stages 1 to 3, and it did not fall there from a
   higher stage): losses and rising expenses are not a weak report there. Only guidance that breaks
   the growth assumption, after a fall, gives type 1.
5. Anything else says nothing here: the page stays as it was. That includes every case the lesson
   sends on to the test of an overpriced company (type 2), which is the next step of this work.

What is deliberately not here:
- No threshold for the size of the reaction. Niv gave none, and Guy decided on 19.12.2026 that none
  is added: any fall counts, and the line always states its size and what came before it.
- "A weak report" is our reading of the lesson, in three plain signs: the company went down a stage,
  its revenue fell, or it moved from a net profit to a net loss.
- No market state and no type 2 or type 3. Type 3 is taught in the next lesson: `TYPES` keeps its
  place and nothing computes it.
- No recommendation. The output is a classification by the method, with one reason and what would
  cancel it. Entering a trade is a matter for the chart, and is not decided here.

The guidance is a reason only as the page shows it: the line reads the guidance block's own status
and emphasis, so it never names a number or a reason that the block beside it does not show.

Every number is computed in Python from the three results; no language model is involved.
"""
import re
from typing import Any

from backend import guidance as g
from backend.conclusions import NEXT_REPORT_HE, primary_comparison
from backend.niv_method import DOUBLE_DIGIT_GROWTH_PCT
from backend.views import _SHOWN_MOVE, _finite, _one_of, _shown, format_move

TYPE_1, UNDECIDED, NOT_A_CANDIDATE = "type1", "undecided", "not_candidate"
TYPES = (TYPE_1, "type2", "type3")      # 2 is the next step of this work, 3 the next lesson: neither is computed
STATUSES = frozenset({TYPE_1, UNDECIDED, NOT_A_CANDIDATE})

STAGE_DROP, REVENUE_FELL, TURNED_TO_LOSS = "report_stage", "report_revenue", "report_loss"
REPORT_REASONS = frozenset({STAGE_DROP, REVENUE_FELL, TURNED_TO_LOSS})
GUIDANCE_FALL, GUIDANCE_SLOWER, EXPENSES_ROSE = "guidance_fall", "guidance_slower", "efficiency"
NONE_FOUND, GUIDANCE_LOWER, GUIDANCE_EXPLAINS = "none_found", "guidance_lower", "guidance_explains"
GUIDANCE_NEAR = "guidance_near"         # the reported quarter lies inside the range of the guidance (Guy, 22.12.2026)
REASONS = {
    TYPE_1: REPORT_REASONS | {GUIDANCE_FALL, GUIDANCE_SLOWER},
    UNDECIDED: frozenset({NONE_FOUND, GUIDANCE_LOWER, GUIDANCE_NEAR, EXPENSES_ROSE}),
    NOT_A_CANDIDATE: frozenset({GUIDANCE_EXPLAINS}),
}
READ, NOT_GIVEN, NOT_CHECKED = "read", "none", "unchecked"     # what became of the guidance when no reason was found
GUIDANCE_STATES = frozenset({READ, NOT_GIVEN, NOT_CHECKED})
EXPECTATION_STAGES = (1, 2, 3)          # the value of the company rests on expectations, not on its report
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
    growth = comparison.get("revenue_growth_pct")
    if _finite(growth) and round(growth, 1) < 0:
        return {"reason": REVENUE_FELL, "fall_pct": abs(round(growth, 1))}
    prior, current = _pair(comparison, "net_income")
    if _finite(prior) and _finite(current) and prior > 0 and current < 0:
        return {"reason": TURNED_TO_LOSS}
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


def _same_event(reaction: dict[str, Any], filing: dict[str, Any], basis: str | None) -> bool:
    """The reaction was measured on the results that the comparison on the page is about."""
    event = reaction.get("filing")
    if not isinstance(event, dict):
        return False
    newer = reaction.get("basis") == "announcement" and g._is_newer(event, filing)
    return newer == (basis == "announced")


def build_candidate(reaction: dict[str, Any] | None, guidance: dict[str, Any] | None,
                    shown_guidance: dict[str, Any] | None, reading_view: dict[str, Any] | None,
                    result: dict[str, Any] | None, announced: dict[str, Any] | None,
                    filing: dict[str, Any]) -> dict[str, Any] | None:
    """The cross-check of the report with the reaction, or None when there is nothing to say.

    `reaction` is `reaction.build_reaction()` output, `guidance` is `guidance.build_guidance()` output
    and `shown_guidance` is its view (`views.build_guidance_view()`), `reading_view`, `result` and
    `announced` are what the report reading returned (as for `conclusions.build_conclusions`), and
    `filing` is the report the page is computed from.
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
        # losses and rising expenses are not a weak report here; only the company's own guidance can be the reason
        if direction != "down":
            return None
        if broken:
            return out | {"status": TYPE_1, **broken}
        return out | {"status": UNDECIDED, **lower} if lower else None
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
    return out | {"status": UNDECIDED, "reason": NONE_FOUND, "guidance": state}


# ---------- the words ----------

_WHO = {
    False: {"explains": "הדוח מסביר", "strong": "אחרי דוח שנראה חזק", "in": "בדוח"},
    True: {"explains": "התוצאות מסבירות", "strong": "אחרי תוצאות שנראות חזקות", "in": "בתוצאות"},
}
_AGAINST = {"quarter": "מול הרבעון המקביל אשתקד", "announced": "מול הרבעון המקביל אשתקד",
            "year_to_date": "מול התקופה המקבילה אשתקד", "annual": "מול השנה הקודמת"}
TITLES = {TYPE_1: "מועמדת לשורט, סוג 1", UNDECIDED: "אי אפשר להכריע", NOT_A_CANDIDATE: "לא מועמדת לשורט"}
NOT_AN_ENTRY_HE = "סיווג בלבד, לא כניסה לעסקה."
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
    `follow` is what to look for in the next report, on its own line under the note.
    """
    who, against = _WHO[view["basis"] == "announced"], _AGAINST[view["basis"]]
    status, reason = view["status"], view["reason"]
    moved = f"המניה {_MOVED_HE[view['reaction']['direction']]} {view['reaction']['change']}"
    opening = f"{moved} {who['strong']}" if view["strong_report"] else f"{moved} ביום התגובה"
    lower = f"והצפי לרבעון הבא נמוך ב-{view.get('fall')} מההכנסות של הרבעון שדווח"
    if status == NOT_A_CANDIDATE:
        lead = "הצפי מסביר את העלייה"
        text = (f"{moved} ביום התגובה למרות {_weak_words(view['weak'], against, as_noun=True)}, "
                f"והצפי לרבעון הבא גבוה ב-{view['rise']} מההכנסות של הרבעון שדווח.")
    elif reason == NONE_FOUND:
        lead = _NO_REASON_HE[view["guidance"]].format(where=who["in"])
        text = f"{opening}."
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
    if reason in (GUIDANCE_LOWER, GUIDANCE_NEAR, EXPENSES_ROSE):
        undecided = LOWER_AFTER_A_RISE_HE if rose_before else LOWER_HE
    else:
        undecided = AFTER_A_RISE_HE if rose_before else UNDECIDED_HE
    note = {TYPE_1: cancel_note(reason), UNDECIDED: undecided}.get(status)
    return {"title": TITLES[status], "lead": lead, "join": " " if lead.endswith("ולכן") else ": ",
            "text": text + _before_words(view["before"]), "note": note,
            "follow": NEXT_REPORT_HE if reason == GUIDANCE_NEAR else None}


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


def build_candidate_view(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """View model of the cross-check line; `result` is `build_candidate()` output or None."""
    if not result or result.get("status") not in STATUSES or result.get("reason") not in REASONS[result["status"]]:
        return None
    reaction = _move(result.get("reaction"))
    if reaction is None or reaction["direction"] == "flat" or result.get("basis") not in BASES:
        return None
    reason, stored_before = result["reason"], result.get("before") or {}
    before = [{"key": key, **_move(stored_before[key])} for key in BEFORE_WINDOWS if _finite(stored_before.get(key))]
    view: dict[str, Any] = {"status": result["status"], "reason": reason, "basis": result["basis"], "reaction": reaction,
                            "before": before, "strong_report": result.get("strong_report") is True}
    if reason in REPORT_REASONS:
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
    elif reason == NONE_FOUND:
        view["guidance"] = result.get("guidance") if result.get("guidance") in GUIDANCE_STATES else NOT_CHECKED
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


def _counts(move: Any) -> bool:
    """A change the rules count: one that the page writes with one decimal (a smaller one is written with two)."""
    return isinstance(move, dict) and _shown(move.get("change"), _SHOWN_PCT) is not None and move.get("direction") != "flat"


def _may_stand(status: str, reason: str, weak: Any, stage: tuple[Any, Any], floor: Any = None) -> bool:
    """The reason is one that the rules give for a report at the stage the page shows."""
    start, end = stage
    told = weak.get("reason") if status == NOT_A_CANDIDATE and isinstance(weak, dict) else reason
    if at_the_start(start, end, floor):
        return reason in (GUIDANCE_FALL, GUIDANCE_SLOWER, GUIDANCE_LOWER, GUIDANCE_NEAR)
    if _whole(start) and _whole(end) and end < start:
        return told == STAGE_DROP                       # a fall of a stage is the first sign: nothing else is said of it
    if not _whole(end):
        return told in (REVENUE_FELL, TURNED_TO_LOSS)   # a report that cannot be placed speaks only through a plain sign
    return told != STAGE_DROP


def _percent(shown: str) -> float:
    return float(shown.rstrip("%").replace(",", ""))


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
    (the size of a revenue fall, the two expense figures, the growth of the reported quarter) is
    checked for its shape and its sense only.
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
    if reaction["direction"] != ("up" if status == NOT_A_CANDIDATE else "down"):
        return None
    before = _clean_before(block.get("before"), shown)
    if before is None:
        return None
    # "looks strong" is read from the stage on the page, never from the stored line
    strong = (looks_strong(*stage) and not at_the_start(*stage, floor) and reason not in REPORT_REASONS
              and status != NOT_A_CANDIDATE)
    view: dict[str, Any] = {"status": status, "reason": reason, "basis": basis, "reaction": reaction, "before": before,
                            "strong_report": strong}
    found = guidance_view if isinstance(guidance_view, dict) and guidance_view.get("status") == "found" else {}
    change = found.get("change") or {}
    if reason in REPORT_REASONS:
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
            elif (_shown(growth, _SHOWN_PCT) and direction in _DIRECTIONS and (direction == "flat") == (_percent(growth) == 0)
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
    elif reason == NONE_FOUND:
        state = _one_of(block.get("guidance"), GUIDANCE_STATES)
        beside = guidance_view.get("status") if isinstance(guidance_view, dict) else None
        if state is None or (state == READ) != bool(found) or (state == NOT_GIVEN) != (beside == "none"):
            return None
        if _emphasised(found) or (change.get("direction") == "down" and not found.get("floor") and _counts(change)):
            return None
        view["guidance"] = state
    else:
        rise, weak = _shown(block.get("rise"), _SHOWN_PCT), _clean_weak(block.get("weak"), stage)
        twin = found.get("year_ago") or {}
        if (rise is None or weak is None or change.get("direction") != "up" or change.get("change") != rise
                or twin.get("direction") != "up" or _emphasised(found) or found.get("floor")
                or not _counts(change) or not _counts(twin)):
            return None
        view.update({"rise": rise, "weak": weak})
    return view | words(view)
