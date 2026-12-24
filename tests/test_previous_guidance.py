"""What the company guided a quarter ago, against what it has now reported (slice 3 of the next-report card).

The small company of test_guidance.py with one more quarter behind it: a first quarter that ended on
31.3.2026, reported on 6.5.2026 and announced on 5.5.2026 with guidance for the second quarter. The
second quarter came in at 991.29 million, so every place against the old guidance is checked by hand.

The page tests use the NVDA fixture (second quarter of fiscal 2027, revenue of 96.221 billion) with an
announcement of the first quarter, of 19.5.2026, written for each test.
"""
import copy
import json

import pytest

from backend import guidance as g
from backend import next_report as nr
from backend import sec_client
from backend.accounts import pack_snapshot, unpack_snapshot
from backend.app import create_app
from backend.filings import Filing
from backend.sec_client import SecClient, SecError
from backend.views import _clean_before, build_guidance_view, clean_guidance_view
from tests.conftest import FakeResponse, FakeSession, NVDA_CIK, StubSupabase, TEST_SECRET, TEST_UA, TICKERS
from tests.test_accounts import BrowserClient, main_of, saved_page, sign_up
from tests.test_guidance import ANNOUNCEMENT, CIK, FACTS, LESSON, M, OPENING, REPORT, document, fact
from tests.test_guidance_page import EXHIBIT, INDEX, index_of, release
from tests.test_next_report import plain, reading, section
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, text_of
from tests.test_reaction_page import ANNOUNCED, Finnhub, Tiingo, frozen_today, submissions_with  # noqa: F401

# ---------- the small company, with the quarter before ----------

Q1_REPORT = Filing("10-Q", "R-Q1", "2026-05-06", "2026-03-31", "q1.htm", CIK, "https://www.sec.gov/q1")
Q1_ANNOUNCEMENT = Filing("8-K", "A-Q1", "2026-05-05", "2026-05-05", "a1.htm", CIK, "https://www.sec.gov/a1")
FIRST = OPENING.replace("Second", "First")


def facts_with(*rows):
    facts = copy.deepcopy(FACTS)
    facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"].extend(rows)
    return facts


Q1_FACTS = facts_with(fact("R-Q1", "10-Q", "Q1", "2026-01-01", "2026-03-31", 905.0 * M, "2026-05-06"))


def comparison(current=991.29 * M, start="2026-04-01", ends=("2025-06-30", "2026-06-30")):
    return {"values": {"revenue": (727.77 * M, current)}, "period_ends": ends, "revenue_growth_pct": 36.2,
            "sources": {"current": {"revenue": {"derived": None, "values": [{"concept": "Revenues", "start": start, "end": ends[1]}]}},
                        "prior": {"revenue": {"values": [{"concept": "Revenues"}]}}}}


def company(**changes):
    return {"ticker": "ACME", "cik": CIK, "company": "Acme Corp.", "sic": "3674", "periodic": [Q1_REPORT], "accepted": {},
            "announcements": [ANNOUNCEMENT, Q1_ANNOUNCEMENT], "facts_json": Q1_FACTS} | changes


def guided(sentence):
    return document(sentence, FIRST)


A_QUARTER_AGO = guided("For the second quarter of 2026, the Company expects revenues to be within the range of $930 million to $970 million.")


class Sec:
    """The exhibit of each announcement by its accession; an integer is the status SEC answers with."""

    def __init__(self, **documents):
        self.documents, self.asked = documents, []

    def results_exhibits(self, cik, accession):
        self.asked.append(accession)
        if accession not in self.documents:
            return []
        if isinstance(self.documents[accession], int):
            raise SecError("down", self.documents[accession])
        return [{"type": "EX-99.1", "url": f"https://www.sec.gov/{accession}.htm"}]

    def filing_document(self, url):
        return self.documents[url.rsplit("/", 1)[1].removesuffix(".htm")]


def sec(before=A_QUARTER_AGO, now=LESSON):
    return Sec(**{"A-Q2": now} | ({} if before is None else {"A-Q1": before}))


def build(client=None, loaded=None, result=None, **kwargs):
    result = {"comparisons": {"quarter": comparison()}} if result is None else result
    return g.build_guidance(loaded or company(), REPORT, client or sec(), None, result, kwargs.get("announced"))


def before_of(sentence, **kwargs):
    return build(sec(guided(sentence)), **kwargs)["before"]


# ---------- the reading ----------

def test_the_guidance_of_a_quarter_ago_is_set_against_the_revenue_that_was_reported():
    out = build()
    before = out["before"]
    assert out["status"] == "found" and (out["low"], out["high"]) == (880 * M, 920 * M)        # the guidance for the next quarter stands as it was
    assert (before["low"], before["high"], before["floor"], before["revenue"]) == (930 * M, 970 * M, False, 991.29 * M)
    assert before["place"] == "above" and before["by_pct"] == pytest.approx((991.29 / 970 - 1) * 100) and round(before["by_pct"], 1) == 2.2
    assert before["filing"]["accession"] == "A-Q1" and before["exhibit_url"] == "https://www.sec.gov/A-Q1.htm"
    assert before["quote"].startswith("For the second quarter of 2026")
    # the rise that range stood for when it was given: against the 905 million the first quarter came in at
    assert before["then"] == 905.0 * M
    assert (before["low_pct"], before["top_pct"]) == (pytest.approx((930 / 905 - 1) * 100), pytest.approx((970 / 905 - 1) * 100))
    assert before["actual_pct"] == pytest.approx((991.29 / 905 - 1) * 100)             # and what the quarter did in the end: 9.5%


@pytest.mark.parametrize("sentence, place, by", [
    ("For the second quarter of 2026, the Company expects revenue of $930 million to $970 million.", "above", 2.2),
    ("For the second quarter of 2026, the Company expects revenue of $960 million to $1,000 million.", "inside", None),
    ("For the second quarter of 2026, the Company expects revenue of $1,000 million to $1,040 million.", "below", 0.9),
    ("For the second quarter of 2026, the Company expects revenue of $880 million.", "above", 12.6),
    ("For the second quarter of 2026, the Company expects revenue of $1,100 million.", "below", 9.9),
    ("For the second quarter of 2026, the Company expects revenue of $950 million to $991 million.", "top", None),      # 0.03% over the top
    ("For the second quarter of 2026, the Company expects revenue of $992 million to $1,020 million.", "below", 0.1),  # 0.07% under
])
def test_where_the_quarter_ended_against_what_was_guided(sentence, place, by):
    before = before_of(sentence)
    assert before["place"] == place and (before["by_pct"] is None if by is None else round(before["by_pct"], 1) == by)


@pytest.mark.parametrize("low, high, actual, place, by", [
    (100.0, 110.0, 115.5, "above", 5.0), (100.0, 110.0, 110.0, "inside", None), (100.0, 110.0, 100.0, "inside", None),
    (100.0, 110.0, 110.05, "top", None),                 # over the top by what would be written 0.0%: at the top
    (100.0, 110.0, 110.06, "above", 0.1), (100.0, 110.0, 99.94, "below", 0.1), (100.0, 110.0, 99.96, "bottom", None),
    (100.0, 110.0, 95.0, "below", 5.0), (100.0, 100.0, 100.0, "met", None), (100.0, 100.0, 100.04, "met", None),
    (100.0, 100.0, 103.0, "above", 3.0), (100.0, 100.0, 97.0, "below", 3.0), (100.0, 100.0, 99.96, "met", None),
])
def test_the_distance_is_measured_from_the_nearer_end(low, high, actual, place, by):
    found, by_pct = g.against_guidance(low, high, actual)
    assert found == place and (by_pct is None if by is None else round(by_pct, 1) == by)


def test_a_floor_a_quarter_ago_is_kept_as_a_floor():
    before = before_of("For the second quarter of 2026, the Company expects revenue of at least $950 million.")
    assert before["floor"] is True and (before["low"], before["high"], before["place"]) == (950 * M, 950 * M, "above")


# ---------- when nothing is said ----------

def test_without_the_report_of_the_quarter_before_nothing_is_said():
    assert build(loaded=company(periodic=[]))["before"] is None
    two_back = Filing("10-K", "R-K-25", "2026-02-20", "2025-12-31", "k.htm", CIK, "https://www.sec.gov/k")
    assert build(loaded=company(periodic=[two_back]))["before"] is None                  # a quarter is missing between them
    # the quarter begins a month after that report ended: not the quarter before (the gap FedEx has in 2026)
    late = {"comparisons": {"quarter": comparison(start="2026-05-01", ends=("2025-07-31", "2026-07-31"))}}
    assert build(result=late)["before"] is None
    unknown = {"comparisons": {"quarter": comparison(start=None)}}
    assert build(result=unknown)["before"] is None


def test_the_filings_must_say_it_is_the_quarter_right_before():
    third = facts_with(fact("R-Q1", "10-Q", "Q3", "2026-01-01", "2026-03-31", 905.0 * M, "2026-05-06"))
    assert build(loaded=company(facts_json=third))["before"] is None
    unstated = copy.deepcopy(FACTS)                                                     # the report of the quarter before states no quarter
    assert build(loaded=company(facts_json=unstated))["before"] is None


