"""Results announced after the last filed report: finding the 8-K, the provider's new-quarter numbers, the view."""
import copy

import pytest

from backend import sec_client
from backend.announcement import build_announcement, pending_announcement
from backend.filings import list_periodic_filings, list_results_announcements
from backend.prices import PriceError
from backend.ratios import load_company
from backend.sec_client import SecClient
from backend.views import build_announcement_view
from tests.conftest import (
    NVDA_CIK, TEST_UA, TICKERS, FakeResponse, FakeSession, StubFinnhub, with_filings,
)

LATEST = {"form": "10-Q", "report_date": "2026-07-26", "filing_date": "2026-08-26"}
ANNOUNCED = {"filingDate": "2026-11-17", "reportDate": "2026-11-17", "items": "2.02,9.01",
             "accessionNumber": "0001045810-26-000088", "primaryDocument": "nvda-20261117.htm"}
ANNOUNCED_URL = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088/nvda-20261117.htm"
CROSS = {"provider": "Finnhub", "pe_ttm": 16.03, "eps_ttm": 9.3068, "market_cap": 5_000_000,
         "latest_quarter": {"period": "2026-10-25", "eps": 2.6994}, "as_of": "2026-11-28T16:21:00+00:00"}
VALUATION = {"current": {"cross_check": CROSS}}
CALENDAR = [{"date": "2026-11-17", "revenue": 115_844_000_000.0, "eps": 2.68}]


def loaded_with(nvda_submissions, rows):
    submissions = with_filings(nvda_submissions, rows)
    return {"ticker": "NVDA", "cik": NVDA_CIK, "periodic": list_periodic_filings(submissions, NVDA_CIK),
            "announcements": list_results_announcements(submissions, NVDA_CIK)}


# ---- finding the announcement on EDGAR ----

def test_results_announcements_are_8k_filings_with_item_2_02(nvda_submissions):
    submissions = with_filings(nvda_submissions, [
        {"filingDate": "2026-11-23", "items": "5.02,9.01"},                 # an officer change, not results
        ANNOUNCED,
        {"filingDate": "2026-08-26", "items": "2.02,9.01", "accessionNumber": "0001045810-26-000070"},
        {"form": "8-K/A", "filingDate": "2026-11-20", "items": "2.02"},     # amendments are skipped
        {"form": "10-Q", "filingDate": "2026-11-19", "items": "2.02", "accessionNumber": "0001045810-26-000099"},
    ])
    found = list_results_announcements(submissions, NVDA_CIK)
    assert [(f.form, f.filing_date) for f in found] == [("8-K", "2026-11-17"), ("8-K", "2026-08-26")]
    assert found[0].url == ANNOUNCED_URL and found[0].accession == "0001045810-26-000088"


@pytest.mark.parametrize("items", ["2.02", "2.02,9.01", " 2.02 , 9.01", "7.01,2.02", "1.01,2.02,9.01"])
def test_item_2_02_anywhere_in_the_list(nvda_submissions, items):
    assert len(list_results_announcements(with_filings(nvda_submissions, [{"items": items}]), NVDA_CIK)) == 1


@pytest.mark.parametrize("row", [
    {"items": ""}, {"items": "9.01"}, {"items": "12.02"}, {"items": "2.021"}, {"items": "22.02,9.01"},
    {"items": "2.02", "accessionNumber": ""}, {"items": "2.02", "filingDate": ""},
    {"items": "2.02", "filingDate": "17.11.2026"}, {"items": "2.02", "form": "8-K/A"}, {"items": "2.02", "form": "6-K"},
])
def test_other_filings_are_not_results_announcements(nvda_submissions, row):
    assert list_results_announcements(with_filings(nvda_submissions, [row]), NVDA_CIK) == []


def test_submissions_without_an_items_column_or_with_odd_shapes(nvda_submissions):
    assert list_results_announcements(nvda_submissions, NVDA_CIK) == []        # the fixture has no items column
    assert list_results_announcements({}, NVDA_CIK) == []
    assert list_results_announcements({"filings": {"recent": {"form": "8-K"}}}, NVDA_CIK) == []
    odd = with_filings(nvda_submissions, [ANNOUNCED])
    odd["filings"]["recent"]["items"] = [None, 5][: len(odd["filings"]["recent"]["form"])]
    assert list_results_announcements(odd, NVDA_CIK) == []


def test_load_company_carries_the_announcements(nvda_submissions, nvda_facts):
    session = FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, with_filings(nvda_submissions, [ANNOUNCED])),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_facts),
    })
    loaded = load_company("NVDA", SecClient(TEST_UA, session=session, min_interval=0))
    assert [f.filing_date for f in loaded["announcements"]] == ["2026-11-17"]
    assert loaded["periodic"][0].report_date == "2026-07-26" and loaded["sic"] == "3674"
    assert len(session.calls) == 3                                             # one submissions request, not two


# ---- is it after the last filed report? ----

def test_announcement_after_the_newest_report_is_pending(nvda_submissions):
    loaded = loaded_with(nvda_submissions, [ANNOUNCED])
    assert pending_announcement(loaded).filing_date == "2026-11-17"


