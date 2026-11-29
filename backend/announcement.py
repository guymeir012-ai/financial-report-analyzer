"""Results announced after the latest filed report.

A company announces its quarter in an 8-K (item 2.02) and files the full report (10-Q or 10-K)
later, sometimes weeks later. Until then every computed number on the page still comes from the
previous report. This module finds that gap and says so: the announcement itself (an official
SEC document, linked as the source) and the few new-quarter numbers a provider already carries.

Nothing here replaces a computed number: the provider figures are shown as the provider's,
with their date, next to the statement that the rest of the page rests on the last filed report.
"""
import logging
from datetime import date, timedelta
from typing import Any

from backend.prices import PriceError

log = logging.getLogger(__name__)

PROVIDER = "Finnhub"
CALENDAR_MARGIN_DAYS = 3


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def pending_announcement(loaded: dict[str, Any]) -> Any | None:
    """The newest results announcement filed after the newest periodic report on EDGAR, or None.

    Compared with the newest 10-Q / 10-K of any kind (with or without structured data), so the
    statement "the full report has not been filed yet" is true whenever this returns a filing.
    """
    periodic = loaded.get("periodic") or []
    announcements = loaded.get("announcements") or []
    if not periodic or not announcements:
        return None
    last_report_filed = _day(periodic[0].filing_date)
    newest = announcements[0]
    filed = _day(newest.filing_date)
    if last_report_filed is None or filed is None or filed <= last_report_filed:
        return None
    return newest


def _new_quarter_numbers(cross_check: dict[str, Any] | None, report_date: date | None) -> dict[str, Any] | None:
    """The provider's numbers, only when its newest quarter really is after the report the page uses."""
    quarter = (cross_check or {}).get("latest_quarter") or {}
    period = _day(quarter.get("period"))
    if period is None or report_date is None or period <= report_date:
        return None
    return {
        "provider": cross_check.get("provider") or PROVIDER, "period": period.isoformat(),
        "eps_quarter": quarter.get("eps"), "eps_ttm": cross_check.get("eps_ttm"),
        "pe_ttm": cross_check.get("pe_ttm"), "revenue": None, "as_of": cross_check.get("as_of"),
    }


def _announced_revenue(finnhub: Any, ticker: str, announced: date) -> float | None:
    """Revenue of the announced quarter from the provider's earnings calendar, or None."""
    start = (announced - timedelta(days=CALENDAR_MARGIN_DAYS)).isoformat()
    end = (announced + timedelta(days=CALENDAR_MARGIN_DAYS)).isoformat()
    try:
        answer = finnhub.earnings_calendar(ticker, start, end)
    except PriceError as exc:
        log.warning("%s earnings calendar unavailable (status=%s)", PROVIDER, exc.status)
        return None
    entries = answer.get("entries") if isinstance(answer, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        revenue = entry.get("revenue") if isinstance(entry, dict) else None
        if isinstance(revenue, (int, float)) and not isinstance(revenue, bool) and revenue > 0:
            return float(revenue)
    return None


def build_announcement(loaded: dict[str, Any], filing: dict[str, Any], valuation: dict[str, Any] | None,
                       finnhub: Any) -> dict[str, Any] | None:
    """What to say about results announced after the last filed report; None when there is nothing to say.

    `filing` is the report the page is computed from; `valuation` is `build_valuation()` output or None.
    """
    announcement = pending_announcement(loaded)
    if announcement is None:
        return None
    report_date = _day(filing.get("report_date"))
    cross_check = ((valuation or {}).get("current") or {}).get("cross_check")
    numbers = _new_quarter_numbers(cross_check, report_date)
    if numbers is not None and finnhub is not None:
        numbers["revenue"] = _announced_revenue(finnhub, loaded["ticker"], date.fromisoformat(announcement.filing_date))
    return {
        "filing": announcement.to_dict(),
        "based_on": {"form": filing.get("form", ""), "report_date": filing.get("report_date", "")},
        "numbers": numbers,
    }
