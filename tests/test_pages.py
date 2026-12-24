"""End-to-end tests of the HTML pages through Flask's test client (NVDA fixtures, no network)."""
import copy
import json
import re
from urllib.parse import quote

import pytest

from backend import sec_client
from backend.app import create_app
from backend.niv_method import ORIGIN_UNKNOWN_HE, STAYED_AT_THE_TOP_HE
from backend.sec_client import SecClient
from tests.conftest import (
    NVDA_CIK, TEST_UA, TICKERS, FakeResponse, FakeSession, LATEST_ACCN, with_year_ago_report,
)

XSS = "<script>alert(1)</script>"
FORBIDDEN_WORDS = ("קנייה", "מכירה", "המלצ", "Buy", "Sell")
LEAKS = ("Traceback", "File \"", "KeyError", "RuntimeError", ".py\"")
SEC_LINK = re.compile(r'<a [^>]*href="(https?://[^"]+)"')


def make_client(submissions, facts, **kwargs):
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, submissions),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, facts),
    })
    return SecClient(TEST_UA, session=session, min_interval=0, **kwargs)


def page(client, path):
    return create_app(client).test_client().get(path)


@pytest.fixture
def http(nvda_client):
    return create_app(nvda_client).test_client()


def text_of(resp) -> str:
    return resp.get_data(as_text=True)


def row(html: str, key: str) -> str:
    return re.search(rf'<tr data-key="{key}">.*?</tr>', html, re.S).group(0)


def assert_clean(resp):
    html = text_of(resp)
    assert not any(w in html for w in FORBIDDEN_WORDS)
    assert not any(bad in html for bad in LEAKS)
    assert "<script" not in html


# ---------- home ----------

def test_home(http):
    resp = http.get("/")
    html = text_of(resp)
    assert resp.status_code == 200
    assert '<html dir="rtl" lang="he">' in html
    assert 'action="/confirm"' in html and 'method="get"' in html and 'name="ticker"' in html
    for ticker in ("NVDA", "AAPL", "MSFT"):
        assert f"/confirm?ticker={ticker}" in html
    assert_clean(resp)


def test_static_css_served_and_no_tailwind(http):
    resp = http.get("/static/css/app.css")
    assert resp.status_code == 200 and resp.mimetype == "text/css"
    assert "cdn.tailwindcss" not in text_of(http.get("/"))


def test_templates_carry_no_inline_styles_or_scripts():
    """style-src has no 'unsafe-inline' and script-src is 'none': a style attribute would be dropped silently by the browser."""
    templates = sorted((Path(__file__).resolve().parents[1] / "frontend" / "templates").glob("*.html"))
    assert len(templates) >= 6
    for template in templates:
        source = template.read_text(encoding="utf-8")
        assert not re.search(r"\bstyle\s*=|<style|<script|\bon[a-z]+\s*=\s*[\"']", source), template.name


def test_stylesheet_is_the_night_desk_palette_with_one_font(http):
    css = text_of(http.get("/static/css/app.css"))
    for token in ("--bg: #0a0c10", "--surface: #14171d", "--primary: #f5b544", "--on-primary: #1a1304", "--good: #3ddc97", "--bad: #ff7f8a"):
        assert token in css, token
    assert "url(" not in css and "@import" not in css and "expression(" not in css          # nothing is fetched from the stylesheet
    home = text_of(http.get("/"))
    assert "family=Rubik:wght@400;500;600;700;800&display=swap" in home and "JetBrains" not in home
    assert home.count('rel="stylesheet"') == 2


@pytest.mark.parametrize("path", ["/confirm?ticker=", "/confirm?ticker=%20%20", "/confirm"])
def test_empty_ticker_returns_home_with_message(http, path):
    resp = http.get(path)
    assert resp.status_code == 400
    assert "הקלידו סימול." in text_of(resp) and 'name="ticker"' in text_of(resp)


@pytest.mark.parametrize("path", [
    "/confirm?ticker=" + quote(XSS), "/summary/" + quote("<script>alert(1)", safe=""), "/summary/NV%20DA", "/confirm?ticker=" + "A" * 11,
    "/confirm?ticker=../etc", "/summary/%20",
])
def test_invalid_ticker_400_and_never_reflected(http, path):
    resp = http.get(path)
    html = text_of(resp)
    assert resp.status_code == 400
    assert "הסימול לא תקין." in html and 'name="ticker"' in html
    assert XSS not in html and "alert(1)" not in html and "&lt;script" not in html
    assert_clean(resp)


def test_xss_in_unknown_path_not_reflected(http):
    resp = http.get("/" + XSS)
    assert resp.status_code == 404 and "alert(1)" not in text_of(resp)


def test_unknown_ticker_404_with_suggestions(http):
    resp = http.get("/confirm?ticker=nvdx")
    html = text_of(resp)
    assert resp.status_code == 404
    assert "לא נמצאה חברה" in html and "אולי התכוונתם ל:" in html
    assert 'href="/confirm?ticker=NVDA"' in html and "NVIDIA CORP" in html
    assert 'value="NVDX"' in html
    assert_clean(resp)


def test_unknown_ticker_on_summary_route(http):
    resp = http.get("/summary/NVDX")
    assert resp.status_code == 404 and "אולי התכוונתם ל:" in text_of(resp)


# ---------- confirm ----------

def test_confirm_shows_company_and_latest_filing(http):
    resp = http.get("/confirm?ticker=nvda")
    html = text_of(resp)
    assert resp.status_code == 200
    for expected in ("NVIDIA CORP", "NVDA", "0001045810", "10-Q", "26.07.2026", "26.08.2026"):
        assert expected in html
    assert 'href="/summary/NVDA"' in html and "כן, לנתח" in html
    assert 'href="/"' in html and "לא החברה הנכונה" in html
    assert 'rel="noopener noreferrer"' in html
    assert_clean(resp)


def test_confirm_company_without_periodic_filings(fake_time):
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=999999): FakeResponse(200, {"filings": {"recent": {
            "form": ["8-K"], "accessionNumber": ["x-1"], "filingDate": ["2026-01-01"],
            "reportDate": [""], "primaryDocument": ["a.htm"]}}}),
    })
    resp = page(SecClient(TEST_UA, session=session), "/confirm?ticker=EMPT")
    html = text_of(resp)
    assert resp.status_code == 404 and "לא נמצאו דוחות תקופתיים" in html and "EMPTY FILER INC" in html
    assert_clean(resp)


# ---------- summary ----------

def test_summary_values_changes_and_headers(http):
    resp = http.get("/summary/nvda")
    html = text_of(resp)
    assert resp.status_code == 200
    assert "NVIDIA CORP" in html and "תקופה נוכחית" in html and "תקופה קודמת" in html
    assert "26.07.2026" in html and "26.04.2026" in html
    assert html.count('<tr data-key=') == 9

    margin = row(html, "gross_margin")
    assert ">75.0%<" in margin and ">74.9%<" in margin and "+0.1 pp" in margin
    assert "change good" in margin and "▲" in margin      # 75.0 less 74.9, the two numbers as shown

    net = row(html, "net_margin")
    assert ">62.0%<" in net and "-9.5 pp" in net and "change bad" in net and "▼" in net

    assert "+1.15x" in row(html, "current_ratio") and "change good" in row(html, "current_ratio")
    # debt to equity went up: shown as +, colored as unfavorable
    de = row(html, "debt_to_equity")
    assert ">0.15x<" in de and "+0.11x" in de and "change bad" in de and "▲" in de
    assert "+0.6 pp" in row(html, "operating_margin") and "change good" in row(html, "operating_margin")
    assert "12 חודשים אחרונים" in row(html, "roe")
    assert_clean(resp)


def test_summary_previous_column_status_not_a_guess(http):
    qoq = row(text_of(http.get("/summary/NVDA")), "revenue_growth_qoq")
    assert "17.9%" in qoq and "אי אפשר לחשב" in qoq
    assert 'change none' in qoq and "אין נתון" in qoq


def test_summary_source_panel(http):
    html = text_of(http.get("/summary/NVDA"))
    roe = row(html, "roe")
    assert "<details" in roe and "<summary" in roe
    for expected in ("NetIncomeLoss", "StockholdersEquity", "120,067", "118,010", "45,197", "228,984",
                     "רווח נקי שנתי", "הון עצמי", "0001045810-26-000075", "מיליוני דולר",
                     "27.07.2025", "26.07.2026", "הוגש"):
        assert expected in roe
    assert 'href="https://www.sec.gov/Archives/edgar/data/1045810/' in roe
    assert 'rel="noopener noreferrer"' in roe


def test_summary_links_only_to_sec(http):
    html = text_of(http.get("/summary/NVDA"))
    links = SEC_LINK.findall(html)
    external = [u for u in links if u.startswith("http")]
    assert external and all(u.startswith("https://www.sec.gov/") for u in external)


def test_summary_no_javascript_at_all(http):
    for path in ("/", "/confirm?ticker=NVDA", "/summary/NVDA"):
        html = text_of(http.get(path)).lower()
        assert "<script" not in html and "onclick" not in html and "javascript:" not in html


def test_summary_missing_value_shows_not_reported(nvda_submissions, nvda_facts):
    facts = copy.deepcopy(nvda_facts)
    for tag in ("GrossProfit", "CostOfRevenue"):
        facts["facts"]["us-gaap"].pop(tag)
    resp = page(make_client(nvda_submissions, facts), "/summary/NVDA")
    html = text_of(resp)
    gross = row(html, "gross_margin")
    assert resp.status_code == 200 and gross.count("לא דווח") >= 2
    assert "change none" in gross and "אין נתון" in gross
    assert "חסר בדוח" in gross and "רווח גולמי" in gross
    assert re.search(r"\d+\.\d%", gross) is None
    assert_clean(resp)


def test_summary_bank_marks_not_applicable(nvda_submissions, nvda_facts):
    subs = {**nvda_submissions, "sic": "6022"}
    resp = page(make_client(subs, nvda_facts), "/summary/NVDA")
    html = text_of(resp)
    for key in ("gross_margin", "operating_margin", "current_ratio", "debt_to_equity"):
        assert "לא רלוונטי לבנקים" in row(html, key) and "change none" in row(html, key)
    assert ">71.5%<" in row(html, "equity_ratio")


def test_summary_single_filing_has_no_previous(nvda_submissions, nvda_facts):
    recent = nvda_submissions["filings"]["recent"]
    keep = [i for i, accn in enumerate(recent["accessionNumber"])
            if recent["form"][i] not in ("10-Q", "10-K") or accn == LATEST_ACCN]
    subs = copy.deepcopy(nvda_submissions)
    subs["filings"]["recent"] = {k: [v[i] for i in keep] for k, v in recent.items()}
    resp = page(make_client(subs, nvda_facts), "/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200
    assert html.count("אין דוח קודם") >= 9
    assert "105.9%" in row(html, "revenue_growth_yoy")
    assert "אין דוח קודם להשוואה" in row(html, "revenue_growth_qoq")
    assert all("change none" in row(html, k) for k in re.findall(r'data-key="(\w+)"', html))


def test_summary_notice_when_newer_filing_not_in_xbrl(nvda_submissions, nvda_facts):
    subs = copy.deepcopy(nvda_submissions)
    recent = subs["filings"]["recent"]
    for key, value in (("form", "10-Q"), ("accessionNumber", "0001045810-26-000099"),
                       ("filingDate", "2026-12-01"), ("reportDate", "2026-10-25"),
                       ("primaryDocument", "nvda-20261025.htm")):
        recent[key].insert(0, value)
    html = text_of(page(make_client(subs, nvda_facts), "/summary/NVDA"))
    assert "קיים דוח חדש יותר" in html and "alert-notice" in html


def test_summary_escapes_company_name(nvda_submissions, nvda_facts, fake_time):
    tickers = {"0": {"cik_str": NVDA_CIK, "ticker": "NVDA", "title": XSS}}
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, tickers),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_submissions),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_facts),
    })
    for path in ("/summary/NVDA", "/confirm?ticker=NVDA"):
        html = text_of(page(SecClient(TEST_UA, session=session, min_interval=0), path))
        assert XSS not in html and "&lt;script&gt;" in html


