"""What to look for in the next report: up to three short lines, each one question that rests on this report.

Guy asked for the card in every report (19.12.2026), and most of all where the classification is
"cannot be decided". Two sources, kept apart:

- The shape is Dan's (a teacher in Niv's community; eight of his reports were studied on 20.12.2026):
  a short label, one question, and nothing that was not already in the report. Only the shape is his.
- The content is Niv's method: the three things his reading of a report rests on. Revenue (growth, or
  the company's own guidance when it gave one), efficiency (expenses for every 100 dollars of revenue)
  and profit.

What each line asks:

1. Revenue. When the page shows the company's guidance for the next quarter, the question is Guy's
   (22.12.2026): does the company meet it, by how much, and what does it guide to next. Without
   guidance the question is about the growth itself, against Niv's double digits.
2. Efficiency: whether the expenses keep falling, or fall again. In a quarterly comparison the line
   also says how long they have been moving that way, each quarter against the same quarter a year
   earlier (Guy on Apple, 20.12.2026: one quarter of slightly higher expenses says little before the
   quarters before it are seen). The run is counted from the earlier reports and never across a gap:
   where the reports run out it is written as "at least".
3. Profit. The question follows what the profit lines did in this report: a net profit that grew, one
   that only just appeared, an operating profit that is not yet a net profit, an operating loss.
   [Our inference] The order comes from Niv's seven-stage model (an operating profit is stage 5, a
   net profit is stage 6, a net profit that grows is stage 7): each line asks for the next thing the
   model asks of the company. Niv did not say it in these words.

A company at the start of the road (stages 1 to 3, and not one that fell there) gets the revenue line
only: Niv does not expect efficiency or a profit from it (lesson 17).

Nothing here is decided, classified or recommended, no number is computed that the page does not
already show, and no language model writes a word of it. A line whose number is missing is not written,
and a question says "keeps" (growing, shrinking) only when this report shows the move it speaks of.

Every sentence the card can write is listed once more in `_forms()`, as the question and the form of
the sentence under it. A card read back from a saved analysis is kept only where it is one of those.
"""
from __future__ import annotations

import math
import re
from typing import Any

from backend.conclusions import primary_comparison
from backend.niv_method import DOUBLE_DIGIT_GROWTH_PCT, format_usd_he
from backend.short_candidate import _first_comparison, at_the_start
from backend.views import _guidance_source_url

MAX_LINES = 3
MAX_TEXT = 300
MAX_STORED_LINES = 12                   # how many lines of a stored card are looked at; three at most are kept
REVENUE_KEYS = ("guidance", "growth", "revenue")
PROFIT_KEYS = ("net_income", "operating_income")
KEYS = (*REVENUE_KEYS, "efficiency", *PROFIT_KEYS)

LABELS_HE = {"guidance": "צפי", "growth": "צמיחה", "revenue": "הכנסות", "efficiency": "התייעלות",
             "net_income": "רווח נקי", "operating_income": "רווח תפעולי"}

# Guy's own sentence of 22.12.2026 ("to see whether it met the expectations, by how much, and the guidance onward")
MET_GUIDANCE_HE = "האם החברה עומדת בצפי, בכמה, ומה הצפי להמשך?"

_PERIOD_HE = {"quarter": "ברבעון הזה", "announced": "ברבעון הזה", "year_to_date": "מתחילת השנה",
              "annual": "בשנה הזאת"}
_AGAINST_HE = {"quarter": "מול הרבעון המקביל אשתקד", "announced": "מול הרבעון המקביל אשתקד",
               "year_to_date": "מול התקופה המקבילה אשתקד", "annual": "מול השנה הקודמת"}
