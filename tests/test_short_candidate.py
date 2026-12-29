"""Lesson 17, steps 3 and 4: the report set against the market reaction, and the short candidate of type 1 or 2.

Three layers. The known quarters of the lesson, replayed from the recorded prices, filings, XBRL
facts and announcements (SolarEdge must come out type 1 because of its guidance, Nvidia must not be
a candidate, Rivian is type 2 only in a market that is weak and is left undecided while the market
is not known, AMC is type 2 after its run only when the reader found no reason in the news). Each is
read the way the summary page
reads it, with the stage of a year ago taken from the report of a year ago. The rules one by one, on
small hand-made comparisons. And the line on the page and in a saved analysis.
"""
import copy
import re
from datetime import date

import pytest

from backend import guidance as g
from backend import niv_method as niv
from backend import short_candidate as sc
from backend.app import create_app
from backend.reaction import build_reaction
from backend.sec_client import SecClient
from backend.stage_history import build_history
from backend.views import _annual_view, _niv_change, build_guidance_view, build_niv_view, format_millions, format_move
from tests import guidance_corpus as corpus
from tests.conftest import TEST_UA
from tests.test_accounts import main_of, saved_page
from tests.test_guidance_page import AROUND, HIGHER, LOWER, SLOWER, page, release, signed_in, site, slower
from tests.test_pages import FORBIDDEN_WORDS, LEAKS, text_of
from tests.test_reaction import CASES, FAR_FUTURE, Bars
from tests.test_reaction_page import Finnhub, Tiingo, bars, frozen_today  # noqa: F401

HOSTILE = '<img src=x onerror=alert(1)>'


# ---------- the quarters of the lesson, from recorded data ----------

@pytest.fixture(scope="module")
def recorded():
    announcements = corpus.load_announcements()
    return corpus.RecordedSec(announcements), corpus.load_companies()


def lesson_quarter(recorded, name, market=None, news=None):
    """(candidate, reaction, guidance) of one recorded quarter, put together the way the summary page does."""
    sec, companies = recorded
    ticker = CASES[name]["ticker"]
    company = companies[f"{ticker}:{name}"]
    loaded = corpus.loaded_of(company)
    report = next(x for x in loaded["periodic"] if x.accession == company["report_accession"])
    filing = report.to_dict()
    reaction = build_reaction(loaded, filing, Bars(CASES[name]["bars"]), today=FAR_FUTURE)
    result = reading_as_the_page(name, loaded, report)
    guidance = g.build_guidance(loaded, filing, sec, reaction, result, None)
    shown = build_guidance_view(guidance)
    line = sc.build_candidate(reaction, guidance, shown, build_niv_view(result), result, None, filing, market, news)
    return line, reaction, guidance


_READINGS: dict[str, dict] = {}


def reading_as_the_page(name, loaded, report):
    """The report analysis as `report_reading_for` in the app builds it: with the stage history, without which a loss
    a year ago is always read as stage 4. Kept per quarter, because reading the history is slow."""
    if name not in _READINGS:
        periods = niv.filing_periods(loaded["facts_json"], report)
        _READINGS[name] = niv.report_analysis(periods, build_history(loaded["facts_json"], loaded["periodic"], report, periods))
    return copy.deepcopy(_READINGS[name])


def stage_of(recorded, name):
    """(from, to, revenue growth) of the quarterly comparison of one recorded quarter, as the summary page places it."""
    _, companies = recorded
    company = companies[f"{CASES[name]['ticker']}:{name}"]
    loaded = corpus.loaded_of(company)
    report = next(x for x in loaded["periodic"] if x.accession == company["report_accession"])
    c = reading_as_the_page(name, loaded, report)["comparisons"]["quarter"]
    return c["stage"]["from_stage"], c["stage"]["to_stage"], c["revenue_growth_pct"]


def test_solaredge_q2_2023_is_type_1_and_the_reason_is_the_guidance(recorded):
    candidate, reaction, guidance = lesson_quarter(recorded, "sedg_q2_2023")
    assert reaction["day"] == "2023-08-02" and round(reaction["change"] * 100, 1) == -18.4
    assert (candidate["status"], candidate["reason"]) == (sc.TYPE_1, sc.GUIDANCE_FALL)
    assert round(candidate["fall_pct"], 1) == -9.2 and candidate["strong_report"] is True   # a report that looks great, and is not the story
    view = sc.build_candidate_view(candidate)
    assert view["lead"] == "הצפי שובר את הנחת הצמיחה" and view["title"] == "מועמדת לשורט, סוג 1 (דוח או צפי חלשים)"
    assert view["text"] == ("המניה ירדה 18.4% אחרי דוח שנראה חזק, והצפי לרבעון הבא נמוך ב-9.2% מההכנסות של הרבעון שדווח. "
                            "ברבעון הקודם המניה ירדה 13.2%, וב-12 החודשים האחרונים ירדה 33.2%.")
    assert view["note"] == "סיווג בלבד, לא כניסה לעסקה. כשדוח או צפי מחזירים את הצמיחה הוא מתבטל."
    # the same number, written the same way, as the guidance block beside it
    assert build_guidance_view(guidance)["change"]["change"] == view["fall"] == "9.2%"


def test_nvidia_q1_fiscal_2024_is_not_a_candidate_because_the_guidance_explains_the_rise(recorded):
    candidate, reaction, guidance = lesson_quarter(recorded, "nvda_q1_fy2024")
    assert reaction["day"] == "2023-05-25" and round(reaction["change"] * 100, 1) == 24.4
    assert (candidate["status"], candidate["reason"]) == (sc.NOT_A_CANDIDATE, sc.GUIDANCE_EXPLAINS)
    assert candidate["weak"] == {"reason": sc.REVENUE_FELL, "fall_pct": 13.2} and round(candidate["rise_pct"], 1) == 52.9
    view = sc.build_candidate_view(candidate)
    assert view["lead"] == "הצפי מסביר את העלייה" and view["title"] == "לא מועמדת לשורט" and view["note"] is None
    assert view["text"].startswith("המניה עלתה 24.4% ביום התגובה למרות ירידה של 13.2% בהכנסות מול הרבעון המקביל אשתקד, "
                                   "והצפי לרבעון הבא גבוה ב-52.9% מההכנסות של הרבעון שדווח.")


# The acceptance test of the run: AMC after the first quarter of 2021. From 9.51 dollars at the close of the reaction
# day (7.5.2021) to 62.55 on 2.6.2021, 17 trading days later, on revenue 84.2% under the year before and with no
# guidance. By the lesson the news comes first and the market "has nothing to do with it".
@pytest.mark.parametrize("news, status, title, lead", [
    (sc.NO_NEWS, sc.TYPE_2, "מועמדת לשורט, סוג 2 (תמחור יתר)", "המניה זינקה אחרי דוח חלש, בלי סיבה בחדשות"),
    (sc.HAS_NEWS, sc.UNDECIDED, "אי אפשר להכריע לשורט", "המניה זינקה אחרי דוח חלש, ויש לזה סיבה בחדשות, ולכן"),
    (None, sc.UNDECIDED, "אי אפשר להכריע לשורט", "המניה זינקה אחרי דוח חלש, ולא ידוע אם יש לזה סיבה בחדשות, ולכן"),
])
def test_amc_q1_2021_is_type_2_after_its_run_only_when_no_reason_was_found_in_the_news(recorded, news, status, title, lead):
    candidate, reaction, guidance = lesson_quarter(recorded, "amc_q1_2021", news=news)
    assert round(reaction["change"] * 100, 1) == 5.7 and guidance["status"] == g.NONE
    after = reaction["after"]
    assert (after["base_day"], after["base_close"], after["peak_day"], after["peak_close"]) == ("2021-05-07", 9.51, "2021-06-02", 62.55)
    assert round(after["rise"] * 100, 1) == 557.7 and after["days"] == 17
    assert (candidate["status"], candidate["reason"], candidate["news"]) == (status, sc.RUN, news)
    assert candidate["weak"] == {"reason": sc.REVENUE_FELL, "fall_pct": 84.2} and candidate["asks_news"] is True
    view = sc.build_candidate_view(candidate)
    assert (view["title"], view["lead"]) == (title, lead)
    assert (after["last_day"], after["last_close"]) == ("2021-08-06", 32.7)             # the last close before the next results
    assert view["text"] == ("המניה עלתה 557.7% ב-17 ימי מסחר אחרי הדוח, מ-9.51 דולר ב-07.05.2021 ל-62.55 דולר ב-02.06.2021, "
                            "ומאז ירדה ל-32.70 דולר בסגירה של 06.08.2021. ההכנסות ירדו ב-84.2% מול הרבעון המקביל אשתקד.")
    assert view["note"] == ("סיווג בלבד, לא כניסה לעסקה. כשמתפרסמת סיבה לעלייה הוא מתבטל." if status == sc.TYPE_2 else None)
    # the net loss that narrowed (a one-time write-down a year earlier) is no part of the line: it is never good news here
    assert "הפסד" not in view["text"] and "asks_market" not in view


@pytest.mark.parametrize("market", [None, *sc.MARKETS])
def test_the_market_has_no_part_in_the_run_of_amc(recorded, market):
    candidate, _, _ = lesson_quarter(recorded, "amc_q1_2021", market, sc.NO_NEWS)
    assert (candidate["status"], candidate["reason"]) == (sc.TYPE_2, sc.RUN) and "market" not in candidate
    # by its stages alone it is "at the start" (3 and 3 a year ago), and its value does not rest on expectations
    start, end, growth = stage_of(recorded, "amc_q1_2021")
    assert (start, end, round(growth, 1)) == (3, 3, -84.2)
    assert sc.at_the_start(start, end) and not sc.on_expectations(start, end, None, True)


@pytest.mark.parametrize("name", ["sedg_q2_2023", "nvda_q1_fy2024", "rivn_q3_2021"])
def test_the_other_quarters_of_the_lesson_are_read_as_before_whatever_was_found_in_the_news(recorded, name):
    plain_line, reaction, _ = lesson_quarter(recorded, name)
    assert reaction["after"]["status"] == "ok" and reaction["after"]["rise"] < 0.1
    for news in sc.NEWS_CHOICES:
        assert lesson_quarter(recorded, name, news=news)[0] == plain_line and plain_line["reason"] != sc.RUN


