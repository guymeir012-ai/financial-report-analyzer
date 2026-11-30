"""Read the income statement inside a results announcement (the HTML of an 8-K exhibit).

Pure functions over the text of the document. The document is untrusted: it is parsed with the
standard library only, nothing of it is ever rendered, and every size is bounded. The only things
that leave this module are numbers, dates and a refusal reason from a fixed list.

The rules, each one learned on real announcements (see spec.md):
1. A column is identified only by the period written in its header: its length and its end date.
   Never by its position. A header cell belongs to a column only by exact grid containment.
2. The quarter and the same quarter a year earlier must sit under the same header cell.
3. Exactly one column may carry the latest quarter.
4. A longer period that ends on the same day (the year to date) must show more revenue than the quarter.
5. The scale (thousands, millions, billions) must be stated.
6. Anything unclear is a refusal, never a guess.
"""
import re
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser

LINE_KEYS = ("revenue", "operating_income", "net_income")

# ---- bounds: a hostile or broken document costs a bounded amount of work ----
MAX_DOCUMENT_CHARS = 8 * 1024 * 1024
MAX_TABLES = 3000
MAX_TABLE_DEPTH = 30
MAX_ROWS = 1500
MAX_CELLS = 300
MAX_CELL_CHARS = 400
_MAX_CELL_RAW = 50 * MAX_CELL_CHARS   # raw text kept per cell before whitespace is collapsed
MAX_COLSPAN = 199
MAX_NUMBER_CHARS = 40
MAX_LABEL_CHARS = 200
MAX_HEADER_ROWS = 10
MAX_AMOUNT_USD = 1e13
BEFORE_KEPT = 700          # how much text right before a table is remembered
_TAIL_KEPT = 4 * BEFORE_KEPT
_PENDING_FOLDED = 64 * 1024
MAX_VALUE_COLUMNS = 24     # a statement with more number columns than this is not a statement we read
MAX_HEADER_CELLS = 60      # filled cells in one header row

# ---- refusal reasons (fixed strings; they go to the log, never to the page) ----
TOO_LARGE = "the document is too large"
NO_STATEMENT = "no income statement table found"
NO_SCALE = "the scale is not stated"
NO_QUARTER = "no three-month column with a date"
SEVERAL_LATEST = "more than one column for the latest quarter"
NO_YEAR_AGO = "no single column for the same quarter a year earlier"
DIFFERENT_HEADERS = "the two quarters are not under the same header"
NOT_SMALLER = "the quarter is not smaller than the year to date"
MISSING_NUMBER = "revenue or net income is missing in one of the two quarters"
ODD_NUMBER = "a number is out of any plausible range"

_NUMBER = re.compile(r"^\(?\s*\$?\s*\(?\s*(\d[\d,]*(?:\.\d+)?)\s*\)?$", re.ASCII)
_DASHES = frozenset({"—", "–", "-", "$—", "$ —", "$-", "$ -"})
_OPENERS = frozenset({"(", "$(", "$ ("})
_YEAR = re.compile(r"^(19|20)\d\d$", re.ASCII)

_LINES = {
    "revenue": (
        re.compile(r"^(total )?(net )?(revenues?|sales|net sales|net revenues?)(, net)?( and other( operating)? (income|revenues?))?$"),
        re.compile(r"^(total )?(net )?operating revenues?$|^(total )?sales and other operating revenues?$|^total net revenues?$"),
    ),
    "cost_of_sales": (re.compile(r"^(total )?costs? of (revenues?|sales|goods sold|products sold|net sales)\b"),),
    "operating_expenses": (re.compile(r"^total (operating expenses|costs and expenses|operating costs( and expenses)?)$"),),
    "operating_income": (
        re.compile(r"^(total )?(operating (income|loss|profit|earnings|\(loss\) income|income \(loss\)|income/\(loss\)|loss \(income\))"
                   r"|(income|loss|earnings|income \(loss\)|\(loss\) income|earnings/\(loss\)|earnings \(loss\)) from operations)$"),
    ),
    "net_income": (
        re.compile(r"^(consolidated )?net (income|loss|earnings|income \(loss\)|\(loss\) income|loss \(income\)|earnings \(loss\)|income/\(loss\))$"),
        re.compile(r"^net (income|earnings|loss|income \(loss\)|income/\(loss\)) including non-?controlling interests?$"),
    ),
}
_TITLE = re.compile(r"statements? of (consolidated )?(income|operations|earnings|comprehensive (income|loss)|\(loss\) income)"
                    r"|income statements?|statements? of consolidated (income|operations)", re.I)
