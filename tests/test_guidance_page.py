"""The "guidance for the next quarter" block on the summary page: what it shows in each state, what
it never shows, and how it is stored with a saved analysis.

The company is the NVDA fixture (second quarter of fiscal 2027, revenue of 96.22 billion) with a
results announcement of 25.8.2026. The announcement is written for each test, so every number on
the page can be checked by hand; the real announcements are in test_guidance_corpus.py.
"""
import copy
import json
import re

import pytest

from backend import sec_client
from backend.accounts import pack_snapshot, unpack_snapshot
from backend.app import create_app
from backend.sec_client import SecClient
from backend.views import build_guidance_view, clean_guidance_view
from tests.conftest import FakeResponse, FakeSession, NVDA_CIK, StubSupabase, TEST_SECRET, TEST_UA, TICKERS
from tests.test_accounts import BrowserClient, main_of, saved_page, sign_up
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, text_of
from tests.test_reaction_page import ANNOUNCED, Finnhub, Tiingo, frozen_today, submissions_with  # noqa: F401

FOLDER = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000070"
INDEX = f"{FOLDER}/0001045810-26-000070-index-headers.html"
EXHIBIT = f"{FOLDER}/q2fy27pr.htm"
SECOND = f"{FOLDER}/q2fy27cfo.htm"
OPENING = "<p>NVIDIA Announces Financial Results for Second Quarter Fiscal 2027</p>" + "<p>Data center demand stayed strong.</p>" * 40


def index_of(*names):
    documents = "".join(f"<DOCUMENT>\n<TYPE>EX-99.{n}\n<FILENAME>{name}\n</DOCUMENT>\n" for n, name in enumerate(names, 1))
    return f"<SEC-HEADER></SEC-HEADER>\n<DOCUMENT>\n<TYPE>8-K\n<FILENAME>nvda-20260825.htm\n</DOCUMENT>\n{documents}"


def release(*sentences, opening=OPENING):
    outlook = "".join(f"<li>{sentence}</li>" for sentence in sentences)
    return (f"<html><body>{opening}<p>Outlook</p><p>NVIDIA's outlook for the third quarter of fiscal 2027 is as follows:</p>"
            f"<ul>{outlook}</ul></body></html>")


LOWER = release("Revenue is expected to be $80.0 billion, plus or minus 2%.")
HIGHER = release("Revenue is expected to be $110.0 billion, plus or minus 2%.")


def site(nvda_submissions, nvda_facts, nvda_announced, document=LOWER, routes=None, **kwargs):
    """(the app, the SEC session): the fixture with the announcement, the year-ago quarter on EDGAR, and its exhibits."""
    facts = copy.deepcopy(nvda_facts)
    gaap = facts["facts"]["us-gaap"]
    for tag, entries in nvda_announced["year_ago_facts"].items():
        gaap.setdefault(tag, {"units": {}})["units"].setdefault("USD", []).extend(copy.deepcopy(entries))
    if routes is None:
        routes = {INDEX: FakeResponse(200, content=index_of("q2fy27pr.htm").encode()),
                  EXHIBIT: FakeResponse(200, content=document.encode("utf-8"))}
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, submissions_with(nvda_submissions, ANNOUNCED)),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, facts), **routes})
    client = SecClient(TEST_UA, session=session, min_interval=0)
    return create_app(client, finnhub=Finnhub(), tiingo=Tiingo(), **kwargs), session


def page(*args, **kwargs):
    app, _ = site(*args, **kwargs)
    resp = app.test_client().get("/summary/NVDA")
    assert resp.status_code == 200
    return text_of(resp)


def block(html: str) -> str:
    found = re.search(r'<div class="guide" id="guidance".*?</div>\s*(?=<div class="say-sides">)', html, re.S)
    assert found, "the guidance block is not on the page"
    return found.group(0)


def plain(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def point(html: str) -> str | None:
    found = re.search(r'<li class="say-item" data-point="guidance">.*?</li>', html, re.S)
    return found.group(0) if found else None


# ---------- what the block shows ----------

def test_guidance_below_the_reported_quarter_of_a_growth_company_is_emphasised(nvda_submissions, nvda_facts, nvda_announced):
    html = page(nvda_submissions, nvda_facts, nvda_announced)
    shown = block(html)
    assert 'data-status="found" data-flag="yes"' in shown and "<h3>צפי החברה לרבעון הבא</h3>" in shown
    text = plain(shown)
    assert "הכנסות של 78.4 עד 81.6 מיליארד דולר" in text
    assert "אמצע הטווח 80 מיליארד דולר, מול 96.22 מיליארד דולר ברבעון שדווח" in text
    assert re.search(r'say-value bad"><span class="arrow" aria-hidden="true">▼</span> 16\.9%</bdi><span class="sr-only">ירידה</span>', shown)
    assert "מול הרבעון המקביל אשתקד" in text and "57.01 מיליארד דולר ברבעון שהסתיים ב- 26.10.2025" in text
    assert re.search(r'say-value neutral"><span class="arrow" aria-hidden="true">▲</span> 40\.3%', shown)
    assert '<q class="guide-quote" dir="ltr" lang="en">Revenue is expected to be $80.0 billion, plus or minus 2%.</q>' in shown
    assert "מתוך הודעת התוצאות שהוגשה ל-SEC ב- 25.08.2026 ." in text
    assert f'<a href="{EXHIBIT}" target="_blank" rel="noopener noreferrer">הודעת התוצאות באתר SEC ↗</a>' in shown
    # and it is one of the points to check, with the context that makes it matter
    item = point(html)
    assert item and '<a class="say-row" href="#guidance">' in item and "צופה ירידה בהכנסות" in item
    said = plain(item)
    assert "הצפי לרבעון הבא נמוך ב-16.9% מההכנסות של הרבעון שדווח." in said
    assert "ולחברה שצומחת בקצב כזה צפי לירידה שובר את הנחת הצמיחה." in said
    assert html.index('id="guidance"') < html.index('data-point="guidance"')


def test_guidance_above_the_reported_quarter_is_a_plain_line(nvda_submissions, nvda_facts, nvda_announced):
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=HIGHER)
    shown = block(html)
    assert 'data-status="found"' in shown and "data-flag" not in shown and "say-value bad" not in shown
    assert "הכנסות של 107.8 עד 112.2 מיליארד דולר" in plain(shown)
    assert re.search(r'say-value neutral"><span class="arrow" aria-hidden="true">▲</span> 14\.3%</bdi><span class="sr-only">עלייה</span>', shown)
    assert point(html) is None and "צופה ירידה בהכנסות" not in html


