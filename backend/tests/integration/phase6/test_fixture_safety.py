"""Offline Phase 6 fixture validation tests; these never connect to MySQL."""

from __future__ import annotations

import pytest

from . import conftest as fixture_module
from ..mysql_config import MySQLURLValidationError, sanitize_mysql_test_url


TARGET = "workflowx_p6_it_20261216_012345_ab12cd34"
HOST = "localhost"
PORT = 3306


def _url(database: str = TARGET, query: str = "charset=utf8mb4") -> str:
    suffix = f"?{query}" if query else ""
    return f"mysql+pymysql://integration_user:offline-test-secret@localhost:3306/{database}{suffix}"


def test_phase6_target_requires_exact_confirmation_and_phase6_prefix():
    assert fixture_module.validate_phase6_target(TARGET, TARGET) == TARGET
    for name, confirmation in (
        (TARGET, TARGET.upper()),
        (TARGET, f"{TARGET} "),
        ("workflowx_db", "workflowx_db"),
        ("workflowx_migration_test", "workflowx_migration_test"),
        ("workflowx_p5_it_20261216_ab123456", "workflowx_p5_it_20261216_ab123456"),
        ("workflowx_p6_it_bad", "workflowx_p6_it_bad"),
    ):
        with pytest.raises(fixture_module.Phase6MySQLFixtureError):
            fixture_module.validate_phase6_target(name, confirmation)


def test_phase6_url_is_rebuilt_with_only_safe_charset_option():
    urls = sanitize_mysql_test_url(
        _url(), expected_database=TARGET, approved_host=HOST, approved_port=PORT,
        database_pattern=fixture_module.PHASE6_DATABASE_PATTERN,
        database_label="workflowx_p6_it_*",
    )
    assert urls.identity.database is None
    assert urls.selected.database == TARGET
    assert dict(urls.identity.query) == {"charset": "utf8mb4"}
    assert dict(urls.selected.query) == {"charset": "utf8mb4"}


@pytest.mark.parametrize("query", [
    "init_command=DROP%20DATABASE%20workflowx_db",
    "database=workflowx_db",
    "charset=UTF8MB4",
    "charset=utf8mb4&charset=utf8mb4",
    "charset=utf8mb4&read_default_file=x",
])
def test_phase6_url_rejects_driver_options_and_ambiguous_charset(query):
    with pytest.raises(MySQLURLValidationError):
        sanitize_mysql_test_url(
            _url(query=query), expected_database=TARGET,
            approved_host=HOST, approved_port=PORT,
            database_pattern=fixture_module.PHASE6_DATABASE_PATTERN,
            database_label="workflowx_p6_it_*",
        )


def test_identity_mismatch_stops_before_phase6_schema_validator(monkeypatch):
    class Result:
        def one(self):
            return (
                TARGET, "8.0.46", "unexpected-host", 3306,
                "123e4567-e89b-12d3-a456-426614174000",
            )

    class Connection:
        def execute(self, _statement):
            return Result()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class Engine:
        def connect(self):
            return Connection()

    monkeypatch.setattr(
        fixture_module,
        "_verify_schema_after_identity_for_test",
        lambda *_args: pytest.fail("schema validation ran before identity verification"),
        raising=False,
    )
    with pytest.raises(fixture_module.Phase6MySQLFixtureError):
        fixture_module._verify_phase6_target(
            Engine(), database_name=TARGET, hostname="approved-host", port=3306,
            server_uuid="123e4567-e89b-12d3-a456-426614174000",
        )


