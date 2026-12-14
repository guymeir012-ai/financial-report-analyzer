"""The database migration, read as text: the rules that keep one user's rows from another are all there.

The real behaviour is checked against the real project by the `live` tests in test_live.py.
"""
import re
from pathlib import Path

MIGRATIONS = Path(__file__).parent.parent / "supabase" / "migrations"


def sql() -> str:
    files = sorted(MIGRATIONS.glob("*.sql"))
    assert files, "no migration files"
    assert all(re.fullmatch(r"\d{14}_[a-z0-9_]+\.sql", f.name) for f in files)
    text = "\n".join(f.read_text(encoding="utf-8") for f in files)
    return re.sub(r"--[^\n]*", "", text).lower()


def test_row_level_security_is_on_for_the_table():
    assert "alter table public.analyses enable row level security;" in sql()
    assert "disable row level security" not in sql()


def test_every_policy_is_for_signed_in_users_and_checks_the_owner():
    policies = re.findall(r"create policy (\w+) on public\.analyses(.*?);", sql(), re.S)
    assert sorted(name for name, _ in policies) == [
        "analyses_delete_own", "analyses_insert_own", "analyses_select_own", "analyses_update_own"]
    for name, body in policies:
        assert "to authenticated" in body and "anon" not in body and "public" not in body, name
        assert "(select auth.uid()) = user_id" in body, name
        assert "true" not in body, name
    by_name = dict(policies)
    assert "with check" in by_name["analyses_insert_own"] and "with check" in by_name["analyses_update_own"]
    assert "using" in by_name["analyses_update_own"] and "using" in by_name["analyses_select_own"]


def test_visitors_get_no_access_at_all():
    text = sql()
    assert "revoke all on table public.analyses from public, anon, authenticated;" in text
    grants = re.findall(r"grant (.*?) to (.*?);", text, re.S)
    assert grants == [("select, insert, update, delete on table public.analyses", "authenticated")]
    assert "security definer" not in text and "bypassrls" not in text and "service_role" not in text


def test_the_projects_helper_function_is_closed_to_api_callers():
    assert "revoke execute on function public.rls_auto_enable() from public, anon, authenticated" in sql()


def test_the_database_decides_the_owner_and_the_limits():
    text = sql()
    assert "user_id uuid not null default auth.uid() references auth.users (id) on delete cascade" in text
    assert "unique (user_id, accession)" in text
    assert "octet_length(snapshot::text) <= 300000" in text
    assert "new.user_id := old.user_id;" in text and "new.saved_at := now();" in text
    assert text.count("set search_path = ''") == 2
    assert "offset 50" in text


def test_the_app_and_the_table_agree_on_the_limits():
    from backend import accounts

    text = sql()
    assert accounts.MAX_SNAPSHOT_BYTES < 300000
    assert f"char_length(company) between 1 and {accounts.MAX_COMPANY}" in text
    assert "form in ('10-q', '10-k')" in text and "'^[a-z0-9.-]{1,10}$'" in text
    assert accounts.RECENT_LIMIT <= 50
