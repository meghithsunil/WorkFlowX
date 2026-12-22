# WorkFlowX

**WorkFlowX** is a multi-organization enterprise request and approval workflow platform built with **FastAPI**, **MySQL**, and **React**. It enables organizations to define structured request types, build dynamic forms, configure multi-step approval workflows, manage department- and role-based access control (RBAC), and track request lifecycles with auditability, in-app notifications, and role-scoped analytics.

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [Key Features](#2-key-features)
3. [User Portals and Roles](#3-user-portals-and-roles)
4. [Technology Stack](#4-technology-stack)
5. [System Architecture](#5-system-architecture)
6. [Complete Project Folder Structure](#6-complete-project-folder-structure)
7. [Backend Documentation](#7-backend-documentation)
8. [Frontend Documentation](#8-frontend-documentation)
9. [Database and Data Architecture](#9-database-and-data-architecture)
10. [API Documentation](#10-api-documentation)
11. [Local Development Setup](#11-local-development-setup)
12. [Environment Configuration](#12-environment-configuration)
13. [Testing](#13-testing)
14. [Docker and Deployment](#14-docker-and-deployment)
15. [Security Considerations](#15-security-considerations)
16. [Current Limitations and Future Improvements](#16-current-limitations-and-future-improvements)
17. [Contributing](#17-contributing)
18. [License](#18-license)
19. [Project Status](#19-project-status)

---

## 1. Project Overview

Organizations frequently manage internal operational requests—such as leave applications, finance approvals, IT access, or procurement—through ad-hoc emails and spreadsheets, leading to lost context, inconsistent approvals, and poor visibility.

**WorkFlowX** solves this by providing a centralized, tenant-isolated SaaS platform where:
- **Platform Administrators (Super Admins)** review organization onboarding applications and manage organization lifecycle states (`pending_verification`, `active`, `suspended`).
- **Organization Owners & Administrators** configure departments, custom roles with granular permissions, request types, dynamic form templates, and multi-step approval workflows.
- **Employees** submit requests using published forms, upload attachments, post comments, track workflow history, and receive real-time in-app notifications.
- **Department & Finance Approvers** review assigned approval tasks, inspect submitted form data and history, and approve or reject requests with auditable decisions.

---

## 2. Key Features

### Implemented Features
- **Organization Onboarding & Platform Governance:** Self-service organization registration/application workflow, Super Admin review (approve/reject applications), and organization activation/suspension.
- **Multi-Organization Membership & Switching:** Users can belong to multiple organizations and switch active organization context seamlessly from the application header.
- **Granular RBAC & Anti-Escalation:** System-defined `Owner` role plus custom organization roles with fine-grained permissions (`organization.members.manage`, `organization.departments.manage`, `organization.roles.manage`, `approvals.approve.department`, `approvals.approve.finance`, etc.) enforced server-side via `actor_codes()` and `can_grant()` checks.
- **Department Management:** Create, update, and deactivate departments and assign employees to departments for scoped routing and visibility.
- **Request Catalog & Dynamic Form Builder:** Create request types (including an `approval_required` flag), templates, and versioned `form_definition` schemas supporting seven field types (`text`, `textarea`, `number`, `date`, `select`, `checkbox`, `file`) with draft/published lifecycle states.
- **Workflow Engine:** Configure versioned workflow definitions with ordered approval steps, permission- and scope-based approver resolution (`REQUEST_DEPARTMENT` for department approvals, `ORGANIZATION` for finance approvals), and `REJECT_REQUEST` rejection behavior.
- **Request Submission & Lifecycle Management:** Create drafts, edit drafts, upload attachments, submit requests, withdraw or cancel requests, post comments, and inspect full workflow execution history.
- **Approvals Workspace:** Pending and completed approval task queues for authorized Owners, Department Managers, and Finance Approvers with confirmation dialogs, form data inspection, and turnaround tracking.
- **In-App Notifications:** Automated notifications for request and approval events with unread counters, mark-as-read, and mark-all-as-read actions.
- **Role-Scoped Dashboards & Analytics:** Separate analytics endpoints and dashboards for Employees, Organization Admins, Organization Owners, and Super Admins supporting 7-, 30-, and 90-day windows.
- **Tenant Isolation:** Composite foreign keys and organization-scoped queries ensure strict data isolation across organizations.

---

## 3. User Portals and Roles

WorkFlowX enforces strict portal separation backed by server-side role and permission verification after authentication:

| Portal / Role | Login Route | Purpose & Access Scope |
| :--- | :--- | :--- |
| **Employee Portal** | `/login` | Personal dashboard, create/edit/submit/withdraw/cancel requests, view notifications, and access Approvals only when granted approval permissions. |
| **Organization Admin Portal** | `/admin/login` | Access restricted to users holding management permissions in the active organization; navigation and actions are strictly gated by effective permissions. |
| **Organization Owner Portal** | `/admin/login` | Full administrative control over the organization, including ownership transfer, employee invitations, departments, roles, request configuration, and analytics. |
| **Super Admin Portal** | `/super-admin/login` | Global platform administration (`/platform`, `/platform/organizations`, `/platform/applications`) for reviewing organization applications, activating/suspending tenants, and viewing platform analytics. |
| **Registration** | `/register` | Self-service user account registration. |

---

## 4. Technology Stack

### Backend
- **Framework:** FastAPI `0.168.1`
- **ASGI Server:** Uvicorn `0.57.0` (`uvicorn[standard]`)
- **ORM & Migrations:** SQLAlchemy `2.1.10`, Alembic `1.20.1`
- **Database Driver:** PyMySQL `1.2.4` (MySQL 8.0)
- **Configuration & Validation:** Pydantic Settings `2.16.4`, `email-validator==2.4.0`
- **Authentication & Security:** PyJWT `2.15.1` (`HS256`), Argon2id (`argon2-cffi==25.1.0`), `python-multipart==0.0.34`
- **Rate Limiting:** `slowapi==0.1.10` with `redis==6.4.0` (supports Redis in production or in-memory fallback in local/test mode)

### Frontend
- **Library:** React `^18.3.1` (JavaScript / JSX only — no TypeScript)
- **Build Tool:** Vite `^6.0.3` (`@vitejs/plugin-react@^4.3.4`)
- **Routing:** React Router `^6.28.0` (`react-router-dom`)
- **Styling:** Tailwind CSS `^3.4.16`, PostCSS `^8.4.49`, Autoprefixer `^10.4.20`
- **HTTP Client:** Axios `^1.7.9`
- **Icons:** Lucide React `^0.468.0`

### Infrastructure & Testing
- **Database:** MySQL 8.0
- **Reverse Proxy / Static Serving (Prepared):** Nginx (`frontend/nginx.conf`)
- **Containerization (Prepared, Unverified):** Dockerfiles & `docker-compose.prod.yml`
- **Testing:** `pytest` (`>=8,<10`) and `httpx`

---

## 5. System Architecture

```mermaid
flowchart LR
    User["Browser / Client"] -->|"Dev: Vite :5173 (/api, /health proxy)\nProd: Nginx :80"| Frontend["React + Vite SPA\n(Deep Ocean + Vibrant Aqua UI)"]
    Frontend -->|"REST JSON / Multipart\nJWT Bearer Auth"| API["FastAPI Backend (:8000)\n/api/v1/* & /health"]
    API -->|"Rate Limiting (slowapi)"| Redis["Redis\n(In-memory in local/test)"]
    API -->|"SQLAlchemy + PyMySQL"| MySQL["MySQL 8.0\n(Tenant-Isolated Schema)"]
    API -->|"Private File I/O"| Storage["Local Attachment Storage\n(var/private/attachments)"]
    API -.->|"Optional Scanner"| ClamAV["ClamAV Daemon\n(Disabled by default)"]
```

---

## 6. Complete Project Folder Structure

*(Excludes virtual environments, `node_modules`, build artifacts, caches, logs, `.git`, `var`, and private `.env` files.)*

```text
WorkFlowX/
├── .env.example
├── .env.production.example
├── .gitignore
├── docker-compose.prod.yml
├── pytest.ini
├── README.md
├── backend/
│   ├── .dockerignore
│   ├── .env.example
│   ├── alembic.ini
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   ├── app/
│   │   ├── __init__.py
│   │   ├── cli.py
│   │   ├── main.py
│   │   ├── api/
│   │   │   └── v1/
│   │   │       └── router.py
│   │   ├── core/
│   │   │   ├── config.py
│   │   │   ├── mysql_grants.py
│   │   │   └── rate_limit.py
│   │   ├── database/
│   │   │   ├── base.py
│   │   │   ├── connection.py
│   │   │   ├── timestamps.py
│   │   │   └── types.py
│   │   ├── models/
│   │   │   └── __init__.py
│   │   └── modules/
│   │       ├── access/
│   │       ├── analytics/
│   │       ├── audit/
│   │       ├── identity/
│   │       ├── notifications/
│   │       ├── organization_applications/
│   │       ├── organizations/
│   │       ├── platform_admin/
│   │       ├── requests/
│   │       └── workflows/
│   ├── migrations/
│   │   ├── env.py
│   │   ├── script.py.mako
│   │   └── versions/
│   │       ├── 2dc56712a832_...
│   │       ├── a71c4f8d9b20_...
│   │       ├── c4e2bfa61d83_...
│   │       ├── f5a91c7d32e4_...
│   │       ├── d4c7a18f9b62_...
│   │       └── e8a3b2c1d4f5_...
│   ├── scripts/
│   │   ├── provision_phase5_integration_mysql.py
│   │   ├── provision_phase6_mysql.py
│   │   └── run_phase5_clean_mysql_verification.py
│   └── tests/
│       └── integration/
├── docs/
│   ├── architecture.md
│   ├── DEPLOYMENT.md
│   ├── phase5-integration-mysql-provisioning.md
│   ├── phase5-mysql-clamav-integration.md
│   ├── phase5-request-management.md
│   ├── phase5-stage2-migration-recovery.md
│   └── phase6-mysql-migration-provisioning.md
└── frontend/
    ├── .dockerignore
    ├── Dockerfile
    ├── index.html
    ├── nginx.conf
    ├── package.json
    ├── package-lock.json
    ├── postcss.config.js
    ├── tailwind.config.js
    ├── vite.config.js
    └── src/
        ├── App.jsx
        ├── index.css
        ├── main.jsx
        ├── api/
        │   └── client.js
        ├── context/
        │   └── AuthContext.jsx
        ├── components/
        │   ├── ErrorBoundary.jsx
        │   ├── Layout.jsx
        │   ├── analytics/
        │   │   └── AnalyticsCharts.jsx
        │   ├── config/
        │   │   ├── FormBuilderPanel.jsx
        │   │   └── WorkflowConfigPanel.jsx
        │   ├── organization/
        │   │   ├── DepartmentsPanel.jsx
        │   │   ├── EmployeesPanel.jsx
        │   │   └── RolesPanel.jsx
        │   └── ui/
        │       ├── Alert.jsx
        │       ├── Badge.jsx
        │       ├── Button.jsx
        │       ├── Card.jsx
        │       ├── EmptyState.jsx
        │       ├── Modal.jsx
        │       └── Pagination.jsx
        └── pages/
            ├── AdminLoginPage.jsx
            ├── ApprovalsPage.jsx
            ├── DashboardPage.jsx
            ├── LoginPage.jsx
            ├── NotificationsPage.jsx
            ├── OrganizationPage.jsx
            ├── RegisterPage.jsx
            ├── RequestConfigurationPage.jsx
            ├── RequestsPage.jsx
            ├── SuperAdminLoginPage.jsx
            └── platform/
                ├── PlatformApplicationsPage.jsx
                ├── PlatformOrganizationsPage.jsx
                └── PlatformOverviewPage.jsx
```

---

## 7. Backend Documentation

The FastAPI application (`backend/app/main.py`) uses a modular monolith structure under `backend/app/modules/`:

- **Entrypoint & Middleware (`app/main.py`):** Configures FastAPI lifespan checks, `AttachmentUploadBodyLimitMiddleware`, `slowapi` rate limiting (`core/rate_limit.py`), sanitized validation/HTTP error handlers, root `/` info, and `/health` database connectivity checks (`200` when connected, `503` when degraded).
- **Routing (`app/api/v1/router.py`):** Mounts all domain routers under `/api/v1`.
- **Authentication & Security (`modules/identity/security.py`):**
  - Password hashing uses **Argon2id** (`argon2-cffi`).
  - Access tokens are **HS256 JWTs** carrying `sub`, `iat`, `exp`, and `iss` (`workflowx-api`), defaulting to 15-minute expiration (`ACCESS_TOKEN_EXPIRE_MINUTES`).
  - Auth endpoints enforce configurable rate limits (`AUTH_REGISTER_RATE_LIMIT`, `AUTH_LOGIN_RATE_LIMIT`).
- **Access Control & Organizations (`modules/access`, `modules/organizations`):**
  - `GET /api/v1/organizations/{organization_id}/memberships/me` returns the active member's `roles` and effective `permissions` resolved via `actor_codes()`.
  - Owner role seeding includes all operational and approval permissions, while `can_grant()` prevents privilege escalation when creating or updating custom roles.
- **Workflow & Request Engine (`modules/requests`, `modules/workflows`):**
  - Supports request types, versioned templates, `form_definition` validation, draft saving, submission, withdrawal, cancellation, comments, private attachment uploads/downloads, and step-by-step approval task execution.
- **Analytics & Notifications (`modules/analytics`, `modules/notifications`):**
  - Permission-gated organization analytics (`/api/v1/organization/analytics/summary`) and platform analytics (`/api/v1/platform/analytics/summary`) supporting `days=7|30|90`.
  - Notification records and read-state management for workflow events.

---

## 8. Frontend Documentation

The React frontend (`frontend/src/`) is written in **JavaScript / JSX** and styled with **Tailwind CSS**:

- **Design System (`tailwind.config.js`, `src/index.css`):** Implements the **Deep Ocean (`#203744`) + Vibrant Aqua (`#398A91`) + Soft Aqua (`#D5EBEB`) + Cloud White (`#F5F9FA`)** visual identity with semantic surface and ink tokens.
- **Reusable UI Primitives (`src/components/ui/`):** `Button`, `Badge`, `Card`, `Alert`, `Modal`, `EmptyState`, and `Pagination`.
- **State & Auth Context (`src/context/AuthContext.jsx`):**
  - Manages JWT session persistence, active organization selection, platform administrator detection, and organization membership/permission resolution via `/memberships/me` with request-sequence guards to avoid stale state during rapid organization switches.
  - Derives `isPlatformAdmin`, `isOwner`, `orgPermissions`, `canApprove`, and `accessLevel` (`platform_admin`, `org_owner`, `org_admin`, `employee`).
- **API Client (`src/api/client.js`):** Axios instance configured for same-origin `/api/v1` requests (proxied by Vite in dev and Nginx in production) with automatic `Authorization` and `X-Organization-Id` header injection.
- **Shell & Navigation (`src/components/Layout.jsx`, `src/components/ErrorBoundary.jsx`):** Responsive Deep Ocean sidebar, mobile slide-over drawer with Escape/backdrop dismissal, organization switcher, notification bell, and React `ErrorBoundary` fallback.
- **Analytics Visualization (`src/components/analytics/AnalyticsCharts.jsx`):** Custom responsive SVG charts styled in Deep Ocean and Vibrant Aqua shades.

---

## 9. Database and Data Architecture

- **Engine:** MySQL 8.0 via SQLAlchemy (`pool_pre_ping=True`, `hide_parameters=True`, `pool_recycle=1800`, `pool_size=5`, `max_overflow=10`, `pool_timeout=30`, `connect_timeout=5`).
- **Migrations:** Managed with **Alembic** (`backend/migrations/versions/` containing 6 sequential schema migrations).
- **Tenant Isolation:** Organization-owned tables enforce tenant boundaries using composite foreign keys referencing `organization_id` alongside application-layer membership and permission checks.
- **Credentials & Schemas:** Never store real database names, passwords, or connection strings in repository files; configure `DATABASE_URL` per environment using `.env` or process-local environment variables.

---

## 10. API Documentation

All API routes are mounted under **`/api/v1`** (plus root `/` and `/health`):

- **Identity & Auth:** Registration, login, current user profile, and dev-only self-verification (when explicitly enabled in development).
- **Organizations & Administration (`/organizations`, `/organization`):** Organization membership lookup (`/memberships/me`), organization settings, ownership transfer, invitations, departments, roles, and permissions.
- **Organization Applications (`/organization-applications`):** Submitting and viewing organization onboarding applications.
- **Platform Admin (`/platform`):** Organization listing, activation, suspension, application review, and platform analytics.
- **Request Catalog & Workflows (`/organization/request-catalog`, `/organization/workflows`):** Request types, templates, template versions, form schemas, workflow definitions, workflow versions, and publishing.
- **Requests & Approvals (`/organization/requests`, `/organization/approvals`):** Request CRUD, submission, withdrawal, cancellation, comments, attachments, and approval/rejection tasks.
- **Notifications & Analytics (`/notifications`, `/organization/analytics/summary`, `/platform/analytics/summary`):** In-app notifications and role-scoped analytics summaries.

> **Interactive Docs:** When `ENVIRONMENT=development` and `DEBUG=true`, FastAPI exposes Swagger UI (`/docs`), ReDoc (`/redoc`), and `/openapi.json`. When `debug_enabled` is `false` (such as in production), all API documentation endpoints are automatically disabled.

---

## 11. Local Development Setup

### Prerequisites
- **Python 3.12**
- **Node.js & npm** (compatible with React 18 / Vite 6)
- **MySQL 8.0** running locally with an empty schema created for WorkFlowX

### 1. Backend Setup (Windows PowerShell)

```powershell
# From the repository root
Set-Location .\backend

# Create and activate a Python 3.12 virtual environment
py -3.12 -m venv venv
.\venv\Scripts\Activate.ps1

# Install runtime and test dependencies
python -m pip install -r requirements-dev.txt

# Create your local .env from the template and fill in your local MySQL & JWT secret values
Copy-Item .env.example .env

# Run database migrations
$env:PYTHONPATH = (Get-Location).Path
alembic upgrade head

# Start the FastAPI development server
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

### 2. Frontend Setup (Windows PowerShell)

Open a second terminal at the repository root:

```powershell
Set-Location .\frontend

# Install dependencies cleanly from package-lock.json
npm ci

# Start the Vite development server
npm run dev
```

### 3. Local URLs
- **Frontend App:** `http://localhost:5173` (Vite proxies `/api` and `/health` to `http://127.0.0.1:8000`)
- **Backend API:** `http://127.0.0.1:8000`
- **Health Check:** `http://127.0.0.1:8000/health`
- **Swagger UI (dev only):** `http://127.0.0.1:8000/docs`

---

## 12. Environment Configuration

Reference templates are provided in `.env.example`, `backend/.env.example`, and `.env.production.example`. Never commit real `.env` files.

| Variable | Description | Default / Example |
| :--- | :--- | :--- |
| `APP_NAME` | Application display name | `WorkFlowX` |
| `APP_VERSION` | Application version string | `0.1.0` |
| `ENVIRONMENT` | Runtime mode (`development`, `test`, `staging`, `production`) | `development` |
| `DEBUG` | Enables debug mode and Swagger/OpenAPI docs (only effective in dev) | `true` (dev) / `false` (prod) |
| `WORKFLOWX_DISABLE_DOTENV` | Set to `1` to ignore `.env` files and use process env vars only | Unset |
| `DATABASE_URL` | SQLAlchemy MySQL connection string (`mysql+pymysql://...`) | Required in production |
| `JWT_SECRET_KEY` | Secret key for signing HS256 JWTs (must be ≥ 32 bytes in production) | Placeholder in example |
| `JWT_ALGORITHM` | JWT signing algorithm | `HS256` |
| `JWT_ISSUER` | Expected JWT issuer claim | `workflowx-api` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Access token lifetime in minutes | `15` |
| `AUTH_REGISTER_RATE_LIMIT` | Rate limit for registration endpoint | `5/minute` |
| `AUTH_LOGIN_RATE_LIMIT` | Rate limit for login endpoint | `10/minute` |
| `RATE_LIMIT_STORAGE_URI` | Redis URI for distributed rate limiting (required outside local/test) | `redis://redis:6379/0` |
| `ATTACHMENT_STORAGE_ROOT` | Directory path for private uploaded attachments | `var/private/attachments` |
| `ATTACHMENT_MAX_SIZE_BYTES` | Maximum attachment upload size in bytes | `10485760` (10 MB) |
| `ATTACHMENT_SCANNER_BACKEND` | Malware scanner backend (`disabled` or `clamav`) | `disabled` |
| `ATTACHMENT_CLAMAV_HOST` | ClamAV host when scanner is enabled | `127.0.0.1` |
| `ATTACHMENT_CLAMAV_PORT` | ClamAV port when scanner is enabled | `3310` |
| `ATTACHMENT_SCANNER_TIMEOUT_SECONDS` | Scanner timeout in seconds | `15.0` |
| `DEV_EXPOSE_INVITATION_TOKEN` | Dev-only flag to include raw invitation token in API response | `false` |
| `DEV_ALLOW_SELF_EMAIL_VERIFICATION` | Dev-only flag enabling authenticated self-email verification | `false` |

---

## 13. Testing

Backend tests are located in `backend/tests/` and configured via `pytest.ini`.

- **Offline / Unit & SQLite Tests:** Run standard backend tests without external MySQL or ClamAV dependencies:
  ```powershell
  Set-Location .\backend
  $env:PYTHONPATH = (Get-Location).Path
  pytest -m "not mysql_integration and not phase6_mysql_integration and not clamav_integration and not clamav_scanner"
  ```
- **Opt-In Integration Markers (`pytest.ini`):**
  - `mysql_integration`: MySQL integration tests requiring a provisioned test database
  - `phase6_mysql_integration`: Phase 6 MySQL migration and provisioning tests
  - `clamav_integration` / `clamav_scanner`: Attachment virus scanning tests requiring a live ClamAV daemon
- **Frontend Production Build Check:**
  ```powershell
  Set-Location .\frontend
  npm run build
  ```

---

## 14. Docker and Deployment

> **Important Distinction:** Local development does **not** use Docker. Docker packaging files exist for future containerized deployment, but Docker CLI is not installed in the current development environment and container builds have **not** been executed or runtime-tested.

### 1. Current Local Development Workflow (Active)
Local development runs directly on the host using:
- Python 3.12 virtual environment + Uvicorn (`127.0.0.1:8000`)
- Node.js + Vite dev server (`localhost:5173`)
- Local MySQL 8.0 instance

### 2. Prepared Docker Deployment Workflow (Unverified)
The repository includes prepared production packaging artifacts:
- `backend/Dockerfile` (Python 3.12 non-root image installing pinned `requirements.txt`)
- `frontend/Dockerfile` (multi-stage Node build + Nginx runtime)
- `frontend/nginx.conf` (serves `dist` with SPA fallback and proxies `/api/` and `/health` to FastAPI)
- `docker-compose.prod.yml` (orchestrates `redis`, `backend`, and `frontend`; expects an external managed MySQL 8.0 database)
- `.env.production.example` and `docs/DEPLOYMENT.md` (deployment checklist and configuration guide)

Before using the Docker setup in any environment, build and validate the containers against a target environment with Docker Engine installed.

---

## 15. Security Considerations

- **Strict Production Fail-Fast Validation:** When `ENVIRONMENT=production`, `backend/app/core/config.py` rejects startup if `DATABASE_URL` is missing/blank, if `JWT_SECRET_KEY` is under 32 bytes or uses insecure defaults, or if `RATE_LIMIT_STORAGE_URI` is unconfigured (`core/rate_limit.py`).
- **Development-Only Flags Protected:** `DEV_EXPOSE_INVITATION_TOKEN` and `DEV_ALLOW_SELF_EMAIL_VERIFICATION` default to `false` and cannot take effect when `debug_enabled` is `false` (staging/production).
- **Token & Password Hygiene:** Passwords are hashed with Argon2id, invitation tokens are stored as SHA-256 hashes, and API documentation (`/docs`, `/redoc`, `/openapi.json`) is disabled when `debug_enabled` is `false`.
- **RBAC & Tenant Isolation:** Permissions are evaluated server-side per organization membership; frontend route guards are strictly UX conveniences.
- **Private Attachments:** Uploaded files are written outside the web root under `ATTACHMENT_STORAGE_ROOT` (`var/private/attachments`) with size-limit middleware (`AttachmentUploadBodyLimitMiddleware`).

---

## 16. Current Limitations and Future Improvements

Based on the current codebase state:
1. **Email Delivery Not Wired:** Outbound SMTP/transactional email delivery for invitations and email verification is not connected; local development relies on explicit opt-in `DEV_EXPOSE_INVITATION_TOKEN` and `DEV_ALLOW_SELF_EMAIL_VERIFICATION` flags.
2. **Attachment List & Delete Endpoints Absent:** Requests support attachment upload and authorized UUID-based download, but listing or deleting attachments via dedicated endpoints is not yet implemented.
3. **Malware Scanning Disabled by Default:** `ATTACHMENT_SCANNER_BACKEND` defaults to `disabled` and requires an external ClamAV daemon when enabled.
4. **Docker Packaging Unverified:** `Dockerfile`s, `nginx.conf`, and `docker-compose.prod.yml` are prepared in the repository but have not been built or runtime-tested locally.
5. **Client Token Storage:** The frontend currently stores the JWT access token in `localStorage` rather than `HttpOnly` cookies with refresh token rotation.
6. **Live Authenticated Browser QA:** End-to-end interactive browser verification across all authenticated portals and breakpoints has not been completed in full.

---

## 17. Contributing

1. Create a feature branch from the main repository branch.
2. Keep frontend code in JavaScript/JSX using the existing Tailwind Deep Ocean + Vibrant Aqua tokens and reusable primitives under `frontend/src/components/ui/`.
3. Keep backend changes modular within `backend/app/modules/` and include Alembic migrations for any schema changes.
4. Add or update unit tests in `backend/tests/` and verify `npm run build` succeeds in `frontend/`.
5. Never commit `.env` files, database dumps, private attachments, or credentials.

---

## 18. License

No `LICENSE` file is currently included in this repository, and a software license has not yet been selected.

---

## 19. Project Status

WorkFlowX has completed core backend domain modules, database migrations, the four-portal React/JSX frontend, role-scoped analytics dashboards, the **Deep Ocean + Vibrant Aqua** UI redesign, and repository safety preparation for Git initialization. Prepared Docker/Nginx deployment configs and automated test suites are present in the repository; Docker runtime verification and full production deployment remain pending.
