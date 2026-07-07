"""
Tests for explicit SQLite DB initialisation.

Verifies that:

DB01  Importing app.models.database does NOT call Base.metadata.create_all.
DB02  init_sqlite_db() creates all required tables on the engine.
DB03  init_sqlite_db() is idempotent — calling it twice does not raise.
DB04  get_sqlite_session() returns a usable session after init_sqlite_db().
DB05  The module-level _sqlite_engine exists and targets zinc_local.db.
DB06  init_sqlite_db() is the only path that calls create_all on the engine.
DB07  FastAPI lifespan wires init_sqlite_db at startup (integration smoke).
"""

from __future__ import annotations

import importlib
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, inspect as sa_inspect, text
from sqlalchemy.orm import sessionmaker


# ---------------------------------------------------------------------------
# DB01 — import does not call create_all
# ---------------------------------------------------------------------------

class TestNoCreateAllOnImport:
    def test_reload_does_not_call_create_all(self, monkeypatch):
        """
        Re-executing all module-level code via importlib.reload must NOT
        call Base.metadata.create_all.

        Strategy: patch create_all to count invocations, reload the module,
        assert the count is still zero.
        """
        import app.models.database as db_mod
        from app.models.database import Base

        call_log: list[str] = []
        original_create_all = Base.metadata.create_all

        def spy_create_all(bind=None, **kwargs):
            call_log.append("create_all called")
            return original_create_all(bind=bind, **kwargs)

        # Patch BEFORE reload so the module-level code sees the spy.
        monkeypatch.setattr(Base.metadata, "create_all", spy_create_all)

        importlib.reload(db_mod)

        assert call_log == [], (
            "Base.metadata.create_all must NOT be called during module import; "
            f"it was called {len(call_log)} time(s)."
        )

    def test_module_exposes_init_sqlite_db(self):
        """init_sqlite_db must be an explicit callable on the module."""
        import app.models.database as db_mod
        assert callable(getattr(db_mod, "init_sqlite_db", None)), (
            "app.models.database must expose a callable init_sqlite_db()"
        )


# ---------------------------------------------------------------------------
# DB02 — init_sqlite_db() creates all required tables
# ---------------------------------------------------------------------------

class TestInitSqliteDb:
    _REQUIRED_TABLES = {
        "transactions",
        "reconciliation_runs",
        "escalations",
        "reconciliation_exceptions",
        "approval_actions",
        "audit_events",
    }

    def test_creates_all_required_tables(self, monkeypatch, tmp_path):
        """init_sqlite_db() must create every ORM-mapped table."""
        import app.models.database as db_mod

        test_engine = create_engine(
            f"sqlite:///{tmp_path / 'init_test.db'}",
            connect_args={"check_same_thread": False},
        )
        monkeypatch.setattr(db_mod, "_sqlite_engine", test_engine)

        # Before init: no tables on a fresh engine
        assert sa_inspect(test_engine).get_table_names() == [], (
            "A fresh engine must have no tables before init_sqlite_db()"
        )

        db_mod.init_sqlite_db()

        created = set(sa_inspect(test_engine).get_table_names())
        missing = self._REQUIRED_TABLES - created
        assert not missing, f"Tables missing after init_sqlite_db(): {missing}"

    # DB03 — idempotency
    def test_idempotent_double_call(self, monkeypatch, tmp_path):
        """Calling init_sqlite_db() twice must not raise."""
        import app.models.database as db_mod

        test_engine = create_engine(
            f"sqlite:///{tmp_path / 'idempotent_test.db'}",
            connect_args={"check_same_thread": False},
        )
        monkeypatch.setattr(db_mod, "_sqlite_engine", test_engine)

        db_mod.init_sqlite_db()
        db_mod.init_sqlite_db()  # must not raise

        created = set(sa_inspect(test_engine).get_table_names())
        assert self._REQUIRED_TABLES.issubset(created)


# ---------------------------------------------------------------------------
# DB04 — get_sqlite_session() returns a usable session after init
# ---------------------------------------------------------------------------