def test_a_report_that_states_another_quarter_is_not_read_even_when_its_announcement_fits():
    # the report before says it is the second quarter, and its announcement opens with the second quarter and guides the third:
    # read alone it is whole, and it is still not the quarter before the second
    second = facts_with(fact("R-Q1", "10-Q", "Q2", "2026-01-01", "2026-03-31", 905.0 * M, "2026-05-06"))
    fits = document("For the third quarter of 2026, the Company expects revenue of $930 million to $970 million.")
    assert g.read_guidance(fits, 2, "2026-03-31", "2026-05-05").low == 930 * M
    assert build(sec(fits), company(facts_json=second))["before"] is None


def test_without_an_announcement_of_the_quarter_before_nothing_is_said():
    client = sec()
    assert build(client, company(announcements=[ANNOUNCEMENT]))["before"] is None
    assert client.asked == ["A-Q2"]                                                     # and nothing else is fetched
    # an announcement long after that quarter ended speaks of another quarter
    far = Filing("8-K", "A-Q1", "2026-07-10", "2026-07-10", "a1.htm", CIK, "https://www.sec.gov/a1")
    assert build(loaded=company(announcements=[ANNOUNCEMENT, far]))["before"] is None


@pytest.mark.parametrize("sentence", [
    "For the second quarter of 2026, the Company expects gross margin of 60% to 62%.",                 # no revenue guidance
    "For the third quarter of 2026, the Company expects revenue of $930 million to $970 million.",    # another quarter
    "For the second quarter of 2026, the Company expects revenue of $93 million to $97 million.",     # a tenth of what was reported
    "For the second quarter of 2026, the Company expects revenue of $9.3 billion to $9.7 billion.",   # ten times it
])
def test_a_figure_in_doubt_a_quarter_ago_is_not_shown(sentence):
    out = build(sec(guided(sentence)))
    assert out["status"] == "found" and out["before"] is None


def test_the_announcement_of_this_quarter_is_never_read_as_the_one_before():
    # the only document around is this quarter's own: it opens with the second quarter, and guides the third
    assert build(Sec(**{"A-Q2": LESSON, "A-Q1": LESSON}))["before"] is None


def test_a_problem_with_the_quarter_before_leaves_the_guidance_as_it_is(monkeypatch):
    whole = build()
    down = build(sec(before=503))
    assert down["before"] is None and {k: v for k, v in down.items() if k != "before"} == {k: v for k, v in whole.items() if k != "before"}

    def broken(*args, **kwargs):
        raise RuntimeError("something unexpected")
    monkeypatch.setattr(g, "previous_guidance", broken)
    harmed = build()
    assert harmed["status"] == "found" and harmed["before"] is None and harmed["low"] == whole["low"]


def test_nothing_is_read_for_the_quarter_before_when_there_is_no_guidance_now():
    client = sec(now=document("Gross margin is expected to be 60%."))
    out = build(client)
    assert out["status"] == "none" and "before" not in out and client.asked == ["A-Q2"]


def test_a_newer_announcement_is_set_against_the_guidance_in_the_announcement_of_the_report_on_the_page():
    newer = Filing("8-K", "A-Q3", "2026-11-03", "2026-11-03", "a.htm", CIK, "https://www.sec.gov/a3")
    third = document("For the fourth quarter of 2026, the Company expects revenue of $700 million to $740 million.",
                     OPENING.replace("Second", "Third"))
    announced = {"comparison": comparison(current=725.3 * M, start=None, ends=("2025-09-30", "2026-09-30"))}
    loaded = company(announcements=[ANNOUNCEMENT, Q1_ANNOUNCEMENT, newer])
    out = build(Sec(**{"A-Q3": third, "A-Q2": LESSON}), loaded, announced=announced)
    before = out["before"]                                   # the lesson's guidance for the third quarter: 880 to 920
    assert (out["filing"]["accession"], before["filing"]["accession"]) == ("A-Q3", "A-Q2")
    assert (before["low"], before["high"], before["revenue"], before["place"]) == (880 * M, 920 * M, 725.3 * M, "below")
    assert round(before["by_pct"], 1) == 17.6


def test_the_fourth_quarter_is_the_one_before_the_first():
    report = {"form": "10-Q", "accession": "R-Q1-27", "filing_date": "2027-05-05", "report_date": "2027-03-31",
              "primary_document": "q1.htm", "cik": CIK, "url": "https://www.sec.gov/q1-27"}
    annual = Filing("10-K", "R-K-26", "2027-02-20", "2026-12-31", "k.htm", CIK, "https://www.sec.gov/k26")
    now = Filing("8-K", "A-Q1-27", "2027-05-04", "2027-05-04", "a.htm", CIK, "https://www.sec.gov/a27")
    year_end = Filing("8-K", "A-Q4-26", "2027-02-10", "2027-02-10", "a.htm", CIK, "https://www.sec.gov/a26")
    facts = facts_with(fact("R-Q1-27", "10-Q", "Q1", "2027-01-01", "2027-03-31", 1000.0 * M, "2027-05-05"))
    result = {"comparisons": {"quarter": comparison(current=1000.0 * M, start="2027-01-01", ends=("2026-03-31", "2027-03-31"))}}
    documents = {"A-Q1-27": document("For the second quarter of 2027, the Company expects revenue of $1,010 million to $1,050 million.", FIRST.replace("2026", "2027")),
                 "A-Q4-26": document("For the first quarter of 2027, the Company expects revenue of $900 million to $940 million.",
                                     OPENING.replace("Second Quarter 2026", "Fourth Quarter and Full Year 2026"))}
    loaded = company(periodic=[annual], announcements=[now, year_end], facts_json=facts)
    before = g.build_guidance(loaded, report, Sec(**documents), None, result)["before"]
    assert before["filing"]["accession"] == "A-Q4-26" and before["place"] == "above" and round(before["by_pct"], 1) == 6.4


# ---------- what the independent review found (24.12.2026) ----------

@pytest.mark.parametrize("sentence", [
    "For the second quarter of 2026, the Company expects revenue of $950M million plus or minus $20 million.",        # Ciena's form
    "For the second quarter of 2026, the Company expects revenue of $950 million, at the midpoint of the ranges provided in the table below.",
])
def test_a_single_figure_beside_a_spread_that_was_not_read_is_not_shown(sentence):
    # the range was 930 to 970 and only its middle was read: "4.3% above 950" would be said of a quarter 2.2% above the range
    assert before_of(sentence) is None
    now = build(sec(now=document(sentence.replace("second", "third"))))                  # and the same holds for the guidance of now
    assert now["status"] == "unclear" and now["reason"] == g.SPREAD_UNREAD and "low" not in now


def test_a_single_figure_that_may_be_the_revenue_of_the_quarter_before_is_not_shown():
    # the first quarter came in at 905 million: "905 million" in its announcement may be that revenue and not guidance
    assert before_of("For the second quarter of 2026, the Company expects revenue of $905 million.") is None
    assert before_of("For the second quarter of 2026, the Company expects revenue of $900 million.") is None     # 905, written roundly
    assert before_of("For the second quarter of 2026, the Company expects revenue of $880 million.")["place"] == "above"
    # a range is two figures, and neither is taken for the revenue
    assert before_of("For the second quarter of 2026, the Company expects revenue of $905 million to $945 million.")["place"] == "above"


def test_a_single_figure_is_not_shown_when_the_revenue_of_the_quarter_before_is_not_known():
    unread = company(periodic=[g._as_dict(Q1_REPORT)])                      # a report the revenue cannot be read from
    assert g._revenue_then(unread, g._as_dict(Q1_REPORT)) is None and g._revenue_then(company(), g._as_dict(Q1_REPORT)) == 905.0 * M
    assert build(sec(guided("For the second quarter of 2026, the Company expects revenue of $880 million.")), unread)["before"] is None
    ranged = build(loaded=unread)["before"]
    assert ranged["place"] == "above"                                        # a range needs no such check
    assert (ranged["then"], ranged["low_pct"], ranged["top_pct"], ranged["actual_pct"]) == (None, None, None, None)     # and the rise it stood for is not known


UPDATE = Filing("8-K", "A-Q1-B", "2026-05-20", "2026-05-20", "b.htm", CIK, "https://www.sec.gov/b")
RAISED = guided("For the second quarter of 2026, the Company expects revenue of $1,000 million to $1,040 million.")
NO_FIGURE = guided("For the second quarter of 2026, the Company expects gross margin of 60% to 62%.")


def with_two(first, second, **changes):
    loaded = company(announcements=[ANNOUNCEMENT, UPDATE, Q1_ANNOUNCEMENT]) | changes
    client = Sec(**{"A-Q2": LESSON, "A-Q1": first, "A-Q1-B": second})
    return build(client, loaded)["before"], client


def test_two_announcements_of_the_quarter_before_must_agree():
    same, client = with_two(A_QUARTER_AGO, A_QUARTER_AGO)
    assert same["place"] == "above" and same["filing"]["accession"] == "A-Q1" and client.asked == ["A-Q2", "A-Q1", "A-Q1-B"]
    # two weeks later it raised the range: 2.2% above the first, 0.9% under the second, and the page does not pick
    assert with_two(A_QUARTER_AGO, RAISED)[0] is None
    assert with_two(RAISED, A_QUARTER_AGO)[0] is None


