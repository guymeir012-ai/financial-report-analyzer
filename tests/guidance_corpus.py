"""The regression corpus of revenue guidance: real results announcements, each read by a person.

Seven sets of newest announcements (two the reader was built on, and five that it had never seen
when it was measured on them, one after the other) and five past quarters that the course teaches.
For every announcement a reader other than the code recorded the company's revenue guidance for
the next quarter, or that there is none. The code is replayed on each one and compared with that
figure. The bar is 0 wrong numbers and 0 figures found where there are none; a figure that is
there and was not found is counted, not forbidden. How each set came out when it was first read is
in spec.md.

Companies marked "page" are also replayed the way the summary page sees them, from the recorded
filings and XBRL facts: which announcement is read, which quarter it reports, the comparison with
the reported quarter and with the same quarter a year earlier, and the emphasis.

tests/fixtures/guidance/: quarters.json (the list and the hand labels), announcements.json.gz (the
lines of each exhibit that the reader looks at), companies.json.gz, expected.json (the recorded
outcomes). Rebuilt from SEC by scripts/build_guidance_corpus.py.

The same announcements also measure the reader of full-year guidance. year_labels.json holds, for the
announcements a person read for it, the company's revenue guidance for the fiscal year it is guiding
(the year of the reported quarter, the next one after a fourth quarter), or that there is none: every
announcement in which the reader found a figure or refused, and a sample of the rest. year_expected.json
pins the outcome of every announcement, read by a person or not. The bar is the same.

year_unseen.json.gz: 81 announcements of other companies, fetched after the reader of the year was written
and read by a person without the code: what the reader does on announcements it was not built on. Each
exhibit is reduced like the corpus, and holds its label. One wrong number was found there and fixed (CVS).
"""
import gzip
import json
from pathlib import Path
from typing import Any

from backend import guidance as g
from backend import niv_method as niv
from backend.filings import Filing
from backend.guidance_reader import Guidance, NOT_FOUND, read_guidance, read_year_guidance
from backend.sec_client import SecError

CORPUS_DIR = Path(__file__).parent / "fixtures" / "guidance"
QUARTERS_PATH = CORPUS_DIR / "quarters.json"
ANNOUNCEMENTS_PATH = CORPUS_DIR / "announcements.json.gz"
COMPANIES_PATH = CORPUS_DIR / "companies.json.gz"
EXPECTED_PATH = CORPUS_DIR / "expected.json"
YEAR_LABELS_PATH = CORPUS_DIR / "year_labels.json"
YEAR_EXPECTED_PATH = CORPUS_DIR / "year_expected.json"
YEAR_UNSEEN_PATH = CORPUS_DIR / "year_unseen.json.gz"
OUTCOMES = ("correct", "correct_none", "missed", "wrong_number", "false_find")
UNREAD = "unread"            # no person read this announcement for the year: its outcome is pinned, not judged


def _load(path: Path) -> Any:
    return json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))


def load_announcements() -> list[dict[str, Any]]:
    return _load(ANNOUNCEMENTS_PATH)


def load_companies() -> dict[str, dict[str, Any]]:
    return _load(COMPANIES_PATH)


def same_figure(got: tuple[float, float], label: list[float]) -> bool:
    """The figure read is the one the person recorded (to the dollar the announcement was written in)."""
    return all(abs(a - b) <= 0.0005 * b + 1 for a, b in zip(got, label))


def load_year_labels() -> dict[str, dict[str, Any]]:
    return {row["key"]: row for row in json.loads(YEAR_LABELS_PATH.read_text(encoding="utf-8"))}


def evaluate(announcement: dict[str, Any], read: Any = read_guidance, label: Any = ...) -> dict[str, Any]:
    """Replay the reader on every exhibit of one announcement, as `guidance.read_exhibits` puts them together."""
    readings = [read(exhibit["html"], filed=announcement.get("filed")) for exhibit in announcement["exhibits"]]
    found = [r for r in readings if isinstance(r, Guidance)]
    refused = sorted({r.reason for r in readings if not isinstance(r, Guidance) and r.reason != NOT_FOUND})
    figures = {(r.low, r.high) for r in found}
    got = next(iter(figures)) if len(figures) == 1 and not refused else None
    label = announcement["label"] if label is ... else label
    if label == UNREAD:
        outcome = UNREAD
    elif label is None:
        outcome = "correct_none" if got is None else "false_find"
    elif got is None:
        outcome = "missed"
    else:
        outcome = "correct" if same_figure(got, label) else "wrong_number"
    return {"outcome": outcome, "low": got[0] if got else None, "high": got[1] if got else None,
            "floor": bool(got) and any(r.floor for r in found), "refused": refused}