def _set_phase6_env(monkeypatch, *, verify_url: str | None = None):
    monkeypatch.setenv("WORKFLOWX_PHASE6_MYSQL_TEST_DATABASE", TARGET)
    monkeypatch.setenv("WORKFLOWX_PHASE6_MYSQL_TEST_CONFIRM_TARGET", TARGET)
    monkeypatch.setenv(
        "WORKFLOWX_PHASE6_MYSQL_TEST_DATABASE_URL",
        f"mysql+pymysql://test_user:test-secret@localhost:3306/{TARGET}?charset=utf8mb4",
    )
    if verify_url is None:
        monkeypatch.delenv("WORKFLOWX_PHASE6_MYSQL_TEST_VERIFY_DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("WORKFLOWX_PHASE6_MYSQL_TEST_VERIFY_DATABASE_URL", verify_url)
    monkeypatch.setenv("WORKFLOWX_APPROVED_MYSQL_TEST_HOST", HOST)
    monkeypatch.setenv("WORKFLOWX_APPROVED_MYSQL_TEST_PORT", str(PORT))
    monkeypatch.setenv("WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME", "approved-host")
    monkeypatch.setenv("WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT", str(PORT))
    monkeypatch.setenv(
        "WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID",
        "123e4567-e89b-12d3-a456-426614174000",
    )
    monkeypatch.setenv("WORKFLOWX_APPROVED_MYSQL_TEST_VERSION", "8.0.46")


def _fake_request():
    class Config:
        @staticmethod
        def getoption(name):
            return name == "--run-phase6-mysql-integration"

    class Request:
        config = Config()

    return Request()


@pytest.mark.parametrize("bad_verify_url", [
    f"mysql+pymysql://verify_user:secret@localhost:3306/workflowx_db?charset=utf8mb4",
    f"mysql+pymysql://verify_user:secret@other-host:3306/{TARGET}?charset=utf8mb4",
    f"mysql+pymysql://verify_user:secret@localhost:3306/{TARGET}?charset=utf8mb4&init_command=SELECT%201",
])
def test_verify_database_url_rejects_wrong_db_host_and_driver_options(monkeypatch, bad_verify_url):
    _set_phase6_env(monkeypatch, verify_url=bad_verify_url)
    gen = fixture_module.phase6_mysql_target.__wrapped__(_fake_request())
    with pytest.raises(fixture_module.Phase6MySQLFixtureError):
        next(gen)


@pytest.mark.parametrize("verify_fails", [False, True])
def test_verify_engine_is_disposed_and_target_uses_test_url(monkeypatch, verify_fails):
    verify_url = f"mysql+pymysql://verify_user:verify-secret@localhost:3306/{TARGET}?charset=utf8mb4"
    _set_phase6_env(monkeypatch, verify_url=verify_url)
    created_engines = []

    class FakeResult:
        @staticmethod
        def one():
            return (TARGET, "8.0.46", "approved-host", 3306, "123e4567-e89b-12d3-a456-426614174000")

    class FakeConn:
        def execute(self, _stmt):
            return FakeResult()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class FakeEngine:
        def __init__(self, url, **kwargs):
            self.url = url
            self.kwargs = kwargs
            self.disposed = False
            created_engines.append(self)

        def connect(self):
            return FakeConn()

        def dispose(self):
            self.disposed = True

    def fake_verify_target(engine, **_kwargs):
        assert engine.url.username == "verify_user"
        assert engine.kwargs["pool_size"] == 1
        assert engine.kwargs["hide_parameters"] is True
        assert engine.kwargs["echo"] is False
        if verify_fails:
            raise fixture_module.Phase6MySQLFixtureError("simulated verification failure")

    monkeypatch.setattr(fixture_module, "create_engine", FakeEngine)
    monkeypatch.setattr(fixture_module, "_verify_unselected_identity", lambda *_args, **_kw: None)
    monkeypatch.setattr(fixture_module, "_verify_phase6_target", fake_verify_target)

    gen = fixture_module.phase6_mysql_target.__wrapped__(_fake_request())
    if verify_fails:
        with pytest.raises(fixture_module.Phase6MySQLFixtureError, match="simulated verification failure"):
            next(gen)
        assert len(created_engines) == 2  # identity_engine, verify_engine
        assert all(e.disposed for e in created_engines)
    else:
        target = next(gen)
        assert len(created_engines) == 3  # identity_engine, verify_engine, test_engine
        identity_eng, verify_eng, test_eng = created_engines
        assert identity_eng.disposed is True
        assert verify_eng.disposed is True
        assert test_eng.disposed is False
        assert target.engine is test_eng
        assert target.engine.url.username == "test_user"
        with pytest.raises(StopIteration):
            next(gen)
        assert test_eng.disposed is True
