"""Which announcement is read, when its figure is shown, and what it is compared with (backend/guidance.py).

A small company written by hand: a second quarter that ended on 30.6.2026, reported on 5.8.2026, with
the results announcement of 4.8.2026. The numbers are those of the lesson (SolarEdge, the report of
1.8.2023): revenue of 991.29 million after 727.77 a year earlier, and guidance of 880 to 920.
"""
import pytest

from backend import guidance as g
from backend.filings import Filing
from backend.guidance_reader import DISAGREE, QUARTER_UNCLEAR
from backend.sec_client import SecError

CIK = 1234567
M = 1e6
OPENING = "<p>Acme Corp. Announces Second Quarter 2026 Financial Results</p>" + "<p>Customers kept adopting the platform.</p>" * 40
REPORT = {"form": "10-Q", "accession": "R-Q2", "filing_date": "2026-08-05", "report_date": "2026-06-30",
          "primary_document": "q2.htm", "cik": CIK, "url": "https://www.sec.gov/q2"}
ANNOUNCEMENT = Filing("8-K", "A-Q2", "2026-08-04", "2026-08-04", "a.htm", CIK, "https://www.sec.gov/a")


def fact(accession, form, fp, start, end, value, filed):
    return {"accn": accession, "form": form, "fp": fp, "start": start, "end": end, "val": value, "filed": filed}


FACTS = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
    fact("R-Q2", "10-Q", "Q2", "2026-04-01", "2026-06-30", 991.29 * M, "2026-08-05"),
    fact("R-Q2", "10-Q", "Q2", "2025-04-01", "2025-06-30", 727.77 * M, "2026-08-05"),
    fact("R-Q3-25", "10-Q", "Q3", "2025-07-01", "2025-09-30", 836.7 * M, "2025-11-05"),
    fact("R-Q3-25", "10-Q", "Q3", "2025-01-01", "2025-09-30", 2200.0 * M, "2025-11-05"),
    fact("R-K-25", "10-K", "FY", "2025-01-01", "2025-12-31", 3110.0 * M, "2026-02-20"),
]}}}}}


def comparison(current=991.29 * M, prior=727.77 * M, growth=36.2, ends=("2025-06-30", "2026-06-30")):
    return {"values": {"revenue": (prior, current)}, "period_ends": ends, "revenue_growth_pct": growth,
            "sources": {"current": {"revenue": {"values": [{"concept": "Revenues"}]}},
                        "prior": {"revenue": {"values": [{"concept": "Revenues"}]}}}}


def company(**changes):
    return {"ticker": "ACME", "cik": CIK, "company": "Acme Corp.", "sic": "3674", "periodic": [], "accepted": {},
            "announcements": [ANNOUNCEMENT], "facts_json": FACTS} | changes


def document(sentence, opening=OPENING):
    return f"<html><body>{opening}<p>{sentence}</p></body></html>"


LESSON = document("For the third quarter of 2026, the Company expects revenues to be within the range of $880 million to $920 million.")


class Sec:
    """Exhibits by address; an integer instead of a document is the status SEC answers with."""

    def __init__(self, *documents, listing=None):
        self.documents = {f"https://www.sec.gov/ex{n}.htm": doc for n, doc in enumerate(documents)}
        self.listing, self.read = listing, []

    def results_exhibits(self, cik, accession):
        if isinstance(self.listing, int):
            raise SecError("down", self.listing)
        return [{"type": "EX-99.1", "url": url} for url in self.documents]

    def filing_document(self, url):
        self.read.append(url)
        if isinstance(self.documents[url], int):
            raise SecError("down", self.documents[url])
        return self.documents[url]


def build(sec, loaded=None, result="default", **kwargs):
    result = {"comparisons": {"quarter": comparison()}} if result == "default" else result
    return g.build_guidance(loaded or company(), REPORT, sec, None, result, kwargs.get("announced"))


# ---------- the acceptance case of the lesson ----------

def test_a_growth_company_that_guides_below_the_quarter_it_reported():
    out = build(Sec(LESSON))
    assert (out["status"], out["low"], out["high"], out["middle"], out["floor"]) == ("found", 880 * M, 920 * M, 900 * M, False)
    assert out["filing"]["accession"] == "A-Q2" and out["reported_quarter"] == 2
    assert out["reported"] == {"revenue": 991.29 * M, "end": "2026-06-30"}
    assert round(out["change_pct"], 1) == -9.2 and round(out["top_pct"], 1) == -7.2 and out["growth_pct"] == 36.2
    assert out["breaks_growth"] is True
    assert out["quote"].startswith("For the third quarter of 2026") and out["exhibit_url"] == "https://www.sec.gov/ex0.htm"
    year_ago = out["year_ago"]                     # the third quarter of 2025, from its own 10-Q
    assert (year_ago["revenue"], year_ago["end"]) == (836.7 * M, "2025-09-30") and round(year_ago["change_pct"], 1) == 7.6
    assert year_ago["source"]["values"][0]["accession"] == "R-Q3-25"


