"""The reader of full-year revenue guidance, rule by rule, on small documents.

The same reader as the quarter's (test_guidance_reader.py), asked for the figure of a full year. What is new
is which year: the fiscal year the reported quarter belongs to, and the next one after a fourth quarter.
The real announcements are measured in test_year_guidance_corpus.py.
"""
import pytest

from backend import guidance_reader as reader
from backend.guidance_reader import DISAGREE, Guidance, NOT_FOUND, Refusal, TOO_LARGE, read_guidance, read_year_guidance

OPENING = "<p>Acme Corp. Reports Second Quarter 2026 Results</p><p>SAN JOSE, July 30, 2026. Acme today reported results.</p>"
FOURTH = "<p>Acme Corp. Reports Fourth Quarter and Fiscal Year 2026 Results</p><p>SAN JOSE, January 30, 2027. Acme today reported results.</p>"
HIGHLIGHTS = "<p>Customers kept adopting the platform.</p>" * reader.OPENING_LINES
M, B = 1e6, 1e9


def read(body: str, reported: int | None = None, opening: str = OPENING, **when):
    return read_year_guidance(f"<html><body>{opening}{HIGHLIGHTS}{body}</body></html>", reported, **when)


def figure(body: str, reported: int | None = None, **kwargs) -> tuple[float, float]:
    result = read(body, reported, **kwargs)
    assert isinstance(result, Guidance), result
    return result.low, result.high


def refusal(body: str, reported: int | None = None, **kwargs) -> str:
    result = read(body, reported, **kwargs)
    assert isinstance(result, Refusal), result
    return result.reason


# ---------- what is read ----------

def test_a_sentence_that_names_the_full_year():
    result = read("<p>Outlook</p><p>For the full year 2026, the Company expects revenue of $3.5 billion to $3.6 billion.</p>")
    assert (result.low, result.high, result.floor) == (3.5 * B, 3.6 * B, False)
    assert result.quote == "For the full year 2026, the Company expects revenue of $3.5 billion to $3.6 billion."


def test_a_floor_is_marked_as_one():
    # Aehr Test Systems, 15.7.2021: the announcement of a fourth quarter guides the year that follows
    opening = "<p>Aehr Test Systems Reports Fiscal 2021 Fourth Quarter and Full Year Financial Results</p><p>Fremont, CA (July 15, 2021)</p>"
    body = ("<p>Fiscal 2022 Financial Guidance:</p><p>For the fiscal year ending May 31, 2022, Aehr expects full year total revenue "
            "to be greater than $28 million, which would represent growth of approximately 70% year over year.</p>")
    result = read(body, 4, opening=opening, period_end="2021-05-31", filed="2021-07-15")
    assert (result.low, result.high, result.floor) == (28 * M, 28 * M, True)


def test_a_table_with_a_quarter_and_a_year_gives_each_reader_its_own_column():
    table = """<p>Financial Outlook</p><table>
      <tr><td></td><td>Third Quarter 2026</td><td>Full Year 2026</td></tr>
      <tr><td>Revenue</td><td>$880 - $920 million</td><td>$3,500 - $3,600 million</td></tr></table>"""
    assert figure(table) == (3500 * M, 3600 * M)
    quarter = read_guidance(f"<html><body>{OPENING}{HIGHLIGHTS}{table}</body></html>")
    assert (quarter.low, quarter.high) == (880 * M, 920 * M)


def test_a_list_under_a_heading_that_names_the_year():
    body = "<p>Fiscal Year 2026 Guidance</p><ul><li>Revenue in the range of $8.125 billion to $8.215 billion</li><li>Adjusted EBITDA of $2.4 billion</li></ul>"
    assert figure(body) == (8.125 * B, 8.215 * B)


def test_the_same_figure_twice_is_one_figure_and_two_figures_are_none():
    twice = ("<p>Outlook</p><p>For the full year 2026, the Company expects revenue of $3.5 billion to $3.6 billion.</p>"
             "<p>Full Year 2026 Guidance</p><ul><li>Revenue of $3.5 billion to $3.6 billion</li></ul>")
    assert figure(twice) == (3.5 * B, 3.6 * B)
    other = twice.replace("<li>Revenue of $3.5 billion to $3.6 billion</li>", "<li>Revenue of $3.7 billion to $3.8 billion</li>")
    assert refusal(other) == DISAGREE


# ---------- which year ----------

def test_after_a_fourth_quarter_the_year_is_the_next_one():
    body = "<p>Outlook</p><p>For fiscal 2027, the Company expects revenue of $4.0 billion to $4.2 billion.</p>"
    assert figure(body, opening=FOURTH) == (4.0 * B, 4.2 * B)
    assert figure(body, 4, opening=FOURTH) == (4.0 * B, 4.2 * B)
    # the year that has just ended is not an outlook, even when a sentence writes it like one
    ended = "<p>Outlook</p><p>For fiscal 2026, the Company expects revenue of $3.5 billion to $3.6 billion.</p>"
    assert refusal(ended, 4, opening=FOURTH) == NOT_FOUND


def test_a_later_year_beside_the_one_in_progress_is_left_out():
    body = ("<p>Outlook</p><p>For the full year 2026, the Company expects revenue of $6.35 billion to $6.55 billion.</p>"
            "<p>We are introducing fiscal year 2027 revenue guidance of $7.35 billion to $7.75 billion.</p>")
    assert figure(body, 2) == (6.35 * B, 6.55 * B)
    only_later = "<p>Outlook</p><p>We are introducing fiscal year 2027 revenue guidance of $7.35 billion to $7.75 billion.</p>"
    assert refusal(only_later, 2) == NOT_FOUND


