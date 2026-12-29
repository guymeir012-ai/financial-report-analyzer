"""Annual guidance, slice 3: the guidance for the full year in the card of the short classification.

The guidance block already shows the company's guidance for the full year under the next quarter's
(slice 2). Here the card beside it says it too, named as what it is, wherever the card speaks of the
guidance: under "no reason was found" after a fall, and under "not a short candidate". It classifies
nothing, with the one exception that was agreed: a guidance for the year that points down keeps the
card from saying "not a candidate". After a fall, a year under the year before is written in a line of
its own that decides nothing, so the card never says "no reason was found" beside it.

Three layers, as in `test_short_candidate.py`: the rules on small hand-made comparisons, the line
against the blocks beside it (a saved analysis), and the page.
"""
import copy
import re

import pytest

from backend import short_candidate as sc
from backend.views import clean_guidance_view
from tests.test_accounts import main_of, saved_page
from tests.test_annual_guidance import B, NVDA_YEAR, YEAR_ONLY, block, fact, nvda_release
from tests.test_guidance_page import HIGHER, signed_in
from tests.test_no_sign import rising_page
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, text_of
from tests.test_reaction_page import Tiingo, bars, frozen_today  # noqa: F401
from tests.test_short_candidate import (HOSTILE, KINDS, MARKET_OF_KIND, NEWS_OF_KIND, NOT_GIVEN, candidate, comparison, cross,
                                        guidance_of, kind, plain, reaction_of, reading_of, shown_of, view_of, year_shown)

RISE = reaction_of(change=0.07)
YEAR_BEFORE = "מההכנסות של השנה הקודמת"
# every year here is what the guidance block writes for these amounts (billions of dollars; the year before is 4.0 unless said)
UP = year_shown(4.756)                                          # 18.9% above
DOWN = year_shown(3.9, previous=4.02)                           # 3.0% under
HAIR_DOWN = year_shown(3.999, previous=4.0006)                  # 0.04% under: too small for the rules to count
HAIR_UP = year_shown(4.002, previous=4.0004)                    # 0.04% above
FLAT = year_shown(4.0)
FLOOR_UP = year_shown(6.8, floor=True)                          # at least 70.0% above
FLOOR_DOWN = year_shown(3.6, floor=True)
FLOOR_FLAT = year_shown(4.0, floor=True)
RANGE_UP = year_shown(4.1, 4.3)                                 # the middle is 5.0% above
RANGE_DOWN = year_shown(3.8, 4.0, previous=4.02)                # the middle is 3.0% under
RANGE_AROUND = year_shown(3.9, 4.2)                             # the middle is above the year before, the low end is under it
RANGE_FROM_THE_YEAR_BEFORE = year_shown(4.0, 4.2)               # the low end is the year before itself
# the low end is under the year before by less than the page rounds to, by a hair, and in amounts that read apart as text
ROUNDED_AROUND = year_shown(1.0, 1.1, previous=1.004)
HAIR_AROUND = year_shown(3.999, 4.2, previous=4.004)
TEN_AROUND = year_shown(9.8, 10.4, previous=10.0)
THOUSANDS_AROUND = year_shown(22.05, 22.2, previous=22.0545)
AROUND = (RANGE_AROUND, ROUNDED_AROUND, HAIR_AROUND, TEN_AROUND, THOUSANDS_AROUND)
ALMOST_HE = "הצפי השנתי של החברה כמעט זהה להכנסות של השנה הקודמת."
AROUND_HE = "הצפי השנתי של החברה נע סביב ההכנסות של השנה הקודמת."


def test_the_years_of_these_tests_are_years_the_page_shows():
    block = {"status": "none", "source": {"date": "25.08.2026", "url": None, "quote": None}}
    for year in (UP, DOWN, HAIR_DOWN, HAIR_UP, FLAT, FLOOR_UP, FLOOR_DOWN, FLOOR_FLAT, RANGE_UP, RANGE_DOWN, RANGE_FROM_THE_YEAR_BEFORE, *AROUND):
        assert clean_guidance_view(copy.deepcopy(block | {"annual": year}))["annual"] == year
    assert (UP["change"], DOWN["change"]["change"], FLOOR_UP["change"]["change"]) == ({"change": "18.9%", "direction": "up", "arrow": "▲"}, "3.0%", "70.0%")
    assert (HAIR_DOWN["change"]["change"], HAIR_DOWN["change"]["direction"], HAIR_UP["change"]["change"]) == ("0.04%", "down", "0.04%")
    # the year before is written finely enough to show that the low end of the range is under it
    assert (ROUNDED_AROUND["low"], ROUNDED_AROUND["previous"]["revenue"], ROUNDED_AROUND["change"]["direction"]) == ("1", "1.004", "up")
    assert (TEN_AROUND["low"], TEN_AROUND["previous"]["revenue"]) == ("9.8", "10")
    assert (THOUSANDS_AROUND["low"], THOUSANDS_AROUND["previous"]["revenue"]) == ("22,050", "22,054.5")


def sentences(text):
    """The sentences of a line, each with its closing period (a period inside a number does not end one)."""
    return re.split(r"(?<=\.) ", text)


def with_year(guidance, year):
    return (guidance or {}) | {"year": year}


def fall(guidance=NOT_GIVEN, year=None, c=None, **kwargs):
    return view_of(comparison() if c is None else c, guidance=with_year(guidance, year) if year else guidance, **kwargs)


def rise(guidance=NOT_GIVEN, year=None, c=None):
    return fall(guidance, year, c, reaction=RISE)


# ---------- the sentence ----------

