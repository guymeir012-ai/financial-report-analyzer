"""Rebuild the regression corpus of results announcements from SEC (see tests/corpus.py).

    .venv/bin/python scripts/build_announcement_corpus.py            # rebuild the files, check, print totals
    .venv/bin/python scripts/build_announcement_corpus.py --accept   # also record the outcomes as expected

The quarters are fixed in tests/fixtures/announcements/quarters.json; without that file they are
picked afresh (the four newest quarters of each company that have both an announcement and a full
report with structured data). The announcements are public SEC documents; only what the reader
looks at is kept: the tables and the text right before each one.
"""
import gzip
import html
import json
import sys
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from backend import niv_method as niv  # noqa: E402
from backend.announcement_reader import BEFORE_KEPT, read_announcement, tables_of  # noqa: E402
from backend.config import get_sec_cache_dir, get_sec_user_agent  # noqa: E402
from backend.filings import (  # noqa: E402
    filings_with_facts, find_company, list_periodic_filings, list_results_announcements,
)
from backend.sec_client import SecClient, SecError  # noqa: E402
from tests import corpus  # noqa: E402

SETS = {
    "first": "NVDA AAPL MSFT CLF JPM RIVN",
    "second": "AMD TSLA AMZN GOOGL META WMT KO XOM PFE BA NKE UBER CRM COST F DIS",
    "final": "ORCL ADBE NFLX INTC QCOM CSCO IBM PEP MCD SBUX HD LOW TGT CAT DE GE MMM UNH JNJ MRK CVX T VZ PLTR",
}
QUARTERS_PATH = corpus.CORPUS_DIR / "quarters.json"
QUARTERS_PER_COMPANY = 4
FACT_TAGS = sorted({tag for _, tags in niv.PICKED_LINES for tag in tags})
HISTORY_DAYS = 800      # facts and reports older than this before the oldest quarter are not needed


