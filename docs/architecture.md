# WorkFlowX Architecture Proposal

## Goals and boundaries

WorkFlowX is a multi-tenant workflow and approval management service. The first release is a Python backend built as a modular monolith: one deployable FastAPI application, one shared MySQL 8 database, and clearly separated business modules. The React + Vite client is a later phase and is not part of the initial backend implementation.

The design prioritizes strict organization isolation, explicit authorization, configurable approval routes, traceable decisions, and a straightforward path from self-service onboarding to admin-approved enterprise onboarding. Each request is scoped to one organization. Platform operators have a separate administrative surface and do not implicitly act as organization members.

## Application architecture

Use a layered structure, keeping HTTP concerns out of business rules and database access:

```text
backend/
  app/
    main.py                 # app construction, lifespan, router mounting
    core/                   # settings, database, auth primitives, errors
    api/                    # versioned router composition and dependencies
    modules/
      identity/             # login, tokens, password reset, sessions
      organizations/        # registration, org lifecycle, memberships
      access/               # roles, permissions, departments
      requests/             # business request lifecycle and attachments metadata
      workflows/            # workflow definitions, versions, approval tasks
      audit/                # append-only audit event recording/query
      notifications/        # in-app notification records and delivery abstraction
      platform_admin/        # platform-level organization review and operations
    shared/                 # pagination, IDs, timestamps, common value objects
  migrations/               # Alembic configuration and revisions
  tests/                    # unit, API, integration, tenant-isolation tests
```

Modules own their SQLAlchemy models, Pydantic schemas, services, and routers. Routers validate input, resolve authenticated principals, invoke services, and map results to response schemas. Services enforce state transitions and authorization rules. Repositories or focused query functions perform persistence; avoid a generic repository abstraction that obscures tenant filters. Use SQLAlchemy 2.0 typed mappings and explicit transactions. Run Alembic migrations as a deployment step, never as an implicit application startup side effect.

Use `/api/v1` for public APIs. Keep health/readiness endpoints separate from authenticated business routes. Provide distinct route groups for organization users and platform administrators. Use dependency injection for a request-scoped database session, current principal, organization context, and permission checks.

## Tenancy and identity model

Organizations share tables and database infrastructure, with `organization_id` on every organization-owned row. Every organization-scoped query must constrain that identifier; clients cannot select or override it freely. Resolve the active organization from the authenticated membership/claim and confirm the membership is active. For writes, derive the tenant identifier from this trusted context. For reads, apply tenant filters in service/query functions and consider SQLAlchemy session-level criteria as defense in depth, not as the sole control.

Composite unique constraints and foreign keys should include `organization_id` where practical. This prevents cross-organization references even if application code is incorrect. Avoid exposing sequential global identifiers; use UUIDs (or similarly unguessable opaque IDs) at API boundaries. Platform-level tables, such as platform administrator accounts and organization registration reviews, are explicitly classified as platform-owned and protected by separate authorization.

## Proposed database design

All tables use InnoDB, `utf8mb4`, UTC timestamps, and explicit indexes. Use UUID primary keys stored as `BINARY(16)` or `CHAR(36)` consistently; choose one representation in the implementation and centralize conversion. Add `created_at`, `updated_at` where relevant, and nullable `deleted_at` only where soft deletion is a deliberate retention policy. Do not soft-delete audit records.

### Platform and organization onboarding

- `organizations`: `id`, unique `slug`, `name`, normalized unique `company_email`, optional company phone/website, registration mode, lifecycle status, active flag, and timestamps.
- `organization_applications`: company and applicant identity snapshots, `PENDING`/`APPROVED`/`REJECTED` status, submission/review timestamps, reviewing platform administrator, optional rejection reason, and the organization created on approval. Retain rejected applications as review history.
- `platform_administrators`: an explicit, separately provisioned allowlist linked to a global login identity. Platform access is determined only by this table, never by an organization role or membership.
- `organization_settings`: organization-scoped settings with constrained keys or typed columns; avoid arbitrary secret storage.

