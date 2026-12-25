"""Company news for the period of a report, listed as the provider returned them.

Nothing here ranks, filters by importance, summarizes or draws a conclusion: an article is a
headline, its source, when it was published and a link.

Every string from the provider is untrusted. This module decides what may be rendered:
- text is normalized, cleaned of control, invisible and direction-override characters and cut
  to a sane length;
- a link is rendered only when it is a plain https address of an ordinary domain name;
- a headline that calls for an action on the stock is withheld (the article and its link stay),
  so the page never shows a recommendation, not even someone else's.
"""
import calendar
import html
import logging
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from backend.prices import UNAVAILABLE_HE, PriceError

log = logging.getLogger(__name__)

PROVIDER = "Finnhub"
ENDPOINT = "company-news"
QUARTER_MONTHS = 3
MAX_ARTICLES = 250
# Measured against the real endpoint (28.11.2026): one request returns at most about 250
# articles, newest first, whatever the date range (243 to 249 in every capped answer).
PROVIDER_FULL_ANSWER = 240
MAX_HEADLINE = 300
MAX_SOURCE = 60
MAX_URL = 2000
MAX_RAW_TEXT = 5000
ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")  # the page shows Israel time, so the period is counted in it
EMPTY_HE = "לא התקבלו כתבות לתקופה הזו."
# Measured against the real endpoint (25.12.2026): 66 articles for the last month, none for days 18 months
# and five years back. The free plan keeps about a year of company news; for older days nothing is asked.
RUN_NEWS_KEPT_DAYS = 365
RUN_OLD_HE = "לימים האלה אין כותרות: המקור שומר כתבות של השנה האחרונה בלבד."
RUN_EMPTY_HE = "לא התקבלו כתבות לימים האלה."

# The words the page tests refuse anywhere in the HTML (tests/test_pages.py, FORBIDDEN_WORDS).
RECOMMENDATION_WORDS = ("קנייה", "מכירה", "המלצ", "Buy", "Sell")
_ACTION_WORD = re.compile(r"(?<![A-Za-z])(?:buy|sell)(?![A-Za-z])", re.IGNORECASE)
_ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

# Unicode categories that never reach the page: controls and line separators become a space;
# format characters (zero-width, direction overrides and isolates, tags), lone surrogates,
# private-use and unassigned code points and combining marks are removed. Without them a word
# cannot be reordered, split or decorated to slip past the word check, and a lone surrogate
# cannot break the encoding of the whole page.
_TO_SPACE = frozenset({"Cc", "Zl", "Zp"})
_DROPPED = frozenset({"Cf", "Cs", "Co", "Cn", "Mn", "Me"})
_URL_FORBIDDEN = re.compile(r"[\s<>\"'`\\^{}|]")
_HOST = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


# ---- the period ----

def _parse_day(value: Any) -> date | None:
    if not isinstance(value, str) or not _ISO_DAY.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def quarter_start(period_end: date) -> date:
    """First day of the three-month period that ends on `period_end`.

    A period that ends on the last day of a month starts on the first day of the month two
    months earlier (30.06 -> 01.04). Any other end date (52/53-week fiscal calendars) starts the
    day after the same day three months earlier (26.07 -> 27.04).
    """
    month_index = period_end.year * 12 + (period_end.month - 1)
    if period_end.day == calendar.monthrange(period_end.year, period_end.month)[1]:
        year, month = divmod(month_index - (QUARTER_MONTHS - 1), 12)
        return date(year, month + 1, 1)
    year, month = divmod(month_index - QUARTER_MONTHS, 12)
    day = min(period_end.day, calendar.monthrange(year, month + 1)[1])
    return date(year, month + 1, day) + timedelta(days=1)


def news_period(filing: dict[str, Any]) -> tuple[str, str] | None:
    """(start, end) ISO dates: from the first day of the report's last three months to the day it was filed."""
    report = _parse_day(filing.get("report_date"))
    if report is None:
        return None
    filed = _parse_day(filing.get("filing_date"))
    end = filed if filed is not None and filed >= report else report
    return quarter_start(report).isoformat(), end.isoformat()


# ---- untrusted text and links ----

