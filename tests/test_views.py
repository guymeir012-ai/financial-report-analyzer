import math

import pytest

from backend import views
from backend.views import (
    build_summary, compute_change, format_date, format_millions, format_value, isolate_forms,
    safe_sec_url, split_name,
)


@pytest.mark.parametrize("key,value,text", [
    ("gross_margin", 0.7497, "75.0%"),
    ("revenue_growth_yoy", 1.0586, "105.9%"),
    ("roe", -0.0123, "-1.2%"),
    ("net_margin", -0.00001, "0.0%"),
    ("current_ratio", 4.5949, "4.59x"),
    ("debt_to_equity", 0.1457, "0.15x"),
    ("debt_to_equity", 1234.5, "1,234.50x"),
    ("equity_ratio", 0.7149, "71.5%"),
])
def test_format_value(key, value, text):
    assert format_value(key, value) == text


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), "x", True])
def test_format_value_never_invents_a_number(bad):
    assert format_value("gross_margin", bad) == "אין נתון"


@pytest.mark.parametrize("key,cur,prev,text,direction,tone", [
    ("gross_margin", 0.75, 0.74, "+1.0 pp", "up", "good"),
    ("net_margin", 0.62, 0.715, "-9.5 pp", "down", "bad"),
    ("current_ratio", 4.59, 3.44, "+1.15x", "up", "good"),
    ("current_ratio", 3.0, 3.5, "-0.50x", "down", "bad"),
    # debt to equity: lower is better, the sign still follows the number
    ("debt_to_equity", 0.15, 0.04, "+0.11x", "up", "bad"),
    ("debt_to_equity", 0.04, 0.15, "-0.11x", "down", "good"),
    ("gross_margin", 0.7500, 0.7504, "0.0 pp", "flat", "neutral"),
    ("debt_to_equity", 0.151, 0.150, "0.00x", "flat", "neutral"),
])
def test_compute_change(key, cur, prev, text, direction, tone):
    change = compute_change(key, cur, prev)
    assert (change["text"], change["direction"], change["tone"]) == (text, direction, tone)
    assert change["arrow"] == {"up": "▲", "down": "▼", "flat": ""}[direction]


@pytest.mark.parametrize("cur,prev", [(None, 0.5), (0.5, None), (None, None), (math.nan, 1.0)])
def test_change_needs_both_values(cur, prev):
    change = compute_change("roe", cur, prev)
    assert change["text"] == "אין נתון" and change["tone"] is None and change["arrow"] == ""


def test_lower_is_better_only_debt_to_equity():
    assert views.LOWER_IS_BETTER == {"debt_to_equity"}
    assert views.PERCENT_KEYS.isdisjoint(views.MULTIPLE_KEYS)


@pytest.mark.parametrize("value,text", [
    (96_221_000_000, "96,221"), (228_984_000_000, "228,984"), (-5_500_000_000, "-5,500"),
    (12_340_000, "12.3"), (0, "0.0"), (-1_000, "0.0"),
])
def test_format_millions(value, text):
    assert format_millions(value) == text


def test_format_date_and_urls():
    assert format_date("2026-07-26") == "26.07.2026"
    assert format_date("garbage") == "garbage" and format_date(None) == ""
    assert safe_sec_url("https://www.sec.gov/Archives/x.htm")
    for bad in ("http://www.sec.gov/x", "https://www.sec.gov.evil.com/x", "https://evil.com/",
                "javascript:alert(1)", "https://www.sec.gov/x\"onclick=1", None, 5):
        assert safe_sec_url(bad) is None


def test_split_name_and_isolate():
    assert split_name("יחס שוטף (Current Ratio)") == ("יחס שוטף", "Current Ratio")
    assert split_name("ללא אנגלית") == ("ללא אנגלית", "")
    assert "⁦" in isolate_forms("מול 10-K") and isolate_forms(None) is None


def _ratio(key, value, status="ok", **extra):
    base = {"key": key, "name_he": "שם (Name)", "value": value, "status": status,
            "status_he": {"ok": "חושב", "not_reported": "לא דווח"}.get(status, "לא רלוונטי לבנקים"),
            "formula": "A / B", "inputs": [], "missing": [], "note_he": None, "period_he": None}
    return {**base, **extra}