_PER_HE = "דולר על כל 100 דולר הכנסות"
_QUARTERLY = ("quarter", "announced")           # the comparisons whose earlier quarters are followed
_NTH_HE = {2: "השני", 3: "השלישי", 4: "הרביעי", 5: "החמישי", 6: "השישי", 7: "השביעי", 8: "השמיני"}
_MOVING_HE = {1: "עולות", -1: "יורדות"}
_MOVED_HE = {1: "עלו", -1: "ירדו", 0: "לא השתנו"}
_UNDER_A_MILLION_HE = "פחות ממיליון דולר"

# the questions, each written once: the builders and the list of what a stored card may say use the same ones
Q_FIRST_REVENUE = "האם מתחילות להגיע הכנסות?"
Q_REVENUE_KEEPS = "האם ההכנסות ממשיכות לגדול?"
Q_REVENUE_GROWS = "האם ההכנסות גדלות?"
Q_GROWTH_KEEPS = "האם ההכנסות ממשיכות לגדול בקצב דו-ספרתי?"
Q_GROWTH_REACHES = "האם הצמיחה מגיעה לקצב דו-ספרתי?"
Q_GROWTH_RETURNS = "האם ההכנסות חוזרות לגדול?"
Q_EXPENSES_KEEP = "האם ההוצאות ממשיכות לרדת?"
Q_EXPENSES_RETURN = "האם ההוצאות חוזרות לרדת?"
Q_EXPENSES_START = "האם ההוצאות מתחילות לרדת?"
Q_NET_KEEPS = "האם הרווח הנקי ממשיך לגדול?"
Q_NET_GROWS = "האם הרווח הנקי גדל?"
Q_NET_STAYS = "האם הרווח הנקי נשמר וגדל?"
Q_NET_RETURNS = "האם הרווח הנקי חוזר לגדול?"
Q_BACK_TO_NET = "האם החברה חוזרת לרווח נקי?"
Q_OPERATING_TO_NET = "האם הרווח התפעולי הופך לרווח נקי?"
Q_NET_ARRIVES = "האם מגיע רווח נקי?"
Q_NET_LOSS_KEEPS = "האם ההפסד הנקי ממשיך להצטמצם?"
Q_NET_LOSS_SHRINKS = "האם ההפסד הנקי מצטמצם?"
Q_FROM_THE_BUSINESS = "האם הרווח מגיע גם מהפעילות עצמה?"
Q_BACK_TO_OPERATING = "האם החברה חוזרת לרווח תפעולי?"
Q_OPERATING_LOSS_KEEPS = "האם ההפסד התפעולי ממשיך להצטמצם?"
Q_OPERATING_LOSS_SHRINKS = "האם ההפסד התפעולי מצטמצם?"


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _number(value: float) -> str:
    return f"{abs(value):,.1f}"


_TURN = re.compile(r"(.* )(ממשיכות|ממשיך|חוזרות|חוזרת|חוזר)( .*)")


def turning(question: Any) -> tuple[str, str, str]:
    """A question as (before, the word that tells "keeps" from "returns", after), for the page to underline it.

    Two questions that differ in this word alone read alike ("ממשיכות לרדת", "חוזרות לרדת");
    a question without such a word comes back whole, with nothing to underline.
    """
    if not isinstance(question, str):
        return "", "", ""
    found = _TURN.fullmatch(question)
    return found.groups() if found else (question, "", "")


def _line(key: str, question: str, basis: str) -> dict[str, str]:
    return {"key": key, "label": LABELS_HE[key], "question": question, "basis": basis}


def _pair(comparison: dict[str, Any], name: str) -> tuple[Any, Any]:
    pair = (comparison.get("values") or {}).get(name)
    return (pair[0], pair[1]) if isinstance(pair, (list, tuple)) and len(pair) == 2 else (None, None)


def _amount(value: float) -> str | None:
    """An amount in words, or None for one too small to be written: it would come out as "0 million dollars"."""
    return None if value != 0 and round(abs(value) / 1e6) == 0 else format_usd_he(value)