def test_an_announcement_without_a_figure_does_not_hide_the_one_that_has_it():
    assert with_two(A_QUARTER_AGO, NO_FIGURE)[0]["filing"]["accession"] == "A-Q1"
    assert with_two(NO_FIGURE, A_QUARTER_AGO)[0]["filing"]["accession"] == "A-Q1-B"       # GitLab, 2026: a short one came first
    assert with_two(NO_FIGURE, NO_FIGURE)[0] is None
    assert with_two(A_QUARTER_AGO, 503)[0] is None                                        # one was not read: they are not known to agree
    two_in_one = guided("For the second quarter of 2026, the Company expects revenue of $930 million to $970 million.</p>"
                        "<p>For the second quarter of 2026, the Company expects revenue of $800 million to $840 million.")
    assert with_two(A_QUARTER_AGO, two_in_one)[0] is None


def test_too_many_announcements_in_one_quarter_are_not_read():
    crowd = [Filing("8-K", f"A-Q1-{n}", f"2026-05-{10 + n}", f"2026-05-{10 + n}", "c.htm", CIK, "https://www.sec.gov/c") for n in range(4)]
    client = Sec(**{"A-Q2": LESSON, "A-Q1": A_QUARTER_AGO} | {filing.accession: A_QUARTER_AGO for filing in crowd})
    assert build(client, company(announcements=[ANNOUNCEMENT, Q1_ANNOUNCEMENT, *crowd]))["before"] is None
    assert client.asked == ["A-Q2"]


def test_an_announcement_filed_after_the_one_of_this_quarter_is_not_the_one_before():
    # this quarter was announced early, on 10.6: what reached SEC on 12.6 was said after it
    early = Filing("8-K", "A-Q2", "2026-06-10", "2026-06-10", "a.htm", CIK, "https://www.sec.gov/a2")
    after = Filing("8-K", "A-Q1", "2026-06-12", "2026-06-12", "a1.htm", CIK, "https://www.sec.gov/a1")
    listed = g._announcements_of(company(announcements=[early, after]), g._as_dict(Q1_REPORT), g._as_dict(early))
    assert listed == []
    kept = g._announcements_of(company(), g._as_dict(Q1_REPORT), g._as_dict(ANNOUNCEMENT))
    assert [a["accession"] for a in kept] == ["A-Q1"]


def restated_year_ago(first, again=727.77 * M):
    """The same quarter a year earlier, as the report of that year filed it and as the report on the page gives it."""
    facts = facts_with(fact("R-Q1", "10-Q", "Q1", "2026-01-01", "2026-03-31", 905.0 * M, "2026-05-06"),
                       fact("R-Q2-25", "10-Q", "Q2", "2025-04-01", "2025-06-30", first, "2025-08-05"))
    result = {"comparisons": {"quarter": comparison()}}
    result["comparisons"]["quarter"]["sources"]["prior"]["revenue"]["values"] = [
        {"concept": "Revenues", "start": "2025-04-01", "end": "2025-06-30", "value": again, "accession": "R-Q2"}]
    return build(loaded=company(facts_json=facts), result=result)


def test_revenue_presented_another_way_since_is_not_set_against_the_old_guidance():
    # Bill, 2026: revenue is now net of rewards, the year-ago quarter was 395.7 million and is 314.5 million in the new report.
    # What it guided a quarter ago was on the old basis: "18.2% under the range" would be said of a quarter that beat it.
    out = restated_year_ago(first=915.0 * M)
    assert out["status"] == "found" and out["before"] is None
    assert restated_year_ago(first=727.77 * M)["before"]["place"] == "above"            # filed twice with the same amount
    assert restated_year_ago(first=727.8 * M)["before"]["place"] == "above"             # the same amount, written more roundly
    assert restated_year_ago(first=729.0 * M)["before"] is None


def test_the_quarter_before_is_read_with_its_own_period_and_filing_day(monkeypatch):
    asked = []
    real = g.read_exhibits

    def spy(client, cik, accession, reported, period_end, filed):
        asked.append((accession, reported, period_end, filed))
        return real(client, cik, accession, reported, period_end, filed)
    monkeypatch.setattr(g, "read_exhibits", spy)
    assert build()["before"]["place"] == "above"
    assert asked[1] == ("A-Q1", 1, "2026-03-31", "2026-05-05")


def test_a_report_that_is_not_a_quarter_back_is_not_the_quarter_before_a_newer_announcement():
    # the page holds the report of the second quarter, and what was announced since ended a year after it
    newer = Filing("8-K", "A-Q3", "2027-08-03", "2027-08-03", "a.htm", CIK, "https://www.sec.gov/a3")
    third = document("For the fourth quarter of 2026, the Company expects revenue of $700 million to $740 million.",
                     OPENING.replace("Second", "Third"))
    announced = {"comparison": comparison(current=725.3 * M, start=None, ends=("2026-06-30", "2027-06-30"))}
    out = build(Sec(**{"A-Q3": third, "A-Q2": LESSON}), company(announcements=[ANNOUNCEMENT, Q1_ANNOUNCEMENT, newer]), announced=announced)
    assert out.get("before") is None


# ---------- as the page holds it ----------

def result_with(**before):
    whole = {"low": 930e6, "high": 970e6, "floor": False, "quote": "Revenue of $930 million to $970 million.",
             "exhibit_url": EXHIBIT, "filing": {"filing_date": "2026-05-05", "url": EXHIBIT}, "revenue": 991.29e6,
             "place": "above", "by_pct": 2.195}
    return {"status": "found", "filing": {"filing_date": "2026-08-04", "url": EXHIBIT}, "exhibit_url": EXHIBIT,
            "low": 880e6, "high": 920e6, "middle": 900e6, "floor": False, "breaks_growth": True, "quote": "Revenue of $880 million to $920 million.",
            "reported": {"revenue": 991.29e6, "end": "2026-06-30"}, "change_pct": -9.2, "top_pct": -7.2, "low_pct": -11.2,
            "growth_pct": 36.2, "year_ago": None, "before": whole | before}


def view_with(**before):
    return build_guidance_view(result_with(**before))


def test_the_view_writes_the_old_guidance_in_its_own_unit():
    assert view_with()["before"] == {"low": "930", "high": "970", "unit_he": "מיליון דולר", "floor": False, "place": "above",
                                     "by": "2.2%", "then": None, "moves": None, "source": {"date": "05.05.2026", "url": EXHIBIT}}
    billions = view_with(low=0.98e9, high=1.02e9, place="inside", by_pct=None)["before"]
    assert (billions["low"], billions["high"], billions["unit_he"], billions["by"]) == ("0.98", "1.02", "מיליארד דולר", None)
    single = view_with(low=950e6, high=950e6, floor=True)["before"]
    assert (single["low"], single["high"], single["floor"]) == ("950", None, True)
    top = view_with(low=950e6, high=991e6, place="top", by_pct=None)["before"]
    assert (top["high"], top["place"], top["by"]) == ("991", "top", None)


def test_what_was_guided_is_not_written_without_where_it_was_said():
    for filing in ({}, {"filing_date": None, "url": EXHIBIT}, {"filing_date": "yesterday"}, "text"):
        assert view_with(filing=filing)["before"] is None
    assert view_with(exhibit_url=None)["before"]["source"]["url"] == EXHIBIT          # without the exhibit, the filing it came in
    # the page links to the announcement: without an address at SEC nothing is written
    assert view_with(exhibit_url="https://example.com/x", filing={"filing_date": "2026-05-05"})["before"] is None
    assert view_with(exhibit_url=None, filing={"filing_date": "2026-05-05", "url": "javascript:alert(1)"})["before"] is None


THEN = {"then": 905e6, "low_pct": (930 / 905 - 1) * 100, "top_pct": (970 / 905 - 1) * 100}       # 2.76% and 7.18%


def test_the_view_writes_the_rise_the_old_guidance_stood_for():
    before = view_with(**THEN)["before"]
    assert before["then"] == "905" and before["moves"] == {"low": {"change": "2.8%", "direction": "up", "arrow": "▲"},
                                                           "top": {"change": "7.2%", "direction": "up", "arrow": "▲"}, "actual": None}
    # with what the quarter did in the end, 991.29 against 905: a rise of 9.5%, above the 7.2% the top stood for
    did = view_with(**THEN, actual_pct=(991.29 / 905 - 1) * 100)["before"]["moves"]["actual"]
    assert did == {"change": "9.5%", "direction": "up", "arrow": "▲"}
    for wrong in (7.0, 2.0, -9.5, 19.5, float("nan"), None, "9.5"):                  # not what the amounts give, or not above the top
        assert view_with(**THEN, actual_pct=wrong)["before"]["moves"]["actual"] is None, wrong
    inside = view_with(low=960e6, high=1000e6, place="inside", by_pct=None, then=905e6, low_pct=(960 / 905 - 1) * 100,
                       top_pct=(1000 / 905 - 1) * 100, actual_pct=(991.29 / 905 - 1) * 100)["before"]["moves"]
    assert (inside["low"]["change"], inside["actual"]["change"], inside["top"]["change"]) == ("6.1%", "9.5%", "10.5%")
    fell = view_with(then=1000e6, low_pct=-7.0, top_pct=-3.0)["before"]["moves"]
    assert (fell["low"]["change"], fell["low"]["direction"], fell["top"]["change"], fell["top"]["direction"]) == ("7.0%", "down", "3.0%", "down")
    single = view_with(low=950e6, high=950e6, then=905e6, low_pct=(950 / 905 - 1) * 100, top_pct=(950 / 905 - 1) * 100)["before"]
    assert single["moves"]["low"] == single["moves"]["top"] and single["moves"]["low"]["change"] == "5.0%"
    billions = view_with(low=0.98e9, high=1.02e9, place="inside", by_pct=None, then=0.9512e9,
                         low_pct=(0.98 / 0.9512 - 1) * 100, top_pct=(1.02 / 0.9512 - 1) * 100)["before"]
    assert billions["then"] == "0.95" and billions["moves"]["low"]["change"] == "3.0%"


