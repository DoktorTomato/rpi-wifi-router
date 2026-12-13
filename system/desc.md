# system

systemd units and helper scripts for running the router on the Raspberry Pi.

- `rpi-router-manager.service` — runs the privileged config manager daemon (`python -m manager serve --boot`) as `root:router-web`, with `/var/lib/rpi-router/state.db` (`0600`) and `/run/rpi-router/manager.sock` (`0660`).
