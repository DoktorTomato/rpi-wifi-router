# Config Manager IPC API

## Overview

The Config Manager runs as a privileged (`root`) background daemon that owns all router configuration, service files, and OS-level network state. Unprivileged clients — primarily the Web UI backend (FastAPI, running under `router-web`) and the CLI — communicate with it over a local Unix domain socket.

### Transport & Paths

- **Protocol:** JSON-RPC 2.0, newline-delimited JSON (one request/response per line).
- **Authorization:** enforced by Unix socket permissions (`root:router-web`, mode `0660`). User authentication and sessions belong to the Web UI backend.
- **Python client:** `manager.ManagerClient` (from `manager.ipc.client`) provides an async wrapper around every method below, opening a fresh local socket per call so read-only calls (`status.get`, `config.validate`) run concurrently with an in-flight `config.apply`.

| Resource | Default (Raspberry Pi) | Environment Override |
|---|---|---|
| Unix socket | `/run/rpi-router/manager.sock` | `RPI_ROUTER_SOCKET` |
| SQLite database | `/var/lib/rpi-router/state.db` | `RPI_ROUTER_DB` |
| Factory reset flag | `/boot/firmware/factory-reset` | `RPI_ROUTER_RESET_FLAG` |
| Local dev directory | `--state-dir <path>` | `RPI_ROUTER_STATE_DIR` |

### Core Rules

- **Secrets:** Wi-Fi passphrases are stored only in the root-owned SQLite database (`0600`) and are never returned by the API. Read endpoints replace `passphrase` with `"psk_set": true`.
- **Patching:** `config.validate` and `config.apply` accept a JSON Merge Patch (RFC 7386) by default. Omitting `passphrase` keeps the stored secret; passing `replace: true` replaces the entire document while still preserving omitted passphrases.
- **Concurrency:** Read-only endpoints run concurrently. Mutating endpoints (`apply`, `confirm`, `rollback`, `reset`, `history.rollback`) are mutually exclusive — concurrent mutations fail immediately with `BUSY`.
- **Commit-confirm:** Changes affecting the management path (`active_mode`, Wi-Fi, LAN IP/subnet, WAN, `wan_ssh`, bridge management, or bridge hostname) enter `pending_confirm` for `shared.confirm_timeout` seconds (default `180`). If not confirmed in time, the daemon automatically rolls back to the previous snapshot. On DFS Wi-Fi channels, the confirm timer starts only after the AP becomes operational.

---

## API Endpoints (JSON-RPC Methods)

### Configuration

#### `config.get` (`client.get_config()`)
Returns the currently active configuration (with secrets masked) and setup wizard status.
- **Parameters:** none.
- **Returns:**
  - `version` (int) — active snapshot ID.
  - `config` (object) — masked config document (`schema_version`, `active_mode`, `shared`, `profiles`).
  - `setup_completed` (bool) — whether Quick Setup Wizard has been completed.
  - `using_default_passphrase` (bool) — whether the active profile still uses the factory default passphrase.
  - `needs_setup` (bool) — `true` if setup is incomplete or the default passphrase is still in use.

#### `config.validate` (`client.validate(patch, replace=False)`)
Dry-validates a patch or replacement document against the JSON Schema, semantic rules, and hardware capabilities without modifying state.
- **Parameters:**
  - `patch` (object, required) — JSON Merge Patch or full document.
  - `replace` (bool, optional, default `false`) — treat `patch` as a full replacement.
- **Returns:**
  - `valid` (bool) — whether the resulting config can be applied.
  - `problems` (list of `{path, message}`) — validation errors (never quotes secret values).
  - `changed` (bool) — whether any managed system file would change.
  - `risky` (list of strings) — risky categories that would trigger commit-confirm (e.g. `["mode"]`, `["wifi"]`).
  - `waits_for_dfs` (bool) — whether applying would wait for DFS radar detection before starting the confirm timer.

#### `config.apply` (`client.apply(patch, replace=False, complete_setup=False, actor=None, reason=None)`)
Validates, dry-checks (`nft -c`, `dnsmasq --test`), installs files, restarts only affected services, and runs a local health check. Blocks until apply and health check finish. Fails with `PENDING_CONFIRM` if another risky change is awaiting confirmation.
- **Parameters:**
  - `patch` (object, required) — JSON Merge Patch or full document.
  - `replace` (bool, optional, default `false`) — full document replacement.
  - `complete_setup` (bool, optional, default `false`) — marks `setup_completed = true` (reverted if rolled back).
  - `actor` (string, optional) — initiator recorded in snapshot metadata and audit log (e.g. `"webui:admin"`).
  - `reason` (string, optional) — human-readable note for history and audit log.
