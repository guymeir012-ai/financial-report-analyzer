"""The gates that decide whether a quarter read from a results announcement may be shown."""
from dataclasses import replace
from datetime import date

import pytest

from backend import announced_quarter as aq
from backend import niv_method as niv
from backend.announced_quarter import (
    AFTER_LAST_REPORT, PROVIDER_REVENUE, STRUCTURE, YEAR_AGO, YEAR_TO_DATE, assemble, build_announced_quarter,
    check_gates, official_figures,
)
from backend.announcement_reader import Reading, YearToDate
from backend.prices import PriceError
from backend.sec_client import SecError
from tests.conftest import StubFinnhub, make_facts, make_filing

M = 1e6
YEAR_AGO_ACCN, LAST_ACCN, ANNOUNCED_ACCN = "0000000001-25-000090", "0000000001-26-000075", "0000000001-26-000088"
YEAR_AGO_10Q = make_filing(accession=YEAR_AGO_ACCN, report_date="2025-10-26", filing_date="2025-11-19")
LAST_10Q = make_filing(accession=LAST_ACCN, report_date="2026-07-26", filing_date="2026-08-26")
ANNOUNCEMENT = make_filing(form="8-K", accession=ANNOUNCED_ACCN, report_date="2026-11-17", filing_date="2026-11-17",
                           doc="ann.htm")
EXHIBIT_URL = "https://www.sec.gov/Archives/edgar/data/1/000000000126000088/pr.htm"
ANNOUNCED = date(2026, 11, 17)
Q3_AGO, H1, Q2 = ("2025-07-28", "2025-10-26"), ("2026-01-26", "2026-07-26"), ("2026-04-27", "2026-07-26")
FACT_ROWS = [
    ("Revenues", *Q3_AGO, 57_006 * M, YEAR_AGO_ACCN), ("OperatingIncomeLoss", *Q3_AGO, 36_010 * M, YEAR_AGO_ACCN),
    ("NetIncomeLoss", *Q3_AGO, 31_910 * M, YEAR_AGO_ACCN),
    ("Revenues", *Q2, 96_221 * M, LAST_ACCN), ("OperatingIncomeLoss", *Q2, 63_734 * M, LAST_ACCN),
    ("NetIncomeLoss", *Q2, 59_688 * M, LAST_ACCN),
    ("Revenues", *H1, 177_837 * M, LAST_ACCN), ("OperatingIncomeLoss", *H1, 117_270 * M, LAST_ACCN),
    ("NetIncomeLoss", *H1, 118_010 * M, LAST_ACCN),
]
FACTS = make_facts(LAST_ACCN, FACT_ROWS)
PERIODIC = [LAST_10Q, YEAR_AGO_10Q]
READING = Reading(
    scale=M, quarter_end=date(2026, 10, 25), year_ago_end=date(2025, 10, 26),
    current={"revenue": 115_844 * M, "operating_income": 77_520 * M, "net_income": 65_287 * M},
    year_ago={"revenue": 57_006 * M, "operating_income": 36_010 * M, "net_income": 31_910 * M},
    year_to_date=YearToDate(9, {"revenue": 293_681 * M, "operating_income": 194_790 * M, "net_income": 183_297 * M}),
)
ALL_GATES = (STRUCTURE, YEAR_AGO, AFTER_LAST_REPORT, PROVIDER_REVENUE, YEAR_TO_DATE)


def reading(**changes) -> Reading:
    """READING with single numbers changed: current_revenue=..., year_ago_net_income=..., ytd_revenue=..."""
    out = READING
    for name, value in changes.items():
        if name.startswith("current_"):
            out = replace(out, current={**out.current, name[8:]: value})
        elif name.startswith("year_ago_") and name != "year_ago_end":
            out = replace(out, year_ago={**out.year_ago, name[9:]: value})
        elif name.startswith("ytd_"):
            out = replace(out, year_to_date=YearToDate(9, {**out.year_to_date.values, name[4:]: value}))
        else:
            out = replace(out, **{name: value})
    return out


