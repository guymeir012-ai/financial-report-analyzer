"""The conclusions block: fixed rules over numbers the page has already computed."""
import math

import pytest

from backend import conclusions as k
from backend.conclusions import build_conclusions, clean_conclusions
from backend.niv_method import PeriodPL, compare

B = 1_000_000_000


def comparison(prior=(100, 70, 20, 10), current=(150, 90, 50, 30), previous_growth=None, months=None):
    """A real `compare()` result from two periods given as (revenue, costs, operating income, net income), in billions."""
    def period(label, values):
        return PeriodPL(label, *(None if v is None else v * B for v in values))
    c = compare(period("prior", prior), period("current", current))
    if previous_growth is not None:
        c["previous_quarter"] = {"revenue": 1.0, "revenue_growth_pct": previous_growth}
    if months is not None:
        c["months"] = months
    return c


def guidance(**changes):
    base = {"status": "found", "growth_pct": 27.7, "change_pct": -0.08, "low_pct": -4.2, "top_pct": 4.0,
            "breaks_growth": False, "near_reported": True, "slows_growth": False, "year_ago": {"change_pct": 36.8}}
    return base | changes


def test_a_range_around_the_reported_quarter_is_a_point_to_follow_in_the_next_report():
    # Texas Instruments, 21.10.2026 (Guy, 22.12.2026): no break of the growth assumption, a light to follow
    side, item = k._guidance(guidance())
    assert side == "check" and (item["key"], item["title"], item["to"], item["tone"]) == ("guidance", "צופה הכנסות סביב הרבעון שדווח", "guidance", "neutral")
    assert item["text"] == ("הצפי לרבעון הבא נע בין ירידה של 4.2% לעלייה של 4.0% מול ההכנסות של הרבעון שדווח. "
                            "ההכנסות גדלו ב-27.7% מול הרבעון המקביל אשתקד. "
                            "בדוח הבא שווה לבדוק אם החברה עמדה בצפי, בכמה, ומה הצפי להמשך.")
    assert item["value"] is None and "שובר" not in item["text"]
    assert "ההכנסות יותר מהוכפלו" in k._guidance(guidance(growth_pct=131.1))[1]["text"]


@pytest.mark.parametrize("changes", [
    {"near_reported": False}, {"status": "none"}, {"top_pct": 0.04}, {"top_pct": -1.0}, {"low_pct": 0.5}, {"change_pct": 0.3},
    {"growth_pct": 9.9}, {"top_pct": None}, {"low_pct": float("nan")}, {"growth_pct": None},
])
def test_the_point_about_a_range_is_written_only_from_numbers_that_say_it(changes):
    assert k._guidance(guidance(**changes)) is None


def test_each_state_of_the_guidance_has_its_own_point():
    slower = k._guidance(guidance(near_reported=False, slows_growth=True, change_pct=1.9, low_pct=1.0, top_pct=2.8,
                                  year_ago={"change_pct": 6.3}))
    assert slower[1]["title"] == "צופה האטה בצמיחה" and "גבוה ב-6.3%" in slower[1]["text"]
    fall = k._guidance(guidance(near_reported=False, breaks_growth=True, change_pct=-4.0, top_pct=-2.0))
    assert fall[1]["title"] == "צופה ירידה בהכנסות"
    # the slower point is written only for a growth company, whatever the flag beside it says
    assert k._guidance(guidance(near_reported=False, slows_growth=True, change_pct=1.9, growth_pct=9.9,
                                year_ago={"change_pct": 6.3})) is None


def view(*bases):
    return {"comparisons": [{"basis": b} for b in bases]}


def ratios(**values):
    return [{"key": key, "status": "ok" if value is not None else "not_reported", "value": value}
            for key, value in values.items()]


def analysis(latest, previous=None):
    return {"latest": {"ratios": ratios(**latest)}, "previous": {"ratios": ratios(**previous)} if previous else None}


def valuation(pe=25.6, own=15.3, peers=35.8, count=3):
    return {"current": {"pe": {"status": "ok", "value": pe}},
            "history": {"status": "ok", "summary": {"median": own, "count": count}},
            "peers": {"status": "ok", "median": peers, "count": 4}}


