import json
from pathlib import Path

import pytest

from backend.niv_method import (
    PeriodPL, classify_transition, compare, efficiency, efficiency_change_points, filing_periods,
    format_usd_he, net_profit_transition, report_analysis, revenue_growth_pct, stage_position,
    turning_lines,
)
from tests.conftest import make_facts, make_filing

FIXTURES = Path(__file__).parent / "fixtures"
CLF_10K_2021 = "0000764065-22-000037"


def clf_filing():
    return make_filing(form="10-K", accession=CLF_10K_2021, report_date="2021-12-31",
                       filing_date="2022-02-11", cik=764065, doc="clf-20211231.htm")


@pytest.fixture(scope="module")
def clf_facts():
    return json.loads((FIXTURES / "clf_companyfacts_min.json").read_text())


@pytest.fixture(scope="module")
def clf(clf_facts):
    return filing_periods(clf_facts, clf_filing())


# ---------- golden test: CLF Q4 2021, Niv's numbers from lesson 13 ----------

def test_clf_quarter_matches_niv(clf):
    prior, current = clf["quarter"]
    # Niv's prior-year Q4 revenue is 2,256M: FY 2020 minus the nine months as last filed before this 10-K
    assert prior.revenue == pytest.approx(2_256_000_000)
    assert current.revenue == pytest.approx(5_346_000_000)
    c = compare(prior, current)
    assert round(c["revenue_growth_pct"]) == 137
    assert round(c["efficiency_prior"] * 100) == 95
    assert round(c["efficiency_current"] * 100) == 79
    assert round(c["efficiency_change_points"]) == 16
    assert c["net_profit"]["text_he"] == "מעבר מרווח נקי של 74 מיליון דולר לרווח נקי של 899 מיליון דולר"


def test_clf_annual_matches_niv(clf):
    prior, current = clf["annual"]
    c = compare(prior, current)
    assert round(c["revenue_growth_pct"]) == 282
    # Niv said 102 (he read 1.026 as "1.02"); exact is 102.65, which rounds to 103
    assert c["efficiency_prior"] * 100 == pytest.approx(102.65, abs=0.01)
    assert int(c["efficiency_prior"] * 100) == 102
    assert round(c["efficiency_current"] * 100) == 80
    assert round(c["efficiency_change_points"]) == 22
    assert c["net_profit"]["text_he"] == "מעבר מהפסד נקי של 81 מיליון דולר לרווח נקי של 3 מיליארד דולר"


def test_clf_annual_stage_4_to_6(clf):
    stage = compare(*clf["annual"])["stage"]
    assert (stage["from_stage"], stage["to_stage"]) == (4, 6)
    assert stage["double_digit_growth"] and stage["more_efficient"]
    assert "קפיצה של 2" in stage["verdict_he"]


def test_clf_quarter_stage_6_to_7(clf):
    # Niv: no fixed basis for a Q4 report, both comparisons are shown
    stage = compare(*clf["quarter"])["stage"]
    assert (stage["from_stage"], stage["to_stage"]) == (6, 7)


def test_clf_sources_point_to_filings(clf):
    _, current = clf["quarter"]
    src = current.sources["revenue"]
    assert src["derived"] == "שנה מלאה פחות תשעה חודשים"
    full, nine = src["values"]
    assert (full["role_he"], full["form"], full["accession"]) == ("שנה מלאה", "10-K", CLF_10K_2021)
    assert (nine["role_he"], nine["form"], nine["end"]) == ("תשעה חודשים ראשונים", "10-Q", "2021-09-30")
    assert full["url"].startswith("https://www.sec.gov/Archives/edgar/data/764065/")
    assert current.sources["net_income"]["values"][0]["concept"] == "ProfitLoss"
    assert current.end == "2021-12-31"


def test_clf_nine_months_come_from_what_was_filed_before_the_report(clf):
    prior, current = clf["quarter"]
    # both nine-month figures are taken from the third 10-Q of 2021, not from later filings
    assert prior.sources["revenue"]["values"][1]["filed"] == "2021-10-26"
    assert current.sources["revenue"]["values"][1]["filed"] == "2021-10-26"


# ---------- any filing: 10-Q, shifted fiscal years, gaps ----------

def test_10q_gives_the_quarter_and_from_the_second_quarter_the_year_to_date(nvda_facts, latest):
    periods = filing_periods(nvda_facts, latest)
    assert periods["annual"] is None and periods["year_to_date_months"] == 6
    prior, current = periods["quarter"]
    assert (prior.revenue, current.revenue) == (46_743_000_000, 96_221_000_000)
    assert (prior.end, current.end) == ("2025-07-27", "2026-07-26")
    c = compare(prior, current)
    assert c["revenue_growth_pct"] == pytest.approx((96_221 / 46_743 - 1) * 100)
    # no CostsAndExpenses in the filing: costs = revenue minus operating income
    assert current.sources["costs"]["derived"] == "הכנסות פחות רווח תפעולי"
    assert c["efficiency_current"] == pytest.approx((96_221 - 63_734) / 96_221)
    assert (c["stage"]["from_stage"], c["stage"]["to_stage"]) == (6, 7)
    assert report_analysis(periods)["highlights"] == []


def shifted_year_facts(nine_months=True):
    """A 52/53-week fiscal year: the two years do not start or end on the same calendar day."""
    accn, q3 = "0000000001-26-000009", "0000000001-25-000007"
    rows = []
    for tag, fy_prior, fy_cur, nine_prior, nine_cur in (
        ("Revenues", 1000e6, 1500e6, 700e6, 1000e6),
        ("OperatingIncomeLoss", -50e6, 120e6, -60e6, 40e6),
        ("NetIncomeLoss", -80e6, 90e6, -70e6, 20e6),
    ):
        rows += [(tag, "2024-01-29", "2025-01-26", fy_prior, accn, "10-K"),
                 (tag, "2025-01-27", "2026-01-25", fy_cur, accn, "10-K")]
        if nine_months:
            rows += [(tag, "2024-01-29", "2024-10-27", nine_prior, q3, "10-Q"),
                     (tag, "2025-01-27", "2025-10-26", nine_cur, q3, "10-Q")]
    filing = make_filing(form="10-K", accession=accn, report_date="2026-01-25", filing_date="2026-03-15")
    return make_facts(accn, rows), filing


