"""The card "what we will check in the next report": up to three questions, each resting on numbers of this report."""
import copy
import itertools
import re

import pytest

from backend import next_report as nr
from backend.next_report import build_next_report, clean_next_report
from backend.niv_method import PeriodPL, compare
from tests.test_accounts import main_of, saved_page
from tests.test_guidance_page import AROUND, HIGHER, page, release, signed_in
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, text_of
from tests.test_reaction_page import frozen_today  # noqa: F401

B = 1_000_000_000
M = 1_000_000


def comparison(prior=(100, 68.4, 31.6, 27.5), current=(111.7, 76.96, 34.74, 30.7), unit=B, origin=...):
    """A real `compare()` result from two periods given as (revenue, costs, operating income, net income).

    `origin` is the stage of a year ago as the page knows it: left out, the comparison is placed alone;
    None, the stage it came from is not known."""
    def period(label, values):
        return PeriodPL(label, *(None if v is None else v * unit for v in values))
    if origin is ...:
        return compare(period("prior", prior), period("current", current))
    return compare(period("prior", prior), period("current", current), origin)


def reading(basis="quarter", start=7, end=7, floor=None):
    """The reading section of a stored page, as far as the card looks at it: the first comparison and its stage."""
    return {"comparisons": [{"basis": basis, "stage": {"from": start, "to": end, "from_min": floor}}]}


def reading_of(c, basis="quarter"):
    stage = c["stage"]
    return reading(basis, stage["from_stage"], stage["to_stage"], stage.get("from_at_least"))


def card(c, basis="quarter", guidance=None):
    return build_next_report({"comparisons": [{"basis": basis}]}, {"comparisons": {basis: c}}, None, guidance)


def lines(c, basis="quarter", guidance=None):
    out = card(c, basis, guidance)
    return [(line["key"], line["label"], line["question"], line["basis"]) for line in out["lines"]] if out else []


def shown_guidance(low="5.8", high="6.3", revenue="6.055", **extra):
    return {"status": "found", "low": low, "high": high, "middle": "6.05" if high else None, "unit_he": "מיליארד דולר",
            "floor": False, "reported": {"revenue": revenue, "end": "30.09.2026"}} | extra


# ---------- the three lines ----------

def test_a_company_at_the_top_without_guidance_is_asked_about_growth_efficiency_and_net_profit():
    # the example shown to Guy on 21.12.2026 (Apple): growth of 11.7%, expenses from 68.4 to 68.9, net profit from 27.5 to 30.7
    assert lines(comparison()) == [
        ("growth", "צמיחה", "האם ההכנסות ממשיכות לגדול בקצב דו-ספרתי?", "ברבעון הזה הן גדלו ב-11.7% מול הרבעון המקביל אשתקד."),
        ("efficiency", "התייעלות", "האם ההוצאות חוזרות לרדת?", "ברבעון הזה הן עלו מ-68.4 ל-68.9 דולר על כל 100 דולר הכנסות."),
        ("net_income", "רווח נקי", "האם הרווח הנקי ממשיך לגדול?", "ברבעון הזה הוא גדל מ-27.5 ל-30.7 מיליארד דולר."),
    ]


def test_with_guidance_on_the_page_the_first_line_asks_guys_question_about_it():
    # Texas Instruments, 21.10.2026: Guy, 22.12.2026, "to see whether it met the expectations (and by how much) and the guidance onward"
    first = lines(comparison(), guidance=shown_guidance())[0]
    assert first == ("guidance", "צפי", "האם החברה עומדת בצפי, בכמה, ומה הצפי להמשך?",
                     "היא צופה הכנסות של 5.8 עד 6.3 מיליארד דולר ברבעון הבא, מול 6.055 מיליארד דולר ברבעון שדווח.")
    # the growth of this quarter is not asked a second time: one line for the revenue
    assert [key for key, *_ in lines(comparison(), guidance=shown_guidance())] == ["guidance", "efficiency", "net_income"]


@pytest.mark.parametrize("block, expects", [
    (shown_guidance(low="65.0", high=None, revenue="57.0"), "של 65.0 מיליארד דולר ברבעון הבא, מול 57.0 מיליארד דולר ברבעון שדווח."),
    (shown_guidance(low="65.0", high=None, revenue="57.0", floor=True), "של לפחות 65.0 מיליארד דולר ברבעון הבא"),
    (shown_guidance(low="880", high="920", revenue="991.3", unit_he="מיליון דולר"), "של 880 עד 920 מיליון דולר ברבעון הבא, מול 991.3 מיליון דולר"),
])
def test_the_guidance_is_written_as_the_block_writes_it(block, expects):
    assert expects in lines(comparison(), guidance=block)[0][3]


@pytest.mark.parametrize("block", [
    None, {}, {"status": "none"}, {"status": "unclear"}, {"status": "unchecked", "low": "5.8", "unit_he": "מיליארד דולר"},
    {"status": "unavailable"}, shown_guidance(low=None), shown_guidance(reported={}), shown_guidance(unit_he=None),
    shown_guidance(reported=None), shown_guidance(low=5.8),
])
def test_without_a_figure_on_the_page_the_first_line_is_about_the_growth(block):
    assert lines(comparison(), guidance=block)[0][0] == "growth"


