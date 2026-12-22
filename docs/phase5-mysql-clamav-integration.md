# Phase 5 MySQL and ClamAV integration verification

This suite is opt-in and uses an already provisioned, one-use disposable MySQL
schema. It does not create or drop databases, create tables, run Alembic, reset
data, or clean up records. It never reads `backend/.env` and never uses the
application `DATABASE_URL`. Test records, including append-only audit events,
are retained. Provision a fresh uniquely named test database for each run.

## Provisioning and approval

For the dedicated fresh-database procedure, see
[`phase5-integration-mysql-provisioning.md`](phase5-integration-mysql-provisioning.md).
That provisioner targets a new `workflowx_p5_it_*` schema and intentionally
creates no Owner fixtures or other application rows.

Before running the MySQL concurrency or database-backed attachment suites, a
DBA/operator must separately approve and provision a disposable database whose schema is already at Alembic revision
`f5a91c7d32e4`. The test identity needs only the DML privileges required by the
fixtures and services (SELECT, INSERT, UPDATE); it does not need CREATE, DROP,
ALTER, TRIGGER or migration privileges. Do not use `workflowx_db`,
`workflowx_migration_test`, the Phase 5 migration harness target, or any shared
development/production schema.

The database name must be a unique value matching
`workflowx_p5_it_<8-to-48-lowercase-letters-digits-or-underscores>`. The suite
rejects protected database names and requires a case-sensitive exact-string
write-confirmation match; the confirmation is not trimmed or case-folded.
The test suite itself never provisions that database. Database creation or
migration requires separate approval and must happen outside these tests.

## Required MySQL environment

These values are required only by the MySQL concurrency and database-backed
attachment lifecycle suites. Scanner-only tests do not consume them.

Provide these values to the test process using an approved secret manager or
protected environment injection. Do not put the connection URL in a command
argument, source file, `.env`, shell transcript or chat. The URL is never printed
or logged.

| Variable | Requirement |
| --- | --- |
| `WORKFLOWX_MYSQL_TEST_DATABASE_URL` | Secret SQLAlchemy URL using `mysql+pymysql`, pointing directly at the disposable schema, with `charset=utf8mb4`. |
| `WORKFLOWX_MYSQL_TEST_EXPECTED_DATABASE` | Exact database name from the DBA approval. |
| `WORKFLOWX_MYSQL_TEST_CONFIRM_WRITES` | Must exactly match the expected database name. This is an explicit write opt-in. |
| `WORKFLOWX_APPROVED_MYSQL_TEST_HOST` | Reviewed endpoint host. |
| `WORKFLOWX_APPROVED_MYSQL_TEST_PORT` | Reviewed endpoint port. |
| `WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME` | Expected MySQL `@@hostname`. |
| `WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT` | Expected MySQL `@@port`. |
| `WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID` | Expected MySQL `@@server_uuid`. |
| `WORKFLOWX_APPROVED_MYSQL_TEST_VERSION` | Must be exactly `8.0.46`. |

The fixture first validates all configuration without connecting. It rejects
every URL query parameter except one optional `charset=utf8mb4` parameter,
rejects duplicate parameters, and rebuilds the SQLAlchemy URL from separately
validated credentials, host, port and database name. PyMySQL options such as
`init_command`, `database`, `db` and `read_default_file` cannot be forwarded to
either connection. It verifies the URL endpoint against the approved endpoint,
then connects with no database selected. It checks `DATABASE()` is NULL and
compares version, hostname, port and server UUID. Only after that succeeds does
it connect to the selected URL. It then verifies `SELECT DATABASE()`, exact
revision `f5a91c7d32e4`, the complete Phase 4 plus Phase 5 table set, InnoDB and
utf8mb4 for every table. No fixture write is allowed before this preflight
passes. Every concurrency worker also verifies its selected database and server
identity and records `CONNECTION_ID()`; concurrent tests assert the IDs differ.

The test engine uses `hide_parameters=True`, no SQL echo and bounded connection
pooling. Setup errors are replaced with static credential-redacted messages.
The suite does not display connection URLs, credentials or SQL parameter values.

## MySQL concurrency cases

`backend/tests/integration/test_request_mysql_concurrency.py` uses separate
sessions and threads against InnoDB to verify:

- Two submissions of one draft: exactly one succeeds, the other conflicts, and
  history contains only sequence 1.
- Concurrent submit and withdraw: only valid serialized outcomes occur and the
  history sequence is contiguous with matching status edges.
- Comment creation racing with withdrawal: the comment either commits before
  withdrawal or is rejected after closure; no comment is added afterward.
