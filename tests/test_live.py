"""Live checks against SEC EDGAR. Run with: pytest -m live"""
import pytest

from backend.config import ConfigError, get_sec_user_agent
from backend.filings import list_periodic_filings
from backend.ratios import analyze, compute_ratios
from backend.sec_client import SecClient, resolve_ticker
from tests.conftest import LATEST_ACCN, PREVIOUS_ACCN

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def client():
    try:
        return SecClient(get_sec_user_agent())
    except ConfigError:
        pytest.skip("SEC_EDGAR_USER_AGENT is not configured")


def test_resolve_nvda(client):
    assert resolve_ticker(client, "NVDA")[0] == 1045810


def test_pinned_filing_ratios(client):
    filings = list_periodic_filings(client.submissions(1045810), 1045810)
    by_accn = {x.accession: x for x in filings}
    latest, previous = by_accn[LATEST_ACCN], by_accn[PREVIOUS_ACCN]
    ratios = {r["key"]: r for r in compute_ratios(client.company_facts(1045810), latest, previous)}
    expected = {
        "revenue_growth_yoy": 96221 / 46743 - 1,
        "revenue_growth_qoq": 96221 / 81615 - 1,
        "gross_margin": 72142 / 96221,
        "operating_margin": 63734 / 96221,
        "net_margin": 59688 / 96221,
        "roe": 192880 / 228984,
        "current_ratio": 197412 / 43019,
        "debt_to_equity": 33366 / 228984,
        "equity_ratio": 228984 / 320272,
    }
    for key, value in expected.items():
        assert ratios[key]["value"] == pytest.approx(value, rel=1e-6), key


def test_analyze_nvda_latest_is_current(client):
    result = analyze("NVDA", client)
    filing = result["latest"]["filing"]
    assert filing["form"] in ("10-Q", "10-K")
    assert filing["report_date"] >= "2026-07-26"


def test_pages_render_live_nvda(client):
    from backend.app import create_app

    http = create_app(client).test_client()
    confirm = http.get("/confirm?ticker=NVDA")
    assert confirm.status_code == 200 and "NVIDIA" in confirm.get_data(as_text=True)
    resp = http.get("/summary/NVDA")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200 and html.count("<tr data-key=") == 9
    assert "תקופה נוכחית" in html and "https://www.sec.gov/" in html
    assert not any(word in html for word in ("קנייה", "מכירה", "המלצ", "Buy", "Sell"))
    assert http.get("/confirm?ticker=NVDX").status_code == 404


# ---- valuation: SEC facts against Finnhub and Tiingo (needs FINNHUB_API_KEY and TIINGO_API_KEY) ----

@pytest.fixture(scope="module")
def providers():
    from backend.config import get_finnhub_key, get_tiingo_key
    from backend.prices import FinnhubClient, TiingoClient

    if not (get_finnhub_key() and get_tiingo_key()):
        pytest.skip("FINNHUB_API_KEY / TIINGO_API_KEY are not configured")
    return FinnhubClient(get_finnhub_key()), TiingoClient(get_tiingo_key())


@pytest.fixture(scope="module")
def nvda_valuation(client, providers):
    from backend.ratios import load_company
    from backend.valuation import build_valuation

    loaded = load_company("NVDA", client)
    return loaded, build_valuation(loaded, *providers)


def test_eps_ttm_matches_finnhub_within_3_percent(nvda_valuation):
    from backend.announcement import pending_announcement

    loaded, val = nvda_valuation
    cross = val["current"]["cross_check"]
    quarter = cross.get("latest_quarter")
    if quarter and quarter["period"] > loaded["periodic"][0].report_date:
        # Finnhub already counts a quarter whose full report is not on EDGAR yet. The two numbers
        # then differ by a whole quarter, and the page must say so: the announcement is pending.
        assert pending_announcement(loaded) is not None
        return
    ours, theirs = val["current"]["eps"]["value"], cross["eps_ttm"]
    assert ours == pytest.approx(theirs, rel=0.03)
    pe_ours, pe_theirs = val["current"]["pe"]["value"], cross["pe_ttm"]
    assert pe_ours == pytest.approx(pe_theirs, rel=0.05)