@pytest.mark.parametrize("current_revenue, question, basis", [
    (250, "האם ההכנסות ממשיכות לגדול בקצב דו-ספרתי?", "ברבעון הזה הן יותר מהוכפלו מול הרבעון המקביל אשתקד."),
    (110, "האם ההכנסות ממשיכות לגדול בקצב דו-ספרתי?", "ברבעון הזה הן גדלו ב-10.0% מול הרבעון המקביל אשתקד."),
    (109.96, "האם ההכנסות ממשיכות לגדול בקצב דו-ספרתי?", "ברבעון הזה הן גדלו ב-10.0% מול הרבעון המקביל אשתקד."),
    (104.2, "האם הצמיחה מגיעה לקצב דו-ספרתי?", "ברבעון הזה ההכנסות גדלו ב-4.2% מול הרבעון המקביל אשתקד."),
    (100.03, "האם ההכנסות חוזרות לגדול?", "ברבעון הזה הן כמעט לא השתנו מול הרבעון המקביל אשתקד."),
    (96.9, "האם ההכנסות חוזרות לגדול?", "ברבעון הזה הן ירדו ב-3.1% מול הרבעון המקביל אשתקד."),
])
def test_the_growth_question_follows_the_growth_of_this_report(current_revenue, question, basis):
    c = comparison(current=(current_revenue, 70, 30, 30.7))
    assert lines(c)[0] == ("growth", "צמיחה", question, basis)


@pytest.mark.parametrize("costs, question, basis", [
    ((70, 72.6), "האם ההוצאות ממשיכות לרדת?", "ברבעון הזה הן ירדו מ-70.0 ל-65.0 דולר על כל 100 דולר הכנסות."),
    ((68.4, 76.96), "האם ההוצאות חוזרות לרדת?", "ברבעון הזה הן עלו מ-68.4 ל-68.9 דולר על כל 100 דולר הכנסות."),
    ((70, 78.2), "האם ההוצאות מתחילות לרדת?", "ברבעון הזה הן נשארו 70.0 דולר על כל 100 דולר הכנסות."),
])
def test_the_efficiency_question_follows_the_expenses_of_this_report(costs, question, basis):
    c = comparison(prior=(100, costs[0], 30, 27.5), current=(111.7, costs[1], 34, 30.7))
    assert lines(c)[1] == ("efficiency", "התייעלות", question, basis)


def test_a_line_whose_number_is_missing_is_not_written():
    c = comparison(prior=(100, None, 30, 27.5), current=(111.7, None, 34, 30.7))
    assert [key for key, *_ in lines(c)] == ["growth", "net_income"]
    c = comparison(prior=(100, 70, 30, 27.5), current=(111.7, 76, 34, None))
    assert [key for key, *_ in lines(c)] == ["growth", "efficiency"]
    assert card(None) is None and build_next_report(None, None, None) is None
    assert build_next_report({"comparisons": [{"basis": "quarter"}]}, {"comparisons": {}}, None) is None


# ---------- the profit line: the next thing the model asks of the company ----------

@pytest.mark.parametrize("prior, current, expected", [
    # a net profit that grew (stage 7): does it keep growing
    ((100, 70, 30, 27.5), (120, 80, 40, 30.7),
     ("net_income", "רווח נקי", "האם הרווח הנקי ממשיך לגדול?", "ברבעון הזה הוא גדל מ-27.5 ל-30.7 מיליארד דולר.")),
    # grew by less than the amounts can show
    ((100, 70, 30, 27.51), (120, 80, 40, 27.54),
     ("net_income", "רווח נקי", "האם הרווח הנקי ממשיך לגדול?", "ברבעון הזה הוא גדל מעט, ל-27.5 מיליארד דולר.")),
    # a net profit with nothing to set it against: the report does not show that it grew, so "keeps" is not said
    ((100, 70, 30, None), (120, 80, 40, 5),
     ("net_income", "רווח נקי", "האם הרווח הנקי גדל?", "ברבעון הזה הוא היה 5 מיליארד דולר.")),
    # the first net profit (stage 6): is it kept
    ((100, 90, 10, -3), (120, 100, 20, 5),
     ("net_income", "רווח נקי", "האם הרווח הנקי נשמר וגדל?", "ברבעון הזה החברה עברה מהפסד נקי של 3 מיליארד דולר לרווח נקי של 5 מיליארד דולר.")),
    ((100, 90, 10, 0), (120, 100, 20, 5),
     ("net_income", "רווח נקי", "האם הרווח הנקי נשמר וגדל?", "ברבעון הזה החברה עברה לרווח נקי של 5 מיליארד דולר.")),
    # a net profit that did not grow, or fell
    ((100, 70, 30, 27.5), (120, 80, 40, 27.5),
     ("net_income", "רווח נקי", "האם הרווח הנקי חוזר לגדול?", "ברבעון הזה הוא נשאר 27.5 מיליארד דולר.")),
    ((100, 70, 30, 27.5), (120, 80, 40, 20),
     ("net_income", "רווח נקי", "האם הרווח הנקי חוזר לגדול?", "ברבעון הזה הוא ירד מ-27.5 ל-20 מיליארד דולר.")),
    # an operating profit that is not yet a net profit (stage 5)
    ((100, 105, -5, -8), (120, 115, 5, -2),
     ("net_income", "רווח נקי", "האם הרווח התפעולי הופך לרווח נקי?", "ברבעון הזה היה רווח תפעולי של 5 מיליארד דולר, והפסד נקי של 2 מיליארד דולר.")),
    ((100, 105, -5, -8), (120, 115, 5, 0),
     ("net_income", "רווח נקי", "האם הרווח התפעולי הופך לרווח נקי?", "ברבעון הזה היה רווח תפעולי של 5 מיליארד דולר, בלי רווח נקי.")),
    # an operating loss that shrank (stage 4): does it keep shrinking
    ((100, 130, -30, -32), (120, 140, -20, -22),
     ("operating_income", "רווח תפעולי", "האם ההפסד התפעולי ממשיך להצטמצם?", "ברבעון הזה הוא קטן מ-30 ל-20 מיליארד דולר.")),
    # an operating profit that turned into an operating loss
    ((100, 95, 5, -2), (120, 130, -10, -12),
     ("operating_income", "רווח תפעולי", "האם החברה חוזרת לרווח תפעולי?", "ברבעון הזה היא עברה מרווח תפעולי של 5 מיליארד דולר להפסד תפעולי של 10 מיליארד דולר.")),
    # a net profit beside an operating loss (Niv, lesson 16): not from the business itself
    ((100, 130, -30, -32), (120, 140, -20, 4),
     ("operating_income", "רווח תפעולי", "האם הרווח מגיע גם מהפעילות עצמה?", "ברבעון הזה היה רווח נקי של 4 מיליארד דולר, לצד הפסד תפעולי של 20 מיליארד דולר.")),
    ((100, 100, 0, 3), (120, 120, 0, 4),
     ("operating_income", "רווח תפעולי", "האם הרווח מגיע גם מהפעילות עצמה?", "ברבעון הזה היה רווח נקי של 4 מיליארד דולר, בלי רווח תפעולי.")),
    # a company that left a profit behind
    ((100, 70, 30, 27.5), (120, 125, -5, -6),
     ("net_income", "רווח נקי", "האם החברה חוזרת לרווח נקי?", "ברבעון הזה היא עברה מרווח נקי של 27.5 מיליארד דולר להפסד נקי של 6 מיליארד דולר.")),
    ((100, 70, 30, 20), (120, 80, 40, 0),
     ("net_income", "רווח נקי", "האם החברה חוזרת לרווח נקי?", "ברבעון הזה אין רווח נקי, אחרי רווח נקי של 20 מיליארד דולר אשתקד.")),
])
def test_the_profit_question_follows_what_the_profit_lines_did(prior, current, expected):
    assert lines(comparison(prior, current))[-1] == expected


