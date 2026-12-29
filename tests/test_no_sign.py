"""Lesson 18, case 6, as the owner decided on 25.12.2026: when nothing bad happened to the share on the report and the
report is not weak, the card says "not a short candidate" and names what it rests on, instead of staying silent.

The rule, on small hand-made comparisons: when it is said and when the page still stays silent. The sentences. The line
read back from a saved page, where everything it rests on has to stand on the page beside it. And the page itself.
"""
import copy
import itertools

import pytest

from backend import short_candidate as sc
from backend.app import create_app
from backend.sec_client import SecClient
from tests.conftest import TEST_UA
from tests.test_accounts import main_of, saved_page
from tests.test_guidance_page import AROUND, HIGHER, LOWER, signed_in, site
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, text_of
from tests.test_reaction_page import Finnhub, Tiingo, bars, frozen_today  # noqa: F401
from tests.test_short_candidate import (HOSTILE, NEAR, NOT_GIVEN, candidate, comparison, cross, found, guidance_of, kind, plain,
                                        reaction_of, reading_of, run_of, shown_of, view_of)

RISE = reaction_of(change=0.07)
TITLE = "לא מועמדת לשורט"


def no_sign(c=None, reaction=RISE, **kwargs):
    return candidate(comparison() if c is None else c, reaction=reaction, **kwargs)


# ---------- when it is said ----------

@pytest.mark.parametrize("change, direction", [(0.07, "up"), (0.0004, "up"), (2.5, "up"), (0.0, "flat"), (0.00001, "flat"), (-0.00001, "flat")])
def test_a_report_that_is_not_weak_and_a_share_that_did_not_fall_is_not_a_candidate(change, direction):
    out = no_sign(reaction=reaction_of(change=change))
    assert (out["status"], out["reason"]) == (sc.NOT_A_CANDIDATE, sc.NO_SIGN)
    assert (out["from"], out["to"], out["revenue"], out["guidance"]) == (6, 7, "up", sc.NOT_CHECKED)
    assert sc.build_candidate_view(out)["reaction"]["direction"] == direction


@pytest.mark.parametrize("start, end", [(7, 7), (3, 4), (1, 4), (2, 7), (4, 5), (5, 6), (5, 7), (6, 7)])
def test_it_is_said_of_a_company_that_climbed_past_the_start_of_the_road_or_stands_at_the_top(start, end):
    out = no_sign(comparison(start=start, end=end))
    assert (out["reason"], out["from"], out["to"]) == (sc.NO_SIGN, start, end)


@pytest.mark.parametrize("stage", [4, 5, 6])
def test_a_company_that_stands_at_a_stage_under_the_top_is_left_to_the_method(stage):
    # of it the page writes "may be looked at for a short": this line would speak against it
    for marks in ({}, {"returned": True}, {"fell_back": True}):
        c = comparison(start=stage, end=stage)
        c["stage"].update(marks)
        assert no_sign(c) is None and no_sign(c, reaction=reaction_of(change=0.0), guidance=NOT_GIVEN) is None


def test_a_company_that_went_down_during_the_year_and_came_back_to_the_top_says_nothing():
    c = comparison(start=7, end=7)
    c["stage"]["returned"] = True
    assert no_sign(c) is None
    c["stage"]["returned"] = False
    assert no_sign(c)["reason"] == sc.NO_SIGN


@pytest.mark.parametrize("floor", [None, 4, 6, 7])
def test_at_the_top_stage_the_company_did_not_go_down_wherever_it_came_from(floor):
    c = comparison(start=None, end=7)
    c["stage"]["from_at_least"] = floor
    out = no_sign(c)
    assert (out["reason"], out["from"], out["to"]) == (sc.NO_SIGN, None, 7)
    assert "החברה בשלב 7 במודל שבעת השלבים, וההכנסות גדלו" in sc.build_candidate_view(out)["text"]


@pytest.mark.parametrize("growth, revenue", [(30.0, "up"), (0.06, "up"), (0.04, "flat"), (0.0, "flat"), (-0.04, "flat")])
def test_revenue_that_did_not_fall_is_written_as_growth_or_as_no_change(growth, revenue):
    assert no_sign(comparison(growth=growth))["revenue"] == revenue


