"""The guidance for the full year: when it is shown beside the guidance for the next quarter, and what the
filings must say for the figure to be shown (backend/guidance.py, `annual_guidance`).

The same small company as test_guidance.py: a second quarter that ended on 30.6.2026 with revenue of 991.29
million, 1,900 million since the fiscal year began, and 3,110 million in the full year before.
"""
import copy
import re

import pytest

from backend import guidance as g
from backend.filings import Filing
from backend.sec_client import SecError
from backend.views import build_guidance_view, clean_guidance_view
from tests.test_guidance import ANNOUNCEMENT, CIK, FACTS, LESSON, M, OPENING, REPORT, Sec, comparison, company, document, fact

B = 1e9
HALF = fact("R-Q2", "10-Q", "Q2", "2026-01-01", "2026-06-30", 1900.0 * M, "2026-08-05")
QUARTER = "For the third quarter of 2026, the Company expects revenues to be within the range of $880 million to $920 million."


def facts(*more, without=()):
    out = copy.deepcopy(FACTS)
    rows = out["facts"]["us-gaap"]["Revenues"]["units"]["USD"]
    rows[:] = [row for row in rows if (row["start"], row["end"]) not in without] + list(more)
    return out


def release(*sentences, opening=OPENING):
    return f"<html><body>{opening}<p>Outlook</p>" + "".join(f"<p>{sentence}</p>" for sentence in sentences) + "</body></html>"


def year(amount="$3.9 billion to $4.1 billion"):
    return f"For the full year 2026, the Company expects revenues of {amount}."


def build(sec, loaded=None, report=REPORT, result="default", **kwargs):
    result = {"comparisons": {"quarter": comparison()}} if result == "default" else result
    return g.build_guidance(loaded or company(facts_json=facts(HALF)), report, sec, None, result, kwargs.get("announced"))


# ---------- when it is shown ----------

def test_the_year_is_shown_beside_the_quarter_and_compared_with_the_year_before():
    out = build(Sec(release(QUARTER, year())))
    assert out["status"] == "found" and out["low"] == 880 * M
    annual = out["annual"]
    assert (annual["low"], annual["high"], annual["middle"], annual["floor"]) == (3900 * M, 4100 * M, 4000 * M, False)
    assert annual["previous"] == {"revenue": 3110.0 * M, "end": "2025-12-31"} and annual["to_date"] == 1900.0 * M
    assert round(annual["change_pct"], 1) == 28.6 and annual["next_year"] is False
    assert annual["quote"].startswith("For the full year 2026") and annual["exhibit_url"] == "https://www.sec.gov/ex0.htm"


def test_the_year_is_shown_when_no_guidance_for_the_quarter_was_found():
    out = build(Sec(release(year())))
    assert out["status"] == "none" and out["annual"]["middle"] == 4.0 * B


def test_the_quarter_stands_alone_when_the_announcement_gives_no_year():
    out = build(Sec(LESSON))
    assert out["status"] == "found" and out["annual"] is None


def test_the_announcement_is_fetched_once_for_the_two_readings():
    sec = Sec(release(QUARTER, year()), release(QUARTER, year()))
    assert build(sec)["annual"] is not None and len(sec.read) == 2


