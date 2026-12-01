"""Rate-limited, retrying HTTP client for SEC EDGAR (www.sec.gov / data.sec.gov)."""
import difflib
import html
import logging
import os
import re
import threading
import time
from time import time as _wall_time
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from backend.cache import JsonDiskCache
from backend.config import ConfigError

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
COMPANY_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
ALLOWED_HOSTS = frozenset({"www.sec.gov", "data.sec.gov"})
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
TICKER_MAP_TTL = 24 * 60 * 60
# Disk-cache lifetime in seconds: the ticker list changes slowly, filings show up within hours.
DISK_TTL_TICKERS = 24 * 60 * 60
DISK_TTL_DEFAULT = 6 * 60 * 60
# A document inside a filing never changes once it is filed.
DISK_TTL_FILING_DOCUMENT = 30 * 24 * 60 * 60
# Documents of a filing: only this folder shape, only www.sec.gov, only plain .htm names.
_ACCESSION_RE = re.compile(r"^\d{10}-\d{2}-\d{6}$", re.ASCII)
_EXHIBIT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)*\.html?$")
_FILING_DOCUMENT_RE = re.compile(
    r"^https://www\.sec\.gov/Archives/edgar/data/[1-9]\d{0,9}/\d{18}/"
    r"(?:\d{10}-\d{2}-\d{6}-index-headers\.html|[A-Za-z0-9][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)*\.html?)$", re.ASCII)
RESULTS_EXHIBIT_PREFIX = "EX-99"  # press releases and other "additional exhibits" of an 8-K
MAX_EXHIBIT_NAME = 120
MAX_EXHIBITS = 6
MAX_INDEX_BYTES = 1 * 1024 * 1024
MAX_DOCUMENT_BYTES = 8 * 1024 * 1024
DOWNLOAD_SECONDS = 45  # whole-download limit, on top of the per-read timeout
_CHUNK = 64 * 1024
_TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")

log = logging.getLogger(__name__)

__all__ = [
    "ConfigError", "SecClient", "SecError", "InvalidTicker", "TickerNotFound",
    "normalize_ticker", "resolve_ticker",
]


class SecError(Exception):
    """Upstream SEC failure. `message_he` is safe to show to users."""

    def __init__(self, message_he: str, status: int | None = None) -> None:
        super().__init__(message_he)
        self.message_he = message_he
        self.status = status


class InvalidTicker(ValueError):
    pass


class TickerNotFound(LookupError):
    def __init__(self, ticker: str, suggestions: list[dict[str, Any]]) -> None:
        super().__init__(ticker)
        self.ticker = ticker
        self.suggestions = suggestions