def _from_to(prior: float, current: float) -> str | None:
    """'from X to Y': the unit is written once when both amounts are in the same one."""
    was, now = _amount(prior), _amount(current)
    if was is None or now is None:
        return None
    (was_number, was_unit), (now_number, now_unit) = was.split(" ", 1), now.split(" ", 1)
    return f"מ-{was_number} ל-{now_number} {now_unit}" if was_unit == now_unit else f"מ-{was} ל-{now}"


# ---------- the revenue line ----------

def _move_he(move: Any) -> str | None:
    """One change as the page holds it ({"change": "9.3%", "direction": "up"}) in words, or None when it is not one."""
    if not isinstance(move, dict) or not isinstance(move.get("change"), str) or not _CHANGE.fullmatch(move["change"]):
        return None
    way = move.get("direction")
    words = {"up": f"עלייה של {move['change']}", "down": f"ירידה של {move['change']}", "flat": "בלי שינוי"}
    return words.get(way) if isinstance(way, str) else None


def _moves_he(low: Any, top: Any, against: str = "", floor: bool = False) -> str:
    """The rise or fall the guided amounts stand for, in brackets after them (Guy, 24.12.2026); "" when it is not known.

    `low` and `top` are the two ends of a range, each against the same quarter, in the order the amounts are
    written; a single figure is given as both. `against` names that quarter when the sentence does not.
    A floor ("at least 650") stands for a rise of at least that much, or a fall of that much at most.
    """
    first, last = _move_he(low), _move_he(top)
    if first is None or last is None:
        return ""
    ways, sizes = (low["direction"], top["direction"]), (low["change"], top["change"])
    if floor:
        if first != last:
            return ""                                                         # a floor is one figure
        said = {"up": f"עלייה של לפחות {sizes[0]}", "down": f"ירידה של עד {sizes[0]}", "flat": "בלי ירידה"}[ways[0]]
    elif first == last:
        said = first
    elif ways[0] == ways[1]:
        said = f"{first} עד {sizes[1]}"                                       # "עלייה של 9.3% עד 13.7%"
    elif "flat" in ways:
        moved = top if ways[0] == "flat" else low
        said = f"{'עלייה' if moved['direction'] == 'up' else 'ירידה'} של עד {moved['change']}"
    else:
        said = f"בין {first} ל{last}"                                         # "בין ירידה של 2.9% לעלייה של 5.7%"
    return f" ({said}{' ' + against if against else ''})"


def guidance_line(shown: dict[str, Any] | None) -> dict[str, str] | None:
    """The question about the company's own guidance, written from the guidance block as the page shows it."""
    shown = shown or {}
    low, unit = shown.get("low"), shown.get("unit_he")
    revenue = (shown.get("reported") or {}).get("revenue") if isinstance(shown.get("reported"), dict) else None
    if shown.get("status") != "found" or not all(isinstance(part, str) and part for part in (low, unit, revenue)):
        return None
    high = shown.get("high")
    moves = shown.get("moves") if isinstance(shown.get("moves"), dict) else {}        # `views._next_moves`
    if isinstance(high, str) and high:
        expects = f"{low} עד {high} {unit}" + _moves_he(moves.get("low"), moves.get("top"))
    else:
        floor = shown.get("floor") is True
        expects = (f"לפחות {low} {unit}" if floor else f"{low} {unit}") + _moves_he(moves.get("low"), moves.get("top"), floor=floor)
    line = _line("guidance", MET_GUIDANCE_HE,
                 f"היא צופה הכנסות של {expects} ברבעון הבא, מול {revenue} {unit} ברבעון שדווח.")
    said = _before_he(shown.get("before"))
    if said:
        line["basis"] += said
        line["source"] = shown["before"]["source"]["url"]
    return line


