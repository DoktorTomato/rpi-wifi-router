# config

The router's settings. Every file the Pi needs is generated from one config.

There are three kinds of config. Keep them apart:

| What | Where | Who changes it |
|---|---|---|
| **Factory defaults** | `config/default.json` here, later baked into the image | Nobody at runtime. Factory reset copies it. |
| **Running config** (the source of truth on a live router) | on the Pi, owned by the manager (e.g. `/etc/rpi-router/config.json`) | The manager, when the UI/API saves settings |
| **Wi-Fi passphrase** (a secret) | not in git | See the open decision below |

- `default.json` — factory defaults for Router/AP mode. It has no passphrase, so on its own it does **not** pass `schema.json`: the schema describes a complete config that can be applied.
- `schema.json` — the shapes the config must have (v0 draft; agree changes with the team). It does not hold every rule: see its `description` for the checks only the manager can do. The manager's validation is the authority; the UI may use the schema for early hints.
- `local.json` — **not in git, development only**. Merged over `default.json` by `scripts/render.py` to stand in for the running config:
  `{"wifi": {"passphrase": "8 to 63 characters"}}`