@pytest.mark.parametrize("year, said", [
    (UP, f"הצפי השנתי של החברה גבוה ב-18.9% {YEAR_BEFORE}."),
    (RANGE_UP, f"הצפי השנתי של החברה גבוה ב-5.0% {YEAR_BEFORE}."),
    (FLAT, ALMOST_HE), (HAIR_UP, ALMOST_HE),
    (HAIR_DOWN, ALMOST_HE),                                     # too small a fall for a line of its own
    (FLOOR_UP, f"הצפי השנתי של החברה גבוה לפחות ב-70.0% {YEAR_BEFORE}."),
    *[(year, AROUND_HE) for year in AROUND],                    # the middle alone would say more than the company did
])
def test_after_a_fall_with_no_reason_the_year_is_said_as_what_it_is(year, said):
    view = fall(year=year)
    assert (view["status"], view["reason"]) == (sc.UNDECIDED, sc.NONE_FOUND)
    assert view["lead"] == "לא נמצאה סיבה לירידה בדוח, ולא נמצא צפי לרבעון הבא" and view["title"] == "אי אפשר להכריע לשורט"
    # after the reaction and before what the share did earlier: the same place in every line
    assert view["text"].startswith(f"המניה ירדה 12.0% אחרי דוח שנראה חזק. {said} ברבעון הקודם המניה")
    assert view["text"].count("הצפי השנתי") == 1 and view["note"] == sc.AFTER_A_RISE_HE


@pytest.mark.parametrize("year, said", [
    (UP, f" הצפי השנתי של החברה גבוה ב-18.9% {YEAR_BEFORE}."),
    (FLAT, f" {ALMOST_HE}"), (HAIR_UP, f" {ALMOST_HE}"),
    (FLOOR_UP, f" הצפי השנתי של החברה גבוה לפחות ב-70.0% {YEAR_BEFORE}."),
    (RANGE_FROM_THE_YEAR_BEFORE, f" הצפי השנתי של החברה גבוה ב-2.5% {YEAR_BEFORE}."),
])
@pytest.mark.parametrize("guidance, quarter", [
    (NOT_GIVEN, " לא נמצא צפי לרבעון הבא."), (guidance_of(), " הצפי לרבעון הבא לא נמוך מההכנסות של הרבעון שדווח."),
    ({"status": "unclear"}, " הצפי לרבעון הבא לא נבדק."),
])
def test_not_a_candidate_names_both_the_quarter_and_the_year_each_as_what_it_is(year, said, guidance, quarter):
    # the owner, 25.12.2026: "when there are both, and the year is relevant too, put both and write which is which"
    view = rise(guidance, year)
    assert (view["status"], view["reason"], view["title"]) == (sc.NOT_A_CANDIDATE, sc.NO_SIGN, "לא מועמדת לשורט")
    assert view["text"].endswith(f"וההכנסות גדלו מול הרבעון המקביל אשתקד.{quarter}{said}") and view["note"] is None


@pytest.mark.parametrize("guidance", [NOT_GIVEN, guidance_of(), None])
def test_without_a_year_every_line_is_written_as_it_was(guidance):
    assert fall(guidance)["annual"] is None and "הצפי השנתי" not in fall(guidance)["text"]
    assert rise(guidance)["annual"] is None and "הצפי השנתי" not in rise(guidance)["text"]
    assert fall(guidance)["text"].startswith("המניה ירדה 12.0% אחרי דוח שנראה חזק. ברבעון הקודם המניה")


@pytest.mark.parametrize("year", [FLOOR_DOWN, FLOOR_FLAT])
def test_a_floor_that_is_not_above_the_year_before_says_nothing_of_where_the_year_goes(year):
    view = fall(year=year)
    assert (view["status"], view["reason"]) == (sc.UNDECIDED, sc.NONE_FOUND) and "הצפי השנתי" not in view["text"]
    assert view["annual"]["floor"] is True


# ---------- the one exception: a year that points down keeps the card from saying "not a candidate" ----------

@pytest.mark.parametrize("year", [DOWN, HAIR_DOWN, FLOOR_DOWN, RANGE_DOWN, *AROUND])
@pytest.mark.parametrize("guidance", [NOT_GIVEN, guidance_of(), {"status": "unclear"}])
def test_a_year_that_points_down_is_a_sign_and_not_a_candidate_is_not_said(year, guidance):
    c, reaction = comparison(), RISE
    assert candidate(c, reaction=reaction, guidance=guidance)["reason"] == sc.NO_SIGN            # without the year it is said
    assert candidate(c, reaction=reaction, guidance=with_year(guidance, year)) is None


@pytest.mark.parametrize("year", [UP, HAIR_UP, FLAT, FLOOR_UP, FLOOR_FLAT, RANGE_UP, RANGE_FROM_THE_YEAR_BEFORE])
def test_a_year_that_does_not_point_down_leaves_not_a_candidate_as_it_is(year):
    assert rise(year=year)["reason"] == sc.NO_SIGN and rise(guidance_of(), year)["reason"] == sc.NO_SIGN


# ---------- after a fall, a year under the year before has a line of its own that decides nothing ----------