@pytest.mark.parametrize("guidance, state", [
    (None, sc.NOT_CHECKED), ({"status": "unclear"}, sc.NOT_CHECKED), (NOT_GIVEN, sc.NOT_GIVEN),
    (guidance_of(), sc.READ), (guidance_of(change=0.0), sc.READ), (guidance_of(change=0.04), sc.READ),
    (guidance_of(change=31.4, floor=True), sc.READ), (guidance_of(change=31.4, year_ago=None), sc.READ),
    (guidance_of(change=2.0, low=0.0, top=4.0), sc.READ), (guidance_of(change=5.0, year_ago=0.0), sc.READ),
])
def test_the_guidance_is_written_as_what_became_of_it(guidance, state):
    assert no_sign(guidance=guidance)["guidance"] == state


@pytest.mark.parametrize("market", [None, *sc.MARKETS, "x"])
@pytest.mark.parametrize("news", [None, *sc.NEWS_CHOICES, "x"])
def test_neither_the_market_nor_the_news_has_a_part_in_it(market, news):
    for reaction in (RISE, run_of(rise=0.5), run_of(rise=3.0), run_of(rise=3.0, change=0.0)):
        out = no_sign(reaction=reaction, market=market, news=news)
        assert (out["status"], out["reason"]) == (sc.NOT_A_CANDIDATE, sc.NO_SIGN)
        assert not {"asks_market", "market", "asks_news", "news", "run", "weak", "stage"} & set(out)


# ---------- when the page stays silent, or says something else ----------

@pytest.mark.parametrize("change", [-0.12, -0.0004, -0.9])
def test_after_a_fall_the_cross_check_speaks_and_this_line_does_not(change):
    out = no_sign(reaction=reaction_of(change=change))
    assert out is not None and out["reason"] != sc.NO_SIGN and out["status"] != sc.NOT_A_CANDIDATE


@pytest.mark.parametrize("c", [
    comparison(start=6, end=5),                                 # down a stage
    comparison(start=7, end=4, growth=12.0),
    comparison(start=6, end=6, growth=-4.26),                   # revenue fell
    comparison(start=7, end=7, growth=-0.06),
    comparison(start=4, end=4, net=(20.0, -5.0)),               # from a net profit to a net loss
    comparison(start=5, end=6, net=(0.04, -0.04)),
])
def test_a_weak_report_is_never_called_not_weak(c):
    for reaction in (RISE, reaction_of(change=0.0)):
        for guidance in (None, NOT_GIVEN, guidance_of(change=-3.0)):
            out = no_sign(c, reaction=reaction, guidance=guidance)
            assert out is None or out["reason"] != sc.NO_SIGN


@pytest.mark.parametrize("c", [
    comparison(start=None, end=6), comparison(start=None, end=4),      # the stage a year ago is not known: it may have been higher
    comparison(start=6, end=None), comparison(start=None, end=None), comparison(start=False, end=7), comparison(start="", end=7),
    comparison(start=True, end=7), comparison(start=6.0, end=7), comparison(start=0, end=4), comparison(start=6, end=8),
    comparison(growth=None), comparison(growth=float("nan")),          # where the revenue went is not known
    comparison(net=(None, 150.0)), comparison(net=(100.0, None)), comparison(net=(None, None)),
    comparison(net=(float("nan"), 150.0)),
])
def test_a_sign_that_could_not_be_checked_is_not_a_sign_that_is_absent(c):
    assert no_sign(c) is None and no_sign(c, reaction=reaction_of(change=0.0), guidance=NOT_GIVEN) is None


def test_a_report_without_its_net_income_values_says_nothing():
    c = comparison()
    del c["values"]
    assert no_sign(c) is None


@pytest.mark.parametrize("start, end", [(1, 1), (1, 2), (1, 3), (2, 2), (2, 3), (3, 3)])
def test_at_the_start_of_the_road_the_page_stays_silent(start, end):
    # the value rests on expectations there, and the method does not say such a company is not a candidate
    c = comparison(start=start, end=end, growth=40.0, net=(-10.0, -40.0), efficiency=(1.2, 1.9))
    for market in (None, *sc.MARKETS):
        assert no_sign(c, market=market) is None and no_sign(c, guidance=NOT_GIVEN, market=market) is None