def block(c=None, basis="quarter", result=None, announced=None, analysis_=None, valuation_=None):
    if result is None and c is not None and basis != "announced":
        result = {"comparisons": {basis: c}}
    if basis == "announced" and announced is None:
        announced = {"comparison": c}
    return build_conclusions(view(basis) if c is not None else view(), result, announced, analysis_, valuation_)


def keys(items):
    return [i["key"] for i in items]


def by_key(out, key):
    return next(i for i in out["strong"] + out["check"] if i["key"] == key)


# ---------- the lead ----------

def test_a_rise_to_the_top_stage_names_what_is_behind_it():
    out = block(comparison(prior=(100, 70, 20, -5), current=(150, 90, 50, 30)))
    assert out["lead"] == "החברה עלתה משלב 5 לשלב 6"
    out = block(comparison())
    assert out["lead"] == "החברה נשארה בשלב 7, הגבוה במודל" or out["lead"].startswith("החברה עלתה משלב 6 לשלב 7")
    assert out["traits"] == "צומחת, מתייעלת ומרוויחה יותר"


def test_a_fall_names_no_traits():
    # net profit grew but growth is in single digits: stage 6, down from... the prior period sits at 6 too
    out = block(comparison(prior=(100, 70, 20, 10), current=(90, 80, -5, -8)))
    assert out["lead"] == "החברה ירדה משלב 6 לשלב 3" and out["traits"] is None


def test_staying_at_a_stage_and_a_stage_with_no_starting_point():
    stay = block(comparison(prior=(100, 70, 20, 10), current=(104, 72, 21, 11)))
    assert stay["lead"] == "החברה נשארה בשלב 6" and stay["traits"] == "מתייעלת ומרוויחה יותר"
    alone = block(comparison(prior=(None, None, None, None), current=(104, 72, 21, 11)))
    assert alone["lead"] == "החברה בשלב 6" and alone["traits"] is None


def test_no_revenue_means_no_stage_and_nothing_invented():
    out = block(comparison(prior=(None,) * 4, current=(None,) * 4))
    assert out["lead"] == k.NO_STAGE_HE and out["strong"] == [] and out["check"] == [] and out["count"] is None


def test_the_new_quarter_is_named_in_the_lead():
    out = block(comparison(), basis="announced")
    assert out["lead"].startswith("ברבעון החדש החברה ")


@pytest.mark.parametrize("n,text", [(1, "נקודה אחת שווה לבדוק."), (2, "שתי נקודות שווה לבדוק."),
                                    (3, "שלוש נקודות שווה לבדוק.")])
def test_the_count_follows_the_list(n, text):
    latest = {"gross_margin": 0.5, "debt_to_equity": 0.5, "current_ratio": 0.8}
    previous = {"gross_margin": 0.6, "debt_to_equity": 0.2, "current_ratio": 2.0}
    wanted = ["gross_margin", "debt_to_equity", "current_ratio"][:n]
    out = block(comparison(), analysis_=analysis({key: latest[key] for key in wanted}, {key: previous[key] for key in wanted}))
    assert len(out["check"]) == n and out["count"] == text


def test_nothing_to_check_says_nothing_about_it():
    out = block(comparison())
    assert out["check"] == [] and out["count"] is None


# ---------- growth ----------

@pytest.mark.parametrize("current,side,title,value,arrow,tone", [
    (205.9, "strong", "צומחת", "+105.9%", "▲", "good"),
    (134.12, "strong", "צומחת", "+34.1%", "▲", "good"),
    (110, "strong", "צומחת", "+10.0%", "▲", "good"),
    (109.94, "check", "צמיחה חד-ספרתית", "+9.9%", "▲", "neutral"),
    (100.02, "check", "ההכנסות לא גדלו", None, "", "neutral"),
    (86.8, "check", "ההכנסות ירדו", "-13.2%", "▼", "bad"),
])
def test_growth_line(current, side, title, value, arrow, tone):
    out = block(comparison(prior=(100, 70, 20, 10), current=(current, 60, 20, 10)))
    item = by_key(out, "growth")
    assert item in out[side] and (item["title"], item["value"], item["arrow"], item["tone"]) == (title, value, arrow, tone)
    assert item["to"] == "reading"