def _analysis(latest, previous):
    filing = {"form": "10-Q", "accession": "a", "filing_date": "2026-08-01",
              "report_date": "2026-06-30", "url": "https://www.sec.gov/x"}
    return {"company": "T", "ticker": "T", "cik": 1, "notice_he": None, "is_bank": False,
            "latest": {"filing": filing, "ratios": latest},
            "previous": {"filing": filing, "ratios": previous} if previous is not None else None}


def test_build_summary_matches_by_key_not_position():
    summary = build_summary(_analysis(
        [_ratio("gross_margin", 0.5), _ratio("roe", 0.1)],
        [_ratio("roe", 0.05), _ratio("gross_margin", 0.4)],
    ))
    rows = {r["key"]: r for r in summary["rows"]}
    assert rows["gross_margin"]["change"]["text"] == "+10.0 pp"
    assert rows["roe"]["change"]["text"] == "+5.0 pp"


def test_build_summary_missing_values_and_no_previous():
    summary = build_summary(_analysis([_ratio("gross_margin", None, "not_reported", missing=["רווח גולמי"])], None))
    row = summary["rows"][0]
    assert row["current"]["text"] == "לא דווח" and not row["current"]["ok"]
    assert row["current"]["source"]["missing"] == ["רווח גולמי"]
    assert row["previous"]["text"] == "אין דוח קודם" and row["change"]["text"] == "אין נתון"
    assert summary["previous"] is None


def test_build_summary_no_change_when_one_side_not_ok():
    summary = build_summary(_analysis([_ratio("roe", 0.1)], [_ratio("roe", None, "not_reported")]))
    assert summary["rows"][0]["change"]["text"] == "אין נתון"
    summary = build_summary(_analysis([_ratio("roe", 0.1)], []))  # key absent in previous
    assert summary["rows"][0]["previous"]["kind"] == "none"
    assert summary["rows"][0]["change"]["text"] == "אין נתון"


def test_source_unsafe_url_is_dropped():
    inp = {"concept": "Revenues", "value": 2e9, "start": "2026-04-01", "end": "2026-06-30",
           "accession": "a", "form": "10-Q", "filed": "2026-08-01", "url": "javascript:alert(1)"}
    src = views.build_source(_ratio("gross_margin", 0.5, inputs=[inp]), "2026-06-30")
    assert src["components"][0]["url"] is None
    assert src["components"][0]["value"] == "2,000" and src["components"][0]["name_he"] == "הכנסות"
    assert views.build_source(_ratio("gross_margin", None, "not_applicable"), "") is None


def test_roe_components_are_labelled_by_period():
    def inp(start, end, form="10-Q"):
        return {"concept": "NetIncomeLoss", "value": 1e6, "start": start, "end": end,
                "accession": "a", "form": form, "filed": "", "url": ""}
    ratio = _ratio("roe", 0.1, inputs=[inp("2025-01-27", "2026-01-25", "10-K"),
                                        inp("2026-01-26", "2026-07-26"), inp("2025-01-27", "2025-07-27")])
    names = [c["name_he"] for c in views.build_source(ratio, "2026-07-26")["components"]]
    assert names == ["רווח נקי שנתי", "רווח נקי מתחילת השנה", "רווח נקי מתחילת השנה הקודמת"]


# ---- valuation formatting and view ----

from backend.views import (  # noqa: E402
    build_source, build_valuation_view, format_as_of, format_israel_time, format_signed_percent,
)


@pytest.mark.parametrize("key, value, text", [
    ("pe_ttm", 25.66, "25.7x"), ("pe_ttm", 123.456, "123.5x"), ("pe_ttm", 0.04, "0.0x"), ("pe_ttm", None, "אין נתון"),
    ("eps_ttm", 7.9424, "$7.94"), ("eps_ttm", -2.056, "-$2.06"), ("eps_ttm", 1234.5, "$1,234.50"), ("eps_ttm", -0.001, "$0.00"),
    ("eps_annual", 4.8979, "$4.90"),
])
def test_format_value_valuation_keys(key, value, text):
    assert format_value(key, value) == text