class SecClient:
    def __init__(
        self,
        user_agent: str,
        session: requests.Session | None = None,
        min_interval: float = 0.11,
        timeout: float = 15,
        max_retries: int = 3,
        cache_dir: str | os.PathLike[str] | None = None,
        wall_clock: Callable[[], float] | None = None,
    ) -> None:
        if not user_agent or not re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", user_agent):
            raise ConfigError("SEC User-Agent must contain a contact email")
        self._user_agent = user_agent
        self._session = session or requests.Session()
        self._min_interval = min_interval
        self._timeout = timeout
        self._max_retries = max_retries
        self._rate_lock = threading.Lock()
        self._next_allowed = 0.0
        self._wall_clock = wall_clock or _wall_time
        self._disk = JsonDiskCache(cache_dir, self._wall_clock) if cache_dir else None
        self._cache_lock = threading.Lock()
        self._ticker_cache: tuple[float, dict[str, dict[str, Any]]] | None = None

    def _throttle(self) -> None:
        # Holding the lock while sleeping serializes callers, so requests stay spaced.
        with self._rate_lock:
            now = time.monotonic()
            wait = self._next_allowed - now
            if wait > 0:
                time.sleep(wait)
                now += wait
            self._next_allowed = now + self._min_interval

    def _get_json(self, url: str) -> Any:
        if urlparse(url).hostname not in ALLOWED_HOSTS or not url.startswith("https://"):
            raise SecError("כתובת לא מורשית.")
        cached = self._disk.read(url) if self._disk else None
        ttl = DISK_TTL_TICKERS if url == TICKERS_URL else DISK_TTL_DEFAULT
        if cached and 0 <= self._wall_clock() - cached[0] < ttl:
            return cached[1]
        try:
            data = self._fetch_json(url)
        except SecError as exc:
            # Only a transient failure (network, 429, 5xx) falls back to an old copy.
            # A 404, a block (403) or a broken answer must surface, not hide behind stale data.
            if cached and (exc.status is None or exc.status in RETRY_STATUSES):
                log.warning("SEC unavailable (status=%s), serving stale cached copy", exc.status)
                return cached[1]
            raise
        if self._disk:
            self._disk.write(url, data)
        return data

    def _fetch_json(self, url: str) -> Any:
        headers = {"User-Agent": self._user_agent, "Accept-Encoding": "gzip, deflate"}
        last_status: int | None = None
        for attempt in range(self._max_retries + 1):
            if attempt:
                time.sleep(min(0.5 * 2 ** (attempt - 1), 8))
            self._throttle()
            try:
                resp = self._session.get(
                    url, headers=headers, timeout=self._timeout, allow_redirects=False
                )
            except requests.RequestException:
                last_status = None
                continue
            last_status = resp.status_code
            if resp.status_code in RETRY_STATUSES:
                continue
            if resp.status_code == 404:
                raise SecError("המידע המבוקש לא נמצא ב-SEC.", 404)
            if resp.status_code != 200:
                raise SecError("SEC החזיר תשובה לא צפויה, נסו שוב מאוחר יותר.", resp.status_code)
            try:
                return resp.json()
            except ValueError:
                raise SecError("התקבלה תשובה לא תקינה מ-SEC.", 200) from None
        raise SecError("שירות SEC אינו זמין כרגע, נסו שוב בעוד רגע.", last_status)

    def _get_filing_text(self, url: str, max_bytes: int) -> str:
        """One HTML document of a filing, as text. The address is checked against the only allowed shape
        (https, www.sec.gov, /Archives/edgar/data/<cik>/<accession>/<plain name>.htm) before anything is sent;
        redirects are never followed and a body over `max_bytes` is refused, never truncated."""
        if not isinstance(url, str) or not _FILING_DOCUMENT_RE.fullmatch(url) or urlparse(url).hostname != "www.sec.gov":
            raise SecError("כתובת לא מורשית.")
        cached = self._disk.read(url) if self._disk else None
        if cached and isinstance(cached[1], str) and len(cached[1]) <= max_bytes and (
                0 <= self._wall_clock() - cached[0] < DISK_TTL_FILING_DOCUMENT):
            return cached[1]
        text = self._fetch_text(url, max_bytes)
        if self._disk:
            self._disk.write(url, text)
        return text

    def _fetch_text(self, url: str, max_bytes: int) -> str:
        headers = {"User-Agent": self._user_agent, "Accept-Encoding": "gzip, deflate"}
        last_status: int | None = None
        for attempt in range(self._max_retries + 1):
            if attempt:
                time.sleep(min(0.5 * 2 ** (attempt - 1), 8))
            self._throttle()
            try:
                resp = self._session.get(
                    url, headers=headers, timeout=self._timeout, allow_redirects=False, stream=True
                )
            except requests.RequestException:
                last_status = None
                continue
            try:
                last_status = resp.status_code
                if resp.status_code in RETRY_STATUSES:
                    continue
                if resp.status_code == 404:
                    raise SecError("המידע המבוקש לא נמצא ב-SEC.", 404)
                if resp.status_code != 200:
                    raise SecError("SEC החזיר תשובה לא צפויה, נסו שוב מאוחר יותר.", resp.status_code)
                try:
                    body = self._read_limited(resp, max_bytes)
                except requests.RequestException:
                    last_status = None
                    continue
            finally:
                resp.close()
            try:
                return body.decode("utf-8")
            except UnicodeDecodeError:
                return body.decode("cp1252", errors="replace")  # older filings are Windows-1252
        raise SecError("שירות SEC אינו זמין כרגע, נסו שוב בעוד רגע.", last_status)

    def _read_limited(self, resp: Any, max_bytes: int) -> bytes:
        declared = resp.headers.get("Content-Length") if resp.headers else None
        if isinstance(declared, str) and declared.isdigit() and int(declared) > max_bytes:
            raise SecError("המסמך ב-SEC גדול מדי.", 200)
        started, received, chunks = time.monotonic(), 0, []
        for chunk in resp.iter_content(chunk_size=_CHUNK):
            received += len(chunk)
            if received > max_bytes:
                raise SecError("המסמך ב-SEC גדול מדי.", 200)
            if time.monotonic() - started > DOWNLOAD_SECONDS:
                raise SecError("שירות SEC אינו זמין כרגע, נסו שוב בעוד רגע.", None)
            chunks.append(chunk)
        return b"".join(chunks)

    def results_exhibits(self, cik: int, accession: str) -> list[dict[str, str]]:
        """The EX-99 HTML documents of one filing: [{"type": "EX-99.1", "url": ...}], EX-99.1 first.

        The list comes from the filing's own index on www.sec.gov. A document name is used only when it
        is a plain .htm file name, so every address stays inside that filing's folder.
        """
        folder = _filing_folder(cik, accession)
        index = self._get_filing_text(f"{folder}/{accession}-index-headers.html", MAX_INDEX_BYTES)
        found: list[dict[str, str]] = []
        seen: set[str] = set()
        for block in html.unescape(index).split("<DOCUMENT>")[1:]:
            kind = re.search(r"<TYPE>([^\s<]{1,20})", block)
            name = re.search(r"<FILENAME>([^\s<]{1,%d})(?=[\s<]|$)" % MAX_EXHIBIT_NAME, block)
            if not kind or not name or not kind.group(1).upper().startswith(RESULTS_EXHIBIT_PREFIX):
                continue
            if not _EXHIBIT_NAME_RE.fullmatch(name.group(1)) or name.group(1) in seen:
                continue
            seen.add(name.group(1))
            found.append({"type": kind.group(1).upper(), "url": f"{folder}/{name.group(1)}"})
        found.sort(key=lambda e: e["type"])
        return found[:MAX_EXHIBITS]

    def filing_document(self, url: str) -> str:
        """The HTML of one document of a filing (untrusted text: parse it, never render it)."""
        return self._get_filing_text(url, MAX_DOCUMENT_BYTES)

    def ticker_map(self) -> dict[str, dict[str, Any]]:
        """TICKER -> {cik: int, title: str}, cached in memory for ~24h."""
        with self._cache_lock:
            cached = self._ticker_cache
            if cached and time.monotonic() - cached[0] < TICKER_MAP_TTL:
                return cached[1]
        raw = self._get_json(TICKERS_URL)
        try:
            mapping = {
                str(row["ticker"]).upper(): {"cik": int(row["cik_str"]), "title": str(row["title"])}
                for row in raw.values()
            }
        except (AttributeError, KeyError, TypeError, ValueError):
            raise SecError("התקבלה תשובה לא תקינה מ-SEC.") from None
        with self._cache_lock:
            self._ticker_cache = (time.monotonic(), mapping)
        return mapping

    def submissions(self, cik: int) -> dict[str, Any]:
        return self._get_json(SUBMISSIONS_URL.format(cik=_valid_cik(cik)))

    def company_facts(self, cik: int) -> dict[str, Any]:
        return self._get_json(COMPANY_FACTS_URL.format(cik=_valid_cik(cik)))