def verdict(read=READING, facts=FACTS, periodic=PERIODIC, announced=ANNOUNCED, provider=115_844 * M):
    return check_gates(read, official_figures(facts, periodic, read), announced, provider)


# ---------- what EDGAR already holds ----------

def test_official_figures_of_the_year_ago_quarter_and_of_the_last_report():
    official = official_figures(FACTS, PERIODIC, READING)
    assert (official.year_ago.revenue, official.year_ago.operating_income, official.year_ago.net_income) == (
        57_006 * M, 36_010 * M, 31_910 * M)
    assert official.year_ago.end == "2025-10-26" and official.last_report_end == date(2026, 7, 26)
    assert {k: v.value for k, v in official.previous_year_to_date.items()} == {
        "revenue": 177_837 * M, "operating_income": 117_270 * M, "net_income": 118_010 * M}
    assert all(v.accession == LAST_ACCN and (v.start, v.end) == H1 for v in official.previous_year_to_date.values())
    assert official.previous_quarter["revenue"] == 96_221 * M and official.previous_quarter["end"] == "2026-07-26"


def test_no_official_year_ago_quarter_when_that_report_is_not_on_edgar():
    official = official_figures(FACTS, [LAST_10Q], READING)
    assert official.year_ago is None and official.previous_year_to_date is None
    assert official_figures({}, [], READING) == aq.Official(None, None, None, None, {"then": None, "between": None, "efficiency_before": []})


def test_the_year_to_date_and_the_previous_quarter_need_the_report_right_before():
    old = make_filing(accession=LAST_ACCN, report_date="2026-04-26", filing_date="2026-05-20")     # a quarter is missing
    official = official_figures(FACTS, [old, YEAR_AGO_10Q], READING)
    assert official.last_report_end == date(2026, 4, 26)
    assert official.previous_year_to_date is None and official.previous_quarter is None


def test_a_year_ago_fourth_quarter_is_the_year_minus_nine_months():
    annual, nine, k_accn = ("2025-01-27", "2026-01-25"), ("2025-01-27", "2025-10-26"), "0000000001-26-000021"
    ten_k = make_filing(form="10-K", accession=k_accn, report_date="2026-01-25", filing_date="2026-02-25")
    last = make_filing(accession=LAST_ACCN, report_date="2026-10-25", filing_date="2026-11-19")
    facts = make_facts(k_accn, [
        ("Revenues", *annual, 215_938 * M, k_accn, "10-K"), ("Revenues", *nine, 147_811 * M, YEAR_AGO_ACCN),
        ("NetIncomeLoss", *annual, 120_067 * M, k_accn, "10-K"), ("NetIncomeLoss", *nine, 77_107 * M, YEAR_AGO_ACCN),
        ("Revenues", "2026-07-27", "2026-10-25", 115_844 * M, LAST_ACCN),
    ])
    read = Reading(M, date(2027, 1, 31), date(2026, 1, 25),
                   {"revenue": 130_000 * M, "operating_income": None, "net_income": 70_000 * M},
                   {"revenue": 68_127 * M, "operating_income": None, "net_income": 42_960 * M}, None)
    assert verdict(read, facts, [last, ten_k], date(2027, 2, 24), None).passed
    off_by_one = replace(read, year_ago={**read.year_ago, "revenue": 68_128 * M})       # rounding of three numbers
    assert verdict(off_by_one, facts, [last, ten_k], date(2027, 2, 24), None).passed
    off_by_two = replace(read, year_ago={**read.year_ago, "revenue": 68_129 * M})
    assert verdict(off_by_two, facts, [last, ten_k], date(2027, 2, 24), None).failed == YEAR_AGO


# ---------- the gates ----------