@pytest.mark.parametrize("guidance", [
    guidance_of(change=-9.0, breaks=True),                              # breaks the growth assumption
    guidance_of(change=4.0, slows=True, year_ago=6.3, growth=36.2),     # drops a growth company under double-digit growth
    guidance_of(**NEAR),                                                # a range around the reported quarter
    guidance_of(change=-9.0, growth=5.0), guidance_of(change=-0.06, growth=5.0),       # under the reported quarter
    guidance_of(change=-5.0, floor=True),                               # a floor under it
    guidance_of(change=-0.04), guidance_of(change=-0.001),              # a fall the block writes with two decimals is a fall
    guidance_of(change=0.5, low=-3.0, top=4.0),                         # a range whose low end is under the quarter
    guidance_of(change=5.0, growth=5.0, year_ago=-12.0),                # above the quarter, under the same quarter a year ago
    guidance_of(change=5.0, growth=5.0, year_ago=-0.04), guidance_of(change=31.4, floor=True, year_ago=-12.0),
])
def test_a_guidance_that_points_down_is_a_sign_of_its_own_and_nothing_is_said(guidance):
    for c in (comparison(), comparison(growth=5.0), comparison(start=7, end=7)):
        assert no_sign(c, guidance=guidance) is None and no_sign(c, reaction=reaction_of(change=0.0), guidance=guidance) is None


@pytest.mark.parametrize("reaction", [
    None, {}, {"status": "waiting"}, {"status": "late"}, {"status": "no_prices"}, reaction_of(change=None),
    reaction_of(change=float("nan")), reaction_of(change="0.07"), reaction_of(change=0.07, status="disputed"),
])
def test_without_a_reaction_number_nothing_is_said(reaction):
    assert candidate(comparison(), reaction=reaction) is None


def test_a_reaction_to_other_results_than_the_page_reads_says_nothing():
    # the reaction was measured on results newer than the report the comparison is about
    newer = reaction_of(change=0.07, filing={"filing_date": "2026-11-20", "accession": "0001045810-26-000999"})
    assert no_sign(reaction=newer) is None


@pytest.mark.parametrize("other, said_of_it", [
    ((6, 6), False), ((5, 5), False), ((7, 6), False), ((6, 4), False),       # another period stands under the top, or went down
    ((7, 7), True), ((5, 6), True), ((None, 6), True), ((6, None), True), (None, True),
])
def test_another_comparison_on_the_page_that_stands_or_falls_keeps_the_card_silent(other, said_of_it):
    # the page writes a verdict under every comparison it shows: "may be looked at for a short" beside this line
    c = comparison(start=5, end=6)
    reading = reading_of(c)
    second = {"basis": "year_to_date"} if other is None else {"basis": "year_to_date", "stage": {"from": other[0], "to": other[1]}}
    reading["comparisons"].append(second)
    assert (candidate(c, reaction=RISE, reading=reading) is not None) == said_of_it
    view = view_of(c, reaction=RISE, reading=reading_of(c))
    size, direction = sc.format_move(0.07)
    shown = {"status": "ok", "change": size, "direction": direction,
             "before": [{"key": w["key"], **dict(zip(("change", "direction"), sc.format_move(w["change"])))} for w in RISE["before"]]}
    assert (sc.clean_candidate_view(copy.deepcopy(view), shown, None, reading) is not None) == said_of_it
    for odd in (HOSTILE, None, 7, [HOSTILE], {"stage": HOSTILE}, {"stage": {"from": HOSTILE, "to": [1]}}):
        again = reading_of(c)
        again["comparisons"].append(odd)
        assert sc.clean_candidate_view(copy.deepcopy(view), shown, None, again) is not None


