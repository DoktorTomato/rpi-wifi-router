"""HostapdEvents against a fake hostapd: a Unix datagram server."""
import os
import shutil
import socket
import tempfile
import threading
import time

import pytest

from manager.adapters.hostapd_ctrl import HostapdEvents

JOIN = b"<3>AP-STA-CONNECTED d4:94:a9:30:5e:26 keyid=iot"


class FakeHostapd:
    def __init__(self, path):
        self.path = path
        self.client = None
        self.attached = threading.Event()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.bind(path)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(4096)
            except OSError:
                return
            if data == b"QUIT":
                return
            if data == b"ATTACH":
                self.client = addr
                self.sock.sendto(b"OK\n", addr)
                self.attached.set()
            elif data == b"PING":
                self.sock.sendto(b"PONG\n", addr)

    def send(self, message):
        self.sock.sendto(message, self.client)

    def stop(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(b"QUIT", self.path)
        self.thread.join(2)
        self.sock.close()
        os.unlink(self.path)


@pytest.fixture
def folder():
    path = tempfile.mkdtemp(dir="/tmp")  # Unix socket paths are limited to 104 bytes on macOS
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def events(folder):
    client = HostapdEvents(folder + "/wlan0", local_dir=folder)
    yield client
    client.close()


def timed_wait(events, timeout):
    start = time.monotonic()
    events.wait(timeout)
    return time.monotonic() - start


def send_when_attached(server, message):
    def run():
        server.attached.wait(2)
        server.send(message)

    threading.Thread(target=run, daemon=True).start()


@pytest.mark.parametrize("message", [JOIN, b"<3>AP-STA-DISCONNECTED d4:94:a9:30:5e:26"])
def test_wait_returns_on_a_join_or_leave_event(folder, events, message):
    server = FakeHostapd(folder + "/wlan0")
    send_when_attached(server, message)
    assert timed_wait(events, 3.0) < 1.0
    server.stop()


def test_an_event_between_two_waits_is_not_lost(folder, events):
    server = FakeHostapd(folder + "/wlan0")
    events.wait(0.05)
    server.send(JOIN)
    assert timed_wait(events, 3.0) < 1.0
    server.stop()


def test_wait_ignores_other_messages(folder, events):
    server = FakeHostapd(folder + "/wlan0")
    send_when_attached(server, b"<3>CTRL-EVENT-EAP-STARTED")
    assert timed_wait(events, 0.3) >= 0.3
    server.stop()


def test_wait_without_hostapd_takes_the_full_timeout(events):
    assert timed_wait(events, 0.3) >= 0.3


def test_reattaches_after_hostapd_restarts(folder, events):
    server = FakeHostapd(folder + "/wlan0")
    events.wait(0.05)
    server.stop()
    server = FakeHostapd(folder + "/wlan0")
    events.wait(0.05)  # silent: the PING notices that the old connection is gone
    send_when_attached(server, JOIN)
    assert timed_wait(events, 3.0) < 1.5
    server.stop()


def test_close_removes_the_local_socket(folder, events):
    server = FakeHostapd(folder + "/wlan0")
    events.wait(0.05)
    events.close()
    assert os.listdir(folder) == ["wlan0"]
    server.stop()