@pytest.mark.parametrize("growth, change, floor, flagged", [
    (36.2, -9.2, False, True), (10.0, -0.1, False, True), (10.04, -0.06, False, True),
    (9.94, -9.2, False, False),            # not a double-digit grower
    (36.2, 0.0, False, False),             # the middle of the range is the reported quarter: no fall
    (36.2, -0.04, False, False),           # rounds to no change
    (36.2, 4.0, False, False), (-5.0, -20.0, False, False),
    (36.2, -9.2, True, False),             # "at least": a lower bound says nothing about a fall
    (None, -9.2, False, False), (36.2, None, False, False), (True, -9.2, False, False), ("36", -9.2, False, False),
])
def test_the_growth_assumption(growth, change, floor, flagged):
    # a single figure, or a range whose top is the reported quarter at most: the top is passed as the middle
    assert g.breaks_growth(growth, change, change, floor) is flagged
    assert g.near_reported(growth, change, change, floor) is False


@pytest.mark.parametrize("growth, change, top, breaks, near", [
    (27.7, -0.1, 4.0, False, True),        # Texas Instruments, 21.10.2026: the reported quarter is inside the range
    (50.3, -1.7, 0.4, False, True), (36.2, -9.2, 0.1, False, True), (10.0, -0.1, 0.06, False, True),
    (36.2, -9.2, -5.0, True, False),       # the whole range is under the reported quarter
    (36.2, -9.2, 0.0, True, False), (36.2, -9.2, 0.04, True, False),       # a top that is the reported quarter aims no higher
    (36.2, 0.0, 4.0, False, False), (36.2, 2.0, 4.0, False, False), (36.2, -0.04, 4.0, False, False),   # no fall in the middle
    (9.94, -0.1, 4.0, False, False),       # not a double-digit grower
    (None, -0.1, 4.0, False, False), (36.2, None, 4.0, False, False), (36.2, -0.1, None, False, False),
    (36.2, -0.1, True, False, False), (36.2, -0.1, "4", False, False),
])
def test_a_range_that_the_reported_quarter_lies_inside(growth, change, top, breaks, near):
    assert g.breaks_growth(growth, change, top, False) is breaks
    assert g.near_reported(growth, change, top, False) is near
    assert g.breaks_growth(growth, change, top, True) is False and g.near_reported(growth, change, top, True) is False


def test_a_stable_company_that_guides_lower_is_not_flagged():
    out = build(Sec(LESSON), result={"comparisons": {"quarter": comparison(growth=4.0)}})
    assert out["status"] == "found" and round(out["change_pct"], 1) == -9.2 and out["breaks_growth"] is False


def test_a_range_whose_middle_is_under_the_reported_quarter_and_whose_top_is_above_it_is_not_a_break():
    # Guy, 22.12.2026: "the middle of the range can mislead, because the guidance aims higher too"
    out = build(Sec(document("For the third quarter of 2026, the Company expects revenue of $970 million to $1,000 million.")))
    assert round(out["change_pct"], 1) == -0.6 and round(out["top_pct"], 1) == 0.9 and round(out["low_pct"], 1) == -2.1
    assert out["breaks_growth"] is False and out["near_reported"] is True and out["slows_growth"] is False


def test_a_range_that_is_all_under_the_reported_quarter_breaks_the_assumption():
    out = build(Sec(document("For the third quarter of 2026, the Company expects revenue of $900 million to $980 million.")))
    assert round(out["top_pct"], 1) < 0 and out["breaks_growth"] is True and out["near_reported"] is False


# ---------- the same assumption without a fall: growth that drops under double digits ----------