@pytest.mark.parametrize("ends, reported, period_end, read_it", [
    ("December 31, 2026", 2, "2026-06-30", True),          # two quarters after the second
    ("December 31, 2026", 3, "2026-09-30", True),
    ("December 31, 2027", 4, "2026-12-31", True),          # after a fourth quarter, the year that follows
    ("December 31, 2027", 2, "2026-06-30", False),         # a year too far
    ("December 31, 2026", 4, "2026-12-31", False),         # the year that has ended
    ("June 30, 2026", 2, "2026-06-30", False),
    ("December 31, 2026", 2, None, False),                 # nothing to check the day against: a doubt
])
def test_a_year_named_by_the_day_it_ends_must_end_when_the_fiscal_year_does(ends, reported, period_end, read_it):
    opening = FOURTH if reported == 4 else OPENING.replace("Second", {2: "Second", 3: "Third"}[reported])
    body = f"<p>Outlook</p><p>For the fiscal year ending {ends}, the Company expects revenue of $3.5 billion to $3.6 billion.</p>"
    result = read(body, reported, opening=opening, period_end=period_end)
    assert isinstance(result, Guidance) == read_it


def test_a_date_that_cannot_be_read_is_a_doubt():
    body = "<p>Outlook</p><p>For the fiscal year ending 12/31, the Company expects revenue of $3.5 billion to $3.6 billion.</p>"
    assert refusal(body, 2, period_end="2026-06-30") == NOT_FOUND


# ---------- what is not read ----------

@pytest.mark.parametrize("body", [
    "<p>Outlook</p><p>For the third quarter of 2026, the Company expects revenue of $880 million to $920 million.</p>",      # a quarter
    "<p>Outlook</p><p>For the full year 2026, the Company expects revenue growth of 12% to 14%.</p>",                        # percent only
    "<p>Outlook</p><p>For the full year 2026, the Company expects Cloud segment revenue of $1.1 billion to $1.3 billion.</p>",
    "<p>Outlook</p><p>For the full year 2026, the Company expects adjusted EBITDA of $800 million to $1.0 billion.</p>",
    "<p>For the full year 2025, revenue was $3.1 billion.</p>",                                                              # the past
    "<p>Outlook</p><p>The Company has withdrawn its full year 2026 revenue guidance of $3.5 billion to $3.6 billion.</p>",
    "<p>Outlook</p><p>For the full year 2026, the Company expects revenue of up to $3.6 billion.</p>",                       # a ceiling
    "<p>Outlook</p><p>For the second half of 2026, the Company expects revenue of $1.8 billion to $1.9 billion.</p>",
    "",
])
def test_nothing_is_read_from(body):
    assert refusal(body) == NOT_FOUND


def test_the_quarter_reader_is_not_changed_by_the_year():
    body = ("<p>Outlook</p><p>For the third quarter of 2026, the Company expects revenue of $880 million to $920 million.</p>"
            "<p>For the full year 2026, the Company expects revenue of $3.5 billion to $3.6 billion.</p>")
    quarter = read_guidance(f"<html><body>{OPENING}{HIGHLIGHTS}{body}</body></html>")
    assert (quarter.low, quarter.high) == (880 * M, 920 * M) and figure(body) == (3.5 * B, 3.6 * B)


@pytest.mark.parametrize("document", [None, 7, b"<p>x</p>", ["<p>x</p>"], "x" * (reader.MAX_DOCUMENT_CHARS + 1)])
def test_a_document_that_is_not_text_or_is_too_large_is_refused(document):
    assert read_year_guidance(document) == Refusal(TOO_LARGE)


def test_a_hostile_document_costs_a_bounded_amount_of_work():
    import time
    hostile = "<p>Outlook</p>" + "<p>For the full year 2026 revenue of $" + "9" * 5000 + " billion</p>" * 50 + "<td>" * 20000
    start = time.perf_counter()
    assert isinstance(read_year_guidance(hostile), Refusal)
    assert time.perf_counter() - start < 5


# ---------- a year that is named, and nothing to hold it against ----------

NO_YEAR = "<p>Acme reports third quarter results</p><p>BENTONVILLE, Nov. 19, 2026. Acme today reported results.</p>"


def test_a_named_year_is_not_read_when_the_announcement_does_not_say_which_year_it_reports():
    # Walmart, 19.11.2026: under "Fiscal year 2027", the figures of the year before that the guidance is counted from
    base = ("<p>Guidance</p><p>Fiscal year 2027</p><p>The Company's fiscal year guidance is based on the following FY26 figures: "
            "Net sales: $706.4 billion, adjusted operating income: $31.0 billion, and adjusted EPS: $2.64.</p>")
    assert refusal(base, opening=NO_YEAR) == NOT_FOUND
    assert refusal(base, 3, opening=NO_YEAR) == NOT_FOUND
    # with the year known, the year before it is another year
    named = OPENING.replace("Second Quarter 2026", "Third Quarter Fiscal 2027")
    assert refusal(base, 3, opening=named) == NOT_FOUND
    # and a sentence that names no year at all is read as it was
    plain = "<p>Outlook</p><p>For the full year, the Company expects revenue of $3.5 billion to $3.6 billion.</p>"
    assert figure(plain, opening=NO_YEAR) == (3.5 * B, 3.6 * B)
    assert refusal(plain.replace("the full year", "the full year 2026"), opening=NO_YEAR) == NOT_FOUND


# ---------- what says which period a figure in a list is for ----------

def test_a_paragraph_is_the_lead_in_of_its_own_list_only():
    lead = ("<p>Business Outlook</p><p>Based on information as of today, November 5, 2026, the Company is issuing the following financial "
            "guidance for the full year 2026.</p><ul><li>Adjusted EBITDA is expected to be $180 million.</li>"
            "<li>Revenue is expected to be approximately $600 million.</li></ul>")
    assert figure(lead, 2) == (600 * M, 600 * M)


def test_an_item_of_another_list_that_speaks_of_the_year_is_not_a_heading():
    # Live Nation, 5.11.2026: results of the quarter in a list, under a list whose item spoke of the full year
    body = ("<ul><li>Arenas outside the U.S. are expected to deliver 75% of owned or operated fan growth at our large venues for the full year, "
            "with attendance now surpassing U.S. amphitheaters</li><li>Onsite spending at our European arenas up double-digits</li></ul>"
            "<p>INTERNATIONAL SPONSORSHIP SURPASSES NORTH AMERICA (3Q26 vs. 3Q25 unless otherwise noted)</p>"
            "<ul><li>Revenue of $506 million, up 14%</li><li>AOI of $350 million, up 12%</li></ul>")
    assert refusal(body, 3, opening=OPENING.replace("Second", "Third")) == NOT_FOUND