@pytest.mark.parametrize("guidance, quarter", [
    (NOT_GIVEN, " לא נמצא צפי לרבעון הבא."), ({"status": "unclear"}, " הצפי לרבעון הבא לא נבדק."),
    (guidance_of(), " הצפי לרבעון הבא לא נמוך מההכנסות של הרבעון שדווח."),
    (guidance_of(change=-9.0, floor=True), ""),                 # a floor under the reported quarter: its own block says what it is
])
@pytest.mark.parametrize("year", [DOWN, RANGE_DOWN])
def test_a_year_under_the_year_before_is_written_beside_the_fall_and_decides_nothing(guidance, quarter, year):
    view = fall(guidance, year)
    assert (view["status"], view["reason"]) == (sc.UNDECIDED, sc.GUIDANCE_YEAR_LOWER)
    # the owner, 29.12.2026: the lead does not name the guidance as the cause, the report is not called strong beside it,
    # and the line also says what it is not
    assert view["lead"] == "הדוח לא חלש, אבל הצפי השנתי נמוך" and view["join"] == ": " and view["title"] == "אי אפשר להכריע לשורט"
    assert view["head"] == "המניה ירדה 12.0% ביום התגובה. הדוח עצמו לא חלש" and view["text"].startswith(view["head"])
    assert view["text"].startswith(f"{view['head']}, אבל הצפי השנתי של החברה נמוך ב-3.0% {YEAR_BEFORE}.{quarter}"
                                   " הצפי השנתי הנמוך הוא סימן לשורט, והדוח לא תומך בו. עם צפי שנתי כזה היא גם לא מעניינת ללונג."
                                   " ברבעון הקודם המניה")
    assert "שנראה חזק" not in view["text"] and "ולכן" not in view["lead"]
    assert "לא נמצאה סיבה" not in view["lead"] + view["text"]
    assert view["quarter_holds"] is (quarter == " הצפי לרבעון הבא לא נמוך מההכנסות של הרבעון שדווח.")
    assert view["note"] == sc.LOWER_AFTER_A_RISE_HE
    assert fall(guidance, year, reaction=reaction_of(quarter=-0.05, year=-0.3))["note"] == sc.LOWER_HE


# ---------- "the report is not weak" is said only of a report the page calls so everywhere else ----------

@pytest.mark.parametrize("c", [
    comparison(start=6, end=6, growth=4.0, net=(20.0, 18.0)),       # stands at a stage under the top: "may be looked at for a short"
    comparison(start=5, end=5), comparison(start=4, end=4),
    comparison(start=5, end=6, growth=None, net=(None, 100.0), efficiency=(None, None)),    # the signs could not be checked
    comparison(start=6, end=7, growth=None), comparison(start=6, end=7, net=(None, 150.0)),
    comparison(start=None, end=6),                                  # the stage a year ago is not known, under the top
])
def test_the_line_of_the_year_is_not_said_of_a_report_the_page_cannot_call_not_weak(c):
    # the separate reviewer, 29.12.2026: the conclusions the line links to said "may be looked at for a short" beside it
    for year in (DOWN, RANGE_DOWN):
        assert candidate(c, guidance=with_year(NOT_GIVEN, year)) is None
        assert candidate(c, guidance=with_year(guidance_of(), year)) is None
    # without such a year the line is the one it was
    assert (candidate(c, guidance=NOT_GIVEN) or {}).get("reason") in (None, sc.NONE_FOUND)


def test_the_line_of_the_year_is_not_said_when_another_comparison_stands_or_falls():
    for stage in ({"from": 7, "to": 5}, {"from": 6, "to": 6}):
        reading = {"comparisons": [{"basis": "quarter"}, {"basis": "year_to_date", "stage": stage}]}
        assert candidate(comparison(), guidance=with_year(NOT_GIVEN, DOWN), reading=reading) is None
    rising = {"comparisons": [{"basis": "quarter"}, {"basis": "year_to_date", "stage": {"from": 6, "to": 7}}]}
    assert candidate(comparison(), guidance=with_year(NOT_GIVEN, DOWN), reading=rising)["reason"] == sc.GUIDANCE_YEAR_LOWER


def test_the_line_of_the_year_stays_at_the_top_stage_and_after_a_climb():
    for c in (comparison(start=7, end=7), comparison(start=None, end=7), comparison(start=5, end=6), comparison(start=4, end=7)):
        assert fall(year=DOWN, c=c)["reason"] == sc.GUIDANCE_YEAR_LOWER


def test_a_stored_line_of_the_year_is_dropped_when_the_page_beside_it_shows_a_weak_report():
    view, reaction, guidance, _ = kind("year_lower")
    for c in (comparison(start=6, end=6), comparison(growth=-30.0), comparison(net=(100.0, -50.0)), comparison(start=7, end=6)):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading_of(c)) is None
    other = reading_of(comparison())
    other["comparisons"].append({"basis": "year_to_date", "stage": {"from": 6, "to": 6}})
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, other) is None
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading_of(comparison()))["text"] == view["text"]


def test_the_line_of_the_year_is_a_line_of_a_fall():
    result = candidate(comparison(), guidance=with_year(NOT_GIVEN, DOWN))
    assert sc.build_candidate_view(result)["reason"] == sc.GUIDANCE_YEAR_LOWER
    assert sc.build_candidate_view(result | {"reaction": 0.10}) is None and sc.build_candidate_view(result | {"reaction": 0.0}) is None


def test_what_a_stored_line_says_of_its_words_is_never_printed():
    view, reaction, guidance, reading = kind("year_lower")
    forged = copy.deepcopy(view) | {"head": "<script>x</script>", "tail": "קנייה", "text": "אחר", "lead": "אחר", "join": "!"}
    assert sc.clean_candidate_view(forged, reaction, guidance, reading) == view
    for name in ("undecided", "no_sign", "stage"):
        other, shown_reaction, shown_guidance, shown_reading = kind(name)
        again = sc.clean_candidate_view(copy.deepcopy(other) | {"head": "המניה", "tail": " ירדה"}, shown_reaction, shown_guidance,
                                        shown_reading)
        assert again["head"] is None and again["tail"] is None and again == other


