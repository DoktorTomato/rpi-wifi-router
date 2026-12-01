# scripts

**Temporary** dev helpers until the config manager (`manager/`) exists.

- `render.py` — checks `config/`, fills `templates/` and writes the result to `build/out/`. Needs no Pi. `--check` only validates.
- `deploy.sh <user@host>` — runs `render.py`, uploads the result to an already-prepared Pi (see `build/desc.md`), checks it, installs it and restarts the services. No rollback; that is the manager's job.
- `requirements.txt` — `python3 -m venv .venv && .venv/bin/pip install -r scripts/requirements.txt`