def test_a_fall_to_no_net_profit_is_said_in_the_period_of_the_comparison():
    c = comparison((100, 70, 30, 20), (120, 80, 40, 0))
    assert lines(c, "annual")[-1][3] == "בשנה הזאת אין רווח נקי, אחרי רווח נקי של 20 מיליארד דולר אשתקד."
    assert lines(c, "year_to_date")[-1][3] == "מתחילת השנה אין רווח נקי, אחרי רווח נקי של 20 מיליארד דולר אשתקד."
    for basis in ("quarter", "annual", "year_to_date"):
        assert not any("רבעון" in said for *_, said in lines(c, basis)) or basis == "quarter"


def test_amounts_in_different_units_are_each_written_with_their_unit():
    c = comparison((100, 70, 30, 0.9), (120, 80, 40, 1.4))            # 900 million dollars to 1.4 billion dollars
    assert lines(c)[-1][3] == "ברבעון הזה הוא גדל מ-900 מיליון דולר ל-1.4 מיליארד דולר."


def test_an_operating_loss_is_said_the_way_it_moved():
    shrank = comparison((100, 110, -10, -12), (130, 135, -5.0, -6))       # more efficient: stage 4
    assert lines(shrank)[-1][2:] == ("האם ההפסד התפעולי ממשיך להצטמצם?", "ברבעון הזה הוא קטן מ-10 ל-5 מיליארד דולר.")
    grew = comparison((100, 104, -4, -30), (130, 150, -20, -22), origin=4)   # was at stage 4 a year ago: not at the start
    assert lines(grew)[-1][2:] == ("האם ההפסד התפעולי מצטמצם?", "ברבעון הזה הוא גדל מ-4 ל-20 מיליארד דולר.")
    same = comparison((100, 120.04, -20.04, -22), (130, 150, -20, -22), origin=4)
    assert lines(same)[-1][2:] == ("האם ההפסד התפעולי מצטמצם?", "ברבעון הזה הוא נשאר סביב 20 מיליארד דולר.")
    alone = nr._profit_line({"values": {"net_income": (None, -22 * B), "operating_income": (None, -20 * B)}}, "ברבעון הזה")
    assert (alone["question"], alone["basis"]) == ("האם ההפסד התפעולי מצטמצם?", "ברבעון הזה הוא היה 20 מיליארד דולר.")


@pytest.mark.parametrize("net, expected", [
    ((-10, -6), ("net_income", "רווח נקי", "האם ההפסד הנקי ממשיך להצטמצם?", "ברבעון הזה הוא קטן מ-10 ל-6 מיליארד דולר.")),
    ((-6, -10), ("net_income", "רווח נקי", "האם ההפסד הנקי מצטמצם?", "ברבעון הזה הוא גדל מ-6 ל-10 מיליארד דולר.")),
    ((None, -10), ("net_income", "רווח נקי", "האם ההפסד הנקי מצטמצם?", "ברבעון הזה הוא היה 10 מיליארד דולר.")),
    # a known zero is not a missing number: there is no net profit, and the line says so
    ((-5, 0), ("net_income", "רווח נקי", "האם מגיע רווח נקי?", "ברבעון הזה לא היה רווח נקי.")),
])
def test_without_an_operating_line_the_question_is_about_the_net_line(net, expected):
    for operating in ((None, None), (0, 0)):
        values = {"net_income": tuple(None if v is None else v * B for v in net),
                  "operating_income": tuple(None if v is None else v * B for v in operating)}
        if net[1] == 0 or operating == (None, None):
            assert tuple(nr._profit_line({"values": values}, "ברבעון הזה").values()) == expected


def test_an_amount_too_small_to_write_is_not_written_as_zero():
    tiny = nr._profit_line({"values": {"net_income": (-0.2 * M, 0.3 * M), "operating_income": (1 * M, 2 * M)}}, "ברבעון הזה")
    assert tiny is None
    first = nr._revenue_line({"values": {"revenue": (0, 0.3 * M)}, "revenue_growth_pct": None}, "ברבעון הזה", "")
    assert (first["question"], first["basis"]) == ("האם ההכנסות ממשיכות לגדול?", "ברבעון הזה הן היו פחות ממיליון דולר.")
    for c in (comparison((0.2, 0.9, -0.7, -0.7), (0.3, 0.7, -0.4, -0.4), unit=M, origin=4),
              comparison((300, 250, 50, 0.3), (400, 300, 100, 0.4), unit=M)):
        assert not any(" 0 מיליון" in said for *_, said in lines(c))


# ---------- a company at the start of the road ----------

