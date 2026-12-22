"""Fail-closed parsing and validation for MySQL ``SHOW GRANTS`` output.

This module intentionally supports only the grant forms used by WorkFlowX's
dedicated migration identity. Unknown syntax is rejected instead of treated as
evidence that a privilege is safe.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Iterable


class MySQLGrantError(ValueError):
    """A grant row is malformed, ambiguous, or outside the approved policy."""


@dataclass(frozen=True)
class MySQLGrant:
    revoked: bool
    privileges: frozenset[str]
    scope_kind: str
    schema_name: str | None
    raw_scope: str


_GRANT_RE = re.compile(
    r"^(GRANT|REVOKE)\s+(.+?)\s+ON\s+(.+?)\s+(TO|FROM)\s+(.+?)\s*;?$",
    re.IGNORECASE,
)
_SAFE_SCHEMA = re.compile(r"^[A-Za-z0-9_$-]+$")
_EXPECTED_SCHEMA = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_ACCOUNT = re.compile(
    r"""^(?:\x60(?:\x60\x60|[^\x60])*\x60|'(?:''|[^'])*')@(?:\x60(?:\x60\x60|[^\x60])*\x60|'(?:''|[^'])*')$"""
)


def _decode_schema_scope(raw_scope: str, *, partial_revokes: bool) -> tuple[str, str | None]:
    scope = raw_scope.strip()
    if scope == "*.*":
        return "global", None
    if not scope.endswith(".*"):
        # This includes table-level and other object-level scopes. They are
        # deliberately not interpreted as database-wide grants.
        raise MySQLGrantError("Only global or database-level grant scopes are supported.")

    token = scope[:-2].strip()
    if token.startswith("`"):
        if len(token) < 2 or not token.endswith("`"):
            raise MySQLGrantError("The quoted database grant scope is malformed.")
        body = token[1:-1]
        decoded: list[str] = []
        index = 0
        while index < len(body):
            char = body[index]
            if char == "`":
                if index + 1 >= len(body) or body[index + 1] != "`":
                    raise MySQLGrantError("The quoted database grant scope is ambiguous.")
                decoded.append("`")
                index += 2
                continue
            if char == "\\":
                index += 1
                if index >= len(body):
                    raise MySQLGrantError("The database grant scope has a trailing escape.")
                escaped = body[index]
                if escaped not in {"_", "%", "\\"}:
                    raise MySQLGrantError("The database grant scope uses an unsupported escape.")
                if partial_revokes and escaped in {"_", "%"}:
                    # With partial_revokes enabled, wildcard characters are
                    # already literals. Escape spelling is therefore ambiguous.
                    raise MySQLGrantError("Escaped wildcard scope is ambiguous with partial revokes enabled.")
                decoded.append(escaped)
                index += 1
                continue
            if char in {"_", "%"} and not partial_revokes:
                raise MySQLGrantError("Unescaped database wildcard is not an exact schema grant.")
            if char in {'"', "'"}:
                raise MySQLGrantError("The database grant scope has ambiguous quoting.")
            decoded.append(char)
            index += 1
        name = "".join(decoded)
    else:
        if not _SAFE_SCHEMA.fullmatch(token):
            raise MySQLGrantError("The unquoted database grant scope is ambiguous.")
        if not partial_revokes and any(char in token for char in "_%"):
            raise MySQLGrantError("Unescaped database wildcard is not an exact schema grant.")
        name = token

    if not name or "." in name or "\x00" in name:
        raise MySQLGrantError("The database grant scope is invalid.")
    return "schema", name


def parse_show_grants(
    grant_lines: Iterable[str], *, partial_revokes: bool
) -> list[MySQLGrant]:
    """Parse supported MySQL 8 grant rows; any unknown row fails closed."""
    lines = list(grant_lines)
    if not lines:
        raise MySQLGrantError("SHOW GRANTS returned no rows.")

    parsed: list[MySQLGrant] = []
    for value in lines:
        line = str(value).strip()
        match = _GRANT_RE.fullmatch(line)
        if match is None:
            # Includes role-only grants, PROXY grants, grant-option syntax,
            # and unexpected server renderings. None count as safe evidence.
            raise MySQLGrantError("SHOW GRANTS contains unsupported or ambiguous syntax.")
        operation, privilege_text, raw_scope, direction, recipient = match.groups()
        if direction.upper() not in {"TO", "FROM"} or not recipient:
            raise MySQLGrantError("SHOW GRANTS contains an incomplete grant row.")
        if not _ACCOUNT.fullmatch(recipient.strip()):
            raise MySQLGrantError("SHOW GRANTS contains an ambiguous account or trailing syntax.")
        if re.search(r"\bWITH\s+GRANT\s+OPTION\b", line, re.IGNORECASE):
            raise MySQLGrantError("Grant option is not permitted for the migration identity.")
        privileges = frozenset(
            item.strip().upper() for item in privilege_text.split(",") if item.strip()
        )
        if not privileges:
            raise MySQLGrantError("SHOW GRANTS contains an empty privilege list.")
        kind, schema = _decode_schema_scope(raw_scope, partial_revokes=partial_revokes)
        parsed.append(MySQLGrant(
            revoked=operation.upper() == "REVOKE",
            privileges=privileges,
            scope_kind=kind,
            schema_name=schema,
            raw_scope=raw_scope.strip(),
        ))
    return parsed


def verify_phase6_migration_grants(
    grant_lines: Iterable[str],
    *,
    database_name: str,
    partial_revokes: bool,
    log_bin: bool,
    trust_function_creators: bool,
    required_schema_privileges: frozenset[str],
) -> None:
    """Require exact direct target schema grants and no global privileges.

    Global SUPER and SET_USER_ID are intentionally not accepted. When binary
    logging is enabled, the supported no-SUPER configuration requires
    log_bin_trust_function_creators=ON so schema-scoped TRIGGER is sufficient.
    """
    if not _EXPECTED_SCHEMA.fullmatch(database_name):
        raise MySQLGrantError("The expected target schema name is invalid.")
    grants = parse_show_grants(grant_lines, partial_revokes=partial_revokes)
    if any(grant.revoked for grant in grants):
        raise MySQLGrantError("REVOKE rows are not accepted for the migration identity.")

    if log_bin and not trust_function_creators:
        raise MySQLGrantError(
            "Binary logging is enabled and log_bin_trust_function_creators is OFF. "
            "The supported no-SUPER configuration requires log_bin_trust_function_creators=ON."
        )

    global_allowed = {"USAGE"}
    granted_schema_privileges: set[str] = set()

    for grant in grants:
        if grant.scope_kind == "global":
            if not grant.privileges.issubset(global_allowed):
                raise MySQLGrantError("The migration identity has unapproved global privileges.")
            continue
        if grant.scope_kind != "schema" or grant.schema_name != database_name:
            raise MySQLGrantError("A grant is outside the exact target schema.")
        if not grant.privileges.issubset(required_schema_privileges):
            raise MySQLGrantError("The target schema grant contains unapproved privileges.")
        granted_schema_privileges.update(grant.privileges)

    missing = required_schema_privileges - granted_schema_privileges
    if missing:
        raise MySQLGrantError(
            "The migration identity lacks direct exact-schema privileges: "
            + ", ".join(sorted(missing))
        )