Self-service registration and enterprise approval use one transactional organization-provisioning service. Both create the organization, an active owner membership, a protected organization-scoped `Owner` role, and its required organization permissions. Organization activity is independently gated by lifecycle status, so an owner can access onboarding details before the tenant can use normal business operations.

### Organization lifecycle

`pending_verification` always has `is_active = false`; `active` always has `is_active = true`; and `suspended` always has `is_active = false`. A database check constraint and the service transition functions enforce these pairs. Self-service creation and enterprise approval both create `pending_verification` organizations. Email verification and the transition to `active` are intentionally future work. A rejected enterprise application remains `REJECTED` with its review details and does not create an organization. Legacy organizations may have null onboarding metadata; the migration does not fabricate contact details or registration modes.

Owner memberships are `active` during onboarding so the owner can read organization setup information. Organization-scoped business services must additionally require an active organization; the shared `require_active_organization` guard provides that check for future business routes. `Role.is_system` marks the built-in Owner role, and ORM flush guards prevent updates, permission edits, demotion, or deletion through normal application sessions. Platform review authority remains in `platform_administrators` and is not a permission on the Owner role.

### Organization users and authorization

- `users`: global login identity with normalized unique email and password hash (or external identity reference later), active state, timestamps. If identities must be tenant-specific, move uniqueness to a tenant-scoped identity table; settle this product decision before implementation.
- `memberships`: `id`, `organization_id`, `user_id`, status, title, joined timestamps; unique `(organization_id, user_id)`.
- `departments`: `id`, `organization_id`, name, optional parent department, status; unique organization/name and tenant-scoped parent reference.
- `membership_departments`: membership-to-department assignment, organization-scoped foreign keys.
- `roles`: `id`, `organization_id`, name, description, system-managed flag; unique organization/name.
- `permissions`: stable permission codes and descriptions, globally managed by the application.
- `role_permissions`: role-to-permission mapping, with tenant-scoped role reference.
- `membership_roles`: membership-to-role mapping, optionally scoped to a department if the product requires it.

Prefer permission checks such as `request.approve` over hard-coded role-name comparisons. Seed a small set of organization roles (owner/admin, manager, finance, employee) with permissions, while allowing organization admins to configure roles within safe permission boundaries. Platform administration uses separate platform permissions.

### Requests and approval workflows

- `business_requests`: `id`, `organization_id`, requester membership, request type, title, description, amount/currency when applicable, status, current workflow run, submitted/closed timestamps, timestamps. Index `(organization_id, status, created_at)` and common requester/department lookups.
- `workflow_definitions`: tenant-owned name, request type, active status, current published version pointer.
- `workflow_versions`: immutable published definition version, JSON configuration validated against a versioned schema, creator and publication timestamps. Draft editing must not mutate a version already used by a request.
- `workflow_steps`: normalized step rows for ordered approval stages, approver strategy, required permission/role, department constraints, approval threshold, and optional conditions. Store complex condition expressions in a constrained, validated format; never execute arbitrary code or SQL.
- `workflow_runs`: `id`, `organization_id`, request ID, workflow version ID, state and lifecycle timestamps.
- `approval_tasks`: `id`, `organization_id`, workflow run, step, assigned membership or assignment rule snapshot, state, due date, decision membership, decision note, timestamps. Index tenant/state/assignee and tenant/workflow-run/step.
- `request_comments`: tenant-scoped request, author membership, content, visibility, timestamps.
- `request_attachments`: tenant-scoped request, uploader, opaque storage key, filename/media type/size/checksum metadata. Keep file bytes outside MySQL behind a storage interface; validate and scan uploads before making them available.

Requests and workflow executions follow explicit state machines. For example, submitted requests create a workflow run and first task in one transaction. Approval/rejection must lock or conditionally update the active task so concurrent decisions cannot both succeed. Finance approval is represented by a workflow step requiring the finance permission/role; the engine must not bypass earlier required steps. Rejection closes or routes the run according to configured policy. Record every decision and transition.

