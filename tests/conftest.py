import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import requests

from backend import sec_client
from backend.filings import Filing, filing_url, list_periodic_filings

FIXTURES = Path(__file__).parent / "fixtures"
NVDA_CIK = 1045810
LATEST_ACCN = "0001045810-26-000075"
PREVIOUS_ACCN = "0001045810-26-000052"
LATEST_URL = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000075/nvda-20260726.htm"
TEST_UA = "Test Suite tester@example.com"


@pytest.fixture(autouse=True)
def block_network(request, monkeypatch):
    if request.node.get_closest_marker("live"):
        return
    # unit tests never build real price clients from a developer's .env
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    monkeypatch.delenv("TIINGO_API_KEY", raising=False)
    # ... and never a real Supabase client: without these there is no login at all
    for name in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SESSION_SECRET_KEY",
                 "SITE_URL"):
        monkeypatch.delenv(name, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("network access is not allowed in unit tests")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", refuse)


@pytest.fixture(scope="session")
def nvda_facts() -> dict[str, Any]:
    return json.loads((FIXTURES / "nvda_companyfacts_min.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def nvda_submissions() -> dict[str, Any]:
    return json.loads((FIXTURES / "nvda_submissions_min.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def nvda_filings(nvda_submissions) -> list[Filing]:
    return list_periodic_filings(nvda_submissions, NVDA_CIK)


@pytest.fixture
def latest(nvda_filings) -> Filing:
    return next(x for x in nvda_filings if x.accession == LATEST_ACCN)


@pytest.fixture
def previous(nvda_filings) -> Filing:
    return next(x for x in nvda_filings if x.accession == PREVIOUS_ACCN)


def with_filings(submissions: dict[str, Any], rows: list[dict[str, str]]) -> dict[str, Any]:
    """A copy of a submissions document with extra filings on top; each row may set form, filingDate,
    reportDate, items, accessionNumber and primaryDocument."""
    import copy

    out = copy.deepcopy(submissions)
    recent = out["filings"]["recent"]
    count = len(recent["form"])
    recent.setdefault("items", [""] * count)
    for n, row in enumerate(rows):
        defaults = {"form": "8-K", "filingDate": "2026-11-17", "reportDate": "2026-11-17", "items": "2.02,9.01",
                    "accessionNumber": f"0001045810-26-9{n:05d}", "primaryDocument": f"nvda-8k-{n}.htm"}
        for column in recent:
            recent[column].insert(n, row.get(column, defaults.get(column, "")))
    return out


def make_filing(form="10-Q", accession="0000000001-26-000001", report_date="2026-06-30",
                filing_date="2026-08-01", cik=1, doc="x-20260630.htm") -> Filing:
    return Filing(form, accession, filing_date, report_date, doc, cik, filing_url(cik, accession, doc))


def make_facts(accession: str, rows: list[tuple]) -> dict[str, Any]:
    """rows: (tag, start|None, end, value[, accn, form, unit]); builds a minimal companyfacts document."""
    gaap: dict[str, Any] = {}
    for tag, start, end, val, *extra in rows:
        accn, form, unit = (extra + [None, None, None])[:3]
        fact = {"end": end, "val": val, "accn": accn or accession, "form": form or "10-Q",
                "filed": "2026-08-01"}
        if start:
            fact["start"] = start
        gaap.setdefault(tag, {"units": {}})["units"].setdefault(unit or "USD", []).append(fact)
    return {"cik": 1, "entityName": "TEST", "facts": {"us-gaap": gaap}}


class FakeResponse:
    def __init__(self, status_code=200, data: Any = None, headers=None, content: bytes | None = None):
        self.status_code = status_code
        self._data = data
        self.headers = headers or {}
        self.content = content if content is not None else (
            json.dumps(data).encode("utf-8") if data is not None else b"")

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data

    def iter_content(self, chunk_size=65536):
        for start in range(0, len(self.content), chunk_size):
            yield self.content[start:start + chunk_size]

    def close(self):
        self.closed = True


class FakeSession:
    """routes: url -> response | list of responses (consumed in order, last repeats)."""

    def __init__(self, routes: dict[str, Any]):
        self.routes = {k: (list(v) if isinstance(v, list) else [v]) for k, v in routes.items()}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        queue = self.routes.get(url)
        if queue is None:
            return FakeResponse(404)
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item


# ---- a quarter announced before its full report: the real NVDA announcement of 17.11.2026 ----

ANNOUNCED_ACCN = "0001045810-26-000088"
ANNOUNCED_FOLDER = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000088"
ANNOUNCED_INDEX_URL = f"{ANNOUNCED_FOLDER}/{ANNOUNCED_ACCN}-index-headers.html"
ANNOUNCED_EXHIBIT_URL = f"{ANNOUNCED_FOLDER}/q3fy27pr.htm"
ANNOUNCED_ROW = {"filingDate": "2026-11-17", "reportDate": "2026-11-17", "items": "2.02,9.01",
                 "accessionNumber": ANNOUNCED_ACCN, "primaryDocument": "nvda-20261117.htm"}


@pytest.fixture(scope="session")
def nvda_announced() -> dict[str, Any]:
    """Recorded from SEC: the announcement's index, its press release (tables only) and the official
    figures of the same quarter a year earlier (the 10-Q for the quarter ended 26.10.2025)."""
    return json.loads((FIXTURES / "nvda_announced_quarter.json").read_text(encoding="utf-8"))


YEAR_AGO_ACCN = "0001045810-25-000209"
# the quarter two years back (ended 28.7.2024) as NVDA reported it: a year ago the company was already at stage 7
NVDA_TWO_YEARS_BACK = {"Revenues": 30_040_000_000, "OperatingIncomeLoss": 18_642_000_000, "NetIncomeLoss": 16_599_000_000}


def with_year_ago_report(submissions: dict[str, Any], facts: dict[str, Any], before: dict[str, float] | None = None,
                         then: dict[str, float] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """(submissions, facts) of NVDA with the 10-Q of the comparable quarter (ended 27.7.2025) on EDGAR.

    `before` is the quarter two years back by tag (default: what NVDA reported), and `then` replaces the
    comparable quarter as that report stated it (default: as the latest report states it). The page
    reads from this report where the company stood a year ago.
    """
    import copy

    submissions, facts = copy.deepcopy(submissions), copy.deepcopy(facts)
    recent = submissions["filings"]["recent"]
    row = {"form": "10-Q", "accessionNumber": YEAR_AGO_ACCN, "reportDate": "2025-07-27", "filingDate": "2025-08-27",
           "primaryDocument": "nvda-20250727.htm"}
    for column in recent:
        recent[column].append(row.get(column, ""))
    before = NVDA_TWO_YEARS_BACK if before is None else before
    for tag in ("Revenues", "OperatingIncomeLoss", "NetIncomeLoss"):
        entries = facts["facts"]["us-gaap"][tag]["units"]["USD"]
        stated = next(x["val"] for x in entries
                      if x["accn"] == LATEST_ACCN and (x.get("start"), x["end"]) == ("2025-04-28", "2025-07-27"))
        base = {"accn": YEAR_AGO_ACCN, "fy": 2026, "fp": "Q2", "form": "10-Q", "filed": "2025-08-27"}
        entries.append({"start": "2025-04-28", "end": "2025-07-27", "val": (then or {}).get(tag, stated), **base})
        if tag in before:
            entries.append({"start": "2024-04-29", "end": "2024-07-28", "val": before[tag], **base})
    return submissions, facts


def announced_company(submissions: dict[str, Any], facts: dict[str, Any], recorded: dict[str, Any],
                      rows: tuple = (ANNOUNCED_ROW,)) -> tuple[dict[str, Any], dict[str, Any]]:
    """(submissions, facts) of NVDA with the announcement pending and the year-ago 10-Q on EDGAR."""
    import copy

    submissions = with_filings(submissions, [*rows, recorded["year_ago_filing"]])
    facts = copy.deepcopy(facts)
    gaap = facts["facts"]["us-gaap"]
    for tag, entries in recorded["year_ago_facts"].items():
        gaap.setdefault(tag, {"units": {}})["units"].setdefault("USD", []).extend(copy.deepcopy(entries))
    return submissions, facts


def announced_routes(recorded: dict[str, Any], exhibit_html: str | None = None) -> dict[str, Any]:
    """What www.sec.gov serves for the announcement: its index and the press release."""
    body = recorded["exhibit_html"] if exhibit_html is None else exhibit_html
    return {
        ANNOUNCED_INDEX_URL: FakeResponse(200, content=recorded["index_headers"].encode("utf-8")),
        ANNOUNCED_EXHIBIT_URL: FakeResponse(200, content=body.encode("utf-8")),
    }


@pytest.fixture
def fake_time(monkeypatch):
    clock = SimpleNamespace(now=1000.0, sleeps=[])

    def sleep(seconds):
        clock.sleeps.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(sec_client, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    return clock


TICKERS = {
    "0": {"cik_str": NVDA_CIK, "ticker": "NVDA", "title": "NVIDIA CORP"},
    "1": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
    "2": {"cik_str": 789019, "ticker": "MSFT", "title": "MICROSOFT CORP"},
    "3": {"cik_str": 1067983, "ticker": "BRK-B", "title": "BERKSHIRE HATHAWAY INC"},
    "4": {"cik_str": 999999, "ticker": "EMPT", "title": "EMPTY FILER INC"},
}


@pytest.fixture
def nvda_session(nvda_facts, nvda_submissions):
    return FakeSession({
        sec_client.TICKERS_URL: FakeResponse(200, TICKERS),
        sec_client.SUBMISSIONS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_submissions),
        sec_client.COMPANY_FACTS_URL.format(cik=NVDA_CIK): FakeResponse(200, nvda_facts),
    })


@pytest.fixture
def nvda_client(nvda_session, fake_time):
    return sec_client.SecClient(TEST_UA, session=nvda_session)


# ---- price provider stubs (shared by valuation and page tests) ----

class StubFinnhub:
    def __init__(self, quote=None, peers=(), metrics=None, failing=(), peers_error=None, quote_error=None,
                 news=(), news_error=None, calendar=(), calendar_error=None):
        self._quote, self._peers, self._metrics = quote, list(peers), metrics or {}
        self.failing, self.peers_error, self.quote_error = set(failing), peers_error, quote_error
        self._news, self.news_error = list(news), news_error
        self._calendar, self.calendar_error = list(calendar), calendar_error
        self.calls = []

    def earnings_calendar(self, symbol, start, end):
        self.calls.append(("earnings_calendar", symbol, start, end))
        if self.calendar_error:
            raise self.calendar_error
        return {"entries": [dict(e) for e in self._calendar], "fetched_at": 1_800_000_000.0}

    def company_news(self, symbol, start, end):
        self.calls.append(("company_news", symbol, start, end))
        if self.news_error:
            raise self.news_error
        return {"articles": [dict(a) for a in self._news], "fetched_at": 1_800_000_000.0}

    def quote(self, symbol):
        self.calls.append(("quote", symbol))
        if self.quote_error:
            raise self.quote_error
        return self._quote

    def peers(self, symbol):
        self.calls.append(("peers", symbol))
        if self.peers_error:
            raise self.peers_error
        return {"peers": self._peers, "fetched_at": 1_800_000_000.0}

    def metrics(self, symbol):
        from backend.prices import PriceError

        self.calls.append(("metrics", symbol))
        if symbol in self.failing:
            raise PriceError(status=503)
        m = self._metrics.get(symbol, {"pe_ttm": None, "eps_ttm": None, "market_cap": None})
        return {**m, "fetched_at": 1_800_000_000.0}


class StubTiingo:
    def __init__(self, closes, error=None):
        self._closes, self.error, self.calls = closes, error, []

    def daily_closes(self, symbol, start):
        self.calls.append((symbol, start))
        if self.error:
            raise self.error
        return {"closes": self._closes, "fetched_at": 1_800_000_000.0}


QUOTE = {"price": 203.48, "previous_close": 206.69, "timestamp": 1793814988, "fetched_at": 1793820231.5}
CLOSES = [("2026-07-20", 203.28), ("2026-07-23", 208.76), ("2026-07-24", 206.84), ("2026-07-27", 196.51),
          ("2026-04-24", 100.0), ("2026-01-23", 50.0)]
PEER_METRICS = {
    "AVGO": {"pe_ttm": 41.5, "eps_ttm": 7.8, "market_cap": 1_589_762},
    "AMD": {"pe_ttm": 80.0, "eps_ttm": 2.0, "market_cap": 300_000},
    "INTC": {"pe_ttm": None, "eps_ttm": -1.2, "market_cap": 150_000},
    "MU": {"pe_ttm": 20.0, "eps_ttm": 5.0, "market_cap": 200_000},
    "TXN": {"pe_ttm": 30.0, "eps_ttm": 5.0, "market_cap": 180_000},
    "NVDA": {"pe_ttm": 25.8, "eps_ttm": 7.91, "market_cap": 4_981_229},
}


# ---- Supabase stub: accounts and saved analyses in memory, with the same ownership rule as the real table ----

TEST_SECRET = "unit-test-session-secret-0123456789abcdef"


class StubSupabase:
    """In-memory stand-in for `SupabaseClient`. Rows are kept per user, as row level security does."""

    def __init__(self, confirm_email=False, token_seconds=3600, clock=None):
        import itertools
        import time
        import uuid

        self._uuid, self._count = uuid, itertools.count(1)
        self._clock = clock or time.time
        self.confirm_email, self.token_seconds = confirm_email, token_seconds
        self.users: dict[str, dict[str, str]] = {}      # email -> {id, password}
        self.tokens: dict[str, str] = {}                # access token -> user id
        self.refresh_tokens: dict[str, str] = {}        # refresh token -> user id
        self.rows: list[dict[str, Any]] = []
        self.pending: dict[str, dict[str, Any]] = {}    # email -> {challenge, redirect_to}, until confirmed
        self.calls: list[tuple] = []
        self.fail: dict[str, Exception] = {}            # method name -> error to raise

    def _maybe_fail(self, name):
        if name in self.fail:
            raise self.fail[name]

    def _session(self, user_id, email):
        from backend.supabase_client import AuthSession

        n = next(self._count)
        access, refresh = f"access-{n}-{self._uuid.uuid4().hex}", f"refresh-{n}"
        self.tokens[access], self.refresh_tokens[refresh] = user_id, user_id
        return AuthSession(user_id, email, access, refresh, int(self._clock()) + self.token_seconds)

    def _user(self, token):
        from backend.supabase_client import SessionExpired

        if token not in self.tokens:
            raise SessionExpired(401, "bad_jwt")
        return self.tokens[token]

    def add_user(self, email, password):
        self.users[email] = {"id": str(self._uuid.uuid4()), "password": password}
        return self.users[email]["id"]

    def sign_up(self, email, password, code_challenge=None, redirect_to=None):
        from backend.supabase_client import UserExists

        self.calls.append(("sign_up", email))
        self._maybe_fail("sign_up")
        if not self.confirm_email:
            if email in self.users:
                raise UserExists(422, "user_already_exists")
            return self._session(self.add_user(email, password), email)   # a challenge is ignored here
        # As at Supabase when it wants confirmed emails: a repeated sign-up is answered like a new one
        # (so nobody learns whether the address is registered), and it never replaces the password.
        if email not in self.users:
            self.add_user(email, password)
            self.pending[email] = {}
        if email in self.pending:                      # not confirmed yet: the email goes out (again)
            self.pending[email] = {"challenge": code_challenge, "redirect_to": redirect_to}
        return None

    def click_email_link(self, email):
        """What Supabase does when the link in the confirmation email is opened: the address is
        confirmed there and then, and the visitor is sent back with a one-time code. Returns the code."""
        del self.pending[email]
        return str(self._uuid.uuid4())

    def sign_in(self, email, password):
        from backend.supabase_client import EmailNotConfirmed, InvalidCredentials

        self.calls.append(("sign_in", email))
        self._maybe_fail("sign_in")
        user = self.users.get(email)
        if user is None or user["password"] != password:
            raise InvalidCredentials(400, "invalid_credentials")
        if email in self.pending:
            raise EmailNotConfirmed(400, "email_not_confirmed")
        return self._session(user["id"], email)

    def refresh(self, refresh_token):
        from backend.supabase_client import SessionExpired

        self.calls.append(("refresh",))
        self._maybe_fail("refresh")
        user_id = self.refresh_tokens.pop(refresh_token, None)
        if user_id is None:
            raise SessionExpired(400, "refresh_token_not_found")
        email = next(e for e, u in self.users.items() if u["id"] == user_id)
        return self._session(user_id, email)

    def sign_out(self, access_token):
        self.calls.append(("sign_out",))
        self._maybe_fail("sign_out")
        # as at Supabase: the refresh tokens are revoked, and an access token that was already
        # issued is still accepted by the database until it expires
        user_id = self.tokens.get(access_token)
        for token in [t for t, u in self.refresh_tokens.items() if u == user_id]:
            del self.refresh_tokens[token]

    def list_analyses(self, access_token, limit):
        self.calls.append(("list_analyses", limit))
        self._maybe_fail("list_analyses")
        user_id = self._user(access_token)
        mine = sorted((r for r in self.rows if r["user_id"] == user_id), key=lambda r: r["saved_at"], reverse=True)
        return [{**{k: v for k, v in r.items() if k not in ("snapshot", "user_id")}, "stage": self._stage_of(r)}
                for r in mine[:limit]]

    @staticmethod
    def _stage_of(row):
        """What the database returns for snapshot->n->comparisons->0->stage->to: the value, or null when the path breaks."""
        node = row.get("snapshot")
        for key in ("n", "comparisons", 0, "stage", "to"):
            if isinstance(key, int):
                node = node[key] if isinstance(node, list) and len(node) > key else None
            else:
                node = node.get(key) if isinstance(node, dict) else None
        return node

    def get_analysis(self, access_token, analysis_id):
        self.calls.append(("get_analysis", analysis_id))
        self._maybe_fail("get_analysis")
        user_id = self._user(access_token)
        return next((dict(r) for r in self.rows if r["id"] == analysis_id and r["user_id"] == user_id), None)

    def save_analysis(self, access_token, row):
        import copy
        from datetime import datetime, timezone

        self.calls.append(("save_analysis", row.get("ticker")))
        self._maybe_fail("save_analysis")
        user_id = self._user(access_token)
        stamp = datetime.fromtimestamp(1_800_000_000 + next(self._count), tz=timezone.utc).isoformat()
        stored = {**copy.deepcopy(row), "user_id": user_id, "saved_at": stamp}
        for existing in self.rows:
            if existing["user_id"] == user_id and existing["accession"] == row["accession"]:
                existing.update(stored)
                return
        self.rows.append({"id": str(self._uuid.uuid4()), **stored})