@pytest.mark.parametrize("ticker", ["NVDA", "AAPL", "CLF"])
def test_new_results_block_matches_what_edgar_and_finnhub_say(client, providers, ticker):
    """The block appears exactly when an 8-K with results is newer than the newest 10-Q / 10-K on EDGAR."""
    from backend.announcement import build_announcement, pending_announcement
    from backend.app import create_app
    from backend.ratios import analyze, load_company
    from backend.valuation import build_valuation

    loaded = load_company(ticker, client)
    pending = pending_announcement(loaded)
    html = create_app(client, finnhub=providers[0], tiingo=providers[1]).test_client().get(f"/summary/{ticker}").get_data(as_text=True)
    assert ('id="fresh"' in html) is (pending is not None)
    if pending is None:
        print(f"\n{ticker}: no announcement after the newest report ({loaded['periodic'][0].filing_date})")
        return
    assert pending.url.startswith("https://www.sec.gov/Archives/edgar/data/") and pending.url in html
    assert pending.filing_date > loaded["periodic"][0].filing_date
    filing = analyze(ticker, client, loaded)["latest"]["filing"]
    result = build_announcement(loaded, filing, build_valuation(loaded, *providers), providers[0])
    numbers = result["numbers"]
    print(f"\n{ticker}: results announced {pending.filing_date}, page rests on {filing['report_date']}, numbers: {numbers}")
    if numbers:
        assert numbers["period"] > filing["report_date"] and 'data-numbers="yes"' in html
    assert not any(word in html for word in ("קנייה", "מכירה", "המלצ", "Buy", "Sell"))


@pytest.mark.parametrize("ticker", ["NVDA", "JPM", "RIVN"])
def test_annual_eps_matches_reported_eps_within_1_percent(client, ticker):
    from backend.filings import FilingFacts
    from backend.ratios import load_company
    from backend.valuation import eps_annual

    loaded = load_company(ticker, client)
    tenk = next(x for x in loaded["periodic"] if x.form == "10-K")
    ff = FilingFacts(loaded["facts_json"], tenk)
    ours, reported = eps_annual(ff), ff.reported_eps()
    assert ours["status"] == "ok" and reported is not None
    assert ours["value"] == pytest.approx(reported.value, rel=0.01)


def test_history_and_peers_live(nvda_valuation):
    _, val = nvda_valuation
    history = val["history"]
    assert history["status"] == "ok" and history["summary"]["count"] >= 12
    point = next(p for p in history["points"] if p["report_date"] == "2026-07-26")
    assert point["price"]["provider"] == "Tiingo" and point["price"]["as_of"] == "2026-07-24"
    assert point["price"]["value"] == pytest.approx(206.84)
    peers = val["peers"]
    assert peers["status"] == "ok" and peers["count"] >= 3 and len(peers["leaders"]) == 3
    assert "NVDA" not in [e["ticker"] for e in peers["peers"]]
    text = " ".join(val["explanation_he"])
    assert text.endswith("זולה לא אומר ראויה להשקעה.")
    assert not any(word in text for word in ("קנייה", "מכירה", "המלצ", "Buy", "Sell"))


def test_pages_render_live_with_valuation(client, providers):
    from backend.app import create_app

    http = create_app(client, finnhub=providers[0], tiingo=providers[1]).test_client()
    html = http.get("/summary/NVDA").get_data(as_text=True)
    assert 'data-status="ok"' in html and "שעון ישראל" in html and "בדיקה צולבת" in html
    assert "history-chart" in html and "data-peer=" in html
    bank = http.get("/summary/JPM").get_data(as_text=True)
    assert 'data-status="ok"' in bank and "לא רלוונטי לבנקים" in bank
    assert not any(word in html + bank for word in ("קנייה", "מכירה", "המלצ", "Buy", "Sell"))
    assert http.get("/api/valuation/NVDA").get_json()["current"]["pe"]["status"] == "ok"


def test_niv_method_clf_q4_2021(client):
    from backend.filings import find_company_filings
    from backend.niv_method import compare, filing_periods
    _, cik, _, periodic, _ = find_company_filings(client, "CLF")
    filing = next(x for x in periodic if x.form == "10-K" and x.report_date == "2021-12-31")
    periods = filing_periods(client.company_facts(cik), filing)
    quarter, annual = compare(*periods["quarter"]), compare(*periods["annual"])
    assert periods["quarter"][0].revenue == pytest.approx(2_256_000_000, abs=500_000)
    assert (round(quarter["revenue_growth_pct"]), round(annual["revenue_growth_pct"])) == (137, 282)
    assert (round(quarter["efficiency_change_points"]), round(annual["efficiency_change_points"])) == (16, 22)
    assert (annual["stage"]["from_stage"], annual["stage"]["to_stage"]) == (4, 6)
    assert (quarter["stage"]["from_stage"], quarter["stage"]["to_stage"]) == (6, 7)