AROUND = release("Revenue is expected to be $95.0 billion, plus or minus 2%.")      # 93.1 to 96.9, against 96.22 reported


def test_a_range_that_the_reported_quarter_lies_inside_is_not_emphasised_and_is_a_point_to_follow(
        nvda_submissions, nvda_facts, nvda_announced):
    # Guy, 22.12.2026: "the middle of the range can mislead, because the guidance aims higher too"
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=AROUND)
    shown = block(html)
    assert 'data-status="found" data-flag="near"' in shown and "say-value bad" not in shown
    assert re.search(r'say-value neutral"><span class="arrow" aria-hidden="true">▼</span> 1\.3%', shown)
    text = plain(shown)
    assert "אמצע הטווח 95 מיליארד דולר, מול 96.22 מיליארד דולר ברבעון שדווח, והקצה העליון של הטווח גבוה ממנו ב- 0.7%" in text
    item = point(html)
    assert item and '<a class="say-row" href="#guidance">' in item and "צופה הכנסות סביב הרבעון שדווח" in item
    said = plain(item)
    assert "הצפי לרבעון הבא נע בין ירידה של 3.2% לעלייה של 0.7% מול ההכנסות של הרבעון שדווח." in said
    # what to follow in the next report is asked once, by the card of the next report, and not inside the point
    assert "בדוח הבא" not in said and "האם החברה עומדת בצפי, בכמה, ומה הצפי להמשך?" in plain(html)
    assert "צופה ירידה בהכנסות" not in html and "שובר את הנחת הצמיחה" not in html


def test_a_range_whose_top_is_under_the_reported_quarter_is_emphasised(nvda_submissions, nvda_facts, nvda_announced):
    html = page(nvda_submissions, nvda_facts, nvda_announced,
                document=release("Revenue is expected to be $94.0 billion, plus or minus 2%."))      # 92.12 to 95.88
    shown = block(html)
    assert 'data-flag="yes"' in shown and point(html) is not None and "צופה ירידה בהכנסות" in html
    assert re.search(r'say-value bad"><span class="arrow" aria-hidden="true">▼</span> 2\.3%', shown)
    assert "הקצה העליון" not in shown and "סביב הרבעון שדווח" not in html


def slower(nvda_announced, year_ago_quarter=92e9):
    """The same fixture with a larger quarter a year earlier: guidance above the reported quarter is then little growth."""
    recorded = copy.deepcopy(nvda_announced)
    for entry in recorded["year_ago_facts"]["Revenues"]:
        if (entry["start"], entry["end"]) == ("2025-07-28", "2025-10-26"):
            entry["val"] = year_ago_quarter
    return recorded


SLOWER = release("Revenue is expected to be $100.0 billion, plus or minus 2%.")


def test_guidance_that_drops_a_growth_company_under_double_digit_growth_is_emphasised(nvda_submissions, nvda_facts, nvda_announced):
    html = page(nvda_submissions, nvda_facts, slower(nvda_announced), document=SLOWER)
    shown = block(html)
    assert 'data-status="found" data-flag="slower"' in shown
    # the line against the reported quarter is a plain rise; the emphasis is on the line against a year earlier
    assert re.search(r'say-value neutral"><span class="arrow" aria-hidden="true">▲</span> 3\.9%</bdi><span class="sr-only">עלייה</span>', shown)
    assert "92 מיליארד דולר ברבעון שהסתיים ב- 26.10.2025" in plain(shown)
    assert re.search(r'say-value bad"><span class="arrow" aria-hidden="true">▲</span> 8\.7%</bdi><span class="sr-only">עלייה</span>', shown)
    item = point(html)
    assert item and '<a class="say-row" href="#guidance">' in item and "צופה האטה בצמיחה" in item
    said = plain(item)
    assert "הצפי לרבעון הבא גבוה ב-8.7% מההכנסות של הרבעון המקביל אשתקד." in said
    assert "ברבעון שדווח ההכנסות יותר מהוכפלו, ולחברה שצומחת בקצב כזה מעבר לצמיחה חד-ספרתית שובר את הנחת הצמיחה." in said
    assert "צופה ירידה בהכנסות" not in html
    for word in FORBIDDEN_WORDS:
        assert word not in html, word
    assert "—" not in shown and "—" not in item


def test_guidance_that_keeps_double_digit_growth_over_a_year_earlier_is_a_plain_line(nvda_submissions, nvda_facts, nvda_announced):
    html = page(nvda_submissions, nvda_facts, slower(nvda_announced, 90e9), document=SLOWER)       # up 11.1% on a year earlier
    shown = block(html)
    assert "data-flag" not in shown and "say-value bad" not in shown and point(html) is None


def test_a_single_figure_and_a_floor(nvda_submissions, nvda_facts, nvda_announced):
    single = block(page(nvda_submissions, nvda_facts, nvda_announced,
                        document=release("Revenue is expected to be approximately $101.5 billion.")))
    assert "הכנסות של 101.5 מיליארד דולר" in plain(single) and "אמצע הטווח" not in single
    assert "מול 96.22 מיליארד דולר ברבעון שדווח" in plain(single)
    floor = block(page(nvda_submissions, nvda_facts, nvda_announced, document=release("Revenue at least $90.25 billion")))
    assert "הכנסות של לפחות 90.25 מיליארד דולר" in plain(floor) and "data-flag" not in floor and "say-value bad" not in floor