# The acceptance test of the lesson: "Rivian Q3 2021: type 2, expectations. The same report with a bull market: not a
# candidate. With 'not known': cannot decide. Do not mark the losses as a red flag, and hang the conclusion on the market."
@pytest.mark.parametrize("market, status, title, lead, chosen", [
    (sc.WEAK, sc.TYPE_2, "מועמדת לשורט, סוג 2 (תמחור יתר)", "השווי נשען על ציפיות שהשוק לא מאפשר לממש", " מצב השוק שנבחר הוא חלש עם סיבה."),
    (sc.CRISIS, sc.TYPE_2, "מועמדת לשורט, סוג 2 (תמחור יתר)", "השווי נשען על ציפיות שהשוק לא מאפשר לממש", " מצב השוק שנבחר הוא משבר."),
    (sc.BULL, sc.NOT_A_CANDIDATE, "לא מועמדת לשורט", "השווי נשען על ציפיות, והשוק תומך בהן", " מצב השוק שנבחר הוא שורי."),
    (sc.CORRECTION, sc.UNDECIDED, "לא ניתן להכריע לשורט בשלב זה", "השווי נשען על ציפיות ומצב השוק לא ברור, ולכן", " מצב השוק שנבחר הוא תיקון."),
    (None, sc.UNDECIDED, "אי אפשר להכריע לשורט", "השווי נשען על ציפיות ומצב השוק לא ידוע, ולכן", ""),
])
def test_rivian_q3_2021_is_classified_by_the_state_of_the_market(recorded, market, status, title, lead, chosen):
    candidate, reaction, guidance = lesson_quarter(recorded, "rivn_q3_2021", market)
    assert reaction["day"] == "2021-12-17" and round(reaction["change"] * 100, 1) == -10.3 and guidance["status"] == g.NONE
    assert (candidate["status"], candidate["reason"], candidate["market"], candidate["stage"]) == (status, sc.EXPECTATIONS, market, 3)
    assert candidate["asks_market"] is True and candidate["strong_report"] is False
    view = sc.build_candidate_view(candidate)
    assert (view["title"], view["lead"], view["join"]) == (title, lead, " " if status == sc.UNDECIDED else ": ")
    # the share had traded for five weeks: there is no quarter and no year before the report to write
    # and the fact the line rests on is written: stage 3 alone is also where an old company that loses money stands
    assert view["text"] == ("המניה ירדה 10.3% ביום התגובה. החברה בשלב 3 במודל שבעת השלבים, "
                            f"וברבעון המקביל אשתקד לא היו לה הכנסות.{chosen}")
    assert stage_of(recorded, "rivn_q3_2021") == (1, 3, None)
    # the losses are not the reason, and nothing in the line calls them a warning
    assert "הפסד" not in view["text"] + view["lead"] and "דגל" not in view["text"]
    assert view["note"] == ("סיווג בלבד, לא כניסה לעסקה. כשהשוק מתחזק הוא מתבטל." if status == sc.TYPE_2 else None)


@pytest.mark.parametrize("chosen", ["", "x", "WEAK", " weak", "type2", 1, True, ["weak"], {"weak": 1}, b"weak", float("nan")])
def test_a_market_that_is_not_one_of_the_four_is_not_known(recorded, chosen):
    assert sc.market_of(chosen) is None
    assert lesson_quarter(recorded, "rivn_q3_2021", chosen)[0]["status"] == sc.UNDECIDED


@pytest.mark.parametrize("name, status", [("sedg_q2_2023", sc.TYPE_1), ("nvda_q1_fy2024", sc.NOT_A_CANDIDATE),
                                          ("nvda_q2_fy2025_after_split", sc.UNDECIDED)])
@pytest.mark.parametrize("market", sc.MARKETS)
def test_the_market_changes_nothing_for_a_company_past_the_start(recorded, name, status, market):
    # "a strong market does not cancel type 1", and a weak one does not make a profitable company a candidate
    chosen, plain = lesson_quarter(recorded, name, market)[0], lesson_quarter(recorded, name)[0]
    assert chosen == plain and chosen["status"] == status and "asks_market" not in chosen


def test_a_fall_after_a_strong_report_with_nothing_behind_it_is_left_undecided(recorded):
    # Nvidia, second quarter of fiscal 2025: revenue more than doubled, guidance above the quarter, and the share fell 6.4%
    candidate, _, guidance = lesson_quarter(recorded, "nvda_q2_fy2025_after_split")
    assert guidance["status"] == g.FOUND and not guidance["breaks_growth"] and not guidance["slows_growth"]
    assert (candidate["status"], candidate["reason"], candidate["guidance"]) == (sc.UNDECIDED, sc.NONE_FOUND, sc.READ)
    view = sc.build_candidate_view(candidate)
    assert view["lead"] == "לא נמצאה סיבה לירידה בדוח או בצפי" and view["title"] == "אי אפשר להכריע לשורט"
    assert view["text"] == "המניה ירדה 6.4% אחרי דוח שנראה חזק. ברבעון הקודם המניה עלתה 10.3%, וב-12 החודשים האחרונים עלתה 168.2%."
    assert view["note"] == sc.AFTER_A_RISE_HE       # it had climbed before: taking a profit is one of the readings


# ---------- the rules, one by one ----------

FILING = {"report_date": "2026-07-26", "filing_date": "2026-08-26"}
READING = {"comparisons": [{"basis": "quarter"}]}
DEFAULT = object()


def comparison(start=6, end=7, growth=30.0, net=(100.0, 150.0), efficiency=(0.80, 0.70)):
    return {"stage": {"from_stage": start, "to_stage": end}, "revenue_growth_pct": growth,
            "values": {"net_income": net}, "efficiency_prior": efficiency[0], "efficiency_current": efficiency[1]}


def reaction_of(change=-0.12, quarter=0.03, year=-0.20, **extra):
    before = [{"key": key, "change": value} for key, value in (("month", 0.01), ("quarter", quarter), ("year", year))
              if value is not None]
    return {"status": "ok", "basis": "announcement", "change": change, "before": before,
            "filing": {"filing_date": "2026-08-25"}} | extra


def guidance_of(change=5.0, growth=30.0, breaks=False, slows=False, year_ago=40.0, low=None, top=None, near=False, **extra):
    """A single figure unless `low` and `top` are given: the two ends of the range against the reported quarter."""
    return {"status": g.FOUND, "change_pct": change, "growth_pct": growth, "breaks_growth": breaks, "slows_growth": slows,
            "low_pct": change if low is None else low, "top_pct": change if top is None else top, "near_reported": near,
            "year_ago": None if year_ago is None else {"change_pct": year_ago}} | extra


NEAR = dict(change=-0.1, low=-4.2, top=4.0, near=True, growth=27.7, year_ago=36.8)     # Texas Instruments, 21.10.2026


NOT_GIVEN = {"status": g.NONE}          # the announcement was read, and it gives no revenue guidance


def year_shown(low, high=None, previous=4.0, floor=False):
    """The guidance for the full year as the guidance block shows it: what `views._annual_view` writes for these
    amounts (in billions of dollars), with the change of its middle, or of its single figure, against the year before."""
    low, high, previous = low * 1e9, (high if high is not None else low) * 1e9, previous * 1e9
    middle = (low + high) / 2
    view = _annual_view({"low": low, "high": high, "middle": middle, "floor": floor, "quote": None, "exhibit_url": None,
                         "previous": {"revenue": previous, "end": "2025-12-31"}, "change_pct": (middle / previous - 1) * 100},
                        "25.08.2026")
    assert view is not None, "the block would not show this year"
    return view


def shown_of(guidance):
    """The guidance block as the page shows this result (for a real one, what `build_guidance_view` gives). A
    `year` in the result is the guidance for the full year as the block shows it under the quarter."""
    view = _quarter_shown(guidance)
    if view and guidance.get("year"):
        view["annual"] = guidance["year"]
    return view


def _quarter_shown(guidance):
    if not guidance:
        return None
    if guidance.get("status") != g.FOUND:
        return {"status": "none" if guidance.get("status") == g.NONE else "unclear"}
    change, floor = guidance["change_pct"], guidance.get("floor") is True
    if change != change:
        return {"status": "unchecked"}
    size, direction = format_move(change / 100)
    view = {"status": "found", "floor": floor, "change": {"change": size, "direction": direction}, "year_ago": None,
            "flag": guidance.get("breaks_growth") is True and round(change, 1) < 0 and not floor, "range": None, "near": False}
    low, top = guidance.get("low_pct", change), guidance.get("top_pct", change)
    if low != top:
        ends = {name: dict(zip(("change", "direction"), format_move(end / 100))) for name, end in (("low", low), ("top", top))}
        view["range"] = ends
        view["near"] = (guidance.get("near_reported") is True and not view["flag"] and not floor
                        and (direction, ends["low"]["direction"], ends["top"]["direction"]) == ("down", "down", "up")
                        and round(change, 1) < 0 and round(low, 1) < 0 < round(top, 1))
    year_ago = (guidance.get("year_ago") or {}).get("change_pct")
    if year_ago is not None:
        twin, twin_direction = format_move(year_ago / 100)
        view["year_ago"] = {"change": twin, "direction": twin_direction,
                            "flag": guidance.get("slows_growth") is True and not view["flag"] and not floor
                            and direction != "down" and year_ago < 10}
    return view


def reading_of(c, basis="quarter"):
    """The report reading as the page stores it: which comparison comes first, its stage, where the revenue went
    and by how much, and the net income of the two periods, each written as the table of the page writes it."""
    stage, growth = (c or {}).get("stage") or {}, (c or {}).get("revenue_growth_pct")
    net = ((c or {}).get("values") or {}).get("net_income") or (None, None)
    prior, current = ({"kind": "value", "ok": True, "text": format_millions(v * 1e6)} if v is not None else {"kind": "missing"}
                      for v in net)
    return {"comparisons": [{"basis": basis, "stage": {"from": stage.get("from_stage"), "to": stage.get("to_stage")},
                             "rows": [{"key": "revenue", "change": _niv_change(growth, "%")},
                                      {"key": "net_income", "prior": prior, "current": current}]}]}


def run_of(rise=5.5773, days=17, change=0.057, peak_day="2021-06-02", after=None, **extra):
    """A reaction after which the share ran: from 9.51 at the close of 7.5.2021 to its highest close (AMC, 2021).
    `after` replaces parts of the measurement, and anything else is a part of the reaction itself."""
    measured = {"status": "ok", "base_day": "2021-05-07", "base_close": 9.51, "peak_day": peak_day,
                "peak_close": 9.51 * (1 + rise), "rise": rise, "days": days, "last_day": "2021-08-06", "last_close": min(32.7, 9.51 * (1 + rise)),
                "split_adjusted": False}
    return reaction_of(change=change, after=measured | (after or {}), **extra)


def candidate(c, reaction=DEFAULT, guidance=None, shown=DEFAULT, reading=READING, announced=None, filing=FILING, market=None,
              news=None):
    basis = reading["comparisons"][0]["basis"]
    result = {"comparisons": {basis: c}} if basis != "announced" else {"comparisons": {}}
    return sc.build_candidate(reaction_of() if reaction is DEFAULT else reaction, guidance,
                              shown_of(guidance) if shown is DEFAULT else shown, reading, result, announced, filing, market, news)


