# manager

Core logic and privileged daemon of the router:

- Pure core: `migrate` → `validate` (`schema_validator` + `rules`) → `derive` → `render` → `plan`
- Persistence & secrets: `store.py` (SQLite snapshots, LKG, pending-confirm, audit log), `secrets.py`, `paths.py`
- System execution & recovery: `adapters/` (`LinuxAdapter`, `FakeAdapter`), `apply.py`, `guard.py` (`ConfigManager`), `boot.py`
- Telemetry & capabilities: `status.py`, `capabilities.py`
- IPC & CLI: `api.py` (Unix-socket JSON-RPC 2.0 server), `client.py` (`ManagerClient` for FastAPI), `cli.py` (`python -m manager ...`)

`files.py` lists every template: which modes use it, which service it belongs to and its permissions.

API specification for the Web UI backend: `docs/manager-api.md`.

Tests (from the repo root): `pip install -r scripts/requirements-dev.txt && pytest`.
After an intended template change, run `UPDATE_GOLDEN=1 pytest` and review the diff in `tests/golden/`.
