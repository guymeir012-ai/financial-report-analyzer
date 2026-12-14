"""Login and saved analyses through Flask's test client, with the in-memory Supabase stub (no network)."""
import base64
import copy
import json
import logging
import re
import secrets

import pytest
from flask.testing import FlaskClient
from werkzeug.datastructures import Headers

from backend import accounts as acc
from backend.accounts import AttemptLimiter, build_row, pack_snapshot, unpack_snapshot
from backend.app import CSP, HSTS, create_app
from backend.supabase_client import (
    MAX_TOKEN_CHARS, EmailNotConfirmed, RateLimited, SessionExpired, SignupClosed, SupabaseClient, SupabaseError,
    WeakPassword,
)
from tests.conftest import (
    CLOSES, LATEST_ACCN, PEER_METRICS, QUOTE, TEST_SECRET, StubFinnhub, StubSupabase, StubTiingo,
)

EMAIL, PASSWORD = "dana@example.com", "correct horse 1"
OTHER_EMAIL, OTHER_PASSWORD = "omer@example.com", "battery staple 2"
NEWS = [
    {"id": 1, "headline": "NVIDIA Announces Financial Results", "source": "Yahoo", "timestamp": 1787774400,
     "url": "https://finance.yahoo.com/news/nvidia-results.html"},
    {"id": 2, "headline": "Chip makers rally", "source": "Reuters", "timestamp": 1787700000,
     "url": "https://www.reuters.com/markets/chips"},
]


def text_of(resp) -> str:
    return resp.get_data(as_text=True)


class BrowserClient(FlaskClient):
    """A current browser moving inside the site: like a real one, it says where each request came from.

    A test that sends Sec-Fetch-Site or Referer itself is left alone, and `silent=True` is a client
    that says nothing at all (an old browser on a typed address, or a script).
    """

    def open(self, *args, silent=False, **kwargs):
        headers = Headers(kwargs.pop("headers", None) or {})
        if not silent and "Sec-Fetch-Site" not in headers and "Referer" not in headers:
            headers["Sec-Fetch-Site"] = "same-origin"
        return super().open(*args, headers=headers, **kwargs)


def make_app(nvda_client, stub=None, **kwargs):
    stub = stub if stub is not None else StubSupabase()
    finnhub = StubFinnhub(quote=QUOTE, peers=["AVGO", "AMD", "INTC", "MU", "TXN"], metrics=PEER_METRICS, news=NEWS)
    app = create_app(nvda_client, finnhub=finnhub, tiingo=StubTiingo(CLOSES), supabase=stub,
                     session_secret=TEST_SECRET, **kwargs)
    app.test_client_class = BrowserClient
    return app, stub


@pytest.fixture
def site(nvda_client):
    app, stub = make_app(nvda_client)
    return app.test_client(), stub


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def form_token(http, path="/login") -> str:
    return csrf_of(text_of(http.get(path)))


def sign_up(http, email=EMAIL, password=PASSWORD, password2=None, token=None):
    token = form_token(http, "/signup") if token is None else token
    return http.post("/signup", data={"csrf_token": token, "email": email, "password": password,
                                      "password2": password if password2 is None else password2})


def sign_in(http, email=EMAIL, password=PASSWORD, token=None):
    token = form_token(http, "/login") if token is None else token
    return http.post("/login", data={"csrf_token": token, "email": email, "password": password})


def sign_out(http):
    return http.post("/logout", data={"csrf_token": csrf_of(text_of(http.get("/")))})


def session_cookie(resp) -> str:
    return next(h for h in resp.headers.getlist("Set-Cookie") if h.startswith(acc.COOKIE_NAME + "="))


def main_of(html: str) -> str:
    return re.search(r"<main.*?</main>", html, re.S).group(0)


def assert_page_rules(resp):
    html = text_of(resp)
    assert resp.headers["Content-Security-Policy"] == CSP
    assert resp.headers["X-Frame-Options"] == "DENY" and resp.headers["Referrer-Policy"] == "same-origin"
    assert "<script" not in html and " style=" not in html and "<style" not in html and "javascript:" not in html


# ---------- login is off unless it is fully configured ----------

def test_no_login_at_all_by_default(nvda_client):
    http = create_app(nvda_client).test_client()
    home = http.get("/")
    assert home.status_code == 200 and "Set-Cookie" not in home.headers
    assert "כניסה" not in text_of(home) and "csrf_token" not in text_of(home) and 'class="account"' not in text_of(home)
    for path in ("/login", "/signup", "/saved/3f2b0c1e-8a4d-4f6b-9c2e-1d5a7b9e0f11"):
        assert http.get(path).status_code == 404
    assert http.post("/logout").status_code == 404
    summary = http.get("/summary/NVDA")
    assert summary.status_code == 200 and "save-note" not in text_of(summary)


@pytest.mark.parametrize("kwargs", [
    {"supabase": StubSupabase(), "session_secret": None},
    {"supabase": None, "session_secret": TEST_SECRET},
    {"supabase": None, "session_secret": None},
])
def test_half_a_configuration_is_no_login(nvda_client, kwargs):
    http = create_app(nvda_client, **kwargs).test_client()
    assert http.get("/login").status_code == 404 and "כניסה" not in text_of(http.get("/"))


