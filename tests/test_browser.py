"""Real Chromium (Playwright) against a local server running the app with the NVDA fixture client."""
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api", reason="Playwright is not installed")
from werkzeug.serving import make_server  # noqa: E402

from backend import sec_client  # noqa: E402
from backend.app import create_app  # noqa: E402
from backend.sec_client import SecClient  # noqa: E402
from tests.conftest import (  # noqa: E402
    CLOSES, NVDA_CIK, PEER_METRICS, QUOTE, TEST_UA, TICKERS, FakeResponse, FakeSession, StubFinnhub, StubTiingo,
)


FILING_DAY_EVENING = 1787774400  # 26.08.2026 20:00 UTC, 23:00 in Israel: still the day the report was filed
NEWS = [
    {"id": i, "headline": f"NVIDIA headline number {i}", "source": "Yahoo", "timestamp": FILING_DAY_EVENING - i * 86400,
     "url": f"https://finance.yahoo.com/news/nvidia-{i}.html"} for i in range(1, 26)
] + [{"id": 99, "headline": "3 Stocks to Buy Now", "source": "Reuters", "timestamp": FILING_DAY_EVENING,
      "url": "https://www.reuters.com/markets/x"}]


@pytest.fixture(scope="module")
def base_url(nvda_facts, nvda_submissions):
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_submissions),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_facts),
    })
    finnhub = StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=PEER_METRICS, news=NEWS)
    app = create_app(SecClient(TEST_UA, session=session, min_interval=0), finnhub=finnhub, tiingo=StubTiingo(CLOSES))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def fresh_url(nvda_facts, nvda_submissions):
    """The same app when results were announced after the last filed report."""
    from tests.conftest import with_filings

    announced = {"filingDate": "2026-11-17", "reportDate": "2026-11-17", "items": "2.02,9.01",
                 "accessionNumber": "0001045810-26-000088", "primaryDocument": "nvda-20261117.htm"}
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, with_filings(nvda_submissions, [announced])),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_facts),
    })
    metrics = {**PEER_METRICS, "NVDA": {"pe_ttm": 16.03, "eps_ttm": 9.3068, "market_cap": 4_981_229,
                                        "latest_quarter": {"period": "2026-10-25", "eps": 2.6994}}}
    finnhub = StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=metrics, news=NEWS,
                          calendar=[{"date": "2026-11-17", "revenue": 115_844_000_000.0, "eps": 2.68}])
    app = create_app(SecClient(TEST_UA, session=session, min_interval=0), finnhub=finnhub, tiingo=StubTiingo(CLOSES))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            instance = pw.chromium.launch()
        except Exception as exc:  # browser binary missing
            pytest.skip(f"Chromium is not available: {exc}")
        yield instance
        instance.close()


@pytest.fixture
def page(browser, base_url):
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    # Only the local server is reachable; web fonts simply fall back.
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base_url) else route.abort())
    page = context.new_page()
    page.csp_errors = []
    page.on("console", lambda msg: page.csp_errors.append(msg.text) if "Content Security Policy" in msg.text else None)
    yield page
    context.close()


def source_summary(page, key, column=1):
    return page.locator(f"tr[data-key={key}] td:nth-of-type({column}) summary")


def test_full_flow_type_confirm_and_open_source(page, base_url):
    page.goto(base_url + "/")
    assert page.get_attribute("html", "dir") == "rtl"
    page.fill("#ticker", "nvda")
    page.click("button[type=submit]")
    page.wait_for_url("**/confirm?ticker=nvda")
    assert "NVIDIA CORP" in page.inner_text("h1")
    assert "26.07.2026" in page.inner_text("main")

    page.click("text=כן, לנתח")
    page.wait_for_url("**/summary/NVDA")
    assert page.locator("tr[data-key]").count() == 9
    assert source_summary(page, "gross_margin").inner_text().strip() == "75.0%"

    panel = page.locator("tr[data-key=roe] td:nth-of-type(1) .source")
    assert not panel.is_visible()
    source_summary(page, "roe").click()
    assert panel.is_visible()
    text = panel.inner_text()
    assert "NetIncomeLoss" in text and "StockholdersEquity" in text and "228,984" in text
    link = panel.locator("a").first
    assert link.get_attribute("href").startswith("https://www.sec.gov/")
    assert link.get_attribute("rel") == "noopener noreferrer"
    assert page.csp_errors == []


