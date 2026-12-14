"""The Supabase client against a fake HTTP session: what is sent, how answers and errors are read."""
import pytest
import requests

from backend import supabase_client as sc
from backend.supabase_client import AuthSession, SupabaseClient
from tests.conftest import FakeResponse

URL = "https://abcdefghijklmnop.supabase.co"
ANON = "sb_publishable_test_key"
USER_ID = "3f2b0c1e-8a4d-4f6b-9c2e-1d5a7b9e0f11"
OTHER_ID = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"
NOW = 1_800_000_000


class FakeHTTP:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def session_body(**extra):
    return {"access_token": "access-abc", "token_type": "bearer", "expires_in": 3600, "expires_at": NOW + 3600,
            "refresh_token": "refresh-xyz", "user": {"id": USER_ID, "email": "dana@example.com"}, **extra}


def client(*responses):
    http = FakeHTTP(*responses)
    return SupabaseClient(URL + "/", ANON, session=http, clock=lambda: NOW), http


# ---------- sign in / sign up ----------

def test_sign_in_request_and_answer():
    c, http = client(FakeResponse(200, session_body()))
    got = c.sign_in("dana@example.com", "pass word 1")
    method, url, kw = http.calls[0]
    assert (method, url) == ("POST", f"{URL}/auth/v1/token")
    assert kw["params"] == {"grant_type": "password"}
    assert kw["json"] == {"email": "dana@example.com", "password": "pass word 1"}
    assert kw["headers"]["apikey"] == ANON and kw["headers"]["Authorization"] == f"Bearer {ANON}"
    assert kw["allow_redirects"] is False and kw["timeout"] == sc.TIMEOUT
    assert got == AuthSession(USER_ID, "dana@example.com", "access-abc", "refresh-xyz", NOW + 3600)


def test_sign_up_with_and_without_a_session():
    c, http = client(FakeResponse(200, session_body()), FakeResponse(200, {"id": USER_ID, "email": "a@b.co"}))
    assert c.sign_up("dana@example.com", "pass word 1").user_id == USER_ID
    assert http.calls[0][1] == f"{URL}/auth/v1/signup"
    assert c.sign_up("a@b.co", "pass word 1") is None          # the project wants the email confirmed first
    assert http.calls[0][2]["json"] == {"email": "dana@example.com", "password": "pass word 1"}
    assert http.calls[0][2]["params"] is None


def test_sign_up_with_a_challenge_and_a_return_address():
    c, http = client(FakeResponse(200, {"id": USER_ID, "email": "a@b.co"}))
    assert c.sign_up("a@b.co", "pass word 1", code_challenge="c" * 43,
                     redirect_to="https://analyzer.example/confirmed") is None
    _, _, kw = http.calls[0]
    assert kw["json"] == {"email": "a@b.co", "password": "pass word 1", "code_challenge": "c" * 43,
                          "code_challenge_method": "s256"}
    assert kw["params"] == {"redirect_to": "https://analyzer.example/confirmed"}


@pytest.mark.parametrize("status,body,expected", [
    (400, {"code": 400, "error_code": "invalid_credentials", "msg": "Invalid login credentials"}, sc.InvalidCredentials),
    (400, {"error": "invalid_grant", "error_description": "Invalid login credentials"}, sc.InvalidCredentials),
    (400, {"error_code": "email_not_confirmed"}, sc.EmailNotConfirmed),
    (422, {"error_code": "user_already_exists"}, sc.UserExists),
    (422, {"error_code": "email_exists"}, sc.UserExists),
    (422, {"error_code": "weak_password"}, sc.WeakPassword),
    (400, {"error_code": "email_address_invalid"}, sc.InvalidInput),
    (400, {"error_code": "validation_failed"}, sc.InvalidInput),
    (422, {"error_code": "signup_disabled"}, sc.SignupClosed),
    (429, {"error_code": "over_request_rate_limit"}, sc.RateLimited),
    (429, None, sc.RateLimited),
    (500, {"error_code": "unexpected_failure"}, sc.SupabaseError),
    (503, None, sc.SupabaseError),
])
def test_auth_errors_are_told_apart(status, body, expected):
    for call in ("sign_in", "sign_up"):
        c, _ = client(FakeResponse(status, body))
        with pytest.raises(sc.SupabaseError) as exc:
            getattr(c, call)("dana@example.com", "pass word 1")
        assert type(exc.value) is expected and exc.value.status == status


