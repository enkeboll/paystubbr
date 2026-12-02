# Paystubr

Personal & household compensation intelligence platform. Ingests digital and scanned paystubs, syncs directly from payroll providers (**ADP**, **Rippling**, **Sequoia**), imputes missing history and audits discrepancies from **IRS Form W-2s**, validates employee identity across **legal name changes**, supports **revocable multi-account household sharing**, and analyzes realized compensation, taxes (withheld vs. settled 1040), and healthcare/retirement benefits adjusted for **BLS CPI-U inflation** and **BEA Metro/State Cost of Living (RPP)**.

---

## Architecture Highlights

- **Frontend**: Svelte 5 + SvelteKit (`@sveltejs/adapter-node` SSR), Tailwind CSS, native `<dialog>` & WebAuthn Passkeys, custom interactive SVG charts (Stacked Comp Trajectory, Paycheck Sankey Waterfall, Effective Tax Burden).
- **Backend API**: Python 3.12 + FastAPI + Strawberry GraphQL (HTTP queries/mutations, multipart uploads, and `graphql-ws` live WebSocket subscriptions).
- **Database & Multi-Tenant Security**: PostgreSQL 16 with **Row-Level Security (RLS)** enforced per transaction (`app.current_user_id`), plus **per-user AES-256-GCM envelope encryption** over a pluggable vault (`LocalVault` on NAS disk today; `S3Vault` for AWS S3 / Cloudflare R2 later).
- **Background Orchestration**: PostgreSQL-native **`Procrastinate`** task queues (`default` for OCR/PDF/W-2/CPI jobs and `playwright` with bounded concurrency for Chromium portal syncs) + PostgreSQL **`LISTEN/NOTIFY`** event pub/sub (zero Redis container required).
- **Ingress & Deployment**: Single-port Caddy reverse proxy (`:8080`) for local Docker and **Synology NAS** (`x86_64` + `arm64` multi-arch images built & pushed to `ghcr.io` on every push to `main`).

---

## Quick Start

### 1. Native Local Development (macOS / Linux)
Requires `uv`, `node` (v22+), `tesseract`, `poppler`, and Docker (for Postgres 16—or point `DATABASE_URL` to local Homebrew Postgres):

```bash
make generate-keys   # Creates .env with fresh 256-bit VAULT_MASTER_KEY & SESSION_SECRET_KEY
make install         # Installs Python (uv) and SvelteKit (npm) dependencies
make dev             # Starts Postgres 16, runs Alembic migrations, API (:8000), Worker, and SvelteKit (:5173)
```

On first launch in `INVITE_ONLY` mode, sign up using the `BOOTSTRAP_INVITE_CODE` in `.env` (default: `paystubr-local-bootstrap`).

### 2. Full Local Docker Stack
Runs the complete multi-container production topology behind Caddy on `http://localhost:8080`:

```bash
make docker-local
```

### 3. Deploying to Synology NAS (Container Manager)
1. Push repository to GitHub `main` — `.github/workflows/docker-publish.yml` builds multi-arch (`linux/amd64,linux/arm64`) images and pushes to `ghcr.io/<your-github-username>/paystubr-{api,worker-playwright,frontend}:latest`.
2. On your Synology NAS, create persistent folders:
   ```bash
   mkdir -p /volume1/docker/paystubr/{pgdata,vault,backups,caddy}
   ```
3. Copy `deploy/docker-compose.synology.yml`, `deploy/Caddyfile`, and a configured `.env` to `/volume1/docker/paystubr/`, then deploy via **Synology Container Manager -> Project** (or `docker compose --env-file .env -f docker-compose.synology.yml up -d`).
   - Add `--profile autoupdate` to enable **Watchtower** automatic image updates from `ghcr.io`.
   - Point Synology Reverse Proxy, Cloudflare Tunnel, or Tailscale at `http://<nas-ip>:8080` (enable WebSocket headers).