- Required-file upload racing with submission: the in-flight quarantined or
  absent attachment cannot satisfy submission; after a clean upload is linked,
  submission succeeds. A separate test seeds an owner/request/tenant-scoped
  `QUARANTINED` attachment reference, proves submission rejects it, then marks
  that fixture `CLEAN` and proves submission succeeds. It uses the real
  submission validator but does not simulate upload-service reservation timing.
- Optional-file upload racing with submission: submission and the in-flight
  upload may both complete under the current policy that uploads are allowed in
  DRAFT and SUBMITTED, while the attachment remains scoped to that request.

For upload races, a scanner test double holds a separate observer connection
while submission runs. That observer ID is not represented as the upload
service's database connection: upload releases its connection while receiving
and scanning. The assertion proves the submitter differs from the live observer
connection; it does not claim simultaneous upload-service DB transactions.

The request lifecycle and upload services commit internally. Because audit
events are append-only, fixture rows are intentionally retained rather than
deleted. Unique run tags make each execution distinguishable. Do not rerun
against a schema containing a previous run unless that reuse has been separately
reviewed.

## Scanner-only ClamAV checks (no MySQL)

`backend/tests/integration/test_clamav_scanner_integration.py` calls the
production scanner interface directly with benign and PDF-signature-prefixed
EICAR samples. It also checks malformed INSTREAM protocol responses using a
local test TCP server. These tests do not use MySQL or application storage; the
clean/infected classifications require the explicitly configured real clamd.

## MySQL-backed attachment lifecycle checks

ClamAV tests use the same preflighted disposable MySQL schema plus a temporary
private filesystem root. They do not use public storage. Configure:

| Variable | Requirement |
| --- | --- |
| `WORKFLOWX_CLAMAV_TEST_HOST` | Explicit trusted clamd test endpoint. |
| `WORKFLOWX_CLAMAV_TEST_CONFIRM_HOST` | Must exactly match the approved clamd host. |
| `WORKFLOWX_CLAMAV_TEST_PORT` | clamd TCP port. |
| `WORKFLOWX_CLAMAV_TEST_TIMEOUT_SECONDS` | Positive timeout no greater than 120 seconds. |

`backend/tests/integration/test_request_clamav_integration.py` checks upload
state, private-file finalization, download authorization, and denial of
quarantined, rejected, unavailable-scanner and malformed-response attachments.
These lifecycle checks require both the disposable MySQL schema and configured
real clamd. The unavailable case injects a connection failure; the malformed
case uses a local test TCP server. Neither case logs scanner payloads.

The configured clamd must have EICAR detection enabled. A clean/infected result
from these tests verifies only that specific test daemon and configuration; it
does not certify a production malware-scanning service.

## Commands (after separate provisioning and approval)

Use the backend Python virtual environment. Inject the secret URL and reviewed
identity values into the process through the approved secure mechanism before
running these commands; do not enter the URL as a literal command argument.
Set `WORKFLOWX_DISABLE_DOTENV=1` before launching Python. This prevents any
application module imported by the tests from reading `backend/.env`; the
integration fixtures never fall back to `DATABASE_URL`.
Set `PYTHONPATH` to the backend directory so `app.*` imports resolve when
commands are launched from the repository root.

```powershell
$env:WORKFLOWX_DISABLE_DOTENV = '1'
$env:PYTHONPATH = (Resolve-Path .\backend).Path
.\backend\venv\Scripts\Activate.ps1

# Offline URL parsing and exact-confirmation safety checks; no credentials required
python -m pytest backend/tests/integration/test_mysql_config_safety.py -v

# InnoDB locking and transaction verification only
python -m pytest backend/tests/integration/test_request_mysql_concurrency.py `
  --run-mysql-integration -m mysql_integration -v

# Direct scanner classification/protocol checks (no MySQL settings required)
python -m pytest backend/tests/integration/test_clamav_scanner_integration.py `
  --run-clamav-scanner -m clamav_scanner -v

# Real clamd plus MySQL-backed upload/download lifecycle verification
python -m pytest backend/tests/integration/test_request_clamav_integration.py `
  --run-clamav-integration -m clamav_integration -v

deactivate
```

Without the matching opt-in option, marked tests are skipped. The scanner-only
command needs only the ClamAV settings; the MySQL-backed ClamAV command needs
both MySQL and ClamAV settings. With opt-in but missing/mismatched settings or
schema, the relevant suite fails before fixture writes.
Do not pass `--showlocals` or enable SQL echo when running these suites.

## Limits

These tests verify the application behavior against one MySQL 8.0.46 server and
one configured clamd endpoint. They do not run migrations, test failover or
distributed storage, prove production scanner availability, or validate
workflow/approval execution. No MySQL or scanner test should be reported as
passed until the command was run with approved disposable targets and the
actual results were reviewed.
