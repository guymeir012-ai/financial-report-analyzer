"""Live checks against the real Supabase project. Run with: pytest -m live tests/test_live_supabase.py

Needs SUPABASE_URL, SUPABASE_ANON_KEY and SESSION_SECRET_KEY in .env, the migration applied, and
"Confirm email" switched off in the project. Two test accounts are created on the first run and
reused afterwards; their passwords are derived from SESSION_SECRET_KEY and are never printed.
Every row the tests write is deleted at the end.
"""
import hashlib
import hmac
import os
import re

import pytest

from backend import accounts as acc
from backend.app import create_app
from backend.config import ConfigError, get_session_secret, get_supabase_anon_key, get_supabase_url
from backend.supabase_client import (
    InvalidCredentials, SessionExpired, SupabaseClient, SupabaseError,
)

pytestmark = pytest.mark.live

TABLE = "/rest/v1/analyses"
SNAPSHOT = {"s": {"ticker": "TEST", "company": "Live Test Inc", "latest": {"form": "10-Q", "url": None}, "rows": []},
            "v": {}, "n": {"comparisons": [{"basis": "quarter", "stage": {"from": 4, "to": 5}}, {"stage": {"to": 2}}]},
            "w": {}, "a": None}


def accession(n: int) -> str:
    return f"9999999999-26-{n:06d}"


def row(n: int = 1, **extra):
    return {"ticker": "TEST", "company": "Live Test Inc", "form": "10-Q", "accession": accession(n),
            "report_date": "2026-06-30", "filing_date": "2026-08-01", "snapshot_version": 1,
            "snapshot": SNAPSHOT, **extra}


@pytest.fixture(scope="module")
def settings():
    try:
        url, key, secret = get_supabase_url(), get_supabase_anon_key(), get_session_secret()
    except ConfigError as exc:
        pytest.fail(f"Supabase settings are malformed: {exc}")
    if not (url and key and secret):
        pytest.skip("SUPABASE_URL, SUPABASE_ANON_KEY and SESSION_SECRET_KEY are not all configured")
    return url, key, secret


@pytest.fixture(scope="module")
def client(settings):
    return SupabaseClient(settings[0], settings[1])


def _account(client, secret: str, number: int):
    domain = os.environ.get("LIVE_TEST_EMAIL_DOMAIN", "example.com")
    email = f"analyzer-live-test-{number}@{domain}"
    password = hmac.new(secret.encode(), f"live-test-user-{number}".encode(), hashlib.sha256).hexdigest()[:40]
    try:
        return email, password, client.sign_in(email, password)
    except InvalidCredentials:
        session = client.sign_up(email, password)
        if session is None:
            pytest.skip('"Confirm email" is on in the project: the test accounts cannot sign in')
        return email, password, session


def _wipe(client, session) -> None:
    resp = client._send("DELETE", TABLE, token=session.access_token, params={"ticker": "eq.TEST"})
    assert resp.status_code in (200, 204)


@pytest.fixture(scope="module")
def users(client, settings):
    one, two = _account(client, settings[2], 1), _account(client, settings[2], 2)
    for _, _, session in (one, two):
        _wipe(client, session)
    yield one, two
    for email, password, _ in (one, two):
        _wipe(client, client.sign_in(email, password))


@pytest.fixture
def a(users):
    return users[0][2]


@pytest.fixture
def b(users):
    return users[1][2]


def raw(client, method, token=None, **kwargs):
    return client._send(method, TABLE, token=token, **kwargs)


# ---------- the table ----------

def test_save_list_and_read_back(client, a):
    client.save_analysis(a.access_token, row(1))
    listed = [r for r in client.list_analyses(a.access_token, 50) if r["ticker"] == "TEST"]
    assert len(listed) == 1 and "snapshot" not in listed[0] and "user_id" not in listed[0]
    assert listed[0]["stage"] == 5 and type(listed[0]["stage"]) is int          # picked by the database, as a number
    got = client.get_analysis(a.access_token, listed[0]["id"])
    assert got["snapshot"] == SNAPSHOT and got["snapshot_version"] == 1 and got["accession"] == accession(1)
    assert (got["report_date"], got["filing_date"]) == ("2026-06-30", "2026-08-01")
    assert acc.unpack_snapshot(got)["s"]["company"] == "Live Test Inc"


