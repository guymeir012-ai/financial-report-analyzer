"""The reader of a results announcement: pure functions over untrusted HTML."""
import time
from datetime import date

import pytest

from backend import announcement_reader as reader
from backend.announcement_reader import Reading, Refusal, read_announcement, tables_of

TITLE = "<p>CONDENSED CONSOLIDATED STATEMENTS OF INCOME</p><p>(In millions, except per share data)</p>"
THREE, NINE = "Three Months Ended", "Nine Months Ended"
NOW, AGO = "October 25, 2026", "October 26, 2025"
HEADER = [[("", 1), (THREE, 2), (NINE, 2)], [("", 1), (NOW, 1), (AGO, 1), (NOW, 1), (AGO, 1)]]
BODY = [
    ("Revenue", ["115,844", "57,006", "293,681", "147,811"]),
    ("Cost of revenue", ["30,000", "15,157", "74,538", "45,441"]),
    ("Operating income", ["77,520", "36,010", "194,790", "86,088"]),
    ("Net income", ["65,287", "31,910", "183,297", "77,107"]),
]


def table(header, body) -> str:
    rows = ["<tr>" + "".join(f'<td colspan="{span}">{text}</td>' for text, span in row) + "</tr>" for row in header]
    rows += ["<tr><td>" + label + "</td>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"
             for label, cells in body]
    return "<table>" + "".join(rows) + "</table>"


def document(header=HEADER, body=BODY, title=TITLE) -> str:
    return f"<html><body>{title}{table(header, body)}</body></html>"


def millions(reading: Reading, side: str = "current") -> tuple:
    values = getattr(reading, side)
    return tuple(None if values[key] is None else values[key] / 1e6 for key in reader.LINE_KEYS)


def reason(result) -> str:
    assert isinstance(result, Refusal), result
    return result.reason


# ---------- what is read ----------

def test_reads_the_quarter_and_the_same_quarter_a_year_earlier():
    reading = read_announcement(document())
    assert isinstance(reading, Reading)
    assert (reading.quarter_end, reading.year_ago_end, reading.scale) == (date(2026, 10, 25), date(2025, 10, 26), 1e6)
    assert millions(reading) == (115_844, 77_520, 65_287)
    assert millions(reading, "year_ago") == (57_006, 36_010, 31_910)
    assert reading.year_to_date.months == 9
    assert reading.year_to_date.values == {"revenue": 293_681e6, "operating_income": 194_790e6, "net_income": 183_297e6}


def test_a_column_is_known_by_its_header_never_by_its_position():
    """The older period on the left, and the year to date before the quarter: the same answer."""
    header = [[("", 1), (NINE, 2), (THREE, 2)], [("", 1), (AGO, 1), (NOW, 1), (AGO, 1), (NOW, 1)]]
    body = [(label, [cells[3], cells[2], cells[1], cells[0]]) for label, cells in BODY]
    reading = read_announcement(document(header, body))
    assert millions(reading) == (115_844, 77_520, 65_287) and millions(reading, "year_ago") == (57_006, 36_010, 31_910)
    assert reading.year_to_date.values["revenue"] == 293_681e6


def test_a_table_with_the_quarter_only_has_no_year_to_date():
    header = [[("", 1), (THREE, 2)], [("", 1), (NOW, 1), (AGO, 1)]]
    reading = read_announcement(document(header, [(label, cells[:2]) for label, cells in BODY]))
    assert millions(reading) == (115_844, 77_520, 65_287) and reading.year_to_date is None


def test_dollar_signs_parentheses_dashes_and_percentages():
    header = [[("", 1), (THREE, 6)], [("", 1), (NOW, 3), (AGO, 3)]]
    rows = ("<tr><td>Total revenues</td><td>$</td><td>1,000.5</td><td></td><td>$</td><td>900</td><td></td></tr>"
            "<tr><td>Gross margin</td><td></td><td>40</td><td>%</td><td></td><td>35</td><td>%</td></tr>"
            "<tr><td>Loss from operations</td><td>$ (</td><td>50</td><td>)</td><td></td><td>(75)</td><td></td></tr>"
            "<tr><td>Net loss (1)</td><td>$</td><td>(60)</td><td></td><td>$</td><td>(80)</td><td></td></tr>")
    head = "".join("<tr>" + "".join(f'<td colspan="{s}">{t}</td>' for t, s in row) + "</tr>" for row in header)
    reading = read_announcement(f"{TITLE}<table>{head}{rows}</table>")
    assert millions(reading) == (1000.5, -50, -60) and millions(reading, "year_ago") == (900, -75, -80)