def test_a_company_at_the_start_gets_the_revenue_line_only():
    # Rivian, the third quarter of 2021: first revenue of 1 million dollars, nothing a year earlier
    first_revenue = comparison((0, 288, -288, -288), (1, 1777, -1776, -1233), unit=M)
    assert first_revenue["stage"]["to_stage"] == 3
    assert lines(first_revenue) == [("revenue", "הכנסות", "האם ההכנסות ממשיכות לגדול?", "ברבעון הזה הן היו 1 מיליון דולר.")]
    before_revenue = comparison((0, 50, -50, -50), (0, 80, -80, -80), unit=M)
    assert before_revenue["stage"]["to_stage"] == 1
    assert lines(before_revenue) == [("revenue", "הכנסות", "האם מתחילות להגיע הכנסות?", "ברבעון הזה לא היו הכנסות.")]
    # a loss that is not shrinking, with revenue growing: stage 3, and still nothing is asked about expenses or profit
    early = comparison((100, 180, -80, -80), (160, 300, -140, -140), unit=M, origin=3)
    assert early["stage"]["to_stage"] == 3 and [key for key, *_ in lines(early)] == ["growth"]


def test_revenue_with_nothing_to_set_it_against_is_not_said_to_keep_growing():
    unknown = nr._revenue_line({"values": {"revenue": (None, 1 * B)}, "revenue_growth_pct": None}, "ברבעון הזה", "")
    assert (unknown["key"], unknown["question"], unknown["basis"]) == ("revenue", "האם ההכנסות גדלות?", "ברבעון הזה הן היו 1 מיליארד דולר.")
    nothing = nr._revenue_line({"values": {"revenue": (None, 0)}, "revenue_growth_pct": None}, "ברבעון הזה", "")
    assert (nothing["question"], nothing["basis"]) == ("האם מתחילות להגיע הכנסות?", "ברבעון הזה לא היו הכנסות.")
    assert nr._revenue_line({"values": {"revenue": (None, -5 * M)}, "revenue_growth_pct": None}, "ברבעון הזה", "") is None


def test_a_company_that_fell_to_the_low_stages_is_asked_everything():
    # a profit a year ago and a loss now: it is not at the start of the road (lesson 17: the exemption is for the start only)
    fell = comparison((100, 70, 30, 27.5), (90, 99, -9, -10))
    assert fell["stage"]["to_stage"] == 3
    assert [key for key, *_ in lines(fell)] == ["growth", "efficiency", "net_income"]
    # the same when the stage it came from is not known, and its profit of a year ago proves it stood higher
    unknown = comparison((100, 70, 30, 27.5), (90, 99, -9, -10), origin=None)
    assert unknown["stage"]["from_stage"] is None and unknown["stage"]["from_at_least"] == 6 and unknown["stage"]["to_stage"] == 3
    assert [key for key, *_ in lines(unknown)] == ["growth", "efficiency", "net_income"]


# ---------- the comparison the card speaks about ----------

@pytest.mark.parametrize("basis, period, against", [
    ("quarter", "ברבעון הזה", "מול הרבעון המקביל אשתקד"), ("announced", "ברבעון הזה", "מול הרבעון המקביל אשתקד"),
    ("annual", "בשנה הזאת", "מול השנה הקודמת"), ("year_to_date", "מתחילת השנה", "מול התקופה המקבילה אשתקד"),
])
def test_the_period_is_named_as_the_comparison_the_page_opens_with(basis, period, against):
    c = comparison()
    if basis == "announced":
        out = build_next_report({"comparisons": [{"basis": "announced"}]}, None, {"comparison": c})
    else:
        out = card(c, basis)
    assert out["lines"][0]["basis"] == f"{period} הן גדלו ב-11.7% {against}."
    assert all(line["basis"].startswith(period) for line in out["lines"])


def _grid():
    revenues = ((100, 250), (100, 111.7), (100, 104), (100, 100), (100, 90), (0, 1), (0, 0), (None, 100), (None, 0))
    costs = ((70, 60), (70, 80), (70, 70), (None, None))
    profits = ((30, 40, 27, 30), (30, 40, 27, 20), (-5, 5, -8, -2), (-30, -20, -32, -22), (-30, -20, -32, 4),
               (30, -5, 27, -6), (10, 20, -3, 5), (None, None, None, None), (None, None, 5, 7), (None, None, -5, -7),
               (None, None, -7, -5), (30, 40, 27, 0), (30, 40, None, 5), (5, -10, -2, -12), (0, 0, 3, 4), (None, None, -5, 0),
               (30, 40, 27.51, 27.54), (30, 40, 27.54, 27.51), (30, 40, 0.9, 1.4), (-4, -20, -30, -22))
    for (r0, r1), (c0, c1), (o0, o1, n0, n1) in itertools.product(revenues, costs, profits):
        yield (r0, c0, o0, n0), (r1, c1, o1, n1)


# a question that says "keeps" rests on a sentence that shows the move itself
_KEEPS = {"ממשיכות לגדול": ("גדלו", "הוכפלו", "הן היו"), "ממשיך לגדול": ("גדל",), "ממשיכות לרדת": ("ירדו",),
          "ממשיך להצטמצם": ("קטן",)}


_TRAILS = (None, [], [(0.7, 0.72)], [(0.7, 0.69)], [(0.7, 0.72), (0.7, 0.69)], [(0.7, 0.69)] * 9, [(0.7, 0.7)])