def test_configuration_from_the_environment(nvda_client, monkeypatch, caplog):
    monkeypatch.setenv("SUPABASE_URL", "https://abcdefghijklmnop.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "sb_publishable_test")
    with caplog.at_level(logging.WARNING):
        assert create_app(nvda_client).test_client().get("/login").status_code == 404
    assert "SESSION_SECRET_KEY is not set" in caplog.text
    monkeypatch.setenv("SESSION_SECRET_KEY", TEST_SECRET)
    assert create_app(nvda_client).test_client().get("/login").status_code == 200


def test_a_key_that_bypasses_row_level_security_turns_login_off(nvda_client, monkeypatch, caplog):
    monkeypatch.setenv("SUPABASE_URL", "https://abcdefghijklmnop.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "sb_secret_do-not-show-this")
    monkeypatch.setenv("SESSION_SECRET_KEY", TEST_SECRET)
    with caplog.at_level(logging.DEBUG):
        http = create_app(nvda_client).test_client()
    assert http.get("/login").status_code == 404 and http.get("/").status_code == 200
    assert "Login is off" in caplog.text and "do-not-show-this" not in caplog.text and TEST_SECRET not in caplog.text


# ---------- the forms ----------

@pytest.mark.parametrize("path,title", [("/login", "כניסה"), ("/signup", "הרשמה")])
def test_form_pages(site, path, title):
    http, _ = site
    resp = http.get(path)
    html = text_of(resp)
    assert resp.status_code == 200 and f"<h1>{title}</h1>" in html
    assert f'action="{path}" method="post"' in html and 'type="password"' in html and 'name="email"' in html
    assert ('name="password2"' in html) == (path == "/signup")
    assert len(csrf_of(html)) >= 32
    assert resp.headers["Cache-Control"] == "no-store"
    assert_page_rules(resp)


@pytest.mark.parametrize("path", ["/login", "/signup"])
def test_form_pages_show_what_the_product_gives_without_inline_styles(site, path):
    """The lit panel beside the form is drawn by the stylesheet alone: the CSP allows no style attributes."""
    http, _ = site
    html = text_of(http.get(path))
    panel = re.search(r'<aside class="lit account-show">.*?</aside>', html, re.S).group(0)
    assert panel.count('<li class="give">') == 3 and panel.count("<i") == 12
    for name in ("סריקה שבועית", "בדיקת החברה", "תכנית עבודה"):
        assert f'<span class="give-name">{name}</span>' in panel
    assert "style=" not in html and "<style" not in html and "<script" not in html
    assert html.index('class="account-box"') < html.index('class="lit account-show"')        # the form comes first


def test_the_cookie_is_httponly_secure_and_samesite(site):
    http, _ = site
    anonymous = session_cookie(http.get("/login"))
    signed_in = session_cookie(sign_up(http))
    for cookie in (anonymous, signed_in):
        assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Lax" in cookie and "Path=/" in cookie
        assert "Domain=" not in cookie
        assert cookie.startswith("__Host-")        # only this exact host can set it, never a sibling subdomain
    assert "Expires=" in signed_in and "Expires=" not in anonymous


def test_the_cookie_fits_in_a_browser_with_a_long_token(nvda_client):
    class LongTokens(StubSupabase):
        def _session(self, user_id, email):
            from backend.supabase_client import AuthSession

            s = super()._session(user_id, email)
            # random text, as a signed token is: a repeated pattern would be compressed away and prove nothing
            long = "eyJ" + secrets.token_urlsafe(2200)[:MAX_TOKEN_CHARS - 3]
            refresh = secrets.token_urlsafe(400)[:500]
            self.tokens[long], self.refresh_tokens[refresh] = user_id, user_id
            return AuthSession(s.user_id, s.email, long, refresh, s.expires_at)

    app, _ = make_app(nvda_client, LongTokens())
    email = "a" * 60 + "@" + "b" * 180 + ".example.com"            # 254 characters, the longest accepted
    cookie = session_cookie(sign_up(app.test_client(), email=email))
    assert 3000 < len(cookie) < 4093                               # the largest login there can be still fits


def test_the_home_page_stays_cookie_free_for_a_visitor(site):
    http, _ = site
    resp = http.get("/")
    html = text_of(resp)
    assert "Set-Cookie" not in resp.headers and "Cache-Control" not in resp.headers
    assert 'href="/login"' in html and 'href="/signup"' in html and "csrf_token" not in html
    assert 'id="recent"' not in html
    assert_page_rules(resp)


# ---------- sign up ----------

def test_sign_up_signs_in(site):
    http, stub = site
    resp = sign_up(http)
    assert resp.status_code == 303 and resp.headers["Location"] == "/"
    assert stub.users[EMAIL]["password"] == PASSWORD
    home = http.get("/")
    html = text_of(home)
    assert f'<bdi dir="ltr">{EMAIL}</bdi>' in html and 'action="/logout" method="post"' in html
    assert 'href="/login"' not in html and "עוד אין ניתוחים שמורים." in html
    assert home.headers["Cache-Control"] == "no-store"
    assert_page_rules(home)


@pytest.mark.parametrize("email,password,password2,message", [
    ("", PASSWORD, None, acc.MISSING_HE),
    ("not-an-email", PASSWORD, None, acc.MISSING_HE),
    ("a b@example.com", PASSWORD, None, acc.MISSING_HE),
    ("x" * 250 + "@example.com", PASSWORD, None, acc.MISSING_HE),
    (EMAIL, "", "", acc.MISSING_HE),
    (EMAIL, "short 1", None, acc.SHORT_PASSWORD_HE),
    (EMAIL, "x" * 73, None, acc.LONG_PASSWORD_HE),
    (EMAIL, "סיסמה" * 8, None, acc.LONG_PASSWORD_HE),           # 40 letters, 80 bytes
    (EMAIL, PASSWORD, PASSWORD + "x", acc.MISMATCH_HE),
])
def test_sign_up_refuses_bad_input_before_supabase(site, email, password, password2, message):
    http, stub = site
    resp = sign_up(http, email, password, password2)
    html = text_of(resp)
    assert resp.status_code == 400 and message in html and stub.calls == [] and stub.users == {}
    assert password not in html or not password
    assert_page_rules(resp)


def test_sign_up_keeps_the_email_and_never_the_password(site):
    http, _ = site
    html = text_of(sign_up(http, "Dana@Example.com ", "short 1"))
    assert 'value="dana@example.com"' in html and "short 1" not in html


def test_sign_up_with_a_taken_email_changes_nothing(site):
    http, stub = site
    stub.add_user(EMAIL, "another password")
    resp = sign_up(http)
    assert resp.status_code == 400 and acc.SIGNUP_FAILED_HE in text_of(resp)
    assert stub.users[EMAIL]["password"] == "another password" and stub.tokens == {}


def test_sign_up_when_the_project_wants_a_confirmed_email(nvda_client):
    app, stub = make_app(nvda_client, StubSupabase(confirm_email=True))
    http = app.test_client()
    resp = sign_up(http)
    html = text_of(resp)
    assert resp.status_code == 200 and acc.CONFIRM_SENT_HE in html and "<h1>כניסה</h1>" in html
    assert 'action="/logout"' not in text_of(http.get("/"))
    blocked = sign_in(http)
    assert blocked.status_code == 403 and acc.NOT_CONFIRMED_HE in text_of(blocked)


# ---------- the link of the confirmation email ----------

@pytest.fixture
def waiting(nvda_client):
    """A site whose project wants confirmed emails, and a browser that has just signed up."""
    app, stub = make_app(nvda_client, StubSupabase(confirm_email=True), site_url="https://analyzer.example")
    http = app.test_client()
    sign_up(http)
    return app, stub, http


def test_a_challenge_and_the_return_address_go_out_with_the_sign_up(waiting):
    app, stub, _ = waiting
    first = stub.pending[EMAIL]
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", first["challenge"])
    assert first["redirect_to"] == "https://analyzer.example/confirmed"
    sign_up(app.test_client())
    assert stub.pending[EMAIL]["challenge"] != first["challenge"]       # a fresh one every time


def test_the_answer_to_the_challenge_is_kept_nowhere(waiting):
    """Nothing the browser holds, and nothing the server does later, can turn the link into a login."""
    _, stub, http = waiting
    cookie = http.get_cookie(acc.COOKIE_NAME).value
    payload = cookie.split(".")[0]
    held = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert set(held) == {"csrf"}
    assert not hasattr(SupabaseClient, "exchange_code") and not hasattr(stub, "exchange_code")


@pytest.mark.parametrize("site_url,expected", [(None, None), ("https://analyzer.example", "https://analyzer.example/confirmed")])
def test_the_return_address_never_comes_from_the_request(nvda_client, site_url, expected):
    app, stub = make_app(nvda_client, StubSupabase(confirm_email=True), site_url=site_url)
    http = app.test_client()
    forged = "https://attacker.example"
    token = csrf_of(text_of(http.get("/signup", base_url=forged)))
    resp = http.post("/signup", base_url=forged, headers={"X-Forwarded-Host": "attacker.example"},
                     data={"csrf_token": token, "email": EMAIL, "password": PASSWORD, "password2": PASSWORD})
    assert resp.status_code == 200 and acc.CONFIRM_SENT_HE in text_of(resp)
    assert stub.pending[EMAIL]["redirect_to"] == expected


def test_a_bad_site_url_is_ignored_and_the_site_still_works(nvda_client, monkeypatch, caplog):
    monkeypatch.setenv("SITE_URL", "http://analyzer.example/some/path")
    app, stub = make_app(nvda_client, StubSupabase(confirm_email=True))
    sign_up(app.test_client())
    assert stub.pending[EMAIL]["redirect_to"] is None
    assert "SITE_URL is ignored" in caplog.text and "some/path" not in caplog.text


def test_site_url_from_the_environment(nvda_client, monkeypatch):
    monkeypatch.setenv("SITE_URL", "http://localhost:5057/")
    app, stub = make_app(nvda_client, StubSupabase(confirm_email=True))
    sign_up(app.test_client())
    assert stub.pending[EMAIL]["redirect_to"] == "http://localhost:5057/confirmed"


@pytest.mark.parametrize("same_browser", [True, False])
def test_the_link_confirms_and_never_signs_in(waiting, same_browser):
    app, stub, http = waiting
    visitor = http if same_browser else app.test_client()
    calls_before = list(stub.calls)
    resp = visitor.get("/confirmed?code=" + stub.click_email_link(EMAIL))
    assert resp.status_code == 303 and resp.headers["Location"] == "/login?from=confirmed"
    assert not resp.headers.getlist("Set-Cookie") and stub.calls == calls_before     # Supabase is not called
    page = visitor.get(resp.headers["Location"])
    assert acc.CONFIRMED_HE in text_of(page) and 'action="/logout"' not in text_of(visitor.get("/"))
    assert_page_rules(page)
    assert sign_in(visitor).status_code == 303 and EMAIL in text_of(visitor.get("/"))


def test_the_link_can_be_opened_any_number_of_times_and_costs_nothing(waiting):
    _, stub, http = waiting
    code = stub.click_email_link(EMAIL)
    calls_before = list(stub.calls)
    for _ in range(30):
        assert http.get("/confirmed?code=" + code).headers["Location"] == "/login?from=confirmed"
    assert stub.calls == calls_before and 'action="/logout"' not in text_of(http.get("/"))


@pytest.mark.parametrize("query", [
    "", "?code=", "?code=short", "?code=" + "a" * 201, "?code=<script>alert(1)</script>", "?code=a%20b%0d%0ac" + "d" * 20,
    "?error=access_denied&error_code=otp_expired&error_description=<b>Email+link+is+invalid</b>",
])
def test_a_link_that_did_not_work_says_so_and_shows_nothing_from_the_address(waiting, query):
    app, stub, _ = waiting
    visitor = app.test_client()
    calls_before = list(stub.calls)
    resp = visitor.get("/confirmed" + query)
    assert resp.status_code == 303 and resp.headers["Location"] == "/login?from=link"
    assert not resp.headers.getlist("Set-Cookie") and stub.calls == calls_before
    html = text_of(visitor.get(resp.headers["Location"]))
    assert acc.CONFIRM_FAILED_HE in html and "script" not in main_of(html) and "invalid" not in html


@pytest.mark.parametrize("query,where", [
    ("?code=5f0c2d0e-8a53-4d0c-9a39-0c1f6f0e7a11", "/login?from=confirmed"),
    ("?error=access_denied&error_code=otp_expired", "/login?from=link"),
])
def test_a_link_that_lands_on_the_home_page_is_handled_the_same(waiting, query, where):
    app, _, _ = waiting
    resp = app.test_client().get("/" + query)
    assert resp.status_code == 303 and resp.headers["Location"] == where


def test_the_home_page_is_untouched_by_other_addresses(site):
    http, _ = site
    assert http.get("/?ticker=NVDA").status_code == 200 and http.get("/").status_code == 200


def test_an_unknown_note_on_the_login_page_is_ignored(site):
    http, _ = site
    html = text_of(http.get("/login?from=<script>x</script>"))
    assert acc.CONFIRMED_HE not in html and acc.CONFIRM_FAILED_HE not in html and "<script>x" not in html


def test_a_signed_in_user_opening_the_link_goes_home(site):
    http, stub = site
    sign_up(http)
    assert http.get("/confirmed?code=" + "a" * 32).headers["Location"] == "/"


def test_the_link_page_is_get_only(waiting):
    _, _, http = waiting
    assert http.post("/confirmed", data={"csrf_token": form_token(http)}).status_code == 405


def test_signing_up_again_with_a_waiting_address_never_replaces_the_password(waiting):
    """Known limit, as at Supabase: whoever signs up first with an address sets its password. The
    link only confirms; it never signs in, so the owner of the mailbox finds out at the first sign-in."""
    app, stub, _ = waiting                                  # someone signed up first, with PASSWORD
    owner = app.test_client()
    resp = sign_up(owner, password="the owner's own 1")
    assert resp.status_code == 200 and acc.CONFIRM_SENT_HE in text_of(resp)
    owner.get("/confirmed?code=" + stub.click_email_link(EMAIL))
    refused = sign_in(owner, password="the owner's own 1")
    assert refused.status_code == 401 and 'action="/logout"' not in text_of(owner.get("/"))


@pytest.mark.parametrize("error,status,message", [
    (WeakPassword(422, "weak_password"), 400, acc.WEAK_PASSWORD_HE),
    (SignupClosed(422, "signup_disabled"), 403, acc.SIGNUP_CLOSED_HE),
    (RateLimited(429), 429, acc.TOO_MANY_HE),
    (SupabaseError(500, "unexpected_failure"), 502, acc.UNAVAILABLE_HE),
    (SupabaseError(), 502, acc.UNAVAILABLE_HE),
])
def test_sign_up_problems_at_supabase(site, error, status, message):
    http, stub = site
    stub.fail["sign_up"] = error
    resp = sign_up(http)
    assert resp.status_code == status and message in text_of(resp) and 'action="/logout"' not in text_of(http.get("/"))


# ---------- sign in ----------

def test_sign_in(site):
    http, stub = site
    stub.add_user(EMAIL, PASSWORD)
    resp = sign_in(http, "  Dana@EXAMPLE.com ")
    assert resp.status_code == 303 and resp.headers["Location"] == "/"
    assert ("sign_in", EMAIL) in stub.calls and EMAIL in text_of(http.get("/"))


def test_wrong_password_and_unknown_email_look_the_same(site):
    http, stub = site
    stub.add_user(EMAIL, PASSWORD)
    wrong, unknown = sign_in(http, EMAIL, "wrong password"), sign_in(http, "nobody@example.com", PASSWORD)
    assert wrong.status_code == unknown.status_code == 401
    strip = lambda r: re.sub(r'value="[^"]*"', "", text_of(r))  # noqa: E731
    assert strip(wrong) == strip(unknown) and acc.BAD_LOGIN_HE in text_of(wrong)
    assert "wrong password" not in text_of(wrong) and stub.tokens == {}


def test_the_password_is_sent_exactly_as_typed(site):
    http, stub = site
    stub.add_user(EMAIL, "  spaces matter  ")
    assert sign_in(http, EMAIL, "spaces matter").status_code == 401
    assert sign_in(http, EMAIL, "  spaces matter  ").status_code == 303


@pytest.mark.parametrize("error,status,message", [
    (EmailNotConfirmed(400, "email_not_confirmed"), 403, acc.NOT_CONFIRMED_HE),
    (RateLimited(429), 429, acc.TOO_MANY_HE),
    (SupabaseError(503), 502, acc.UNAVAILABLE_HE),
])
def test_sign_in_problems_at_supabase(site, error, status, message):
    http, stub = site
    stub.fail["sign_in"] = error
    resp = sign_in(http)
    assert resp.status_code == status and message in text_of(resp)


@pytest.mark.parametrize("email,password", [("", PASSWORD), (EMAIL, ""), ("nope", PASSWORD), (EMAIL, "x" * 1001)])
def test_sign_in_refuses_bad_input_before_supabase(site, email, password):
    http, stub = site
    assert sign_in(http, email, password).status_code == 400 and stub.calls == []


def test_signing_in_starts_a_new_session(site):
    http, stub = site
    stub.add_user(EMAIL, PASSWORD)
    before = form_token(http)
    assert sign_in(http, token=before).status_code == 303
    after = csrf_of(text_of(http.get("/")))
    assert after != before
    assert http.post("/logout", data={"csrf_token": before}).status_code == 400    # the old token is dead
    assert EMAIL in text_of(http.get("/"))


def test_signed_in_users_skip_the_forms(site):
    http, _ = site
    sign_up(http)
    for path in ("/login", "/signup"):
        resp = http.get(path)
        assert resp.status_code == 303 and resp.headers["Location"] == "/"


def test_after_signing_in_the_only_destination_is_home(site):
    http, stub = site
    stub.add_user(EMAIL, PASSWORD)
    token = form_token(http, "/login?next=https://evil.example/")
    resp = http.post("/login?next=https://evil.example/&redirect=//evil.example",
                     data={"csrf_token": token, "email": EMAIL, "password": PASSWORD, "next": "//evil.example"})
    assert resp.status_code == 303 and resp.headers["Location"] == "/"


# ---------- CSRF ----------

@pytest.mark.parametrize("path", ["/login", "/signup", "/logout"])
def test_every_post_needs_the_token_of_its_own_cookie(nvda_client, path):
    app, stub = make_app(nvda_client)
    stub.add_user(EMAIL, PASSWORD)
    http, stranger = app.test_client(), app.test_client()
    foreign = form_token(stranger)
    form_token(http)
    data = {"email": EMAIL, "password": PASSWORD, "password2": PASSWORD}
    for token in (None, "", "x" * 43, foreign):
        body = dict(data) if token is None else {**data, "csrf_token": token}
        resp = http.post(path, data=body)
        assert resp.status_code == 400 and acc.BAD_FORM_HE in text_of(resp)
        assert_page_rules(resp)
    assert http.post(path, json={"csrf_token": form_token(http), **data}).status_code == 400
    assert http.post(path, data=data, headers={"X-CSRF-Token": form_token(http)}).status_code == 400
    assert stub.calls == [] and stub.tokens == {}


def test_a_post_without_any_cookie_is_refused(site):
    http, stub = site
    resp = http.post("/login", data={"csrf_token": "", "email": EMAIL, "password": PASSWORD})
    assert resp.status_code == 400 and stub.calls == []


def test_logout_is_post_only(site):
    http, stub = site
    sign_up(http)
    assert http.get("/logout").status_code == 405 and EMAIL in text_of(http.get("/"))


def test_a_form_that_is_too_large_is_refused(site):
    http, stub = site
    resp = http.post("/login", data={"csrf_token": form_token(http), "email": EMAIL, "password": "x" * 20_000})
    assert resp.status_code == 413 and stub.calls == []


# ---------- sign out ----------

def test_sign_out_ends_it_on_both_sides(site):
    http, stub = site
    sign_up(http)
    assert stub.tokens and stub.refresh_tokens
    resp = sign_out(http)
    assert resp.status_code == 303 and resp.headers["Location"] == "/"
    assert stub.refresh_tokens == {} and ("sign_out",) in stub.calls
    assert session_cookie(resp).startswith(acc.COOKIE_NAME + "=;")           # the browser is told to drop it
    html = text_of(http.get("/"))
    assert EMAIL not in html and 'href="/login"' in html


def test_a_cookie_copied_before_sign_out_dies_with_its_token(nvda_client):
    """Known limit: the login lives in the cookie, so a copy taken before sign-out works until its
    access token expires (an hour at most). After that it cannot be renewed, and it is over."""
    now = [1_900_000_000.0]
    stub = StubSupabase(token_seconds=3600, clock=lambda: now[0])
    app, _ = make_app(nvda_client, stub)
    app.extensions["accounts"]._clock = lambda: now[0]
    http = app.test_client()
    sign_up(http)
    http.get("/summary/NVDA")
    copied = http.get_cookie(acc.COOKIE_NAME).value
    sign_out(http)
    thief = app.test_client()
    thief.set_cookie(acc.COOKIE_NAME, copied)
    assert "NVIDIA CORP" in text_of(thief.get("/"))                # still inside the token's hour
    now[0] += 3600
    html = text_of(thief.get("/"))
    assert EMAIL not in html and "NVIDIA CORP" not in html and 'href="/login"' in html


def test_sign_out_clears_the_cookie_even_when_supabase_is_down(site, caplog):
    http, stub = site
    sign_up(http)
    stub.fail["sign_out"] = SupabaseError(503)
    assert sign_out(http).status_code == 303
    assert EMAIL not in text_of(http.get("/")) and "Sign-out at Supabase failed" in caplog.text


# ---------- too many attempts ----------

def test_attempt_limiter():
    now = [0.0]
    limiter = AttemptLimiter(limit=3, window=10, clock=lambda: now[0])
    assert [limiter.allow("a") for _ in range(4)] == [True, True, True, False]
    assert limiter.allow("b")                       # another address is not affected
    now[0] = 9.9
    assert not limiter.allow("a")
    now[0] = 10.0
    assert limiter.allow("a")                       # the first attempt left the window
    assert not limiter.blocked("never seen") and limiter._hits.get("never seen") is None
    full = AttemptLimiter(limit=1, window=10, clock=lambda: now[0])
    assert not full.blocked("a") and full.allow("a") and full.blocked("a") and full.blocked("a")


def test_attempt_limiter_does_not_grow_without_bound(monkeypatch):
    monkeypatch.setattr(AttemptLimiter, "MAX_KEYS", 100)
    now = [0.0]
    limiter = AttemptLimiter(limit=3, window=10, clock=lambda: now[0])
    for n in range(1000):
        now[0] += 0.001
        assert limiter.allow(f"address-{n}")
    assert len(limiter._hits) <= 101


def test_the_twenty_first_attempt_waits(nvda_client, monkeypatch):
    app, stub = make_app(nvda_client)
    http = app.test_client()
    token = form_token(http)
    for _ in range(acc.ATTEMPTS):
        assert sign_in(http, EMAIL, "guess", token=token).status_code == 401
    resp = sign_in(http, EMAIL, "guess", token=token)
    assert resp.status_code == 429 and acc.TOO_MANY_HE in text_of(resp)
    assert sum(1 for c in stub.calls if c[0] == "sign_in") == acc.ATTEMPTS
    stub.add_user(EMAIL, PASSWORD)
    blocked = sign_in(app.test_client())             # the count is per address: the right password waits too
    assert blocked.status_code == 429 and 'action="/logout"' not in text_of(blocked)


def test_good_sign_ins_are_not_counted(nvda_client):
    app, stub = make_app(nvda_client)
    stub.add_user(EMAIL, PASSWORD)
    for _ in range(acc.ATTEMPTS + 5):                # an office behind one address signs in all morning
        assert sign_in(app.test_client()).status_code == 303


def test_sign_ups_from_one_address_are_few(nvda_client):
    app, stub = make_app(nvda_client)
    for n in range(acc.SIGNUPS):
        assert sign_up(app.test_client(), email=f"user{n}@example.com").status_code == 303
    resp = sign_up(app.test_client(), email="one-more@example.com")
    assert resp.status_code == 429 and acc.TOO_MANY_HE in text_of(resp)
    assert "one-more@example.com" not in stub.users and len(stub.users) == acc.SIGNUPS
    stub.add_user(EMAIL, PASSWORD)
    assert sign_in(app.test_client()).status_code == 303        # signing in is counted separately


# ---------- behind a host's proxy ----------

PROXY = "10.0.0.1"


def wrong_password(app, forwarded=None, remote=PROXY, proto=None):
    http = app.test_client()
    headers = {name: value for name, value in (("X-Forwarded-For", forwarded), ("X-Forwarded-Proto", proto)) if value}
    return http.post("/login", data={"csrf_token": form_token(http), "email": EMAIL, "password": "wrong horse 9"},
                     headers=headers, environ_base={"REMOTE_ADDR": remote})


def test_a_forwarded_address_is_not_believed_unless_a_proxy_was_declared(nvda_client):
    """Reached directly, the address is the connection's own: a visitor cannot buy more attempts by
    sending a new X-Forwarded-For with each one."""
    app, stub = make_app(nvda_client)
    stub.add_user(EMAIL, PASSWORD)
    for n in range(acc.ATTEMPTS):
        assert wrong_password(app, forwarded=f"203.0.113.{n}").status_code != 429
    resp = wrong_password(app, forwarded="198.51.100.200")
    assert resp.status_code == 429 and acc.TOO_MANY_HE in text_of(resp)


def test_behind_one_proxy_the_limit_counts_each_visitor_by_their_own_address(nvda_client):
    """Without this every visitor would share the proxy's address, and twenty wrong passwords from
    anyone would lock the sign-in for everyone."""
    app, stub = make_app(nvda_client, trusted_proxies=1)
    stub.add_user(EMAIL, PASSWORD)
    for _ in range(acc.ATTEMPTS):
        assert wrong_password(app, forwarded="203.0.113.7").status_code != 429
    assert wrong_password(app, forwarded="203.0.113.7").status_code == 429
    assert wrong_password(app, forwarded="198.51.100.9").status_code != 429          # somebody else still gets in
    # the proxy writes the real address last; what the visitor typed before it is not looked at
    assert wrong_password(app, forwarded="198.51.100.77, 203.0.113.7").status_code == 429
    assert wrong_password(app, forwarded="203.0.113.7, 198.51.100.9").status_code != 429


def test_hsts_is_sent_only_over_https(nvda_client):
    app, _ = make_app(nvda_client)
    plain = app.test_client().get("/login")
    assert "Strict-Transport-Security" not in plain.headers
    secure = app.test_client().get("/login", base_url="https://localhost")
    assert secure.headers["Strict-Transport-Security"] == HSTS == "max-age=31536000"
    assert_page_rules(secure)
    # a visitor's own word that the connection is https is not taken
    claimed = app.test_client().get("/login", headers={"X-Forwarded-Proto": "https"})
    assert "Strict-Transport-Security" not in claimed.headers


def test_behind_a_proxy_https_is_what_the_proxy_says(nvda_client):
    app, stub = make_app(nvda_client, trusted_proxies=1)
    http = app.test_client()
    over_https = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "203.0.113.7"}
    assert http.get("/login", headers=over_https).headers["Strict-Transport-Security"] == HSTS
    assert "Strict-Transport-Security" not in http.get("/login", headers={"X-Forwarded-Proto": "http"}).headers
    # an older browser on the https site: its Referer is this site's own address
    sign_up(http)
    page = http.get("/summary/NVDA", silent=True, headers={**over_https, "Referer": "https://localhost/"})
    assert 'data-state="saved"' in text_of(page) and len(stub.rows) == 1
    other = http.get("/summary/NVDA", silent=True, headers={**over_https, "Referer": "http://localhost/"})
    assert 'data-state="skipped"' in text_of(other) and len(stub.rows) == 1


def test_a_forwarded_host_is_never_believed(nvda_client):
    app, _ = make_app(nvda_client, trusted_proxies=1)
    resp = app.test_client().get("/login", headers={"X-Forwarded-Host": "attacker.example", "X-Forwarded-Prefix": "/x"})
    assert resp.status_code == 200 and "attacker.example" not in text_of(resp)
    assert "attacker.example" not in resp.headers.get("Location", "")


def test_a_bad_proxy_setting_is_ignored_and_logged(nvda_client, monkeypatch, caplog):
    from werkzeug.middleware.proxy_fix import ProxyFix
    monkeypatch.setenv("TRUSTED_PROXIES", "9")
    with caplog.at_level(logging.ERROR):
        app, _ = make_app(nvda_client)
    assert not isinstance(app.wsgi_app, ProxyFix) and "TRUSTED_PROXIES is ignored" in caplog.text
    monkeypatch.setenv("TRUSTED_PROXIES", "1")
    app, _ = make_app(nvda_client)
    assert isinstance(app.wsgi_app, ProxyFix)
    monkeypatch.delenv("TRUSTED_PROXIES")
    app, _ = make_app(nvda_client)
    assert not isinstance(app.wsgi_app, ProxyFix)


def test_the_note_after_a_confirmation_link_claims_nothing(site):
    """Anyone can type the address that shows this note, so it does not say that an address was confirmed."""
    http, _ = site
    for path in ("/login?from=confirmed", "/confirmed?code=12345678-aaaa-bbbb-cccc-1234567890ab"):
        html = text_of(http.get(path, follow_redirects=True))
        assert "אושרה" not in html and "אושר." not in html
    assert acc.CONFIRMED_HE == "אם אישרת את כתובת המייל, אפשר להיכנס."
    assert acc.CONFIRMED_HE in text_of(http.get("/login?from=confirmed"))


# ---------- saving an analysis ----------

def test_a_summary_is_saved_for_a_signed_in_user(site):
    http, stub = site
    sign_up(http)
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and 'id="save-note" data-state="saved"' in html
    assert resp.headers["Cache-Control"] == "no-store"
    (row,) = stub.rows
    assert (row["ticker"], row["company"], row["form"], row["accession"]) == ("NVDA", "NVIDIA CORP", "10-Q", LATEST_ACCN)
    assert (row["report_date"], row["filing_date"]) == ("2026-07-26", "2026-08-26")
    assert row["snapshot_version"] == acc.SNAPSHOT_VERSION and set(row["snapshot"]) == set(acc.SNAPSHOT_PARTS)
    assert row["user_id"] == stub.users[EMAIL]["id"]
    assert_page_rules(resp)


@pytest.mark.parametrize("headers", [
    {"Sec-Fetch-Site": "same-origin"},                              # a link inside the site
    {"Sec-Fetch-Site": "none"},                                     # typed, bookmarked
    {"Sec-Fetch-Site": "None "},
    {"Referer": "http://localhost/confirm?ticker=NVDA"},            # an older browser: no Sec-Fetch-Site
    {"Referer": "http://localhost/"},
])
def test_the_users_own_navigation_saves(site, headers):
    http, stub = site
    sign_up(http)
    assert 'data-state="saved"' in text_of(http.get("/summary/NVDA", headers=headers)) and len(stub.rows) == 1


@pytest.mark.parametrize("headers", [
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "cross-site", "Referer": "http://localhost/"},        # the browser's word, not the page's
    {"Sec-Fetch-Site": "same-site"},                                         # a neighbouring subdomain
    {"Sec-Fetch-Site": ""},
    {"Sec-Fetch-Site": "same-origin, cross-site"},
    {"Referer": "https://attacker.example/page"},
    {"Referer": "https://localhost/"},                                       # another scheme is another origin
    {"Referer": "http://localhost.attacker.example/"},
    {"Referer": "http://[::1/"},
])
def test_a_page_opened_by_another_site_is_shown_but_not_saved(site, headers):
    """Another site can send a signed-in user here (the cookie travels on a link), but it cannot
    write into their list, or push their real analyses out of it."""
    http, stub = site
    sign_up(http)
    resp = http.get("/summary/NVDA", headers=headers)
    html = text_of(resp)
    assert resp.status_code == 200 and 'data-key="gross_margin"' in html
    assert stub.rows == [] and not [c for c in stub.calls if c[0] == "save_analysis"]
    assert 'data-state="skipped"' in html and '<a href="/summary/NVDA">שמירה</a>' in html
    assert_page_rules(resp)
    assert 'data-state="saved"' in text_of(http.get("/summary/NVDA", headers={"Sec-Fetch-Site": "same-origin"}))
    assert len(stub.rows) == 1                                               # the link on the page saves it