def test_10k_with_shifted_fiscal_year():
    periods = filing_periods(*shifted_year_facts())
    prior, current = periods["annual"]
    assert (prior.revenue, current.revenue) == (1000e6, 1500e6)
    q_prior, q_current = periods["quarter"]
    assert (q_prior.revenue, q_current.revenue) == (300e6, 500e6)
    assert (q_prior.net_income, q_current.net_income) == (-10e6, 70e6)
    r = report_analysis(periods)
    # the quarter's operating line was already a profit a year earlier (-50 minus -60), so it is not a turn
    assert {(h["basis"], h["line"]) for h in r["highlights"]} == {
        ("quarter", "net_income"), ("annual", "net_income"), ("annual", "operating_income")}


def test_10k_without_nine_months_has_no_quarter():
    periods = filing_periods(*shifted_year_facts(nine_months=False))
    assert periods["quarter"] is None
    assert list(report_analysis(periods)["comparisons"]) == ["annual"]


def test_net_income_uses_one_concept_for_both_periods():
    accn = "0000000001-26-000001"
    facts = make_facts(accn, [
        ("Revenues", "2026-04-01", "2026-06-30", 200e6), ("Revenues", "2025-04-01", "2025-06-30", 150e6),
        ("ProfitLoss", "2026-04-01", "2026-06-30", 21e6),  # no comparative under this concept
        ("NetIncomeLoss", "2026-04-01", "2026-06-30", 20e6), ("NetIncomeLoss", "2025-04-01", "2025-06-30", 5e6),
    ])
    prior, current = filing_periods(facts, make_filing(accession=accn))["quarter"]
    assert (prior.net_income, current.net_income) == (5e6, 20e6)
    assert current.sources["net_income"]["values"][0]["concept"] == "NetIncomeLoss"


def test_filing_without_facts_gives_empty_periods():
    prior, current = filing_periods({}, make_filing())["quarter"]
    assert current.revenue is None and current.sources == {}
    c = report_analysis({"quarter": (prior, current), "annual": None})["comparisons"]["quarter"]
    assert c["stage"]["to_stage"] is None and c["net_profit"] is None


def test_unknown_growth_and_efficiency_are_not_called_weak():
    s = classify_transition(p(None, None, None, 10), p(100, None, None, 20))
    assert s["to_stage"] == 7
    assert s["notes_he"] == ["אין נתון רווח תפעולי, אי אפשר לבדוק שהרווח הנקי מגיע מהפעילות.",
                             "אין נתון צמיחה בהכנסות, אי אפשר לבדוק את תנאי השלב.",
                             "אין נתון התייעלות, אי אפשר לבדוק את תנאי השלב."]


# ---------- the calculations ----------

def test_growth_formula():
    assert revenue_growth_pct(150, 100) == pytest.approx(50)
    assert revenue_growth_pct(80, 100) == pytest.approx(-20)


@pytest.mark.parametrize("current,prior", [(None, 100), (100, None), (100, 0), (100, -5)])
def test_growth_missing_or_invalid(current, prior):
    assert revenue_growth_pct(current, prior) is None


def test_efficiency_and_change():
    assert efficiency(79, 100) == pytest.approx(0.79)
    assert efficiency(10, 0) is None
    assert efficiency(None, 100) is None
    assert efficiency_change_points(0.95, 0.79) == pytest.approx(16)
    assert efficiency_change_points(0.79, 0.95) == pytest.approx(-16)
    assert efficiency_change_points(None, 0.5) is None


@pytest.mark.parametrize("amount,text", [
    (74_000_000, "74 מיליון דולר"), (-81_000_000, "81 מיליון דולר"),
    (3_033_000_000, "3 מיליארד דולר"), (1_450_000_000, "1.4 מיליארד דולר"),
    (999_400_000, "999 מיליון דולר"), (1_234_000, "1 מיליון דולר"),
])
def test_format_usd_he(amount, text):
    assert format_usd_he(amount) == text


def test_net_profit_never_percent():
    t = net_profit_transition(-10_000_000, -4_000_000)
    assert t["text_he"] == "מעבר מהפסד נקי של 10 מיליון דולר להפסד נקי של 4 מיליון דולר"
    assert "%" not in t["text_he"]
    assert net_profit_transition(None, 5) is None
    assert net_profit_transition(5_000_000, -2_000_000)["text_he"].endswith("להפסד נקי של 2 מיליון דולר")


# ---------- the 7-stage model ----------

def p(rev, costs, op, net, label="x"):
    return PeriodPL(label, rev, costs, op, net)


def test_position():
    assert stage_position(p(None, None, None, None)) is None
    assert stage_position(p(0, 10, -10, -10)) == 1
    assert stage_position(p(100, 120, -20, -25)) == 4
    assert stage_position(p(100, 90, 10, -2)) == 5
    assert stage_position(p(100, 80, 20, 15)) == 6


def test_operating_turn_is_stage_5():
    s = classify_transition(p(100, 110, -10, -15), p(130, 125, 5, -1))
    assert (s["from_stage"], s["to_stage"]) == (4, 5)
    assert s["verdict_he"] == "עלייה של שלב אחד."