def test_summary_rejects_non_sec_links(nvda_submissions, nvda_facts):
    subs = copy.deepcopy(nvda_submissions)
    # a hostile primary document name cannot turn the filing link into an off-site link
    for i, form in enumerate(subs["filings"]["recent"]["form"]):
        if form == "10-Q":
            subs["filings"]["recent"]["primaryDocument"][i] = "x.htm\" onclick=\"alert(1)"
    html = text_of(page(make_client(subs, nvda_facts), "/summary/NVDA"))
    assert 'onclick="alert' not in html


# ---------- errors ----------

def test_sec_unavailable_502(fake_time):
    session = FakeSession({sec_client.TICKERS_URL: FakeResponse(503)})
    client = SecClient(TEST_UA, session=session, max_retries=1)
    for path in ("/confirm?ticker=NVDA", "/summary/NVDA"):
        resp = page(client, path)
        assert resp.status_code == 502 and "לא הצלחנו לקבל נתונים מ-SEC" in text_of(resp)
        assert "לא זמין כרגע" in text_of(resp)
        assert_clean(resp)


def test_unexpected_error_500_no_leak(nvda_client, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr("backend.app.analyze", boom)
    resp = create_app(nvda_client).test_client().get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 500 and "משהו השתבש אצלנו" in html
    assert "secret internal detail" not in html and "RuntimeError" not in html
    assert_clean(resp)


def test_missing_config_500_page(monkeypatch):
    monkeypatch.delenv("SEC_EDGAR_USER_AGENT", raising=False)
    resp = create_app().test_client().get("/summary/NVDA")
    assert resp.status_code == 500 and "SEC_EDGAR" not in text_of(resp)
    assert create_app().test_client().get("/").status_code == 200


def test_wrong_method_is_html_405(http):
    resp = http.post("/")
    assert resp.status_code == 405 and resp.mimetype == "text/html"


def test_api_routes_still_json(http):
    assert http.get("/api/health").get_json() == {"status": "ok"}
    assert http.get("/api/ratios/NVDX").mimetype == "application/json"


# ---------- headers ----------

@pytest.mark.parametrize("path", [
    "/", "/confirm?ticker=NVDA", "/summary/NVDA", "/confirm?ticker=", "/nope", "/api/health",
    "/api/nope", "/static/css/app.css",
])
def test_security_headers_everywhere(http, path):
    headers = http.get(path).headers
    csp = headers["Content-Security-Policy"]
    assert csp == (
        "default-src 'self'; style-src 'self' fonts.googleapis.com; font-src fonts.gstatic.com; "
        "script-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "same-origin"
    assert headers["X-Frame-Options"] == "DENY"


def test_no_inline_styles_that_the_csp_would_block(http):
    for path in ("/", "/confirm?ticker=NVDA", "/summary/NVDA", "/confirm?ticker=NVDX"):
        html = text_of(http.get(path))
        assert " style=" not in html and "<style" not in html


def test_all_pages_have_no_recommendation_words(http):
    for path in ("/", "/confirm?ticker=NVDA", "/summary/NVDA", "/confirm?ticker=NVDX", "/nope"):
        html = text_of(http.get(path))
        assert not any(w in html for w in FORBIDDEN_WORDS), path


# ---------- valuation ----------

from backend.prices import PriceError  # noqa: E402
from tests.conftest import CLOSES, PEER_METRICS, QUOTE, StubFinnhub, StubTiingo  # noqa: E402


def valuation_app(nvda_client, finnhub=None, tiingo=None):
    fh = finnhub if finnhub is not None else StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=PEER_METRICS)
    ti = tiingo if tiingo is not None else StubTiingo(CLOSES)
    return create_app(nvda_client, finnhub=fh, tiingo=ti).test_client()


def section(html: str) -> str:
    return re.search(r'<section class="panel valuation".*?</section>', html, re.S).group(0)


def test_header_shows_price_in_israel_time_and_pe(nvda_client):
    html = text_of(valuation_app(nvda_client).get("/summary/NVDA"))
    head = re.search(r'<section class="panel summary-head">.*?</section>', html, re.S).group(0)
    assert "$203.48" in head and "04.11.2026 19:56" in head and "שעון ישראל" in head and "Finnhub" in head
    assert "מכפיל רווח (P/E TTM)" in head and ">25.6x<" in head


def test_valuation_section_values(nvda_client):
    resp = valuation_app(nvda_client).get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9
    val = section(html)
    assert 'data-status="ok"' in val
    assert ">25.6x<" in val and ">$7.94<" in val                       # computed here, not Finnhub's 25.8
    assert "חציון החברה" in val and "3 רבעונים" in val
    assert "חציון המתחרות" in val and "4 חברות" in val and ">35.8x<" in val
    assert '<svg class="bar-track"' in val and 'width="100.0"' in val
    assert '<svg class="history-chart"' in val and 'class="median-line"' in val and val.count('class="col"') == 3
    assert 'data-peer="AVGO"' in val and 'data-peer="INTC"' in val and "הפסד, אין מכפיל" in val
    assert ">מובילה<" in val and val.count(">מובילה<") == 3
    assert "פער <bdi dir=\"ltr\" class=\"num\">-38%</bdi>" in val      # company vs AVGO, sign only
    assert "פרמיה" in val and "הנחה" in val and "זולה לא אומר ראויה להשקעה" in val
    assert "change good" not in val and "change bad" not in val      # premium/discount carry no color
    assert "SIC" in val and ">3674<" in val
    assert_clean(resp)


def test_valuation_source_panels(nvda_client):
    val = section(text_of(valuation_app(nvda_client).get("/summary/NVDA")))
    pe = re.search(r'data-kpi="pe">.*?</dd>', val, re.S).group(0)
    assert "<details" in pe and "Finnhub" in pe and "quote" in pe and "04.11.2026 19:56" in pe and "שעון ישראל" in pe
    assert "בדיקה צולבת: Finnhub מחשב מכפיל 25.8x" in pe and "price / EPS TTM" in pe
    eps = re.search(r'data-kpi="eps">.*?</dd>', val, re.S).group(0)
    for expected in ("WeightedAverageNumberOfDilutedSharesOutstanding", "מספר מניות בדילול", "24,285", "מיליוני מניות",
                     "192,880" if False else "120,067", "118,010", "45,197", "ספקים אחרים", "0001045810-26-000075"):
        assert expected in eps, expected
    assert 'href="https://www.sec.gov/Archives/edgar/data/1045810/' in eps


def test_valuation_history_points_table(nvda_client):
    val = section(text_of(valuation_app(nvda_client).get("/summary/NVDA")))
    points = re.search(r'<table class="ratio-table points-table">.*?</table>', val, re.S).group(0)
    assert points.count("<tr>") == 4 and "26.07.2026" in points and "25.01.2026" in points
    assert "206.84" in points and "24.07.2026" in points and "Tiingo" in points


def test_valuation_unavailable_without_keys_keeps_ratios(nvda_client):
    resp = create_app(nvda_client).test_client().get("/summary/NVDA")    # no keys in the test environment
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9
    val = section(html)
    assert 'data-status="unavailable"' in val and "לא זמין כרגע" in val
    assert ">$7.94<" in val                                           # EPS needs only SEC data
    assert "25.6x" not in html and "history-chart" not in val
    assert_clean(resp)


def test_valuation_provider_failure_keeps_page(nvda_client, caplog):
    fh = StubFinnhub(quote_error=PriceError(status=429), peers_error=PriceError(status=503))
    resp = valuation_app(nvda_client, finnhub=fh, tiingo=StubTiingo([], error=PriceError(status=404))).get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9
    val = section(html)
    assert 'data-status="unavailable"' in val and val.count("לא זמין כרגע") >= 3
    assert_clean(resp)


def test_valuation_crash_never_breaks_the_page(nvda_client, caplog):
    class Broken:
        def quote(self, symbol):
            raise RuntimeError("boom")

    resp = valuation_app(nvda_client, finnhub=Broken()).get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9
    assert 'data-status="unavailable"' in section(html) and "boom" not in html
    assert "Valuation failed" in caplog.text
    assert_clean(resp)


def test_valuation_loss_shows_no_multiple(nvda_submissions, nvda_facts, fake_time):
    facts = copy.deepcopy(nvda_facts)
    for fact in facts["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]:
        fact["val"] = -abs(fact["val"])
    client = make_client(nvda_submissions, facts)
    html = text_of(valuation_app(client).get("/summary/NVDA"))
    val = section(html)
    assert "הפסד ב-12 החודשים האחרונים" in val and "לחברה הפסד" in val
    assert re.search(r">\d+\.\dx<", re.search(r'data-kpi="pe">.*?</dd>', val, re.S).group(0)) is None
    assert "history-chart" not in val                                  # no positive P/E point to draw


def test_valuation_peer_names_are_escaped(nvda_client):
    fh = StubFinnhub(quote=QUOTE, peers=["<b>X</b>", "AVGO"], metrics=PEER_METRICS)
    html = text_of(valuation_app(nvda_client, finnhub=fh).get("/summary/NVDA"))
    assert "<b>X</b>" not in html and "&lt;b&gt;X&lt;/b&gt;" in html


def test_valuation_no_inline_styles_scripts_or_foreign_links(nvda_client):
    html = text_of(valuation_app(nvda_client).get("/summary/NVDA"))
    assert " style=" not in html and "<style" not in html and "<script" not in html.lower()
    external = [u for u in SEC_LINK.findall(html) if u.startswith("http")]
    assert external and all(u.startswith("https://www.sec.gov/") for u in external)


def test_api_valuation_json(nvda_client):
    http = valuation_app(nvda_client)
    resp = http.get("/api/valuation/nvda")
    body = resp.get_json()
    assert resp.status_code == 200 and resp.mimetype == "application/json"
    assert body["ticker"] == "NVDA" and body["current"]["pe"]["status"] == "ok"
    assert body["peers"]["leaders"] == ["AVGO", "AMD", "MU"] and len(body["history"]["points"]) == 3
    assert "\\u05" not in resp.get_data(as_text=True)
    assert http.get("/api/valuation/NVDX").status_code == 404
    assert http.get("/api/valuation/bad%20one").status_code == 400
    headers = http.get("/api/valuation/NVDA").headers
    assert headers["X-Content-Type-Options"] == "nosniff" and "script-src 'none'" in headers["Content-Security-Policy"]


def test_api_valuation_without_keys_is_unavailable_not_an_error(nvda_client):
    body = create_app(nvda_client).test_client().get("/api/valuation/NVDA").get_json()
    assert body["current"]["status"] == "unavailable" and body["history"]["status"] == "unavailable"


# ---------- report reading: growth, efficiency, profit, 7-stage model ----------

from pathlib import Path  # noqa: E402

CLF_10K = "0000764065-22-000037"


def reading(html: str) -> str:
    return re.search(r'<section class="panel reading".*?</section>', html, re.S).group(0)


def comparison(html: str, basis: str) -> str:
    return re.search(rf'<div class="comparison" data-basis="{basis}">.*?</table>', reading(html), re.S).group(0)


def line(block: str, key: str) -> str:
    return re.search(rf'<tr data-line="{key}">.*?</tr>', block, re.S).group(0)


def clf_client():
    """CLF's 2021 annual report, served through the fake SEC session."""
    facts = json.loads((Path(__file__).parent / "fixtures" / "clf_companyfacts_min.json").read_text())
    subs = {"name": "CLEVELAND-CLIFFS INC.", "sic": "1000", "filings": {"recent": {
        "accessionNumber": [CLF_10K], "filingDate": ["2022-02-11"], "reportDate": ["2021-12-31"],
        "form": ["10-K"], "primaryDocument": ["clf-20211231.htm"]}}}
    return make_client(subs, facts)


def test_reading_section_on_a_quarterly_report(http):
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    block = reading(html)
    assert 'data-status="ok"' in block and "צמיחה, התייעלות ורווח" in block
    # a second-quarter 10-Q: the quarter, then the six months since the start of the year
    assert block.count('<div class="comparison"') == 2 and 'data-basis="annual"' not in block
    assert block.index('data-basis="quarter"') < block.index('data-basis="year_to_date"')
    q = comparison(html, "quarter")
    # the report of the comparable quarter is not on EDGAR here: where the company came from is not guessed
    assert 'data-from="" data-to="7"' in q and "משלב" not in q and "נשארה" not in q
    assert '<p class="stage-move">שלב <bdi dir="ltr" class="num">7</bdi></p>' in q
    assert f'<p class="row-note">{ORIGIN_UNKNOWN_HE}</p>' in q and '<p class="stage-verdict">' not in q
    revenue = line(q, "revenue")
    assert ">46,743<" in revenue and ">96,221<" in revenue and "+105.9%" in revenue and "change good" in revenue
    efficiency = line(q, "efficiency")
    assert ">39.2%<" in efficiency and ">33.8%<" in efficiency and "-5.4 pp" in efficiency and "change good" in efficiency and "▼" in efficiency
    net = line(q, "net_income")
    assert ">26,422<" in net and ">59,688<" in net and "%" not in net
    assert "מעבר מרווח נקי של 26.4 מיליארד דולר לרווח נקי של 59.7 מיליארד דולר." in block
    assert '<ul class="highlights">' not in block
    assert html.index('class="panel reading"') < html.index('class="panel ratios"')
    assert_clean(resp)


def test_reading_section_sources_link_to_sec(http):
    q = comparison(text_of(http.get("/summary/NVDA")), "quarter")
    revenue = line(q, "revenue")
    assert revenue.count('<details class="src"') == 2 and LATEST_ACCN in revenue
    assert "הדוח ב-SEC" in revenue
    assert "מחושב: הכנסות פחות רווח תפעולי." in line(q, "efficiency")


def test_reading_section_on_an_annual_report_shows_both_comparisons(fake_time):
    resp = page(clf_client(), "/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200
    block = reading(html)
    assert block.count('<div class="comparison"') == 2
    assert block.index('class="comparison" data-basis="quarter"') < block.index('class="comparison" data-basis="annual"')
    assert 'data-from="" data-to="7"' in comparison(html, "quarter")
    annual = comparison(html, "annual")
    # a loss a year ago is stage 3 or 4 by the year before it, and that report is not on EDGAR here
    assert 'data-from="" data-to="6"' in annual and "קפיצה" not in annual and ORIGIN_UNKNOWN_HE in annual
    assert ">102.7%<" in line(annual, "efficiency") and ">80.4%<" in line(annual, "efficiency")
    assert "+281.8%" in line(annual, "revenue")
    highlight = re.search(r'<li class="highlight highlight-up" data-basis="annual">(.*?)</li>', block).group(1)
    assert highlight == "מעבר מהפסד נקי של 81 מיליון דולר לרווח נקי של 3 מיליארד דולר בהשוואה השנתית."
    # the fourth quarter is derived, and the panel says from what
    assert "מחושב: שנה מלאה פחות תשעה חודשים." in line(comparison(html, "quarter"), "revenue")
    assert_clean(resp)


# with `losing_facts` the comparable quarter is a loss. Two years back the company lost more per dollar of
# revenue, so the report of a year ago places the comparable quarter at stage 4
LOSS_TWO_YEARS_BACK = {"Revenues": 30_040_000_000, "OperatingIncomeLoss": -30_000_000_000, "NetIncomeLoss": -29_000_000_000}


def losing_facts(nvda_facts, current_operating=None, current_net=None):
    """NVDA's latest quarter turned into a loss in both years; the current quarter can be set."""
    facts = copy.deepcopy(nvda_facts)
    gaap = facts["facts"]["us-gaap"]
    for tag, current in (("OperatingIncomeLoss", current_operating), ("NetIncomeLoss", current_net)):
        for fact in gaap[tag]["units"]["USD"]:
            if fact["accn"] != LATEST_ACCN:
                continue
            fact["val"] = -abs(fact["val"])
            if current is not None and (fact["start"], fact["end"]) == ("2026-04-27", "2026-07-26"):
                fact["val"] = current
    return facts


def test_reading_same_stage_is_shown_as_staying(nvda_submissions, nvda_facts):
    # still losing money, but spending less per dollar of revenue: stage 4 in both years
    facts = losing_facts(nvda_facts, current_operating=-10_000_000_000, current_net=-8_000_000_000)
    # a year ago the company also lost money while spending less per dollar of revenue: it was at stage 4 then
    html = text_of(page(make_client(*with_year_ago_report(nvda_submissions, facts, LOSS_TWO_YEARS_BACK)), "/summary/NVDA"))
    q = comparison(html, "quarter")
    assert 'data-from="4" data-to="4"' in q
    assert re.search(r'נשארה בשלב <bdi dir="ltr" class="num">4</bdi>', q) and "משלב" not in q
    # the rule is the method's, and the page says so: the system itself never tells anyone what to trade
    assert '<p class="stage-verdict">לפי השיטה, ירידה או עמידה באותו שלב: לא מעניינת ללונג, אפשר לבחון לשורט.</p>' in q
    assert "מעבר מהפסד נקי של 26.4 מיליארד דולר להפסד נקי של 8 מיליארד דולר." in reading(html)
    assert '<ul class="highlights">' not in reading(html)


def test_reading_going_down_a_stage(nvda_submissions, nvda_facts):
    # losing money and spending more per dollar of revenue than a year earlier: from stage 4 down to 3
    html = text_of(page(make_client(*with_year_ago_report(nvda_submissions, losing_facts(nvda_facts), LOSS_TWO_YEARS_BACK)),
                        "/summary/NVDA"))
    q = comparison(html, "quarter")
    assert 'data-from="4" data-to="3"' in q
    assert re.search(r'משלב <bdi dir="ltr" class="num">4</bdi> ירידה ל-<bdi dir="ltr" class="num">3</bdi>', q)
    assert "לא מעניינת ללונג" in q and "change bad" in line(q, "efficiency")


def test_reading_turn_to_a_loss_is_highlighted(nvda_submissions, nvda_facts):
    facts = copy.deepcopy(nvda_facts)
    for fact in facts["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]:
        if fact["accn"] == LATEST_ACCN and (fact["start"], fact["end"]) == ("2026-04-27", "2026-07-26"):
            fact["val"] = -2_000_000_000
    block = reading(text_of(page(make_client(nvda_submissions, facts), "/summary/NVDA")))
    assert ('<li class="highlight highlight-down" data-basis="quarter">'
            "מעבר מרווח נקי של 26.4 מיליארד דולר להפסד נקי של 2 מיליארד דולר בהשוואה הרבעונית.</li>") in block


def test_reading_missing_lines_show_not_reported(nvda_submissions, nvda_facts):
    facts = copy.deepcopy(nvda_facts)
    del facts["facts"]["us-gaap"]["OperatingIncomeLoss"]
    resp = page(make_client(nvda_submissions, facts), "/summary/NVDA")
    q = comparison(text_of(resp), "quarter")
    assert line(q, "efficiency").count("לא דווח") == 2 and line(q, "operating_income").count("לא דווח") == 2
    assert ">96,221<" in line(q, "revenue")
    assert "אין נתון התייעלות, אי אפשר לבדוק את תנאי השלב." in q
    assert_clean(resp)


def test_reading_without_any_facts_says_not_reported(nvda_submissions):
    resp = page(make_client(nvda_submissions, {"facts": {"us-gaap": {}}}), "/summary/NVDA")
    block = reading(text_of(resp))
    assert resp.status_code == 200
    assert 'data-status="empty"' in block and "לא דווח" in block and "<table" not in block


def test_reading_crash_never_breaks_the_page(nvda_client, monkeypatch, caplog):
    import backend.app as app_module

    def boom(*args, **kwargs):
        raise RuntimeError("secret-internal-detail")

    monkeypatch.setattr(app_module, "filing_periods", boom)
    resp = create_app(nvda_client).test_client().get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9
    assert 'data-status="unavailable"' in reading(html) and "לא זמין כרגע" in reading(html)
    assert "secret-internal-detail" not in html and "Report reading failed" in caplog.text
    assert_clean(resp)


def test_reading_view_crash_never_breaks_the_page(nvda_client, monkeypatch, caplog):
    import backend.app as app_module

    real = app_module.build_niv_view

    def boom(result):
        if result is not None:
            raise OverflowError("secret-internal-detail")
        return real(result)

    monkeypatch.setattr(app_module, "build_niv_view", boom)
    resp = create_app(nvda_client).test_client().get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and 'data-status="unavailable"' in reading(html)
    assert "secret-internal-detail" not in html and "Report reading failed" in caplog.text


def test_reading_survives_absurd_numbers_in_the_facts(nvda_submissions, nvda_facts):
    facts = copy.deepcopy(nvda_facts)
    for tag in ("Revenues", "NetIncomeLoss", "OperatingIncomeLoss"):
        for fact in facts["facts"]["us-gaap"][tag]["units"]["USD"]:
            if fact["accn"] == LATEST_ACCN and (fact["start"], fact["end"]) == ("2026-04-27", "2026-07-26"):
                fact["val"] = 1e308
    resp = page(make_client(nvda_submissions, facts), "/summary/NVDA")
    assert resp.status_code == 200 and html_has_reading(text_of(resp))
    assert_clean(resp)


def html_has_reading(html: str) -> bool:
    return 'class="panel reading"' in html and html.count('<tr data-key=') == 9


def test_reading_escapes_whatever_comes_from_the_facts(nvda_submissions, nvda_facts):
    facts = copy.deepcopy(nvda_facts)
    for fact in facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]:
        if fact["accn"] == LATEST_ACCN:
            fact["form"] = XSS
            fact["filed"] = XSS
    resp = page(make_client(nvda_submissions, facts), "/summary/NVDA")
    assert XSS not in text_of(resp)
    assert_clean(resp)


def test_reading_has_no_inline_styles_scripts_or_foreign_links(fake_time):
    html = text_of(page(clf_client(), "/summary/NVDA"))
    block = reading(html)
    assert " style=" not in block and "<script" not in block
    assert all(url.startswith("https://www.sec.gov/") for url in SEC_LINK.findall(block))
    assert not any(w in html for w in FORBIDDEN_WORDS)


# ---------- lesson 14: previous quarter line and the efficiency breakdown ----------

NVDA_Q1_FY24 = "0001045810-23-000093"


def nvda_q1_client():
    """Nvidia's report for the quarter that ended on 30.4.2023, served through the fake SEC session."""
    facts = json.loads((Path(__file__).parent / "fixtures" / "nvda_q1fy24_companyfacts_min.json").read_text())
    subs = {"name": "NVIDIA CORP", "sic": "3674", "filings": {"recent": {
        "accessionNumber": [NVDA_Q1_FY24], "filingDate": ["2023-05-26"], "reportDate": ["2023-04-30"],
        "form": ["10-Q"], "primaryDocument": ["nvda-20230430.htm"]}}}
    return make_client(subs, facts)


def previous_block(html: str) -> str:
    return re.search(r'<div class="prev-quarter" data-line="previous_quarter">.*?</div>\s*</div>', reading(html), re.S).group(0)


def test_reading_lesson_14_report(fake_time):
    resp = page(nvda_q1_client(), "/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200
    q = comparison(html, "quarter")
    assert ">8,288<" in line(q, "revenue") and ">7,192<" in line(q, "revenue")
    assert "-13.2%" in line(q, "revenue") and "change bad" in line(q, "revenue")
    efficiency = line(q, "efficiency")
    assert ">77.5%<" in efficiency and ">70.2%<" in efficiency and "-7.2 pp" in efficiency
    assert "מחושב: עלות מכר ועוד הוצאות תפעול." in efficiency
    assert "CostOfRevenue" in efficiency and "OperatingExpenses" in efficiency
    previous = previous_block(html)
    assert "הכנסות מול הרבעון הקודם" in previous and ">6,051<" in previous and "+18.9%" in previous
    assert "change good" in previous and ">29.01.2023<" in previous
    assert "מחושב: שנה מלאה פחות תשעה חודשים." in previous
    # the two comparisons stay apart: the previous quarter is outside the same-quarter table
    assert "6,051" not in q
    assert_clean(resp)


def test_reading_previous_quarter_on_a_regular_quarterly_report(http):
    html = text_of(http.get("/summary/NVDA"))
    previous = previous_block(html)
    assert ">81,615<" in previous and "+17.9%" in previous and ">26.04.2026<" in previous


def test_reading_without_previous_quarter_has_no_block(fake_time):
    html = text_of(page(clf_client(), "/summary/NVDA"))
    assert 'class="prev-quarter"' not in html


def test_reading_previous_quarter_has_no_inline_styles_or_foreign_links(fake_time):
    resp = page(nvda_q1_client(), "/summary/NVDA")
    block = reading(text_of(resp))
    assert " style=" not in block and "<script" not in block
    assert all(url.startswith("https://www.sec.gov/") for url in SEC_LINK.findall(block))


# ---------- news ----------

from datetime import datetime  # noqa: E402

from backend.app import CSP  # noqa: E402


def stamp(day: str, hour: int = 12) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").timestamp())


def story(ident, headline, day="2026-08-26", hour=20, source="Yahoo",
          url="https://finance.yahoo.com/news/nvidia-results.html"):
    return {"id": ident, "headline": headline, "source": source, "url": url, "timestamp": stamp(day, hour)}


STORIES = [
    story(1, "NVIDIA Announces Financial Results for Second Quarter"),
    story(2, "Chip makers rally", day="2026-06-15", hour=9, source="Reuters", url="https://www.reuters.com/markets/chips"),
    story(3, "AT&amp;T and NVIDIA expand partnership", day="2026-05-02", hour=7, source="CNBC",
          url="https://finnhub.io/api/news?id=4f5a9c1b2d"),
]


def news_app(nvda_client, news=STORIES, **stub):
    fh = StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=PEER_METRICS, news=news, **stub)
    return create_app(nvda_client, finnhub=fh, tiingo=StubTiingo(CLOSES)).test_client(), fh


def news_section(html: str) -> str:
    return re.search(r'<section class="panel news".*?</section>', html, re.S).group(0)


def test_news_section_lists_articles_with_source_date_and_link(nvda_client):
    http, fh = news_app(nvda_client)
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    sec = news_section(html)
    assert resp.status_code == 200 and 'data-status="ok"' in sec and "<h2>חדשות</h2>" in sec
    assert ("company_news", "NVDA", "2026-04-27", "2026-08-26") in fh.calls     # the quarter, up to the filing day
    assert ">27.04.2026</bdi> עד" in sec
    assert ">26.08.2026</bdi>: שלושת החודשים האחרונים של הדוח, עד יום ההגשה." in sec
    assert sec.count('<li class="news-item"') == 3
    first = re.search(r'<li class="news-item".*?</li>', sec, re.S).group(0)
    assert ('<a class="news-title" href="https://finance.yahoo.com/news/nvidia-results.html" '
            'target="_blank" rel="noopener noreferrer nofollow">') in first
    assert '<bdi dir="ltr" lang="en">NVIDIA Announces Financial Results for Second Quarter ↗</bdi>' in first
    assert '<bdi dir="ltr" class="num">26.08.2026 23:00</bdi>' in first          # Israel time
    assert 'מקור: <bdi dir="ltr">Yahoo</bdi>' in first
    assert 'הקישור מוביל אל <bdi dir="ltr" class="tag">finance.yahoo.com</bdi>' in first
    assert sec.index("Financial Results") < sec.index("Chip makers rally") < sec.index("expand partnership")
    assert "AT&amp;T and NVIDIA" in sec and "&amp;amp;" not in sec               # entity decoded once, escaped once
    assert ">3</bdi> כתבות" in sec and ">02.05.2026</bdi> ל-" in sec and "מקור: Finnhub" in sec
    assert "שעון ישראל" in sec and "15.01.2027 10:00" in sec
    assert "news-more" not in sec and "לא מוצגת" not in sec and "news-capped" not in sec
    assert_clean(resp)


def test_news_comes_last_and_leaves_the_other_sections_alone(nvda_client):
    with_news = text_of(news_app(nvda_client)[0].get("/summary/NVDA"))
    without = text_of(valuation_app(nvda_client).get("/summary/NVDA"))
    cut = '<section class="panel news"'
    assert with_news.index('id="reading"') < with_news.index('id="valuation"') < with_news.index(cut)
    assert with_news[: with_news.index(cut)] == without[: without.index(cut)]
    assert with_news.count('<tr data-key=') == 9 and 'data-status="ok"' in section(with_news)


def test_news_beyond_twenty_opens_on_click_without_scripts(nvda_client):
    many = [story(i, f"Headline number {i}", day="2026-06-01", hour=i % 24) for i in range(1, 36)]
    sec = news_section(text_of(news_app(nvda_client, news=many)[0].get("/summary/NVDA")))
    open_part, more = sec.split('<details class="points news-more">')
    assert open_part.count('<li class="news-item"') == 20 and more.count('<li class="news-item"') == 15
    assert "<summary>עוד <bdi dir=\"ltr\" class=\"num\">15</bdi> כתבות</summary>" in more
    assert ">35</bdi> כתבות" in open_part and "מתוך" not in sec


def test_news_list_is_capped_and_says_so(nvda_client):
    many = [story(i, f"Headline number {i}", day="2026-06-01", hour=i % 24) for i in range(1, 281)]
    sec = news_section(text_of(news_app(nvda_client, news=many)[0].get("/summary/NVDA")))
    assert sec.count('<li class="news-item"') == 250
    assert "מוצגות <bdi dir=\"ltr\" class=\"num\">250</bdi> האחרונות מתוך <bdi dir=\"ltr\" class=\"num\">280</bdi> כתבות" in sec


def test_news_text_from_the_provider_is_escaped(nvda_client):
    hostile = [
        story(1, XSS + ' "><img src=x onerror=alert(1)>', source="<b>Evil</b>"),
        story(2, "&lt;script&gt;alert(2)&lt;/script&gt;", day="2026-08-01"),
        story(3, "{{ 7*7 }} {% include 'x' %}", day="2026-07-01", source="{{config}}"),
    ]
    resp = news_app(nvda_client, news=hostile)[0].get("/summary/NVDA")
    html = text_of(resp)
    sec = news_section(html)
    assert "<script" not in html and "<img" not in html and "<b>Evil</b>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in sec and "&lt;b&gt;Evil&lt;/b&gt;" in sec
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in sec
    assert "{{ 7*7 }}" in sec and "49" not in sec and "{{config}}" in sec       # never evaluated as a template
    assert sec.count('<li class="news-item"') == 3
    assert_clean(resp)


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "data:text/html,<script>alert(1)</script>", "http://finance.yahoo.com/x",
    "https://user:pw@evil.example/x", "https://finance.yahoo.com@evil.example/", "https://127.0.0.1/x",
    "https://evil.example:8443/x", "https://xn--80ak6aa92e.com/", "//evil.example/x", "/summary/AAPL",
    'https://evil.example/" onmouseover="alert(1)', "https://evil.example/\nx", "", None, 5,
])
def test_news_unsafe_links_are_never_rendered(nvda_client, url):
    resp = news_app(nvda_client, news=[story(1, "A plain headline", url=url)])[0].get("/summary/NVDA")
    sec = news_section(text_of(resp))
    assert "A plain headline" in sec and "<a " not in sec and "href" not in sec
    assert "evil.example" not in sec and "onmouseover" not in sec and "javascript" not in sec
    assert_clean(resp)


def test_news_links_are_https_open_in_a_new_tab_and_pass_nothing_back(nvda_client):
    html = text_of(news_app(nvda_client)[0].get("/summary/NVDA"))
    anchors = re.findall(r"<a [^>]*>", news_section(html))
    assert len(anchors) == 3
    for anchor in anchors:
        assert re.search(r'href="https://[a-z0-9.-]+\.[a-z]{2,}[/?"]', anchor), anchor
        assert 'target="_blank"' in anchor and 'rel="noopener noreferrer nofollow"' in anchor
    outside = [u for u in SEC_LINK.findall(html.replace(news_section(html), ""))]
    assert outside and all(u.startswith("https://www.sec.gov/") for u in outside)   # elsewhere: still SEC only


@pytest.mark.parametrize("headline", [
    "3 Stocks to Buy Now", "Time to Sell Nvidia?", "STRONG BUY: Nvidia", "should you buy nvidia stock",
    "Nvidia Announces $50B Buyback", "Tech Selloff Deepens", "המלצה חדשה", "קנייה חזקה", "מכירה של מניות",
    "Is it a B&#117;y?",
])
def test_news_headline_calling_for_action_is_withheld_but_the_article_stays(nvda_client, headline):
    stories = [story(1, headline), story(2, "Chip makers rally", day="2026-06-15")]
    resp = news_app(nvda_client, news=stories)[0].get("/summary/NVDA")
    sec = news_section(text_of(resp))
    assert sec.count('<li class="news-item"') == 2 and sec.count('data-headline="hidden"') == 1
    hidden = re.search(r'<li class="news-item" data-headline="hidden">.*?</li>', sec, re.S).group(0)
    assert "הכותרת לא מוצגת" in hidden and 'href="https://finance.yahoo.com/news/nvidia-results.html"' in hidden
    assert "Yahoo" in hidden and "26.08.2026 23:00" in hidden
    assert "כותרת שקוראת לפעולה במניה לא מוצגת. הקישור לכתבה נשאר." in sec
    assert "Chip makers rally" in sec
    assert_clean(resp)                                                    # none of the forbidden words anywhere


def test_news_guard_words_never_reach_the_page_through_source_or_link(nvda_client):
    stories = [story(1, "A plain headline", source="Buy Sell Daily", url="https://example.com/Buy-now")]
    resp = news_app(nvda_client, news=stories)[0].get("/summary/NVDA")
    sec = news_section(text_of(resp))
    assert "A plain headline" in sec and "<a " not in sec and "Daily" not in sec
    assert_clean(resp)


def test_news_unavailable_without_a_key_keeps_the_page(nvda_client):
    resp = create_app(nvda_client).test_client().get("/summary/NVDA")    # no keys in the test environment
    html = text_of(resp)
    sec = news_section(html)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9
    assert 'data-status="unavailable"' in sec and '<p class="status">לא זמין כרגע</p>' in sec
    assert "news-item" not in sec and 'data-status="ok"' in re.search(r'<section class="panel reading".*?>', html).group(0)
    assert_clean(resp)


def test_news_provider_failure_keeps_valuation_and_ratios(nvda_client, caplog):
    http, _ = news_app(nvda_client, news_error=PriceError(status=429))
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9
    assert 'data-status="ok"' in section(html) and ">25.6x<" in section(html)
    sec = news_section(html)
    assert 'data-status="unavailable"' in sec and "לא זמין כרגע" in sec and "news-item" not in sec
    assert "news unavailable (status=429)" in caplog.text
    assert_clean(resp)


def test_news_crash_never_breaks_the_page(nvda_client, caplog):
    http, _ = news_app(nvda_client, news_error=RuntimeError("boom"))
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9 and 'data-status="ok"' in section(html)
    assert 'data-status="unavailable"' in news_section(html) and "boom" not in html
    assert "News failed" in caplog.text
    assert_clean(resp)


@pytest.mark.parametrize("answer", [None, "text", [], {"articles": "x"}, {"articles": [None, 5, "x", {}]}])
def test_news_strange_provider_answers_never_break_the_page(nvda_client, answer):
    class Odd(StubFinnhub):
        def company_news(self, symbol, start, end):
            return answer

    fh = Odd(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=PEER_METRICS)
    resp = create_app(nvda_client, finnhub=fh, tiingo=StubTiingo(CLOSES)).test_client().get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9
    assert re.search(r'data-status="(unavailable|empty)"', news_section(html)) and "news-item" not in html
    assert_clean(resp)


def test_news_empty_period_says_so(nvda_client):
    resp = news_app(nvda_client, news=[])[0].get("/summary/NVDA")
    sec = news_section(text_of(resp))
    assert 'data-status="empty"' in sec and "לא התקבלו כתבות לתקופה הזו." in sec and "news-item" not in sec
    assert_clean(resp)


def test_news_page_keeps_csp_and_has_no_scripts_or_inline_styles(nvda_client):
    resp = news_app(nvda_client)[0].get("/summary/NVDA")
    html = text_of(resp)
    assert resp.headers["Content-Security-Policy"] == CSP and "script-src 'none'" in CSP
    assert resp.headers["Referrer-Policy"] == "same-origin"
    assert " style=" not in html and "<style" not in html and "<script" not in html.lower()
    assert "<img" not in html and "<iframe" not in html and " on" not in re.sub(r">[^<]*<", "><", news_section(html))


def test_news_never_shows_the_provider_summary_or_image(nvda_client):
    raw = [{**story(1, "A plain headline"), "summary": "SUMMARY-TEXT", "image": "https://static.example.com/x.png"}]
    sec = news_section(text_of(news_app(nvda_client, news=raw)[0].get("/summary/NVDA")))
    assert "A plain headline" in sec and "SUMMARY-TEXT" not in sec and "static.example.com" not in sec


@pytest.mark.parametrize("field", ["headline", "source"])
def test_news_lone_surrogate_from_the_provider_never_breaks_the_page(nvda_client, field):
    """Review finding: the response could not be encoded and the whole page answered 500."""
    bad = {**story(1, "Nvidia rallies"), field: "Nvidia rallies \ud83d"}
    resp = news_app(nvda_client, news=[bad])[0].get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9
    assert 'data-status="ok"' in news_section(html) and "Nvidia rallies" in news_section(html)
    assert_clean(resp)


def test_news_no_row_is_dated_outside_the_stated_period(nvda_client):
    stories = [story(1, "After the filing day", day="2026-08-27", hour=23),
               story(2, "Late on the filing day", day="2026-08-26", hour=20),
               story(3, "Before the period", day="2026-04-26", hour=12)]
    sec = news_section(text_of(news_app(nvda_client, news=stories)[0].get("/summary/NVDA")))
    assert sec.count('<li class="news-item"') == 1 and "Late on the filing day" in sec
    assert "27.08.2026" not in sec and "28.08.2026" not in sec and "26.04.2026" not in sec


def test_news_host_is_labelled_apart_from_the_provider_source(nvda_client):
    spoof = [story(1, "A plain headline", source="Reuters · www.reuters.com", url="https://evil-news.example/x")]
    sec = news_section(text_of(news_app(nvda_client, news=spoof)[0].get("/summary/NVDA")))
    assert 'מקור: <bdi dir="ltr">Reuters · www.reuters.com</bdi>' in sec
    assert 'הקישור מוביל אל <bdi dir="ltr" class="tag">evil-news.example</bdi>' in sec


@pytest.mark.parametrize("headline", [
    "B\u034fuy Nvidia now", "\uff22\uff55\uff59 Nvidia now", "\u0412uy Nvidia now", "x" * 297 + " Buy",
])
def test_news_disguised_headlines_are_withheld_on_the_page(nvda_client, headline):
    resp = news_app(nvda_client, news=[story(1, headline)])[0].get("/summary/NVDA")
    sec = news_section(text_of(resp))
    assert sec.count('data-headline="hidden"') == 1 and "Nvidia now" not in sec and "xxx" not in sec
    assert_clean(resp)


def test_news_says_when_the_provider_answer_was_full(nvda_client):
    """Measured live: Finnhub returns about 250 articles per request, so a busy company gets only the last days."""
    many = [story(i, f"Headline number {i}", day="2026-08-25", hour=i % 20) for i in range(1, 247)]
    resp = news_app(nvda_client, news=many)[0].get("/summary/NVDA")
    sec = news_section(text_of(resp))
    assert sec.count('<li class="news-item"') == 246 and ">246</bdi> כתבות" in sec
    assert ('<p class="news-note news-capped">Finnhub מחזיר עד כ-<bdi dir="ltr" class="num">250</bdi> כתבות בבקשה, '
            'מהחדשה לישנה. ייתכן שכתבות מוקדמות יותר בתקופה לא התקבלו.</p>') in sec
    assert ">25.08.2026</bdi> ל-" in sec                    # the dates that really arrived, not the whole period
    assert_clean(resp)


# ---------- results announced after the last filed report ----------

from tests.conftest import with_filings  # noqa: E402

ANNOUNCED_ROW = {"filingDate": "2026-11-17", "reportDate": "2026-11-17", "items": "2.02,9.01",
                 "accessionNumber": "0001045810-26-000088", "primaryDocument": "nvda-20261117.htm"}
ANNOUNCED_LINK = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/nvda-20261117.htm"
NEW_QUARTER = {"period": "2026-10-25", "eps": 2.6994}
FRESH_METRICS = {**PEER_METRICS, "NVDA": {"pe_ttm": 16.03, "eps_ttm": 9.3068, "market_cap": 4_981_229,
                                          "latest_quarter": NEW_QUARTER}}
FRESH_CALENDAR = [{"date": "2026-11-17", "revenue": 115_844_000_000.0, "eps": 2.68}]


def fresh_app(nvda_submissions, nvda_facts, rows=(ANNOUNCED_ROW,), metrics=FRESH_METRICS, finnhub=None, **stub):
    client = make_client(with_filings(nvda_submissions, list(rows)), nvda_facts)
    fh = finnhub if finnhub is not None else StubFinnhub(
        quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=metrics, calendar=FRESH_CALENDAR, **stub)
    return create_app(client, finnhub=fh, tiingo=StubTiingo(CLOSES)).test_client(), fh


def fresh_block(html: str) -> str:
    return re.search(r'<section class="panel fresh".*?</section>', html, re.S).group(0)


def test_new_results_block_with_the_official_announcement_and_the_new_numbers(nvda_submissions, nvda_facts):
    http, fh = fresh_app(nvda_submissions, nvda_facts)
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    block = fresh_block(html)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9 and 'data-numbers="yes"' in block
    assert '<h2>פורסמו תוצאות חדשות ב-<bdi dir="ltr" class="num">17.11.2026</bdi></h2>' in block
    assert ("הדוח המלא של הרבעון הזה עוד לא הוגש ל-SEC. שאר העמוד מבוסס על הדוח האחרון שהוגש, "
            'לתקופה שהסתיימה ב-<bdi dir="ltr" class="num">26.07.2026</bdi>.') in block
    assert f'<a class="btn btn-small" href="{ANNOUNCED_LINK}" target="_blank" rel="noopener noreferrer">' in block
    assert "הודעת התוצאות באתר SEC" in block
    for label, value in (("הכנסות הרבעון החדש", "115,844"), ("רווח למניה ברבעון החדש", "$2.70"),
                         ("רווח למניה, 12 חודשים", "$9.31"), ("מכפיל רווח מעודכן", "16.0x")):
        assert re.search(rf"<dt>{re.escape(label)}</dt><dd><bdi dir=\"ltr\" class=\"num\">{re.escape(value)}</bdi>", block), label
    assert ('המספרים האלה הם של Finnhub, וכוללים את הרבעון שהסתיים ב-<bdi dir="ltr" class="num">25.10.2026</bdi>.'
            in block) and "שעון ישראל" in block
    assert ("earnings_calendar", "NVDA", "2026-11-14", "2026-11-20") in fh.calls
    assert_clean(resp)


def test_new_results_block_sits_under_the_header_and_marks_our_multiple(nvda_submissions, nvda_facts):
    html = text_of(fresh_app(nvda_submissions, nvda_facts)[0].get("/summary/NVDA"))
    assert html.index('class="panel summary-head"') < html.index('id="fresh"') < html.index('id="reading"')
    head = re.search(r'<section class="panel summary-head">.*?</section>', html, re.S).group(0)
    assert ">25.6x<" in head and '<span class="fact-sub">לפי הדוח האחרון שהוגש</span>' in head
    # every computed number still comes from the filed report: the rest of the page is unchanged
    plain = text_of(valuation_app(make_client(nvda_submissions, nvda_facts)).get("/summary/NVDA"))
    assert html[html.index('id="reading"'):html.index('id="valuation"')] == plain[plain.index('id="reading"'):plain.index('id="valuation"')]


def test_no_block_without_a_newer_announcement(nvda_client, nvda_submissions, nvda_facts):
    for http in (valuation_app(nvda_client),
                 fresh_app(nvda_submissions, nvda_facts, rows=[{**ANNOUNCED_ROW, "filingDate": "2026-08-26"}])[0],
                 fresh_app(nvda_submissions, nvda_facts, rows=[{**ANNOUNCED_ROW, "items": "5.02,9.01"}])[0]):
        html = text_of(http.get("/summary/NVDA"))
        assert 'id="fresh"' not in html and "פורסמו תוצאות חדשות" not in html and "לפי הדוח האחרון שהוגש" not in html


def test_no_block_once_the_full_report_is_filed(nvda_submissions, nvda_facts):
    rows = [ANNOUNCED_ROW, {"form": "10-Q", "filingDate": "2026-11-19", "reportDate": "2026-10-25", "items": "",
                            "accessionNumber": "0001045810-26-000090", "primaryDocument": "nvda-20261025.htm"}]
    resp = fresh_app(nvda_submissions, nvda_facts, rows=rows)[0].get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and 'id="fresh"' not in html
    assert "קיים דוח חדש יותר" in html                       # the existing notice about a report without data yet


def test_block_without_provider_numbers_still_states_the_gap(nvda_submissions, nvda_facts):
    """The provider has not caught up yet, or there is no key: the announcement and its link are still shown."""
    for http in (fresh_app(nvda_submissions, nvda_facts, metrics=PEER_METRICS)[0],
                 create_app(make_client(with_filings(nvda_submissions, [ANNOUNCED_ROW]), nvda_facts)).test_client()):
        resp = http.get("/summary/NVDA")
        block = fresh_block(text_of(resp))
        assert 'data-numbers="no"' in block and "פורסמו תוצאות חדשות" in block and ANNOUNCED_LINK in block
        assert "<dl" not in block and "המספרים האלה" not in block
        assert_clean(resp)


def test_block_leaves_out_what_the_provider_does_not_have(nvda_submissions, nvda_facts):
    http, _ = fresh_app(nvda_submissions, nvda_facts, calendar_error=PriceError(status=429))
    block = fresh_block(text_of(http.get("/summary/NVDA")))
    assert "הכנסות הרבעון החדש" not in block and "$2.70" in block and "16.0x" in block


def test_announcement_crash_never_breaks_the_page(nvda_submissions, nvda_facts, caplog):
    http, _ = fresh_app(nvda_submissions, nvda_facts, calendar_error=RuntimeError("boom"))
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<tr data-key=') == 9 and 'id="fresh"' not in html
    assert "boom" not in html and "Announcement check failed" in caplog.text
    assert_clean(resp)


def test_block_has_no_scripts_inline_styles_or_links_outside_sec(nvda_submissions, nvda_facts):
    resp = fresh_app(nvda_submissions, nvda_facts)[0].get("/summary/NVDA")
    html = text_of(resp)
    block = fresh_block(html)
    assert resp.headers["Content-Security-Policy"] == CSP
    assert " style=" not in block and "<script" not in block.lower()
    assert SEC_LINK.findall(block) == [ANNOUNCED_LINK]
    external = [u for u in SEC_LINK.findall(html) if u.startswith("http")]
    assert all(u.startswith("https://www.sec.gov/") for u in external)       # no news in this stub: SEC only


# ---------- the new quarter, read from the results announcement itself ----------

from tests.conftest import (  # noqa: E402
    ANNOUNCED_EXHIBIT_URL, ANNOUNCED_INDEX_URL, announced_company, announced_routes,
)

NEW_QUARTER_NOTE = "נתוני הרבעון החדש, מתוך הודעת התוצאות שהוגשה ל-SEC ב-"


def announced_app(nvda_submissions, nvda_facts, recorded, exhibit_html=None, calendar=FRESH_CALENDAR, routes=None,
                  rows=(ANNOUNCED_ROW,)):
    """The app when NVDA's results of 17.11.2026 are announced and the 10-Q is not filed; returns (http, session)."""
    submissions, facts = announced_company(nvda_submissions, nvda_facts, recorded, rows=rows)
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, submissions),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, facts),
        **(announced_routes(recorded, exhibit_html) if routes is None else routes),
    })
    finnhub = StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=FRESH_METRICS, calendar=calendar)
    client = SecClient(TEST_UA, session=session, min_interval=0)
    return create_app(client, finnhub=finnhub, tiingo=StubTiingo(CLOSES)).test_client(), session


