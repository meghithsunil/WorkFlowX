# WorkFlowX Production Deployment Guide

This guide documents the production packaging files created for WorkFlowX. It does **not** include a local MySQL container — the database must be provisioned and managed externally.

## 1. Architecture Overview

- **`frontend`** (`frontend/Dockerfile`, `frontend/nginx.conf`): Multi-stage build serving Vite `dist/` assets over Nginx on port `80`. Proxies `/api/` and `/health` to the internal `backend` service (same-origin, no CORS required) and provides SPA fallback for `/login`, `/admin/login`, `/super-admin/login`, and `/platform`.
- **`backend`** (`backend/Dockerfile`): Python 3.12-slim running FastAPI + Uvicorn as non-root user `workflowx` (UID `10001`). Port `8000` is internal only (`expose`, not published).
- **`redis`**: Redis 7 Alpine with password authentication and AOF persistence, backing `slowapi` rate limiting.
- **External MySQL 8.0**: Managed separately (InnoDB, `utf8mb4`, TLS enabled).

## 2. Required Environment Variables

Copy `.env.production.example` to `.env.production` on the deployment host and fill in real values (never commit `.env.production`):

| Variable | Purpose |
|---|---|
| `ENVIRONMENT` | Must be `production` |
| `DEBUG` | Must be `false` |
| `WORKFLOWX_DISABLE_DOTENV` | Set to `1` so containers ignore `.env` files |
| `DATABASE_URL` | External MySQL 8.0 URL using a least-privilege DML-only runtime account |
| `JWT_SECRET_KEY` | Random secret ≥ 32 UTF-8 bytes (`secrets.token_urlsafe(48)`) |
| `REDIS_PASSWORD` | Strong unique password for the Redis service |
| `RATE_LIMIT_STORAGE_URI` | Redis URI used by `slowapi` (required outside local/test) |
| `ATTACHMENT_STORAGE_ROOT` | Container path backed by persistent private volume |
| `ATTACHMENT_SCANNER_BACKEND` | `disabled` or `clamav` (if `clamav`, set `ATTACHMENT_CLAMAV_HOST`) |
| `SMTP_*` | Placeholders for future transactional email integration |

## 3. External MySQL 8.0 Setup & Migrations

1. Provision MySQL 8.0 with InnoDB, `utf8mb4`, TLS required, binary logging enabled (`ROW`), and automated daily backups.
2. Create **separate** database accounts:
   - Migration account: DDL + trigger privileges scoped to the application database only.
   - Runtime account: `SELECT`, `INSERT`, `UPDATE`, `DELETE` scoped to the application database only.
3. Run Alembic migrations as a dedicated release step **before** starting/updating the backend:
   ```bash
   docker compose -f docker-compose.prod.yml run --rm \
     -e DATABASE_URL="mysql+pymysql://MIGRATION_USER:PASS@DB_HOST:3306/DB_NAME?charset=utf8mb4" \
     backend alembic upgrade head
   ```

## 4. Build & Startup Commands

```bash
# Build images
docker compose -f docker-compose.prod.yml build

# Start Redis, Backend, and Frontend/Nginx
docker compose -f docker-compose.prod.yml --env-file .env.production up -d

# Check status and logs
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs -f backend frontend redis
```

## 5. HTTPS / Domain Configuration

Terminate TLS in front of the `frontend` Nginx container using a managed load balancer, Caddy, or host-level Nginx with Let's Encrypt certificates:
- Redirect HTTP (`80`) → HTTPS (`443`).
- Forward `X-Forwarded-Proto: https` and `X-Forwarded-For`.
- Enable `Strict-Transport-Security: max-age=31536000; includeSubDomains` at the TLS edge.

## 6. Persistent Private Attachment Storage

- `docker-compose.prod.yml` mounts `attachments_data` at `/app/var/private/attachments` (owned by UID `10001`).
- Never serve `/app/var/private/attachments` directly through Nginx.
- For multi-instance deployments, replace the local Docker volume with shared object storage (S3/GCS/Azure Blob).
- Enable ClamAV (`ATTACHMENT_SCANNER_BACKEND=clamav`) before allowing untrusted uploads in production.

## 7. Health Checks & Monitoring

- **Backend**: `GET /health` → HTTP `200` `{"status":"ok","database":"connected"}` (returns `503` if MySQL is unreachable).
- **Frontend/Proxy**: `GET /health` proxies directly to the backend health check.
- **Redis**: `redis-cli ping` healthcheck inside the Compose network.
- Configure external uptime monitoring and log aggregation for container stdout/stderr.

## 8. Backup & Recovery

- Enable automated daily MySQL snapshots plus binlog point-in-time recovery (PITR).
- Periodically back up the `attachments_data` Docker volume to encrypted off-host storage.
- Document and test restore drills into an isolated staging database before relying on backups.

## 9. Remaining Prerequisites Before First Production Launch

- Install Docker Engine / Compose on the target deployment host.
- Provision external MySQL 8.0 and TLS certificates/domain.
- Wire a production SMTP/transactional email provider for user verification and invitations.
- Optional: Add a ClamAV sidecar container if accepting user file uploads.
- Complete interactive browser QA across all 4 portals and `360px–1440px` viewports.