- **Returns:**
  - `status` — `"no_changes"`, `"committed"`, or `"pending_confirm"`.
  - `version` (int) — resulting snapshot ID.
  - `risky` (list of strings) — triggered risk categories.
  - `waits_for_dfs` (bool).
  - `confirm_token` (string or null) — token required by `config.confirm` when `pending_confirm`.
  - `expires_at` (ISO-8601 UTC string or null) — automatic rollback deadline.
  - `remaining_seconds` (int or null) — seconds left to confirm.

#### `config.confirm` (`client.confirm(token, actor=None)`)
Confirms a pending risky change, cancels the rollback timer, and promotes the new snapshot to `last_known_good`.
- **Parameters:**
  - `token` (string, required) — token returned by `config.apply` or `status.get`.
  - `actor` (string, optional) — recorded in audit log.
- **Returns:** `status` (`"committed"`), `version` (int).

#### `config.rollback` (`client.rollback(actor=None, reason=None)`)
Immediately reverts an active `pending_confirm` change without waiting for the timer to expire. Restores files, services, and previous `setup_completed` state.
- **Parameters:** `actor` (string, optional), `reason` (string, optional).
- **Returns:** `status` (`"rolled_back"`), `version` (int, restored snapshot ID).

#### `config.reset` (`client.reset(actor=None, reason=None)`)
Performs an immediate factory reset to `config/default.json` without commit-confirm. Cancels any active `pending_confirm`, resets `setup_completed` to `false`, and sets the new default snapshot as `last_known_good`.
- **Parameters:** `actor` (string, optional), `reason` (string, optional).
- **Returns:** `status` (`"reset"`), `version` (int).

---

### History & Audit

#### `history.list` (`client.list_history(limit=10)`)
Lists stored configuration snapshots (newest first). Retention keeps the latest 10 snapshots and never prunes `current`, `last_known_good`, or snapshots referenced by `pending_confirm`.
- **Parameters:** `limit` (int, optional, default `10`, range `1–100`).
- **Returns:** `snapshots` — list of `{id, created_at, active_mode, is_current, is_lkg, actor, reason}`.

#### `history.get` (`client.get_history(snapshot_id)`)
Returns metadata and the masked configuration document for a specific snapshot.
- **Parameters:** `id` (int, required).
- **Returns:** `{id, created_at, active_mode, is_current, is_lkg, actor, reason, config}`.

#### `history.rollback` (`client.rollback_history(snapshot_id, actor=None, reason=None)`)
Restores a historical snapshot (including its stored passphrases from SQLite) through the normal `config.apply` pipeline. Risky rollbacks require commit-confirm just like any other risky change.
- **Parameters:** `id` (int, required), `actor` (string, optional), `reason` (string, optional).
- **Returns:** same structure as `config.apply`.

#### `audit.list` (`client.list_audit(limit=50)`)
Lists recent configuration actions and recovery events (newest first).
- **Parameters:** `limit` (int, optional, default `50`, range `1–500`).
- **Returns:** `entries` — list of `{id, timestamp, action, actor, reason, result, details}`.

---

### Status & Capabilities