@pytest.mark.parametrize("prior, current", list(_grid()))
def test_every_line_is_one_question_in_the_products_words(prior, current):
    for basis, guidance, origin in itertools.product(("quarter", "annual", "year_to_date"), (None, shown_guidance()), (..., 4)):
        c = comparison(prior, current, origin=origin)
        c["efficiency_before"] = _TRAILS[(len(basis) + (origin == 4) + (guidance is None) + int(sum(v or 0 for v in current))) % len(_TRAILS)]
        out = card(c, basis, guidance)
        if out is None:
            continue
        assert 1 <= len(out["lines"]) <= 3
        subjects = [("revenue" if line["key"] in nr.REVENUE_KEYS else line["key"]) for line in out["lines"]]
        assert len(set(subjects)) == len(subjects)
        for line in out["lines"]:
            assert line["question"].startswith("האם") and line["question"].endswith("?") and line["question"].count("?") == 1
            assert line["basis"].endswith(".") and "?" not in line["basis"]
            text = f'{line["label"]} {line["question"]} {line["basis"]}'
            assert not any(word in text for word in (*FORBIDDEN_WORDS, *LEAKS))
            assert not any(mark in text for mark in ("—", "–", "None", "nan", "inf", "  ", " 0 מיליון"))
            assert not re.search(r"\d-\d", text) and "-מ" not in text       # no negative amount is written with a sign
            if basis != "quarter" and line["key"] != "guidance":
                assert "רבעון" not in line["basis"]                          # a year is never called a quarter
            if basis != "quarter":
                assert "ברצף" not in line["basis"] and "הקודם" not in line["basis"]   # the run belongs to a quarterly comparison
            for keeps, moves in _KEEPS.items():
                if keeps in line["question"]:
                    assert any(move in line["basis"] for move in moves), line
            if line["question"] == nr.Q_REVENUE_KEEPS:
                assert prior[0] == 0                                         # "keeps growing" from nothing a year ago only
        # the card as it is built is the card that a saved analysis gives back
        assert clean_next_report(copy.deepcopy(out), guidance, reading_of(c, basis)) == out


# ---------- a stored card ----------

GROWTH = {"key": "growth", "label": "צמיחה", "question": nr.Q_GROWTH_KEEPS,
          "basis": "ברבעון הזה הן גדלו ב-11.7% מול הרבעון המקביל אשתקד."}
EXPENSES = {"key": "efficiency", "label": "התייעלות", "question": nr.Q_EXPENSES_RETURN,
            "basis": "ברבעון הזה הן עלו מ-68.4 ל-68.9 דולר על כל 100 דולר הכנסות."}
NET = {"key": "net_income", "label": "רווח נקי", "question": nr.Q_NET_KEEPS,
       "basis": "ברבעון הזה הוא גדל מ-27.5 ל-30.7 מיליארד דולר."}
OPERATING = {"key": "operating_income", "label": "רווח תפעולי", "question": nr.Q_OPERATING_LOSS_KEEPS,
             "basis": "ברבעון הזה הוא קטן מ-983 ל-881 מיליון דולר."}
REVENUE = {"key": "revenue", "label": "הכנסות", "question": nr.Q_REVENUE_GROWS, "basis": "ברבעון הזה הן היו 1 מיליארד דולר."}


def test_a_stored_card_comes_back_as_it_was():
    out = card(comparison(), guidance=shown_guidance())
    assert clean_next_report(copy.deepcopy(out), shown_guidance(), reading()) == out
    assert set(out) == {"lines"} and all(set(line) == {"key", "label", "question", "basis"} for line in out["lines"])
    assert clean_next_report({"lines": [GROWTH, EXPENSES, NET]}, None, reading())["lines"] == [GROWTH, EXPENSES, NET]


@pytest.mark.parametrize("stored", [None, "x", 7, [], {}, {"lines": "האם"}, {"lines": {"0": {}}}, {"lines": []},
                                    {"lines": [None, "x", 3, [], {}, {"key": []}, {"key": {}}]}])
def test_something_else_in_the_place_of_the_card_is_not_shown(stored):
    assert clean_next_report(stored, None, reading()) is None


@pytest.mark.parametrize("view", [None, {}, "x", {"comparisons": []}, {"comparisons": [{"basis": "other"}]},
                                  {"comparisons": [{"basis": ["quarter"]}]}])
def test_a_stored_card_is_not_shown_without_the_comparison_it_speaks_about(view):
    assert clean_next_report({"lines": [GROWTH, EXPENSES, NET]}, shown_guidance(), view) is None


def test_the_stored_line_about_the_guidance_is_written_again_from_the_block_beside_it():
    edited = {"lines": [{"key": "guidance", "label": "צפי", "question": "האם לקנות?", "basis": "היא צופה הכנסות של 99 מיליארד דולר."}]}
    back = clean_next_report(edited, shown_guidance(), reading())
    assert back["lines"] == [nr.guidance_line(shown_guidance())] and "99" not in back["lines"][0]["basis"]
    # without a figure on the page the line says nothing, and is dropped
    for missing in (None, {"status": "none"}, {"status": "unchecked"}):
        assert clean_next_report(copy.deepcopy(edited), missing, reading()) is None


@pytest.mark.parametrize("changes", [
    {"key": "other"}, {"key": None}, {"key": 5},
    {"label": "צפי"}, {"label": "רווח נקי"}, {"label": None},                                 # a label of another line
    {"question": "ההכנסות גדלו."}, {"question": "האם ההכנסות גדלו"}, {"question": 5}, {"question": "האם?"},
    {"question": "האם כדאי? האם Buy, קנייה?"}, {"question": "האםXYZ None Traceback?"},        # not one of the card's own questions
    {"question": nr.Q_NET_KEEPS}, {"question": nr.Q_EXPENSES_KEEP},                            # a question of another line
    {"question": nr.Q_GROWTH_RETURNS}, {"question": nr.Q_GROWTH_REACHES},                      # a question that the sentence under it does not go with
    {"question": nr.Q_GROWTH_KEEPS + " "}, {"question": "האם " + "א" * 400 + "?"},
    {"basis": ""}, {"basis": "   "}, {"basis": None}, {"basis": "א" * 5000},
    {"basis": "המלצה: Sell 999% <img src=x>"}, {"basis": "ברבעון הזה הן גדלו ב-11.7% מול הרבעון המקביל אשתקד. המלצה: קנייה."},
    {"basis": "ברבעון הזה הן גדלו ב-11.7% מול הרבעון המקביל אשתקד.\u202e"}, {"basis": " ברבעון הזה הן גדלו ב-11.7% מול הרבעון המקביל אשתקד."},
    {"basis": "ברבעון הזה הן גדלו ב-None% מול הרבעון המקביל אשתקד."}, {"basis": "ברבעון הזה הן גדלו ב--5% מול הרבעון המקביל אשתקד."},
    {"basis": "בשנה הזאת הן גדלו ב-11.7% מול השנה הקודמת."},                                   # the words of another comparison
])
def test_a_stored_line_is_kept_only_when_it_is_one_the_card_can_write(changes):
    assert clean_next_report({"lines": [GROWTH]}, None, reading())["lines"] == [GROWTH]
    assert clean_next_report({"lines": [GROWTH | changes]}, None, reading()) is None
    # a line that is not the card's own is dropped alone: the lines beside it stay
    assert clean_next_report({"lines": [GROWTH | changes, EXPENSES]}, None, reading())["lines"] == [EXPENSES]


