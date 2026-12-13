# Web UI (`webui/`)

## Overview

The Web UI provides a browser-based management console for the Raspberry Pi Wi-Fi Router. It runs as an **unprivileged** FastAPI service (`router-web`) serving both:

1. A pre-built React + TypeScript + Tailwind CSS SPA (`webui/static/`), and
2. A session-authenticated REST API (`/api/*`) backed by the privileged Config Manager daemon over the local Unix domain socket (`manager.ManagerClient`).

Node.js is **only** needed on the development machine to build `webui/frontend/` into `webui/static/`. The Raspberry Pi runs Python only.

---

## Local Development (Windows / macOS / Linux)

### 1. Install dependencies

```bash
# Python backend (inside .venv)
.venv/Scripts/python -m pip install -r scripts/requirements-dev.txt

# Frontend
cd webui/frontend
npm install
```

### 2. Run fake manager + FastAPI backend

```bash
.venv/Scripts/python scripts/dev.py
```

This starts:
- FakeAdapter Config Manager on `tcp://127.0.0.1:9999` (state in `.dev-state/manager/`)
- FastAPI Web UI backend on `http://127.0.0.1:8000` (auth state in `.dev-state/web/`)

### 3. Run Vite dev server (HMR) or build static bundle

```bash
# Live reload dev server (proxies /api -> http://127.0.0.1:8000)
npm --prefix webui/frontend run dev

# Or build production static assets served directly by FastAPI on :8000
npm --prefix webui/frontend run build
```

---

## Raspberry Pi Deployment

1. Build and sync to the Pi (uploads `webui/static/` without needing Node.js on the Pi):
   ```bash
   python scripts/sync_pi.py pi@192.168.2.2 --build-ui --install-deps
   ```
2. Ensure the `router-web` user/group exists (socket permissions on `/run/rpi-router/manager.sock` are `root:router-web 0660`):
   ```bash
   sudo useradd --system --no-create-home --shell /usr/sbin/nologin router-web
   ```
3. Install and enable the systemd unit (`system/rpi-router-webui.service` binds TCP port 80 directly via `CAP_NET_BIND_SERVICE`):
   ```bash
   sudo install -m 0644 system/rpi-router-webui.service /etc/systemd/system/rpi-router-webui.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now rpi-router-webui.service
   ```

---

## Authentication & Recovery

- **Default login:** `admin` on first boot (or immediately after Factory Reset). The Quick Setup Wizard prompts for a new admin password (minimum 8 characters).
- **Storage:** Salted `scrypt` hash stored in `/var/lib/rpi-router-web/auth.json` (`0600`, owned by `router-web`).
- **Sessions & CSRF:** `HttpOnly; SameSite=Lax` session cookie with sliding expiration (`RPI_WEB_SESSION_TTL`, default `86400s`), per-IP login failure backoff, and same-origin / `X-Requested-With` CSRF enforcement on all `POST` endpoints.
- **Factory Reset:** Triggering Factory Reset from the UI resets both the Config Manager (`config/default.json`) and the Web UI admin password back to `admin`, invalidating active sessions.
- **Password Recovery over SSH:**
  ```bash
  sudo -u router-web /opt/rpi-wifi-router/.venv/bin/python -m webui reset-password
  ```

---

## REST API Summary

| Method & Path | Auth | Description |
|---|---|---|
| `GET /api/auth/me` | Public | Returns `{authenticated, username, password_is_default}` |
| `POST /api/auth/login` | Public + CSRF | Signs in and sets `HttpOnly` session cookie |
| `POST /api/auth/logout` | Session + CSRF | Clears current session |
| `POST /api/auth/password` | Session + CSRF | Changes admin password and rotates session |
| `GET /api/status` | Session | Live network, Wi-Fi, DHCP, client, service, and `pending_confirm` status |
| `GET /api/capabilities` | Session | Supported modes, features, countries, and allowed Wi-Fi channels |
| `GET /api/config` | Session | Current masked configuration (`psk_set: true`) and setup flags |
| `POST /api/config/validate` | Session + CSRF | Dry-validates a merge patch or replacement document |
| `POST /api/config/apply` | Session + CSRF | Applies patch (`actor="webui:admin"`) |
| `POST /api/config/confirm` | Session + CSRF | Confirms a pending risky change |
| `POST /api/config/rollback` | Session + CSRF | Immediately rolls back a pending change |
| `POST /api/config/reset` | Session + CSRF | Immediate factory reset + resets admin password |
| `GET /api/history` | Session | Lists retained configuration snapshots |
| `GET /api/history/{id}` | Session | Returns metadata and masked config for a snapshot |
| `POST /api/history/{id}/rollback` | Session + CSRF | Restores a historical snapshot (with commit-confirm if risky) |
| `GET /api/audit` | Session | Lists recent audit log entries |