def test_a_failure_in_reading_the_year_leaves_the_quarter_as_it_is(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(g, "annual_guidance", broken)
    out = build(Sec(release(QUARTER, year())))
    assert out["status"] == "found" and out["annual"] is None


def test_nothing_is_read_for_the_year_when_sec_cannot_be_reached():
    out = build(Sec(503))
    assert out["status"] == "unavailable" and "annual" not in out


# ---------- the figure must be borne out by the filings ----------

@pytest.mark.parametrize("amount, why", [
    ("$1.8 billion", g.UNDER_TO_DATE),             # under what the first half already brought in: a quarter's or a part's figure
    ("$1.9 billion", g.UNDER_TO_DATE),             # the first half itself
    ("$1.95 billion", g.UNDER_TWO_QUARTERS),
    ("$2.0 billion", g.FAR_FROM_REST),             # leaves 50 million a quarter after quarters of a billion: a part of the company
    ("$2.3 billion to $2.4 billion", g.FAR_FROM_REST),
    ("$32 billion", g.FAR_FROM_REST),              # another currency, or thousands read as millions
    ("$3.11 billion", g.EQUALS_YEAR),              # the revenue of the year before, written as it was reported
    ("$3.1 billion", g.EQUALS_YEAR),
])
def test_a_figure_the_filings_do_not_bear_out_is_not_shown(amount, why, caplog):
    with caplog.at_level("INFO", logger="backend.guidance"):
        out = build(Sec(release(QUARTER, year(amount))))
    assert out["status"] == "found" and out["annual"] is None
    assert why in caplog.text


def test_a_range_that_holds_the_year_before_is_a_range_and_is_shown():
    assert build(Sec(release(QUARTER, year("$3.0 billion to $3.2 billion"))))["annual"]["middle"] == 3.1 * B


@pytest.mark.parametrize("missing", [
    ("2026-01-01", "2026-06-30"),                  # the fiscal year so far
    ("2025-01-01", "2025-12-31"),                  # the full year before
])
def test_without_the_revenue_to_hold_it_against_the_figure_is_not_shown(missing):
    rows = facts(HALF)
    rows["facts"]["us-gaap"]["Revenues"]["units"]["USD"][:] = [
        row for row in rows["facts"]["us-gaap"]["Revenues"]["units"]["USD"] if (row["start"], row["end"]) != missing]
    out = build(Sec(release(QUARTER, year())), company(facts_json=rows))
    assert out["status"] == "found" and out["annual"] is None


def test_without_the_quarter_or_the_day_it_ended_nothing_is_read():
    sec = Sec(release(QUARTER, year()))
    assert g.annual_guidance(company(facts_json=facts(HALF)), sec, ANNOUNCEMENT.to_dict(), None, {"revenue": 1.0, "concepts": []}, "2026-06-30", False) is None
    assert g.annual_guidance(company(facts_json=facts(HALF)), sec, ANNOUNCEMENT.to_dict(), 2, {"revenue": 1.0, "concepts": []}, None, False) is None
    assert g.annual_guidance(company(facts_json=facts(HALF)), sec, ANNOUNCEMENT.to_dict(), 2, None, "2026-06-30", False) is None
    assert sec.read == []


def test_the_year_so_far_must_hold_the_reported_quarter():
    small = fact("R-Q2", "10-Q", "Q2", "2026-01-01", "2026-06-30", 900.0 * M, "2026-08-05")       # less than the quarter alone
    assert build(Sec(release(QUARTER, year())), company(facts_json=facts(small)))["annual"] is None


def test_a_year_before_restated_since_is_taken_as_it_was_known_when_the_announcement_was_filed():
    later = fact("R-K-26", "10-K", "FY", "2025-01-01", "2025-12-31", 3000.0 * M, "2027-02-20")
    assert build(Sec(release(QUARTER, year())), company(facts_json=facts(HALF, later)))["annual"]["previous"]["revenue"] == 3110.0 * M


# ---------- which year, by the quarter that was reported ----------

def test_after_a_first_quarter_the_year_so_far_is_the_quarter():
    first = {**REPORT, "accession": "R-Q1", "filing_date": "2026-05-05", "report_date": "2026-03-31"}
    announced = Filing("8-K", "A-Q1", "2026-05-04", "2026-05-04", "a.htm", CIK, "https://www.sec.gov/a1")
    rows = facts(fact("R-Q1", "10-Q", "Q1", "2026-01-01", "2026-03-31", 908.71 * M, "2026-05-05"))
    result = {"comparisons": {"quarter": comparison(current=908.71 * M, prior=700.0 * M, growth=29.8, ends=("2025-03-31", "2026-03-31"))}}
    opening = OPENING.replace("Second", "First")
    out = build(Sec(release(year(), opening=opening)), company(facts_json=rows, announcements=[announced]), first, result)
    assert out["reported_quarter"] == 1 and out["annual"]["to_date"] == 908.71 * M and out["annual"]["previous"]["end"] == "2025-12-31"
    # a quarter's figure read as the year's: it is above the first quarter and leaves nothing for the other three
    quarter_as_year = build(Sec(release(year("$950 million"), opening=opening)), company(facts_json=rows, announcements=[announced]), first, result)
    assert quarter_as_year["annual"] is None


FOURTH_REPORT = {"form": "10-K", "accession": "R-K-26", "filing_date": "2027-02-20", "report_date": "2026-12-31",
                 "primary_document": "k.htm", "cik": CIK, "url": "https://www.sec.gov/k"}
FOURTH_ANNOUNCED = Filing("8-K", "A-Q4", "2027-02-18", "2027-02-18", "a.htm", CIK, "https://www.sec.gov/a4")
FOURTH_OPENING = OPENING.replace("Second Quarter 2026", "Fourth Quarter and Full Year 2026")
FOURTH_RESULT = {"comparisons": {"quarter": comparison(current=1100.0 * M, prior=910.0 * M, growth=20.9, ends=("2025-12-31", "2026-12-31"))}}


def fourth(sentence, rows=None):
    rows = rows or facts(fact("R-K-26", "10-K", "FY", "2026-01-01", "2026-12-31", 4000.0 * M, "2027-02-20"))
    return build(Sec(release(sentence, opening=FOURTH_OPENING)), company(facts_json=rows, announcements=[FOURTH_ANNOUNCED]),
                 FOURTH_REPORT, FOURTH_RESULT)


def test_after_a_fourth_quarter_the_year_is_the_next_one_and_is_compared_with_the_year_just_reported():
    out = fourth("For the full year 2027, the Company expects revenues of $4.6 billion to $4.8 billion.")
    annual = out["annual"]
    assert out["reported_quarter"] == 4 and annual["next_year"] is True and annual["to_date"] == 0
    assert annual["previous"] == {"revenue": 4000.0 * M, "end": "2026-12-31"} and round(annual["change_pct"], 1) == 17.5


def test_after_a_fourth_quarter_the_revenue_of_the_year_just_reported_is_not_guidance():
    assert fourth("For the full year 2027, the Company expects revenues of $4.0 billion.")["annual"] is None
    assert fourth("For the full year 2027, the Company expects revenues of $1.1 billion.")["annual"] is None      # the fourth quarter itself
    assert fourth("For the full year 2027, the Company expects revenues of $1.15 billion to $1.2 billion.")["annual"] is None   # the next quarter's


def test_an_announcement_that_came_before_its_report_adds_its_quarter_to_the_year_so_far():
    newer = Filing("8-K", "A-Q3", "2026-11-03", "2026-11-03", "a.htm", CIK, "https://www.sec.gov/a3")
    announced = {"comparison": comparison(current=725.3 * M, prior=836.7 * M, growth=-13.3, ends=("2025-09-30", "2026-09-30"))}
    opening = OPENING.replace("Second", "Third")
    loaded = company(facts_json=facts(HALF), announcements=[ANNOUNCEMENT, newer])
    out = build(Sec(release(year("$3.3 billion to $3.5 billion"), opening=opening)), loaded, announced=announced)
    assert out["reported_quarter"] == 3 and out["annual"]["to_date"] == pytest.approx(2625.3 * M)
    assert out["annual"]["previous"] == {"revenue": 3110.0 * M, "end": "2025-12-31"}
    # under the nine months already reported: not the year
    assert build(Sec(release(year("$2.6 billion"), opening=opening)), loaded, announced=announced)["annual"] is None


def test_a_fourth_quarter_announced_before_its_report_is_held_against_nine_months_and_the_quarter():
    third = {**REPORT, "accession": "R-Q3", "filing_date": "2026-11-05", "report_date": "2026-09-30"}
    rows = facts(fact("R-Q3", "10-Q", "Q3", "2026-01-01", "2026-09-30", 2900.0 * M, "2026-11-05"),
                 fact("R-Q3", "10-Q", "Q3", "2026-07-01", "2026-09-30", 1000.0 * M, "2026-11-05"))
    loaded = company(facts_json=rows, announcements=[FOURTH_ANNOUNCED])
    announced = {"comparison": comparison(current=1100.0 * M, prior=910.0 * M, growth=20.9, ends=("2025-12-31", "2026-12-31"))}
    sentence = "For the full year 2027, the Company expects revenues of $4.6 billion to $4.8 billion."
    out = g.build_guidance(loaded, third, Sec(release(sentence, opening=FOURTH_OPENING)), None, None, announced)
    assert out["reported_quarter"] == 4
    assert out["annual"]["previous"] == {"revenue": pytest.approx(4000.0 * M), "end": "2026-12-31"}


def test_the_figures_of_the_year_from_the_filings():
    from datetime import date
    held = g.year_figures(facts(HALF), ["Revenues"], 2, date(2026, 6, 30), "2026-08-04", False, 991.29 * M)
    assert held == {"to_date": 1900.0 * M, "quarters_left": 2, "previous": 3110.0 * M, "previous_end": "2025-12-31"}
    # a fiscal year that does not end a whole number of quarters before the reported one is not this company's year
    assert g.year_figures(facts(HALF), ["Revenues"], 3, date(2026, 6, 30), "2026-08-04", False, 991.29 * M) is None
    assert g.year_figures({}, ["Revenues"], 2, date(2026, 6, 30), "2026-08-04", False, 991.29 * M) is None


# ---------- the view ----------

def shown(sentences=(QUARTER, year())):
    return build_guidance_view(build(Sec(release(*sentences))))


def test_the_view_writes_the_year_in_the_unit_of_its_own_amounts():
    annual = shown()["annual"]
    assert annual == {"low": "3.9", "high": "4.1", "middle": "4", "unit_he": "מיליארד דולר", "floor": False,
                      "previous": {"revenue": "3.11", "end": "31.12.2025"},
                      "change": {"change": "28.6%", "direction": "up", "arrow": "▲"},
                      "quote": "For the full year 2026, the Company expects revenues of $3.9 billion to $4.1 billion.", "url": None}


def test_a_single_figure_and_a_floor_for_the_year():
    single = shown((QUARTER, year("at least $3.5 billion")))["annual"]
    assert (single["low"], single["high"], single["middle"], single["floor"]) == ("3.5", None, None, True)
    assert single["change"]["direction"] == "up"


def test_guidance_under_the_year_before_is_written_as_a_fall():
    annual = shown((QUARTER, year("$2.9 billion to $3.0 billion")))["annual"]
    assert annual["change"] == {"change": "5.1%", "direction": "down", "arrow": "▼"}


def test_the_year_survives_storage_unchanged_and_stands_beside_a_quarter_that_was_not_found():
    for sentences in ((QUARTER, year()), (year(),), (QUARTER, year("at least $3.5 billion"))):
        view = shown(sentences)
        assert view["annual"] is not None and clean_guidance_view(copy.deepcopy(view)) == view


@pytest.mark.parametrize("path, value", [
    (("change", "change"), "60.0%"), (("change", "direction"), "down"), (("previous", "revenue"), "1.11"),
    (("middle",), "3.95"), (("low",), "4.2"), (("unit_he",), "מיליון שקל"), (("previous", "end"), "31.02.2025"),
    (("low",), "<b>3.9</b>"), (("change",), None), (("previous",), None), (("high",), None),
])
def test_a_stored_year_edited_by_hand_cannot_say_what_its_own_numbers_do_not(path, value):
    view = shown()
    node = view["annual"]
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    assert clean_guidance_view(view)["annual"] is None


@pytest.mark.parametrize("change, kept", [
    ("28.6%", True), ("28.4%", True), ("28.8%", True),     # 3.11 billion is written for anything from 3.105 to 3.115
    ("28.3%", False), ("28.9%", False), ("29.0%", False), ("0.0%", False),
])
def test_a_stored_change_is_kept_only_when_a_revenue_written_that_way_gives_it(change, kept):
    view = shown()
    view["annual"]["change"]["change"] = change
    assert (clean_guidance_view(view)["annual"] is not None) is kept


def test_a_stored_change_of_nothing_is_flat_and_only_flat():
    view = shown((QUARTER, year("$3.0 billion to $3.22 billion")))            # the middle is the year before
    assert view["annual"]["change"] == {"change": "0.0%", "direction": "flat", "arrow": ""}
    assert clean_guidance_view(copy.deepcopy(view)) == view
    view["annual"]["change"]["direction"] = "up"
    assert clean_guidance_view(view)["annual"] is None


def test_a_small_company_is_shown_and_comes_back_from_storage():
    result = {"status": "none", "filing": {"filing_date": "2026-08-25", "url": "https://www.sec.gov/Archives/edgar/data/1/a.htm"},
              "annual": {"low": 2.4 * M, "high": 2.6 * M, "middle": 2.5 * M, "floor": False, "quote": None,
                         "previous": {"revenue": 1.2449 * M, "end": "2025-12-31"}, "change_pct": (2.5 / 1.2449 - 1) * 100}}
    view = build_guidance_view(result)
    assert view["annual"]["previous"]["revenue"] == "1.2" and view["annual"]["change"]["change"] == "100.8%"
    assert clean_guidance_view(copy.deepcopy(view)) == view


def test_a_stored_quote_of_the_year_is_cleaned_like_any_quote():
    view = shown()
    view["annual"]["quote"] = "Call 1-800-555-0199 now"
    assert clean_guidance_view(view)["annual"]["quote"] is None


def test_what_is_not_a_year_is_not_shown():
    for stored in (None, "x", [], {"low": "3.9"}):
        view = shown()
        view["annual"] = stored
        assert clean_guidance_view(view)["annual"] is None
    assert build_guidance_view({"status": "unavailable", "filing": ANNOUNCEMENT.to_dict(), "annual": {"low": 1}}).get("annual") is None


def test_one_sentence_that_gave_both_is_quoted_once():
    view = build_guidance_view(build(Sec(release(QUARTER, year()))) | {"quote": year()})
    assert view["source"]["quote"] == year() and view["annual"]["quote"] is None


# ---------- the page ----------

from tests.test_accounts import main_of, saved_page  # noqa: E402
from tests.test_guidance_page import LOWER, OPENING as NVDA_OPENING, block, page, plain, signed_in, site  # noqa: E402
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, text_of  # noqa: E402
from tests.test_reaction_page import frozen_today  # noqa: E402,F401

NVDA_QUARTER = "Revenue is expected to be $80.0 billion, plus or minus 2%."
NVDA_YEAR = "For fiscal 2027, the Company expects revenue of $380 billion to $400 billion."


def with_last_year(nvda_facts):
    """The fixture with the full fiscal year before, written for these tests: 216 billion to 25.1.2026."""
    facts = copy.deepcopy(nvda_facts)
    facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(
        fact("0001045810-26-000021", "10-K", "FY", "2025-01-27", "2026-01-25", 216.0 * B, "2026-02-25"))
    return facts


def nvda_release(*sentences):
    body = "".join(f"<p>{sentence}</p>" for sentence in sentences)
    return f"<html><body>{NVDA_OPENING}<p>Outlook</p>{body}</body></html>"


BOTH = nvda_release("For the third quarter of fiscal 2027, revenue is expected to be $78.4 billion to $81.6 billion.", NVDA_YEAR)
YEAR_ONLY = nvda_release(NVDA_YEAR)


def test_the_page_shows_the_year_under_its_own_title_beside_the_quarter(nvda_submissions, nvda_facts, nvda_announced):
    shown = block(page(nvda_submissions, with_last_year(nvda_facts), nvda_announced, document=BOTH))
    assert 'data-status="found"' in shown
    assert shown.index("<h3>צפי החברה לרבעון הבא</h3>") < shown.index('<h3 class="guide-year">צפי שנתי</h3>')
    assert shown.index('data-line="guidance"') < shown.index('data-line="annual"') < shown.index('data-line="year_before"')
    text = plain(shown)
    assert "הכנסות של 78.4 עד 81.6 מיליארד דולר" in text and "הכנסות של 380 עד 400 מיליארד דולר" in text
    assert "אמצע הטווח 390 מיליארד דולר מול השנה הקודמת 216 מיליארד דולר בשנה שהסתיימה ב- 25.01.2026" in text
    assert re.search(r'data-line="year_before">.*?say-value neutral"><span class="arrow" aria-hidden="true">▲</span> 80\.6%</bdi><span class="sr-only">עלייה</span>',
                     shown, re.S)
    assert f'<q class="guide-quote" dir="ltr" lang="en">{NVDA_YEAR}</q>' in shown and shown.count("<q ") == 2
    assert "מתוך הודעת התוצאות שהוגשה ל-SEC ב- 25.08.2026 ." in text and shown.count('class="react-source"') == 1


def test_the_page_shows_the_year_when_there_is_no_guidance_for_the_quarter(nvda_submissions, nvda_facts, nvda_announced):
    shown = block(page(nvda_submissions, with_last_year(nvda_facts), nvda_announced, document=YEAR_ONLY))
    text = plain(shown)
    assert 'data-status="none"' in shown and "לא נמצא צפי להכנסות של הרבעון הבא." in text
    assert shown.index("לא נמצא צפי") < shown.index("צפי שנתי") and "הכנסות של 380 עד 400 מיליארד דולר" in text
    assert "מתוך הודעת התוצאות שהוגשה ל-SEC ב- 25.08.2026 ." in text and "נבדקה הודעת התוצאות" not in text
    assert 'data-line="annual"' in shown and "say-value bad" not in shown


def test_the_page_says_nothing_about_the_year_when_none_was_read(nvda_submissions, nvda_facts, nvda_announced):
    # no annual guidance in the announcement; annual guidance without the year before in the filings; a figure the filings do not bear out
    for facts, document in ((with_last_year(nvda_facts), LOWER), (nvda_facts, BOTH),
                            (with_last_year(nvda_facts), nvda_release(NVDA_QUARTER, NVDA_YEAR.replace("$380 billion to $400 billion", "$180 billion")))):
        shown = block(page(nvda_submissions, facts, nvda_announced, document=document))
        assert "צפי שנתי" not in shown and 'data-line="annual"' not in shown and "מול השנה הקודמת" not in shown


def test_the_page_rules_hold_with_the_year(nvda_submissions, nvda_facts, nvda_announced):
    app, _ = site(nvda_submissions, with_last_year(nvda_facts), nvda_announced, document=BOTH)
    resp = app.test_client().get("/summary/NVDA")
    html = text_of(resp)
    assert "<script" not in html and " style=" not in html and "<style" not in html and "javascript:" not in html
    assert not any(word in html for word in FORBIDDEN_WORDS) and not any(leak in html for leak in LEAKS)
    assert "—" not in block(html) and "–" not in block(html)


@pytest.mark.parametrize("document", [BOTH, YEAR_ONLY])
def test_a_saved_page_shows_the_year_exactly_as_it_was_seen(nvda_submissions, nvda_facts, nvda_announced, frozen_today, document):  # noqa: F811
    http, stub = signed_in(nvda_submissions, with_last_year(nvda_facts), nvda_announced, document=document)
    seen = text_of(http.get("/summary/NVDA"))
    assert stub.rows[0]["snapshot"]["g"]["annual"]["low"] == "380"
    resp = saved_page(http, stub)
    assert resp.status_code == 200 and block(main_of(text_of(resp))) == block(seen) and "צפי שנתי" in block(seen)


def test_markup_in_the_sentence_of_the_year_cannot_reach_the_page(nvda_submissions, nvda_facts, nvda_announced):
    hostile = NVDA_YEAR.replace("the Company", "the <b onclick=x>Company</b>")
    html = page(nvda_submissions, with_last_year(nvda_facts), nvda_announced, document=nvda_release(hostile))
    assert "onclick" not in html and "<b " not in block(html)


# ---------- a company that moved the end of its fiscal year ----------

def moved_year(gap_days):
    """A first quarter (27.6 to 25.9.2026) after a short period that follows a full year: the year ended `gap_days` before the quarter began."""
    from datetime import date, timedelta
    year_end = date(2026, 6, 27) - timedelta(days=gap_days)
    rows = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        fact("R-Q1", "10-Q", "Q1", "2026-06-27", "2026-09-25", 33.0 * M, "2026-11-06"),
        fact("R-Q1", "10-Q", "Q1", "2025-05-31", "2025-08-29", 11.0 * M, "2026-11-06"),
        fact("R-Q1", "10-Q", "Q1", (year_end + timedelta(days=1)).isoformat(), "2026-06-26", 0.6 * M, "2026-11-06"),
        fact("R-K", "10-K", "FY", (year_end - timedelta(days=363)).isoformat(), year_end.isoformat(), 50.0 * M, "2026-07-27"),
    ]}}}}}
    report = {**REPORT, "accession": "R-Q1", "filing_date": "2026-11-06", "report_date": "2026-09-25"}
    announced = Filing("8-K", "A-Q1", "2026-11-02", "2026-11-02", "a.htm", CIK, "https://www.sec.gov/a1")
    result = {"comparisons": {"quarter": comparison(current=33.0 * M, prior=11.0 * M, growth=200.0, ends=("2025-08-29", "2026-09-25"))}}
    sentence = "For fiscal 2027 ending June 25, 2027, the Company now expects revenue of $150 million."
    opening = OPENING.replace("Second Quarter 2026", "First Quarter Fiscal 2027")
    return build(Sec(release(sentence, opening=opening)), company(facts_json=rows, announcements=[announced]), report, result)