def test_a_paragraph_with_other_lines_between_it_and_the_figure_is_not_its_lead_in():
    far = ("<p>Based on information available as of today, the Company is issuing the following financial guidance for the full year.</p>"
           "<p>Segment review</p><p>Results of the quarter by segment follow.</p><ul><li>Revenue of $506 million</li></ul>")
    assert refusal(far, 2) == NOT_FOUND
    near = far.replace("<p>Segment review</p><p>Results of the quarter by segment follow.</p>", "")
    assert figure(near, 2) == (506 * M, 506 * M)


# ---------- a row whose cells do not all stand where the reader takes them ----------

def test_the_figures_of_the_quarter_are_not_the_year_when_the_cell_of_the_year_stands_under_them():
    # CVS Health, 4.11.2026: two columns of the quarter and one of the year, the year's cell written with words before it
    table = ("<p>Three Months Ended</p><p>September 30,</p><p>Year Ending</p><p>December 31,</p><p>In billions, except per share amounts</p>"
             "<table><tr><td>2026</td><td>2025</td></tr></table><p>2026 Projected</p><p>Total revenues</p>"
             "<table><tr><td>$</td><td>108.4</td><td>$</td><td>102.9</td></tr></table><p>At least $420.0</p>"
             "<p>Diluted earnings per share</p>")
    assert refusal(table, 3, opening=OPENING.replace("Second", "Third")) == NOT_FOUND
    # and without that cell too: beside columns of results, which come in pairs, the place of an amount says nothing
    assert refusal(table.replace("<p>At least $420.0</p>", ""), 3, opening=OPENING.replace("Second", "Third")) == NOT_FOUND
    # a column of results beside a column of the year, one amount each, is still not paired by place
    pair = ("<p>Financial Outlook</p><table><tr><td></td><td>Three Months Ended September 30, 2026</td><td>Full Year 2026 Outlook</td></tr>"
            "<tr><td>Revenue</td><td>$880 million</td><td>$3,500 million</td></tr></table>")
    assert refusal(pair, 3, opening=OPENING.replace("Second", "Third")) == NOT_FOUND


# ---------- what a separate reviewer found (26.12.2026): shapes of a press release that gave a wrong figure ----------

Q2 = dict(reported=2, period_end="2026-06-30")
Q4 = dict(reported=4, opening=FOURTH, period_end="2026-12-31")


def table(*rows: tuple[str, ...]) -> str:
    return "<table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows) + "</table>"


def test_the_quarter_reader_does_not_take_a_fiscal_year_figure():
    # "fiscal year revenue" is not "revenue" of the quarter the sentence opens with
    for body in ("<p>Outlook</p><p>With the third quarter underway, we continue to expect fiscal year revenue of $4.0 billion.</p>",
                 "<p>Outlook</p><p>We expect third quarter revenue to be about 25% of fiscal year revenue of $4.0 billion.</p>"):
        result = read_guidance(f"<html><body>{OPENING}{HIGHLIGHTS}{body}</body></html>", 2, period_end="2026-06-30")
        assert isinstance(result, Refusal) and result.reason == NOT_FOUND, body


@pytest.mark.parametrize("body", [
    "<p>Raises Full Year 2026 Outlook</p><ul><li>Revenue of $906 million, up 12% year over year</li></ul>",
    "<p>Raises Full Year 2026 Outlook</p><p>Financial Highlights</p><ul><li>Revenue of $906 million, up 12%</li></ul>",
    "<ul><li>Raising full year 2026 guidance</li><li>Revenue of $906 million, up 12%</li></ul>",
    "<p>Company raises full year guidance</p><p>Highlights</p><ul><li>Revenue of $906 million, up 12%</li></ul>",
    "<p>Acme Announces Strong Results; Raises Full-Year Outlook</p><p>Net sales of $906 million; operating margin of 12%</p>",
    "<p>Raises Full-Year Outlook</p><ul><li>Second quarter highlights:</li><li>Revenue of $906 million, up 12%</li></ul>",
    "<p>Acme today reported results and raised its full year 2026 outlook.</p><ul><li>Revenue of $906 million, up 12%</li></ul>",
])
def test_results_of_the_quarter_under_a_headline_that_raises_the_year(body):
    # a headline announces; a heading stands over what it names
    assert refusal(body, **Q2) == NOT_FOUND


@pytest.mark.parametrize("body", [
    "<p>Provides 2027 Outlook</p><p>Full Year Highlights</p><ul><li>Revenue of $3.5 billion, up 9%</li></ul>",
    "<p>Provides Fiscal 2027 Guidance</p>" + table(("", "Fourth Quarter", "Full Year"), ("Revenue", "$0.9 billion", "$3.5 billion")),
    "<p>Outlook</p><p>For the full year, we expect revenue of $3.7 billion.</p>",
    "<p>Outlook</p><p>The Company expects to report revenue of $3.5 billion for fiscal year 2026.</p>",
])
def test_after_a_fourth_quarter_a_full_year_with_no_year_is_the_one_that_ended(body):
    assert refusal(body, **Q4) == NOT_FOUND


def test_after_a_fourth_quarter_the_year_may_be_named_by_the_heading():
    assert figure("<p>Fiscal 2027 Outlook</p><p>For the full year, we expect revenue of $3.7 billion.</p>", **Q4) == (3.7 * B, 3.7 * B)
    assert figure("<p>Fiscal 2027 Outlook</p>" + table(("", "First Quarter", "Full Year"), ("Revenue", "$0.9 billion", "$3.7 billion")),
                  **Q4) == (3.7 * B, 3.7 * B)


