"""The reader of revenue guidance, rule by rule, on small documents written for each rule.

The real announcements are in test_guidance_corpus.py. Here every document is a few lines, so the
reason for each outcome can be seen. All of them open like an announcement of a second quarter, so
the guided quarter is the third. The opening is as long as a real one: the reader learns the
reported quarter from the first lines of the document, and the outlook is never among them.
"""
import time

import pytest

from backend import guidance_reader as reader
from backend.guidance_reader import (
    DISAGREE, Guidance, NOT_FOUND, QUARTER_UNCLEAR, Refusal, TOO_LARGE, lines_of, read_guidance, same_when_rounded,
)

OPENING = "<p>Acme Corp. Reports Second Quarter 2026 Results</p><p>SAN JOSE, July 30, 2026. Acme today reported results.</p>"
HIGHLIGHTS = "<p>Customers kept adopting the platform.</p>" * reader.OPENING_LINES
M, B = 1e6, 1e9


def read(body: str, reported: int | None = None, opening: str = OPENING, **when):
    return read_guidance(f"<html><body>{opening}{HIGHLIGHTS}{body}</body></html>", reported, **when)


def figure(body: str, **kwargs) -> tuple[float, float]:
    result = read(body, **kwargs)
    assert isinstance(result, Guidance), result
    return result.low, result.high


def refusal(body: str, **kwargs) -> str:
    result = read(body, **kwargs)
    assert isinstance(result, Refusal), result
    return result.reason


# ---------- what is read ----------

def test_a_range_in_a_sentence_that_names_the_next_quarter():
    result = read("<p>For the third quarter of 2026, the Company expects revenue of $880 million to $920 million.</p>")
    assert (result.low, result.high, result.floor) == (880 * M, 920 * M, False)
    assert result.quote == "For the third quarter of 2026, the Company expects revenue of $880 million to $920 million."


@pytest.mark.parametrize("sentence, expected", [
    ("Revenue is expected to be $11.00 billion, plus or minus 2%.", (10.78 * B, 11.22 * B)),
    ("Revenue is expected to be $4.4 billion, plus or minus $150 million.", (4.25 * B, 4.55 * B)),
    ("Revenue is expected to be approximately $900 million.", (900 * M, 900 * M)),
    ("Revenue is expected to be between $325 million and $345 million.", (325 * M, 345 * M)),
    ("We expect revenue to increase to approximately $550 million, plus or minus 3%.", (533.5 * M, 566.5 * M)),
    ("Total net sales of $1.19 billion to $1.20 billion.", (1.19 * B, 1.20 * B)),
])
def test_the_ways_an_amount_is_written(sentence, expected):
    low, high = figure(f"<p>Outlook for the Third Quarter of 2026</p><p>{sentence}</p>")
    assert (low, high) == pytest.approx(expected)


def test_the_period_may_come_from_the_heading_right_above_a_list():
    body = "<p>Third Quarter 2026 Guidance</p><ul><li>Revenue of $226.0 million to $230.0 million</li><li>Adjusted EBITDA of $62.4 million to $65.4 million</li></ul>"
    assert figure(body) == (226 * M, 230 * M)


def test_a_table_tells_the_quarter_from_the_full_year_by_its_headers():
    body = """<p>Financial Outlook</p><table>
      <tr><td></td><td>Third Quarter 2026</td><td>Full Year 2026</td></tr>
      <tr><td>Total revenue</td><td>$1.19 billion to $1.20 billion</td><td>$4.5 billion to $4.6 billion</td></tr>
      <tr><td>Operating margin</td><td>22%</td><td>21%</td></tr></table>"""
    assert figure(body) == (1.19 * B, 1.20 * B)


def test_the_scale_of_a_table_is_the_one_stated_for_it():
    body = """<p>Guidance for the Third Quarter 2026: ($ millions, except per share data)</p><table>
      <tr><td></td><td>Low</td><td>Mid</td><td>High</td></tr>
      <tr><td>Total Revenue</td><td>$3,750</td><td>$3,850</td><td>$3,950</td></tr></table>"""
    assert figure(body) == (3750 * M, 3950 * M)


def test_low_and_high_columns_and_from_and_to_columns_are_one_range():
    low_high = """<p>Third Quarter 2026 Outlook (in millions)</p><table><tr><td></td><td>Low</td><td>High</td></tr>
      <tr><td>Revenue</td><td>$2,825</td><td>$2,875</td></tr></table>"""
    from_to = """<p>Forward-Looking Guidance (in millions)</p><table><tr><td></td><td>From</td><td>To</td></tr>
      <tr><td>Three Months Ending October 31, 2026</td></tr>
      <tr><td>Revenue</td><td>$</td><td>4,931</td><td>$</td><td>4,954</td></tr></table>"""
    assert figure(low_high) == (2825 * M, 2875 * M) and figure(from_to, period_end="2026-07-31") == (4931 * M, 4954 * M)


def test_a_spread_in_a_cell_of_its_own_belongs_to_the_amount_above_it():
    body = """<p>First quarter of fiscal 2027 ending January 2, 2027</p><table><tr><td>GAAP Outlook</td><td>Non-GAAP Outlook</td></tr></table>
      <p>Net revenue</p><p>$410 million</p><p>+/- $20 million</p><p>$410 million</p><p>+/- $20 million</p>"""
    opening = "<p>Acme Corp. Reports Fourth Quarter 2026 Results</p>"
    assert figure(body, opening=opening, period_end="2026-10-03") == (390 * M, 430 * M)


def test_a_single_figure_followed_by_a_range_that_was_not_read_is_not_believed():
    for tail in ("+/- 3 to 5 percent", "to $ about 920 million", "plus or minus a few million"):
        assert refusal(f"<p>For the third quarter of 2026, the Company expects revenue of $900 million {tail}.</p>") == NOT_FOUND


def lines_under(*cells):
    return "".join(f"<p>{cell}</p>" for cell in cells)


def test_a_row_whose_cells_stand_on_lines_of_their_own_is_read_whole():
    heading = "<p>Third Quarter 2026 Outlook (in millions)</p>"
    assert figure(heading + lines_under("Low", "High", "Net revenue", "$", "141", "$", "151", "Gross margin", "45%")) == (141 * M, 151 * M)
    assert figure(heading + lines_under("Revenue", "$710 million", "to", "$760 million", "Operating expenses", "$98 million")) == (710 * M, 760 * M)
    assert figure(heading + lines_under("•Net revenue", "$11.5 billion to $12.5 billion")) == (11.5 * B, 12.5 * B)
    # a low and a high with nothing that says so are two figures, and two figures are a doubt
    assert refusal(heading + lines_under("Revenue", "$710 million", "$760 million", "Operating expenses")) == DISAGREE
    # an empty cell between two amounts does not make them a range
    assert refusal(heading + lines_under("Revenue", "$410 million", "-", "$880 million", "Operating expenses")) == DISAGREE