@pytest.mark.parametrize("then", [
    {"then": None, "low_pct": 2.8, "top_pct": 7.2}, {"then": 905e6, "low_pct": None, "top_pct": 7.2}, {"then": 905e6, "low_pct": 2.8},
    {"then": -905e6, "low_pct": 2.8, "top_pct": 7.2}, {"then": float("nan"), "low_pct": 2.8, "top_pct": 7.2}, {"then": "905"},
    {"then": 905e6, "low_pct": 12.8, "top_pct": 7.2},           # not what 930 over 905 gives
    {"then": 905e6, "low_pct": 2.8, "top_pct": -7.2},
])
def test_a_rise_that_is_not_whole_is_left_out_and_the_rest_stands(then):
    before = view_with(**then)["before"]
    assert (before["then"], before["moves"], before["by"], before["place"]) == (None, None, "2.2%", "above")


@pytest.mark.parametrize("before", [
    {"place": "sideways"}, {"low": None}, {"low": -1.0}, {"low": 980e6, "high": 930e6}, {"by_pct": None}, {"by_pct": 0.04},
    {"by_pct": float("nan")}, {"place": "inside", "by_pct": 2.0}, {"place": "met", "by_pct": None},
    {"low": 950e6, "high": 950e6, "place": "inside", "by_pct": None}, {"low": 930.12345e6}, {"by_pct": 1234.5},
    {"low": 950e6, "high": 950e6, "place": "top", "by_pct": None}, {"place": "top", "by_pct": 0.3}, {"place": "bottom", "by_pct": 0.3},
])
def test_a_reading_that_is_not_whole_is_not_written(before):
    view = view_with(**before)
    assert view["status"] == "found" and view["before"] is None


def test_without_a_reading_the_view_says_nothing():
    result = result_with()
    for missing in (None, "text", []):
        assert build_guidance_view(result | {"before": missing})["before"] is None
    del result["before"]
    assert build_guidance_view(result)["before"] is None


@pytest.mark.parametrize("before", [
    {}, {"low": 960e6, "high": 1000e6, "place": "inside", "by_pct": None}, {"low": 1000e6, "high": 1040e6, "place": "below", "by_pct": 0.871},
    {"low": 991e6, "high": 991e6, "place": "met", "by_pct": None}, {"low": 950e6, "high": 950e6, "floor": True, "by_pct": 4.35},
    {"low": 0.98e9, "high": 1.02e9, "place": "inside", "by_pct": None}, {"low": 950e6, "high": 991e6, "place": "top", "by_pct": None},
    {"low": 992e6, "high": 1020e6, "place": "below", "by_pct": 0.0716}, {"low": 991.5e6, "high": 1020e6, "place": "bottom", "by_pct": None},
    THEN, {"then": 950.4e6, "low_pct": (930 / 950.4 - 1) * 100, "top_pct": (970 / 950.4 - 1) * 100},
    THEN | {"actual_pct": (991.29 / 905 - 1) * 100},
    {"low": 960e6, "high": 1000e6, "place": "inside", "by_pct": None, "then": 1000e6, "low_pct": -4.0, "top_pct": 0.0, "actual_pct": (991.29 / 1000 - 1) * 100},
    {"low": 991e6, "high": 991e6, "place": "met", "by_pct": None, "then": 905e6, "low_pct": (991 / 905 - 1) * 100,
     "top_pct": (991 / 905 - 1) * 100, "actual_pct": (991.29 / 905 - 1) * 100},
    {"then": 930.2e6, "low_pct": (930 / 930.2 - 1) * 100, "top_pct": (970 / 930.2 - 1) * 100},          # 0.02% under: written with two decimals
    {"then": 930e6, "low_pct": 0.0, "top_pct": (970 / 930 - 1) * 100},
    {"low": 0.98e9, "high": 1.02e9, "place": "inside", "by_pct": None, "then": 0.9512e9,
     "low_pct": (0.98 / 0.9512 - 1) * 100, "top_pct": (1.02 / 0.9512 - 1) * 100},
])
def test_the_view_survives_storage_unchanged(before):
    view = view_with(**before)
    assert view["before"] is not None and clean_guidance_view(json.loads(json.dumps(view))) == view
    if "then" in before:
        assert view["before"]["moves"] is not None


def test_a_stored_rise_edited_by_hand_is_dropped_and_the_rest_stands():
    def kept(**changes):
        view = view_with(**THEN)
        view["before"] = view["before"] | changes
        return clean_guidance_view(json.loads(json.dumps(view)))["before"]
    whole = kept()
    assert whole["then"] == "905" and whole["moves"]["top"]["change"] == "7.2%"
    up = {"direction": "up", "arrow": "▲"}
    for changes in ({"then": None}, {"then": "805"}, {"then": "<b>905</b>"}, {"then": "0"}, {"moves": None}, {"moves": "text"},
                    {"moves": {"low": {"change": "2.8%"} | up}},                                              # one end only
                    {"moves": {"low": {"change": "2.8%"} | up, "top": {"change": "17.2%"} | up}},
                    {"moves": {"low": {"change": "2.8%"} | up, "top": {"change": "7.4%"} | up}},
                    {"moves": {"low": {"change": "2.8%", "direction": "down"}, "top": {"change": "7.2%"} | up}},
                    {"moves": {"low": {"change": "0.0%", "direction": "up"}, "top": {"change": "7.2%"} | up}},
                    {"moves": {"low": {"change": "2.8%", "direction": "flat"}, "top": {"change": "7.2%"} | up}},
                    {"moves": {"low": {"change": "lots", "direction": "up"}, "top": {"change": "7.2%"} | up}}):
        block = kept(**changes)
        assert (block["then"], block["moves"]) == (None, None) and block["by"] == "2.2%", changes
    assert kept(moves={"low": {"change": "2.8%", "direction": "up", "arrow": "<script>"},
                       "top": {"change": "7.2%", "direction": "up"}}) == whole                              # the arrow is written again


def placed(low, high, place, by_pct=None):
    """The quarter ended at 991.29 million against 905 a quarter before, a rise of 9.5%; the old guidance is given."""
    return view_with(low=low * 1e6, high=high * 1e6, place=place, by_pct=by_pct, then=905e6, low_pct=(low / 905 - 1) * 100,
                     top_pct=(high / 905 - 1) * 100, actual_pct=(991.29 / 905 - 1) * 100)


NINE_AND_A_HALF = {"change": "9.5%", "direction": "up", "arrow": "▲"}


@pytest.mark.parametrize("low, high, place, by_pct, brackets, kept", [
    (950, 991, "top", None, ("5.0%", "9.5%"), True),                     # written as the top itself
    (991.9, 1020, "below", 0.0615, ("9.6%", "12.7%"), True),             # under the 9.6% of the bottom
    (960, 1000, "inside", None, ("6.1%", "10.5%"), True),
    (930, 990.7, "above", 0.0596, ("2.8%", "9.5%"), False),              # above the top, and written as the top: 9.5% beside "above"
    (991.5, 1020, "bottom", None, ("9.6%", "12.7%"), False),             # "at the bottom" beside another change than the bottom's
    (950, 992.5, "top", None, ("5.0%", "9.7%"), False),
    (991.5, 1020, "inside", None, ("9.6%", "12.7%"), False),             # "inside the range" beside a change under its bottom
    (992.5, 992.5, "met", None, ("9.7%", "9.7%"), False),
])
def test_what_the_quarter_did_is_written_only_where_it_stands_as_the_place_says(low, high, place, by_pct, brackets, kept):
    view = placed(low, high, place, by_pct)
    moves = view["before"]["moves"]
    assert (moves["low"]["change"], moves["top"]["change"]) == brackets          # the brackets themselves stand
    assert moves["actual"] == (NINE_AND_A_HALF if kept else None)
    # and a stored block cannot bring it back: written in by hand, it is checked against the same place
    view["before"]["moves"] = moves | {"actual": NINE_AND_A_HALF}
    again = clean_guidance_view(json.loads(json.dumps(view)))["before"]
    if kept:
        assert again["moves"] == moves | {"actual": NINE_AND_A_HALF}
    else:                                                   # a place the stored amounts do not give drops the whole block
        assert again is None or again["moves"] == moves | {"actual": None}


def test_a_stored_result_written_as_the_bottom_does_not_stand_beside_below():
    view = placed(991.9, 1020, "below", 0.0615)             # the bottom stood for 9.6%, and the amounts allow up to 9.58%
    for change, kept in (("9.5%", True), ("9.6%", False), ("9.7%", False)):
        view["before"]["moves"]["actual"] = {"change": change, "direction": "up", "arrow": "▲"}
        again = clean_guidance_view(json.loads(json.dumps(view)))["before"]["moves"]
        assert (again["actual"] is not None) == kept and again["low"]["change"] == "9.6%", change