@pytest.mark.parametrize("value, text", [
    (0.384, "+38%"), (-0.384, "-38%"), (0.004, "0%"), (0.0, "0%"), (None, "אין נתון"), (float("nan"), "אין נתון"), (1.37, "+137%"),
])
def test_format_signed_percent(value, text):
    assert format_signed_percent(value) == text


def test_format_israel_time():
    assert format_israel_time("2026-11-04T17:56:28+00:00") == "04.11.2026 19:56"   # winter: UTC+2
    assert format_israel_time("2026-07-24T13:30:00+00:00") == "24.07.2026 16:30"   # summer: UTC+3
    assert format_israel_time("2026-11-04T17:56:28") == "04.11.2026 19:56"         # naive = UTC
    assert format_israel_time(None) == "" and format_israel_time("garbage") == "garbage"


def test_format_as_of_date_versus_timestamp():
    assert format_as_of("2026-07-24") == ("24.07.2026", "")
    assert format_as_of("2026-11-04T17:56:28+00:00") == ("04.11.2026 19:56", "שעון ישראל")
    assert format_as_of(None) == ("", "")


def test_build_source_provider_derived_and_units():
    ratio = {
        "key": "pe_ttm", "name_he": "מכפיל רווח (P/E TTM)", "formula": "price / EPS TTM", "status": "ok",
        "status_he": "חושב", "note_he": None, "missing": [],
        "inputs": [
            {"kind": "provider", "name_he": "מחיר המניה", "provider": "Finnhub", "endpoint": "quote",
             "value": 203.48, "unit": "USD", "as_of": "2026-11-04T17:56:28+00:00"},
            {"kind": "derived", "name_he": "רווח למניה", "value": 7.9424, "status": "ok", "status_he": "חושב", "unit": "USD"},
            {"concept": "WeightedAverageNumberOfDilutedSharesOutstanding", "value": 24_285e6, "unit": "shares",
             "start": "2026-04-27", "end": "2026-07-26", "accession": "a", "form": "10-Q", "filed": "2026-08-26",
             "url": "https://www.sec.gov/x"},
            {"concept": "EarningsPerShareDiluted", "value": 4.9, "unit": "USD/shares", "start": "2025-01-27",
             "end": "2026-01-25", "accession": "b", "form": "10-K", "filed": "2026-02-25", "url": "https://www.sec.gov/y"},
        ],
    }
    src = build_source(ratio, "2026-07-26")
    provider, derived, shares, eps = src["components"]
    assert provider == {"kind": "provider", "name_he": "מחיר המניה", "provider": "Finnhub", "endpoint": "quote",
                        "value": "203.48", "unit_he": "דולר", "as_of": "04.11.2026 19:56", "as_of_label": "שעון ישראל"}
    assert derived["kind"] == "derived" and derived["value"] == "$7.94"
    assert shares["name_he"] == "מספר מניות בדילול" and shares["value"] == "24,285" and shares["unit_he"] == "מיליוני מניות"
    assert eps["value"] == "4.90" and eps["unit_he"] == "דולר למניה" and eps["name_he"] == "רווח למניה בדילול, כפי שדווח"
    assert src["extra_he"] == []


def _ratio_ok(key, value, inputs=None):
    return {"key": key, "name_he": {"pe_ttm": "מכפיל רווח (P/E TTM)", "eps_ttm": "רווח למניה (EPS TTM)"}[key],
            "value": value, "status": "ok", "status_he": "חושב", "formula": "f", "inputs": inputs or [], "missing": [],
            "note_he": None, "period_he": None}


def _point(day, pe, price=None):
    return {"report_date": day, "form": "10-Q", "accession": "a", "filed": day, "url": "https://www.sec.gov/x",
            "eps": _ratio_ok("eps_ttm", 8.0), "price": price, "pe": _ratio_ok("pe_ttm", pe), "value": pe}


