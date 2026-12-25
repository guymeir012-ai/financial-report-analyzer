"""Where the company came from: the stage of the comparable period, read from its own report.

Guy, 21.12.2026: a company that was profitable also before the comparable quarter did not "rise
from stage 6", it stayed at stage 7, unless it really went down to 6 during the year and came back.
"""
from datetime import date

import pytest

from backend import app as app_module
from backend import stage_history as sh
from backend.app import create_app
from backend.niv_method import (
    ALONE, ORIGIN_UNKNOWN_HE, PRIOR_SIDE_PROFIT_HE, PRIOR_SIDE_PROFIT_PLACED_HE, STAYED_AT_THE_TOP_HE,
    PeriodPL, between_words, classify_transition, compare, filing_periods, note_between, origin_stage, placed_stage,
    report_analysis,
)
from backend import conclusions as said
from backend import short_candidate as sc
from backend.views import _niv_stage, build_niv_view
from backend.short_candidate import STAGE_DROP, at_the_start, looks_strong, weak_report
from tests.conftest import make_facts, make_filing, with_year_ago_report
from tests.test_pages import (
    announced_app, comparison, conclusions, make_client, new_quarter, reading, shown, text_of,
)

M = 1_000_000
STAYED = "ירידה או עמידה באותו שלב: לא מעניינת ללונג, אפשר לבחון לשורט."


def p(rev, op, net, end=None):
    costs = None if rev is None or op is None else rev - op
    return PeriodPL("x", rev, costs, op, net, end=end)


# a profit that grew on growth of 20%; the same with growth of 5%; a profit that fell; a first profit
GREW = (p(100, 20, 10), p(120, 30, 15))
SLOW = (p(100, 20, 10), p(105, 30, 15))
FELL = (p(100, 20, 10), p(120, 30, 8))
FIRST = (p(100, -5, -4), p(120, 30, 15))


# ---------- the stage of the comparable period ----------

@pytest.mark.parametrize("then, stage", [(GREW, 7), (SLOW, 6), (FELL, 6), (FIRST, 6)])
def test_a_profit_a_year_ago_is_placed_by_the_report_of_that_period(then, stage):
    assert origin_stage(then[1], then) == stage


def test_a_loss_a_year_ago_is_stage_3_or_4_by_the_year_before_it():
    leaner = (p(100, -50, -50), p(120, -30, -30))          # 150 -> 125 dollars of costs per 100 of revenue
    heavier = (p(100, -30, -30), p(120, -60, -60))
    assert origin_stage(leaner[1], leaner) == 4 and origin_stage(heavier[1], heavier) == 3


def test_without_the_report_of_that_period_only_what_one_period_shows_is_said():
    assert origin_stage(p(120, 30, 15), None) is None       # a profit: stage 6 or 7, by growth that is not at hand
    assert origin_stage(p(120, -30, -30), None) is None     # a loss: stage 3 or 4, by efficiency that is not at hand
    assert origin_stage(p(120, 30, -5), None) == 5          # an operating profit with no net profit
    assert origin_stage(p(0, -30, -30), None) == 1          # no revenue yet
    assert origin_stage(p(None, None, None), None) is None
    assert origin_stage(p(120, 30, None), None) is None     # no net income reported is not "no net profit"
    assert origin_stage(p(-3, 5, 5), None) is None          # a revenue that came out negative from a subtraction


def test_a_period_that_was_restated_into_something_else_is_not_placed_by_the_old_report():
    then = (p(100, 20, 10), p(120, 30, 15))                           # the report of a year ago: stage 7
    assert origin_stage(p(120, 30, 15), then) == 7
    assert origin_stage(p(121, 29, 15.5), then) == 7                  # a small restatement that leads to the same stage
    assert origin_stage(p(80, -10, -12), then) is None                # restated to a loss: neither 7 nor a guess
    assert origin_stage(p(120, -10, 5), then) is None                 # restated to a net profit over an operating loss
    assert origin_stage(p(120, 30, 9), then) is None                  # restated to a profit that did not grow: 6 or 7
    assert origin_stage(p(120, 30, None), then) is None
    # restated to an operating profit with a net loss: its own numbers prove stage 5, as they would with no old report
    assert origin_stage(p(120, 30, -5), then) == 5 == origin_stage(p(120, 30, -5), None)
    assert origin_stage(p(0, -30, -30), then) == 1
    stage = classify_transition(p(80, -10, -12), p(150, 45, 25), origin_stage(p(80, -10, -12), then))
    assert stage["from_stage"] is None and stage["verdict_he"] is None and ORIGIN_UNKNOWN_HE in stage["notes_he"]


@pytest.mark.parametrize("before, period", [
    (p(100, 20, None), p(120, 30, 15)),       # the profit of the year before is missing: grown or not is not known
    (p(None, 20, 10), p(120, 30, 15)),        # no revenue of the year before: the growth is not known
    (p(100, None, -50), p(120, -30, -30)),    # a loss, and the costs of the year before are missing
    (p(100, -50, -50), p(120, None, -30)),    # a loss, and its own costs are missing
    (p(100, 20, 10), p(None, 30, 15)),
    (p(100, 20, 10), p(120, 30, None)),       # no net income reported: not "an operating profit with no net profit"
    (p(100, None, None), PeriodPL("x", 120, 90, None, None)),       # neither line of profit: not a loss either
    (p(100, 20, 10), p(-3, 5, 5)),            # a negative revenue out of a subtraction
])
def test_a_quoted_stage_is_not_given_on_half_the_numbers(before, period):
    assert placed_stage(before, period) is None
    assert origin_stage(period, (before, period)) is None
    if period.revenue is not None and period.revenue > 0:
        assert classify_transition(before, period)["to_stage"] is not None          # the page's own period still stands


def test_what_is_known_of_an_origin_that_is_not_known():
    assert classify_transition(p(120, 30, 15), p(150, -30, -30), origin=None)["from_at_least"] == 6     # it made a profit
    assert classify_transition(p(120, -30, -30), p(150, -30, -30), origin=None)["from_at_least"] is None
    assert classify_transition(p(120, -10, 5), p(150, -30, -30), origin=None)["from_at_least"] is None  # a side profit
    assert classify_transition(p(120, 30, 15), p(150, 45, 25), origin=7)["from_at_least"] is None       # known: no floor
    assert classify_transition(p(120, 30, 15), p(150, 45, 25))["from_at_least"] is None
    # an operating profit with no net income reported: stage 5 at least
    assert classify_transition(p(120, 30, None), p(150, -30, -30), origin=None)["from_at_least"] == 5
    assert classify_transition(p(120, None, 15), p(150, -30, -30), origin=None)["from_at_least"] == 6
    # nothing is proven of a period with no revenue figure, also when it shows a profit (a one-time gain)
    assert classify_transition(p(None, None, 15), p(150, -30, -30), origin=None)["from_at_least"] is None
    assert classify_transition(p(-3, 5, 5), p(150, -30, -30), origin=None)["from_at_least"] is None
    assert classify_transition(p(0, 5, 5), p(150, -30, -30), origin=None)["from_at_least"] is None