@pytest.mark.parametrize("rows", [
    [],                                                                        # no announcement at all
    [{"filingDate": "2026-08-26", "items": "2.02,9.01"}],                      # the same day as the 10-Q
    [{"filingDate": "2026-08-20", "items": "2.02,9.01"}],                      # before it
    [ANNOUNCED, {"form": "10-Q", "filingDate": "2026-11-17", "reportDate": "2026-10-25", "items": "",
                 "accessionNumber": "0001045810-26-000090"}],                  # the full report arrived the same day
    [ANNOUNCED, {"form": "10-Q", "filingDate": "2026-11-19", "reportDate": "2026-10-25", "items": "",
                 "accessionNumber": "0001045810-26-000090"}],                  # or two days later
])
def test_no_pending_announcement(nvda_submissions, rows):
    loaded = loaded_with(nvda_submissions, rows)
    assert pending_announcement(loaded) is None
    assert build_announcement(loaded, LATEST, VALUATION, StubFinnhub(calendar=CALENDAR)) is None


def test_pending_announcement_with_missing_pieces():
    assert pending_announcement({}) is None
    assert pending_announcement({"periodic": [], "announcements": []}) is None


# ---- the block ----

def test_block_names_the_announcement_and_the_report_the_page_rests_on(nvda_submissions):
    fh = StubFinnhub(calendar=CALENDAR)
    result = build_announcement(loaded_with(nvda_submissions, [ANNOUNCED]), LATEST, VALUATION, fh)
    assert result["filing"]["form"] == "8-K" and result["filing"]["filing_date"] == "2026-11-17"
    assert result["filing"]["url"] == ANNOUNCED_URL
    assert result["based_on"] == {"form": "10-Q", "report_date": "2026-07-26"}
    assert result["numbers"] == {
        "provider": "Finnhub", "period": "2026-10-25", "eps_quarter": 2.6994, "eps_ttm": 9.3068, "pe_ttm": 16.03,
        "revenue": 115_844_000_000.0, "as_of": "2026-11-28T16:21:00+00:00",
    }
    assert fh.calls == [("earnings_calendar", "NVDA", "2026-11-14", "2026-11-20")]


@pytest.mark.parametrize("quarter", [
    None, {}, {"period": "2026-07-26", "eps": 2.46},        # the provider still shows the quarter we already have
    {"period": "2026-04-26", "eps": 2.39}, {"period": "not-a-date", "eps": 2.7}, {"period": None, "eps": 2.7},
])
def test_numbers_only_when_the_provider_really_has_a_newer_quarter(nvda_submissions, quarter):
    valuation = {"current": {"cross_check": {**CROSS, "latest_quarter": quarter}}}
    fh = StubFinnhub(calendar=CALENDAR)
    result = build_announcement(loaded_with(nvda_submissions, [ANNOUNCED]), LATEST, valuation, fh)
    assert result["numbers"] is None and result["filing"]["filing_date"] == "2026-11-17"
    assert fh.calls == []                                                      # nothing to ask the calendar for


@pytest.mark.parametrize("valuation", [None, {}, {"current": {}}, {"current": {"cross_check": None}}])
def test_block_without_valuation_still_links_to_the_announcement(nvda_submissions, valuation):
    result = build_announcement(loaded_with(nvda_submissions, [ANNOUNCED]), LATEST, valuation, None)
    assert result["numbers"] is None and result["filing"]["url"] == ANNOUNCED_URL


@pytest.mark.parametrize("stub", [
    StubFinnhub(calendar_error=PriceError(status=429)), StubFinnhub(calendar=[]),
    StubFinnhub(calendar=[{"date": "2026-11-17", "revenue": None, "eps": 2.68}]),
    StubFinnhub(calendar=[{"date": "2026-11-17", "revenue": 0, "eps": 2.68}]),
    StubFinnhub(calendar=[{"date": "2026-11-17", "revenue": True}]),
])
def test_revenue_is_left_out_when_the_calendar_has_none(nvda_submissions, stub):
    result = build_announcement(loaded_with(nvda_submissions, [ANNOUNCED]), LATEST, VALUATION, stub)
    assert result["numbers"]["revenue"] is None and result["numbers"]["eps_quarter"] == 2.6994


def test_numbers_without_a_finnhub_client_have_no_revenue(nvda_submissions):
    result = build_announcement(loaded_with(nvda_submissions, [ANNOUNCED]), LATEST, VALUATION, None)
    assert result["numbers"]["revenue"] is None and result["numbers"]["pe_ttm"] == 16.03


# ---- the view ----

def test_view_formats_dates_and_numbers(nvda_submissions):
    result = build_announcement(loaded_with(nvda_submissions, [ANNOUNCED]), LATEST, VALUATION, StubFinnhub(calendar=CALENDAR))
    assert build_announcement_view(result) == {
        "date": "17.11.2026", "url": ANNOUNCED_URL, "based_on_date": "26.07.2026", "based_on_form": "10-Q",
        "numbers": {"provider": "Finnhub", "period": "25.10.2026", "revenue": "115,844", "eps_quarter": "$2.70",
                    "eps_ttm": "$9.31", "pe": "16.0x", "as_of": "28.11.2026 18:21", "as_of_label": "שעון ישראל"},
        "analysed": False,
    }
    assert build_announcement_view(result, analysed=True)["analysed"] is True


def test_view_of_nothing_is_nothing():
    assert build_announcement_view(None) is None and build_announcement_view({}) is None


def test_view_never_links_outside_sec_and_skips_missing_numbers(nvda_submissions):
    result = build_announcement(loaded_with(nvda_submissions, [ANNOUNCED]), LATEST, VALUATION, None)
    result = copy.deepcopy(result)
    result["filing"]["url"] = "https://evil.example/x"
    result["numbers"].update({"eps_quarter": None, "pe_ttm": float("nan"), "eps_ttm": "9.3"})
    view = build_announcement_view(result)
    assert view["url"] is None
    assert view["numbers"]["revenue"] is None and view["numbers"]["eps_quarter"] is None
    assert view["numbers"]["pe"] is None and view["numbers"]["eps_ttm"] is None