def without_guidance(html: str) -> str:
    return re.sub(r'<div class="guide" id="guidance".*?</div>\s*(?=<div class="say-sides">)', "", html, flags=re.S)


def new_quarter(html: str) -> str:
    """The comparison read from the announcement: from its opening tag to the next comparison."""
    found = re.search(r'<div class="comparison[^"]*" data-basis="announced">.*?(?=<div class="comparison|<p class="table-foot">)', html, re.S)
    return found.group(0) if found else ""


def shown(text: str) -> str:
    return f'<bdi dir="ltr" class="num">{text}</bdi>'


def test_the_new_quarter_is_shown_first_read_from_the_announcement(nvda_submissions, nvda_facts, nvda_announced):
    http, session = announced_app(nvda_submissions, nvda_facts, nvda_announced)
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    section = reading(html)
    assert resp.status_code == 200 and 'data-status="ok"' in section
    assert section.index('data-basis="announced"') < section.index('data-basis="quarter"')      # above the last filed report
    new = new_quarter(html)
    assert 'class="comparison comparison-announced"' in new and "הרבעון החדש מול הרבעון המקביל אשתקד" in new
    assert NEW_QUARTER_NOTE + shown("17.11.2026") + ". הדוח המלא טרם הוגש." in new
    assert f'<a href="{ANNOUNCED_EXHIBIT_URL}" target="_blank" rel="noopener noreferrer">הודעת התוצאות ב-SEC ↗</a>' in new
    # the 10-Q of the same quarter a year earlier placed it at stage 7: the company did not rise, it stayed
    assert 'data-from="7" data-to="7"' in new and f"נשארה בשלב {shown('7')}" in new and "משלב" not in new
    assert f'<p class="stage-verdict">{STAYED_AT_THE_TOP_HE}</p>' in new
    revenue, efficiency = line(new, "revenue"), line(new, "efficiency")
    assert shown("57,006") in revenue and shown("115,844") in revenue and "+103.2%" in revenue
    assert shown("36.8%") in efficiency and shown("33.1%") in efficiency and "-3.7 pp" in efficiency
    assert shown("36,010") in line(new, "operating_income") and shown("77,520") in line(new, "operating_income")
    assert shown("31,910") in line(new, "net_income") and shown("65,287") in line(new, "net_income")
    assert f"עד {shown('26.10.2025')}" in new and f"עד {shown('25.10.2026')}" in new
    assert "מעבר מרווח נקי של 31.9 מיליארד דולר לרווח נקי של 65.3 מיליארד דולר" in new
    previous = new[new.index('data-line="previous_quarter"'):]
    assert shown("96,221") in previous and "+20.4%" in previous and shown("26.07.2026") in previous
    assert_clean(resp)
    fetched = [url for url, _ in session.calls if "/Archives/" in url]
    assert fetched[:2] == [ANNOUNCED_INDEX_URL, ANNOUNCED_EXHIBIT_URL]        # the new quarter: one exhibit is enough
    folder = ANNOUNCED_INDEX_URL.rsplit("/", 1)[0]
    # the guidance is looked for in every exhibit of the same announcement, and nowhere else
    assert fetched[2:4] == fetched[:2] and len(fetched) == 6 and all(url.startswith(folder + "/") for url in fetched)


