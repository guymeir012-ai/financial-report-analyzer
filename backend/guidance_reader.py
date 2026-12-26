"""Read the company's own revenue guidance for the next quarter out of a results announcement.

Pure functions over the text of one document (the HTML of an 8-K exhibit). The document is
untrusted: it is parsed with the standard library only, every size is bounded, and what leaves this
module is two amounts, a flag and a short quote of the place they were read from.

Rules, not a model. Each one was learned on real announcements (spec.md, "שיעור 17, צעד 2"):
1. Only the total: a row or a sentence about revenue (or sales) as a whole. A segment, a product
   line, growth in percent, a margin or another measure is never read as the guidance.
2. An amount counts only with its scale: written next to it, or stated for the table it sits in.
3. The period comes from words: the header cell above a table column, the sentence itself, or the
   heading right above it. A quarter and a full year side by side are told apart by their headers.
4. The guided quarter is the one after the quarter the announcement reports. A figure for another
   quarter, or for the quarter just reported, is not the guidance.
5. The text must speak of the future (outlook, guidance, expects) and not of the past.
6. Every figure found in the document must agree. A single figure may repeat the middle of a range,
   and two single figures agree only when one is the other written less exactly.
7. Anything unclear is "not found", never a guess.
"""
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from itertools import islice

# ---- bounds: a hostile or broken document costs a bounded amount of work ----
MAX_DOCUMENT_CHARS = 8 * 1024 * 1024
MAX_LINES = 20_000
MAX_LINE_CHARS = 12_000
MAX_SENTENCE_CHARS = 600
MAX_QUOTE_CHARS = 300
MAX_NUMBER_CHARS = 18
MAX_AMOUNT_USD = 1e13
MAX_NOTE_MARK = 4             # a superscript this short is a footnote mark, not text
MAX_BACK = 8                 # lines looked back for a heading, a lead-in or a table header
OPENING_LINES = 40           # where an announcement says which quarter it reports
OPENING_LINE_CHARS = 400
MAX_MENTIONS = 3000          # "revenue" or "sales" this often is no announcement (the fullest real one: about 150)
MAX_RANGE_RATIO = 3.0        # "low to high" wider than this is two different things

# ---- why nothing was read (fixed strings; they go to the log, never to the page) ----
TOO_LARGE = "the document is too large"
NOT_FOUND = "no revenue guidance for the next quarter found"         # also said of a full year that was not found
DISAGREE = "the figures found do not agree"
QUARTER_UNCLEAR = "the announcement does not name the quarter the filings say it reports"


@dataclass(frozen=True)
class Guidance:
    """Revenue the company expects in the next quarter, in USD. A single figure has low == high."""
    low: float
    high: float
    quote: str               # the sentence or table row it was read from (text of the document)
    floor: bool = False      # "at least": the figure is a lower bound, not an estimate


@dataclass(frozen=True)
class Refusal:
    reason: str


# ---------- the document as lines of text; table cells are separated by " | " ----------