def test_a_short_period_between_two_fiscal_years_does_not_hide_the_year_before():
    annual = moved_year(29)["annual"]              # Aehr Test Systems, 2.11.2026: the year ended 29.5, the next one began 27.6
    assert annual["previous"] == {"revenue": 50.0 * M, "end": "2026-05-29"} and annual["to_date"] == 33.0 * M
    assert round(annual["change_pct"], 1) == 200.0
    assert moved_year(1)["annual"]["previous"]["end"] == "2026-06-26"


def test_a_year_that_ended_long_before_the_guided_one_began_is_not_the_year_before():
    assert moved_year(60)["annual"] is None and moved_year(180)["annual"] is None


# ---------- what the fourth review found (26.12.2026): the year before must be the same measure, on the same basis ----------

def rows_of(facts_json):
    return facts_json["facts"]["us-gaap"]["Revenues"]["units"]["USD"]


def test_a_year_ago_quarter_that_was_restated_hides_the_year(caplog):
    # the new report states the year-ago quarter at 727.77; it was first filed at 900: the year before is on the old basis
    first = fact("R-Q2-25", "10-Q", "Q2", "2025-04-01", "2025-06-30", 900.0 * M, "2025-08-05")
    result = {"comparisons": {"quarter": comparison() | {"sources": {
        "current": {"revenue": {"values": [{"concept": "Revenues"}]}},
        "prior": {"revenue": {"values": [{"concept": "Revenues", "value": 727.77 * M, "start": "2025-04-01", "end": "2025-06-30"}]}}}}}}
    sec = lambda: Sec(release(QUARTER, year("$2.9 billion")))
    with caplog.at_level("INFO", logger="backend.guidance"):
        assert build(sec(), company(facts_json=facts(HALF, first)), result=result)["annual"] is None
    assert g.RESTATED_BASIS in caplog.text
    assert build(sec(), company(facts_json=facts(HALF)), result=result)["annual"]["previous"]["revenue"] == 3110.0 * M