def test_jumps_and_single_steps_are_counted_from_the_true_origin():
    assert classify_transition(p(120, -30, -30), p(150, 45, 25), origin=4)["verdict_he"] == "קפיצה של 2 שלבים בבת אחת."
    assert classify_transition(p(120, -30, -30), p(150, 45, 25), origin=3)["verdict_he"] == "קפיצה של 3 שלבים בבת אחת."
    assert classify_transition(p(120, 30, -5), p(150, 45, 25), origin=5)["verdict_he"] == "עלייה של שלב אחד."


def test_a_stage_that_needs_no_year_before_is_given_without_it():
    assert placed_stage(p(None, None, None), p(120, 30, -5)) == 5
    assert placed_stage(p(None, None, None), p(0, -30, -30)) == 1


# ---------- the move the page shows ----------

def test_a_company_that_was_at_stage_7_a_year_ago_stayed_there():
    stage = classify_transition(p(120, 30, 15), p(150, 45, 25), origin=7)
    assert (stage["from_stage"], stage["to_stage"]) == (7, 7)
    assert stage["verdict_he"] == STAYED_AT_THE_TOP_HE and stage["notes_he"] == []


def test_a_company_that_was_at_stage_6_a_year_ago_rose():
    stage = classify_transition(p(120, 30, 15), p(150, 45, 25), origin=6)
    assert (stage["from_stage"], stage["to_stage"], stage["verdict_he"]) == (6, 7, "עלייה של שלב אחד.")


def test_growth_that_slowed_takes_a_company_down_from_stage_7():
    stage = classify_transition(p(120, 30, 15), p(125, 45, 25), origin=7)
    assert (stage["from_stage"], stage["to_stage"], stage["verdict_he"]) == (7, 6, STAYED)
    fell = classify_transition(p(120, 30, 15), p(150, 45, 12), origin=7)
    assert (fell["from_stage"], fell["to_stage"]) == (7, 6)


def test_an_unknown_origin_is_said_and_no_move_is_claimed():
    stage = classify_transition(p(120, 30, 15), p(150, 45, 25), origin=None)
    assert (stage["from_stage"], stage["to_stage"], stage["verdict_he"]) == (None, 7, None)
    assert stage["notes_he"] == [ORIGIN_UNKNOWN_HE]
    lower = classify_transition(p(120, -30, -30), p(150, -30, -30), origin=None)
    assert (lower["from_stage"], lower["to_stage"], lower["verdict_he"]) == (None, 4, None)
    assert lower["notes_he"][-1] == ORIGIN_UNKNOWN_HE


def test_nothing_is_said_about_the_origin_when_there_is_no_comparable_period_at_all():
    stage = classify_transition(p(None, None, None), p(150, 45, 25), origin=None)
    assert stage["from_stage"] is None and ORIGIN_UNKNOWN_HE not in stage["notes_he"]
    nowhere = classify_transition(p(120, 30, 15), p(None, None, None), origin=None)
    assert nowhere["to_stage"] is None and ORIGIN_UNKNOWN_HE not in nowhere["notes_he"]


def test_a_caller_with_one_report_in_hand_gets_the_period_placed_from_its_own_numbers():
    assert classify_transition(p(120, 30, 15), p(150, 45, 25))["from_stage"] == 6
    assert classify_transition(p(120, 30, 15), p(150, 45, 25), ALONE)["from_stage"] == 6
    assert compare(p(120, 30, 15), p(150, 45, 25))["stage"]["from_stage"] == 6
    assert compare(p(120, 30, 15), p(150, 45, 25), 7)["stage"]["from_stage"] == 7


def test_a_side_profit_a_year_ago_is_named_by_the_stage_it_was_given():
    prior, current = p(120, -10, 5), p(150, 45, 25)            # a net profit over an operating loss
    assert PRIOR_SIDE_PROFIT_HE in classify_transition(prior, current)["notes_he"]                 # counted at stage 4
    placed = classify_transition(prior, current, origin=3)["notes_he"]
    assert PRIOR_SIDE_PROFIT_PLACED_HE in placed and PRIOR_SIDE_PROFIT_HE not in placed


def test_the_reading_of_a_report_takes_each_origin_and_the_sentence_on_the_quarters_between():
    periods = {"quarter": (p(120, 30, 15), p(150, 45, 25)), "year_to_date": (p(300, 80, 40), p(400, 120, 70)),
               "annual": None}
    history = {"origins": {"quarter": 7}, "between": [7, 7, 7]}
    found = report_analysis(periods, history)["comparisons"]
    assert found["quarter"]["stage"]["from_stage"] == 7 and found["quarter"]["stage"]["returned"] is False
    assert found["quarter"]["stage"]["notes_he"] == ["בשלושת הרבעונים שבאמצע החברה הייתה בשלב 7."]
    assert found["year_to_date"]["stage"]["from_stage"] is None                      # no origin was found for it
    assert found["year_to_date"]["stage"]["notes_he"] == [ORIGIN_UNKNOWN_HE]
    assert report_analysis(periods)["comparisons"]["quarter"]["stage"]["from_stage"] == 6       # no history asked for
    empty = report_analysis(periods, {})["comparisons"]["quarter"]["stage"]
    assert empty["from_stage"] is None and empty["notes_he"] == [ORIGIN_UNKNOWN_HE]


def test_the_sentence_is_not_hung_on_a_quarter_that_could_not_be_placed():
    periods = {"quarter": (p(120, 30, 15), p(None, None, None))}
    stage = report_analysis(periods, {"origins": {"quarter": 7}, "between": [7, 7, 7]})["comparisons"]["quarter"]["stage"]
    assert stage["to_stage"] is None and not any("שבאמצע" in note for note in stage["notes_he"])
    assert ORIGIN_UNKNOWN_HE not in stage["notes_he"]