_BLOCKS = frozenset({"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "table", "ul", "ol", "title"})
_DASHES = dict.fromkeys(range(0x2010, 0x2016), "-") | {0x2212: "-", 0x2019: "'", 0x2018: "'", 0xA0: " ", 0x200B: None}


_RAISED = re.compile(r"vertical-align\s*:\s*(?:super|top)|top\s*:\s*-", re.I)      # a footnote mark written as a styled span
MAX_SPANS = 64


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._pre = 0
        self._sup = 0
        self._spans: list[bool] = []       # for each open <span>: is it raised like a <sup>

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "pre":
            self._pre += 1
        elif tag == "sup":
            self._sup += 1
        elif tag == "span" and len(self._spans) < MAX_SPANS:
            raised = any(name == "style" and value and _RAISED.search(value) for name, value in attrs)
            self._spans.append(raised)
            self._sup += raised
        if tag in ("td", "th"):
            self._sup, self._spans = 0, []
            self.parts.append(" | ")
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "pre":
            self._pre = max(0, self._pre - 1)
        elif tag == "sup" or (tag == "span" and self._spans and self._spans.pop()):
            self._sup = max(0, self._sup - 1)
        if tag in _BLOCKS:
            self._sup, self._spans = 0, []
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._sup and len(data.strip()) <= MAX_NOTE_MARK:
            return                         # a footnote mark: "$1.5<sup>1</sup> billion" is 1.5 billion, not 1.51
        if not self._skip:
            # a line break in the source is a space, except in preformatted text, where it is the layout
            self.parts.append(data if self._pre else data.replace("\n", " "))


def lines_of(document: str) -> list[str]:
    """The visible text, one block per line, whitespace collapsed, empty table cells dropped."""
    parser = _Text()
    parser.feed(document)
    parser.close()
    lines: list[str] = []
    for raw in "".join(parser.parts).translate(_DASHES).split("\n"):
        cells = (" ".join(cell.split()) for cell in raw[:4 * MAX_LINE_CHARS].split("|"))
        line = " | ".join(cell for cell in cells if cell)[:MAX_LINE_CHARS]
        if line:
            lines.append(line)
            if len(lines) >= MAX_LINES:
                break
    return lines


# ---------- amounts ----------

_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_UNIT = r"billions?|millions?|thousands?|bn|[BM]\b"
_SCALE = {"b": 1e9, "m": 1e6, "t": 1e3}


def _money(key: str) -> str:
    return rf"\$\s?(?P<n{key}>{_NUM})\s?(?P<u{key}>{_UNIT})?"


_AMOUNT = re.compile(
    rf"(?P<pm>{_money('a')}\s?,?\s?(?:plus or minus|\+/-|±)\s?(?:\$\s?(?P<nb>{_NUM})\s?(?P<ub>{_UNIT})?|(?P<pct>\d+(?:\.\d+)?)\s?%))"
    rf"|(?P<range>{_money('c')}\s?(?:to|and|-)\s?\$?\s?(?P<nd>{_NUM})\s?(?P<ud>{_UNIT})?)"
    rf"|(?P<point>{_money('e')})", re.I)


def _scale(unit: str | None) -> float | None:
    return _SCALE[unit[0].lower()] if unit else None


def _number(text: str) -> float | None:
    return float(text.replace(",", "")) if len(text) <= MAX_NUMBER_CHARS else None


def _amounts(text: str, table_scale: float | None) -> list[tuple[float, float]] | None:
    """Every amount written in `text`, each as (low, high) in USD. None when one of them is not a clear amount."""
    found: list[tuple[float, float]] = []
    for match in _AMOUNT.finditer(text):
        g = match.groupdict()
        if g["pm"]:
            scale, centre = _scale(g["ua"]) or table_scale, _number(g["na"])
            if scale is None or centre is None:
                return None
            centre *= scale
            if g["pct"]:
                share = _number(g["pct"])
                if share is None:
                    return None
                spread = centre * share / 100
            else:
                spread_scale = (_scale(g["ub"]) or (table_scale if not g["ua"] else None)
                                or (scale if not g["ub"] and not g["ua"] else None))
                spread = _number(g["nb"])
                if spread_scale is None or spread is None:
                    return None
                spread *= spread_scale
            low, high = centre - spread, centre + spread
        elif g["range"]:
            high_scale = _scale(g["ud"]) or table_scale
            low_scale = _scale(g["uc"]) or high_scale
            low, high = _number(g["nc"]), _number(g["nd"])
            if high_scale is None or low_scale is None or low is None or high is None:
                return None
            low, high = low * low_scale, high * high_scale
            if high > MAX_RANGE_RATIO * low:
                return None
        else:
            scale, low = _scale(g["ue"]) or table_scale, _number(g["ne"])
            if scale is None or low is None:
                return None
            low = high = low * scale
        if not 0 < low <= high <= MAX_AMOUNT_USD:
            return None
        found.append((low, high))
    return found


# ---------- periods: which quarter, and a quarter or a full year ----------

_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_ORDINAL = re.compile(r"\b(first|second|third|fourth)[- ](?:fiscal[- ])?quarter\b|\bF?Q([1-4])\b|\bQ([1-4])\s?(?:FY|F|')|\b([1-4])Q\b", re.I)
_QUARTER = re.compile(
    r"\b(?:first|second|third|fourth)[- ](?:fiscal[- ])?quarter\b|\bF?Q[1-4]\b|\bQ[1-4]\s?(?:FY|F)\s?'?\d{2,4}\b|\bQ[1-4]'\d\d\b|\b[1-4]Q\b"
    r"|\bthree months end(?:ing|ed)\b|\bquarter ending\b|\b(?:march|june|september|december) quarter\b|\bcurrent quarter\b", re.I)
_YEAR = re.compile(r"\bfull[- ](?:fiscal[- ])?year\b|^fiscal year$|\byear ending\b|\btwelve months?\b|\bannual\b|\bfiscal (?:year )?(?:20)?\d\d\b"
                   r"|\bFY\s?'?\d{2,4}\b|\b20\d\d (?:guidance|outlook)\b|\bfor 20\d\d\b", re.I)
_FULL_YEAR = re.compile(r"\bfull[- ](?:fiscal[- ])?year\b|\byear ending\b|\btwelve months?\b", re.I)
_BOTH = re.compile(r"quarter\b.{0,40}\band\b.{0,40}\b(?:full|fiscal|year)"
                   r"|(?:\bF?Q[1-4]|\b[1-4]Q)\b.{0,40}?(?:\band\b|&|/).{0,40}?(?:\bFY\s?'?\d{2,4}|\b(?:fiscal|full|year)\b)"
                   r"|(?:\bF?Q[1-4]|\b[1-4]Q)\b\s*(?:and|&)\s*20\d\d\b", re.I)
_FORWARD = re.compile(r"\b(outlook|guidance|guiding|expects?|expected|expecting|anticipates?|forecast\w*|targets?|targeting|projects|projected"
                      r"|initiating|estimates?)\b", re.I)


_ENDED = re.compile(r"\bended\b", re.I)            # "three months ended": a period that is over
_MONTHS = {name: n for n, name in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_DATE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)\b", re.I)
_ENDED_ON = re.compile(rf"\bended\s+(?:on\s+)?(?={_DATE.pattern})", re.I)
REPORTED_END_LINES = 400      # where the announcement says when the reported period ended
FUTURE_GAP_DAYS = 20          # a period that ended this long after the reported one is a later period


def _days(match: re.Match) -> int:
    """A date as a day count that orders dates correctly (not a calendar: differences are approximate)."""
    return int(match.group(3)) * 372 + _MONTHS[match.group(1).lower()] * 31 + min(int(match.group(2)), 31)


_ISO_DAY = re.compile(r"(20\d\d)-(\d\d)-(\d\d)")
FILED_AFTER_DAYS = (1, 115)   # an announcement is filed this long after the period it reports ended, in the count of `_days`


def _iso_days(day: object) -> int | None:
    """An ISO date ("2026-09-30") in the count of `_days`; None when it is not one."""
    found = _ISO_DAY.fullmatch(day) if isinstance(day, str) else None
    if not found or not 1 <= int(found.group(2)) <= 12 or not 1 <= int(found.group(3)) <= 31:
        return None
    return int(found.group(1)) * 372 + int(found.group(2)) * 31 + int(found.group(3))


def _reported_end(lines: list[str], period_end: object = None, filed: object = None) -> int | None:
    """When the reported period ended.

    The day the caller knows from the company's filings, when it fits the day the announcement was
    filed. Otherwise the latest date the announcement writes after "ended" that fits that day. A caller
    that knows neither gets the date written most often after "ended", which may be an earlier period.
    """
    exact, filed_on = _iso_days(period_end), _iso_days(filed)

    def fits(day: int) -> bool:
        return filed_on is None or FILED_AFTER_DAYS[0] <= filed_on - day <= FILED_AFTER_DAYS[1]

    if exact is not None and fits(exact):
        return exact
    seen: dict[int, int] = {}
    for line in lines[:REPORTED_END_LINES]:
        for found in _ENDED_ON.finditer(line[:MAX_LINE_CHARS]):
            day = _days(_DATE.match(line, found.end()))
            seen[day] = seen.get(day, 0) + 1
    if filed_on is not None:
        return max((day for day in seen if fits(day)), default=None)
    return max(sorted(seen), key=seen.get) if seen else None


def _is_over(text: str, reported_end: int | None) -> bool:
    """Does `text` name a period that has ended. A company may also write "three months ended" over a
    future date, in an outlook table; it is believed only when that date is after the reported period."""
    if not _ENDED.search(text):
        return False
    dates = [_days(found) for found in _DATE.finditer(text)]
    return not dates or reported_end is None or max(dates) <= reported_end + FUTURE_GAP_DAYS


QUARTER_AHEAD_DAYS = (45, 140)    # the next quarter ends this long after the reported one, in the count of `_days`
_ENDS_ON = re.compile(rf"\bend(?:ing|ed|s)?\s+(?:on\s+)?(?={_DATE.pattern})", re.I)      # the day a period ends, not any date
# a day a period ends that the date rule does not read ("ending 9/30/2026", "ending 30 September 2026", "ending September 2027")
_ENDS_UNREAD = re.compile(r"\bend(?:ing|ed|s)?\s+(?:on\s+|in\s+)?(?:\d{1,2}[/.-]\d{1,2}\b|\d{1,2}\s+[a-z]{3,9}\.?\s+20\d\d|[a-z]{3,9}\.?\s+20\d\d)", re.I)
_ENDS_MONTH = re.compile(r"\bend(?:ing|ed|s)?\s+(?:on\s+|in\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\b", re.I)   # with or without a year
_MONTH_QUARTER = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]{0,6}\s+quarter\b", re.I)
_COMPARED = re.compile(r"\b(?:compar\w+|versus|vs\.?|from|over|prior|same|year[- ]ago|last year(?:'s)?)\b[^.;]{0,30}$", re.I)
_A_QUARTER = r"(?:\b(?:first|second|third|fourth)[- ](?:fiscal[- ])?quarter|\bF?Q[1-4]|\b[1-4]Q)"
_NAMED_YEAR = re.compile(
    rf"{_A_QUARTER}(?:[\s,/(-]+(?:of\s+)?(?:the\s+)?(?:(?:fiscal|calendar)\s+)?(?:year\s+)?20(\d\d)\b|\s?(?:FY\s?|')(?:20)?(\d\d)\b|(?<=[1-4]Q)(\d\d)\b"
    rf"|\s+and\s+(?:full|fiscal)[- ](?:fiscal[- ])?year\s+20(\d\d)\b)"
    rf"|\b(?:20|fy\s?'?(?:20)?)(\d\d)(?:'s)?\s+(?=(?:first|second|third|fourth)[- ](?:fiscal[- ])?quarter\b|F?Q[1-4]\b|[1-4]Q\b)", re.I)


def _named_years(text: str) -> list[int]:
    """The years written right beside a quarter ("third quarter of fiscal 2027", "Q3'27", "3Q27"), as two digits."""
    return [int(next(group for group in found.groups() if group)) for found in _NAMED_YEAR.finditer(text)]


def _opening_year(lines: list[str], reported: int | None) -> int | None:
    """The year the opening writes beside the reported quarter: the latest, when it also writes an earlier one."""
    years: set[int] = set()
    for line in lines[:OPENING_LINES]:
        text = line[:OPENING_LINE_CHARS]
        for found in _NAMED_YEAR.finditer(text):
            if reported is None or _ordinals(found.group(0))[:1] != [reported] or _COMPARED.search(text[:found.start()]):
                continue                                     # "compared to the third quarter of 2025" is another year
            years.add(int(next(group for group in found.groups() if group)))
    return max(years) if years else None


def _fits(text: str, reported: int | None, reported_end: int | None, reported_year: int | None) -> bool:
    """May `text`, which names a quarter, be naming the quarter after the reported one.

    A date in it must fall one quarter after the day the reported period ended, and a year written
    beside the quarter must be the reported year (the next one after a fourth quarter). A date that
    cannot be checked is a doubt, and a doubt is a no.
    """
    if _ENDS_UNREAD.search(text):
        return False
    dates = [_days(_DATE.match(text, found.end())) for found in _ENDS_ON.finditer(text)]
    if dates and (reported_end is None or not QUARTER_AHEAD_DAYS[0] <= max(dates) - reported_end <= QUARTER_AHEAD_DAYS[1]):
        return False
    months = [_MONTHS[found.group(1).lower()] for found in _MONTH_QUARTER.finditer(text)]
    if reported_end is not None:                             # "ending December 31", with or without a year
        months += [_MONTHS[found.group(1).lower()] for found in _ENDS_MONTH.finditer(text)]
    if months:                                               # "the December quarter": the month the next quarter ends in, give or take one
        if reported_end is None:
            return False
        ended_in = (reported_end - (reported_end - 32) // 372 * 372 - 1) // 31
        if any((month - ended_in) % 12 not in (2, 3, 4) for month in months):
            return False
    years = _named_years(text)
    if years and reported is not None and reported_year is not None:
        return all(year == (reported_year + (reported == 4)) % 100 for year in years)
    return True


YEAR_AHEAD_DAYS = 93          # one quarter in the count of `_days`
YEAR_AHEAD_SLACK = 40
_YEAR_NAMED = re.compile(r"\b(?:fiscal|full[- ](?:fiscal[- ])?year|calendar|year|fy)[\s'-]*(?:year\s+)?(?:20)?(\d\d)\b|\b20(\d\d)\b", re.I)
# a year that is not a fiscal year of the company, or is another one: "the next twelve months", "next year"
_OTHER_YEAR = re.compile(r"\b(?:next|trailing|last|past|rolling|coming|following)\s+(?:twelve|12)[- ]months?\b"
                         r"|\b(?:next|following|coming|subsequent)\s+(?:fiscal\s+|calendar\s+|full\s+)?year\b|\byear\s+after\b", re.I)
# guidance that was given before, or that is not the company's own word on its own revenue
_OLD_GUIDANCE = re.compile(r"\b(?:original(?:ly)?|initial(?:ly)?|prior|previous(?:ly)?|earlier|former(?:ly)?|compares?\s+(?:to|with)|assumed|superseded)\b", re.I)
_NOT_OURS = re.compile(r"\b(?:adds?|adding|added|contribut\w+|acquisitions?|acquired?|acquiring|divest\w*|had\s+been|street|peers?|competitors?"
                       r"|industry|market)\b", re.I)


_ANNUAL_ONLY = re.compile(r"\bannual(?:ly)?\b", re.I)
_WHOLE_YEAR = re.compile(r"\b(?:full|fiscal|calendar)[- ](?:fiscal[- ])?year\b|\bfy\b|\byear\s+end(?:ing|s)?\b", re.I)


def _years_named(text: str) -> set[int]:
    """The years `text` writes, as two digits; a date and an amount are not a year."""
    return {int(a or b) for a, b in _YEAR_NAMED.findall(_AMOUNT.sub(" ", _DATE.sub(" ", text)))}


def _words(text: str) -> set[str]:
    """The words of `text`, lower case, without its dates and its footnote marks."""
    return set(re.findall(r"[a-z]+", _FOOTNOTE.sub(" ", _DATE.sub(" ", text)).lower()))


# The reader of a full year takes a line as what it seems only when every word of it is a word the reader knows.
# The lists below were gathered from the real announcements the reader was measured on (spec.md, the section on
# full-year guidance): a word that is not in them is a doubt, and a doubt is a no.
_FOOTNOTE = re.compile(r"\(\w\)|\(\d+\)|[®™*†‡]")
_HEADING_WORDS = frozenset("fy fiscal full year annual outlook guidance financial business performance forward looking current "
                           "for the of and quarter q first second third fourth".split())
_GUIDES = re.compile(r"\b(?:guidance|outlook|expects?|expecting|anticipates?|anticipating|forecasts?|forecasting|targets?|estimates?|projects?"
                     r"|projecting|expectations)\b", re.I)
# what a sentence may say after its last word of guidance and still lead in the list under it:
# "... expects to finish in the upper half of the range across all four key metrics:"
_LEAD_TAIL_WORDS = frozenset("""for the full fiscal year fy ending as follows following to of its is are include includes report achieve finish in
    upper lower half end range across all four three two key metrics results provided summarized below table and a s be our we will provide
    additional details during investor conference call scheduled this morning today at am pm et eastern time based on current information available""".split())
_LEAD_EXTRA = frozenset("following financial providing provided provides issuing today based on current information available revised "
                        "business conditions trends other factors expectations non quarter first second third fourth".split())
_THIS_RESULTS_IN = re.compile(r"\bthis results in\b", re.I)
_SAID_BEFORE = re.compile(r"([a-z]+)\s+(?:expected|anticipated|projected|forecasted|guided|assumed|targeted)\b", re.I)
_SUBJECTS = frozenset("we i it they company management board had have has".split())
_PAST_TALK = re.compile(r"\b(?:results?|quarter|period|months|ended|was|were|grew|increased|decreased|compared)\b", re.I)
_RESULTS = re.compile(r"\b(?:highlights?|reported|achieved|delivered|recorded|generated|posted)\b", re.I)


def _said_before(text: str, name: frozenset[str] = frozenset()) -> bool:
    """Does `text` say what somebody expected, in the past: "we expected", "Acme anticipated"; not "is expected", "now expected"."""
    return any(found.group(1).lower() in _SUBJECTS | name for found in _SAID_BEFORE.finditer(text))


class _Name(frozenset):
    """The words of the company's name; `first` holds the word each form of the name opens with."""
    first: frozenset[str] = frozenset()


def _own_name(lines: list[str]) -> _Name:
    """The words of the company's name, from the opening of its announcement: the headline ("Acme Corp. Reports ...")
    and the first place the announcement writes where a share is listed, when the name stands right before it
    ("Acme Corp. (NYSE: ACME)")."""
    words: list[str] = []
    first: set[str] = set()
    for line in lines[:OPENING_LINES]:
        found = _NAME_LINE.match(line[:OPENING_LINE_CHARS])
        if found:
            got = re.findall(r"[a-z]+", found.group(1).lower())
            words += got
            first.update(got[:1])
            break
    for line in lines[:OPENING_LINES]:
        at = _EXCHANGE.search(line[:OPENING_LINE_CHARS])
        if at:                                               # the first share named is the company's own, or no name is taken
            found = _LISTED.search(line[:OPENING_LINE_CHARS])
            if found and found.end(1) == at.start():
                got = re.findall(r"[a-z]+", found.group(1).lower())
                words += got
                first.update(got[:1])
            break
    name = _Name(words)
    name.first = frozenset(first)
    return name


_NAME_LINE = re.compile(r"([A-Za-z0-9][\w&'’.-]*,?\s+(?:[A-Z0-9][\w&'’.-]*,?\s+){0,5}?)"
                        r"(?:Reports?|Announces?|Posts?|Delivers?|Reported|Announced|REPORTS?|ANNOUNCES?|POSTS?|DELIVERS?)\b")
_EXCHANGE = re.compile(r"\(\s*(?:NYSE|Nasdaq|NASDAQ)\b")
_LISTED = re.compile(r"((?:[A-Z0-9][\w&'’.-]*,?\s+){1,6})\(\s*(?:NYSE|Nasdaq|NASDAQ)\b[^)]{0,30}\)")


def _made_of(words: set[str], known: frozenset[str], name: frozenset[str]) -> bool:
    """Are the words all known ones or words of the company's name; a word of the name counts only beside the word the
    name opens with, so that "International" alone is not Acme International."""
    if not words <= known | name:
        return False
    return not (words & name) - known or bool(words & getattr(name, "first", name))


def _is_sentence(line: str) -> bool:
    return len(line) > MAX_HEADING_CHARS or line.endswith(".") or (line.endswith(":") and len(line.split()) > 7)


def _is_heading(line: str) -> bool:
    """A short line made only of words a heading over guidance is made of: "Full Year 2026 Outlook", "Financial Outlook"."""
    text = line.strip(_BULLETS).rstrip(":").strip()
    return (bool(text) and len(line) <= MAX_HEADING_CHARS and " | " not in line and not _HAS_MONEY.search(line) and not line.endswith(".")
            and not _OTHER_YEAR.search(line) and _words(text) <= _HEADING_WORDS)


def _is_lead_in(text: str, name: frozenset[str], listed: bool = False) -> bool:
    """Is `text` a sentence that leads in the company's own guidance: what follows its last word of guidance is only words
    such a sentence is made of. Over a table (`listed`) the sentence must say a table follows, or stand right over it
    with no word of results; what it says up to its first word of guidance, and all of it when it introduces the
    table ("the following guidance for ...:"), must be words a line over a table of guidance is made of."""
    if not listed:
        last = _SPLIT.split(text)[-1]                        # "... of 27%. As a result, for the full year 2026, we expect:"
        text = _THIS_RESULTS_IN.sub(" ", last if _period(last) in ("Y", "both") else text)
    if _OLD_GUIDANCE.search(text[:MAX_LEAD_CHARS]) or _said_before(text[:MAX_LEAD_CHARS], name) or _OTHER_YEAR.search(text[:MAX_LEAD_CHARS]):
        return False
    found = list(islice(_GUIDES.finditer(text[:MAX_LEAD_CHARS]), 40))
    tail = text[found[-1].end():MAX_LEAD_CHARS] if found else text[:MAX_LEAD_CHARS]
    if listed:                                               # with "the following", or right over the table with no word of results
        if not found or _RESULTS.search(tail) or (_PAST_TALK.search(tail) and not _INTRODUCES.search(text)):
            return False
        said = text[:found[0].start()]                       # "Cloud outlook, with revenue of ...": who the outlook is of
        if _INTRODUCES.search(text) or text.endswith(":"):   # "... the following guidance for Zylora:": and what it is for
            said = next((part for part in _SPLIT.split(text[:MAX_LEAD_CHARS]) if _INTRODUCES.search(part)), text[:MAX_LEAD_CHARS])
        return _made_of(_words(said), _TABLE_LEAD_WORDS, name)
    head = text[:found[-1].start()] if found else ""
    return _made_of(_words(head), _LEAD_HEAD_WORDS, name) and _made_of(_words(tail), _LEAD_TAIL_WORDS, name)


NO_YEAR = frozenset({-1})     # a heading the reader does not know stands over the line: "Cloud Outlook", "Outlook for Next Year"


def _years_above(lines: list[str], i: int, name: frozenset[str] = frozenset(), reported_end: int | None = None) -> frozenset[int]:
    """The years of the nearest line above line `i` that stands over guidance and names a year.

    A heading the reader knows, or a line that leads in the company's guidance, says which year: "Fiscal 2027
    Outlook", "For fiscal 2027, Acme expects:". A line it does not know ("CY 2027 Outlook", "Cloud Outlook:",
    "Preliminary Outlook for Next Year") is a doubt about everything under it. The headline of the
    announcement is not a heading.
    """
    years: frozenset[int] = frozenset()
    found = False
    for line in lines[max(0, i - MAX_BACK * 2):i][::-1]:
        if (len(line) > MAX_HEADING_CHARS or " | " in line or _HAS_MONEY.search(line) or line.endswith(".")
                or (line[:1] in _BULLETS and not line.endswith(":")) or _NAME_LINE.match(line)):
            if found:
                break                                        # the lines right over the nearest one are its headings, no further
            continue
        if not (_FORWARD.search(line) or _OTHER_YEAR.search(line) or _period(line) in ("Y", "both")):
            if found:
                break
            continue
        if _OTHER_YEAR.search(line) or not (_is_heading(line) or _made_of(_words(line), _LEAD_WORDS | _METRIC_WORDS, name)):
            return NO_YEAR
        if reported_end is not None and not _ENDS_ON.search(line) and any(_days(day) <= reported_end for day in _DATE.finditer(line)):
            return NO_YEAR                                   # "Guidance as of April 30, 2026": what was said before this quarter
        found, years = True, years or frozenset(_years_named(line))
    return years


def _year_fits(text: str, reported: int | None, reported_end: int | None, reported_year: int | None,
               above: frozenset[int] | set[int] = frozenset()) -> bool:
    """May `text`, which names a full year, be naming the fiscal year the company is guiding now.

    That year is the one the reported quarter belongs to, and the next one after a fourth quarter. A year
    written in the text (in the heading above it, `above`, when the text writes none) must be that year, as
    the announcement itself numbers its years, and a day the year ends on must be that many quarters after
    the day the reported period ended. After a fourth quarter a bare "full year" is the year that has ended,
    so the year must be written. A year or a date that cannot be checked is a doubt, and a doubt is a no.
    """
    if reported is None or above == NO_YEAR or _ENDS_UNREAD.search(text) or _OTHER_YEAR.search(text):
        return False                                         # with no quarter known, "full year" may be the year that ended
    dates = [_days(_DATE.match(text, found.end())) for found in _ENDS_ON.finditer(text)]
    if dates:
        if reported_end is None or reported is None:
            return False
        if abs(max(dates) - reported_end - (4 if reported == 4 else 4 - reported) * YEAR_AHEAD_DAYS) > YEAR_AHEAD_SLACK:
            return False
    years = _years_named(text) or (set() if dates else set(above))      # a day the year ends on, checked, says more than a heading
    if not years and _ANNUAL_ONLY.search(text) and not _WHOLE_YEAR.search(text):
        return False                                         # "Annual Targets": a year, but not said to be this one
    if not years:
        return bool(dates) or reported != 4
    if reported is None or reported_year is None:
        return False                                         # a year is named and there is nothing to hold it against
    return years == {(reported_year + (reported == 4)) % 100}


def _ordinals(text: str) -> list[int]:
    return [_ORDINALS[m.group(1).lower()] if m.group(1) else int(m.group(2) or m.group(3) or m.group(4))
            for m in _ORDINAL.finditer(text)]


def _opening_quarters(lines: list[str]) -> list[int]:
    return [o for line in lines[:OPENING_LINES] for o in _ordinals(line[:OPENING_LINE_CHARS])]


def _is_next(text: str, reported: int | None, only: bool = True) -> bool:
    """False when `text` names quarters and the one after the reported quarter is not (the only one) among them."""
    named = _ordinals(text)
    if reported is None or not named:
        return True
    following = reported % 4 + 1
    return all(o == following for o in named) if only else following in named


def _period(text: str) -> str | None:
    """"Q" for a quarter, "Y" for a full year, "both" when the text names the two, None when it names neither."""
    quarter = _QUARTER.search(text)
    if quarter and (_BOTH.search(text) or _FULL_YEAR.search(text)):
        return "both"
    if quarter:
        return "Q"
    return "Y" if _YEAR.search(text) else None


# ---------- a total-revenue row of a table ----------

_LABEL = r"(?:(?:total|net|consolidated)\s+){0,3}(?:revenues?|sales)"
_NOTE = r"(?:\s?(?:\[\w\]|\(\w\)|\*+|\d))?"
_ROW_LABEL = re.compile(rf"^(?:gaap\s+)?{_LABEL}(?:\s+from continuing operations)?{_NOTE}(?:\s*\((?:in\s+|\$\s?)?(?P<scale>billions?|millions?|thousands?|[BM])\))?{_NOTE}\s*:?$", re.I)
_TABLE_SCALE = re.compile(r"\b(?:[Ii]n|\$ in|\$ In)\s+([Bb]illions|[Mm]illions|[Tt]housands)\b|\(\s?\$\s?([BM])\s?\)|\(\s?in\s+\$\s?(B|M)\s?\)"
                          r"|\(\s?(?:US)?\$\s?([Bb]illions|[Mm]illions|[Tt]housands)\b")
_DATA_ROW = re.compile(r"\$\s?\d|\d\s?%|\|\s*\(?\d[\d,.]*\)?\s*(?:\||$)")
_LOW, _HIGH = re.compile(r"\blow\b", re.I), re.compile(r"\bhigh\b", re.I)
_MID = re.compile(r"\bmid(?:dle|[- ]?point)?\b", re.I)
_HAS_MONEY = re.compile(r"\$\s?\d")
_STARTS_WITH_AMOUNT = re.compile(r"[($|\s]{0,6}\d")
_SPREAD = re.compile(r"\s*(?:\+/-|±|plus or minus)", re.I)
_JOINS = re.compile(r"to|and", re.I)
_BULLETS = "•●○◦■▪· "
_ROW_WORDS = frozenset({"approximately", "about", "around", "at", "least", "between", "usd", "us", "of", "in", "the", "range"})
# everything a row of amounts may hold beside the amounts themselves
_ROW_REST = _ROW_WORDS | frozenset({"to", "and", "or", "plus", "minus", "million", "millions", "billion", "billions", "thousand", "thousands",
                                    "m", "mm", "b", "bn", "k", "a", "an", "from", "midpoint", "mid", "point", "low", "high"})
# a heading over figures that are not the company's own estimate of its whole revenue
_OTHER_SPAN = re.compile(r"\b(?:half|h[12]|[12]h\s?'?\d{0,4}|(?:six|nine|6|9)[- ]months?|year[- ]to[- ]date|ytd|calendar|cy\s?'?\d{2,4}"
                         r"|long[- ](?:term|range)|remainder|rest of|\d+m|ttm|trailing|run[- ]rate|annuali[sz]ed|quarters|to[- ]date|qtd)\b"
                         r"|^(?:the\s+)?year$", re.I)
_ACTUAL = re.compile(r"\b(?:actuals?|results?|last year|year[- ]ago|prior[- ]year)\b", re.I)
_NOT_WHOLE = re.compile(r"\b(segments?|divisions?|business units?|pro[- ]forma|excluding|consensus|analysts?|prior|previous(?:ly)?|withdrawn|scenario)\b", re.I)
MAX_ROW_CELLS, MAX_ROW_AMOUNTS, MAX_LEAD_CHARS = 60, 12, 400
MAX_HEADING_CHARS = 100       # a longer line is a paragraph: what it says of "prior" or of a segment is not said of the table
MAX_ROW_LINES = 12
ADJUSTMENT_RATIO = 0.25       # a single figure under this share of the range beside it is an adjustment

Candidate = tuple[str, tuple[float, float], str, bool]       # period, (low, high), quote, is it a floor


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.split(" | ")]


def _is_lead(line: str) -> bool:
    """A sentence above a table, as opposed to one of its header rows."""
    return " | " not in line and (len(line) > 45 or (line.endswith((".", ":")) and len(line.split()) >= 5))


def _low_high(line: str) -> int:
    """How many columns one estimate takes under this header row: 2 for low and high (or from and to
    as whole cells), 3 for low, middle and high, 0 when the row is not such a header."""
    low = _LOW.search(line)
    if low:
        middle = _MID.search(line, low.end())
        if _HIGH.search(line, (middle or low).end()):
            return 3 if middle else 2
    cells = [cell.lower() for cell in _cells(line)]
    return 2 if "from" in cells and "to" in cells[cells.index("from") + 1:] else 0


def _row_below(lines: list[str], i: int) -> str:
    """The cells of a row whose label stands alone on line `i`: the lines under it, for as long as they are amounts.

    All of them, so that a low without its high, or a figure without its spread, is never read as the whole.
    """
    parts: list[str] = []
    for line in lines[i + 1:i + 1 + MAX_ROW_LINES]:
        text = line.replace(" | ", " ")
        if text == "-":
            continue                                         # an empty cell
        if not (text == "$" or _JOINS.fullmatch(text) or _SPREAD.match(text) or _STARTS_WITH_AMOUNT.match(text)):
            break
        parts.append(text)
    return " ".join(parts) if any(re.search(r"\d", part) for part in parts) else ""


# a cell that states an amount with a word before it ("At least $420.0"): the rule of the rows below does not take it in
_WORDED_CELL = re.compile(r"(?:at least|at most|approximately|approx\.?|about|around|nearly|up to|more than|greater than|less than"
                          r"|above|below|over|under|~|>|<|≥|≤)\s*\$\s?\d", re.I)


def _cell_left_out(lines: list[str], i: int) -> bool:
    """Does the row whose label is line `i`, and whose cells stand on the lines under it, go on with a cell that
    was not taken in. Then the amounts that were taken are not all of the row, and their places say nothing."""
    for line in lines[i + 1:i + 2 + MAX_ROW_LINES]:
        text = line.replace(" | ", " ")
        if text == "-" or text == "$" or _JOINS.fullmatch(text) or _SPREAD.match(text) or _STARTS_WITH_AMOUNT.match(text):
            continue
        return _WORDED_CELL.match(text) is not None
    return False


# what a line of the header of a table of guidance is made of, and what a row of another measure is named by
_TABLE_WORDS = frozenset("""fy fiscal full year years quarter q first second third fourth three twelve months month ending end
    low high mid midpoint point range guidance outlook financial business targets metrics metric measures data summary
    in millions billions thousands except for per share amounts percentages information and of the as
    gaap non updated revised reaffirmed raised increased current new unaudited total consolidated company usd dollars yoy growth""".split())
_METRIC_WORDS = frozenset("""eps earnings margin income loss cash flow billings bookings operating diluted basic net per share shares non gaap
    free adjusted ebitda arr tax rate outstanding weighted average capital expenditures gross profit expenses expense growth and of the from
    operations total in millions""".split())
_GAAP = re.compile(r"\b(non-)?gaap\b", re.I)
_METRIC = re.compile(r"\b(?:eps|earnings|margin|income|loss|cash|billings|bookings|ebitda|arr|tax|shares|expenditures|profit|expenses?|growth)\b", re.I)
_AMOUNT_WORDS = frozenset("million billion thousand m b k bn mm to and or approximately about around at least between up more less than "
                          "flat n a x bps basis points percent".split())
_STARTS_AS_DATA = re.compile(r"[\s(]*(?:[$\d.]|approximately|about|around|at least|between|up to|n/a|flat)", re.I)


def _is_figure(cell: str) -> bool:
    """Is the cell a figure of a table: "$3,500", "(3)%", "Approximately 295 million"; not "2026 Guidance", not "5G Networks"."""
    return bool(_STARTS_AS_DATA.match(cell)) and _words(cell) <= _AMOUNT_WORDS and not _BARE_YEAR.fullmatch(cell.strip())


_YOY_CHANGE = re.compile(r"\b(?:yoy|y/y|year[- ]over[- ]year|%|percent)\s+change\b", re.I)
_BARE_YEAR = re.compile(r"(?:FY\s?|Fiscal\s)?(?:19|20)(\d\d)[A-Za-z]?", re.I)          # the header of a column: "2027", "FY2027E"
_TABLE_LEAD_WORDS = frozenset()                              # set below, once the words it is made of are defined


def _year_table(lines: list[str], i: int, reported_end: int | None, name: frozenset[str], cell: str = "") -> tuple[bool, frozenset[int]]:
    """May the row of line `i` be read for a full year, and the years its table names.

    Above the row stand other rows, then the header of the table, then the sentence that leads the table in.
    Every line of the header must be made of words a header of guidance is made of: under "Aerospace",
    "Metric | Cloud" or "April Guidance" the figures are another thing. A day in the header that is not after
    the reported period is the day old guidance was given. And what says the figures are an outlook must be
    the header itself or the sentence right above it, not a line somewhere over the table. A line that leads the
    table in and is not made of known words is a doubt about the whole table. Years that stand alone over
    columns ("2027 | 2026") are years of the table: the year of `cell` must be one of them, and every one of
    them must have its amount in the row, or it is not known which column the amount is of.
    """
    forward, years, seen = False, set(), False
    said: set[int] = set()                                   # the years named where the table is said to be an outlook
    columns: set[int] = set()                                # the years that stand alone over columns: "2027 | 2026"
    gaap = set()
    for j in range(i - 1, max(-1, i - 1 - MAX_BACK * 2), -1):
        line, below = lines[j], lines[j + 1]
        if line == ".":
            continue                                         # a line left out of a recorded announcement
        words, cells = _words(_YOY_CHANGE.sub(" ", line)), _cells(line)
        data = any(_is_figure(cell) for cell in cells[len(cells) > 1:])
        if not data and words <= _TABLE_WORDS and (words or _DATE.search(line) or _YOY_CHANGE.search(line)
                                                   or any(_BARE_YEAR.fullmatch(c.strip()) for c in cells)):
            for day in _DATE.finditer(line):                 # a line of the header
                if reported_end is not None and _days(day) <= reported_end:
                    return False, frozenset()
            columns.update(int(found.group(1)) for found in map(_BARE_YEAR.fullmatch, (c.strip() for c in cells)) if found)
            if _OTHER_YEAR.search(line):
                return False, frozenset()
            seen, forward = True, forward or bool(_FORWARD.search(line))
            years |= _years_named(line)
            if _FORWARD.search(line):
                said |= _years_named(line)
            gaap.update((found.group(1) or "gaap").lower() for cell in cells for found in _GAAP.finditer(cell))
            continue
        leads = " | " not in line and not data and (_is_sentence(line) or line.endswith(":")) and _is_lead_in(line, name, listed=True)
        if leads or (_is_sentence(line) and not data):
            if leads:
                forward = True
                said |= _years_named(line)
                if _INTRODUCES.search(line):                 # "the following guidance for fiscal 2027:" names the year of the table
                    years = years or _years_named(line)
                    over = lines[j - 1] if j else ""
                    if not years and _is_heading(over):
                        years = _years_named(over)
            elif " | " not in line and not data and not _made_of(_words(line), _TABLE_LEAD_WORDS, name) and (
                    line.endswith(":") or _INTRODUCES.search(line) or (len(line) <= MAX_HEADING_CHARS and _GUIDES.search(line))):
                return False, frozenset()                    # it leads the table in, and the reader does not know what it says
            break
        if seen and _STARTS_AS_DATA.match(line):
            break                                            # over the header: a figure of the table before this one, with its note
        label = " | " not in line and (below == "." or _is_figure(below))
        if data or label or (_METRIC.search(line) and words <= _METRIC_WORDS and not any(_BARE_YEAR.fullmatch(c.strip()) for c in cells)):
            if seen:
                break                                        # the rows of the table before this one
            continue
        return False, frozenset()
    if gaap == {"non-"}:
        return False, frozenset()                            # only non-GAAP figures: not the revenue the filings report
    years |= columns
    if len(years) > 1 and len(said) != 1:
        return False, frozenset()                            # "Fiscal 2026 | Fiscal 2025" and no word on which is the outlook
    if columns and _years_named(cell) and not _years_named(cell) <= columns:
        return False, frozenset()                            # "Fiscal 2027 Outlook" over a column of 2026
    row = _cells(lines[i])[1:]
    if row and len(columns) > 1 and (sum(1 for value in row if _AMOUNT.search(value)) < len(columns)
                             or any(re.search(r"\d", value) and not _AMOUNT.search(value) for value in row)):
        return False, frozenset()                            # "2027 | 2026" over "5% - 7% | $3,500": which year the amount is of
    return forward, frozenset(years)


def _table_candidates(lines: list[str], i: int, reported: int | None, reported_end: int | None = None,
                      reported_year: int | None = None, name: frozenset[str] | None = None) -> list[Candidate] | None:
    """Row `i` as a total-revenue row of a guidance table; None when it is not such a row."""
    cells = _cells(lines[i])
    label = _ROW_LABEL.match(cells[0].lstrip(_BULLETS)) if len(cells) <= MAX_ROW_CELLS else None
    if not label:
        return None
    rest = " ".join(cells[1:]) or _row_below(lines, i)
    if not re.search(r"\d", rest) or _PAST.search(rest) or _PAST_BEFORE.search(rest):
        return None
    written = list(islice(_AMOUNT.finditer(rest), MAX_ROW_AMOUNTS + 1))
    if len(written) > MAX_ROW_AMOUNTS:
        return []                                            # no row of guidance holds this many amounts
    if _SPREAD.search(_AMOUNT.sub("", rest)):
        return []                                            # a spread that belongs to no amount: the figure is not whole
    first = _AMOUNT.search(rest)
    if first and (not set(re.findall(r"[a-z]+", rest[:first.start()].lower())) <= _ROW_WORDS or _SIGN.search(rest[:first.start()])):
        return []                                            # "up $50 to $60 million", "+$50": a change, not a level
    if any(_AFTER_AMOUNT.match(rest, amount.end()) or _FOREIGN.search(rest[max(0, amount.start() - 4):amount.start()])
           for amount in written):
        return []
    if not set(re.findall(r"[a-z]+", _AMOUNT.sub(" ", rest).lower())) <= _ROW_REST:
        return []                                            # a word in the row that the reader does not know: "through", "ex-TAC"
    header: list[str] = []
    lead: str | None = None
    scale = _scale(label.group("scale"))
    for j in range(i - 1, max(-1, i - 1 - MAX_BACK * 2), -1):
        line = lines[j]
        if _ROW_LABEL.match(_cells(line)[0]):
            break
        stated = _TABLE_SCALE.search(line)
        if stated and scale is None:
            scale = _scale(next(group for group in stated.groups() if group))
        if _is_lead(line):
            line = line[:MAX_LEAD_CHARS]
            if lead is None and (_FORWARD.search(line) or _period(line)):
                lead = line
            if _period(line) or any(_period(cell) for row in header for cell in _cells(row)):
                break
            continue
        if _DATA_ROW.search(line):
            continue
        header.insert(0, line)
        if len(header) >= MAX_BACK:
            break
    header_cells = [cell for row in header for cell in _cells(row) if cell]
    if any(_period(cell) is None and _OTHER_SPAN.search(cell) for cell in header_cells):
        return []                                            # a column for a half year or nine months, which the reader does not tell apart
    periods = [(_period(cell), bool(_FORWARD.search(cell)), cell) for cell in header_cells if _period(cell)]
    in_rows = {cell for row in header if " | " in row for cell in _cells(row) if _period(cell)}
    if in_rows:
        # a heading over the table ("Third Quarter 2026 Outlook") beside columns that name their own periods:
        # the heading is not one of the columns, and is never paired with a figure by its place.
        # A column header broken over two lines is not such a heading: "Q4 FY27" above "Guidance | Full Year FY27",
        # where each row ends with the start of the next column's header.
        broken = all(_period(cell) is None for row in header if " | " in row for cell in _cells(row)[:-1])
        periods = [p for p in periods if p[2] in in_rows or (broken and not p[1])]
    elif any(_period(cell) is None and _ACTUAL.search(cell) for cell in header_cells):
        return []                                            # an "Actual" column that names no period, under a heading that does
    if any(p[0] != "both" for p in periods):
        periods = [p for p in periods if p[0] != "both"]     # a heading over the whole table is not a column
    forward = (any(_FORWARD.search(cell) for cell in header_cells) or bool(lead and _FORWARD.search(lead))
               or any(_FORWARD.search(line) for line in lines[max(0, i - MAX_BACK):i] if len(line) < 80 and " | " not in line))
    found = _amounts(rest, scale)
    if not found or not forward:
        return None
    if len(found) > MAX_ROW_AMOUNTS or any(len(line) < MAX_HEADING_CHARS and (_NOT_WHOLE.search(line) or _FOREIGN_WORD.search(line))
                                           for line in [*header, lead or ""]):
        return []
    if any(_HIGH.search(row) and _LOW.search(row) and _HIGH.search(row).start() < _LOW.search(row).start() for row in header):
        return []                                            # "High | Low": not the order the reader takes a range in
    width = max([_low_high(row) for row in header] + [_low_high(" | ".join(header))], default=0)
    if width and len(found) % width == 0 and all(low == high for low, high in found):
        groups = [[value for value, _ in found[k:k + width]] for k in range(0, len(found), width)]
        if any(group != sorted(group) or group[-1] > MAX_RANGE_RATIO * group[0] for group in groups):
            return []                                        # the columns are not a low and a high
        found = [(group[0], group[-1]) for group in groups]
    wide = [value for value in found if value[0] != value[1]]
    if len(wide) == 1 and all(high < ADJUSTMENT_RATIO * wide[0][0] for low, high in found if low == high):
        found = wide                                         # a reconciliation row: the estimate and what is added to it
    while len(periods) > len(found) and periods[0][1] and periods[0][2] in header:
        periods = periods[1:]                                # "Fiscal 2027 Outlook" over the columns is the title, not one of them
    from_lead = not periods and bool(lead and _period(lead))
    if from_lead:
        periods = [(_period(lead), True, lead)]
    if not periods:
        return None
    if len(periods) == len(found):
        pairs = list(zip(periods, found))
        if any(p[1] for p, _ in pairs) and not all(p[1] for p, _ in pairs):
            pairs = [pair for pair in pairs if pair[0][1]]   # actual figures beside the outlook: the outlook columns only
    elif len({p[0] for p in periods}) == 1 and periods[0][0] in ("Q", "Y"):
        pairs = [(periods[0], value) for value in found]
    else:
        return None
    quote = lines[i] if rest in lines[i].replace(" | ", " ") else f"{lines[i]} {rest}"
    out: list[Candidate] = []
    for (kind, _, cell), value in pairs:
        if kind == "both":
            if len(pairs) == 1 and len(found) == 2:
                both: list[Candidate] = [("Q", found[0], quote, False)]
                known, named = _year_table(lines, i, reported_end, _own_name(lines) if name is None else name, cell)
                if known and _year_fits(cell, reported, reported_end, reported_year, named):
                    both.append(("Y", found[1], quote, False))
                return both
            return None
        if _is_over(cell, reported_end) or (kind == "Q" and not _is_next(cell, reported, only=not from_lead)):
            continue                                         # "three months ended": results, not an outlook
        if _NOT_WHOLE.search(cell) or _FOREIGN_WORD.search(cell):
            continue                                         # "Q3 2026 Consensus", "Q3 2026 Prior Outlook"
        if kind == "Q" and not _fits(cell, reported, reported_end, reported_year):
            continue
        if kind == "Y":
            known, named = _year_table(lines, i, reported_end, _own_name(lines) if name is None else name, cell)
            if not (known and _year_fits(cell, reported, reported_end, reported_year, named)):
                continue
        if kind == "Y" and len(cells) > 1 and len(periods) > len(found) and len({frozenset(_years_named(p[2])) for p in periods}) > 1:
            continue                                         # "Fiscal 2026 | Fiscal 2025" over one amount: which column it is of
        if kind == "Y" and width == 2 and len(found) == 1 and any(re.search(r"\d", other) and not _AMOUNT.search(other) for other in cells[1:]):
            continue                                         # "5% - 7% | $3,100 million", "$3,500 | 3,600": which column the amount is of
        if kind == "Y" and len(cells) == 1 and _cell_left_out(lines, i):
            continue                                         # "$ 108.4 $ 102.9" of the quarter, and under them "At least $420.0" of the year
        if kind == "Y" and len(periods) > 1 and any(_ENDED.search(p[2]) for p in periods):
            continue                                         # beside columns of results, which come in pairs, a place says nothing
        out.append((kind, value, quote, False))
    return out


# ---------- a sentence ----------

_MENTION = re.compile(r"revenue|sales", re.I)
_SENTENCE_LABEL = re.compile(rf"(?<![\w&'/-])(?P<prev>[\w&'/-]{{0,40}})\s*(?P<label>{_LABEL})(?![\w-])(?P<gap>[^$%;]{{0,70}}?)(?=\$)", re.I)
_ALLOWED_PREV = frozenset({
    "", "total", "net", "consolidated", "gaap", "quarter", "expect", "expects", "expected", "of", "generate", "anticipate",
    "anticipates", "our", "company", "a", "forecasting", "the", "that", "report", "its", "for", "quarterly", "delivering", "estimates",
    "is", "worldwide", "increasing", "raising", "projects"})
_WHOLE_YEAR_BEFORE = re.compile(r"\b(?:full|fiscal)[- ](?:fiscal[- ])?year\s*$", re.I)
_PERIOD_PREV = re.compile(r"(?:20)?\d\d|f?q[1-4]|[1-4]q|fy'?\d{2,4}")
_BAD_GAP = re.compile(r"\b(growth|grow|from|less|per|excludes?|excluding|includes?|including|margin|mix|backlog|headwind|tailwind|impact|contribution|recognized|share|decline|increase"
                      r"|revenues?|sales|subscription|bookings|billings|arr|ebitda|income|loss|eps|earnings|expenses?|cash|profit|segment)\b", re.I)
_GAP_WORDS = frozenset("""
    is are will be to of in the a an for at and or we our its it that now currently also still should would
    expected expect expects expecting anticipated anticipate anticipates estimated estimate estimates projected forecast forecasted
    guidance outlook guiding target targeted range ranging between approximately about around roughly
    least minimum more than greater above over excess come coming total totaling reach gaap company this next upcoming period within
    us dollars usd quarter quarters first second third fourth fiscal fy year full three months ending end
    january february march april may june july august september october november december
    jan feb mar apr jun jul aug sep sept oct nov dec""".split())
_GAP_PERIOD = re.compile(r"\d+(?:st|nd|rd|th)?|(?:f?q[1-4]|[1-4]q)(?:'?\d{2,4}|fy\d{2,4})?|fy'?\d{2,4}", re.I)
# right after the amount: words that make it a change, a part, another measure or another currency
# ("$60 million higher", "$40 million from", "$5 billion in China", "$50 million over the second quarter", "$500 million ex-TAC")
_AFTER_AMOUNT = re.compile(
    r"\s*\)?\s*(?:higher|lower|below|above|more|less|greater|sequential\w*|quarter[- ]over[- ]quarter|year[- ]over[- ]year|yoy|qoq"
    r"|increase|decrease|decline|growth|improvement|headwinds?|tailwinds?|impact|benefit|reduction|of|from|per|each|attributable|related|contributed"
    r"|(?:in|for|at|across|within)\s+(?!(?:(?:the|our|its)\s+)?(?:first|second|third|fourth|fiscal|next|coming|upcoming|current|quarter|period"
    r"|mid|f?q[1-4]|[1-4]q|fy|20\d\d|three)))\b"
    r"|\s*,?\s*\(?\s*(?:(?:sequential\w*|over|ahead|beyond|on top|incremental|on an?|excluding|before|absent|withdrawn|cad|aud|canadian|australian"
    r"|if|through|thru|(?:at|in|on)\s+constant|net\s+of|adjusted\s+for|normali[sz]ed"
    r"|ex\s+fx|organically|currency[- ]neutral|in\s+local|pro[- ]forma|after\s+adjusting|assuming\s+constant)\b"
    r"|(?:non-gaap|adjusted)\s*(?:[.,;)]|$)|ex-|[qy]/[qy])"
    r"|\s*\(\s*(?:non-gaap|constant|pro[- ]forma|adjusted|organic)\b|\+(?!\s*\d)", re.I)       # "$500 million+", not the next cell "+11%"
_TO_MOVE = re.compile(r"\s*,?\s*to\s+(?:grow|increase|decline|decrease|rise|fall|improve|expand)\b", re.I)   # "revenue of $480 million to grow"
_PERIOD_AFTER = re.compile(r"\s*,?\s*(?:for|in|during)\s+(?:[a-z-]+\s+){0,4}?(?:three months|quarter|period)\s+end(?:ing|ed|s)?\b[^;]{0,40}",
                           re.I)
_US_DOLLAR = re.compile(r"\bU\.?S\.?\s?\$")
_TAKEN_BACK = re.compile(r"\b(?:withdr[ae]w\w*|suspend\w*|no longer|rescind\w*)\b", re.I)   # anywhere in the sentence: the figure is not guidance
_SIGN = re.compile(r"[+Δ<>≥≤]\s*$")                         # "+$50 million": a change
# another currency: "C$500 million", "amounts are in Canadian dollars"
_FOREIGN = re.compile(r"(?<![A-Za-z])(?!US$)[A-Z]{1,3}$")
_FOREIGN_WORD = re.compile(r"\b(?:CAD|AUD|RMB|Canadian|Australian|renminbi|euros?)\b|[€£¥]")
_FOREIGN_NOTE = re.compile(r"\b(?:all|amounts|figures|expressed|stated|presented|reported|denominated)\b[^.]{0,60}"
                           r"(?:\b(?:Canadian dollars?|Australian dollars?|CAD|AUD|euros?|RMB|renminbi|yen|pounds sterling)\b|[CA]\$)", re.I)

# before the label, in the same sentence: the figure is for a part of the company or is another measure
_PART = re.compile(
    r"\b(?:segments?|divisions?|business units?|constant[- ]currency|pro[- ]forma|organic(?:ally)?|excluding|adjusted|non-gaap|attributable"
    r"|analysts?|consensus|wall street|joint venture|subsidiar\w+|domestically|internationally|scenario|if|absent|without"
    r"|long[- ](?:term|range)|last year'?s|prior[- ]year|year[- ]ago|lapping)\b|\bcosts?\s+of\s*$"
    r"|\b(?:for|in|from|of|at|within)\s+(?:the|our|its)\s+[\w&' -]{1,40}?\b(?:business|group|region|market|unit|franchise|brand|platform)(?:es|s)?\b", re.I)
# "In North America, we expect", "For Cloud,", "At Acme Health,", "In the U.S.,": a name after the preposition, not a period
_PLACE = re.compile(r"\b(?:[Ii]n|[Ff]or|[Aa]t|[Ww]ithin)\s+(?:the\s+|our\s+)?"
                    r"(?!(?:Q[1-4]|[1-4]Q|FY|F?Q|Fiscal|The|Our|Total|First|Second|Third|Fourth|Company|Full|Year|Quarter|Three|GAAP"
                    r"|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b)[A-Z][\w.&-]*")
_LEAD_IN = re.compile(r"^[^A-Za-z]{0,4}([A-Z][^:]{0,40}):\s")                       # "Cloud: For the third quarter, we expect"
# a period of the sentence's own that is not a quarter: it does not take the quarter of the heading above it
_OTHER_PERIOD = re.compile(r"\b(?:year|annual\w*|half|remainder|rest of|months?|20\d\d|fy\s?'?\d{2,4}|h[12]|[12]h\s?'?\d{0,4}|quarters"
                           r"|through|long[- ](?:term|range))\b", re.I)
_YEAR_COMPARISON = re.compile(r"year[- ]over[- ]year|(?:prior|last|previous)[- ]year|year[- ]ago|year[- ]to[- ]date", re.I)
_CEILING = re.compile(r"\b(up to|at most|no more than|not more than|below|under|as much as|a maximum of|maximum of)\b", re.I)
_FLOOR = re.compile(r"\b(at least|a minimum of|minimum of|more than|greater than|above|over|in excess of)\b", re.I)
_PAST = re.compile(r"\b(was|were|grew|delivered|(?<!as-)(?<!as )reported|exceed\w*|totaled|achieved|beat\w*|came in|increased|decreased|declined|rose|fell"
                   r"|had (?:expected|guided|anticipated|forecast\w*|projected)|would have|called for|withdr[ae]w\w*|suspend\w*)\b", re.I)
_PAST_BEFORE = re.compile(r"\b(compared (?:to|with)|versus|vs\.?|prior guidance|previous(?:ly)?|record)\b", re.I)
_SHARE_OF = re.compile(r"(?:%|percent(?:age)?)\s+of\s*$", re.I)
_SPLIT = re.compile(r"(?<=[.;:!?])\s+(?=[\"“A-Z])|(?<=;)\s+|\s+(?=[•●○◦■▪])")
_LEVEL = re.compile(r"\bto (?:increase|decrease|grow|decline) to\b|\bfrom continuing operations\b", re.I)   # words of the gap that change nothing
_SAYS_FUTURE = re.compile(r"\b(?:is|are) expected\b|\bto be\b", re.I)
_BULLET = re.compile(r"^[•●◦○■▪·oO\-*\s]*$")
# a range, a spread, a floor or a ceiling that the amount rule did not take in: the figure alone would not be what the company said
_UNREAD_RANGE = re.compile(r"\s*,?\s*\(?\s*(?:\+/-|±|plus or minus|plus/minus|\+ or -|\+|to\s+\$|-\s*\$|through\b|thru\b|give or take\b|within\b"
                           r"|(?:and\s+)?up\s+to\b|to\s+as\b|with\s+(?:upside|potential)\b|and\s+as\s+(?:much|high)\b|/\s*\$|~|at\s+(?:best|most|a\s+maximum)\b"
                           r"|(?:and|or)\s+(?:potentially\s+|possibly\s+)?(?:up\s+to|as\s+(?:much|high))\b|possibly\b|potentially\b|ranging\b|rising\b"
                           r"|going\b|low\s+end\b|the\s+low\b|and\s+up\b|plus\b|-plus\b"
                           r"|or\s+(?:more|less|higher|lower|greater|above|below|better)\b)", re.I)
PAST_WINDOW = 40              # a past-tense word this far after the amount still makes the sentence about the past


def _context(lines: list[str], i: int, reported_end: int | None = None) -> tuple[str | None, bool]:
    """The nearest line above that names a period, and whether it or the lines right above it speak of the future."""
    for j in range(i - 1, max(-1, i - 1 - MAX_BACK * 2), -1):
        line = lines[j]
        if len(line) >= 220:
            return None, False             # a paragraph in between: what is above it is about something else
        if _BULLET.match(line) or _HAS_MONEY.search(line):
            continue
        if _period(line):
            above = [text for text in lines[max(0, j - 3):j + 1] if len(text) < 300]
            return line, not _is_over(line, reported_end) and any(_FORWARD.search(text) for text in above)
    return None, False


_YEAR_AFTER = re.compile(r"\s*,?\s*(?:for|in|during|by|through)\b[^,;()]{0,45}", re.I)      # "of $4.0 billion for fiscal year 2027"
_INTRODUCES = re.compile(r"\b(?:following|as follows|below)\b|:$", re.I)
# what a sentence that gives the company's own figure for a full year says before the figure, beside the name of the company
_YEAR_HEAD_WORDS = frozenset("""
    year full fiscal fy calendar the a an of for in to is are be will its our we it that this and as at
    now currently still also more than least greater above approximately about around roughly between range
    expects expect expected expecting anticipates anticipate anticipated anticipating forecasts forecast forecasting estimates estimate estimated
    projects projected projecting guidance outlook
    raises raising raised increases increasing increased updates updating updated tightens tightening narrows narrowing reaffirms reaffirming
    reaffirmed reiterates reiterating reiterated maintains maintaining lowers lowering lowered continues continue
    company management total net gaap consolidated revenue revenues sales report result finish higher lower upper toward towards bottom top
    end ending high low midpoint mid point us usd dollars s""".split())
MAX_OVER_CHARS = 80
MAX_ITEM_NAME_CHARS = 30
_LEAD_HEAD_WORDS = _YEAR_HEAD_WORDS | _LEAD_EXTRA
_LEAD_WORDS = _LEAD_HEAD_WORDS | _LEAD_TAIL_WORDS            # every word a line that leads in guidance is made of
_OVER_WORDS = _LEAD_WORDS | _METRIC_WORDS | frozenset("summary overview results highlights press release recent key commentary assumptions immediate exhibit document".split())
_TABLE_LEAD_WORDS = _LEAD_WORDS | _METRIC_WORDS | _TABLE_WORDS | frozenset("""table tables summarizes summarized outlines outlined sets set forth
    shown presented reflects reflect assumes assume ranges targets expectations selected certain measures also remains unchanged
    which by used internally include includes excludes exclude estimates estimate stock based compensation amortization acquired intangible
    assets related costs items please see section release statements may differ materially actual additional factors impact ability
    achieve meet with from on reports indicated indications subject change business ending targeting continuing operations""".split())
_RANGE_REST = re.compile(r"\s*(?:(?:to|and|-|–)\s*\$?\s*[\d.,]+\s*(?:million|billion|mm|bn|[mb])?\b)?", re.I)
# what may follow the figure: the end of the sentence, or a clause that describes the figure or goes on to another measure
_YEAR_PHRASE = re.compile(r"\s*,?\s*(?:for|in|during)\s+(?:the\s+)?(?:(?:(?:full|fiscal|calendar)[- ])*(?:year\s+)?(?:fy\s*)?'?(?:20)?\d\d\b"
                          r"|(?:(?:full|fiscal)[- ])+year\b|year\b)", re.I)
_TAIL = re.compile(r"\s*\)?\s*(?:$|[.;:]|,?\s*\(?\s*(?:compared|representing|which\s+(?:includes?|represents?|would|reflects?|implies|is|equates)"
                   r"|and\s+(?:adjusted|non-gaap|gaap|net|eps|earnings|operating|free|diluted|capital|gross|total|subscription|ebitda|income|cash|its|an?|revenue|pro[- ]forma"
                   r"|(?:management|the\s+company|we)\s+(?:also\s+)?(?:expects?|projects?|anticipates?)\s+(?!\$))"
                   r"|for\s+(?:adjusted|non-gaap|gaap|net|operating|diluted|eps|earnings|free)"
                   r"|(?:non-gaap|gaap|adjusted\d*|net)\s+(?:adj\w*\.?\s+)?(?:ebitda|eps|earnings|operating|income|diluted|gross|free|net|margin|loss|profit|cash)"
                   r"|growth|up|down|including|an?|at\s+the|reflecting|prev|previous(?:ly)?|or|versus|vs)\b)", re.I)
_POINTS_BACK = re.compile(r"\W*(?:this|that|these|those|it|which)\b", re.I)
_TO_NEW = re.compile(r"\b(?:to|expects?|expecting|expected|anticipat\w+|now|range|between|is|are|be)\b", re.I)
_CHANGED = re.compile(r"\b(?:rais|increas|updat|reaffirm|reiterat|lower|narrow|tighten|revis|maintain|boost|lift)(?:es|ed|ing|s)?\b", re.I)
_LEADS = re.compile(r"\b(?:expects?|anticipates?|forecasts?|projects?|estimates?|following|follows|below|is|are|include|includes|of)\b", re.I)


def _leads_in(lines: list[str], i: int, named: str, own: bool, name: frozenset[str], ranged: bool = False) -> bool:
    """May `named`, which names a full year and is not the sentence of the figure, say which period the figure of line `i` is for.

    It is a heading the reader knows, or a sentence that leads in the company's guidance; it may open the line of
    the figure itself ("Full Year 2027: ..."). A sentence that does not end with a colon leads in a list when it
    says so ("the following guidance"), when the item speaks of the future in its own words (`own`), or when it
    stands right under a heading of an outlook; it is not itself an item of a list. Between it and the figure
    stand only items of that list, and a line that leads them in ("The Company expects:").
    """
    heading = _is_heading(named)
    if not heading and not _is_lead_in(named, name):
        return False
    above = lines[max(0, i - MAX_BACK * 2):i]
    if named not in above:
        return heading or named.endswith(":")                # it opens the line of the figure itself: "Full Year 2027: ..."
    at = len(above) - 1 - above[::-1].index(named)
    under_outlook = bool(at and _is_heading(above[at - 1]) and _FORWARD.search(above[at - 1]))
    if not heading and _CHANGED.search(named) and not _LEADS.search(named) and not under_outlook and not ranged:
        return False                                         # "Raising Full Year 2026 Guidance:" over the results of the quarter
    if not heading and not named.endswith(":"):
        if named[:1] in _BULLETS or not (own or _INTRODUCES.search(named) or under_outlook):
            return False
    for j in range(i - 1, max(-1, i - 1 - MAX_BACK * 2), -1):
        line = lines[j]
        if line == named:
            return True
        if _BULLET.match(line) or _HAS_MONEY.search(line) or (line[:1] in _BULLETS and not line.endswith(":")):
            if (not re.search(r"\d", line) and len(line) <= MAX_ITEM_NAME_CHARS and re.search(r"[A-Za-z]{3}", line)
                    and not _made_of(_words(line), _OVER_WORDS, name)):
                return False                                 # "• Cloud": the items under it are of Cloud
            continue                                         # an item of the list
        if not (line.endswith(":") and _GUIDES.search(line) and _is_lead_in(line, name)):
            return False
    return False


def _year_sentence(lines: list[str], i: int, sentence: str, named: str, end: int, before: str, reported: int | None,
                   reported_end: int | None, reported_year: int | None, name: frozenset[str], ranged: bool = False) -> bool:
    """May the figure that ends at `end` in `sentence` be the company's guidance for the full year it is guiding now.

    `named` is what says the figure is of a full year: the sentence itself, or a line above it. `before` is what
    the sentence says up to the figure: it must be made of words such a sentence is made of, and of the name of
    the company, so that "Cloud is expected to deliver", "TSMC forecasts" and "we do not expect" are not read.
    What follows the figure must describe it or go on to another measure, and may not name a later year.
    """
    said = _words(before)
    if (_OLD_GUIDANCE.search(before) or _NOT_OURS.search(before) or _OTHER_YEAR.search(sentence) or _said_before(before, name)
            or not said <= _YEAR_HEAD_WORDS | name):
        return False
    if (said & name) - _YEAR_HEAD_WORDS and not said & getattr(name, "first", name):
        return False                                         # "International is expected to report": a part of Acme International
    if _POINTS_BACK.match(before):
        return False                                         # "This is expected to result in": of what the sentence before spoke of
    changed = list(islice(_CHANGED.finditer(before), 40))
    if changed and not _TO_NEW.search(before, changed[-1].end()):
        return False                                         # "raising our guidance of $3.5 billion": the figure it is raised from
    rest = _RANGE_REST.match(sentence, end).end()
    phrase = _YEAR_PHRASE.match(sentence, rest)              # "of $4.0 billion for fiscal year 2027": then the same tail
    if not _TAIL.match(sentence, phrase.end() if phrase else rest):
        return False
    if reported_year is not None and any((year - reported_year - (reported == 4)) % 100 in range(1, 50) for year in _years_named(sentence[end:])):
        return False                                         # "..., which we expect to reach in 2028"
    if reported_end is not None and any(_days(day) <= reported_end for day in _DATE.finditer(_ENDS_ON.sub(" ", before))):
        return False                                         # "As of April 30, 2026, the Company expects": said before this quarter
    for line in lines[max(0, i - MAX_BACK):i][::-1]:         # the nearest short line above, past paragraphs and items of a list
        if _NAME_LINE.match(line[:OPENING_LINE_CHARS]):
            break                                            # the headline: over it stands nothing of the announcement
        if (len(line) > MAX_OVER_CHARS or " | " in line or _HAS_MONEY.search(line) or line.endswith(".") or _BULLET.match(line)
                or (line[:1] in _BULLETS and not line.endswith(":")) or line[:1] == "(" or re.search(r"\d\s?%", line)
                or (" " not in line and re.search(r"\d", line))):
            continue
        if not (_is_heading(line) or _made_of(_words(line), _OVER_WORDS, name)):
            return False                                     # "Cloud", "Cloud:", "Zylora joint venture": the figure is of what it names
        break
    above = _years_above(lines, i, name, reported_end)
    if above == NO_YEAR:
        return False
    if named is sentence:
        after = _YEAR_AFTER.match(sentence, end)             # a year right after the figure is the year of the figure
        own = sentence[:end] + (after.group(0) if after else "")
        if _period(own) in ("Y", "both"):
            return _year_fits(own, reported, reported_end, reported_year, above)
        # "revenue of $900 million and full year EPS of $3.00": the year is of another measure, the heading above says the period
        named = _context(lines, i, reported_end)[0] or ""
        if _period(named) != "Y":
            return False
    if not _year_fits(named, reported, reported_end, reported_year, above) or _years_named(sentence[:end]) - _years_named(named) - above:
        return False
    # under a heading, the figure is guidance by the word of the heading or by its own: results stand under headings too
    own = bool(_FORWARD.search(sentence))
    return _leads_in(lines, i, named, own, name, ranged) and (own or bool(_FORWARD.search(named)))


def _plain_gap(gap: str) -> bool:
    """True when every word between the label and the amount is one of the few that leave the amount a level of revenue."""
    return all(word in _GAP_WORDS or _GAP_PERIOD.fullmatch(word) for word in re.findall(r"[\w']+", gap.lower()))


def _sentence_candidates(lines: list[str], i: int, reported: int | None, reported_end: int | None = None,
                         reported_year: int | None = None, name: frozenset[str] | None = None) -> list[Candidate]:
    out: list[Candidate] = []
    line = lines[i].replace(" | ", " ")
    if lines[i].count(" | ") >= 2 and _ROW_LABEL.match(_cells(lines[i])[0]):
        written = _amounts(line, None)
        if written is None or len(set(written)) > 1:
            return out                                       # a row of different amounts is a table, not a sentence
    if line.endswith(("of", "be", "between", "of:", "be:", "between:")) and i + 1 < len(lines) and lines[i + 1].startswith("$"):
        line = f"{line.rstrip(':')} {lines[i + 1].replace(' | ', ' ')}"
    parts = _SPLIT.split(line)
    for k, sentence in enumerate(parts):
        if len(sentence) > MAX_SENTENCE_CHARS:
            continue
        for match in _SENTENCE_LABEL.finditer(sentence):
            if _SHARE_OF.search(sentence[:match.start("label")]):          # "as a % of revenue"
                continue
            prev = match.group("prev").lower().strip("•●")
            if prev == "year" and _WHOLE_YEAR_BEFORE.search(sentence[:match.start("label")]) and _period(sentence) == "Y":
                prev = ""                              # "full year total revenue": the year is the period, not another measure
            if prev not in _ALLOWED_PREV and not _PERIOD_PREV.fullmatch(prev):
                continue
            first = _AMOUNT.match(sentence, match.end())
            if not first:
                continue
            gap = _LEVEL.sub("", match.group("gap"))
            # "is expected to be $X, up 9% reported": after such a verb, what follows the amount describes it
            window = 0 if _SAYS_FUTURE.search(gap) else PAST_WINDOW
            if (_BAD_GAP.search(gap) or _CEILING.search(gap) or _PAST.search(sentence[:first.end() + window])
                    or _PAST_BEFORE.search(sentence[:match.end()])):
                continue
            head = sentence[:match.start("label")]
            if not _plain_gap(gap) or _AFTER_AMOUNT.match(sentence, first.end()) or _PART.search(head) or _PLACE.search(head):
                continue
            if (_SIGN.search(gap) or _FOREIGN.search(sentence[:first.start()]) or _TO_MOVE.match(sentence, first.end())
                    or _TAKEN_BACK.search(sentence)):
                continue
            lead_in = _LEAD_IN.match(sentence) or (_LEAD_IN.match(parts[k - 1] + " ") if k and parts[k - 1].endswith(":") else None)
            if lead_in and not (_period(lead_in.group(1)) or _FORWARD.search(lead_in.group(1)) or _MENTION.search(lead_in.group(1))):
                continue                               # "Cloud: ...": the sentence is about what the lead-in names
            # a quarter named before the figure, or right after it ("of $480 million in Q2"), is the quarter of the figure
            around = f"{head} {gap}"                   # "revenue in the fourth quarter of $320 million": the gap names it too
            if re.match(r"\s*(?:in|for|during)\b", sentence[first.end():]):
                around += " " + sentence[first.end():first.end() + 30]
            if not _is_next(around, reported, only=True):
                continue
            if any(len(text) < MAX_HEADING_CHARS and " | " not in text and _NOT_WHOLE.search(text) for text in lines[max(0, i - 3):i]):
                continue                               # under a heading such as "Cloud Segment Outlook"
            ends = _PERIOD_AFTER.match(sentence, first.end())
            if ends and not _fits(ends.group(0), reported, reported_end, reported_year):
                continue                               # "of $320 million for the three months ending December 31, 2026"
            value = _amounts(first.group(0), None)
            if not value or (first.group("point") and _UNREAD_RANGE.match(sentence, first.end())):
                continue
            named: str | None = sentence
            forward = bool(_FORWARD.search(sentence))
            if _period(sentence) is None:
                if _OTHER_PERIOD.search(_YEAR_COMPARISON.sub(" ", _DATE.sub(" ", sentence[:first.end() + PAST_WINDOW]))):
                    continue                           # "for the year", "in the second half": not the heading's quarter
                before = parts[k - 1] if k and len(parts[k - 1]) < 160 and not _HAS_MONEY.search(parts[k - 1]) else ""
                if _period(before):                    # "Q4 2026 • We expect ..." on one line
                    named, forward = before, forward or bool(_FORWARD.search(before))
                else:
                    named, above_forward = _context(lines, i, reported_end)
                    forward = forward or above_forward
            elif not forward:
                forward = _context(lines, i, reported_end)[1]
            period = _period(named) if named else None
            if period == "Q" and not _is_next(named, reported, only=False):
                continue
            if named is not sentence and named and _NOT_WHOLE.search(named):
                continue
            # in the sentence itself only what stands before the figure names its quarter: after it come comparisons
            if period == "Q" and not _fits(sentence[:first.end()] if named is sentence else named, reported, reported_end, reported_year):
                continue
            if period == "Y" and not _year_sentence(lines, i, sentence, named, first.end(), f"{head} {gap}", reported, reported_end,
                                                    reported_year, _own_name(lines) if name is None else name,
                                                    ranged=value[0][0] != value[0][1]):
                continue
            if period in ("Q", "Y") and forward:
                low, high = value[0]
                out.append((period, value[0], sentence.strip(), low == high and bool(_FLOOR.search(gap))))
    return out


# ---------- the document ----------

def _digits(amount: int) -> int:
    """How many digits of a whole amount were written: 3 for 22,900,000,000."""
    return len(str(amount).rstrip("0"))


def same_when_rounded(rounded: float, exact: float) -> bool:
    """Is `rounded` what `exact` becomes when written with as few digits as `rounded` has."""
    rounded, exact = round(rounded), round(exact)
    if rounded <= 0 or exact <= 0:
        return False
    step = 10 ** (len(str(rounded)) - _digits(rounded))      # one unit of the last digit that was written
    return abs(exact - rounded) * 2 <= step

def read_year_guidance(document: str, reported: int | None = None, period_end: str | None = None,
                       filed: str | None = None) -> Guidance | Refusal:
    """The revenue guidance for the full fiscal year the company is guiding now: the year the reported quarter
    belongs to, and the next one after a fourth quarter. Read by the same rules as the quarter (`read_guidance`),
    from the figures the announcement gives for a full year."""
    return _read(document, reported, period_end, filed, "Y")


def read_guidance(document: str, reported: int | None = None, period_end: str | None = None,
                  filed: str | None = None) -> Guidance | Refusal:
    """The revenue guidance for the quarter after the one the announcement reports.

    `reported` is the fiscal quarter (1 to 4) the announcement reports, when the caller knows it from
    the company's filings. The opening of the announcement must then name that quarter, if it names
    any. Without it the quarter is the one the opening names most often.
    `period_end` is the day the reported quarter ended and `filed` the day the announcement was filed
    ("2026-09-30"), when the caller knows them: a quarter the announcement names with the day it ends
    is read only when that day is one quarter after the reported one.
    """
    return _read(document, reported, period_end, filed, "Q")


def _read(document: str, reported: int | None, period_end: str | None, filed: str | None, wanted: str) -> Guidance | Refusal:
    if not isinstance(document, str) or len(document) > MAX_DOCUMENT_CHARS:
        return Refusal(TOO_LARGE)
    lines = [_US_DOLLAR.sub("$", line) for line in lines_of(document)]         # "US$500 million to US$520 million" is one range
    if sum(len(_MENTION.findall(line)) for line in lines) > MAX_MENTIONS:
        return Refusal(TOO_LARGE)
    opening = _opening_quarters(lines)
    if reported is None:
        reported = max(sorted(set(opening)), key=opening.count) if opening else None
    elif type(reported) is not int or reported not in (1, 2, 3, 4) or (opening and reported not in opening):
        return Refusal(QUARTER_UNCLEAR)
    if any(_FOREIGN_NOTE.search(line[:MAX_LINE_CHARS]) for line in lines[:REPORTED_END_LINES]):
        return Refusal(NOT_FOUND)                            # the amounts of the announcement are in another currency
    reported_end, reported_year = _reported_end(lines, period_end, filed), _opening_year(lines, reported)
    name = _own_name(lines)                                  # once for the document: every figure of a year is held against it
    figures: list[tuple[tuple[int, int], str, bool]] = []        # of the period wanted: a quarter or a year
    for i in range(len(lines)):
        table = _table_candidates(lines, i, reported, reported_end, reported_year, name)
        for kind, (low, high), quote, floor in (table if table is not None
                                                else _sentence_candidates(lines, i, reported, reported_end, reported_year, name)):
            if kind == wanted:
                figures.append(((round(low), round(high)), quote, floor))
    if not figures:
        return Refusal(NOT_FOUND)
    ranges = sorted({value for value, _, _ in figures})
    widest = max(ranges, key=lambda r: r[1] - r[0])
    if widest[0] != widest[1]:
        middle = (widest[0] + widest[1]) / 2
        for low, high in ranges:           # a single figure may repeat the middle of the range, nothing else may differ
            if (low, high) != widest and not (low == high and abs(low - middle) <= 0.005 * middle):
                return Refusal(DISAGREE)
    else:                                   # single figures only: the one written most exactly, if the others are it rounded
        widest = max(ranges, key=lambda r: _digits(r[0]))
        if any(not same_when_rounded(low, widest[0]) for low, _ in ranges):
            return Refusal(DISAGREE)
        if any(len({value for value, quote, _ in figures if quote == text}) > 1 for _, text, _ in figures):
            return Refusal(DISAGREE)           # two figures in one row or sentence: a low and a high, not a rounding
    same = [(quote, floor) for value, quote, floor in figures if value == widest]
    quote = " ".join(same[0][0].replace(" | ", " ").split())[:MAX_QUOTE_CHARS]
    return Guidance(float(widest[0]), float(widest[1]), quote, floor=any(floor for _, floor in same))