def test_growing_net_profit_is_stage_7_and_staying_is_fine():
    s = classify_transition(p(100, 80, 20, 10), p(120, 90, 30, 20))
    assert (s["from_stage"], s["to_stage"]) == (6, 7)


def test_same_stage_is_not_interesting_for_long():
    s = classify_transition(p(100, 120, -20, -25), p(115, 130, -15, -20))
    assert (s["from_stage"], s["to_stage"]) == (4, 4)
    assert "לא מעניינת ללונג" in s["verdict_he"]


def test_moving_down_is_not_interesting_for_long():
    s = classify_transition(p(100, 80, 20, 15), p(90, 95, -5, -8))
    assert s["to_stage"] < s["from_stage"]
    assert "לא מעניינת ללונג" in s["verdict_he"]


def test_unmet_conditions_are_flagged():
    s = classify_transition(p(100, 80, 20, 10), p(103, 85, 18, 12))
    assert s["to_stage"] == 6                      # net profit grew, growth did not reach double digits
    assert not s["double_digit_growth"] and not s["more_efficient"]
    assert len(s["notes_he"]) == 2


# ---------- growth below double digits takes a company down from stage 7 (Niv, lesson 14 and 1.12.2026) ----------

@pytest.mark.parametrize("revenue,stage", [(110, 7), (125, 7), (109.9, 6), (100, 6), (87, 6)])
def test_stage_7_needs_double_digit_growth(revenue, stage):
    s = classify_transition(p(100, 80, 20, 10), p(revenue, revenue * 0.7, revenue * 0.3, 20))
    assert (s["from_stage"], s["to_stage"]) == (6, stage)
    if stage == 6:
        assert s["notes_he"] == ["הרווח הנקי גדל, אבל הצמיחה בהכנסות אינה דו-ספרתית: שלב 6 ולא שלב 7."]
        assert s["verdict_he"].startswith("ירידה או עמידה באותו שלב")
        assert s["to_stage_he"].startswith("צמיחה דו-ספרתית, התייעלות, ומעבר מהפסד נקי")
    else:
        assert s["notes_he"] == [] and s["verdict_he"] == "עלייה של שלב אחד."


def test_stage_7_is_kept_when_growth_cannot_be_computed():
    s = classify_transition(p(None, None, None, 10), p(120, 90, 30, 20))
    assert s["to_stage"] == 7 and "אין נתון צמיחה בהכנסות, אי אפשר לבדוק את תנאי השלב." in s["notes_he"]


def test_a_turn_to_profit_with_slow_growth_is_still_stage_6_with_the_usual_note():
    s = classify_transition(p(100, 110, -10, -5), p(104, 100, 4, 3))
    assert (s["from_stage"], s["to_stage"]) == (4, 6)
    assert s["notes_he"] == ["הצמיחה בהכנסות נמוכה מדו-ספרתית, תנאי השלב לא מתקיים במלואו."]


def test_flat_net_profit_is_flagged():
    s = classify_transition(p(100, 80, 20, 12), p(120, 95, 25, 12))
    assert s["to_stage"] == 6
    assert any("לא גדל" in n for n in s["notes_he"])


def test_pre_revenue_and_missing():
    assert classify_transition(p(0, 5, -5, -5), p(0, 6, -6, -6))["to_stage"] == 1
    missing = classify_transition(p(100, 80, 20, 10), p(None, None, None, None))
    assert missing["to_stage"] is None and missing["verdict_he"] is None
    assert classify_transition(p(100, 80, 20, 10), p(120, 90, 30, 20))["joker_checked"] is False


# ---------- a Q4 report: both comparisons, highlights from either (Niv, 22.11.2026) ----------

def test_clf_q4_shows_both_stages_without_choosing(clf):
    r = report_analysis(clf)
    stages = {b: (c["stage"]["from_stage"], c["stage"]["to_stage"]) for b, c in r["comparisons"].items()}
    assert stages == {"quarter": (6, 7), "annual": (4, 6)}


def test_clf_q4_highlights_the_annual_turn_to_profit(clf):
    r = report_analysis(clf)
    texts = [h["text_he"] for h in r["highlights"]]
    assert "מעבר מהפסד נקי של 81 מיליון דולר לרווח נקי של 3 מיליארד דולר בהשוואה השנתית." in texts
    assert all(h["basis"] == "annual" for h in r["highlights"])
    assert all(h["direction"] == "up" for h in r["highlights"])


def test_turn_in_quarter_only_is_flagged():
    prior, current = p(100, 110, -10, -5), p(130, 120, 10, 4)
    r = report_analysis({"quarter": (prior, current), "annual": (p(400, 380, 20, 10), p(500, 470, 30, 15))})
    assert [(h["basis"], h["line"]) for h in r["highlights"]] == [("quarter", "net_income"), ("quarter", "operating_income")]


def test_turn_down_is_flagged():
    t = turning_lines(p(100e6, 80e6, 20e6, 10e6), p(90e6, 95e6, -5e6, -8e6))
    assert {x["direction"] for x in t} == {"down"}
    assert t[0]["text_he"] == "מעבר מרווח נקי של 10 מיליון דולר להפסד נקי של 8 מיליון דולר"


def test_no_turn_and_missing_quarter():
    assert turning_lines(p(100, 80, 20, 10), p(120, 90, 30, 20)) == []
    assert turning_lines(p(100, 80, None, None), p(120, 90, 30, 20)) == []
    r = report_analysis({"annual": (p(100, 80, 20, 10), p(120, 90, 30, 20)), "quarter": None})
    assert list(r["comparisons"]) == ["annual"] and r["highlights"] == []


# ---------- golden test: Nvidia Q1 FY2024, Niv's numbers from lesson 14 ----------

NVDA_Q1_FY24 = "0001045810-23-000093"