@pytest.mark.parametrize("origin, between, returned", [
    (7, [7, 7, 7], False), (7, [7, 6, 7], True), (7, [6, 6, 6], True), (7, [7, 7, 6], True),
    (6, [7, 7, 7], False),          # a rise: nothing to come back to
    (None, [7, 6, 7], False),       # where it came from is not known: neither "stayed" nor "came back"
    (7, None, False), (7, [7, 6], False),
])
def test_a_company_that_went_down_on_the_way_did_not_stay_it_came_back(origin, between, returned):
    # Guy: "stayed at stage 7, unless it really went down to stage 6 during that year and rose again"
    stage = classify_transition(p(120, 30, 15), p(150, 45, 25), origin=origin)
    note_between(stage, between)
    assert stage["returned"] is returned and stage["to_stage"] == 7 and stage["fell_back"] is False
    assert any("שבאמצע" in note for note in stage["notes_he"]) is (between is not None and len(between) == 3)


@pytest.mark.parametrize("between, returned, fell_back", [
    ([6, 6, 6], False, False),
    ([7, 7, 7], False, True),       # a year at stage 7 and down again: not "came back", which reads as good news
    ([6, 7, 6], False, True),
    ([5, 6, 6], True, False),       # dipped and rose again
    ([7, 5, 6], True, False),       # the last stage it stood at was lower: it rose back
    ([5, 7, 6], False, True),       # the last one was higher: it fell back
])
def test_at_a_stage_below_the_top_the_way_back_has_a_direction(between, returned, fell_back):
    stage = classify_transition(p(120, 30, 15), p(125, 45, 25), origin=6)           # growth of 4%: stage 6 now
    note_between(stage, between)
    assert (stage["from_stage"], stage["to_stage"]) == (6, 6)
    assert (stage["returned"], stage["fell_back"]) == (returned, fell_back)
    view = _niv_stage(stage)
    assert (view["returned"], view["fell_back"], view["moved"]) == (returned, fell_back, False)
    lead = said._lead("quarter", {"stage": stage})[0]
    assert lead == ("החברה חזרה לשלב 6" if returned else "החברה שוב בשלב 6" if fell_back else "החברה נשארה בשלב 6")


# ---------- what the short classification reads from the move ----------

def test_the_short_classification_reads_the_true_move():
    assert weak_report({"stage": {"from_stage": 7, "to_stage": 6}}) == {"reason": STAGE_DROP, "from": 7, "to": 6}
    assert weak_report({"stage": {"from_stage": None, "to_stage": 6}}) is None
    assert looks_strong(7, 7) and looks_strong(6, 7) and looks_strong(None, 7)
    assert not looks_strong(None, 6) and not looks_strong(6, 6) and not looks_strong(7, 6) and not looks_strong(None, None)
    assert at_the_start(3, 3) and at_the_start(None, 3) and not at_the_start(4, 3) and not at_the_start(6, 3)
    # a company that made a profit a year ago was not at the start, whichever stage it was at
    assert not at_the_start(None, 3, 6) and at_the_start(None, 3, None) and at_the_start(3, 3, 6) and not at_the_start(None, 6, 6)


def collapse(origin):
    """A company that made a profit a year ago and lost money this quarter, as the page reads it."""
    prior, current = p(120, 30, 15), p(150, -30, -30)
    comparison = compare(prior, current, origin)
    return comparison, build_niv_view({"comparisons": {"quarter": comparison}, "highlights": []})


REACTION = {"status": "ok", "basis": "filing", "change": -0.20, "before": [], "filing": {"report_date": "2026-07-26"}}
SHOWN_REACTION = {"status": "ok", "change": "20.0%", "direction": "down", "before": []}
FILING = {"report_date": "2026-07-26", "filing_date": "2026-08-26"}


@pytest.mark.parametrize("prior, origin, reason", [
    (p(120, 30, 15), None, sc.TURNED_TO_LOSS),          # the origin is not known, the profit of a year ago is
    (p(120, 30, 15), 7, sc.STAGE_DROP),
    (p(120, 30, -5), 5, sc.STAGE_DROP),                 # an operating profit a year ago: stage 5, known from one period
])
def test_the_card_of_a_collapse_is_built_and_stands_on_the_page(prior, origin, reason):
    """The whole way of a new page: the method, the reading as the page shows it, the card, and its last check."""
    comparison = compare(prior, p(150, -30, -30), origin)
    result = {"comparisons": {"quarter": comparison}, "highlights": []}
    reading = build_niv_view(result)
    built = sc.build_candidate(REACTION, None, None, reading, result, None, FILING)
    assert built is not None and (built["status"], built["reason"]) == (sc.TYPE_1, reason)
    view = sc.build_candidate_view(built)
    assert sc.clean_candidate_view(view, SHOWN_REACTION, None, reading) == view
    # without what the reading knows of the origin the same card is thrown out: the reading must carry it
    blind = {"comparisons": [dict(reading["comparisons"][0], stage={**reading["comparisons"][0]["stage"], "from_min": None})]}
    assert (sc.clean_candidate_view(view, SHOWN_REACTION, None, blind) is None) is (origin is None)


def test_an_operating_profit_a_year_ago_with_no_net_income_is_not_a_company_at_the_start():
    comparison = compare(p(120, 30, None), p(150, -30, -30), None)
    assert (comparison["stage"]["from_stage"], comparison["stage"]["from_at_least"], comparison["stage"]["to_stage"]) == (None, 5, 3)
    assert not sc.at_the_start(None, 3, 5)
    result = {"comparisons": {"quarter": comparison}, "highlights": []}
    built = sc.build_candidate(REACTION, None, None, build_niv_view(result), result, None, FILING)
    # no sign of a weak report can be shown without the net income of a year ago, and none is made up
    assert built is not None and built["status"] == sc.UNDECIDED


@pytest.mark.parametrize("origin, reason", [(None, sc.TURNED_TO_LOSS), (7, sc.STAGE_DROP), (6, sc.STAGE_DROP)])
def test_a_profitable_company_that_collapsed_is_a_weak_report_also_when_its_origin_is_not_known(origin, reason, monkeypatch):
    comparison, view = collapse(origin)
    assert comparison["stage"]["to_stage"] == 3
    monkeypatch.setattr(sc, "primary_comparison", lambda *a, **k: ("quarter", comparison))
    monkeypatch.setattr(sc, "_same_event", lambda *a, **k: True)
    found = sc.build_candidate({"status": "ok", "change": -20.0, "before": []}, None, None, view, None, None, None)
    assert found is not None and (found["status"], found["reason"]) == (sc.TYPE_1, reason)
    # and the stored line stands when the page is read back
    assert sc._may_stand(sc.TYPE_1, reason, None, (comparison["stage"]["from_stage"], 3), comparison["stage"]["from_at_least"])
    assert sc._first_comparison(view) == ("quarter", (comparison["stage"]["from_stage"], 3), comparison["stage"]["from_at_least"])


