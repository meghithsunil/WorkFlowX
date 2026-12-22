# Provisioning the Phase 5 MySQL integration schema

This procedure provisions a **new** one-use MySQL schema for the opt-in Phase 5
integration fixture. It is separate from
`run_phase5_clean_mysql_verification.py`: it creates a `workflowx_p5_it_*`
schema and does not add Owner verification fixtures. The integration fixture
requires an otherwise pristine schema, allowing only the permission rows seeded
by the Phase 5 migration.

Provisioning is a DBA-authorized operation. Do not use `workflowx_db`,
`workflowx_migration_test`, another development/production database, or a
retained/partially provisioned target. The script does not read `backend/.env`
or `DATABASE_URL`.

## Procedure

1. The DBA identifies the intended isolated MySQL test server and freshly
   obtains its connection endpoint host/port, reported `@@hostname`, `@@port`,
   `@@server_uuid`, and exact `VERSION()` (`8.0.46`). Review these values before
   putting them in the current process environment. Do not copy historical
   identity values without rechecking the server.
2. Run the script with the Python 3.12 environment. It generates and displays a
   unique lowercase `workflowx_p5_it_<timestamp>_<random>` schema name. The
   operator must type that exact name to confirm creation. It rejects protected
   names and names outside the strict identifier pattern.
3. Enter the approved endpoint and DBA username when prompted. The password is
   read with hidden input. The script constructs an in-memory `mysql+pymysql`
   URL with no selected schema and only `charset=utf8mb4`; it does not print or
   persist the URL or credentials.
4. Before `CREATE DATABASE`, it confirms that no schema is selected, checks the
   live hostname, port, server UUID and exact MySQL version against the
   approved identity, and confirms the generated schema does not already exist.
   Missing/mismatched identity or a collision stops provisioning.
5. It creates the schema as `utf8mb4`, selects it, and invokes Alembic through
   revision `f5a91c7d32e4` using the same explicitly supplied SQLAlchemy
   connection. It does not use the application engine fallback.
6. It verifies the complete Phase 4/5 table set, final revision, Phase 5
   constraints, indexes, foreign keys, InnoDB/utf8mb4, both published-template
   triggers, and that the `permissions` table contains exactly the codes
   declared by `REQUEST_PERMISSION_CODES` in the target migration. The expected
   seed set is read from the migration; the script does not hardcode its count.
   It inserts no Owner or other application/test fixtures.
7. Record the generated schema name and result. The database is retained for
   later integration testing. Provisioning failures after creation also retain
   it for DBA inspection.

## Environment and invocation

The script requires these non-secret values in its process environment:

| Variable | DBA-reviewed value |
| --- | --- |
| `WORKFLOWX_APPROVED_MYSQL_TEST_HOST` | Endpoint host the operator will enter |
| `WORKFLOWX_APPROVED_MYSQL_TEST_PORT` | Endpoint port the operator will enter |
| `WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME` | Freshly observed MySQL `@@hostname` |
| `WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT` | Freshly observed MySQL `@@port` |
| `WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID` | Freshly observed MySQL `@@server_uuid` |
| `WORKFLOWX_APPROVED_MYSQL_TEST_VERSION` | Must be exactly `8.0.46` |

Do not set a connection URL or place credentials in environment values,
arguments, source files, shell transcripts, or chat. The script prompts for the
username and uses a hidden password prompt.

From the repository root, after a separate approval and fresh identity review:

```powershell
$env:WORKFLOWX_APPROVED_MYSQL_TEST_HOST = '<approved endpoint host>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_PORT = '<approved endpoint port>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME = '<verified server hostname>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT = '<verified server port>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID = '<verified server UUID>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_VERSION = '8.0.46'
.\backend\venv312\Scripts\python.exe .\backend\scripts\provision_phase5_integration_mysql.py
```

The placeholders must be replaced with values verified by the DBA. Do not run
this command against a server whose identity has not just been reviewed.

## Privileges

### Provisioning/migration identity

The DBA-controlled migration identity needs:

- Global `CREATE` sufficient to create the new schema.
- On the new schema, privileges sufficient for the full migration chain:
  `CREATE`, `ALTER`, `INDEX`, `REFERENCES`, `SELECT`, `INSERT`, and `UPDATE`.
- `TRIGGER` on the target schema for Phase 5 trigger creation.
- Ability to run `SHOW GRANTS` and read `DATABASE()`, `@@GLOBAL.log_bin`, and
  `@@GLOBAL.log_bin_trust_function_creators`, as required by migration
  preflight.
- If binary logging is enabled and `log_bin_trust_function_creators` is off,
  the current migration preflight requires global `SUPER` for trigger creation.
  This must remain with the DBA-controlled migration identity. Do not grant it
  to `workflowx_app` and do not change global server settings.

The upgrade chain does not require `DROP`; the script never downgrades. The
migration recovery guide describes the revision-specific grants and trigger
preflight in more detail.

### Restricted integration-test identity

After successful provisioning, create/configure a separate MySQL account using
the DBA's approved secure credential process, scoped to the one generated
schema. The fixture and current integration tests perform reads, inserts and
updates; source inspection found no SQL row-delete operation in the integration
fixture or request test services. The least-privilege schema grant is therefore
`SELECT`, `INSERT`, and `UPDATE`. It needs no `CREATE`, `ALTER`, `INDEX`,
`REFERENCES`, `TRIGGER`, `DROP`, or migration privilege. Do not give this account
global privileges. The DBA must retain the account credential in an approved
secret manager; inject the URL to the test process only through the approved
protected mechanism documented in
[`phase5-mysql-clamav-integration.md`](phase5-mysql-clamav-integration.md).

The test fixture requires an exact database-name confirmation and independently
verifies identity, revision, table set, storage engine/charset, and pristine
records before its first write. Its checks permit only the exact migration
permission seed codes. It never creates, migrates, resets, truncates, drops, or
cleans up a database.

## Failure and recovery

MySQL DDL can commit before an Alembic revision completes. If failure occurs
after `CREATE DATABASE` was attempted, the script reports the generated target
and leaves it untouched. It performs no automatic drop, truncation, reset,
downgrade, retry, or cleanup. Inspect the target manually with a DBA; do not
assume `alembic_version` alone proves a failed schema is clean. For another
attempt, obtain approval and use a newly generated name. Never reuse a target
that contains partial objects or prior test records.

The integration test suite retains its uniquely tagged records and append-only
audit events. Treat each provisioned schema as one-use and retain it for review
according to the DBA's test-data retention policy.

## Verification boundary

Offline tests can verify naming, confirmation, identity comparison, connection
URL construction, supplied Alembic connection wiring, and failure retention
logic. They do not verify connectivity, current grants, binary-log settings,
MySQL migration behavior, or the live resulting schema. Those require a
separately approved real MySQL provisioning run.