def test_panel_floats_without_moving_rows_and_stays_in_view(page, base_url):
    page.goto(base_url + "/summary/NVDA")
    next_row = page.locator("tr[data-key=current_ratio]")

    def document_y(locator):  # independent of any scrolling the click causes
        return locator.bounding_box()["y"] + page.evaluate("window.scrollY")

    before = document_y(next_row)
    for key, column in (("roe", 1), ("roe", 2), ("revenue_growth_yoy", 1)):
        source_summary(page, key, column).click()
        box = page.locator(f"tr[data-key={key}] td:nth-of-type({column}) .source").bounding_box()
        viewport = page.viewport_size
        assert box["x"] >= 0 and box["x"] + box["width"] <= viewport["width"]
        assert box["y"] >= 0
        assert page.evaluate("document.documentElement.scrollWidth") <= viewport["width"]
    assert document_y(next_row) == before


def test_only_one_source_open_at_a_time(page, base_url):
    page.goto(base_url + "/summary/NVDA")
    # an open panel covers the rows below it, so the second number is one above the first
    source_summary(page, "net_margin").click()
    source_summary(page, "gross_margin").click()
    assert page.locator("details.src[open]").count() == 1
    assert page.locator("tr[data-key=gross_margin] details").first.get_attribute("open") is not None
    source_summary(page, "gross_margin").click()  # clicking the number again closes it
    assert page.locator("details.src[open]").count() == 0


def test_numbers_are_ltr_inside_rtl_page(page, base_url):
    page.goto(base_url + "/summary/NVDA")
    assert page.evaluate("getComputedStyle(document.body).direction") == "rtl"
    number = page.locator("tr[data-key=gross_margin] summary bdi").first
    assert number.evaluate("el => getComputedStyle(el).direction") == "ltr"
    assert page.locator("h1 bdi").first.evaluate("el => getComputedStyle(el).direction") == "ltr"


def test_no_javascript_runs(page, base_url):
    page.goto(base_url + "/summary/NVDA")
    assert page.locator("script").count() == 0
    assert page.evaluate("typeof window.__x") == "undefined"
    assert page.csp_errors == []


def test_unknown_ticker_suggestion_click_leads_to_confirm(page, base_url):
    page.goto(base_url + "/")
    page.fill("#ticker", "NVDX")
    page.click("button[type=submit]")
    assert "אולי התכוונתם ל:" in page.inner_text("main")
    page.click(".suggestions a")
    page.wait_for_url("**/confirm?ticker=NVDA")
    assert "NVIDIA CORP" in page.inner_text("h1")


def test_narrow_phone_layout_has_no_horizontal_scroll(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 800})
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base_url) else route.abort())
    page = context.new_page()
    page.goto(base_url + "/summary/NVDA")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    source_summary(page, "roe").click()
    panel = page.locator("tr[data-key=roe] td:nth-of-type(1) .source")
    assert panel.is_visible()
    box = panel.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    context.close()


def test_valuation_section_chart_and_sources(page, base_url):
    page.goto(base_url + "/summary/NVDA")
    section = page.locator("#valuation")
    section.scroll_into_view_if_needed()
    assert section.is_visible() and section.get_attribute("data-status") == "ok"
    assert "$203.48" in page.inner_text("section.summary-head") and "שעון ישראל" in page.inner_text("section.summary-head")
    assert page.locator("#valuation svg.history-chart rect.col").count() == 3
    assert page.locator("#valuation svg.bar-track").count() == 6          # company, history, peers, 3 leaders
    assert page.locator("#valuation .peer").count() == 5

    pe = page.locator('#valuation [data-kpi="pe"]')
    assert pe.locator("summary").inner_text().strip() == "25.6x"
    panel = pe.locator(".source")
    assert not panel.is_visible()
    pe.locator("summary").click()
    assert panel.is_visible()
    text = panel.inner_text()
    assert "Finnhub" in text and "quote" in text and "בדיקה צולבת" in text and "25.8x" in text
    box = panel.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"]
    assert page.evaluate("document.documentElement.scrollWidth") <= page.viewport_size["width"]

    pe.locator("summary").click()
    eps = page.locator('#valuation [data-kpi="eps"]')
    eps.locator("summary").click()
    eps_text = eps.locator(".source").inner_text()
    assert "מספר מניות בדילול" in eps_text and "24,285" in eps_text and "ספקים אחרים" in eps_text
    assert page.locator("details.src[open]").count() == 1
    assert page.csp_errors == []