@pytest.mark.parametrize("body", [
    None, [], "text", {}, {"user": {}},
    session_body(access_token=""), session_body(access_token=None), session_body(access_token="x" * 3001),
    session_body(refresh_token=7), session_body(expires_in="3600"), session_body(expires_in=0),
    session_body(expires_in=True), session_body(expires_in=10 ** 9),
    session_body(user={"id": "not-a-uuid", "email": "dana@example.com"}),
    session_body(user={"id": USER_ID, "email": "no-at-sign"}),
    session_body(user={"id": USER_ID}), session_body(user="dana"),
])
def test_an_unexpected_answer_is_an_error_not_a_session(body):
    c, _ = client(FakeResponse(200, body))
    with pytest.raises(sc.SupabaseError):
        c.sign_in("dana@example.com", "pass word 1")


def test_unreachable_supabase_is_an_error_without_details(caplog):
    c, _ = client(requests.ConnectionError("https://secret-host/?password=hunter2"))
    with pytest.raises(sc.SupabaseError) as exc:
        c.sign_in("dana@example.com", "hunter2")
    assert exc.value.status is None and exc.value.__cause__ is None
    assert "hunter2" not in str(exc.value) and "hunter2" not in caplog.text


def test_error_text_from_supabase_is_never_kept():
    body = {"error_code": "invalid_credentials", "msg": "Invalid login for dana@example.com / hunter2"}
    c, _ = client(FakeResponse(400, body))
    with pytest.raises(sc.InvalidCredentials) as exc:
        c.sign_in("dana@example.com", "hunter2")
    assert "hunter2" not in str(exc.value) and "dana" not in str(exc.value)
    assert sc._error_code(FakeResponse(400, {"error_code": "has spaces and <tags>"})) is None


def test_a_huge_answer_is_refused():
    c, _ = client(FakeResponse(200, content=b"x" * (sc.MAX_RESPONSE_BYTES + 1)))
    with pytest.raises(sc.SupabaseError):
        c.sign_in("dana@example.com", "pass word 1")


def test_nothing_secret_in_reprs():
    c, _ = client()
    auth = AuthSession(USER_ID, "dana@example.com", "access-abc", "refresh-xyz", 1)
    assert ANON not in repr(c) and "access-abc" not in repr(auth) and "refresh-xyz" not in repr(auth)


# ---------- refresh / sign out ----------

def test_refresh_returns_the_new_session():
    c, http = client(FakeResponse(200, session_body(access_token="access-2", refresh_token="refresh-2")))
    got = c.refresh("refresh-xyz")
    assert http.calls[0][2]["params"] == {"grant_type": "refresh_token"}
    assert http.calls[0][2]["json"] == {"refresh_token": "refresh-xyz"}
    assert (got.access_token, got.refresh_token) == ("access-2", "refresh-2")


@pytest.mark.parametrize("status,body", [
    (400, {"error_code": "refresh_token_not_found"}), (400, {"error_code": "refresh_token_already_used"}),
    (400, {"error_code": "session_not_found"}), (400, {"error": "invalid_grant"}), (400, None), (401, {}), (403, {}),
])
def test_a_refused_refresh_means_signed_out(status, body):
    c, _ = client(FakeResponse(status, body))
    with pytest.raises(sc.SessionExpired):
        c.refresh("refresh-xyz")


@pytest.mark.parametrize("status,expected", [(500, sc.SupabaseError), (429, sc.RateLimited)])
def test_a_failed_refresh_that_is_not_a_refusal(status, expected):
    c, _ = client(FakeResponse(status, None))
    with pytest.raises(sc.SupabaseError) as exc:
        c.refresh("refresh-xyz")
    assert type(exc.value) is expected


def test_sign_out_uses_the_users_token_and_tolerates_an_ended_session():
    c, http = client(FakeResponse(204), FakeResponse(401, {}), FakeResponse(500, {}))
    c.sign_out("access-abc")
    method, url, kw = http.calls[0]
    assert (method, url, kw["params"]) == ("POST", f"{URL}/auth/v1/logout", {"scope": "local"})
    assert kw["headers"]["Authorization"] == "Bearer access-abc" and kw["headers"]["apikey"] == ANON
    c.sign_out("access-abc")
    with pytest.raises(sc.SupabaseError):
        c.sign_out("access-abc")


# ---------- saved analyses ----------