@pytest.mark.parametrize("document, status, text", [
    (release("Gross margin is expected to be 72.0%, plus or minus 50 basis points."), "none", "לא נמצא צפי להכנסות של הרבעון הבא."),
    (release("Revenue is expected to be $80.0 billion, plus or minus 2%.", "Revenue of $70.0 billion to $72.0 billion for the third quarter is expected."),
     "unclear", "לא נמצא צפי חד-משמעי להכנסות של הרבעון הבא, ולכן לא מוצג מספר."),
    (release("Revenue is expected to be $8.0 billion, plus or minus 2%."), "unclear", "לא נמצא צפי חד-משמעי להכנסות של הרבעון הבא, ולכן לא מוצג מספר."),
    (release("Revenue is expected to be approximately $96.2 billion."), "unclear", "לא נמצא צפי חד-משמעי להכנסות של הרבעון הבא, ולכן לא מוצג מספר."),
    (release("Revenue is expected to be $80.0 billion, plus or minus 2%.", opening=OPENING.replace("Second", "Third")),
     "unclear", "לא נמצא צפי חד-משמעי להכנסות של הרבעון הבא, ולכן לא מוצג מספר."),
])
def test_without_a_clear_figure_no_number_is_shown(nvda_submissions, nvda_facts, nvda_announced, document, status, text):
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=document)
    shown = block(html)
    assert f'data-status="{status}"' in shown and text in shown
    assert "מיליארד דולר" not in shown and "guide-quote" not in shown and "say-value" not in shown and point(html) is None
    assert "נבדקה הודעת התוצאות שהוגשה ל-SEC ב- 25.08.2026 ." in plain(shown) and "הודעת התוצאות באתר SEC ↗" in shown


def test_when_sec_cannot_be_reached_the_block_says_so(nvda_submissions, nvda_facts, nvda_announced):
    down = {INDEX: FakeResponse(200, content=index_of("q2fy27pr.htm").encode()), EXHIBIT: FakeResponse(503)}
    shown = block(page(nvda_submissions, nvda_facts, nvda_announced, routes=down))
    assert 'data-status="unavailable"' in shown and '<p class="status react-state">לא זמין כרגע</p>' in shown
    assert "react-source" not in shown and "מיליארד" not in shown


def test_two_exhibits_must_agree(nvda_submissions, nvda_facts, nvda_announced):
    def routes(second):
        return {INDEX: FakeResponse(200, content=index_of("q2fy27pr.htm", "q2fy27cfo.htm").encode()),
                EXHIBIT: FakeResponse(200, content=LOWER.encode()), SECOND: FakeResponse(200, content=second.encode())}
    same = block(page(nvda_submissions, nvda_facts, nvda_announced, routes=routes(LOWER.replace("stayed strong", "was strong"))))
    assert 'data-status="found"' in same
    different = block(page(nvda_submissions, nvda_facts, nvda_announced, routes=routes(HIGHER)))
    assert 'data-status="unclear"' in different and "מיליארד" not in different


def test_the_block_reads_only_the_announcement_folder(nvda_submissions, nvda_facts, nvda_announced):
    app, session = site(nvda_submissions, nvda_facts, nvda_announced)
    app.test_client().get("/summary/NVDA")
    fetched = [url for url, _ in session.calls if "/Archives/" in url]
    assert fetched == [INDEX, EXHIBIT]


# ---------- what the block never shows ----------

HOSTILE = [
    release('Revenue is expected to be $80.0 billion, plus or minus 2%. <script>alert(1)</script><img src=x onerror=alert(2)>'),
    release('Revenue is expected to be $80.0 billion, plus or minus 2%, <b onclick="x()">so Buy the stock now</b>.'),
    release('Revenue is expected to be $80.0 billion, plus or minus 2%, המלצת קנייה חזקה.'),
    release('Revenue is expected to be $80.0 billion, plus or minus 2% &lt;script&gt;alert(1)&lt;/script&gt; " onmouseover="x'),
    release('Revenue is expected to be $80.0 billion, plus or minus 2%. Traceback (most recent call last): File "x.py"'),
]


@pytest.mark.parametrize("document", HOSTILE)
def test_the_text_of_an_announcement_cannot_put_markup_or_a_recommendation_on_the_page(nvda_submissions, nvda_facts,
                                                                                       nvda_announced, document):
    app, _ = site(nvda_submissions, nvda_facts, nvda_announced, document=document)
    resp = app.test_client().get("/summary/NVDA")
    html = text_of(resp)
    shown = block(html)
    assert 'data-status="found"' in shown and "78.4" in shown          # the number is still read
    assert not any(word in html for word in FORBIDDEN_WORDS) and not any(leak in html for leak in LEAKS)
    assert "<script" not in html and "onerror" not in shown and "onclick" not in shown and "<img" not in shown and "<b " not in shown
    assert re.findall(r"<(?!/?(?:div|h3|ul|li|span|strong|bdi|q|p|a)\b)[a-z]", shown) == []
    assert ' style="' not in shown and "onmouseover=" not in shown.replace("&#34; onmouseover=&#34;", "")


def test_the_page_rules_hold_with_the_block(nvda_submissions, nvda_facts, nvda_announced):
    app, _ = site(nvda_submissions, nvda_facts, nvda_announced)
    resp = app.test_client().get("/summary/NVDA")
    html = text_of(resp)
    assert "script-src 'none'" in resp.headers["Content-Security-Policy"]
    assert "<script" not in html and " style=" not in html and "<style" not in html and "javascript:" not in html
    assert not any(word in html for word in FORBIDDEN_WORDS) and not any(leak in html for leak in LEAKS)
    assert "—" not in block(html) and "–" not in block(html)