def test_a_quarter_and_a_year_in_cells_of_their_own_under_a_title():
    body = lines_under("Fiscal 2026 Outlook", "Third Quarter", "Fiscal Year", "(in millions, except per share data)",
                       "Subscription revenue", "$129.1 - $130.1", "$530.5 - $534.5", "Total revenue", "$158.8 - $159.8", "$658.2 - $662.2")
    assert figure(body) == (158.8 * M, 159.8 * M)


def test_beside_one_range_small_figures_in_the_row_are_adjustments_to_it():
    heading = "<p>Outlook for the Third Quarter of 2026 ($ in millions)</p>"
    assert figure(heading + lines_under("Total net revenue", "$3,270 to $3,420", "$80", "Cost of revenue", "$1,649 to $1,732")) == (3270 * M, 3420 * M)
    assert refusal(heading + lines_under("Total net revenue", "$3,270 to $3,420", "$2,900", "Cost of revenue")) == DISAGREE


def test_three_months_ended_is_the_past_unless_its_date_is_after_the_reported_period():
    opening = OPENING + "<p>Results for the three months ended June 30, 2026 are below.</p>"
    table = "<p>The company currently expects the following guidance:</p><table><tr><td>(in millions)</td><td>{period}</td></tr><tr><td>Revenue</td><td>$910</td><td>to</td><td>$912</td></tr></table>"
    assert figure(table.format(period="Three Months Ended September 30, 2026"), opening=opening) == (910 * M, 912 * M)
    assert refusal(table.format(period="Three Months Ended June 30, 2026"), opening=opening) == NOT_FOUND
    assert refusal(table.format(period="Three Months Ended June 30"), opening=opening) == NOT_FOUND          # no date: the past
    assert refusal(table.format(period="Three Months Ended September 30, 2026")) == NOT_FOUND                # the reported period is unknown
    assert figure(table.format(period="Three Months Ending September 30, 2026"), opening=opening) == (910 * M, 912 * M)


@pytest.mark.parametrize("sentence, expected", [
    ("Third-quarter 2026 revenue is expected in the range of $1.96 billion to $2.00 billion, growth of 8.8% to 11.0% reported and up 7.2% core.", (1.96 * B, 2.00 * B)),
    ("We expect Q3'26 worldwide revenues to be in the range of $1,000M to $1,020M.", (1000 * M, 1020 * M)),
    ("For the third quarter, the Company expects net sales from continuing operations of $5.7 billion to $5.8 billion.", (5.7 * B, 5.8 * B)),
    ("For the third quarter of 2026, the company projects total sales to be between $1.67 and $1.75 billion.", (1.67 * B, 1.75 * B)),
    ("The Company targets to generate revenue between $155 million and $175 million for its third quarter of fiscal 2026.", (155 * M, 175 * M)),
])
def test_more_ways_a_company_words_its_guidance(sentence, expected):
    assert figure(f"<p>{sentence}</p>") == pytest.approx(expected)


@pytest.mark.parametrize("sentence", [
    "Third quarter revenue guidance excludes approximately $15 million of product revenue that slipped.",
    "Currency impact to revenue guidance is expected to be a $2 million negative impact for the third quarter.",
    "Third quarter revenue was expected to be $900 million and came in above that.",
])
def test_figures_beside_the_guidance_that_are_not_it(sentence):
    assert refusal(f"<p>Outlook for the Third Quarter of 2026</p><p>{sentence}</p>") == NOT_FOUND


def test_at_least_is_a_floor_and_up_to_is_not_read():
    floor = read("<p>Third Quarter 2026 Outlook</p><p>Revenue at least $755 million</p>")
    assert (floor.low, floor.high, floor.floor) == (755 * M, 755 * M, True)
    assert refusal("<p>Third Quarter 2026 Outlook</p><p>Revenue of up to $500 million</p>") == NOT_FOUND


def test_a_single_figure_may_repeat_the_middle_of_the_range():
    body = ("<p>Third Quarter 2026 Outlook</p><p>Revenue of $880 million to $920 million.</p>"
            "<p>For the third quarter, we expect revenue of approximately $900 million.</p>")
    assert figure(body) == (880 * M, 920 * M)


def test_the_same_single_figure_written_twice_is_read_as_the_more_exact_one():
    body = ("<p>Third Quarter 2026 Outlook</p><p>Revenue of $12.05 billion.</p>"
            "<p>For the third quarter, we expect revenue of $12,051 million.</p>")
    assert figure(body) == (12051 * M, 12051 * M)


# ---------- what is not the guidance ----------

@pytest.mark.parametrize("sentence", [
    "Subscription revenue of $653 million to $659 million.",                 # a part of the revenue
    "Data Center revenue of $9 billion to $10 billion.",
    "Revenue growth of 9% to 10%.",                                           # no amount
    "Revenue is expected to grow by $40 million.",                           # the change, not the level
    "Revenue of 880 to 920.",                                                 # no scale
    "Adjusted EBITDA of $62 million to $65 million, or 28% of revenue.",
    "Gross margin of 45% of revenue, and operating expenses of $310 million.",
])
def test_other_measures_are_not_read_as_the_revenue(sentence):
    assert refusal(f"<p>Outlook for the Third Quarter of 2026</p><p>{sentence}</p>") == NOT_FOUND


@pytest.mark.parametrize("body", [
    "<p>Revenue was $991 million for the second quarter, compared with $728 million a year ago.</p>",
    "<p>Second quarter revenue of $991 million exceeded the high end of our guidance.</p>",
    "<p>Outlook</p><p>For the full year 2026, the Company expects revenue of $3.5 billion to $3.6 billion.</p>",
    "<p>Outlook</p><p>For the fourth quarter of 2026, the Company expects revenue of $900 million.</p>",     # not the next one
    "<p>Outlook</p><p>For the second quarter of 2026, the Company expected revenue of $950 million.</p>",   # the one reported
])
def test_the_past_the_full_year_and_other_quarters_are_not_the_guidance(body):
    assert refusal(body) == NOT_FOUND


