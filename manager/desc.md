# manager

Core logic of the router. So far only the pure part, which never touches the system:

`migrate` → `validate` (`schema_validator` + `rules`) → `derive` → `render` → `plan`

`files.py` lists every template: which modes use it, which service it belongs to and its permissions.

Not written yet: storage, apply and rollback, API, status.

Tests (from the repo root): `pip install -r scripts/requirements-dev.txt && pytest`.
After an intended template change, run `UPDATE_GOLDEN=1 pytest` and review the diff in `tests/golden/`.
