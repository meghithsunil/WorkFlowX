"""Strict parsing for the dedicated disposable-MySQL test URL."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit
from typing import Pattern

from sqlalchemy.engine import URL, make_url


class MySQLURLValidationError(ValueError):
    """Safe URL configuration error without the URL or credential values."""


PHASE5_DATABASE_PATTERN = re.compile(r"workflowx_p5_it_[a-z0-9_]{8,48}")
PHASE6_DATABASE_PATTERN = re.compile(r"workflowx_p6_it_[a-z0-9_]{8,48}")


@dataclass(frozen=True)
class SanitizedMySQLURLs:
    identity: URL
    selected: URL


def _normalized_host(value: str) -> str:
    normalized = value.strip().casefold().rstrip(".")
    if not normalized or not re.fullmatch(r"[a-z0-9_.:-]+", normalized):
        raise MySQLURLValidationError("MySQL host identity is missing or invalid.")
    return normalized


def validate_database_confirmation(
    expected: str,
    confirmation: str,
    *,
    database_pattern: Pattern[str] = PHASE5_DATABASE_PATTERN,
    label: str = "workflowx_p5_it_*",
) -> str:
    """Enforce the exact, case-sensitive confirmation for a lowercase DB name."""
    if not database_pattern.fullmatch(expected):
        raise MySQLURLValidationError(f"Only a uniquely named {label} database is allowed.")
    if confirmation != expected:
        raise MySQLURLValidationError("Write confirmation must exactly match the test database name.")
    return expected


def sanitize_mysql_test_url(
    raw_url: str,
    *,
    expected_database: str,
    approved_host: str,
    approved_port: int,
    database_pattern: Pattern[str] = PHASE5_DATABASE_PATTERN,
    database_label: str = "workflowx_p5_it_*",
) -> SanitizedMySQLURLs:
    """Parse only a plain PyMySQL URL and rebuild it with safe, fixed options.

    The original URL is never returned or included in raised errors. In
    particular, query parameters cannot pass arbitrary PyMySQL connect options
    such as ``init_command``, ``database`` or ``read_default_file``.
    """
    try:
        split = urlsplit(raw_url)
        if split.fragment:
            raise MySQLURLValidationError("MySQL test URL fragments are not allowed.")
        query_pairs = parse_qsl(
            split.query,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=8,
        )
    except MySQLURLValidationError:
        raise
    except Exception:
        raise MySQLURLValidationError("Dedicated MySQL test URL is invalid.") from None

    keys = [key for key, _value in query_pairs]
    if len(keys) != len(set(keys)):
        raise MySQLURLValidationError("Duplicate MySQL URL parameters are not allowed.")
    if any(key != "charset" for key in keys):
        raise MySQLURLValidationError("Only the MySQL URL charset parameter is allowed.")
    if query_pairs and query_pairs[0][1] != "utf8mb4":
        raise MySQLURLValidationError("MySQL test URL charset must be exactly utf8mb4.")

    try:
        parsed = make_url(raw_url)
        parsed_port = parsed.port if parsed.port is not None else 3306
        parsed_host = _normalized_host(parsed.host or "")
    except MySQLURLValidationError:
        raise
    except Exception:
        raise MySQLURLValidationError("Dedicated MySQL test URL is invalid.") from None

    if parsed.drivername != "mysql+pymysql":
        raise MySQLURLValidationError("Dedicated URL must use mysql+pymysql.")
    if not database_pattern.fullmatch(expected_database):
        raise MySQLURLValidationError(f"Only a uniquely named {database_label} database is allowed.")
    if parsed.database != expected_database:
        raise MySQLURLValidationError("Dedicated URL must target the confirmed test database.")
    if not parsed.username or not parsed.password or not parsed.host:
        raise MySQLURLValidationError("Dedicated MySQL test URL is incomplete.")
    if parsed_host != _normalized_host(approved_host) or parsed_port != approved_port:
        raise MySQLURLValidationError("Test URL endpoint does not match the approved MySQL endpoint.")

    # Rebuild both URLs from individually checked fields. This discards any
    # driver-specific query options and makes the identity URL database-free.
    safe_common = {
        "drivername": "mysql+pymysql",
        "username": parsed.username,
        "password": parsed.password,
        "host": _normalized_host(approved_host),
        "port": approved_port,
        "query": {"charset": "utf8mb4"},
    }
    return SanitizedMySQLURLs(
        identity=URL.create(**safe_common, database=None),
        selected=URL.create(**safe_common, database=expected_database),
    )