_SHOWN = re.compile(r"[0-9]{1,3}(,[0-9]{3})*(\.[0-9]{1,3})?")
_BY = re.compile(r"[0-9]{1,3}\.[0-9]%")
_CHANGE = re.compile(r"[0-9]{1,3}(,[0-9]{3})*\.[0-9]{1,2}%")
_UNITS_HE = ("מיליון דולר", "מיליארד דולר")
_AGAINST_BEFORE_HE = "מול הרבעון הקודם"


def _before_he(before: Any) -> str:
    """What the company guided a quarter ago for the reported quarter, and where that quarter ended against it;
    "" when the guidance block does not show it. `before` is the block as the page holds it (`views._before_view`).
    It is written only beside the address of the announcement it was read from: the page links to it."""
    if not isinstance(before, dict):
        return ""
    low, high, unit, place, by = (before.get(key) for key in ("low", "high", "unit_he", "place", "by"))
    is_range, floor = high is not None, before.get("floor") is True
    if not (isinstance(low, str) and _SHOWN.fullmatch(low)) or unit not in _UNITS_HE or not isinstance(place, str):
        return ""
    if is_range and not (isinstance(high, str) and _SHOWN.fullmatch(high)):
        return ""
    source = before.get("source") if isinstance(before.get("source"), dict) else {}
    if _guidance_source_url(source.get("url")) is None:
        return ""
    measured = isinstance(by, str) and _BY.fullmatch(by) is not None
    if not measured and by is not None:
        return ""
    moves = before.get("moves") if isinstance(before.get("moves"), dict) else {}
    stood_for = _moves_he(moves.get("low"), moves.get("top"), _AGAINST_BEFORE_HE, floor and not is_range)
    if is_range:
        guided = f"{low} עד {high} {unit}"
        ended = {"above": f"{by} מעל הקצה העליון של הטווח", "below": f"{by} מתחת לקצה התחתון של הטווח", "inside": "בתוך הטווח",
                 "top": "בקצה העליון של הטווח", "bottom": "בקצה התחתון של הטווח"}.get(place)
    elif floor:
        guided = f"לפחות {low} {unit}"
        ended = {"above": f"{by} מעל הרף", "below": f"{by} מתחת לרף", "met": "בדיוק ברף"}.get(place)
    else:
        guided = f"{low} {unit}"
        ended = {"above": f"{by} מעל הצפי", "below": f"{by} מתחת לצפי", "met": "כמו בצפי"}.get(place)
    if ended is None or measured != (place in ("above", "below")):
        return ""
    said = f" בדוח הקודם היא צפתה לרבעון הנוכחי {guided}{stood_for}"
    did = _move_he(moves.get("actual")) if stood_for else None
    if did is None:
        return f"{said}, ובפועל ההכנסות היו {ended}."
    # beside the change the guidance stood for, what the quarter did in the same terms (Guy, 24.12.2026: a range of
    # 3.4% to 12.6% is very general, and the result is already known); the distance in dollars is then left out,
    # so that two percentages of different things do not stand side by side
    actual = moves["actual"]
    grew = {"up": f"עלו ב-{actual['change']}", "down": f"ירדו ב-{actual['change']}", "flat": "לא השתנו"}[actual["direction"]]
    where = ({"above": "מעל הקצה העליון של הטווח", "below": "מתחת לקצה התחתון של הטווח"} if is_range
             else {"above": "מעל הרף", "below": "מתחת לרף"} if floor else {"above": "מעל הצפי", "below": "מתחת לצפי"}).get(place, ended)
    return f"{said}, ובפועל ההכנסות {grew}, {where}."