def nvda_q1_filing():
    return make_filing(form="10-Q", accession=NVDA_Q1_FY24, report_date="2023-04-30",
                       filing_date="2023-05-26", cik=1045810, doc="nvda-20230430.htm")


@pytest.fixture(scope="module")
def nvda_q1():
    facts = json.loads((FIXTURES / "nvda_q1fy24_companyfacts_min.json").read_text())
    return report_analysis(filing_periods(facts, nvda_q1_filing()))["comparisons"]["quarter"]


def test_nvda_stage_follows_the_same_quarter_and_not_the_guidance(nvda_q1):
    """Niv, 1.12.2026: the stage is set against the same quarter a year earlier; guidance never changes it.
    Revenue fell 13% while net profit grew, so the report is not at stage 7."""
    stage = nvda_q1["stage"]
    assert (stage["from_stage"], stage["to_stage"]) == (6, 6)
    assert "הרווח הנקי גדל, אבל הצמיחה בהכנסות אינה דו-ספרתית: שלב 6 ולא שלב 7." in stage["notes_he"]


def test_a_first_quarter_report_has_no_year_to_date_comparison():
    facts = json.loads((FIXTURES / "nvda_q1fy24_companyfacts_min.json").read_text())
    periods = filing_periods(facts, nvda_q1_filing())
    assert periods["year_to_date"] is None and periods["year_to_date_months"] is None
    assert list(report_analysis(periods)["comparisons"]) == ["quarter"]


def test_nvda_revenue_against_the_same_quarter(nvda_q1):
    assert nvda_q1["values"]["revenue"] == (8_288_000_000, 7_192_000_000)
    assert round(nvda_q1["revenue_growth_pct"], 1) == -13.2
    assert nvda_q1["period_ends"] == ("2022-05-01", "2023-04-30")


def test_nvda_revenue_against_the_previous_quarter(nvda_q1):
    previous = nvda_q1["previous_quarter"]
    # the previous quarter was a fourth quarter: full year 26,974 minus nine months 20,923
    assert previous["revenue"] == 6_051_000_000 and previous["end"] == "2023-01-29"
    assert round(previous["revenue_growth_pct"], 1) == 18.9
    full, nine = previous["source"]["values"]
    assert previous["source"]["derived"] == "שנה מלאה פחות תשעה חודשים"
    assert (full["form"], full["value"], nine["form"], nine["value"]) == ("10-K", 26_974_000_000, "10-Q", 20_923_000_000)


def test_nvda_efficiency_adds_cost_of_sales_to_operating_expenses(nvda_q1):
    # (2,857 + 3,563) / 8,288 = 77 cents, against (2,544 + 2,508) / 7,192 = 70 cents
    assert nvda_q1["values"]["costs"] == (2_857_000_000 + 3_563_000_000, 2_544_000_000 + 2_508_000_000)
    assert round(nvda_q1["efficiency_prior"] * 100) == 77
    assert round(nvda_q1["efficiency_current"] * 100) == 70
    assert round(nvda_q1["efficiency_change_points"]) == 7
    source = nvda_q1["sources"]["current"]["costs"]
    assert source["derived"] == "עלות מכר ועוד הוצאות תפעול"
    assert [v["concept"] for v in source["values"]] == ["CostOfRevenue", "OperatingExpenses"]


def test_nvda_operating_expenses_are_taken_as_reported(nvda_q1):
    # the comparable quarter's 3,563 includes a one-time charge; nothing is adjusted (open question for Niv)
    assert nvda_q1["sources"]["prior"]["costs"]["values"][1]["value"] == 3_563_000_000


def test_nvda_net_profit(nvda_q1):
    assert nvda_q1["values"]["net_income"] == (1_618_000_000, 2_043_000_000)
    assert nvda_q1["net_profit"]["text_he"] == "מעבר מרווח נקי של 1.6 מיליארד דולר לרווח נקי של 2 מיליארד דולר"


def test_nvda_guidance_growth(nvda_q1):
    from backend.niv_method import guidance_growth_pct

    current_revenue = nvda_q1["values"]["revenue"][1]
    assert round(guidance_growth_pct(11_000_000_000, current_revenue)) == 53


# ---------- guidance growth ----------

def test_guidance_growth_formula_and_gaps():
    from backend.niv_method import guidance_growth_pct

    assert guidance_growth_pct(900_000, 1_000_000) == pytest.approx(-10)
    assert guidance_growth_pct(1_000_000, 1_000_000) == pytest.approx(0)
    for guidance, revenue in ((None, 100), (100, None), (100, 0), (100, -5)):
        assert guidance_growth_pct(guidance, revenue) is None


# ---------- the costs line: never count the cost of sales twice ----------

def quarter_facts(rows):
    accn = "0000000001-26-000001"
    full = []
    for tag, current, prior in rows:
        if current is not None:
            full.append((tag, "2026-04-01", "2026-06-30", current))
        if prior is not None:
            full.append((tag, "2025-04-01", "2025-06-30", prior))
    return filing_periods(make_facts(accn, full), make_filing(accession=accn))["quarter"]


def test_costs_are_the_sum_when_it_agrees_with_operating_income():
    prior, current = quarter_facts([("Revenues", 1000e6, 800e6), ("CostOfRevenue", 400e6, 350e6),
                                    ("OperatingExpenses", 300e6, 300e6), ("OperatingIncomeLoss", 300e6, 150e6)])
    assert (prior.costs, current.costs) == (650e6, 700e6)
    assert current.sources["costs"]["derived"] == "עלות מכר ועוד הוצאות תפעול"