@pytest.mark.parametrize("growth, change, year_ago, floor, flagged", [
    (12.1, 13.5, 6.3, False, True),        # up on the reported quarter, single-digit growth over a year earlier
    (36.2, 0.0, 9.94, False, True), (36.2, 1.9, 0.0, False, True), (36.2, 1.9, -3.0, False, True),
    (36.2, 1.9, 10.0, False, False), (36.2, 1.9, 9.96, False, False),      # still double-digit growth
    (36.2, -9.2, 7.6, False, False),       # a fall from the reported quarter is the other emphasis
    (9.94, 1.9, 6.3, False, False),        # not a double-digit grower
    (36.2, 1.9, 6.3, True, False),         # "at least": a lower bound says nothing about the pace
    (36.2, 1.9, None, False, False), (None, 1.9, 6.3, False, False), (36.2, None, 6.3, False, False),
    (36.2, 1.9, True, False, False), (36.2, 1.9, "6.3", False, False),
])
def test_growth_that_drops_under_double_digits(growth, change, year_ago, floor, flagged):
    assert g.slows_growth(growth, change, year_ago, floor) is flagged


@pytest.mark.parametrize("change, top", [(-0.6, 0.9), (-0.6, 0.0), (-0.6, -0.3), (-0.04, 4.0), (0.0, 4.0), (1.9, 3.0)])
def test_of_the_three_rules_about_the_guidance_no_two_are_true_together(change, top):
    # a range around the reported quarter with single-digit growth over a year earlier is still only "around":
    # whether that growth should decide there too is a question for Guy, and nothing is inferred
    rules = (g.breaks_growth(36.2, change, top, False), g.near_reported(36.2, change, top, False),
             g.slows_growth(36.2, change, 6.3, False))
    assert sum(rules) <= 1
    assert g.slows_growth(36.2, -0.6, 6.3, False) is False


def slower_company(year_ago_quarter=950 * M):
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        dict(entry, val=year_ago_quarter) if (entry["start"], entry["end"]) == ("2025-07-01", "2025-09-30") else entry
        for entry in FACTS["facts"]["us-gaap"]["Revenues"]["units"]["USD"]]}}}}}
    return company(facts_json=facts)


HIGHER_THAN_REPORTED = document("For the third quarter of 2026, the Company expects revenue of $1,000 million to $1,020 million.")


def test_a_growth_company_that_guides_to_single_digit_growth_over_a_year_earlier():
    out = build(Sec(HIGHER_THAN_REPORTED), loaded=slower_company())
    assert out["status"] == "found" and round(out["change_pct"], 1) == 1.9 and round(out["year_ago"]["change_pct"], 1) == 6.3
    assert out["growth_pct"] == 36.2 and out["breaks_growth"] is False and out["slows_growth"] is True


def test_the_two_emphases_are_never_both_on():
    lesson = build(Sec(LESSON))                    # down 9.2% on the reported quarter, up 7.6% on a year earlier
    assert lesson["breaks_growth"] is True and lesson["slows_growth"] is False


def test_guidance_that_keeps_double_digit_growth_is_not_flagged():
    out = build(Sec(HIGHER_THAN_REPORTED))         # a year earlier: 836.7, so 1,010 is up 20.7%
    assert round(out["year_ago"]["change_pct"], 1) == 20.7 and out["breaks_growth"] is False and out["slows_growth"] is False


def test_a_stable_company_that_guides_to_little_growth_is_not_flagged():
    out = build(Sec(HIGHER_THAN_REPORTED), loaded=slower_company(), result={"comparisons": {"quarter": comparison(growth=4.0)}})
    assert round(out["year_ago"]["change_pct"], 1) == 6.3 and out["slows_growth"] is False


def test_without_the_quarter_a_year_earlier_nothing_is_said_about_the_pace():
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        entry for entry in FACTS["facts"]["us-gaap"]["Revenues"]["units"]["USD"] if entry["accn"] == "R-Q2"]}}}}}
    out = build(Sec(HIGHER_THAN_REPORTED), loaded=company(facts_json=facts))
    assert out["status"] == "found" and out["year_ago"] is None and out["slows_growth"] is False


def test_a_floor_says_nothing_about_the_pace():
    floor = document("Third Quarter 2026 Outlook").replace("</body>", "<p>Revenue at least $1,050 million</p></body>")
    out = build(Sec(floor), loaded=slower_company(1000 * M))
    assert (out["status"], out["floor"]) == ("found", True) and round(out["year_ago"]["change_pct"], 1) == 5.0
    assert out["slows_growth"] is False


def test_a_floor_is_shown_and_never_flagged():
    out = build(Sec(document("Third Quarter 2026 Outlook") .replace("</body>", "<p>Revenue at least $900 million</p></body>")))
    assert (out["status"], out["floor"], out["low"], out["breaks_growth"]) == ("found", True, 900 * M, False)