def test_a_request_that_says_nothing_about_where_it_came_from_is_not_saved(site):
    """An old browser sent here by another site that hides its address sends neither header. So does
    the same browser on a typed address: the page opens, and its own link saves the analysis."""
    http, stub = site
    sign_up(http)
    resp = http.get("/summary/NVDA", silent=True)
    html = text_of(resp)
    assert resp.status_code == 200 and 'data-state="skipped"' in html and '<a href="/summary/NVDA">שמירה</a>' in html
    assert stub.rows == [] and not [c for c in stub.calls if c[0] == "save_analysis"]
    # the link is followed inside the site, and every page asks the browser to say so
    assert resp.headers["Referrer-Policy"] == "same-origin"
    again = http.get("/summary/NVDA", silent=True, headers={"Referer": "http://localhost/summary/NVDA"})
    assert 'data-state="saved"' in text_of(again) and len(stub.rows) == 1


def test_a_head_request_saves_nothing(site):
    http, stub = site
    sign_up(http)
    assert http.head("/summary/NVDA").status_code == 200 and stub.rows == []


def test_a_visitor_opened_by_another_site_sees_no_note(nvda_client):
    app, stub = make_app(nvda_client)
    html = text_of(app.test_client().get("/summary/NVDA", headers={"Sec-Fetch-Site": "cross-site"}))
    assert "save-note" not in html and stub.calls == []


