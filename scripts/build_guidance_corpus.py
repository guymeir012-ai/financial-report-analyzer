"""Rebuild the regression corpus of revenue guidance from SEC (see tests/guidance_corpus.py).

    .venv/bin/python scripts/build_guidance_corpus.py            # rebuild the files, check, print totals
    .venv/bin/python scripts/build_guidance_corpus.py --accept   # also record the outcomes as expected

The announcements are fixed in tests/fixtures/guidance/quarters.json, each with the figure a person
read out of it (or null). They are public SEC documents; only what the reader looks at is kept: the
opening lines, and the lines around every row or sentence about revenue. Companies marked "page"
are also recorded as the summary page sees them (filings and the few XBRL facts involved), so the
whole path can be replayed: which announcement, which quarter, the comparison and the emphasis.
"""
import gzip
import html
import json
import sys
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from backend import filings as f  # noqa: E402
from backend import guidance_reader as reader  # noqa: E402
from backend import niv_method as niv  # noqa: E402
from backend.config import get_sec_cache_dir, get_sec_user_agent  # noqa: E402
from backend.ratios import load_company  # noqa: E402
from backend.sec_client import SecClient, SecError  # noqa: E402
from tests import guidance_corpus as corpus  # noqa: E402

FACT_TAGS = sorted({tag for _, tags in niv.PICKED_LINES for tag in tags} | set(f.REVENUE_TAGS) | set(f.NET_INCOME_TAGS))
HISTORY_DAYS = 800          # facts and filings older than this before the report on the page are not needed
LOOKED_BACK = 20            # the reader never looks further above a row or a sentence than this
LOOKED_AHEAD = reader.MAX_ROW_LINES + 1          # the cells of a row may stand on the lines under its label
PLACEHOLDER = "."


def reduce_document(document: str, filed: str | None = None) -> str:
    """The lines the reader can look at, each as a paragraph; every other line becomes a dot, so the
    distances between lines stay as they were. Checked against the original, not assumed."""
    lines = reader.lines_of(document)
    keep = set(range(min(len(lines), reader.OPENING_LINES)))
    for i, line in enumerate(lines):
        joined = f"{line} $" if i + 1 < len(lines) and lines[i + 1].startswith("$") else line   # a sentence that ends on the next line
        if (reader._ROW_LABEL.match(reader._cells(line)[0].lstrip(reader._BULLETS))
                or reader._SENTENCE_LABEL.search(joined.replace(" | ", " "))):
            keep.update(range(max(0, i - LOOKED_BACK), min(len(lines), i + LOOKED_AHEAD + 1)))
        elif i < reader.REPORTED_END_LINES and (reader._ENDED_ON.search(line) or reader._FOREIGN_NOTE.search(line)):
            keep.add(i)                              # where the announcement says when the reported period ended, or in which currency it counts
    reduced = "".join(f"<p>{html.escape(line, quote=False) if i in keep else PLACEHOLDER}</p>\n" for i, line in enumerate(lines))
    # read as the tests read it (the day of filing only) and as the page does (with the day the reported quarter ended)
    ends = sorted({f"{found.group(3)}-{reader._MONTHS[found.group(1).lower()]:02d}-{int(found.group(2)):02d}"
                   for line in lines[:reader.REPORTED_END_LINES] for mark in reader._ENDED_ON.finditer(line[:reader.MAX_LINE_CHARS])
                   for found in [reader._DATE.match(line, mark.end())]})
    for reported, period_end in [(quarter, None) for quarter in (None, 1, 2, 3, 4)] + [(None, end) for end in ends]:
        if reader.read_guidance(reduced, reported, period_end, filed) != reader.read_guidance(document, reported, period_end, filed):
            raise AssertionError("the reduced document does not read like the original")
        if reader.read_year_guidance(reduced, reported, period_end, filed) != reader.read_year_guidance(document, reported, period_end, filed):
            raise AssertionError("the reduced document does not read like the original for the full year")
    return reduced