def test_the_table_of_reported_results_is_not_the_guidance_even_under_a_headline_about_the_outlook():
    body = """<p>Raises Full-year 2026 Earnings Outlook</p><p>Three Months Ended</p><table>
      <tr><td>June 30, 2026</td><td>June 30, 2025</td></tr>
      <tr><td>Revenue</td><td>$22.9 billion</td><td>$20.4 billion</td></tr></table>"""
    assert refusal(body) == NOT_FOUND


def test_a_label_is_a_table_row_only_when_the_next_line_begins_with_an_amount():
    body = """<p>Guidance and Outlook:</p><table><tr><td>4Q 2026 Forecast</td></tr><tr><td>Adjusted EPS</td><td>$0.55 to $0.80</td></tr></table>
      <p>Revenue:</p><ul><li>Record second quarter 2026 operating revenues of $8.4 billion, up 21.2 percent year-over-year</li></ul>"""
    assert refusal(body) == NOT_FOUND


def test_a_heading_does_not_reach_over_a_paragraph():
    paragraph = "We also completed the acquisition announced earlier this year and returned capital to shareholders. " * 3
    body = (f"<p>Now turning to our third quarter guidance.</p><p>{paragraph}</p>"
            "<p>Revenue of $83.5 million or 18.7% of the total in the prior quarter.</p>")
    assert refusal(body) == NOT_FOUND


# ---------- doubt ----------

def test_two_different_ranges_for_the_quarter_are_a_refusal():
    body = ("<p>Third Quarter 2026 Outlook</p><p>Revenue of $880 million to $920 million.</p>"
            "<p>For the third quarter, we expect revenue of $800 million to $840 million.</p>")
    assert refusal(body) == DISAGREE


def test_two_single_figures_agree_only_when_one_is_the_other_rounded():
    body = """<p>Guidance for the Three Months Ending October 31, 2026 (in millions)</p><table>
      <tr><td></td><td>GAAP</td><td>Non-GAAP</td></tr>
      <tr><td>Revenue</td><td>$4,931</td><td>$4,954</td></tr></table>"""
    assert refusal(body, period_end="2026-07-31") == DISAGREE


@pytest.mark.parametrize("rounded, exact, same", [
    (22.9e9, 22.87e9, True), (22.9e9, 22.94e9, True), (22.9e9, 22.96e9, False), (12.05e9, 12.051e9, True),
    (4931e6, 4954e6, False), (900e6, 900e6, True), (900e6, 949e6, True), (900e6, 951e6, False), (0, 5, False),
])
def test_same_when_rounded(rounded, exact, same):
    assert same_when_rounded(rounded, exact) is same


def test_the_caller_may_say_which_quarter_the_announcement_reports():
    body = "<p>For the third quarter of 2026, the Company expects revenue of $880 million to $920 million.</p>"
    assert figure(body, reported=2) == (880 * M, 920 * M)
    assert refusal(body, reported=3) == QUARTER_UNCLEAR           # the opening speaks of another quarter
    assert refusal(body, reported=1) == QUARTER_UNCLEAR
    for invalid in (0, 5, -1, "2", 2.0, True):
        assert refusal(body, reported=invalid) == QUARTER_UNCLEAR
    plain = "<p>Acme Corp. Reports Results</p>"                    # an opening that names no quarter is not a contradiction
    assert figure(body, reported=2, opening=plain) == (880 * M, 920 * M)
    assert refusal(body, reported=3, opening=plain) == NOT_FOUND   # the third quarter is then the reported one


def test_a_quarter_in_the_company_name_is_overruled_by_the_filings():
    opening = "<p>Q2 Holdings, Inc. Announces Third Quarter 2026 Financial Results</p><p>Q2 Holdings today announced results.</p>"
    body = "<p>Q2 Holdings is providing guidance for the fourth quarter of 2026 as follows:</p><p>Total revenue of $226.0 million to $230.0 million.</p>"
    assert figure(body, reported=3, opening=opening) == (226 * M, 230 * M)


# ---------- the document is untrusted ----------

def test_scripts_styles_and_markup_never_reach_the_quote():
    body = ("<script>Revenue of $1 million to $2 million for the third quarter is expected</script>"
            "<style>p::after { content: 'expects revenue of $5 million' }</style>"
            "<p>For the third   quarter of 2026, the Company <b>expects</b> revenue of\n $880&nbsp;million to $920 million.<img src=x onerror=alert(1)></p>")
    result = read(body)
    assert (result.low, result.high) == (880 * M, 920 * M)
    assert result.quote == "For the third quarter of 2026, the Company expects revenue of $880 million to $920 million."
    assert "<" not in result.quote and "\n" not in result.quote


def test_the_quote_is_bounded():
    filler = "and " * 120
    result = read(f"<p>For the third quarter of 2026, the Company expects revenue of $880 million to $920 million, {filler}more.</p>")
    assert isinstance(result, Guidance) and len(result.quote) <= reader.MAX_QUOTE_CHARS


@pytest.mark.parametrize("document", [None, 7, b"<p>revenue</p>", ["x"], "x" * (reader.MAX_DOCUMENT_CHARS + 1)])
def test_what_is_not_a_document_of_a_reasonable_size_is_refused(document):
    assert read_guidance(document) == Refusal(TOO_LARGE)


@pytest.mark.parametrize("amount", ["$" + "9" * 40 + " million", "$1e400 million", "$0 million", "$999,999,999,999 billion"])
def test_an_amount_that_cannot_be_revenue_is_not_read(amount):
    assert refusal(f"<p>For the third quarter of 2026, the Company expects revenue of {amount}.</p>") == NOT_FOUND


def test_lines_are_bounded_in_number_and_in_length():
    assert len(lines_of("<p>x</p>" * (reader.MAX_LINES + 50))) == reader.MAX_LINES
    assert all(len(line) <= reader.MAX_LINE_CHARS for line in lines_of("<p>" + "revenue " * 5000 + "</p>"))