def test_costs_are_operating_expenses_alone_when_they_include_the_cost_of_sales():
    _, current = quarter_facts([("Revenues", 1000e6, 800e6), ("CostOfRevenue", 400e6, 350e6),
                                ("OperatingExpenses", 700e6, 650e6), ("OperatingIncomeLoss", 300e6, 150e6)])
    assert current.costs == 700e6
    assert current.sources["costs"]["derived"] == "הוצאות התפעול כבר כוללות את עלות המכר"
    assert [v["concept"] for v in current.sources["costs"]["values"]] == ["OperatingExpenses"]


def test_costs_fall_back_to_the_difference_when_the_lines_do_not_add_up():
    # another operating item sits between the two lines and operating income
    _, current = quarter_facts([("Revenues", 1000e6, 800e6), ("CostOfRevenue", 400e6, 350e6),
                                ("OperatingExpenses", 250e6, 250e6), ("OperatingIncomeLoss", 300e6, 150e6)])
    assert current.costs == 700e6
    assert current.sources["costs"]["derived"] == "הכנסות פחות רווח תפעולי"


def test_costs_are_not_guessed_without_an_operating_income_line():
    prior, current = quarter_facts([("Revenues", 1000e6, 800e6), ("CostOfRevenue", 400e6, 350e6),
                                    ("OperatingExpenses", 300e6, 300e6), ("NetIncomeLoss", 50e6, 20e6)])
    assert prior.costs is None and current.costs is None and "costs" not in current.sources
    assert compare(prior, current)["efficiency_current"] is None


def test_reported_total_costs_win_over_everything():
    _, current = quarter_facts([("Revenues", 1000e6, 800e6), ("CostsAndExpenses", 690e6, 640e6),
                                ("CostOfRevenue", 400e6, 350e6), ("OperatingExpenses", 300e6, 300e6),
                                ("OperatingIncomeLoss", 300e6, 150e6)])
    assert current.costs == 690e6 and current.sources["costs"]["derived"] is None


# ---------- the previous quarter, kept apart from the same quarter ----------

def test_previous_quarter_reported_in_its_own_10q(nvda_facts, latest):
    periods = filing_periods(nvda_facts, latest)
    previous = periods["previous_quarter"]
    assert (previous["revenue"], previous["end"]) == (81_615_000_000, "2026-04-26")
    assert previous["source"]["derived"] is None
    assert previous["source"]["values"][0]["role_he"] == "הרבעון הקודם"
    c = report_analysis(periods)["comparisons"]["quarter"]
    assert c["previous_quarter"]["revenue_growth_pct"] == pytest.approx((96_221 / 81_615 - 1) * 100)
    # a different comparison: it never changes the same-quarter numbers or the stage
    assert c["revenue_growth_pct"] == pytest.approx((96_221 / 46_743 - 1) * 100)
    assert (c["stage"]["from_stage"], c["stage"]["to_stage"]) == (6, 7)


def test_previous_quarter_of_a_10k_is_the_third_quarter():
    facts, filing = shifted_year_facts()
    facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        {"start": "2025-07-28", "end": "2025-10-26", "val": 400e6, "accn": "0000000001-25-000007",
         "form": "10-Q", "filed": "2025-11-20"})
    periods = filing_periods(facts, filing)
    assert (periods["previous_quarter"]["revenue"], periods["previous_quarter"]["end"]) == (400e6, "2025-10-26")
    quarter = report_analysis(periods)["comparisons"]["quarter"]
    assert quarter["previous_quarter"]["revenue_growth_pct"] == pytest.approx(25)
    assert "previous_quarter" not in report_analysis(periods)["comparisons"]["annual"]


def test_previous_quarter_missing_is_none(clf):
    # the fixture has no three-month third quarter
    assert clf["previous_quarter"] is None
    assert "previous_quarter" not in report_analysis(clf)["comparisons"]["quarter"]


def test_previous_quarter_under_another_revenue_concept():
    accn = "0000000001-26-000001"
    facts = make_facts(accn, [
        ("Revenues", "2026-04-01", "2026-06-30", 200e6), ("Revenues", "2025-04-01", "2025-06-30", 150e6),
        ("SalesRevenueNet", "2026-01-01", "2026-03-31", 160e6, "0000000001-26-000000"),
    ])
    previous = filing_periods(facts, make_filing(accession=accn))["previous_quarter"]
    assert previous["revenue"] == 160e6 and previous["source"]["values"][0]["concept"] == "SalesRevenueNet"


def test_previous_quarter_ignores_periods_that_do_not_touch_the_current_one():
    accn = "0000000001-26-000001"
    facts = make_facts(accn, [
        ("Revenues", "2026-04-01", "2026-06-30", 200e6), ("Revenues", "2025-04-01", "2025-06-30", 150e6),
        ("Revenues", "2025-10-01", "2025-12-31", 170e6, "0000000001-26-000000"),  # two quarters back
        ("Revenues", "2026-01-01", "2026-06-30", 380e6),  # year to date, overlaps
    ])
    assert filing_periods(facts, make_filing(accession=accn))["previous_quarter"] is None


# ---------- the year to date of a regular quarterly report (Niv, 1.12.2026) ----------
# "Against the same quarter and against the same nine months (in a third quarter)"; Guy: six months in a second.

def test_second_quarter_six_months_against_the_same_six_months(nvda_facts, latest):
    periods = filing_periods(nvda_facts, latest)
    prior, current = periods["year_to_date"]
    assert (prior.revenue, current.revenue) == (90_805_000_000, 177_837_000_000)
    assert (prior.operating_income, current.operating_income) == (50_078_000_000, 117_270_000_000)
    assert (prior.net_income, current.net_income) == (45_197_000_000, 118_010_000_000)
    assert (prior.end, current.end) == ("2025-07-27", "2026-07-26")
    source = current.sources["revenue"]["values"][0]
    assert (source["start"], source["end"], source["accession"]) == ("2026-01-26", "2026-07-26", latest.accession)
    analysis = report_analysis(periods)
    assert list(analysis["comparisons"]) == ["quarter", "year_to_date"]
    c = analysis["comparisons"]["year_to_date"]
    assert c["months"] == 6 and "previous_quarter" not in c
    assert c["revenue_growth_pct"] == pytest.approx((177_837 / 90_805 - 1) * 100)
    assert c["efficiency_prior"] == pytest.approx((90_805 - 50_078) / 90_805)
    assert c["efficiency_current"] == pytest.approx((177_837 - 117_270) / 177_837)
    assert (c["stage"]["from_stage"], c["stage"]["to_stage"]) == (6, 7)
    # the quarter itself is untouched by the new comparison
    assert analysis["comparisons"]["quarter"]["values"]["revenue"] == (46_743_000_000, 96_221_000_000)