def test_saving_the_same_report_again_keeps_one_row(client, a):
    client.save_analysis(a.access_token, row(1))
    first = client.list_analyses(a.access_token, 50)[0]
    client.save_analysis(a.access_token, row(1, company="Live Test Inc, again"))
    rows = [r for r in client.list_analyses(a.access_token, 50) if r["ticker"] == "TEST"]
    assert len(rows) == 1 and rows[0]["id"] == first["id"] and rows[0]["company"] == "Live Test Inc, again"
    assert rows[0]["saved_at"] > first["saved_at"]


def test_another_user_sees_nothing_of_it(client, a, b):
    client.save_analysis(a.access_token, row(1))
    mine = client.list_analyses(a.access_token, 50)[0]
    assert a.user_id != b.user_id
    assert all(r["id"] != mine["id"] for r in client.list_analyses(b.access_token, 50))
    assert client.get_analysis(b.access_token, mine["id"]) is None
    everything = raw(client, "GET", b.access_token, params={"select": "id,user_id"})
    assert everything.status_code == 200 and all(r["user_id"] == b.user_id for r in everything.json())


def test_another_user_cannot_change_delete_or_plant_a_row(client, a, b):
    client.save_analysis(a.access_token, row(1))
    mine = client.list_analyses(a.access_token, 50)[0]
    back = {"Prefer": "return=representation"}
    patched = raw(client, "PATCH", b.access_token, params={"id": f"eq.{mine['id']}"}, json={"company": "hacked"},
                  headers=back)
    assert patched.status_code in (200, 204, 401, 403, 404) and (patched.status_code != 200 or patched.json() == [])
    deleted = raw(client, "DELETE", b.access_token, params={"id": f"eq.{mine['id']}"}, headers=back)
    assert deleted.status_code in (200, 204, 401, 403, 404) and (deleted.status_code != 200 or deleted.json() == [])
    planted = raw(client, "POST", b.access_token, json=row(2, user_id=a.user_id), headers=back)
    assert planted.status_code in (401, 403)
    still = client.get_analysis(a.access_token, mine["id"])
    assert still is not None and still["company"] != "hacked"
    assert len([r for r in client.list_analyses(a.access_token, 50) if r["ticker"] == "TEST"]) == 1


def test_a_visitor_without_a_login_gets_nothing(client, a):
    client.save_analysis(a.access_token, row(1))
    read = raw(client, "GET", params={"select": "*"})
    assert read.status_code in (401, 403, 404) or read.json() == []
    write = raw(client, "POST", json=row(3))
    assert write.status_code in (401, 403, 404)
    for bad_token in ("not-a-token", a.access_token[:-4] + "AAAA"):
        forged = raw(client, "GET", bad_token, params={"select": "*"})
        assert forged.status_code in (401, 403)


def test_the_database_decides_owner_and_time(client, a, b):
    stale = raw(client, "POST", a.access_token, params={"on_conflict": "user_id,accession"},
                headers={"Prefer": "resolution=merge-duplicates,return=representation"},
                json=row(1, saved_at="2000-01-01T00:00:00+00:00", created_at="2000-01-01T00:00:00+00:00"))
    assert stale.status_code in (200, 201)
    (stored,) = stale.json()
    assert stored["user_id"] == a.user_id and stored["saved_at"] > "2026" and stored["created_at"] > "2026"
    moved = raw(client, "PATCH", a.access_token, params={"id": f"eq.{stored['id']}"}, json={"user_id": b.user_id},
                headers={"Prefer": "return=representation"})
    assert moved.status_code in (200, 204, 401, 403)
    assert client.get_analysis(a.access_token, stored["id"]) is not None       # still the owner's
    assert client.get_analysis(b.access_token, stored["id"]) is None