def test_a_quarter_under_the_bottom_and_written_as_the_bottom_keeps_the_distance():
    # 991.473 million against 905 is a rise of 9.56%, and the bottom of the range, 992.2, stood for 9.64%: both are
    # written 9.6%, and "rose by 9.6%, under the bottom" beside "9.6% to 12.7%" would contradict itself
    result = result_with(low=992.2e6, high=1020e6, place="below", by_pct=(1 - 991.473 / 992.2) * 100, revenue=991.473e6,
                         then=905e6, low_pct=(992.2 / 905 - 1) * 100, top_pct=(1020 / 905 - 1) * 100, actual_pct=(991.473 / 905 - 1) * 100)
    result["reported"]["revenue"] = 991.473e6
    view = build_guidance_view(result)
    moves = view["before"]["moves"]
    assert (moves["low"]["change"], moves["actual"], view["before"]["by"]) == ("9.6%", None, "0.1%")
    view["before"]["moves"] = moves | {"actual": {"change": "9.6%", "direction": "up", "arrow": "▲"}}
    cleaned = clean_guidance_view(json.loads(json.dumps(view)))
    assert cleaned["before"]["moves"] == moves
    line = nr.guidance_line(cleaned)["basis"]
    assert line.endswith("(עלייה של 9.6% עד 12.7% מול הרבעון הקודם), ובפועל ההכנסות היו 0.1% מתחת לקצה התחתון של הטווח.")


def test_a_stored_result_has_to_come_from_the_revenue_the_brackets_allow():
    # 1.05 to 1.1 billion against "1" billion, +5.0% and +10.0%: the two changes leave that revenue within half a
    # million of a billion, so 1,120 million after it is a rise of 12.0%, and not of anything "1" alone could give
    result = result_with(low=1.05e9, high=1.1e9, place="above", by_pct=(1120 / 1100 - 1) * 100, revenue=1120e6,
                         then=1e9, low_pct=5.0, top_pct=10.0, actual_pct=12.0)
    result["reported"]["revenue"] = 1120e6
    result |= {"low_pct": (880 / 1120 - 1) * 100, "top_pct": (920 / 1120 - 1) * 100, "change_pct": (900 / 1120 - 1) * 100}
    view = build_guidance_view(result)
    assert view["reported"]["revenue"] == "1,120" and view["before"]["then"] == "1"
    assert view["before"]["moves"]["actual"]["change"] == "12.0%"
    def kept(change):
        edited = json.loads(json.dumps(view))
        edited["before"]["moves"]["actual"] = {"change": change, "direction": "up", "arrow": "▲"}
        return clean_guidance_view(edited)["before"]["moves"]["actual"]
    assert kept("12.0%") is not None and kept("12.1%") is not None
    for change in ("11.4%", "11.7%", "12.3%", "12.6%", "10.0%"):
        assert kept(change) is None, change


def test_a_place_that_is_not_a_word_writes_no_sentence():
    for place in (["above"], {"above": 1}, 7, None):
        assert nr.guidance_line(shown(place=place, moves=moved(move("2.1%"), move("11.5%"), move("14.5%"))))["basis"] == NOW


def test_a_stored_result_edited_by_hand_is_dropped_and_the_brackets_stand():
    def kept(actual):
        view = view_with(**THEN, actual_pct=(991.29 / 905 - 1) * 100)
        view["before"]["moves"] = view["before"]["moves"] | {"actual": actual}
        return clean_guidance_view(json.loads(json.dumps(view)))["before"]["moves"]
    up = {"direction": "up", "arrow": "▲"}
    assert kept({"change": "9.5%"} | up)["actual"] == {"change": "9.5%"} | up
    for actual in (None, "text", {"change": "9.5%", "direction": "down"}, {"change": "19.5%"} | up, {"change": "9.8%"} | up,
                   {"change": "5.0%"} | up,                                                         # inside the range: the block says above
                   {"change": "0.0%", "direction": "flat"}, {"change": "9.5%", "direction": "flat"}, {"change": "<b>9.5%</b>"} | up):
        moves = kept(actual)
        assert moves["actual"] is None and moves["top"]["change"] == "7.2%", actual


def stored(**changes):
    view = view_with()
    view["before"] = view["before"] | changes
    return clean_guidance_view(json.loads(json.dumps(view)))["before"]


def test_a_stored_block_edited_by_hand_cannot_say_what_its_own_numbers_do_not():
    assert stored()["by"] == "2.2%"
    for changes in ({"place": "below"}, {"place": "inside", "by": None}, {"place": "met", "by": None}, {"by": "22.0%"}, {"by": "0.0%"},
                    {"by": None}, {"by": "2.2"}, {"by": "<b>2.2%</b>"}, {"low": "9,300"}, {"high": "9"}, {"low": "980"}, {"high": "x"},
                    {"low": "999,999,999,999,999"}, {"unit_he": "מיליארד דולר"}, {"unit_he": "שקלים"}, {"place": "above "},
                    {"place": "top", "by": None}, {"place": "bottom", "by": None}, {"by": "2.4%"}, {"by": "2.0%"}, {"high": None}):
        assert stored(**changes) is None, changes
    assert stored(by="2.3%") is None and stored(by="2.1%") is None                     # 991.3 over 970 is 2.2% and nothing else
    assert stored(extra="<script>") == stored()
    inside = view_with(low=960e6, high=1000e6, place="inside", by_pct=None)
    inside["before"]["by"] = "3.0%"
    assert clean_guidance_view(json.loads(json.dumps(inside)))["before"] is None


def test_a_stored_block_says_only_what_the_amounts_beside_it_say():
    def kept(revenue, **before):
        block = view_with()["before"] | before
        return _clean_before(json.loads(json.dumps(block)), revenue, "מיליון דולר", "04.08.2026")
    assert kept("991.3")["by"] == "2.2%"
    # the four claims the review got through a wider check: each is said of amounts that show the opposite
    assert kept("957", by="0.1%") is None                              # 957 is inside 930 to 970
    assert kept("942", place="below", by="0.2%") is None               # and so is 942
    assert kept("984", place="inside", by=None) is None                # 984 is 1.4% over the top
    assert kept("957", high=None, low="970", place="met", by=None) is None
    assert kept("984", by="1.4%")["place"] == "above" and kept("957", place="inside", by=None)["place"] == "inside"
    assert kept("970.2", place="top", by=None)["place"] == "top" and kept("969", place="top", by=None) is None
    assert kept("929.8", place="bottom", by=None)["place"] == "bottom" and kept("931", place="bottom", by=None) is None
    assert kept("970.2", high=None, low="970", place="met", by=None)["place"] == "met"
    assert kept("975", high=None, low="970", place="met", by=None) is None


def test_a_stored_block_without_the_day_it_was_said_is_dropped():
    assert stored(source={"date": "99.99.9999", "url": "https://example.com/x"}) is None
    assert stored(source="text") is None and stored(source={"url": EXHIBIT}) is None
    assert stored(source={"date": "05.05.2026", "url": "https://example.com/x"}) is None            # nor without its address at SEC
    assert stored(source={"date": "05.05.2026"}) is None and stored(source={"date": "05.05.2026", "url": EXHIBIT})["source"]["url"] == EXHIBIT
    # said on the day of this quarter's own announcement, or after it: not what was guided a quarter ago
    assert stored(source={"date": "04.08.2026", "url": EXHIBIT}) is None
    assert stored(source={"date": "31.12.2099", "url": EXHIBIT}) is None


# ---------- the sentence in the card ----------

SAID_AT = "https://www.sec.gov/Archives/edgar/data/97476/000009747626000123/pressrelease.htm"


def move(change, direction="up"):
    return {"change": change, "direction": direction, "arrow": ""}


def moved(low, top, actual=None):
    return {"low": low, "top": top, "actual": actual}


def shown(**before):
    block = {"low": "5.4", "high": "5.9", "unit_he": "מיליארד דולר", "floor": False, "place": "above", "by": "2.6%",
             "then": None, "moves": None, "source": {"date": "22.07.2026", "url": SAID_AT}} | before
    return {"status": "found", "low": "5.8", "high": "6.3", "middle": "6.05", "unit_he": "מיליארד דולר", "floor": False,
            "reported": {"revenue": "6.055", "end": "30.09.2026"}, "before": block}


NOW = "היא צופה הכנסות של 5.8 עד 6.3 מיליארד דולר ברבעון הבא, מול 6.055 מיליארד דולר ברבעון שדווח."


SAID = " בדוח הקודם היא צפתה לרבעון הנוכחי 5.4 עד 5.9 מיליארד דולר, ובפועל ההכנסות היו "