# ---------- a saved analysis ----------

def signed_in(nvda_submissions, nvda_facts, nvda_announced, **kwargs):
    stub = StubSupabase()
    app, _ = site(nvda_submissions, nvda_facts, nvda_announced, supabase=stub, session_secret=TEST_SECRET, **kwargs)
    app.test_client_class = BrowserClient
    http = app.test_client()
    sign_up(http)
    return http, stub


@pytest.mark.parametrize("document", [LOWER, HIGHER, AROUND, release("Gross margin is expected to be 72.0%.")])
def test_a_saved_page_shows_the_block_exactly_as_it_was_seen(nvda_submissions, nvda_facts, nvda_announced, frozen_today, document):  # noqa: F811
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced, document=document)
    seen = text_of(http.get("/summary/NVDA"))
    assert stub.rows[0]["snapshot"]["g"]["status"] in ("found", "none")
    resp = saved_page(http, stub)
    saved = main_of(text_of(resp))
    assert resp.status_code == 200 and block(saved) == block(seen) and point(saved) == point(seen)


def view_of(**changes):
    result = {"status": "found", "filing": {"filing_date": "2026-08-25", "url": EXHIBIT}, "exhibit_url": EXHIBIT,
              "low": 78.4e9, "high": 81.6e9, "middle": 80e9, "floor": False, "breaks_growth": True,
              "quote": "Revenue is expected to be $80.0 billion, plus or minus 2%.",
              "reported": {"revenue": 96.221e9, "end": "2026-07-26"}, "change_pct": -16.86, "top_pct": -15.2, "growth_pct": 105.9,
              "year_ago": {"revenue": 57.006e9, "end": "2025-10-26", "change_pct": 40.3}}
    return build_guidance_view(result | changes)


@pytest.mark.parametrize("changes", [
    {}, {"breaks_growth": False}, {"year_ago": None}, {"reported": None, "change_pct": None, "year_ago": None},
    {"low": 755e6, "high": 755e6, "middle": 755e6, "floor": True, "breaks_growth": False, "change_pct": 2.6,
     "reported": {"revenue": 735.9e6, "end": "2026-09-30"}, "year_ago": {"revenue": 846.4e6, "end": "2025-12-31", "change_pct": -10.8}},
    {"low": 880e6, "high": 920e6, "middle": 900e6, "reported": {"revenue": 991.29e6, "end": "2023-06-30"}, "change_pct": -9.2,
     "year_ago": {"revenue": 836.72e6, "end": "2022-09-30", "change_pct": 7.6}},
    {"status": "none"}, {"status": "unclear"}, {"status": "no_announcement", "filing": None}, {"status": "unavailable"},
    {"low": 93.1e9, "high": 96.9e9, "middle": 95e9, "change_pct": -1.27, "low_pct": -3.24, "top_pct": 0.71,
     "breaks_growth": False, "near_reported": True, "year_ago": {"revenue": 57.006e9, "end": "2025-10-26", "change_pct": 66.65}},
    {"low_pct": -18.5, "top_pct": -15.2},                       # the ends of a range that is all under the quarter
])
def test_a_view_survives_storage_unchanged(changes):
    view = view_of(**changes)
    assert view is not None and clean_guidance_view(json.loads(json.dumps(view))) == view


def stored(**changes):
    return clean_guidance_view(json.loads(json.dumps(view_of() | changes)))


def test_a_stored_block_edited_by_hand_cannot_say_what_its_own_numbers_do_not():
    assert stored()["flag"] is True and stored()["change"]["change"] == "16.9%"
    # a change that the stored amounts do not give is not shown, and neither is the emphasis that leans on it
    for change in ({"change": "0.00%", "direction": "down", "arrow": "▼"}, {"change": "999.99%", "direction": "down", "arrow": "▼"},
                   {"change": "16.9%", "direction": "up", "arrow": "▲"}):
        cleaned = stored(change=change)
        assert cleaned["status"] == "unchecked" and not {"low", "high", "middle", "change", "flag", "reported", "year_ago"} & set(cleaned)
    assert stored(reported={"revenue": "1", "end": "26.07.2026"})["status"] == "unchecked"
    assert stored(year_ago={"revenue": "57,006", "end": "26.10.2025", "change": "90.0%", "direction": "up"})["year_ago"] is None
    # amounts: bounded, positive, and a middle that is inside its range
    assert stored(low="999,999,999,999,999,999,999") is None and stored(low="0") is None
    assert stored(middle="95") is None and stored(low="81.7") is None
    # dates that do not exist are not written
    assert stored(source={"date": "99.99.9999", "url": EXHIBIT, "quote": None})["source"]["date"] is None
    assert stored(reported={"revenue": "96.22", "end": "00.00.0000"})["reported"]["end"] is None


@pytest.mark.parametrize("url", [
    "https://www.sec.gov/redirect?u=//elsewhere.example", "https://www.sec.gov/", "https://www.sec.gov.elsewhere.example/Archives/edgar/data/1/000000000000000001/a.htm",
    "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000070/../../x.htm", "http://www.sec.gov/Archives/edgar/data/1045810/000104581026000070/a.htm",
])
def test_the_link_under_the_block_is_a_filing_on_sec_and_nothing_else(url):
    assert stored(source={"date": "25.08.2026", "url": url, "quote": None})["source"]["url"] is None
    assert view_of(exhibit_url=url, filing={"filing_date": "2026-08-25", "url": url})["source"]["url"] is None
    assert stored()["source"]["url"] == EXHIBIT