@pytest.mark.parametrize("text,scale", [
    ("(In thousands, except per share data)", 1e3), ("in millions", 1e6), ("(Millions of dollars)", 1e6),
    ("Dollars in billions", 1e9), ("(in thousands)", 1e3),
])
def test_the_scale_is_the_one_stated(text, scale):
    body = [(label, [c.replace(",", ".") for c in cells]) for label, cells in BODY]       # 115.844, 57.006, ...
    reading = read_announcement(document(body=body, title=f"<p>CONSOLIDATED STATEMENTS OF OPERATIONS</p><p>{text}</p>"))
    assert reading.scale == scale and reading.current["revenue"] == pytest.approx(115.844 * scale)


def test_the_scale_may_sit_in_the_first_rows_of_the_table_itself():
    header = [[("(in thousands)", 5)], *HEADER]
    reading = read_announcement(document(header, title="<p>CONSOLIDATED STATEMENTS OF OPERATIONS</p>"))
    assert reading.scale == 1e3


@pytest.mark.parametrize("revenue,operating,net", [
    ("Total revenues", "Income from operations", "Net income (loss)"),
    ("Net sales", "Operating income (loss)", "Net earnings"),
    ("Total net revenue", "Operating profit", "Consolidated net income"),
    ("Revenues:", "Operating income (2)", "Net income *"),
    ("Sales and other operating revenue", "Total operating income", "NET INCOME"),
])
def test_line_names_companies_really_use(revenue, operating, net):
    body = [(revenue, BODY[0][1]), ("Cost of sales", BODY[1][1]), (operating, BODY[2][1]), (net, BODY[3][1])]
    assert millions(read_announcement(document(body=body))) == (115_844, 77_520, 65_287)


def test_a_missing_operating_line_is_left_out_not_guessed():
    reading = read_announcement(document(body=[BODY[0], BODY[3]]))
    assert millions(reading) == (115_844, None, 65_287) and millions(reading, "year_ago") == (57_006, None, 31_910)


@pytest.mark.parametrize("now,ago,ends", [
    ("10/25/2026", "10/26/2025", (date(2026, 10, 25), date(2025, 10, 26))),
    ("Oct. 25, 2026", "Oct. 26, 2025", (date(2026, 10, 25), date(2025, 10, 26))),
    ("January 3, 2027", "December 28, 2025", (date(2027, 1, 3), date(2025, 12, 28))),     # a 53-week year
])
def test_dates_as_written_in_headers(now, ago, ends):
    header = [[("", 1), (THREE, 2), (NINE, 2)], [("", 1), (now, 1), (ago, 1), (now, 1), (ago, 1)]]
    reading = read_announcement(document(header))
    assert (reading.quarter_end, reading.year_ago_end) == ends


def test_month_and_year_on_separate_header_rows():
    header = [[("", 1), (THREE, 2), (NINE, 2)], [("", 1), ("October 25,", 1), ("October 26,", 1), ("October 25,", 1), ("October 26,", 1)],
              [("", 1), ("2026", 1), ("2025", 1), ("2026", 1), ("2025", 1)]]
    reading = read_announcement(document(header))
    assert (reading.quarter_end, reading.year_ago_end) == (date(2026, 10, 25), date(2025, 10, 26))


@pytest.mark.parametrize("quarter,longer,months", [
    ("Thirteen Weeks Ended", "39 Weeks Ended", 9), ("Quarter Ended", "Year Ended", 12),
    ("13 Weeks Ended", "26 Weeks Ended", 6), ("3 Months Ended", "Twelve Months Ended", 12),
])
def test_period_lengths_in_weeks_quarters_and_years(quarter, longer, months):
    header = [[("", 1), (quarter, 2), (longer, 2)], HEADER[1]]
    reading = read_announcement(document(header))
    assert millions(reading) == (115_844, 77_520, 65_287) and reading.year_to_date.months == months


def test_a_length_row_built_a_few_grid_columns_off_is_fitted_as_a_whole():
    header = [[("", 1), (THREE, 2), (NINE, 2)], [("", 4), (NOW, 1), (AGO, 1), (NOW, 1), (AGO, 1)]]
    rows = "".join(f'<tr><td colspan="4">{label}</td>' + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"
                   for label, cells in BODY)
    head = "".join("<tr>" + "".join(f'<td colspan="{s}">{t}</td>' for t, s in row) + "</tr>" for row in header)
    assert millions(read_announcement(f"{TITLE}<table>{head}{rows}</table>")) == (115_844, 77_520, 65_287)