def test_under_announced_results_the_comparisons_of_the_older_report_are_not_weighed():
    # Aehr, 15.7.2021: the announced quarter went up from stage 3 to 6, and the report before it stood still
    c = comparison(start=3, end=6)
    reading = reading_of(c, "announced")
    reading["comparisons"] += [{"basis": "quarter", "stage": {"from": 3, "to": 3}}, {"basis": "year_to_date", "stage": {"from": 4, "to": 3}}]
    newer = reaction_of(change=0.21, filing={"filing_date": "2026-11-20"})
    out = candidate(None, reaction=newer, reading=reading, announced={"comparison": c})
    assert (out["reason"], out["basis"], out["from"], out["to"]) == (sc.NO_SIGN, "announced", 3, 6)
    view = sc.build_candidate_view(out)
    shown = {"status": "ok", "change": "21.0%", "direction": "up",
             "before": [{"key": w["key"], **dict(zip(("change", "direction"), sc.format_move(w["change"])))} for w in newer["before"]]}
    assert sc.clean_candidate_view(copy.deepcopy(view), shown, None, reading) == view
    # but the announced comparison itself still has to allow the line
    reading["comparisons"][0]["stage"] = {"from": 6, "to": 6}
    assert sc.clean_candidate_view(copy.deepcopy(view), shown, None, reading) is None


def test_the_order_of_the_rules_is_kept():
    weak = comparison(start=6, end=6, growth=-13.2)
    # a weak report with a rise that its guidance explains keeps its own line, and one that it does not stays silent
    assert no_sign(weak, reaction=reaction_of(change=0.244), guidance=guidance_of(change=52.9))["reason"] == sc.GUIDANCE_EXPLAINS
    assert no_sign(weak, reaction=reaction_of(change=0.244), guidance=NOT_GIVEN) is None
    # a run after a weak report keeps its line as well
    assert candidate(weak, reaction=run_of(), guidance=NOT_GIVEN)["reason"] == sc.RUN


# ---------- the sentences ----------

def said(c=None, basis="quarter", **kwargs):
    reading = reading_of(comparison() if c is None else c, basis)
    return view_of(c, reaction=kwargs.pop("reaction", RISE), reading=reading, **kwargs)


def test_the_line_names_what_it_rests_on():
    view = said(guidance=guidance_of())
    assert (view["lead"], view["join"], view["title"], view["note"]) == ("הדוח לא חלש והמניה עלתה אחריו", ": ", TITLE, None)
    assert view["text"] == ("המניה עלתה 7.0% ביום התגובה. החברה עלתה משלב 6 לשלב 7 במודל שבעת השלבים, "
                            "וההכנסות גדלו מול הרבעון המקביל אשתקד. הצפי לרבעון הבא לא נמוך מההכנסות של הרבעון שדווח.")


def test_a_close_that_did_not_move_and_a_stage_that_was_kept():
    view = said(comparison(start=7, end=7, growth=0.0), reaction=reaction_of(change=0.0), guidance=NOT_GIVEN)
    assert view["lead"] == "הדוח לא חלש והמניה לא ירדה אחריו"
    assert view["text"] == ("המניה נסגרה בלי שינוי ביום התגובה. החברה נשארה בשלב 7 במודל שבעת השלבים, "
                            "וההכנסות כמעט לא השתנו מול הרבעון המקביל אשתקד. לא נמצא צפי לרבעון הבא.")


@pytest.mark.parametrize("basis, against", [("quarter", "מול הרבעון המקביל אשתקד"), ("year_to_date", "מול התקופה המקבילה אשתקד"),
                                            ("annual", "מול השנה הקודמת")])
def test_the_comparison_is_named_as_the_page_names_it(basis, against):
    view = said(basis=basis)
    assert view["text"].endswith(f"וההכנסות גדלו {against}. הצפי לרבעון הבא לא נבדק.") and view["lead"].startswith("הדוח לא חלש")


def test_results_that_were_announced_are_called_results():
    newer, first = reaction_of(change=0.07, filing={"filing_date": "2026-11-20"}), {"comparisons": [{"basis": "announced"}]}
    view = view_of(None, reaction=newer, reading=first, announced={"comparison": comparison()})
    assert (view["reason"], view["lead"]) == (sc.NO_SIGN, "התוצאות לא חלשות והמניה עלתה אחריהן")
    still = view_of(None, reaction=reaction_of(change=0.0, filing={"filing_date": "2026-11-20"}), reading=first,
                    announced={"comparison": comparison()})
    assert still["lead"] == "התוצאות לא חלשות והמניה לא ירדה אחריהן"