def test_every_number_of_the_new_quarter_links_to_the_announcement(nvda_submissions, nvda_facts, nvda_announced):
    html = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced)[0].get("/summary/NVDA"))
    new = new_quarter(html)
    for key in ("revenue", "efficiency", "operating_income", "net_income"):
        row_html = line(new, key)
        cells = re.findall(r'<td class="cell" data-label="[^"]*">(.*?)</td>', row_html, re.S)
        assert len(cells) == 2
        for cell in cells:
            assert '<details class="src" name="src">' in cell and "הודעת תוצאות" in cell
            assert f'href="{ANNOUNCED_EXHIBIT_URL}"' in cell and "0001045810-26-000088" in cell
    prior_revenue = re.findall(r'<td class="cell" data-label="תקופה מקבילה">(.*?)</td>', line(new, "revenue"), re.S)[0]
    assert "הנתון הרשמי של אותו רבעון, לאימות" in prior_revenue and "0001045810-25-" in prior_revenue
    assert set(SEC_LINK.findall(new)) <= {ANNOUNCED_EXHIBIT_URL} | {u for u in SEC_LINK.findall(new) if u.startswith("https://www.sec.gov/Archives/edgar/data/1045810/")}
    assert all(u.startswith("https://www.sec.gov/") for u in SEC_LINK.findall(new))