### Audit and notifications

- `audit_events`: append-only `id`, `organization_id` (nullable only for platform-level events), actor identity/type, action code, target type/ID, event time, correlation/request ID, and carefully minimized JSON metadata. Do not put passwords, tokens, full sensitive request bodies, or secrets in metadata. Restrict updates/deletes at the database/application layer and define retention/export policy.
- `notifications`: tenant-scoped recipient membership, event type, safe payload, read timestamp, created timestamp; index by tenant/recipient/unread status.
- `notification_deliveries` (later if needed): delivery channel, attempt state/count, retry schedule and provider reference. Keep delivery behind an interface so email/push providers are optional and replaceable.

Write audit events in the same transaction as important state changes where possible. Notifications can be queued through a transactional outbox if asynchronous delivery is introduced; begin with durable in-app notifications and a simple outbox only when delivery reliability requires it.

## API and workflow behavior

Use explicit request/response schemas with Pydantic v2; do not serialize ORM objects indiscriminately. Separate create/update/read schemas and avoid exposing password hashes, internal storage keys, or authorization internals. Use consistent pagination, filtering, validation errors, and error envelopes. Add idempotency support for externally retried submission operations if clients need it.

### Authentication and identity foundation

User accounts are global identities and may later join multiple organizations through `OrganizationMembership`. Registration trims names, validates and case-folds email addresses, enforces a minimum 12-character password, and stores only an Argon2id password hash. Duplicate normalized email addresses return HTTP 409. Login uses a uniform HTTP 401 response for unknown email and incorrect password. Validation responses omit submitted values so passwords are not echoed.

Login issues a short-lived HS256 JWT containing the user UUID subject, issuer, issued-at time, and expiry. Configure `JWT_SECRET_KEY` in `backend/.env` with a randomly generated value of at least 32 bytes (for example, generate one locally with `python -c "import secrets; print(secrets.token_urlsafe(48))"`); `JWT_ISSUER`, `JWT_ALGORITHM`, and `ACCESS_TOKEN_EXPIRE_MINUTES` are environment-backed settings. The example file contains a deliberately invalid placeholder secret. Never commit the local `.env` file.

The reusable bearer-token dependency validates signature, issuer, required claims, and expiration, then loads the active `User` row from the database. The token contains no organization ID, and these endpoints do not authorize organization actions. Organization membership and permission checks must be enforced separately on future tenant-scoped routes. The initial implementation has no refresh-token rotation/revocation, logout, email verification, MFA, or application-level login rate limiting; plan those before production deployment.

Organization onboarding uses the existing authenticated user as the owner/applicant; client-supplied owner or applicant IDs are not accepted. `POST /api/v1/organizations` creates a self-service organization. `POST /api/v1/organization-applications` submits an enterprise application. Applicants can read only their own application. `GET /api/v1/platform/organization-applications` and its approve/reject actions require a valid user JWT plus an active `PlatformAdministrator` record. Platform administrators are explicitly provisioned outside organization-level role management.

### Phase 4 organization administration

Organization selection is stateless. `GET /api/v1/me/organizations` lists the caller's active memberships and `POST /api/v1/me/organization-context` validates `X-Organization-ID`; clients send the selected ID on every tenant-scoped request. Each protected dependency resolves both the authenticated user and active membership, and business operations additionally require `organizations.status = active` and `is_active = true`. Pending owners retain access to onboarding reads through the existing onboarding routes.

Employee, department, role and audit APIs live under `/api/v1/organization/...`. The `organization.members.manage`, `organization.departments.manage`, `organization.roles.manage` and `organization.read` permissions scope the respective operations. Composite FKs remain the final defense against cross-tenant association writes. Deactivated/removed memberships retain their identity and history; users may have one membership per organization and may belong to many organizations.