def _revenue_line(comparison: dict[str, Any], period: str, against: str) -> dict[str, str] | None:
    growth = comparison.get("revenue_growth_pct")
    before, revenue = _pair(comparison, "revenue")
    if not _finite(growth):
        if not _finite(revenue) or revenue < 0:
            return None
        if revenue == 0:
            return _line("revenue", Q_FIRST_REVENUE, f"{period} לא היו הכנסות.")
        # "keeps growing" only when this report shows that it grew: from nothing a year ago to something now
        question = Q_REVENUE_KEEPS if _finite(before) and before == 0 else Q_REVENUE_GROWS
        return _line("revenue", question, f"{period} הן היו {_amount(revenue) or _UNDER_A_MILLION_HE}.")
    shown = round(growth, 1)
    if shown >= DOUBLE_DIGIT_GROWTH_PCT:
        grew = "יותר מהוכפלו" if shown >= 100 else f"גדלו ב-{_number(shown)}%"
        return _line("growth", Q_GROWTH_KEEPS, f"{period} הן {grew} {against}.")
    if shown > 0:
        return _line("growth", Q_GROWTH_REACHES, f"{period} ההכנסות גדלו ב-{_number(shown)}% {against}.")
    basis = (f"{period} הן כמעט לא השתנו {against}." if shown == 0
             else f"{period} הן ירדו ב-{_number(shown)}% {against}.")
    return _line("growth", Q_GROWTH_RETURNS, basis)


# ---------- efficiency ----------

def _per_100(share: float) -> float:
    return round(share * 100, 1)


def _way(was: float, now: float) -> int:
    """1 when the expenses for 100 dollars of revenue rose, -1 when they fell, 0 when they are written the same."""
    return (now > was) - (now < was)


def _run_he(way: int, before: Any) -> str:
    """How long the expenses have been moving this way, from the quarters before this one; "" when they do not tell.

    `before` is `stage_history.efficiency_before()`: (a year earlier, that quarter) for each earlier
    quarter, the latest first, ending where the reports do.
    """
    if way == 0 or not isinstance(before, (list, tuple)):
        return ""
    against, longest = _AGAINST_HE["quarter"], max(_NTH_HE)
    quarters = 1
    for pair in before:
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2 and all(_finite(share) for share in pair)):
            break                                            # not a measure: what lies behind it is not counted
        then = _way(_per_100(pair[0]), _per_100(pair[1]))
        if then != way:
            if quarters == 1:
                return f" ברבעון הקודם ההוצאות {_MOVED_HE[then]} {against}."
            return f" זה הרבעון {_NTH_HE[quarters]} ברצף שההוצאות {_MOVING_HE[way]} {against}."
        if quarters == longest:
            break                                            # longer than the card counts
        quarters += 1
    # the run did not end in what was read: it is this long at least
    return f" זה לפחות הרבעון {_NTH_HE[quarters]} ברצף שההוצאות {_MOVING_HE[way]} {against}." if quarters > 1 else ""


def _efficiency_line(comparison: dict[str, Any], period: str, quarterly: bool = False) -> dict[str, str] | None:
    prior, current = comparison.get("efficiency_prior"), comparison.get("efficiency_current")
    if not _finite(prior) or not _finite(current):
        return None
    was, now = _per_100(prior), _per_100(current)
    run = _run_he(_way(was, now), comparison.get("efficiency_before")) if quarterly else ""
    if now < was:
        return _line("efficiency", Q_EXPENSES_KEEP, f"{period} הן ירדו מ-{_number(was)} ל-{_number(now)} {_PER_HE}.{run}")
    if now > was:
        return _line("efficiency", Q_EXPENSES_RETURN, f"{period} הן עלו מ-{_number(was)} ל-{_number(now)} {_PER_HE}.{run}")
    return _line("efficiency", Q_EXPENSES_START, f"{period} הן נשארו {_number(now)} {_PER_HE}.")


# ---------- profit ----------

def _loss_line(key: str, keeps: str, shrinks: str, before: Any, now: float, period: str) -> dict[str, str] | None:
    """A loss against the loss of a year earlier: "keeps shrinking" only when this report shows that it shrank."""
    amount = _amount(now)
    if amount is None:
        return None
    if not (_finite(before) and before < 0):
        return _line(key, shrinks, f"{period} הוא היה {amount}.")
    if _amount(before) == amount:
        return _line(key, shrinks, f"{period} הוא נשאר סביב {amount}.")
    moved = _from_to(before, now)
    if moved is None:
        return None
    shrank = now > before                                   # both are losses: closer to zero is a smaller loss
    return _line(key, keeps if shrank else shrinks, f"{period} הוא {'קטן' if shrank else 'גדל'} {moved}.")