@pytest.mark.parametrize("quote", [
    "We expect revenue of $1.2 billion in the third quarter, so shareholders should load up now at broker.example",
    "We expect revenue of $1.2 billion in the third quarter. Call 800-555-0100 today",
    "We expect revenue of $1.2 billion, details at https://elsewhere.example", "Revenue of $1.2 billion, write to ir@company.example",
    "We expect revenue of $1.2 billion in the third quarter. כדאי להיכנס עכשיו", "Выручка $1.2 billion in the third quarter",
])
def test_a_quote_with_an_address_a_phone_number_or_another_alphabet_is_not_shown(quote):
    assert view_of(quote=quote)["source"]["quote"] is None and view_of(quote=quote)["low"] == "78.4"
    assert stored(source={"date": "25.08.2026", "url": EXHIBIT, "quote": quote})["source"]["quote"] is None


def test_an_ordinary_quote_is_shown_as_written():
    for quote in ("Revenue is expected to be $80.0 billion, plus or minus 2%.", "Net revenue of approximately $5.35 billion, up 15% in the U.S. and abroad",
                  "Total revenue between $1.67 and $1.75 billion for Nestlé Health Science"):
        assert view_of(quote=quote)["source"]["quote"] == quote


def test_amounts_are_written_in_the_unit_that_shows_them_exactly():
    assert (view_of()["low"], view_of()["high"], view_of()["middle"], view_of()["unit_he"]) == ("78.4", "81.6", "80", "מיליארד דולר")
    millions = view_of(low=880e6, high=920e6, middle=900e6, reported={"revenue": 991.29e6, "end": "2023-06-30"})
    assert (millions["low"], millions["high"], millions["middle"], millions["reported"]["revenue"], millions["unit_he"]) == \
        ("880", "920", "900", "991.3", "מיליון דולר")
    odd = view_of(low=4931e6, high=4954e6, middle=4942.5e6)          # billions would round the range away
    assert (odd["low"], odd["high"], odd["middle"], odd["unit_he"]) == ("4,931", "4,954", "4,942.5", "מיליון דולר")
    single = view_of(low=38.7e9, high=38.7e9, middle=38.7e9)
    assert (single["low"], single["high"], single["middle"]) == ("38.7", None, None)


@pytest.mark.parametrize("broken", [
    {"low": float("nan")}, {"low": float("inf")}, {"low": -1.0}, {"low": "78.4"}, {"middle": None}, {"status": "invented"},
])
def test_a_result_that_is_not_whole_gives_no_block(broken):
    assert view_of(**broken) is None


HOSTILE_TEXT = '<img src=x onerror=alert(1)>'


@pytest.mark.parametrize("path, value", [
    ("low", HOSTILE_TEXT), ("high", HOSTILE_TEXT), ("middle", "80<script>"), ("unit_he", HOSTILE_TEXT), ("unit_he", "דולר"),
    ("low", 78.4), ("low", "1e9"), ("status", "ok"), ("status", HOSTILE_TEXT),
])
def test_a_stored_block_with_a_field_that_was_never_written_by_the_page_is_dropped(path, value):
    stored = json.loads(json.dumps(view_of()))
    stored[path] = value
    assert clean_guidance_view(stored) is None


@pytest.mark.parametrize("path, value, check", [
    (("source", "url"), "https://evil.example/x", lambda v: v["source"]["url"] is None),
    (("source", "url"), "javascript:alert(1)", lambda v: v["source"]["url"] is None),
    (("source", "date"), HOSTILE_TEXT, lambda v: v["source"]["date"] is None),
    (("source", "quote"), "You should Buy this stock", lambda v: v["source"]["quote"] is None),
    (("source", "quote"), "x" * 5000, lambda v: len(v["source"]["quote"]) <= 300),
    (("source", "quote"), ["a"], lambda v: v["source"]["quote"] is None),
    (("change", "change"), HOSTILE_TEXT, lambda v: v["status"] == "unchecked" and "low" not in v and "flag" not in v),
    (("change", "direction"), "sideways", lambda v: v["status"] == "unchecked" and "low" not in v and "flag" not in v),
    (("change", "arrow"), HOSTILE_TEXT, lambda v: v["change"]["arrow"] == "▼"),
    (("reported", "revenue"), HOSTILE_TEXT, lambda v: v["status"] == "unchecked" and "low" not in v and "flag" not in v),
    (("reported", "end"), HOSTILE_TEXT, lambda v: v["reported"]["end"] is None),
    (("year_ago", "revenue"), HOSTILE_TEXT, lambda v: v["year_ago"] is None),
    (("year_ago", "change"), "40%<b>", lambda v: v["year_ago"] is None),
    (("year_ago", "end"), HOSTILE_TEXT, lambda v: v["year_ago"]["end"] is None),
    (("flag",), "yes", lambda v: v["flag"] is False),
    (("floor",), 1, lambda v: v["floor"] is False),
])
def test_a_stored_block_is_cleaned_field_by_field(path, value, check):
    stored = json.loads(json.dumps(view_of()))
    node = stored
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    cleaned = clean_guidance_view(stored)
    assert cleaned is not None and check(cleaned)
    assert HOSTILE_TEXT not in json.dumps(cleaned, ensure_ascii=False)


def test_an_emphasis_is_never_restored_without_a_fall():
    stored = json.loads(json.dumps(view_of(change_pct=14.3, reported={"revenue": 70e9, "end": "2026-07-26"}, breaks_growth=False)))
    stored["flag"] = True
    assert clean_guidance_view(stored)["flag"] is False
    floor = json.loads(json.dumps(view_of(low=755e6, high=755e6, middle=755e6, floor=True, breaks_growth=False, change_pct=-2.6,
                                          reported={"revenue": 775e6, "end": "2026-09-30"}, year_ago=None)))
    assert floor["floor"] is True and floor["change"]["direction"] == "down"
    floor["flag"] = True
    assert clean_guidance_view(floor)["flag"] is False