def test_every_gate_passes_on_the_real_numbers():
    result = verdict()
    assert result.passed and result.failed is None and result.applied == ALL_GATES
    assert result.lines == ("revenue", "operating_income", "net_income")


@pytest.mark.parametrize("line", ["revenue", "operating_income", "net_income"])
def test_year_ago_gate_every_line_must_reproduce_the_official_figure(line):
    exact = READING.year_ago[line]
    assert verdict(reading(**{f"year_ago_{line}": exact + 0.5 * M})).passed            # rounding to the million
    for wrong in (exact + 0.6 * M, exact - M, exact * 3, -exact, None):
        result = verdict(reading(**{f"year_ago_{line}": wrong}))
        assert not result.passed and result.failed == YEAR_AGO and result.lines == ()


def test_year_ago_gate_needs_official_revenue_and_net_income():
    for missing in ("Revenues", "NetIncomeLoss"):
        facts = make_facts(LAST_ACCN, [row for row in FACT_ROWS if not (row[0] == missing and row[4] == YEAR_AGO_ACCN)])
        assert verdict(facts=facts).failed == YEAR_AGO
    assert verdict(periodic=[LAST_10Q]).failed == YEAR_AGO


def test_year_ago_gate_wrong_period():
    assert verdict(reading(year_ago_end=date(2025, 7, 27))).failed == YEAR_AGO
    assert verdict(reading(year_ago_end=date(2025, 10, 31))).passed                       # a header that rounds the day


def test_a_line_edgar_does_not_have_is_not_shown_and_does_not_fail_the_gate():
    facts = make_facts(LAST_ACCN, [row for row in FACT_ROWS if row[0] != "OperatingIncomeLoss"])
    result = verdict(facts=facts)
    assert result.passed and result.lines == ("revenue", "net_income")


def test_a_line_the_announcement_does_not_have():
    assert verdict(reading(year_ago_operating_income=None)).failed == YEAR_AGO            # EDGAR has it: must be read
    result = verdict(reading(current_operating_income=None, ytd_operating_income=None))
    assert result.passed and result.lines == ("revenue", "net_income")


@pytest.mark.parametrize("quarter_end,announced", [
    (date(2026, 7, 26), ANNOUNCED),            # the quarter of the last filed report itself
    (date(2026, 4, 26), ANNOUNCED),            # an older quarter
    (date(2026, 10, 25), date(2026, 10, 20)),  # announced before the quarter ended
    (date(2026, 10, 25), None),
])
def test_the_quarter_must_end_after_the_last_report_and_before_the_announcement(quarter_end, announced):
    read = reading(quarter_end=quarter_end)
    official = replace(official_figures(FACTS, PERIODIC, READING), last_report_end=date(2026, 7, 26))
    result = check_gates(read, official, announced, None)
    assert not result.passed and result.failed == AFTER_LAST_REPORT


def test_no_last_report_no_reading():
    official = replace(official_figures(FACTS, PERIODIC, READING), last_report_end=None)
    assert check_gates(READING, official, ANNOUNCED, None).failed == AFTER_LAST_REPORT


def test_provider_revenue_must_equal_the_revenue_that_was_read():
    assert verdict(provider=115_844 * M + 400_000).passed                                 # the provider's own rounding
    for other in (115_845 * M, 115_000 * M, 57_006 * M, 0.0):
        result = verdict(provider=other)
        assert not result.passed and result.failed == PROVIDER_REVENUE
    without = verdict(provider=None)
    assert without.passed and PROVIDER_REVENUE not in without.applied


def test_provider_revenue_against_a_table_in_thousands():
    thousand = Reading(1e3, READING.quarter_end, READING.year_ago_end, READING.current, READING.year_ago, None)
    assert verdict(thousand, provider=115_844 * M + 400_000).passed
    assert verdict(thousand, provider=115_845 * M).failed == PROVIDER_REVENUE