def test_only_the_line_of_the_year_points_at_the_conclusions():
    assert all(view["head"] is None for view in (fall(), fall(guidance_of(), UP), rise(), rise(guidance_of(), UP)))
    for name in KINDS:
        view = kind(name)[0]
        assert (view["head"] is not None) == (view["reason"] == sc.GUIDANCE_YEAR_LOWER), name
        assert (view["tail"] is None) == (view["head"] is None), name
        assert view["head"] is None or view["head"] + view["tail"] == view["text"], name


def test_results_that_were_only_announced_are_called_results_in_the_line_of_the_year():
    newer, first = reaction_of(filing={"filing_date": "2026-11-20"}), {"comparisons": [{"basis": "announced"}]}
    view = view_of(None, reaction=newer, reading=first, announced={"comparison": comparison()},
                   guidance=with_year(NOT_GIVEN, DOWN))
    assert view["reason"] == sc.GUIDANCE_YEAR_LOWER and view["lead"] == "התוצאות לא חלשות, אבל הצפי השנתי נמוך"
    assert view["head"] == "המניה ירדה 12.0% ביום התגובה. התוצאות עצמן לא חלשות"
    assert "הצפי השנתי הנמוך הוא סימן לשורט, והתוצאות לא תומכות בו." in view["text"] and "הדוח" not in view["text"]


def test_beside_a_year_the_title_names_the_guidance_it_speaks_of():
    # the owner: "when there are both, put both and write which is which"
    assert fall(guidance_of())["lead"] == "לא נמצאה סיבה לירידה בדוח או בצפי"
    for year in (UP, FLAT, HAIR_DOWN, RANGE_AROUND, FLOOR_UP):
        assert fall(guidance_of(), year)["lead"] == "לא נמצאה סיבה לירידה בדוח או בצפי לרבעון הבא"
    # a floor that says nothing of the year leaves the title as it was
    assert fall(guidance_of(), FLOOR_DOWN)["lead"] == "לא נמצאה סיבה לירידה בדוח או בצפי"


def test_the_line_of_the_year_never_makes_a_candidate():
    assert sc.GUIDANCE_YEAR_LOWER in sc.REASONS[sc.UNDECIDED]
    assert all(sc.GUIDANCE_YEAR_LOWER not in reasons for status, reasons in sc.REASONS.items() if status != sc.UNDECIDED)
    # however deep the fall of the year, and whatever the market and the news
    for year in (DOWN, year_shown(1.6)):
        for market, news in ((None, None), (sc.WEAK, sc.NO_NEWS), (sc.BULL, sc.HAS_NEWS)):
            out = candidate(comparison(), guidance=with_year(NOT_GIVEN, year), market=market, news=news)
            assert (out["status"], out["reason"]) == (sc.UNDECIDED, sc.GUIDANCE_YEAR_LOWER)


def test_every_reason_the_report_and_the_quarter_give_comes_before_the_year():
    year = {"year": DOWN}
    # a weak report, a guidance for the quarter that breaks the growth, expenses that rose, a quarter under the reported one
    assert candidate(comparison(start=6, end=5), guidance=NOT_GIVEN | year)["reason"] == sc.STAGE_DROP
    assert candidate(comparison(), guidance=guidance_of(change=-9.21, breaks=True) | year)["reason"] == sc.GUIDANCE_FALL
    assert candidate(comparison(efficiency=(0.7, 0.9)), guidance=NOT_GIVEN | year)["reason"] == sc.EXPENSES_ROSE
    lower = candidate(comparison(start=5, end=6, growth=5.0), guidance=guidance_of(change=-9.0, growth=5.0) | year)
    assert lower["reason"] == sc.GUIDANCE_LOWER


VARIANTS = {"up": UP, "down": DOWN, "hair": HAIR_DOWN, "flat": FLAT, "floor_up": FLOOR_UP, "floor_down": FLOOR_DOWN,
            "over": RANGE_AROUND, "rounded": ROUNDED_AROUND, "range_down": RANGE_DOWN}
WITHOUT_A_YEAR = sorted(name for name, (_, guidance, _) in KINDS.items() if guidance and "year" not in guidance)


@pytest.mark.parametrize("name", WITHOUT_A_YEAR)
@pytest.mark.parametrize("variant", sorted(VARIANTS))
def test_the_year_changes_no_classification_but_the_two_that_were_agreed(name, variant):
    c, guidance, reaction = KINDS[name]
    choice = dict(market=MARKET_OF_KIND.get(name), news=NEWS_OF_KIND.get(name))
    before = candidate(c, reaction=reaction, guidance=guidance, **choice)
    after = candidate(c, reaction=reaction, guidance=with_year(guidance, VARIANTS[variant]), **choice)
    points_down = variant in ("down", "hair", "floor_down", "over", "rounded", "range_down")
    if before["reason"] == sc.NO_SIGN and points_down:
        assert after is None                                            # the page stays silent
    elif before["reason"] == sc.NONE_FOUND and variant in ("down", "range_down"):
        assert (after["status"], after["reason"]) == (sc.UNDECIDED, sc.GUIDANCE_YEAR_LOWER)      # undecided, as it was
    else:
        assert (after["status"], after["reason"]) == (before["status"], before["reason"])
        if before["reason"] not in (sc.NO_SIGN, sc.NONE_FOUND):
            assert after == before                                      # not a word of it changes