def _valuation(pe=25.0, history_median=50.0, peers_status="ok"):
    pts = [_point("2026-07-26", pe, {"kind": "provider", "value": 200.0, "as_of": "2026-07-24"}),
           _point("2026-04-26", history_median), _point("2026-01-25", None)]
    return {
        "ticker": "NVDA", "company": "NVIDIA", "sic": "3674",
        "current": {"status": "ok", "status_he": "", "filing": None,
                    "eps": _ratio_ok("eps_ttm", 8.0), "price": {"kind": "provider", "value": 200.0, "provider": "Finnhub",
                                                              "as_of": "2026-11-04T17:56:28+00:00"},
                    "pe": _ratio_ok("pe_ttm", pe, inputs=[{"kind": "provider", "name_he": "מחיר", "provider": "Finnhub",
                                                           "endpoint": "quote", "value": 200.0, "as_of": "2026-11-04T17:56:28+00:00"}]),
                    "cross_check": {"provider": "Finnhub", "pe_ttm": 25.8, "eps_ttm": 7.91, "market_cap": 1.0,
                                    "as_of": "2026-11-04T18:00:00+00:00"}},
        "history": {"status": "ok", "status_he": "", "points": pts,
                    "summary": {"count": 2, "median": history_median, "mean": history_median, "from": "2026-04-26", "to": "2026-07-26"}},
        "peers": {"status": peers_status, "status_he": "", "count": 2, "median": 40.0, "mean": 40.0, "leaders": ["AVGO", "INTC"],
                  "peers": [{"ticker": "AVGO", "status": "ok", "pe": 50.0, "eps_ttm": 1.0, "market_cap": 1_589_762, "as_of": "2026-11-04T18:00:00+00:00"},
                            {"ticker": "INTC", "status": "loss", "pe": None, "eps_ttm": -1.0, "market_cap": 150_000, "as_of": None},
                            {"ticker": "MU", "status": "ok", "pe": 20.0, "eps_ttm": 1.0, "market_cap": None, "as_of": None}],
                  "fetched_at": "2026-11-04T18:00:00+00:00"},
        "explanation_he": ["משפט אחד.", "דוח 10-Q מוזכר."],
    }


def test_build_valuation_view_bars_chart_peers_and_cross_check():
    v = build_valuation_view(_valuation(), "2026-07-26")
    assert v["status"] == "ok" and v["price"] == {"text": "200.00", "as_of": "04.11.2026 19:56", "as_of_label": "שעון ישראל", "provider": "Finnhub"}
    assert v["pe"]["text"] == "25.0x" and v["eps"]["text"] == "$8.00"
    assert v["pe"]["source"]["extra_he"] == ["בדיקה צולבת: Finnhub מחשב מכפיל 25.8x ורווח למניה $7.91, נכון ל-04.11.2026 20:00 שעון ישראל."]
    labels = [(b["label"], b["width"], b["text"]) for b in v["bars"]]
    assert labels == [("החברה היום", 50.0, "25.0x"), ("חציון החברה, 2 רבעונים", 100.0, "50.0x"),
                      ("חציון המתחרות, 2 חברות", 80.0, "40.0x"), ("AVGO", 100.0, "50.0x"), ("INTC", 0.0, "הפסד")]
    chart = v["history"]["chart"]
    assert chart and len(chart["columns"]) == 3 and chart["columns"][0]["label"] == "01/26" and chart["columns"][0]["missing"]
    assert chart["columns"][1]["h"] > chart["columns"][2]["h"] > 0 and chart["median_text"] == "50.0x"
    assert chart["columns"][1]["h"] == pytest.approx(chart["baseline_y"] - chart["median_y"], abs=0.2)
    assert v["history"]["summary"] == {"count": 2, "median": "50.0x", "mean": "50.0x", "from": "26.04.2026", "to": "26.07.2026"}
    assert v["history"]["points"][0]["price"] == "200.00" and v["history"]["points"][0]["price_date"] == "24.07.2026"
    assert v["history"]["points"][1]["price"] == "אין נתון"
    rows = {r["ticker"]: r for r in v["peers"]["rows"]}
    assert rows["AVGO"]["gap"] == "-50%" and rows["AVGO"]["leader"] and rows["AVGO"]["market_cap"] == "1,590"
    assert rows["MU"]["gap"] == "+25%" and not rows["MU"]["leader"] and rows["MU"]["market_cap"] == "אין נתון"
    assert rows["INTC"]["pe"] == "הפסד, אין מכפיל" and rows["INTC"]["gap"] == "אין נתון"
    assert v["peers"]["median_gap"] == "-38%" and v["peers"]["median"] == "40.0x"
    assert v["explanation"][1] == "דוח ⁦10-Q⁩ מוזכר." and v["sic"] == "3674"