def test_the_last_filed_report_stays_below_and_says_what_it_is(nvda_submissions, nvda_facts, nvda_announced, nvda_client):
    html = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced)[0].get("/summary/NVDA"))
    filed = comparison(html, "quarter")
    assert '<p class="basis-note">לפי הדוח האחרון שהוגש.</p>' in filed and "comparison-announced" not in filed
    assert shown("96,221") in line(filed, "revenue") and shown("46,743") in line(filed, "revenue")
    block = fresh_block(html)
    assert ("הדוח המלא של הרבעון הזה עוד לא הוגש ל-SEC. היחסים והתמחור מבוססים על הדוח האחרון שהוגש, "
            'לתקופה שהסתיימה ב-<bdi dir="ltr" class="num">26.07.2026</bdi>.') in block and "יוצא מן הכלל" not in block
    assert "מספרי הרבעון החדש נקראו בקוד מתוך הודעת התוצאות" in reading(html)
    plain = text_of(create_app(nvda_client).test_client().get("/summary/NVDA"))
    assert "basis-note" not in plain and "הודעת התוצאות" not in plain and 'data-basis="announced"' not in plain


REFUSED_DOCUMENTS = {
    "no table": "<p>NVIDIA today reported record revenue.</p>",
    "no scale": None,                      # filled below from the real document
    "empty": "",
    "broken": "<table><tr><td>Revenue</td><td>" * 500,
}


