"""Tenants are kept apart by the database, whatever a query forgets. Read from the catalogue, so a
table or function added later without protection fails here."""

from __future__ import annotations

import psycopg
import pytest

pytestmark = pytest.mark.integration

# Tables without a tenant.
GLOBAL = {"schema_migrations"}
# Functions that see every tenant's rows.
KNOWN = [
    "auth_api_key",
    "auth_session",
    "auth_users_by_email",
    "claim_job",
    "claim_webhook_deliveries",
    "expire_documents",
    "purge_document",
    "reap_expired_jobs",
    "service_stats",
]
RULE = "(tenant_id = current_setting('app.tenant_id'::text, true))"


def test_every_table_is_protected(admin_conn) -> None:
    rows = admin_conn.execute(
        """SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                  ARRAY(SELECT pg_get_expr(polqual, polrelid) FROM pg_policy WHERE polrelid = c.oid),
                  ARRAY(SELECT pg_get_expr(polwithcheck, polrelid) FROM pg_policy WHERE polrelid = c.oid)
           FROM pg_class c WHERE c.relkind IN ('r', 'p') AND c.relnamespace = 'public'::regnamespace"""
    ).fetchall()
    assert len(rows) > 15
    for table, on, forced, using, check in rows:
        if table in GLOBAL:
            continue
        rule = RULE.replace("tenant_id =", "id =") if table == "tenants" else RULE
        # One policy: several would be joined with OR.
        assert (on, forced, using) == (True, True, [rule]), table
        assert check in ([rule], [None]), table  # NULL: the same rule applies to new rows


def test_the_application_roles_cannot_step_around_it(admin_conn) -> None:
    roles = ("pp_app", "pp_api", "pp_worker")
    for role, superuser, bypass, owned in admin_conn.execute(
        """SELECT rolname, rolsuper, rolbypassrls,
                  (SELECT count(*) FROM pg_class c WHERE c.relowner = r.oid AND c.relkind = 'r')
           FROM pg_roles r WHERE rolname = ANY(%s)""",
        (list(roles),),
    ):
        assert (superuser, bypass, owned) == (False, False, 0), role


def test_privileged_functions(admin_conn) -> None:
    """They run as the owner: a fixed search path, and nobody may call them unless granted."""
    rows = admin_conn.execute(
        """SELECT p.proname, coalesce(p.proconfig::text, ''),
                  has_function_privilege('public', p.oid, 'EXECUTE')
           FROM pg_proc p WHERE p.prosecdef AND p.pronamespace = 'public'::regnamespace"""
    ).fetchall()
    assert sorted(r[0] for r in rows) == KNOWN
    for name, config, anyone in rows:
        assert "search_path" in config, name
        assert not anyone, name


def test_rows_of_another_tenant(admin_conn, app_conn) -> None:
    for t in ("ten_sep_a", "ten_sep_b"):
        admin_conn.execute("INSERT INTO tenants (id, name) VALUES (%s, 't')", (t,))
        admin_conn.execute("INSERT INTO tenant_settings (tenant_id) VALUES (%s)", (t,))
    assert app_conn.execute("SELECT count(*) FROM tenant_settings").fetchone() == (0,)  # no tenant set
    app_conn.execute("SELECT set_config('app.tenant_id', 'ten_sep_a', false)")
    assert app_conn.execute("SELECT tenant_id FROM tenant_settings").fetchall() == [("ten_sep_a",)]
    changed = app_conn.execute("UPDATE tenant_settings SET retention_days = 1 WHERE tenant_id = 'ten_sep_b'")
    assert changed.rowcount == 0
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute(
            """INSERT INTO audit_log (tenant_id, actor_type, actor_id, action, target_type, target_id)
               VALUES ('ten_sep_b', 'system', 'x', 'x', 'x', 'x')"""
        )