class RecordedSec:
    """The exhibits of the recorded announcements, served like `SecClient` serves them."""

    def __init__(self, announcements: list[dict[str, Any]]) -> None:
        self._exhibits = {a["accession"]: a["exhibits"] for a in announcements}
        self._documents = {e["url"]: e["html"] for a in announcements for e in a["exhibits"]}

    def results_exhibits(self, cik: int, accession: str) -> list[dict[str, str]]:
        if accession not in self._exhibits:
            raise SecError("not recorded", 404)
        return [{"type": e["type"], "url": e["url"]} for e in self._exhibits[accession]]

    def filing_document(self, url: str) -> str:
        if url not in self._documents:
            raise SecError("not recorded", 404)
        return self._documents[url]


def loaded_of(company: dict[str, Any]) -> dict[str, Any]:
    """The recorded company in the shape of `ratios.load_company()`."""
    return {"ticker": company["ticker"], "cik": company["cik"], "company": company["company"], "sic": company["sic"],
            "periodic": [Filing(**x) for x in company["periodic"]],
            "announcements": [Filing(**x) for x in company["announcements"]],
            "accepted": company["accepted"], "facts_json": company["facts"]}


def page_guidance(company: dict[str, Any], sec: RecordedSec) -> dict[str, Any] | None:
    """`build_guidance` for the report the page shows, without the price clients and without a new quarter."""
    loaded = loaded_of(company)
    report = next(x for x in loaded["periodic"] if x.accession == company["report_accession"])
    result = niv.report_analysis(niv.filing_periods(loaded["facts_json"], report))
    return g.build_guidance(loaded, report.to_dict(), sec, None, result, None)


def _tenth(value: Any) -> float | None:
    return round(value, 1) if isinstance(value, (int, float)) else None


def page_outcome(guidance: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the page would show, as plain values that can be recorded and compared."""
    if guidance is None:
        return None
    out: dict[str, Any] = {"status": guidance["status"], "announcement": (guidance.get("filing") or {}).get("accession"),
                           "reported_quarter": guidance.get("reported_quarter")}
    if guidance["status"] != g.FOUND:
        return out | {"reason": guidance.get("reason")}
    year_ago = guidance["year_ago"] or {}
    return out | {
        "low": guidance["low"], "high": guidance["high"], "floor": guidance["floor"],
        "reported_revenue": (guidance["reported"] or {}).get("revenue"), "change_pct": _tenth(guidance["change_pct"]),
        "top_pct": _tenth(guidance["top_pct"]), "low_pct": _tenth(guidance["low_pct"]),
        "growth_pct": _tenth(guidance["growth_pct"]), "near_reported": guidance["near_reported"],
        "year_ago_revenue": year_ago.get("revenue"), "year_ago_end": year_ago.get("end"),
        "year_ago_pct": _tenth(year_ago.get("change_pct")), "breaks_growth": guidance["breaks_growth"],
        "slows_growth": guidance["slows_growth"],
    }


def outcomes() -> dict[str, Any]:
    announcements = load_announcements()
    sec = RecordedSec(announcements)
    return {"read": {a["key"]: evaluate(a) for a in announcements},
            "pages": {key: page_outcome(page_guidance(company, sec)) for key, company in load_companies().items()}}


def year_outcomes() -> dict[str, dict[str, Any]]:
    """Every announcement read for its full-year guidance, against the person's figure where there is one."""
    labels = load_year_labels()
    return {a["key"]: evaluate(a, read_year_guidance, labels[a["key"]]["label"] if a["key"] in labels else UNREAD)
            for a in load_announcements()}


def year_unseen_outcomes() -> dict[str, dict[str, Any]]:
    """The announcements the reader of the year was not built on, each against the person's figure."""
    return {a["key"]: evaluate(a, read_year_guidance, a["label"]) for a in _load(YEAR_UNSEEN_PATH)}


def totals(read: dict[str, dict[str, Any]]) -> dict[str, int]:
    return {name: sum(1 for row in read.values() if row["outcome"] == name) for name in OUTCOMES}
