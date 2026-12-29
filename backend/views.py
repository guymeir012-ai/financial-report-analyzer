"""Pure view-model helpers: turn `analyze()` output into what the templates display."""
import math
import re
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from backend import filings as f
from backend.news import calls_for_action
from backend.niv_method import DOUBLE_DIGIT_GROWTH_PCT, ROLE_PERIOD_HE
from backend.ratios import ITEMS_HE, UNAVAILABLE_HE
from backend.reaction import later_day
from backend.valuation import relative

PERCENT_KEYS = frozenset({
    "revenue_growth_yoy", "revenue_growth_qoq", "gross_margin", "operating_margin",
    "net_margin", "roe", "equity_ratio",
})
MULTIPLE_KEYS = frozenset({"current_ratio", "debt_to_equity", "pe_ttm"})
ONE_DECIMAL_KEYS = frozenset({"pe_ttm"})
DOLLAR_KEYS = frozenset({"eps_ttm", "eps_annual"})
LOWER_IS_BETTER = frozenset({"debt_to_equity"})
ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")
ISRAEL_CLOCK_HE = "שעון ישראל"
UNITS_HE = {"USD": "מיליוני דולר", "shares": "מיליוני מניות", "USD/shares": "דולר למניה"}
HISTORY_CHART = {"width": 640, "height": 170, "top": 14, "bottom": 30, "side": 20}

SEC_PREFIX = "https://www.sec.gov/"
NO_PREVIOUS_HE = "אין דוח קודם"
NO_CHANGE = "אין נתון"

_ARROWS = {"up": "▲", "down": "▼", "flat": ""}
_TONE_HE = {"good": "לטובה", "bad": "לרעה", "neutral": "ללא שינוי"}

# Hebrew names for XBRL tags shown in the source panel (items that need context are handled below).
TAG_NAMES_HE: dict[str, str] = {
    **{t: ITEMS_HE["revenue"] for t in f.REVENUE_TAGS},
    **{t: ITEMS_HE["gross_profit"] for t in f.GROSS_PROFIT_TAGS},
    **{t: "עלות ההכנסות" for t in f.COST_TAGS},
    **{t: ITEMS_HE["operating_income"] for t in f.OPERATING_INCOME_TAGS},
    "OperatingExpenses": "הוצאות תפעול",
    **{t: ITEMS_HE["net_income"] for t in f.NET_INCOME_TAGS},
    **{t: ITEMS_HE["equity"] for t in f.EQUITY_TAGS},
    **{t: ITEMS_HE["assets"] for t in f.ASSETS_TAGS},
    **{t: ITEMS_HE["current_assets"] for t in f.CURRENT_ASSETS_TAGS},
    **{t: ITEMS_HE["current_liabilities"] for t in f.CURRENT_LIABILITIES_TAGS},
    **{t: "אשראי לזמן קצר" for t in f.SHORT_TERM_BORROWINGS_TAGS},
    **{t: "הלוואות וערבות לתשלום" for t in f.NOTES_AND_LOANS_TAGS},
    **{t: "חוב לטווח ארוך" for t in f.DEBT_TOTAL_TAGS},
    **{t: "חוב לטווח ארוך, חלק לא שוטף" for t in f.DEBT_NONCURRENT_TAGS},
    **{t: "חוב, חלק שוטף" for t in f.DEBT_CURRENT_TAGS},
    **{t: "חוב והתחייבויות חכירה, כולל חלק שוטף" for t in f.DEBT_LEASE_INCL_CURRENT_TAGS},
    **{t: "חוב והתחייבויות חכירה, חלק לא שוטף" for t in f.DEBT_LEASE_NONCURRENT_TAGS},
    **{t: "חוב והתחייבויות חכירה, חלק שוטף" for t in f.DEBT_LEASE_CURRENT_TAGS},
    **{t: ITEMS_HE["diluted_shares"] for t in f.DILUTED_SHARES_TAGS},
    **{t: "רווח למניה בדילול, כפי שדווח" for t in f.EPS_DILUTED_TAGS},
    "NetIncomeLossAvailableToCommonStockholdersDiluted": "רווח נקי לבעלי המניות הרגילות (בדילול)",
    "NetIncomeLossAvailableToCommonStockholdersBasic": "רווח נקי לבעלי המניות הרגילות",
}


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def format_value(key: str, value: float | None) -> str:
    """Percent with one decimal, dollars with two, or a multiple with an x (one decimal for P/E)."""
    if not _finite(value):
        return NO_CHANGE
    if key in PERCENT_KEYS:
        text = f"{value * 100:,.1f}"
        return ("0.0" if float(text.replace(",", "")) == 0 else text) + "%"
    if key in DOLLAR_KEYS:
        text = f"{abs(value):,.2f}"
        return ("-" if value < 0 and float(text.replace(",", "")) != 0 else "") + "$" + text
    places = 1 if key in ONE_DECIMAL_KEYS else 2
    text = f"{value:,.{places}f}"
    return (f"{0:.{places}f}" if float(text.replace(",", "")) == 0 else text) + "x"


def format_price(value: float | None) -> str:
    return f"{value:,.2f}" if _finite(value) else NO_CHANGE


def format_signed_percent(value: float | None) -> str:
    """+38% / -12% / 0% for a relative difference; no color, only the sign."""
    if not _finite(value):
        return NO_CHANGE
    rounded = round(value * 100)
    return f"{rounded:+d}%" if rounded else "0%"


def format_israel_time(iso_utc: str | None) -> str:
    """ISO timestamp (any zone) to DD.MM.YYYY HH:MM in Israel's clock."""
    if not iso_utc:
        return ""
    try:
        moment = datetime.fromisoformat(iso_utc)
    except ValueError:
        return iso_utc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(ISRAEL_TZ).strftime("%d.%m.%Y %H:%M")


def format_as_of(as_of: str | None) -> tuple[str, str]:
    """(text, label): a plain date stays a date; a timestamp becomes Israel time with its label."""
    if not as_of:
        return "", ""
    if len(as_of) == 10:
        return format_date(as_of), ""
    return format_israel_time(as_of), ISRAEL_CLOCK_HE


def compute_change(key: str, current: float | None, previous: float | None) -> dict[str, Any]:
    """Change between two periods: pp for percentages, a plain difference for multiples.

    `direction` follows the sign of the number; `tone` says whether it is favorable.
    """
    if not _finite(current) or not _finite(previous):
        return {"text": NO_CHANGE, "direction": None, "tone": None, "arrow": "", "tone_he": ""}
    scale, places, unit = (1, 2, "x") if key in MULTIPLE_KEYS else (100, 1, " pp")
    # the difference between the two numbers as the page shows them, so the three always add up
    rounded = round(round(current * scale, places) - round(previous * scale, places), places)
    if rounded == 0:
        direction, tone, text = "flat", "neutral", f"{0:.{places}f}{unit}"
    else:
        direction = "up" if rounded > 0 else "down"
        better = (direction == "down") if key in LOWER_IS_BETTER else (direction == "up")
        tone = "good" if better else "bad"
        text = f"{rounded:+,.{places}f}{unit}"
    return {"text": text, "direction": direction, "tone": tone,
            "arrow": _ARROWS[direction], "tone_he": _TONE_HE[tone]}


def format_millions(value: float) -> str:
    """USD amount shown in millions with thousands separators."""
    millions = value / 1_000_000
    text = f"{millions:,.0f}" if abs(millions) >= 1000 else f"{millions:,.1f}"
    return "0.0" if float(text.replace(",", "")) == 0 else text


def format_date(value: str | None) -> str:
    """ISO date to DD.MM.YYYY; anything unparsable is returned as is."""
    if not value:
        return ""
    try:
        return date.fromisoformat(value).strftime("%d.%m.%Y")
    except ValueError:
        return value


def safe_sec_url(url: Any) -> str | None:
    """Only links to www.sec.gov are rendered as links."""
    if isinstance(url, str) and url.startswith(SEC_PREFIX) and not re.search(r"[\s<>\"']", url):
        return url
    return None


def isolate_forms(text: str | None) -> str | None:
    """Keep form names such as 10-Q left-to-right inside Hebrew sentences."""
    if not text:
        return text
    return re.sub(r"\b(10-[QK])\b", "\u2066\\1\u2069", text)


def split_name(name_he: str) -> tuple[str, str]:
    """'שם בעברית (English Name)' -> ('שם בעברית', 'English Name')."""
    match = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", name_he)
    return (match.group(1), match.group(2)) if match else (name_he, "")


def _component_name(key: str, inp: dict[str, Any], report_date: str) -> str:
    tag = inp.get("concept", "")
    if tag in f.REVENUE_TAGS and inp.get("end") != report_date:
        if key == "revenue_growth_qoq":
            return ITEMS_HE["revenue_previous_filing"]
        if key == "revenue_growth_yoy":
            return ITEMS_HE["revenue_prior"]
    if key == "roe" and tag in f.NET_INCOME_TAGS:
        start, end = inp.get("start"), inp.get("end")
        try:
            days = (date.fromisoformat(end) - date.fromisoformat(start)).days
        except (TypeError, ValueError):
            days = 0
        if days >= f.PERIOD_BANDS["10-K"][0]:
            return ITEMS_HE["annual_net_income"]
        return ITEMS_HE["ytd_net_income" if end == report_date else "prior_ytd_net_income"]
    return TAG_NAMES_HE.get(tag, tag)


def _period_text(inp: dict[str, Any]) -> dict[str, str]:
    start, end = inp.get("start"), inp.get("end")
    return {"start": format_date(start) if start else "", "end": format_date(end)}


def _xbrl_value(inp: dict[str, Any]) -> tuple[str, str]:
    value, unit = inp.get("value"), inp.get("unit") or "USD"
    if not _finite(value):
        return NO_CHANGE, UNITS_HE.get(unit, unit)
    if unit == "USD/shares":
        return f"{value:,.2f}", UNITS_HE[unit]
    return format_millions(value), UNITS_HE.get(unit, unit)


def _component(key: str, inp: dict[str, Any], report_date: str) -> dict[str, Any]:
    kind = inp.get("kind") or "xbrl"
    if kind == "provider":
        as_of, label = format_as_of(inp.get("as_of"))
        return {
            "kind": "provider", "name_he": inp.get("name_he", ""), "provider": inp.get("provider", ""),
            "endpoint": inp.get("endpoint", ""), "value": format_price(inp.get("value")),
            "unit_he": "דולר", "as_of": as_of, "as_of_label": label,
        }
    if kind == "derived":
        value = inp.get("value")
        return {
            "kind": "derived", "name_he": inp.get("name_he", ""),
            "value": format_value("eps_ttm", value) if _finite(value) else NO_CHANGE,
            "unit_he": "", "status_he": isolate_forms(inp.get("status_he", "")),
        }
    value, unit_he = _xbrl_value(inp)
    return {
        "kind": "xbrl",
        "name_he": _component_name(key, inp, report_date),
        "tag": inp.get("concept", ""),
        "value": value,
        "unit_he": unit_he,
        "period": _period_text(inp),
        "form": inp.get("form", ""),
        "accession": inp.get("accession", ""),
        "filed": format_date(inp.get("filed")),
        "url": safe_sec_url(inp.get("url")),
    }