@pytest.mark.parametrize("body", [
    "<p>Outlook</p><p>The Company expects net sales of $4.0 billion to $4.2 billion for fiscal year 2027.</p>",
    "<p>Outlook</p><p>We expect full year revenue of $4.0 billion in fiscal 2027.</p>",
    "<p>Preliminary 2027 Outlook</p><p>For the full year, we expect revenue of $4.0 billion.</p>",
    "<p>Fiscal 2027</p><p>We expect full year revenue of $4.0 billion.</p>",
    "<p>Preliminary Outlook for Next Year</p><p>For the full year, we expect revenue of $4.0 billion.</p>",
    "<p>Outlook</p><p>Looking ahead to next year, we expect full year revenue of $4.0 billion.</p>",
    "<p>2027 Outlook</p>" + table(("", "Full Year"), ("Revenue", "$4.0 billion")),
    "<p>Preliminary 2027 Outlook</p>" + table(("", "Third Quarter", "Full Year"), ("Revenue", "$0.9 billion", "$4.0 billion")),
])
def test_a_later_year_named_after_the_figure_or_by_the_heading(body):
    assert refusal(body, **Q2) == NOT_FOUND


def test_a_year_named_after_the_figure_that_is_this_year():
    assert figure("<p>Outlook</p><p>The Company expects net sales of $3.5 billion to $3.6 billion for fiscal year 2026.</p>",
                  **Q2) == (3.5 * B, 3.6 * B)


@pytest.mark.parametrize("body", [
    "<p>Full Year 2026 Outlook</p><p>Second Half:</p><ul><li>Revenue of $1.8 billion to $1.9 billion</li></ul>",
    "<p>Full Year 2026 Outlook</p><p>Cloud</p><ul><li>Revenue of $1.8 billion to $1.9 billion</li></ul>",
    "<p>Full Year 2026 Outlook</p><p>North America</p><ul><li>Net sales of $1.8 billion to $1.9 billion</li></ul>",
    "<p>Full Year 2026 Outlook</p>" + table(("Aerospace",), ("Net sales", "$1.8 - $1.9 billion")),
    "<p>Full Year 2026 Outlook</p>" + table(("", "Aerospace"), ("Net sales", "$1.8 - $1.9 billion")),
    "<p>Full Year 2026 Outlook</p>" + table(("Aerospace",), ("Operating margin", "12%"), ("Net sales", "$1.8 - $1.9 billion")),
])
def test_a_part_of_the_company_or_of_the_year_under_a_heading_of_the_year(body):
    assert refusal(body, **Q2) == NOT_FOUND


def test_rows_of_other_measures_over_the_revenue_row_are_not_a_part_of_the_company():
    # Duolingo, O'Reilly: a label on its own line with its figures under it
    body = ("<p>Full Year 2026 Guidance</p><p>(in millions)</p><p>Bookings</p><p>$1,296</p><p>Comparable store sales</p><p>5.5% to 6.5%</p>"
            "<p>Revenues</p><p>$1,221</p>")
    assert figure(body, **Q2) == (1221 * M, 1221 * M)


@pytest.mark.parametrize("body", [
    "<p>Full Year 2026 Guidance</p><p>Original guidance:</p><ul><li>Revenue of $3.4 billion to $3.5 billion</li></ul>",
    "<p>Full Year 2026 Guidance</p><p>This compares to the Company's April guidance:</p><ul><li>Revenue of $3.4 billion to $3.5 billion</li></ul>",
    "<p>Outlook</p><p>Our April outlook assumed full year 2026 revenue of $3.4 billion to $3.5 billion.</p>",
    "<p>Outlook</p><p>The acquisition of Beta is expected to add full year 2026 revenue of $300 million.</p>",
    "<p>Outlook</p><p>The Street expects full year 2026 revenue of $3.5 billion.</p>",
    "<p>Outlook</p><p>The divested business had been expected to generate full year 2026 net sales of $300 million.</p>",
    "<p>Outlook</p><p>For the next twelve months, we expect revenue of $900 million.</p>",
    "<p>Annual Targets</p><ul><li>Revenue of $5 billion</li></ul>",
])
def test_guidance_given_before_or_not_of_the_company_or_not_of_a_fiscal_year(body):
    assert refusal(body, **Q2) == NOT_FOUND


def test_a_figure_raised_from_an_earlier_one_is_read_as_the_new_one():
    assert figure("<p>Outlook</p><p>We now expect full year 2026 revenue of $3.6 billion, up from our earlier guidance of $3.5 billion.</p>",
                  **Q2) == (3.6 * B, 3.6 * B)


def test_a_year_end_that_cannot_be_held_against_a_known_quarter_is_not_read():
    body = "<p>Outlook</p><p>For the year ending December 31, 2027, we expect revenue of $3.5 billion.</p>"
    assert refusal(body, None, opening="<p>Acme reports record results</p><p>Nov. 19, 2026</p>", period_end="2026-11-30") == NOT_FOUND


# ---------- which line may say that the figure is of a full year ----------

LEAD_INS = {
    "a nested list under an item that ends with a colon": (
        "<ul><li>Fourth Quarter 2026 Outlook:</li><li>Revenue between $1.19 billion and $1.20 billion.</li>"
        "<li>Full Year 2026 Outlook:</li><li>Revenue between $4.515 billion and $4.525 billion.</li></ul>", (4.515 * B, 4.525 * B)),
    "the opening of the line of the figure": (
        "<p>Financial Outlook: Acme is providing the following guidance.</p>"
        "<ul><li>Full Fiscal Year 2026: Total revenue is expected to be between $5.100 billion and $5.105 billion.</li></ul>", (5.1 * B, 5.105 * B)),
    "a sentence that says a list follows": (
        "<p>Financial Outlook</p><p>Acme provides the following expected financial guidance for the year ending December 31, 2026.</p>"
        "<p>Total revenue in the range of $2.213 billion to $2.218 billion, representing growth of approximately 8%.</p>", (2.213 * B, 2.218 * B)),
    "a paragraph under a heading of an outlook": (
        "<p>Fiscal 2026 Financial Outlook</p><p>The Company updated its full year financial outlook for fiscal 2026. We will provide "
        "additional details during our investor conference call scheduled for this morning.</p><ul><li>Total sales of approximately "
        "$13.75 billion</li></ul>", (13.75 * B, 13.75 * B)),
}