def test_every_line_keeps_the_rules_of_the_page():
    lines = 0
    for start, end, growth, change, guidance in itertools.product(
            (1, 3, 4, 6, 7), (4, 5, 7), (0.0, 0.04, 3.0, 250.0), (0.0, 0.0004, 0.07, 3.1),
            (None, NOT_GIVEN, guidance_of(), guidance_of(change=0.0), guidance_of(change=31.4, floor=True))):
        if end < start or start == end < 7:
            continue
        view = said(comparison(start=start, end=end, growth=growth), reaction=reaction_of(change=change), guidance=guidance)
        text = " ".join((view["lead"], view["title"], view["text"]))
        lines += 1
        assert view["title"] == TITLE and view["note"] is None and view["join"] == ": "
        assert not any(word in text for word in (*FORBIDDEN_WORDS, *LEAKS))
        assert "—" not in text and "–" not in text and "None" not in text and "  " not in text and "להיכנס" not in text
        assert not view["lead"].endswith(".") and view["text"].endswith(".") and text.count(TITLE) == 1
        assert "ירדה" not in view["text"] and "מצב השוק" not in text and "ברבעון הקודם המניה" not in text
        assert not {"asks_market", "asks_news", "market", "news", "stage", "weak", "run"} & set(view)
    assert lines == 10 * 4 * 4 * 5              # ten pairs: up a stage past the start of the road, or at the top


# ---------- a saved page ----------

def stored(name="no_sign"):
    view, reaction, guidance, reading = kind(name)
    return copy.deepcopy(view), reaction, guidance, reading


@pytest.mark.parametrize("name", ["no_sign", "no_sign_flat"])
def test_a_line_comes_back_from_storage_as_it_was_written(name):
    view, reaction, guidance, reading = stored(name)
    assert view["reason"] == sc.NO_SIGN and sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) == view


def test_every_line_the_rules_give_comes_back_as_it_was_written():
    lines = 0
    for start, end, growth, net, change, guidance in itertools.product(
            (4, 5, 6, 7), (4, 5, 6, 7), (0.0, 0.04, 0.06, 30.0), ((100.0, 150.0), (-20.0, -5.0), (-20.0, 5.0), (5.0, 0.2)),
            (0.0, 0.0004, 0.07), (None, NOT_GIVEN, guidance_of(), guidance_of(change=0.0), guidance_of(change=31.4, floor=True))):
        c = comparison(start=start, end=end, growth=growth, net=net)
        out = no_sign(c, reaction=reaction_of(change=change), guidance=guidance)
        if out is None or out["reason"] != sc.NO_SIGN:
            continue                # down a stage: silence, or the line of a guidance that explains the rise
        lines += 1
        view = sc.build_candidate_view(out)
        size, direction = sc.format_move(change)
        shown_reaction = {"status": "ok", "change": size, "direction": direction,
                          "before": [{"key": w["key"], **dict(zip(("change", "direction"), sc.format_move(w["change"])))}
                                     for w in reaction_of()["before"]]}
        assert sc.clean_candidate_view(copy.deepcopy(view), shown_reaction, shown_of(guidance), reading_of(c)) == view, (c, change)
    assert lines == 7 * 4 * 4 * 3 * 5           # six pairs that go up, and the top stage


def test_the_sentences_are_written_again_and_nothing_stored_is_printed():
    view, reaction, guidance, reading = stored()
    forged = view | {"lead": HOSTILE, "title": HOSTILE, "text": HOSTILE, "note": HOSTILE, "join": HOSTILE,
                     "from": 1, "to": 2, "revenue": HOSTILE, "strong_report": True}
    assert sc.clean_candidate_view(forged, reaction, guidance, reading) == view


@pytest.mark.parametrize("edit", [
    {"status": sc.TYPE_1}, {"status": sc.TYPE_2}, {"status": sc.UNDECIDED}, {"status": HOSTILE}, {"reason": HOSTILE},
    {"basis": "annual"}, {"basis": HOSTILE}, {"reaction": {"change": "7.0%", "direction": "down"}},
    {"reaction": {"change": "8.0%", "direction": "up"}}, {"reaction": HOSTILE}, {"reaction": None},
    {"guidance": sc.NOT_GIVEN}, {"guidance": sc.NOT_CHECKED}, {"guidance": HOSTILE}, {"guidance": None},
    {"before": []}, {"before": HOSTILE},
])
def test_a_stored_line_that_was_changed_is_dropped(edit):
    view, reaction, guidance, reading = stored()
    assert sc.clean_candidate_view(view | edit, reaction, guidance, reading) is None


