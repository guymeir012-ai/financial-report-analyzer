"""Lesson 17, step 4, the first slice: the state of the market as a choice on the page, and type 2 on expectations.

The rules themselves are tested in test_short_candidate.py, with the known quarter of the lesson
(Rivian, the third quarter of 2021). Here: the choice on the summary page from end to end, what a
saved analysis keeps of it, and what a stored line may and may not say.
"""
import copy
import re

import pytest

from backend import short_candidate as sc
from tests.conftest import LATEST_ACCN, with_year_ago_report
from tests.test_accounts import main_of, saved_page
from tests.test_guidance_page import HIGHER, LOWER, release, signed_in, site
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, losing_facts, text_of
from tests.test_reaction_page import frozen_today  # noqa: F401
from tests.test_short_candidate import EARLY, HOSTILE, cross, kind, plain

NO_GUIDANCE = release("Gross margin is expected to be 72.0%.")
LABELS = ["שורי", "תיקון", "חלש עם סיבה", "משבר", "לא ידוע"]


# two years back the company lost less per dollar of revenue: the report of a year ago places that quarter at stage 3
TWO_YEARS_BACK = {"Revenues": 30_040_000_000, "OperatingIncomeLoss": -10_000_000_000, "NetIncomeLoss": -9_000_000_000}
NO_REVENUE_YET = {"Revenues": 0, "OperatingIncomeLoss": -10_000_000_000, "NetIncomeLoss": -9_000_000_000}


def early_company(nvda_submissions, nvda_facts):
    """(submissions, facts) of the fixture company turned into one that loses money in both years and had no
    revenue a year ago, by the report of a year ago and by this one: from stage 1 to stage 3, like Rivian."""
    facts = losing_facts(nvda_facts)
    for fact in facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]:
        if fact["accn"] == LATEST_ACCN and (fact.get("start"), fact["end"]) == ("2025-04-28", "2025-07-27"):
            fact["val"] = 0
    return with_year_ago_report(nvda_submissions, facts, NO_REVENUE_YET)


def stage_3_company(nvda_submissions, nvda_facts):
    """The same losses in a company that had revenue a year ago and stood at stage 3 then as well; its revenue grew."""
    return with_year_ago_report(nvda_submissions, losing_facts(nvda_facts), TWO_YEARS_BACK)


def early_site(nvda_submissions, nvda_facts, nvda_announced, document=NO_GUIDANCE, **kwargs):
    return site(*early_company(nvda_submissions, nvda_facts), nvda_announced, document=document, **kwargs)


def early_signed_in(nvda_submissions, nvda_facts, nvda_announced, **kwargs):
    return signed_in(*early_company(nvda_submissions, nvda_facts), nvda_announced, document=NO_GUIDANCE, **kwargs)


def get(app, query=""):
    resp = app.test_client().get("/summary/NVDA" + query)
    assert resp.status_code == 200
    return text_of(resp)


def chooser(html: str) -> str | None:
    found = re.search(r'<nav class="market" aria-label="מצב השוק">.*?</nav>', html, re.S)
    return found.group(0) if found else None


def chips(html: str) -> list[tuple[str, str, bool]]:
    """(address, label, is it the chosen one) of each choice, in the order of the page."""
    return [(href, label, bool(current)) for href, current, label in
            re.findall(r'<a class="market-chip" href="([^"]*)"( aria-current="true")?>([^<]*)</a>', chooser(html) or "")]


def without_chooser(section: str) -> str:
    return squash(re.sub(r'<nav class="market".*?</nav>', "", section, flags=re.S))


def squash(markup: str) -> str:
    """The same markup without the line breaks between its tags."""
    return re.sub(r">\s+<", "><", markup)


# ---------- the choice on the page ----------