def test_a_company_that_lost_money_a_year_ago_as_well_is_at_the_start_when_its_origin_is_not_known(monkeypatch):
    comparison = compare(p(120, -30, -30), p(150, -60, -60), None)                 # stage 3, from 3 or 4
    assert (comparison["stage"]["to_stage"], comparison["stage"]["from_at_least"]) == (3, None)
    monkeypatch.setattr(sc, "primary_comparison", lambda *a, **k: ("quarter", comparison))
    monkeypatch.setattr(sc, "_same_event", lambda *a, **k: True)
    assert sc.build_candidate({"status": "ok", "change": -20.0, "before": []}, None, None, {}, None, None, None) is None
    # and the state of the market does not decide for it either (step 4): a year ago it may have stood at stage 4
    for market in sc.MARKETS:
        assert sc.build_candidate({"status": "ok", "change": -20.0, "before": []}, None, None, {}, None, None, None, market) is None


def test_quarters_of_twelve_and_sixteen_weeks_are_the_quarters_of_one_year():
    """A year of 12, 12, 12 and 16 weeks (Costco, Kroger): 84 and 112 days between the ends."""
    def weeks(accn, end, now, ago):
        day = date.fromisoformat(end)
        start, before = date.fromordinal(day.toordinal() - 83), date.fromordinal(day.toordinal() - 364)
        filing = make_filing(accession=accn, report_date=end, filing_date=date.fromordinal(day.toordinal() + 30).isoformat())
        return filing, (rows(accn, start.isoformat(), end, now)
                        + rows(accn, date.fromordinal(before.toordinal() - 83).isoformat(), before.isoformat(), ago))

    first = weeks("0000000001-24-000011", "2024-11-24", (130, 35, 18), (105, 22, 11))      # 84 days after the year's end
    second = weeks("0000000001-25-000012", "2025-02-16", (140, 40, 21), (110, 25, 12))
    third = weeks("0000000001-25-000013", "2025-05-11", (150, 45, 25), (120, 30, 15))
    assert between(first, second, third, after="2024-09-01", before="2025-08-31") == [7, 7, 7]


# ---------- finding the reports ----------

def rows(accn, start, end, values, form="10-Q"):
    rev, op, net = values
    return [(tag, start, end, value * M, accn, form) for tag, value in
            (("Revenues", rev), ("OperatingIncomeLoss", op), ("NetIncomeLoss", net)) if value is not None]


def quarter_report(accn, year, quarter, now, ago, shift_days=0):
    """A 10-Q of a calendar-year company: the quarter and the same quarter a year earlier; (filing, fact rows)."""
    start, end = {1: ("01-01", "03-31"), 2: ("04-01", "06-30"), 3: ("07-01", "09-30")}[quarter]
    ends = date.fromisoformat(f"{year}-{end}").toordinal() + shift_days
    report_date = date.fromordinal(ends).isoformat()
    filing = make_filing(accession=accn, report_date=report_date, filing_date=f"{year}-{int(end[:2]) + 1:02d}-28")
    return filing, (rows(accn, f"{year}-{start}", report_date, now) + rows(accn, f"{year - 1}-{start}", f"{year - 1}-{end}", ago))


def company(*reports):
    """(facts, periodic filings newest first) from `quarter_report()` pairs."""
    facts = make_facts("x", [row for _, found in reports for row in found])
    return facts, sorted((filing for filing, _ in reports), key=lambda x: x.filing_date, reverse=True)


Q3_25 = quarter_report("0000000001-25-000003", 2025, 3, (150, 45, 25), (120, 30, 15))
Q3_24 = quarter_report("0000000001-24-000003", 2024, 3, (120, 30, 15), (100, 20, 10))
Q3_24_SLOW = quarter_report("0000000001-24-000003", 2024, 3, (120, 30, 15), (115, 20, 10))
Q3_24_NO_YEAR_BEFORE = quarter_report("0000000001-24-000003", 2024, 3, (120, 30, 15), (None, None, None))


def history_of(current, *earlier):
    facts, periodic = company(current, *earlier)
    return sh.build_history(facts, periodic, current[0], filing_periods(facts, current[0]))


def test_the_origin_of_a_quarter_comes_from_the_report_of_the_same_quarter_a_year_earlier():
    assert history_of(Q3_25, Q3_24) == {"origins": {"quarter": 7}, "between": None, "efficiency_before": []}
    assert history_of(Q3_25, Q3_24_SLOW)["origins"] == {"quarter": 6}


def test_no_report_of_a_year_ago_and_the_origin_is_not_known():
    assert history_of(Q3_25)["origins"] == {"quarter": None}
    assert history_of(Q3_25, Q3_24_NO_YEAR_BEFORE)["origins"] == {"quarter": None}


def test_the_whole_reading_with_a_report_of_a_year_ago():
    facts, periodic = company(Q3_25, Q3_24)
    periods = filing_periods(facts, Q3_25[0])
    stage = report_analysis(periods, sh.build_history(facts, periodic, Q3_25[0], periods))["comparisons"]["quarter"]["stage"]
    assert (stage["from_stage"], stage["to_stage"], stage["verdict_he"]) == (7, 7, STAYED_AT_THE_TOP_HE)


@pytest.mark.parametrize("shift, origin", [(-6, 7), (-3, 7), (5, 7), (-7, None), (8, None)])
def test_a_fiscal_year_of_52_or_53_weeks_moves_the_period_end_by_up_to_a_week(shift, origin):
    # the report of a year ago closes its quarter a few days off the date the current report names
    earlier, found = quarter_report("0000000001-24-000003", 2024, 3, (120, 30, 15), (100, 20, 10), shift_days=shift)
    facts, periodic = company(Q3_25, (earlier, found))
    periods = filing_periods(facts, Q3_25[0])
    assert sh.build_history(facts, periodic, Q3_25[0], periods)["origins"]["quarter"] == origin


def test_a_report_of_another_kind_ending_on_that_day_is_not_taken_for_the_quarter():
    annual, found = Q3_24
    as_annual = make_filing(form="10-K", accession=annual.accession, report_date=annual.report_date,
                            filing_date=annual.filing_date)
    facts, _ = company(Q3_25, Q3_24)
    periods = filing_periods(facts, Q3_25[0])
    assert sh.build_history(facts, [Q3_25[0], as_annual], Q3_25[0], periods)["origins"]["quarter"] is None


