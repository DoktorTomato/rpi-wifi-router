# scripts

**Temporary** dev helpers until the config manager can apply changes itself.

- `render.py` — validates the config and writes the files for the active mode to `build/out/`. Needs no Pi. `--check` only validates.
- `deploy.sh <user@host>` — renders, uploads to an already-prepared Pi (see `build/desc.md`), checks, installs and restarts the services. Router mode only, no rollback, the hostname is not changed. Refuses to close SSH from the WAN side unless `ALLOW_NO_WAN_SSH=1`.
- `requirements.txt` — `python3 -m venv .venv && .venv/bin/pip install -r scripts/requirements.txt`
- `requirements-dev.txt` — adds the test tools.