def test_growth_text_is_plain_and_names_the_basis():
    doubled = by_key(block(comparison(current=(205.9, 90, 50, 30))), "growth")
    assert doubled["text"] == "ההכנסות יותר מהוכפלו מול הרבעון המקביל אשתקד."
    year = by_key(block(comparison(current=(134.12, 90, 50, 30)), basis="annual"), "growth")
    assert year["text"] == "ההכנסות גדלו ב-34.1% מול השנה הקודמת."
    slow = by_key(block(comparison(current=(106.2, 60, 20, 10))), "growth")
    assert slow["text"] == "ההכנסות גדלו ב-6.2% מול הרבעון המקביל אשתקד, פחות מ-10%."
    flat = by_key(block(comparison(current=(100.02, 60, 20, 10))), "growth")
    assert flat["text"] == "כמעט בלי שינוי מול הרבעון המקביל אשתקד."
    down = by_key(block(comparison(current=(86.8, 60, 20, 10)), basis="year_to_date"), "growth")
    assert down["text"] == "ירידה של 13.2% מול התקופה המקבילה אשתקד."


def test_no_growth_number_means_no_growth_line():
    out = block(comparison(prior=(None, 70, 20, 10)))
    assert "growth" not in keys(out["strong"] + out["check"])


# ---------- efficiency ----------

def test_efficiency_in_dollars_out_of_a_hundred():
    better = by_key(block(comparison(prior=(100, 39.2, 20, 10), current=(100, 33.8, 20, 10))), "efficiency")
    assert better["title"] == "מתייעלת" and better["tone"] == "good" and (better["arrow"], better["value"]) == ("▼", "-5.4 pp")
    assert better["text"] == "ההוצאות ירדו מ-39.2 ל-33.8 דולר על כל 100 דולר הכנסות."
    out = block(comparison(prior=(100, 33.8, 20, 10), current=(100, 39.2, 20, 10)))
    worse = by_key(out, "efficiency")
    assert worse in out["check"] and worse["title"] == "פחות יעילה" and (worse["arrow"], worse["value"], worse["tone"]) == ("▲", "+5.4 pp", "bad")
    assert worse["text"] == "ההוצאות עלו מ-33.8 ל-39.2 דולר על כל 100 דולר הכנסות."


def test_efficiency_that_shows_the_same_number_is_not_a_line():
    out = block(comparison(prior=(100, 39.21, 20, 10), current=(100, 39.24, 20, 10)))
    assert "efficiency" not in keys(out["strong"] + out["check"])


# ---------- net profit: amounts only ----------

@pytest.mark.parametrize("prior,current,side,title,text", [
    (26.4, 59.7, "strong", "מרוויחה יותר", "הרווח הנקי גדל מ-26.4 מיליארד דולר ל-59.7 מיליארד דולר."),
    (26.41, 26.44, "strong", "מרוויחה יותר", "הרווח הנקי גדל מעט, ל-26.4 מיליארד דולר."),
    (-0.68, 9.2, "strong", "עברה לרווח נקי", "מהפסד נקי של 680 מיליון דולר לרווח נקי של 9.2 מיליארד דולר."),
    (0, 2, "strong", "עברה לרווח נקי", "אשתקד לא היה רווח נקי, ועכשיו רווח נקי של 2 מיליארד דולר."),
    (2, 2, "check", "הרווח הנקי לא גדל", "נשאר 2 מיליארד דולר."),
    (2.043, 1.618, "check", "הרווח הנקי ירד", "מ-2 מיליארד דולר ל-1.6 מיליארד דולר."),
    (2.04, 2.01, "check", "הרווח הנקי ירד", "ירידה קטנה, סביב 2 מיליארד דולר."),
    (3, -1.5, "check", "עברה להפסד נקי", "מרווח נקי של 3 מיליארד דולר להפסד נקי של 1.5 מיליארד דולר."),
    (3, 0, "check", "עברה להפסד נקי", "אשתקד רווח נקי של 3 מיליארד דולר, ועכשיו אין רווח נקי."),
    (-3, -1.5, "check", "עדיין בהפסד נקי", "ההפסד הנקי קטן מ-3 מיליארד דולר ל-1.5 מיליארד דולר."),
    (-1.5, -3, "check", "עדיין בהפסד נקי", "ההפסד הנקי גדל מ-1.5 מיליארד דולר ל-3 מיליארד דולר."),
    (-3, -3, "check", "עדיין בהפסד נקי", "הפסד נקי של 3 מיליארד דולר."),
    (-3, 0, "check", "עדיין בלי רווח נקי", "אין רווח נקי, וגם אשתקד לא היה."),
])
def test_net_profit_line(prior, current, side, title, text):
    out = block(comparison(prior=(100, 70, 20, prior), current=(150, 90, 50, current)))
    item = by_key(out, "net_income")
    assert item in out[side] and (item["title"], item["text"]) == (title, text)
    assert item["value"] is None and "%" not in item["text"]      # never as a percentage