@pytest.mark.parametrize("before, sentence", [
    ({}, SAID + "2.6% מעל הקצה העליון של הטווח."),
    ({"place": "below", "by": "1.4%"}, SAID + "1.4% מתחת לקצה התחתון של הטווח."),
    ({"place": "inside", "by": None}, SAID + "בתוך הטווח."),
    ({"place": "top", "by": None}, SAID + "בקצה העליון של הטווח."),
    ({"place": "bottom", "by": None}, SAID + "בקצה התחתון של הטווח."),
    ({"high": None, "low": "880", "unit_he": "מיליון דולר"}, " בדוח הקודם היא צפתה לרבעון הנוכחי 880 מיליון דולר, ובפועל ההכנסות היו 2.6% מעל הצפי."),
    ({"high": None, "place": "below", "by": "0.3%"}, " בדוח הקודם היא צפתה לרבעון הנוכחי 5.4 מיליארד דולר, ובפועל ההכנסות היו 0.3% מתחת לצפי."),
    ({"high": None, "place": "met", "by": None}, " בדוח הקודם היא צפתה לרבעון הנוכחי 5.4 מיליארד דולר, ובפועל ההכנסות היו כמו בצפי."),
    ({"high": None, "floor": True}, " בדוח הקודם היא צפתה לרבעון הנוכחי לפחות 5.4 מיליארד דולר, ובפועל ההכנסות היו 2.6% מעל הרף."),
    ({"high": None, "floor": True, "place": "below", "by": "0.3%"}, " בדוח הקודם היא צפתה לרבעון הנוכחי לפחות 5.4 מיליארד דולר, ובפועל ההכנסות היו 0.3% מתחת לרף."),
    ({"high": None, "floor": True, "place": "met", "by": None}, " בדוח הקודם היא צפתה לרבעון הנוכחי לפחות 5.4 מיליארד דולר, ובפועל ההכנסות היו בדיוק ברף."),
])
def test_the_guidance_line_says_what_was_guided_and_where_the_quarter_ended(before, sentence):
    line = nr.guidance_line(shown(**before))
    assert line["question"] == nr.MET_GUIDANCE_HE and line["basis"] == NOW + sentence and line["source"] == SAID_AT
    assert not any(word in line["basis"] for word in FORBIDDEN_WORDS) and "—" not in line["basis"]


# the rise or fall an amount stands for is written in brackets right after it (Guy, 24.12.2026)
@pytest.mark.parametrize("low, top, brackets", [
    (move("2.1%"), move("11.1%"), "(עלייה של 2.1% עד 11.1% מול הרבעון הקודם)"),
    (move("5.0%", "down"), move("1.0%", "down"), "(ירידה של 5.0% עד 1.0% מול הרבעון הקודם)"),
    (move("2.9%", "down"), move("5.7%"), "(בין ירידה של 2.9% לעלייה של 5.7% מול הרבעון הקודם)"),
    (move("0.0%", "flat"), move("3.0%"), "(עלייה של עד 3.0% מול הרבעון הקודם)"),
    (move("2.0%", "down"), move("0.0%", "flat"), "(ירידה של עד 2.0% מול הרבעון הקודם)"),
    (move("0.0%", "flat"), move("0.0%", "flat"), "(בלי שינוי מול הרבעון הקודם)"),
    (move("0.04%"), move("3.0%"), "(עלייה של 0.04% עד 3.0% מול הרבעון הקודם)"),
    (move("4.0%"), move("4.0%"), "(עלייה של 4.0% מול הרבעון הקודם)"),                       # both ends are written the same
])
def test_the_rise_the_old_guidance_stood_for_stands_in_brackets_after_the_amounts(low, top, brackets):
    line = nr.guidance_line(shown(moves={"low": low, "top": top}, then="5.29"))
    assert line["basis"] == NOW + f" בדוח הקודם היא צפתה לרבעון הנוכחי 5.4 עד 5.9 מיליארד דולר {brackets}, ובפועל ההכנסות היו 2.6% מעל הקצה העליון של הטווח."
    assert nr.guidance_line(shown(moves=moved(low, top), then="5.29")) == line


# beside the change the guidance stood for, the sentence says what the quarter did in the end (Guy, 24.12.2026)
RANGED = " בדוח הקודם היא צפתה לרבעון הנוכחי 5.4 עד 5.9 מיליארד דולר (עלייה של 2.1% עד 11.5% מול הרבעון הקודם), ובפועל ההכנסות "


@pytest.mark.parametrize("before, actual, ended", [
    ({}, move("14.5%"), "עלו ב-14.5%, מעל הקצה העליון של הטווח."),
    ({"place": "below", "by": "1.4%"}, move("0.7%"), "עלו ב-0.7%, מתחת לקצה התחתון של הטווח."),
    ({"place": "below", "by": "5.4%"}, move("3.4%", "down"), "ירדו ב-3.4%, מתחת לקצה התחתון של הטווח."),
    ({"place": "below", "by": "2.1%"}, move("0.0%", "flat"), "לא השתנו, מתחת לקצה התחתון של הטווח."),
    ({"place": "inside", "by": None}, move("10.8%"), "עלו ב-10.8%, בתוך הטווח."),
    ({"place": "top", "by": None}, move("11.5%"), "עלו ב-11.5%, בקצה העליון של הטווח."),
    ({"place": "bottom", "by": None}, move("2.1%"), "עלו ב-2.1%, בקצה התחתון של הטווח."),
])
def test_the_sentence_says_what_the_quarter_did_beside_what_was_guided(before, actual, ended):
    line = nr.guidance_line(shown(moves=moved(move("2.1%"), move("11.5%"), actual), then="5.29", **before))
    assert line["basis"] == NOW + RANGED + ended
    assert (before.get("by") or "2.6%") + " מ" not in line["basis"]                  # the distance in dollars is not written beside it


def test_a_single_figure_and_a_floor_say_what_the_quarter_did():
    one = moved(move("4.2%"), move("4.2%"), move("6.9%"))
    said = " 5.4 מיליארד דולר (עלייה של 4.2% מול הרבעון הקודם), ובפועל ההכנסות עלו ב-6.9%, "
    assert said + "מעל הצפי." in nr.guidance_line(shown(high=None, moves=one))["basis"]
    under = moved(move("4.2%"), move("4.2%"), move("3.9%"))
    assert "ובפועל ההכנסות עלו ב-3.9%, מתחת לצפי." in nr.guidance_line(shown(high=None, place="below", by="0.3%", moves=under))["basis"]
    same = moved(move("4.2%"), move("4.2%"), move("4.2%"))
    assert "ובפועל ההכנסות עלו ב-4.2%, כמו בצפי." in nr.guidance_line(shown(high=None, place="met", by=None, moves=same))["basis"]
    floor = nr.guidance_line(shown(high=None, floor=True, moves=one))["basis"]
    assert " לפחות 5.4 מיליארד דולר (עלייה של לפחות 4.2% מול הרבעון הקודם), ובפועל ההכנסות עלו ב-6.9%, מעל הרף." in floor
    assert "ובפועל ההכנסות עלו ב-3.9%, מתחת לרף." in nr.guidance_line(shown(high=None, floor=True, place="below", by="0.3%", moves=under))["basis"]
    assert "ובפועל ההכנסות עלו ב-4.2%, בדיוק ברף." in nr.guidance_line(shown(high=None, floor=True, place="met", by=None, moves=same))["basis"]


@pytest.mark.parametrize("actual", [None, "text", {}, move("lots"), move("9.5%", "sideways"), move("<b>9%</b>"), {"direction": "up"}])
def test_without_a_whole_result_the_sentence_keeps_the_distance(actual):
    line = nr.guidance_line(shown(moves=moved(move("2.1%"), move("11.5%"), actual)))
    assert line["basis"] == NOW + RANGED + "היו 2.6% מעל הקצה העליון של הטווח."
    # and what the quarter did is never written without the change the guidance stood for
    alone = nr.guidance_line(shown(moves={"actual": move("14.5%")}))
    assert alone["basis"] == NOW + SAID + "2.6% מעל הקצה העליון של הטווח."


def test_a_single_figure_and_a_floor_carry_one_change_in_brackets():
    one = {"low": move("4.2%"), "top": move("4.2%")}
    assert " 5.4 מיליארד דולר (עלייה של 4.2% מול הרבעון הקודם), ובפועל" in nr.guidance_line(shown(high=None, moves=one))["basis"]
    fell = {"low": move("9.0%", "down"), "top": move("9.0%", "down")}
    assert "(ירידה של 9.0% מול הרבעון הקודם)" in nr.guidance_line(shown(high=None, moves=fell))["basis"]
    # a floor: "at least 5.4" is a rise of at least that much, or a fall of that much at most
    same = {"low": move("0.0%", "flat"), "top": move("0.0%", "flat")}
    for moves, brackets in ((one, "(עלייה של לפחות 4.2% מול הרבעון הקודם)"), (fell, "(ירידה של עד 9.0% מול הרבעון הקודם)"),
                            (same, "(בלי ירידה מול הרבעון הקודם)")):
        assert f" לפחות 5.4 מיליארד דולר {brackets}, ובפועל" in nr.guidance_line(shown(high=None, floor=True, moves=moves))["basis"]
    two = {"low": move("4.2%"), "top": move("6.0%")}                        # a floor is one figure: two changes beside it say nothing
    assert " לפחות 5.4 מיליארד דולר, ובפועל" in nr.guidance_line(shown(high=None, floor=True, moves=two))["basis"]


@pytest.mark.parametrize("moves", [
    None, "text", {}, {"low": move("2.1%")}, {"low": move("2.1%"), "top": "text"}, {"low": move("lots"), "top": move("3.0%")},
    {"low": move("2.1%", "sideways"), "top": move("3.0%")}, {"low": move("<b>2%</b>"), "top": move("3.0%")},
    {"low": move("2.1%", ["up"]), "top": move("3.0%")}, {"low": {"direction": "up"}, "top": move("3.0%")},
])
def test_brackets_that_are_not_whole_are_left_out_of_the_sentence(moves):
    assert nr.guidance_line(shown(moves=moves))["basis"] == NOW + SAID + "2.6% מעל הקצה העליון של הטווח."