def test_the_year_before_is_read_only_under_the_tag_of_the_quarter():
    # the quarter is total revenue; the only full year in the filings is revenue from contracts, another measure
    rows = facts(HALF)
    rows_of(rows)[:] = [row for row in rows_of(rows) if (row["start"], row["end"]) != ("2025-01-01", "2025-12-31")]
    rows["facts"]["us-gaap"]["RevenueFromContractWithCustomerExcludingAssessedTax"] = {"units": {"USD": [
        fact("R-K-25", "10-K", "FY", "2025-01-01", "2025-12-31", 2000.0 * M, "2026-02-20")]}}
    assert build(Sec(release(QUARTER, year())), company(facts_json=rows))["annual"] is None


@pytest.mark.parametrize("more", [
    fact("R-K-25B", "10-K", "FY", "2025-01-10", "2025-12-31", 1500.0 * M, "2026-03-01"),     # a period of its own that ends with the year
    fact("R-K-25C", "10-K", "FY", "2025-01-01", "2025-12-31", -5.0 * M, "2026-03-01"),       # an amount that is no revenue
])
def test_a_second_period_or_an_amount_that_is_no_revenue_leaves_the_year_before_unknown(more):
    assert build(Sec(release(QUARTER, year())), company(facts_json=facts(HALF, more)))["annual"] is None