def test_operating_turn_is_a_line_only_when_the_sign_turns():
    up = block(comparison(prior=(100, 110, -10, -12), current=(150, 140, 10, -3)))
    assert by_key(up, "operating_income")["text"] == "מהפסד תפעולי של 10 מיליארד דולר לרווח תפעולי של 10 מיליארד דולר."
    assert by_key(up, "operating_income") in up["strong"]
    down = block(comparison(prior=(100, 90, 10, 5), current=(150, 160, -10, -12)))
    assert by_key(down, "operating_income") in down["check"] and by_key(down, "operating_income")["title"] == "עברה להפסד תפעולי"
    assert "operating_income" not in keys(block(comparison())["strong"])


# ---------- the second comparisons ----------

def test_revenue_below_the_quarter_before_is_worth_checking():
    out = block(comparison(previous_growth=-4.26))
    item = by_key(out, "previous_quarter")
    assert item in out["check"] and (item["title"], item["text"]) == ("ירידה מול הרבעון הקודם", "ההכנסות ירדו ב-4.3%.")
    assert (item["value"], item["arrow"]) == ("-4.3%", "▼")
    for growth in (0.0, 17.9, -0.04, None, math.nan):
        assert "previous_quarter" not in keys(block(comparison(previous_growth=growth))["check"])


@pytest.mark.parametrize("other,months,text,title", [
    ("year_to_date", 9, "ברבעון לבדו שלב 7, ובתשעת החודשים מתחילת השנה שלב 6.", "מתחילת השנה התמונה שונה"),
    ("year_to_date", 6, "ברבעון לבדו שלב 7, ובששת החודשים מתחילת השנה שלב 6.", "מתחילת השנה התמונה שונה"),
    ("year_to_date", 7, "ברבעון לבדו שלב 7, ומתחילת השנה שלב 6.", "מתחילת השנה התמונה שונה"),
    ("annual", None, "ברבעון לבדו שלב 7, ובשנה המלאה שלב 6.", "בשנה המלאה התמונה שונה"),
])
def test_a_longer_period_at_another_stage_is_worth_checking(other, months, text, title):
    quarter = comparison()
    longer = comparison(prior=(100, 70, 20, 10), current=(104, 72, 21, 11), months=months)
    assert quarter["stage"]["to_stage"] == 7 and longer["stage"]["to_stage"] == 6
    out = block(quarter, result={"comparisons": {"quarter": quarter, other: longer}})
    item = by_key(out, "other_basis")
    assert item in out["check"] and (item["title"], item["text"]) == (title, text) and item["tone"] == "neutral"


def test_the_same_stage_over_a_longer_period_is_not_a_line():
    quarter = comparison()
    out = block(quarter, result={"comparisons": {"quarter": quarter, "year_to_date": comparison(months=9)}})
    assert "other_basis" not in keys(out["check"])


