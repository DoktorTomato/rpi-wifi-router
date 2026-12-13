# templates

Templates of the files the manager installs on the Pi.

**This folder mirrors the Pi's filesystem.** `templates/etc/hostapd/hostapd.conf` is installed as `/etc/hostapd/hostapd.conf`.

A new template must also be added to `manager/files.py` (modes, service, permissions); a test fails otherwise.