@pytest.mark.parametrize("line", ["revenue", "operating_income", "net_income"])
def test_year_to_date_gate_previous_plus_the_quarter_is_the_announced_year_to_date(line):
    exact = READING.year_to_date.values[line]
    assert verdict(reading(**{f"ytd_{line}": exact + M})).passed                            # two rounded numbers
    for wrong in (exact + 2 * M, exact - 2 * M, READING.current[line]):
        assert verdict(reading(**{f"ytd_{line}": wrong})).failed == YEAR_TO_DATE


def test_year_to_date_gate_catches_a_quarter_read_from_the_wrong_column():
    """The year-ago column is right, the current one is the nine months: only this gate can tell."""
    wrong = reading(current_revenue=293_681 * M, current_operating_income=194_790 * M, current_net_income=183_297 * M)
    assert verdict(wrong, provider=None).failed == YEAR_TO_DATE


def test_year_to_date_gate_applies_only_when_both_sides_exist():
    no_column = replace(READING, year_to_date=None)
    assert verdict(no_column).applied == ALL_GATES[:-1]
    first_quarter_of_the_year = replace(READING, year_to_date=YearToDate(3, READING.current))
    assert YEAR_TO_DATE not in verdict(first_quarter_of_the_year).applied
    no_official = make_facts(LAST_ACCN, [row for row in FACT_ROWS if row[1:3] != H1])
    result = verdict(facts=no_official)
    assert result.passed and YEAR_TO_DATE not in result.applied
    only_revenue = verdict(reading(ytd_operating_income=None, ytd_net_income=None))
    assert only_revenue.passed and YEAR_TO_DATE in only_revenue.applied


def test_year_to_date_of_a_twelve_or_sixteen_week_calendar():
    """PepsiCo: twelve-week quarters, so the first half is 168 days and the nine months are 252."""
    last = make_filing(accession=LAST_ACCN, report_date="2026-06-13", filing_date="2026-07-10")
    ago = make_filing(accession=YEAR_AGO_ACCN, report_date="2025-09-06", filing_date="2025-10-09")
    facts = make_facts(LAST_ACCN, [
        ("Revenues", "2025-06-15", "2025-09-06", 23_000 * M, YEAR_AGO_ACCN),
        ("NetIncomeLoss", "2025-06-15", "2025-09-06", 2_600 * M, YEAR_AGO_ACCN),
        ("Revenues", "2025-12-28", "2026-06-13", 41_000 * M, LAST_ACCN),
        ("NetIncomeLoss", "2025-12-28", "2026-06-13", 3_500 * M, LAST_ACCN),
        ("Revenues", "2026-03-22", "2026-06-13", 23_000 * M, LAST_ACCN),
    ])
    read = Reading(M, date(2026, 9, 5), date(2025, 9, 6), {"revenue": 24_000 * M, "operating_income": None, "net_income": 2_700 * M},
                   {"revenue": 23_000 * M, "operating_income": None, "net_income": 2_600 * M},
                   YearToDate(9, {"revenue": 65_000 * M, "operating_income": None, "net_income": 6_200 * M}))
    result = verdict(read, facts, [last, ago], date(2026, 10, 8), None)
    assert result.passed and YEAR_TO_DATE in result.applied


# ---------- the comparison that is shown ----------

def passed():
    official = official_figures(FACTS, PERIODIC, READING)
    return official, check_gates(READING, official, ANNOUNCED, 115_844 * M)