def plain_text(value: Any) -> str:
    """One line of plain text: entities decoded once, compatibility forms folded (NFKC), nothing invisible."""
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", html.unescape(value[:MAX_RAW_TEXT]))
    kept = []
    for char in text:
        category = unicodedata.category(char)
        if category in _TO_SPACE:
            kept.append(" ")
        elif category not in _DROPPED:
            kept.append(char)
    return " ".join("".join(kept).split())


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def clean_text(value: Any, limit: int) -> str:
    """`plain_text`, cut to `limit` characters."""
    return cut(plain_text(value), limit)


def _script(char: str) -> str | None:
    if not char.isalpha():
        return None
    try:
        return unicodedata.name(char).split(" ", 1)[0]
    except ValueError:
        return "UNKNOWN"


def mixes_scripts(text: str) -> bool:
    """True when one word mixes alphabets (Latin with Cyrillic or Greek look-alike letters, for example)."""
    scripts: set[str] = set()
    for char in text:
        script = _script(char)
        if script is None:      # a space, digit or punctuation mark ends the word
            scripts = set()
            continue
        scripts.add(script)
        if len(scripts) > 1:
            return True
    return False


def has_guard_word(text: str) -> bool:
    """True when the text holds one of the exact words the page tests refuse."""
    return any(word in text for word in RECOMMENDATION_WORDS)


def calls_for_action(text: str) -> bool:
    """True for a guard word in any form, the whole words buy / sell in any letter case,
    or a word written in mixed alphabets (the usual way to disguise one).

    This is a word check, not an understanding of the sentence: other phrasings of a
    recommendation are not recognized (spec.md, "חדשות").
    """
    return has_guard_word(text) or bool(_ACTION_WORD.search(text)) or mixes_scripts(text)


def safe_news_url(url: Any) -> tuple[str, str] | None:
    """(url, host) when the link may be rendered, otherwise None.

    Allowed: https only, an ordinary lowercase-ASCII domain name with a letters-only top-level
    domain, no user name, password, port, IP address or punycode label, no whitespace, quotes,
    angle brackets, backslashes or control characters, and none of the guard words.
    """
    if not isinstance(url, str) or not 0 < len(url) <= MAX_URL:
        return None
    if not url.isascii() or not url.isprintable() or _URL_FORBIDDEN.search(url):
        return None
    if not url.startswith("https://"):
        return None
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    host = parts.hostname or ""
    if parts.scheme != "https" or port is not None or parts.username is not None or parts.password is not None:
        return None
    if parts.netloc.lower() != host or not _HOST.match(host):
        return None
    if any(label.startswith("xn--") for label in host.split(".")):
        return None
    if has_guard_word(url):
        return None
    return url, host


# ---- the list ----