def test_twelve_months_that_a_quarterly_report_adds_up_are_not_the_year_before():
    rows = facts(HALF, fact("R-Q4X", "10-Q", "Q4", "2024-12-05", "2025-12-04", 2500.0 * M, "2026-01-10"))
    rows_of(rows)[:] = [row for row in rows_of(rows) if (row["start"], row["end"]) != ("2025-01-01", "2025-12-31")]
    assert build(Sec(release(QUARTER, year())), company(facts_json=rows))["annual"] is None


def test_two_ends_of_one_period_must_be_the_same_week():
    late = fact("R-Q2", "10-Q", "Q2", "2026-01-01", "2026-07-20", 1900.0 * M, "2026-08-05")      # twenty days after the quarter ended
    rows = facts(late)
    assert build(Sec(release(QUARTER, year())), company(facts_json=rows))["annual"] is None


@pytest.mark.parametrize("amount, previous, shown", [
    ("$4.0 billion", 3550.0, True),                # written to the tenth of a billion: not 3.55
    ("$4.0 billion", 3940.0, True),
    ("$4.0 billion", 3990.0, False),               # 3.99 is written "4.0"
    ("$500 million", 452.0, True), ("$500 million", 500.4, False),
    ("approximately $2 billion", 1550.0, True),    # "about 2 billion" is held to the tenth: 1.95 to 2.05
    ("approximately $2 billion", 1980.0, False),
    ("$3.11 billion", 3110.4, False), ("$3.11 billion", 3100.0, True),
])
def test_a_round_figure_is_the_year_before_only_to_the_digit_it_is_written_with(amount, previous, shown):
    rows = facts(fact("R-Q2", "10-Q", "Q2", "2026-01-01", "2026-06-30", 0.5 * previous * M, "2026-08-05"),
                 fact("R-Q2", "10-Q", "Q2", "2026-04-01", "2026-06-30", 0.26 * previous * M, "2026-08-05"),
                 fact("R-K-25", "10-K", "FY", "2025-01-01", "2025-12-31", previous * M, "2026-02-20"))
    rows_of(rows)[:] = rows_of(rows)[-3:]
    result = {"comparisons": {"quarter": comparison(current=0.26 * previous * M, prior=0.2 * previous * M, growth=30.0)}}
    out = build(Sec(release(year(amount))), company(facts_json=rows), result=result)
    assert (out["annual"] is not None) is shown


