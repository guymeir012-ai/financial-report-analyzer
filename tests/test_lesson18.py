"""Lesson 18 (22.12.2026): type 3 of short, and what a share does not owe.

Two acceptance cases of the lesson, and both are about what the tool must not say:
6. A share that rose 50%, a sound report, and bad news about the whole market: a correction short (type 3) is for
   an index or a commodity ("I will not do such a thing on stocks"), so no line may call the stock a candidate.
7. SoFi: a company better than it was, at a price lower than it had. A share owes nothing to a price it once had,
   and nothing to an asset it is tied to. The page states where the price was, as a fact, and never where it "should" be.
"""
import pathlib
import re

import pytest

from backend import short_candidate as sc
from tests.test_guidance_page import HIGHER, page
from tests.test_reaction_page import frozen_today  # noqa: F401
from tests.test_short_candidate import NOT_GIVEN, candidate, comparison, guidance_of, reaction_of, run_of

ROOT = pathlib.Path(__file__).resolve().parent.parent
# everything that can reach a page: the templates, and the server code that writes the Hebrew lines
SHOWN = sorted([*(ROOT / "frontend" / "templates").glob("*.html"), *(ROOT / "backend").glob("*.py")])
assert len(SHOWN) > 10
# a share "should" return to a price, rise back, or follow the asset it is tied to: no wording of that kind,
# of the share ("צריכה לחזור") or of its price ("צריך לחזור"), in any of the verbs that say it
OWES = re.compile(r"(?:צריך|צריכה|אמור|אמורה|חייב|חייבת|צפוי|צפויה|עתיד|עתידה)\s+(?:לחזור|לשוב|לעלות|להדביק|להתיישר|לסגור)"
                  r"|[תי]חזור\s+ל|[תי]שוב\s+ל|להיצמד|להצמד|המחיר\s+הנכון|השווי\s+הנכון")
THIRD_TYPE = re.compile(r"type_?3|סוג\s*3|סוג\s+שלישי", re.I)


# ---------- case 6: a stock is never a correction short ----------

@pytest.mark.parametrize("market", [None, *sc.MARKETS])
@pytest.mark.parametrize("news", [None, *sc.NEWS_CHOICES])
@pytest.mark.parametrize("guidance", [guidance_of(), NOT_GIVEN, None])
def test_a_share_that_rose_on_a_sound_report_is_no_candidate_whatever_the_market(market, news, guidance):
    # the expected answer of the case is "not a candidate", and since 25.12.2026 the card says it (the owner's decision)
    sound = comparison()                                        # up a stage, revenue up 30%, a larger profit
    for change in (0.0, 0.004, 0.03):                           # no fall on the day after the report
        for reaction in (reaction_of(change=change, year=0.50),                 # up 50% in the year before it
                         run_of(rise=0.50, change=change, year=0.50),           # and up 50% more after it
                         run_of(rise=3.0, change=change, year=0.50)):           # even a share that went on to quadruple
            out = candidate(sound, reaction=reaction, guidance=guidance, market=market, news=news)
            assert (out["status"], out["reason"]) == (sc.NOT_A_CANDIDATE, sc.NO_SIGN)
            assert not {"asks_market", "market", "asks_news", "news", "run", "weak"} & set(out)
            assert sc.build_candidate_view(out)["title"] == "לא מועמדת לשורט"


def test_no_status_and_no_title_of_the_classification_is_a_third_type():
    assert sc.STATUSES == {sc.TYPE_1, sc.TYPE_2, sc.UNDECIDED, sc.NOT_A_CANDIDATE} == set(sc.TITLES)
    assert not any("3" in title or "תיקון" in title for title in sc.TITLES.values())
    for path in SHOWN:                                          # nor any page: a third type has no wording anywhere
        assert not THIRD_TYPE.search(path.read_text(encoding="utf-8")), path.name


# ---------- case 7: a share owes nothing to an old price ----------

def test_no_page_and_no_line_of_the_tool_says_where_a_price_should_be():
    for path in SHOWN:
        assert not OWES.findall(path.read_text(encoding="utf-8")), path.name


@pytest.mark.parametrize("said", ["המניה צריכה לחזור למחיר הישן", "המחיר צריך לחזור לשיא", "המניה אמורה לשוב ל-33 דולר",
                                  "המניה תחזור למחיר שהיה לה", "המחיר ישוב לרמה הקודמת", "המניה חייבת  לעלות",
                                  "המניה צפויה להיצמד לביטקוין", "זה המחיר הנכון שלה"])
def test_the_wording_the_lesson_rules_out_is_caught_in_each_of_its_forms(said):
    assert OWES.search(said)


@pytest.mark.parametrize("said", ["משיא הסגירה של השנה 250.00 דולר", "ההכנסות צפויות לעלות ב-5.0%", "החברה חזרה לצמיחה",
                                  "כשדוח או צפי מחזירים את הצמיחה הוא מתבטל", "מועמדת לשורט, סוג 2 (תמחור יתר)"])
def test_a_fact_about_the_price_or_the_company_is_not_that_wording(said):
    assert not OWES.search(said) and not THIRD_TYPE.search(said)


def test_a_better_company_under_its_old_price_gets_the_fact_and_no_more(nvda_submissions, nvda_facts, nvda_announced,
                                                                        frozen_today):  # noqa: F811
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=HIGHER)
    text = " ".join(re.sub(r"<[^>]+>", " ", html).split())
    assert "משיא הסגירה" in text                               # the page does say the share stood higher, as a figure
    assert not OWES.search(text) and not THIRD_TYPE.search(text)
