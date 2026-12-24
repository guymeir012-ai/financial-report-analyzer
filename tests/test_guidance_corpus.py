"""The reader of revenue guidance against real results announcements, each read by a person.

The bar: the reader never shows a number the person did not read, and never finds a figure where
there is none. A figure that is there and was not found is counted and pinned, not forbidden.
The announcements and how they were chosen: tests/guidance_corpus.py.
"""
import json

import pytest

from backend.filings import is_bank_sic
from tests import guidance_corpus as corpus

QUARTERS = json.loads(corpus.QUARTERS_PATH.read_text(encoding="utf-8"))
EXPECTED = json.loads(corpus.EXPECTED_PATH.read_text(encoding="utf-8"))
M, B = 1e6, 1e9


@pytest.fixture(scope="module")
def outcomes():
    return corpus.outcomes()


def test_every_listed_announcement_is_recorded():
    recorded = {a["key"]: a for a in corpus.load_announcements()}
    assert set(recorded) == {q["key"] for q in QUARTERS} and len(QUARTERS) == len(recorded)
    assert all(a["label"] == q["label"] and a["accession"] == q["accession"] for q in QUARTERS for a in [recorded[q["key"]]])
    assert all(a["exhibits"] for a in recorded.values())
    assert set(corpus.load_companies()) == {q["key"] for q in QUARTERS if q.get("page")}
    assert all(q["label"] is None or 0 < q["label"][0] <= q["label"][1] for q in QUARTERS)


def test_the_reader_shows_no_wrong_number_and_finds_nothing_where_there_is_nothing(outcomes):
    totals = corpus.totals(outcomes["read"])
    wrong = sorted(key for key, row in outcomes["read"].items() if row["outcome"] in ("wrong_number", "false_find"))
    assert wrong == [] and totals["wrong_number"] == 0 and totals["false_find"] == 0
    assert sum(totals.values()) == len(QUARTERS)


def test_the_reader_finds_most_of_what_is_there(outcomes):
    totals = corpus.totals(outcomes["read"])
    with_a_figure = sum(1 for q in QUARTERS if q["label"])
    assert totals["correct"] + totals["missed"] == with_a_figure
    assert totals["correct"] >= 0.85 * with_a_figure


def test_the_outcome_of_every_announcement_is_the_recorded_one(outcomes):
    changed = sorted(key for key in EXPECTED["read"] if outcomes["read"].get(key) != EXPECTED["read"][key])
    assert changed == [] and set(outcomes["read"]) == set(EXPECTED["read"])


def test_every_page_is_the_recorded_one(outcomes):
    changed = sorted(key for key in EXPECTED["pages"] if outcomes["pages"].get(key) != EXPECTED["pages"][key])
    assert changed == [] and set(outcomes["pages"]) == set(EXPECTED["pages"])


def test_every_page_reads_a_recorded_announcement(outcomes):
    assert [key for key, page in outcomes["pages"].items() if page and page["status"] == "unavailable"] == []


def test_a_page_never_shows_a_figure_the_person_did_not_read(outcomes):
    labels = {q["key"]: q for q in QUARTERS}
    for key, page in outcomes["pages"].items():
        if page is None or page["status"] != "found" or page["announcement"] != labels[key]["accession"]:
            continue
        assert labels[key]["label"] is not None, key
        assert corpus.same_figure((page["low"], page["high"]), labels[key]["label"]), key


# ---------- the cases of the lesson, number by number ----------

def test_solaredge_second_quarter_2023_guides_nine_percent_below_and_is_emphasised(outcomes):
    page = outcomes["pages"]["SEDG:sedg_q2_2023"]
    assert (page["status"], page["low"], page["high"], page["floor"]) == ("found", 880 * M, 920 * M, False)
    assert page["reported_quarter"] == 2 and page["reported_revenue"] == pytest.approx(991.29 * M)
    assert (page["change_pct"], page["top_pct"]) == (-9.2, -7.2)                # the middle, 900, against 991.29
    assert page["growth_pct"] == 36.2 and page["breaks_growth"] is True
    assert page["year_ago_revenue"] == pytest.approx(836.72 * M, rel=1e-3) and page["year_ago_pct"] == 7.6


def test_nvidia_first_quarter_fiscal_2024_guides_far_above_and_is_not_emphasised(outcomes):
    page = outcomes["pages"]["NVDA:nvda_q1_fy2024"]
    assert (page["status"], page["low"], page["high"]) == ("found", pytest.approx(10.78 * B), pytest.approx(11.22 * B))
    assert page["reported_quarter"] == 1 and page["change_pct"] == 52.9 and page["breaks_growth"] is False


def test_nvidia_second_quarter_fiscal_2025(outcomes):
    page = outcomes["pages"]["NVDA:nvda_q2_fy2025_after_split"]
    assert (page["status"], page["low"], page["high"]) == ("found", pytest.approx(31.85 * B), pytest.approx(33.15 * B))
    assert page["change_pct"] == 8.2 and page["breaks_growth"] is False


def test_companies_without_revenue_guidance_say_so(outcomes):
    for key in ("RIVN:rivn_q3_2021", "AMC:amc_q1_2021"):
        assert outcomes["pages"][key]["status"] == "none", key


def test_the_emphasis_is_only_for_a_growth_company_guiding_below_the_reported_quarter(outcomes):
    found = {key: page for key, page in outcomes["pages"].items() if page and page.get("status") == "found"}
    flagged = {key for key, page in found.items() if page["breaks_growth"]}
    for key, page in found.items():
        # the whole range is at or under the reported quarter (Guy, 22.12.2026)
        expected = page["growth_pct"] >= 10 and page["change_pct"] < 0 and page["top_pct"] <= 0 and not page["floor"]
        assert (key in flagged) == expected, key
    assert len(flagged) == 7
    # the reported quarter lies inside the range: no emphasis, a light to follow
    near = {key for key, page in found.items() if page["near_reported"]}
    for key, page in found.items():
        expected = page["growth_pct"] >= 10 and page["change_pct"] < 0 < page["top_pct"] and not page["floor"]
        assert (key in near) == expected and (key not in near or page["low_pct"] < 0), key
    assert {key.split(":")[0] for key in near} == {"DDOG", "HIMS", "HPE", "KLIC", "TXN"} and not near & flagged
    # the second emphasis: no break of the assumption, and under double-digit growth over a year earlier
    slower = {key for key, page in found.items() if page["slows_growth"]}
    for key, page in found.items():
        expected = (page["growth_pct"] >= 10 and (page["change_pct"] >= 0 or page["top_pct"] > 0) and not page["floor"]
                    and page["year_ago_pct"] is not None and page["year_ago_pct"] < 10)
        assert (key in slower) == expected, key
    assert slower == {"INTU"} and not slower & flagged
    assert "SEDG:sedg_q2_2023" in flagged and not any(key.startswith("NVDA") for key in flagged)


def test_a_bank_has_no_guidance_block(outcomes):
    banks = [key for key, company in corpus.load_companies().items() if is_bank_sic(company["sic"])]
    assert banks and all(outcomes["pages"][key] is None for key in banks)