@pytest.mark.parametrize("ticker", ["NVDA", "AAPL", "JPM"])
def test_niv_method_on_latest_filing_of_real_companies(client, ticker):
    """Shifted fiscal years, a 10-K or a 10-Q, and a bank: revenue and net profit are always found."""
    from backend.filings import filings_with_facts, find_company_filings
    from backend.niv_method import filing_periods, report_analysis
    _, cik, _, periodic, _ = find_company_filings(client, ticker)
    facts = client.company_facts(cik)
    filing = filings_with_facts(facts, periodic)[0]
    result = report_analysis(filing_periods(facts, filing))
    assert result["comparisons"]
    for c in result["comparisons"].values():
        assert all(v is not None for v in c["values"]["revenue"])
        assert all(v is not None for v in c["values"]["net_income"])
        assert c["stage"]["to_stage"] is not None


def test_niv_method_nvda_q1_fy2024(client):
    """Lesson 14's report: every figure Niv computed in class, from EDGAR itself."""
    from backend.filings import find_company_filings
    from backend.niv_method import filing_periods, guidance_growth_pct, report_analysis
    _, cik, _, periodic, _ = find_company_filings(client, "NVDA")
    filing = next(x for x in periodic if x.form == "10-Q" and x.report_date == "2023-04-30")
    c = report_analysis(filing_periods(client.company_facts(cik), filing))["comparisons"]["quarter"]
    assert c["values"]["revenue"] == (8_288_000_000, 7_192_000_000)
    assert round(c["revenue_growth_pct"], 1) == -13.2
    assert c["previous_quarter"]["revenue"] == 6_051_000_000
    assert round(c["previous_quarter"]["revenue_growth_pct"], 1) == 18.9
    assert (round(c["efficiency_prior"] * 100), round(c["efficiency_current"] * 100)) == (77, 70)
    assert c["values"]["net_income"] == (1_618_000_000, 2_043_000_000)
    assert round(guidance_growth_pct(11_000_000_000, c["values"]["revenue"][1])) == 53
    # Niv, 1.12.2026: the stage is set against the same quarter, and guidance never changes it
    assert (c["stage"]["from_stage"], c["stage"]["to_stage"]) == (6, 6)


def test_niv_method_year_to_date_of_a_real_third_quarter(client):
    """NVDA, quarter ended 26.10.2025: the quarter and the nine months, each against the year before."""
    from backend.filings import find_company_filings
    from backend.niv_method import filing_periods, report_analysis
    _, cik, _, periodic, _ = find_company_filings(client, "NVDA")
    filing = next(x for x in periodic if x.form == "10-Q" and x.report_date == "2025-10-26")
    periods = filing_periods(client.company_facts(cik), filing)
    comparisons = report_analysis(periods)["comparisons"]
    assert list(comparisons) == ["quarter", "year_to_date"] and comparisons["year_to_date"]["months"] == 9
    assert comparisons["quarter"]["values"]["revenue"] == (35_082_000_000, 57_006_000_000)
    ytd = comparisons["year_to_date"]
    assert ytd["values"]["revenue"] == (91_166_000_000, 147_811_000_000)
    assert ytd["values"]["net_income"] == (50_789_000_000, 77_107_000_000)
    assert ytd["period_ends"] == ("2024-10-27", "2025-10-26")
    assert (ytd["stage"]["from_stage"], ytd["stage"]["to_stage"]) == (6, 7)


@pytest.mark.parametrize("ticker", ["AAPL", "MSFT", "CLF", "PEP", "RIVN"])
def test_year_to_date_on_the_latest_quarterly_reports_of_real_companies(client, ticker):
    from backend.filings import find_company_filings
    from backend.niv_method import filing_periods, report_analysis
    _, cik, _, periodic, _ = find_company_filings(client, ticker)
    facts = client.company_facts(cik)
    for filing in [x for x in periodic if x.form == "10-Q"][:3]:
        periods = filing_periods(facts, filing)
        months, pair = periods["year_to_date_months"], periods["year_to_date"]
        quarter = periods["quarter"][1]
        print(f"\n{ticker} {filing.report_date}: year to date {months} months, "
              f"revenue {pair[1].revenue if pair else None}, quarter {quarter.revenue}")
        if pair is None:
            continue                                  # a first quarter: the quarter is the year to date
        assert months in (6, 9) and pair[1].end == filing.report_date
        if pair[1].revenue is not None and quarter.revenue is not None:
            assert pair[1].revenue > quarter.revenue > 0
        assert "year_to_date" in report_analysis(periods)["comparisons"]