# ---------- which announcement ----------

def test_a_bank_is_not_read_at_all():
    sec = Sec(LESSON)
    assert build(sec, company(sic="6021")) is None and sec.read == []


def test_without_a_results_announcement_there_is_nothing_to_read():
    sec = Sec(LESSON)
    assert build(sec, company(announcements=[])) == {"status": "no_announcement"} and sec.read == []


def test_an_announcement_that_followed_the_report_within_days_is_the_one_read():
    later = Filing("8-K", "A-LATE", "2026-08-07", "2026-08-07", "a.htm", CIK, "https://www.sec.gov/late")
    out = build(Sec(LESSON), company(announcements=[later]))
    assert (out["status"], out["filing"]["accession"], out["reported_quarter"]) == ("found", "A-LATE", 2)
    too_late = Filing("8-K", "A-LATER", "2026-08-20", "2026-08-20", "a.htm", CIK, "https://www.sec.gov/later")
    assert build(Sec(LESSON), company(announcements=[too_late])) == {"status": "no_announcement"}


def test_the_announcement_the_reaction_was_measured_on_is_the_one_read():
    other = {**ANNOUNCEMENT.to_dict(), "accession": "A-CONFIRMED"}
    out = g.build_guidance(company(), REPORT, Sec(LESSON), {"basis": "announcement", "filing": other},
                           {"comparisons": {"quarter": comparison()}}, None)
    assert out["filing"]["accession"] == "A-CONFIRMED"


def test_a_newer_announcement_reports_the_next_quarter_and_is_compared_with_it():
    newer = Filing("8-K", "A-Q3", "2026-11-03", "2026-11-03", "a.htm", CIK, "https://www.sec.gov/a3")
    third = document("For the fourth quarter of 2026, the Company expects revenue of $700 million to $740 million.",
                     OPENING.replace("Second", "Third"))
    announced = {"comparison": comparison(current=725.3 * M, prior=836.7 * M, growth=-13.3, ends=("2025-09-30", "2026-09-30"))}
    out = build(Sec(third), company(announcements=[ANNOUNCEMENT, newer]), announced=announced)
    assert (out["status"], out["filing"]["accession"], out["reported_quarter"]) == ("found", "A-Q3", 3)
    assert out["reported"] == {"revenue": 725.3 * M, "end": "2026-09-30"} and round(out["change_pct"], 1) == -0.7
    assert out["breaks_growth"] is False
    q4 = out["year_ago"]                           # the fourth quarter of 2025: the year minus its first nine months
    assert q4["revenue"] == pytest.approx(910.0 * M) and q4["end"] == "2025-12-31" and q4["source"]["derived"]
    assert [value["accession"] for value in q4["source"]["values"]] == ["R-K-25", "R-Q3-25"]
    # the same announcement, when the new quarter could not be read from it: nothing to check the figure against, so it is not shown
    bare = build(Sec(third), company(announcements=[ANNOUNCEMENT, newer]))
    assert bare["status"] == "unchecked" and bare["reason"] == g.NO_REPORTED and "low" not in bare and "quote" not in bare


def test_the_announcement_must_open_with_the_quarter_the_filings_say_it_reports():
    out = build(Sec(document("For the fourth quarter of 2026, the Company expects revenue of $900 million.",
                             OPENING.replace("Second", "Third"))))
    assert (out["status"], out["reason"]) == ("unclear", QUARTER_UNCLEAR)


# ---------- the fiscal quarter of a report ----------

def test_the_fiscal_quarter_comes_from_the_facts_of_the_report_itself():
    assert g.fiscal_quarter(FACTS, REPORT) == 2
    assert g.fiscal_quarter(FACTS, {**REPORT, "form": "10-K"}) == 4
    assert g.fiscal_quarter(FACTS, {**REPORT, "accession": "R-OTHER"}) is None
    mixed = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        fact("R-Q2", "10-Q", "Q2", "2026-04-01", "2026-06-30", 1.0, "2026-08-05"),
        fact("R-Q2", "10-Q", "Q3", "2026-04-01", "2026-06-30", 1.0, "2026-08-05")]}}}}}
    assert g.fiscal_quarter(mixed, REPORT) is None
    for broken in (None, {}, {"facts": None}, {"facts": {"us-gaap": {"Revenues": "x"}}}, []):
        assert g.fiscal_quarter(broken, REPORT) is None