def test_the_comparison_is_the_one_the_method_computes():
    result = assemble(READING, *passed(), ANNOUNCEMENT, EXHIBIT_URL)
    c = result["comparison"]
    assert c["values"]["revenue"] == (57_006 * M, 115_844 * M) and c["values"]["net_income"] == (31_910 * M, 65_287 * M)
    assert c["values"]["costs"] == (20_996 * M, 38_324 * M)                      # revenue minus operating income
    assert c["revenue_growth_pct"] == pytest.approx(103.2, abs=0.05)
    assert c["efficiency_prior"] == pytest.approx(0.368, abs=0.0005) and c["efficiency_current"] == pytest.approx(0.331, abs=0.0005)
    # the year-ago 10-Q here holds only its own quarter: where the company stood then is not known, and not guessed
    assert (c["stage"]["from_stage"], c["stage"]["to_stage"]) == (None, 7)
    assert c["stage"]["notes_he"] == [niv.ORIGIN_UNKNOWN_HE] and c["stage"]["verdict_he"] is None
    assert c["period_ends"] == ("2025-10-26", "2026-10-25") and result["quarter_end"] == "2026-10-25"
    assert c["previous_quarter"]["revenue"] == 96_221 * M
    assert c["previous_quarter"]["revenue_growth_pct"] == pytest.approx(20.4, abs=0.05)
    assert result["gates"] == list(ALL_GATES) and result["exhibit_url"] == EXHIBIT_URL and result["highlights"] == []


def test_every_number_names_the_announcement_as_its_source():
    sources = assemble(READING, *passed(), ANNOUNCEMENT, EXHIBIT_URL)["comparison"]["sources"]
    for side, end in (("prior", "2025-10-26"), ("current", "2026-10-25")):
        for line in ("revenue", "operating_income", "net_income"):
            first = sources[side][line]["values"][0]
            assert (first["kind"], first["url"], first["accession"], first["form"], first["filed"], first["end"]) == (
                "announcement", EXHIBIT_URL, ANNOUNCED_ACCN, "8-K", "2026-11-17", end)
        assert sources[side]["costs"]["derived"] and [v["kind"] for v in sources[side]["costs"]["values"]] == ["announcement"] * 2
    assert len(sources["current"]["revenue"]["values"]) == 1
    official = sources["prior"]["revenue"]["values"][1]                         # what the year-ago number was checked against
    assert official["accession"] == YEAR_AGO_ACCN and official["concept"] == "Revenues" and official["value"] == 57_006 * M
    assert official["role_he"] == aq.ROLE_OFFICIAL_HE and official.get("kind") != "announcement"


def test_the_comparison_carries_the_expenses_of_the_quarters_before_it():
    official, verdict = passed()
    assert assemble(READING, official, verdict, ANNOUNCEMENT, EXHIBIT_URL)["comparison"]["efficiency_before"] == official.history["efficiency_before"]
    told = aq.Official(official.year_ago, official.last_report_end, official.previous_year_to_date, official.previous_quarter,
                       {"then": None, "between": None, "efficiency_before": [(0.7, 0.72)]})
    assert assemble(READING, told, verdict, ANNOUNCEMENT, EXHIBIT_URL)["comparison"]["efficiency_before"] == [(0.7, 0.72)]
    alone = aq.Official(official.year_ago, official.last_report_end, official.previous_year_to_date, official.previous_quarter)
    assert assemble(READING, alone, verdict, ANNOUNCEMENT, EXHIBIT_URL)["comparison"]["efficiency_before"] is None


def test_a_line_that_was_not_verified_is_left_out_of_the_comparison():
    facts = make_facts(LAST_ACCN, [row for row in FACT_ROWS if row[0] != "OperatingIncomeLoss"])
    official = official_figures(facts, PERIODIC, READING)
    c = assemble(READING, official, check_gates(READING, official, ANNOUNCED, None), ANNOUNCEMENT, EXHIBIT_URL)["comparison"]
    assert c["values"]["operating_income"] == (None, None) and c["values"]["costs"] == (None, None)
    assert c["efficiency_current"] is None and "operating_income" not in c["sources"]["current"]


