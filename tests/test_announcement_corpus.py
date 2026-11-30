"""The permanent regression corpus: 182 announced quarters of 46 companies against the official figures.

Any change to the reader or to the gates is measured here. A number that passes the gates and differs
from the official figure of the full report fails the suite. A change in which quarters are read is
allowed only on purpose: rebuild and record it with scripts/build_announcement_corpus.py --accept.
"""
import json

import pytest

from tests import corpus


@pytest.fixture(scope="module")
def results():
    return corpus.evaluate_all()


def test_the_corpus_is_whole():
    companies = corpus.load_companies()
    quarters = [q for c in companies for q in c["quarters"]]
    assert len(companies) == 46 and len(quarters) == 182
    assert {c["set"] for c in companies} == {"first", "second", "final"}
    assert all(e["url"].startswith(f"https://www.sec.gov/Archives/edgar/data/{c['cik']}/")
               for c in companies for q in c["quarters"] for e in q["exhibits"])


def test_no_number_that_passes_the_gates_is_wrong(results):
    wrong = {key: r["numbers"] for key, r in results.items() if "wrong" in (r.get("numbers") or {}).values()}
    assert wrong == {}
    count = corpus.totals(results)
    assert count["wrong"] == 0 and count["exact"] == count["numbers"] > 250


def test_every_quarter_ends_as_recorded(results):
    expected = json.loads(corpus.EXPECTED_PATH.read_text(encoding="utf-8"))
    assert set(results) == set(expected)
    changed = {key: (expected[key], result) for key, result in results.items() if result != expected[key]}
    assert changed == {}


def test_coverage_as_recorded(results):
    count = corpus.totals(results)
    assert (count["quarters"], count["read"], count["refused"]) == (182, 92, 90)
    assert (count["numbers"], count["exact"], count["no official figure"]) == (271, 271, 0)


def test_banks_are_refused(results):
    assert all(results[key]["outcome"] == "refused" for key in results if key.startswith("JPM "))


def test_every_reading_passed_the_year_ago_gate_and_most_the_year_to_date_gate(results):
    read = [r for r in results.values() if r["outcome"] == "read"]
    assert all({"structure", "year_ago", "after_last_report"} <= set(r["gates"]) for r in read)
    assert sum("year_to_date" in r["gates"] for r in read) == 61