def test_a_visitor_gets_the_same_summary_and_nothing_is_saved(nvda_client):
    app, stub = make_app(nvda_client)
    visitor = app.test_client().get("/summary/NVDA")
    member = app.test_client()
    sign_up(member)
    stub.calls.clear()
    assert "save-note" not in text_of(visitor) and "Set-Cookie" not in visitor.headers
    assert not [c for c in stub.calls if c[0] == "save_analysis"] and stub.rows == []
    saved = text_of(member.get("/summary/NVDA"))
    without_note = re.sub(r'<p class="save-note".*?</p>\n', "", main_of(saved))
    assert without_note == main_of(text_of(visitor))


def test_opening_the_same_report_again_keeps_one_row(site):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    first = dict(stub.rows[0])
    http.get("/summary/NVDA")
    assert len(stub.rows) == 1 and stub.rows[0]["id"] == first["id"] and stub.rows[0]["saved_at"] > first["saved_at"]


@pytest.mark.parametrize("error", [SupabaseError(500), SupabaseError(), RateLimited(429), RuntimeError("boom")])
def test_a_failed_save_never_breaks_the_page(site, caplog, error):
    http, stub = site
    sign_up(http)
    stub.fail["save_analysis"] = error
    resp = http.get("/summary/NVDA")
    html = text_of(resp)
    assert resp.status_code == 200 and 'data-state="failed"' in html and "הניתוח לא נשמר כרגע." in html
    assert 'data-key="gross_margin"' in html and stub.rows == []
    assert not any(token in caplog.text for token in stub.tokens)