def test_the_titled_fuller_statement_wins_over_another_table_with_the_same_lines():
    other = table([[("", 1), (THREE, 2)], [("", 1), (NOW, 1), (AGO, 1)]],
                  [("Revenue", ["1", "2"]), ("Net income", ["3", "4"])])
    html = f"<p>Highlights (in millions)</p>{other}{TITLE}{table(HEADER, BODY)}"
    assert millions(read_announcement(html)) == (115_844, 77_520, 65_287)


def test_inline_markup_and_attributes_change_nothing():
    plain = read_announcement(document())
    body = [(f"<span style='x'><b>{label}</b></span>", [f"<font color=red>{c}</font>" for c in cells]) for label, cells in BODY]
    assert read_announcement(document(body=body)) == plain


def test_the_real_nvidia_announcement(nvda_announced):
    reading = read_announcement(nvda_announced["exhibit_html"])
    assert (reading.quarter_end, reading.year_ago_end, reading.scale) == (date(2026, 10, 25), date(2025, 10, 26), 1e6)
    assert millions(reading) == (115_844, 77_520, 65_287) and millions(reading, "year_ago") == (57_006, 36_010, 31_910)
    assert reading.year_to_date.months == 9 and reading.year_to_date.values["revenue"] == 293_681e6


# ---------- what is refused ----------

def test_refuses_without_an_income_statement():
    assert reason(read_announcement("<p>Results were strong.</p>")) == reader.NO_STATEMENT
    assert reason(read_announcement(document(body=BODY[:3]))) == reader.NO_STATEMENT        # no net income line
    assert reason(read_announcement("")) == reader.NO_STATEMENT


def test_refuses_when_the_scale_is_not_stated():
    assert reason(read_announcement(document(title="<p>CONSOLIDATED STATEMENTS OF INCOME</p>"))) == reader.NO_SCALE


@pytest.mark.parametrize("header", [
    [[("", 1), (NOW, 1), (AGO, 1), (NOW, 1), (AGO, 1)]],                                        # dates, no lengths
    [[("", 1), (THREE, 2), (NINE, 2)], [("", 1), ("Q3 FY27", 1), ("Q3 FY26", 1), ("YTD", 1), ("YTD", 1)]],   # no dates
    [[("", 1), ("Three and Nine Months Ended", 4)], HEADER[1]],                                 # two lengths in one cell
    [[("", 1), (THREE, 2), (NINE, 2)], [("", 1), (f"{NOW} and {AGO}", 2), (NOW, 1), (AGO, 1)]],  # two dates in one cell
    [[("", 1), (THREE, 2), (NINE, 2)], [("", 1), ("February 30, 2026", 1), (AGO, 1), (NOW, 1), (AGO, 1)]],  # no such day
])
def test_refuses_when_a_header_does_not_name_one_period(header):
    assert reason(read_announcement(document(header))) in (reader.NO_QUARTER, reader.NO_YEAR_AGO)


def test_refuses_a_length_row_that_does_not_cover_every_column_exactly():
    """A stray cell in the header row once made a reader take the nine months for the quarter."""
    header = [[("", 1), (THREE, 1), (NINE, 3)], HEADER[1]]
    assert reason(read_announcement(document(header))) == reader.NO_YEAR_AGO
    header = [[("7", 1), (THREE, 2), (NINE, 1)], HEADER[1]]
    assert reason(read_announcement(document(header))) == reader.NO_QUARTER


def test_refuses_two_columns_for_the_latest_quarter():
    header = [[("", 1), (THREE, 2), (THREE, 2)], HEADER[1]]             # reported and adjusted, side by side
    assert reason(read_announcement(document(header))) == reader.SEVERAL_LATEST


def test_refuses_quarters_that_are_not_under_the_same_header_cell():
    header = [[("", 1), (THREE, 1), (THREE, 1), (NINE, 2)], HEADER[1]]
    assert reason(read_announcement(document(header))) == reader.DIFFERENT_HEADERS


def test_refuses_a_quarter_that_is_not_smaller_than_the_year_to_date():
    body = [("Revenue", ["293,681", "57,006", "115,844", "147,811"]), *BODY[1:]]
    assert reason(read_announcement(document(body=body))) == reader.NOT_SMALLER


@pytest.mark.parametrize("ago", ["October 27, 2024", "July 26, 2026", "October 25, 2026"])
def test_refuses_without_the_same_quarter_a_year_earlier(ago):
    header = [[("", 1), (THREE, 2), (NINE, 2)], [("", 1), (NOW, 1), (ago, 1), (NOW, 1), (ago, 1)]]
    assert reason(read_announcement(document(header))) in (reader.NO_YEAR_AGO, reader.SEVERAL_LATEST)