def _profit_line(comparison: dict[str, Any], period: str) -> dict[str, str] | None:
    net_before, net = _pair(comparison, "net_income")
    operating_before, operating = _pair(comparison, "operating_income")
    if not _finite(net):
        return None
    now = _amount(net)
    if now is None:
        return None
    if net > 0 and _finite(operating) and operating <= 0:
        # Niv (lesson 16): a net profit beside an operating loss did not come from the business itself
        if operating < 0 and _amount(operating) is None:
            return None
        beside = f"לצד הפסד תפעולי של {_amount(operating)}" if operating < 0 else "בלי רווח תפעולי"
        return _line("operating_income", Q_FROM_THE_BUSINESS, f"{period} היה רווח נקי של {now}, {beside}.")
    if net > 0:
        if not _finite(net_before):
            return _line("net_income", Q_NET_GROWS, f"{period} הוא היה {now}.")
        if net_before <= 0:
            if net_before < 0 and _amount(net_before) is None:
                return None
            came = f"מהפסד נקי של {_amount(net_before)} לרווח נקי של {now}" if net_before < 0 else f"לרווח נקי של {now}"
            return _line("net_income", Q_NET_STAYS, f"{period} החברה עברה {came}.")
        was = _amount(net_before)
        if was is None:
            return None
        if net > net_before:
            grew = f"הוא גדל מעט, ל-{now}" if was == now else f"הוא גדל {_from_to(net_before, net)}"
            return _line("net_income", Q_NET_KEEPS, f"{period} {grew}.")
        if net == net_before:
            return _line("net_income", Q_NET_RETURNS, f"{period} הוא נשאר {now}.")
        fell = f"הוא נשאר סביב {now}" if was == now else f"הוא ירד {_from_to(net_before, net)}"
        return _line("net_income", Q_NET_RETURNS, f"{period} {fell}.")
    # no net profit from here on
    if _finite(net_before) and net_before > 0:
        was = _amount(net_before)
        if was is None:
            return None
        basis = (f"{period} היא עברה מרווח נקי של {was} להפסד נקי של {now}." if net < 0
                 else f"{period} אין רווח נקי, אחרי רווח נקי של {was} אשתקד.")
        return _line("net_income", Q_BACK_TO_NET, basis)
    if _finite(operating) and operating > 0:
        earned = _amount(operating)
        if earned is None:
            return None
        lost = f"והפסד נקי של {now}" if net < 0 else "בלי רווח נקי"
        return _line("net_income", Q_OPERATING_TO_NET, f"{period} היה רווח תפעולי של {earned}, {lost}.")
    if _finite(operating) and operating < 0:
        if _finite(operating_before) and operating_before > 0:
            was, lost = _amount(operating_before), _amount(operating)
            if was is None or lost is None:
                return None
            return _line("operating_income", Q_BACK_TO_OPERATING,
                         f"{period} היא עברה מרווח תפעולי של {was} להפסד תפעולי של {lost}.")
        return _loss_line("operating_income", Q_OPERATING_LOSS_KEEPS, Q_OPERATING_LOSS_SHRINKS,
                          operating_before, operating, period)
    if net < 0:
        return _loss_line("net_income", Q_NET_LOSS_KEEPS, Q_NET_LOSS_SHRINKS, net_before, net, period)
    return _line("net_income", Q_NET_ARRIVES, f"{period} לא היה רווח נקי.")


# ---------- the card ----------