@pytest.mark.parametrize("stored", [None, "x", 7, [], {}, {"status": None}, {"status": "found"}, {"status": "found", "source": "x"}])
def test_what_is_not_a_block_is_not_shown(stored):
    assert clean_guidance_view(stored) is None


def test_an_older_saved_analysis_without_the_block_still_opens():
    row = {"snapshot_version": 1, "snapshot": {"s": {"latest": {}, "rows": []}, "v": {}, "n": {}, "w": {}, "a": None}}
    assert unpack_snapshot(row)["g"] is None


def test_the_block_is_stored_only_when_the_page_showed_it():
    views = {"s": {"rows": []}, "v": {}, "n": {}, "w": {}, "a": None, "k": None}
    assert "g" not in pack_snapshot({**views, "g": None}) and "g" not in pack_snapshot(views)
    assert pack_snapshot({**views, "g": {"status": "none"}})["g"] == {"status": "none"}


def test_a_hostile_stored_block_cannot_reach_the_page(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced)
    http.get("/summary/NVDA")
    stored = stub.rows[0]["snapshot"]["g"]
    stored["source"]["quote"] = f"Revenue {HOSTILE_TEXT} Sell everything"
    stored["source"]["url"] = "https://evil.example/"
    stored["change"]["change"] = HOSTILE_TEXT
    stored["year_ago"]["revenue"] = "<script>alert(1)</script>"
    html = main_of(text_of(saved_page(http, stub)))
    shown = block(html)
    assert "onerror" not in html and "evil.example" not in html and "<script" not in html
    assert not any(word in html for word in FORBIDDEN_WORDS)
    # a block that no longer agrees with itself shows no number at all, and the line that pointed at it goes with it
    assert 'data-status="unchecked"' in shown and "חסרות ההכנסות של הרבעון שדווח, ולכן הצפי לא מוצג." in shown
    assert "78.4" not in shown and "say-value" not in shown and "guide-quote" not in shown and "data-flag" not in shown
    assert 'href="#guidance"' not in html and "צופה ירידה בהכנסות" not in html


# ---------- what the independent review found ----------

@pytest.mark.parametrize("low, high, shown", [
    (12.25e6, 12.45e6, ("12.25", "12.45", "12.35")),             # never "12.2 to 12.4"
    (450e3, 500e3, ("0.45", "0.5", "0.475")),                    # never "0.5 to 0.5"
    (1.2e9, 1.23e9, ("1,200", "1,230", "1,215")),               # the middle needs a third decimal in billions: millions
    (880e6, 925e6, ("880", "925", "902.5")),
])
def test_the_amounts_of_the_guidance_are_written_exactly_as_the_company_gave_them(low, high, shown):
    middle = (low + high) / 2
    view = view_of(low=low, high=high, middle=middle, reported={"revenue": middle / 0.95, "end": "2026-07-26"}, change_pct=-5.0,
                   year_ago=None, breaks_growth=False)
    assert (view["low"], view["high"], view["middle"]) == shown
    assert clean_guidance_view(json.loads(json.dumps(view))) == view


def test_an_amount_the_page_cannot_write_exactly_is_not_shown():
    view = view_of(low=450_500.0, high=500_000.0, middle=475_250.0, reported={"revenue": 480e3, "end": "2026-07-26"}, change_pct=-1.0)
    assert view["status"] == "unclear" and "low" not in view


@pytest.mark.parametrize("changes", [
    {"reported": None}, {"change_pct": None}, {"reported": {"revenue": 0.0, "end": "2026-07-26"}},
    {"reported": {"revenue": None, "end": "2026-07-26"}}, {"change_pct": float("nan")},
])
def test_a_figure_that_was_not_checked_against_the_reported_quarter_is_not_shown(changes):
    view = view_of(**changes)
    assert view["status"] == "unchecked" and not {"low", "high", "middle", "change", "flag"} & set(view)
    assert view["source"]["date"] == "25.08.2026"


def test_a_stored_line_about_the_guidance_is_dropped_with_the_emphasis_it_points_at():
    line = {"key": "guidance", "title": "צופה ירידה בהכנסות", "text": "הצפי לרבעון הבא נמוך.", "to": "guidance", "tone": "bad",
            "value": "-9.2%", "arrow": "▼"}
    other = {"key": "debt", "title": "חוב גבוה", "text": "החוב גדל.", "to": "ratios", "tone": "bad", "value": None, "arrow": ""}
    k = {"lead": "שורה פותחת.", "traits": None, "count": None, "strong": [], "check": [line, other]}
    base = {"s": {"latest": {}, "rows": []}, "v": {}, "n": {}, "w": {}, "a": None, "k": k}

    def kept(g):
        views = unpack_snapshot({"snapshot_version": 1, "snapshot": json.loads(json.dumps(base | ({"g": g} if g else {})))})
        return [item["key"] for item in views["k"]["check"]]

    flagged = json.loads(json.dumps(view_of()))
    assert flagged["flag"] is True and kept(flagged) == ["guidance", "debt"]
    assert kept(None) == ["debt"] and kept({"status": "none"}) == ["debt"]
    assert kept(json.loads(json.dumps(view_of(breaks_growth=False)))) == ["debt"]
    assert kept(flagged | {"change": {"change": "0.00%", "direction": "down", "arrow": "▼"}}) == ["debt"]


AROUND_RESULT = {"low": 93.1e9, "high": 96.9e9, "middle": 95e9, "change_pct": -1.27, "low_pct": -3.24, "top_pct": 0.71,
                 "breaks_growth": False, "near_reported": True,
                 "year_ago": {"revenue": 57.006e9, "end": "2025-10-26", "change_pct": 66.65}}