# ---- news: Finnhub's real company-news endpoint (needs FINNHUB_API_KEY) ----

@pytest.fixture(scope="module")
def finnhub_live():
    from backend.config import get_finnhub_key
    from backend.prices import FinnhubClient

    if not get_finnhub_key():
        pytest.skip("FINNHUB_API_KEY is not configured")
    return FinnhubClient(get_finnhub_key())


def test_company_news_live_for_the_latest_report(client, finnhub_live):
    from datetime import date, timedelta

    from backend.news import build_news, news_period
    from backend.ratios import analyze

    filing = analyze("NVDA", client)["latest"]["filing"]
    start, end = news_period(filing)
    result = build_news("NVDA", filing, finnhub_live)
    assert result["status"] == "ok" and result["received"] >= 1
    assert len(result["articles"]) == result["received"] <= 250      # the provider's limit per request
    if result["received"] >= 240:
        assert result["provider_capped"] is True
    assert result["period"] == {"start": start, "end": end}
    first, last = date.fromisoformat(start) - timedelta(days=1), date.fromisoformat(end) + timedelta(days=1)
    for a in result["articles"]:
        assert first <= date.fromisoformat(a["published"][:10]) <= last
        assert a["headline"] or a["headline_hidden"]
        assert a["url"] is None or a["url"].startswith("https://")
    assert any(a["url"] for a in result["articles"])
    published = [a["published"] for a in result["articles"]]
    assert published == sorted(published, reverse=True)
    print(f"\ncompany-news {start}..{end}: {result['received']} received, "
          f"{published[-1][:10]} to {published[0][:10]}, "
          f"{sum(1 for a in result['articles'] if a['headline_hidden'])} headlines withheld, "
          f"{sum(1 for a in result['articles'] if not a['url'])} without a link, "
          f"capped by the provider: {result['provider_capped']}")


def test_pages_render_live_with_news(client, finnhub_live):
    from backend.app import create_app

    http = create_app(client, finnhub=finnhub_live, tiingo=None).test_client()
    resp = http.get("/summary/NVDA")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200 and html.count("<tr data-key=") == 9
    assert '<section class="panel news" id="news" data-status="ok">' in html and 'class="news-item"' in html
    assert "<script" not in html.lower() and " style=" not in html
    assert not any(word in html for word in ("קנייה", "מכירה", "המלצ", "Buy", "Sell"))


# ---------- the new quarter, read from the results announcement ----------

NVDA_ANNOUNCEMENT = "0001045810-26-000088"      # the 8-K of 17.11.2026, quarter ended 25.10.2026
NVDA_PRESS_RELEASE = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/q3fy27pr.htm"


def test_announcement_exhibits_and_reading_against_the_real_document(client):
    """A filed document never changes, so these numbers are a fixed point of the real fetch and the reader."""
    from datetime import date

    from backend.announcement_reader import read_announcement

    exhibits = client.results_exhibits(1045810, NVDA_ANNOUNCEMENT)
    assert exhibits[0] == {"type": "EX-99.1", "url": NVDA_PRESS_RELEASE}
    assert all(e["url"].startswith("https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/") for e in exhibits)
    reading = read_announcement(client.filing_document(NVDA_PRESS_RELEASE))
    assert (reading.quarter_end, reading.year_ago_end, reading.scale) == (date(2026, 10, 25), date(2025, 10, 26), 1e6)
    assert reading.current == {"revenue": 115_844e6, "operating_income": 77_520e6, "net_income": 65_287e6}
    assert reading.year_ago == {"revenue": 57_006e6, "operating_income": 36_010e6, "net_income": 31_910e6}
    assert reading.year_to_date.months == 9