def quarterly_facts(start, end, prior_start, prior_end, quarter=("2026-07-01", "2025-07-01"), with_prior=True):
    accn = "0000000001-26-000030"
    rows = [("Revenues", quarter[0], end, 300e6), ("NetIncomeLoss", quarter[0], end, 30e6),
            ("Revenues", quarter[1], prior_end, 250e6), ("NetIncomeLoss", quarter[1], prior_end, -5e6),
            ("Revenues", start, end, 800e6), ("OperatingIncomeLoss", start, end, 90e6), ("NetIncomeLoss", start, end, 60e6)]
    if with_prior:
        rows += [("Revenues", prior_start, prior_end, 600e6), ("OperatingIncomeLoss", prior_start, prior_end, -20e6),
                 ("NetIncomeLoss", prior_start, prior_end, -40e6)]
    return make_facts(accn, rows), make_filing(accession=accn, report_date=end)


def test_third_quarter_nine_months_against_the_same_nine_months():
    periods = filing_periods(*quarterly_facts("2026-01-01", "2026-09-30", "2025-01-01", "2025-09-30"))
    assert periods["year_to_date_months"] == 9
    prior, current = periods["year_to_date"]
    assert (prior.revenue, current.revenue, prior.net_income, current.net_income) == (600e6, 800e6, -40e6, 60e6)
    analysis = report_analysis(periods)
    c = analysis["comparisons"]["year_to_date"]
    assert c["months"] == 9 and (c["stage"]["from_stage"], c["stage"]["to_stage"]) == (4, 6)
    # both placements side by side, nothing chosen between them
    assert (analysis["comparisons"]["quarter"]["stage"]["from_stage"], analysis["comparisons"]["quarter"]["stage"]["to_stage"]) == (4, 6)
    turned = {(h["basis"], h["line"]) for h in analysis["highlights"]}
    assert turned == {("quarter", "net_income"), ("year_to_date", "net_income"), ("year_to_date", "operating_income")}
    assert any(h["text_he"].endswith("בהשוואה המצטברת.") for h in analysis["highlights"])


@pytest.mark.parametrize("start,end,prior_start,prior_end,quarter,months", [
    ("2025-12-28", "2026-06-13", "2024-12-29", "2025-06-14", ("2026-03-22", "2025-03-23"), 6),      # 24 weeks
    ("2025-12-28", "2026-09-05", "2024-12-29", "2025-09-06", ("2026-06-14", "2025-06-15"), 9),      # 36 weeks
    ("2026-02-01", "2026-08-01", "2025-02-02", "2025-08-02", ("2026-05-03", "2025-05-04"), 6),      # a year from February
])
def test_year_to_date_of_fiscal_calendars_that_are_not_the_calendar_year(start, end, prior_start, prior_end, quarter, months):
    periods = filing_periods(*quarterly_facts(start, end, prior_start, prior_end, quarter))
    assert periods["year_to_date_months"] == months
    prior, current = periods["year_to_date"]
    assert (prior.revenue, current.revenue) == (600e6, 800e6) and (prior.end, current.end) == (prior_end, end)
    assert periods["quarter"][1].revenue == 300e6


def test_year_to_date_without_the_comparable_period_shows_what_there_is():
    periods = filing_periods(*quarterly_facts("2026-01-01", "2026-09-30", "2025-01-01", "2025-09-30", with_prior=False))
    prior, current = periods["year_to_date"]
    assert current.revenue == 800e6 and prior.revenue is None and prior.net_income is None
    c = report_analysis(periods)["comparisons"]["year_to_date"]
    assert c["revenue_growth_pct"] is None and c["stage"]["from_stage"] is None


def test_an_annual_report_and_a_report_without_facts_have_no_year_to_date(clf):
    assert clf["year_to_date"] is None and clf["year_to_date_months"] is None
    empty = filing_periods({}, make_filing())
    assert empty["year_to_date"] is None and list(report_analysis(empty)["comparisons"]) == ["quarter"]


# ---------- golden test: Nvidia Q3 FY2024, Niv's numbers from lesson 15 ----------
# Niv called this report "7 to 7". The system agrees on where the report lands (7); where a company
# that was already profitable comes from is still an open question with Niv, so it is not asserted.

NVDA_Q3_FY24 = "0001045810-23-000227"


@pytest.fixture(scope="module")
def nvda_q3():
    facts = json.loads((FIXTURES / "nvda_q3fy24_companyfacts_min.json").read_text())
    filing = make_filing(form="10-Q", accession=NVDA_Q3_FY24, report_date="2023-10-29",
                         filing_date="2023-11-21", cik=1045810, doc="nvda-20231029.htm")
    return report_analysis(filing_periods(facts, filing))


def test_nvda_q3_has_the_quarter_and_the_nine_months(nvda_q3):
    assert list(nvda_q3["comparisons"]) == ["quarter", "year_to_date"]
    assert nvda_q3["comparisons"]["year_to_date"]["months"] == 9