class _Reducer(HTMLParser):
    """Keeps the tables (cells, colspan, line breaks inside cells) and the text right before each table."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._depth = 0
        self._skip = 0
        self._run: list[str] = []

    def _flush(self) -> None:
        text = "".join(self._run)
        self._run = []
        kept = " ".join(text.split())[-(BEFORE_KEPT + 200):]
        if kept or text:
            self.out.append((" " if text[:1].isspace() else "") + html.escape(kept, quote=False)
                            + (" " if text[-1:].isspace() else ""))

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "table":
            self._flush()
            self._depth += 1
            self.out.append("<table>")
        elif tag == "tr" and self._depth:
            self.out.append("<tr>")
        elif tag in ("td", "th") and self._depth:
            span = next((value for name, value in attrs if name == "colspan"), None)
            self.out.append(f'<{tag} colspan="{html.escape(span)}">' if span else f"<{tag}>")
        elif tag in ("br", "p", "div"):
            self._break()

    def _break(self):
        if self._depth:
            self.out.append("<br>")
        else:
            self._run.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "table" and self._depth:
            self._depth -= 1
            self.out.append("</table>")
        elif tag in ("td", "th", "tr") and self._depth:
            self.out.append(f"</{tag}>")
        elif tag in ("br", "p", "div"):
            self._break()

    def handle_data(self, data):
        if self._skip:
            return
        if not self._depth:
            self._run.append(data)
            return
        kept = " ".join(data.split())
        self.out.append((" " if data[:1].isspace() else "") + html.escape(kept, quote=False)
                        + (" " if kept and data[-1:].isspace() else ""))


def reduce_document(document: str) -> str:
    """The same tables as the original, as the reader sees them; checked, not assumed."""
    reducer = _Reducer()
    reducer.feed(document)
    reducer.close()
    reducer._flush()
    reduced = "".join(reducer.out)
    if tables_of(reduced) != tables_of(document) or read_announcement(reduced) != read_announcement(document):
        raise AssertionError("the reduced document does not parse like the original")
    return reduced


def pick_quarters(client: SecClient) -> list[dict]:
    picked = []
    for name, tickers in SETS.items():
        for ticker in tickers.split():
            symbol, cik, _, submissions = find_company(client, ticker)
            facts = client.company_facts(cik)
            periodic = filings_with_facts(facts, list_periodic_filings(submissions, cik))
            announcements = list_results_announcements(submissions, cik)
            rows = []
            for report in periodic[:6]:
                # the announcement of a quarter: the newest one filed after its end and up to its full report
                match = next((a for a in announcements if report.report_date < a.filing_date <= report.filing_date), None)
                if match:
                    rows.append({"set": name, "ticker": symbol, "cik": cik, "form": report.form,
                                 "report_date": report.report_date, "report_accession": report.accession,
                                 "announced": match.filing_date, "announcement_accession": match.accession})
            picked.extend(rows[:QUARTERS_PER_COMPANY])
    return picked


def reduced_facts(facts: dict, oldest: str, newest_filed: str) -> dict:
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    kept = {}
    for tag in FACT_TAGS:
        rows = [{k: fact[k] for k in ("start", "end", "val", "accn", "form", "filed") if k in fact}
                for fact in ((gaap.get(tag) or {}).get("units") or {}).get("USD") or []
                if oldest <= (fact.get("end") or "") and (fact.get("filed") or "") <= newest_filed]
        if rows:
            kept[tag] = {"units": {"USD": rows}}
    return {"facts": {"us-gaap": kept}}


def build_company(client: SecClient, ticker: str, quarters: list[dict]) -> dict:
    _, cik, _, submissions = find_company(client, ticker)
    facts = client.company_facts(cik)
    periodic = list_periodic_filings(submissions, cik)
    reports = {x.accession: x for x in periodic}
    oldest = (date.fromisoformat(min(q["report_date"] for q in quarters)) - timedelta(days=HISTORY_DAYS)).isoformat()
    newest_filed = max(reports[q["report_accession"]].filing_date for q in quarters)
    out_quarters = []
    for q in quarters:
        try:
            exhibits = client.results_exhibits(cik, q["announcement_accession"])
        except SecError:
            exhibits = []
        out_quarters.append({**{k: q[k] for k in ("form", "report_date", "report_accession", "announced",
                                                   "announcement_accession")},
                             "exhibits": [{"type": e["type"], "url": e["url"],
                                           "html": reduce_document(client.filing_document(e["url"]))}
                                          for e in exhibits]})
    return {
        "ticker": ticker, "cik": cik, "set": quarters[0]["set"],
        "periodic": [x.to_dict() for x in periodic if oldest <= x.report_date and x.filing_date <= newest_filed],
        "facts": reduced_facts(facts, oldest, newest_filed), "quarters": out_quarters,
    }


def main() -> None:
    client = SecClient(get_sec_user_agent(), cache_dir=get_sec_cache_dir(), timeout=45)
    corpus.CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    if QUARTERS_PATH.exists():
        quarters = json.loads(QUARTERS_PATH.read_text(encoding="utf-8"))
    else:
        quarters = pick_quarters(client)
        QUARTERS_PATH.write_text(json.dumps(quarters, indent=1) + "\n", encoding="utf-8")
    by_ticker: dict[str, list[dict]] = {}
    for q in quarters:
        by_ticker.setdefault(q["ticker"], []).append(q)
    size = 0
    for ticker, rows in by_ticker.items():
        company = build_company(client, ticker, rows)
        packed = gzip.compress(json.dumps(company, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), mtime=0)
        (corpus.CORPUS_DIR / f"{ticker}.json.gz").write_bytes(packed)
        size += len(packed)
        print(f"{ticker:6} {len(rows)} quarters, {sum(len(q['exhibits']) for q in company['quarters'])} documents, "
              f"{len(packed) // 1024} KB", flush=True)
    results = corpus.evaluate_all()
    for key, result in results.items():
        detail = (" ".join(f"{k}:{v}" for k, v in result["numbers"].items()) if result["outcome"] == "read"
                  else result["reason"])
        print(f"{key:18} {result['outcome']:8} {detail}")
    print(corpus.totals(results), f"| {size // 1024} KB on disk")
    if "--accept" in sys.argv:
        corpus.EXPECTED_PATH.write_text(json.dumps(results, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print("recorded as expected:", corpus.EXPECTED_PATH)


if __name__ == "__main__":
    main()