Invitations persist a SHA-256 digest of a high-entropy, single-use token, a normalized target email, expiry, state and the intended organization role/department IDs. Acceptance requires a valid JWT, a verified account email matching the invitation email, and an active organization. No endpoint returns the raw invitation token. Until email verification and delivery are implemented, invitation creation is disabled outside local development/test; the local endpoint also does not expose the undelivered token.

Only the explicit Owner-transfer operation can remove an Owner role. It locks the organization row, assigns Owner to an active target, then removes the previous Owner assignment in one transaction. Ordinary administrators cannot assign system roles or grant permissions they do not hold. Custom role permissions come only from the global organization permission catalog; codes reserved for platform privileges are excluded. Platform administrator access continues to require `platform_administrators` and is never derived from tenant roles.

Department reparenting locks the organization row and checks the ancestor chain before writing. In MySQL/InnoDB this serializes concurrent hierarchy edits per tenant; the SQLite unit tests cover competing edits as an interleaved invariant check but do not provide a MySQL concurrency guarantee. Departments cannot be deactivated while active children or assignments to active memberships remain. Reparent children and reassign employees first.

The new `audit_events` table records minimized action/entity metadata for invitation, membership, department, role, permission and Owner-transfer changes. Application ORM writes are append-only; metadata fields are allowlisted, and credentials, tokens and request bodies are excluded. Production database permissions should also deny UPDATE and DELETE on this table. Platform bootstrap is a one-time operator command: `python -m app.cli platform-admin-bootstrap`; it uses hidden password prompts, the existing Argon2id helper and a transaction, refuses an existing administrator or existing account, and has no HTTP registration route.

Company emails are trimmed and case-folded before persistence. A unique organization constraint prevents two companies from claiming the same email. Pending applications use a unique generated key for their normalized company email, so concurrent duplicate submissions cannot create competing pending applications; rejected applications free that key for resubmission. Approval locks the application row, requires `PENDING`, and creates the organization and owner structure in the same transaction. The unique organization email constraint also protects against races with self-service registration or other applications.

The workflow engine should support ordered sequential approval first, including manager and finance steps, with configurable approver resolution (named user, requester manager, department role, or permission-based pool). Add parallel approvals, delegation, escalation, and conditional branches only after simple sequential workflows and their audit semantics are stable. Snapshot the published workflow version and resolved assignment at execution time so later edits do not rewrite history.

## Security strategy

- Hash passwords with Argon2id (using a maintained implementation) and enforce sensible password and account recovery policies. Never log credentials or return hashes.
- Use short-lived signed access tokens and rotating refresh tokens. Store refresh-token hashes or session identifiers server-side, support revocation, validate issuer/audience/expiry, and rotate signing keys through configuration. Keep secrets out of source control and use environment-based settings locally plus a managed secret store in deployment.
- Choose secure browser token storage when the frontend is built. Prefer same-site, secure, HTTP-only cookies for refresh credentials and CSRF protections for cookie-authenticated mutations; avoid long-lived tokens in local storage.
- Enforce authentication, active membership, organization scope, and permission on every protected operation. Deny by default. Platform admin endpoints require a separate platform principal and must not inherit organization access implicitly.
- Apply tenant scoping in every query and write, tenant-aware foreign keys/unique constraints, and automated cross-tenant negative tests. Avoid authorization decisions based only on client-supplied organization IDs or role names.
- Validate workflow JSON and upload metadata; cap request and upload sizes; use parameterized SQL/SQLAlchemy expressions; escape output in clients; rate-limit login and sensitive actions at the edge or application layer.
- Use TLS in deployment, least-privilege database credentials, restricted CORS origins, secure headers, and separate runtime/migration privileges where operationally practical.
- Redact sensitive fields from logs and errors. Add request IDs and structured logs without putting tokens, passwords, or unnecessary personal data into log context.
- Maintain audit events for authentication/security events and business decisions; define retention, access, and export controls.
- Establish backup/restore, migration rollback strategy, dependency review, vulnerability response, and incident procedures before production launch.