def test_a_turn_from_loss_to_profit_is_flagged_for_the_new_quarter():
    facts = make_facts(LAST_ACCN, [row if row[0] != "NetIncomeLoss" or row[4] != YEAR_AGO_ACCN
                                   else ("NetIncomeLoss", *Q3_AGO, -500 * M, YEAR_AGO_ACCN) for row in FACT_ROWS])
    read = reading(year_ago_net_income=-500 * M)
    official = official_figures(facts, PERIODIC, read)
    result = assemble(read, official, check_gates(read, official, ANNOUNCED, None), ANNOUNCEMENT, EXHIBIT_URL)
    (highlight,) = result["highlights"]
    assert highlight["basis"] == "announced" and highlight["direction"] == "up"
    assert highlight["text_he"].endswith(f"{aq.BASIS_HE}.") and "מהפסד נקי" in highlight["text_he"]


# ---------- end to end, with a stub of the SEC client ----------

def statement_html(revenue="115,844", year_to_date="293,681", ago="57,006") -> str:
    return ("<p>CONDENSED CONSOLIDATED STATEMENTS OF INCOME</p><p>(In millions)</p><table>"
            '<tr><td></td><td colspan="2">Three Months Ended</td><td colspan="2">Nine Months Ended</td></tr>'
            "<tr><td></td><td>October 25, 2026</td><td>October 26, 2025</td><td>October 25, 2026</td><td>October 26, 2025</td></tr>"
            f"<tr><td>Revenue</td><td>{revenue}</td><td>{ago}</td><td>{year_to_date}</td><td>147,811</td></tr>"
            "<tr><td>Operating income</td><td>77,520</td><td>36,010</td><td>194,790</td><td>86,088</td></tr>"
            "<tr><td>Net income</td><td>65,287</td><td>31,910</td><td>183,297</td><td>77,107</td></tr></table>")


class StubSec:
    def __init__(self, documents: dict[str, object], exhibits_error=None):
        self.documents, self.exhibits_error, self.calls = documents, exhibits_error, []

    def results_exhibits(self, cik, accession):
        self.calls.append(("exhibits", cik, accession))
        if self.exhibits_error:
            raise self.exhibits_error
        return [{"type": f"EX-99.{n + 1}", "url": url} for n, url in enumerate(self.documents)]

    def filing_document(self, url):
        self.calls.append(("document", url))
        if isinstance(self.documents[url], Exception):
            raise self.documents[url]
        return self.documents[url]


LOADED = {"ticker": "NVDA", "cik": 1, "sic": "3674", "periodic": PERIODIC, "facts_json": FACTS}
CALENDAR = [{"date": "2026-11-17", "revenue": 115_844 * M, "eps": 2.68}]
SECOND_URL = EXHIBIT_URL.replace("pr.htm", "tables.htm")


def test_build_reads_the_exhibit_and_passes_every_gate():
    sec, finnhub = StubSec({EXHIBIT_URL: statement_html()}), StubFinnhub(calendar=CALENDAR)
    result = build_announced_quarter(LOADED, ANNOUNCEMENT, sec, finnhub)
    assert result["gates"] == list(ALL_GATES) and result["exhibit_url"] == EXHIBIT_URL
    assert result["comparison"]["values"]["revenue"] == (57_006 * M, 115_844 * M)
    assert result["filing"]["accession"] == ANNOUNCED_ACCN
    assert sec.calls == [("exhibits", 1, ANNOUNCED_ACCN), ("document", EXHIBIT_URL)]
    assert [call[0] for call in finnhub.calls] == ["earnings_calendar"]


def test_build_moves_on_to_the_next_exhibit_and_asks_the_provider_once():
    documents = {EXHIBIT_URL: "<p>A letter to shareholders.</p>", SECOND_URL: statement_html(ago="57,999"),
                 EXHIBIT_URL.replace("pr.htm", "third.htm"): statement_html()}
    finnhub = StubFinnhub(calendar=CALENDAR)
    result = build_announced_quarter(LOADED, ANNOUNCEMENT, StubSec(documents), finnhub)
    assert result["exhibit_url"].endswith("third.htm") and len(finnhub.calls) == 1