def test_build_row_refuses_what_the_table_would_refuse(nvda_client):
    filing = {"form": "10-Q", "accession": LATEST_ACCN, "report_date": "2026-07-26", "filing_date": "2026-08-26"}
    views = {"s": {"rows": []}, "v": {}, "n": {}, "w": {}, "a": None}
    good = build_row("NVDA", "NVIDIA CORP", filing, views)
    # the conclusions are a part of their own, stored empty when a page has none
    assert good["snapshot"] == {**views, "k": None} and good["report_date"] == "2026-07-26"
    assert build_row("BRK-B", "  ", filing, views)["company"] == "BRK-B"
    assert len(build_row("NVDA", "x" * 500, filing, views)["company"]) == 200
    assert build_row("NVDA", "N", {**filing, "report_date": "26.07.2026", "filing_date": None}, views)["report_date"] is None
    for ticker in ("", "nvda", "NVDA;DROP", "A" * 11, None, 5):
        assert build_row(ticker, "N", filing, views) is None
    for change in ({"form": "8-K"}, {"form": None}, {"accession": "1"}, {"accession": None},
                   {"accession": LATEST_ACCN + "\n"}):
        assert build_row("NVDA", "N", {**filing, **change}, views) is None
    assert build_row("NVDA", "N", filing, {**views, "v": {"x": float("nan")}}) is None
    assert build_row("NVDA", "N", filing, {**views, "v": {"x": object()}}) is None
    assert build_row("NVDA", "N", filing, {**views, "w": {"x": "y" * acc.MAX_SNAPSHOT_BYTES}}) is None


def test_pack_snapshot_is_plain_data_and_a_copy():
    views = {"s": {"rows": [1]}, "v": {}, "n": {}, "w": {}, "a": None, "extra": "dropped"}
    packed = pack_snapshot(views)
    assert packed == {"s": {"rows": [1]}, "v": {}, "n": {}, "w": {}, "a": None, "k": None}
    packed["s"]["rows"].append(2)
    assert views["s"]["rows"] == [1]


# ---------- the home page list ----------

def test_home_lists_the_users_analyses_with_links_back(site):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    html = text_of(http.get("/"))
    row = stub.rows[0]
    block = re.search(r'<section class="panel recent".*?</section>', html, re.S).group(0)
    assert "<h2>מדייקים את המהלך הבא</h2>" in block and f'href="/saved/{row["id"]}"' in block
    assert '<bdi dir="ltr" class="tag">NVDA</bdi>' in block and "NVIDIA CORP" in block
    assert '<bdi dir="ltr" class="num">10-Q</bdi>' in block and ">26.07.2026</bdi>" in block
    assert re.search(r'נשמר ב-<bdi dir="ltr" class="num">\d\d\.\d\d\.\d{4} \d\d:\d\d</bdi>', block)
    assert ("list_analyses", acc.RECENT_LIMIT) in stub.calls
    # the stage of the first comparison on the saved page (NVDA went from 6 to 7), drawn as small stairs
    assert row["snapshot"]["n"]["comparisons"][0]["stage"]["to"] == 7
    assert '<span class="recent-stage" data-stage="7"><span class="stairs-s at-7" aria-hidden="true">' in block
    assert 'שלב <bdi dir="ltr" class="num recent-stage-n">7</bdi>' in block and block.count("<i></i>") == 7
    assert "style=" not in block


@pytest.mark.parametrize("stage", [None, True, 0, 8, -1, 7.0, "7", "at-7", [7], {"to": 7}, '"><script>alert(1)</script>'])
def test_home_shows_no_stage_when_the_stored_one_is_not_a_stage_of_the_model(site, stage):
    """The snapshot is written by its user, so the number picked out of it is checked like anything else in a row."""
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    stub.rows[0]["snapshot"]["n"]["comparisons"][0]["stage"]["to"] = stage
    html = text_of(http.get("/"))
    block = re.search(r'<section class="panel recent".*?</section>', html, re.S).group(0)
    assert block.count('<li class="recent-item">') == 1 and '<span class="recent-stage"></span>' in block
    assert "stairs-s" not in block and "data-stage" not in block and "<script>" not in block


@pytest.mark.parametrize("stage", [1, 4, 7])
def test_home_draws_each_stage_with_its_own_class(site, stage):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    stub.rows[0]["snapshot"]["n"]["comparisons"][0]["stage"]["to"] = stage
    block = re.search(r'<section class="panel recent".*?</section>', text_of(http.get("/")), re.S).group(0)
    assert f'data-stage="{stage}"><span class="stairs-s at-{stage}"' in block