@pytest.mark.parametrize("name", LEAD_INS)
def test_what_leads_in_a_list_of_guidance_for_the_year(name):
    body, expected = LEAD_INS[name]
    assert figure(body, **Q2) == expected


def test_a_table_whose_header_carries_a_note_or_a_date_is_still_read():
    # Autodesk, Northrop Grumman: "(ending January 31, 2027)", "As of 10/20/2026" between the header and the row
    body = "<p>2026 Guidance</p><p>($ in millions, except per share amounts)</p><p>As of 7/20/2026</p><p>Sales</p><p>$43,750</p>"
    assert figure(body, **Q2) == (43750 * M, 43750 * M)


# ---------- the edges of the rules above ----------

@pytest.mark.parametrize("ends, read_it", [
    ("December 31, 2026", True),       # the year the second quarter belongs to
    ("January 31, 2027", True),        # a month off: the day the quarter ended is not always known to the day
    ("February 28, 2027", False),      # two months off: not this year's end
    ("March 31, 2027", False),         # a quarter later
    ("December 31, 2027", False),      # the year after
])
def test_how_far_the_end_of_the_year_may_stand_from_the_reported_quarter(ends, read_it):
    result = read(f"<p>Outlook</p><p>For the fiscal year ending {ends}, we expect revenue of $3.5 billion.</p>", **Q2)
    assert isinstance(result, Guidance) is read_it, result


def test_the_year_right_before_the_label_is_the_period_not_another_measure():
    assert figure("<p>Outlook</p><p>We expect full year total revenue of $3.5 billion.</p>", **Q2) == (3.5 * B, 3.5 * B)
    # but the quarter reader does not take it for "revenue" of the quarter: see the first test of the reviewer's section


def test_a_sentence_that_is_an_item_of_a_list_does_not_lead_in_the_items_after_it():
    body = ("<ul><li>We raised our outlook for the full year 2026 after a strong first half of the year across all regions and "
            "product lines.</li><li>Revenue of $906 million, up 12%</li></ul>")
    assert refusal(body, **Q2) == NOT_FOUND


def test_a_paragraph_between_the_lead_in_and_the_figure_ends_the_list():
    body = ("<p>For the full year 2026, the Company now expects the following:</p><p>Second quarter results were strong.</p>"
            "<p>Revenue of $906 million, up 12%</p>")
    assert refusal(body, **Q2) == NOT_FOUND


# ---------- what the second review found (26.12.2026): a list of words that are not allowed is never whole ----------
# The reader of a full year now reads a line only when every word of it is a word such a line is made of.

RESULTS = "<ul><li>Revenue of $906 million, up 12%</li><li>Operating margin of 20%</li></ul>"
UNKNOWN_HEADLINES = [
    "Acme Affirms Full Year 2026 Outlook", "Acme Confirms Full Year 2026 Guidance", "Acme Revises Full Year 2026 Outlook",
    "Acme Tightens Full Year 2026 Guidance", "Acme Hikes Full Year 2026 Outlook", "Acme Ups Full Year 2026 Guidance",
    "Full Year 2026 Outlook Unchanged", "On Track for Full Year 2026 Guidance", "Full Year 2026 Outlook and Recent Highlights",
]


@pytest.mark.parametrize("headline", UNKNOWN_HEADLINES)
def test_a_headline_of_any_wording_does_not_make_the_results_under_it_guidance(headline):
    assert refusal(f"<p>{headline}</p>{RESULTS}", **Q2) == NOT_FOUND
    assert refusal(f"<p>{headline}</p>" + table(("Revenue", "$906 million"), ("Operating margin", "20%")), **Q2) == NOT_FOUND


@pytest.mark.parametrize("lead_in", [
    "Acme raised its full year 2026 outlook and reported the following highlights:",
    "With our outlook for full year 2026 unchanged, we achieved the following in the period:",
    "Full year 2026 outlook raised; highlights below:",
])
def test_a_sentence_that_goes_on_to_results_does_not_lead_in_guidance(lead_in):
    assert refusal(f"<p>{lead_in}</p>{RESULTS}", **Q2) == NOT_FOUND
    assert refusal(f"<p>{lead_in}</p>" + table(("Revenue", "$906 million"), ("Operating margin", "20%")), **Q2) == NOT_FOUND


def test_after_a_fourth_quarter_a_heading_does_not_reach_a_table_past_a_paragraph():
    results = table(("", "Fourth Quarter", "Full Year"), ("Revenue", "$950 million", "$3,500 million"))
    body = "<p>2027 Outlook</p><p>We enter the year with a strong pipeline and expect demand to stay healthy.</p>" + results
    assert refusal(body, **Q4) == NOT_FOUND
    assert figure("<p>Fiscal 2027 Outlook</p>" + table(("", "Low", "High"), ("Revenue", "$3,700 million", "$3,800 million")), **Q4) == (
        3.7 * B, 3.8 * B)


@pytest.mark.parametrize("between", ["H2 2026", "First Half 2026", "Remainder of 2026", "July 2026", "Cloud", "5G Networks:"])
def test_a_line_of_another_span_or_another_business_between_the_heading_and_the_figure(between):
    assert refusal(f"<p>Full Year 2026 Guidance</p><p>{between}</p><ul><li>Revenue of $1.8 billion</li></ul>", **Q2) == NOT_FOUND