@pytest.mark.parametrize("change", [
    {"ticker": "lower"}, {"ticker": "TOOLONGTICKER"}, {"form": "8-K"}, {"accession": "1"}, {"company": ""},
    {"snapshot_version": 0}, {"snapshot": [1, 2]}, {"snapshot": {"x": "y" * 600_001}},
])
def test_the_table_refuses_rows_that_break_its_rules(client, a, change):
    with pytest.raises(SupabaseError) as exc:
        client.save_analysis(a.access_token, row(4, **change))
    assert exc.value.status in (400, 413)


def test_a_user_keeps_the_fifty_latest(client, b):
    for n in range(100, 153):
        client.save_analysis(b.access_token, row(n))
    rows = [r for r in client.list_analyses(b.access_token, 100) if r["ticker"] == "TEST"]
    assert len(rows) == 50
    newest = raw(client, "GET", b.access_token, params={"select": "accession", "order": "saved_at.desc", "limit": "1"})
    assert newest.json()[0]["accession"] == accession(152)


def test_two_users_can_save_the_same_report(client, a, b):
    client.save_analysis(a.access_token, row(7))
    client.save_analysis(b.access_token, row(7))
    client.save_analysis(b.access_token, row(7))                        # and again: still one row each
    for session in (a, b):
        mine = raw(client, "GET", session.access_token, params={"select": "user_id", "accession": f"eq.{accession(7)}"})
        assert [r["user_id"] for r in mine.json()] == [session.user_id]


def test_many_rows_in_one_request_still_leave_fifty(client, b):
    _wipe(client, b)
    many = raw(client, "POST", b.access_token, json=[row(n) for n in range(200, 260)], headers={"Prefer": "return=minimal"})
    assert many.status_code == 201
    assert len([r for r in client.list_analyses(b.access_token, 100) if r["ticker"] == "TEST"]) == 50


def test_the_size_limit_of_one_analysis(client, a):
    client.save_analysis(a.access_token, row(8, snapshot={**SNAPSHOT, "pad": "y" * (acc.MAX_SNAPSHOT_BYTES - 1000)}))
    with pytest.raises(SupabaseError) as exc:
        client.save_analysis(a.access_token, row(9, snapshot={**SNAPSHOT, "pad": "y" * 300_001}))
    assert exc.value.status in (400, 413)


# ---------- the login ----------

def test_wrong_password_and_refresh_and_sign_out(client, users):
    email, password, _ = users[0]
    with pytest.raises(InvalidCredentials):
        client.sign_in(email, password + "x")
    with pytest.raises(InvalidCredentials):
        client.sign_in("nobody-" + email, password)
    session = client.sign_in(email, password)
    renewed = client.refresh(session.refresh_token)
    assert renewed.user_id == session.user_id and renewed.access_token and renewed.expires_at > 0
    assert client.list_analyses(renewed.access_token, 1) is not None
    client.sign_out(renewed.access_token)
    with pytest.raises(SessionExpired):
        client.refresh(renewed.refresh_token)


# ---------- the whole flow through the app, with the real project ----------

def text_of(resp) -> str:
    return resp.get_data(as_text=True)


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


# what a current browser sends when the user moves inside the site; a request that says nothing is not saved
OWN = {"Sec-Fetch-Site": "same-origin"}