@pytest.mark.parametrize("documents", [
    {}, {EXHIBIT_URL: "<p>no tables</p>"}, {EXHIBIT_URL: statement_html(ago="60,000")},
    {EXHIBIT_URL: statement_html(revenue="115,000")}, {EXHIBIT_URL: statement_html(year_to_date="300,000")},
    {EXHIBIT_URL: SecError("x", 503)}, {EXHIBIT_URL: SecError("x", 404), SECOND_URL: "<table></table>"},
])
def test_build_shows_nothing_on_any_doubt(documents):
    assert build_announced_quarter(LOADED, ANNOUNCEMENT, StubSec(documents), StubFinnhub(calendar=CALENDAR)) is None


def test_build_refuses_when_the_provider_has_another_revenue():
    finnhub = StubFinnhub(calendar=[{"date": "2026-11-17", "revenue": 99_999 * M, "eps": 2.0}])
    assert build_announced_quarter(LOADED, ANNOUNCEMENT, StubSec({EXHIBIT_URL: statement_html()}), finnhub) is None


@pytest.mark.parametrize("finnhub", [None, StubFinnhub(calendar=[]), StubFinnhub(calendar_error=PriceError(status=429))])
def test_build_without_a_provider_figure_rests_on_the_other_gates(finnhub):
    result = build_announced_quarter(LOADED, ANNOUNCEMENT, StubSec({EXHIBIT_URL: statement_html()}), finnhub)
    assert result["gates"] == [STRUCTURE, YEAR_AGO, AFTER_LAST_REPORT, YEAR_TO_DATE]


@pytest.mark.parametrize("error", [SecError("x", 404), SecError("x", None), ValueError("invalid accession number")])
def test_build_without_the_exhibit_list(error):
    sec = StubSec({EXHIBIT_URL: statement_html()}, exhibits_error=error)
    assert build_announced_quarter(LOADED, ANNOUNCEMENT, sec, None) is None


def test_build_skips_banks_and_a_missing_announcement():
    sec = StubSec({EXHIBIT_URL: statement_html()})
    assert build_announced_quarter({**LOADED, "sic": "6021"}, ANNOUNCEMENT, sec, None) is None
    assert build_announced_quarter(LOADED, None, sec, None) is None
    assert sec.calls == []


def test_build_stops_asking_sec_when_it_is_failing():
    documents = {EXHIBIT_URL: SecError("x", 503), SECOND_URL: statement_html()}
    sec = StubSec(documents)
    assert build_announced_quarter(LOADED, ANNOUNCEMENT, sec, None) is None
    assert sec.calls == [("exhibits", 1, ANNOUNCED_ACCN), ("document", EXHIBIT_URL)]
    missing = StubSec({EXHIBIT_URL: SecError("x", 404), SECOND_URL: statement_html()})
    assert build_announced_quarter(LOADED, ANNOUNCEMENT, missing, None)["exhibit_url"] == SECOND_URL


def test_a_document_is_parsed_once_and_the_gates_run_every_time(monkeypatch):
    parsed = []
    real = aq.read_announcement
    monkeypatch.setattr(aq, "read_announcement", lambda document: parsed.append(1) or real(document))
    unique = statement_html() + "<p>parsed once</p>"
    for calendar, shown in ((CALENDAR, True), ([{"date": "2026-11-17", "revenue": 1.0, "eps": 1.0}], False), (CALENDAR, True)):
        result = build_announced_quarter(LOADED, ANNOUNCEMENT, StubSec({EXHIBIT_URL: unique}), StubFinnhub(calendar=calendar))
        assert (result is not None) is shown
    assert len(parsed) == 1


def test_remembered_readings_are_bounded():
    for n in range(aq._READINGS_KEPT + 20):
        aq._read_once(f"<p>{n}</p>")
    assert len(aq._READINGS) == aq._READINGS_KEPT