@pytest.mark.parametrize("c, reason, extra", [
    (comparison(start=6, end=5, growth=12.0, net=(50.0, -10.0)), sc.STAGE_DROP, {"from": 6, "to": 5}),
    (comparison(start=6, end=6, growth=-4.26), sc.REVENUE_FELL, {"fall_pct": 4.3}),
    (comparison(start=None, end=4, growth=3.0, net=(20.0, -5.0)), sc.TURNED_TO_LOSS, {}),
])
def test_a_weak_report_and_a_fall_is_type_1_and_the_report_is_the_reason(c, reason, extra):
    out = candidate(c)
    assert (out["status"], out["reason"], out["strong_report"]) == (sc.TYPE_1, reason, False)
    assert {key: out[key] for key in extra} == extra


def test_the_three_signs_of_a_weak_report_and_nothing_else():
    assert sc.weak_report(comparison()) is None
    assert sc.weak_report(comparison(start=6, end=6, growth=2.0)) is None                    # standing still is not a fall
    assert sc.weak_report(comparison(growth=-0.04)) is None                                  # rounds to no fall at all
    assert sc.weak_report(comparison(growth=None, net=(None, -5.0))) is None                 # a missing number is not a sign
    assert sc.weak_report(comparison(start=4, end=4, net=(-10.0, -30.0), efficiency=(1.1, 1.4))) is None   # a deeper loss alone
    assert sc.weak_report(comparison(start=7, end=6, growth=-8.0))["reason"] == sc.STAGE_DROP   # the stage comes first


def test_a_strong_report_and_a_fall_goes_to_the_guidance_and_a_forecast_fall_is_the_reason():
    out = candidate(comparison(), guidance=guidance_of(change=-9.21, breaks=True))
    assert (out["status"], out["reason"], out["fall_pct"], out["strong_report"]) == (sc.TYPE_1, sc.GUIDANCE_FALL, -9.21, True)


def test_guidance_that_only_slows_a_growth_company_is_the_reason_too():
    out = candidate(comparison(), guidance=guidance_of(change=4.0, slows=True, year_ago=6.3, growth=36.2))
    assert (out["status"], out["reason"]) == (sc.TYPE_1, sc.GUIDANCE_SLOWER)
    view = sc.build_candidate_view(out)
    assert "והצפי לרבעון הבא גבוה רק ב-6.3% מההכנסות של הרבעון המקביל אשתקד, אחרי צמיחה של 36.2% ברבעון שדווח." in view["text"]


@pytest.mark.parametrize("year_ago, growth, said", [
    (0.0, 20.0, "והצפי לרבעון הבא זהה להכנסות של הרבעון המקביל אשתקד, אחרי צמיחה של 20.0% ברבעון שדווח."),
    (-3.4, 122.4, "והצפי לרבעון הבא נמוך ב-3.4% מההכנסות של הרבעון המקביל אשתקד, אחרי שההכנסות יותר מהוכפלו ברבעון שדווח."),
])
def test_the_slower_guidance_is_written_as_what_it_is(year_ago, growth, said):
    view = sc.build_candidate_view(candidate(comparison(), guidance=guidance_of(slows=True, year_ago=year_ago, growth=growth)))
    assert said in view["text"]


@pytest.mark.parametrize("growth, said", [
    (5.0, " ההכנסות גדלו ב-5.0% מול הרבעון המקביל אשתקד, פחות מצמיחה דו-ספרתית."),
    (-2.5, " ההכנסות ירדו ב-2.5% מול הרבעון המקביל אשתקד."),
    (-0.04, " ההכנסות כמעט לא השתנו מול הרבעון המקביל אשתקד."),
    (None, ""),
])
def test_guidance_under_the_quarter_of_a_company_that_is_not_growing_is_written_and_decides_nothing(growth, said):
    # the growth-assumption test is for growth companies; the line still never says "no reason in the guidance" beside a fall in it
    out = candidate(comparison(start=5, end=6, growth=5.0), guidance=guidance_of(change=-9.04, growth=growth))
    assert (out["status"], out["reason"], out["fall_pct"]) == (sc.UNDECIDED, sc.GUIDANCE_LOWER, -9.04)
    view = sc.build_candidate_view(out)
    assert view["lead"] + view["join"] + view["title"] == "הצפי נמוך מהרבעון שדווח, ולכן אי אפשר להכריע לשורט"
    assert view["text"].startswith("המניה ירדה 12.0% אחרי דוח שנראה חזק, והצפי לרבעון הבא נמוך ב-9.0% מההכנסות של הרבעון שדווח." + said)
    assert view["note"] == sc.LOWER_AFTER_A_RISE_HE and "לא רואים במספרים" not in view["note"]
    fell_before = sc.build_candidate_view(candidate(comparison(growth=5.0), reaction=reaction_of(quarter=-0.1, year=-0.3),
                                                    guidance=guidance_of(change=-9.04, growth=growth)))
    assert fell_before["note"] == sc.LOWER_HE
    # it decides nothing, so it never hides expenses that rose: more bad news is not a weaker answer
    both = candidate(comparison(growth=5.0, efficiency=(0.7, 0.9)), guidance=guidance_of(change=-9.0, growth=5.0))
    assert (both["status"], both["reason"]) == (sc.UNDECIDED, sc.EXPENSES_ROSE)


# ---------- a range that the reported quarter lies inside (Guy, 22.12.2026) ----------

def test_a_range_around_the_reported_quarter_is_written_and_decides_nothing():
    # Texas Instruments, 21.10.2026: 5.8 to 6.3 billion against 6.055 reported, after growth of 27.7%. It was type 1 before
    out = candidate(comparison(), guidance=guidance_of(**NEAR))
    assert (out["status"], out["reason"], out["low_pct"], out["top_pct"]) == (sc.UNDECIDED, sc.GUIDANCE_NEAR, -4.2, 4.0)
    view = sc.build_candidate_view(out)
    assert view["lead"] + view["join"] + view["title"] == "הצפי נע סביב הרבעון שדווח, ולכן אי אפשר להכריע לשורט"
    assert view["text"].startswith("המניה ירדה 12.0% אחרי דוח שנראה חזק, והצפי לרבעון הבא נע בין ירידה של 4.2% "
                                   "לעלייה של 4.0% מול ההכנסות של הרבעון שדווח.")
    # the note is the one Guy approved on 20.12.2026, unchanged; what to follow in the next report is asked by
    # the card under this one ("what we will check in the next report"), and is not said here a second time
    assert view["note"] == sc.LOWER_AFTER_A_RISE_HE and "מתבטל" not in view["note"]
    assert "follow" not in view and "בדוח הבא" not in " ".join(str(value) for value in view.values())
    after_a_fall = sc.build_candidate_view(candidate(comparison(), reaction=reaction_of(quarter=-0.05, year=-0.20),
                                                     guidance=guidance_of(**NEAR)))
    assert after_a_fall["note"] == sc.LOWER_HE


def test_a_range_that_is_all_under_the_reported_quarter_is_still_type_1():
    whole = guidance_of(change=-4.0, low=-6.0, top=-2.0, breaks=True)
    assert candidate(comparison(), guidance=whole)["reason"] == sc.GUIDANCE_FALL
    # and so is a range whose top is the reported quarter itself: it aims no higher
    assert candidate(comparison(), guidance=guidance_of(change=-2.0, low=-4.0, top=0.0, breaks=True))["reason"] == sc.GUIDANCE_FALL


def test_a_range_around_the_quarter_is_not_the_slower_guidance_whatever_the_growth_over_a_year_earlier():
    # not inferred: whether single-digit growth over a year earlier decides here too is a question for Guy
    out = candidate(comparison(), guidance=guidance_of(**NEAR | {"year_ago": 6.3}))
    assert (out["status"], out["reason"]) == (sc.UNDECIDED, sc.GUIDANCE_NEAR)
    # and a result that claims both is believed for neither emphasis: the block beside it shows none
    out = candidate(comparison(), guidance=guidance_of(**NEAR | {"year_ago": 6.3, "slows": True}))
    assert (out["status"], out["reason"]) == (sc.UNDECIDED, sc.GUIDANCE_NEAR)


def test_a_weak_report_and_rising_expenses_come_before_a_range_around_the_quarter():
    near = guidance_of(**NEAR)
    assert candidate(comparison(start=7, end=6), guidance=near)["reason"] == sc.STAGE_DROP
    assert candidate(comparison(efficiency=(0.7, 0.9)), guidance=near)["reason"] == sc.EXPENSES_ROSE
    # a company at the start of its road: the range is written and nothing is decided
    early = comparison(start=3, end=3, growth=80.0, net=(-10.0, -40.0), efficiency=(2.0, 3.0))
    out = candidate(early, guidance=near)
    assert (out["status"], out["reason"], out["strong_report"]) == (sc.UNDECIDED, sc.GUIDANCE_NEAR, False)
    assert "asks_market" not in out and "market" not in out
    # and the line survives the last check of the page, beside the reading of a company at the start
    early_reading = {"comparisons": [{"basis": "quarter", "stage": {"from": 3, "to": 3, "from_min": None}}]}
    shown = sc.build_candidate_view(out)
    reaction_view = {"status": "ok", "change": shown["reaction"]["change"], "direction": "down",
                     "before": [{"key": w["key"], "change": w["change"], "direction": w["direction"]} for w in shown["before"]]}
    kept = sc.clean_candidate_view(copy.deepcopy(shown), reaction_view, shown_of(near), early_reading)
    assert kept is not None and kept["reason"] == sc.GUIDANCE_NEAR and "שנראה חזק" not in kept["text"]
    assert kept == shown and "asks_market" not in kept and "market" not in kept
    assert candidate(early, reaction=reaction_of(change=0.3), guidance=near) is None


@pytest.mark.parametrize("edit", [
    {"near": False}, {"low": -4.2, "top": -0.3, "near": True}, {"change": 0.2}, {"floor": True}, {"low": float("nan")},
])
def test_a_range_is_around_the_quarter_only_when_its_own_numbers_say_so(edit):
    out = candidate(comparison(), guidance=guidance_of(**NEAR | edit))
    assert out is None or out["reason"] != sc.GUIDANCE_NEAR


def test_the_line_about_a_range_needs_both_the_rule_and_the_block_on_the_page():
    result, block = guidance_of(**NEAR), shown_of(guidance_of(**NEAR))
    assert sc._near_reported(result, block)["reason"] == sc.GUIDANCE_NEAR
    assert sc._near_reported(result | {"near_reported": False}, block) is None
    assert sc._near_reported(result, block | {"near": False}) is None
    assert sc._near_reported(result, block | {"flag": True}) is None and sc._near_reported(result, None) is None