def test_valuation_history_points_open_with_sources(page, base_url):
    page.goto(base_url + "/summary/NVDA")
    page.locator("#valuation details.points > summary").click()
    rows = page.locator("#valuation table.points-table tbody tr")
    assert rows.count() == 3
    rows.first.locator("td:nth-of-type(1) summary").click()
    text = rows.first.locator("td:nth-of-type(1) .source").inner_text()
    assert "Tiingo" in text and "206.84" in text and "24.07.2026" in text


def test_news_section_reads_ltr_inside_rtl_and_opens_without_scripts(page, base_url):
    page.goto(base_url + "/summary/NVDA")
    news = page.locator("#news")
    news.scroll_into_view_if_needed()
    assert news.get_attribute("data-status") == "ok"
    assert news.evaluate("el => getComputedStyle(el).direction") == "rtl"
    assert news.locator(".news-item").count() == 26
    headline = news.locator(".news-title bdi").first
    assert headline.evaluate("el => getComputedStyle(el).direction") == "ltr"
    assert news.locator(".news-time bdi").first.evaluate("el => getComputedStyle(el).direction") == "ltr"
    hidden = news.locator('.news-item[data-headline="hidden"]')
    assert hidden.count() == 1 and "הכותרת לא מוצגת" in hidden.inner_text()
    assert hidden.locator("a").get_attribute("href") == "https://www.reuters.com/markets/x"
    link = news.locator("a.news-title").first
    assert link.get_attribute("target") == "_blank" and link.get_attribute("rel") == "noopener noreferrer nofollow"
    later = news.locator("details.news-more .news-item").first
    assert not later.is_visible()
    news.locator("details.news-more > summary").click()
    assert later.is_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= page.viewport_size["width"]
    assert page.csp_errors == []


def test_news_section_fits_a_narrow_phone(browser, base_url):
    context = browser.new_context(viewport={"width": 390, "height": 800})
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base_url) else route.abort())
    page = context.new_page()
    page.goto(base_url + "/summary/NVDA")
    page.locator("#news").scroll_into_view_if_needed()
    box = page.locator("#news .news-item").first.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    context.close()


def test_new_results_block_is_seen_first_and_fits_both_screens(browser, fresh_url, base_url):
    for width in (1440, 390):
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(fresh_url) else route.abort())
        page = context.new_page()
        page.goto(fresh_url + "/summary/NVDA")
        block = page.locator("#fresh")
        assert block.is_visible() and "פורסמו תוצאות חדשות" in block.inner_text()
        assert block.bounding_box()["y"] < page.locator("#reading").bounding_box()["y"]
        assert block.locator("dd bdi").first.evaluate("el => getComputedStyle(el).direction") == "ltr"
        assert block.locator("a").get_attribute("href").startswith("https://www.sec.gov/Archives/edgar/data/1045810/")
        text = block.inner_text()
        assert "115,844" in text and "$2.70" in text and "16.0x" in text and "25.10.2026" in text
        box = block.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= width
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        context.close()
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    plain = context.new_page()
    plain.goto(base_url + "/summary/NVDA")
    assert plain.locator("#fresh").count() == 0
    context.close()


