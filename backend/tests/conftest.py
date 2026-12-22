"""Opt-in gates for destructive-looking integration suites (which never do DDL)."""

from __future__ import annotations

import os
import secrets

# Test processes must not implicitly consume developer credentials/configuration
# from backend/.env. Integration suites use only their dedicated explicit envs.
os.environ["WORKFLOWX_DISABLE_DOTENV"] = "1"

# Application tests sign JWTs, but must never inherit a developer or production
# signing key. Use a fresh, process-local test key before collection imports app.
os.environ["JWT_SECRET_KEY"] = secrets.token_urlsafe(48)

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("workflowx integration")
    group.addoption(
        "--run-mysql-integration",
        action="store_true",
        default=False,
        help="run tests marked mysql_integration against the explicitly configured disposable schema",
    )
    group.addoption(
        "--run-phase6-mysql-integration",
        action="store_true",
        default=False,
        help="run Phase 6 workflow concurrency tests against a pre-provisioned isolated MySQL schema",
    )
    group.addoption(
        "--run-clamav-integration",
        action="store_true",
        default=False,
        help="run MySQL-backed attachment lifecycle tests against the disposable schema and clamd",
    )
    group.addoption(
        "--run-clamav-scanner",
        action="store_true",
        default=False,
        help="run scanner-only tests against the explicitly configured clamd service (no MySQL required)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    mysql_enabled = config.getoption("--run-mysql-integration")
    phase6_mysql_enabled = config.getoption("--run-phase6-mysql-integration")
    clamav_enabled = config.getoption("--run-clamav-integration")
    scanner_enabled = config.getoption("--run-clamav-scanner")
    for item in items:
        if item.get_closest_marker("mysql_integration") and not mysql_enabled:
            item.add_marker(pytest.mark.skip(reason="requires --run-mysql-integration"))
        if item.get_closest_marker("phase6_mysql_integration") and not phase6_mysql_enabled:
            item.add_marker(pytest.mark.skip(reason="requires --run-phase6-mysql-integration"))
        if item.get_closest_marker("clamav_integration") and not clamav_enabled:
            item.add_marker(pytest.mark.skip(reason="requires --run-clamav-integration"))
        if item.get_closest_marker("clamav_scanner") and not scanner_enabled:
            item.add_marker(pytest.mark.skip(reason="requires --run-clamav-scanner"))