## Runtime, configuration, and operations

Use environment-backed validated settings (for example, a Pydantic settings package) and commit only a documented `.env.example` with placeholders. Configure MySQL connection pooling and transaction boundaries deliberately. Provide separate local, test, and production settings. Keep application startup independent of destructive initialization; migrations and test data are explicit commands. Add health/readiness checks that do not reveal secrets or database internals.

Authentication registration and login are rate-limited per client address. Configure `AUTH_REGISTER_RATE_LIMIT` and `AUTH_LOGIN_RATE_LIMIT` with limits-library syntax such as `5/minute`. Local and test environments use in-memory counters, which are isolated per process and reset on restart; they are suitable for development only. Staging and production must set `RATE_LIMIT_STORAGE_URI` to a shared Redis-compatible service so all application workers enforce the same counters. If shared storage fails, requests fail closed with a generic `503` response instead of silently reverting to per-worker memory. Redis can be self-hosted without a paid service; secure its network access and credentials in deployment configuration.

Initial dependency set should remain small: FastAPI, Uvicorn, SQLAlchemy, Alembic, a MySQL driver, Pydantic settings, and a maintained JWT/cryptography and password-hashing implementation. Add packages only when a module needs them. Pin compatible ranges after checking the selected Python version and resolving package compatibility; do not install into the global interpreter.

### Local Windows 11 environment

The backend virtual environment lives at `backend/venv` and was created with Python 3.10.11. In PowerShell, activate it with `backend\venv\Scripts\Activate.ps1` from the repository root, or `venv\Scripts\Activate.ps1` from `backend/`. In Command Prompt, use `backend\venv\Scripts\activate.bat` from the repository root, or `venv\Scripts\activate.bat` from `backend/`. Deactivate either shell with `deactivate`. Run Python and pip commands only after activation, or invoke `backend\venv\Scripts\python.exe` explicitly. Review and resolve dependency compatibility against Python 3.10 before installing; no package installation is part of this setup step.

## Development roadmap

1. **Repository and environment foundation:** confirm Python version, create `backend/venv`, dependency manifest, ignore rules, settings/database skeleton, and Alembic configuration. Run all commands through the virtual environment.
2. **Core identity:** configuration, database session lifecycle, user and membership model, password hashing, access/refresh token lifecycle, login/logout, and platform-vs-organization principal distinction.
3. **Organization onboarding:** self-service and enterprise registration states, review/activation flows, organization settings, and initial owner membership.
4. **Authorization:** departments, roles, permissions, membership assignments, policy dependencies, and authorization boundary tests.
5. **Requests:** request creation, listing/detail, status transitions, comments, and attachment metadata with tenant-safe queries.
6. **Workflow engine:** immutable definition versions, sequential steps, approver resolution, task claiming/decisions, manager and finance approvals, concurrency controls, and workflow history.
7. **Audit and notifications:** transactional business audit records, in-app notifications, unread state, and delivery abstraction/outbox as justified.
8. **Platform and organization dashboards:** summary/query endpoints with distinct permission scopes and pagination; frontend follows later.
9. **Hardening and release readiness:** automated tenant-isolation tests, migration review, API documentation review, observability, operational runbooks, backup/restore validation, and deployment configuration.

Each module should be implemented and reviewed separately. Important business behavior and tenant boundaries require automated tests, including negative cross-tenant access tests. Keep tests isolated from production data and use a dedicated test database. The onboarding migration adds constraints to the existing `organizations` table; before applying it, verify legacy rows already satisfy the new status/active consistency check. The migration intentionally does not rewrite existing data.

## Decisions to confirm during implementation

- Whether one email identity may belong to multiple organizations (the proposed model supports this through memberships).
- Whether enterprise review must verify domains, legal entities, or contact identity before activation.
- Which workflow conditions and approval quorum rules are required for the first release.
- Data residency, retention, audit export, and attachment storage requirements.
- Whether platform administrators require MFA and whether organization owners can assign privileged permissions.