@pytest.fixture(scope="module")
def announced_url(nvda_facts, nvda_submissions, nvda_announced):
    """The same app when the new quarter can be read from the announcement (the real one of 17.11.2026)."""
    from tests.conftest import announced_company, announced_routes

    submissions, facts = announced_company(nvda_submissions, nvda_facts, nvda_announced)
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, submissions),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, facts),
        **announced_routes(nvda_announced),
    })
    metrics = {**PEER_METRICS, "NVDA": {"pe_ttm": 16.03, "eps_ttm": 9.3068, "market_cap": 4_981_229,
                                        "latest_quarter": {"period": "2026-10-25", "eps": 2.6994}}}
    finnhub = StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=metrics, news=NEWS,
                          calendar=[{"date": "2026-11-17", "revenue": 115_844_000_000.0, "eps": 2.68}])
    app = create_app(SecClient(TEST_UA, session=session, min_interval=0), finnhub=finnhub, tiingo=StubTiingo(CLOSES))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)


def test_new_quarter_from_the_announcement_sits_above_the_last_filed_report(browser, announced_url, fresh_url):
    exhibit = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm"
    for width in (1440, 390):
        context = browser.new_context(viewport={"width": width, "height": 900})
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(announced_url) else route.abort())
        page = context.new_page()
        csp_errors = []
        page.on("console", lambda msg: csp_errors.append(msg.text) if "Content Security Policy" in msg.text else None)
        page.goto(announced_url + "/summary/NVDA")
        new = page.locator("#reading .comparison[data-basis=announced]")
        filed = page.locator("#reading .comparison[data-basis=quarter]")
        assert new.is_visible() and filed.is_visible()
        assert new.bounding_box()["y"] < filed.bounding_box()["y"]
        assert page.locator("#fresh").bounding_box()["y"] < new.bounding_box()["y"]
        text = new.inner_text()
        assert "נתוני הרבעון החדש, מתוך הודעת התוצאות שהוגשה ל-SEC ב-17.11.2026. הדוח המלא עוד לא הוגש." in " ".join(text.split())
        assert all(number in text for number in ("115,844", "57,006", "77,520", "65,287", "103.2%", "36.8%", "33.1%"))
        assert "משלב 6 לשלב 7" in " ".join(new.locator(".stage-move").inner_text().split())
        assert "לפי הדוח האחרון שהוגש." in filed.inner_text() and "96,221" in filed.inner_text()
        assert new.locator(".basis-note a").get_attribute("href") == exhibit
        number = new.locator("tr[data-line=revenue] td:nth-of-type(2) summary")
        assert number.locator("bdi").evaluate("el => getComputedStyle(el).direction") == "ltr"
        panel = new.locator("tr[data-line=revenue] td:nth-of-type(2) .source")
        assert not panel.is_visible()
        number.click()
        assert panel.is_visible() and "הודעת תוצאות" in panel.inner_text() and "25.10.2026" in panel.inner_text()
        link = panel.locator("a").first
        assert link.get_attribute("href") == exhibit and link.get_attribute("rel") == "noopener noreferrer"
        box = panel.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= width
        for block in (new, filed):
            box = block.bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= width
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        assert page.locator("script").count() == 0 and csp_errors == []
        context.close()
    # an announcement that cannot be read: the reading section is the one of the last filed report alone
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    plain = context.new_page()
    plain.goto(fresh_url + "/summary/NVDA")
    assert plain.locator("#reading .comparison[data-basis=announced]").count() == 0
    assert plain.locator("#reading .basis-note").count() == 0 and plain.locator("#fresh").count() == 1
    context.close()


# ---- login and saved analyses, in a real browser (in-memory Supabase stub) ----

@pytest.fixture(scope="module")
def account_url(nvda_facts, nvda_submissions):
    from tests.conftest import TEST_SECRET, StubSupabase

    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_submissions),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_facts),
    })
    finnhub = StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=PEER_METRICS, news=NEWS)
    app = create_app(SecClient(TEST_UA, session=session, min_interval=0), finnhub=finnhub, tiingo=StubTiingo(CLOSES),
                     supabase=StubSupabase(), session_secret=TEST_SECRET)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=5)


