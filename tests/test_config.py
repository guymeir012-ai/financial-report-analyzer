import pytest

from backend.config import ConfigError, get_sec_user_agent


def test_returns_valid_user_agent(monkeypatch):
    monkeypatch.setenv("SEC_EDGAR_USER_AGENT", "Jane Doe jane@example.com")
    assert get_sec_user_agent() == "Jane Doe jane@example.com"


def test_strips_surrounding_quotes(monkeypatch):
    monkeypatch.setenv("SEC_EDGAR_USER_AGENT", '"Jane Doe jane@example.com"')
    assert get_sec_user_agent() == "Jane Doe jane@example.com"


@pytest.mark.parametrize("value", [None, "", "   ", "Jane Doe", "Jane @ example", "jane@nodot"])
def test_missing_or_invalid_user_agent_raises(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("SEC_EDGAR_USER_AGENT", raising=False)
    else:
        monkeypatch.setenv("SEC_EDGAR_USER_AGENT", value)
    with pytest.raises(ConfigError):
        get_sec_user_agent()


def test_error_does_not_leak_value(monkeypatch):
    monkeypatch.setenv("SEC_EDGAR_USER_AGENT", "secret-name-no-email")
    with pytest.raises(ConfigError) as exc:
        get_sec_user_agent()
    assert "secret-name" not in str(exc.value)


def test_cache_dir_default_and_override(monkeypatch, tmp_path):
    from backend.config import get_sec_cache_dir

    monkeypatch.delenv("SEC_CACHE_DIR", raising=False)
    assert get_sec_cache_dir().parts[-2:] == (".cache", "sec")
    monkeypatch.setenv("SEC_CACHE_DIR", str(tmp_path / "x"))
    assert get_sec_cache_dir() == tmp_path / "x"
    monkeypatch.setenv("SEC_CACHE_DIR", "   ")
    assert get_sec_cache_dir().parts[-2:] == (".cache", "sec")


@pytest.mark.parametrize("raw, expected", [
    (None, None), ("", None), ("   ", None), ("abc123", "abc123"), ('"abc123"', "abc123"), ("'abc123' ", "abc123"),
])
def test_optional_price_keys(monkeypatch, raw, expected):
    from backend.config import get_finnhub_key, get_tiingo_key

    for name, getter in (("FINNHUB_API_KEY", get_finnhub_key), ("TIINGO_API_KEY", get_tiingo_key)):
        if raw is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, raw)
        assert getter() == expected


def test_price_cache_dir_default_and_override(monkeypatch, tmp_path):
    from backend.config import get_price_cache_dir

    monkeypatch.delenv("PRICE_CACHE_DIR", raising=False)
    assert get_price_cache_dir().parts[-2:] == (".cache", "prices")
    monkeypatch.setenv("PRICE_CACHE_DIR", str(tmp_path / "p"))
    assert get_price_cache_dir() == tmp_path / "p"
    monkeypatch.setenv("PRICE_CACHE_DIR", "  ")
    assert get_price_cache_dir().parts[-2:] == (".cache", "prices")


# ---------- login and saved analyses (Supabase) ----------

def _jwt(role):
    import base64
    import json

    part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part({'iss': 'supabase', 'role': role})}.signature"


def test_supabase_settings_are_optional(monkeypatch):
    from backend.config import get_session_secret, get_supabase_anon_key, get_supabase_url

    for name in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SESSION_SECRET_KEY"):
        monkeypatch.setenv(name, "  ")
    assert get_supabase_url() is None and get_supabase_anon_key() is None and get_session_secret() is None


@pytest.mark.parametrize("value,expected", [
    ("https://abcdefghijklmnop.supabase.co", "https://abcdefghijklmnop.supabase.co"),
    ('"https://abcdefghijklmnop.supabase.co/"', "https://abcdefghijklmnop.supabase.co"),
    ("http://127.0.0.1:54321", "http://127.0.0.1:54321"),
    ("http://localhost:54321/", "http://localhost:54321"),
])
def test_supabase_url_accepted(monkeypatch, value, expected):
    from backend.config import get_supabase_url

    monkeypatch.setenv("SUPABASE_URL", value)
    assert get_supabase_url() == expected


