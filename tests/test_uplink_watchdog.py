"""Station mode: restart the upstream Wi-Fi connection when NetworkManager has given up on it."""
import asyncio

from conftest import DEFAULT, station
from manager.adapters import FakeAdapter
from manager.paths import Paths
from manager.runtime.boot import boot_recover
from manager.runtime.guard import ConfigManager
from manager.storage.store import ConfigStore

CONNECTED = "Connected to 38:32:7a:49:d3:d7 (on wlan0)\n\tSSID: Home\n\tfreq: 2412\n\tsignal: -50 dBm\n"
RECONNECT = ("networkmanager", "reconnect-uplink")


def _manager(tmp_path, doc, **kwargs):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = FakeAdapter()
    boot_recover(store, fake, paths=paths, default_doc=doc)
    return store, fake, ConfigManager(store, fake, paths=paths, default_doc=doc, **kwargs)


def reconnects(fake):
    return [a for a in fake.actions if a == RECONNECT]


def test_reconnects_only_after_the_uplink_stays_down_for_the_grace_period(tmp_path):
    store, fake, mgr = _manager(tmp_path, station(), uplink_down_grace=180.0)
    try:
        down_since = mgr.uplink_watchdog_step(None, now=1000.0)
        assert down_since == 1000.0 and reconnects(fake) == []
        down_since = mgr.uplink_watchdog_step(down_since, now=1179.0)
        assert down_since == 1000.0 and reconnects(fake) == []
        down_since = mgr.uplink_watchdog_step(down_since, now=1180.0)
        assert reconnects(fake) == [RECONNECT]
        assert down_since == 1180.0  # the next attempt waits a full grace period again
        mgr.uplink_watchdog_step(down_since, now=1300.0)
        assert reconnects(fake) == [RECONNECT]
    finally:
        store.close()


def test_connected_uplink_resets_the_timer(tmp_path):
    store, fake, mgr = _manager(tmp_path, station(), uplink_down_grace=180.0)
    try:
        down_since = mgr.uplink_watchdog_step(None, now=1000.0)
        fake.iw_link_output = CONNECTED
        assert mgr.uplink_watchdog_step(down_since, now=1100.0) is None
        fake.iw_link_output = "Not connected.\n"
        assert mgr.uplink_watchdog_step(None, now=1200.0) == 1200.0
        mgr.uplink_watchdog_step(1200.0, now=1300.0)
        assert reconnects(fake) == []
    finally:
        store.close()


def test_does_nothing_outside_station_mode(tmp_path):
    store, fake, mgr = _manager(tmp_path, DEFAULT, uplink_down_grace=0.0)
    try:
        assert mgr.uplink_watchdog_step(None, now=1000.0) is None
        assert mgr.uplink_watchdog_step(500.0, now=1000.0) is None
        assert reconnects(fake) == []
    finally:
        store.close()


def test_does_not_interfere_with_an_apply_in_progress(tmp_path):
    store, fake, mgr = _manager(tmp_path, station(), uplink_down_grace=0.0)
    try:
        async def scenario():
            async with mgr._lock:  # an apply, rollback or scan holds the lock
                assert mgr.uplink_watchdog_step(500.0, now=1000.0) == 500.0
            assert reconnects(fake) == []
            mgr.uplink_watchdog_step(500.0, now=1000.0)
            assert reconnects(fake) == [RECONNECT]

        asyncio.run(scenario())
    finally:
        store.close()


def test_background_task_reconnects_and_stops_on_shutdown(tmp_path):
    store, fake, mgr = _manager(tmp_path, station(), uplink_check_interval=0.01, uplink_down_grace=0.02)
    try:
        async def scenario():
            mgr.start_uplink_watchdog()
            for _ in range(200):
                if reconnects(fake):
                    break
                await asyncio.sleep(0.01)
            await mgr.shutdown()
            count = len(reconnects(fake))
            await asyncio.sleep(0.1)
            return count

        count = asyncio.run(scenario())
        assert count >= 1
        assert len(reconnects(fake)) == count  # nothing runs after shutdown
    finally:
        store.close()


def test_background_task_survives_adapter_errors(tmp_path):
    store, fake, mgr = _manager(tmp_path, station(), uplink_check_interval=0.01, uplink_down_grace=0.0)
    calls = []

    def flaky(interface):
        calls.append(interface)
        if len(calls) == 1:
            raise OSError("iw failed")
        return "Not connected.\n"

    fake.read_iw_link = flaky
    try:
        async def scenario():
            mgr.start_uplink_watchdog()
            for _ in range(200):
                if reconnects(fake):
                    break
                await asyncio.sleep(0.01)
            await mgr.shutdown()

        asyncio.run(scenario())
        assert len(calls) >= 2 and reconnects(fake)
    finally:
        store.close()