def test_build_valuation_view_none_and_partial():
    none = build_valuation_view(None, "2026-07-26")
    assert none["status"] == "unavailable" and none["pe"]["text"] == "לא זמין כרגע" and none["bars"] == []
    assert none["history"]["chart"] is None and none["peers"]["rows"] == []
    partial = _valuation(peers_status="unavailable")
    partial["current"]["pe"] = {**_ratio_ok("pe_ttm", None), "status": "unavailable", "status_he": "לא זמין כרגע", "value": None}
    partial["current"]["price"] = None
    partial["current"]["cross_check"] = None
    v = build_valuation_view(partial, "2026-07-26")
    assert v["price"] is None and v["pe"]["text"] == "לא זמין כרגע"
    assert [b["label"] for b in v["bars"]] == ["החברה היום", "חציון החברה, 2 רבעונים"]
    assert v["bars"][0]["width"] == 0.0 and v["bars"][0]["text"] == "לא זמין כרגע"
    assert v["peers"]["median_gap"] == "אין נתון"


# ---------- report reading (growth, efficiency, profit, 7-stage model) ----------

def _clf_reading():
    import json
    from pathlib import Path

    from backend.niv_method import filing_periods, report_analysis
    from tests.conftest import make_filing

    facts = json.loads((Path(__file__).parent / "fixtures" / "clf_companyfacts_min.json").read_text())
    filing = make_filing(form="10-K", accession="0000764065-22-000037", report_date="2021-12-31",
                         filing_date="2022-02-11", cik=764065, doc="clf-20211231.htm")
    return report_analysis(filing_periods(facts, filing))


def _rows(comparison):
    return {r["key"]: r for r in comparison["rows"]}


def test_niv_view_10k_has_both_comparisons_and_the_highlights():
    from backend.views import build_niv_view

    n = build_niv_view(_clf_reading())
    assert n["status"] == "ok"
    assert [c["basis"] for c in n["comparisons"]] == ["quarter", "annual"]
    quarter, annual = n["comparisons"]
    assert (quarter["stage"]["from"], quarter["stage"]["to"], quarter["stage"]["moved"]) == (6, 7, True)
    assert (annual["stage"]["from"], annual["stage"]["to"]) == (4, 6)
    assert (annual["prior_end"], annual["current_end"]) == ("31.12.2020", "31.12.2021")
    assert [h["basis"] for h in n["highlights"]] == ["annual", "annual"]
    assert n["highlights"][0]["text_he"].startswith("מעבר מהפסד נקי של 81 מיליון דולר")


def test_niv_view_numbers_and_changes():
    from backend.views import build_niv_view

    quarter, annual = build_niv_view(_clf_reading())["comparisons"]
    q, a = _rows(quarter), _rows(annual)
    assert (q["revenue"]["prior"]["text"], q["revenue"]["current"]["text"]) == ("2,256", "5,346")
    assert (q["revenue"]["change"]["text"], q["revenue"]["change"]["tone"]) == ("+137.0%", "good")
    assert (q["efficiency"]["prior"]["text"], q["efficiency"]["current"]["text"]) == ("95.3%", "79.1%")
    assert (q["efficiency"]["change"]["text"], q["efficiency"]["change"]["tone"]) == ("-16.2 pp", "good")
    assert (a["efficiency"]["prior"]["text"], a["efficiency"]["current"]["text"]) == ("102.7%", "80.4%")
    assert (a["net_income"]["prior"]["text"], a["net_income"]["current"]["text"]) == ("-81.0", "3,033")
    # net profit is never shown as a percentage
    assert a["net_income"]["change"]["tone"] is None and "%" not in a["net_income"]["change"]["text"]
    assert quarter["net_text_he"] == "מעבר מרווח נקי של 74 מיליון דולר לרווח נקי של 899 מיליון דולר"