def test_a_stored_line_speaks_in_the_period_of_the_comparison_on_the_page():
    yearly = GROWTH | {"basis": "בשנה הזאת הן גדלו ב-11.7% מול השנה הקודמת."}
    assert clean_next_report({"lines": [yearly]}, None, reading("annual"))["lines"] == [yearly]
    assert clean_next_report({"lines": [GROWTH]}, None, reading("annual")) is None
    assert clean_next_report({"lines": [GROWTH]}, None, reading("announced"))["lines"] == [GROWTH]


def test_nothing_beside_the_four_fields_comes_back():
    back = clean_next_report({"lines": [GROWTH | {"url": "https://example.com", "html": "<b>x</b>"}], "more": 1}, None, reading())
    assert back == {"lines": [GROWTH]}


def test_a_stored_card_holds_one_line_for_each_subject_and_three_at_most():
    twice = {"lines": [GROWTH, REVENUE, EXPENSES, EXPENSES, NET, OPERATING]}
    assert clean_next_report(twice, None, reading())["lines"] == [GROWTH, EXPENSES, NET]
    both = {"lines": [OPERATING, NET, GROWTH]}
    assert clean_next_report(both, None, reading())["lines"] == [OPERATING, GROWTH]
    # with guidance on the page the stored guidance line takes the place of the growth line after it
    first = {"lines": [{"key": "guidance"}, GROWTH, EXPENSES, NET]}
    assert [line["key"] for line in clean_next_report(first, shown_guidance(), reading())["lines"]] == ["guidance", "efficiency", "net_income"]
    # only the first lines of a long list are looked at
    long = {"lines": [{"key": "other"}] * nr.MAX_STORED_LINES + [GROWTH]}
    assert clean_next_report(long, None, reading()) is None


def test_a_stored_card_of_a_company_at_the_start_holds_the_revenue_line_only():
    whole = {"lines": [GROWTH, EXPENSES, NET]}
    for start, end, floor in ((2, 3, None), (3, 3, None), (None, 3, None), (1, 2, None)):
        assert clean_next_report(copy.deepcopy(whole), None, reading(start=start, end=end, floor=floor))["lines"] == [GROWTH]
    # a company that fell there, or one that is past these stages, keeps the three
    for start, end, floor in ((6, 3, None), (None, 3, 6), (3, 4, None), (None, None, None)):
        assert clean_next_report(copy.deepcopy(whole), None, reading(start=start, end=end, floor=floor))["lines"] == [GROWTH, EXPENSES, NET]


# ---------- efficiency over the quarters before ----------

UP, DOWN, SAME = (0.70, 0.72), (0.70, 0.69), (0.70, 0.70)
ROSE = "ברבעון הזה הן עלו מ-68.4 ל-68.9 דולר על כל 100 דולר הכנסות."
FELL = "ברבעון הזה הן ירדו מ-70.0 ל-60.0 דולר על כל 100 דולר הכנסות."


def with_trail(trail, costs=(68.4, 76.96)):
    c = comparison(prior=(100, costs[0], 30, 27.5), current=(111.7, costs[1], 34, 30.7))
    c["efficiency_before"] = trail
    return c