def test_a_stored_line_about_a_range_needs_that_range_beside_it():
    view, reaction, beside, reading = kind("near")
    assert beside["near"] is True and (view["low"], view["top"]) == ("4.2%", "4.0%")
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, beside, reading) == view
    for guidance in (None, {"status": "none"}, beside | {"near": False}, beside | {"flag": True}, beside | {"floor": True},
                     beside | {"range": None}, beside | {"range": beside["range"] | {"top": {"change": "4.1%", "direction": "up"}}},
                     beside | {"range": beside["range"] | {"top": {"change": "4.0%", "direction": "down"}}},
                     beside | {"range": beside["range"] | {"low": {"change": "4.2%", "direction": "up"}}}):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    for edit in ({"low": "4.3%"}, {"top": HOSTILE}, {"low": None}, {"top": "4"}):
        assert sc.clean_candidate_view(copy.deepcopy(view) | edit, reaction, beside, reading) is None
    # the other lines about the guidance cannot stand beside it either
    fall, fall_reaction, _, fall_reading = kind("fall")
    assert sc.clean_candidate_view(copy.deepcopy(fall), fall_reaction, beside, fall_reading) is None
    lower, lower_reaction, lower_beside, lower_reading = kind("lower")
    assert sc.clean_candidate_view(copy.deepcopy(lower), lower_reaction, lower_beside, lower_reading) == lower
    as_near = beside | {"change": lower_beside["change"]}
    assert sc.clean_candidate_view(copy.deepcopy(lower), lower_reaction, as_near, lower_reading) is None
    none_found, _, _, _ = kind("undecided")
    assert sc.clean_candidate_view(copy.deepcopy(none_found), reaction, beside, reading) is None


def test_a_floor_under_the_quarter_is_not_a_guidance_that_fell():
    out = candidate(comparison(), guidance=guidance_of(change=-9.0, growth=5.0, floor=True))
    assert (out["status"], out["reason"], out["guidance"]) == (sc.UNDECIDED, sc.NONE_FOUND, sc.READ)


def test_guidance_in_order_and_expenses_that_rose_faster_than_revenue():
    out = candidate(comparison(start=5, end=6, efficiency=(0.8012, 0.8449)), guidance=guidance_of())
    assert (out["status"], out["reason"], out["was"], out["now"]) == (sc.UNDECIDED, sc.EXPENSES_ROSE, 80.1, 84.5)
    view = sc.build_candidate_view(out)
    assert view["lead"] + view["join"] + view["title"] == "ההוצאות עלו מהר יותר מההכנסות, ולכן אי אפשר להכריע לשורט"
    assert "וההוצאות עלו מ-80.1 ל-84.5 דולר על כל 100 דולר הכנסות." in view["text"]
    assert view["note"] == "זה יכול להיות גם מימוש רווחים אחרי העלייה. ייתכן שיש סיבה נוספת בחדשות או בשיחת המשקיעים."
    after_a_fall = sc.build_candidate_view(candidate(comparison(start=5, end=6, efficiency=(0.8012, 0.8449)),
                                                     reaction=reaction_of(quarter=-0.05, year=-0.20), guidance=guidance_of()))
    assert after_a_fall["note"] == "ייתכן שיש סיבה נוספת בחדשות או בשיחת המשקיעים."
    # expenses alone never make a short candidate (Guy, 20.12.2026), however far they rose
    far = candidate(comparison(efficiency=(0.5, 0.95)), guidance=guidance_of())
    assert (far["status"], far["reason"]) == (sc.UNDECIDED, sc.EXPENSES_ROSE)
    # expenses that rounded to the same figure did not rise
    assert candidate(comparison(efficiency=(0.8012, 0.8014)), guidance=guidance_of())["reason"] == sc.NONE_FOUND
    assert candidate(comparison(efficiency=(None, 0.9)), guidance=guidance_of())["reason"] == sc.NONE_FOUND


@pytest.mark.parametrize("guidance, state, lead", [
    (guidance_of(), sc.READ, "לא נמצאה סיבה לירידה בדוח או בצפי"),
    ({"status": g.NONE}, sc.NOT_GIVEN, "לא נמצאה סיבה לירידה בדוח, ולא נמצא צפי לרבעון הבא"),
    (None, sc.NOT_CHECKED, "לא נמצאה סיבה לירידה בדוח, והצפי לרבעון הבא לא נבדק"),      # a bank: nothing is read
    ({"status": g.UNCLEAR}, sc.NOT_CHECKED, "לא נמצאה סיבה לירידה בדוח, והצפי לרבעון הבא לא נבדק"),
    ({"status": g.UNAVAILABLE}, sc.NOT_CHECKED, "לא נמצאה סיבה לירידה בדוח, והצפי לרבעון הבא לא נבדק"),
    ({"status": g.UNCHECKED, "change_pct": -9.0, "breaks_growth": True}, sc.NOT_CHECKED,
     "לא נמצאה סיבה לירידה בדוח, והצפי לרבעון הבא לא נבדק"),
])
def test_no_reason_found_is_said_and_no_reason_is_made_up(guidance, state, lead):
    out = candidate(comparison(), guidance=guidance)
    assert (out["status"], out["reason"], out["guidance"]) == (sc.UNDECIDED, sc.NONE_FOUND, state)
    view = sc.build_candidate_view(out)
    assert view["title"] == "אי אפשר להכריע לשורט" and view["lead"] == lead


@pytest.mark.parametrize("shown", [None, {"status": "unclear"}, {"status": "unchecked"}, {"status": "none"}, "found",
                                    {"status": "found", "flag": False, "change": {"change": "9.2%", "direction": "down"}}])
def test_a_figure_the_guidance_block_does_not_show_is_never_the_reason(shown):
    # the result says "9.2% lower, breaks the growth", and the block on the page could not write it or does not emphasise it
    broken = guidance_of(change=-9.21, breaks=True)
    out = candidate(comparison(), guidance=broken, shown=shown)
    assert (out["status"], out["reason"], out["guidance"]) == (sc.UNDECIDED, sc.NONE_FOUND, sc.NOT_CHECKED)
    weak = comparison(start=6, end=6, growth=-13.2)
    assert candidate(weak, reaction=reaction_of(change=0.2), guidance=guidance_of(change=52.9), shown=shown) is None


def test_the_note_of_an_undecided_fall_names_profit_taking_only_after_a_climb():
    fell_before = sc.build_candidate_view(candidate(comparison(), reaction=reaction_of(quarter=-0.05, year=-0.30)))
    rose_before = sc.build_candidate_view(candidate(comparison(), reaction=reaction_of(quarter=-0.05, year=0.004)))
    assert fell_before["note"] == sc.UNDECIDED_HE and "מימוש" not in fell_before["note"]
    assert rose_before["note"] == sc.AFTER_A_RISE_HE      # any climb, there is no threshold


def test_a_weak_report_and_a_rise_is_not_a_candidate_only_when_the_guidance_is_above_the_quarter():
    weak = comparison(start=6, end=6, growth=-13.2)
    out = candidate(weak, reaction=reaction_of(change=0.244), guidance=guidance_of(change=52.95, growth=-13.2))
    assert (out["status"], out["reason"], out["rise_pct"]) == (sc.NOT_A_CANDIDATE, sc.GUIDANCE_EXPLAINS, 52.95)
    # Lululemon, December 2026: the holiday quarter guided 31.4% above the autumn one and 15.4% under last year's
    seasonal = guidance_of(change=31.4, growth=-8.7, year_ago=-15.4)
    for guidance in (None, {"status": g.NONE}, guidance_of(change=-3.0), guidance_of(change=0.04), seasonal,
                     guidance_of(change=31.4, year_ago=None), guidance_of(change=31.4, year_ago=0.0),
                     guidance_of(change=31.4, floor=True),
                     guidance_of(change=6.0, slows=True, year_ago=2.0, growth=30.0)):
        assert candidate(weak, reaction=reaction_of(change=0.244), guidance=guidance) is None   # that is the test of step 4


def test_a_rise_with_a_guidance_that_points_down_and_an_unchanged_close_after_a_weak_report_say_nothing():
    assert candidate(comparison(), reaction=reaction_of(change=0.07), guidance=guidance_of(change=-9.0, breaks=True)) is None
    assert candidate(comparison(start=6, end=5), reaction=reaction_of(change=0.0)) is None
    assert candidate(comparison(start=6, end=5), reaction=reaction_of(change=-0.00001)) is None    # shown as 0.0%: no direction
    # a report that is not weak and a close that did not fall is its own line (tests/test_no_sign.py)
    assert candidate(comparison(), reaction=reaction_of(change=0.0))["reason"] == sc.NO_SIGN
    assert sc.build_candidate_view(candidate(comparison(), reaction=reaction_of(change=0.0)) | {"reaction": -0.05}) is None


def test_there_is_no_threshold_for_the_size_of_the_fall():
    out = candidate(comparison(), reaction=reaction_of(change=-0.003), guidance=guidance_of(change=-1.0, breaks=True))
    assert out["status"] == sc.TYPE_1
    assert sc.build_candidate_view(out)["text"].startswith("המניה ירדה 0.3% אחרי דוח שנראה חזק")


@pytest.mark.parametrize("end", [1, 2, 3])
def test_a_company_valued_on_expectations_is_type_1_only_through_its_own_guidance(end):
    first = min(end, 2)                 # a year ago it was still before its revenue
    early = comparison(start=first, end=end, growth=80.0, net=(-10.0, -40.0), efficiency=(2.0, 3.0))
    waits = (sc.UNDECIDED, sc.EXPECTATIONS, None, end)
    def said(out):
        return out["status"], out["reason"], out["market"], out["stage"]
    # a deeper loss and rising expenses are not a weak report: the market decides, and it is not known
    assert said(candidate(early, guidance=NOT_GIVEN)) == waits and said(candidate(early, guidance=guidance_of())) == waits
    assert said(candidate(early, guidance=guidance_of(change=0.0))) == waits
    assert said(candidate(early, guidance=guidance_of(change=-0.04))) == waits           # written as 0.0%: not under the quarter
    # "the company lowered it = type 1; it did not = the market". A guidance nobody read is not known to be either:
    # the page stays as it was, in every market. So does a floor ("at least") under the quarter
    for unread in (None, {"status": g.UNCLEAR}, {"status": g.UNAVAILABLE}, {"status": "no_announcement"}, {"status": "x"},
                   guidance_of(change=float("nan")), guidance_of(change=-20.0, growth=None, floor=True)):
        for market in (None, *sc.MARKETS):
            assert candidate(early, guidance=unread, market=market) is None
    assert candidate(early, guidance=NOT_GIVEN, shown={"status": "unclear"}) is None     # the page does not show what was read
    assert candidate(early, guidance=guidance_of(), shown=None) is None
    # a stage a year ago that is not known may have been a higher one; at stage 3 a year ago as well the method holds
    # every loss whose expenses did not improve (Intel, revenue 0.2% up); and a revenue that fell is not rising demand.
    # There the page says what it said before step 4, which is nothing
    assert candidate(comparison(start=None, end=end, growth=80.0)) is None
    assert candidate(comparison(start=None, end=end, growth=-20.0)) is None
    for growth in (80.0, 31.5, 0.2, None, -9.3):
        assert candidate(comparison(start=3, end=end, growth=growth, net=(-10.0, -40.0))) is None
    assert candidate(comparison(start=3, end=end, growth=31.5, net=(2.5, -91.9))) is None
    assert candidate(comparison(start=first, end=end, growth=-20.0)) is None
    assert candidate(comparison(start=first, end=end, growth=-0.06)) is None
    assert said(candidate(comparison(start=first, end=end, growth=-0.04), guidance=NOT_GIVEN)) == waits      # written as 0.0%
    assert said(candidate(comparison(start=first, end=end, growth=None), guidance=NOT_GIVEN)) == waits      # as on a real page
    # a rise waits for the test of a run, a later slice
    assert candidate(early, reaction=reaction_of(change=0.3), guidance=guidance_of(change=50.0)) is None
    assert candidate(early, reaction=reaction_of(change=0.3), guidance=guidance_of(change=-12.0, breaks=True)) is None
    out = candidate(early, guidance=guidance_of(change=-12.0, breaks=True, growth=80.0))
    assert (out["status"], out["reason"], out["strong_report"]) == (sc.TYPE_1, sc.GUIDANCE_FALL, False)
    assert "asks_market" not in out and "market" not in out
    # before revenue, or with too little of it to measure growth: a guidance under the quarter is written, and nothing is decided
    lower = candidate(early, guidance=guidance_of(change=-20.0, growth=None))
    assert (lower["status"], lower["reason"], lower["growth_pct"]) == (sc.UNDECIDED, sc.GUIDANCE_LOWER, None)
    assert "asks_market" not in lower and "market" not in lower             # as it always stood, with no choice under it
    unknown = candidate(comparison(start=None, end=end, growth=80.0), guidance=guidance_of(change=-20.0, growth=None))
    assert (unknown["status"], unknown["reason"]) == (sc.UNDECIDED, sc.GUIDANCE_LOWER) and "asks_market" not in unknown