#### `status.get` (`client.status()`)
Collects a read-only snapshot of live network, Wi-Fi, DHCP, service, and manager state (designed for UI polling).
- **Parameters:** none.
- **Returns:**
  - `mode` — active mode (`"router"` or `"bridge"`).
  - `config_version` (int) — current snapshot ID.
  - `apply_state` — `"idle"`, `"validating"`, `"rendering"`, `"applying"`, `"pending_confirm"`, `"rolling_back"`, or `"failed"`.
  - `pending_confirm` — `null` or `{token, expires_at, remaining_seconds, risky, target_version, waits_for_dfs}`.
  - `needs_setup`, `setup_completed`, `using_default_passphrase` (bool).
  - `uptime_seconds` (int).
  - `wan` — passive upstream state `{interface, has_ip, address, has_default_route, gateway}` (no external pings).
  - `interfaces` — list of `{name, state, mac, ipv4, speed_mbps, rx_bytes, tx_bytes}` for `eth0`, `wlan0`, `br0`, etc.
  - `wifi` — `{interface, ssid, band, channel, dfs, state, stations}` where each station has `{mac, signal_dbm, rx_bytes, tx_bytes, connected_seconds}`.
  - `uplink` — station mode only (otherwise `null`): `{connected}`, plus `{bssid, ssid, frequency_mhz, signal_dbm}` when connected to the upstream Wi-Fi.
  - `warnings` — list of strings; e.g. when the upstream subnet overlaps the LAN (station mode) or the IoT subnet (router mode), or when IoT isolation is enabled but not active.
  - `iot` — `{enabled, enforced}`. `enforced` is true only when the Wi-Fi chip reports client isolation and the firewall has its device sets.
  - `dhcp_leases` — list of `{mac, ip, hostname, expires_at}` (empty in bridge mode).
  - `clients` — Wi-Fi stations and DHCP leases merged by MAC: `{mac, ip, hostname, connected_wifi, signal_dbm, lease_expires_at, segment}`. `segment` is `"main"` or `"iot"` by the password the device used; `null` when IoT is off, the device is not connected, or it is not identified yet (it has no network access until then). In station mode only DHCP leases (wired clients on `eth0`).
  - `services` — map of systemd states for `hostapd`, `dnsmasq`, `nftables`, and `NetworkManager`.

#### `capabilities.get` (`client.capabilities(country=None)`)
Reports which modes, features, and Wi-Fi channels are supported by the current software and hardware so the UI can dynamically enable/disable controls.
- **Parameters:** `country` (string, optional; defaults to `shared.country` of the active config).
- **Returns:**
  - `modes` — support flag and optional reason for `router`, `bridge`, and `station`.
  - `features` — support flag and optional reason for `iot`.
  - `wifi` — `{ap, dfs, countries, country, channels}` where `channels` lists `{channel, dfs, allowed}` per band (`"2.4"` and `"5"`).

#### `wifi.scan` (`client.scan_wifi()`)
Lists nearby Wi-Fi networks for choosing the station-mode uplink. Exclusive like `config.apply` (`BUSY` while an apply runs).
In router and bridge mode a temporary client interface is added next to the access point; the radio briefly leaves the AP's channel, so the Pi's own Wi-Fi clients may notice a short hiccup.
- **Parameters:** none.
- **Returns:** `{networks: [{ssid, channel, signal, security}]}`, strongest first, one entry per SSID, hidden networks omitted. `security` is `wpa2-psk`, `wpa3-sae` or `open`.
- **Web UI:** `POST /api/wifi/scan` (authenticated, CSRF-protected).

---

## Errors

All domain errors return a JSON-RPC error object containing `data.error_type`, which `ManagerClient` converts into typed exceptions from `manager.errors`:

| `error_type` | Code | Client Exception | Meaning |
|---|---|---|---|
| `VALIDATION_ERROR` | `-32001` | `ValidationError` | Schema or semantic rule violation (`data.problems`) |
| `BUSY` | `-32002` | `BusyError` | Another mutating operation is already running |
| `PENDING_CONFIRM` | `-32003` | `PendingConfirmError` | A risky change is awaiting confirmation; confirm or rollback first |
| `NO_PENDING_CONFIRM` | `-32004` | `NoPendingConfirmError` | `confirm` or `rollback` called with no active pending change |
| `INVALID_TOKEN` | `-32005` | `InvalidTokenError` | Provided confirmation token does not match |
| `NOT_FOUND` | `-32006` | `NotFoundError` | Requested snapshot ID does not exist |
| `APPLY_FAILED` | `-32007` | `ApplyError` | Dry-check, apply, DFS wait, or health check failed (`data.stage`, `data.rolled_back`) |

Standard JSON-RPC protocol errors (`-32700` Parse error, `-32600` Invalid Request, `-32601` Method not found, `-32602` Invalid params, `-32603` Internal error) map to `ManagerError`. Transport issues map to `ManagerConnectionError` and `ManagerTimeoutError`.

---

## Commit-Confirm UI Flow

1. Call `config.validate` before applying so the UI can warn the user if `risky` is non-empty.
2. Call `config.apply`. If a Wi-Fi or LAN IP change drops the browser's HTTP connection, the user reconnects to the new network/address.
3. Poll `status.get`. Whenever `pending_confirm` is non-null, show a countdown banner using `remaining_seconds` with **Confirm** (`config.confirm` using `pending_confirm.token`) and **Rollback** (`config.rollback`) actions.
4. If the user does not confirm before `expires_at`, the daemon automatically restores the previous snapshot and `pending_confirm` returns to `null`.