def test_niv_view_sources_name_every_filing_behind_a_number():
    from backend.views import build_niv_view

    quarter, annual = build_niv_view(_clf_reading())["comparisons"]
    src = _rows(quarter)["revenue"]["current"]["source"]
    assert [c["name_he"] for c in src["components"]] == ["הכנסות, שנה מלאה", "הכנסות, תשעה חודשים ראשונים"]
    assert [c["form"] for c in src["components"]] == ["10-K", "10-Q"]
    assert all(c["url"].startswith("https://www.sec.gov/") for c in src["components"])
    assert src["extra_he"] == ["מחושב: שנה מלאה פחות תשעה חודשים."]
    eff = _rows(annual)["efficiency"]["current"]["source"]
    assert [c["tag"] for c in eff["components"]] == ["CostsAndExpenses", "Revenues"]
    assert [c["name_he"] for c in eff["components"]] == ["עלות מכר והוצאות תפעול", "הכנסות"]
    assert eff["extra_he"] == []


def test_niv_view_worsening_efficiency_and_falling_revenue_are_bad():
    from backend.niv_method import PeriodPL, report_analysis
    from backend.views import build_niv_view

    prior, current = PeriodPL("a", 100e6, 80e6, 20e6, 10e6), PeriodPL("b", 90e6, 95e6, -5e6, -8e6)
    n = build_niv_view(report_analysis({"quarter": (prior, current), "annual": None}))
    rows = _rows(n["comparisons"][0])
    assert (rows["revenue"]["change"]["text"], rows["revenue"]["change"]["tone"]) == ("-10.0%", "bad")
    assert (rows["efficiency"]["change"]["text"], rows["efficiency"]["change"]["tone"]) == ("+25.6 pp", "bad")
    assert {h["direction"] for h in n["highlights"]} == {"down"}
    assert n["comparisons"][0]["stage"]["verdict_he"].startswith("ירידה או עמידה באותו שלב")


def test_niv_view_same_stage_is_shown_as_staying():
    from backend.niv_method import PeriodPL, report_analysis
    from backend.views import build_niv_view

    pair = (PeriodPL("a", 100e6, 120e6, -20e6, -25e6), PeriodPL("b", 115e6, 130e6, -15e6, -20e6))
    stage = build_niv_view(report_analysis({"quarter": pair, "annual": None}))["comparisons"][0]["stage"]
    assert (stage["from"], stage["to"], stage["moved"], stage["known"]) == (4, 4, False, True)


def test_niv_view_unavailable_and_empty():
    from backend.niv_method import filing_periods, report_analysis
    from backend.views import build_niv_view
    from tests.conftest import make_filing

    assert build_niv_view(None)["status"] == "unavailable"
    empty = build_niv_view(report_analysis(filing_periods({}, make_filing())))
    assert (empty["status"], empty["status_he"], empty["comparisons"]) == ("empty", "לא דווח", [])


def test_niv_view_drops_links_that_are_not_sec():
    from backend.views import build_niv_view

    reading = _clf_reading()
    for side in reading["comparisons"]["annual"]["sources"].values():
        for src in side.values():
            for v in src["values"]:
                v["url"] = "https://evil.example/x"
    annual = build_niv_view(reading)["comparisons"][1]
    assert all(c["url"] is None for c in _rows(annual)["revenue"]["current"]["source"]["components"])


def test_niv_view_flat_change_has_no_sign():
    from backend.niv_method import PeriodPL, report_analysis
    from backend.views import build_niv_view

    pair = (PeriodPL("a", 100e6, 80e6, 20e6, 10e6), PeriodPL("b", 100e6, 80e6, 20e6, 10e6))
    rows = _rows(build_niv_view(report_analysis({"quarter": pair, "annual": None}))["comparisons"][0])
    assert (rows["revenue"]["change"]["text"], rows["revenue"]["change"]["tone"]) == ("0.0%", "neutral")
    assert (rows["efficiency"]["change"]["text"], rows["efficiency"]["change"]["tone"]) == ("0.0 pp", "neutral")


# ---------- lesson 14: previous quarter and the efficiency breakdown ----------