@pytest.mark.parametrize("end", [1, 2, 3])
@pytest.mark.parametrize("market, status", [(sc.BULL, sc.NOT_A_CANDIDATE), (sc.CORRECTION, sc.UNDECIDED),
                                            (sc.WEAK, sc.TYPE_2), (sc.CRISIS, sc.TYPE_2), (None, sc.UNDECIDED)])
def test_the_market_decides_for_a_company_valued_on_expectations(end, market, status):
    early = comparison(start=min(end, 2), end=end, growth=80.0, net=(-10.0, -40.0), efficiency=(2.0, 3.0))
    for start in (1, 2):
        came = comparison(start=start, end=end, growth=80.0, net=(-10.0, -40.0), efficiency=(2.0, 3.0))
        for guidance in (NOT_GIVEN, guidance_of(), guidance_of(change=50.0)):
            out = candidate(came, guidance=guidance, market=market)
            assert (out["status"], out["reason"], out["market"], out["stage"]) == (status, sc.EXPECTATIONS, market, end)
            assert out["asks_market"] is True and out["strong_report"] is False
            # the same report of a company that stood at stage 3 a year ago as well: no market says anything
            assert candidate(comparison(start=3, end=end, growth=80.0, net=(-10.0, -40.0), efficiency=(2.0, 3.0)),
                             guidance=guidance, market=market) is None
            # a rise, or a day that did not move, says nothing in any market
            assert candidate(came, reaction=reaction_of(change=0.3), guidance=guidance, market=market) is None
            assert candidate(came, reaction=reaction_of(change=3.0), guidance=guidance, market=market) is None
            assert candidate(came, reaction=reaction_of(change=0.0), guidance=guidance, market=market) is None
    # after a fall, guidance that breaks the growth assumption comes before the market: "a strong market does not cancel type 1"
    broke = candidate(early, guidance=guidance_of(change=-12.0, breaks=True, growth=80.0), market=market)
    assert (broke["status"], broke["reason"]) == (sc.TYPE_1, sc.GUIDANCE_FALL) and "asks_market" not in broke
    # a guidance under the quarter, or a range around it, keeps its own line in every market, with no choice under it:
    # whether such a company is then type 1 or type 2 is not decided here
    for under, reason in ((guidance_of(change=-20.0, growth=None), sc.GUIDANCE_LOWER), (guidance_of(change=-20.0, growth=5.0), sc.GUIDANCE_LOWER),
                          (guidance_of(**NEAR), sc.GUIDANCE_NEAR)):
        out = candidate(early, guidance=under, market=market)
        assert (out["status"], out["reason"]) == (sc.UNDECIDED, reason)
        assert "stage" not in out and "asks_market" not in out and "market" not in out
        assert out == candidate(early, guidance=under)
    # where the value does not rest on expectations as far as the report can say, the market changes nothing
    for other in (comparison(start=None, end=end, growth=80.0), comparison(start=min(end, 2), end=end, growth=-9.3),
                  comparison(start=3, end=end, growth=0.2)):
        assert candidate(other, market=market) is None
        left = candidate(other, guidance=guidance_of(change=-20.0, growth=None), market=market)
        assert (left["status"], left["reason"]) == (sc.UNDECIDED, sc.GUIDANCE_LOWER) and "asks_market" not in left


@pytest.mark.parametrize("market", sc.MARKETS)
def test_the_market_says_nothing_of_a_company_past_the_start(market):
    # the last one made a profit a year ago: wherever it stood then, it was above the stages of expectations
    was_above = comparison(start=None, end=3, growth=40.0, net=(50.0, -20.0))
    was_above["stage"]["from_at_least"] = 6
    for c, guidance in ((comparison(), guidance_of()), (comparison(start=6, end=5), None), (comparison(start=6, end=3), None),
                        (comparison(start=4, end=3, growth=-84.2), {"status": g.NONE}), (comparison(start=None, end=None), None),
                        (was_above, None)):
        for reaction in (reaction_of(), reaction_of(change=0.057)):
            plain = candidate(c, reaction=reaction, guidance=guidance)
            assert candidate(c, reaction=reaction, guidance=guidance, market=market) == plain
            assert plain is None or "asks_market" not in plain


def test_a_company_that_fell_to_an_early_stage_is_not_at_the_start_of_its_road():
    # Hims and Hers, November 2026: from stage 6 to stage 3. The report is the reason, before any guidance is read
    fell = comparison(start=6, end=3, growth=40.0, net=(50.0, -20.0))
    out = candidate(fell, guidance=guidance_of(change=-0.6, breaks=True))
    assert (out["status"], out["reason"], out["from"], out["to"]) == (sc.TYPE_1, sc.STAGE_DROP, 6, 3)
    assert candidate(comparison(start=4, end=3, growth=-84.2, net=(-2176.0, -567.0)))["reason"] == sc.STAGE_DROP
    # and when it rose after such a report (AMC, May 2021) there is no line: that is the test of step 4
    assert candidate(comparison(start=4, end=3, growth=-84.2), reaction=reaction_of(change=0.057), guidance={"status": g.NONE}) is None


def test_a_report_that_cannot_be_placed_says_nothing_unless_it_shows_a_plain_sign():
    unplaced = comparison(start=None, end=None, growth=25.0)
    assert candidate(unplaced, guidance=guidance_of(change=-9.0, breaks=True)) is None
    assert candidate(comparison(start=None, end=None, growth=-25.0))["reason"] == sc.REVENUE_FELL


def test_a_report_that_stood_still_is_never_called_strong():
    out = candidate(comparison(start=6, end=6, growth=4.0), guidance=guidance_of(change=-2.0, growth=12.0, breaks=True))
    assert out["status"] == sc.TYPE_1 and out["strong_report"] is False
    assert sc.build_candidate_view(out)["text"].startswith("המניה ירדה 12.0% ביום התגובה, והצפי")
    assert candidate(comparison(start=7, end=7))["strong_report"] is True
    assert candidate(comparison(start=None, end=6))["strong_report"] is False


@pytest.mark.parametrize("reaction", [
    None, {}, {"status": "waiting"}, {"status": "no_prices"}, {"status": "disputed"}, {"status": "ok"},
    {"status": "ok", "change": None}, {"status": "ok", "change": float("nan")}, {"status": "ok", "change": "-0.2"},
    {"status": "ok", "change": True}, {"status": "ok", "change": -0.2},                       # no filing: which results is it about?
    {"status": "ok", "change": -0.2, "filing": "x"},
])
def test_without_a_measured_reaction_there_is_no_line(reaction):
    assert candidate(comparison(start=6, end=5), reaction=reaction) is None


def test_the_reaction_and_the_report_must_be_about_the_same_results():
    weak = comparison(start=6, end=5)
    # the reaction was measured on an announcement of the next quarter, and the page still reads the older report
    newer = reaction_of(filing={"filing_date": "2026-11-20"})
    assert candidate(weak, reaction=newer) is None
    announced = {"comparison": weak}
    first = {"comparisons": [{"basis": "announced"}, {"basis": "quarter"}]}
    out = candidate(None, reaction=newer, reading=first, announced=announced)
    assert (out["status"], out["basis"]) == (sc.TYPE_1, "announced")
    # the page reads the announced quarter, and the reaction is still of the older results
    assert candidate(None, reaction=reaction_of(), reading=first, announced=announced) is None
    # a reaction measured from the report itself is about that report
    assert candidate(weak, reaction=reaction_of(basis="report", filing={"filing_date": "2026-11-20"}))["status"] == sc.TYPE_1


def test_the_page_must_show_a_comparison():
    weak = comparison(start=6, end=5)
    assert sc.build_candidate(reaction_of(), None, None, None, None, None, FILING) is None
    assert sc.build_candidate(reaction_of(), None, None, {"comparisons": []}, {"comparisons": {"quarter": weak}}, None, FILING) is None
    assert sc.build_candidate(reaction_of(), None, None, READING, {"comparisons": {}}, None, FILING) is None


@pytest.mark.parametrize("guidance", [
    guidance_of(change=float("nan"), breaks=True), guidance_of(change=3.0, breaks=True),     # a flag its own number does not carry
    guidance_of(slows=True, year_ago=None), guidance_of(slows=True, year_ago=14.0),
])
def test_guidance_is_a_reason_only_when_its_own_numbers_say_so(guidance):
    out = candidate(comparison(), guidance=guidance)
    assert (out["status"], out["reason"]) == (sc.UNDECIDED, sc.NONE_FOUND)


def test_a_bank_has_no_guidance_block_and_the_report_still_speaks():
    assert candidate(comparison(start=7, end=6), guidance=None)["reason"] == sc.STAGE_DROP


# ---------- the words ----------

def view_of(c=None, **kwargs):
    return sc.build_candidate_view(candidate(comparison() if c is None else c, **kwargs))