def test_the_guidance_for_the_next_quarter_carries_its_own_brackets():
    block = shown() | {"before": None}
    ends = {"low": move("4.2%", "down"), "top": move("4.0%")}
    assert nr.guidance_line(block | {"moves": ends})["basis"] == (
        "היא צופה הכנסות של 5.8 עד 6.3 מיליארד דולר (בין ירידה של 4.2% לעלייה של 4.0%) ברבעון הבא, מול 6.055 מיליארד דולר ברבעון שדווח.")
    assert nr.guidance_line(block | {"moves": None})["basis"] == NOW and nr.guidance_line(block | {"moves": "text"})["basis"] == NOW
    assert nr.guidance_line(block | {"range": ends})["basis"] == NOW               # only what `views._next_moves` checked is written
    fell = {"low": move("4.2%", "down"), "top": move("4.2%", "down")}
    single = block | {"high": None, "middle": None, "moves": fell}
    assert nr.guidance_line(single)["basis"] == (
        "היא צופה הכנסות של 5.8 מיליארד דולר (ירידה של 4.2%) ברבעון הבא, מול 6.055 מיליארד דולר ברבעון שדווח.")
    # a floor is never given an exact fall: "at least 5.8" is a fall of 4.2% at most
    assert nr.guidance_line(single | {"floor": True})["basis"].startswith("היא צופה הכנסות של לפחות 5.8 מיליארד דולר (ירידה של עד 4.2%) ברבעון הבא")
    risen = single | {"floor": True, "moves": {"low": move("2.6%"), "top": move("2.6%")}}
    assert nr.guidance_line(risen)["basis"].startswith("היא צופה הכנסות של לפחות 5.8 מיליארד דולר (עלייה של לפחות 2.6%) ברבעון הבא")
    assert "source" not in nr.guidance_line(block)


def next_quarter(low, high, revenue, **kwargs):
    """The guidance block of the page for a range (or one figure) against a reported quarter, all in dollars."""
    middle = (low + high) / 2
    pct = lambda amount: (amount / revenue - 1) * 100                              # noqa: E731
    return build_guidance_view({"status": "found", "filing": {"filing_date": "2026-08-04", "url": EXHIBIT}, "exhibit_url": EXHIBIT,
                                "low": low, "high": high, "middle": middle, "floor": False, "quote": "Revenue.",
                                "reported": {"revenue": revenue, "end": "2026-06-30"}, "change_pct": pct(middle), "top_pct": pct(high),
                                "low_pct": pct(low), "growth_pct": 5.0, "year_ago": None, "before": None} | kwargs)


def test_the_page_gives_the_card_the_changes_its_own_amounts_give():
    view = next_quarter(5.8e9, 6.3e9, 6.055e9)
    assert (view["moves"]["low"]["change"], view["moves"]["low"]["direction"]) == ("4.2%", "down")
    assert (view["moves"]["top"]["change"], view["moves"]["top"]["direction"]) == ("4.0%", "up")
    one = next_quarter(880e6, 880e6, 991.29e6)
    assert one["moves"]["low"] == one["moves"]["top"] == one["change"]
    for view in (view, one, next_quarter(1190e6, 1200e6, 1197.1e6), next_quarter(126.1e9, 133.9e9, 115.84e9)):
        assert view["moves"] is not None and clean_guidance_view(json.loads(json.dumps(view))) == view


def test_a_quarter_written_as_the_guidance_itself_is_written_more_finely_beside_a_change():
    # 5 billion against 5.004 billion is a fall of 0.1%: "5 against 5" would read as no change at all
    one = next_quarter(5.0e9, 5.0e9, 5.004e9)
    assert (one["reported"]["revenue"], one["moves"]["low"]["change"], one["moves"]["low"]["direction"]) == ("5.004", "0.1%", "down")
    ranged = next_quarter(1.8e9, 1.9e9, 1.798e9)                                       # Ciena in 2026: 1.8 to 1.9 against 1.798
    assert ranged["reported"]["revenue"] == "1.798" and ranged["moves"]["low"]["direction"] == "up"
    small = next_quarter(100e6, 100e6, 100.04e6)
    assert (small["reported"]["revenue"], small["moves"]["low"]["change"]) == ("100.04", "0.04%")
    for view in (one, ranged, small):
        assert clean_guidance_view(json.loads(json.dumps(view))) == view
    # too close to be written apart: the amounts stand without brackets
    near = next_quarter(5.0e9, 5.0e9, 5.0002e9)
    assert near["status"] == "found" and (near["moves"] is None or near["moves"]["low"]["direction"] == "flat")
    assert "(" not in nr.guidance_line(near)["basis"] or "בלי שינוי" in nr.guidance_line(near)["basis"]
    same = next_quarter(1000e6, 1000e6, 1000e6)
    assert same["status"] == "unclear" or same["moves"]["low"]["direction"] == "flat"


def test_a_stored_block_cannot_put_a_change_in_brackets_that_its_amounts_do_not_give():
    def card(low, high, revenue, **changes):
        view = next_quarter(low, high, revenue)
        stored = clean_guidance_view(json.loads(json.dumps(view | changes)))
        return stored, nr.guidance_line(stored)["basis"]
    up, down, flat = {"direction": "up", "arrow": "▲"}, {"direction": "down", "arrow": "▼"}, {"direction": "flat", "arrow": ""}
    whole, said = card(990e6, 990e6, 1000e6)
    assert whole["moves"] is not None and "990 מיליון דולר (ירידה של 1.0%) ברבעון הבא, מול 1,000 מיליון דולר" in said
    # each of these got through the wider check of the block itself, and none is written in the card
    for change in ({"change": "0.4%"} | up, {"change": "8.0%"} | flat, {"change": "0.0%"} | up, {"change": "0.4%"} | down,
                   {"change": "0.0%"} | flat, {"change": "2.0%"} | down):
        stored, said = card(990e6, 990e6, 1000e6, change=change)
        assert stored["status"] == "unchecked" or (stored["moves"] is None and "(" not in said), change
    for ends in ({"low": {"change": "0.4%"} | up, "top": {"change": "1.0%"} | down},
                 {"low": {"change": "1.0%"} | down, "top": {"change": "0.9%"} | up},
                 {"low": {"change": "2.0%"} | down, "top": {"change": "0.0%"} | flat}):
        stored, said = card(990e6, 1000e6, 1001e6, range=ends)
        assert stored["status"] == "found" and stored["moves"] is None and "(" not in said, ends
    stored, said = card(990e6, 990e6, 1000e6, moves={"low": {"change": "9.0%"} | up, "top": {"change": "9.0%"} | up})
    assert stored == whole and "(ירידה של 1.0%)" in said                                # what storage says the brackets are is not read


def test_one_revenue_has_to_give_both_changes():
    from backend.views import _moves_fit
    up, down = {"direction": "up"}, {"direction": "down"}
    fits = lambda moves, low, high, then, unit="מיליארד דולר": _moves_fit(moves, low, high, then, unit)     # noqa: E731
    assert fits({"low": {"change": "2.8%"} | up, "top": {"change": "7.2%"} | up}, "930", "970", "905", "מיליון דולר")
    # a single figure has one change, and the ends of a range cannot each lean on another revenue
    assert not fits({"low": {"change": "0.5%"} | up, "top": {"change": "0.5%"} | down}, "1", None, "1")
    assert not fits({"low": {"change": "0.5%"} | up, "top": {"change": "0.4%"} | down}, "1", "1.001", "1")
    assert not fits({"low": {"change": "7.2%"} | up, "top": {"change": "2.8%"} | up}, "930", "970", "905", "מיליון דולר")     # the ends the other way
    assert not fits({"low": {"change": "2.8%"} | up, "top": {"change": "7.2%"} | up}, "930", "970", "0", "מיליון דולר")
    assert not fits({"low": {"change": "2.8%"} | up, "top": {"change": "7.2%"} | up}, "930", "970", "9,999,999,999,999", "מיליון דולר")


def test_the_address_of_an_announcement_is_a_folder_or_a_named_file():
    from backend.views import _guidance_source_url
    folder = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000050"
    assert _guidance_source_url(folder) and _guidance_source_url(folder + "/q1fy27pr.htm")
    for bad in (folder + "/..", folder + "/.", folder + "/", folder + "/../x", folder + "\n", "javascript:alert(1)", None, ["x"]):
        assert _guidance_source_url(bad) is None, bad


@pytest.mark.parametrize("before", [
    None, "text", {"place": "sideways"}, {"low": "<b>5</b>"}, {"high": "x"}, {"unit_he": "שקלים"}, {"by": "lots"}, {"by": None},
    {"place": "inside"}, {"place": "inside", "high": None, "by": None}, {"place": "met", "by": None}, {"low": None},
    {"place": "top"}, {"place": "top", "high": None, "by": None}, {"place": "bottom", "high": None, "by": None},
    {"source": None}, {"source": {"date": "22.07.2026", "url": None}}, {"source": {"date": "22.07.2026", "url": "https://example.com/x"}},
    {"source": {"date": "22.07.2026", "url": "javascript:alert(1)"}}, {"source": {"date": "22.07.2026", "url": ["x"]}},
])
def test_a_block_that_is_not_whole_adds_nothing_to_the_line(before):
    guidance = shown() | {"before": before} if not isinstance(before, dict) else shown(**before)
    line = nr.guidance_line(guidance)
    assert line["basis"] == NOW and "source" not in line


