# Phase 6 Two-Stage Disposable MySQL Provisioning

This procedure provisions a new `workflowx_p6_it_*` database for Phase 6
migration verification. Stage A creates an empty database only. A DBA then
grants narrowly scoped privileges to a distinct migration identity. Stage B
reconnects as that identity and applies the Alembic chain through
`d4c7a18f9b62`.

The script never loads `backend/.env` or `DATABASE_URL`. It never drops,
truncates, resets, downgrades, or automatically cleans up a database. A target
is retained if either stage fails. `workflowx_db`, `workflowx_migration_test`,
other protected names, and the Phase 5 `workflowx_p5_it_*` namespace are
rejected.

## Approved server identity

Obtain a fresh DBA identity check for the disposable-test MySQL server. Set
these non-secret values in the current PowerShell process:

```powershell
$env:WORKFLOWX_APPROVED_MYSQL_TEST_HOST = '<approved TCP endpoint host>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_PORT = '<approved endpoint port>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_HOSTNAME = '<SELECT @@hostname>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_PORT = '<SELECT @@port>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_SERVER_UUID = '<SELECT @@server_uuid>'
$env:WORKFLOWX_APPROVED_MYSQL_TEST_VERSION = '8.0.46'
$env:WORKFLOWX_DISABLE_DOTENV = '1'
```

The DBA should obtain `SELECT VERSION(), @@hostname, @@port, @@server_uuid;`
from the intended test server. The script verifies all values on each stage;
identity values do not replace credential checks.

## Stage A: create the empty database

Run from repository root:

```powershell
$env:PYTHONPATH = (Resolve-Path .\backend).Path
& .\backend\venv312\Scripts\python.exe .\backend\scripts\provision_phase6_mysql.py create
```

The script generates and prints a random database name, requires that exact
case-sensitive name as confirmation, then prompts for the approved endpoint,
Stage A username and hidden password. Its URL selects no schema and includes
only `charset=utf8mb4`. It checks the server identity and target absence before
executing exactly one `CREATE DATABASE` statement with utf8mb4. It then exits;
it does not select the schema, create tables, or invoke Alembic.

The Stage A identity needs only `CREATE` on the exact future schema. MySQL
allows grants on a database that does not yet exist when the grant includes
`CREATE`; the Stage A preflight requires this direct target-scoped grant and
rejects global, wildcard, role-only, or ambiguous scopes. Because the name is
printed before the credential prompts, the DBA can grant the exact scope in a
separate authenticated session before entering the Stage A credentials. With
`partial_revokes=OFF`, escape every underscore in the grant's database pattern
so it is a literal; Stage A validates this escaping. The identity also needs
to authenticate and read the server identity and
`information_schema.schemata`; these checks ordinarily do not require
application-table privileges. Do not use the application account.

Record the generated name. The script does not persist it. Do not rerun Stage A
for an existing name; a collision is a hard stop.

## Manual DBA grant between stages

Create/use a separate migration identity. Grant direct privileges to the exact
generated database, not to a wildcard namespace and not through roles. A
minimum named schema grant set for the unchanged Phase 5 and Phase 6 revisions
is:

`CREATE, ALTER, INDEX, REFERENCES, SELECT, INSERT, UPDATE, TRIGGER`

Example template (replace the identifier and account host with DBA-reviewed
values; with `partial_revokes=ON`, the quoted exact name is literal):

```sql
GRANT CREATE, ALTER, INDEX, REFERENCES, SELECT, INSERT, UPDATE, TRIGGER
ON `workflowx_p6_it_<generated_suffix>`.* TO 'workflowx_p6_migrator'@'<approved-client-host>';
```

With `partial_revokes=OFF`, use the server's documented escaped form for each
underscore in the `ON` database grant pattern. Stage B will still refuse to
run on that setting because the unchanged migration preflight cannot parse the
escaped scope safely.

The identity must be able to execute `SHOW GRANTS`, inspect the selected
database and the global `log_bin`, `log_bin_trust_function_creators`, and
`partial_revokes` variables. It needs no `DROP`, `DELETE`, `GRANT OPTION`, or
global DDL privileges for normal migration. Do not use `ALL PRIVILEGES`.

### Exact underscore and wildcard handling

The generated database identifiers contain underscores. The Stage B checker
requires `SHOW GRANTS` to prove a direct grant on the exact target scope. It
rejects `%`, escaped/ambiguous grant spellings, role-only grants, global
privileges as substitutes for schema grants, and scope mismatches.