_SCALES = ((re.compile(r"\bin\s+billions\b|\(\s*billions\b", re.I), 1e9),
           (re.compile(r"\bin\s+millions\b|\(\s*millions\b|\bmillions\b\s*,?\s*except", re.I), 1e6),
           (re.compile(r"\bin\s+thousands\b|\(\s*thousands\b|\bthousands\b\s*,?\s*except", re.I), 1e3))
_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_DATE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,9}\.?\s{1,5}(\d{1,2})\s{0,5},?\s{0,5}((?:19|20)\d\d)\b", re.I | re.ASCII)
_NUMERIC_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/((?:19|20)\d\d)\b", re.ASCII)
_LENGTHS = ((re.compile(r"\b(three|3)\s+months?\b|\bquarters?\s+ended\b|\b(1[1-7]|twelve|thirteen|fourteen|sixteen|seventeen)\s+weeks?\b", re.I | re.ASCII), 3),
            (re.compile(r"\b(six|6)\s+months?\b|\b(2[4-8]|twenty[- ](four|six|eight))\s+weeks?\b", re.I | re.ASCII), 6),
            (re.compile(r"\b(nine|9)\s+months?\b|\b(3[6-9]|40|thirty[- ]six|forty)\s+weeks?\b", re.I | re.ASCII), 9),
            (re.compile(r"\b(twelve|12)\s+months?\b|\b(fiscal\s+)?years?\s+ended\b|\b(5[23]|fifty[- ](two|three))\s+weeks?\b", re.I | re.ASCII), 12))
# A row that names period lengths is often built a few grid columns off the rows below it.
_SHIFTS = (0, 3, 6, 9, 12, -3, -6)
YEAR_AGO_DAYS = (350, 380)

_BLOCKS = frozenset({"br", "p", "div"})
Cell = tuple[str, int, int]            # text, first grid column, last grid column


@dataclass(frozen=True)
class Table:
    rows: tuple[tuple[Cell, ...], ...]
    before: str                        # the text right before the table, whitespace collapsed


@dataclass(frozen=True)
class Column:
    position: int                      # grid column of the revenue number
    months: int | None                 # 3, 6, 9, 12, or None when the header does not say
    end: date | None
    group: tuple[int, int] | None      # the header cell that names the length; shared by one comparison


@dataclass(frozen=True)
class YearToDate:
    months: int
    values: dict[str, float | None]    # USD


@dataclass(frozen=True)
class Reading:
    """What was read. Every amount is in USD; a line that the table does not have is None."""
    scale: float
    quarter_end: date
    year_ago_end: date
    current: dict[str, float | None]
    year_ago: dict[str, float | None]
    year_to_date: YearToDate | None    # the longer period ending on the same day, when there is exactly one


@dataclass(frozen=True)
class Refusal:
    reason: str


# ---------- tables out of HTML ----------

