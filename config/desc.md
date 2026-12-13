# config

The router's settings: one JSON document with a profile per mode and `active_mode` to pick one.

- `default.json` — factory defaults, a complete valid config (AP `RPi-Router-Setup`, passphrase `rpi-router-setup`).
- `schema.json` — structure of the document. Cross-field rules are in `manager/rules.py`.
- `local.json` — **not in git, development only**. Merged over `default.json` by `scripts/render.py`:

```json
{"profiles": {"router": {"wan_ssh": true, "wifi": {"passphrase": "8 to 63 characters"}}}}
```

On a live router the running config will be stored by the manager in SQLite (not implemented yet).
