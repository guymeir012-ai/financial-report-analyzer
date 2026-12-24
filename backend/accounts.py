"""Login (Supabase Auth) and saved analyses, for the Flask app.

How the pieces are kept safe:
1. Passwords go straight to Supabase Auth and are never stored, logged or echoed back.
2. The login lives in Flask's signed cookie (HttpOnly, Secure, SameSite=Lax). It holds the user's
   own Supabase tokens, so every database request is made as that user and row level security
   decides what comes back.
3. Every POST must carry the CSRF token of the same cookie; there are no other state-changing forms.
   Opening a summary saves it, and that is a GET: it saves only when the browser says the page was
   opened by the user or from this site, so another site cannot write into a signed-in user's list.
4. A saved analysis is the page's view models as they were (a snapshot). It is rendered through the
   same auto-escaping template, and every link in it is checked again before it is shown.

When SUPABASE_URL, SUPABASE_ANON_KEY and SESSION_SECRET_KEY are not all set, none of this is
registered: the analyzer works as before, with no login.
"""
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from collections import deque
from datetime import date, timedelta
from typing import Any, Callable
from urllib.parse import urlsplit

from flask import Flask, g, redirect, render_template, request, session, url_for

from backend.config import (
    ConfigError, get_session_secret, get_site_url, get_supabase_anon_key, get_supabase_url,
)
from backend.conclusions import clean_conclusions
from backend.filings import PERIODIC_FORMS
from backend.news import safe_news_url
from backend.next_report import clean_next_report
from backend.short_candidate import clean_candidate_view
from backend.supabase_client import (
    EmailNotConfirmed, InvalidCredentials, InvalidInput, RateLimited, SessionExpired, SignupClosed,
    SupabaseClient, SupabaseError, UserExists, WeakPassword, is_uuid,
)
from backend.views import (
    ISRAEL_CLOCK_HE, clean_guidance_view, clean_reaction_view, format_date, format_israel_time, safe_sec_url,
)

log = logging.getLogger(__name__)

UNSET: Any = object()

SESSION_DAYS = 7
REFRESH_MARGIN = 60               # seconds before expiry at which the access token is renewed
MAX_FORM_BYTES = 16 * 1024
MIN_PASSWORD, MAX_PASSWORD = 8, 72   # 72 bytes is what the password hash (bcrypt) can take
MAX_EMAIL = 254
ATTEMPTS, ATTEMPT_WINDOW = 20, 300   # failed sign-ins per address, per five minutes
SIGNUPS, SIGNUP_WINDOW = 5, 3600     # sign-ups per address, per hour (an address is never proven by email)

SNAPSHOT_VERSION = 1
SNAPSHOT_PARTS = ("s", "v", "n", "w", "a", "k")   # "k", the conclusions, came later and may be missing
# the market reaction, the guidance, the line that sets them against the report, and what to look for in the next
# report: stored when shown
OPTIONAL_PARTS = ("r", "g", "c", "x")
MAX_SNAPSHOT_BYTES = 256_000        # a real page is 50 to 130 KB; the table refuses more than 300 KB
MAX_SNAPSHOT_DEPTH = 40
MAX_SNAPSHOT_NODES = 15_000         # values of any kind in a stored snapshot; a real page has 2,000 to 6,000
MAX_SNAPSHOT_LIST = 250             # items in any one list; the longest real one is the news, at most 250
MAX_SAVED_PAGE_BYTES = 1_500_000    # a real saved page is about 130 KB
# What the template walks over, and how long each may be. A text or a dictionary under one of these names
# is refused: a template would walk a text letter by letter and draw a block for each one.
_LOOPED = {"comparisons": 6, "rows": 40, "highlights": 12, "notes_he": 12, "components": 24, "missing": 24,
           "extra_he": 12, "explanation": 12, "bars": 12, "columns": 40, "points": 40, "strong": 24, "check": 24, "lines": 12}
_LOOPED_NEWS = {"top": MAX_SNAPSHOT_LIST, "more": MAX_SNAPSHOT_LIST}
MAX_COMPANY = 200
RECENT_LIMIT = 10
COOKIE_NAME = "__Host-session"

