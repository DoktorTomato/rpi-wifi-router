"""Wait for devices joining or leaving the access point, through hostapd's control socket."""
from __future__ import annotations

import os
import socket
import time
from pathlib import Path
from typing import Optional

EVENTS = (b"AP-STA-CONNECTED", b"AP-STA-DISCONNECTED")
REPLY_TIMEOUT = 1.0
ATTACH_RETRY = 0.5


class HostapdEvents:
    """One attached connection, kept open between calls so that no event is lost in between."""

    def __init__(self, path: str = "/var/run/hostapd/wlan0", local_dir: str = "/run"):
        self.path = path
        self._local = Path(local_dir) / ("rpi-router-events-%d" % os.getpid())  # hostapd replies to this path
        self._sock: Optional[socket.socket] = None

    def wait(self, timeout: float) -> None:
        """Return on a join or leave event, or after the timeout. Never raises when hostapd is not running."""
        deadline = time.monotonic() + timeout
        while self._sock is None and not self._attach():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(ATTACH_RETRY, remaining))
        if self._receive(EVENTS, deadline) is None:
            # Silence: either nothing happened, or hostapd restarted and no longer knows us.
            if self._request(b"PING", b"PONG") is None:
                self.close()

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        self._local.unlink(missing_ok=True)

    def _attach(self) -> bool:
        self.close()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            sock.bind(str(self._local))
            sock.connect(self.path)
        except OSError:
            sock.close()
            self._local.unlink(missing_ok=True)
            return False
        self._sock = sock
        if self._request(b"ATTACH", b"OK") is None:
            self.close()
            return False
        return True

    def _request(self, command: bytes, reply: bytes) -> Optional[bytes]:
        """Send a command. An event that arrives instead of the reply also proves that hostapd is alive."""
        assert self._sock is not None
        try:
            self._sock.send(command)
        except OSError:
            return None
        return self._receive((reply,) + EVENTS, time.monotonic() + REPLY_TIMEOUT)

    def _receive(self, wanted: tuple[bytes, ...], deadline: float) -> Optional[bytes]:
        assert self._sock is not None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._sock.settimeout(remaining)
            try:
                message = self._sock.recv(4096)
            except OSError:  # includes the timeout
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.01)  # the peer is gone: do not spin until the deadline
                continue
            if any(item in message for item in wanted):
                return message