HOSTILE = {
    "dollars": "$" * 200_000,
    "numbers": "revenue of $" + "1," * 100_000,
    "labels": "total net consolidated " * 50_000 + "revenue",
    "sentences": "For the third quarter we expect revenue of $1 million to " * 40_000,
    "cells": "<table><tr>" + "<td>Revenue</td><td>$1 million</td>" * 60_000 + "</tr></table>",
    "open tags": "<p><b><i>" * 100_000 + "revenue of $5 million",
    "rows": "<table>" + "<tr><td>Low</td><td>High</td></tr><tr><td>Revenue</td><td>$1</td><td>$2</td></tr>" * 20_000 + "</table>",
    "spaces": "expects revenue" + " " * 500_000 + "of $5 million",
    "bullets": "<li>•</li>" * 100_000 + "<p>Revenue of $5 million</p>",
    "quarters": "third quarter fourth quarter Q1 Q2 " * 60_000,
    "long words": ("<p>" + ("a" * 589 + ". B") * 20 + "</p>") * 600,
    "mentions": "revenue " * 900_000,
    "one word": "<p>" + "revenue" * 1_000_000 + " of $5 million</p>",
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_a_hostile_document_costs_a_bounded_amount_of_work(name):
    started = time.perf_counter()
    result = read(HOSTILE[name])
    assert isinstance(result, (Guidance, Refusal))
    assert time.perf_counter() - started < 5


# ---------- what the independent review found: figures that are not the revenue of the next quarter ----------

ENDED = OPENING + "<p>Results for the three months ended June 30, 2026 are below.</p>"
Q3 = "For the third quarter of 2026, "


@pytest.mark.parametrize("sentence", [
    "revenue is expected to be up $50 million to $60 million sequentially.",
    "we expect revenue headwinds of approximately $50 million.",
    "we expect revenue to be reduced by approximately $60 million due to the strike.",
    "we expect revenue to be lower by approximately $60 million compared to last quarter.",
    "we expect revenue to rise by $60 million.",
    "we expect revenue to be $60 million higher than last quarter.",
    "we expect revenue to be approximately $40 million below last quarter.",
    "we expect revenue to be negatively impacted by $20 million.",
    "we expect revenue to reflect approximately $20 million of lower pricing.",
    "we expect revenue to increase $50 million to $60 million.",
    "we expect a revenue decline of $50 million to $60 million.",
])
def test_a_change_in_revenue_is_not_its_level(sentence):
    assert refusal(f"<p>{Q3}{sentence}</p>") == NOT_FOUND


def test_a_change_in_a_cell_of_a_table_or_on_a_line_of_its_own_is_not_a_level():
    table = "<p>Third Quarter 2026 Outlook</p><table><tr><td></td><td>Q3 2026</td></tr><tr><td>Revenue</td><td>{cell}</td></tr></table>"
    assert figure(table.format(cell="$500 to $520 million")) == (500 * M, 520 * M)
    for cell in ("up $50 to $60 million sequentially", "down $50 to $60 million", "$50 to $60 million higher", "$50 to $60 million sequential increase"):
        assert refusal(table.format(cell=cell)) == NOT_FOUND, cell
    assert refusal("<p>Third Quarter 2026 Outlook</p><p>Revenue: down $50 million to $60 million sequentially</p>") == NOT_FOUND


@pytest.mark.parametrize("sentence", [
    "for the Cloud segment, we expect revenue of $500 million to $520 million.",
    "in our Cloud segment we expect revenue of $500 million to $520 million.",
    "we expect revenue in China of approximately $120 million.",
    "we expect revenue in North America of $300 million to $320 million.",
    "we expect revenue for the Lighting business of $300 million to $320 million.",
    "we expect revenue in our Services business of $300 million to $320 million.",
    "we expect total revenue for Acme Health of $300 million to $320 million.",
    "we expect revenue attributable to Beta of $300 million to $320 million.",
    "we anticipate revenue of $40 million from the new acquisition.",
    "we expect revenue of $120 million in China.",
    "we expect subscription revenue of $300 million to $320 million.",
])
def test_the_revenue_of_a_part_of_the_company_is_not_the_revenue_of_the_company(sentence):
    assert refusal(f"<p>{Q3}{sentence}</p>") == NOT_FOUND


def test_a_heading_over_one_segment_gives_its_quarter_to_nothing():
    body = "<p>Third Quarter 2026 Outlook - Cloud Segment</p>{row}"
    assert refusal(body.format(row="<p>Revenue of $500 million to $520 million</p>")) == NOT_FOUND
    assert refusal(body.format(row="<table><tr><td></td><td>Low</td><td>High</td></tr><tr><td>Revenue</td><td>$500</td><td>$520</td></tr></table>")) == NOT_FOUND


@pytest.mark.parametrize("sentence", [
    "we expect revenue ex-TAC of $500 million to $520 million.",
    "we expect revenue, net of TAC, of $500 million to $520 million.",
    "on a constant currency basis, we expect revenue of $500 million to $520 million.",
    "on a pro forma basis we expect revenue of $500 million to $520 million.",
    "excluding the acquisition of Beta, we expect revenue of $500 million to $520 million.",
    "we expect organic revenue of $500 million to $520 million.",
    "we expect adjusted revenue of $500 million to $520 million.",
])
def test_another_measure_of_revenue_is_not_revenue(sentence):
    assert refusal(f"<p>{Q3}{sentence}</p>") == NOT_FOUND


@pytest.mark.parametrize("sentence", [
    "For the year, the Company now expects revenue of $2.6 billion to $2.7 billion.",
    "For the second half of the year, the Company expects revenue of $1.9 billion to $2.0 billion.",
    "For the remainder of 2026, the Company expects revenue of $1.9 billion to $2.0 billion.",
    "In 2026, the Company expects revenue of $2.6 billion to $2.7 billion.",
    "For the nine months ending September 30, the Company expects revenue of $2.6 billion to $2.7 billion.",
])
def test_a_figure_for_another_period_does_not_take_the_quarter_of_the_heading_above_it(sentence):
    heading = "<p>Third Quarter 2026 Outlook</p>"
    assert figure(heading + "<p>The Company expects revenue of $880 million to $920 million.</p>") == (880 * M, 920 * M)
    assert figure(heading + "<p>The Company expects revenue of $880 million to $920 million, up 8% year over year at the midpoint.</p>") == (880 * M, 920 * M)
    assert not isinstance(read(heading + f"<p>{sentence}</p>"), Guidance)


def test_a_quarter_named_with_the_day_it_ends_must_end_one_quarter_after_the_reported_one():
    sentence = "<p>Acme expects revenue for the quarter ending {day} to be in the range of $1.20 billion to $1.22 billion.</p>"
    assert figure(sentence.format(day="September 30, 2026"), opening=ENDED) == (1.20 * B, 1.22 * B)
    for day in ("June 30, 2026", "December 31, 2026", "September 30, 2027", "September 30, 2025"):
        assert refusal(sentence.format(day=day), opening=ENDED) == NOT_FOUND, day
    # the day the caller knows from the filings comes before anything the announcement writes
    assert figure(sentence.format(day="September 30, 2026"), period_end="2026-06-30", filed="2026-07-30") == (1.20 * B, 1.22 * B)
    assert refusal(sentence.format(day="December 31, 2026"), period_end="2026-06-30", filed="2026-07-30") == NOT_FOUND
    # a day that cannot be checked is a doubt
    assert refusal(sentence.format(day="September 30, 2026")) == NOT_FOUND
    # any other date in the sentence is not the end of a period
    dated = "<p>Third Quarter 2026 Outlook</p><p>As of today, July 30, 2026, Acme expects revenue of $880 million to $920 million.</p>"
    assert figure(dated) == (880 * M, 920 * M)


def test_the_day_the_reported_period_ended_is_the_one_that_fits_the_day_of_filing():
    lines = lines_of("<p>year ended December 31, 2025</p><p>three months ended June 30, 2026</p><p>three months ended June 30, 2025</p>"
                     "<p>three months ended September 30, 2026</p><p>year ended December 31, 2025</p>")
    june, december = 2026 * 372 + 6 * 31 + 30, 2025 * 372 + 12 * 31 + 31
    assert reader._reported_end(lines) == december                                  # the caller knows nothing: the date written most often
    assert reader._reported_end(lines, None, "2026-07-30") == june                  # an outlook column for September is not the reported period
    assert reader._reported_end(lines, "2026-06-28", "2026-07-30") == june - 2      # the filings know the exact day
    assert reader._reported_end(lines, "2025-06-30", "2026-07-30") == june          # a day that does not fit the filing is not believed
    assert reader._reported_end(lines, None, "2027-07-30") is None and reader._reported_end(lines, "x", "2026-13-45") == december


def test_a_quarter_named_with_another_fiscal_year_is_not_the_next_quarter():
    sentence = "<p>Acme expects revenue for the {quarter} to be in the range of $1.20 billion to $1.22 billion.</p>"
    assert figure(sentence.format(quarter="third quarter of 2026")) == (1.20 * B, 1.22 * B)
    assert refusal(sentence.format(quarter="third quarter of fiscal 2027")) == NOT_FOUND
    assert refusal(sentence.format(quarter="third quarter of 2025")) == NOT_FOUND
    fourth = OPENING.replace("Second", "Fourth")
    first = "<p>Acme expects revenue for the first quarter of {year} to be in the range of $1.20 billion to $1.22 billion.</p>"
    assert figure(first.format(year=2027), opening=fourth) == (1.20 * B, 1.22 * B)
    assert refusal(first.format(year=2026), opening=fourth) == NOT_FOUND
    # a year the opening writes only in a comparison is not the reported year
    compared = "<p>Acme Corp. Reports Second-Quarter Results</p><p>Revenue grew 9% compared to the second quarter of 2025.</p>"
    assert figure(sentence.format(quarter="third quarter of 2026"), opening=compared) == (1.20 * B, 1.22 * B)


# ---------- the second independent review ----------

def june(body: str, **kwargs):
    return read(body, 2, ENDED, period_end="2026-06-30", filed="2026-07-30", **kwargs)


@pytest.mark.parametrize("sentence", [
    # a change written like a level
    Q3 + "we expect revenue of $50 million to $60 million over the second quarter.", Q3 + "we expect revenue of $50 million ahead of last quarter.",
    Q3 + "we expect revenue of $50 million to $60 million, sequentially.", Q3 + "we expect revenue of $50 million to $60 million Q/Q.",
    Q3 + "we expect revenue of +$50 million to +$60 million.", Q3 + "we expect revenue of $50 million to $60 million incremental to Q2.",
    # somebody else's estimate, or another company's
    Q3 + "analysts expect revenue of $500 million to $520 million.", Q3 + "the consensus estimate for revenue is $500 million.",
    Q3 + "Wall Street expects revenue of $500 million.", Q3 + "our joint venture expects revenue of $500 million to $520 million.",
    Q3 + "Beta, our subsidiary, expects revenue of $500 million to $520 million.",
    # the cost of revenue is not revenue
    Q3 + "we expect cost of revenue of $300 million to $320 million.", Q3 + "we expect cost of sales of $300 million to $320 million.",
    Q3 + "we expect costs of sales to total $300 million.",
    # a scenario, and guidance that was taken back
    Q3 + "in a downside scenario, we expect revenue of $400 million to $420 million.",
    Q3 + "if tariffs are imposed, we expect revenue of $400 million to $420 million.", Q3 + "absent tariffs, we expect revenue of $400 million to $420 million.",
    Q3 + "we had expected revenue of $500 million to $520 million.", Q3 + "without the strike, we would have expected revenue of $500 million.",
    "Revenue guidance of $500 million to $520 million for the third quarter of 2026 is withdrawn.",
    Q3 + "our prior outlook called for revenue of $500 million to $520 million.",
    # another measure, named after the amount
    Q3 + "we expect revenue of $500 million to $520 million on a constant currency basis.", Q3 + "we expect revenue of $500 million to $520 million on a pro forma basis.",
    Q3 + "we expect revenue of $500 million to $520 million, ex-TAC.", Q3 + "we expect revenue of $500 million to $520 million, excluding Beta.",
    Q3 + "we expect revenue of $500 million to $520 million, before the impact of the Beta divestiture.",
    # a range, a spread, a floor or a ceiling the reader does not take in: never the first figure alone
    Q3 + "we expect revenue of $500 million through $520 million.", Q3 + "we expect revenue of $500 million or more.", Q3 + "we expect revenue of $500 million or less.",
    Q3 + "we expect revenue of $510 million, give or take $10 million.", Q3 + "we expect revenue of $510 million (+/- 2%).",
    Q3 + "we expect revenue of $510 million, plus/minus $10 million.",
    # another currency
    Q3 + "we expect revenue of $500 million to $520 million CAD.", Q3 + "we expect revenue of C$500 million to C$520 million.",
    Q3 + "we expect revenue of $500 million to $520 million (Canadian dollars).",
    # a figure of the past in a sentence about the future
    "We expect a strong third quarter, lapping last year's third quarter revenue of $450 million.",
    "We expect a strong third quarter, building on Q2 net revenue of $470 million.",
    "For the third quarter we expect growth, given the quarterly revenue of $480 million in Q2.",
    "As we enter the third quarter, we expect our quarterly revenue of $480 million to grow.",
    # a part of the company, named before the sentence
    "Within Cloud, for the third quarter of 2026, we expect revenue of $500 million to $520 million.",
    "At Acme Health, for the third quarter of 2026, we expect revenue of $500 million to $520 million.",
    "Cloud: For the third quarter of 2026, we expect revenue of $500 million to $520 million.",
    "In the U.S., for the third quarter of 2026, we expect revenue of $500 million to $520 million.",
    "Domestically, for the third quarter of 2026, we expect revenue of $500 million to $520 million.",
    # another year, and a day or a month that is not the end of the next quarter
    "For the fiscal 2027 third quarter, we expect revenue of $500 million to $520 million.", "For FY27 Q3, we expect revenue of $500 million to $520 million.",
    "For Q3-2027, we expect revenue of $500 million to $520 million.", "For the third quarter, 2027, we expect revenue of $500 million to $520 million.",
    "For the quarter ending September 2027, we expect revenue of $500 million to $520 million.",
    "For the quarter ending 12/31/2026, we expect revenue of $500 million to $520 million.",
    "For the March quarter, we expect revenue of $500 million to $520 million.", "For the December quarter, we expect revenue of $500 million to $520 million.",
])
def test_a_figure_that_is_not_the_company_s_own_plain_estimate_is_not_read(sentence):
    assert not isinstance(june(f"<p>{sentence}</p>"), Guidance)


@pytest.mark.parametrize("sentence, expected", [
    (Q3 + "we expect revenue of $500 million to $520 million, assuming current exchange rates.", (500 * M, 520 * M)),
    (Q3 + "we expect revenue of $500 million to $520 million, adjusted gross margin between 37.0% and 40.0% and adjusted EPS of $0.30.", (500 * M, 520 * M)),
    (Q3 + "we expect revenue of US$500 million to US$520 million.", (500 * M, 520 * M)),
    (Q3 + "revenue is expected to be $510 million, plus or minus $10 million.", (500 * M, 520 * M)),
    ("Given current trends, for the third quarter of 2026 we expect revenue of $500 million to $520 million.", (500 * M, 520 * M)),
    ("For the September quarter, we expect revenue of $500 million to $520 million.", (500 * M, 520 * M)),
    ("Third Quarter 2026 Guidance: We expect revenue of $500 million to $520 million.", (500 * M, 520 * M)),
    ("Third-quarter 2026 revenue is expected in the range of $500 million to $520 million, growth of 8% to 11% reported.", (500 * M, 520 * M)),
    ("Total revenue for the third quarter is expected to be in the range of $500 million to $520 million, which represents 9% growth over fiscal 2025 third quarter total revenue.",
     (500 * M, 520 * M)),
])
def test_ordinary_guidance_is_still_read_beside_all_of_that(sentence, expected):
    result = june(f"<p>{sentence}</p>")
    assert isinstance(result, Guidance) and (result.low, result.high) == expected


@pytest.mark.parametrize("heading, sentence", [
    ("Third Quarter 2026 Outlook", "Over the next two quarters, the Company expects revenue of $1.0 billion to $1.05 billion."),
    ("Third Quarter 2026 Outlook", "For H2, the Company expects revenue of $1.0 billion to $1.05 billion."),
    ("Third Quarter 2026 Outlook", "For 2H26, the Company expects revenue of $1.0 billion to $1.05 billion."),
    ("Third Quarter 2026 Outlook", "The Company expects revenue of $1.6 billion to $1.7 billion through December."),
    ("Third Quarter 2026 Outlook", "Long term, the Company expects revenue of $2.0 billion to $2.1 billion."),
    ("Outlook for Q3 and FY26", "We expect revenue of $2.0 billion to $2.05 billion."),
    ("Q3 / FY2026 Outlook", "We expect revenue of $2.0 billion to $2.05 billion."),
    ("2027 Third Quarter Outlook", "We expect revenue of $2.0 billion to $2.05 billion."),
    ("Cloud Segment Outlook", "For the third quarter of 2026, we expect revenue of $500 million to $520 million."),
    ("Analyst Consensus Estimates for the Third Quarter 2026", "Revenue of $500 million to $520 million"),
])
def test_a_heading_does_not_lend_its_quarter_to_a_figure_for_something_else(heading, sentence):
    assert not isinstance(june(f"<p>{heading}</p><p>{sentence}</p>"), Guidance)


ONE_CELL = "<p>Third Quarter 2026 Outlook</p><table><tr><td></td><td>{header}</td></tr><tr><td>{label}</td><td>{cell}</td></tr></table>"


@pytest.mark.parametrize("header, label, cell", [
    ("Q3 2026", "Revenue", "$50 to $60 million over Q2"), ("Q3 2026", "Revenue", "Δ $50 to $60 million"), ("Q3 2026", "Revenue", "+$50 to $60 million"),
    ("Q3 2026", "Revenue", "$50 to $60 million Q/Q"), ("Q3 2026", "Revenue", "$500 - $520 million ex-TAC"),
    ("Q3 2026", "Revenue", "$500 - $520 million (constant currency)"), ("Q3 2026", "Revenue", "$500 - $520 million (withdrawn)"),
    ("Q3 2026", "Revenue", "$500 million through $520 million"), ("Q3 2026", "Revenue", "C$500 - C$520 million"),
    ("Q3 2026 Consensus", "Revenue", "$500 - $520 million"), ("Q3 2026 Prior Outlook", "Revenue", "$500 - $520 million"),
    ("Q3 2026 Previous Guidance", "Revenue", "$500 - $520 million"), ("Q3 2026 Guidance (CAD)", "Revenue", "$500 - $520 million"),
    ("Q3 2026 Guidance", "Cost of revenue", "$300 - $310 million"),
])
def test_a_cell_of_a_table_that_is_not_a_plain_estimate_is_not_read(header, label, cell):
    assert figure(ONE_CELL.format(header="Q3 2026", label="Revenue", cell="$500 - $520 million")) == (500 * M, 520 * M)
    beside = ONE_CELL.format(header="Q3 2026 Guidance</td><td>Q3 2025 Results</td><td>Y/Y Change", label="Revenue", cell="$270 - $290 million</td><td>$252 million</td><td>+11%")
    assert figure(beside) == (270 * M, 290 * M)                # a percent in the next cell is not a sign on the amount
    assert not isinstance(june(ONE_CELL.format(header=header, label=label, cell=cell)), Guidance)


def test_columns_of_a_range_are_read_only_low_before_high_and_a_group_row_names_a_part():
    table = "<p>Third Quarter 2026 Outlook (in millions)</p><table><tr><td></td>{columns}</tr>{group}<tr><td>Revenue</td>{cells}</tr></table>"
    twice = "<td>Low End</td><td>High End</td><td>Low End</td><td>High End</td>"
    assert figure(table.format(columns="<td>Low</td><td>High</td>", group="", cells="<td>$500</td><td>$520</td>")) == (500 * M, 520 * M)
    assert figure(table.format(columns=twice, group="", cells="<td>$500</td><td>$520</td><td>$500</td><td>$520</td>")) == (500 * M, 520 * M)
    assert not isinstance(read(table.format(columns="<td>High</td><td>Low</td>", group="", cells="<td>$520</td><td>$500</td>")), Guidance)
    assert not isinstance(read(table.format(columns="<td>Low</td><td>High</td>", group="<tr><td>Cloud Segment</td></tr>",
                                            cells="<td>$500</td><td>$520</td>")), Guidance)


def test_after_a_fourth_quarter_the_year_of_the_next_quarter_is_the_next_year():
    opening = "<p>Acme Corp Reports Fourth Quarter and Full Year 2026 Results</p><p>Results for the three months ended December 31, 2026.</p>"
    sentence = "<p>For the first quarter of {year}, we expect revenue of $500 million to $520 million.</p>"
    def reads(year):
        return isinstance(read(sentence.format(year=year), 4, opening, period_end="2026-12-31", filed="2027-02-10"), Guidance)
    assert reads(2027) and not reads(2026) and not reads(2028)


def test_an_announcement_that_counts_in_another_currency_is_not_read():
    note = "<p>All amounts are expressed in Canadian dollars unless otherwise noted.</p>"
    body = f"<p>{Q3}we expect revenue of $500 million to $520 million.</p>"
    assert figure(body) == (500 * M, 520 * M) and refusal(note + body) == NOT_FOUND


def test_a_row_of_hundreds_of_amounts_under_a_long_lead_is_refused_quickly():
    row = "<table><tr><td>Revenue</td>" + "<td>$1 to $2 million</td>" * 580 + "</tr></table>"
    document = ("<p>" + "We expect the third quarter outlook to be guided " * 240 + "</p>" + row) * 300
    started = time.monotonic()
    assert not isinstance(read_guidance(document, 2, "2026-06-30", "2026-07-30"), Guidance)
    assert time.monotonic() - started < 5


# ---------- the third independent review ----------

def table(heading: str, *rows: list[str]) -> str:
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<p>{heading}</p><table>{body}</table>"


@pytest.mark.parametrize("heading", ["Third Quarter 2026 Outlook", "Q3 2026 Guidance", "Third Quarter 2026"])
@pytest.mark.parametrize("columns, cells", [
    (["Q3 2025 Actual", "Outlook"], ["$450", "$500 - $520"]), (["Q2 2026 Actual", "Estimate"], ["$450", "$500 - $520"]),
    (["Actual", "Q3 2026"], ["$450", "$500 - $520"]), (["Last Year", "Guidance"], ["$450", "$500 - $520"]),
    (["Third Quarter 2026 Outlook", "Actual"], ["$500 - $520", "$950"]),
    (["Second Half", "Q3"], ["$950", "$500 - $520"]), (["Q3", "H2"], ["$500 - $520", "$950"]), (["2H26", "Q3 2026"], ["$950", "$500 - $520"]),
    (["Nine Months Ending September 30, 2026", "Q3"], ["$1,400", "$500 - $520"]), (["Year-to-Date", "Q3"], ["$1,400", "$500 - $520"]),
    (["Long-Term", "Q3"], ["$950", "$500 - $520"]), (["Calendar 2026", "Q3"], ["$950", "$500 - $520"]), (["Second Half"], ["$950"]),
    (["Actual"], ["$450"]),
])
def test_a_heading_over_a_table_is_not_one_of_its_columns(heading, columns, cells):
    result = june(table(heading, ["(in millions)", *columns], ["Revenue", *cells]))
    assert not isinstance(result, Guidance) or (result.low, result.high) == (500 * M, 520 * M)


def test_columns_that_name_their_own_periods_are_still_read_under_a_heading():
    beside = table("Third Quarter 2026 Outlook", ["(in millions)", "Q3 2025 Actual", "Q3 2026 Outlook"], ["Revenue", "$450", "$500 - $520"])
    both = table("Third Quarter 2026 Outlook", ["(in millions)", "Q3 2026", "FY 2026"], ["Revenue", "$500 - $520", "$2,000 - $2,100"])
    # a column header broken over two lines, as a line break inside a cell leaves it
    broken = ("<p>Financial Outlook</p><table><tr><td></td><td>Q3 FY26<br>Guidance</td><td>Full Year FY26<br>Guidance</td></tr>"
              "<tr><td>Total revenue</td><td>$500 - $520 million</td><td>$2,000 - $2,100 million</td></tr></table>")
    for document in (beside, both, broken):
        result = june(document)
        assert isinstance(result, Guidance) and (result.low, result.high) == (500 * M, 520 * M), document


@pytest.mark.parametrize("sentence", [
    "We expect revenue in the fourth quarter of $320 million to $330 million and in the third quarter of $300 million to $310 million.",
    "Following a softer third quarter, we expect revenue in the fourth quarter of $320 million to $330 million.",
    "While third quarter results will reflect the outage, we expect revenue for the fourth quarter of $320 million to $330 million.",
    "We expect revenue in Q4 of $320 million to $330 million, after a third quarter of transition.",
    Q3 + "we expect revenue of $500 million up to $520 million.", Q3 + "we expect revenue of $500 million to as much as $520 million.",
    Q3 + "we expect revenue of $500 million to as high as $520 million.", Q3 + "we expect revenue of $500 million, with upside to $520 million.",
    Q3 + "we expect revenue of $500M/$520M.", Q3 + "we expect revenue of $500 million, at best.",
    Q3 + "we expect revenue of $500 million to $520 million, at constant exchange rates.",
    Q3 + "we expect revenue of $500 million to $520 million (in constant currency).",
    Q3 + "we expect revenue of $500 million to $520 million, net of TAC.",
    Q3 + "we expect revenue of $500 million to $520 million, adjusted for the divestiture.",
    Q3 + "we expect revenue of $500 million to $520 million, normalized for the extra week.",
])
def test_the_quarter_beside_the_figure_and_the_words_after_it_are_checked(sentence):
    assert not isinstance(june(f"<p>{sentence}</p>"), Guidance)
    plain = june("<p>We expect revenue in the third quarter of $500 million to $520 million.</p>")
    assert isinstance(plain, Guidance) and (plain.low, plain.high) == (500 * M, 520 * M)


def test_a_footnote_mark_is_not_a_digit_of_the_amount():
    sentence = june(f"<p>{Q3}we expect revenue of $1.5<sup>1</sup> billion to $1.6<sup>(2)</sup> billion.</p>")
    assert isinstance(sentence, Guidance) and (sentence.low, sentence.high) == (1.5e9, 1.6e9)
    row = june(table("Third Quarter 2026 Outlook", ["(in millions)", "Low", "High"], ["Revenue<sup>1</sup>", "$1,550<sup>1</sup>", "$1,600<sup>2</sup>"]))
    assert isinstance(row, Guidance) and (row.low, row.high) == (1550 * M, 1600 * M)
    assert "Acme" in lines_of("<p>Acme<sup>TM</sup> Corp grew 1<sup>st</sup> in class, a much longer <sup>superscript text</sup> stays.</p>")[0]
    assert "superscript text" in lines_of("<p>a much longer <sup>superscript text</sup> stays</p>")[0]


# ---------- the fourth independent review ----------

def test_a_low_and_a_high_that_a_line_break_left_unpaired_are_not_read_as_one_figure():
    header = ["", "Q3 2025<br>Actual", "Q3 2026<br>Low", "Q3 2026<br>High"]
    for cells in (["$450", "$500", "$520"], ["$836.7", "$800", "$840"]):
        assert not isinstance(june(table("Outlook", header, ["Revenue (in millions)", *cells])), Guidance)


@pytest.mark.parametrize("column, cell", [
    ("Remainder of 2026", "$950"), ("6M 2026", "$950"), ("Quarter-to-Date (July)", "$320 - $340"), ("TTM", "$2,000"),
    ("Annualized Run-Rate", "$2,000"), ("Next Two Quarters", "$950"),
])
def test_a_single_column_for_another_span_is_not_the_quarter_of_the_heading(column, cell):
    assert not isinstance(june(table("Third Quarter 2026 Outlook", ["(in millions)", column], ["Revenue", cell])), Guidance)


@pytest.mark.parametrize("sentence", [
    "We expect revenue of $320 million to $330 million for the three months ending December 31, 2026.",
    "We expect revenue of $320 million to $330 million for the quarter ending December 31, 2026.",
    Q3 + "we expect revenue of $900 million, or as much as $1,000 million.", Q3 + "we expect revenue of $500 million, and potentially up to $520 million.",
    Q3 + "we expect revenue of $500 million, possibly $520 million.", Q3 + "we expect revenue of $500 million plus.",
    Q3 + "we expect revenue of $500 million and up.", Q3 + "we expect revenue of $500 million to $520 million, ex FX.",
    Q3 + "we expect revenue of $500 million to $520 million organically.", Q3 + "we expect revenue of $500 million to $520 million, in local currency.",
    Q3 + "we expect revenue of $500 million to $520 million, non-GAAP.",
    Q3 + "we expect revenue of $500 million to $520 million, pro forma for the acquisition.",
])
def test_a_period_or_a_qualifier_after_the_amount_is_checked(sentence):
    assert not isinstance(june(f"<p>{sentence}</p>"), Guidance)


def test_what_the_fourth_review_closed_did_not_close_ordinary_guidance():
    for sentence in ("We expect revenue of $500 million to $520 million for the three months ending September 30, 2026.",
                     Q3 + "we expect revenue of $500 million to $520 million, non-GAAP operating margin of 20% and adjusted EPS of $1.10.",
                     Q3 + "we expect revenue of $1.5<span style='vertical-align:super;font-size:6pt'>1</span> billion to $1.6 billion."):
        result = june(f"<p>{sentence}</p>")
        assert isinstance(result, Guidance) and result.high / result.low == pytest.approx(520 / 500, abs=0.03), sentence
    styled = june(f"<p>{Q3}we expect <span style='font-weight:bold'>revenue</span> of <span>$500 million</span> to $520 million.</p>")
    assert (styled.low, styled.high) == (500 * M, 520 * M)


def test_a_long_row_of_long_numbers_is_read_in_time():
    row = "<tr><td>Revenue</td>" + "<td>$999999999999999999999-$999999999999999999999</td>" * 59 + "</tr>"
    document = OPENING + "<table>" + row * 2400 + "</table>"
    assert len(document) < reader.MAX_DOCUMENT_CHARS
    started = time.monotonic()
    assert not isinstance(read_guidance(document, 2, "2026-06-30", "2026-07-30"), Guidance)
    assert time.monotonic() - started < 10


# ---------- the fifth independent review ----------

@pytest.mark.parametrize("ending", [
    "the three months ending Dec. 31, 2026", "the quarter ending Dec. 31, 2026", "the quarter ending Mar. 31, 2027",
    "the quarter ending December 31st, 2026", "the three months ending December 31", "the next quarter ending December 31, 2026",
    "the coming quarter ending December 31, 2026", "our upcoming fiscal quarter ending December 31, 2026",
])
def test_a_period_named_after_the_amount_must_be_the_next_quarter(ending):
    assert not isinstance(june(f"<p>We expect revenue of $320 million to $330 million for {ending}.</p>"), Guidance)


@pytest.mark.parametrize("ending", [
    "the three months ending Sept. 30, 2026", "the quarter ending September 30", "the next quarter ending September 30th, 2026",
])
def test_the_next_quarter_named_after_the_amount_is_read(ending):
    result = june(f"<p>We expect revenue of $500 million to $520 million for {ending}.</p>")
    assert isinstance(result, Guidance) and (result.low, result.high) == (500 * M, 520 * M)


@pytest.mark.parametrize("row", [
    "<tr><td>Revenue</td>" + ("<td>" + " ".join(f"${k}" for k in range(20)) + "</td>") * 59 + "</tr>",
    "<tr><td>Revenue</td><td>" + "$1 " * 4000 + "</td></tr>",
    "<tr><td>Revenue</td></tr><tr><td>" + "$1 " * 4000 + "</td></tr>",
])
def test_rows_of_thousands_of_amounts_are_refused_in_time(row):
    document = OPENING + "<table>" + row * ((7_900_000 - len(OPENING)) // len(row)) + "</table>"
    started = time.monotonic()
    assert not isinstance(read_guidance(document, 2, "2026-06-30", "2026-07-30"), Guidance)
    assert time.monotonic() - started < 10