def with_stage(reading, start, end, floor=None):
    changed = copy.deepcopy(reading)
    changed["comparisons"][0]["stage"] = {"from": start, "to": end, "from_min": floor}
    return changed


@pytest.mark.parametrize("start, end", [(7, 6), (6, 5), (None, 6), (None, 4), (6, None), (3, 3), (1, 3), (2, 2), (0, 7), (6, 8),
                                        (True, 7), (False, 7), ("6", "7"), ("", 7), (4, 4), (5, 5), (6, 6)])
def test_the_stages_are_read_from_the_page_and_have_to_allow_the_line(start, end):
    view, reaction, guidance, reading = stored()
    assert sc.clean_candidate_view(view, reaction, guidance, with_stage(reading, start, end)) is None


def test_the_stages_of_the_page_are_the_ones_the_line_names():
    view, reaction, guidance, reading = stored()
    again = sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, with_stage(reading, 4, 5))
    assert (again["from"], again["to"]) == (4, 5) and "עלתה משלב 4 לשלב 5" in again["text"]
    top = sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, with_stage(reading, None, 7, floor=6))
    assert (top["from"], top["to"]) == (None, 7) and "החברה בשלב 7 במודל שבעת השלבים" in top["text"]
    stood = sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, with_stage(reading, 7, 7))
    assert (stood["from"], stood["to"]) == (7, 7) and "החברה נשארה בשלב 7 במודל שבעת השלבים" in stood["text"]


@pytest.mark.parametrize("mark", [True, HOSTILE, 1, ["x"]])
def test_a_page_that_says_the_company_came_back_to_its_stage_drops_the_line(mark):
    view, reaction, guidance, reading = stored()
    back = with_stage(reading, 7, 7)
    back["comparisons"][0]["stage"]["returned"] = mark
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, back) is None
    back["comparisons"][0]["stage"]["returned"] = False
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, back) is not None


def with_rows(reading, **rows):
    changed = copy.deepcopy(reading)
    kept = [row for row in changed["comparisons"][0]["rows"] if row["key"] not in rows]
    changed["comparisons"][0]["rows"] = kept + [{"key": key, **row} for key, row in rows.items() if row is not None]
    return changed


def amount(text):
    return {"kind": "value", "ok": True, "text": text}


@pytest.mark.parametrize("rows", [
    {"revenue": {"change": {"direction": "down", "text": "−4.3%"}}},            # the table shows revenue that fell
    {"revenue": {"change": {"direction": None}}},                               # no revenue a year ago to measure against
    {"revenue": {"change": {"direction": HOSTILE}}}, {"revenue": {}}, {"revenue": None},
    {"net_income": {"prior": amount("20.0"), "current": amount("−5.0")}},        # from a profit to a loss
    {"net_income": {"prior": amount("20.0"), "current": amount("-5.0")}},
    {"net_income": {"prior": amount("1,200"), "current": amount("−0.1")}},
    {"net_income": {"prior": amount("20.0"), "current": amount("0.0")}},         # a loss too small for the table is written so
    {"net_income": {"prior": amount("0.0"), "current": amount("−5.0")}},         # and so is a profit too small for it
    {"net_income": {"prior": amount("0.0"), "current": amount("0.0")}},
    {"net_income": {"prior": amount("abc"), "current": amount("5.0")}}, {"net_income": {"prior": amount("20.0"), "current": amount("nan")}},
    {"net_income": {"prior": amount("inf"), "current": amount("5.0")}}, {"net_income": {"prior": amount("1e5"), "current": amount("5.0")}},
    {"net_income": {"prior": amount("20.0"), "current": amount("5" * 400)}}, {"net_income": {"prior": amount(20.0), "current": amount(5.0)}},
    {"net_income": {"prior": amount("20.0"), "current": {"kind": "missing"}}},
    {"net_income": {"prior": {"kind": "missing"}, "current": amount("5.0")}},
    {"net_income": {"prior": amount(""), "current": amount("5.0")}},
    {"net_income": {"prior": amount("20.0"), "current": amount(HOSTILE)}},
    {"net_income": {"prior": HOSTILE, "current": HOSTILE}}, {"net_income": {}}, {"net_income": None},
])
def test_a_table_that_shows_a_weak_sign_or_cannot_tell_drops_the_line(rows):
    view, reaction, guidance, reading = stored()
    assert sc.clean_candidate_view(view, reaction, guidance, with_rows(reading, **rows)) is None