def _collapse(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


class _Tables(HTMLParser):
    """Every table as rows of cells with their grid columns, and the text right before it."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[Table] = []
        self._stack: list[dict] = []
        self._cell: list[str] | None = None
        self._cell_chars = 0
        self._tail = ""                # the last text outside tables, whitespace already collapsed
        self._pending: list[str] = []  # text outside tables not folded into the tail yet
        self._pending_chars = 0
        self._skip = 0
        self._span = 1
        self._column = 0
        self._ignored_depth = 0        # tables opened beyond the limits: counted so their end tags pair up

    def _remember(self, text: str) -> None:
        self._pending.append(text)
        self._pending_chars += len(text)
        if self._pending_chars > _PENDING_FOLDED or len(self._pending) > _PENDING_FOLDED:
            self._fold()

    def _fold(self) -> str:
        """The text outside tables so far, collapsed and cut to its end. Batched: linear in the document."""
        if self._pending:
            combined = self._tail + "".join(self._pending)
            kept = " ".join(combined.split())
            if combined[-1:].isspace():
                kept += " "
            self._tail = kept[-_TAIL_KEPT:]
            self._pending, self._pending_chars = [], 0
        return self._tail

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "table":
            if len(self._stack) >= MAX_TABLE_DEPTH or len(self.tables) + len(self._stack) >= MAX_TABLES:
                self._ignored_depth += 1
                return
            self._stack.append({"rows": [], "full": False, "before": " ".join(self._fold().split())[-BEFORE_KEPT:]})
        elif self._ignored_depth:
            return
        elif tag == "tr" and self._stack:
            table = self._stack[-1]
            table["full"] = len(table["rows"]) >= MAX_ROWS      # rows beyond the limit are not read at all
            if not table["full"]:
                table["rows"].append([])
            self._column = 0
        elif tag in ("td", "th") and self._stack and self._stack[-1]["rows"] and not self._stack[-1]["full"]:
            self._cell, self._cell_chars = [], 0
            span = next((value for name, value in attrs if name == "colspan"), None) or "1"
            self._span = int(span) if span.isascii() and span.isdigit() and len(span) <= 3 and 0 < int(span) <= MAX_COLSPAN else 1
        elif tag in _BLOCKS:
            self._break()

    def _break(self) -> None:
        """A line break or a block boundary separates words, inside a cell and in the text before a table."""
        if self._cell is not None:
            self._cell.append(" ")
        elif not self._stack:
            self._remember(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "table":
            if self._ignored_depth:
                self._ignored_depth -= 1
            elif self._stack:
                table = self._stack.pop()
                rows = tuple(tuple(row) for row in table["rows"])
                self.tables.append(Table(rows, table["before"]))
                self._remember(" " + " ".join(cell[0] for row in rows for cell in row) + " ")
        elif self._ignored_depth:
            return
        elif tag in _BLOCKS:
            self._break()
        elif tag in ("td", "th") and self._cell is not None and self._stack:
            row = self._stack[-1]["rows"][-1]
            if len(row) < MAX_CELLS:
                text = _collapse("".join(self._cell))[:MAX_CELL_CHARS]
                row.append((text, self._column, self._column + self._span - 1))
            self._column += self._span
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._skip or self._ignored_depth:
            return
        if self._cell is not None:
            if self._cell_chars < _MAX_CELL_RAW:
                self._cell.append(data[:_MAX_CELL_RAW - self._cell_chars])
                self._cell_chars += len(data)
        elif not self._stack:
            self._remember(data)


def tables_of(document: str) -> list[Table]:
    parser = _Tables()
    parser.feed(document)
    parser.close()
    return parser.tables


# ---------- one row: its label and its numbers ----------

def _label_key(text: str) -> str:
    text = text[:MAX_LABEL_CHARS].lower().replace("’", "'")
    text = re.sub(r"\s*\(\d+\)|\s*\*+$|:$", "", text)           # footnote marks, a trailing colon
    text = re.sub(r"[^a-z()', /&-]", " ", text)
    return " ".join(text.split())


def _row_values(cells: tuple[Cell, ...]) -> tuple[str, list[tuple[int, float | None]]]:
    """(label, [(grid column, number or None for a dash)]). Percentages are dropped."""
    label, start = "", len(cells)
    for i, (text, _, _) in enumerate(cells):
        if re.search(r"[A-Za-z]", text):
            label, start = text, i + 1
            break
    if not label:
        start = 0
    values: list[tuple[int, float | None]] = []
    negative = False
    for text, first, _ in cells[start:]:
        text = text.strip()
        if not text or text == "$":
            continue
        if text in _OPENERS:
            negative = True
            continue
        if text in (")", "%", ")%"):
            if text.endswith("%") and values:
                values.pop()
            negative = False
            continue
        if text in _DASHES:
            values.append((first, None))
            negative = False
            continue
        match = _NUMBER.match(text) if len(text) <= MAX_NUMBER_CHARS else None
        if not match:
            negative = False
            continue
        number = float(match.group(1).replace(",", ""))
        values.append((first, -number if negative or "(" in text else number))
        negative = False
    return label, values


def _is_header(values: list[tuple[int, float | None]]) -> bool:
    """A row with no numbers, or a row of years."""
    numbers = [v for _, v in values if v is not None]
    return all(float(n).is_integer() and _YEAR.match(str(int(n))) for n in numbers)


def _scale_of(table: Table) -> float | None:
    head = " ".join(cell[0] for row in table.rows[:8] for cell in row)
    for text in (head, table.before[-500:]):
        for pattern, factor in _SCALES:
            if pattern.search(text):
                return factor
    return None


# ---------- the period of each column, from the header only ----------

def _names_length(text: str) -> bool:
    return any(pattern.search(text) for pattern, _ in _LENGTHS)


def _months_of(text: str) -> int | None:
    """The period length a header names; None when it names none, or more than one."""
    found = [months for pattern, months in _LENGTHS if pattern.search(text)]
    return found[0] if len(found) == 1 else None


def _end_date(text: str) -> date | None:
    """The date a header names; None when it names none, or more than one."""
    days: set[date] = set()
    for found in _DATE.finditer(text):
        try:
            days.add(date(int(found.group(3)), _MONTHS[found.group(1).lower()[:3]], int(found.group(2))))
        except ValueError:
            return None
    if not days:
        for found in _NUMERIC_DATE.finditer(text):
            try:
                days.add(date(int(found.group(3)), int(found.group(1)), int(found.group(2))))
            except ValueError:
                return None
    return days.pop() if len(days) == 1 else None


def _covering(cells: list[Cell], position: int, shift: int) -> list[int]:
    """Indexes of the cells whose grid range, moved by `shift`, holds the position. No tolerance."""
    return [i for i, (_, first, last) in enumerate(cells) if first + shift <= position <= last + shift]


def _column_periods(header_rows: list[tuple[Cell, ...]], positions: list[int]) -> list[Column]:
    """For each value column: the period its header names, and the header cell that names its length.

    A header row that names period lengths ("Three Months Ended") must cover every value column with
    exactly one of its length cells; a uniform shift is tried only when the row does not fit as written.
    When such a row cannot be fitted, no length is known and the table is refused by the caller.
    """
    texts: list[list[str]] = [[] for _ in positions]
    groups: list[tuple[int, int] | None] = [None for _ in positions]
    resolved = True
    for row_index, row in enumerate(header_rows):
        cells = [cell for cell in row if cell[0]]
        if not cells:
            continue
        length_cells = [cell for cell in cells if _names_length(cell[0])]
        if length_cells:
            chosen = None
            for shift in _SHIFTS:
                cover = [_covering(length_cells, position, shift) for position in positions]
                if all(len(found) == 1 for found in cover):
                    chosen = cover
                    break
            if chosen is None:
                resolved = False
                continue
            for i, found in enumerate(chosen):
                texts[i].append(length_cells[found[0]][0])
                groups[i] = (row_index, found[0])
            continue
        for i, position in enumerate(positions):
            found = _covering(cells, position, 0)
            if len(found) == 1:
                texts[i].append(cells[found[0]][0])
    columns = []
    for position, parts, group in zip(positions, texts, groups):
        text = " ".join(parts)
        columns.append(Column(position, _months_of(text) if resolved else None, _end_date(text),
                              group if resolved else None))
    return columns


# ---------- the statement table ----------

@dataclass(frozen=True)
class _Statement:
    scale: float | None
    columns: list[Column]
    lines: dict[str, list[tuple[int, float | None]]]


def _find_statement(tables: list[Table]) -> _Statement | None:
    """The table that has a revenue line and a net income line; a titled, fuller one wins."""
    best: tuple[tuple[bool, bool, bool], _Statement] | None = None
    for table in tables:
        picked: dict[str, tuple[list[tuple[int, float | None]], int]] = {}
        header: list[tuple[Cell, ...]] = []
        in_header = True
        for cells in table.rows:
            label, values = _row_values(cells)
            if in_header and _is_header(values):
                header.append(cells)
                continue
            in_header = False
            if len(values) < 2:
                continue
            name = _label_key(label)
            for key, patterns in _LINES.items():
                rank = next((n for n, pattern in enumerate(patterns) if pattern.match(name)), None)
                if rank is not None and (key not in picked or rank < picked[key][1]):
                    picked[key] = (values, rank)
        if "revenue" not in picked or "net_income" not in picked:
            continue
        header = header[-MAX_HEADER_ROWS:]
        if len(picked["revenue"][0]) > MAX_VALUE_COLUMNS or any(
                sum(1 for cell in row if cell[0]) > MAX_HEADER_CELLS for row in header):
            continue
        titled = bool(_TITLE.search(table.before[-300:])
                      or _TITLE.search(" ".join(cell[0] for row in table.rows[:4] for cell in row)))
        positions = [position for position, _ in picked["revenue"][0]]
        statement = _Statement(_scale_of(table), _column_periods(header, positions),
                               {key: values for key, (values, _) in picked.items()})
        score = (titled, "operating_income" in picked, "cost_of_sales" in picked or "operating_expenses" in picked)
        if best is None or score > best[0]:
            best = (score, statement)
    return best[1] if best else None


def _pick_quarters(statement: _Statement) -> tuple[Column, Column] | Refusal:
    """(the latest quarter, the same quarter a year earlier), or why the table is not read."""
    quarters = [c for c in statement.columns if c.months == 3 and c.end]
    if not quarters:
        return Refusal(NO_QUARTER)
    latest = max(c.end for c in quarters)
    current = [c for c in quarters if c.end == latest]
    if len(current) != 1:
        return Refusal(SEVERAL_LATEST)
    now = current[0]
    prior = [c for c in quarters if YEAR_AGO_DAYS[0] <= (latest - c.end).days <= YEAR_AGO_DAYS[1]]
    if len(prior) != 1:
        return Refusal(NO_YEAR_AGO)
    if now.group is None or now.group != prior[0].group:
        return Refusal(DIFFERENT_HEADERS)
    revenue = dict(statement.lines["revenue"])
    quarter_revenue = revenue.get(now.position)
    for c in statement.columns:
        if c.months in (6, 9, 12) and c.end == latest:
            longer = revenue.get(c.position)
            if quarter_revenue is None or longer is None or not abs(quarter_revenue) < abs(longer):
                return Refusal(NOT_SMALLER)
    return now, prior[0]


def _amount(statement: _Statement, key: str, column: Column) -> float | None:
    """The number of a line in a column, in USD. None when the line is absent, a dash, or not clearly there.

    The number sits in the same grid column as the revenue number of that column. Rows are sometimes
    built one grid column off (a currency sign, a closing parenthesis), so one column to the side is
    accepted, but only when it is the single such number and does not belong to another column.
    """
    if key not in statement.lines or statement.scale is None:
        return None
    line = statement.lines[key]
    found = [value for where, value in line if where == column.position]
    if not found:
        others = {c.position for c in statement.columns} - {column.position}
        found = [value for where, value in line if abs(where - column.position) == 1 and where not in others]
    if len(found) != 1 or found[0] is None:
        return None
    return found[0] * statement.scale


def _amounts(statement: _Statement, column: Column) -> dict[str, float | None]:
    return {key: _amount(statement, key, column) for key in LINE_KEYS}


def read_announcement(document: str) -> Reading | Refusal:
    """Revenue, operating income and net income of the latest quarter and of the same quarter a year earlier."""
    if not isinstance(document, str) or len(document) > MAX_DOCUMENT_CHARS:
        return Refusal(TOO_LARGE)
    statement = _find_statement(tables_of(document))
    if statement is None:
        return Refusal(NO_STATEMENT)
    picked = _pick_quarters(statement)
    if isinstance(picked, Refusal):
        return picked
    if statement.scale is None:
        return Refusal(NO_SCALE)
    now, prior = picked
    current, year_ago = _amounts(statement, now), _amounts(statement, prior)
    for side in (current, year_ago):
        if side["revenue"] is None or side["net_income"] is None:
            return Refusal(MISSING_NUMBER)
        if any(value is not None and not abs(value) <= MAX_AMOUNT_USD for value in side.values()):
            return Refusal(ODD_NUMBER)
    longer = [c for c in statement.columns if c.months in (6, 9, 12) and c.end == now.end]
    year_to_date = None
    if len(longer) == 1 and longer[0].months is not None:
        values = _amounts(statement, longer[0])
        if all(value is None or abs(value) <= MAX_AMOUNT_USD for value in values.values()):
            year_to_date = YearToDate(longer[0].months, values)
    assert now.end is not None and prior.end is not None
    return Reading(statement.scale, now.end, prior.end, current, year_ago, year_to_date)