_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_TICKER_RE = re.compile(r"[A-Z0-9.-]{1,10}")
_ACCESSION_RE = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
_CODE_RE = re.compile(r"[A-Za-z0-9_-]{8,200}")      # the one-time code of a confirmation link
CONFIRM_PATH = "/confirmed"

BAD_FORM_HE = "פג תוקף הטופס. רעננו את העמוד ונסו שוב."
MISSING_HE = "הזינו כתובת מייל תקינה וסיסמה."
BAD_LOGIN_HE = "כתובת המייל או הסיסמה שגויות."
NOT_CONFIRMED_HE = "כתובת המייל עוד לא אושרה. לחצו על הקישור ששלחנו אליה, ונסו שוב."
TOO_MANY_HE = "יותר מדי ניסיונות. נסו שוב בעוד כמה דקות."
UNAVAILABLE_HE = "אי אפשר להתחבר כרגע. נסו שוב בעוד כמה דקות."
SHORT_PASSWORD_HE = f"הסיסמה צריכה לפחות {MIN_PASSWORD} תווים."
LONG_PASSWORD_HE = "הסיסמה ארוכה מדי."
WEAK_PASSWORD_HE = "הסיסמה חלשה מדי. בחרו סיסמה ארוכה ומורכבת יותר."
MISMATCH_HE = "שתי הסיסמאות לא זהות."
SIGNUP_FAILED_HE = "ההרשמה לא הושלמה. אם כבר נרשמתם עם הכתובת הזו, אפשר להיכנס."
SIGNUP_CLOSED_HE = "ההרשמה סגורה כרגע."
CONFIRM_SENT_HE = "שלחנו מייל אישור לכתובת שהזנתם. אחרי האישור אפשר להיכנס."
# says nothing about what happened: the address of this page can be typed by anyone
CONFIRMED_HE = "היכנסו לחשבון כדי להמשיך."
CONFIRM_FAILED_HE = ("הקישור כבר לא בתוקף. אם הכתובת כבר אושרה, אפשר להיכנס. "
                     "אם לא, הירשמו שוב עם אותה כתובת ונשלח קישור חדש.")
SAVED_MISSING_HE = "הניתוח השמור לא נמצא."
SAVED_UNREADABLE_HE = "הניתוח נשמר בגרסה קודמת של המערכת ואי אפשר להציג אותו. אפשר לפתוח ניתוח עדכני מדף הבית."
SAVED_UNAVAILABLE_HE = "לא הצלחנו לטעון את הניתוחים השמורים. נסו שוב בעוד כמה דקות."