def test_the_sentence_of_each_report_reason_and_what_cancels_it():
    stage = view_of(comparison(start=6, end=5, growth=12.0))
    assert stage["lead"] == "הדוח מסביר את הירידה" and stage["title"] == "מועמדת לשורט, סוג 1 (דוח או צפי חלשים)"
    assert stage["text"].startswith("המניה ירדה 12.0% ביום התגובה, והחברה ירדה משלב 6 לשלב 5.")
    assert stage["note"] == "סיווג בלבד, לא כניסה לעסקה. כשדוח מחזיר את החברה לשלב שממנו ירדה הוא מתבטל."
    revenue = view_of(comparison(start=6, end=6, growth=-4.26))
    assert revenue["text"].startswith("המניה ירדה 12.0% ביום התגובה, וההכנסות ירדו ב-4.3% מול הרבעון המקביל אשתקד.")
    assert revenue["note"] == "סיווג בלבד, לא כניסה לעסקה. כשדוח או צפי מחזירים את הצמיחה הוא מתבטל."
    loss = view_of(comparison(start=None, end=4, net=(20.0, -5.0)))
    assert loss["text"].startswith("המניה ירדה 12.0% ביום התגובה, והחברה עברה מרווח נקי להפסד נקי.")
    assert loss["note"] == "סיווג בלבד, לא כניסה לעסקה. כשדוח מחזיר את החברה לרווח נקי הוא מתבטל."


@pytest.mark.parametrize("basis, against", [("year_to_date", "מול התקופה המקבילה אשתקד"), ("annual", "מול השנה הקודמת")])
def test_the_comparison_is_named_as_the_page_names_it(basis, against):
    view = view_of(comparison(start=6, end=6, growth=-7.0), reading={"comparisons": [{"basis": basis}]})
    assert f"וההכנסות ירדו ב-7.0% {against}." in view["text"]


def test_results_that_were_only_announced_are_called_results():
    newer, first = reaction_of(filing={"filing_date": "2026-11-20"}), {"comparisons": [{"basis": "announced"}]}
    weak = view_of(None, reaction=newer, reading=first, announced={"comparison": comparison(start=6, end=5)})
    assert weak["lead"] == "התוצאות מסבירות את הירידה"
    strong = view_of(None, reaction=newer, reading=first, announced={"comparison": comparison()})
    assert strong["lead"] == "לא נמצאה סיבה לירידה בתוצאות, והצפי לרבעון הבא לא נבדק"
    assert strong["text"].startswith("המניה ירדה 12.0% אחרי תוצאות שנראות חזקות.")


@pytest.mark.parametrize("quarter, year, said", [
    (0.031, -0.2, " ברבעון הקודם המניה עלתה 3.1%, וב-12 החודשים האחרונים ירדה 20.0%."),
    (0.0, 1.296, " ברבעון הקודם המניה כמעט לא זזה, וב-12 החודשים האחרונים עלתה 129.6%."),
    (None, 0.5, " ב-12 החודשים האחרונים המניה עלתה 50.0%."),
    (-0.1, None, " ברבעון הקודם המניה ירדה 10.0%."),
    (None, None, ""),
])
def test_what_came_before_the_reaction_is_always_beside_it(quarter, year, said):
    view = view_of(comparison(start=6, end=5), reaction=reaction_of(quarter=quarter, year=year))
    assert view["text"] == "המניה ירדה 12.0% ביום התגובה, והחברה ירדה משלב 6 לשלב 5." + said


WEAK = comparison(start=6, end=6, growth=-13.2)
# every kind of line: (the comparison, the guidance, the reaction)
# a year ago the company had no revenue, so there is no growth to measure: as the page reads Rivian or Archer
EARLY = comparison(start=1, end=3, growth=None, net=(-10.0, -40.0), efficiency=(None, 3.0))
STAGE_3_FELL = comparison(start=3, end=3, growth=-84.2, net=(-2176.3, -567.2), efficiency=(1.9, 3.9))      # AMC, Q1 2021
KINDS = {
    "no_sign": (comparison(), guidance_of(), reaction_of(change=0.07)),
    "no_sign_flat": (comparison(start=7, end=7, growth=0.0), NOT_GIVEN, reaction_of(change=0.0)),
    "stage": (comparison(start=6, end=5), None, reaction_of()),
    "revenue": (comparison(start=6, end=6, growth=-4.26), None, reaction_of()),
    "loss": (comparison(start=None, end=4, net=(20.0, -5.0)), None, reaction_of()),
    "fall": (comparison(), guidance_of(change=-9.21, breaks=True), reaction_of()),
    "slower": (comparison(), guidance_of(change=4.0, slows=True, year_ago=6.3, growth=36.2), reaction_of()),
    "lower": (comparison(start=5, end=6, growth=5.0), guidance_of(change=-9.0, growth=5.0), reaction_of()),
    "lower_unknown": (comparison(start=2, end=3), guidance_of(change=-9.0, growth=None), reaction_of()),
    "near": (comparison(), guidance_of(**NEAR), reaction_of()),
    "expenses": (comparison(efficiency=(0.7, 0.9)), guidance_of(), reaction_of()),
    "expenses_lower": (comparison(growth=5.0, efficiency=(0.7, 0.9)), guidance_of(change=-9.0, growth=5.0), reaction_of()),
    "expenses_floor": (comparison(efficiency=(0.7, 0.9)), guidance_of(change=-5.0, floor=True), reaction_of()),
    "expenses_hair": (comparison(efficiency=(0.7, 0.9)), guidance_of(change=-0.047), reaction_of()),
    "undecided_hair": (comparison(), guidance_of(change=-0.047), reaction_of()),
    "lower_flat": (comparison(start=5, end=6, growth=5.0), guidance_of(change=-9.0, growth=-0.04), reaction_of()),
    "undecided": (comparison(), guidance_of(), reaction_of()),
    # the guidance for the full year beside the line: said as it is, and only one under the year before has a line of its own
    "undecided_year": (comparison(), NOT_GIVEN | {"year": year_shown(0.15, previous=0.0882)}, reaction_of()),
    "undecided_year_floor": (comparison(), guidance_of(year=year_shown(6.8, floor=True)), reaction_of()),
    "undecided_year_around": (comparison(), NOT_GIVEN | {"year": year_shown(3.9, 4.2)}, reaction_of()),
    "year_lower": (comparison(), NOT_GIVEN | {"year": year_shown(3.9, previous=4.02)}, reaction_of()),
    "year_lower_read": (comparison(), guidance_of(year=year_shown(3.8, 4.0, previous=4.02)), reaction_of()),
    "no_sign_year": (comparison(), NOT_GIVEN | {"year": year_shown(4.756)}, reaction_of(change=0.07)),
    "no_sign_both": (comparison(), guidance_of(year=year_shown(4.0)), reaction_of(change=0.07)),
    "no_guidance": (comparison(), {"status": g.NONE}, reaction_of()),
    "unchecked": (comparison(start=6, end=6, growth=3.0), None, reaction_of()),
    "explains": (WEAK, guidance_of(change=52.9, growth=-13.2), reaction_of(change=0.2)),
    # a company whose value rests on expectations, after a fall, under each state of the market
    "early_unknown": (EARLY, NOT_GIVEN, reaction_of()),
    "early_unknown_guided": (EARLY, guidance_of(change=50.0), reaction_of()),
    "early_bull": (EARLY, guidance_of(), reaction_of()),
    "early_correction": (EARLY, {"status": g.NONE}, reaction_of()),
    "early_weak": (EARLY, NOT_GIVEN, reaction_of()),
    "early_weak_lower": (EARLY, guidance_of(change=-20.0, growth=None), reaction_of()),
    "early_weak_near": (EARLY, guidance_of(**NEAR), reaction_of()),
    "early_crisis": (EARLY, guidance_of(), reaction_of()),
    # a guidance under the quarter that a bull market does not clear
    "early_bull_lower": (EARLY, guidance_of(change=-20.0, growth=None), reaction_of()),
    "early_correction_near": (EARLY, guidance_of(**NEAR), reaction_of()),
    # a share that at least doubled after a weak report, under each answer about the news
    "run_unknown": (WEAK, NOT_GIVEN, run_of()),
    "run_no_reason": (WEAK, NOT_GIVEN, run_of()),
    "run_reason": (WEAK, guidance_of(change=-3.0, growth=None), run_of(change=-0.0)),
    "run_at_the_start": (STAGE_3_FELL, NOT_GIVEN, run_of(rise=1.0, days=1, peak_day="2021-05-10", change=-0.02,
                                                         after={"last_close": 19.02, "last_day": "2021-05-10"})),   # still at its highest close
}
NEWS_OF_KIND = {"run_no_reason": sc.NO_NEWS, "run_reason": sc.HAS_NEWS, "run_at_the_start": sc.NO_NEWS}
MARKET_OF_KIND = {"early_bull": sc.BULL, "early_correction": sc.CORRECTION, "early_weak": sc.WEAK, "early_weak_lower": sc.WEAK,
                  "early_weak_near": sc.WEAK, "early_crisis": sc.CRISIS, "early_bull_lower": sc.BULL,
                  "early_correction_near": sc.CORRECTION}


def kind(name):
    """(the line, the reaction block, the guidance block, the report reading) of one kind, as they stand on a page."""
    c, guidance, reaction = KINDS[name]
    view = view_of(c, guidance=guidance, reaction=reaction, market=MARKET_OF_KIND.get(name), news=NEWS_OF_KIND.get(name))
    size, direction = format_move(reaction["change"])
    shown_reaction = {"status": "ok", "change": size, "direction": direction, "day": "07.05.2021", "close": "9.51",
                      "before": [{"key": w["key"], **dict(zip(("change", "direction"), format_move(w["change"])))}
                                 for w in reaction["before"]]}
    return view, shown_reaction, shown_of(guidance), reading_of(c)


def test_the_words_keep_the_rules_of_the_page():
    views = {name: kind(name)[0] for name in KINDS}
    assert {v["status"] for v in views.values()} == sc.STATUSES
    assert {v["reason"] for v in views.values()} == set().union(*sc.REASONS.values())
    for name, view in views.items():
        said = " ".join(str(view[key]) for key in ("title", "lead", "text", "note") if view[key])
        assert not any(word in said for word in FORBIDDEN_WORDS)       # a classification by the method, never advice
        assert "—" not in said and "–" not in said and "להיכנס" not in said and "None" not in said
        assert not view["lead"].endswith(".") and not view["title"].endswith(".") and view["text"].endswith(".")
        assert "מועמדת לשורט" in view["title"] or view["status"] == sc.UNDECIDED
        # what cancels it comes with every candidate of either type, and with nothing else
        cancels = (view["note"] or "").startswith(sc.NOT_AN_ENTRY_HE + " כש") and view["note"].endswith(" הוא מתבטל.")
        assert cancels == (view["status"] in (sc.TYPE_1, sc.TYPE_2))
        # the choice of the market is offered under the line that the market decides, and under no other
        assert view.get("asks_market", False) == (view["reason"] == sc.EXPECTATIONS)
        assert ("market" in view) == ("asks_market" in view)
        # and the choice of the news under the line of a run, and under no other
        assert view.get("asks_news", False) == (view["reason"] == sc.RUN) and ("news" in view) == ("asks_news" in view)
        if view["reason"] == sc.RUN:
            assert view["news"] == NEWS_OF_KIND.get(name) and view["status"] == sc.BY_NEWS[view["news"]]
            assert "מצב השוק" not in said and "הפסד" not in said and ("ימי מסחר" in said or "ביום מסחר אחד" in said)
        if view["reason"] == sc.EXPECTATIONS:
            assert view["stage"] == 3 and "הפסד" not in said and view["reaction"]["direction"] == "down"
            assert view["market"] == MARKET_OF_KIND.get(name)
            assert (sc.MARKET_LABELS_HE[view["market"]] in view["text"]) == (view["market"] is not None)
        else:
            assert "stage" not in view and "מצב השוק" not in said
    # a guidance under the quarter keeps its line whatever market was chosen
    for name, reason in (("early_bull_lower", sc.GUIDANCE_LOWER), ("early_weak_lower", sc.GUIDANCE_LOWER),
                         ("early_correction_near", sc.GUIDANCE_NEAR), ("early_weak_near", sc.GUIDANCE_NEAR)):
        assert (views[name]["status"], views[name]["reason"]) == (sc.UNDECIDED, reason)


