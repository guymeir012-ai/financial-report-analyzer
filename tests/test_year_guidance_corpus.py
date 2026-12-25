"""The reader of full-year revenue guidance against real results announcements, each read by a person.

The bar is the bar of the quarter (test_guidance_corpus.py): the reader never shows a number the person
did not read, and never finds a figure where there is none. A figure that is there and was not found is
counted and pinned, not forbidden. Which announcements a person read for the year: tests/guidance_corpus.py.
"""
import json

import pytest

from tests import guidance_corpus as corpus

LABELS = corpus.load_year_labels()
EXPECTED = json.loads(corpus.YEAR_EXPECTED_PATH.read_text(encoding="utf-8"))
M, B = 1e6, 1e9


@pytest.fixture(scope="module")
def outcomes():
    return corpus.year_outcomes()


def test_every_label_is_of_a_recorded_announcement_and_is_a_figure_or_none():
    recorded = {a["key"] for a in corpus.load_announcements()}
    assert set(LABELS) <= recorded and len(LABELS) >= 190
    assert all(row["label"] is None or 0 < row["label"][0] <= row["label"][1] for row in LABELS.values())
    assert all(row["label"] is not None or not row["floor"] for row in LABELS.values())


def test_the_reader_shows_no_wrong_number_and_finds_nothing_where_there_is_nothing(outcomes):
    totals = corpus.totals(outcomes)
    wrong = sorted(key for key, row in outcomes.items() if row["outcome"] in ("wrong_number", "false_find"))
    assert wrong == [] and totals["wrong_number"] == 0 and totals["false_find"] == 0


def test_every_figure_the_reader_finds_was_read_by_a_person(outcomes):
    # no figure of the reader stands unjudged: an announcement in which it finds one, or refuses, has a label
    unjudged = sorted(key for key, row in outcomes.items() if row["outcome"] == corpus.UNREAD and (row["low"] is not None or row["refused"]))
    assert unjudged == []


def test_a_floor_is_a_floor_where_the_person_read_one(outcomes):
    differ = sorted(key for key, row in outcomes.items() if row["outcome"] == "correct" and row["floor"] != LABELS[key]["floor"])
    assert differ == []


def test_the_reader_finds_most_of_what_is_there(outcomes):
    totals = corpus.totals(outcomes)
    with_a_figure = sum(1 for row in LABELS.values() if row["label"])
    assert totals["correct"] + totals["missed"] == with_a_figure
    assert totals["correct"] >= 0.70 * with_a_figure


def test_the_outcome_of_every_announcement_is_the_recorded_one(outcomes):
    changed = sorted(key for key in EXPECTED if outcomes.get(key) != EXPECTED[key])
    assert changed == [] and set(outcomes) == set(EXPECTED)


def test_the_quarter_is_read_as_it_was_before_the_year_was_added():
    # one scan serves both readers: the recorded outcomes of the quarter stand as they were
    recorded = json.loads(corpus.EXPECTED_PATH.read_text(encoding="utf-8"))["read"]
    assert {a["key"]: corpus.evaluate(a) for a in corpus.load_announcements()} == recorded


# ---------- announcements the reader was not built on ----------

@pytest.fixture(scope="module")
def unseen():
    return corpus.year_unseen_outcomes()


def test_on_unseen_announcements_no_number_is_wrong_and_nothing_is_found_where_there_is_nothing(unseen):
    totals = corpus.totals(unseen)
    wrong = sorted(key for key, row in unseen.items() if row["outcome"] in ("wrong_number", "false_find"))
    assert wrong == [] and len(unseen) == 81 and sum(totals.values()) == 81


def test_what_is_found_and_what_is_missed_on_unseen_announcements_is_pinned(unseen):
    # 31 of the 81 guide the year in dollars; the reader finds 10 of them and shows nothing for the rest
    found = sorted(key for key, row in unseen.items() if row["outcome"] == "correct")
    assert found == ["CTSH", "DGX", "FDS", "GDDY", "HQY", "IQV", "LHX", "MSI", "OTIS", "PWR", "TDG"]
    assert corpus.totals(unseen) == {"correct": 11, "correct_none": 50, "missed": 20, "wrong_number": 0, "false_find": 0}


def test_cvs_quarter_figures_are_not_read_as_the_year(unseen):
    # "Total revenues / $ | 108.4 | $ | 102.9 / At least $420.0": the two amounts are of the quarter, the year is the cell under them
    assert unseen["CVS"] == {"outcome": "missed", "low": None, "high": None, "floor": False, "refused": []}