def _nvda_q1_view():
    import json
    from pathlib import Path

    from backend.niv_method import filing_periods, report_analysis
    from backend.views import build_niv_view
    from tests.conftest import make_filing

    facts = json.loads((Path(__file__).parent / "fixtures" / "nvda_q1fy24_companyfacts_min.json").read_text())
    filing = make_filing(form="10-Q", accession="0001045810-23-000093", report_date="2023-04-30",
                         filing_date="2023-05-26", cik=1045810, doc="nvda-20230430.htm")
    return build_niv_view(report_analysis(filing_periods(facts, filing)))["comparisons"][0]


def test_niv_view_nvda_lesson_numbers():
    rows = _rows(_nvda_q1_view())
    assert (rows["revenue"]["prior"]["text"], rows["revenue"]["current"]["text"]) == ("8,288", "7,192")
    assert (rows["revenue"]["change"]["text"], rows["revenue"]["change"]["tone"]) == ("-13.2%", "bad")
    assert (rows["efficiency"]["prior"]["text"], rows["efficiency"]["current"]["text"]) == ("77.5%", "70.2%")
    assert (rows["efficiency"]["change"]["text"], rows["efficiency"]["change"]["tone"]) == ("-7.2 pp", "good")
    assert (rows["net_income"]["prior"]["text"], rows["net_income"]["current"]["text"]) == ("1,618", "2,043")


def test_niv_view_efficiency_source_lists_both_expense_lines():
    source = _rows(_nvda_q1_view())["efficiency"]["current"]["source"]
    assert [(c["name_he"], c["value"]) for c in source["components"]] == [
        ("עלות ההכנסות", "2,544"), ("הוצאות תפעול", "2,508"), ("הכנסות", "7,192")]
    assert source["extra_he"] == ["מחושב: עלות מכר ועוד הוצאות תפעול."]


def test_niv_view_previous_quarter_is_its_own_block():
    view = _nvda_q1_view()
    previous = view["previous_quarter"]
    assert (previous["revenue"]["text"], previous["end"]) == ("6,051", "29.01.2023")
    assert (previous["change"]["text"], previous["change"]["tone"]) == ("+18.9%", "good")
    source = previous["revenue"]["source"]
    assert [c["name_he"] for c in source["components"]] == ["הכנסות, שנה מלאה", "הכנסות, תשעה חודשים ראשונים"]
    assert source["extra_he"] == ["מחושב: שנה מלאה פחות תשעה חודשים."]
    # the same-quarter table is untouched by it
    assert [r["key"] for r in view["rows"]] == ["revenue", "efficiency", "operating_income", "net_income"]


def test_niv_view_without_a_previous_quarter():
    from backend.views import build_niv_view

    quarter, annual = build_niv_view(_clf_reading())["comparisons"]
    assert quarter["previous_quarter"] is None and annual["previous_quarter"] is None


# ---------- the year to date of a regular quarterly report ----------

@pytest.mark.parametrize("months,title", [
    (6, "שישה חודשים מתחילת השנה מול התקופה המקבילה אשתקד"),
    (9, "תשעה חודשים מתחילת השנה מול התקופה המקבילה אשתקד"),
    (None, "מתחילת השנה מול התקופה המקבילה אשתקד"),
])
def test_niv_view_names_the_year_to_date_comparison_by_its_length(months, title):
    from backend.niv_method import PeriodPL, report_analysis
    from backend.views import build_niv_view

    quarter = (PeriodPL("prior", 100e6, 80e6, 20e6, 10e6, end="2025-09-30"), PeriodPL("current", 130e6, 90e6, 40e6, 30e6, end="2026-09-30"))
    ytd = (PeriodPL("prior", 300e6, 260e6, 40e6, -5e6, end="2025-09-30"), PeriodPL("current", 390e6, 300e6, 90e6, 60e6, end="2026-09-30"))
    n = build_niv_view(report_analysis({"quarter": quarter, "year_to_date": ytd, "year_to_date_months": months, "annual": None}))
    assert [c["basis"] for c in n["comparisons"]] == ["quarter", "year_to_date"]
    year_to_date = n["comparisons"][1]
    assert year_to_date["title"] == title and year_to_date["previous_quarter"] is None
    assert (year_to_date["stage"]["from"], year_to_date["stage"]["to"]) == (5, 6)       # operating profit, then net profit
    assert (year_to_date["prior_end"], year_to_date["current_end"]) == ("30.09.2025", "30.09.2026")
    assert [h["basis"] for h in n["highlights"]] == ["year_to_date"]
    assert n["highlights"][0]["text_he"].endswith("בהשוואה המצטברת.")