@pytest.mark.parametrize("trail, added", [
    ([DOWN], " ברבעון הקודם ההוצאות ירדו מול הרבעון המקביל אשתקד."),                      # Apple, the fourth quarter of 2026
    ([SAME, UP], " ברבעון הקודם ההוצאות לא השתנו מול הרבעון המקביל אשתקד."),
    ([UP, DOWN], " זה הרבעון השני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),
    ([UP, UP, UP, UP, DOWN, UP], " זה הרבעון החמישי ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),     # Hims, the third quarter of 2026
    ([UP, UP, SAME], " זה הרבעון השלישי ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),
    ([UP], " זה לפחות הרבעון השני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),          # the reports ran out: this long at least
    ([UP] * 7, " זה לפחות הרבעון השמיני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),
    ([UP] * 12, " זה לפחות הרבעון השמיני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),
    ([UP] * 8, " זה לפחות הרבעון השמיני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),
    ([UP] * 7 + [DOWN], " זה הרבעון השמיני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),          # known to be eight exactly (Microsoft, 2026)
    ([UP] * 7 + [SAME], " זה הרבעון השמיני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),
    ([UP] * 7 + [None], " זה לפחות הרבעון השמיני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),
    ([UP, UP, None, UP], " זה לפחות הרבעון השלישי ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),       # not a measure: nothing behind it is counted
    ([UP, (0.7, float("nan"))], " זה לפחות הרבעון השני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד."),
    ([(0.7001, 0.7004)], " ברבעון הקודם ההוצאות לא השתנו מול הרבעון המקביל אשתקד."),       # a move too small to be written is not a move
    ([], ""), (None, ""), ("עולות", ""), ([None], ""), ([("a", "b")], ""), ([(0.7,)], ""), (7, ""),
])
def test_the_line_says_how_long_the_expenses_have_been_rising(trail, added):
    line = lines(with_trail(trail))[1]
    assert line[:3] == ("efficiency", "התייעלות", "האם ההוצאות חוזרות לרדת?") and line[3] == ROSE + added


@pytest.mark.parametrize("trail, added", [
    ([UP], " ברבעון הקודם ההוצאות עלו מול הרבעון המקביל אשתקד."),
    ([DOWN, DOWN, UP], " זה הרבעון השלישי ברצף שההוצאות יורדות מול הרבעון המקביל אשתקד."),
    ([DOWN] * 7, " זה לפחות הרבעון השמיני ברצף שההוצאות יורדות מול הרבעון המקביל אשתקד."),
    ([DOWN] * 7 + [UP], " זה הרבעון השמיני ברצף שההוצאות יורדות מול הרבעון המקביל אשתקד."),
    ([], ""),
])
def test_and_how_long_they_have_been_falling(trail, added):
    line = lines(with_trail(trail, costs=(70, 67.02)))[1]
    assert line[2:] == ("האם ההוצאות ממשיכות לרדת?", FELL + added)


def test_expenses_that_did_not_move_say_nothing_about_the_quarters_before():
    assert lines(with_trail([UP, UP], costs=(70, 78.19)))[1][3] == "ברבעון הזה הן נשארו 70.0 דולר על כל 100 דולר הכנסות."


def test_the_quarters_before_are_followed_in_a_quarterly_comparison_only():
    c = with_trail([UP, DOWN])
    assert lines(c, "quarter")[1][3].endswith("זה הרבעון השני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד.")
    announced = build_next_report({"comparisons": [{"basis": "announced"}]}, None, {"comparison": c})
    assert announced["lines"][1]["basis"].endswith("זה הרבעון השני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד.")
    for basis, period in (("annual", "בשנה הזאת"), ("year_to_date", "מתחילת השנה")):
        assert lines(c, basis)[1][3] == f"{period} הן עלו מ-68.4 ל-68.9 דולר על כל 100 דולר הכנסות."


def test_a_stored_efficiency_line_keeps_the_run_only_where_the_card_can_write_it():
    def kept(question, said, basis="quarter"):
        line = EXPENSES | {"question": question, "basis": said}
        back = clean_next_report({"lines": [line]}, None, reading(basis))
        return back is not None and back["lines"] == [line]
    rising, falling = " זה הרבעון השלישי ברצף שההוצאות עולות מול הרבעון המקביל אשתקד.", " זה לפחות הרבעון השמיני ברצף שההוצאות יורדות מול הרבעון המקביל אשתקד."
    assert kept(nr.Q_EXPENSES_RETURN, ROSE + rising) and kept(nr.Q_EXPENSES_KEEP, FELL + falling)
    assert kept(nr.Q_EXPENSES_RETURN, ROSE + " ברבעון הקודם ההוצאות ירדו מול הרבעון המקביל אשתקד.")
    assert kept(nr.Q_EXPENSES_RETURN, ROSE + " ברבעון הקודם ההוצאות לא השתנו מול הרבעון המקביל אשתקד.")
    assert kept(nr.Q_EXPENSES_KEEP, FELL + " ברבעון הקודם ההוצאות עלו מול הרבעון המקביל אשתקד.", "announced")
    # a run the other way, a quarter before that went the same way, a count the card never writes, two sentences
    assert not kept(nr.Q_EXPENSES_RETURN, ROSE + falling) and not kept(nr.Q_EXPENSES_KEEP, FELL + rising)
    assert not kept(nr.Q_EXPENSES_RETURN, ROSE + " ברבעון הקודם ההוצאות עלו מול הרבעון המקביל אשתקד.")
    assert not kept(nr.Q_EXPENSES_KEEP, FELL + " ברבעון הקודם ההוצאות ירדו מול הרבעון המקביל אשתקד.")
    assert not kept(nr.Q_EXPENSES_RETURN, ROSE + " זה הרבעון התשיעי ברצף שההוצאות עולות מול הרבעון המקביל אשתקד.")
    assert kept(nr.Q_EXPENSES_RETURN, ROSE + " זה הרבעון השמיני ברצף שההוצאות עולות מול הרבעון המקביל אשתקד.")
    assert not kept(nr.Q_EXPENSES_RETURN, ROSE + " זה הרבעון השלישי ברצף שהן עולות מול הרבעון המקביל אשתקד.")       # the words of an earlier draft
    assert not kept(nr.Q_EXPENSES_RETURN, ROSE + " זה הרבעון הראשון ברצף שההוצאות עולות מול הרבעון המקביל אשתקד.")
    assert not kept(nr.Q_EXPENSES_RETURN, ROSE + rising + rising) and not kept(nr.Q_EXPENSES_RETURN, ROSE + rising.strip())
    assert not kept(nr.Q_EXPENSES_START, "ברבעון הזה הן נשארו 70.0 דולר על כל 100 דולר הכנסות." + rising)
    # and never in a comparison of a year
    yearly = ROSE.replace("ברבעון הזה", "בשנה הזאת")
    assert kept(nr.Q_EXPENSES_RETURN, yearly, "annual") and not kept(nr.Q_EXPENSES_RETURN, yearly + rising, "annual")


def test_the_run_is_read_from_the_reports_of_the_quarters_before():
    from backend import stage_history as sh
    from backend.niv_method import filing_periods, report_analysis
    from tests.test_stage_history import Q1_25, Q2_25, Q3_25, company, quarter_report
    def efficiency_line(*earlier):
        facts, periodic = company(Q3_25, *earlier)
        periods = filing_periods(facts, Q3_25[0])
        result = report_analysis(periods, sh.build_history(facts, periodic, Q3_25[0], periods))
        out = build_next_report({"comparisons": [{"basis": "quarter"}]}, result, None)
        return next(line["basis"] for line in out["lines"] if line["key"] == "efficiency")
    fell = "ברבעון הזה הן ירדו מ-75.0 ל-70.0 דולר על כל 100 דולר הכנסות."
    assert efficiency_line(Q2_25, Q1_25) == fell + " זה לפחות הרבעון השלישי ברצף שההוצאות יורדות מול הרבעון המקביל אשתקד."
    costly = quarter_report("0000000001-25-000002", 2025, 2, (140, 20, 10), (110, 25, 12))
    assert efficiency_line(costly, Q1_25) == fell + " ברבעון הקודם ההוצאות עלו מול הרבעון המקביל אשתקד."
    assert efficiency_line(Q1_25) == fell and efficiency_line() == fell             # a gap right behind the quarter: nothing is said


# ---------- the word that tells "keeps" from "returns" ----------

QUESTIONS = [value for name, value in vars(nr).items() if name.startswith("Q_")] + [nr.MET_GUIDANCE_HE]


@pytest.mark.parametrize("question", QUESTIONS)
def test_a_question_is_split_around_one_word_and_nothing_is_lost(question):
    before, word, after = nr.turning(question)
    assert before + word + after == question
    assert bool(word) == any(part in question for part in ("ממשיכ", "ממשיך", "חוזר"))
    if word:
        assert before.endswith(" ") and after.startswith(" ") and " " not in word


def test_the_two_questions_that_read_alike_differ_in_the_underlined_word():
    assert nr.turning(nr.Q_EXPENSES_KEEP) == ("האם ההוצאות ", "ממשיכות", " לרדת?")
    assert nr.turning(nr.Q_EXPENSES_RETURN) == ("האם ההוצאות ", "חוזרות", " לרדת?")
    assert nr.turning(nr.Q_NET_KEEPS)[1] == "ממשיך" and nr.turning(nr.Q_NET_RETURNS)[1] == "חוזר" and nr.turning(nr.Q_BACK_TO_NET)[1] == "חוזרת"
    assert nr.turning(nr.Q_EXPENSES_START) == (nr.Q_EXPENSES_START, "", "")
    assert nr.turning(None) == ("", "", "") and nr.turning("<b>חוזרות</b>") == ("<b>חוזרות</b>", "", "")


# ---------- on the page ----------

def section(html: str) -> str | None:
    found = re.search(r'<section class="panel next" id="next-report".*?</section>', html, re.S)
    return found.group(0) if found else None


def plain(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_the_word_is_underlined_on_the_page_and_the_sentence_reads_the_same(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    card = section(page(nvda_submissions, nvda_facts, nvda_announced, document=AROUND))
    marked = re.findall(r'<em class="turn">([^<]+)</em>', card)
    assert marked and all(word.startswith(("ממשיכ", "ממשיך", "חוזר")) for word in marked)
    assert len(marked) == sum(1 for q in QUESTIONS if q in plain(card) and nr.turning(q)[1])
    assert "style=" not in card and "<em" not in card.replace('<em class="turn">', "")


def test_the_card_stands_between_the_cross_check_and_the_conclusions(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=AROUND)
    shown = section(html)
    assert shown and '<h2 class="say-label">מה נבדוק בדוח הבא</h2>' in shown
    assert html.index('id="candidate"') < html.index('id="next-report"') < html.index('id="conclusions"')
    assert shown.count('<li class="say-item"') == 3
    assert [key for key in re.findall(r'data-line="(\w+)"', shown)] == ["guidance", "efficiency", "net_income"]
    text = plain(shown)
    assert "צפי האם החברה עומדת בצפי, בכמה, ומה הצפי להמשך? היא צופה הכנסות של 93.1 עד 96.9 מיליארד דולר (בין ירידה של 3.2% לעלייה של 0.7%) ברבעון הבא, מול 96.22 מיליארד דולר ברבעון שדווח." in text
    # the amounts are the ones the guidance block writes
    block = plain(re.search(r'<div class="guide" id="guidance".*?</div>\s*</div>', html, re.S).group(0))
    assert "93.1" in block and "96.9" in block and "96.22" in block
    assert not any(word in text for word in (*FORBIDDEN_WORDS, *LEAKS)) and "<script" not in shown and "style=" not in shown


@pytest.mark.parametrize("document, first", [(HIGHER, "guidance"), (release("Gross margin is expected to be 72.0%."), "growth")])
def test_the_card_is_on_every_page_whatever_the_guidance_says(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                              document, first):
    # guidance above the reported quarter, and an announcement with no revenue guidance at all: the card is there
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=document)
    shown = section(html)
    assert shown and re.findall(r'data-line="(\w+)"', shown)[0] == first
    assert html.index('id="next-report"') < html.index('id="conclusions"')
    if first == "growth":
        assert "האם ההכנסות ממשיכות לגדול בקצב דו-ספרתי?" in plain(shown) and "עומדת בצפי" not in html
        assert 'האם ההכנסות <em class="turn">ממשיכות</em> לגדול בקצב דו-ספרתי?' in shown


def test_a_saved_analysis_shows_the_same_card(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced, document=AROUND)
    live = section(text_of(http.get("/summary/NVDA")))
    (row,) = stub.rows
    assert [line["key"] for line in row["snapshot"]["x"]["lines"]] == ["guidance", "efficiency", "net_income"]
    assert live and section(main_of(text_of(saved_page(http, stub)))) == live
    # an analysis saved before the card existed opens without it
    whole = copy.deepcopy(row["snapshot"])
    del row["snapshot"]["x"]
    assert section(main_of(text_of(saved_page(http, stub)))) is None
    # and one whose card was edited by hand shows only what the card may say
    row["snapshot"] = whole
    row["snapshot"]["x"]["lines"][0]["basis"] = "היא צופה הכנסות של 500 מיליארד דולר."
    row["snapshot"]["x"]["lines"][1]["question"] = "<script>alert(1)</script>"
    again = section(main_of(text_of(saved_page(http, stub))))
    assert "500" not in again and "script" not in again and "93.1 עד 96.9" in plain(again)
    assert re.findall(r'data-line="(\w+)"', again) == ["guidance", "net_income"]