@pytest.mark.parametrize("name", WITHOUT_A_YEAR)
def test_the_year_is_said_only_in_the_lines_that_speak_of_the_guidance(name):
    c, guidance, reaction = KINDS[name]
    view = view_of(c, guidance=with_year(guidance, UP), reaction=reaction, market=MARKET_OF_KIND.get(name), news=NEWS_OF_KIND.get(name))
    assert ("הצפי השנתי" in view["text"]) == (view["reason"] in (sc.NO_SIGN, sc.NONE_FOUND))
    assert "הצפי השנתי" not in view["lead"] + view["title"] + (view["note"] or "")


@pytest.mark.parametrize("annual", [
    HOSTILE, 7, [UP], {}, {"change": {"change": "18.9%", "direction": "up"}},                       # no amounts beside it
    UP | {"change": None}, UP | {"change": {"change": HOSTILE, "direction": "up"}}, UP | {"change": {"change": "18.9%", "direction": HOSTILE}},
    UP | {"change": {"change": "18.9", "direction": "up"}}, UP | {"low": HOSTILE}, UP | {"low": "0"}, UP | {"low": 4.2},
    UP | {"previous": None}, UP | {"previous": {"revenue": HOSTILE}}, UP | {"previous": {"revenue": "0"}},
])
def test_what_is_not_a_year_as_the_block_shows_it_is_not_said(annual):
    for reaction in (RISE, reaction_of()):
        out = candidate(comparison(), reaction=reaction, guidance=NOT_GIVEN, shown={"status": "none", "annual": annual})
        view = sc.build_candidate_view(out)
        assert out["annual"] is None and "הצפי השנתי" not in view["text"] and HOSTILE not in str(view)


def test_the_view_holds_only_the_change_of_the_year_as_the_block_writes_it():
    assert rise(year=UP)["annual"] == {"change": "18.9%", "direction": "up", "floor": False, "around": False}
    assert fall(year=FLOOR_UP)["annual"] == {"change": "70.0%", "direction": "up", "floor": True, "around": False}
    assert fall(year=RANGE_AROUND)["annual"] == {"change": RANGE_AROUND["change"]["change"], "direction": "up", "floor": False, "around": True}
    # a range is never a floor, whatever the block says
    assert fall(year=RANGE_UP | {"floor": True})["annual"]["floor"] is False


@pytest.mark.parametrize("result", [
    {"reason": sc.GUIDANCE_YEAR_LOWER}, {"reason": sc.GUIDANCE_YEAR_LOWER, "annual": {"change": "18.9%", "direction": "up", "floor": False}},
    {"reason": sc.GUIDANCE_YEAR_LOWER, "annual": {"change": "3.1%", "direction": "down", "floor": True}},
    {"reason": sc.GUIDANCE_YEAR_LOWER, "annual": {"change": "0.04%", "direction": "down", "floor": False}},
    {"reason": sc.GUIDANCE_YEAR_LOWER, "annual": {"change": HOSTILE, "direction": "down", "floor": False}},
    {"reason": sc.NONE_FOUND, "annual": {"change": "3.1%", "direction": "down", "floor": False}},      # that year has its own line
])
def test_a_result_whose_year_does_not_fit_its_reason_is_no_line(result):
    whole = {"status": sc.UNDECIDED, "basis": "quarter", "reaction": -0.12, "before": {}, "guidance": sc.NOT_GIVEN} | result
    assert sc.build_candidate_view(whole) is None


def test_what_the_result_says_of_the_quarter_is_taken_only_as_yes_or_no():
    whole = {"status": sc.UNDECIDED, "reason": sc.GUIDANCE_YEAR_LOWER, "basis": "quarter", "reaction": -0.12, "before": {},
             "annual": {"change": "3.1%", "direction": "down", "floor": False}}
    for state, holds, kept in ((sc.READ, True, True), (sc.READ, HOSTILE, False), (sc.READ, 1, False), (sc.NOT_GIVEN, True, False),
                               (HOSTILE, True, False)):
        view = sc.build_candidate_view(whole | {"guidance": state, "quarter_holds": holds})
        assert view["quarter_holds"] is kept and HOSTILE not in str(view)
        assert ("הצפי לרבעון הבא לא נמוך" in view["text"]) == kept


def test_a_result_that_says_not_a_candidate_beside_a_year_that_fell_is_no_line():
    out = candidate(comparison(), reaction=RISE, guidance=NOT_GIVEN)
    assert sc.build_candidate_view(out) is not None
    assert sc.build_candidate_view(out | {"annual": {"change": "3.1%", "direction": "down", "floor": False}}) is None
    assert sc.build_candidate_view(out | {"annual": {"change": "1.2%", "direction": "up", "floor": False, "around": True}}) is None


# ---------- the words ----------

def test_every_line_with_a_year_keeps_the_rules_of_the_page():
    views = [fall(g, y) for g in (NOT_GIVEN, guidance_of(), {"status": "unclear"}) for y in (*VARIANTS.values(), HAIR_UP, FLOOR_FLAT)]
    views += [rise(g, y) for g in (NOT_GIVEN, guidance_of()) for y in (UP, HAIR_UP, FLAT, FLOOR_UP, FLOOR_FLAT, RANGE_UP)]
    assert {v["reason"] for v in views} == {sc.NONE_FOUND, sc.GUIDANCE_YEAR_LOWER, sc.NO_SIGN}
    for view in views:
        said = " ".join(str(view[key]) for key in ("title", "lead", "text", "note") if view[key])
        assert not any(word in said for word in FORBIDDEN_WORDS) and "None" not in said and "  " not in said
        assert "—" not in said and "–" not in said and "להיכנס" not in said
        assert not view["lead"].endswith(".") and not view["title"].endswith(".") and view["text"].endswith(".")
        assert said.count("אי אפשר להכריע") + said.count("לא מועמדת לשורט") == 1          # the verdict is said once
        assert "סוג 1" not in said and "סוג 2" not in said                                # the year never classifies