def test_there_is_no_type_3_for_a_stock():
    # lesson 18: type 3 is a short on a correction of an index or a commodity ("I will not do such a thing on stocks"),
    # so the classification of a report holds no place for it, not even an empty one
    assert sc.STATUSES == {"type1", "type2", "undecided", "not_candidate"} and not hasattr(sc, "TYPES")
    assert all(kind(name)[0]["status"] in sc.STATUSES for name in KINDS)
    assert set(sc.BY_MARKET) == {None, *sc.MARKETS} and set(sc.BY_MARKET.values()) <= sc.STATUSES - {sc.TYPE_1}
    assert set(sc.MARKET_LABELS_HE) == set(sc.BY_MARKET)


@pytest.mark.parametrize("result", [None, {}, {"status": "type2", "reason": "x"}, {"status": sc.TYPE_1, "reason": sc.NONE_FOUND},
                                    {"status": sc.TYPE_1, "reason": sc.STAGE_DROP, "basis": "quarter", "reaction": 0.0},
                                    {"status": sc.TYPE_1, "reason": sc.STAGE_DROP, "basis": "other", "reaction": -0.1},
                                    {"status": sc.NOT_A_CANDIDATE, "reason": sc.GUIDANCE_EXPLAINS, "basis": "quarter",
                                     "reaction": 0.1, "rise_pct": 5.0, "weak": {}}])
def test_nothing_to_show_is_no_line(result):
    assert sc.build_candidate_view(result) is None


# ---------- the last check: the line against the blocks beside it (and a line read back from a saved analysis) ----------

@pytest.mark.parametrize("name", sorted(KINDS))
def test_a_line_comes_back_exactly_as_it_was_written(name):
    view, reaction, guidance, reading = kind(name)
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) == view


@pytest.mark.parametrize("name", sorted(KINDS))
def test_the_stored_sentences_are_never_printed_they_are_written_again(name):
    view, reaction, guidance, reading = kind(name)
    stored = copy.deepcopy(view) | {"title": HOSTILE, "lead": "Sell everything", "text": "<script>alert(1)</script>", "note": HOSTILE,
                                    "extra": HOSTILE}
    assert sc.clean_candidate_view(stored, reaction, guidance, reading) == view


@pytest.mark.parametrize("change", [
    lambda v: v.update(status="type2"), lambda v: v.update(status=["type1"]), lambda v: v.update(reason=sc.NONE_FOUND),
    lambda v: v.update(basis="x"), lambda v: v.update(basis="annual"),             # not the comparison the page shows first
    lambda v: v.update(reaction={"change": HOSTILE, "direction": "down"}),
    lambda v: v.update(reaction={"change": "12.0%", "direction": "up"}), lambda v: v.update(reaction="12.0%"),
    lambda v: v.update(reaction={"change": "13.0%", "direction": "down"}),            # not the reaction of the block above
    lambda v: v.update(before="x"), lambda v: v.update(before=[{"key": "quarter", "change": HOSTILE, "direction": "up"}]),
    lambda v: v.update(before=[{"key": "quarter", "change": "99.0%", "direction": "up"}]),   # not what the block above says
    lambda v: v.update(before=[{"key": "month", "change": "1.0%", "direction": "up"}]),
    lambda v: v.update(before=[v["before"][0], v["before"][0]]), lambda v: v.update(before=v["before"] * 2),
    lambda v: v.update(before=[]), lambda v: v.update(before=v["before"][:1]),        # the climb before it may not be left out
    lambda v: v.update({"from": 5, "to": 6}), lambda v: v.update({"from": 9}), lambda v: v.update({"to": True}),
    lambda v: v.update({"from": "6"}), lambda v: v.update({"from": 7, "to": 1}),      # not the stages the page shows
])
def test_a_line_that_was_changed_is_not_shown(change):
    view, reaction, guidance, reading = kind("stage")
    stored = copy.deepcopy(view)
    change(stored)
    assert sc.clean_candidate_view(stored, reaction, guidance, reading) is None


@pytest.mark.parametrize("block", [None, "x", 7, [], {}, {"status": "type1"}])
def test_anything_that_is_not_a_line_is_not_shown(block):
    _, reaction, guidance, reading = kind("fall")
    assert sc.clean_candidate_view(block, reaction, guidance, reading) is None


def test_looks_strong_is_read_from_the_page_never_from_the_stored_line():
    view, reaction, guidance, reading = kind("stage")
    assert sc.clean_candidate_view(copy.deepcopy(view) | {"strong_report": True}, reaction, guidance, reading) == view
    view, reaction, guidance, reading = kind("unchecked")              # a report that stood still at stage 6
    stored = copy.deepcopy(view) | {"strong_report": True}
    assert sc.clean_candidate_view(stored, reaction, guidance, reading) == view and "נראה חזק" not in view["text"]
    view, reaction, guidance, reading = kind("fall")                   # from stage 6 to 7
    assert sc.clean_candidate_view(copy.deepcopy(view) | {"strong_report": False}, reaction, guidance, reading) == view
    assert "אחרי דוח שנראה חזק" in view["text"]


@pytest.mark.parametrize("reading", [None, "x", {}, {"comparisons": []}, {"comparisons": ["quarter"]},
                                     {"comparisons": [{"basis": "announced", "stage": {"from": 6, "to": 5}}]}])
def test_without_the_report_reading_beside_it_the_line_is_not_shown(reading):
    view, reaction, guidance, _ = kind("stage")
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None


def found(change, direction, flag=False, year_ago=("40.0%", "up"), slower=False, floor=False):
    return {"status": "found", "flag": flag, "floor": floor, "change": {"change": change, "direction": direction},
            "year_ago": None if year_ago is None else {"change": year_ago[0], "direction": year_ago[1], "flag": slower}}


def test_a_line_about_the_guidance_needs_the_same_guidance_beside_it():
    view, reaction, _, reading = kind("fall")
    for guidance in (None, {"status": "none"}, {"status": "unchecked"}, found("9.2%", "down"), found("9.3%", "down", True),
                     found("9.2%", "up", True)):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    view, reaction, beside, reading = kind("slower")
    for guidance in (None, found("4.0%", "up", year_ago=("6.3%", "up")), found("4.0%", "up", year_ago=("6.4%", "up"), slower=True)):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    for edit in ({"growth": "9.9%"}, {"growth": HOSTILE}, {"year_ago": "6.4%"}, {"year_ago_direction": "down"}):
        assert sc.clean_candidate_view(copy.deepcopy(view) | edit, reaction, beside, reading) is None
    view, reaction, beside, reading = kind("lower")
    for guidance in (None, found("9.0%", "down", True), found("9.1%", "down"), found("9.0%", "down", floor=True)):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    for edit in ({"growth": "10.0%"}, {"growth": HOSTILE}, {"growth_direction": "flat"}, {"growth": None}):
        assert sc.clean_candidate_view(copy.deepcopy(view) | edit, reaction, beside, reading) is None


def test_a_line_that_found_no_reason_is_dropped_when_the_guidance_beside_it_speaks():
    view, reaction, beside, reading = kind("undecided")
    for guidance in (found("9.2%", "down", True), found("9.2%", "down"), found("4.0%", "up", year_ago=("6.3%", "up"), slower=True),
                     {"status": "none"}, None):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, found("9.2%", "down", floor=True), reading) == view
    for state in ("none", "unchecked", "x", None):
        assert sc.clean_candidate_view(copy.deepcopy(view) | {"guidance": state}, reaction, beside, reading) is None
    view, reaction, beside, reading = kind("no_guidance")
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, {"status": "unclear"}, reading) is None
    view, reaction, beside, reading = kind("expenses")
    for guidance in (found("9.2%", "down", True), found("4.0%", "up", year_ago=("6.3%", "up"), slower=True)):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None
    for edit in ({"was": "90.0", "now": "70.0"}, {"was": HOSTILE}, {"now": "x"}):
        assert sc.clean_candidate_view(copy.deepcopy(view) | edit, reaction, beside, reading) is None


def test_a_stored_not_a_candidate_line_needs_the_guidance_that_explains_beside_it():
    view, reaction, beside, reading = kind("explains")
    fell = reaction | {"change": "12.0%", "direction": "down"}
    assert sc.clean_candidate_view(copy.deepcopy(view), fell, beside, reading) is None
    for guidance in (found("52.9%", "down"), found("52.9%", "up", year_ago=("15.4%", "down")),      # the seasonal case
                     found("52.9%", "up", year_ago=None), found("52.9%", "up", floor=True), found("52.8%", "up"),
                     found("52.9%", "up", year_ago=("6.0%", "up"), slower=True), None):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None


@pytest.mark.parametrize("name, stage", [
    ("undecided", (6, 5)), ("expenses", (6, 5)), ("revenue", (7, 6)), ("fall", (6, 5)), ("lower", (6, 5)),   # a stage drop says it all
    ("undecided", (2, 2)), ("expenses", (2, 3)), ("revenue", (None, 3)), ("loss", (1, 2)), ("explains", (3, 3)),  # the start of the road
    ("undecided", (None, None)), ("expenses", (6, None)), ("fall", (None, None)), ("stage", (6, 6)), ("stage", (5, 6)),
])
def test_a_stored_line_must_be_one_the_rules_give_at_the_stage_on_the_page(name, stage):
    view, reaction, guidance, _ = kind(name)
    reading = {"comparisons": [{"basis": "quarter", "stage": {"from": stage[0], "to": stage[1]}}]}
    assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None


def test_without_the_reaction_block_the_line_is_not_shown():
    view, _, guidance, reading = kind("stage")
    for reaction in (None, {"status": "waiting"}, "x", {"status": "ok"}):
        assert sc.clean_candidate_view(copy.deepcopy(view), reaction, guidance, reading) is None


