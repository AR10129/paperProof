"""Integration fixtures: a throwaway database with all migrations applied.

Set PP_TEST_ADMIN_DATABASE_URL to a Postgres superuser DSN (CI provides one;
locally `make test` points it at the compose Postgres). Tests that need it are
skipped otherwise.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"


@pytest.fixture(autouse=True)
def _every_job_is_counted(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """The worker goes on when a number cannot be counted. A test must not."""
    yield
    for when in ("setup", "call"):
        assert not [r for r in caplog.get_records(when) if r.msg == "job not counted"]  # type: ignore[arg-type]


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
    admin = os.environ.get("PP_TEST_ADMIN_DATABASE_URL")
    if not admin:
        pytest.skip("PP_TEST_ADMIN_DATABASE_URL not set")
    name = f"pp_test_{secrets.token_hex(4)}"
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    url = make_conninfo(**{**conninfo_to_dict(admin), "dbname": name})
    try:
        with psycopg.connect(url, autocommit=True) as c:
            for f in sorted(MIGRATIONS.glob("*.up.sql")):
                c.execute(f.read_text(encoding="utf-8"))  # type: ignore[call-overload]
        yield url
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def app_conn(db_url: str) -> Iterator[psycopg.Connection]:
    """A connection acting as the application role (subject to RLS)."""
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("SET ROLE pp_app")
        yield c


@pytest.fixture
def admin_conn(db_url: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(db_url, autocommit=True) as c:
        yield c