def test_without_a_known_quarter_the_reader_goes_by_the_announcement_alone():
    out = build(Sec(LESSON), company(facts_json={}))
    assert (out["status"], out["reported_quarter"], out["low"], out["year_ago"]) == ("found", None, 880 * M, None)


# ---------- when the figure is not shown ----------

@pytest.mark.parametrize("sentence, reason", [
    ("For the third quarter of 2026, the Company expects revenue of $88 million to $92 million.", g.FAR_FROM_REPORTED),
    ("For the third quarter of 2026, the Company expects revenue of $3.2 billion to $3.4 billion.", g.FAR_FROM_REPORTED),
    ("For the third quarter of 2026, the Company expects revenue of approximately $991 million.", g.EQUALS_REPORTED),
    ("For the third quarter of 2026, the Company expects revenue of approximately $1.0 billion.", g.EQUALS_REPORTED),
])
def test_a_figure_that_cannot_be_the_guidance_is_not_shown(sentence, reason):
    out = build(Sec(document(sentence)))
    assert (out["status"], out["reason"]) == ("unclear", reason) and "low" not in out


def test_a_single_figure_near_the_reported_revenue_but_not_it_is_shown():
    out = build(Sec(document("For the third quarter of 2026, the Company expects revenue of approximately $995 million.")))
    assert (out["status"], out["low"]) == ("found", 995 * M)


def test_every_exhibit_is_read_and_they_must_agree():
    other = document("For the third quarter of 2026, the Company expects revenue of $800 million to $840 million.")
    nothing = document("The Company will host a conference call.")
    sec = Sec(nothing, LESSON, LESSON)
    assert build(sec)["status"] == "found" and len(sec.read) == 3
    assert build(Sec(LESSON, nothing))["exhibit_url"] == "https://www.sec.gov/ex0.htm"
    out = build(Sec(LESSON, other))
    assert (out["status"], out["reason"]) == ("unclear", g.EXHIBITS_DISAGREE)
    twice = document("For the third quarter of 2026, the Company expects revenue of $880 million to $920 million.").replace(
        "</body>", "<p>For the third quarter of 2026, we expect revenue of $700 million to $720 million.</p></body>")
    out = build(Sec(LESSON, twice))
    assert (out["status"], out["reason"]) == ("unclear", DISAGREE)
    assert build(Sec(nothing))["status"] == "none" and build(Sec())["status"] == "none"


def test_a_missing_exhibit_is_skipped_and_an_sec_failure_is_said():
    assert build(Sec(404, LESSON))["status"] == "found"
    assert build(Sec(LESSON, 503))["status"] == "unavailable"
    assert build(Sec(LESSON, listing=503))["status"] == "unavailable"
    assert build(Sec(LESSON, listing=404))["status"] == "unavailable"


def test_a_document_is_read_once_however_many_times_the_page_is_opened(monkeypatch):
    calls = []
    real = g.read_guidance
    monkeypatch.setattr(g, "read_guidance", lambda document, reported, *when: calls.append(reported) or real(document, reported, *when))
    unique = LESSON.replace("</body>", "<p>read once</p></body>")
    for _ in range(3):
        assert build(Sec(unique))["status"] == "found"
    assert calls == [2]


# ---------- the same quarter a year earlier ----------

def test_the_quarter_after_a_given_one():
    from datetime import date
    direct = g.quarter_after(FACTS, CIK, ["Revenues"], date(2025, 6, 30), "2026-08-04")
    assert (direct["revenue"], direct["end"], direct["source"]["derived"]) == (836.7 * M, "2025-09-30", None)
    assert g.quarter_after(FACTS, CIK, ["Revenues"], date(2024, 6, 30), "2026-08-04") is None
    assert g.quarter_after(FACTS, CIK, ["Revenues"], date(2025, 12, 31), "2026-08-04") is None
    assert g.quarter_after({}, CIK, [], date(2025, 6, 30), "2026-08-04") is None
    # a figure restated later is taken as it was known when the announcement came out
    restated = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        fact("R-Q3-25", "10-Q", "Q3", "2025-07-01", "2025-09-30", 836.7 * M, "2025-11-05"),
        fact("R-Q3-26", "10-Q", "Q3", "2025-07-01", "2025-09-30", 840.0 * M, "2026-11-05")]}}}}}
    assert g.quarter_after(restated, CIK, ["Revenues"], date(2025, 6, 30), "2026-08-04")["revenue"] == 836.7 * M
    assert g.quarter_after(restated, CIK, ["Revenues"], date(2025, 6, 30), "2026-12-01")["revenue"] == 840.0 * M