def test_home_shows_no_stage_for_a_snapshot_without_a_reading(site):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    for broken in ({}, {"n": None}, {"n": {"comparisons": []}}, {"n": {"comparisons": "x"}}, {"n": {"comparisons": [{}]}}):
        stub.rows[0]["snapshot"] = broken
        html = text_of(http.get("/"))
        assert html.count('<li class="recent-item">') == 1 and "stairs-s" not in html


def test_home_shows_only_the_latest_ten(site):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    template = stub.rows[0]
    for n in range(14):
        stub.rows.append({**template, "id": f"00000000-0000-4000-8000-{n:012d}", "ticker": f"T{n}",
                          "accession": f"0000000000-26-{n:06d}", "saved_at": f"2028-01-{n + 1:02d}T10:00:00+00:00"})
    html = text_of(http.get("/"))
    assert html.count('<li class="recent-item">') == 10 and ">T13<" in html and ">T4<" in html and ">T3<" not in html


def test_home_when_the_list_is_unavailable(site, caplog):
    http, stub = site
    sign_up(http)
    stub.fail["list_analyses"] = SupabaseError(503)
    resp = http.get("/")
    assert resp.status_code == 200 and "לא הצלחנו לטעון את הניתוחים השמורים." in text_of(resp)
    assert 'name="ticker"' in text_of(resp)


def test_home_escapes_whatever_is_in_a_row(site):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    stub.rows[0].update(company='<script>alert(1)</script>"', ticker='"><img src=x>', form="<b>", report_date="<i>",
                        saved_at="<u>")
    stub.rows.append({**stub.rows[0], "id": '"><script>', "accession": "0000000000-26-000001"})
    stub.rows.append({**stub.rows[0], "id": None, "accession": "0000000000-26-000002", "company": 5, "ticker": None})
    resp = http.get("/")
    html = text_of(resp)
    assert resp.status_code == 200 and html.count('<li class="recent-item">') == 1
    assert "<script>" not in html and "<img" not in html and "<b>" not in html and "&lt;script&gt;" in html
    assert_page_rules(resp)


# ---------- coming back to a saved analysis ----------

def saved_page(http, stub, index=0):
    return http.get(f"/saved/{stub.rows[index]['id']}")


def test_the_saved_page_is_the_page_that_was_seen(site):
    http, stub = site
    sign_up(http)
    original = main_of(text_of(http.get("/summary/NVDA")))
    resp = saved_page(http, stub)
    html = text_of(resp)
    assert resp.status_code == 200 and resp.headers["Cache-Control"] == "no-store"
    banner = re.search(r'<div class="alert alert-notice saved-banner".*?</div>\n', html, re.S).group(0)
    assert "ניתוח שמור" in banner and "שעון ישראל" in banner and 'href="/summary/NVDA"' in banner
    assert re.search(r'מ-<bdi dir="ltr" class="num">\d\d\.\d\d\.\d{4} \d\d:\d\d</bdi>', banner)
    same = main_of(html).replace(banner, "")
    assert same == re.sub(r'<p class="save-note".*?</p>\n', "", original)
    assert "NVIDIA Announces Financial Results" in html and 'data-key="gross_margin"' in html
    assert_page_rules(resp)


def test_opening_a_saved_page_does_not_save_or_fetch_anything(site, nvda_session):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    sec_calls, saves = len(nvda_session.calls), [c for c in stub.calls if c[0] == "save_analysis"]
    assert saved_page(http, stub).status_code == 200
    assert len(nvda_session.calls) == sec_calls and [c for c in stub.calls if c[0] == "save_analysis"] == saves


def test_another_user_cannot_open_or_list_it(nvda_client):
    app, stub = make_app(nvda_client)
    dana, omer, visitor = app.test_client(), app.test_client(), app.test_client()
    sign_up(dana)
    dana.get("/summary/NVDA")
    sign_up(omer, OTHER_EMAIL, OTHER_PASSWORD)
    path = f"/saved/{stub.rows[0]['id']}"
    theirs = omer.get(path)
    assert theirs.status_code == 404 and acc.SAVED_MISSING_HE in text_of(theirs) and "NVIDIA" not in text_of(theirs)
    assert "עוד אין ניתוחים שמורים." in text_of(omer.get("/")) and "NVDA</bdi>\n        <bdi" not in text_of(omer.get("/"))
    anonymous = visitor.get(path)
    assert anonymous.status_code == 303 and anonymous.headers["Location"] == "/login"
    assert dana.get(path).status_code == 200
    omer.get("/summary/NVDA")                                    # the same report, each user their own row
    assert len(stub.rows) == 2 and len({r["user_id"] for r in stub.rows}) == 2


@pytest.mark.parametrize("path", [
    "/saved/00000000-0000-4000-8000-000000000000", "/saved/not-an-id", "/saved/", "/saved/1",
    "/saved/00000000-0000-4000-8000-000000000000/extra", "/saved/eq.1,or(id.gt.0)",
])
def test_unknown_saved_addresses_are_404(site, path):
    http, _ = site
    sign_up(http)
    resp = http.get(path)
    assert resp.status_code == 404
    assert_page_rules(resp)


def test_saved_page_when_supabase_is_down(site):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    stub.fail["get_analysis"] = SupabaseError(503)
    resp = saved_page(http, stub)
    assert resp.status_code == 502 and acc.SAVED_UNAVAILABLE_HE in text_of(resp)


def tampered(site, change):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    change(stub.rows[0])
    return saved_page(http, stub)


@pytest.mark.parametrize("change", [
    lambda row: row.update(snapshot_version=2),
    lambda row: row.update(snapshot_version="1"),
    lambda row: row.update(snapshot=None),
    lambda row: row.update(snapshot=[1, 2]),
    lambda row: row["snapshot"].pop("v"),
    lambda row: row["snapshot"].update(a="text"),
    lambda row: row["snapshot"]["s"].update(latest=None),
    lambda row: row["snapshot"]["s"].update(rows="x"),
    lambda row: row["snapshot"]["s"].update(rows=[{"key": "k"}]),             # no cells: the template cannot draw it
    lambda row: row["snapshot"]["v"].update(history={"chart": {"points": 5}}),
])
def test_a_snapshot_that_is_not_ours_is_not_shown(site, caplog, change):
    resp = tampered(site, change)
    html = text_of(resp)
    assert resp.status_code in (200, 404)
    if resp.status_code == 404:
        assert acc.SAVED_UNREADABLE_HE in html
    assert "Traceback" not in html and "jinja" not in html.lower()
    assert_page_rules(resp)


def test_links_in_a_snapshot_are_checked_again(site):
    def change(row):
        snap = row["snapshot"]
        snap["s"]["latest"]["url"] = "javascript:alert(1)"
        snap["s"]["company"] = "<script>alert(1)</script>"
        top = snap["w"]["top"]
        top[0]["url"] = "https://evil.example:8443/x"
        top[1].update(url="https://news.example.org/story", host="www.sec.gov")
        top.append({**top[1], "url": "http://plain.example.org/", "headline": "No link here"})
        top.append({**top[1], "url": {"href": "x"}, "headline": "Nor here"})

    resp = tampered(site, change)
    html = text_of(resp)
    assert resp.status_code == 200
    assert "javascript:" not in html and "evil.example" not in html and "plain.example.org" not in html
    assert "<script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert 'href="https://news.example.org/story"' in html
    assert 'הקישור מוביל אל <bdi dir="ltr" class="tag">news.example.org</bdi>' in html       # the real host
    assert "No link here" in html and "Nor here" in html
    hrefs = re.findall(r'href="([^"]+)"', main_of(html))
    inside = {"#reading", "#ratios", "#valuation"}      # a conclusion leads to its proof on the same page
    assert all(h in inside or h.startswith(("https://www.sec.gov/", "https://news.example.org/", "/summary/NVDA"))
               for h in hrefs)
    assert_page_rules(resp)


def test_only_the_news_section_may_link_outside_sec(site):
    """A link that says "SEC" always leads to www.sec.gov, and a news link always shows its real host."""
    def change(row):
        snap = row["snapshot"]
        snap["s"]["latest"]["url"] = "https://secure-sec-gov.example.com/login"

        def everywhere(node):
            if isinstance(node, dict):
                if "url" in node and node is not snap["s"]["latest"]:
                    node["url"] = "https://lookalike.example.com/x"
                for value in node.values():
                    everywhere(value)
            elif isinstance(node, list):
                for value in node:
                    everywhere(value)

        for part in ("s", "v", "n", "a"):
            everywhere(snap[part])
        snap["w"]["top"][0].update(url="https://www.sec.gov/Archives/x.htm", host="paypal.com")

    resp = tampered(site, change)
    html = text_of(resp)
    assert resp.status_code == 200
    assert "secure-sec-gov" not in html and "lookalike.example.com" not in html and "paypal.com" not in html
    assert "הדוח באתר SEC ↗" not in html                  # the button is not drawn without a real SEC link
    assert 'הקישור מוביל אל <bdi dir="ltr" class="tag">www.sec.gov</bdi>' in html
    assert_page_rules(resp)