@pytest.mark.parametrize("rows", [
    {"net_income": {"prior": amount("−20.0"), "current": amount("−5.0")}},       # two losses
    {"net_income": {"prior": amount("−20.0"), "current": amount("5.0")}},        # from a loss to a profit
    {"net_income": {"prior": amount("0.0"), "current": amount("5.0")}},          # whatever the small figure was, a profit came
    {"net_income": {"prior": amount("−0.1"), "current": amount("0.0")}},         # a loss a year ago is no profit to lose
    {"net_income": {"prior": amount("20.0"), "current": amount("0.2")}}, {"net_income": {"prior": amount("1,200"), "current": amount("59,688")}},
    {"revenue": {"change": {"direction": "flat", "text": "0.0%"}}},
])
def test_a_table_that_shows_no_weak_sign_keeps_the_line(rows):
    view, reaction, guidance, reading = stored()
    assert sc.clean_candidate_view(view, reaction, guidance, with_rows(reading, **rows)) is not None


@pytest.mark.parametrize("beside", [
    None, {"status": "none"}, {"status": "unchecked"}, {"status": "unclear"}, HOSTILE,
    found("9.2%", "down"), found("9.2%", "down", True), found("5.0%", "up", slower=True), found("0.06%", "up") | {"near": True},
    found("0.04%", "down"), found("5.0%", "up", year_ago=("12.0%", "down")), found("5.0%", "up", year_ago=("0.04%", "down")),
    found("5.0%", "up") | {"year_ago": HOSTILE}, found("5.0%", "up") | {"range": HOSTILE}, found("5.0%", "up") | {"range": {"low": None}},
    found("0.5%", "up") | {"range": {"low": {"change": "3.0%", "direction": "down"}, "top": {"change": "4.0%", "direction": "up"}}},
    found("5.0%", HOSTILE), found("5.0%", None),
    {"status": "found", "flag": False, "floor": False, "change": None, "year_ago": None},
    {"status": "found", "flag": False, "floor": False, "change": HOSTILE},
])
def test_a_line_that_names_the_guidance_needs_one_beside_it_that_does_not_point_down(beside):
    view, reaction, _, reading = stored()                      # the guidance was read: "not under the reported quarter"
    assert view["guidance"] == sc.READ and sc.clean_candidate_view(view, reaction, beside, reading) is None


@pytest.mark.parametrize("beside, kept", [
    (found("5.0%", "up"), True), (found("0.0%", "flat"), True), (found("5.0%", "up", year_ago=None), True),
    (found("5.0%", "up", year_ago=("0.0%", "flat")), True),
    (found("2.0%", "up") | {"range": {"low": {"change": "0.0%", "direction": "flat"}, "top": {"change": "4.0%", "direction": "up"}}}, True),
    (found("31.4%", "up", floor=True), True), (found("5.0%", "down", floor=True), False),
])
def test_what_the_guidance_block_may_show_beside_it(beside, kept):
    view, reaction, _, reading = stored()
    assert (sc.clean_candidate_view(view, reaction, beside, reading) is not None) == kept


def test_a_line_without_a_guidance_needs_the_block_to_say_none_was_found():
    view, reaction, guidance, reading = stored("no_sign_flat")
    assert view["guidance"] == sc.NOT_GIVEN and guidance == {"status": "none"}
    for beside in (None, {"status": "unchecked"}, found("5.0%", "up"), found("9.2%", "down", True)):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, beside, reading) is None


@pytest.mark.parametrize("shown", [
    None, {}, {"status": "waiting"}, {"status": "ok", "change": "7.0%", "direction": "down"},
    {"status": "ok", "change": "7.1%", "direction": "up"}, {"status": "late", "change": "7.0%", "direction": "up"},
])
def test_the_line_speaks_of_the_reaction_above_it_and_of_no_other(shown):
    view, _, guidance, reading = stored()
    assert sc.clean_candidate_view(view, shown, guidance, reading) is None


