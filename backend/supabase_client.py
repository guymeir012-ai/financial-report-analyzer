"""Supabase over plain HTTPS: Auth (sign up, sign in, refresh, sign out) and the `analyses` table.

Two rules this module keeps:
1. It holds only the anon (publishable) key. Every read and write of `analyses` is sent with the
   signed-in user's own token, so the database's row level security decides what that user may see.
   No key that bypasses row level security is ever loaded.
2. Nothing secret is logged or put into an exception: no password, no token, no response body.
"""
import logging
import re
import time
import uuid
from dataclasses import dataclass
from http.cookiejar import DefaultCookiePolicy
from typing import Any

import requests

log = logging.getLogger(__name__)

TIMEOUT = (5, 15)                 # seconds: connect, read
MAX_RESPONSE_BYTES = 2_000_000
MAX_TOKEN_CHARS = 3000            # an access token far larger than this would not fit in the cookie
ANALYSES = "/rest/v1/analyses"
ROW_FIELDS = "id,ticker,company,form,report_date,filing_date,saved_at"
# The list also carries one value out of each snapshot, picked by the database: the stage in the seven-stage
# model of the first comparison on the page. The snapshots themselves stay out of the list.
STAGE_PATH = "snapshot->n->comparisons->0->stage->to"
LIST_COLUMNS = ROW_FIELDS + ",stage:" + STAGE_PATH
ROW_COLUMNS = ROW_FIELDS + ",accession,snapshot_version,snapshot"

_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")

_EXPIRED_CODES = frozenset({
    "refresh_token_not_found", "refresh_token_already_used", "session_not_found", "session_expired",
    "bad_jwt", "no_authorization", "user_not_found", "user_banned",
})


class SupabaseError(Exception):
    """Supabase answered with an error, or could not be reached. Carries no secret."""

    def __init__(self, status: int | None = None, code: str | None = None):
        super().__init__(f"Supabase request failed (status={status}, code={code})")
        self.status, self.code = status, code


class InvalidCredentials(SupabaseError):
    """Wrong email or password."""


class EmailNotConfirmed(SupabaseError):
    """The project requires a confirmed email and this one is not confirmed yet."""


class UserExists(SupabaseError):
    """Sign-up with an email that already has an account."""


class WeakPassword(SupabaseError):
    """The project's password rules refused the password."""


class InvalidInput(SupabaseError):
    """The email (or password) was refused as malformed."""


class SignupClosed(SupabaseError):
    """New sign-ups are switched off in the project."""


class RateLimited(SupabaseError):
    """Too many requests."""


class SessionExpired(SupabaseError):
    """The user's token is no longer accepted; they have to sign in again."""


@dataclass(frozen=True)
class AuthSession:
    user_id: str
    email: str
    access_token: str
    refresh_token: str
    expires_at: int               # unix seconds

    def __repr__(self) -> str:    # tokens never reach a log through a stray repr
        return f"AuthSession(user_id={self.user_id!r})"


def is_uuid(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def _error_code(resp: Any) -> str | None:
    """The machine-readable code of an Auth or REST error, never its free text."""
    try:
        body = resp.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    for key in ("error_code", "error", "code"):
        value = body.get(key)
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_]{1,64}", value):
            return value
    return None


