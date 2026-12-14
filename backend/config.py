"""Environment configuration. Secrets live only in .env (never logged)."""
import os
import re
from pathlib import Path

from dotenv import load_dotenv

# Loaded once at import; values already in the environment win.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class ConfigError(Exception):
    """Required configuration is missing or malformed."""


def get_sec_user_agent() -> str:
    """Return SEC_EDGAR_USER_AGENT; SEC requires a name and a contact email."""
    value = os.environ.get("SEC_EDGAR_USER_AGENT", "").strip().strip('"').strip("'").strip()
    if not value:
        raise ConfigError("SEC_EDGAR_USER_AGENT is not set")
    if not any(_EMAIL_RE.match(token) for token in value.split()):
        raise ConfigError("SEC_EDGAR_USER_AGENT must contain a contact email")
    return value


def _optional(name: str) -> str | None:
    value = os.environ.get(name, "").strip().strip('"').strip("'").strip()
    return value or None


def get_finnhub_key() -> str | None:
    """FINNHUB_API_KEY, or None when not configured (valuation is then shown as unavailable)."""
    return _optional("FINNHUB_API_KEY")


def get_tiingo_key() -> str | None:
    """TIINGO_API_KEY, or None when not configured."""
    return _optional("TIINGO_API_KEY")


def _cache_dir(env_name: str, default: str) -> Path:
    value = os.environ.get(env_name, "").strip()
    if value:
        return Path(value).expanduser()
    return Path(__file__).resolve().parent.parent / ".cache" / default


def get_sec_cache_dir() -> Path:
    """Directory for the on-disk SEC response cache (SEC_CACHE_DIR, default <repo>/.cache/sec)."""
    return _cache_dir("SEC_CACHE_DIR", "sec")


def get_price_cache_dir() -> Path:
    """Directory for the on-disk price cache (PRICE_CACHE_DIR, default <repo>/.cache/prices)."""
    return _cache_dir("PRICE_CACHE_DIR", "prices")


# ---- login and saved analyses (Supabase) ----

MIN_SESSION_SECRET = 32
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})


def get_supabase_url() -> str | None:
    """SUPABASE_URL without a trailing slash, or None when not configured.

    Only an https address of the project itself (no path, query, user name or password); plain http is
    accepted for a Supabase that runs on this machine.
    """
    from urllib.parse import urlsplit

    value = _optional("SUPABASE_URL")
    if value is None:
        return None
    value = value.rstrip("/")
    try:
        parts = urlsplit(value)
        parts.port
    except ValueError:
        raise ConfigError("SUPABASE_URL is not a valid address") from None
    host = parts.hostname or ""
    plain = not (parts.path or parts.query or parts.fragment or parts.username or parts.password)
    secure = parts.scheme == "https" or (parts.scheme == "http" and host in _LOCAL_HOSTS)
    if not host or not plain or not secure:
        raise ConfigError("SUPABASE_URL must be the https address of the project, with no path")
    return value


def get_site_url() -> str | None:
    """SITE_URL: the public address of this site, without a trailing slash, or None when not set.

    Used for one thing: the address that the link in a confirmation email comes back to. Only an
    https address with no path, query, user name or password; plain http is accepted for this machine.
    """
    from urllib.parse import urlsplit

    value = _optional("SITE_URL")
    if value is None:
        return None
    value = value.rstrip("/")
    try:
        parts = urlsplit(value)
        parts.port
    except ValueError:
        raise ConfigError("SITE_URL is not a valid address") from None
    host = parts.hostname or ""
    plain = not (parts.path or parts.query or parts.fragment or parts.username or parts.password)
    secure = parts.scheme == "https" or (parts.scheme == "http" and host in _LOCAL_HOSTS)
    if not host or not plain or not secure:
        raise ConfigError("SITE_URL must be the https address of the site, with no path")
    return value


MAX_TRUSTED_PROXIES = 2


def get_trusted_proxies() -> int:
    """TRUSTED_PROXIES: how many reverse proxies stand between the visitor and this server.

    0 (the default) when the server is reached directly. Behind a host's proxy (usually 1) the
    visitor's address and the https of the connection arrive in X-Forwarded-For / X-Forwarded-Proto;
    they are believed only for this many hops, counted from the server outwards, so a visitor who
    sends the headers himself changes nothing. Too high a number would let a visitor choose his own
    address and slip past the sign-in limit, hence the low ceiling.
    """
    value = _optional("TRUSTED_PROXIES")
    if value is None:
        return 0
    if not (value.isascii() and value.isdigit()) or int(value) > MAX_TRUSTED_PROXIES:
        raise ConfigError(f"TRUSTED_PROXIES must be a whole number from 0 to {MAX_TRUSTED_PROXIES}")
    return int(value)


def _jwt_role(token: str) -> str | None:
    """The `role` claim of a JWT-shaped key, read without verifying it (used only to refuse a wrong key)."""
    import base64
    import json

    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, UnicodeDecodeError):
        return None
    role = payload.get("role") if isinstance(payload, dict) else None
    return role if isinstance(role, str) else None


def get_supabase_anon_key() -> str | None:
    """SUPABASE_ANON_KEY (the anon or publishable key), or None when not configured.

    A key that bypasses row level security (service role or secret key) is refused: the app must
    never hold one, so pasting it into this slot by mistake does not go unnoticed.
    """
    value = _optional("SUPABASE_ANON_KEY")
    if value is None:
        return None
    if value.startswith("sb_secret_") or _jwt_role(value) not in (None, "anon"):
        raise ConfigError("SUPABASE_ANON_KEY holds a key that bypasses row level security; "
                          "use the anon (publishable) key")
    return value


def get_session_secret() -> str | None:
    """SESSION_SECRET_KEY, which signs the login cookie, or None when not configured."""
    value = _optional("SESSION_SECRET_KEY")
    if value is None:
        return None
    if len(value) < MIN_SESSION_SECRET:
        raise ConfigError(f"SESSION_SECRET_KEY must be at least {MIN_SESSION_SECRET} characters")
    return value