def test_a_snapshot_far_larger_than_a_page_is_not_drawn(site, monkeypatch):
    resp = tampered(site, lambda row: row["snapshot"]["w"].update(top=[{} for _ in range(acc.MAX_SNAPSHOT_NODES)]))
    assert resp.status_code == 404 and acc.SAVED_UNREADABLE_HE in text_of(resp)
    assert len(resp.get_data()) < 100_000


def test_a_real_page_is_far_below_the_size_limits(site):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")

    def count(node):
        if isinstance(node, dict):
            return 1 + sum(count(v) for v in node.values())
        if isinstance(node, list):
            return 1 + sum(count(v) for v in node)
        return 1

    snapshot = stub.rows[0]["snapshot"]
    assert count(snapshot) * 5 < acc.MAX_SNAPSHOT_NODES
    assert len(json.dumps(snapshot, ensure_ascii=False).encode()) * 2 < acc.MAX_SNAPSHOT_BYTES


def test_unpack_snapshot_rules():
    base = {"snapshot_version": 1, "snapshot": {"s": {"latest": {"url": "https://www.sec.gov/x"}, "rows": []},
                                                "v": {}, "n": {}, "w": {}, "a": None}}
    assert unpack_snapshot(copy.deepcopy(base))["s"]["latest"]["url"] == "https://www.sec.gov/x"
    deep = copy.deepcopy(base)
    node = deep["snapshot"]["v"]
    for _ in range(acc.MAX_SNAPSHOT_DEPTH + 5):
        node["x"] = {}
        node = node["x"]
    assert unpack_snapshot(deep) is None
    for url in ("https://www.sec.gov.evil.example/x", "//www.sec.gov/x", "https://www.sec.gov/x y", 5, ["x"],
                "data:text/html,x", "https://user:pw@www.example.com/", "https://1.2.3.4/x"):
        row = copy.deepcopy(base)
        row["snapshot"]["n"] = {"list": [{"url": url, "host": "h"}]}
        got = unpack_snapshot(row)["n"]["list"][0]
        assert (got["url"], got["host"]) == (None, None)          # outside the news: SEC or nothing
        row["snapshot"]["w"] = {"top": [{"url": url, "host": "h"}]}
        got = unpack_snapshot(row)["w"]["top"][0]
        assert (got["url"], got["host"]) in ((None, None), (url, "www.sec.gov.evil.example"))
    row = copy.deepcopy(base)
    row["snapshot"]["n"] = {"x": {"url": "https://www.sec.gov/y", "host": "anything.example"}}
    assert unpack_snapshot(row)["n"]["x"] == {"url": "https://www.sec.gov/y", "host": None}


# ---------- the login over time ----------

def test_a_token_about_to_expire_is_renewed(nvda_client):
    app, stub = make_app(nvda_client, StubSupabase(token_seconds=acc.REFRESH_MARGIN - 10))
    http = app.test_client()
    sign_up(http)
    first = set(stub.tokens)
    assert http.get("/summary/NVDA").status_code == 200 and len(stub.rows) == 1
    assert ("refresh",) in stub.calls and set(stub.tokens) - first
    assert "NVIDIA CORP" in text_of(http.get("/")) and stub.calls.count(("refresh",)) == 2


def test_a_login_that_supabase_no_longer_accepts_ends_quietly(nvda_client):
    app, stub = make_app(nvda_client, StubSupabase(token_seconds=1))
    http = app.test_client()
    sign_up(http)
    stub.refresh_tokens.clear()                                   # signed out elsewhere, or revoked
    summary = http.get("/summary/NVDA")
    assert summary.status_code == 200 and "save-note" not in text_of(summary) and stub.rows == []
    html = text_of(http.get("/"))
    assert EMAIL not in html and 'href="/login"' in html


def test_a_revoked_token_signs_out_on_the_next_database_request(site):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    path = f"/saved/{stub.rows[0]['id']}"
    stub.tokens.clear()
    resp = http.get(path)
    assert resp.status_code == 303 and resp.headers["Location"] == "/login"
    assert EMAIL not in text_of(http.get("/"))


def test_renewal_problems_do_not_sign_out_while_the_token_still_works(nvda_client):
    app, stub = make_app(nvda_client, StubSupabase(token_seconds=acc.REFRESH_MARGIN - 10))
    http = app.test_client()
    sign_up(http)
    stub.fail["refresh"] = SupabaseError(503)
    assert 'data-state="saved"' in text_of(http.get("/summary/NVDA"))
    assert EMAIL in text_of(http.get("/"))


def test_an_expired_token_that_cannot_be_renewed_right_now_is_not_a_sign_out(nvda_client):
    """Supabase is down while the token runs out: pages say "not available", nobody is bounced to
    a login form that would only send them back."""
    now = [1_900_000_000.0]
    stub = StubSupabase(token_seconds=3600, clock=lambda: now[0])
    app, _ = make_app(nvda_client, stub)
    app.extensions["accounts"]._clock = lambda: now[0]
    http = app.test_client()
    sign_up(http)
    http.get("/summary/NVDA")
    path = f"/saved/{stub.rows[0]['id']}"
    now[0] += 4000
    stub.fail["refresh"] = RateLimited(429)
    resp = http.get(path)
    assert resp.status_code == 502 and acc.SAVED_UNAVAILABLE_HE in text_of(resp)
    home = text_of(http.get("/"))
    assert EMAIL in home and "לא הצלחנו לטעון את הניתוחים השמורים." in home
    assert 'data-state="failed"' in text_of(http.get("/summary/NVDA"))
    del stub.fail["refresh"]
    assert http.get(path).status_code == 200                       # and it recovers by itself


def test_static_files_stay_cacheable_when_signed_in(site):
    http, _ = site
    sign_up(http)
    assert http.get("/static/css/app.css").headers.get("Cache-Control") != "no-store"
    assert http.get("/").headers["Cache-Control"] == "no-store"


def test_a_cookie_signed_with_another_secret_is_ignored(nvda_client):
    app, stub = make_app(nvda_client)
    http = app.test_client()
    sign_up(http)
    cookie = http.get_cookie(acc.COOKIE_NAME).value
    other = create_app(nvda_client, supabase=stub, session_secret="another-secret-0123456789abcdef-xyz").test_client()
    other.set_cookie(acc.COOKIE_NAME, cookie)
    assert EMAIL not in text_of(other.get("/")) and 'href="/login"' in text_of(other.get("/"))
    forged = app.test_client()
    forged.set_cookie(acc.COOKIE_NAME, cookie[:-3] + ("AAA" if not cookie.endswith("AAA") else "BBB"))
    assert EMAIL not in text_of(forged.get("/"))


# ---------- nothing secret leaves the server ----------

def test_no_secret_in_any_page_or_log(nvda_client, caplog):
    app, stub = make_app(nvda_client)
    http = app.test_client()
    pages = []
    with caplog.at_level(logging.DEBUG):
        pages.append(sign_in(http, EMAIL, "a wrong password"))
        pages.append(sign_up(http))
        for path in ("/", "/summary/NVDA", "/login", "/nope", "/api/health"):
            pages.append(http.get(path))
        pages.append(saved_page(http, stub))
        stub.fail["save_analysis"] = SupabaseError(500, "boom")
        pages.append(http.get("/summary/NVDA"))
        tokens = list(stub.tokens) + list(stub.refresh_tokens)
        pages.append(sign_out(http))
    assert tokens
    everything = caplog.text + "".join(text_of(p) for p in pages)
    for secret in [PASSWORD, "a wrong password", TEST_SECRET, *tokens]:
        assert secret not in everything
    for page in pages:
        assert all(t not in page.headers.get("Location", "") for t in tokens)


def test_the_json_api_is_untouched_by_the_login(site):
    http, _ = site
    sign_up(http)
    resp = http.get("/api/health")
    assert resp.get_json() == {"status": "ok"} and "Set-Cookie" not in resp.headers
    assert http.get("/api/ratios/NVDA").mimetype == "application/json"


def test_error_pages_work_signed_in(site):
    http, _ = site
    sign_up(http)
    resp = http.get("/nope")
    assert resp.status_code == 404 and EMAIL in text_of(resp)
    assert_page_rules(resp)


def reading_block(html: str) -> str:
    return re.search(r'<section class="panel reading".*?</section>', html, re.S).group(0)


def test_a_snapshot_saved_before_the_drawings_still_opens(site):
    """Analyses saved before the designed page carry no drawing sizes: the numbers and the ladder still show."""
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    for c in stub.rows[0]["snapshot"]["n"]["comparisons"]:
        c.pop("art", None)
    resp = http.get(f"/saved/{stub.rows[0]['id']}")
    html = text_of(resp)
    assert resp.status_code == 200 and "96,221" in html and '<ol class="ladder"' in html
    assert html.count('<td class="art" aria-hidden="true">') == html.count("<tr data-line=")
    assert "lvl-" not in html and '<svg class="ring"' not in html and "style=" not in html