@pytest.mark.parametrize("case", ["no table", "no scale", "empty", "broken", "missing", "index missing", "sec down"])
def test_when_the_reader_refuses_the_page_is_exactly_as_it_was(nvda_submissions, nvda_facts, nvda_announced, case, monkeypatch):
    import backend.app as app_module

    exhibit = nvda_announced["exhibit_html"]
    documents = {**REFUSED_DOCUMENTS, "no scale": exhibit.replace("millions", "units").replace("Millions", "Units")}
    if case == "missing":
        routes = {ANNOUNCED_INDEX_URL: FakeResponse(200, content=nvda_announced["index_headers"].encode())}
    elif case == "index missing":
        routes = {}
    elif case == "sec down":
        routes = {ANNOUNCED_INDEX_URL: FakeResponse(503)}
    else:
        routes = announced_routes(nvda_announced, documents[case])
    refused = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced, routes=routes)[0].get("/summary/NVDA"))
    monkeypatch.setattr(app_module, "build_announced_quarter", lambda *a, **k: None)        # the page before this feature
    before = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced)[0].get("/summary/NVDA"))
    # the guidance is read from the same documents and says so itself when SEC cannot be reached
    assert without_guidance(refused) == without_guidance(before)
    assert 'data-basis="announced"' not in refused and "basis-note" not in refused and 'id="fresh"' in refused


@pytest.mark.parametrize("change", [
    ("57,006", "57,106"),          # the year-ago column does not reproduce the official revenue
    ("31,910", "31,810"),          # ... nor the official net income
    ("36,010", "36,110"),          # ... nor the official operating income
    ("293,681", "293,781"),        # previous year to date plus the quarter is not the announced year to date
    ("October 25,", "July 26,"),   # not a quarter that ended after the last filed report
])
def test_a_document_that_fails_a_gate_changes_nothing(nvda_submissions, nvda_facts, nvda_announced, change):
    assert nvda_announced["exhibit_html"].count(change[0]) >= 1
    tampered = nvda_announced["exhibit_html"].replace(*change)
    html = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced, exhibit_html=tampered)[0].get("/summary/NVDA"))
    assert 'data-basis="announced"' not in html and 'data-basis="quarter"' in html and 'id="fresh"' in html