def test_the_year_is_always_named_as_the_year():
    # the owner: "it is important to write in the card that this is annual guidance, so that people can tell"
    for view in (fall(year=UP), fall(guidance_of(), UP), rise(year=UP), rise(guidance_of(), UP), fall(year=DOWN)):
        year_sentence = next(part for part in sentences(view["text"]) if "השנה הקודמת" in part)
        assert "הצפי השנתי של החברה" in year_sentence and "לרבעון הבא" not in year_sentence


# ---------- the last check: the line against the blocks beside it (and a line read back from a saved analysis) ----------

YEAR_KINDS = ("undecided_year", "undecided_year_floor", "undecided_year_around", "year_lower", "year_lower_read", "no_sign_year",
              "no_sign_both")


@pytest.mark.parametrize("name", YEAR_KINDS)
def test_the_year_in_a_stored_line_is_never_printed_it_is_read_from_the_block_beside_it(name):
    view, reaction, guidance, reading = kind(name)
    stored = copy.deepcopy(view) | {"annual": {"change": "99.9%", "direction": "up", "floor": False}, "text": HOSTILE}
    assert sc.clean_candidate_view(stored, reaction, guidance, reading) == view
    assert sc.clean_candidate_view(copy.deepcopy(view) | {"annual": HOSTILE}, reaction, guidance, reading) == view
    assert sc.clean_candidate_view({k: v for k, v in view.items() if k != "annual"}, reaction, guidance, reading) == view


@pytest.mark.parametrize("name", ["undecided_year", "undecided_year_floor", "undecided_year_around", "no_sign_year", "no_sign_both"])
def test_a_line_whose_year_left_the_block_is_written_without_it(name):
    view, reaction, guidance, reading = kind(name)
    bare = {key: value for key, value in guidance.items() if key != "annual"}
    again = sc.clean_candidate_view(copy.deepcopy(view), reaction, bare, reading)
    assert again["annual"] is None and "הצפי השנתי" not in again["text"] and again["reason"] == view["reason"]
    assert "לרבעון הבא" not in again["lead"] or again["guidance"] != sc.READ              # and the title is the one it was
    assert again["text"] == view["text"].replace(next(f" {part}" for part in sentences(view["text"]) if "הצפי השנתי" in part), "")


@pytest.mark.parametrize("name", ["year_lower", "year_lower_read"])
@pytest.mark.parametrize("year", [None, UP, FLAT, HAIR_DOWN, FLOOR_DOWN, RANGE_AROUND, HOSTILE])
def test_the_line_of_the_year_needs_such_a_year_beside_it(name, year):
    view, reaction, guidance, reading = kind(name)
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance | {"annual": year}, reading) is None


@pytest.mark.parametrize("name", ["undecided", "no_guidance", "undecided_year"])
def test_no_reason_was_found_is_not_said_beside_a_year_under_the_year_before(name):
    view, reaction, guidance, reading = kind(name)
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance | {"annual": DOWN}, reading) is None
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance | {"annual": HAIR_DOWN}, reading) is not None


@pytest.mark.parametrize("name", ["no_sign", "no_sign_flat", "no_sign_year", "no_sign_both"])
@pytest.mark.parametrize("year", [DOWN, HAIR_DOWN, FLOOR_DOWN, RANGE_DOWN, *AROUND])
def test_not_a_candidate_is_dropped_beside_a_year_that_points_down(name, year):
    view, reaction, guidance, reading = kind(name)
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance | {"annual": year}, reading) is None


def test_the_line_of_the_year_says_what_became_of_the_quarter_as_the_block_shows_it():
    view, reaction, guidance, reading = kind("year_lower")
    assert view["guidance"] == sc.NOT_GIVEN and guidance["status"] == "none"
    # the stored line says "none was found", and the block beside it says something else
    for beside in ({"status": "unchecked"}, shown_of(guidance_of())):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, beside | {"annual": DOWN}, reading) is None
    # and a quarter that points down by a change the rules count has its own line
    read, read_reaction, read_guidance, read_reading = kind("year_lower_read")
    assert read["quarter_holds"] is True and "הצפי לרבעון הבא לא נמוך מההכנסות של הרבעון שדווח." in read["text"]
    falling = read_guidance | {"change": {"change": "9.0%", "direction": "down"}}
    assert sc.clean_candidate_view(copy.deepcopy(read), read_reaction, falling, read_reading) is None
    # one that is not known to hold (a floor under the reported quarter) is not said to hold, whatever the stored line says
    floor = read_guidance | {"change": {"change": "9.0%", "direction": "down"}, "floor": True}
    again = sc.clean_candidate_view(copy.deepcopy(read), read_reaction, floor, read_reading)
    assert again["quarter_holds"] is False and "לרבעון הבא" not in again["text"]
    assert sc.clean_candidate_view(copy.deepcopy(again) | {"quarter_holds": True}, read_reaction, floor, read_reading) == again


