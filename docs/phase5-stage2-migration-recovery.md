# Phase 5 Stage 2 migration recovery and MySQL requirements

## Revision

- Revision: `f5a91c7d32e4`
- Parent: `c4e2bfa61d83`
- Target: MySQL 8.0+

The migration creates seven request-management tables, seeds nine request permissions, adds those permissions to system Owner roles, and creates two database triggers that make published template versions immutable.

## Preflight behavior

Before creating tables, seeding permissions, or changing Owner grants, the migration checks:

1. The dialect is MySQL or SQLite (SQLite is supported for isolated migration tests only).
2. MySQL has a selected database and exposes `log_bin` and `log_bin_trust_function_creators`.
3. The current MySQL identity has `TRIGGER` on the target schema.
4. If binary logging is enabled and `log_bin_trust_function_creators=0`, the identity also has global `SUPER`.

The preflight inspects the current session's `SHOW GRANTS` output and fails closed when it cannot establish the required privileges. Grant the required privileges directly to the dedicated migration identity (or through mandatory grants visible in that output); do not rely on an inactive role. Failure occurs before migration DDL or permission writes. It does not change server settings or grant privileges. Both `BEFORE UPDATE` and `BEFORE DELETE` triggers remain part of the migration.

## Required migration privileges

For this revision, the migration identity needs schema-scoped privileges sufficient to create the tables, constraints, indexes, seed the permission catalog, and update Owner role grants. The least privilege set for this revision is:

- `CREATE` and `REFERENCES` on the target schema for tables and foreign keys.
- `INDEX` on the target schema for indexes.
- `SELECT`, `INSERT`, and `UPDATE` on the target schema for the permission, role-grant, and Alembic version operations.
- `TRIGGER` on the target schema for creating and dropping the triggers.
- `DROP` on the target schema only if a later approved downgrade needs to remove these tables.

On a server where `log_bin=1` and `log_bin_trust_function_creators=0`, MySQL additionally requires global `SUPER` when creating triggers. That privilege is global and broader than the application needs. Do not grant it to the application identity. Use a DBA-controlled migration identity/session for the migration. The trigger creator must retain `TRIGGER` on the table because MySQL checks that privilege when a trigger fires and when it is dropped.

The alternative of setting `log_bin_trust_function_creators=1` relaxes a server-wide binary-logging safeguard. WorkFlowX does not set or recommend that value as a migration workaround.

## Fresh disposable verification procedure

Do not reuse the partially upgraded `workflowx_migration_test` database. For a clean end-to-end test, use a DBA-approved MySQL test server on which the harness can create a new, separately named disposable database with `utf8mb4`. Then:

1. Supply and review the non-secret approved test-server identity configuration listed below. These values are process environment configuration, not DBA credentials; the harness does not load them from `.env` and does not provide defaults.
2. Run `backend/scripts/run_phase5_clean_mysql_verification.py`. It prompts for the DBA connection endpoint and hidden password, verifies the endpoint and server identity with no database selected, and stops on any missing or mismatched identity before `CREATE DATABASE`.
3. The harness creates only its generated, separately named database with `utf8mb4`, then runs the existing Alembic chain through `c4e2bfa61d83` to establish the Phase 4 baseline.
4. It verifies the parent revision/schema, inserts uniquely tagged disposable Owner fixtures, runs the Phase 5 preflight, and applies `f5a91c7d32e4` on the same supplied connection.
5. It verifies all seven request tables, constraints, indexes, both triggers, Owner permission grants, table engines/charset, and final Alembic revision. Trigger and downgrade-guard probes use rollback-only transactions; the harness never runs a downgrade.
6. The harness retains the disposable database for review, including on failure. Record its generated name and test results; do not rerun against a retained database.

The harness requires these reviewed process environment variables, separate from the hidden DBA credentials:

- `WORKFLOWX_APPROVED_MYSQL_TEST_HOST`: host the DBA will enter for the connection.
- `WORKFLOWX_APPROVED_MYSQL_TEST_PORT`: host-side connection port.
- `WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME`: expected `@@hostname` reported by MySQL.
- `WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT`: expected `@@port` reported by MySQL (may differ from the host-side port).
- `WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID`: expected `@@server_uuid`.
- `WORKFLOWX_APPROVED_MYSQL_TEST_VERSION`: must be exactly `8.0.46`.

The harness rejects incomplete identity configuration. It compares the requested host/port before connecting, then verifies `DATABASE()` is unset and compares `VERSION()`, `@@hostname`, `@@port`, and `@@server_uuid` before creating any database. Do not invent or copy these identity values from another server; obtain and review them for the intended disposable MySQL instance.

Credentials must be supplied through an approved secret-management mechanism or secure interactive environment setup; do not put real credentials in this document, shell history, source control, or command output. No migration or database operation is run by this recovery-preparation change.

## Partial-upgrade recovery

MySQL DDL may commit before an Alembic revision finishes. If a migration stops after creating tables or seeding data, Alembic may still record the parent revision. The migration is not restartable against that partial schema: rerunning can fail on already-existing tables, and `alembic_version` alone is not proof that the schema is clean.

For the current partial disposable database:

- Keep it unchanged for inspection; do not rerun, downgrade, or manually stamp the revision.
- Do not use it as the clean migration-verification target.
- Use a separately named disposable database initialized at the parent revision for a clean test.
- Any later reconciliation or cleanup of the partial database requires a separate reviewed recovery plan based on exact schema and fixture inspection.

The preflight prevents recurrence of the known trigger-privilege failure before DDL. It cannot make MySQL DDL transactional; other failures after DDL begins still require the partial-upgrade procedure above.