def test_a_filing_with_no_readable_date_is_passed_over():
    broken = make_filing(accession="0000000001-24-000009", report_date="", filing_date="2024-10-28")
    facts, periodic = company(Q3_25, Q3_24)
    periods = filing_periods(facts, Q3_25[0])
    assert sh.build_history(facts, [*periodic, broken], Q3_25[0], periods)["origins"]["quarter"] == 7
    assert sh.build_history({}, [], Q3_25[0], {"quarter": None}) == {"origins": {}, "between": None, "efficiency_before": None}


def test_the_six_months_are_placed_only_by_six_months():
    def half_year(accn, year, now_q, ago_q, now_h, ago_h):
        filing, found = quarter_report(accn, year, 2, now_q, ago_q)
        return filing, found + rows(accn, f"{year}-01-01", f"{year}-06-30", now_h) + rows(accn, f"{year - 1}-01-01", f"{year - 1}-06-30", ago_h)

    current = half_year("0000000001-25-000002", 2025, (150, 45, 25), (120, 30, 15), (290, 85, 48), (230, 55, 28))
    earlier = half_year("0000000001-24-000002", 2024, (120, 30, 15), (100, 20, 10), (230, 55, 28), (225, 40, 20))
    assert history_of(current, earlier)["origins"] == {"quarter": 7, "year_to_date": 6}      # six months grew 2.2% then
    only_the_quarter = quarter_report("0000000001-24-000002", 2024, 2, (120, 30, 15), (100, 20, 10))
    assert history_of(current, only_the_quarter)["origins"] == {"quarter": 7, "year_to_date": None}


# ---------- the quarters in between ----------

def between(*reports, after="2024-09-30", before="2025-09-30"):
    facts, periodic = company(*reports)
    return sh.stages_between(facts, periodic, after, before)


Q1_25 = quarter_report("0000000001-25-000001", 2025, 1, (130, 35, 18), (105, 22, 11))
Q2_25 = quarter_report("0000000001-25-000002", 2025, 2, (140, 40, 21), (110, 25, 12))
Q2_25_SLOW = quarter_report("0000000001-25-000002", 2025, 2, (140, 40, 21), (135, 25, 12))
Q2_25_HALF = quarter_report("0000000001-25-000002", 2025, 2, (140, 40, 21), (110, 25, None))


def test_three_quarters_between_are_each_placed_by_their_own_report():
    assert between(Q1_25, Q2_25, Q3_25, after="2024-12-31", before="2025-12-31") == [7, 7, 7]
    assert between(Q3_25, Q2_25_SLOW, Q1_25, after="2024-12-31", before="2025-12-31") == [7, 6, 7]     # oldest first


def test_fewer_than_three_or_one_that_cannot_be_placed_and_nothing_is_said():
    assert between(Q1_25, Q2_25) is None                                             # two only: a report is missing
    assert between(Q1_25, Q2_25_HALF, Q3_25, after="2024-12-31", before="2025-12-31") is None
    assert between(Q1_25, Q2_25, Q3_25, after="2025-03-31", before="2025-09-30") is None       # the two ends are not between
    assert between(Q1_25, Q2_25, Q3_25, after="nonsense", before="2025-12-31") is None
    assert between(Q1_25, Q2_25, Q3_25, after=None, before=None) is None


def test_quarters_that_do_not_follow_one_another_a_quarter_apart_are_not_the_quarters_between():
    # a company that moved its fiscal year (FedEx, 2026): three reports lie between the two ends, a month off
    assert between(Q1_25, Q2_25, Q3_25, after="2024-10-31", before="2025-10-31") is None
    assert between(Q1_25, Q2_25, Q3_25, after="2024-12-31", before="2026-01-31") == [7, 7, 7]      # 123 days: a long quarter
    assert between(Q1_25, Q2_25, Q3_25, after="2024-12-31", before="2026-02-28") is None


def test_one_quarter_filed_twice_does_not_stand_for_a_quarter_that_is_missing():
    again = quarter_report("0000000001-25-000092", 2025, 2, (140, 40, 21), (110, 25, 12))      # the second quarter once more
    assert between(Q2_25, again, Q3_25, after="2024-12-31", before="2025-12-31") is None


def test_the_sentence_on_the_quarters_between():
    assert between_words([7, 7, 7]) == "בשלושת הרבעונים שבאמצע החברה הייתה בשלב 7."
    assert between_words([6, 6, 7]) == "ברבעונים שבאמצע, מהמוקדם למאוחר: שלב 6, שלב 6 ושלב 7."
    assert between_words([7, 6, 7]) == "ברבעונים שבאמצע, מהמוקדם למאוחר: שלב 7, שלב 6 ושלב 7."
    assert between_words(None) is None and between_words([]) is None and between_words([7, 7]) is None


def test_the_announced_quarter_is_placed_by_the_same_reports():
    facts, periodic = company(Q3_24, Q1_25, Q2_25)
    found = sh.announced_history(facts, periodic, date(2024, 9, 30), date(2025, 9, 30))
    assert origin_stage(found["then"][1], found["then"]) == 7 and found["between"] is None
    assert sh.announced_history(facts, periodic, date(2023, 9, 30), date(2024, 9, 30)) == {"then": None, "between": None, "efficiency_before": []}
    assert sh.announced_history({}, [], date(2024, 9, 30), date(2025, 9, 30)) == {"then": None, "between": None, "efficiency_before": []}
    whole, reports = company(Q3_24, Q1_25, Q2_25, quarter_report("0000000001-24-000004", 2024, 3, (0, 0, 0), (0, 0, 0), shift_days=92))
    assert sh.announced_history(whole, reports, date(2024, 9, 30), date(2025, 9, 30))["between"] is None


# ---------- the expenses of the quarters before ----------

def spent(*reports, before="2025-09-30", started="2025-07-01"):
    facts, periodic = company(*reports)
    return [(round(was * 100, 1), round(then * 100, 1)) for was, then in sh.efficiency_before(facts, periodic, before, started)]


def report_of(accn, start, end, now, ago, filed_as=None):
    """A 10-Q of any quarter: (filing, fact rows), with the same days a year earlier."""
    year_ago = lambda day: date.fromisoformat(day).replace(year=date.fromisoformat(day).year - 1).isoformat()  # noqa: E731
    filing = make_filing(accession=accn, report_date=filed_as or end, filing_date=date.fromordinal(date.fromisoformat(end).toordinal() + 30).isoformat())
    return filing, rows(accn, start, end, now) + rows(accn, year_ago(start), year_ago(end), ago)