def build_next_report(reading_view: dict[str, Any] | None, result: dict[str, Any] | None,
                      announced: dict[str, Any] | None,
                      guidance_shown: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """View model of the card, or None when there is nothing to ask.

    The first three arguments are the ones `conclusions.build_conclusions` takes: the card speaks about
    the comparison the page shows first. `guidance_shown` is the guidance block as the page shows it.
    """
    basis, comparison = primary_comparison(reading_view, result, announced)
    if not comparison or basis not in _PERIOD_HE:
        return None
    period, against = _PERIOD_HE[basis], _AGAINST_HE[basis]
    stage = comparison.get("stage") or {}
    lines = [guidance_line(guidance_shown) or _revenue_line(comparison, period, against)]
    if not at_the_start(stage.get("from_stage"), stage.get("to_stage"), stage.get("from_at_least")):
        lines += [_efficiency_line(comparison, period, basis in _QUARTERLY), _profit_line(comparison, period)]
    lines = [line for line in lines if line][:MAX_LINES]
    return {"lines": lines} if lines else None


# ---------- a stored card: a saved analysis may hold anything in its place ----------

_N = r"\d[\d,]{0,11}(?:\.\d{1,3})?"
_AMOUNT = rf"{_N} (?:מיליון|מיליארד) דולר"
_FROM_TO = rf"מ-(?:{_AMOUNT}|{_N}) ל-{_AMOUNT}"


def _run_form(way: int, quarterly: bool) -> str:
    """The form of what `_run_he` adds to a line whose expenses moved this way; nothing outside a quarterly comparison."""
    if not quarterly:
        return ""
    nth = "|".join(_NTH_HE.values())
    others = "|".join(word for moved, word in _MOVED_HE.items() if moved != way)
    against = re.escape(_AGAINST_HE["quarter"])
    return (rf"(?: זה (?:לפחות )?הרבעון (?:{nth}) ברצף שההוצאות {_MOVING_HE[way]} {against}\."
            rf"| ברבעון הקודם ההוצאות (?:{others}) {against}\.)?")


def _forms(period: str, against: str, quarterly: bool = False) -> dict[str, list[tuple[str, re.Pattern[str]]]]:
    """Every (question, form of the sentence under it) the builders above can write for one comparison, by line key."""
    p, a, per = re.escape(period), re.escape(against), re.escape(_PER_HE)
    small = re.escape(_UNDER_A_MILLION_HE)

    def loss(keeps: str, shrinks: str) -> list[tuple[str, str]]:
        return [(keeps, rf"{p} הוא קטן {_FROM_TO}\."),
                (shrinks, rf"{p} הוא (?:גדל {_FROM_TO}|היה {_AMOUNT}|נשאר סביב {_AMOUNT})\.")]

    forms = {
        "revenue": [(Q_FIRST_REVENUE, rf"{p} לא היו הכנסות\."),
                    (Q_REVENUE_KEEPS, rf"{p} הן היו (?:{_AMOUNT}|{small})\."),
                    (Q_REVENUE_GROWS, rf"{p} הן היו (?:{_AMOUNT}|{small})\.")],
        "growth": [(Q_GROWTH_KEEPS, rf"{p} הן (?:יותר מהוכפלו|גדלו ב-{_N}%) {a}\."),
                   (Q_GROWTH_REACHES, rf"{p} ההכנסות גדלו ב-{_N}% {a}\."),
                   (Q_GROWTH_RETURNS, rf"{p} הן (?:כמעט לא השתנו|ירדו ב-{_N}%) {a}\.")],
        "efficiency": [(Q_EXPENSES_KEEP, rf"{p} הן ירדו מ-{_N} ל-{_N} {per}\.{_run_form(-1, quarterly)}"),
                       (Q_EXPENSES_RETURN, rf"{p} הן עלו מ-{_N} ל-{_N} {per}\.{_run_form(1, quarterly)}"),
                       (Q_EXPENSES_START, rf"{p} הן נשארו {_N} {per}\.")],
        "net_income": [(Q_NET_KEEPS, rf"{p} הוא גדל (?:{_FROM_TO}|מעט, ל-{_AMOUNT})\."),
                       (Q_NET_GROWS, rf"{p} הוא היה {_AMOUNT}\."),
                       (Q_NET_STAYS, rf"{p} החברה עברה (?:מהפסד נקי של {_AMOUNT} )?לרווח נקי של {_AMOUNT}\."),
                       (Q_NET_RETURNS, rf"{p} הוא (?:נשאר {_AMOUNT}|נשאר סביב {_AMOUNT}|ירד {_FROM_TO})\."),
                       (Q_BACK_TO_NET, rf"{p} (?:היא עברה מרווח נקי של {_AMOUNT} להפסד נקי של {_AMOUNT}"
                                       rf"|אין רווח נקי, אחרי רווח נקי של {_AMOUNT} אשתקד)\."),
                       (Q_OPERATING_TO_NET,
                        rf"{p} היה רווח תפעולי של {_AMOUNT}, (?:והפסד נקי של {_AMOUNT}|בלי רווח נקי)\."),
                       (Q_NET_ARRIVES, rf"{p} לא היה רווח נקי\."),
                       *loss(Q_NET_LOSS_KEEPS, Q_NET_LOSS_SHRINKS)],
        "operating_income": [(Q_FROM_THE_BUSINESS,
                              rf"{p} היה רווח נקי של {_AMOUNT}, (?:לצד הפסד תפעולי של {_AMOUNT}|בלי רווח תפעולי)\."),
                             (Q_BACK_TO_OPERATING,
                              rf"{p} היא עברה מרווח תפעולי של {_AMOUNT} להפסד תפעולי של {_AMOUNT}\."),
                             *loss(Q_OPERATING_LOSS_KEEPS, Q_OPERATING_LOSS_SHRINKS)],
    }
    return {key: [(question, re.compile(form)) for question, form in pairs] for key, pairs in forms.items()}


def clean_next_report(block: Any, guidance_shown: dict[str, Any] | None = None,
                      reading_view: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """A card read back from a saved analysis, in the exact shape the template expects, or None.

    A stored card may say only what the card can say, about the comparison that the stored page opens with:
    - the line about the guidance is written again from the guidance block beside it, and is dropped without one,
    - any other line is kept only when its question is one of the card's own for that label, and the sentence
      under it has the form that goes with that question, for the period of the comparison the page shows,
    - one line for each subject, three at most, and for a company at the start of the road the revenue line only.
    The amounts inside a kept sentence are not checked against the page: like the points of the conclusions,
    they are the saved numbers.
    """
    if not isinstance(block, dict) or not isinstance(block.get("lines"), list):
        return None
    basis, (start, end), floor = _first_comparison(reading_view)
    if basis not in _PERIOD_HE:
        return None
    forms = _forms(_PERIOD_HE[basis], _AGAINST_HE[basis], basis in _QUARTERLY)
    revenue_only = at_the_start(start, end, floor)
    kept: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in block["lines"][:MAX_STORED_LINES]:
        key = item.get("key") if isinstance(item, dict) else None
        if not isinstance(key, str) or key not in KEYS:
            continue
        subject = "revenue" if key in REVENUE_KEYS else "profit" if key in PROFIT_KEYS else key
        if subject in seen or (revenue_only and subject != "revenue"):
            continue
        if key == "guidance":
            line = guidance_line(guidance_shown)
        else:
            question, said = item.get("question"), item.get("basis")
            if item.get("label") != LABELS_HE[key] or not isinstance(question, str) or not isinstance(said, str):
                continue
            if len(said) > MAX_TEXT or not any(question == asked and form.fullmatch(said) for asked, form in forms[key]):
                continue
            line = _line(key, question, said)
        if line and len(kept) < MAX_LINES:
            seen.add(subject)
            kept.append(line)
    return {"lines": kept} if kept else None