def test_nvda_quarter_of_october_2026_passes_every_gate_against_edgar(client, providers):
    """Replayed as on the day it was announced: only the reports filed before 17.11.2026 count."""
    from datetime import date

    from backend.announced_quarter import assemble, check_gates, official_figures
    from backend.announcement import announced_revenue
    from backend.announcement_reader import read_announcement
    from backend.filings import Filing

    periodic = [x for x in list_periodic_filings(client.submissions(1045810), 1045810) if x.filing_date < "2026-11-17"]
    facts = client.company_facts(1045810)
    reading = read_announcement(client.filing_document(NVDA_PRESS_RELEASE))
    official = official_figures(facts, periodic, reading)
    revenue = announced_revenue(providers[0], "NVDA", date(2026, 11, 17))
    verdict = check_gates(reading, official, date(2026, 11, 17), revenue)
    print(f"\nNVDA announced quarter: gates {verdict.applied}, provider revenue {revenue}")
    assert verdict.passed and verdict.lines == ("revenue", "operating_income", "net_income")
    assert {"structure", "year_ago", "after_last_report", "year_to_date"} <= set(verdict.applied)
    if revenue is not None:
        assert "provider_revenue" in verdict.applied
    announcement = Filing("8-K", NVDA_ANNOUNCEMENT, "2026-11-17", "2026-11-17", "", 1045810, NVDA_PRESS_RELEASE)
    c = assemble(reading, official, verdict, announcement, NVDA_PRESS_RELEASE)["comparison"]
    assert c["revenue_growth_pct"] == pytest.approx(103.2, abs=0.05)
    assert c["efficiency_prior"] == pytest.approx(0.368, abs=0.0005) and c["efficiency_current"] == pytest.approx(0.331, abs=0.0005)
    assert (c["stage"]["from_stage"], c["stage"]["to_stage"]) == (6, 7)


@pytest.mark.parametrize("ticker", ["NVDA", "AAPL", "CLF", "JPM"])
def test_page_shows_the_new_quarter_only_when_an_announcement_is_pending_and_read(client, providers, ticker):
    from backend.announced_quarter import build_announced_quarter
    from backend.announcement import pending_announcement
    from backend.app import create_app
    from backend.ratios import load_company

    loaded = load_company(ticker, client)
    pending = pending_announcement(loaded)
    result = build_announced_quarter(loaded, pending, client, providers[0])
    html = create_app(client, finnhub=providers[0], tiingo=providers[1]).test_client().get(f"/summary/{ticker}").get_data(as_text=True)
    print(f"\n{ticker}: pending announcement {pending and pending.filing_date}, new quarter shown: {result is not None}"
          + (f", ended {result['quarter_end']}, gates {result['gates']}" if result else ""))
    assert ('data-basis="announced"' in html) is (result is not None)
    if pending is None:
        assert result is None
        return
    if result is not None:
        assert result["quarter_end"] > loaded["periodic"][0].report_date
        assert result["exhibit_url"].startswith("https://www.sec.gov/Archives/edgar/data/") and result["exhibit_url"] in html
        assert not any(word in html for word in ("קנייה", "מכירה", "המלצ", "Buy", "Sell"))
    if ticker == "NVDA" and pending.accession == NVDA_ANNOUNCEMENT:
        values = result["comparison"]["values"]
        assert values["revenue"] == (57_006e6, 115_844e6) and values["net_income"] == (31_910e6, 65_287e6)
        assert values["operating_income"] == (36_010e6, 77_520e6)


def test_niv_method_lesson_15_reports(client):
    """Lesson 15: Nvidia's third quarter of fiscal 2024 and Netflix's fourth quarter of 2023, from EDGAR."""
    from backend.filings import find_company_filings
    from backend.niv_method import filing_periods, report_analysis

    def analysis(ticker, form, report_date):
        _, cik, _, periodic, _ = find_company_filings(client, ticker)
        filing = next(x for x in periodic if x.form == form and x.report_date == report_date)
        return report_analysis(filing_periods(client.company_facts(cik), filing))["comparisons"]

    nvda = analysis("NVDA", "10-Q", "2023-10-29")
    assert nvda["quarter"]["values"]["revenue"] == (5_931_000_000, 18_120_000_000)
    assert round(nvda["quarter"]["revenue_growth_pct"]) == 206
    assert (int(nvda["quarter"]["efficiency_prior"] * 100), int(nvda["quarter"]["efficiency_current"] * 100)) == (89, 42)
    assert nvda["year_to_date"]["values"]["revenue"] == (20_923_000_000, 38_819_000_000)
    assert nvda["year_to_date"]["values"]["net_income"] == (2_954_000_000, 17_475_000_000)
    assert nvda["quarter"]["stage"]["to_stage"] == nvda["year_to_date"]["stage"]["to_stage"] == 7

    nflx = analysis("NFLX", "10-K", "2023-12-31")
    assert round(nflx["quarter"]["revenue_growth_pct"]) == 12
    assert int(nflx["annual"]["revenue_growth_pct"]) == 6
    assert round((1 - nflx["annual"]["efficiency_current"]) * 100) == 21