def build_source(ratio: dict[str, Any], report_date: str) -> dict[str, Any] | None:
    """Content of the source panel, or None when there is nothing to show."""
    inputs, missing = ratio.get("inputs") or [], ratio.get("missing") or []
    if not inputs and not missing:
        return None
    return {
        "name_he": split_name(ratio["name_he"])[0],
        "formula": ratio.get("formula", ""),
        "status": ratio.get("status"),
        "status_he": isolate_forms(ratio.get("status_he", "")),
        "note_he": ratio.get("note_he"),
        "components": [_component(ratio["key"], inp, report_date) for inp in inputs],
        "missing": list(missing),
        "extra_he": [],
    }


def build_cell(key: str, ratio: dict[str, Any] | None, report_date: str) -> dict[str, Any]:
    """One table cell: displayed text plus an optional source panel."""
    if ratio is None:
        return {"kind": "none", "ok": False, "text": NO_CHANGE, "source": None}
    ok = ratio.get("status") == "ok" and _finite(ratio.get("value"))
    text = format_value(key, ratio["value"]) if ok else isolate_forms(ratio.get("status_he")) or NO_CHANGE
    return {"kind": "value" if ok else "status", "ok": ok, "text": text,
            "source": build_source(ratio, report_date)}


def filing_header(filing: dict[str, Any] | None) -> dict[str, Any] | None:
    if not filing:
        return None
    return {
        "form": filing.get("form", ""),
        "accession": filing.get("accession", ""),
        "report_date": format_date(filing.get("report_date")),
        "filing_date": format_date(filing.get("filing_date")),
        "url": safe_sec_url(filing.get("url")),
    }