@pytest.mark.parametrize("heading", [
    "Cloud Full Year 2026 Outlook", "Financial Services Full Year 2026 Guidance", "Total Aerospace Full Year 2026 Outlook",
    "5G Networks Full Year 2026 Guidance", "CY 2027 Outlook", "Preliminary Outlook for Next Year",
])
def test_a_heading_with_a_word_the_reader_does_not_know_is_a_doubt_about_all_under_it(heading):
    assert refusal(f"<p>{heading}</p><ul><li>Revenue of $1.8 billion</li></ul>", **Q2) == NOT_FOUND
    assert refusal(f"<p>{heading}</p><p>For the full year 2026, we expect:</p><ul><li>Revenue of $1.8 billion</li></ul>", **Q2) == NOT_FOUND
    assert refusal(f"<p>{heading}</p><p>Full year 2026 revenue is expected to be $1.8 billion.</p>", **Q2) == NOT_FOUND


@pytest.mark.parametrize("header", [
    ("Metric", "Cloud"), ("", "Aerospace"), ("Financial Services", ""), ("", "April Guidance"), ("", "Adjusted"),
    ("", "Six Months Fiscal 2026"), ("", "Q2 Actual", "Outlook"), ("5G Networks",),
])
def test_a_header_with_a_word_the_reader_does_not_know_is_not_a_header_of_guidance(header):
    cells = ("Revenue",) + ("$1,800 million",) * max(1, len(header) - 1)
    assert refusal("<p>Full Year 2026 Guidance</p>" + table(header, cells), **Q2) == NOT_FOUND


def test_a_header_the_reader_knows_is_read():
    assert figure("<p>Full Year 2026 Guidance</p>" + table(("", "Low", "High"), ("Revenue", "$3,500 million", "$3,600 million")),
                  **Q2) == (3.5 * B, 3.6 * B)
    body = "<p>Full Year 2026 Guidance</p>" + table(("(in millions, except per share data)", "GAAP", "Non-GAAP"),
                                                     ("Revenue", "$3,500 - $3,600", "$3,500 - $3,600"))
    assert figure(body, **Q2) == (3.5 * B, 3.6 * B)


def test_a_table_of_non_gaap_figures_only_is_not_the_revenue_the_filings_report():
    body = "<p>Full Year 2026 Non-GAAP Guidance</p>" + table(("Revenue", "$3,520 - $3,620 million"))
    assert refusal(body, **Q2) == NOT_FOUND


def test_two_years_side_by_side_need_a_word_on_which_is_the_outlook():
    years = table(("", "Fiscal 2026", "Fiscal 2025"), ("Revenue", "$1,800 million", "$1,700 million"))
    assert refusal("<p>Outlook</p>" + years, **Q2) == NOT_FOUND
    assert figure("<p>Management is raising its full-year 2026 guidance as follows:</p>" + years, **Q2) == (1.8 * B, 1.8 * B)


def test_a_day_in_the_header_that_is_not_after_the_reported_quarter_is_the_day_of_old_guidance():
    old = table(("", "As of April 30, 2026"), ("Revenue", "$3,400 - $3,500 million"))
    assert refusal("<p>Full Year 2026 Guidance</p>" + old, **Q2) == NOT_FOUND
    new = table(("", "As of July 30, 2026"), ("Revenue", "$3,500 - $3,600 million"))
    assert figure("<p>Full Year 2026 Guidance</p>" + new, **Q2) == (3.5 * B, 3.6 * B)


@pytest.mark.parametrize("sentence", [
    "Cloud is expected to deliver full year 2026 revenue of $1.8 billion.",
    "TSMC forecasts full year 2026 revenue of $90 billion.",
    "Our largest customer expects full year 2026 revenue of $9 billion.",
    "Analysts expect full year 2026 revenue of $3.4 billion.",
    "In April, we expected full year 2026 revenue of $3.4 billion.",
    "Acme had expected full year 2026 revenue of $3.4 billion.",
    "We do not expect to achieve full year 2026 revenue of $3.5 billion.",
    "We no longer expect full year 2026 revenue of $3.5 billion.",
    "We expect remaining full year 2026 revenue of $1.7 billion.",
    "The new plant adds first full year sales of $300 million.",
])
def test_a_sentence_is_read_only_when_it_is_made_of_words_of_the_companys_own_guidance(sentence):
    assert refusal(f"<p>Outlook</p><p>{sentence}</p>", **Q2) == NOT_FOUND


@pytest.mark.parametrize("sentence, low, high", [
    ("For the full year 2026, Acme expects revenue of $3.5 billion to $3.6 billion.", 3.5, 3.6),
    ("Acme now expects full year 2026 revenue of approximately $3.5 billion.", 3.5, 3.5),
    ("The Company is raising its full year 2026 revenue guidance to a range of $3.5 billion to $3.6 billion.", 3.5, 3.6),
    ("Management currently anticipates full year 2026 revenue of between $3.5 billion and $3.6 billion.", 3.5, 3.6),
    ("Full year 2026 revenue is expected to be $3.5 billion, compared to $3.2 billion in 2025.", 3.5, 3.5),
    ("We expect full year 2026 revenue of $3.5 billion, representing growth of 9%.", 3.5, 3.5),
])
def test_the_ways_a_company_gives_its_own_figure_for_the_year(sentence, low, high):
    assert figure(f"<p>Outlook</p><p>{sentence}</p>", **Q2) == (low * B, high * B)


@pytest.mark.parametrize("tail", [
    ", which we expect to reach in 2028", " within three years", " by fiscal 2028", " in the period", " of the segment",
])
def test_what_follows_the_figure_may_only_describe_it(tail):
    assert refusal(f"<p>Outlook</p><p>For the full year 2026, we expect revenue of $3.5 billion{tail}.</p>", **Q2) == NOT_FOUND