# ---- sizes for the drawings beside the numbers ----

def test_pair_art_scales_both_bars_to_the_larger_one():
    assert views._pair_art(50.0, 100.0) == {"prior": 50, "current": 100, "prior_loss": False, "current_loss": False}
    assert views._pair_art(46743e6, 96221e6)["prior"] == 49
    assert views._pair_art(-200.0, 100.0) == {"prior": 100, "current": 50, "prior_loss": True, "current_loss": False}
    assert views._pair_art(None, 80.0) == {"prior": None, "current": 100, "prior_loss": False, "current_loss": False}
    assert views._pair_art(0.0, 5.0)["prior"] == 0


@pytest.mark.parametrize("pair", [(None, None), (0.0, 0.0), (float("nan"), None), (float("inf"), float("nan")), ("x", None)])
def test_pair_art_draws_nothing_without_a_size(pair):
    assert views._pair_art(*pair) is None


def test_pair_art_levels_are_always_whole_numbers_from_0_to_100():
    for prior, current in ((1e-9, 1e12), (-1e12, 1e-9), (3.0, 3.0), (1.0, 2.999)):
        art = views._pair_art(prior, current)
        assert all(isinstance(art[k], int) and 0 <= art[k] <= 100 for k in ("prior", "current"))


def test_ring_art_is_the_share_of_costs_capped_at_the_full_ring():
    assert views._ring_art(0.392, 0.338) == {"prior": 39.2, "current": 33.8}
    assert views._ring_art(1.7, -0.2) == {"prior": 100.0, "current": 0.0}
    assert views._ring_art(None, 0.5) == {"prior": None, "current": 50.0}
    assert views._ring_art(None, float("nan")) is None


def test_a_change_is_the_difference_between_the_two_numbers_as_shown():
    """71.46% and 62.04% are shown as 71.5% and 62.0%, so the change beside them is 9.5 and not 9.4."""
    from backend.views import compute_change
    assert compute_change("net_margin", 0.6204, 0.7146)["text"] == "-9.5 pp"
    assert compute_change("debt_to_equity", 0.1457, 0.0432)["text"] == "+0.11x"
    assert compute_change("gross_margin", 0.7501, 0.7499) == {
        "text": "0.0 pp", "direction": "flat", "tone": "neutral", "arrow": "", "tone_he": "ללא שינוי"}
    assert compute_change("roe", 0.8424, 0.8166)["text"] == "+2.5 pp"


# ---------- a net profit over an operating loss reaches the page as it is (Palantir, Q4 2022) ----------

def test_pltr_q4_2022_shows_the_note_and_no_strength_from_the_net_profit():
    import json
    from pathlib import Path

    from backend.conclusions import build_conclusions
    from backend.niv_method import filing_periods, report_analysis
    from backend.views import build_niv_view
    from tests.conftest import make_filing

    facts = json.loads((Path(__file__).parent / "fixtures" / "pltr_fy2022_fy2023_companyfacts_min.json").read_text())
    filing = make_filing(form="10-K", accession="0001321655-23-000011", report_date="2022-12-31",
                         filing_date="2023-02-21", cik=1321655, doc="pltr-20221231.htm")
    result = report_analysis(filing_periods(facts, filing))
    view = build_niv_view(result)
    quarter = view["comparisons"][0]
    assert (quarter["stage"]["from"], quarter["stage"]["to"], quarter["stage"]["moved"]) == (4, 4, False)
    assert quarter["stage"]["notes_he"] == [
        "יש רווח נקי, אבל בשורה התפעולית החברה עדיין מפסידה. השלב נקבע לפי ההפסד התפעולי."]
    block = build_conclusions(view, result, None, None, None)
    assert block["lead"] == "החברה נשארה בשלב 4"
    item = next(i for i in block["check"] if i["key"] == "net_income")
    assert item["text"] == "רווח נקי של 33 מיליון דולר, לצד הפסד תפעולי של 18 מיליון דולר."     # 33.5 and -17.8, as the page writes amounts
    assert "net_income" not in [i["key"] for i in block["strong"]]