def test_the_new_quarter_is_never_compared_with_the_older_report():
    """The announced quarter and the last filed report are different periods; their stages may differ."""
    filed = comparison(prior=(100, 70, 20, 10), current=(104, 72, 21, 11), months=9)
    out = build_conclusions(view("announced", "quarter", "year_to_date"), {"comparisons": {"quarter": filed, "year_to_date": filed}},
                            {"comparison": comparison()}, None, None)
    assert out["lead"].startswith("ברבעון החדש") and "other_basis" not in keys(out["check"])


# ---------- the ratios table ----------

def test_only_the_margin_that_moved_most_in_each_direction():
    latest = {"gross_margin": 0.75, "operating_margin": 0.662, "net_margin": 0.62}
    previous = {"gross_margin": 0.70, "operating_margin": 0.70, "net_margin": 0.715}
    out = block(comparison(), analysis_=analysis(latest, previous))
    up, down = by_key(out, "margin_up"), by_key(out, "margin_down")
    assert up in out["strong"] and up["title"] == "שיעור הרווח הגולמי עלה" and up["text"] == "מ-70.0% בדוח הקודם ל-75.0%."
    assert (up["arrow"], up["value"], up["tone"], up["to"]) == ("▲", "+5.0 pp", "good", "ratios")
    assert down in out["check"] and down["title"] == "שיעור הרווח הנקי ירד" and down["text"] == "מ-71.5% בדוח הקודם ל-62.0%."
    assert (down["arrow"], down["value"], down["tone"]) == ("▼", "-9.5 pp", "bad")
    assert keys(out["strong"] + out["check"]).count("margin_down") == 1


@pytest.mark.parametrize("latest,previous", [
    ({"net_margin": 0.60}, {"net_margin": 0.6189}),            # 1.9 points as shown: under two
    ({"net_margin": 0.60}, None),                               # no report before it
    ({"net_margin": None}, {"net_margin": 0.9}),                # not reported now
    ({"net_margin": 0.60}, {"net_margin": math.nan}),
    ({"net_margin": 0.60}, {"net_margin": True}),
])
def test_a_small_or_unknown_margin_move_is_not_a_line(latest, previous):
    out = block(comparison(), analysis_=analysis(latest, previous))
    assert not {"margin_up", "margin_down"} & set(keys(out["strong"] + out["check"]))


def test_the_shown_move_is_the_difference_between_the_two_shown_numbers():
    """71.46% and 62.04% are shown as 71.5% and 62.0%: the chip says 9.5, never the 9.4 of the raw numbers."""
    out = block(comparison(), analysis_=analysis({"net_margin": 0.6204, "debt_to_equity": 0.1457},
                                                {"net_margin": 0.7146, "debt_to_equity": 0.0432}))
    assert by_key(out, "margin_down")["text"] == "מ-71.5% בדוח הקודם ל-62.0%." and by_key(out, "margin_down")["value"] == "-9.5 pp"
    assert by_key(out, "debt")["text"] == "חוב להון עלה מ-0.04 בדוח הקודם ל-0.15." and by_key(out, "debt")["value"] == "+0.11x"


def test_an_annual_report_before_the_last_one_is_called_by_its_name():
    numbers = analysis({"net_margin": 0.62, "debt_to_equity": 0.15}, {"net_margin": 0.715, "debt_to_equity": 0.04})
    numbers["previous"]["filing"] = {"form": "10-K"}
    out = block(comparison(), analysis_=numbers)
    assert by_key(out, "margin_down")["text"] == "מ-71.5% בדוח השנתי ל-62.0%."
    assert by_key(out, "debt")["text"] == "חוב להון עלה מ-0.04 בדוח השנתי ל-0.15."


def test_a_negative_margin_is_written_in_words():
    fell = block(comparison(), analysis_=analysis({"net_margin": -0.35}, {"net_margin": 0.10}))
    assert by_key(fell, "margin_down")["text"] == "מ-10.0% בדוח הקודם למינוס 35.0%."
    rose = block(comparison(), analysis_=analysis({"net_margin": 0.031}, {"net_margin": -0.12}))
    assert by_key(rose, "margin_up")["text"] == "ממינוס 12.0% בדוח הקודם ל-3.1%."
    both = block(comparison(), analysis_=analysis({"operating_margin": -0.0004}, {"operating_margin": -0.2}))
    assert by_key(both, "margin_up")["text"] == "ממינוס 20.0% בדוח הקודם ל-0.0%."
    for out in (fell, rose, both):
        assert "--" not in " ".join(i["text"] for i in out["strong"] + out["check"])