def test_the_name_of_the_company_is_taken_from_its_headline_and_from_where_its_share_is_listed():
    sentence = "<p>Outlook</p><p>Initech expects full year 2026 revenue of $3.5 billion.</p>"
    assert refusal(sentence, **Q2) == NOT_FOUND            # the announcement is Acme's
    listed = ("<p>Second Quarter 2026 Results</p><p>AUSTIN, July 30, 2026 - Initech Holdings, Inc. (NYSE: INTC) today reported "
              "results for its second quarter of 2026.</p>")
    assert figure(sentence, reported=2, period_end="2026-06-30", opening=listed) == (3.5 * B, 3.5 * B)
    upper = "<p>INITECH REPORTS SECOND QUARTER 2026 RESULTS</p><p>AUSTIN, July 30, 2026. Results follow.</p>"
    assert figure(sentence, reported=2, period_end="2026-06-30", opening=upper) == (3.5 * B, 3.5 * B)


def test_a_label_on_the_line_of_the_figure_is_a_heading_or_ends_with_a_colon():
    assert refusal("<p>Raising Full Year 2026 Guidance. Revenue of $906 million. EPS of $1.20.</p>", **Q2) == NOT_FOUND
    assert refusal("<p>Full Year 2026 Outlook. Revenue of $906 million in the period. EPS of $1.20.</p>", **Q2) == NOT_FOUND


def test_with_no_quarter_known_a_full_year_may_be_the_year_that_ended():
    body = "<p>Full Year Outlook</p><ul><li>Revenue of $3.5 billion</li></ul>"
    assert refusal(body, opening="<p>Acme reports record results</p><p>Nov. 19, 2026</p>") == NOT_FOUND


def test_a_figure_of_a_table_is_told_from_a_header_that_opens_with_a_number():
    body = ("<p>For the fourth quarter and full year 2026, the Company expects:</p>"
            + table(("As of October 29, 2026", "Q4 2026 Guidance", "2026 Guidance"), ("", "Low-end", "High-end", "Low-end", "High-end"),
                    ("Billings", "+4%", "+6%", "+3%", "+5%"), ("Revenue", "$133M", "$136M", "$500M", "$503M")))
    assert figure(body, reported=3, period_end="2026-09-30",
                  opening=OPENING.replace("Second", "Third").replace("July 30", "October 29")) == (500 * M, 503 * M)


# ---------- what the third review found (26.12.2026): whose figure it is, and of which column ----------

def test_a_year_named_after_the_figure_for_another_measure_does_not_make_the_figure_the_years():
    quarter = "<p>Third Quarter 2026 Outlook</p>"
    assert refusal(quarter + "<p>We expect revenue of $900 million and full year EPS of $3.00.</p>", **Q2) == NOT_FOUND
    assert refusal(quarter + "<p>We expect revenue of $880 million to $920 million, up 12% on an annual basis.</p>", **Q2) == NOT_FOUND
    assert refusal("<p>Outlook</p><p>Turning to the third quarter, demand is strong. We expect revenue of $900 million and "
                   "full year EPS of $3.00.</p>", **Q2) == NOT_FOUND


@pytest.mark.parametrize("tail", [
    " in fiscal 2026 from this contract", " in fiscal 2026 from Beta", " for the full year from Cloud", " in full year 2026 in Europe",
    " in fiscal 2026's second half", " for fiscal 2026 for Zylora", " for fiscal 2026 excluding Beta", " for fiscal 2026 on a non-GAAP basis",
    " for fiscal 2026 above our plan",
])
def test_what_follows_the_year_after_the_figure_may_only_describe_the_figure(tail):
    assert refusal(f"<p>Outlook</p><p>We expect revenue of $700 million{tail}.</p>", **Q2) == NOT_FOUND


def test_the_year_may_stand_after_the_figure():
    assert figure("<p>Outlook</p><p>We expect revenue of $3.5 billion for fiscal year 2026.</p>", **Q2) == (3.5 * B, 3.5 * B)
    assert figure("<p>Outlook</p><p>We expect revenue of $3.5 billion in fiscal 2026.</p>", **Q2) == (3.5 * B, 3.5 * B)


@pytest.mark.parametrize("basis", [" with Globex", ", adjusted to exclude Beta", ", non-GAAP basis"])
def test_a_partner_or_a_basis_after_the_figure_is_not_the_revenue_the_filings_report(basis):
    assert refusal(f"<p>Outlook</p><p>We expect full year 2026 revenue of $3.3 billion{basis}.</p>", **Q2) == NOT_FOUND


@pytest.mark.parametrize("over", ["Cloud", "Cloud:", "Zylora joint venture"])
def test_a_short_line_the_reader_does_not_know_over_the_sentence_says_whose_figure_it_is(over):
    assert refusal(f"<p>{over}</p><p>For the full year 2026, we expect revenue of $700 million.</p>", **Q2) == NOT_FOUND
    assert refusal(f"<p>{over}</p><p>Bookings grew in the quarter, with more large orders.</p>"
                   "<p>We expect full year 2026 revenue of $700 million.</p>", **Q2) == NOT_FOUND
    assert refusal(f"<p>{over}</p><ul><li>Full year 2026 revenue is expected to be $700 million</li></ul>", **Q2) == NOT_FOUND


def test_a_line_of_the_opening_or_a_known_heading_over_the_sentence_does_not_stop_the_reading():
    sentence = "<p>We expect full year 2026 revenue of $3.5 billion.</p>"
    for over in ("Business Outlook", "Third Quarter 2026 Overview", "FOR IMMEDIATE RELEASE"):
        assert figure(f"<p>{over}</p>{sentence}", **Q2) == (3.5 * B, 3.5 * B)


@pytest.mark.parametrize("sentence", [
    "This is expected to result in full year 2026 net sales of $200 million.",
    "It expects full year 2026 revenue of $200 million.",
    "We are raising our full year 2026 revenue guidance of $3.5 billion, reflecting the strong first half.",
])
def test_a_sentence_that_points_back_or_gives_the_figure_it_is_raised_from_is_not_read(sentence):
    assert refusal(f"<p>Outlook</p><p>We launched Zylora in June. {sentence}</p>", **Q2) == NOT_FOUND


def test_guidance_that_is_raised_to_a_figure_is_read():
    assert figure("<p>Outlook</p><p>We are raising our full year 2026 revenue guidance to $3.7 billion.</p>", **Q2) == (3.7 * B, 3.7 * B)