def test_a_line_about_a_fall_cannot_be_turned_into_this_one_and_the_other_way():
    view, reaction, guidance, reading = stored()
    falling = reaction | {"direction": "down"}
    assert sc.clean_candidate_view(view | {"reaction": {"change": "7.0%", "direction": "down"}}, falling, guidance, reading) is None
    fall_view, fall_reaction, fall_guidance, fall_reading = kind("fall")
    assert sc.clean_candidate_view(fall_view | {"status": sc.NOT_A_CANDIDATE, "reason": sc.NO_SIGN, "guidance": sc.READ},
                                   fall_reaction, fall_guidance, fall_reading) is None


# ---------- the page ----------

def rising_page(nvda_submissions, nvda_facts, nvda_announced, document=HIGHER, close=230.0, **kwargs):
    _, session = site(nvda_submissions, nvda_facts, nvda_announced, document=document)
    app = create_app(SecClient(TEST_UA, session=session, min_interval=0), finnhub=Finnhub(), tiingo=Tiingo(bars(reaction_close=close)),
                     **kwargs)
    return text_of(app.test_client().get("/summary/NVDA"))


def test_the_card_says_it_on_the_page(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    html = rising_page(nvda_submissions, nvda_facts, nvda_announced)
    shown = cross(html)
    assert 'data-status="not_candidate" data-reason="no_sign"' in shown and '<h2 class="say-label">סיווג לשורט</h2>' in shown
    assert '<p class="say-lead">הדוח לא חלש והמניה עלתה אחריו: <mark>לא מועמדת לשורט</mark></p>' in shown
    text = plain(shown)
    assert ("המניה עלתה 15.0% ביום התגובה. החברה בשלב 7 במודל שבעת השלבים, "
            "וההכנסות גדלו מול הרבעון המקביל אשתקד.") in text
    assert text.endswith("הצפי לרבעון הבא לא נמוך מההכנסות של הרבעון שדווח.")
    assert "cross-note" not in shown and 'class="market' not in shown and "run-news" not in shown
    assert text.count(TITLE) == 1 and not any(word in html for word in (*FORBIDDEN_WORDS, *LEAKS))
    assert "<script" not in html and "style=" not in shown


def test_an_unchanged_close_is_said_as_it_is(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    shown = cross(rising_page(nvda_submissions, nvda_facts, nvda_announced, close=200.0))
    assert 'data-reason="no_sign"' in shown and "הדוח לא חלש והמניה לא ירדה אחריו" in shown
    assert "המניה נסגרה בלי שינוי ביום התגובה." in plain(shown)


@pytest.mark.parametrize("document", [LOWER, AROUND])
def test_a_guidance_that_points_down_leaves_the_page_without_the_card(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                                     document):
    html = rising_page(nvda_submissions, nvda_facts, nvda_announced, document=document)
    assert cross(html) is None and "המניה עלתה" in html


def test_a_fall_keeps_its_own_line(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    shown = cross(rising_page(nvda_submissions, nvda_facts, nvda_announced, close=180.0))
    assert shown is not None and 'data-reason="no_sign"' not in shown and 'data-status="not_candidate"' not in shown


def test_a_saved_page_shows_the_card_as_it_was_seen(nvda_submissions, nvda_facts, nvda_announced, frozen_today, monkeypatch):  # noqa: F811
    import tests.test_guidance_page as guidance_page
    monkeypatch.setattr(guidance_page, "Tiingo", lambda *args, **kwargs: Tiingo(bars(reaction_close=230.0)))
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced, document=HIGHER)
    seen = cross(text_of(http.get("/summary/NVDA")))
    assert 'data-reason="no_sign"' in seen and stub.rows[0]["snapshot"]["c"]["reason"] == sc.NO_SIGN
    assert cross(main_of(text_of(saved_page(http, stub)))) == seen
    stub.rows[0]["snapshot"]["c"].update(lead=HOSTILE, text=HOSTILE, title=HOSTILE)
    assert cross(main_of(text_of(saved_page(http, stub)))) == seen                      # written again from the page
    stub.rows[0]["snapshot"]["r"]["direction"] = "down"                                 # the reaction above it changed
    assert cross(main_of(text_of(saved_page(http, stub)))) is None