def test_a_move_of_two_points_as_shown_counts():
    """The rule works on the rounded number the reader sees, so the line never disagrees with its own chip."""
    for previous in (0.62, 0.6199):
        out = block(comparison(), analysis_=analysis({"net_margin": 0.60}, {"net_margin": previous}))
        assert by_key(out, "margin_down")["value"] == "-2.0 pp"


def test_debt_lines():
    up = block(comparison(), analysis_=analysis({"debt_to_equity": 0.1457}, {"debt_to_equity": 0.0432}))
    item = by_key(up, "debt")
    assert item in up["check"] and item["title"] == "החוב גדל" and item["text"] == "חוב להון עלה מ-0.04 בדוח הקודם ל-0.15."
    assert (item["arrow"], item["value"], item["tone"]) == ("▲", "+0.11x", "bad")
    down = block(comparison(), analysis_=analysis({"debt_to_equity": 0.30}, {"debt_to_equity": 0.52}))
    item = by_key(down, "debt")
    assert item in down["strong"] and item["title"] == "החוב קטן" and (item["arrow"], item["value"], item["tone"]) == ("▼", "-0.22x", "good")
    for latest, previous in ((0.15, 0.11), (0.15, None), (-0.4, 0.2), (0.4, -0.2)):
        out = block(comparison(), analysis_=analysis({"debt_to_equity": latest}, {"debt_to_equity": previous}))
        assert "debt" not in keys(out["strong"] + out["check"])


def test_current_ratio_below_one():
    out = block(comparison(), analysis_=analysis({"current_ratio": 0.853}))
    item = by_key(out, "current_ratio")
    assert item in out["check"] and item["title"] == "יחס שוטף מתחת ל-1" and item["value"] == "0.85x"
    assert item["text"] == "על כל דולר של התחייבות שוטפת יש 0.85 דולר של נכסים שוטפים."
    for value in (1.0, 0.996, 4.59, None, -0.2):
        assert "current_ratio" not in keys(block(comparison(), analysis_=analysis({"current_ratio": value}))["check"])


def test_a_bank_gets_no_lines_from_ratios_that_do_not_apply():
    bank = {"latest": {"ratios": [{"key": "current_ratio", "status": "not_applicable", "value": None},
                                  {"key": "debt_to_equity", "status": "not_applicable", "value": None}]},
            "previous": {"ratios": [{"key": "debt_to_equity", "status": "not_applicable", "value": None}]}}
    out = block(comparison(), analysis_=bank)
    assert out["check"] == []


# ---------- valuation: always in the list to check ----------

@pytest.mark.parametrize("pe,own,peers,title", [
    (25.6, 15.3, 35.8, "יקרה מול עצמה, זולה מול המתחרות"),
    (10.0, 15.3, 8.0, "זולה מול עצמה, יקרה מול המתחרות"),
    (16.0, 15.3, 15.0, "קרובה לחציון שלה ולמתחרות"),
    (40.0, 15.3, 20.0, "יקרה מול עצמה ומול המתחרות"),
    (5.0, 15.3, 20.0, "זולה מול עצמה ומול המתחרות"),
    (16.0, 15.3, 35.8, "קרובה לחציון שלה, זולה מול המתחרות"),
    (25.6, None, 35.8, "זולה מול המתחרות"),
    (25.6, 15.3, None, "יקרה מול עצמה"),
])
def test_valuation_line(pe, own, peers, title):
    out = block(comparison(), valuation_=valuation(pe, own, peers))
    item = by_key(out, "valuation")
    assert item in out["check"] and item["title"] == title and item["tone"] == "neutral" and item["to"] == "valuation"
    assert item["value"] == f"{pe:.1f}x" and item["arrow"] == ""