def test_a_range_around_the_reported_quarter_is_marked_and_never_emphasised():
    view = view_of(**AROUND_RESULT)
    assert view["near"] is True and view["flag"] is False and view["year_ago"]["flag"] is False
    assert view["range"] == {"low": {"change": "3.2%", "direction": "down", "arrow": "▼"},
                             "top": {"change": "0.7%", "direction": "up", "arrow": "▲"}}
    # without the rule, as an emphasised fall, or with a top that the page writes as no change, it is not marked
    assert view_of(**AROUND_RESULT | {"near_reported": False})["near"] is False
    assert view_of(**AROUND_RESULT | {"breaks_growth": True})["near"] is False
    assert view_of(**AROUND_RESULT | {"top_pct": 0.04})["near"] is False and view_of(**AROUND_RESULT | {"top_pct": -0.5})["near"] is False
    assert view_of(**AROUND_RESULT | {"low_pct": None})["range"] is None and view_of(**AROUND_RESULT | {"low_pct": None})["near"] is False
    single = view_of(low=95e9, high=95e9, middle=95e9, change_pct=-1.27, low_pct=-1.27, top_pct=-1.27, near_reported=True)
    assert single["range"] is None and single["near"] is False
    # single-digit growth over a year earlier is not a second emphasis here: the middle is under the reported quarter
    slow = view_of(**AROUND_RESULT | {"slows_growth": True, "year_ago": {"revenue": 90e9, "end": "2025-10-26", "change_pct": 5.6}})
    assert slow["near"] is True and slow["year_ago"]["flag"] is False
    stored = json.loads(json.dumps(slow))
    stored["year_ago"]["flag"] = True
    assert clean_guidance_view(stored) == slow


@pytest.mark.parametrize("low, high, reported, shown", [
    (5.80e9, 6.30e9, 6.055e9, "6.055"),         # Texas Instruments: the middle is 6.05, and so was the quarter at two decimals
    (5.90e9, 6.06e9, 6.0551e9, "6.055"),        # a top that two decimals write as the quarter itself
    (1.50e9, 1.52e9, 1.5162e9, "1.516"), (2.60e9, 2.70e9, 2.6955e9, "2.696"),
    (93.1e9, 96.9e9, 96.22e9, "96.22"),         # already between the two at two decimals: written as before
])
def test_the_quarter_inside_the_range_is_written_between_the_middle_and_the_top_and_comes_back_from_storage(
        low, high, reported, shown):
    middle = (low + high) / 2
    pct = lambda value: (value / reported - 1) * 100     # noqa: E731
    view = view_of(low=low, high=high, middle=middle, change_pct=pct(middle), low_pct=pct(low), top_pct=pct(high),
                   breaks_growth=False, near_reported=True, reported={"revenue": reported, "end": "2026-07-26"},
                   year_ago={"revenue": middle / 1.368, "end": "2025-10-26", "change_pct": 36.8})
    assert view["near"] is True and view["reported"]["revenue"] == shown
    assert float(view["middle"]) <= float(shown) <= float(view["high"])
    assert clean_guidance_view(json.loads(json.dumps(view))) == view


def test_a_stored_block_cannot_be_both_emphasised_and_around_the_quarter():
    around = json.loads(json.dumps(view_of(**AROUND_RESULT)))
    cleaned = clean_guidance_view(around | {"flag": True})
    assert cleaned["flag"] is True and cleaned["near"] is False
    # and a middle that the stored amounts put above the quarter is not "around" it, whatever the stored change says
    above = around | {"low": "93.1", "high": "99.5", "middle": "96.3",
                      "range": around["range"] | {"top": {"change": "3.4%", "direction": "up", "arrow": "▲"}}}
    cleaned = clean_guidance_view(above)
    assert cleaned["range"] is not None and cleaned["near"] is False


def test_a_stored_range_around_the_quarter_is_restored_only_when_the_stored_amounts_say_it():
    around = json.loads(json.dumps(view_of(**AROUND_RESULT)))
    assert clean_guidance_view(around)["near"] is True
    for value in ("yes", 1, None, False):
        assert clean_guidance_view(around | {"near": value})["near"] is False
    # ends that the stored amounts do not give are not kept, and the mark goes with them
    for ends in (None, "x", {"low": around["range"]["low"]},
                 around["range"] | {"top": {"change": "9.0%", "direction": "up", "arrow": "▲"}},
                 around["range"] | {"low": {"change": "3.2%", "direction": "up", "arrow": "▲"}}):
        cleaned = clean_guidance_view(around | {"range": ends})
        assert cleaned["range"] is None and cleaned["near"] is False
    # a block that is all under the reported quarter cannot be marked, whatever is stored in it
    under = json.loads(json.dumps(view_of(low_pct=-18.5, top_pct=-15.2))) | {"near": True}
    cleaned = clean_guidance_view(under)
    assert cleaned["flag"] is True and cleaned["near"] is False
    plain_rise = json.loads(json.dumps(view_of(change_pct=14.3, low_pct=12.0, top_pct=16.6, breaks_growth=False,
                                               reported={"revenue": 70e9, "end": "2026-07-26"}))) | {"near": True}
    assert clean_guidance_view(plain_rise)["near"] is False


def test_a_stored_line_about_the_guidance_is_kept_with_a_range_around_the_quarter():
    line = {"key": "guidance", "title": "צופה הכנסות דומות", "text": "הצפי לרבעון הבא נע בין ירידה לעלייה.", "to": "guidance",
            "tone": "neutral", "value": None, "arrow": ""}
    k = {"lead": "שורה פותחת.", "traits": None, "count": None, "strong": [], "check": [line]}
    base = {"s": {"latest": {}, "rows": []}, "v": {}, "n": {}, "w": {}, "a": None, "k": k}

    def kept(g):
        views = unpack_snapshot({"snapshot_version": 1, "snapshot": json.loads(json.dumps(base | {"g": g}))})
        return [item["key"] for item in views["k"]["check"]]

    around = json.loads(json.dumps(view_of(**AROUND_RESULT)))
    assert kept(around) == ["guidance"]
    assert kept(around | {"near": False}) == [] and kept(around | {"range": None}) == []