class TestGetSqliteSession:
    def test_returns_working_session_after_init(self, monkeypatch, tmp_path):
        """get_sqlite_session() must return a session that can execute queries."""
        import app.models.database as db_mod

        test_engine = create_engine(
            f"sqlite:///{tmp_path / 'session_test.db'}",
            connect_args={"check_same_thread": False},
        )
        monkeypatch.setattr(db_mod, "_sqlite_engine", test_engine)
        monkeypatch.setattr(db_mod, "_SqliteSessionFactory", sessionmaker(bind=test_engine))

        db_mod.init_sqlite_db()

        session = db_mod.get_sqlite_session()
        try:
            result = session.execute(text("SELECT 1")).scalar()
            assert result == 1
        finally:
            session.close()

    def test_session_can_query_created_tables(self, monkeypatch, tmp_path):
        """After init, querying an ORM table must not raise 'no such table'."""
        import app.models.database as db_mod
        from app.models.database import ReconciliationExceptionRecord

        test_engine = create_engine(
            f"sqlite:///{tmp_path / 'query_test.db'}",
            connect_args={"check_same_thread": False},
        )
        monkeypatch.setattr(db_mod, "_sqlite_engine", test_engine)
        monkeypatch.setattr(db_mod, "_SqliteSessionFactory", sessionmaker(bind=test_engine))

        db_mod.init_sqlite_db()

        session = db_mod.get_sqlite_session()
        try:
            count = session.query(ReconciliationExceptionRecord).count()
            assert count == 0
        finally:
            session.close()


# ---------------------------------------------------------------------------
# DB05 — module-level engine targets zinc_local.db
# ---------------------------------------------------------------------------

class TestEngineConfiguration:
    def test_sqlite_engine_url(self):
        """The module-level engine must target zinc_local.db."""
        import app.models.database as db_mod
        url_str = str(db_mod._sqlite_engine.url)
        assert "zinc_local.db" in url_str, (
            f"Expected engine URL to contain 'zinc_local.db', got: {url_str}"
        )

    def test_sqlite_engine_exists_at_module_level(self):
        """_sqlite_engine must be defined at module level (pre-created, lazy)."""
        import app.models.database as db_mod
        from sqlalchemy.engine import Engine
        assert isinstance(db_mod._sqlite_engine, Engine)


# ---------------------------------------------------------------------------
# DB06 — create_all called only by init_sqlite_db, not elsewhere in module
# ---------------------------------------------------------------------------

class TestCreateAllCallSite:
    def test_init_sqlite_db_calls_create_all(self, monkeypatch, tmp_path):
        """init_sqlite_db() must call Base.metadata.create_all exactly once."""
        import app.models.database as db_mod
        from app.models.database import Base

        test_engine = create_engine(
            f"sqlite:///{tmp_path / 'callsite_test.db'}",
            connect_args={"check_same_thread": False},
        )
        monkeypatch.setattr(db_mod, "_sqlite_engine", test_engine)

        call_count = [0]
        original = Base.metadata.create_all

        def spy(bind=None, **kwargs):
            call_count[0] += 1
            return original(bind=bind, **kwargs)

        monkeypatch.setattr(Base.metadata, "create_all", spy)

        db_mod.init_sqlite_db()

        assert call_count[0] == 1, (
            f"Expected create_all to be called once by init_sqlite_db(); "
            f"called {call_count[0]} time(s)."
        )


# ---------------------------------------------------------------------------
# DB07 — FastAPI lifespan wires init_sqlite_db at startup
# ---------------------------------------------------------------------------

class TestLifespanStartupWiring:
    def test_lifespan_calls_init_sqlite_db(self, monkeypatch, tmp_path):
        """
        Starting the FastAPI app must call init_sqlite_db() exactly once
        via the lifespan hook.

        Uses TestClient which exercises the full lifespan (startup + shutdown).
        The engine is redirected to a tmp file so no zinc_local.db is touched.
        """
        import app.models.database as db_mod
        from fastapi.testclient import TestClient

        test_engine = create_engine(
            f"sqlite:///{tmp_path / 'lifespan_test.db'}",
            connect_args={"check_same_thread": False},
        )
        monkeypatch.setattr(db_mod, "_sqlite_engine", test_engine)
        monkeypatch.setattr(db_mod, "_SqliteSessionFactory", sessionmaker(bind=test_engine))

        # Before starting the app: no tables
        assert sa_inspect(test_engine).get_table_names() == []

        from app.main import app as fastapi_app
        with TestClient(fastapi_app):
            # Inside the lifespan: tables must now exist
            created = set(sa_inspect(test_engine).get_table_names())
            assert "audit_events" in created, (
                "lifespan hook must have called init_sqlite_db() at startup"
            )

    def test_existing_routes_still_work_after_startup(self, monkeypatch, tmp_path):
        """Health endpoint must respond 200 when the app starts cleanly."""
        import app.models.database as db_mod
        from fastapi.testclient import TestClient

        test_engine = create_engine(
            f"sqlite:///{tmp_path / 'routes_test.db'}",
            connect_args={"check_same_thread": False},
        )
        monkeypatch.setattr(db_mod, "_sqlite_engine", test_engine)
        monkeypatch.setattr(db_mod, "_SqliteSessionFactory", sessionmaker(bind=test_engine))

        from app.main import app as fastapi_app
        with TestClient(fastapi_app) as client:
            resp = client.get("/health")
        assert resp.status_code == 200