def test_provider_revenue_that_differs_keeps_the_new_quarter_off_the_page(nvda_submissions, nvda_facts, nvda_announced):
    other = [{"date": "2026-11-17", "revenue": 115_000_000_000.0, "eps": 2.68}]
    html = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced, calendar=other)[0].get("/summary/NVDA"))
    assert 'data-basis="announced"' not in html and 'data-basis="quarter"' in html
    none = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced, calendar=[])[0].get("/summary/NVDA"))
    assert 'data-basis="announced"' in none                     # the provider has nothing: the other gates decide


def test_nothing_of_the_document_itself_reaches_the_page(nvda_submissions, nvda_facts, nvda_announced):
    """The document passes every gate and is full of markup: only its numbers and dates are used."""
    evil = '<script>alert("pwned")</script><img src=x onerror=alert(1)>EVILMARKER'
    hostile = (nvda_announced["exhibit_html"].replace("<td>", f"<td><span title='{XSS}'></span>")
               .replace("</table>", f"<tr><td>{evil}</td><td>javascript:alert(1)</td></tr></table>")
               + f"<p>{evil}</p><style>body{{background:url(https://evil.example/x)}}</style>")
    resp = announced_app(nvda_submissions, nvda_facts, nvda_announced, exhibit_html=hostile)[0].get("/summary/NVDA")
    html = text_of(resp)
    assert 'data-basis="announced"' in html and shown("115,844") in new_quarter(html)
    for marker in ("EVILMARKER", "pwned", "onerror", "javascript:", "evil.example", "alert("):
        assert marker not in html
    assert resp.headers["Content-Security-Policy"] == CSP
    assert " style=" not in reading(html) and "<script" not in html.lower()
    assert all(u.startswith("https://www.sec.gov/") for u in SEC_LINK.findall(html))
    assert_clean(resp)


def test_an_exhibit_address_outside_the_filing_is_never_requested(nvda_submissions, nvda_facts, nvda_announced):
    index = nvda_announced["index_headers"].replace("q3fy27pr.htm", "../../../../cgi-bin/browse-edgar.htm")
    routes = {ANNOUNCED_INDEX_URL: FakeResponse(200, content=index.encode())}
    http, session = announced_app(nvda_submissions, nvda_facts, nvda_announced, routes=routes)
    assert http.get("/summary/NVDA").status_code == 200
    for url, kwargs in session.calls:
        assert url.startswith(("https://www.sec.gov/", "https://data.sec.gov/")) and kwargs["allow_redirects"] is False
        assert ".." not in url and "cgi-bin" not in url


def test_no_announcement_no_request_for_exhibits(nvda_submissions, nvda_facts, nvda_announced):
    http, session = announced_app(nvda_submissions, nvda_facts, nvda_announced, rows=())
    html = text_of(http.get("/summary/NVDA"))
    assert 'data-basis="announced"' not in html and not [url for url, _ in session.calls if "/Archives/" in url]


def test_banks_are_never_read_from_an_announcement(nvda_submissions, nvda_facts, nvda_announced):
    submissions = {**nvda_submissions, "sic": "6021"}
    http, session = announced_app(submissions, nvda_facts, nvda_announced)
    assert http.get("/summary/NVDA").status_code == 200
    assert not [url for url, _ in session.calls if "/Archives/" in url]


def test_a_crash_while_reading_the_announcement_never_breaks_the_page(nvda_submissions, nvda_facts, nvda_announced,
                                                                    monkeypatch, caplog):
    import backend.app as app_module

    def boom(*args, **kwargs):
        raise RecursionError("secret-internal-detail")

    monkeypatch.setattr(app_module, "build_announced_quarter", boom)
    resp = announced_app(nvda_submissions, nvda_facts, nvda_announced)[0].get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and 'data-basis="quarter"' in html and 'data-basis="announced"' not in html
    assert "secret-internal-detail" not in html and "Reading the results announcement failed" in caplog.text
    assert_clean(resp)


def test_a_crash_while_showing_the_new_quarter_leaves_the_filed_report(nvda_submissions, nvda_facts, nvda_announced,
                                                                     monkeypatch, caplog):
    import backend.app as app_module

    real = app_module.build_niv_view

    def boom(result, announced=None):
        if announced is not None:
            raise OverflowError("secret-internal-detail")
        return real(result)

    monkeypatch.setattr(app_module, "build_niv_view", boom)
    resp = announced_app(nvda_submissions, nvda_facts, nvda_announced)[0].get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and 'data-basis="quarter"' in html and 'data-basis="announced"' not in html
    assert "secret-internal-detail" not in html and "Showing the announced quarter failed" in caplog.text


def test_the_new_quarter_alone_when_the_filed_report_cannot_be_read(nvda_submissions, nvda_facts, nvda_announced, monkeypatch):
    import backend.app as app_module

    def boom(*args, **kwargs):
        raise KeyError("x")

    monkeypatch.setattr(app_module, "report_analysis", boom)
    html = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced)[0].get("/summary/NVDA"))
    assert 'data-status="ok"' in reading(html) and 'data-basis="announced"' in html and 'data-basis="quarter"' not in html


# ---------- the year to date in a regular quarterly report, and the stage rule (Niv, 1.12.2026) ----------

def year_to_date_block(html: str) -> str:
    found = re.search(r'<div class="comparison[^"]*" data-basis="year_to_date">.*?(?=<div class="comparison|<p class="table-foot">)', html, re.S)
    return found.group(0) if found else ""


def test_quarterly_report_shows_the_six_months_after_the_quarter(http):
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    block = year_to_date_block(html)
    assert "<h3>שישה חודשים מתחילת השנה מול התקופה המקבילה אשתקד</h3>" in block
    assert 'data-from="" data-to="7"' in block
    revenue, efficiency, net = line(block, "revenue"), line(block, "efficiency"), line(block, "net_income")
    assert shown("90,805") in revenue and shown("177,837") in revenue and "+95.8%" in revenue
    assert shown("44.9%") in efficiency and shown("34.1%") in efficiency and "-10.8 pp" in efficiency
    assert shown("45,197") in net and shown("118,010") in net and "+" not in net
    assert shown("50,078") in line(block, "operating_income") and shown("117,270") in line(block, "operating_income")
    assert f"עד {shown('27.07.2025')}" in block and f"עד {shown('26.07.2026')}" in block
    assert "מעבר מרווח נקי של 45.2 מיליארד דולר לרווח נקי של 118 מיליארד דולר." in block
    assert 'data-line="previous_quarter"' not in block and "basis-note" not in block
    assert "26.01.2026" in revenue and LATEST_ACCN in revenue                    # the source: this 10-Q, six months
    assert all(u.startswith("https://www.sec.gov/") for u in SEC_LINK.findall(block))
    assert_clean(resp)


def test_new_quarter_then_the_quarter_and_the_year_to_date_of_the_last_report(nvda_submissions, nvda_facts, nvda_announced):
    html = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced)[0].get("/summary/NVDA"))
    section = reading(html)
    order = [section.index(f'data-basis="{basis}"') for basis in ("announced", "quarter", "year_to_date")]
    assert order == sorted(order) and section.count('<div class="comparison') == 3
    assert section.count('<p class="basis-note">לפי הדוח האחרון שהוגש.</p>') == 2
    assert "basis-announced" not in year_to_date_block(html)


def test_slow_growth_with_a_growing_profit_is_stage_6_on_the_page(nvda_submissions, nvda_facts):
    facts = copy.deepcopy(nvda_facts)
    for fact in facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"]:
        if fact["accn"] == LATEST_ACCN and (fact["start"], fact["end"]) == ("2025-04-28", "2025-07-27"):
            fact["val"] = 92_000_000_000                      # the same quarter a year earlier: growth of 4.6%
    # a year ago the profit had not grown, so the company stood at stage 6 then as well
    slow = {"Revenues": 30_040_000_000, "OperatingIncomeLoss": 18_642_000_000, "NetIncomeLoss": 30_000_000_000}
    html = text_of(page(make_client(*with_year_ago_report(nvda_submissions, facts, slow)), "/summary/NVDA"))
    q = comparison(html, "quarter") + html[html.index('data-basis="quarter"'):html.index('data-basis="year_to_date"')]
    assert 'data-from="6" data-to="6"' in q and "+4.6%" in line(q, "revenue")
    assert "נשארה בשלב" in q and "ירידה או עמידה באותו שלב" in q
    assert "הרווח הנקי גדל, אבל הצמיחה בהכנסות אינה דו-ספרתית: שלב 6 ולא שלב 7." in q


def test_headline_speaks_for_the_whole_product_and_copy_has_no_long_dashes():
    """Guy, 13.12.2026: the product is not only report analysis, so the big headline does not say so."""
    templates = Path(__file__).resolve().parent.parent / "frontend" / "templates"
    home, account = ((templates / name).read_text(encoding="utf-8") for name in ("home.html", "account.html"))
    assert "<h1>מהסריקה ועד העסקה</h1>" in home and "<h2>מהסריקה ועד העסקה</h2>" in account
    assert "בעברית" not in home and "בעברית" not in account                                  # the product is a trading strategy, not a translation
    assert home.count('class="lead"') == 1 and 'class="hint"' not in home          # one short line under the headline
    for name in ("base.html", "home.html", "account.html", "error.html"):
        text = (templates / name).read_text(encoding="utf-8")
        assert "ניתוח דוחות כספיים לחברות אמריקאיות" not in text and "מהווה" not in text, name
        assert "\u2014" not in text and "\u2013" not in text, name


# ---- the analysis page as a designed page: the stage ladder and the drawings beside the numbers ----

def test_stage_panel_draws_the_seven_rungs_and_marks_now_and_last_year(nvda_submissions, nvda_facts):
    rose = {"Revenues": 30_040_000_000, "OperatingIncomeLoss": 18_642_000_000, "NetIncomeLoss": 30_000_000_000}
    html = text_of(page(make_client(*with_year_ago_report(nvda_submissions, nvda_facts, rose)), "/summary/NVDA"))
    block = comparison(html, "quarter")
    ladder = re.search(r'<ol class="ladder" aria-hidden="true">.*?</ol>', block, re.S).group(0)
    assert ladder.count('<li class="rung rung-') == 7
    assert re.findall(r'<li class="rung rung-(\d)', ladder) == ["7", "6", "5", "4", "3", "2", "1"]
    assert 'class="rung rung-7 now"' in ladder and "<em>עכשיו</em>" in ladder
    assert 'class="rung rung-6 was"' in ladder and "<em>אשתקד</em>" in ladder
    assert ladder.count("<em>") == 2
    assert '<span class="stage-n" aria-hidden="true"><bdi dir="ltr" class="num">7</bdi></span>' in block
    assert html.count('<ol class="ladder"') == html.count('<div class="comparison')
    # the six months have no report of a year ago to be placed by: only "now" is marked on their ladder
    six = re.search(r'<ol class="ladder" aria-hidden="true">.*?</ol>', year_to_date_block(html), re.S).group(0)
    assert six.count("<em>") == 1 and "<em>עכשיו</em>" in six and " was" not in six