@pytest.mark.parametrize("value", [
    "http://abcdefghijklmnop.supabase.co", "abcdefghijklmnop.supabase.co", "ftp://x.supabase.co",
    "https://x.supabase.co/rest/v1", "https://x.supabase.co?a=1", "https://user:pw@x.supabase.co",
    "https://x.supabase.co:notaport", "https://", "javascript:alert(1)", "http://localhost.evil.example",
])
def test_supabase_url_refused_without_echoing_it(monkeypatch, value):
    from backend.config import get_supabase_url

    monkeypatch.setenv("SUPABASE_URL", value)
    with pytest.raises(ConfigError) as exc:
        get_supabase_url()
    assert value not in str(exc.value) and "pw" not in str(exc.value)


@pytest.mark.parametrize("value,expected", [
    ("https://analyzer.example", "https://analyzer.example"), ("https://analyzer.example/", "https://analyzer.example"),
    ("http://localhost:5000", "http://localhost:5000"), ("http://127.0.0.1:5057/", "http://127.0.0.1:5057"),
    ("  ", None),
])
def test_site_url_accepted(monkeypatch, value, expected):
    from backend.config import get_site_url

    monkeypatch.setenv("SITE_URL", value)
    assert get_site_url() == expected


@pytest.mark.parametrize("value", [
    "http://analyzer.example", "analyzer.example", "https://analyzer.example/confirmed", "https://analyzer.example?x=1",
    "https://user:pw@analyzer.example", "https://analyzer.example:notaport", "javascript:alert(1)",
    "http://localhost.evil.example", "https://",
])
def test_site_url_refused_without_echoing_it(monkeypatch, value):
    from backend.config import get_site_url

    monkeypatch.setenv("SITE_URL", value)
    with pytest.raises(ConfigError) as exc:
        get_site_url()
    assert value not in str(exc.value) and "pw" not in str(exc.value)


def test_anon_key_accepted(monkeypatch):
    from backend.config import get_supabase_anon_key

    for value in ("sb_publishable_abc123", _jwt("anon"), "an-opaque-key"):
        monkeypatch.setenv("SUPABASE_ANON_KEY", value)
        assert get_supabase_anon_key() == value


@pytest.mark.parametrize("value", ["sb_secret_abc123", _jwt("service_role"), _jwt("supabase_admin"), _jwt("authenticated")])
def test_a_key_that_bypasses_row_level_security_is_refused(monkeypatch, value):
    from backend.config import get_supabase_anon_key

    monkeypatch.setenv("SUPABASE_ANON_KEY", value)
    with pytest.raises(ConfigError) as exc:
        get_supabase_anon_key()
    assert value not in str(exc.value) and "abc123" not in str(exc.value)


def test_session_secret_must_be_long(monkeypatch):
    from backend.config import MIN_SESSION_SECRET, get_session_secret

    monkeypatch.setenv("SESSION_SECRET_KEY", "x" * (MIN_SESSION_SECRET - 1))
    with pytest.raises(ConfigError) as exc:
        get_session_secret()
    assert "xxxx" not in str(exc.value)
    monkeypatch.setenv("SESSION_SECRET_KEY", "y" * MIN_SESSION_SECRET)
    assert get_session_secret() == "y" * MIN_SESSION_SECRET


def test_env_example_has_no_slot_for_a_key_that_bypasses_row_level_security():
    from pathlib import Path

    example = (Path(__file__).parent.parent / ".env.example").read_text(encoding="utf-8")
    slots = [line.split("=")[0] for line in example.splitlines() if "=" in line and not line.startswith("#")]
    assert {"SUPABASE_URL", "SUPABASE_ANON_KEY", "SESSION_SECRET_KEY"} <= set(slots)
    assert not any("SERVICE_ROLE" in s or "SECRET_KEY" in s and s != "SESSION_SECRET_KEY" for s in slots)
    assert all(line.split("=", 1)[1].strip() in ("", '"Your Name your-email@example.com"')
               for line in example.splitlines() if "=" in line and not line.startswith("#"))



def test_trusted_proxies(monkeypatch):
    from backend.config import MAX_TRUSTED_PROXIES, get_trusted_proxies

    monkeypatch.delenv("TRUSTED_PROXIES", raising=False)
    assert get_trusted_proxies() == 0
    for raw, value in (("0", 0), ("1", 1), (' "2" ', 2), ("", 0), ("   ", 0)):
        monkeypatch.setenv("TRUSTED_PROXIES", raw)
        assert get_trusted_proxies() == value
    assert MAX_TRUSTED_PROXIES == 2
    for raw in ("3", "-1", "1.5", "one", "1 1", "١", "0x1", "10"):
        monkeypatch.setenv("TRUSTED_PROXIES", raw)
        with pytest.raises(ConfigError, match="TRUSTED_PROXIES"):
            get_trusted_proxies()