def test_the_card_carries_the_sentence_and_a_stored_card_cannot_say_another():
    said = nr.guidance_line(shown())
    card = nr.clean_next_report({"lines": [said]}, shown(), reading())
    assert card["lines"] == [said]
    forged = dict(said, basis=said["basis"].replace("מעל", "מתחת ל"), source="https://example.com/x")
    assert nr.clean_next_report({"lines": [forged]}, shown(), reading())["lines"] == [said]          # written again from the block
    alone = nr.clean_next_report({"lines": [forged]}, shown() | {"before": None}, reading())["lines"][0]
    assert alone["basis"] == NOW and "source" not in alone


def test_a_stored_line_of_another_subject_cannot_bring_a_link():
    kept = nr.clean_next_report({"lines": [{"key": "growth", "label": "צמיחה", "question": nr.Q_GROWTH_KEEPS,
                                            "basis": "ברבעון הזה הן גדלו ב-36.2% מול הרבעון המקביל אשתקד.",
                                            "source": "https://example.com/x"}]}, None, reading())
    assert kept is not None and [set(line) for line in kept["lines"]] == [{"key", "label", "question", "basis"}]


# ---------- on the page ----------

BEFORE_ROW = {"form": "8-K", "filingDate": "2026-05-19", "reportDate": "2026-05-19", "items": "2.02,9.01",
              "accessionNumber": "0001045810-26-000050", "primaryDocument": "nvda-20260519.htm",
              "acceptanceDateTime": "2026-05-19T20:20:00.000Z"}
BEFORE_FOLDER = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000050"
BEFORE_INDEX = f"{BEFORE_FOLDER}/0001045810-26-000050-index-headers.html"
BEFORE_EXHIBIT = f"{BEFORE_FOLDER}/q1fy27pr.htm"
FIRST_QUARTER = "<p>NVIDIA Announces Financial Results for First Quarter Fiscal 2027</p>" + "<p>Data center demand stayed strong.</p>" * 40
AROUND = release("Revenue is expected to be $95.0 billion, plus or minus 2%.")


def earlier(sentence="Revenue is expected to be $91.0 billion, plus or minus 2%."):
    return (f"<html><body>{FIRST_QUARTER}<p>Outlook</p><p>NVIDIA's outlook for the second quarter of fiscal 2027 is as follows:</p>"
            f"<ul><li>{sentence}</li></ul></body></html>")


def site(nvda_submissions, nvda_facts, nvda_announced, before=None, now=AROUND, **kwargs):
    facts = copy.deepcopy(nvda_facts)
    gaap = facts["facts"]["us-gaap"]
    for tag, entries in nvda_announced["year_ago_facts"].items():
        gaap.setdefault(tag, {"units": {}})["units"].setdefault("USD", []).extend(copy.deepcopy(entries))
    routes = {INDEX: FakeResponse(200, content=index_of("q2fy27pr.htm").encode()), EXHIBIT: FakeResponse(200, content=now.encode("utf-8"))}
    if before is not None:
        routes |= {BEFORE_INDEX: FakeResponse(200, content=index_of("q1fy27pr.htm").encode()),
                   BEFORE_EXHIBIT: FakeResponse(200, content=before.encode("utf-8"))}
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, submissions_with(nvda_submissions, ANNOUNCED, BEFORE_ROW)),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, facts), **routes})
    return create_app(SecClient(TEST_UA, session=session, min_interval=0), finnhub=Finnhub(), tiingo=Tiingo(), **kwargs), session


def page(*args, **kwargs):
    app, session = site(*args, **kwargs)
    resp = app.test_client().get("/summary/NVDA")
    assert resp.status_code == 200
    return text_of(resp), session


def test_the_card_and_the_guidance_block_show_the_guidance_of_a_quarter_ago(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    html, session = page(nvda_submissions, nvda_facts, nvda_announced, before=earlier())
    card = plain(section(html))
    # 91 billion, plus or minus 2%: 89.18 to 92.82; the quarter came in at 96.221, 3.7% over the top
    # the quarter before it was 81.615 billion: the old range stood for a rise of 9.3% to 13.7%
    assert ("בדוח הקודם היא צפתה לרבעון הנוכחי 89.18 עד 92.82 מיליארד דולר (עלייה של 9.3% עד 13.7% מול הרבעון הקודם), "
            "ובפועל ההכנסות עלו ב-17.9%, מעל הקצה העליון של הטווח." in card)                 # 96.221 against 81.615
    # and the guidance for the next quarter, 93.1 to 96.9 against 96.22, is written with its own brackets
    assert "היא צופה הכנסות של 93.1 עד 96.9 מיליארד דולר (בין ירידה של 3.2% לעלייה של 0.7%) ברבעון הבא, מול 96.22 מיליארד דולר ברבעון שדווח." in card
    # the source is a small link beside the line, and the guidance block says nothing more about it
    assert section(html).count(f'<a class="next-source" href="{BEFORE_EXHIBIT}" target="_blank" rel="noopener noreferrer">מקור SEC</a>') == 1
    assert html.count(BEFORE_EXHIBIT) == 1 and "הצפי שנתנה בדוח הקודם" not in html and 'data-line="before"' not in html
    assert [url for url, _ in session.calls if "/Archives/" in url] == [INDEX, EXHIBIT, BEFORE_INDEX, BEFORE_EXHIBIT]
    assert not any(word in html for word in FORBIDDEN_WORDS) and not any(leak in html for leak in LEAKS)


@pytest.mark.parametrize("sentence, ended", [
    ("Revenue is expected to be $96.0 billion, plus or minus 2%.", "בתוך הטווח"),
    ("Revenue is expected to be $100.0 billion, plus or minus 2%.", "מתחת לקצה התחתון של הטווח"),
    ("Revenue is expected to be approximately $90.3 billion.", "מעל הצפי"),
    ("Revenue is expected to be at least $90.3 billion.", "מעל הרף"),
])
def test_each_place_reads_as_it_was(nvda_submissions, nvda_facts, nvda_announced, frozen_today, sentence, ended):  # noqa: F811
    html, _ = page(nvda_submissions, nvda_facts, nvda_announced, before=earlier(sentence))
    assert f"ובפועל ההכנסות עלו ב-17.9%, {ended}." in plain(section(html))


def test_a_floor_is_written_as_a_floor_with_the_rise_it_stood_for(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    html, _ = page(nvda_submissions, nvda_facts, nvda_announced, before=earlier("Revenue is expected to be at least $90.3 billion."))
    assert "בדוח הקודם היא צפתה לרבעון הנוכחי לפחות 90.3 מיליארד דולר (עלייה של לפחות 10.6% מול הרבעון הקודם), ובפועל" in plain(section(html))


@pytest.mark.parametrize("before", [
    None,                                                                     # SEC has no such exhibit
    earlier("Gross margin is expected to be 72.0%."),                         # no revenue guidance a quarter ago
    earlier().replace("First Quarter", "Second Quarter"),                     # not the announcement of the quarter before
    earlier('Revenue is expected to be $91.0 billion, plus or minus 2%. <script>alert(1)</script>'),
])
def test_without_a_clear_figure_a_quarter_ago_the_page_is_as_it_was(nvda_submissions, nvda_facts, nvda_announced, frozen_today, before):  # noqa: F811
    html, _ = page(nvda_submissions, nvda_facts, nvda_announced, before=before)
    card = plain(section(html))
    assert "<script>alert" not in html
    if before is not None and "<script>" in before:
        assert "בדוח הקודם היא צפתה" in card                                 # the figure is read, the markup is not shown
    else:
        assert "בדוח הקודם היא צפתה" not in card and "next-source" not in html
    assert "היא צופה הכנסות של 93.1 עד 96.9 מיליארד דולר (בין ירידה של 3.2% לעלייה של 0.7%) ברבעון הבא" in card


def test_a_saved_analysis_shows_the_same_sentence_and_source(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    stub = StubSupabase()
    app, _ = site(nvda_submissions, nvda_facts, nvda_announced, before=earlier(), supabase=stub, session_secret=TEST_SECRET)
    app.test_client_class = BrowserClient
    http = app.test_client()
    sign_up(http)
    live = text_of(http.get("/summary/NVDA"))
    saved = main_of(text_of(saved_page(http, stub)))
    assert section(saved) == section(live) and "ובפועל ההכנסות עלו ב-17.9%, מעל הקצה העליון של הטווח." in plain(section(saved))
    assert saved.count("next-source") == 1 and saved.count(f'href="{BEFORE_EXHIBIT}"') == 1
    assert "(עלייה של 9.3% עד 13.7% מול הרבעון הקודם)" in plain(section(saved))
    (row,) = stub.rows
    kept = unpack_snapshot(row)["g"]["before"]
    assert kept == {"low": "89.18", "high": "92.82", "unit_he": "מיליארד דולר", "floor": False, "place": "above", "by": "3.7%",
                    "then": "81.61", "moves": {"low": {"change": "9.3%", "direction": "up", "arrow": "▲"},
                                               "top": {"change": "13.7%", "direction": "up", "arrow": "▲"},
                                               "actual": {"change": "17.9%", "direction": "up", "arrow": "▲"}},
                    "source": {"date": "19.05.2026", "url": BEFORE_EXHIBIT}}
    assert pack_snapshot({"g": {"before": kept}}) is not None