def test_the_year_as_a_saved_block_gives_it_reads_the_same():
    # the block of a saved analysis goes through `clean_guidance_view` first: what it keeps of the year is what the line reads
    shown = {"status": "none", "source": {"date": "25.08.2026", "url": None, "quote": None},
             "annual": {"low": "380", "high": "400", "middle": "390", "unit_he": "מיליארד דולר", "floor": False,
                        "previous": {"revenue": "216", "end": "25.01.2026"}, "change": {"change": "80.6%", "direction": "up", "arrow": "▲"},
                        "quote": None, "url": None}}
    kept = clean_guidance_view(copy.deepcopy(shown))
    assert kept is not None and kept["annual"]["change"]["change"] == "80.6%"
    out = candidate(comparison(), reaction=RISE, guidance=NOT_GIVEN, shown=kept)
    assert out["annual"] == {"change": "80.6%", "direction": "up", "floor": False, "around": False}


# ---------- the page ----------

def last_year(nvda_facts, billions=216.0):
    """The fixture with the full fiscal year before, written for these tests."""
    facts = copy.deepcopy(nvda_facts)
    facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        fact("0001045810-26-000021", "10-K", "FY", "2025-01-27", "2026-01-25", billions * B, "2026-02-25"))
    return facts


QUARTER_HIGHER = "For the third quarter of fiscal 2027, revenue is expected to be $107.8 billion to $112.2 billion."
BOTH_HIGHER = nvda_release(QUARTER_HIGHER, NVDA_YEAR)
YEAR_SAID = f"הצפי השנתי של החברה גבוה ב-80.6% {YEAR_BEFORE}."


