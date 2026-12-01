"""The regression corpus of results announcements: 182 quarters of 46 companies, recorded.

For past quarters both documents exist: the announcement (8-K, item 2.02) and the full report with
official XBRL figures. Each quarter is replayed exactly as the product would have seen it on the day
it was announced (only the reports filed before it), and every number that passes the gates is
compared with the official figure of the full report that came later. The bar is 0 wrong numbers.

One file per company in tests/fixtures/announcements/: the announcements' tables (reduced HTML that
the reader parses to exactly the same tables as the original), the company's reports, and the few
XBRL facts involved. Rebuilt from SEC by scripts/build_announcement_corpus.py.
"""
import gzip
import json
from datetime import date
from pathlib import Path
from typing import Any

from backend import niv_method as niv
from backend.announced_quarter import DATE_SLACK_DAYS, DERIVED_UNITS, EXACT_UNITS, check_gates, official_figures
from backend.announcement_reader import Refusal, read_announcement
from backend.filings import Filing

CORPUS_DIR = Path(__file__).parent / "fixtures" / "announcements"
EXPECTED_PATH = CORPUS_DIR / "expected.json"


def load_companies() -> list[dict[str, Any]]:
    return [json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
            for path in sorted(CORPUS_DIR.glob("*.json.gz"))]


def evaluate(company: dict[str, Any], quarter: dict[str, Any]) -> dict[str, Any]:
    """Replay one announcement. Returns the outcome and, per number that was read, how it compares
    with the official figure: "exact", "wrong", or "no official figure"."""
    facts = company["facts"]
    periodic = [Filing(**x) for x in company["periodic"]]
    report = next(x for x in periodic if x.accession == quarter["report_accession"])
    filed_before = [x for x in periodic if x.report_date < report.report_date]
    announced = date.fromisoformat(quarter["announced"])
    reasons: list[str] = []
    for exhibit in quarter["exhibits"]:
        reading = read_announcement(exhibit["html"])
        if isinstance(reading, Refusal):
            reasons.append(reading.reason)
            continue
        verdict = check_gates(reading, official_figures(facts, filed_before, reading), announced, None)
        if not verdict.passed:
            reasons.append(f"gate: {verdict.failed}")
            continue
        pair = niv.filing_periods(facts, report)["quarter"]
        truth = pair[1] if pair else None
        tolerance = reading.scale * (DERIVED_UNITS if report.form == "10-K" else EXACT_UNITS)
        same_period = abs((reading.quarter_end - date.fromisoformat(report.report_date)).days) <= DATE_SLACK_DAYS
        numbers = {}
        for key in verdict.lines:
            official = getattr(truth, key) if truth else None
            if official is None:
                numbers[key] = "no official figure"
            elif same_period and abs(reading.current[key] - official) <= tolerance:
                numbers[key] = "exact"
            else:
                numbers[key] = "wrong"
        return {"outcome": "read", "exhibit": exhibit["type"], "quarter_end": reading.quarter_end.isoformat(),
                "values": {key: reading.current[key] for key in verdict.lines}, "numbers": numbers,
                "gates": list(verdict.applied)}
    return {"outcome": "refused", "reason": reasons[0] if reasons else "the announcement has no exhibit"}


def evaluate_all(companies: list[dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """{"TICKER report-date": outcome} for every quarter of the corpus."""
    results = {}
    for company in companies if companies is not None else load_companies():
        for quarter in company["quarters"]:
            results[f"{company['ticker']} {quarter['report_date']}"] = evaluate(company, quarter)
    return results


def totals(results: dict[str, dict[str, Any]]) -> dict[str, int]:
    count = {"quarters": len(results), "read": 0, "refused": 0, "numbers": 0, "exact": 0, "wrong": 0,
             "no official figure": 0}
    for result in results.values():
        count[result["outcome"]] += 1
        for verdict in (result.get("numbers") or {}).values():
            count["numbers"] += 1
            count[verdict] += 1
    return count