def _by_key(block: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    return {r["key"]: r for r in (block or {}).get("ratios") or []}


def build_summary(analysis: dict[str, Any]) -> dict[str, Any]:
    """View model of the summary page from `analyze()` output."""
    latest_block, previous_block = analysis["latest"], analysis.get("previous")
    latest_filing, previous_filing = latest_block["filing"], (previous_block or {}).get("filing")
    latest_by_key, previous_by_key = _by_key(latest_block), _by_key(previous_block)
    rows = []
    for key, current in latest_by_key.items():
        prior = previous_by_key.get(key) if previous_block else None
        usable = (current.get("status") == "ok" and prior is not None
                  and prior.get("status") == "ok")
        name, name_en = split_name(current["name_he"])
        rows.append({
            "key": key,
            "name": name,
            "name_en": name_en,
            "note_he": isolate_forms(current.get("note_he")),
            "period_he": current.get("period_he"),
            "current": build_cell(key, current, latest_filing.get("report_date", "")),
            "previous": (build_cell(key, prior, previous_filing.get("report_date", ""))
                         if previous_block else
                         {"kind": "none", "ok": False, "text": NO_PREVIOUS_HE, "source": None}),
            "change": (compute_change(key, current["value"], prior["value"]) if usable
                       else compute_change(key, None, None)),
        })
    return {
        "company": analysis.get("company", ""),
        "ticker": analysis.get("ticker", ""),
        "cik": analysis.get("cik"),
        "is_bank": bool(analysis.get("is_bank")),
        "notice_he": analysis.get("notice_he"),
        "latest": filing_header(latest_filing),
        "previous": filing_header(previous_filing),
        "rows": rows,
    }


# ---- valuation ----

def _unavailable_cell() -> dict[str, Any]:
    return {"kind": "status", "ok": False, "text": UNAVAILABLE_HE, "source": None}


def _bar(label: str, sub: str, value: float | None, kind: str) -> dict[str, Any]:
    return {"label": label, "sub": sub, "value": value, "text": format_value("pe_ttm", value) if _finite(value) else sub or NO_CHANGE,
            "kind": kind, "width": 0.0}


def _scale_bars(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    top = max((b["value"] for b in bars if _finite(b["value"]) and b["value"] > 0), default=None)
    for b in bars:
        b["width"] = round(b["value"] / top * 100, 1) if top and _finite(b["value"]) and b["value"] > 0 else 0.0
    return bars


def _history_chart(points: list[dict[str, Any]], median: float | None) -> dict[str, Any] | None:
    """Geometry of the quarterly P/E column chart (oldest on the left), numbers only."""
    ordered = list(reversed(points))
    values = [p["value"] for p in ordered if _finite(p.get("value")) and p["value"] > 0]
    if not values:
        return None
    width, height = HISTORY_CHART["width"], HISTORY_CHART["height"]
    top, bottom, side = HISTORY_CHART["top"], HISTORY_CHART["bottom"], HISTORY_CHART["side"]
    span = max(values + ([median] if _finite(median) else []))
    plot_h = height - top - bottom
    inner = width - 2 * side
    slot = inner / len(ordered)
    bar_w = round(slot * 0.62, 1)

    def y_of(value: float) -> float:
        return round(top + plot_h - value / span * plot_h, 1)

    columns = []
    for i, p in enumerate(ordered):
        x = round(side + i * slot + (slot - bar_w) / 2, 1)
        value = p.get("value") if _finite(p.get("value")) and p["value"] > 0 else None
        label = ""
        try:
            label = date.fromisoformat(p["report_date"]).strftime("%m/%y")
        except (TypeError, ValueError):
            pass
        columns.append({
            "x": x, "w": bar_w, "y": y_of(value) if value else top + plot_h, "h": round(plot_h - (y_of(value) - top), 1) if value else 0,
            "label": label, "label_x": round(x + bar_w / 2, 1), "text": format_value("pe_ttm", value) if value else NO_CHANGE,
            "missing": value is None,
        })
    return {
        "width": width, "height": height, "columns": columns, "baseline_y": top + plot_h,
        "label_y": height - 10, "median_y": y_of(median) if _finite(median) else None,
        "median_text": format_value("pe_ttm", median) if _finite(median) else "",
        "show_labels": len(ordered) <= 12,
    }


def build_valuation_view(val: dict[str, Any] | None, report_date: str) -> dict[str, Any]:
    """View model of the valuation section; `val` is `build_valuation()` output or None."""
    if val is None:
        return {"status": "unavailable", "status_he": UNAVAILABLE_HE, "price": None,
                "pe": _unavailable_cell(), "eps": _unavailable_cell(), "cross_check": None,
                "history": {"status": "unavailable", "status_he": UNAVAILABLE_HE, "points": [], "chart": None,
                            "summary": {"count": 0, "median": NO_CHANGE, "mean": NO_CHANGE, "from": "", "to": ""}},
                "peers": {"status": "unavailable", "status_he": UNAVAILABLE_HE, "rows": [], "count": 0,
                          "median": NO_CHANGE, "leaders": []},
                "bars": [], "explanation": [UNAVAILABLE_HE], "sic": None}
    current = val["current"]
    price = current.get("price")
    price_view = None
    if price:
        as_of, label = format_as_of(price.get("as_of"))
        price_view = {"text": format_price(price.get("value")), "as_of": as_of, "as_of_label": label,
                      "provider": price.get("provider", "")}
    pe_cell = build_cell("pe_ttm", current["pe"], report_date)
    eps_cell = build_cell("eps_ttm", current["eps"], report_date)
    cross = current.get("cross_check")
    cross_view = None
    if cross and (_finite(cross.get("pe_ttm")) or _finite(cross.get("eps_ttm"))):
        as_of, label = format_as_of(cross.get("as_of"))
        cross_view = {"provider": cross.get("provider", ""), "pe": format_value("pe_ttm", cross.get("pe_ttm")),
                      "eps": format_value("eps_ttm", cross.get("eps_ttm")), "as_of": as_of, "as_of_label": label}
        if pe_cell["source"]:
            pe_cell["source"]["extra_he"].append(
                f"בדיקה צולבת: {cross_view['provider']} מחשב מכפיל {cross_view['pe']} ורווח למניה {cross_view['eps']}, "
                f"נכון ל-{as_of} {label}".strip() + ".")

    history = val["history"]
    summary = history.get("summary") or {}
    points = []
    for p in history.get("points") or []:
        price_p = p.get("price")
        points.append({
            "report_date": format_date(p.get("report_date")), "form": p.get("form", ""),
            "pe": build_cell("pe_ttm", p["pe"], p.get("report_date") or ""),
            "eps": build_cell("eps_ttm", p["eps"], p.get("report_date") or ""),
            "price": format_price(price_p["value"]) if price_p else NO_CHANGE,
            "price_date": format_date(price_p["as_of"]) if price_p else "",
            "url": safe_sec_url(p.get("url")),
        })
    history_view = {
        "status": history.get("status"), "status_he": history.get("status_he") or "",
        "points": points,
        "summary": {"count": summary.get("count", 0), "median": format_value("pe_ttm", summary.get("median")),
                    "mean": format_value("pe_ttm", summary.get("mean")),
                    "from": format_date(summary.get("from")), "to": format_date(summary.get("to"))},
        "chart": _history_chart(history.get("points") or [], summary.get("median")),
    }

    peers = val["peers"]
    company_pe = current["pe"]["value"] if current["pe"].get("status") == "ok" else None
    rows = []
    for e in peers.get("peers") or []:
        as_of, label = format_as_of(e.get("as_of"))
        status_he = {"ok": "", "loss": "הפסד, אין מכפיל", "unavailable": UNAVAILABLE_HE, "no_data": "לא דווח"}.get(e.get("status"), "")
        rows.append({
            "ticker": e.get("ticker", ""), "status": e.get("status"), "status_he": status_he,
            "pe": format_value("pe_ttm", e.get("pe")) if _finite(e.get("pe")) else status_he or NO_CHANGE,
            "gap": format_signed_percent(relative(company_pe, e.get("pe"))),
            "market_cap": (f"{e['market_cap'] / 1000:,.0f}" if _finite(e.get("market_cap")) else NO_CHANGE),
            "leader": e.get("ticker") in (peers.get("leaders") or []),
            "as_of": as_of, "as_of_label": label,
        })
    peers_view = {
        "status": peers.get("status"), "status_he": peers.get("status_he") or "",
        "rows": rows, "count": peers.get("count", 0), "median": format_value("pe_ttm", peers.get("median")),
        "median_gap": format_signed_percent(relative(company_pe, peers.get("median"))),
        "leaders": list(peers.get("leaders") or []), "fetched_at": format_as_of(peers.get("fetched_at"))[0],
    }

    bars = [_bar("החברה היום", "" if company_pe else current["pe"].get("status_he", UNAVAILABLE_HE), company_pe, "company")]
    if history.get("status") == "ok":
        bars.append(_bar(f"חציון החברה, {summary.get('count', 0)} רבעונים", "", summary.get("median"), "history"))
    if peers.get("status") == "ok":
        bars.append(_bar(f"חציון המתחרות, {peers.get('count', 0)} חברות", "", peers.get("median"), "peers"))
        by_ticker = {e["ticker"]: e for e in peers.get("peers") or []}
        for leader in peers.get("leaders") or []:
            e = by_ticker.get(leader) or {}
            bars.append(_bar(leader, "הפסד" if e.get("status") == "loss" else "", e.get("pe"), "leader"))
    return {
        "status": current.get("status"), "status_he": current.get("status_he") or "",
        "price": price_view, "pe": pe_cell, "eps": eps_cell, "cross_check": cross_view,
        "history": history_view, "peers": peers_view, "bars": _scale_bars(bars),
        "explanation": [isolate_forms(s) for s in val.get("explanation_he") or []],
        "sic": val.get("sic"),
    }


# ---- report reading: growth, efficiency, net profit, 7-stage model ----

NIV_BASIS_HE = {"quarter": "הרבעון מול הרבעון המקביל אשתקד", "annual": "השנה מול השנה הקודמת",
                "year_to_date": "מתחילת השנה מול התקופה המקבילה אשתקד",
                "announced": "הרבעון החדש מול הרבעון המקביל אשתקד"}
NIV_YEAR_TO_DATE_HE = {6: "שישה חודשים מתחילת השנה מול התקופה המקבילה אשתקד",
                       9: "תשעה חודשים מתחילת השנה מול התקופה המקבילה אשתקד"}
NIV_LINES_EN = {"revenue": "Revenue", "operating_income": "Operating income", "net_income": "Net income"}
ANNOUNCEMENT_KIND = "announcement"
NIV_LINES_HE = {"revenue": "הכנסות", "costs": "עלות מכר והוצאות תפעול",
                "operating_income": "רווח תפעולי", "net_income": "רווח נקי"}
NIV_EFFICIENCY_FORMULA = "(Cost of sales + Operating expenses) / Revenue"
NOT_REPORTED_CELL_HE = "לא דווח"


def _niv_components(line: str, source: dict[str, Any] | None) -> list[dict[str, Any]]:
    out = []
    for v in (source or {}).get("values") or []:
        value, unit_he = _xbrl_value(v)
        tag = v.get("concept", "")
        name, role = TAG_NAMES_HE.get(tag) or NIV_LINES_HE[line], v.get("role_he")
        if v.get("kind") == ANNOUNCEMENT_KIND:
            # read from the results announcement itself: the link goes to that document on sec.gov
            out.append({
                "kind": ANNOUNCEMENT_KIND, "name_he": NIV_LINES_HE[line], "value": value, "unit_he": unit_he,
                "period": _period_text(v), "form": v.get("form", ""), "accession": v.get("accession", ""),
                "filed": format_date(v.get("filed")), "url": safe_sec_url(v.get("url")),
            })
            continue
        out.append({
            "kind": "xbrl", "name_he": f"{name}, {role}" if role and role != ROLE_PERIOD_HE else name,
            "tag": tag, "value": value, "unit_he": unit_he, "period": _period_text(v),
            "form": v.get("form", ""), "accession": v.get("accession", ""),
            "filed": format_date(v.get("filed")), "url": safe_sec_url(v.get("url")),
        })
    return out


def _niv_cell(text: str | None, name_he: str, formula: str, parts: list[tuple[str, dict[str, Any] | None]]) -> dict[str, Any]:
    """A clickable number with its source panel; `parts` = (line, source) pairs it was computed from."""
    if text is None:
        return {"kind": "status", "ok": False, "text": NOT_REPORTED_CELL_HE, "source": None}
    components = [c for line, src in parts for c in _niv_components(line, src)]
    notes = list(dict.fromkeys(src["derived"] for _, src in parts if src and src.get("derived")))
    return {"kind": "value", "ok": True, "text": text, "source": {
        "name_he": name_he, "formula": formula, "status": "ok", "status_he": "",
        "note_he": None, "components": components, "missing": [],
        "extra_he": [f"מחושב: {n}." for n in notes],
    }}


def _niv_change(delta: float | None, unit: str, good_when_positive: bool = True) -> dict[str, Any]:
    if not _finite(delta):
        return {"text": NO_CHANGE, "direction": None, "tone": None, "arrow": "", "tone_he": ""}
    rounded = round(delta, 1)
    if rounded == 0:
        direction, tone, text = "flat", "neutral", f"0.0{unit}"
    else:
        direction = "up" if rounded > 0 else "down"
        tone = "good" if (rounded > 0) == good_when_positive else "bad"
        text = f"{rounded:+,.1f}{unit}"
    return {"text": text, "direction": direction, "tone": tone,
            "arrow": _ARROWS[direction], "tone_he": _TONE_HE[tone]}


def _level(value: Any, top: float) -> int | None:
    """A drawing level from 0 to 100: the size of `value` beside the largest one drawn with it."""
    if not _finite(value) or not _finite(top) or top <= 0:
        return None
    return max(0, min(100, round(abs(value) / top * 100)))


def _pair_art(prior: Any, current: Any) -> dict[str, Any] | None:
    """Two bars, last year beside now, on one scale. A loss is drawn by its size and marked as a loss."""
    top = max((abs(v) for v in (prior, current) if _finite(v)), default=0.0)
    if not top:
        return None
    return {"prior": _level(prior, top), "current": _level(current, top),
            "prior_loss": bool(_finite(prior) and prior < 0), "current_loss": bool(_finite(current) and current < 0)}


def _ring_art(prior: Any, current: Any) -> dict[str, Any] | None:
    """Costs out of every 100 dollars of revenue, capped at the full ring."""
    def share(value: Any) -> float | None:
        return max(0.0, min(100.0, round(value * 100, 1))) if _finite(value) else None
    ring = {"prior": share(prior), "current": share(current)}
    return ring if ring["prior"] is not None or ring["current"] is not None else None


def _niv_art(c: dict[str, Any]) -> dict[str, Any]:
    """Sizes for the drawings beside the numbers. The numbers themselves are never taken from here."""
    values = c["values"]
    return {"revenue": _pair_art(*values["revenue"]), "operating_income": _pair_art(*values["operating_income"]),
            "net_income": _pair_art(*values["net_income"]),
            "efficiency": _ring_art(c["efficiency_prior"], c["efficiency_current"])}


def _niv_stage(stage: dict[str, Any]) -> dict[str, Any]:
    start, end = stage.get("from_stage"), stage.get("to_stage")
    return {
        "from": start, "to": end, "known": end is not None,
        "moved": start is not None and end is not None and start != end,
        # the same stage as a year ago, after standing at another one on the way: "came back", not "stayed"
        "returned": stage.get("returned") is True and start is not None and start == end,
        "fell_back": stage.get("fell_back") is True and start is not None and start == end,
        "from_min": stage.get("from_at_least") if start is None else None,
        "to_he": stage.get("to_stage_he"), "verdict_he": stage.get("verdict_he"),
        "notes_he": list(stage.get("notes_he") or []),
    }


def _niv_comparison(basis: str, c: dict[str, Any]) -> dict[str, Any]:
    prior_src, current_src = c["sources"]["prior"], c["sources"]["current"]
    values = c["values"]

    def amount(line: str, side: int) -> dict[str, Any]:
        value = values[line][side]
        src = (prior_src, current_src)[side].get(line)
        concept = (src or {}).get("values", [{}])[0].get("concept", "")
        return _niv_cell(format_millions(value) if _finite(value) else None, NIV_LINES_HE[line],
                         concept or NIV_LINES_EN.get(line, ""), [(line, src)])

    def eff(side: int) -> dict[str, Any]:
        value = (c["efficiency_prior"], c["efficiency_current"])[side]
        src = (prior_src, current_src)[side]
        return _niv_cell(f"{value * 100:,.1f}%" if _finite(value) else None, "התייעלות", NIV_EFFICIENCY_FORMULA,
                         [("costs", src.get("costs")), ("revenue", src.get("revenue"))])

    growth = c["revenue_growth_pct"]
    rows = [
        {"key": "revenue", "name": NIV_LINES_HE["revenue"], "unit_he": "מיליוני דולר",
         "prior": amount("revenue", 0), "current": amount("revenue", 1),
         "change": _niv_change(growth, "%")},
        {"key": "efficiency", "name": "התייעלות", "unit_he": "הוצאות חלקי הכנסות",
         "prior": eff(0), "current": eff(1),
         # the sign follows the ratio itself (it fell = spending less per dollar), the color says it is favorable
         "change": _niv_change(-c["efficiency_change_points"] if _finite(c["efficiency_change_points"]) else None,
                               " pp", good_when_positive=False)},
        {"key": "operating_income", "name": NIV_LINES_HE["operating_income"], "unit_he": "מיליוני דולר",
         "prior": amount("operating_income", 0), "current": amount("operating_income", 1),
         "change": _niv_change(None, "")},
        {"key": "net_income", "name": NIV_LINES_HE["net_income"], "unit_he": "מיליוני דולר",
         "prior": amount("net_income", 0), "current": amount("net_income", 1),
         "change": _niv_change(None, "")},
    ]
    prior_end, current_end = c.get("period_ends") or (None, None)
    previous = None
    pq = c.get("previous_quarter")
    if pq and _finite(pq.get("revenue")):
        source = pq.get("source")
        previous = {
            "end": format_date(pq.get("end")),
            "revenue": _niv_cell(format_millions(pq["revenue"]), "הכנסות הרבעון הקודם",
                                 (source or {}).get("values", [{}])[0].get("concept", ""), [("revenue", source)]),
            "change": _niv_change(pq.get("revenue_growth_pct"), "%"),
        }
    return {
        "basis": basis, "previous_quarter": previous,
        "title": NIV_YEAR_TO_DATE_HE.get(c.get("months"), NIV_BASIS_HE[basis]) if basis == "year_to_date" else NIV_BASIS_HE[basis],
        "prior_end": format_date(prior_end), "current_end": format_date(current_end),
        "stage": _niv_stage(c["stage"]), "rows": rows,
        "net_text_he": (c.get("net_profit") or {}).get("text_he"),
        "art": _niv_art(c),
    }


def _has_data(comparisons: list[dict[str, Any]]) -> bool:
    return any(cell["ok"] for comp in comparisons for row in comp["rows"]
               for cell in (row["prior"], row["current"]))


def _niv_highlights(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"text_he": h["text_he"], "direction": h["direction"], "basis": h["basis"]}
            for h in result.get("highlights") or []]


def _announced_comparison(announced: dict[str, Any]) -> dict[str, Any] | None:
    """The quarter read from a results announcement, in the shape of any other comparison."""
    comparison = _niv_comparison("announced", announced["comparison"])
    if not _has_data([comparison]):
        return None
    filing = announced.get("filing") or {}
    comparison["announced"] = {"date": format_date(filing.get("filing_date")),
                               "url": safe_sec_url(announced.get("exhibit_url")) or safe_sec_url(filing.get("url"))}
    return comparison


def build_niv_view(result: dict[str, Any] | None, announced: dict[str, Any] | None = None) -> dict[str, Any]:
    """View model of the report-reading section.

    `result` is `report_analysis()` output or None. `announced` is `build_announced_quarter()` output
    or None: a quarter read from a results announcement, shown first, above the last filed report.
    """
    new_quarter = _announced_comparison(announced) if announced else None
    comparisons = [_niv_comparison(basis, c) for basis, c in result["comparisons"].items()] if result else []
    filed = comparisons if _has_data(comparisons) else []
    if new_quarter is None and not filed:
        if result is None:
            return {"status": "unavailable", "status_he": UNAVAILABLE_HE, "comparisons": [], "highlights": [],
                    "announced": False}
        return {"status": "empty", "status_he": NOT_REPORTED_CELL_HE, "comparisons": [], "highlights": [],
                "announced": False}
    highlights = (_niv_highlights(announced) if new_quarter else []) + (_niv_highlights(result) if filed else [])
    return {
        "status": "ok", "status_he": "", "comparisons": ([new_quarter] if new_quarter else []) + filed,
        "highlights": highlights, "announced": new_quarter is not None,
    }


# ---- news: the provider's articles for the period of the report, as they are ----

NEWS_OPEN_COUNT = 20


def _news_article(article: dict[str, Any]) -> dict[str, Any]:
    hidden = bool(article.get("headline_hidden")) or not article.get("headline")
    return {
        "headline": None if hidden else article["headline"], "hidden": hidden,
        "source": article.get("source") or "", "time": format_israel_time(article.get("published")),
        "url": article.get("url"), "host": article.get("host") if article.get("url") else None,
    }


def build_news_view(news: dict[str, Any] | None) -> dict[str, Any]:
    """View model of the news section; `news` is `build_news()` output or None."""
    news = news or {}
    status = news.get("status") or "unavailable"
    period = news.get("period")
    view: dict[str, Any] = {
        "status": status, "status_he": news.get("status_he") or UNAVAILABLE_HE,
        "provider": news.get("provider") or "",
        "period": {"start": format_date(period.get("start")), "end": format_date(period.get("end"))} if period else None,
        "top": [], "more": [], "received": 0, "shown": 0, "first": "", "last": "",
        "fetched_at": format_israel_time(news.get("fetched_at")), "any_hidden": False,
        "capped": bool(news.get("provider_capped")),
    }
    articles = news.get("articles") or []
    if status != "ok" or not articles:
        if status == "ok":
            view["status"], view["status_he"] = "unavailable", UNAVAILABLE_HE
        return view
    rows = [_news_article(a) for a in articles]
    view.update({
        "status_he": "", "top": rows[:NEWS_OPEN_COUNT], "more": rows[NEWS_OPEN_COUNT:],
        "received": max(int(news.get("received") or 0), len(rows)), "shown": len(rows),
        # the dates of everything that arrived, in the same clock as the rows
        "first": format_israel_time(news.get("first") or articles[-1].get("published"))[:10],
        "last": format_israel_time(news.get("last") or articles[0].get("published"))[:10],
        "any_hidden": any(r["hidden"] for r in rows),
    })
    return view


RUN_NEWS_OPEN_COUNT = 5


def build_run_news_view(news: dict[str, Any] | None) -> dict[str, Any] | None:
    """View model of the headlines under the line of a run; `news` is `news.build_run_news()` output or None."""
    if not isinstance(news, dict) or _one_of(news.get("status"), frozenset({"ok", "empty", "old", "unavailable"})) is None:
        return None
    period = news.get("period") or {}
    rows = [_news_article(a) for a in news.get("articles") or []] if news["status"] == "ok" else []
    status = news["status"] if rows or news["status"] != "ok" else "empty"
    return {"status": status, "status_he": news.get("status_he") or UNAVAILABLE_HE, "provider": news.get("provider") or "",
            "period": {"start": format_date(period.get("start")), "end": format_date(period.get("end"))},
            "top": rows[:RUN_NEWS_OPEN_COUNT], "more": rows[RUN_NEWS_OPEN_COUNT:],
            "any_hidden": any(r["hidden"] for r in rows), "capped": bool(news.get("provider_capped"))}


# ---- results announced after the last filed report ----

def build_announcement_view(result: dict[str, Any] | None, analysed: bool = False) -> dict[str, Any] | None:
    """View model of the "new results" block; `result` is `build_announcement()` output or None.

    `analysed`: the report-reading section shows the new quarter, read from the announcement.
    """
    if not result:
        return None
    filing, based_on = result.get("filing") or {}, result.get("based_on") or {}
    view: dict[str, Any] = {
        "date": format_date(filing.get("filing_date")), "url": safe_sec_url(filing.get("url")),
        "based_on_date": format_date(based_on.get("report_date")), "based_on_form": based_on.get("form", ""),
        "numbers": None, "analysed": bool(analysed),
    }
    numbers = result.get("numbers")
    if numbers:
        as_of, label = format_as_of(numbers.get("as_of"))
        revenue = numbers.get("revenue")
        view["numbers"] = {
            "provider": numbers.get("provider", ""), "period": format_date(numbers.get("period")),
            "revenue": format_millions(revenue) if _finite(revenue) else None,
            "eps_quarter": format_value("eps_ttm", numbers.get("eps_quarter")) if _finite(numbers.get("eps_quarter")) else None,
            "eps_ttm": format_value("eps_ttm", numbers.get("eps_ttm")) if _finite(numbers.get("eps_ttm")) else None,
            "pe": format_value("pe_ttm", numbers.get("pe_ttm")) if _finite(numbers.get("pe_ttm")) else None,
            "as_of": as_of, "as_of_label": label,
        }
    return view


# ---- the reaction of the share price to the results ----

REACTION_CHART = {"width": 640, "height": 210, "top": 18, "bottom": 30, "left": 70, "right": 16}
# "no_time" (SEC states no acceptance time, which its documents always do) is not shown: there is no event to describe
REACTION_STATUSES = frozenset({"ok", "waiting", "no_prices", "late", "disputed", "unavailable"})
REACTION_BASES = frozenset({"announcement", "report"})
REACTION_WINDOWS = ("month", "quarter", "year")
REACTION_LATER = ("week", "month")                      # after the reaction day, the shorter first
REACTION_SESSIONS = frozenset({"before", "during", "after", "closed"})
REACTION_HOURS = frozenset({"bmo", "dmh", "amc"})
# the names the page prints are the ones this code knows, never a text read back from a stored analysis
PRICE_PROVIDERS = frozenset({"Tiingo"})
CALENDAR_PROVIDERS = frozenset({"Finnhub"})
MAX_OTHER_ANNOUNCEMENTS = 3


def format_move(value: Any) -> tuple[str | None, str | None]:
    """(size, direction) of a price move: ("18.4%", "down"). The sign is carried by the direction only.

    A move too small for one decimal is written with two ("0.04%"), so a close that moved is never
    called unchanged; "flat" is a move that is zero at two decimals as well.
    """
    if not _finite(value):
        return None, None
    percent = value * 100
    digits = 1 if round(abs(percent), 1) > 0 else 2
    size = round(abs(percent), digits)
    if size == 0:
        return "0.0%", "flat"
    return f"{size:,.{digits}f}%", "up" if percent > 0 else "down"


def _move(value: Any) -> dict[str, Any]:
    size, direction = format_move(value)
    return {"change": size, "direction": direction, "arrow": _ARROWS.get(direction or "", "")}


def _one_of(value: Any, allowed: frozenset[str]) -> str | None:
    """A word when it is one of the words the page knows (a list or a number is never one)."""
    return value if isinstance(value, str) and value in allowed else None


def _reaction_source(result: dict[str, Any]) -> dict[str, Any]:
    filing = result.get("filing") or {}
    others = [format_date(day) for day in (result.get("others") or [])[:MAX_OTHER_ANNOUNCEMENTS] if format_date(day)]
    source: dict[str, Any] = {"date": None, "time": None, "session": None, "url": safe_sec_url(filing.get("url")),
                              "provider": _one_of(result.get("provider"), PRICE_PROVIDERS) or "",
                              "split": bool(result.get("split_adjusted")), "checked": result.get("checked") is True,
                              "calendar": _one_of((result.get("calendar") or {}).get("provider"), CALENDAR_PROVIDERS) or "",
                              "others": others}
    session = _one_of(result.get("session"), REACTION_SESSIONS)
    try:
        local = datetime.fromisoformat(result.get("accepted_local") or "")
    except (TypeError, ValueError):
        return source
    if session is not None:
        source.update({"date": local.strftime("%d.%m.%Y"), "time": local.strftime("%H:%M"), "session": session})
    return source


def _reaction_chart(series: list[tuple[str, float]]) -> dict[str, Any] | None:
    """Geometry of the price line that ends on the reaction day (oldest on the left), numbers only.

    The line fills the height between its lowest and highest close, and both closes are written beside
    it: without them a move of two percent and a move of forty would draw the same picture.
    """
    points = [(day, close) for day, close in series if _finite(close) and close > 0]
    if len(points) < 3:
        return None
    width, height = REACTION_CHART["width"], REACTION_CHART["height"]
    top, bottom, left, right = (REACTION_CHART[k] for k in ("top", "bottom", "left", "right"))
    low, high = min(c for _, c in points), max(c for _, c in points)
    span = (high - low) or 1.0
    plot_w, plot_h = width - left - right, height - top - bottom
    step = plot_w / (len(points) - 1)

    def xy(i: int) -> tuple[float, float]:
        return round(left + i * step, 1), round(top + (high - points[i][1]) / span * plot_h, 1)

    coords = [xy(i) for i in range(len(points))]
    return {
        # "line", not "points": in a saved analysis a text under "points" is refused (the page walks that list)
        "width": width, "height": height, "line": " ".join(f"{x},{y}" for x, y in coords),
        "x": coords[-1][0], "y": coords[-1][1], "prev_x": coords[-2][0], "prev_y": coords[-2][1],
        "left": float(left), "top_y": float(top), "baseline_y": float(top + plot_h), "label_y": float(height - 9),
        "first": format_date(points[0][0]), "last": format_date(points[-1][0]),
        "high": format_price(high), "low": format_price(low) if high > low else None,
    }


def build_reaction_view(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """View model of the "market reaction" block; `result` is `reaction.build_reaction()` output or None."""
    if not result or _one_of(result.get("status"), REACTION_STATUSES) is None:
        return None
    status = result["status"]
    view: dict[str, Any] = {"status": status, "basis": _one_of(result.get("basis"), REACTION_BASES) or "announcement",
                            "source": _reaction_source(result)}
    if status == "waiting":
        view["wait_day"] = format_date(result.get("first_day")) or None
    if status == "late":
        view["dated"] = format_date(result.get("dated")) or None
        if view["dated"] is None or view["source"]["date"] is None:
            return None
    if status == "disputed":
        calendar = result.get("calendar") or {}
        view["calendar"] = {"provider": _one_of(calendar.get("provider"), CALENDAR_PROVIDERS),
                            "date": format_date(calendar.get("date")) or None,
                            "hour": _one_of(calendar.get("hour"), REACTION_HOURS)}
        if None in view["calendar"].values():
            return None
    if status != "ok":
        return view
    accepted_day = (result.get("accepted_local") or "")[:10]
    high = result["high"]
    history_from = None if high["full_year"] else format_date(high["since"])
    view.update(_move(result["change"]))
    view.update({
        "same_day": result["day"] == accepted_day,
        "day": format_date(result["day"]), "close": format_price(result["close"]),
        "previous_day": format_date(result["previous_day"]), "previous_close": format_price(result["previous_close"]),
        "before": [{"key": w["key"], **_move(w.get("change")),
                    "day": format_date(w.get("day")) or None,
                    "close": format_price(w["close"]) if _finite(w.get("close")) else None}
                   for w in result["before"] if w.get("key") in REACTION_WINDOWS],
        "high": {**_move(high["change"]), "day": format_date(high["day"]), "close": format_price(high["close"]),
                 "since": history_from},
        "history_from": history_from,
        "chart": _reaction_chart(result.get("series") or []),
        "later": _later_rows(result.get("later")),
    })
    return view


def _later_rows(measured: Any) -> list[dict[str, Any]]:
    """The share a week and a month after the reaction day, as the page prints them: only windows that were measured."""
    rows = []
    for key in REACTION_LATER:
        found = next((w for w in measured if isinstance(w, dict) and w.get("key") == key), None) if isinstance(measured, list) else None
        day = _shown(format_date(found.get("day")), _SHOWN_DATE) if found else None
        if day is None or not _finite(found.get("change")) or not _finite(found.get("close")):
            break               # the longer window is never shown without the shorter one
        rows.append({"key": key, **_move(found["change"]), "day": day, "close": format_price(found["close"])})
    return rows


_SHOWN_DATE = re.compile(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}")
_SHOWN_TIME = re.compile(r"[0-9]{2}:[0-9]{2}")
_SHOWN_PRICE = re.compile(r"[0-9]{1,3}(,[0-9]{3})*\.[0-9]{2}")
_SHOWN_MOVE = re.compile(r"[0-9]{1,3}(,[0-9]{3})*\.[0-9]{1,2}%")
_SHOWN_POINTS = re.compile(r"[0-9]{1,3}(\.[0-9])?,[0-9]{1,3}(\.[0-9])?( [0-9]{1,3}(\.[0-9])?,[0-9]{1,3}(\.[0-9])?){2,400}")
_DIRECTIONS = frozenset({"up", "down", "flat"})


def _shown(value: Any, pattern: re.Pattern[str]) -> str | None:
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _coordinate(value: Any, limit: int) -> float | None:
    """A stored chart coordinate inside the drawing, or None (a whole number of any length is compared as it is)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= limit:
        return None
    return round(float(value), 1)


def _clean_move(block: Any, dated: bool = True) -> dict[str, Any] | None:
    """A stored move: all of its parts in the shapes the page prints, or None."""
    if not isinstance(block, dict):
        return None
    change, direction = _shown(block.get("change"), _SHOWN_MOVE), block.get("direction")
    day, close = _shown(block.get("day"), _SHOWN_DATE), _shown(block.get("close"), _SHOWN_PRICE)
    if change is None or _one_of(direction, _DIRECTIONS) is None or (dated and (day is None or close is None)):
        return None
    return {"change": change, "direction": direction, "arrow": _ARROWS[direction], "day": day, "close": close}


_HALF_CENT = 0.005                  # a printed price is within half a cent of the price
_HALF_TENTH = 0.05 + 1e-9           # and a printed change within half a tenth of a percent of the change


def _shown_day(text: str) -> date | None:
    """The day a printed date names ("19.08.2021"), or None when there is no such day."""
    try:
        return date(int(text[6:]), int(text[3:5]), int(text[:2]))
    except ValueError:
        return None


def _number(text: str) -> float:
    return float(text.replace(",", "").rstrip("%"))


def _clean_later(stored: Any, reaction_day: str, previous_close: str) -> list[dict[str, Any]]:
    """The stored rows of the share after the reaction day, each checked against the block it stands in.

    A row is kept when it has the shapes the page prints, its day is the one its window ends on by the
    reaction day of the block, and its change is one its own close can give against the close before the
    results: both prices are printed to the cent and the change to a tenth of a percent, so the change has
    to fall between the lowest and the highest the two printed prices allow. A row that says "no change"
    has to say it with a zero. The first row that fails ends the list.
    """
    rows: list[dict[str, Any]] = []
    start, base = _shown_day(reaction_day), _number(previous_close)
    if not isinstance(stored, list) or start is None or not math.isfinite(base) or base <= 0:
        return rows
    for key in REACTION_LATER:
        item = next((w for w in stored[:len(REACTION_LATER)] if isinstance(w, dict) and w.get("key") == key), None)
        clean = _clean_move(item)
        day = later_day(start, key)
        if clean is None or day is None or clean["day"] != format_date(day.isoformat()):
            break
        close, size = _number(clean["close"]), _number(clean["change"])
        said = {"up": size, "down": -size, "flat": 0.0}[clean["direction"]]
        lowest = ((close - _HALF_CENT) / (base + _HALF_CENT) - 1) * 100
        highest = ((close + _HALF_CENT) / (base - _HALF_CENT) - 1) * 100
        if not (math.isfinite(close) and math.isfinite(size)) or (clean["direction"] == "flat" and size != 0):
            break               # a number too long to be a price, or "no change" with a size
        if not lowest - _HALF_TENTH <= said <= highest + _HALF_TENTH:
            break
        rows.append({"key": key, **clean})
    return rows


def _clean_chart(chart: Any) -> dict[str, Any] | None:
    if not isinstance(chart, dict) or _shown(chart.get("line"), _SHOWN_POINTS) is None:
        return None
    width, height = REACTION_CHART["width"], REACTION_CHART["height"]
    clean: dict[str, Any] = {"width": width, "height": height, "line": chart["line"]}
    for key, limit in (("x", width), ("prev_x", width), ("left", width), ("y", height), ("prev_y", height),
                       ("top_y", height), ("baseline_y", height), ("label_y", height)):
        clean[key] = _coordinate(chart.get(key), limit)
        if clean[key] is None:
            return None
    for key in ("first", "last"):
        if _shown(chart.get(key), _SHOWN_DATE) is None:
            return None
        clean[key] = chart[key]
    clean["high"] = _shown(chart.get("high"), _SHOWN_PRICE)
    clean["low"] = _shown(chart.get("low"), _SHOWN_PRICE)
    return clean if clean["high"] is not None else None


def clean_reaction_view(block: Any) -> dict[str, Any] | None:
    """A block read back from a saved analysis, in the exact shape the template expects, or None."""
    if not isinstance(block, dict) or _one_of(block.get("status"), REACTION_STATUSES) is None:
        return None
    stored = block.get("source") if isinstance(block.get("source"), dict) else {}
    others = stored.get("others") if isinstance(stored.get("others"), list) else []
    source = {
        "date": _shown(stored.get("date"), _SHOWN_DATE), "time": _shown(stored.get("time"), _SHOWN_TIME),
        "session": _one_of(stored.get("session"), REACTION_SESSIONS),
        "url": safe_sec_url(stored.get("url")), "provider": _one_of(stored.get("provider"), PRICE_PROVIDERS) or "",
        "split": stored.get("split") is True, "checked": stored.get("checked") is True,
        "calendar": _one_of(stored.get("calendar"), CALENDAR_PROVIDERS) or "",
        "others": [day for day in others[:MAX_OTHER_ANNOUNCEMENTS] if _shown(day, _SHOWN_DATE)],
    }
    if source["date"] is None or source["time"] is None or source["session"] is None:
        source.update({"date": None, "time": None, "session": None})
    if source["calendar"] == "":
        source["checked"] = False
    status = block["status"]
    view: dict[str, Any] = {"status": status, "basis": _one_of(block.get("basis"), REACTION_BASES) or "announcement",
                            "source": source}
    if status == "waiting":
        view["wait_day"] = _shown(block.get("wait_day"), _SHOWN_DATE)
    if status == "late":
        view["dated"] = _shown(block.get("dated"), _SHOWN_DATE)
        if view["dated"] is None or source["date"] is None:
            return None
    if status == "disputed":
        calendar = block.get("calendar") if isinstance(block.get("calendar"), dict) else {}
        view["calendar"] = {"provider": _one_of(calendar.get("provider"), CALENDAR_PROVIDERS),
                            "date": _shown(calendar.get("date"), _SHOWN_DATE),
                            "hour": _one_of(calendar.get("hour"), REACTION_HOURS)}
        if None in view["calendar"].values():
            return None
    if status != "ok":
        return view
    move = _clean_move({**block, "day": block.get("day"), "close": block.get("close")})
    previous_day = _shown(block.get("previous_day"), _SHOWN_DATE)
    previous_close = _shown(block.get("previous_close"), _SHOWN_PRICE)
    high = _clean_move(block.get("high"))
    if move is None or previous_day is None or previous_close is None or high is None or source["provider"] == "":
        return None
    since = _shown((block.get("high") or {}).get("since"), _SHOWN_DATE)
    before = []
    stored_before = block.get("before") if isinstance(block.get("before"), list) else []
    for key in REACTION_WINDOWS:
        item = next((w for w in stored_before[:len(REACTION_WINDOWS)] if isinstance(w, dict) and w.get("key") == key), None)
        clean = _clean_move(item)
        before.append({"key": key, **(clean or {"change": None, "direction": None, "arrow": "", "day": None, "close": None})})
    view.update(move)
    view.update({
        "same_day": block.get("same_day") is True, "previous_day": previous_day, "previous_close": previous_close,
        "before": before, "high": {**high, "since": since}, "history_from": since,
        "chart": _clean_chart(block.get("chart")),
        "later": _clean_later(block.get("later"), move["day"], previous_close),
    })
    return view


# ---- the company's revenue guidance for the next quarter ----

GUIDANCE_STATUSES = frozenset({"found", "none", "unclear", "unchecked", "no_announcement", "unavailable"})
GUIDANCE_UNITS_HE = ("מיליון דולר", "מיליארד דולר")
MAX_GUIDANCE_QUOTE = 300
MAX_SHOWN_AMOUNT_CHARS = 12          # "999,999.99": the unit keeps every amount under a thousand
LAST_LATIN_LETTER = 0x024F           # letters past Latin Extended-B are another alphabet
SHOWN_CHANGE_SLACK = 1.5             # points between a stored change and the one its own amounts give
_QUOTE_CONTACT = re.compile(r"https?:|www\.|@|[A-Za-z0-9-]+\.[A-Za-z]{2,}(?![A-Za-z])|\d{3}[-.\s]\d{3}[-.\s]\d{4}")
_FILING_ADDRESS = re.compile(r"https://www\.sec\.gov/Archives/edgar/data/[0-9]{1,10}/[0-9]{18}(?:/[A-Za-z0-9][A-Za-z0-9_.-]{0,119})?")
_QUOTE_EDGE = " \t•●○◦■▪·*-"


def _guidance_unit(values: list[float]) -> int:
    """0 for millions, 1 for billions: billions only when every amount is written exactly with two decimals."""
    exact = all(abs(v / 1e7 - round(v / 1e7)) < 1e-6 for v in values)
    return 1 if max(values) >= 1e9 and exact else 0


MAX_WRITTEN_DECIMALS = 3             # "12.325": the middle of 12.25 and 12.40


def _written_decimals(value: float, unit: int) -> int | None:
    """How many decimals write `value` exactly in its unit; None when it takes more than the page shows."""
    scaled = value / (1e9 if unit == 1 else 1e6)
    return next((places for places in range(MAX_WRITTEN_DECIMALS + 1)
                 if abs(scaled * 10 ** places - round(scaled * 10 ** places)) < 1e-6), None)


def _guidance_amount(value: float, unit: int, places: int | None = None) -> str:
    """An amount in the unit of the guidance. The company's own figures are written with `places`
    decimals, exactly as it gave them; a figure from the filings is rounded: 2 decimals in billions, 1 in millions."""
    most = places if places is not None else 2 if unit == 1 else 1
    text = f"{value / (1e9 if unit == 1 else 1e6):,.{most}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _guidance_quote(text: Any) -> str | None:
    """The quoted place in the announcement: the company's own words, shown as they are or not at all."""
    if not isinstance(text, str):
        return None
    quote = " ".join(text.split()).strip(_QUOTE_EDGE)[:MAX_GUIDANCE_QUOTE].rstrip(" ;,:")
    if not quote or not quote.isprintable() or calls_for_action(quote) or _QUOTE_CONTACT.search(quote):
        return None
    if any(ch.isalpha() and ord(ch) > LAST_LATIN_LETTER for ch in quote):
        return None
    return quote


def _guidance_source_url(url: Any) -> str | None:
    """The link under the block: a document or the folder of one filing on www.sec.gov, nothing else there."""
    return url if isinstance(url, str) and _FILING_ADDRESS.fullmatch(url) else None


def _real_date(shown: str | None) -> str | None:
    """A date as the page writes it (DD.MM.YYYY), when it is a day that exists."""
    try:
        return shown if shown and datetime.strptime(shown, "%d.%m.%Y") else None
    except ValueError:
        return None


def _amount_value(shown: str | None) -> float | None:
    return float(shown.replace(",", "")) if shown else None


BEFORE_PLACES = frozenset({"above", "top", "inside", "bottom", "below", "met"})
_MEASURED_PLACES = ("above", "below")                 # written with a distance; the others are written without one
_RANGE_PLACES = ("above", "top", "inside", "bottom", "below")
_FIGURE_PLACES = ("above", "met", "below")
_SHOWN_BY = re.compile(r"[0-9]{1,3}\.[0-9]%")
BY_HALF_STEP = 0.05                                    # half of the last digit a distance is written with, in points


def _signed(move: dict[str, Any]) -> float:
    return _amount_value(move["change"].rstrip("%")) * {"up": 1, "down": -1, "flat": 0}[move["direction"]]


def _actual_fits(actual: Any, moves: dict[str, Any], place: str, revenue: str | None, revenue_unit_he: str | None,
                 then_span: tuple[float, float]) -> bool:
    """Is `actual`, the change of the reported quarter against the quarter before it, what the two amounts on the
    page give (both are rounded), and does it stand where the block says the quarter ended: above the change the
    top of the range stood for, under the one of the bottom, or between them. `then_span` is what `_moves_span`
    gave: the revenues of the quarter before that the two changes in the brackets allow."""
    if (not isinstance(actual, dict) or actual.get("direction") not in _DIRECTIONS or _shown(actual.get("change"), _SHOWN_MOVE) is None
            or revenue is None or revenue_unit_he not in GUIDANCE_UNITS_HE or not _amount_value(revenue) > 0):
        return False
    said, flat = _signed(actual), actual["direction"] == "flat"
    if flat != (said == 0):
        return False
    half = 0.005 if flat else 0.5 * 10 ** -len(actual["change"].rstrip("%").split(".")[1])
    (least, most), (then_least, then_most) = _shown_span(revenue, revenue_unit_he), then_span
    if least <= 0 or then_least <= 0:
        return False
    if not (least / then_most - 1) * 100 - half - 1e-9 <= said <= (most / then_least - 1) * 100 + half + 1e-9:
        return False
    low, top = _signed(moves["low"]), _signed(moves["top"])
    return {"above": said > top, "below": said < low, "inside": low <= said <= top,
            "top": said == top, "bottom": said == low, "met": said == low}[place]


def _before_view(before: Any, revenue: str | None = None, revenue_unit_he: str | None = None) -> dict[str, Any] | None:
    """What the company guided a quarter ago and where the reported quarter ended against it
    (`guidance.previous_guidance()` output), as the page writes it; None when any part cannot be written exactly."""
    if not isinstance(before, dict):
        return None
    low, high, place = before.get("low"), before.get("high"), _one_of(before.get("place"), BEFORE_PLACES)
    if place is None or not all(_finite(v) and v > 0 for v in (low, high)) or high < low:
        return None
    is_range = high > low
    if place not in (_RANGE_PLACES if is_range else _FIGURE_PLACES):
        return None
    unit = _guidance_unit([low, high])
    places = [_written_decimals(value, unit) for value in (low, high)]
    by, measured = before.get("by_pct"), place in _MEASURED_PLACES
    if None in places or measured != (_finite(by) and round(by, 1) > 0):
        return None
    shown_by = f"{by:.1f}%" if measured else None
    filing = before.get("filing") if isinstance(before.get("filing"), dict) else {}
    filed = _real_date(_shown(format_date(filing.get("filing_date")), _SHOWN_DATE))
    url = _guidance_source_url(before.get("exhibit_url")) or _guidance_source_url(filing.get("url"))
    if filed is None or url is None or (shown_by is not None and not _SHOWN_BY.fullmatch(shown_by)):
        return None                                      # what was guided is not written without where it was said
    view = {"low": _guidance_amount(low, unit, places[0]), "high": _guidance_amount(high, unit, places[1]) if is_range else None,
            "unit_he": GUIDANCE_UNITS_HE[unit], "floor": before.get("floor") is True and not is_range,
            "place": place, "by": shown_by, "then": None, "moves": None, "source": {"date": filed, "url": url}}
    # the rise or fall the guidance stood for when it was given, against the revenue reported beside it
    then, low_pct, top_pct = before.get("then"), before.get("low_pct"), before.get("top_pct")
    if _finite(then) and then > 0 and _finite(low_pct) and _finite(top_pct):
        shown_then = _guidance_amount(then, unit, max(2 if unit == 1 else 1, *places))
        moves = {"low": _move(low_pct / 100), "top": _move(top_pct / 100), "actual": None}
        span = _moves_span(moves, view["low"], view["high"], shown_then, view["unit_he"])
        if span is not None:
            view |= {"then": shown_then, "moves": moves}
            actual = _move(before["actual_pct"] / 100) if _finite(before.get("actual_pct")) else None
            if _actual_fits(actual, moves, place, revenue, revenue_unit_he, span):
                moves["actual"] = actual
    return view


def _moves_fit(moves: Any, low: str, high: str | None, against: str | None, unit_he: str) -> bool:
    """Do the two changes say what their own amounts give: each end of what was guided against the revenue
    `against`. That revenue is a rounded amount, so the question is whether one revenue that is written that
    way gives both changes, each to half of the last digit it is written with. A single figure has one change."""
    return _moves_span(moves, low, high, against, unit_he) is not None


def _moves_span(moves: Any, low: str, high: str | None, against: str | None, unit_he: str) -> tuple[float, float] | None:
    """The revenues, in dollars, that are written as `against` and give both changes; None when there is none."""
    if not isinstance(moves, dict) or against is None or not _amount_value(against) > 0 or len(against) > MAX_SHOWN_AMOUNT_CHARS:
        return None
    least, most = _shown_span(against, unit_he)
    scale = 1e9 if unit_he == GUIDANCE_UNITS_HE[1] else 1e6
    if least <= 0 or (high is None and moves.get("low") != moves.get("top")):
        return None
    for end, name in ((low, "low"), (high or low, "top")):
        move = moves.get(name)
        if not isinstance(move, dict) or move.get("direction") not in _DIRECTIONS or not isinstance(move.get("change"), str):
            return None
        size, flat = _amount_value(move["change"].rstrip("%")), move["direction"] == "flat"
        if flat != (size == 0):
            return None
        said = size * {"up": 1, "down": -1, "flat": 0}[move["direction"]]
        half = 0.005 if flat else 0.5 * 10 ** -len(move["change"].rstrip("%").split(".")[1])
        amount = _amount_value(end) * scale
        # the revenues that give this change: the more the revenue, the smaller the change
        least = max(least, amount / (1 + (said + half) / 100) * (1 - 1e-12))
        if said - half > -100:
            most = min(most, amount / (1 + (said - half) / 100) * (1 + 1e-12))
        if least > most:
            return None
    return least, most


def _next_moves(view: dict[str, Any]) -> dict[str, Any] | None:
    """The rise or fall the guidance for the next quarter stands for, as the card writes it in brackets beside
    the amounts: the two ends of a range, or the one change of a single figure, against the reported quarter.
    None when the amounts on the page do not give it, or when an end is written as the revenue itself and is
    said to have moved: the reader would see a change between two equal amounts."""
    if view.get("high") is not None:
        ends = view.get("range") or {}
        moves = {"low": ends.get("low"), "top": ends.get("top")}
    else:
        moves = {"low": view.get("change"), "top": view.get("change")}
    revenue = (view.get("reported") or {}).get("revenue")
    if not _moves_fit(moves, view["low"], view.get("high"), revenue, view["unit_he"]):
        return None
    for end, name in ((view["low"], "low"), (view.get("high") or view["low"], "top")):
        if _amount_value(end) == _amount_value(revenue) and moves[name]["direction"] != "flat":
            return None
    return moves


def _shown_span(shown: str, unit_he: str) -> tuple[float, float]:
    """The dollars an amount on the page may stand for: it was rounded to the digits it is written with."""
    billions = unit_he == GUIDANCE_UNITS_HE[1]
    scale = 1e9 if billions else 1e6
    # a figure from the filings is written with at least 2 decimals in billions and 1 in millions, and closing zeros are dropped
    half = 0.5 * 10 ** -max(len(shown.split(".")[1]) if "." in shown else 0, 2 if billions else 1)
    return (_amount_value(shown) - half) * scale, (_amount_value(shown) + half) * scale


def _clean_before(block: Any, revenue: str, unit_he: str, current_date: str | None) -> dict[str, Any] | None:
    """The same block read back from a saved analysis: kept only while its own amounts and the stored
    revenue of the reported quarter can still say what it says. The stored revenue is a rounded amount,
    so the question is whether any revenue that is written that way ends where the block says it ended."""
    if not isinstance(block, dict):
        return None

    def amount(value: Any) -> str | None:
        shown = _shown(value, _SHOWN_AMOUNT)
        return shown if shown and len(shown) <= MAX_SHOWN_AMOUNT_CHARS and _amount_value(shown) > 0 else None

    low, high, unit = amount(block.get("low")), amount(block.get("high")), block.get("unit_he")
    place, by = _one_of(block.get("place"), BEFORE_PLACES), _shown(block.get("by"), _SHOWN_BY)
    if low is None or unit not in GUIDANCE_UNITS_HE or place is None or (block.get("high") is not None and high is None):
        return None
    if (high is not None and not _amount_value(low) < _amount_value(high)) or place not in (_RANGE_PLACES if high else _FIGURE_PLACES):
        return None
    if (place in _MEASURED_PLACES) != (by is not None) or (by is None and block.get("by") is not None):
        return None
    scale = 1e9 if unit == GUIDANCE_UNITS_HE[1] else 1e6
    bottom, top = _amount_value(low) * scale, _amount_value(high or low) * scale
    least, most = _shown_span(revenue, unit_he)
    edge = BY_HALF_STEP / 100                             # under this share of an end the distance is not written
    if place in _MEASURED_PLACES:
        said = _amount_value(by.rstrip("%"))
        nearest, farthest = sorted(((least / top - 1) * 100, (most / top - 1) * 100) if place == "above"
                                   else ((1 - most / bottom) * 100, (1 - least / bottom) * 100))
        agrees = said > 0 and nearest <= said + BY_HALF_STEP + 1e-9 and farthest >= said - BY_HALF_STEP - 1e-9
    elif place == "inside":
        agrees = high is not None and least <= top and most >= bottom
    elif place == "top":
        agrees = high is not None and most > top and least < top * (1 + edge)
    elif place == "bottom":
        agrees = high is not None and least < bottom and most > bottom * (1 - edge)
    else:
        agrees = high is None and least <= bottom * (1 + edge) and most >= bottom * (1 - edge)
    stored = block.get("source") if isinstance(block.get("source"), dict) else {}
    filed, url = _real_date(_shown(stored.get("date"), _SHOWN_DATE)), _guidance_source_url(stored.get("url"))
    if not agrees or filed is None or url is None:
        return None
    if current_date and datetime.strptime(filed, "%d.%m.%Y") >= datetime.strptime(current_date, "%d.%m.%Y"):
        return None                                      # said after the announcement it is set against: not the quarter before
    kept = {"low": low, "high": high, "unit_he": unit, "floor": block.get("floor") is True and high is None,
            "place": place, "by": by, "then": None, "moves": None, "source": {"date": filed, "url": url}}
    # the changes are kept only while the stored amounts give them; without them the block says the rest
    then, ends = amount(block.get("then")), block.get("moves") if isinstance(block.get("moves"), dict) else {}
    moves = {"low": _clean_guidance_move(ends.get("low")), "top": _clean_guidance_move(ends.get("top")), "actual": None}
    span = _moves_span(moves, low, high, then, unit) if then is not None else None
    if span is not None:
        kept |= {"then": then, "moves": moves}
        actual = _clean_guidance_move(ends.get("actual"))
        if _actual_fits(actual, moves, place, revenue, unit_he, span):
            moves["actual"] = actual
    return kept


ANNUAL_BESIDE = frozenset({"found", "none", "unclear", "unchecked"})      # the announcement was read: the year may stand beside it
# an amount exactly as the page writes one: no zeros before it, none after its last decimal
_SHOWN_GUIDANCE_AMOUNT = re.compile(r"(0|[1-9][0-9]{0,2}(,[0-9]{3})*)(\.[0-9]{0,2}[1-9])?")


def _shown_decimals(shown: str) -> int:
    return len(shown.partition(".")[2])


def _annual_agrees(view: dict[str, Any]) -> bool:
    """Is the change the block shows one that its own shown amounts give: the middle of the guidance (or the
    single figure) against the year before. The year before is a rounded amount, so the question is whether a
    revenue that is written that way gives the change, to half of the last digit each is written with. A block
    that would say something else is not shown, live or saved."""
    centre, previous = _amount_value(view["middle"] or view["low"]), _amount_value(view["previous"]["revenue"])
    move = view["change"]
    if not centre or not previous or move.get("direction") not in _DIRECTIONS or not isinstance(move.get("change"), str):
        return False
    written = move["change"].rstrip("%")
    size = _amount_value(written)
    if size is None or (size == 0) != (move["direction"] == "flat"):
        return False
    if _shown_decimals(written) == 2 and size > 0.05:
        return False                                         # two decimals are written only for a change too small for one
    signed = size * {"up": 1, "down": -1, "flat": 0}[move["direction"]]
    # the filings' figure is written as finely as the guidance beside it, and no more coarsely than the unit's own rounding
    places = max(2 if view["unit_he"] == GUIDANCE_UNITS_HE[1] else 1, _shown_decimals(view["low"]), _shown_decimals(view["high"] or ""),
                 _shown_decimals(view["previous"]["revenue"]))
    half, middle_half = 0.5 * 10 ** -places, 0.5 * 10 ** -MAX_WRITTEN_DECIMALS if view["middle"] else 0.0
    if previous - half <= 0:
        return False
    least = ((centre - middle_half) / (previous + half) - 1) * 100
    most = ((centre + middle_half) / (previous - half) - 1) * 100
    slack = 0.5 * 10 ** -_shown_decimals(written) + 1e-9
    return least - slack <= signed <= most + slack


def _shortly_before(ended: str | None, announced: str | None) -> bool:
    """Did the year before end before the day of the announcement, and not long before it (both as the page shows days)?"""
    day, then = _shown_day(announced or ""), _shown_day(ended or "")
    return day is not None and then is not None and 0 < (day - then).days <= MAX_YEAR_BEFORE_DAYS


def _annual_view(annual: Any, announced: str | None) -> dict[str, Any] | None:
    """View model of the guidance for the full year; `annual` is `guidance.annual_guidance()` output or None,
    `announced` the day of the announcement as the block shows it."""
    if not isinstance(annual, dict):
        return None
    low, high, middle, change = annual.get("low"), annual.get("high"), annual.get("middle"), annual.get("change_pct")
    previous = annual.get("previous") if isinstance(annual.get("previous"), dict) else {}
    ended = format_date(previous.get("end")) or None
    if not all(_finite(v) and v > 0 for v in (low, high, middle, previous.get("revenue"))) or not _finite(change) or high < low or not ended:
        return None
    if not _shortly_before(ended, announced):
        return None                                          # the same bound a saved block is read back with
    unit, is_range = _guidance_unit([low, high, middle]), high > low
    places = [_written_decimals(value, unit) for value in (low, high, middle)]
    if None in places[:2]:
        return None                                          # an amount the page cannot write exactly is not shown
    beside = max(2 if unit == 1 else 1, places[0], places[1])
    view = {
        "low": _guidance_amount(low, unit, places[0]), "high": _guidance_amount(high, unit, places[1]) if is_range else None,
        "middle": _guidance_amount(middle, unit, places[2] if places[2] is not None else MAX_WRITTEN_DECIMALS) if is_range else None,
        "unit_he": GUIDANCE_UNITS_HE[unit], "floor": annual.get("floor") is True and not is_range,
        "previous": {"revenue": _guidance_amount(previous["revenue"], unit, beside), "end": ended},
        "change": _move(change / 100), "quote": _guidance_quote(annual.get("quote")),
        "url": _guidance_source_url(annual.get("exhibit_url")),
    }
    def reads_the_same() -> bool:
        # "4 billion against 4 billion, a fall of 0.1%": the change is shown, and the two amounts read alike
        written = _amount_value(view["previous"]["revenue"])
        if view["change"]["direction"] != "flat" and _amount_value(view["middle"] or view["low"]) == written:
            return True
        # the low end of a range is under the year before, and rounding the year before hides it
        return is_range and low < previous["revenue"] and not _amount_value(view["low"]) < written

    while beside < MAX_WRITTEN_DECIMALS and reads_the_same():
        # the year before is written finely enough to show what the guidance does against it
        beside += 1
        view["previous"]["revenue"] = _guidance_amount(previous["revenue"], unit, beside)
    return view if _annual_agrees(view) else None


MAX_YEAR_BEFORE_DAYS = 500           # from the end of the year before to an announcement of the third quarter after it, and more


def _clean_annual(block: Any, announced: str | None = None) -> dict[str, Any] | None:
    """The guidance for the full year read back from a saved analysis, in the shape the template expects, or None.
    `announced` is the day of the announcement as the block shows it: the year before ended before that day."""
    if not isinstance(block, dict):
        return None

    def amount(value: Any) -> str | None:
        shown = _shown(value, _SHOWN_GUIDANCE_AMOUNT)
        return shown if shown and len(shown) <= MAX_SHOWN_AMOUNT_CHARS and _amount_value(shown) > 0 else None

    low, high, middle, unit = amount(block.get("low")), amount(block.get("high")), amount(block.get("middle")), block.get("unit_he")
    previous = block.get("previous") if isinstance(block.get("previous"), dict) else {}
    revenue, ended = amount(previous.get("revenue")), _real_date(_shown(previous.get("end"), _SHOWN_DATE))
    change = _clean_guidance_move(block.get("change"))
    if low is None or unit not in GUIDANCE_UNITS_HE or (high is None) != (middle is None) or revenue is None or ended is None or change is None:
        return None
    if not _shortly_before(ended, announced):
        return None                                          # a year "before" that ended after the announcement, or long before it
    if high is not None and (not _amount_value(low) < _amount_value(high)
                             or abs(_amount_value(middle) - (_amount_value(low) + _amount_value(high)) / 2) > 0.00051):
        return None                                          # a middle that is not the middle of its own range
    view = {"low": low, "high": high, "middle": middle, "unit_he": unit, "floor": block.get("floor") is True and high is None,
            "previous": {"revenue": revenue, "end": ended}, "change": change, "quote": _guidance_quote(block.get("quote")),
            "url": _guidance_source_url(block.get("url"))}
    return view if _annual_agrees(view) else None


def _beside_the_quarter(view: dict[str, Any]) -> None:
    """The year beside the quarter as the block ends up showing it: one line that gave both is quoted once,
    and one document that gave both is linked once. A year that stands alone is the source of the block."""
    annual = view.get("annual")
    if not annual:
        return
    if view["status"] == "found":
        if annual["quote"] == view["source"]["quote"]:
            annual["quote"] = None
    elif annual["url"]:
        view["source"]["url"], annual["url"] = annual["url"], None
    if annual["url"] == view["source"]["url"]:
        annual["url"] = None


def build_guidance_view(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """View model of the "guidance for the next quarter" block; `result` is `guidance.build_guidance()` output or None."""
    if not result or _one_of(result.get("status"), GUIDANCE_STATUSES) is None:
        return None
    filing = result.get("filing") or {}
    view: dict[str, Any] = {"status": result["status"], "source": {
        "date": format_date(filing.get("filing_date")) or None,
        "url": _guidance_source_url(result.get("exhibit_url")) or _guidance_source_url(filing.get("url")),
        "quote": _guidance_quote(result.get("quote")),
    }}
    if result["status"] in ANNUAL_BESIDE and view["source"]["date"]:
        view["annual"] = _annual_view(result.get("annual"), view["source"]["date"])
    view = _quarter_view(view, result)
    if view is not None:
        _beside_the_quarter(view)
    return view


def _quarter_view(view: dict[str, Any], result: dict[str, Any]) -> dict[str, Any] | None:
    """`view` with what the block shows of the guidance for the next quarter; None when the result is not whole."""
    if result["status"] != "found":
        return view
    low, high, middle = result["low"], result["high"], result["middle"]
    if not all(_finite(v) and v > 0 for v in (low, high, middle)):
        return None
    amounts = [low, high, middle]
    unit = _guidance_unit(amounts)
    is_range = high > low
    reported, year_ago = result.get("reported"), result.get("year_ago")
    change = result.get("change_pct")
    places = [_written_decimals(value, unit) for value in amounts]
    if None in places[:2]:
        return view | {"status": "unclear"}                  # an amount the page cannot write exactly is not shown
    if not reported or not _finite(reported.get("revenue")) or reported["revenue"] <= 0 or not _finite(change):
        return view | {"status": "unchecked"}                # nothing to check the figure against
    # the figures from the filings are written no more coarsely than the guidance they stand beside
    beside = max(2 if unit == 1 else 1, places[0], places[1])
    view.update({
        "low": _guidance_amount(low, unit, places[0]), "high": _guidance_amount(high, unit, places[1]) if is_range else None,
        "middle": _guidance_amount(middle, unit, places[2] if places[2] is not None else MAX_WRITTEN_DECIMALS) if is_range else None,
        "unit_he": GUIDANCE_UNITS_HE[unit],
        "floor": result.get("floor") is True and not is_range, "year_ago": None,
        "reported": {"revenue": _guidance_amount(reported["revenue"], unit, beside), "end": format_date(reported.get("end")) or None},
        "change": _move(change / 100),
    })
    # the emphasis is a statement about a fall: without one on the page it is never shown
    view["flag"] = result.get("breaks_growth") is True and view["change"]["direction"] == "down" and not view["floor"]
    # the two ends of a range against the reported quarter, and the range that has that quarter inside it
    low_pct, top_pct = result.get("low_pct"), result.get("top_pct")
    view["range"] = ({"low": _move(low_pct / 100), "top": _move(top_pct / 100)}
                     if is_range and _finite(low_pct) and _finite(top_pct) else None)
    view["near"] = (result.get("near_reported") is True and view["range"] is not None and not view["flag"]
                    and not view["floor"] and _around(view["change"], view["range"]))
    finer = beside
    while (view["near"] and finer < MAX_WRITTEN_DECIMALS
           and not _amount_value(view["middle"]) < _amount_value(view["reported"]["revenue"]) < _amount_value(view["high"])):
        # the block says the quarter is above the middle and under the top: it is written finely enough to show it
        finer += 1
        view["reported"]["revenue"] = _guidance_amount(reported["revenue"], unit, finer)
    if year_ago and _finite(year_ago.get("revenue")) and _finite(year_ago.get("change_pct")):
        view["year_ago"] = {"revenue": _guidance_amount(year_ago["revenue"], unit, beside), "end": format_date(year_ago.get("end")) or None,
                            **_move(year_ago["change_pct"] / 100)}
        # the second emphasis: no fall from the reported quarter, and under double-digit growth over a year earlier
        view["year_ago"]["flag"] = (result.get("slows_growth") is True and not view["flag"] and not view["floor"]
                                    and view["change"]["direction"] != "down"
                                    and round(year_ago["change_pct"], 1) < DOUBLE_DIGIT_GROWTH_PCT)
    view["moves"] = _next_moves(view)
    while view["moves"] is None and finer < MAX_WRITTEN_DECIMALS:
        # "5 billion (a fall of 0.1%) against 5 billion": the quarter is written finely enough to show the change
        finer += 1
        written = _guidance_amount(reported["revenue"], unit, finer)
        if _next_moves(view | {"reported": view["reported"] | {"revenue": written}}) is None:
            continue
        view["reported"]["revenue"] = written
        view["moves"] = _next_moves(view)
    view["before"] = _before_view(result.get("before"), view["reported"]["revenue"], view["unit_he"])
    return view


_ONE_DECIMAL_MOVE = re.compile(r"[0-9]{1,3}(,[0-9]{3})*\.[0-9]%")


def _around(change: dict[str, Any], ends: dict[str, Any]) -> bool:
    """The middle and the bottom of the range are under the reported quarter and the top is above it, each by a
    change the page writes with one decimal (a smaller one is written with two, and counts as no change)."""
    moves = (change, ends.get("low"), ends.get("top"))
    if not all(isinstance(m, dict) and isinstance(m.get("change"), str) and _ONE_DECIMAL_MOVE.fullmatch(m["change"])
               for m in moves):
        return False
    return (change.get("direction"), ends["low"].get("direction"), ends["top"].get("direction")) == ("down", "down", "up")


_SHOWN_AMOUNT = re.compile(r"[0-9]{1,3}(,[0-9]{3})*(\.[0-9]{1,3})?")


def _clean_guidance_move(block: Any) -> dict[str, Any] | None:
    if not isinstance(block, dict):
        return None
    change, direction = _shown(block.get("change"), _SHOWN_MOVE), _one_of(block.get("direction"), _DIRECTIONS)
    if change is None or direction is None:
        return None
    return {"change": change, "direction": direction, "arrow": _ARROWS[direction]}


def clean_guidance_view(block: Any) -> dict[str, Any] | None:
    """A block read back from a saved analysis, in the exact shape the template expects, or None."""
    if not isinstance(block, dict) or _one_of(block.get("status"), GUIDANCE_STATUSES) is None:
        return None
    stored = block.get("source") if isinstance(block.get("source"), dict) else {}
    view: dict[str, Any] = {"status": block["status"], "source": {
        "date": _real_date(_shown(stored.get("date"), _SHOWN_DATE)), "url": _guidance_source_url(stored.get("url")),
        "quote": _guidance_quote(stored.get("quote")),
    }}
    if block["status"] in ANNUAL_BESIDE and view["source"]["date"]:
        view["annual"] = _clean_annual(block.get("annual"), view["source"]["date"])
    view = _clean_quarter(view, block)
    if view is not None and view.get("annual"):
        if view["status"] == "found" and view["annual"]["quote"] == view["source"]["quote"]:
            view["annual"]["quote"] = None
        if view["annual"]["url"] == view["source"]["url"]:
            view["annual"]["url"] = None
    return view


def _clean_quarter(view: dict[str, Any], block: dict[str, Any]) -> dict[str, Any] | None:
    """`view` with the stored guidance for the next quarter, field by field; None when the stored block is not whole."""
    if block["status"] != "found":
        return view
    def amount(value: Any) -> str | None:
        shown = _shown(value, _SHOWN_AMOUNT)
        return shown if shown and len(shown) <= MAX_SHOWN_AMOUNT_CHARS and _amount_value(shown) > 0 else None

    low, unit = amount(block.get("low")), block.get("unit_he")
    high, middle = amount(block.get("high")), amount(block.get("middle"))
    if low is None or unit not in GUIDANCE_UNITS_HE or (high is None) != (middle is None):
        return None
    if high is not None and (not _amount_value(low) < _amount_value(high)
                             or abs(_amount_value(middle) - (_amount_value(low) + _amount_value(high)) / 2) > 0.00051):
        return None                                          # a middle that is not the middle of its own range
    found = {"low": low, "high": high, "middle": middle, "unit_he": unit,
             "floor": block.get("floor") is True and high is None, "year_ago": None}
    reported = block.get("reported") if isinstance(block.get("reported"), dict) else {}
    centre = _amount_value(middle or low)

    def agrees(move: dict[str, Any] | None, against: str | None, amount_shown: str | None = None) -> bool:
        """The stored change is the one the stored amounts give: a block edited by hand says nothing else."""
        if move is None or against is None:
            return False
        signed = _amount_value(move["change"].rstrip("%")) * {"up": 1, "down": -1, "flat": 0}[move["direction"]]
        of = centre if amount_shown is None else _amount_value(amount_shown)
        return abs((of / _amount_value(against) - 1) * 100 - signed) <= SHOWN_CHANGE_SLACK

    revenue, change = amount(reported.get("revenue")), _clean_guidance_move(block.get("change"))
    if not agrees(change, revenue):
        return view | {"status": "unchecked"}                # a figure without the quarter it is checked against is not shown
    view.update(found)
    view["reported"] = {"revenue": revenue, "end": _real_date(_shown(reported.get("end"), _SHOWN_DATE))}
    view["change"] = change
    # the emphasis is a statement about a fall, and `agrees` has checked the stored fall against the stored amounts
    view["flag"] = block.get("flag") is True and change["direction"] == "down" and not view["floor"]
    # the ends of the range are kept only while the stored amounts give them, and the top is really above the quarter
    ends = block.get("range") if isinstance(block.get("range"), dict) else {}
    low_move, top_move = _clean_guidance_move(ends.get("low")), _clean_guidance_move(ends.get("top"))
    kept = high is not None and agrees(low_move, revenue, low) and agrees(top_move, revenue, high)
    view["range"] = {"low": low_move, "top": top_move} if kept else None
    # the amounts are compared as they are written, and a quarter just under the top can be written as the top itself
    view["near"] = (block.get("near") is True and kept and not view["flag"] and not view["floor"]
                    and _around(change, view["range"])
                    and _amount_value(high) >= _amount_value(revenue) >= _amount_value(middle) > _amount_value(low))
    year_ago = block.get("year_ago") if isinstance(block.get("year_ago"), dict) else {}
    year_ago_revenue, year_ago_move = amount(year_ago.get("revenue")), _clean_guidance_move(year_ago)
    if agrees(year_ago_move, year_ago_revenue):
        view["year_ago"] = {"revenue": year_ago_revenue, "end": _real_date(_shown(year_ago.get("end"), _SHOWN_DATE)), **year_ago_move}
        # the second emphasis is restored only when the stored figures still say what it says
        shown = _amount_value(year_ago_move["change"].rstrip("%")) * {"up": 1, "down": -1, "flat": 0}[year_ago_move["direction"]]
        view["year_ago"]["flag"] = (year_ago.get("flag") is True and not view["flag"] and not view["floor"]
                                    and change["direction"] != "down" and shown < DOUBLE_DIGIT_GROWTH_PCT)
    view["moves"] = _next_moves(view)                        # never read from storage: the stored amounts give it or it is not written
    view["before"] = _clean_before(block.get("before"), revenue, unit, view["source"]["date"])
    return view