@pytest.mark.parametrize("cells", [["—", "57,006", "293,681", "147,811"], ["115,844", "-", "293,681", "147,811"]])
def test_refuses_when_revenue_is_a_dash(cells):
    result = read_announcement(document(body=[("Revenue", cells), *BODY[1:]]))
    assert reason(result) in (reader.MISSING_NUMBER, reader.NOT_SMALLER)


def test_refuses_two_numbers_next_to_the_same_column():
    """A row one grid column off is accepted only when a single number can be meant."""
    head = f'<tr><td></td><td colspan="6">{THREE}</td></tr><tr><td></td><td colspan="3">{NOW}</td><td colspan="3">{AGO}</td></tr>'
    revenue = "<tr><td>Revenue</td><td></td><td>100</td><td></td><td></td><td>90</td><td></td></tr>"
    shifted = "<tr><td>Net income</td><td>10</td><td></td><td></td><td>9</td><td></td><td></td></tr>"
    doubled = "<tr><td>Net income</td><td>10</td><td></td><td>11</td><td>9</td><td></td><td></td></tr>"
    reading = read_announcement(f"{TITLE}<table>{head}{revenue}{shifted}</table>")
    assert millions(reading) == (100, None, 10) and millions(reading, "year_ago") == (90, None, 9)
    assert reason(read_announcement(f"{TITLE}<table>{head}{revenue}{doubled}</table>")) == reader.MISSING_NUMBER


def test_columns_right_next_to_each_other_are_never_mixed_up():
    reading = read_announcement(document())                       # value columns at grid 1, 2, 3, 4
    assert reading.current["net_income"] == 65_287e6 and reading.year_ago["net_income"] == 31_910e6
    body = [BODY[0], ("Net income", ["", "31,910", "183,297", "77,107"])]      # the latest quarter is blank
    assert reason(read_announcement(document(body=body))) == reader.MISSING_NUMBER


def test_refuses_numbers_out_of_any_plausible_range():
    body = [("Revenue", ["99,999,999,999", "57,006", "999,999,999,999", "147,811"]), *BODY[1:]]
    assert reason(read_announcement(document(body=body))) == reader.ODD_NUMBER


# ---------- hostile and broken input ----------

def test_refuses_a_document_that_is_too_large():
    assert reason(read_announcement("a" * (reader.MAX_DOCUMENT_CHARS + 1))) == reader.TOO_LARGE
    assert reason(read_announcement(None)) == reader.TOO_LARGE


def test_scripts_and_styles_are_never_read():
    hidden = table(HEADER, BODY)
    html = f"<script>{TITLE}{hidden}</script><style>{hidden}</style><p>nothing here</p>"
    assert reason(read_announcement(html)) == reader.NO_STATEMENT


def test_only_numbers_and_dates_leave_the_reader():
    evil = '<img src=x onerror=alert(1)>"><script>alert(1)</script>'
    body = [(label + evil, cells) for label, cells in BODY]
    header = [[(evil, 1), (THREE + evil, 2), (NINE, 2)], HEADER[1]]
    result = read_announcement(document(header, body, title=TITLE + evil))
    if isinstance(result, Reading):
        for values in (result.current, result.year_ago, result.year_to_date.values):
            assert set(values) == set(reader.LINE_KEYS)
            assert all(value is None or type(value) is float for value in values.values())
        assert type(result.quarter_end) is date and type(result.year_ago_end) is date and type(result.scale) is float
    else:
        assert result.reason in {getattr(reader, name) for name in dir(reader) if name.isupper()
                                 and isinstance(getattr(reader, name), str)}


@pytest.mark.parametrize("html", [
    "<table>" * 20_000, "</table>" * 20_000, "<table><tr><td>" * 5_000, "<td>" * 50_000, "<tr>" * 50_000,
    "<table><tr>" + "<td colspan='99999999999999999999'>1</td>" * 2_000 + "</tr></table>",
    "<table><tr><td colspan='-5'>x</td><td colspan='abc'>y</td><td colspan='٣'>z</td></tr></table>",
    "<table><tr><td>" + "9" * 100_000 + "</td><td>1</td></tr></table>",
    "<table><tr><td>Revenue</td>" + "<td>(</td>" * 10_000 + "</tr></table>",
    "\x00<ta\x00ble><tr><td>&#xD800;&#99999999999;&bogus;&#x110000;</td></tr>",
    "<![CDATA[<table>]]><!-- <table> --><?php <table> ?><table",
    "<p>" + "January 1, 2026 " * 50_000 + "</p>",
    TITLE + "<table>" + "<tr><td>Revenue</td><td>1</td><td>2</td></tr>" * 5_000 + "</table>",
    "<table><tr><td>" + " " * 500_000 + "Net income</td><td>1</td><td>2</td></tr></table>",
])
def test_broken_and_hostile_documents_are_refused_quickly_without_an_error(html):
    started = time.perf_counter()
    result = read_announcement(html)
    assert isinstance(result, Refusal)
    assert time.perf_counter() - started < 5