def test_nvda_q3_quarter_matches_niv(nvda_q3):
    q = nvda_q3["comparisons"]["quarter"]
    assert q["values"]["revenue"] == (5_931_000_000, 18_120_000_000)
    assert round(q["revenue_growth_pct"]) == 206
    # (2,754 + 2,576) / 5,931 against (4,720 + 2,983) / 18,120; Niv wrote 89 and 42, "an improvement of 47"
    assert q["values"]["costs"] == (2_754_000_000 + 2_576_000_000, 4_720_000_000 + 2_983_000_000)
    assert (int(q["efficiency_prior"] * 100), int(q["efficiency_current"] * 100)) == (89, 42)
    assert round(q["efficiency_change_points"]) == 47
    assert q["values"]["net_income"] == (680_000_000, 9_243_000_000)
    assert q["net_profit"]["text_he"] == "מעבר מרווח נקי של 680 מיליון דולר לרווח נקי של 9.2 מיליארד דולר"


def test_nvda_q3_nine_months_match_niv(nvda_q3):
    y = nvda_q3["comparisons"]["year_to_date"]
    assert y["values"]["revenue"] == (20_923_000_000, 38_819_000_000)
    # Niv said 85; exact is 85.5
    assert y["revenue_growth_pct"] == pytest.approx(85.53, abs=0.01) and int(y["revenue_growth_pct"]) == 85
    # (9,400 + 8,555) / 20,923 against (11,309 + 8,152) / 38,819; Niv wrote 85 and 50, "35"
    assert y["values"]["costs"] == (9_400_000_000 + 8_555_000_000, 11_309_000_000 + 8_152_000_000)
    assert (int(y["efficiency_prior"] * 100), int(y["efficiency_current"] * 100)) == (85, 50)
    assert int(y["efficiency_change_points"]) == 35
    assert y["values"]["net_income"] == (2_954_000_000, 17_475_000_000)


def test_nvda_q3_previous_quarter_is_separate(nvda_q3):
    previous = nvda_q3["comparisons"]["quarter"]["previous_quarter"]
    assert previous["revenue"] == 13_507_000_000 and round(previous["revenue_growth_pct"]) == 34
    assert "previous_quarter" not in nvda_q3["comparisons"]["year_to_date"]


def test_nvda_q3_lands_at_stage_7_in_both_comparisons(nvda_q3):
    for comparison in nvda_q3["comparisons"].values():
        stage = comparison["stage"]
        assert stage["to_stage"] == 7 and stage["double_digit_growth"] and stage["more_efficient"]
        assert stage["notes_he"] == []
    assert nvda_q3["highlights"] == []


# ---------- golden test: Netflix Q4 2023, the report Niv used for the "joker" (lesson 15) ----------
# The numbers are ordinary; what moved the stock was one line in the highlights about a new, significant,
# long-term source of revenue (advertising). That line is not in XBRL and is not computed here.

NFLX_10K_2023 = "0001065280-24-000030"


@pytest.fixture(scope="module")
def nflx():
    facts = json.loads((FIXTURES / "nflx_fy2023_companyfacts_min.json").read_text())
    filing = make_filing(form="10-K", accession=NFLX_10K_2023, report_date="2023-12-31",
                         filing_date="2024-01-26", cik=1065280, doc="nflx-20231231.htm")
    return report_analysis(filing_periods(facts, filing))


def test_nflx_growth_matches_niv(nflx):
    quarter, annual = nflx["comparisons"]["quarter"], nflx["comparisons"]["annual"]
    assert round(quarter["revenue_growth_pct"]) == 12
    # Niv said 6 for the year; exact is 6.67
    assert annual["revenue_growth_pct"] == pytest.approx(6.67, abs=0.01) and int(annual["revenue_growth_pct"]) == 6


def test_nflx_operating_margin_matches_niv(nflx):
    annual = nflx["comparisons"]["annual"]
    # operating margin 21% against 18% is one minus the efficiency
    assert round((1 - annual["efficiency_current"]) * 100) == 21
    assert round((1 - annual["efficiency_prior"]) * 100) == 18


def test_nflx_without_a_total_expense_line_all_the_lines_are_counted(nflx):
    annual = nflx["comparisons"]["annual"]
    revenue, operating = annual["values"]["revenue"][1], annual["values"]["operating_income"][1]
    # no total line in the filing: revenue minus operating income is the sum of every expense line above it
    assert annual["values"]["costs"][1] == revenue - operating
    assert annual["sources"]["current"]["costs"]["derived"] == "הכנסות פחות רווח תפעולי"


def test_nflx_numbers_alone_do_not_carry_the_joker(nflx):
    assert nflx["highlights"] == []
    for comparison in nflx["comparisons"].values():
        assert comparison["stage"]["joker_checked"] is False


# ---------- stages 6 and 7 need an operating profit as well (Niv, lesson 16; the rule itself is our inference) ----------

SIDE_PROFIT = "יש רווח נקי, אבל בשורה התפעולית החברה עדיין מפסידה. השלב נקבע לפי ההפסד התפעולי."
PRIOR_SIDE_PROFIT = "בתקופה המקבילה היה רווח נקי עם הפסד תפעולי, ולכן היא נספרת בשלב 4."
NO_OPERATING_LINE = "אין נתון רווח תפעולי, אי אפשר לבדוק שהרווח הנקי מגיע מהפעילות."


def test_a_net_profit_over_an_operating_loss_is_not_stage_6():
    assert stage_position(p(100, 120, -20, 15)) == 4
    assert stage_position(p(100, 100, 0, 15)) == 4          # no operating profit is not an operating profit
    s = classify_transition(p(100, 120, -20, -25), p(120, 125, -5, 8))
    assert (s["from_stage"], s["to_stage"]) == (4, 4)
    assert s["notes_he"] == [SIDE_PROFIT]
    assert s["verdict_he"].startswith("ירידה או עמידה באותו שלב")