def test_a_figure_far_from_the_year_before_is_not_shown(caplog):
    # a first quarter worth a year of the year before: what is left for the rest is in range, the year is not
    rows = facts(fact("R-Q1", "10-Q", "Q1", "2026-01-01", "2026-03-31", 908.71 * M, "2026-05-05"))
    rows_of(rows)[:] = [row | {"val": 800.0 * M} if (row["start"], row["end"]) == ("2025-01-01", "2025-12-31") else row for row in rows_of(rows)]
    first = {**REPORT, "accession": "R-Q1", "filing_date": "2026-05-05", "report_date": "2026-03-31"}
    announced = Filing("8-K", "A-Q1", "2026-05-04", "2026-05-04", "a.htm", CIK, "https://www.sec.gov/a1")
    result = {"comparisons": {"quarter": comparison(current=908.71 * M, prior=700.0 * M, growth=29.8, ends=("2025-03-31", "2026-03-31"))}}
    with caplog.at_level("INFO", logger="backend.guidance"):
        out = build(Sec(release(year(), opening=OPENING.replace("Second", "First"))), company(facts_json=rows, announcements=[announced]), first, result)
    assert out["annual"] is None and g.FAR_FROM_YEAR in caplog.text


def test_a_figure_with_a_spread_that_was_not_read_is_not_shown(monkeypatch, caplog):
    monkeypatch.setattr(g, "_spread_unread", lambda guidance: True)
    with caplog.at_level("INFO", logger="backend.guidance"):
        assert build(Sec(release(year())))["annual"] is None
    assert g.SPREAD_UNREAD in caplog.text


def test_a_first_quarter_announced_before_its_report_is_held_against_the_year_in_the_annual_report():
    k = {"form": "10-K", "accession": "R-K-25", "filing_date": "2026-02-20", "report_date": "2025-12-31",
         "primary_document": "k.htm", "cik": CIK, "url": "https://www.sec.gov/k"}
    announced_filing = Filing("8-K", "A-Q1", "2026-05-04", "2026-05-04", "a.htm", CIK, "https://www.sec.gov/a1")
    announced = {"comparison": comparison(current=908.71 * M, prior=700.0 * M, growth=29.8, ends=("2025-03-31", "2026-03-31"))}
    loaded = company(facts_json=facts(), announcements=[announced_filing])
    out = g.build_guidance(loaded, k, Sec(release(year(), opening=OPENING.replace("Second", "First"))), None, None, announced)
    assert out["reported_quarter"] == 1 and out["annual"]["to_date"] == 908.71 * M
    assert out["annual"]["previous"] == {"revenue": 3110.0 * M, "end": "2025-12-31"}


# ---------- the document the year was read from ----------

def test_a_year_read_from_another_exhibit_is_linked_to_it():
    out = build(Sec(document(QUARTER), release(year())))
    assert out["exhibit_url"] == "https://www.sec.gov/ex0.htm" and out["annual"]["exhibit_url"] == "https://www.sec.gov/ex1.htm"


def view_with(quarter_url, annual_url, status="found"):
    result = build(Sec(release(QUARTER, year())))
    result["filing"]["url"] = "https://www.sec.gov/Archives/edgar/data/1234567/000123456726000001/a.htm"
    result["exhibit_url"], result["annual"]["exhibit_url"] = quarter_url, annual_url
    return build_guidance_view(result | {"status": status})


EX0 = "https://www.sec.gov/Archives/edgar/data/1234567/000123456726000001/ex991.htm"
EX1 = "https://www.sec.gov/Archives/edgar/data/1234567/000123456726000001/ex992.htm"