For an unambiguous unescaped underscore scope, the checker requires
`@@GLOBAL.partial_revokes` to be enabled. In that mode MySQL treats wildcard
characters in database-level grant scopes literally. If it is disabled, the
checker stops before Alembic: an escaped exact scope cannot be safely consumed
by the unchanged Phase 5/6 preflight parsers, which strip identifier quotes
but do not interpret escape sequences. Do not work around this with a wildcard
grant. This is a deliberate compatibility limitation; obtain DBA review and
stop if the current server cannot produce an exact, parser-compatible grant
representation.

### Supported disposable integration-server settings

To run Stage B without granting global `SUPER` and without modifying the
historical Phase 5/6 migrations, the disposable integration-test MySQL 8.0.46
server must be configured with:

- `partial_revokes = ON` (so `SHOW GRANTS` emits literal unescaped `_` in
  `workflowx_p6_it_*` schema grants that the unchanged Phase 5/6 preflight
  parsers can match)
- `log_bin_trust_function_creators = ON` when `log_bin = ON` (so schema-scoped
  `TRIGGER` is sufficient for `CREATE TRIGGER` without global `SUPER`)

With these settings, the migration identity requires **no** global privileges
(neither `SUPER` nor `SET_USER_ID`)—only schema-scoped privileges on the
generated `workflowx_p6_it_*` database.

### Why global `SUPER` is not granted (test vs. production)

On MySQL 8.0.46, when `log_bin = ON` and `log_bin_trust_function_creators = OFF`,
the server requires global `SUPER` (`ER_BINLOG_CREATE_ROUTINE_NEED_SUPER`) to
execute `CREATE TRIGGER` (even when `DEFINER` is omitted and defaults to
`CURRENT_USER`); `SET_USER_ID` does not satisfy that check. Because granting
global `SUPER` violates least-privilege boundaries for automated integration
provisioning, Stage B rejects `SUPER` and `SET_USER_ID` and requires
`log_bin_trust_function_creators = ON` on the dedicated disposable test server
(safe under MySQL 8.0's default `binlog_format = ROW` with no untrusted
tenants).

**Test vs. production distinction**: `log_bin_trust_function_creators = ON` is
appropriate for a dedicated, single-purpose disposable integration-test server.
On shared or production MySQL servers (especially if statement-based
replication is used or untrusted accounts hold `TRIGGER`/`CREATE ROUTINE`),
evaluate replication policy with the DBA rather than blindly enabling
`log_bin_trust_function_creators = ON`.

The script fails closed if privilege scope, `partial_revokes = ON`, trigger
requirements, server variables, or `SHOW GRANTS` cannot be proven. No migration
starts on such a failure.

## Stage B: migrate and verify

Pass the exact name retained from Stage A:

```powershell
& .\backend\venv312\Scripts\python.exe .\backend\scripts\provision_phase6_mysql.py migrate --database-name '<exact generated name>'
```

The script requires a second exact-name confirmation and prompts for the
approved endpoint and separate Stage B username/password (password entry is
hidden). The connection selects only the validated generated target. Before
migration it verifies endpoint/server identity, selected database, no tables
or Alembic revision, direct exact-schema grants, partial-revoke semantics and
the conditional trigger-creation requirement. Alembic receives this same
explicit SQLAlchemy connection and upgrades only to `d4c7a18f9b62`.

After upgrade, it verifies the complete mapped table/column set, keys,
constraints, indexes, InnoDB/utf8mb4, permission seeds, revision and all Phase
5/6 trigger definitions. It requires the permission catalog to contain only
the migration seeds and other application tables to be empty.

## Failure and recovery

If Stage A fails after `CREATE DATABASE` is attempted, the name is printed and
the database is retained. If Stage B preflight fails, Alembic is not invoked
and the Stage A database is retained. If migration or post-migration
verification fails, the database is retained for manual DBA inspection. Never
retry Stage B against a partially migrated target; preserve evidence and use a
new Stage A name for a fresh attempt after DBA review. No automatic cleanup or
downgrade is available.

The provisioner itself does not connect to MySQL during offline tests. A real
DBA-assisted run remains required to validate the server's actual `SHOW
GRANTS` rendering, `partial_revokes` behavior, privileges, binary logging,
trigger creation and schema verification.