class SupabaseClient:
    def __init__(self, url: str, anon_key: str, session: Any = None, clock: Any = time.time):
        self._url, self._key = url.rstrip("/"), anon_key
        if session is None:
            session = requests.Session()
            # one connection pool serves every user: it must never keep or send a cookie
            session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        self._session = session
        self._clock = clock

    def __repr__(self) -> str:
        return "SupabaseClient()"

    # ---- transport ----

    def _send(self, method: str, path: str, token: str | None = None, **kwargs: Any) -> Any:
        headers = {"apikey": self._key, "Authorization": f"Bearer {token or self._key}",
                   "Accept": "application/json", **kwargs.pop("headers", {})}
        try:
            resp = self._session.request(method, self._url + path, headers=headers, timeout=TIMEOUT,
                                         allow_redirects=False, **kwargs)
        except requests.RequestException as exc:
            log.warning("Supabase is unreachable (%s)", type(exc).__name__)
            raise SupabaseError() from None
        if len(resp.content) > MAX_RESPONSE_BYTES:
            raise SupabaseError(resp.status_code, "response_too_large")
        return resp

    @staticmethod
    def _json(resp: Any) -> Any:
        try:
            return resp.json()
        except (ValueError, RecursionError):
            raise SupabaseError(resp.status_code, "not_json") from None

    # ---- Auth ----

    def _auth_error(self, resp: Any) -> SupabaseError:
        code, status = _error_code(resp), resp.status_code
        if status == 429 or code in ("over_request_rate_limit", "over_email_send_rate_limit"):
            return RateLimited(status, code)
        if code in ("invalid_credentials", "invalid_grant"):
            return InvalidCredentials(status, code)
        if code == "email_not_confirmed":
            return EmailNotConfirmed(status, code)
        if code in ("user_already_exists", "email_exists"):
            return UserExists(status, code)
        if code == "weak_password":
            return WeakPassword(status, code)
        if code in ("email_address_invalid", "validation_failed", "email_address_not_authorized"):
            return InvalidInput(status, code)
        if code in ("signup_disabled", "email_provider_disabled"):
            return SignupClosed(status, code)
        if code in _EXPIRED_CODES:
            return SessionExpired(status, code)
        return SupabaseError(status, code)

    def _session_from(self, body: Any, status: int) -> AuthSession:
        user = body.get("user") if isinstance(body, dict) else None
        if not isinstance(user, dict):
            raise SupabaseError(status, "unexpected_answer")
        access, refresh = body.get("access_token"), body.get("refresh_token")
        user_id, email, expires_in = user.get("id"), user.get("email"), body.get("expires_in")
        ok = (isinstance(access, str) and 0 < len(access) <= MAX_TOKEN_CHARS
              and isinstance(refresh, str) and 0 < len(refresh) <= 500
              and is_uuid(user_id) and isinstance(email, str) and _EMAIL_RE.fullmatch(email) and len(email) <= 254
              and isinstance(expires_in, int) and not isinstance(expires_in, bool) and 0 < expires_in <= 7 * 86400)
        if not ok:
            raise SupabaseError(status, "unexpected_answer")
        return AuthSession(user_id.lower(), email, access, refresh, int(self._clock()) + expires_in)

    def sign_up(self, email: str, password: str, code_challenge: str | None = None,
                redirect_to: str | None = None) -> AuthSession | None:
        """Create the account. None when the project wants the email confirmed before the first sign-in.

        `code_challenge` (PKCE, SHA-256): the link in the confirmation email then comes back with a
        one-time code instead of login tokens in the address. This app never redeems that code.
        `redirect_to`: where that link comes back to; Supabase accepts it only when it is on the
        project's list of allowed addresses.
        """
        body = {"email": email, "password": password}
        if code_challenge:
            body.update(code_challenge=code_challenge, code_challenge_method="s256")
        params = {"redirect_to": redirect_to} if redirect_to else None
        resp = self._send("POST", "/auth/v1/signup", json=body, params=params)
        if resp.status_code != 200:
            raise self._auth_error(resp)
        body = self._json(resp)
        if isinstance(body, dict) and "access_token" not in body:
            return None
        return self._session_from(body, resp.status_code)

    def sign_in(self, email: str, password: str) -> AuthSession:
        resp = self._send("POST", "/auth/v1/token", params={"grant_type": "password"},
                          json={"email": email, "password": password})
        if resp.status_code != 200:
            raise self._auth_error(resp)
        return self._session_from(self._json(resp), resp.status_code)

    def refresh(self, refresh_token: str) -> AuthSession:
        resp = self._send("POST", "/auth/v1/token", params={"grant_type": "refresh_token"},
                          json={"refresh_token": refresh_token})
        if resp.status_code != 200:
            error = self._auth_error(resp)
            if not isinstance(error, RateLimited) and resp.status_code in (400, 401, 403):
                error = SessionExpired(resp.status_code, error.code)   # any refusal of a refresh token
            raise error
        return self._session_from(self._json(resp), resp.status_code)

    def sign_out(self, access_token: str) -> None:
        """End this session on Supabase's side too (its refresh token stops working)."""
        resp = self._send("POST", "/auth/v1/logout", token=access_token, params={"scope": "local"})
        if resp.status_code not in (200, 204, 401, 403):      # 401 / 403: the session was already over
            raise self._auth_error(resp)

    # ---- saved analyses (always with the user's own token: row level security applies) ----

    def _rest_error(self, resp: Any) -> SupabaseError:
        code = _error_code(resp)
        if resp.status_code == 401 or code in ("PGRST301", "PGRST302", "PGRST303"):
            return SessionExpired(resp.status_code, code)
        if resp.status_code == 429:
            return RateLimited(resp.status_code, code)
        return SupabaseError(resp.status_code, code)

    def _rows(self, token: str, params: dict[str, str]) -> list[dict[str, Any]]:
        resp = self._send("GET", ANALYSES, token=token, params=params)
        if resp.status_code != 200:
            raise self._rest_error(resp)
        rows = self._json(resp)
        if not isinstance(rows, list):
            raise SupabaseError(resp.status_code, "unexpected_answer")
        return [r for r in rows if isinstance(r, dict) and is_uuid(r.get("id"))]

    def list_analyses(self, access_token: str, limit: int) -> list[dict[str, Any]]:
        """The user's saved analyses, newest first, without the snapshots (only the stage out of each)."""
        return self._rows(access_token, {"select": LIST_COLUMNS, "order": "saved_at.desc,id.asc",
                                         "limit": str(int(limit))})

    def get_analysis(self, access_token: str, analysis_id: str) -> dict[str, Any] | None:
        """One saved analysis with its snapshot; None when it does not exist or belongs to someone else."""
        if not is_uuid(analysis_id):
            return None
        rows = self._rows(access_token, {"select": ROW_COLUMNS, "id": f"eq.{analysis_id}", "limit": "1"})
        return rows[0] if rows else None

    def save_analysis(self, access_token: str, row: dict[str, Any]) -> None:
        """Insert the analysis, or replace the user's earlier save of the same report."""
        resp = self._send("POST", ANALYSES, token=access_token, params={"on_conflict": "user_id,accession"},
                          headers={"Prefer": "resolution=merge-duplicates,return=minimal"}, json=row)
        if resp.status_code not in (200, 201, 204):
            raise self._rest_error(resp)