def test_the_block_links_the_document_of_the_year_when_it_is_another_one():
    both = view_with(EX0, EX1)
    assert both["source"]["url"] == EX0 and both["annual"]["url"] == EX1 and clean_guidance_view(copy.deepcopy(both)) == both
    same = view_with(EX0, EX0)
    assert same["source"]["url"] == EX0 and same["annual"]["url"] is None
    alone = view_with(None, EX1, status="none")              # the year stands alone: its document is the source of the block
    assert alone["source"]["url"] == EX1 and alone["annual"]["url"] is None and clean_guidance_view(copy.deepcopy(alone)) == alone
    hostile = view_with(EX0, EX1)
    hostile["annual"]["url"] = "https://evil.example/ex.htm"
    assert clean_guidance_view(hostile)["annual"]["url"] is None


def test_the_page_links_both_documents(nvda_submissions, nvda_facts, nvda_announced):
    from tests.test_guidance_page import EXHIBIT, FOLDER, INDEX, SECOND, index_of
    from tests.conftest import FakeResponse
    routes = {INDEX: FakeResponse(200, content=index_of("q2fy27pr.htm", "q2fy27cfo.htm").encode()),
              EXHIBIT: FakeResponse(200, content=LOWER.encode("utf-8")),
              SECOND: FakeResponse(200, content=YEAR_ONLY.encode("utf-8"))}
    shown_block = block(page(nvda_submissions, with_last_year(nvda_facts), nvda_announced, routes=routes))
    assert f'<a href="{EXHIBIT}" target="_blank" rel="noopener noreferrer">הודעת התוצאות באתר SEC ↗</a>' in shown_block
    assert f'<a href="{SECOND}" target="_blank" rel="noopener noreferrer">המסמך של הצפי השנתי ↗</a>' in shown_block
    one = block(page(nvda_submissions, with_last_year(nvda_facts), nvda_announced, document=BOTH))
    assert "המסמך של הצפי השנתי" not in one


# ---------- a stored block ----------

@pytest.mark.parametrize("ended", ["31.12.2099", "01.01.1900", "04.08.2026", "05.08.2026", "31.12.2023"])
def test_a_stored_year_before_that_did_not_end_shortly_before_the_announcement_is_dropped(ended):
    view = shown()
    assert view["source"]["date"] == "04.08.2026"
    view["annual"]["previous"]["end"] = ended
    assert clean_guidance_view(view)["annual"] is None


@pytest.mark.parametrize("path, value", [(("low",), "03.9"), (("low",), "3.90"), (("high",), "4.10"), (("middle",), "4.0"),
                                         (("previous", "revenue"), "3.110"), (("previous", "revenue"), "03.11")])
def test_a_stored_amount_the_page_never_writes_is_dropped(path, value):
    view = shown()
    node = view["annual"]
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    assert clean_guidance_view(view)["annual"] is None


def test_two_amounts_that_read_the_same_are_written_finely_enough_to_show_the_change():
    rows = facts(HALF)
    rows_of(rows)[:] = [row | {"val": 4004.0 * M} if (row["start"], row["end"]) == ("2025-01-01", "2025-12-31") else row for row in rows_of(rows)]
    view = build_guidance_view(build(Sec(release(QUARTER, year())), company(facts_json=rows)))
    assert view["annual"]["middle"] == "4" and view["annual"]["previous"]["revenue"] == "4.004"
    assert view["annual"]["change"] == {"change": "0.1%", "direction": "down", "arrow": "▼"}
    assert clean_guidance_view(copy.deepcopy(view)) == view


def test_the_quote_of_the_year_stays_when_the_quarter_is_not_shown_with_one():
    result = build(Sec(release(QUARTER, year())))
    result["quote"] = result["annual"]["quote"]                 # one line gave both, and the quarter could not be checked
    view = build_guidance_view(result | {"reported": None})
    assert view["status"] == "unchecked" and view["annual"]["quote"] == year()


# ---------- the recorded pages: the year, as five of them show it ----------

RECORDED_YEARS = {                                  # low, high, the year before and the day it ended, the change in percent
    "ACMR": (1240.0 * M, 1280.0 * M, 901.309 * M, "2025-12-31", 39.8),
    "CSCO": (74800.0 * M, 75800.0 * M, 63325.0 * M, "2026-07-25", 18.9),
    "DDOG": (4515.0 * M, 4525.0 * M, 3427.158 * M, "2025-12-31", 31.9),
    "HIMS": (3130.0 * M, 3150.0 * M, 2347.637 * M, "2025-12-31", 33.8),
    "HUBS": (3685.0 * M, 3687.0 * M, 3131.266 * M, "2025-12-31", 17.7),
}


def test_the_recorded_pages_show_the_year_that_was_labelled_by_hand():
    from tests import guidance_corpus as corpus
    sec, labels = corpus.RecordedSec(corpus.load_announcements()), corpus.load_year_labels()
    seen = {}
    for key, recorded in corpus.load_companies().items():
        annual = (corpus.page_guidance(recorded, sec) or {}).get("annual")
        if annual:
            seen[key] = (annual["low"], annual["high"], annual["previous"]["revenue"], annual["previous"]["end"], round(annual["change_pct"], 1))
            assert corpus.same_figure((annual["low"], annual["high"]), labels[key]["label"]), key
    assert seen == RECORDED_YEARS


# ---------- what the fifth review found (26.12.2026) ----------