def test_a_company_at_the_start_is_left_undecided_until_the_market_is_chosen(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    app, _ = early_site(nvda_submissions, nvda_facts, nvda_announced)
    html = get(app)
    shown = cross(html)
    assert 'data-status="undecided" data-reason="expectations"' in shown
    assert '<p class="say-lead">השווי נשען על ציפיות ומצב השוק לא ידוע, ולכן <mark>אי אפשר להכריע לשורט</mark></p>' in shown
    assert ("המניה ירדה 10.0% ביום התגובה. החברה בשלב 3 במודל שבעת השלבים, וברבעון המקביל אשתקד לא היו לה הכנסות. "
            "ברבעון הקודם המניה עלתה 25.0%, וב-12 החודשים האחרונים עלתה 25.0%.") in plain(shown)
    assert 'class="cross-note"' not in shown and "לחדשות על החברה" not in shown
    # the four states of the lesson and "not known", each a link to the same page; nothing is chosen for the user
    assert chips(html) == [("/summary/NVDA?market=bull#candidate", "שורי", False),
                           ("/summary/NVDA?market=correction#candidate", "תיקון", False),
                           ("/summary/NVDA?market=weak#candidate", "חלש עם סיבה", False),
                           ("/summary/NVDA?market=crisis#candidate", "משבר", False),
                           ("/summary/NVDA#candidate", "לא ידוע", True)]
    assert '<span class="market-label">מצב השוק</span>' in chooser(html)
    # the losses stay in the report reading, as numbers: the line does not call them a warning
    assert "הפסד" not in plain(shown) and 'data-from="1" data-to="3"' in html


@pytest.mark.parametrize("market, status, lead, title, note", [
    # in a correction the state of the market is not clear, and nothing is decided yet (the owner's decision, 25.12.2026)
    ("correction", "undecided", "השווי נשען על ציפיות ומצב השוק לא ברור, ולכן", "לא ניתן להכריע לשורט בשלב זה", False),
    ("weak", "type2", "השווי נשען על ציפיות שהשוק לא מאפשר לממש", "מועמדת לשורט, סוג 2 (תמחור יתר)", True),
    ("crisis", "type2", "השווי נשען על ציפיות שהשוק לא מאפשר לממש", "מועמדת לשורט, סוג 2 (תמחור יתר)", True),
    ("bull", "not_candidate", "השווי נשען על ציפיות, והשוק תומך בהן", "לא מועמדת לשורט", False),
])
def test_the_chosen_market_classifies_a_company_at_the_start(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                             market, status, lead, title, note):
    app, _ = early_site(nvda_submissions, nvda_facts, nvda_announced)
    html = get(app, f"?market={market}")
    shown = cross(html)
    assert f'data-status="{status}" data-reason="expectations"' in shown
    assert f'<p class="say-lead">{lead}{" " if status == "undecided" else ": "}<mark>{title}</mark></p>' in shown
    assert ("החברה בשלב 3 במודל שבעת השלבים, וברבעון המקביל אשתקד לא היו לה הכנסות. "
            f"מצב השוק שנבחר הוא {sc.MARKET_LABELS_HE[market]}. ברבעון הקודם") in plain(shown)
    assert ('<p class="cross-note">סיווג בלבד, לא כניסה לעסקה. כשהשוק מתחזק הוא מתבטל.</p>' in shown) == note
    assert ('class="cross-note"' in shown) == note
    assert [label for _, label, _ in chips(html)] == LABELS
    assert [label for _, label, current in chips(html) if current] == [sc.MARKET_LABELS_HE[market]]
    # a classification by the method, never advice; and the rest of the page is the page without the choice
    assert not any(word in html for word in FORBIDDEN_WORDS) and not any(leak in html for leak in LEAKS)
    rest = get(app)
    assert html.replace(shown, "") == rest.replace(cross(rest), "")


@pytest.mark.parametrize("query", [
    "?market=", "?market=x", "?market=WEAK", "?market=weak%20", "?market=type2", "?market[]=weak", "?Market=weak",
    "?market=%3Cscript%3Ealert(1)%3C/script%3E", "?market=%22%3E%3Cimg%20src=x%20onerror=alert(1)%3E", "?market=" + "w" * 5000,
    "?market=javascript:alert(1)", "?market=%00weak", "?market=../../weak",
])
def test_anything_that_is_not_one_of_the_four_is_not_known_and_is_never_written(nvda_submissions, nvda_facts, nvda_announced,
                                                                                frozen_today, query):  # noqa: F811
    app, _ = early_site(nvda_submissions, nvda_facts, nvda_announced)
    html = get(app, query)
    assert html == get(app)                                         # the page of "not known", to the letter
    assert "onerror" not in html and "<script" not in html and "javascript:" not in html and "wwww" not in html


def test_the_first_of_two_choices_in_the_address_is_the_one_read(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    app, _ = early_site(nvda_submissions, nvda_facts, nvda_announced)
    assert cross(get(app, "?market=weak&market=bull")) == cross(get(app, "?market=weak"))
    assert cross(get(app, "?market=x&market=weak")) == cross(get(app))


def test_a_stage_a_year_ago_that_is_not_known_leaves_the_page_as_it_was(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    # no report of a year ago: that quarter was a loss at stage 3 or at stage 4, and from stage 4 this report is a fall of a stage
    app, _ = site(nvda_submissions, losing_facts(nvda_facts), nvda_announced, document=NO_GUIDANCE)
    html = get(app)
    assert 'data-from="" data-to="3"' in html and cross(html) is None and chooser(html) is None
    for market in sc.MARKETS:
        assert get(app, f"?market={market}") == html


@pytest.mark.parametrize("document", [NO_GUIDANCE, HIGHER])
def test_a_company_that_stood_at_stage_3_a_year_ago_as_well_leaves_the_page_as_it_was(nvda_submissions, nvda_facts, nvda_announced,
                                                                                      frozen_today, document):  # noqa: F811
    # the method places at stage 3 every loss whose expenses did not improve: the report does not say that the value of
    # such a company rests on expectations, so no market says anything about it
    app, _ = site(*stage_3_company(nvda_submissions, nvda_facts), nvda_announced, document=document)
    html = get(app)
    assert 'data-from="3" data-to="3"' in html and cross(html) is None and chooser(html) is None
    for market in sc.MARKETS:
        assert get(app, f"?market={market}") == html


def test_a_guidance_under_the_quarter_keeps_its_line_whatever_the_market(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    # with no revenue a year ago there is no growth to break: the guidance is written, nothing is decided, and no choice is offered
    app, _ = early_site(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    html = get(app)
    assert 'data-status="undecided" data-reason="guidance_lower"' in cross(html) and chooser(html) is None
    for market in sc.MARKETS:
        assert get(app, f"?market={market}") == html


UNREADABLE = release("Revenue is expected to be approximately $96.2 billion.")


def test_a_guidance_that_was_not_read_leaves_the_page_as_it_was(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    # "the company lowered it = type 1; it did not = the market": when the page could not read the guidance, nobody checked
    app, _ = early_site(nvda_submissions, nvda_facts, nvda_announced, document=UNREADABLE)
    html = get(app)
    assert "לא נמצא צפי חד-משמעי להכנסות של הרבעון הבא" in html and 'data-from="1" data-to="3"' in html
    assert cross(html) is None and chooser(html) is None
    for market in sc.MARKETS:
        assert get(app, f"?market={market}") == html


def test_a_line_about_expectations_is_never_said_after_a_rise():
    # a rise waits for the test of a run (a later slice): the same checked line, turned upward, does not stand
    view, reaction, guidance, reading = kind("early_crisis")
    assert (view["status"], view["reaction"]["direction"], view["asks_market"]) == (sc.TYPE_2, "down", True)
    assert view["text"].startswith("המניה ירדה 12.0% ביום התגובה. החברה בשלב 3 במודל שבעת השלבים, "
                                   "וברבעון המקביל אשתקד לא היו לה הכנסות. מצב השוק שנבחר הוא משבר.")
    # the fact is said of the period the page compares, and of nothing before it: a company may have had revenue earlier
    line = {"status": sc.UNDECIDED, "reason": sc.EXPECTATIONS, "reaction": -0.1, "before": {}, "strong_report": False,
            "asks_market": True, "market": None}
    said = {(basis, stage): sc.build_candidate_view(line | {"basis": basis, "stage": stage})["text"]
            for basis in sorted(sc.BASES) for stage in (1, 3)}
    opening = "המניה ירדה 10.0% ביום התגובה. החברה בשלב "
    assert said == {
        ("quarter", 3): opening + "3 במודל שבעת השלבים, וברבעון המקביל אשתקד לא היו לה הכנסות.",
        ("announced", 3): opening + "3 במודל שבעת השלבים, וברבעון המקביל אשתקד לא היו לה הכנסות.",
        ("year_to_date", 3): opening + "3 במודל שבעת השלבים, ובתקופה המקבילה אשתקד לא היו לה הכנסות.",
        ("annual", 3): opening + "3 במודל שבעת השלבים, ובשנה הקודמת לא היו לה הכנסות.",
        ("quarter", 1): opening + "1 במודל שבעת השלבים, בלי הכנסות ברבעון שדווח.",
        ("announced", 1): opening + "1 במודל שבעת השלבים, בלי הכנסות ברבעון שדווח.",
        ("year_to_date", 1): opening + "1 במודל שבעת השלבים, בלי הכנסות בתקופה שדווחה.",
        ("annual", 1): opening + "1 במודל שבעת השלבים, בלי הכנסות בשנה שדווחה.",
    }
    assert not any("עוד" in text for text in said.values())
    # the view itself is never built for a rise
    rose = sc.build_candidate({"status": "ok", "change": 0.3, "before": []}, None, None, {}, None, None, None, sc.CRISIS)
    assert rose is None
    forced = {"status": sc.TYPE_2, "reason": sc.EXPECTATIONS, "basis": "quarter", "reaction": 0.3, "before": {},
              "strong_report": False, "stage": 3, "asks_market": True, "market": sc.CRISIS}
    assert sc.build_candidate_view(forced) is None and sc.build_candidate_view(forced | {"reaction": -0.3}) is not None
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) == view
    up = {"change": view["reaction"]["change"], "direction": "up"}
    assert sc.clean_candidate_view(copy.deepcopy(view) | {"reaction": up}, reaction | up, guidance, reading) is None
    for name in ("early_unknown", "early_bull", "early_correction", "early_weak"):
        view, reaction, guidance, reading = kind(name)
        assert sc.clean_candidate_view(copy.deepcopy(view) | {"reaction": up}, reaction | up, guidance, reading) is None


@pytest.mark.parametrize("name", ["early_unknown", "early_bull", "early_correction", "early_weak", "early_crisis"])
def test_a_line_about_expectations_reads_the_revenue_from_the_page(name):
    view, reaction, guidance, reading = kind(name)
    row = reading["comparisons"][0]["rows"][0]
    assert row["key"] == "revenue" and sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) == view
    def with_row(change):
        page = copy.deepcopy(reading)
        page["comparisons"][0]["rows"] = change
        return sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, page)
    # no growth to write (no revenue a year ago), a rise and a flat line: the line stands
    for direction in (None, "up", "flat"):
        assert with_row([{"key": "revenue", "change": {"direction": direction}}]) == view
    # a revenue under the year before is not rising demand; and a page without the row says nothing of the revenue
    assert with_row([{"key": "revenue", "change": {"direction": "down"}}]) is None
    for missing in ([], None, "x", [{"key": "efficiency", "change": {"direction": "up"}}], [{"key": "revenue"}],
                    [{"key": "revenue", "change": None}], [{"key": "revenue", "change": {}}],
                    [{"key": "revenue", "change": {"direction": ["up"]}}], [{"key": "revenue", "change": {"direction": "sideways"}}]):
        assert with_row(missing) is None


@pytest.mark.parametrize("name", ["early_bull_lower", "early_weak_lower", "early_correction_near", "early_weak_near", "lower_unknown"])
def test_a_guidance_line_never_carries_a_market(name):
    view, reaction, guidance, reading = kind(name)
    assert "asks_market" not in view and "market" not in view
    for market in (None, *sc.MARKETS, "x", ["weak"]):
        kept = sc.clean_candidate_view(copy.deepcopy(view) | {"asks_market": True, "market": market}, reaction, guidance, reading)
        assert kept == view


def test_guidance_that_breaks_the_growth_assumption_comes_before_the_market(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    # "a strong market does not cancel type 1": after a fall the company's own guidance is read first, and no choice is offered
    app, _ = site(*stage_3_company(nvda_submissions, nvda_facts), nvda_announced, document=LOWER)
    plain_page = get(app)
    assert 'data-status="type1" data-reason="guidance_fall"' in cross(plain_page) and chooser(plain_page) is None
    for market in sc.MARKETS:
        assert get(app, f"?market={market}") == plain_page


@pytest.mark.parametrize("document, status", [(LOWER, "type1"), (HIGHER, "undecided")])
def test_the_market_changes_nothing_on_the_page_of_a_company_past_the_start(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                                           document, status):
    app, _ = site(nvda_submissions, nvda_facts, nvda_announced, document=document)
    html = get(app)
    assert f'data-status="{status}"' in cross(html) and chooser(html) is None and "market-chip" not in html
    for market in sc.MARKETS:
        assert get(app, f"?market={market}") == html


def test_without_a_reaction_there_is_no_line_and_no_choice(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    from datetime import date
    frozen_today(date(2026, 8, 25))                                 # the day of the announcement: the reaction is still awaited
    app, _ = early_site(nvda_submissions, nvda_facts, nvda_announced)
    html = get(app, "?market=weak")
    assert cross(html) is None and chooser(html) is None and "market-chip" not in html


# ---------- a saved analysis ----------

@pytest.mark.parametrize("market, status", [(None, "undecided"), ("weak", "type2"), ("crisis", "type2"), ("bull", "not_candidate"),
                                            ("correction", "undecided")])
def test_a_saved_page_keeps_the_line_and_the_market_it_was_seen_with(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                                     market, status):
    http, stub = early_signed_in(nvda_submissions, nvda_facts, nvda_announced)
    seen = text_of(http.get("/summary/NVDA" + (f"?market={market}" if market else "")))
    stored = stub.rows[0]["snapshot"]["c"]
    assert (stored["status"], stored["reason"], stored["market"], stored["stage"]) == (status, "expectations", market, 3)
    resp = saved_page(http, stub)
    saved = main_of(text_of(resp))
    # the same line, and no choice under it: a saved analysis is the page as it was seen
    assert resp.status_code == 200 and chooser(saved) is None and "market-chip" not in saved
    assert squash(cross(saved)) == without_chooser(cross(seen)) and chooser(seen) is not None


def test_a_page_opened_from_another_site_is_not_saved_and_the_save_link_keeps_the_choice(nvda_submissions, nvda_facts, nvda_announced,
                                                                                         frozen_today):  # noqa: F811
    http, stub = early_signed_in(nvda_submissions, nvda_facts, nvda_announced)
    html = text_of(http.get("/summary/NVDA?market=weak", headers={"Sec-Fetch-Site": "cross-site"}))
    assert stub.rows == [] and 'data-status="type2"' in cross(html)
    assert 'data-state="skipped"' in html and '<a href="/summary/NVDA?market=weak">שמירה</a>' in html
    plain_page = text_of(http.get("/summary/NVDA?market=x", headers={"Sec-Fetch-Site": "cross-site"}))
    assert '<a href="/summary/NVDA">שמירה</a>' in plain_page and stub.rows == []


def test_a_stored_line_is_written_again_from_the_market_it_names(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    # "not known" and a correction both leave the line undecided: a stored market is one of the closed list, and the
    # words under it are written again from the rules, never read from the stored text
    http, stub = early_signed_in(nvda_submissions, nvda_facts, nvda_announced)
    http.get("/summary/NVDA")
    stored = stub.rows[0]["snapshot"]["c"]
    stored.update(market="correction", lead=HOSTILE, title=HOSTILE, text=HOSTILE)
    html = main_of(text_of(saved_page(http, stub)))
    shown = cross(html)
    assert '<p class="say-lead">השווי נשען על ציפיות ומצב השוק לא ברור, ולכן <mark>לא ניתן להכריע לשורט בשלב זה</mark></p>' in shown
    assert "מצב השוק שנבחר הוא תיקון." in plain(shown) and "onerror" not in html and chooser(html) is None


@pytest.mark.parametrize("change", [
    lambda c: c.update(status="type2"),                                     # a classification the stored choice does not give
    lambda c: c.update(status="not_candidate"), lambda c: c.update(status="type1"), lambda c: c.update(status="type3"),
    lambda c: c.update(market="bull"), lambda c: c.update(market="x"),
    lambda c: c.update(market=HOSTILE), lambda c: c.update(market=["weak"]), lambda c: c.update(market={"weak": 1}),
    lambda c: c.update(market=True), lambda c: c.update(market=0), lambda c: c.update(market=""),
    lambda c: c.update(reason="stage_drop"), lambda c: c.update(reason="guidance_explains"),
    lambda c: c.update(reaction={"change": "10.0%", "direction": "flat"}),
])
def test_a_stored_line_that_the_rules_do_not_give_is_dropped(nvda_submissions, nvda_facts, nvda_announced, frozen_today, change):  # noqa: F811
    http, stub = early_signed_in(nvda_submissions, nvda_facts, nvda_announced)
    http.get("/summary/NVDA")
    change(stub.rows[0]["snapshot"]["c"])
    resp = saved_page(http, stub)
    html = main_of(text_of(resp))
    assert resp.status_code == 200 and cross(html) is None and 'id="conclusions"' in html
    assert "onerror" not in html


def test_a_stored_line_is_written_again_from_the_stage_on_the_page(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    http, stub = early_signed_in(nvda_submissions, nvda_facts, nvda_announced)
    seen = text_of(http.get("/summary/NVDA?market=weak"))
    stored = stub.rows[0]["snapshot"]["c"]
    stored.update(title=HOSTILE, lead="Sell everything now", text="<script>alert(1)</script>", note=f"{HOSTILE} קנייה",
                  stage=7, asks_market=HOSTILE, url="https://evil.example/")
    html = main_of(text_of(saved_page(http, stub)))
    assert "onerror" not in html and "evil.example" not in html and "<script" not in html
    assert not any(word in html for word in FORBIDDEN_WORDS)
    assert squash(cross(html)) == without_chooser(cross(seen)) and "בשלב 3 במודל" in plain(cross(html))


def test_a_type_2_line_does_not_stand_beside_a_report_past_the_start(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    # the line of a company at the start, carried into the saved analysis of a company at stage 7
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced, document=HIGHER)
    http.get("/summary/NVDA")
    snapshot = stub.rows[0]["snapshot"]
    snapshot["c"] = snapshot["c"] | {"status": "type2", "reason": "expectations", "market": "weak", "stage": 3}
    assert cross(main_of(text_of(saved_page(http, stub)))) is None


# ---------- the cleaner, on the line alone ----------

@pytest.mark.parametrize("name", ["early_unknown", "early_unknown_guided", "early_bull", "early_correction", "early_weak", "early_crisis"])
@pytest.mark.parametrize("stage", [(6, 7), (7, 7), (4, 3), (6, 3), (None, 4), (None, None), (3, 4), ("3", "3"), (True, True),
                                   (None, 3), (None, 1), (0, 3), (3.0, 3.0), (3, 3), (3, 1), (3, 2), (2, 4), ("1", 3), (1.0, 3)])
def test_a_line_about_expectations_stands_only_for_a_company_that_was_before_its_revenue(name, stage):
    view, reaction, guidance, shown = kind(name)
    reading = copy.deepcopy(shown)
    reading["comparisons"][0]["stage"] = {"from": stage[0], "to": stage[1]}
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    for start in (1, 2):
        reading["comparisons"][0]["stage"] = {"from": start, "to": 3}
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) == view


def test_a_company_that_made_a_profit_a_year_ago_is_not_at_the_start():
    view, reaction, guidance, shown = kind("early_weak")
    reading = copy.deepcopy(shown)
    reading["comparisons"][0]["stage"] = {"from": None, "to": 3, "from_min": 6}
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    reading["comparisons"][0]["stage"]["from_min"] = None                       # and a stage that is not known is not enough either
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    reading["comparisons"][0]["stage"]["from"] = 3                              # nor is stage 3 a year ago as well
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    reading["comparisons"][0]["stage"]["from"] = 2
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading)["status"] == sc.TYPE_2


@pytest.mark.parametrize("end", [1, 2, 3])
def test_the_stage_in_the_line_is_the_stage_on_the_page(end):
    view, reaction, guidance, shown = kind("early_weak")
    reading = copy.deepcopy(shown)
    reading["comparisons"][0]["stage"] = {"from": 1, "to": end}
    kept = sc.clean_candidate_view(copy.deepcopy(view) | {"stage": 9}, reaction, guidance, reading)
    assert kept["stage"] == end and f"החברה בשלב {end} במודל שבעת השלבים" in kept["text"] and kept["asks_market"] is True


def test_a_stored_line_about_expectations_falls_when_the_guidance_beside_it_breaks_the_growth_assumption():
    view, reaction, _, reading = kind("early_weak")
    flagged = {"status": "found", "flag": True, "floor": False, "change": {"change": "12.0%", "direction": "down"}, "year_ago": None,
               "range": None, "near": False}
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, flagged, reading) is None
    slower = flagged | {"flag": False, "change": {"change": "4.0%", "direction": "up"}, "year_ago": {"flag": True}}
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, slower, reading) is None


@pytest.mark.parametrize("name", ["early_unknown", "early_bull", "early_correction", "early_weak", "early_crisis"])
def test_no_line_about_expectations_stands_beside_a_guidance_under_the_quarter(name):
    # a guidance under the reported quarter, or a range around it, has its own line, whatever the market
    view, reaction, _, reading = kind(name)
    under = {"status": "found", "flag": False, "floor": False, "change": {"change": "20.0%", "direction": "down"}, "year_ago": None,
             "range": None, "near": False}
    near = under | {"change": {"change": "0.1%", "direction": "down"}, "near": True}
    for beside in (under, near):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, beside, reading) is None
    # a floor ("at least") under the quarter is not known to be "not lowered" either
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, under | {"floor": True}, reading) is None
    # a change too small to count, a guidance above the quarter, and no guidance in an announcement that was read: the line stands
    tiny = under | {"change": {"change": "0.04%", "direction": "down"}}
    above = under | {"change": {"change": "5.0%", "direction": "up"}}
    for beside in (tiny, above, {"status": "none"}):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, beside, reading) == view
    # a guidance that was not read, or a block that shows no figure: "lowered" is type 1, and nobody checked
    for unread in (None, {}, {"status": "unclear"}, {"status": "unavailable"}, {"status": "no_announcement"}, {"status": "unchecked"},
                   {"status": "found"}, {"status": "found", "change": None}, {"status": "found", "change": "5.0%"},
                   {"status": "found", "change": ["5.0%"]}, "none", ["none"]):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, unread, reading) is None


def test_a_list_where_a_word_belongs_drops_the_line_and_raises_nothing():
    view, reaction, guidance, reading = kind("lower")
    for bad in (["down"], {"down": 1}, 3, True):
        assert sc.clean_candidate_view(copy.deepcopy(view) | {"growth_direction": bad}, reaction, guidance, reading) is None


def test_the_choice_is_offered_only_where_the_market_may_change_the_line():
    for name in ("early_unknown", "early_bull", "early_correction", "early_weak", "early_crisis"):
        view, reaction, guidance, reading = kind(name)
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading)["asks_market"] is True
    for name in ("stage", "fall", "slower", "undecided", "explains", "expenses", "near", "early_bull_lower", "lower_unknown"):
        view, reaction, guidance, reading = kind(name)
        kept = sc.clean_candidate_view(copy.deepcopy(view) | {"asks_market": True, "market": "weak"}, reaction, guidance, reading)
        assert kept is not None and "asks_market" not in kept and "market" not in kept
    assert EARLY["stage"]["to_stage"] in sc.EXPECTATION_STAGES