Q2_25_COSTLY = quarter_report("0000000001-25-000002", 2025, 2, (140, 20, 10), (110, 25, 12))
Q2_25_NO_EXPENSES = quarter_report("0000000001-25-000002", 2025, 2, (140, None, 21), (110, 25, 12))


def test_the_expenses_of_each_quarter_before_come_from_its_own_report_the_latest_first():
    # (revenue - operating income) / revenue: 140 and 40 against 110 and 25, then 130 and 35 against 105 and 22
    assert spent(Q3_25, Q2_25, Q1_25) == [(77.3, 71.4), (79.0, 73.1)]
    assert spent(Q1_25, Q3_25, Q2_25_COSTLY) == [(77.3, 85.7), (79.0, 73.1)]       # the order of the filings does not matter
    assert spent(Q3_25) == [] and spent() == []                                     # the quarter itself is not one of them


def test_the_list_ends_at_the_first_quarter_that_is_missing():
    assert spent(Q3_25, Q1_25) == []                                                # the second quarter is missing: nothing behind it counts
    assert spent(Q3_25, Q2_25_NO_EXPENSES, Q1_25) == []                             # its expenses cannot be measured
    assert spent(Q3_25, Q2_25, Q1_25, before="2025-10-31", started="2025-08-01") == []     # a month off: not the quarter before
    assert spent(Q3_25, Q2_25, Q1_25, before="nonsense") == [] and spent(Q3_25, Q2_25, before=None) == []
    assert spent(Q3_25, Q2_25, Q1_25, started=None) == [] and spent(Q3_25, Q2_25, Q1_25, started="nonsense") == []
    undated = (make_filing(accession="0000000001-25-000099", report_date=""), [])
    assert spent(Q3_25, Q2_25, undated) == [(77.3, 71.4)]


def test_a_quarter_and_a_month_that_no_report_covers_is_not_the_quarter_before():
    """FedEx, 2026: the fiscal year moved, and June lies between the report that ended in May and the quarter that began in July.

    122 days between the two ends is the length a long quarter could have, so the ends alone do not tell.
    """
    until_may = report_of("0000000001-25-000041", "2025-03-01", "2025-05-31", (140, 20, 10), (110, 25, 12))
    until_february = report_of("0000000001-25-000042", "2024-12-01", "2025-02-28", (130, 20, 10), (105, 22, 11))
    assert spent(Q3_25, until_may, until_february) == []
    # the same reports behind a quarter that began in June are the quarters before it
    assert spent(until_may, until_february, before="2025-08-31", started="2025-06-01") == [(77.3, 85.7), (79.0, 84.6)]
    # and a gap further back ends the list there
    assert spent(Q3_25, Q2_25, until_february) == [(77.3, 71.4)]


def test_one_quarter_filed_twice_is_read_once():
    again = quarter_report("0000000001-25-000092", 2025, 2, (140, 40, 21), (110, 25, 12))
    assert spent(Q3_25, Q2_25, again, Q1_25) == [(77.3, 71.4), (79.0, 73.1)]
    # two filings for one quarter whose period ends a few days apart
    days_later = quarter_report("0000000001-25-000093", 2025, 2, (140, 20, 10), (110, 25, 12), shift_days=3)
    assert spent(Q3_25, days_later, Q2_25, Q1_25) == [(77.3, 85.7), (79.0, 73.1)]


def test_a_filing_that_cannot_be_measured_gives_way_to_another_filing_for_the_same_quarter():
    again = quarter_report("0000000001-25-000092", 2025, 2, (140, 40, 21), (110, 25, 12))
    for order in ((Q3_25, Q2_25_NO_EXPENSES, again, Q1_25), (Q3_25, again, Q2_25_NO_EXPENSES, Q1_25)):
        assert spent(*order) == [(77.3, 71.4), (79.0, 73.1)]
    assert spent(Q3_25, Q2_25_NO_EXPENSES, Q1_25) == []


def test_a_report_whose_quarter_ended_on_another_day_is_not_the_quarter_before():
    odd = report_of("0000000001-25-000051", "2025-03-05", "2025-06-05", (140, 40, 21), (110, 25, 12), filed_as="2025-06-30")
    assert spent(Q3_25, odd, Q1_25) == []


def test_a_problem_in_reading_the_quarters_before_leaves_the_stage_as_it_is(monkeypatch):
    def broken(*args):
        raise RuntimeError("an old report that cannot be read")
    whole = history_of(Q3_25, Q3_24, Q2_25, Q1_25)
    monkeypatch.setattr(sh, "efficiency_before", broken)
    harmed = history_of(Q3_25, Q3_24, Q2_25, Q1_25)
    assert harmed == whole | {"efficiency_before": None} and whole["origins"] == {"quarter": 7} and len(whole["efficiency_before"]) == 2
    facts, periodic = company(Q3_24, Q1_25, Q2_25)
    found = sh.announced_history(facts, periodic, date(2024, 9, 30), date(2025, 9, 30))
    assert found["efficiency_before"] is None and found["then"] is not None


def test_no_more_than_two_years_are_followed():
    def weeks(n):
        end = date.fromordinal(date(2025, 9, 28).toordinal() - 91 * n)
        accn = f"0000000001-25-0001{n:02d}"
        filing = make_filing(accession=accn, report_date=end.isoformat(), filing_date=date.fromordinal(end.toordinal() + 30).isoformat())
        start, ago = date.fromordinal(end.toordinal() - 90), date.fromordinal(end.toordinal() - 364)
        return filing, (rows(accn, start.isoformat(), end.isoformat(), (150, 45, 25))
                        + rows(accn, date.fromordinal(ago.toordinal() - 90).isoformat(), ago.isoformat(), (120, 30, 15)))
    assert len(spent(*(weeks(n) for n in range(0, 12)), before="2025-09-28", started="2025-06-30")) == sh.EFFICIENCY_QUARTERS == 8