def account_page(browser, base, width=1440, height=900):
    context = browser.new_context(viewport={"width": width, "height": height})
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
    page = context.new_page()
    page.csp_errors = []
    page.on("console", lambda msg: page.csp_errors.append(msg.text) if "Content Security Policy" in msg.text else None)
    return context, page


def test_sign_up_analyse_come_back_and_sign_out(browser, account_url):
    context, page = account_page(browser, account_url)
    try:
        page.goto(account_url + "/")
        assert page.locator("#recent").count() == 0
        page.click("nav.account >> text=הרשמה")
        page.wait_for_url("**/signup")
        assert page.get_attribute("#email", "dir") == "ltr" and page.get_attribute("#password", "type") == "password"
        page.fill("#email", "dana@example.com")
        page.fill("#password", "correct horse 1")
        page.fill("#password2", "correct horse 1")
        page.click("button.account-submit")
        page.wait_for_url(account_url + "/")
        assert "dana@example.com" in page.inner_text("nav.account")
        assert "עוד אין ניתוחים שמורים." in page.inner_text("#recent")

        cookie = next(c for c in context.cookies() if c["name"] == "__Host-session")
        assert cookie["httpOnly"] and cookie["secure"] and cookie["sameSite"] == "Lax"
        assert page.evaluate("document.cookie") == ""             # the page's own scripts could not read it

        page.goto(account_url + "/summary/NVDA")
        assert page.inner_text("#save-note") == "הניתוח נשמר ברשימת הניתוחים שלכם."
        gross = source_summary(page, "gross_margin").inner_text().strip()

        page.goto(account_url + "/")
        link = page.locator("#recent a.recent-link")
        assert link.count() == 1 and "NVDA" in link.inner_text() and "NVIDIA CORP" in link.inner_text()
        link.click()
        page.wait_for_url("**/saved/*")
        assert "ניתוח שמור" in page.inner_text("#saved")
        assert source_summary(page, "gross_margin").inner_text().strip() == gross
        saved_address = page.url
        page.click("#saved a")
        page.wait_for_url("**/summary/NVDA")

        page.click("nav.account button")
        page.wait_for_url(account_url + "/")
        assert "dana@example.com" not in page.inner_text("header") and page.locator("#recent").count() == 0
        page.goto(saved_address)
        page.wait_for_url("**/login")
        assert page.csp_errors == []
    finally:
        context.close()


def test_a_link_on_another_site_shows_the_page_but_does_not_save_it(browser, account_url):
    """A real browser sends the login cookie on a link from any site. The page opens, nothing is
    written into the user's list, and the link on the page itself saves it."""
    attacker = "https://attacker.example/"
    context = browser.new_context(viewport={"width": 1440, "height": 900})

    def route(r):
        if r.request.url == attacker:
            r.fulfill(status=200, content_type="text/html; charset=utf-8",
                      body=f'<!doctype html><a id="go" href="{account_url}/summary/NVDA">a harmless link</a>')
        elif r.request.url.startswith(account_url):
            r.continue_()
        else:
            r.abort()

    context.route("**/*", route)
    page = context.new_page()
    try:
        page.goto(account_url + "/signup")
        page.fill("#email", "noa@example.com")
        page.fill("#password", "correct horse 1")
        page.fill("#password2", "correct horse 1")
        page.click("button.account-submit")
        page.wait_for_url(account_url + "/")

        page.goto(attacker)
        page.click("#go")
        page.wait_for_url("**/summary/NVDA")
        assert "noa@example.com" in page.inner_text("nav.account")          # the cookie did travel
        assert page.get_attribute("#save-note", "data-state") == "skipped"
        page.goto(account_url + "/")
        assert "עוד אין ניתוחים שמורים." in page.inner_text("#recent")       # and nothing was written

        page.goto(attacker)
        page.click("#go")
        page.wait_for_url("**/summary/NVDA")
        page.click("#save-note a")
        page.wait_for_function("document.querySelector('#save-note').dataset.state === 'saved'")
        page.goto(account_url + "/")
        assert page.locator("#recent a.recent-link").count() == 1
    finally:
        context.close()