@pytest.mark.parametrize("label", [
    "Full Year 2026 Guidance Raised", "Full-Year 2026 Outlook Reaffirmed", "Increased Fiscal 2026 Outlook", "Raising Full Year 2026 Guidance:",
])
def test_a_line_that_only_says_the_guidance_changed_does_not_make_single_figures_under_it_guidance(label):
    assert refusal(f"<p>{label}</p>{RESULTS}", **Q2) == NOT_FOUND


def test_a_line_that_says_the_guidance_changed_leads_in_a_range():
    body = "<p>Updated Fiscal Year 2026 Guidance:</p><ul><li>Net Sales: $3.4 billion to $3.6 billion</li><li>Adjusted EPS: $4.84 to $5.16</li></ul>"
    assert figure(body, **Q2) == (3.4 * B, 3.6 * B)


def test_the_figure_of_last_year_is_not_taken_when_the_cell_of_this_year_is_a_rate_or_empty():
    for row in (("Revenue", "5% - 7%", "$3,100 million"), ("Revenue", "", "$3,100 million")):
        body = "<p>Fiscal 2026 Outlook</p>" + table(("", "Full Year 2026", "Full Year 2025"), row)
        assert refusal(body, **Q2) == NOT_FOUND


def test_a_row_of_bare_years_is_a_header_and_its_years_count():
    after_q4 = dict(reported=4, period_end="2026-12-31", opening=FOURTH)
    assert refusal("<p>Fiscal 2027 Outlook</p>" + table(("(in millions)", "2027", "2026"), ("Net sales", "5% - 7%", "$3,500")), **after_q4) == NOT_FOUND
    assert refusal("<p>Fiscal 2027 Outlook</p>" + table(("(in millions)", "2026", "Growth"), ("Net sales", "$3,500", "5% - 7%")), **after_q4) == NOT_FOUND


@pytest.mark.parametrize("lead", [
    "Cloud Full Year 2026 Outlook:", "The following table sets forth our full year 2026 guidance for Zylora:",
    "Globex provided the following guidance for the full year 2026:", "The following is the full year 2026 guidance that we gave in April:",
    "Cloud guidance is shown in the table.",
])
def test_a_line_that_leads_a_table_in_must_be_one_the_reader_knows(lead):
    assert refusal(f"<p>{lead}</p>" + table(("", "Full Year 2026 Outlook"), ("Revenue", "$1,800 - $1,900 million")), **Q2) == NOT_FOUND


def test_a_name_over_a_header_that_opens_with_a_number_is_not_a_row_of_the_table():
    body = "<p>Cloud</p><p>2026 Outlook</p>" + table(("Revenue", "$1,800 - $1,900 million"))
    assert refusal(body, **Q2) == NOT_FOUND
    assert refusal(table(("", "US"), ("Full Year 2026 Outlook", ""), ("Revenue", "$1,800 - $1,900 million")), **Q2) == NOT_FOUND


def test_a_part_of_the_name_alone_is_a_part_of_the_company():
    opening = OPENING.replace("Acme Corp.", "Acme International")
    assert refusal("<p>Outlook</p><p>International is expected to report full year 2026 revenue of $700 million.</p>", opening=opening, **Q2) == NOT_FOUND
    assert refusal("<p>International Full Year 2026 Outlook:</p><ul><li>Revenue of $700 million to $720 million</li></ul>", opening=opening, **Q2) == NOT_FOUND
    assert figure("<p>Outlook</p><p>Acme International expects full year 2026 revenue of $3.5 billion.</p>", opening=opening, **Q2) == (3.5 * B, 3.5 * B)


def test_the_first_share_the_announcement_names_is_the_companys_own_or_no_name_is_taken():
    opening = ('<p>Acme Second Quarter 2026 Results</p><p>SAN JOSE, July 30, 2026. Acme Corp. ("Acme" or the "Company") (NYSE: ACME) today '
               "reported results.</p><p>In June we extended our supply agreement with Globex Inc. (NASDAQ: GLX).</p>")
    assert refusal("<p>Outlook</p><p>Globex expects full year 2026 revenue of $70 million.</p>", opening=opening, **Q2) == NOT_FOUND


def test_guidance_dated_before_the_reported_quarter_ended_is_old():
    assert refusal("<p>Outlook</p><p>As of April 30, 2026, the Company expects full year 2026 revenue of $3.4 billion.</p>", **Q2) == NOT_FOUND
    assert refusal("<p>Guidance as of April 30, 2026</p><p>We expect full year 2026 revenue of $3.4 billion.</p>", **Q2) == NOT_FOUND


def test_half_a_range_is_not_read_as_the_whole():
    body = "<p>Full Year 2026 Guidance</p>" + table(("(in millions)", "Low", "High"), ("Revenue", "$3,500", "3,600"))
    result = read(body, **Q2)
    assert isinstance(result, Refusal) or (result.low, result.high) == (3500 * M, 3600 * M)


def test_an_item_of_a_list_that_names_a_part_stops_the_items_under_it():
    body = "<p>Full Year 2026 Guidance</p><p>• Cloud</p><p>• Revenue of $1.8 billion to $1.9 billion</p>"
    assert refusal(body, **Q2) == NOT_FOUND


def test_a_long_document_is_read_in_the_time_the_quarters_reader_took_before():
    import time
    opening = "".join(f"<p>{' '.join(['Alpha Beta Gamma Delta Epsilon Zeta Eta Theta'] * 6)}</p>" for _ in range(39))
    body = "".join(f"<p>We expect full year 2026 revenue of ${3000 + k} million.</p>" for k in range(2900))
    started = time.perf_counter()
    read_guidance(f"<html><body>{opening}{body}</body></html>", 2, period_end="2026-06-30")
    read_year_guidance(f"<html><body>{opening}{body}</body></html>", 2, period_end="2026-06-30")
    assert time.perf_counter() - started < 5                # it took 33 seconds when the name was looked up for every figure