def reduced_facts(facts: dict, oldest: str) -> dict:
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    kept = {}
    for tag in FACT_TAGS:
        rows = [{k: fact[k] for k in ("start", "end", "val", "accn", "form", "filed", "fp", "fy") if k in fact}
                for fact in ((gaap.get(tag) or {}).get("units") or {}).get("USD") or []
                if isinstance(fact, dict) and (fact.get("end") or "") >= oldest]
        if rows:
            kept[tag] = {"units": {"USD": rows}}
    return {"facts": {"us-gaap": kept}}


def as_seen(client: SecClient, quarter: dict) -> dict:
    """The company as the summary page sees it, today or on the day named in "asof"."""
    loaded = load_company(quarter["ticker"], client)
    asof = quarter.get("asof")
    periodic = [x for x in loaded["periodic"] if not asof or x.filing_date <= asof]
    announcements = [x for x in loaded["announcements"] if not asof or x.filing_date <= asof]
    available = f.filings_with_facts(loaded["facts_json"], periodic)
    if not available:
        raise AssertionError(f"{quarter['key']}: no report with structured data")
    report = available[0]
    oldest = (date.fromisoformat(report.report_date) - timedelta(days=HISTORY_DAYS)).isoformat()
    recent = lambda rows: [x.to_dict() for x in rows if x.filing_date >= oldest]  # noqa: E731
    kept = recent(periodic) + recent(announcements)
    return {"ticker": loaded["ticker"], "cik": loaded["cik"], "company": loaded["company"], "sic": loaded["sic"],
            "report_accession": report.accession, "periodic": recent(periodic), "announcements": recent(announcements),
            "accepted": {x["accession"]: loaded["accepted"][x["accession"]] for x in kept if x["accession"] in loaded["accepted"]},
            "facts": reduced_facts(loaded["facts_json"], oldest)}


def main() -> None:
    accept = "--accept" in sys.argv[1:]
    client = SecClient(get_sec_user_agent(), cache_dir=get_sec_cache_dir())
    quarters = json.loads(corpus.QUARTERS_PATH.read_text(encoding="utf-8"))
    announcements, companies = [], {}
    for quarter in quarters:
        exhibits = []
        for exhibit in client.results_exhibits(quarter["cik"], quarter["accession"]):
            try:
                document = client.filing_document(exhibit["url"])
            except SecError as exc:
                print(f"{quarter['key']}: {exhibit['type']} unavailable (status={exc.status})")
                continue
            exhibits.append({"type": exhibit["type"], "url": exhibit["url"], "html": reduce_document(document, quarter.get("filed"))})
        announcements.append({**{k: quarter[k] for k in ("key", "ticker", "cik", "set", "accession", "filed", "label")},
                              "exhibits": exhibits})
        if quarter.get("page"):
            companies[quarter["key"]] = as_seen(client, quarter)
    for path, payload in ((corpus.ANNOUNCEMENTS_PATH, announcements), (corpus.COMPANIES_PATH, companies)):
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        path.write_bytes(gzip.compress(raw, 9, mtime=0))
        print(f"{path.name}: {path.stat().st_size / 1024:.0f} KB")

    outcomes = corpus.outcomes()
    totals = corpus.totals(outcomes["read"])
    print("read:", json.dumps(totals), "| pages:", len(outcomes["pages"]))
    if totals["wrong_number"] or totals["false_find"]:
        raise SystemExit("the reader shows a wrong number: fix the reader, do not accept")
    if accept:
        corpus.EXPECTED_PATH.write_text(json.dumps(outcomes, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print("recorded as expected")
    elif corpus.EXPECTED_PATH.exists() and json.loads(corpus.EXPECTED_PATH.read_text(encoding="utf-8")) != outcomes:
        raise SystemExit("the outcomes differ from the recorded ones: review them, then run again with --accept")


if __name__ == "__main__":
    main()