def test_valuation_text_repeats_the_numbers_of_the_section_below():
    item = by_key(block(comparison(), valuation_=valuation()), "valuation")
    assert item["text"] == "מכפיל הרווח 25.6. החציון שלה ב-3 הרבעונים האחרונים 15.3, וחציון המתחרות 35.8."
    one = by_key(block(comparison(), valuation_=valuation(own=None)), "valuation")
    assert one["text"] == "מכפיל הרווח 25.6. חציון המתחרות 35.8."


@pytest.mark.parametrize("val", [
    None, {}, {"current": {"pe": {"status": "not_computable", "value": None}}},
    {"current": {"pe": {"status": "ok", "value": 25.6}}, "history": {"status": "unavailable", "summary": {"median": 15.3}},
     "peers": {"status": "unavailable", "median": 30.0}},
    {"current": {"pe": {"status": "ok", "value": -4.0}}, "history": {"status": "ok", "summary": {"median": 15.3, "count": 3}}},
])
def test_no_multiple_or_nothing_to_set_it_against_means_no_line(val):
    assert "valuation" not in keys(block(comparison(), valuation_=val)["check"])


def test_the_new_quarter_marks_the_lines_that_come_from_the_older_report():
    latest, previous = {"net_margin": 0.62, "debt_to_equity": 0.15}, {"net_margin": 0.715, "debt_to_equity": 0.04}
    out = block(comparison(), basis="announced", analysis_=analysis(latest, previous), valuation_=valuation())
    for key in ("margin_down", "debt"):
        assert by_key(out, key)["text"].endswith(" לפי הדוח האחרון שהוגש.")
    assert "valuation" not in keys(out["check"])        # the page shows an updated multiple for the new quarter
    for key in ("growth", "efficiency", "net_income"):
        assert "הדוח האחרון" not in by_key(out, key)["text"]
    regular = block(comparison(), analysis_=analysis(latest, previous), valuation_=valuation())
    assert all("הדוח האחרון" not in i["text"] for i in regular["check"])


# ---------- the block as a whole ----------

def test_order_is_the_order_of_the_page():
    latest, previous = {"net_margin": 0.62, "debt_to_equity": 0.15, "current_ratio": 0.9}, {"net_margin": 0.715, "debt_to_equity": 0.04}
    out = block(comparison(prior=(100, 60, 20, 10), current=(95, 70, -5, -8), previous_growth=-3.0),
                analysis_=analysis(latest, previous), valuation_=valuation())
    assert out["strong"] == []
    assert keys(out["check"]) == ["growth", "efficiency", "net_income", "operating_income", "previous_quarter",
                                  "margin_down", "debt", "current_ratio", "valuation"]
    assert out["count"] == "תשע נקודות שווה לבדוק."


def test_nothing_at_all_gives_no_block():
    assert build_conclusions(None, None, None, None, None) is None
    assert build_conclusions({"comparisons": []}, None, None, {"latest": {"ratios": []}}, {}) is None


def test_ratios_alone_still_give_a_block_without_a_stage():
    out = build_conclusions({"status": "unavailable", "comparisons": []}, None, None,
                            analysis({"current_ratio": 0.8}), None)
    assert out["lead"] == k.NO_STAGE_HE and keys(out["check"]) == ["current_ratio"] and out["strong"] == []


def test_a_view_that_points_at_a_missing_comparison_is_not_trusted():
    assert build_conclusions(view("quarter"), {"comparisons": {}}, None, None, None) is None
    assert build_conclusions(view("announced"), None, None, None, None) is None


def test_no_long_dash_and_no_call_to_act_in_any_line():
    latest = {"gross_margin": 0.75, "net_margin": 0.62, "debt_to_equity": 0.15, "current_ratio": 0.9}
    previous = {"gross_margin": 0.70, "net_margin": 0.715, "debt_to_equity": 0.04}
    cases = [comparison(), comparison(prior=(100, 60, 20, 10), current=(95, 70, -5, -8), previous_growth=-3.0),
             comparison(prior=(100, 110, -10, -12), current=(150, 140, 10, 3)), comparison(prior=(0, 5, -5, -5), current=(0, 6, -6, -6))]
    for c in cases:
        for basis in ("quarter", "announced", "annual"):
            out = block(c, basis=basis, analysis_=analysis(latest, previous), valuation_=valuation())
            text = " ".join([out["lead"], out["traits"] or "", out["count"] or ""]
                            + [i["title"] + " " + i["text"] for i in out["strong"] + out["check"]])
            assert "—" not in text and "–" not in text
            assert not any(word in text for word in ("קנייה", "מכירה", "המלצ", "לקנות", "למכור", "לונג", "שורט"))
            assert all(i["tone"] in k.TONES and i["arrow"] in k.ARROWS and i["to"] in k.SECTIONS
                       for i in out["strong"] + out["check"])