def test_the_reading_of_a_report_carries_the_quarters_before_with_the_quarterly_comparison():
    facts, periodic = company(Q3_25, Q2_25, Q1_25)
    periods = filing_periods(facts, Q3_25[0])
    result = report_analysis(periods, sh.build_history(facts, periodic, Q3_25[0], periods))
    trail = result["comparisons"]["quarter"]["efficiency_before"]
    assert [(round(a * 100, 1), round(b * 100, 1)) for a, b in trail] == [(77.3, 71.4), (79.0, 73.1)]
    assert report_analysis(periods)["comparisons"]["quarter"]["efficiency_before"] is None      # no history: nothing is said
    # a quarter that was only announced begins where the same quarter a year earlier did
    facts, periodic = company(Q3_24, Q1_25, Q2_25)
    found = sh.announced_history(facts, periodic, date(2024, 9, 30), date(2025, 9, 30))
    assert [round(b * 100, 1) for _, b in found["efficiency_before"]] == [71.4, 73.1]
    without, reports = company(Q1_25, Q2_25)                                                    # no report of a year ago: no first day
    assert sh.announced_history(without, reports, date(2024, 9, 30), date(2025, 9, 30))["efficiency_before"] == []


# ---------- the page ----------

def page_of(submissions, facts):
    return text_of(create_app(make_client(submissions, facts)).test_client().get("/summary/NVDA"))


def test_page_a_company_that_was_at_stage_7_a_year_ago_stayed_at_stage_7(nvda_submissions, nvda_facts):
    html = page_of(*with_year_ago_report(nvda_submissions, nvda_facts))
    q = comparison(html, "quarter")
    assert 'data-from="7" data-to="7"' in q and f"נשארה בשלב {shown('7')}" in q and "משלב" not in q
    assert f'<p class="stage-verdict">{STAYED_AT_THE_TOP_HE}</p>' in q and ORIGIN_UNKNOWN_HE not in q
    assert 'class="rung rung-7 now"' in q and " was" not in q                # one rung, marked once
    assert "החברה נשארה בשלב 7, הגבוה במודל: <mark>צומחת, מתייעלת ומרוויחה יותר</mark>" in conclusions(html)


def test_page_a_company_that_was_at_stage_6_a_year_ago_rose_to_stage_7(nvda_submissions, nvda_facts):
    # a year ago the profit was lower than the year before it: the comparable quarter stood at stage 6
    before = {"Revenues": 30_040_000_000, "OperatingIncomeLoss": 18_642_000_000, "NetIncomeLoss": 30_000_000_000}
    html = page_of(*with_year_ago_report(nvda_submissions, nvda_facts, before))
    q = comparison(html, "quarter")
    assert 'data-from="6" data-to="7"' in q and f"משלב {shown('6')} לשלב {shown('7')}" in q
    assert '<p class="stage-verdict">עלייה של שלב אחד.</p>' in q
    assert "החברה עלתה משלב 6 לשלב 7, הגבוה במודל" in conclusions(html)