class AttemptLimiter:
    """At most `limit` attempts per key in any `window` seconds. In memory, per server process."""

    MAX_KEYS = 10_000

    def __init__(self, limit: int = ATTEMPTS, window: float = ATTEMPT_WINDOW, clock: Callable[[], float] = time.monotonic):
        self._limit, self._window, self._clock = limit, window, clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, key: str) -> bool:
        """True when the key has used up its attempts. Records nothing."""
        now = self._clock()
        with self._lock:
            hits = self._hits.get(key)
            if not hits:
                return False
            while hits and now - hits[0] >= self._window:
                hits.popleft()
            return len(hits) >= self._limit

    def allow(self, key: str) -> bool:
        """Record one attempt for the key; False (and nothing recorded) when it has none left."""
        now = self._clock()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self._window:
                hits.popleft()
            if len(hits) >= self._limit:
                return False
            hits.append(now)
            if len(self._hits) > self.MAX_KEYS:
                stale = [k for k, v in self._hits.items() if not v or now - v[-1] >= self._window]
                for k in stale:
                    del self._hits[k]
                if len(self._hits) > self.MAX_KEYS:      # still full of live keys: drop the oldest half
                    for k in sorted(self._hits, key=lambda k: self._hits[k][-1])[:self.MAX_KEYS // 2]:
                        del self._hits[k]
            return True


# ---- the snapshot of a summary page ----

def pack_snapshot(views: dict[str, Any]) -> dict[str, Any] | None:
    """The page's view models as plain JSON, or None when they cannot be stored as they are."""
    snapshot = {part: views.get(part) for part in SNAPSHOT_PARTS}
    snapshot.update({part: views[part] for part in OPTIONAL_PARTS if views.get(part) is not None})
    try:
        text = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        return None
    if len(text.encode("utf-8", "replace")) > MAX_SNAPSHOT_BYTES:
        return None
    return json.loads(text)


def _recheck_links(node: Any, news: bool, budget: list[int], depth: int = 0) -> None:
    """Every link in a stored snapshot goes through the same rule as on a freshly built page.

    The news section may link to any site that passes the news rule, and the host shown next to the
    link is always the link's real host. Everywhere else only links to www.sec.gov are kept.
    Raises ValueError for a snapshot that is deeper or larger than a page can be, or that holds
    something other than a list where the template expects one.
    """
    budget[0] -= 1
    if depth > MAX_SNAPSHOT_DEPTH or budget[0] < 0:
        raise ValueError("snapshot is nested too deeply or is too large")
    if isinstance(node, list):
        if len(node) > MAX_SNAPSHOT_LIST:
            raise ValueError("a list in the snapshot is longer than any list of a page")
        for item in node:
            _recheck_links(item, news, budget, depth + 1)
        return
    if not isinstance(node, dict):
        return
    if "url" in node:
        checked = safe_news_url(node["url"]) if news else None
        if news:
            node["url"] = checked[0] if checked else None
        else:
            node["url"] = safe_sec_url(node["url"])
        if "host" in node:
            node["host"] = checked[1] if checked else None
    looped = _LOOPED_NEWS if news else _LOOPED
    for key, value in node.items():
        if key in looped and (isinstance(value, (str, dict)) or (isinstance(value, list) and len(value) > looped[key])):
            raise ValueError("the snapshot holds something the page cannot walk over")
        _recheck_links(value, news, budget, depth + 1)


def unpack_snapshot(row: dict[str, Any]) -> dict[str, Any] | None:
    """The view models of a saved row, ready for the template; None when it is not one of ours."""
    snapshot = row.get("snapshot")
    if row.get("snapshot_version") != SNAPSHOT_VERSION or not isinstance(snapshot, dict):
        return None
    s, v, n, w, a = (snapshot.get(part) for part in ("s", "v", "n", "w", "a"))
    if not all(isinstance(part, dict) for part in (s, v, n, w)) or not (a is None or isinstance(a, dict)):
        return None
    if not isinstance(s.get("latest"), dict) or not isinstance(s.get("rows"), list):
        return None
    budget = [MAX_SNAPSHOT_NODES]
    try:
        for name in SNAPSHOT_PARTS + OPTIONAL_PARTS:
            _recheck_links(snapshot.get(name), name == "w", budget)
    except (ValueError, RecursionError):
        return None
    k, g = clean_conclusions(snapshot.get("k")), clean_guidance_view(snapshot.get("g"))
    if k and not (g and (g.get("flag") or (g.get("year_ago") or {}).get("flag") or g.get("near"))):
        # the line about the guidance points at a block that says something (an emphasis, or a range around the
        # reported quarter): without that block it says nothing
        k = k | {"check": [item for item in k["check"] if item.get("key") != "guidance"]}
    r = clean_reaction_view(snapshot.get("r"))
    return {"s": s, "v": v, "n": n, "w": w, "a": a, "k": k, "r": r, "g": g,
            "c": clean_candidate_view(snapshot.get("c"), r, g, n), "x": clean_next_report(snapshot.get("x"), g, n)}


def own_navigation() -> bool:
    """True when this page was opened by the user or from this site, and not by another site.

    Browsers send the session cookie on a link or a redirect from any site (SameSite=Lax), and
    opening a summary saves it. Without this check another site could fill a signed-in user's list,
    and push their real analyses out of it. Modern browsers say where a request came from in
    Sec-Fetch-Site; for older ones the Referer is compared with this site (the pages ask the
    browser to send it inside the site, see Referrer-Policy). A request that says neither is not
    taken as the user's own: the page opens, nothing is saved, and the page offers to save it.
    """
    if request.method != "GET":
        return False
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None:
        return site.strip().lower() in ("same-origin", "none")
    referer = request.headers.get("Referer")
    if not referer:
        return False
    try:
        theirs, ours = urlsplit(referer), urlsplit(request.host_url)
    except ValueError:
        return False
    return (theirs.scheme, theirs.netloc) == (ours.scheme, ours.netloc)


def _iso_day(value: Any) -> str | None:
    try:
        return date.fromisoformat(value).isoformat() if isinstance(value, str) else None
    except ValueError:
        return None


def build_row(ticker: Any, company: Any, filing: dict[str, Any], views: dict[str, Any]) -> dict[str, Any] | None:
    """The row to store for one analysis, or None when something about it is not as expected."""
    form, accession = filing.get("form"), filing.get("accession")
    if not (isinstance(ticker, str) and _TICKER_RE.fullmatch(ticker) and form in PERIODIC_FORMS
            and isinstance(accession, str) and _ACCESSION_RE.fullmatch(accession)):
        return None
    company = company.strip()[:MAX_COMPANY] if isinstance(company, str) else ""
    snapshot = pack_snapshot(views)
    if snapshot is None:
        return None
    return {
        "ticker": ticker, "company": company or ticker, "form": form, "accession": accession,
        "report_date": _iso_day(filing.get("report_date")), "filing_date": _iso_day(filing.get("filing_date")),
        "snapshot_version": SNAPSHOT_VERSION, "snapshot": snapshot,
    }


def _recent_item(row: dict[str, Any]) -> dict[str, Any] | None:
    """One line of the "recent analyses" list. Everything in a row may have been written by its user."""
    if not is_uuid(row.get("id")):
        return None
    text = {k: (row.get(k) if isinstance(row.get(k), str) else "") for k in
            ("ticker", "company", "form", "report_date", "saved_at")}
    stage = row.get("stage")
    return {
        "id": row["id"].lower(), "ticker": text["ticker"][:10], "company": text["company"][:MAX_COMPANY],
        "form": text["form"][:10], "report_date": format_date(text["report_date"])[:10],
        "saved_at": format_israel_time(text["saved_at"])[:16],
        "stage": stage if type(stage) is int and 1 <= stage <= 7 else None,     # a whole number of the model, or nothing
    }


# ---- configuration ----

def _resolve(supabase: Any, secret: Any) -> tuple[Any, str | None]:
    """(client, secret) when login is fully configured, otherwise (None, None). Never raises."""
    try:
        if secret is UNSET:
            secret = get_session_secret()
        if supabase is UNSET:
            url, key = get_supabase_url(), get_supabase_anon_key()
            if bool(url) != bool(key):
                log.warning("Login is off: SUPABASE_URL and SUPABASE_ANON_KEY must both be set")
            supabase = SupabaseClient(url, key) if url and key else None
    except ConfigError as exc:
        log.error("Login is off: %s", exc)
        return None, None
    if supabase is not None and not secret:
        log.warning("Login is off: SESSION_SECRET_KEY is not set")
    if supabase is None or not secret:
        return None, None
    return supabase, secret


class Accounts:
    """What the rest of the app needs from the login: who is signed in, and their saved analyses."""

    def __init__(self, supabase: Any, clock: Callable[[], float] = time.time):
        self._supabase, self._clock = supabase, clock

    # ---- the session cookie ----

    def user(self) -> dict[str, str] | None:
        uid, email = session.get("uid"), session.get("email")
        if not (isinstance(uid, str) and isinstance(email, str) and is_uuid(uid)):
            return None
        return {"id": uid, "email": email}

    def start(self, auth: Any) -> None:
        session.clear()
        session.permanent = True
        session.update(uid=auth.user_id, email=auth.email, at=auth.access_token, rt=auth.refresh_token,
                       exp=int(auth.expires_at), csrf=secrets.token_urlsafe(32))

    def end(self) -> None:
        session.clear()

    def csrf_token(self) -> str:
        token = session.get("csrf")
        if not isinstance(token, str) or not token:
            token = session["csrf"] = secrets.token_urlsafe(32)
        return token

    def csrf_ok(self) -> bool:
        expected, sent = session.get("csrf"), request.form.get("csrf_token", "")
        if not isinstance(expected, str) or not expected or not sent:
            return False
        return hmac.compare_digest(sent.encode("utf-8"), expected.encode("utf-8"))

    def _token(self) -> str | None:
        """The signed-in user's access token, renewed when it is about to expire; None when there is none."""
        user = self.user()
        token, expires = session.get("at"), session.get("exp")
        if user is None or not isinstance(token, str) or not isinstance(expires, int):
            return None
        left = expires - self._clock()
        if left > REFRESH_MARGIN:
            return token
        try:
            fresh = self._supabase.refresh(session.get("rt") or "")
        except SessionExpired:
            self.end()
            return None
        except SupabaseError as exc:
            log.warning("Renewing the login failed (status=%s, code=%s)", exc.status, exc.code)
            if left > 0:
                return token
            raise                 # the login may still be good: "not available now", not "signed out"
        if fresh.user_id != user["id"]:
            self.end()
            return None
        session.update(at=fresh.access_token, rt=fresh.refresh_token, exp=int(fresh.expires_at))
        return fresh.access_token

    def _as_user(self, action: Callable[[str], Any]) -> Any:
        """Run a database action with the user's token. Raises SupabaseError; SessionExpired signs out."""
        token = self._token()
        if token is None:
            raise SessionExpired()
        try:
            return action(token)
        except SessionExpired:
            self.end()
            raise

    # ---- saved analyses ----

    def recent(self) -> dict[str, Any] | None:
        """The signed-in user's latest analyses for the home page; None when nobody is signed in."""
        if self.user() is None:
            return None
        try:
            rows = self._as_user(lambda token: self._supabase.list_analyses(token, RECENT_LIMIT))
        except SessionExpired:
            return None
        except SupabaseError as exc:
            log.warning("Listing saved analyses failed (status=%s, code=%s)", exc.status, exc.code)
            return {"ok": False, "items": []}
        items = [item for item in map(_recent_item, rows[:RECENT_LIMIT]) if item]
        return {"ok": True, "items": items}

    def save(self, ticker: Any, company: Any, filing: dict[str, Any], views: dict[str, Any]) -> str | None:
        """Store the analysis for the signed-in user.

        Returns "saved", "failed", "skipped" (signed in, but the page was opened by another site,
        so nothing was written), or None when nobody is signed in. Never raises: a problem with
        saving must not take the summary page down.
        """
        try:
            if self.user() is None:
                return None
            if not own_navigation():
                return "skipped"
            row = build_row(ticker, company, filing, views)
            if row is None:
                log.warning("The analysis was not saved: it could not be stored as it is")
                return "failed"
            self._as_user(lambda token: self._supabase.save_analysis(token, row))
            return "saved"
        except SessionExpired:
            return None
        except SupabaseError as exc:
            log.warning("Saving the analysis failed (status=%s, code=%s)", exc.status, exc.code)
            return "failed"
        except Exception:  # noqa: BLE001 - logged, the page is shown without the save
            log.exception("Saving the analysis failed")
            return "failed"

    def load(self, analysis_id: str) -> dict[str, Any] | None:
        """A saved row of the signed-in user, or None. Raises SupabaseError."""
        return self._as_user(lambda token: self._supabase.get_analysis(token, analysis_id))


def _confirm_address(site_url: Any) -> str | None:
    """Where the link of a confirmation email comes back to, or None to leave it to the project's own
    setting. Taken only from SITE_URL, never from the request, so a forged Host header cannot move it."""
    if site_url is UNSET:
        try:
            site_url = get_site_url()
        except ConfigError as exc:
            log.error("SITE_URL is ignored: %s", exc)
            site_url = None
    return site_url.rstrip("/") + CONFIRM_PATH if site_url else None


def unanswerable_challenge() -> str:
    """A PKCE challenge (SHA-256) whose answer is thrown away on the spot.

    With a challenge, the link of the confirmation email comes back carrying a one-time code and not
    login tokens. Nobody keeps the answer, so that code can never become a login: it may sit in
    the address bar, the browser history or a request log and is worth nothing. Confirming an
    address therefore never signs anyone in; the password does.
    """
    digest = hashlib.sha256(secrets.token_bytes(48)).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def setup_accounts(app: Flask, supabase: Any = UNSET, session_secret: Any = UNSET,
                   limiter: AttemptLimiter | None = None,
                   signup_limiter: AttemptLimiter | None = None, site_url: Any = UNSET) -> Accounts | None:
    """Register login and saved analyses on the app. Returns None (and registers nothing) when login is off."""
    supabase, secret = _resolve(supabase, session_secret)
    confirm_address = _confirm_address(site_url) if supabase is not None else None

    @app.context_processor
    def _account_context():
        if accounts is None:
            return {"account": None}
        user = accounts.user()
        return {"account": {"email": user["email"] if user else None}, "csrf_token": accounts.csrf_token}

    if supabase is None:
        accounts = None
        return None

    accounts = Accounts(supabase)
    app.extensions["accounts"] = accounts
    limiter = limiter or AttemptLimiter()
    signup_limiter = signup_limiter or AttemptLimiter(SIGNUPS, SIGNUP_WINDOW)
    app.secret_key = secret
    app.config.update(
        # "__Host-": the browser takes this cookie only from this exact host, over https, for the
        # whole site, so a neighbouring subdomain cannot plant one
        SESSION_COOKIE_NAME=COOKIE_NAME, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=timedelta(days=SESSION_DAYS),
        SESSION_REFRESH_EACH_REQUEST=False, MAX_CONTENT_LENGTH=MAX_FORM_BYTES,
    )

    def failure(status: int, title: str, message: str):
        return render_template("error.html", status=status, title=title, message=message), status

    def form_page(kind: str, status: int = 200, message: str | None = None, email: str = "",
                  notice: str | None = None):
        return render_template("account.html", kind=kind, message=message, notice=notice, email=email), status

    def home():
        return redirect(url_for("home"), 303)

    def credentials() -> tuple[str, str]:
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(email) > MAX_EMAIL or not _EMAIL_RE.fullmatch(email) or not email.isprintable():
            email = ""
        return email, password

    @app.before_request
    def _csrf_guard():
        if request.method not in ("GET", "HEAD", "OPTIONS") and not accounts.csrf_ok():
            return failure(400, "הטופס לא התקבל", BAD_FORM_HE)
        return None

    @app.after_request
    def _private_pages(resp):
        if request.endpoint != "static" and session.accessed and (session or request.method == "POST"):
            resp.headers["Cache-Control"] = "no-store"      # pages that depend on the login are never cached
        return resp

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if accounts.user():
            return home()
        if request.method == "GET":
            notice = {"confirmed": CONFIRMED_HE}.get(request.args.get("from", ""))
            message = {"link": CONFIRM_FAILED_HE}.get(request.args.get("from", ""))
            return form_page("login", message=message, notice=notice)
        email, password = credentials()
        if not email or not password or len(password) > 1000:
            return form_page("login", 400, MISSING_HE, email)
        address = request.remote_addr or "?"
        if limiter.blocked(address):
            return form_page("login", 429, TOO_MANY_HE, email)
        try:
            auth = supabase.sign_in(email, password)
        except (InvalidCredentials, InvalidInput):
            limiter.allow(address)            # only failed attempts are counted
            return form_page("login", 401, BAD_LOGIN_HE, email)
        except EmailNotConfirmed:
            return form_page("login", 403, NOT_CONFIRMED_HE, email)
        except RateLimited:
            return form_page("login", 429, TOO_MANY_HE, email)
        except SupabaseError as exc:
            log.warning("Sign-in failed (status=%s, code=%s)", exc.status, exc.code)
            return form_page("login", 502, UNAVAILABLE_HE, email)
        accounts.start(auth)
        return home()

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        if accounts.user():
            return home()
        if request.method == "GET":
            return form_page("signup")
        email, password = credentials()
        if not email or not password:
            return form_page("signup", 400, MISSING_HE, email)
        if len(password) < MIN_PASSWORD:
            return form_page("signup", 400, SHORT_PASSWORD_HE, email)
        if len(password.encode("utf-8")) > MAX_PASSWORD:
            return form_page("signup", 400, LONG_PASSWORD_HE, email)
        if not hmac.compare_digest(password.encode("utf-8"), request.form.get("password2", "").encode("utf-8")):
            return form_page("signup", 400, MISMATCH_HE, email)
        if not signup_limiter.allow(request.remote_addr or "?"):
            return form_page("signup", 429, TOO_MANY_HE, email)
        try:
            auth = supabase.sign_up(email, password, code_challenge=unanswerable_challenge(),
                                    redirect_to=confirm_address)
        except WeakPassword:
            return form_page("signup", 400, WEAK_PASSWORD_HE, email)
        except (UserExists, InvalidInput):
            return form_page("signup", 400, SIGNUP_FAILED_HE, email)
        except SignupClosed:
            return form_page("signup", 403, SIGNUP_CLOSED_HE, email)
        except RateLimited:
            return form_page("signup", 429, TOO_MANY_HE, email)
        except SupabaseError as exc:
            log.warning("Sign-up failed (status=%s, code=%s)", exc.status, exc.code)
            return form_page("signup", 502, UNAVAILABLE_HE, email)
        if auth is None:
            return form_page("login", 200, notice=CONFIRM_SENT_HE)
        accounts.start(auth)
        return home()

    def confirmation_landing():
        if accounts.user():
            return home()
        came_with_a_code = _CODE_RE.fullmatch(request.args.get("code", "")) is not None
        return redirect(url_for("login", **{"from": "confirmed" if came_with_a_code else "link"}), 303)

    @app.get(CONFIRM_PATH)
    def confirmed():
        """Where the link of a confirmation email lands, after Supabase has checked it.

        A one-time code in the address means Supabase accepted the link; anything else means it did
        not. The code is not used for anything (see `unanswerable_challenge`), the session is not
        touched, and nothing from the address is shown: the answer is one of two fixed redirects to
        the sign-in page.
        """
        return confirmation_landing()

    @app.before_request
    def _confirmation_link_on_the_home_page():
        # Supabase falls back to the project's own Site URL when SITE_URL is not set here or is not
        # on its list of allowed addresses, and the link then lands on the home page
        if request.method == "GET" and request.path == "/" and ("code" in request.args or "error_code" in request.args):
            return confirmation_landing()
        return None

    @app.post("/logout")
    def logout():
        token = session.get("at")
        if accounts.user() and isinstance(token, str):
            try:
                supabase.sign_out(token)
            except SupabaseError as exc:      # the cookie is cleared either way
                log.warning("Sign-out at Supabase failed (status=%s, code=%s)", exc.status, exc.code)
        accounts.end()
        return home()

    @app.get("/saved/<uuid:analysis_id>")
    def saved(analysis_id):
        if accounts.user() is None:
            return redirect(url_for("login"), 303)
        try:
            row = accounts.load(str(analysis_id))
        except SessionExpired:
            return redirect(url_for("login"), 303)
        except SupabaseError as exc:
            log.warning("Reading a saved analysis failed (status=%s, code=%s)", exc.status, exc.code)
            return failure(502, "לא זמין כרגע", SAVED_UNAVAILABLE_HE)
        if row is None:
            return failure(404, "הניתוח לא נמצא", SAVED_MISSING_HE)
        views = unpack_snapshot(row)
        if views is not None:
            ticker = views["s"].get("ticker")
            saved_at = row.get("saved_at") if isinstance(row.get("saved_at"), str) else ""
            banner = {"at": format_israel_time(saved_at)[:16], "clock": ISRAEL_CLOCK_HE,
                      "ticker": ticker if isinstance(ticker, str) and _TICKER_RE.fullmatch(ticker) else None}
            try:
                page = render_template("summary.html", **views, saved=banner)
            except Exception:  # noqa: BLE001 - a stored page that no longer fits the template
                log.exception("A saved analysis could not be shown")
            else:
                if len(page) <= MAX_SAVED_PAGE_BYTES:
                    return page
                log.warning("A saved analysis was not shown: its page is far larger than a real one")
        return failure(404, "הניתוח השמור לא זמין", SAVED_UNREADABLE_HE)

    return accounts