def _valid_cik(cik: int) -> int:
    if isinstance(cik, bool) or not isinstance(cik, int) or not 0 < cik < 10**10:
        raise ValueError("invalid CIK")
    return cik


def _filing_folder(cik: int, accession: str) -> str:
    if not isinstance(accession, str) or not _ACCESSION_RE.fullmatch(accession):
        raise ValueError("invalid accession number")
    return f"https://www.sec.gov/Archives/edgar/data/{_valid_cik(cik)}/{accession.replace('-', '')}"


def normalize_ticker(value: str) -> str:
    ticker = (value or "").strip().upper()
    if not _TICKER_RE.match(ticker):
        raise InvalidTicker("סימול המניה אינו תקין.")
    return ticker


def resolve_ticker(client: SecClient, ticker: str) -> tuple[int, str]:
    """Return (cik, company title) or raise TickerNotFound with up to 5 suggestions."""
    ticker = normalize_ticker(ticker)
    mapping = client.ticker_map()
    # SEC lists share classes with a dash (BRK-B); accept the dotted spelling too.
    for candidate in (ticker, ticker.replace(".", "-")):
        if candidate in mapping:
            entry = mapping[candidate]
            return entry["cik"], entry["title"]
    raise TickerNotFound(ticker, _suggest(mapping, ticker))


def _suggest(mapping: dict[str, dict[str, Any]], ticker: str, limit: int = 5) -> list[dict[str, Any]]:
    picked: list[str] = []

    def add(symbols: list[str]) -> None:
        for symbol in symbols:
            if symbol not in picked and len(picked) < limit:
                picked.append(symbol)

    add(difflib.get_close_matches(ticker, list(mapping), n=limit, cutoff=0.6))
    if len(picked) < limit:
        titles = {sym: info["title"].upper() for sym, info in mapping.items()}
        if len(ticker) >= 3:
            add([s for s, t in titles.items() if any(w.startswith(ticker) for w in t.split())][:limit])
        by_title: dict[str, list[str]] = {}
        for sym, title in titles.items():
            by_title.setdefault(title, []).append(sym)
        for title in difflib.get_close_matches(ticker, list(by_title), n=limit, cutoff=0.6):
            add(by_title[title][:1])
    return [{"ticker": s, "title": mapping[s]["title"]} for s in picked]