@pytest.mark.parametrize("art", [
    None, "x", 7, [], {}, {"revenue": None, "efficiency": None}, {"revenue": {"prior": None, "current": None}},
    {"revenue": "x", "efficiency": 3}, {"revenue": {"prior": '5" onmouseover="x', "current": 101}, "efficiency": {"prior": -4, "current": "9 9"}},
    {"revenue": {"prior": True, "current": 2.5, "prior_loss": "yes"}, "efficiency": {"prior": True, "current": 1e9}},
])
def test_a_snapshot_with_odd_drawing_sizes_still_opens(site, art):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    for c in stub.rows[0]["snapshot"]["n"]["comparisons"]:
        c["art"] = art
    resp = http.get(f"/saved/{stub.rows[0]['id']}")
    html = text_of(resp)
    assert resp.status_code == 200 and "96,221" in html
    assert "onmouseover" not in html and "lvl-101" not in html and "loss" not in reading_block(html)
    assert all(0 <= int(n) <= 100 for n in re.findall(r"lvl-(\d+)", html))
    assert not re.search(r'stroke-dasharray="(?!\d+(\.\d+)? 100")', html)


# ---------- the conclusions inside a saved analysis ----------

def conclusions_block(html: str) -> str:
    found = re.search(r'<section class="panel conclusions" id="conclusions">.*?</section>', html, re.S)
    return found.group(0) if found else ""


def test_a_saved_analysis_keeps_its_conclusions(site):
    http, stub = site
    sign_up(http)
    live = conclusions_block(text_of(http.get("/summary/NVDA")))
    stored = stub.rows[0]["snapshot"]["k"]
    assert live and stored["lead"].startswith("החברה עלתה משלב 6 לשלב 7") and len(stored["strong"]) == 3
    assert conclusions_block(text_of(saved_page(http, stub))) == live


def test_an_analysis_saved_before_the_conclusions_still_opens(site):
    resp = tampered(site, lambda row: row["snapshot"].pop("k"))
    html = text_of(resp)
    assert resp.status_code == 200 and conclusions_block(html) == "" and "96,221" in html and 'id="reading"' in html
    assert_page_rules(resp)


@pytest.mark.parametrize("stored", [
    None, "x", 7, [], {}, {"lead": "", "strong": [], "check": []}, {"lead": "משפט", "strong": 5, "check": []},
    {"lead": {"a": 1}, "strong": [], "check": []}, {"lead": "משפט", "check": []},
])
def test_stored_conclusions_that_are_not_ours_are_left_out(site, stored):
    resp = tampered(site, lambda row: row["snapshot"].update(k=stored))
    html = text_of(resp)
    assert resp.status_code == 200 and conclusions_block(html) == "" and "96,221" in html


def test_stored_conclusions_are_shown_as_text_and_nothing_more(site):
    xss = '"><script>alert(1)</script><img src=x onerror=alert(2)>'

    def change(row):
        row["snapshot"]["k"] = {
            "lead": xss, "traits": xss, "count": xss,
            "strong": [{"key": xss, "title": xss, "text": xss, "value": xss, "tone": 'good" onclick="x',
                        "arrow": "<b>", "to": "javascript:alert(1)"},
                       {"key": "ok", "title": "כותרת", "text": "טקסט", "value": "1.0", "tone": "bad", "arrow": "▼",
                        "to": "https://evil.example/"}],
            "check": [None, 5, {"title": "רק כותרת"}],
        }

    resp = tampered(site, change)
    html = text_of(resp)
    block = conclusions_block(html)
    assert resp.status_code == 200 and block
    assert "<script" not in html and "<img" not in block and "onclick" not in block and "onerror=alert(2)>" not in block
    assert "javascript:" not in html and "evil.example" not in html and 'href="' not in block
    assert block.count('<div class="say-row">') == 2 and '<a class="say-row"' not in block
    assert 'say-value neutral"' in block and 'say-value bad"><span class="arrow" aria-hidden="true">▼</span> 1.0</bdi>' in block
    assert "לא נמצאה נקודה לבדיקה במספרים של הדוח." in block
    assert_page_rules(resp)


# ---------- a stored snapshot can never make the page do far more work than a real one ----------

@pytest.mark.parametrize("change", [
    lambda snap: snap["w"].update(top="x" * 299_000),                         # a text where the news list belongs
    lambda snap: snap["w"].update(more={"a": 1}),
    lambda snap: snap["w"].update(top=[{} for _ in range(acc.MAX_SNAPSHOT_LIST + 1)]),
    lambda snap: snap["n"].update(comparisons=[{"stage": {}, "rows": []} for _ in range(7)]),
    lambda snap: snap["n"].update(comparisons="x" * 5000),
    lambda snap: snap["n"]["comparisons"][0].update(rows="x" * 5000),
    lambda snap: snap["n"].update(highlights="up" * 4000),
    lambda snap: snap["s"].update(rows=[{} for _ in range(41)]),
    lambda snap: snap["v"].update(explanation="x" * 20_000),
    lambda snap: snap["v"].update(bars="x" * 20_000),
    lambda snap: snap["v"]["history"].update(points="x" * 20_000),
    lambda snap: snap["v"].update(peers={"status": "ok", "rows": "x" * 20_000}),
    lambda snap: snap["s"]["rows"][0]["current"].update(source={"components": "x" * 20_000}),
    lambda snap: snap["k"].update(strong="x" * 20_000),
    lambda snap: snap["v"].update(anything=[[0] * 200 for _ in range(200)]),   # under no name, over the node budget
])
def test_a_snapshot_the_page_would_walk_over_for_too_long_is_not_drawn(site, change):
    resp = tampered(site, lambda row: change(row["snapshot"]))
    assert resp.status_code == 404 and acc.SAVED_UNREADABLE_HE in text_of(resp)
    assert len(resp.get_data()) < 100_000


def test_a_saved_page_far_larger_than_a_real_one_is_not_sent(site, monkeypatch, caplog):
    http, stub = site
    sign_up(http)
    http.get("/summary/NVDA")
    real = len(saved_page(http, stub).get_data())
    assert real < acc.MAX_SAVED_PAGE_BYTES / 5                    # a real page is far below the limit
    monkeypatch.setattr(acc, "MAX_SAVED_PAGE_BYTES", real // 2)
    resp = saved_page(http, stub)
    assert resp.status_code == 404 and acc.SAVED_UNREADABLE_HE in text_of(resp) and len(resp.get_data()) < 100_000
    assert "far larger than a real one" in caplog.text


def test_the_limits_leave_room_for_the_longest_real_page():
    assert acc.MAX_SNAPSHOT_LIST >= 250 and acc._LOOPED_NEWS == {"top": 250, "more": 250}
    assert acc.MAX_SNAPSHOT_NODES >= 15_000


def test_stored_values_never_become_class_names(site):
    def change(row):
        snap = row["snapshot"]
        snap["n"]["highlights"] = [{"direction": "up sr-only", "basis": "quarter", "text_he": "שורה"}]
        snap["v"]["bars"] = [{"kind": "leader sr-only", "label": "X", "width": 10, "text": "1"}]
        for r in snap["s"]["rows"]:
            r["change"] = {"tone": "good sr-only", "text": "+1", "arrow": "▲", "tone_he": ""}
        for c in snap["n"]["comparisons"]:
            for r in c["rows"]:
                r["change"] = {"tone": "bad sr-only", "text": "+1", "arrow": "▲", "tone_he": ""}

    resp = tampered(site, change)
    html = text_of(resp)
    assert resp.status_code == 200 and "שורה" in html
    assert 'class="highlight"' in html and 'class="bar"' in html
    assert "sr-only\"" not in "".join(re.findall(r'class="(?:highlight|bar|cell change)[^"]*"', html))
    assert not re.search(r'class="[^"]*(?:up|leader|good|bad) sr-only', html)


@pytest.mark.parametrize("change", [
    lambda snap: snap["v"]["history"].update(status="ok", summary=["x"]),
    lambda snap: snap["v"].update(peers=["x"]),
    lambda snap: snap["v"].update(pe="text"),
    lambda snap: snap["s"].update(latest={"form": ["10-Q"], "items": 1, "values": 2}),
    lambda snap: snap["n"]["comparisons"][0].update(stage="text"),
    lambda snap: snap["a"] and snap["a"].update(numbers="text") or snap.update(a={"date": "x", "numbers": "text"}),
])
def test_a_stored_value_of_the_wrong_kind_never_prints_a_python_object(site, change):
    resp = tampered(site, lambda row: change(row["snapshot"]))
    html = text_of(resp)
    assert resp.status_code in (200, 404)
    assert "built-in" not in html and "bound method" not in html and " at 0x" not in html and "object at" not in html
    assert_page_rules(resp)


def test_templates_read_keys_and_never_methods(nvda_client):
    app = create_app(nvda_client)
    template = app.jinja_env.from_string(
        "[{{ t.title }}][{{ t.count }}][{{ l.count }}][{{ l.index }}][{{ n.real }}][{{ d.items }}][{{ d.get }}]"
        "[{{ d.a }}][{{ d.absent }}][{{ d.title }}]")
    out = template.render(t="text", l=[1, 2], n=5, d={"a": 1, "title": "כותרת"})
    assert out == "[][][][][][][][1][][כותרת]"