def test_every_line_of_the_reading_has_a_drawing_sized_by_a_class(http):
    html = text_of(http.get("/summary/NVDA"))
    block = comparison(html, "quarter")
    for key in ("revenue", "operating_income", "net_income"):
        art = re.search(r'<td class="art" aria-hidden="true">(.*?)</td>', line(block, key), re.S).group(1)
        levels = [int(n) for n in re.findall(r"lvl-(\d+)", art)]
        assert len(levels) == 2 and max(levels) == 100 and all(0 <= n <= 100 for n in levels)
        assert levels[1] == 100 and "loss" not in art          # every one of the three grew, so today is the tall bar
    ring = re.search(r'<td class="art" aria-hidden="true">(.*?)</td>', line(block, "efficiency"), re.S).group(1)
    assert '<svg class="ring"' in ring
    assert 'class="ring-now"' in ring and 'stroke-dasharray="33.8 100"' in ring
    assert 'class="ring-was"' in ring and 'stroke-dasharray="39.2 100"' in ring
    assert "style=" not in reading(html) and "<script" not in reading(html)


def test_stylesheet_carries_every_drawing_level(http):
    css = http.get("/static/css/app.css").get_data(as_text=True)
    for n in range(101):
        assert f".lvl-{n} {{ --lvl: {n}%; }}" in css
    assert ".lvl-101" not in css


def test_a_loss_is_drawn_as_a_loss(nvda_submissions, nvda_facts):
    facts = copy.deepcopy(nvda_facts)
    for fact in facts["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]:
        if fact["end"] == "2026-07-26":
            fact["val"] = -abs(fact["val"])
    html = text_of(page(make_client(nvda_submissions, facts), "/summary/NVDA"))
    art = re.search(r'<td class="art" aria-hidden="true">(.*?)</td>', line(comparison(html, "quarter"), "net_income"), re.S).group(1)
    assert re.search(r'<i class="on lvl-\d+ loss">', art)


def test_page_has_no_long_dash_anywhere(http, nvda_submissions, nvda_facts):
    facts = copy.deepcopy(nvda_facts)
    facts["facts"]["us-gaap"].pop("GrossProfit", None)
    for html in (text_of(http.get("/summary/NVDA")), text_of(page(make_client(nvda_submissions, facts), "/summary/NVDA"))):
        assert "\u2014" not in html and "\u2013" not in html


# ---------- the conclusions: what is strong and what to check, above the proofs ----------

from backend.ratios import analyze as _real_analyze  # noqa: E402

def conclusions(html: str) -> str:
    found = re.search(r'<section class="panel conclusions" id="conclusions">.*?</section>', html, re.S)
    return found.group(0).replace("\u00a0", " ") if found else ""      # "stage 7" never breaks across lines


def point(block: str, key: str) -> str:
    return re.search(rf'<li class="say-item" data-point="{key}">.*?</li>', block, re.S).group(0)


def side(block: str, name: str) -> str:
    return re.search(rf'<div class="say-side say-{name}" data-side="{name}">.*?</div>\s*(?=<div class="say-side|</div>\s*</section>)',
                     block, re.S).group(0)


def test_conclusions_open_the_analysis_with_what_the_sections_below_show(nvda_client):
    resp = valuation_app(nvda_client).get("/summary/NVDA")
    html = text_of(resp)
    block = conclusions(html)
    assert resp.status_code == 200 and html.count('class="panel conclusions"') == 1
    assert html.index('class="panel summary-head"') < html.index('id="conclusions"') < html.index('id="reading"')
    assert '<h2 class="say-label">המסקנות</h2>' in block
    assert ("החברה בשלב 7, הגבוה במודל: <mark>צומחת, מתייעלת ומרוויחה יותר</mark>. "
            "שלוש נקודות שווה לבדוק.") in block
    strong, check = side(block, "strong"), side(block, "check")
    assert "<h3>מה חזק</h3>" in strong and "<h3>מה לבדוק</h3>" in check
    assert re.findall(r'data-point="(\w+)"', strong) == ["growth", "efficiency", "net_income"]
    assert re.findall(r'data-point="(\w+)"', check) == ["margin_down", "debt", "valuation"]
    growth = point(block, "growth")
    assert 'href="#reading"' in growth and "ההכנסות יותר מהוכפלו מול הרבעון המקביל אשתקד." in growth
    assert '<bdi dir="ltr" class="num say-value good"><span class="arrow" aria-hidden="true">▲</span> +105.9%</bdi><span class="sr-only">לטובה</span>' in growth
    assert "ההוצאות ירדו מ-39.2 ל-33.8 דולר על כל 100 דולר הכנסות." in point(block, "efficiency")
    net = point(block, "net_income")
    assert "הרווח הנקי גדל מ-26.4 מיליארד דולר ל-59.7 מיליארד דולר." in net and "say-value" not in net
    margin = point(block, "margin_down")
    assert 'href="#ratios"' in margin and "שיעור הרווח הנקי ירד" in margin and "מ-71.5% בדוח הקודם ל-62.0%." in margin
    assert 'say-value bad"><span class="arrow" aria-hidden="true">▼</span> -9.5 pp</bdi><span class="sr-only">לרעה</span>' in margin
    assert "חוב להון עלה מ-0.04 בדוח הקודם ל-0.15." in point(block, "debt")
    value = point(block, "valuation")
    assert 'href="#valuation"' in value and "יקרה מול עצמה, זולה מול המתחרות" in value
    assert "מכפיל הרווח 25.6. החציון שלה ב-3 הרבעונים האחרונים 15.3, וחציון המתחרות 35.8." in value
    assert '<bdi dir="ltr" class="num say-value neutral">25.6x</bdi>' in value
    assert_clean(resp)
    assert " style=" not in html and "—" not in block and "–" not in block


def test_every_conclusion_leads_to_a_section_that_is_on_the_page(nvda_client):
    html = text_of(valuation_app(nvda_client).get("/summary/NVDA"))
    targets = set(re.findall(r'<a class="say-row" href="#(\w+)"', conclusions(html)))
    assert targets == {"reading", "ratios", "valuation"}
    for target in targets:
        assert html.count(f' id="{target}"') == 1


def test_conclusions_repeat_the_numbers_of_the_tables_below(nvda_client):
    """The block may never show a number that the page below does not show."""
    html = text_of(valuation_app(nvda_client).get("/summary/NVDA"))
    assert "+105.9%" in line(reading(html), "revenue") and "-5.4 pp" in line(reading(html), "efficiency")
    block = conclusions(html)
    for key, table_row in (("margin_down", row(html, "net_margin")), ("debt", row(html, "debt_to_equity"))):
        chip = re.search(r'</span> ([^<]+)</bdi>', point(block, key)).group(1)
        assert f"</span> {chip}</bdi>" in table_row                 # the same change, written the same way
    assert "</span> -5.4 pp</bdi>" in point(block, "efficiency") and "</span> +105.9%</bdi>" in point(block, "growth")
    assert "\u00a0" in text_of(valuation_app(nvda_client).get("/summary/NVDA")).split('class="say-lead"')[1][:80]


def test_without_prices_the_conclusions_keep_what_the_report_alone_shows(http):
    block = conclusions(text_of(http.get("/summary/NVDA")))
    assert re.findall(r'data-point="(\w+)"', block) == ["growth", "efficiency", "net_income", "margin_down", "debt"]
    assert "שתי נקודות שווה לבדוק." in block


def test_conclusions_of_the_new_quarter_say_which_lines_come_from_the_filed_report(nvda_submissions, nvda_facts, nvda_announced):
    html = text_of(announced_app(nvda_submissions, nvda_facts, nvda_announced)[0].get("/summary/NVDA"))
    block = conclusions(html)
    assert "ברבעון החדש החברה נשארה בשלב 7, הגבוה במודל" in block
    assert "ההכנסות יותר מהוכפלו מול הרבעון המקביל אשתקד." in point(block, "growth")      # 103.2%, the new quarter
    assert "+103.2%" in point(block, "growth") and "מ-36.8 ל-33.1 דולר" in point(block, "efficiency")
    assert 'data-point="valuation"' not in block            # the fresh panel above shows the updated multiple
    assert "מ-31.9 מיליארד דולר ל-65.3 מיליארד דולר" in point(block, "net_income")
    assert "לפי הדוח האחרון שהוגש." in point(block, "margin_down") and "לפי הדוח האחרון שהוגש." in point(block, "debt")
    assert "הדוח האחרון" not in point(block, "growth")


def test_a_crash_in_the_conclusions_leaves_the_rest_of_the_page(nvda_client, monkeypatch, caplog):
    import backend.app as app_module

    def boom(*args, **kwargs):
        raise ZeroDivisionError("secret-internal-detail")

    monkeypatch.setattr(app_module, "build_conclusions", boom)
    resp = valuation_app(nvda_client).get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and conclusions(html) == "" and 'data-basis="quarter"' in html
    assert 'data-key="gross_margin"' in html and "secret-internal-detail" not in html and "Conclusions failed" in caplog.text
    assert_clean(resp)


def test_no_readable_report_and_no_ratio_to_speak_of_means_no_conclusions(nvda_client, monkeypatch):
    import backend.app as app_module

    monkeypatch.setattr(app_module, "report_analysis", lambda *a, **k: (_ for _ in ()).throw(KeyError("x")))
    monkeypatch.setattr(app_module, "analyze", lambda *a, **k: {**_real_analyze(*a, **k), "previous": None})
    html = text_of(create_app(nvda_client).test_client().get("/summary/NVDA"))
    assert conclusions(html) == "" and 'data-key="gross_margin"' in html



def test_a_report_that_cannot_be_read_still_gets_the_lines_of_the_ratios(nvda_client, monkeypatch):
    import backend.app as app_module

    monkeypatch.setattr(app_module, "report_analysis", lambda *a, **k: (_ for _ in ()).throw(KeyError("x")))
    block = conclusions(text_of(create_app(nvda_client).test_client().get("/summary/NVDA")))
    assert "אין מספיק נתונים כדי למקם את החברה במודל שבעת השלבים." in block and "<mark>" not in block
    assert re.findall(r'data-point="(\w+)"', block) == ["margin_down", "debt"]
    assert "לא נמצאה נקודת חוזק במספרים של הדוח." in side(block, "strong")


def test_the_product_is_called_by_its_name_on_every_screen(nvda_client):
    """The bar and the browser tab carry the product's name; the analyzer is one part of it."""
    http = create_app(nvda_client).test_client()
    for path, title in (("/", "Tradix99"), ("/summary/NVDA", "סיכום · NVDA"), ("/no-such-page", None)):
        html = text_of(http.get(path))
        assert '<a class="brand" href="/"><bdi dir="ltr">Tradix99</bdi></a>' in html and "מנתח דוחות כספיים" not in html
        if title:
            assert f"<title>{title}</title>" in html
    templates = Path(__file__).resolve().parent.parent / "frontend" / "templates"
    assert "· Tradix99{% endblock %}" in (templates / "account.html").read_text(encoding="utf-8")
    assert all("מנתח דוחות כספיים" not in t.read_text(encoding="utf-8") for t in templates.glob("*.html"))


def test_a_verdict_that_is_not_about_a_trade_stands_as_it_is(nvda_submissions, nvda_facts):
    client = make_client(*with_year_ago_report(nvda_submissions, nvda_facts))
    quarter = comparison(text_of(create_app(client).test_client().get("/summary/NVDA")), "quarter")
    assert f'<p class="stage-verdict">{STAYED_AT_THE_TOP_HE}</p>' in quarter and "לפי השיטה" not in quarter

