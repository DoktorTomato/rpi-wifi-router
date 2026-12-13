# Config Manager IPC API (`manager/`)

Контракт локального API між привілейованим демоном `manager` (`root`) та непривілейованим Web UI бекендом (**FastAPI**, користувач `router-web`).

## 1. Транспорт і шляхи

- **Протокол:** JSON-RPC 2.0, **NDJSON** (один JSON-об'єкт на рядок `\n`) поверх Unix domain socket.
- **Авторизація:** права сокета `root:router-web 0660`. Логін і сесії користувачів — зона відповідальності Web UI бекенду.

| Ресурс | Дефолт на RPi | Env-змінна |
|---|---|---|
| Unix-сокет | `/run/rpi-router/manager.sock` | `RPI_ROUTER_SOCKET` |
| SQLite БД | `/var/lib/rpi-router/state.db` | `RPI_ROUTER_DB` |
| Factory reset flag | `/boot/firmware/factory-reset` | `RPI_ROUTER_RESET_FLAG` |
| Локальна тека (dev) | `--state-dir <dir>` | `RPI_ROUTER_STATE_DIR` |

Запуск демона на RPi:
```bash
python -m manager serve --boot
```

Локальний запуск із fake-адаптером (для розробки/перевірки без Pi):
```bash
python -m manager --state-dir ./var --tcp 127.0.0.1:8765 serve --boot --fake
```

## 2. Використання з FastAPI (`ManagerClient`)

`manager.client.ManagerClient` — асинхронний клієнт без додаткових залежностей. Кожен виклик відкриває власне локальне з'єднання, тому `status()` і `validate()` виконуються паралельно з тривалим `apply()`, а рестарт демона не ламає FastAPI.

```python
from fastapi import FastAPI, HTTPException
from manager.client import ManagerClient
from manager.errors import (
    ApplyError,
    BusyError,
    InvalidTokenError,
    NoPendingConfirmError,
    NotFoundError,
    PendingConfirmError,
    ValidationError,
)

app = FastAPI()
manager = ManagerClient()  # бере /run/rpi-router/manager.sock або RPI_ROUTER_SOCKET

@app.get("/api/status")
async def get_status():
    return await manager.status()

@app.get("/api/capabilities")
async def get_capabilities(country: str | None = None):
    return await manager.capabilities(country=country)

@app.get("/api/config")
async def get_config():
    return await manager.get_config()

@app.post("/api/config/validate")
async def validate_config(patch: dict, replace: bool = False):
    return await manager.validate(patch, replace=replace)

@app.post("/api/config/apply")
async def apply_config(patch: dict, complete_setup: bool = False):
    try:
        return await manager.apply(
            patch,
            complete_setup=complete_setup,
            actor="webui:admin",
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=[p.to_dict() for p in exc.problems])
    except (BusyError, PendingConfirmError) as exc:
        raise HTTPException(status_code=409, detail=exc.to_rpc_error())
    except ApplyError as exc:
        raise HTTPException(status_code=500, detail=exc.to_rpc_error())

@app.post("/api/config/confirm")
async def confirm_config(token: str):
    try:
        return await manager.confirm(token, actor="webui:admin")
    except (NoPendingConfirmError, InvalidTokenError) as exc:
        raise HTTPException(status_code=409, detail=exc.to_rpc_error())
```

## 3. Секрети та JSON Merge Patch

- `config.get` та `history.get` **ніколи** не повертають `wifi.passphrase` — натомість у кожному `profiles.<mode>.wifi` повертається `"psk_set": true`.
- `config.validate` та `config.apply` за замовчуванням приймають **JSON Merge Patch (RFC 7386)**:
  - Якщо `passphrase` не передано в патчі — зберігається поточний пароль із БД.
  - Якщо клієнт випадково повернув `"psk_set": true` у патчі чи при `replace: true` — маркер ігнорується автоматично.
  - Щоб змінити пароль, передайте нове поле `"passphrase": "..."` (8–63 ASCII-символи).

## 4. Методи JSON-RPC 2.0

### `config.get`
Параметри: `{}` (або без `params`).

Відповідь:
```json
{
  "version": 1,
  "config": { "schema_version": 1, "active_mode": "router", "shared": {}, "profiles": {} },
  "setup_completed": false,
  "using_default_passphrase": true,
  "needs_setup": true
}
```

### `config.validate`
Параметри: `{"patch": {...}, "replace": false}`.

Відповідь:
```json
{
  "valid": true,
  "problems": [],
  "changed": true,
  "risky": ["wifi"],
  "waits_for_dfs": false
}
```
При невалідному патчі `valid: false`, `problems: [{"path": "profiles.router.wifi.channel", "message": "..."}]`.

### `config.apply`
Параметри:
```json
{
  "patch": { "active_mode": "bridge" },
  "replace": false,
  "complete_setup": false,
  "actor": "webui:admin",
  "reason": "Switch to bridge mode"
}
```
Чекає завершення dry-check (`nft -c`, `dnsmasq --test`), застосування, очікування AP (якщо DFS) та health check.

Відповідь:
```json
{
  "status": "pending_confirm",
  "version": 2,
  "risky": ["mode"],
  "waits_for_dfs": false,
  "confirm_token": "8f3c...",
  "expires_at": "2026-12-13T18:01:00Z",
  "remaining_seconds": 60
}
```
Можливі `status`: `"no_changes"`, `"committed"`, `"pending_confirm"`.

### `config.confirm`
Параметри: `{"token": "8f3c...", "actor": "webui:admin"}`.

Відповідь: `{"status": "committed", "version": 2}`.

### `config.rollback`
Негайно відкочує активний `pending_confirm`.

Параметри: `{"actor": "webui:admin", "reason": "user cancelled"}`.

Відповідь: `{"status": "rolled_back", "version": 1}`.

### `config.reset`
Негайний factory reset на `config/default.json` **без commit-confirm**. Скасовує активний `pending_confirm` і скидає `setup_completed = false`.

Параметри: `{"actor": "webui:admin", "reason": "factory reset"}`.

Відповідь: `{"status": "reset", "version": 3}`.

### `history.list`
Параметри: `{"limit": 10}`.

Відповідь:
```json
{
  "snapshots": [
    {
      "id": 2,
      "created_at": "2026-12-13T18:00:00Z",
      "active_mode": "bridge",
      "is_current": true,
      "is_lkg": true,
      "actor": "webui:admin",
      "reason": "Switch to bridge mode"
    }
  ]
}
```

### `history.get`
Параметри: `{"id": 2}`.

Відповідь: метадані снапшота + замасковане поле `"config"`.

### `history.rollback`
Застосовує збережений снапшот (разом із його паролями з БД) через повний pipeline `apply` (якщо відкат ризикований — повертає `pending_confirm`).

Параметри: `{"id": 1, "actor": "webui:admin", "reason": "restore previous"}`.

### `audit.list`
Параметри: `{"limit": 50}`.

Відповідь:
```json
{
  "entries": [
    {
      "id": 5,
      "timestamp": "2026-12-13T18:00:05Z",
      "action": "apply",
      "actor": "webui:admin",
      "reason": "Switch to bridge mode",
      "result": "pending_confirm",
      "details": { "version": 2, "risky": ["mode"] }
    }
  ]
}
```

### `status.get`
Параметри: `{}`.

Повертає поточний стан роутера:
- `mode`, `config_version`, `apply_state`, `pending_confirm` (`null` або `{token, expires_at, remaining_seconds, risky, target_version, waits_for_dfs}`),
- `needs_setup`, `setup_completed`, `using_default_passphrase`, `uptime_seconds`,
- `wan`: `{interface, has_ip, address, has_default_route, gateway}`,
- `interfaces`: список `{name, state, mac, ipv4, speed_mbps, rx_bytes, tx_bytes}`,
- `wifi`: `{interface, ssid, band, channel, dfs, state, stations: [{mac, signal_dbm, rx_bytes, tx_bytes, connected_seconds}]}`,
- `dhcp_leases`: список `{mac, ip, hostname, expires_at}`,
- `clients`: об'єднання `wifi.stations` + `dhcp_leases` по MAC (`{mac, ip, hostname, connected_wifi, signal_dbm, lease_expires_at}`),
- `services`: `{hostapd, dnsmasq, nftables, NetworkManager}`.

### `capabilities.get`
Параметри: `{"country": "UA"}` (`country` опційний; за замовчуванням береться з поточного конфігу).

Повертає підтримані режими (`router`, `bridge`, `station`), фічі (`iot`) та таблицю Wi-Fi каналів із прапорцями `dfs` і `allowed`.

## 5. Помилки JSON-RPC та винятки клієнта

| `error_type` | Код | Виняток (`manager.errors`) | Причина |
|---|---|---|---|
| `VALIDATION_ERROR` | `-32001` | `ValidationError` | Невалідний конфіг (`data.problems`) |
| `BUSY` | `-32002` | `BusyError` | Вже виконується інший `apply`/`rollback`/`reset` |
| `PENDING_CONFIRM` | `-32003` | `PendingConfirmError` | Активний `pending_confirm` — спочатку підтвердьте або відкотіть |
| `NO_PENDING_CONFIRM` | `-32004` | `NoPendingConfirmError` | Немає активного `pending_confirm` |
| `INVALID_TOKEN` | `-32005` | `InvalidTokenError` | Невірний `confirm_token` |
| `NOT_FOUND` | `-32006` | `NotFoundError` | Снапшот не знайдено |
| `APPLY_FAILED` | `-32007` | `ApplyError` | Збій `dry_check` / `apply` / `dfs_wait` / `health_check` (`data.stage`, `data.rolled_back`) |

## 6. Рекомендований сценарій Commit-Confirm для Web UI

1. Перед натисканням **Apply** UI викликає `config.validate(patch)` — якщо `risky` не порожній, показує попередження, що знадобиться підтвердження протягом `confirm_timeout` с.
2. UI шле `config.apply(patch)`. Якщо клієнтський HTTP-запит обірвався через зміну Wi-Fi / LAN IP, користувач перепідключається до нової мережі/IP.
3. UI опитує `status.get` кожні 1–2 с: якщо `pending_confirm != null`, показує банер із `remaining_seconds` та кнопками **Confirm** (`config.confirm(pending_confirm.token)`) і **Rollback** (`config.rollback()`).
4. Якщо користувач не підтвердив вчасно — демон автоматично повертає попередній снапшот, і `pending_confirm` знову стає `null`.