# ---------- the line on the page ----------

def cross(html: str) -> str | None:
    found = re.search(r'<section class="panel cross" id="candidate".*?</section>', html, re.S)
    return found.group(0) if found else None


def plain(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_the_line_stands_between_the_reaction_and_the_conclusions(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    shown = cross(html)
    assert 'data-status="type1" data-reason="guidance_fall"' in shown
    assert '<h2 class="say-label">סיווג לשורט</h2>' in shown
    assert '<p class="say-lead">הצפי שובר את הנחת הצמיחה: <mark>מועמדת לשורט, סוג 1 (דוח או צפי חלשים)</mark></p>' in shown
    assert ("המניה ירדה 10.0% אחרי דוח שנראה חזק, והצפי לרבעון הבא נמוך ב-16.9% מההכנסות של הרבעון שדווח. "
            "ברבעון הקודם המניה עלתה 25.0%, וב-12 החודשים האחרונים עלתה 25.0%.") in plain(shown)
    assert f'<p class="cross-note">{sc.NOT_AN_ENTRY_HE} {sc.RESTORES_GROWTH_HE}</p>' in shown and "<a " not in shown
    assert html.index('id="reaction"') < html.index('id="candidate"') < html.index('id="conclusions"') < html.index('id="reading"')
    # the report lines are still there, in full: the strong report is not erased, it is just not the story
    assert 'data-point="guidance"' in html and 'data-side="strong"' in html


def test_guidance_that_slows_the_growth_is_the_reason_on_the_page(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    shown = cross(page(nvda_submissions, nvda_facts, slower(nvda_announced), document=SLOWER))
    assert 'data-status="type1" data-reason="guidance_slower"' in shown
    assert "והצפי לרבעון הבא גבוה רק ב-8.7% מההכנסות של הרבעון המקביל אשתקד, אחרי שההכנסות יותר מהוכפלו ברבעון שדווח." in plain(shown)


@pytest.mark.parametrize("document, lead", [
    (HIGHER, "לא נמצאה סיבה לירידה בדוח או בצפי"),
    (release("Gross margin is expected to be 72.0%."), "לא נמצאה סיבה לירידה בדוח, ולא נמצא צפי לרבעון הבא"),
])
def test_a_fall_with_no_reason_is_left_undecided_and_points_at_the_news(nvda_submissions, nvda_facts, nvda_announced,
                                                                         frozen_today, document, lead):  # noqa: F811
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=document)
    shown = cross(html)
    assert 'data-status="undecided" data-reason="none_found"' in shown
    assert f'<p class="say-lead">{lead}: <mark>אי אפשר להכריע לשורט</mark></p>' in shown
    assert f'<p class="cross-note">{sc.AFTER_A_RISE_HE} <a href="#news">לחדשות על החברה</a></p>' in shown
    assert 'id="news"' in html


def test_a_range_around_the_reported_quarter_is_left_undecided_on_the_page(nvda_submissions, nvda_facts, nvda_announced,
                                                                           frozen_today):  # noqa: F811
    # 93.1 to 96.9 billion against 96.22 reported: the same page was "type 1" before Guy's ruling of 22.12.2026
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=AROUND)
    shown = cross(html)
    assert 'data-status="undecided" data-reason="guidance_near"' in shown
    assert '<p class="say-lead">הצפי נע סביב הרבעון שדווח, ולכן <mark>אי אפשר להכריע לשורט</mark></p>' in shown
    assert plain(shown).count("להכריע") == 1 and "סוג 1" not in shown and "שובר" not in shown
    assert ("המניה ירדה 10.0% אחרי דוח שנראה חזק, והצפי לרבעון הבא נע בין ירידה של 3.2% לעלייה של 0.7% "
            "מול ההכנסות של הרבעון שדווח. ברבעון הקודם המניה עלתה 25.0%, וב-12 החודשים האחרונים עלתה 25.0%.") in plain(shown)
    note = f'<p class="cross-note">{sc.LOWER_AFTER_A_RISE_HE} <a href="#news">לחדשות על החברה</a></p>'
    assert note in shown and shown.count('class="cross-note"') == 1
    # what to follow in the next report is the first line of the card right under this one
    after = html[html.index(shown) + len(shown):]
    assert after.lstrip().startswith('<section class="panel next" id="next-report">')
    assert "האם החברה עומדת בצפי, בכמה, ומה הצפי להמשך?" in after and "בדוח הבא שווה לבדוק" not in html
    # the point to check says the same, in the same numbers, and nothing on the page says the assumption is broken
    assert "צופה הכנסות סביב הרבעון שדווח" in html and "נע בין ירידה של 3.2% לעלייה של 0.7%" in html
    assert "שובר את הנחת הצמיחה" not in html and 'data-flag="near"' in html


def test_expenses_that_rose_say_the_verdict_once_on_the_page(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                             monkeypatch):
    monkeypatch.setattr(sc, "_expenses_rose", lambda comparison: {"reason": sc.EXPENSES_ROSE, "was": 80.1, "now": 84.5})
    shown = cross(page(nvda_submissions, nvda_facts, nvda_announced, document=HIGHER))
    assert 'data-status="undecided" data-reason="efficiency"' in shown
    assert '<p class="say-lead">ההוצאות עלו מהר יותר מההכנסות, ולכן <mark>אי אפשר להכריע לשורט</mark></p>' in shown
    assert plain(shown).count("להכריע") == 1 and "לבדו" not in shown
    assert "וההוצאות עלו מ-80.1 ל-84.5 דולר על כל 100 דולר הכנסות." in plain(shown)


def test_a_rise_after_a_strong_report_leaves_the_page_as_it_was(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    with_fall = page(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    _, session = site(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    rising = create_app(SecClient(TEST_UA, session=session, min_interval=0), finnhub=Finnhub(),
                        tiingo=Tiingo(bars(reaction_close=230.0)))
    html = text_of(rising.test_client().get("/summary/NVDA"))
    assert cross(with_fall) is not None and cross(html) is None and 'id="candidate"' not in html
    assert "המניה עלתה" in html and 'data-point="guidance"' in html          # the reaction and the guidance are still shown


def test_without_a_reaction_number_there_is_no_line(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    frozen_today(date(2026, 8, 25))                    # the reaction day has not closed yet
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    assert 'data-status="waiting"' in html and cross(html) is None


def test_a_crash_in_the_cross_check_never_breaks_the_page(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                           monkeypatch, caplog):
    import backend.app as app_module

    def boom(*args, **kwargs):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(app_module, "build_candidate", boom)
    html = page(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    assert cross(html) is None and 'id="reaction"' in html and 'id="conclusions"' in html
    assert "secret detail" not in html and not any(leak in html for leak in LEAKS)
    assert "The cross-check of the report with the reaction failed" in caplog.text


@pytest.mark.parametrize("document", [LOWER, HIGHER, AROUND])
def test_the_page_keeps_its_rules_with_the_line_on_it(nvda_submissions, nvda_facts, nvda_announced, frozen_today, document):  # noqa: F811
    app, _ = site(nvda_submissions, nvda_facts, nvda_announced, document=document)
    resp = app.test_client().get("/summary/NVDA")
    html = text_of(resp)
    shown = cross(html)
    assert shown and "style=" not in shown and "<script" not in html
    assert "script-src 'none'" in resp.headers["Content-Security-Policy"]
    assert not any(word in html for word in FORBIDDEN_WORDS) and not any(leak in html for leak in LEAKS)
    assert "—" not in shown and "–" not in shown
    assert all(href == "#news" for href in re.findall(r'href="([^"]+)"', shown))     # no link out of the page


# ---------- the line in a saved analysis ----------

@pytest.mark.parametrize("document, status", [(LOWER, "type1"), (HIGHER, "undecided"), (AROUND, "undecided")])
def test_a_saved_page_shows_the_line_exactly_as_it_was_seen(nvda_submissions, nvda_facts, nvda_announced, frozen_today,  # noqa: F811
                                                             document, status):
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced, document=document)
    seen = text_of(http.get("/summary/NVDA"))
    assert stub.rows[0]["snapshot"]["c"]["status"] == status
    resp = saved_page(http, stub)
    saved = main_of(text_of(resp))
    assert resp.status_code == 200 and cross(saved) == cross(seen) and cross(saved) is not None


def test_a_page_without_a_line_stores_none(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    frozen_today(date(2026, 8, 25))
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    http.get("/summary/NVDA")
    assert "c" not in stub.rows[0]["snapshot"]
    assert cross(main_of(text_of(saved_page(http, stub)))) is None


def test_a_hostile_stored_line_cannot_reach_the_page(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    seen = text_of(http.get("/summary/NVDA"))
    stored = stub.rows[0]["snapshot"]["c"]
    stored.update(title=HOSTILE, lead="Sell everything now", text="<script>alert(1)</script>", note=f"{HOSTILE} קנייה",
                  url="https://evil.example/", href="javascript:alert(1)")
    html = main_of(text_of(saved_page(http, stub)))
    assert "onerror" not in html and "evil.example" not in html and "<script" not in html and "javascript:" not in html
    assert not any(word in html for word in FORBIDDEN_WORDS)
    assert cross(html) == cross(seen)                                       # the line is written again from its checked parts
    stored["fall"] = HOSTILE
    assert cross(main_of(text_of(saved_page(http, stub)))) is None


@pytest.mark.parametrize("change", [
    lambda snap: snap.pop("r"),                                              # no reaction block: nothing to set the report against
    lambda snap: snap["r"].update(change="55.0%"),                           # a reaction that is no longer the one the line names
    lambda snap: snap["g"].update(flag=False),                               # the guidance beside it no longer says it
    lambda snap: snap.pop("g"),
    lambda snap: snap["n"]["comparisons"][0].update(basis="annual"),         # the report reading beside it is another comparison
    lambda snap: snap.update(c="type1"), lambda snap: snap.update(c=["type1"]),
    lambda snap: snap["c"].update(status="type3"),
])
def test_a_stored_line_that_lost_its_ground_is_dropped_and_the_page_stands(nvda_submissions, nvda_facts, nvda_announced,
                                                                           frozen_today, change):  # noqa: F811
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    http.get("/summary/NVDA")
    change(stub.rows[0]["snapshot"])
    resp = saved_page(http, stub)
    html = main_of(text_of(resp))
    assert resp.status_code == 200 and cross(html) is None and 'id="conclusions"' in html


def test_an_older_saved_analysis_without_the_line_still_opens(nvda_submissions, nvda_facts, nvda_announced, frozen_today):  # noqa: F811
    http, stub = signed_in(nvda_submissions, nvda_facts, nvda_announced, document=LOWER)
    http.get("/summary/NVDA")
    stub.rows[0]["snapshot"].pop("c")
    resp = saved_page(http, stub)
    html = main_of(text_of(resp))
    assert resp.status_code == 200 and cross(html) is None and 'id="reaction"' in html and 'id="guidance"' in html