def test_the_card_names_the_year_when_no_guidance_for_the_quarter_was_found(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    html = rising_page(nvda_submissions, last_year(nvda_facts), nvda_announced, document=YEAR_ONLY)
    shown = cross(html)
    assert 'data-status="not_candidate" data-reason="no_sign"' in shown
    assert plain(shown).endswith(f"וההכנסות גדלו מול הרבעון המקביל אשתקד. לא נמצא צפי לרבעון הבא. {YEAR_SAID}")
    # the number is the one the guidance block shows
    assert "80.6%" in plain(block(html)) and "צפי שנתי" in block(html)
    assert not any(word in html for word in (*FORBIDDEN_WORDS, *LEAKS)) and "<script" not in html and "style=" not in shown
    assert "—" not in shown and "–" not in shown


def test_the_card_names_both_when_both_were_given(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    shown = cross(rising_page(nvda_submissions, last_year(nvda_facts), nvda_announced, document=BOTH_HIGHER))
    assert 'data-reason="no_sign"' in shown
    assert plain(shown).endswith(f"הצפי לרבעון הבא לא נמוך מההכנסות של הרבעון שדווח. {YEAR_SAID}")


def test_without_a_year_the_card_is_the_one_it_was(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    # no year before in the filings: the year is not shown in the block, and the card does not name it
    shown = cross(rising_page(nvda_submissions, nvda_facts, nvda_announced, document=BOTH_HIGHER))
    assert plain(shown).endswith("הצפי לרבעון הבא לא נמוך מההכנסות של הרבעון שדווח.") and "הצפי השנתי" not in shown
    assert shown == cross(rising_page(nvda_submissions, nvda_facts, nvda_announced, document=HIGHER))


def test_a_year_under_the_year_before_leaves_the_page_without_not_a_candidate(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    for document in (YEAR_ONLY, BOTH_HIGHER):
        html = rising_page(nvda_submissions, last_year(nvda_facts, 450.0), nvda_announced, document=document)
        assert cross(html) is None and "המניה עלתה" in html
        assert 'data-line="year_before"' in block(html) and "13.3%" in plain(block(html))       # the block still shows the year


def test_after_a_fall_the_year_is_said_beside_no_reason_was_found(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    shown = cross(rising_page(nvda_submissions, last_year(nvda_facts), nvda_announced, document=YEAR_ONLY, close=180.0))
    assert 'data-status="undecided" data-reason="none_found"' in shown
    assert "ולא נמצא צפי לרבעון הבא: <mark>אי אפשר להכריע לשורט</mark>" in shown
    assert f"המניה ירדה 10.0% אחרי דוח שנראה חזק. {YEAR_SAID}" in plain(shown)


def test_after_a_fall_a_year_under_the_year_before_has_its_own_line(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    html = rising_page(nvda_submissions, last_year(nvda_facts, 450.0), nvda_announced, document=YEAR_ONLY, close=180.0)
    shown = cross(html)
    assert 'data-status="undecided" data-reason="guidance_year_lower"' in shown
    assert '<p class="say-lead">הדוח לא חלש, אבל הצפי השנתי נמוך: <mark>אי אפשר להכריע לשורט</mark></p>' in shown
    # what "not weak" rests on is one click away, on the same page
    assert '<p class="cross-text">המניה ירדה 10.0% ביום התגובה. הדוח עצמו לא חלש (<a href="#conclusions">למסקנות</a>), אבל ' in shown
    assert 'id="conclusions"' in html
    text = plain(shown).replace("( ", "(").replace(" )", ")")
    assert (f"המניה ירדה 10.0% ביום התגובה. הדוח עצמו לא חלש (למסקנות), אבל הצפי השנתי של החברה נמוך ב-13.3% {YEAR_BEFORE}."
            " לא נמצא צפי לרבעון הבא. הצפי השנתי הנמוך הוא סימן לשורט, והדוח לא תומך בו."
            " עם צפי שנתי כזה היא גם לא מעניינת ללונג. ") in text
    assert "שנראה חזק" not in text
    assert "לא נמצאה סיבה" not in text and "לחדשות על החברה" in text and 'class="market' not in shown and "run-news" not in shown
    assert not any(word in html for word in (*FORBIDDEN_WORDS, *LEAKS)) and "—" not in shown and "–" not in shown


@pytest.mark.parametrize("billions, close, reason", [(216.0, 230.0, sc.NO_SIGN), (216.0, 180.0, sc.NONE_FOUND),
                                                     (450.0, 180.0, sc.GUIDANCE_YEAR_LOWER)])
def test_a_saved_page_shows_the_card_with_the_year_as_it_was_seen(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                                  monkeypatch, billions, close, reason):
    import tests.test_guidance_page as guidance_page
    monkeypatch.setattr(guidance_page, "Tiingo", lambda *args, **kwargs: Tiingo(bars(reaction_close=close)))
    http, stub = signed_in(nvda_submissions, last_year(nvda_facts, billions), nvda_announced, document=YEAR_ONLY)
    seen = cross(text_of(http.get("/summary/NVDA")))
    assert f'data-reason="{reason}"' in seen and "הצפי השנתי של החברה" in seen
    assert stub.rows[0]["snapshot"]["c"]["reason"] == reason
    assert cross(main_of(text_of(saved_page(http, stub)))) == seen
    # nothing stored in the line is printed: the year is read again from the stored block beside it
    stub.rows[0]["snapshot"]["c"].update(text=HOSTILE, lead=HOSTILE, annual={"change": HOSTILE, "direction": "up", "floor": False})
    assert cross(main_of(text_of(saved_page(http, stub)))) == seen
    # and when that block no longer shows a year, the card does not name one
    del stub.rows[0]["snapshot"]["g"]["annual"]
    again = cross(main_of(text_of(saved_page(http, stub))))
    if reason == sc.GUIDANCE_YEAR_LOWER:
        assert again is None
    else:
        assert again is not None and "הצפי השנתי" not in again and f'data-reason="{reason}"' in again


def test_a_saved_page_without_its_conclusions_does_not_link_to_them(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                                    monkeypatch):
    import tests.test_guidance_page as guidance_page
    monkeypatch.setattr(guidance_page, "Tiingo", lambda *args, **kwargs: Tiingo(bars(reaction_close=180.0)))
    http, stub = signed_in(nvda_submissions, last_year(nvda_facts, 450.0), nvda_announced, document=YEAR_ONLY)
    seen = cross(text_of(http.get("/summary/NVDA")))
    assert 'href="#conclusions"' in seen
    # what a stored line says of its own words changes nothing on the page
    stub.rows[0]["snapshot"]["c"] |= {"head": "<b>x</b>", "tail": "<script>x</script>", "text": "אחר"}
    assert cross(main_of(text_of(saved_page(http, stub)))) == seen
    for missing in (None, {}, "x", []):
        stub.rows[0]["snapshot"]["k"] = missing
        page = main_of(text_of(saved_page(http, stub)))
        shown = cross(page)
        assert 'id="conclusions"' not in page and 'href="#conclusions"' not in shown and "למסקנות" not in shown
        assert plain(shown) == plain(seen).replace(" ( למסקנות )", "")


def test_a_low_end_under_the_year_before_by_less_than_the_page_rounds_to_still_silences(nvda_submissions, nvda_facts, nvda_announced,
                                                                                         frozen_today):  # noqa: F811
    # 380 to 400 against 380.004: written coarsely the two would read "380" and "380", and the card would not know
    html = rising_page(nvda_submissions, last_year(nvda_facts, 380.004), nvda_announced, document=YEAR_ONLY)
    assert cross(html) is None and "380.004 מיליארד דולר" in plain(block(html))
    falling = cross(rising_page(nvda_submissions, last_year(nvda_facts, 380.004), nvda_announced, document=YEAR_ONLY, close=180.0))
    assert 'data-reason="none_found"' in falling and AROUND_HE in plain(falling)


def test_a_stored_fall_written_as_if_it_were_too_small_to_count_is_not_shown():
    # two decimals are written only for a change too small for one: "13.33%" is not a change the page writes
    block = {"status": "none", "source": {"date": "25.08.2026", "url": None, "quote": None}}
    forged = DOWN | {"previous": {"revenue": "4.5", "end": "31.12.2025"}, "change": {"change": "13.33%", "direction": "down", "arrow": "▼"}}
    assert clean_guidance_view(copy.deepcopy(block | {"annual": forged})).get("annual") is None
    honest = DOWN | {"previous": {"revenue": "4.5", "end": "31.12.2025"}, "change": {"change": "13.3%", "direction": "down", "arrow": "▼"}}
    assert clean_guidance_view(copy.deepcopy(block | {"annual": honest}))["annual"]["change"]["change"] == "13.3%"
    assert clean_guidance_view(copy.deepcopy(block | {"annual": HAIR_DOWN}))["annual"] == HAIR_DOWN


def test_a_stored_year_turned_down_by_hand_drops_not_a_candidate(nvda_submissions, nvda_facts, nvda_announced, frozen_today, monkeypatch):  # noqa: F811
    import tests.test_guidance_page as guidance_page
    monkeypatch.setattr(guidance_page, "Tiingo", lambda *args, **kwargs: Tiingo(bars(reaction_close=230.0)))
    http, stub = signed_in(nvda_submissions, last_year(nvda_facts), nvda_announced, document=YEAR_ONLY)
    assert 'data-reason="no_sign"' in cross(text_of(http.get("/summary/NVDA")))
    # a year of 380 to 400 against 450, written as the page would write it: 13.3% down
    stub.rows[0]["snapshot"]["g"]["annual"].update(previous={"revenue": "450", "end": "25.01.2026"},
                                                   change={"change": "13.3%", "direction": "down", "arrow": "▼"})
    assert cross(main_of(text_of(saved_page(http, stub)))) is None