def prepare_articles(raw: Any, start: str, end: str) -> list[dict[str, Any]]:
    """Clean, de-duplicate and order (newest first) the provider's articles for [start, end].

    An article belongs to the period when its publication date, in Israel time (the clock the
    page shows), is inside it. The whole headline is checked before it is cut.
    """
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    seen: set[Any] = set()
    out: list[dict[str, Any]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        timestamp = item.get("timestamp")
        if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
            continue
        try:
            published = datetime.fromtimestamp(timestamp, tz=timezone.utc)
            local_day = published.astimezone(ISRAEL_TZ).date()
        except (OverflowError, OSError, ValueError):
            continue
        if not first <= local_day <= last:
            continue
        full_headline = plain_text(item.get("headline"))
        if not full_headline:
            continue
        link = safe_news_url(item.get("url"))
        ident = item.get("id")
        ident = ident if isinstance(ident, (int, str)) and not isinstance(ident, bool) else None
        key = (ident, full_headline, link[0] if link else "", int(timestamp))
        if key in seen:
            continue
        seen.add(key)
        hidden = calls_for_action(full_headline)
        source = plain_text(item.get("source"))
        out.append({
            "headline": None if hidden else cut(full_headline, MAX_HEADLINE),
            "headline_hidden": hidden,
            "source": "" if calls_for_action(source) else cut(source, MAX_SOURCE),
            "published": published.isoformat(timespec="seconds"),
            "url": link[0] if link else None,
            "host": link[1] if link else None,
        })
    out.sort(key=lambda a: a["published"], reverse=True)
    return out


def _block(status: str, status_he: str, period: tuple[str, str] | None, **extra: Any) -> dict[str, Any]:
    return {
        "status": status, "status_he": status_he, "provider": PROVIDER, "endpoint": ENDPOINT,
        "period": {"start": period[0], "end": period[1]} if period else None,
        "articles": [], "received": 0, "first": None, "last": None, "fetched_at": None,
        "provider_capped": False, **extra,
    }


def _today() -> date:
    return datetime.now(ISRAEL_TZ).date()


def build_run_news(ticker: str, start: Any, end: Any, finnhub: Any, today: date | None = None) -> dict[str, Any]:
    """The headlines of the days of a run, from the reaction day to the day of the highest close.

    Listed as the provider returned them, cleaned by the same rules as the news section: nothing here says
    whether an article is a reason for the rise. "status": "ok", "empty", "unavailable", or "old" when the
    days are further back than the provider keeps (then nothing is asked).
    """
    first, last = _parse_day(start), _parse_day(end)
    if first is None or last is None or last < first:
        return _block("unavailable", UNAVAILABLE_HE, None)
    period = (first.isoformat(), last.isoformat())
    if ((today or _today()) - first).days > RUN_NEWS_KEPT_DAYS:
        return _block("old", RUN_OLD_HE, period)
    if finnhub is None:
        return _block("unavailable", UNAVAILABLE_HE, period)
    try:
        answer = finnhub.company_news(ticker, period[0], period[1])
    except PriceError as exc:
        log.warning("%s news of a run unavailable (status=%s)", PROVIDER, exc.status)
        return _block("unavailable", UNAVAILABLE_HE, period)
    raw = answer.get("articles") if isinstance(answer, dict) else None
    capped = isinstance(raw, list) and len(raw) >= PROVIDER_FULL_ANSWER
    articles = prepare_articles(raw, period[0], period[1])
    if not articles:
        return _block("empty", RUN_EMPTY_HE, period, provider_capped=capped)
    return _block("ok", "", period, articles=articles[:MAX_ARTICLES], received=len(articles),
                  first=articles[-1]["published"], last=articles[0]["published"], provider_capped=capped)


def unavailable_news(filing: dict[str, Any] | None = None) -> dict[str, Any]:
    return _block("unavailable", UNAVAILABLE_HE, news_period(filing) if filing else None)


def build_news(ticker: str, filing: dict[str, Any], finnhub: Any) -> dict[str, Any]:
    """The news section's data: status, the period, and the articles as the provider returned them.

    `finnhub` is a client with `company_news(symbol, start, end)`, or None when no key is configured.
    A provider failure gives the "unavailable" block; it never raises for one.
    """
    period = news_period(filing)
    if finnhub is None or period is None:
        return _block("unavailable", UNAVAILABLE_HE, period)
    try:
        answer = finnhub.company_news(ticker, period[0], period[1])
    except PriceError as exc:
        log.warning("%s news unavailable (status=%s)", PROVIDER, exc.status)
        return _block("unavailable", UNAVAILABLE_HE, period)
    answer = answer if isinstance(answer, dict) else {}
    raw = answer.get("articles")
    # a full answer means the provider stopped at its own limit: older articles may exist
    capped = isinstance(raw, list) and len(raw) >= PROVIDER_FULL_ANSWER
    articles = prepare_articles(raw, period[0], period[1])
    fetched_at = answer.get("fetched_at")
    fetched_iso = None
    if isinstance(fetched_at, (int, float)) and not isinstance(fetched_at, bool):
        fetched_iso = datetime.fromtimestamp(fetched_at, tz=timezone.utc).isoformat(timespec="seconds")
    if not articles:
        return _block("empty", EMPTY_HE, period, fetched_at=fetched_iso, provider_capped=capped)
    return _block("ok", "", period, articles=articles[:MAX_ARTICLES], received=len(articles),
                  first=articles[-1]["published"], last=articles[0]["published"], fetched_at=fetched_iso,
                  provider_capped=capped)