def test_a_net_profit_over_an_operating_loss_follows_the_rule_of_an_operating_loss():
    # the same rule every operating loss gets: stage 4 only with better efficiency, otherwise stage 3
    s = classify_transition(p(100, 110, -10, -25), p(120, 140, -20, 8))
    assert (s["from_stage"], s["to_stage"]) == (4, 3) and s["notes_he"] == [SIDE_PROFIT]


def test_a_growing_net_profit_over_an_operating_loss_is_not_stage_7():
    s = classify_transition(p(100, 80, 20, 10), p(120, 125, -5, 20))
    assert s["from_stage"] == 6 and s["to_stage"] < 6 and SIDE_PROFIT in s["notes_he"]
    assert "לא מעניינת ללונג" in s["verdict_he"]


def test_from_a_net_profit_over_an_operating_loss_to_both_profits_is_a_jump_to_stage_6():
    # the net profit is lower than before, and it is still the first period with both profits
    s = classify_transition(p(100, 105, -5, 8), p(120, 100, 20, 6))
    assert (s["from_stage"], s["to_stage"]) == (4, 6)
    assert s["verdict_he"] == "קפיצה של 2 שלבים בבת אחת."
    assert s["notes_he"] == [PRIOR_SIDE_PROFIT]


def test_without_an_operating_line_the_stage_stays_and_the_page_says_it_was_not_checked():
    assert stage_position(p(100, None, None, 15)) == 6
    turn = classify_transition(p(100, None, None, -5), p(120, None, None, 8))
    assert (turn["from_stage"], turn["to_stage"]) == (4, 6) and turn["notes_he"][0] == NO_OPERATING_LINE
    grew = classify_transition(p(100, None, None, 10), p(120, None, None, 20))
    assert (grew["from_stage"], grew["to_stage"]) == (6, 7) and grew["notes_he"][0] == NO_OPERATING_LINE
    assert NO_OPERATING_LINE not in classify_transition(p(100, 80, 20, 10), p(120, 90, 30, 20))["notes_he"]
    # a loss needs no such check
    assert NO_OPERATING_LINE not in classify_transition(p(100, None, None, -5), p(120, None, None, -2))["notes_he"]


# ---------- golden test: Palantir, a net profit over an operating loss in Q4 2022 (Niv, lesson 16) ----------

PLTR_10K_2022 = ("10-K", "0001321655-23-000011", "2022-12-31", "2023-02-21", "pltr-20221231.htm")
PLTR_10Q_Q1_2023 = ("10-Q", "0001321655-23-000044", "2023-03-31", "2023-05-09", "pltr-20230331.htm")
PLTR_10K_2023 = ("10-K", "0001321655-24-000022", "2023-12-31", "2024-02-20", "pltr-20231231.htm")


@pytest.fixture(scope="module")
def pltr():
    facts = json.loads((FIXTURES / "pltr_fy2022_fy2023_companyfacts_min.json").read_text())

    def periods(form, accession, report_date, filing_date, doc):
        return filing_periods(facts, make_filing(form=form, accession=accession, report_date=report_date,
                                                 filing_date=filing_date, cik=1321655, doc=doc))
    return {"k22": periods(*PLTR_10K_2022), "q1": periods(*PLTR_10Q_Q1_2023), "k23": periods(*PLTR_10K_2023)}


def test_pltr_q4_2022_has_a_net_profit_and_an_operating_loss(pltr):
    quarter = pltr["k22"]["quarter"][1]
    # full year minus nine months: -161.2 - (-143.4) and -371.1 - (-404.6), in millions
    assert round(quarter.operating_income / 1e6, 1) == -17.8
    assert round(quarter.net_income / 1e6, 1) == 33.5


def test_pltr_q4_2022_stays_at_stage_4(pltr):
    stage = report_analysis(pltr["k22"])["comparisons"]["quarter"]["stage"]
    assert (stage["from_stage"], stage["to_stage"]) == (4, 4)
    assert SIDE_PROFIT in stage["notes_he"]
    assert stage["verdict_he"].startswith("ירידה או עמידה באותו שלב")


def test_pltr_from_q4_2022_to_q1_2023_is_a_jump_from_4_to_6(pltr):
    # the comparison Niv made in class: the quarter right before the homework quarter
    s = classify_transition(pltr["k22"]["quarter"][1], pltr["q1"]["quarter"][1])
    assert (s["from_stage"], s["to_stage"]) == (4, 6)
    assert s["verdict_he"] == "קפיצה של 2 שלבים בבת אחת."
    assert PRIOR_SIDE_PROFIT in s["notes_he"]


def test_pltr_q4_2023_against_q4_2022_is_a_jump_from_4_to_6(pltr):
    stage = report_analysis(pltr["k23"])["comparisons"]["quarter"]["stage"]
    assert (stage["from_stage"], stage["to_stage"]) == (4, 6)
    assert stage["notes_he"] == [PRIOR_SIDE_PROFIT]


def test_pltr_comparisons_with_both_lines_on_the_same_side_are_unchanged(pltr):
    homework = report_analysis(pltr["q1"])["comparisons"]["quarter"]["stage"]      # the homework: against Q1 2022
    assert (homework["from_stage"], homework["to_stage"], homework["notes_he"]) == (4, 6, [])
    year_2022 = report_analysis(pltr["k22"])["comparisons"]["annual"]["stage"]
    assert (year_2022["from_stage"], year_2022["to_stage"], year_2022["notes_he"]) == (4, 4, [])
    year_2023 = report_analysis(pltr["k23"])["comparisons"]["annual"]["stage"]
    assert (year_2023["from_stage"], year_2023["to_stage"], year_2023["notes_he"]) == (4, 6, [])