def test_page_a_profit_that_fell_takes_the_company_down_from_stage_7(nvda_submissions, nvda_facts):
    import copy

    facts = copy.deepcopy(nvda_facts)
    for fact in facts["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]:
        if (fact.get("start"), fact["end"]) == ("2026-04-27", "2026-07-26"):
            fact["val"] = 20_000_000_000                         # below the 26,422 of the same quarter a year earlier
    html = page_of(*with_year_ago_report(nvda_submissions, facts))
    q = comparison(html, "quarter")
    assert 'data-from="7" data-to="6"' in q and f"משלב {shown('7')} ירידה ל-{shown('6')}" in q and f"משלב {shown('7')} לשלב" not in q
    assert f'<p class="stage-verdict">לפי השיטה, {STAYED}</p>' in q
    assert 'class="rung rung-6 now"' in q and 'class="rung rung-7 was"' in q
    assert "החברה ירדה משלב 7 לשלב 6" in conclusions(html)


def test_page_when_the_report_of_a_year_ago_lacks_the_year_before_the_origin_is_not_known(nvda_submissions, nvda_facts):
    html = page_of(*with_year_ago_report(nvda_submissions, nvda_facts, {"Revenues": 30_040_000_000}))
    q = comparison(html, "quarter")
    assert 'data-from="" data-to="7"' in q and f'<p class="row-note">{ORIGIN_UNKNOWN_HE}</p>' in q
    assert "החברה בשלב 7, הגבוה במודל: <mark>צומחת, מתייעלת ומרוויחה יותר</mark>" in conclusions(html)


def test_page_stands_when_the_history_cannot_be_read(nvda_submissions, nvda_facts, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("history")

    monkeypatch.setattr(app_module, "build_history", broken)
    resp = create_app(make_client(*with_year_ago_report(nvda_submissions, nvda_facts))).test_client().get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and "RuntimeError" not in html and "Traceback" not in html
    assert 'data-from="" data-to="7"' in comparison(html, "quarter") and ORIGIN_UNKNOWN_HE in reading(html)


def with_the_annual_report(nvda_facts):
    """NVDA's facts with the 10-K of the year ended 25.1.2026 (already in the submissions) given its two years.

    The fourth quarters are derived from them and from the nine months the announced fixture records:
    68,000 of revenue against 39,331 a year earlier, with a net profit of 38,000 against 22,091.
    """
    import copy

    facts = copy.deepcopy(nvda_facts)
    base = {"accn": "0001045810-26-000021", "fy": 2026, "fp": "FY", "form": "10-K", "filed": "2026-02-25"}
    years = {"Revenues": (130_497, 215_811), "OperatingIncomeLoss": (81_453, 130_088), "NetIncomeLoss": (72_880, 115_107)}
    for tag, (earlier, later) in years.items():
        entries = facts["facts"]["us-gaap"][tag]["units"]["USD"]
        entries.append({"start": "2024-01-29", "end": "2025-01-26", "val": earlier * M, **base})
        entries.append({"start": "2025-01-27", "end": "2026-01-25", "val": later * M, **base})
    return facts


def test_page_the_quarters_in_between_are_written_under_the_stage(nvda_submissions, nvda_facts, nvda_announced):
    http, _ = announced_app(nvda_submissions, with_the_annual_report(nvda_facts), nvda_announced)
    html = text_of(http.get("/summary/NVDA"))
    new = new_quarter(html)
    sentence = '<p class="row-note">בשלושת הרבעונים שבאמצע החברה הייתה בשלב 7.</p>'
    assert 'data-from="7" data-to="7"' in new and sentence in new
    # the last filed quarter: its three quarters are known too, but not the report of the year before it
    filed = comparison(html, "quarter")
    assert 'data-from="" data-to="7"' in filed and sentence in filed and ORIGIN_UNKNOWN_HE in filed
    assert sentence not in html[html.index('data-basis="year_to_date"'):]        # said of the quarter only


def test_page_without_all_three_quarters_nothing_is_written_about_them(nvda_submissions, nvda_facts, nvda_announced):
    http, _ = announced_app(nvda_submissions, nvda_facts, nvda_announced)       # the 10-K holds no numbers here
    html = text_of(http.get("/summary/NVDA"))
    assert "שבאמצע" not in html and 'data-from="7" data-to="7"' in new_quarter(html)


# ---------- an annual report: the year and its derived fourth quarter ----------

def annual_report(accn, year, this_year, last_year, nine_now, nine_ago):
    """A 10-K of a calendar-year company, with the nine months that its fourth quarter is derived from."""
    filing = make_filing(form="10-K", accession=accn, report_date=f"{year}-12-31", filing_date=f"{year + 1}-02-20")
    nine = accn[:-1] + "8"                                           # the third-quarter report that came before it
    found = (rows(accn, f"{year}-01-01", f"{year}-12-31", this_year, "10-K")
             + rows(accn, f"{year - 1}-01-01", f"{year - 1}-12-31", last_year, "10-K")
             + rows(nine, f"{year}-01-01", f"{year}-09-30", nine_now) + rows(nine, f"{year - 1}-01-01", f"{year - 1}-09-30", nine_ago))
    return filing, found


FY25 = annual_report("0000000001-26-000010", 2025, (400, 120, 70), (320, 90, 50), (290, 85, 48), (235, 65, 36))
FY24 = annual_report("0000000001-25-000010", 2024, (320, 90, 50), (260, 60, 30), (235, 65, 36), (195, 45, 22))
FY24_SLOW = annual_report("0000000001-25-000010", 2024, (320, 90, 50), (300, 60, 30), (235, 65, 36), (195, 45, 22))


def test_an_annual_report_places_the_year_and_the_fourth_quarter_by_the_annual_report_before_it():
    whole = history_of(FY25, FY24, Q1_25, Q2_25, Q3_25)
    assert whole["origins"] == {"quarter": 7, "annual": 7} and whole["between"] == [7, 7, 7]
    # the year before grew by 6.7% only: the year came from stage 6, and its fourth quarter (85 against 105) lost revenue
    slow = history_of(FY25, FY24_SLOW)
    assert slow["origins"]["annual"] == 6 and slow["between"] is None
    assert history_of(FY25)["origins"] == {"quarter": None, "annual": None}


def test_the_quarter_of_a_10q_is_not_placed_by_an_annual_report_that_ends_on_the_same_day():
    # a company whose year once ended where its third quarter ends now: the fourth quarter derived from that
    # 10-K covers the same three months, and it is still not taken for the quarter of a 10-Q
    annual = make_filing(form="10-K", accession="0000000001-24-000010", report_date="2024-09-30", filing_date="2024-11-20")
    found = (rows(annual.accession, "2023-10-01", "2024-09-30", (400, 100, 50), "10-K")
             + rows(annual.accession, "2022-10-01", "2023-09-30", (300, 70, 30), "10-K")
             + rows("0000000001-24-000008", "2023-10-01", "2024-06-30", (280, 70, 35))
             + rows("0000000001-24-000008", "2022-10-01", "2023-06-30", (200, 50, 20)))
    facts, periodic = company(Q3_25, (annual, found))
    periods = filing_periods(facts, Q3_25[0])
    derived = filing_periods(facts, annual)["quarter"]
    assert placed_stage(*derived) == 7 and derived[1].end == "2024-09-30"        # it could have been read, and is not
    assert sh._report_ending(periodic, date(2024, 9, 30)) is annual
    assert sh.build_history(facts, periodic, Q3_25[0], periods)["origins"]["quarter"] is None


def test_a_report_whose_own_quarter_is_another_period_is_not_used(monkeypatch):
    facts, periodic = company(Q3_25, Q3_24)
    periods = filing_periods(facts, Q3_25[0])
    real = sh.niv.filing_periods

    def moved(facts_json, filing):
        found = dict(real(facts_json, filing))
        if filing.accession == Q3_24[0].accession:
            before, period = found["quarter"]
            found["quarter"] = (before, PeriodPL(period.label, period.revenue, period.costs, period.operating_income,
                                                 period.net_income, period.sources, "2024-06-30"))
        return found

    assert sh.build_history(facts, periodic, Q3_25[0], periods)["origins"]["quarter"] == 7
    monkeypatch.setattr(sh.niv, "filing_periods", moved)
    assert sh.build_history(facts, periodic, Q3_25[0], periods)["origins"]["quarter"] is None


def test_a_year_to_date_of_another_length_is_not_used(monkeypatch):
    def half_year(accn, year, now_q, ago_q, now_h, ago_h):
        filing, found = quarter_report(accn, year, 2, now_q, ago_q)
        return filing, found + rows(accn, f"{year}-01-01", f"{year}-06-30", now_h) + rows(accn, f"{year - 1}-01-01", f"{year - 1}-06-30", ago_h)

    current = half_year("0000000001-25-000002", 2025, (150, 45, 25), (120, 30, 15), (290, 85, 48), (230, 55, 28))
    earlier = half_year("0000000001-24-000002", 2024, (120, 30, 15), (100, 20, 10), (230, 55, 28), (200, 40, 20))
    facts, periodic = company(current, earlier)
    periods = filing_periods(facts, current[0])
    assert sh.build_history(facts, periodic, current[0], periods)["origins"] == {"quarter": 7, "year_to_date": 7}
    assert sh.build_history(facts, periodic, current[0], {**periods, "year_to_date_months": 9})["origins"] == {
        "quarter": 7, "year_to_date": None}


# ---------- the page: a company that went down on the way and came back ----------

def test_page_a_company_that_went_down_during_the_year_came_back_and_did_not_stay(nvda_submissions, nvda_facts, nvda_announced):
    facts = with_the_annual_report(nvda_facts)
    for fact in facts["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]:
        if fact["accn"] == "0001045810-26-000052" and (fact.get("start"), fact["end"]) == ("2026-01-26", "2026-04-26"):
            fact["val"] = 1_000_000_000                   # the first quarter earned less than a year earlier: stage 6
    http, _ = announced_app(nvda_submissions, facts, nvda_announced)
    html = text_of(http.get("/summary/NVDA"))
    new = new_quarter(html)
    assert 'data-from="7" data-to="7"' in new and f'<p class="stage-move">חזרה לשלב {shown("7")}</p>' in new
    assert "נשארה" not in new and "משלב" not in new
    assert '<p class="row-note">ברבעונים שבאמצע, מהמוקדם למאוחר: שלב 7, שלב 6 ושלב 7.</p>' in new
    assert "ברבעון החדש החברה חזרה לשלב 7, הגבוה במודל" in conclusions(html) and "נשארה" not in conclusions(html)