# ---------- a block read back from a saved analysis ----------

def test_a_stored_block_keeps_its_shape():
    out = block(comparison(), analysis_=analysis({"net_margin": 0.62}, {"net_margin": 0.715}), valuation_=valuation())
    assert clean_conclusions(out) == out


@pytest.mark.parametrize("stored", [
    None, "x", 7, [], {}, {"lead": ""}, {"lead": 5, "strong": [], "check": []}, {"lead": "a", "strong": [], "check": "x"},
    {"lead": "a", "strong": None, "check": []}, {"lead": "   ", "strong": [], "check": []},
])
def test_a_stored_block_that_is_not_ours_is_dropped(stored):
    assert clean_conclusions(stored) is None


def test_a_stored_block_is_cut_down_to_what_the_page_can_show():
    stored = {
        "lead": "ל" * 5000, "traits": 9, "count": ["x"], "extra": "dropped",
        "strong": [{"title": "כותרת", "text": "טקסט", "tone": 'good" onclick="x', "to": "javascript:alert(1)",
                    "arrow": "<b>", "value": 12, "key": {"a": 1}, "url": "https://evil.example/"},
                   "x", None, {"title": "", "text": "ריק"}, {"title": "רק כותרת"}, {"title": 3, "text": 4}],
        "check": [{"title": "ב" * 900, "text": "ג" * 900, "value": "ד" * 900, "key": "ה" * 900,
                   "tone": "bad", "to": "valuation", "arrow": "▼"}] * 40,
    }
    clean = clean_conclusions(stored)
    assert set(clean) == {"lead", "traits", "count", "strong", "check"}
    assert len(clean["lead"]) == k.MAX_TEXT and clean["traits"] is None and clean["count"] is None
    assert clean["strong"] == [{"key": "", "title": "כותרת", "text": "טקסט", "to": None, "tone": "neutral",
                                "value": None, "arrow": ""}]
    assert len(clean["check"]) == k.MAX_STORED_ITEMS
    first = clean["check"][0]
    assert (len(first["title"]), len(first["text"]), len(first["value"]), len(first["key"])) == (400, 400, 40, 40)
    assert (first["tone"], first["to"], first["arrow"]) == ("bad", "valuation", "▼")


# ---------- a net profit over an operating loss is not a strength (Niv, lesson 16) ----------

def test_a_net_profit_over_an_operating_loss_is_worth_checking_and_not_a_strength():
    out = block(comparison(prior=(100, 120, -20, -25), current=(120, 125, -5, 8)))
    item = by_key(out, "net_income")
    assert item in out["check"] and item["tone"] == "neutral"
    assert (item["title"], item["text"]) == ("רווח נקי בלי רווח תפעולי",
                                             "רווח נקי של 8 מיליארד דולר, לצד הפסד תפעולי של 5 מיליארד דולר.")
    assert out["lead"] == "החברה נשארה בשלב 4" and out["traits"] == "צומחת ומתייעלת"


def test_a_net_profit_with_no_operating_profit_at_all_says_so_without_a_zero_amount():
    out = block(comparison(prior=(100, 120, -20, -25), current=(120, 120, 0, 8)))
    assert by_key(out, "net_income")["text"] == "רווח נקי של 8 מיליארד דולר, בלי רווח תפעולי."


def test_a_net_profit_without_an_operating_line_keeps_its_usual_line():
    out = block(comparison(prior=(100, None, None, -25), current=(120, None, None, 8)))
    assert by_key(out, "net_income")["title"] == "עברה לרווח נקי" and by_key(out, "net_income") in out["strong"]