def test_a_stored_emphasis_follows_the_middle_of_the_stored_range():
    flagged = json.loads(json.dumps(view_of()))
    assert clean_guidance_view(flagged)["flag"] is True
    # an analysis saved before 22.12.2026 may hold an emphasis on a range whose top is above the reported quarter:
    # it is shown as it was seen. A new page never gives one (`guidance.breaks_growth`)
    assert view_of(low=78.4e9, high=101.6e9, middle=90e9, change_pct=-6.47, year_ago=None)["flag"] is True
    wide = clean_guidance_view(flagged | {"high": "101.6", "middle": "90", "change": {"change": "6.5%", "direction": "down", "arrow": "▼"},
                                          "year_ago": None})
    assert wide["flag"] is True and wide["change"]["direction"] == "down" and wide["high"] == "101.6"
    # a stored fall that the stored amounts do not give is not shown at all, so it cannot carry an emphasis
    assert clean_guidance_view(flagged | {"high": "121.6", "middle": "100", "year_ago": None})["status"] == "unchecked"
    assert clean_guidance_view(flagged | {"middle": "79"}) is None      # not the middle of 78.4 and 81.6
    assert clean_guidance_view(flagged | {"low": "81.6", "high": "78.4"}) is None


SLOWER_RESULT = {"low": 98e9, "high": 102e9, "middle": 100e9, "change_pct": 3.93, "breaks_growth": False, "slows_growth": True,
                 "year_ago": {"revenue": 92e9, "end": "2025-10-26", "change_pct": 8.7}}


def test_the_second_emphasis_is_on_the_line_against_a_year_earlier():
    view = view_of(**SLOWER_RESULT)
    assert view["flag"] is False and view["year_ago"]["flag"] is True and view["year_ago"]["change"] == "8.7%"
    assert clean_guidance_view(json.loads(json.dumps(view))) == view
    # without the rule, with a fall, as a floor or with double-digit growth it is never on
    assert view_of(**SLOWER_RESULT | {"slows_growth": False})["year_ago"]["flag"] is False
    assert view_of()["year_ago"]["flag"] is False and view_of(slows_growth=True)["year_ago"]["flag"] is False
    assert view_of(**SLOWER_RESULT | {"year_ago": {"revenue": 90e9, "end": "2025-10-26", "change_pct": 11.1}})["year_ago"]["flag"] is False
    floor = view_of(low=100e9, high=100e9, middle=100e9, floor=True, change_pct=3.93, breaks_growth=False, slows_growth=True,
                    year_ago={"revenue": 92e9, "end": "2025-10-26", "change_pct": 8.7})
    assert floor["floor"] is True and floor["year_ago"]["flag"] is False


def test_a_stored_second_emphasis_is_restored_only_when_the_stored_figures_still_say_it():
    slower = json.loads(json.dumps(view_of(**SLOWER_RESULT)))
    assert clean_guidance_view(slower)["year_ago"]["flag"] is True
    for value in ("yes", 1, None):
        assert clean_guidance_view(slower | {"year_ago": slower["year_ago"] | {"flag": value}})["year_ago"]["flag"] is False
    # a stored block that grows by double digits over a year earlier, or falls from the reported quarter, cannot carry it
    plain_rise = json.loads(json.dumps(view_of(change_pct=14.3, reported={"revenue": 70e9, "end": "2026-07-26"}, breaks_growth=False)))
    plain_rise["year_ago"]["flag"] = True
    assert clean_guidance_view(plain_rise)["year_ago"]["flag"] is False
    falling = json.loads(json.dumps(view_of(year_ago={"revenue": 75e9, "end": "2025-10-26", "change_pct": 6.67})))
    falling["year_ago"]["flag"] = True
    cleaned = clean_guidance_view(falling)
    assert cleaned["flag"] is True and cleaned["year_ago"]["flag"] is False
    # a change the stored amounts do not give removes the line, and the emphasis with it
    assert clean_guidance_view(slower | {"year_ago": slower["year_ago"] | {"change": "2.0%"}})["year_ago"] is None


def test_a_stored_line_about_the_guidance_is_kept_with_the_second_emphasis():
    line = {"key": "guidance", "title": "צופה האטה בצמיחה", "text": "הצפי לרבעון הבא גבוה ב-8.7%.", "to": "guidance", "tone": "bad",
            "value": "+8.7%", "arrow": "▲"}
    k = {"lead": "שורה פותחת.", "traits": None, "count": None, "strong": [], "check": [line]}
    base = {"s": {"latest": {}, "rows": []}, "v": {}, "n": {}, "w": {}, "a": None, "k": k}

    def kept(g):
        views = unpack_snapshot({"snapshot_version": 1, "snapshot": json.loads(json.dumps(base | {"g": g}))})
        return [item["key"] for item in views["k"]["check"]]

    slower = json.loads(json.dumps(view_of(**SLOWER_RESULT)))
    assert kept(slower) == ["guidance"]
    assert kept(slower | {"year_ago": slower["year_ago"] | {"flag": False}}) == []
    assert kept(slower | {"year_ago": None}) == []


def test_the_reported_quarter_is_written_as_finely_as_the_guidance_beside_it():
    view = view_of(low=450e3, high=500e3, middle=475e3, reported={"revenue": 480e3, "end": "2026-07-26"}, change_pct=-1.04, year_ago=None)
    assert view["flag"] is True                                # the rule is `guidance.breaks_growth`; here it is only shown
    assert (view["low"], view["high"], view["middle"], view["reported"]["revenue"]) == ("0.45", "0.5", "0.475", "0.48")
    assert clean_guidance_view(json.loads(json.dumps(view))) == view
    assert view_of()["reported"]["revenue"] == "96.22"