# ---- the market reaction: EDGAR acceptance times against real closing prices (needs TIINGO_API_KEY) ----

@pytest.mark.parametrize("ticker", ["NVDA", "AAPL", "RIVN", "JPM"])
def test_reaction_to_the_latest_results_of_real_companies(client, providers, ticker):
    """Whatever the day, the block either states a reaction that adds up or says what it is waiting for."""
    from datetime import date

    from backend import market_calendar
    from backend.ratios import analyze, load_company
    from backend.reaction import build_reaction

    loaded = load_company(ticker, client)
    assert loaded["accepted"], "EDGAR states an acceptance time for every filing"
    filing = analyze(ticker, client, loaded)["latest"]["filing"]
    finnhub, tiingo = providers
    result = build_reaction(loaded, filing, tiingo, finnhub)
    assert result["status"] in ("ok", "waiting", "disputed", "late"), result["status"]
    assert result["basis"] == "announcement" and result["filing"]["form"] == "8-K"
    if result["status"] == "disputed":
        # a dispute needs the other side's own date and hour, and a day that really differs
        assert result["calendar"]["hour"] in ("bmo", "dmh", "amc") and result["calendar"]["first_day"] != result["first_day"]
    if result["status"] != "ok":
        return
    assert result["previous_day"] == market_calendar.before(date.fromisoformat(result["day"])).isoformat()
    assert result["previous_day"] < result["day"] and result["day"] >= result["first_day"]
    assert result["change"] == pytest.approx(result["close"] / result["previous_close"] - 1)
    assert -0.6 < result["change"] < 1.5
    assert result["series"][-1] == (result["day"], result["close"])
    assert result["high"]["close"] >= result["previous_close"] and result["high"]["change"] <= 0


def test_the_recorded_solaredge_quarter_still_matches_the_provider(providers):
    """The fixture of test_reaction.py against today's answer: the two closes around 1.8.2023 have not moved."""
    _, tiingo = providers
    bars = {day: close for day, close, _ in tiingo.daily_bars("SEDG", "2023-07-28", "2023-08-04")["bars"]}
    assert (bars["2023-08-01"], bars["2023-08-02"]) == (239.47, 195.51)


def test_summary_page_shows_the_reaction_live(client, providers):
    from backend.app import create_app

    finnhub, tiingo = providers
    html = create_app(client, finnhub=finnhub, tiingo=tiingo).test_client().get("/summary/NVDA").get_data(as_text=True)
    assert 'id="reaction"' in html and "תגובת השוק" in html
    assert html.index('id="reaction"') < html.index('id="reading"')


def test_the_exchange_calendar_matches_two_years_of_real_trading_days(providers):
    """Every weekday the price provider has no close for is a holiday in our calendar, and no other day is."""
    from datetime import date, timedelta

    from backend import market_calendar

    _, tiingo = providers
    last = date.today() - timedelta(days=3)
    first = last - timedelta(days=760)
    days = {day for day, _, _ in tiingo.daily_bars("SPY", first.isoformat(), last.isoformat())["bars"]}
    day = first
    while day <= last:
        assert market_calendar.is_trading_day(day) == (day.isoformat() in days), day
        day += timedelta(days=1)


def test_the_recorded_solaredge_guidance_still_reads_the_same_from_sec(client):
    """Lesson 17, step 2: the announcement of 1.8.2023 on SEC today gives the recorded 880 to 920 million."""
    from backend.guidance_reader import Guidance, read_guidance

    exhibits = client.results_exhibits(1419612, "0001178913-23-002658")
    readings = [read_guidance(client.filing_document(exhibit["url"]), 2) for exhibit in exhibits]
    found = [r for r in readings if isinstance(r, Guidance)]
    assert [(r.low, r.high, r.floor) for r in found] == [(880e6, 920e6, False)]


def test_summary_page_shows_the_guidance_live(client, providers):
    from backend.app import create_app

    finnhub, tiingo = providers
    html = create_app(client, finnhub=finnhub, tiingo=tiingo).test_client().get("/summary/NVDA").get_data(as_text=True)
    assert 'id="guidance"' in html and "צפי החברה לרבעון הבא" in html
    assert html.index('id="reaction"') < html.index('id="guidance"') < html.index('id="reading"')