def test_login_screen_puts_the_form_beside_the_lit_panel(browser, account_url):
    context, page = account_page(browser, account_url)
    try:
        page.goto(account_url + "/login")
        form, panel = page.locator(".account-box").bounding_box(), page.locator(".account-show").bounding_box()
        assert form["x"] > panel["x"] + panel["width"]                       # right to left: the form is on the right
        assert panel["y"] < form["y"] and panel["y"] + panel["height"] > form["y"] + form["height"]
        heights = page.eval_on_selector_all(".stairs i", "els => els.map(e => e.getBoundingClientRect().height)")
        assert len(heights) == 7 and heights == sorted(heights) and heights[0] < heights[-1] / 3   # the stylesheet draws the stairs
        assert page.locator("nav.account a.btn").count() == 2 and not page.locator("nav.account a.btn").first.is_visible()
        assert page.evaluate("document.activeElement.id") == "email"
        page.goto(account_url + "/")
        assert page.locator("nav.account a.btn").first.is_visible()           # the way in stays in the top bar elsewhere
        assert page.csp_errors == []
    finally:
        context.close()


def test_home_draws_the_stage_of_a_saved_analysis_and_fits_every_width(browser, account_url):
    context, page = account_page(browser, account_url)
    try:
        page.goto(account_url + "/signup")
        page.fill("#email", "stairs@example.com")
        page.fill("#password", "correct horse 1")
        page.fill("#password2", "correct horse 1")
        page.click("button.account-submit")
        page.goto(account_url + "/summary/NVDA")
        page.goto(account_url + "/")
        assert page.inner_text(".recent-stage[data-stage='7']").split() == ["שלב", "7"]
        colours = page.eval_on_selector_all(".recent-stage .stairs-s i", "els => els.map(e => getComputedStyle(e).backgroundColor)")
        heights = page.eval_on_selector_all(".recent-stage .stairs-s i", "els => els.map(e => e.getBoundingClientRect().height)")
        assert len(colours) == 7 and colours[6] == "rgb(245, 181, 68)" and len(set(colours[:6])) == 1 and colours[0] != colours[6]
        assert heights == sorted(heights) and heights[0] < heights[6] / 3
        art, search = page.locator(".hero-art").bounding_box(), page.locator(".search-row").bounding_box()
        assert art["x"] + art["width"] < search["x"]                              # the stairs sit beside the search
        for width in (900, 375):
            page.set_viewport_size({"width": width, "height": 800})
            assert not page.locator(".hero-art").is_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= width, width
            stage, link = page.locator(".recent-stage").bounding_box(), page.locator(".recent-link").bounding_box()
            metas = page.eval_on_selector_all(".recent-meta", "els => els.map(e => e.getBoundingClientRect()).map(r => [r.left, r.right, r.top, r.bottom])")
            assert stage["x"] + stage["width"] <= link["x"] + 1                   # the stage follows the name on the same line
            (l1, r1, t1, b1), (l2, r2, t2, b2) = metas
            assert r2 <= l1 + 1 or t2 >= b1 - 1                                   # the two notes never overlap
        assert page.csp_errors == []
    finally:
        context.close()


def test_account_screens_fit_a_narrow_phone(browser, account_url):
    context, page = account_page(browser, account_url, 375, 812)
    try:
        for path in ("/login", "/signup", "/"):
            page.goto(account_url + path)
            assert page.evaluate("document.documentElement.scrollWidth") <= 375, path
        page.goto(account_url + "/login")
        box = page.locator("button.account-submit").bounding_box()
        assert box["height"] >= 44 and box["width"] > 200
        page.fill("#email", "dana@example.com")
        page.fill("#password", "wrong password")
        page.click("button.account-submit")
        assert "כתובת המייל או הסיסמה שגויות." in page.inner_text(".alert-error")
        assert page.input_value("#email") == "dana@example.com" and page.input_value("#password") == ""
        assert page.evaluate("document.documentElement.scrollWidth") <= 375
        assert page.csp_errors == []
    finally:
        context.close()
