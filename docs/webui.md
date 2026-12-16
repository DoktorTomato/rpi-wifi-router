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

## Station Mode (Wi-Fi client)

In Station mode the Pi joins an existing Wi-Fi network as a client on `wlan0` and shares that internet with the
Ethernet port: `eth0` gets its own subnet (default `192.168.77.1/24`) with dnsmasq DHCP/DNS and NAT. There is no access
point in this mode (the radio is busy being a client), and no port forwards.

1. **Network & Mode → Station Profile.** Press **Scan** to list nearby networks (in Router/Bridge mode this briefly
   interrupts the Pi's own Wi-Fi), pick one, type its password, and **Save Station Settings**. Saving an inactive
   profile changes nothing that is running. The password is never sent back to the browser; leaving the field empty keeps it.
2. **Switch to Station Mode.** The Pi stops its access point, so a browser connected over that Wi-Fi loses the page.
3. **Swap the cable:** unplug the internet cable from the Pi's Ethernet port and plug your computer in instead. The
   computer must use DHCP; it gets an address in `192.168.77.0/24`.
4. Open `http://192.168.77.1` and press **Confirm & Keep** before the timer runs out (`confirm_timeout`, 180 s by
   default). Otherwise the Pi switches back to the previous mode by itself.

Changing only the upstream network (SSID, password, security) is not a risky change: it applies without a confirm
prompt, because the management path (the Ethernet LAN) does not change. A wrong password or an out-of-range network
does not fail the apply or the boot; the Dashboard's **Upstream Wi-Fi** card shows "Not connected" and NetworkManager
keeps retrying. If the upstream network's subnet overlaps the LAN subnet, the Dashboard shows a warning: change the LAN subnet.

---

## IoT Isolation (Router mode)

The same Wi-Fi network gets a second password. Devices that join with it get internet and DNS only: no access to the
main network, to other IoT devices (unless you allow it), to this page, or to private networks behind the WAN port.

1. **Network & Mode → Router Profile → IoT Network Isolation.** Turn it on, type an IoT password (it must differ from the
   main one) and save. The access point restarts, so reconnect with the **main** password and press **Confirm & Keep**.
2. Connect each IoT device with the IoT password. It gets an address in `192.168.20.0/24` and an **IoT** label on the
   Dashboard. To move a device between segments, let it forget the network and join with the other password.

**Allow IoT devices to talk to each other** is off by default. Turn it on for smart home devices that control each other
directly, for example a Home Assistant hub on the IoT password. They still cannot reach the main network, this page or
private networks behind the WAN port, but one hacked IoT device could then attack the others. Their traffic goes through
the Pi, so devices that find each other by broadcast or multicast may still not work: use IP addresses. Turning it off
also ends connections that are already open.

The badge shows the live state: **Enforced** means the Wi-Fi chip reports client isolation and the firewall rules are
loaded; **Not active** means one of them is missing, and the Dashboard shows a warning.

Good to know:

- A device that joins is blocked until the manager has seen which password it used, so joining can take a few seconds
  longer. If the manager is not running, new devices get no access at all, and devices that were already identified
  keep the access they had.
- When a new IoT device joins, or a device changes segment, DHCP and DNS restart. This takes a fraction of a second.
- If the Wi-Fi chip refuses isolation at boot (for example after a firmware update), the router tries three times and
  then starts with the IoT segment off instead of running without isolation. The IoT password then stops working and
  the Dashboard says so.
- Main devices can open connections to IoT devices, but not the other way round. All IPv6 from IoT devices is dropped.
- AirPlay, Chromecast and printer discovery may stop working between Wi-Fi devices, because the chip no longer passes
  their broadcasts on.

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
| `GET /api/status` | Session | Live network, Wi-Fi, DHCP, client, service, `pending_confirm`, `iot`, `warnings`, and (Station) `uplink` status |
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
| `POST /api/wifi/scan` | Session + CSRF | Lists nearby Wi-Fi networks for the Station uplink (`{networks: [{ssid, channel, signal, security}]}`) |