def test_after_a_fourth_quarter_a_restated_year_ago_quarter_does_not_hide_the_year():
    # the annual report recasts 2025; the year the guidance is held against is 2026, as that same report states it
    rows = facts(fact("R-K-26", "10-K", "FY", "2026-01-01", "2026-12-31", 4000.0 * M, "2027-02-20"),
                 fact("R-Q4-25", "10-K", "FY", "2025-10-01", "2025-12-31", 1000.0 * M, "2026-02-20"))
    result = {"comparisons": {"quarter": comparison(current=1100.0 * M, prior=910.0 * M, growth=20.9, ends=("2025-12-31", "2026-12-31")) | {
        "sources": {"current": {"revenue": {"values": [{"concept": "Revenues"}]}},
                    "prior": {"revenue": {"values": [{"concept": "Revenues", "value": 910.0 * M, "start": "2025-10-01", "end": "2025-12-31"}]}}}}}}
    assert g._restated(rows, result["comparisons"]["quarter"])
    out = build(Sec(release("For the full year 2027, the Company expects revenues of $4.6 billion.", opening=FOURTH_OPENING)),
                company(facts_json=rows, announcements=[FOURTH_ANNOUNCED]), FOURTH_REPORT, result)
    assert out["annual"]["previous"] == {"revenue": 4000.0 * M, "end": "2026-12-31"} and round(out["annual"]["change_pct"], 1) == 15.0


def test_after_a_fourth_quarter_the_year_just_reported_is_read_from_the_annual_report_only():
    rows = facts(fact("R-X", "10-Q", "FY", "2026-01-01", "2026-12-31", 4000.0 * M, "2027-02-20"))
    assert fourth("For the full year 2027, the Company expects revenues of $4.6 billion to $4.8 billion.", rows)["annual"] is None


@pytest.mark.parametrize("form", ["10-K/A", "10-KT"])
def test_an_amended_annual_report_and_one_for_a_moved_year_state_a_year(form):
    rows = facts(HALF)
    rows_of(rows)[:] = [row | {"form": form} if (row["start"], row["end"]) == ("2025-01-01", "2025-12-31") else row for row in rows_of(rows)]
    assert build(Sec(release(QUARTER, year())), company(facts_json=rows))["annual"]["previous"]["revenue"] == 3110.0 * M


def test_a_half_year_of_twenty_four_weeks_is_a_half_year():
    from datetime import date
    rows = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        fact("R-Q2", "10-Q", "Q2", "2026-01-13", "2026-06-30", 1900.0 * M, "2026-08-05"),       # 168 days
        fact("R-K-25", "10-K", "FY", "2025-01-14", "2026-01-12", 3110.0 * M, "2026-03-01")]}}}}}
    held = g.year_figures(rows, ["Revenues"], 2, date(2026, 6, 30), "2026-08-04", False, 991.29 * M)
    assert held == {"to_date": 1900.0 * M, "quarters_left": 2, "previous": 3110.0 * M, "previous_end": "2026-01-12"}


def test_the_year_before_ended_before_the_year_began_and_two_ends_are_no_end():
    from datetime import date
    after = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        fact("R-K", "10-K", "FY", "2025-01-16", "2026-01-15", 3110.0 * M, "2026-03-01")]}}}}}
    assert g._year_before(after, ["Revenues"], date(2026, 1, 1), "2026-08-04") is None
    assert g._year_before(after, ["Revenues"], date(2026, 1, 16), "2026-08-04")["val"] == 3110.0 * M
    around = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        fact("R-A", "10-Q", "Q3", "2026-01-01", "2026-09-27", 2900.0 * M, "2026-11-05"),
        fact("R-B", "10-Q", "Q3", "2026-01-01", "2026-10-03", 2950.0 * M, "2026-11-05")]}}}}}
    assert g._span(around, ["Revenues"], date(2026, 9, 30), g.YEAR_END_SLACK_DAYS, g.YEAR_SPANS[3], "2027-02-18") is None


def test_the_digits_of_a_figure_are_the_most_the_line_writes_it_with():
    assert g._digits_written("revenue of $4.00 billion, growth of 4%", 4.0 * B) == 3     # "4%" is not how the figure is written
    assert g._digits_written("revenue of $4 billion", 4.0 * B) == 1 and g._digits_written(None, 4.0 * B) is None


def test_a_figure_the_line_does_not_show_is_judged_by_its_own_digits():
    from backend.guidance_reader import Guidance
    assert g._is_the_year_before(Guidance(3100.0 * M, 3100.0 * M, "Revenue as in the table above", False), 3110.0 * M)
    assert not g._is_the_year_before(Guidance(3100.0 * M, 3100.0 * M, "Revenue as in the table above", False), 3200.0 * M)


def test_a_stored_block_after_a_third_quarter_is_kept_and_the_bound_is_the_same_live_and_stored():
    from datetime import datetime, timedelta
    newer = Filing("8-K", "A-Q3", "2026-11-03", "2026-11-03", "a.htm", CIK, "https://www.sec.gov/a3")
    announced = {"comparison": comparison(current=725.3 * M, prior=836.7 * M, growth=-13.3, ends=("2025-09-30", "2026-09-30"))}
    loaded = company(facts_json=facts(HALF), announcements=[ANNOUNCEMENT, newer])
    result = build(Sec(release(year("$3.3 billion to $3.5 billion"), opening=OPENING.replace("Second", "Third"))), loaded, announced=announced)
    view = build_guidance_view(result)
    assert view["source"]["date"] == "03.11.2026" and view["annual"]["previous"]["end"] == "31.12.2025"       # 307 days
    assert clean_guidance_view(copy.deepcopy(view)) == view
    day = datetime(2026, 8, 4)
    for days, kept in ((500, True), (501, False)):
        stored = shown()
        stored["annual"]["previous"]["end"] = (day - timedelta(days=days)).strftime("%d.%m.%Y")
        assert (clean_guidance_view(stored)["annual"] is not None) is kept
        live = build(Sec(release(QUARTER, year())))
        live["annual"]["previous"]["end"] = (day - timedelta(days=days)).strftime("%Y-%m-%d")
        assert (build_guidance_view(live)["annual"] is not None) is kept


def test_a_stored_link_of_the_year_that_is_the_link_of_the_block_is_shown_once():
    view = view_with(EX0, EX1)
    view["annual"]["url"] = EX0
    assert clean_guidance_view(view)["annual"]["url"] is None