def test_sign_in_save_list_come_back_sign_out(settings, users, nvda_client):
    email, password, _ = users[0]
    app = create_app(nvda_client, finnhub=None, tiingo=None,
                     supabase=SupabaseClient(settings[0], settings[1]), session_secret=settings[2])
    http = app.test_client()
    wrong = http.post("/login", data={"csrf_token": csrf_of(text_of(http.get("/login"))), "email": email,
                                      "password": password + "x"})
    assert wrong.status_code == 401
    signed = http.post("/login", data={"csrf_token": csrf_of(text_of(http.get("/login"))), "email": email,
                                       "password": password})
    assert signed.status_code == 303
    cookie = next(h for h in signed.headers.getlist("Set-Cookie") if h.startswith(acc.COOKIE_NAME + "="))
    assert len(cookie) < 4093 and "HttpOnly" in cookie and "Secure" in cookie and "SameSite=Lax" in cookie

    summary = http.get("/summary/NVDA", headers=OWN)
    assert summary.status_code == 200 and 'data-state="saved"' in text_of(summary)
    home = text_of(http.get("/"))
    assert email in home and "NVIDIA CORP" in home
    link = re.search(r'href="(/saved/[0-9a-f-]{36})"', home).group(1)
    saved = http.get(link)
    assert saved.status_code == 200 and "ניתוח שמור" in text_of(saved) and 'data-key="gross_margin"' in text_of(saved)

    stranger = create_app(nvda_client, finnhub=None, tiingo=None,
                          supabase=SupabaseClient(settings[0], settings[1]), session_secret=settings[2]).test_client()
    other_email, other_password, _ = users[1]
    stranger.post("/login", data={"csrf_token": csrf_of(text_of(stranger.get("/login"))), "email": other_email,
                                  "password": other_password})
    assert stranger.get(link).status_code == 404

    out = http.post("/logout", data={"csrf_token": csrf_of(text_of(http.get("/")))})
    assert out.status_code == 303 and email not in text_of(http.get("/"))
    assert http.get(link).status_code == 303

    # the saved NVDA row is removed too (the module's clean-up only removes TEST rows)
    session = SupabaseClient(settings[0], settings[1]).sign_in(email, password)
    SupabaseClient(settings[0], settings[1])._send("DELETE", TABLE, token=session.access_token,
                                                   params={"ticker": "eq.NVDA"})


def test_a_cookie_copied_before_sign_out_cannot_be_renewed(settings, users, nvda_client):
    """Known limit, measured on the real project: a cookie copied before sign-out still opens the
    account while its access token lives (an hour at most), and can never be renewed after that."""
    email, password, _ = users[0]
    app = create_app(nvda_client, finnhub=None, tiingo=None,
                     supabase=SupabaseClient(settings[0], settings[1]), session_secret=settings[2])
    http = app.test_client()
    http.post("/login", data={"csrf_token": csrf_of(text_of(http.get("/login"))), "email": email,
                              "password": password})
    assert 'data-state="saved"' in text_of(http.get("/summary/NVDA", headers=OWN))
    copied = http.get_cookie(acc.COOKIE_NAME).value
    assert http.post("/logout", data={"csrf_token": csrf_of(text_of(http.get("/")))}).status_code == 303

    thief = app.test_client()
    thief.set_cookie(acc.COOKIE_NAME, copied)
    during = text_of(thief.get("/"))
    still_open = email in during and "NVIDIA CORP" in during
    print(f"\ncopied cookie inside the token's lifetime: {'still open' if still_open else 'refused'}")

    accounts = app.extensions["accounts"]
    real_clock = accounts._clock
    accounts._clock = lambda: real_clock() + 2 * 3600        # the app now sees the token as expired
    after = text_of(thief.get("/"))
    assert email not in after and "NVIDIA CORP" not in after and 'href="/login"' in after

    session = SupabaseClient(settings[0], settings[1]).sign_in(email, password)
    SupabaseClient(settings[0], settings[1])._send("DELETE", TABLE, token=session.access_token,
                                                   params={"ticker": "eq.NVDA"})


def test_nobody_can_call_the_projects_helper_function(client, a):
    """Supabase's own helper that switches row level security on for new tables (rls_auto_enable)
    must not be callable through the API, signed in or not."""
    for token in (None, a.access_token):
        resp = client._send("POST", "/rest/v1/rpc/rls_auto_enable", token=token, json={})
        assert resp.status_code in (401, 403, 404), resp.status_code


def test_the_list_gives_no_stage_when_the_snapshot_has_none(client, a):
    """A missing step on the path is a null in that line, never an error for the whole list. Kept last: it adds rows."""
    readings = ({}, {"comparisons": []}, {"comparisons": [{"stage": {"to": None}}]}, {"comparisons": "x"}, {"comparisons": [7]})
    for n, reading in enumerate(readings, start=40):
        client.save_analysis(a.access_token, row(n, company="No Stage Inc", snapshot={**SNAPSHOT, "n": reading}))
    listed = [r for r in client.list_analyses(a.access_token, 100) if r["company"] == "No Stage Inc"]
    assert len(listed) == len(readings) and all(r["stage"] is None for r in listed)
    assert all("snapshot" not in r and "user_id" not in r for r in listed)