def test_thousands_of_tables_with_long_text_between_them_stay_cheap():
    html = (("<p>" + "word " * 2_000 + "</p>" + table(HEADER[:1], BODY[:1])) * 1_500)[:reader.MAX_DOCUMENT_CHARS]
    started = time.perf_counter()
    assert isinstance(read_announcement(html), Refusal)
    assert time.perf_counter() - started < 10
    assert len(tables_of(html)) <= reader.MAX_TABLES


def test_limits_on_tables_rows_and_cells():
    assert len(tables_of("<table></table>" * (reader.MAX_TABLES + 50))) == reader.MAX_TABLES
    rows = tables_of("<table>" + "<tr><td>a</td></tr>" * (reader.MAX_ROWS + 50) + "</table>")[0].rows
    assert len(rows) == reader.MAX_ROWS
    cells = tables_of("<table><tr>" + "<td>a</td>" * (reader.MAX_CELLS + 50) + "</tr></table>")[0].rows[0]
    assert len(cells) == reader.MAX_CELLS
    long_cell = tables_of("<table><tr><td>" + "ab " * 10_000 + "</td></tr></table>")[0].rows[0][0][0]
    assert len(long_cell) == reader.MAX_CELL_CHARS


# ---------- the grid ----------

def test_cells_carry_their_grid_columns_and_the_text_before_the_table():
    html = '<div>Statements  of\n Income</div><div>In millions</div><table><tr><td>a</td><td colspan="3">b<br>c</td><td>d</td></tr></table>'
    (found,) = tables_of(html)
    assert found.rows == ((("a", 0, 0), ("b c", 1, 3), ("d", 4, 4)),)
    assert found.before == "Statements of Income In millions"


def test_the_text_before_a_table_includes_the_tables_before_it_and_is_bounded():
    html = "<p>" + "x" * 5_000 + "</p><table><tr><td>first table</td></tr></table><p>then</p><table></table>"
    first, second = tables_of(html)
    assert len(first.before) == reader.BEFORE_KEPT and first.before == "x" * reader.BEFORE_KEPT
    assert second.before.endswith("first table then")


# ---------- findings of the security review ----------

def test_a_table_with_absurdly_many_columns_or_header_cells_is_skipped_cheaply():
    wide = ("<p>(in millions) statements of income</p><table>"
            + ("<tr>" + "<td>3 months ended January 1, 2026</td>" * 290 + "</tr>") * 10
            + "<tr><td>Revenue</td>" + "<td>5</td>" * 290 + "</tr><tr><td>Net income</td>" + "<td>5</td>" * 290 + "</tr></table>")
    started = time.perf_counter()
    assert reason(read_announcement((wide * 60)[:reader.MAX_DOCUMENT_CHARS])) == reader.NO_STATEMENT
    assert time.perf_counter() - started < 6
    columns = reader.MAX_VALUE_COLUMNS + 1
    body = [("Revenue", ["5"] * columns), ("Net income", ["1"] * columns)]
    header = [[("", 1), (THREE, columns)], [("", 1)] + [(NOW, 1)] * columns]
    assert reason(read_announcement(document(header, body))) == reader.NO_STATEMENT
    crowded = [[("", 1)] + [(THREE, 1)] * (reader.MAX_HEADER_CELLS + 1), HEADER[1]]
    assert reason(read_announcement(document(crowded))) == reader.NO_STATEMENT


@pytest.mark.parametrize("html", ["<" * 3_000_000, "<p>a</p>" * 400_000, "x " * 2_000_000])
def test_text_outside_tables_costs_time_in_proportion_to_its_size(html):
    started = time.perf_counter()
    assert isinstance(read_announcement(html), Refusal)
    assert time.perf_counter() - started < 8


def test_only_plain_digits_are_numbers_and_dates():
    arabic = [("Revenue", ["١١٥٨٤٤", "٥٧٠٠٦", "293,681", "147,811"]), *BODY[1:]]
    assert isinstance(read_announcement(document(body=arabic)), Refusal)
    header = [HEADER[0], [("", 1), ("October ٢٥, 2026", 1), (AGO, 1), (NOW, 1), (AGO, 1)]]
    assert isinstance(read_announcement(document(header)), Refusal)