def test_list_is_asked_as_the_user_and_without_snapshots():
    rows = [{"id": USER_ID, "ticker": "NVDA"}, {"id": "nope", "ticker": "X"}, "junk", {"ticker": "Y"}]
    c, http = client(FakeResponse(200, rows))
    assert c.list_analyses("access-abc", 10) == [{"id": USER_ID, "ticker": "NVDA"}]
    method, url, kw = http.calls[0]
    assert (method, url) == ("GET", f"{URL}/rest/v1/analyses")
    assert kw["headers"]["Authorization"] == "Bearer access-abc" and kw["headers"]["apikey"] == ANON
    assert kw["params"] == {"select": sc.LIST_COLUMNS, "order": "saved_at.desc,id.asc", "limit": "10"}
    assert "user_id" not in sc.ROW_COLUMNS and "user_id" not in sc.LIST_COLUMNS
    # the list never asks for a snapshot, only for one number the database picks out of it
    assert sc.LIST_COLUMNS == "id,ticker,company,form,report_date,filing_date,saved_at,stage:snapshot->n->comparisons->0->stage->to"
    assert "snapshot" not in sc.LIST_COLUMNS.replace(sc.STAGE_PATH, "") and "*" not in sc.LIST_COLUMNS


def test_get_one_by_id():
    c, http = client(FakeResponse(200, [{"id": OTHER_ID, "snapshot": {}}]), FakeResponse(200, []))
    assert c.get_analysis("access-abc", OTHER_ID) == {"id": OTHER_ID, "snapshot": {}}
    assert http.calls[0][2]["params"] == {"select": sc.ROW_COLUMNS, "id": f"eq.{OTHER_ID}", "limit": "1"}
    assert c.get_analysis("access-abc", OTHER_ID) is None       # missing, or someone else's: the same answer


@pytest.mark.parametrize("bad", ["", "1", "not-a-uuid", OTHER_ID + "0", f"{OTHER_ID}&select=*", "eq.1,or(id.gt.0)",
                                 None, 7, "{" + OTHER_ID[1:-1] + "}"])
def test_get_never_sends_something_that_is_not_an_id(bad):
    c, http = client()
    assert c.get_analysis("access-abc", bad) is None and http.calls == []


def test_save_is_an_upsert_on_the_users_report():
    row = {"ticker": "NVDA", "accession": "0001045810-26-000075", "snapshot": {"s": {}}}
    c, http = client(FakeResponse(201))
    c.save_analysis("access-abc", row)
    method, url, kw = http.calls[0]
    assert (method, url, kw["json"]) == ("POST", f"{URL}/rest/v1/analyses", row)
    assert kw["params"] == {"on_conflict": "user_id,accession"}
    assert kw["headers"]["Prefer"] == "resolution=merge-duplicates,return=minimal"
    assert kw["headers"]["Authorization"] == "Bearer access-abc"
    assert "user_id" not in row                                  # the database fills in whose row it is


@pytest.mark.parametrize("status,body,expected", [
    (401, {"code": "PGRST301", "message": "JWT expired"}, sc.SessionExpired),
    (401, None, sc.SessionExpired),
    (403, {"code": "42501", "message": "new row violates row-level security policy"}, sc.SupabaseError),
    (400, {"code": "23514"}, sc.SupabaseError),
    (429, None, sc.RateLimited),
    (500, None, sc.SupabaseError),
])
def test_database_errors(status, body, expected):
    for call, args in (("list_analyses", (10,)), ("get_analysis", (OTHER_ID,)), ("save_analysis", ({},))):
        c, _ = client(FakeResponse(status, body))
        with pytest.raises(sc.SupabaseError) as exc:
            getattr(c, call)("access-abc", *args)
        assert type(exc.value) is expected


def test_a_list_that_is_not_a_list_is_an_error():
    c, _ = client(FakeResponse(200, {"id": USER_ID}))
    with pytest.raises(sc.SupabaseError):
        c.list_analyses("access-abc", 10)


def test_is_uuid():
    assert sc.is_uuid(USER_ID) and sc.is_uuid(USER_ID.upper())
    for bad in ("", USER_ID[:-1], USER_ID.replace("-", ""), "urn:uuid:" + USER_ID, None, 5, USER_ID + "\n"):
        assert not sc.is_uuid(bad)


# ---------- the key that must never be here ----------

def test_the_app_never_reads_a_key_that_bypasses_row_level_security():
    from pathlib import Path

    for path in (Path(__file__).parent.parent / "backend").glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "SERVICE_ROLE" not in source and "service_role_key" not in source.lower(), path.name
