"""Router mode with IoT: follow joining devices and repair the chip's isolation setting while running."""
import asyncio
import threading

from conftest import DEFAULT, iot_router
from manager.adapters import FakeAdapter
from manager.adapters.base import AdapterError
from manager.paths import Paths
from manager.runtime.boot import boot_recover
from manager.runtime.guard import ConfigManager
from manager.storage.store import ConfigStore

PHONE = "ee:d0:78:0e:c8:3f"
JOINED = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"


def _manager(tmp_path, doc, **kwargs):
    paths = Paths.resolve(state_dir=tmp_path, reset_flag=tmp_path / "factory-reset")
    store = ConfigStore(paths.db)
    fake = FakeAdapter()
    boot_recover(store, fake, paths=paths, default_doc=doc)
    fake.actions.clear()
    return store, fake, ConfigManager(store, fake, paths=paths, default_doc=doc, **kwargs)


def test_step_restores_lost_isolation(tmp_path):
    store, fake, mgr = _manager(tmp_path, iot_router())
    try:
        mgr.segment_step()  # turns ARP offload off after the start
        fake.actions.clear()
        mgr.segment_step()
        assert fake.actions == []
        fake.wifi_isolation = False
        mgr.segment_step()
        assert fake.wifi_isolation is True
    finally:
        store.close()


def test_step_leaves_the_firmware_alone_during_an_apply(tmp_path):
    store, fake, mgr = _manager(tmp_path, iot_router())
    fake.wifi_isolation = False
    fake.all_sta_output = JOINED
    try:
        async def scenario():
            async with mgr._lock:
                mgr.segment_step()

        asyncio.run(scenario())
        assert not [a for a in fake.actions if a[0] == "wifi-isolation"]
        assert fake.segments.main == {PHONE}
    finally:
        store.close()


def test_turning_iot_off_wins_over_a_repair_in_progress(tmp_path):
    store, fake, mgr = _manager(tmp_path, iot_router())
    fake.wifi_isolation = False
    started, finish = threading.Event(), threading.Event()
    real = fake.set_wifi_isolation

    def slow(enabled):
        if enabled:
            started.set()
            finish.wait(2)
        real(enabled)

    fake.set_wifi_isolation = slow
    try:
        async def scenario():
            repair = asyncio.create_task(asyncio.to_thread(mgr.segment_step))
            await asyncio.to_thread(started.wait, 2)
            asyncio.get_running_loop().call_later(0.2, finish.set)
            await mgr.apply({"profiles": {"router": {"iot": {"enabled": False}}}})
            await repair
            await mgr.shutdown()

        asyncio.run(scenario())
        assert fake.wifi_isolation is False
    finally:
        store.close()


def test_step_does_nothing_when_iot_is_off(tmp_path):
    store, fake, mgr = _manager(tmp_path, DEFAULT)
    try:
        mgr.segment_step()
        assert fake.actions == []
    finally:
        store.close()


def test_the_firmware_is_checked_when_the_device_list_fails(tmp_path):
    store, fake, mgr = _manager(tmp_path, iot_router())
    fake.wifi_isolation = False

    def broken():
        raise AdapterError("hostapd_cli failed")

    fake.read_ap_stations = broken
    try:
        mgr.segment_step()
        assert fake.wifi_isolation is True
    finally:
        store.close()


def _run_until(mgr, done):
    async def scenario():
        mgr.start_segment_watcher()
        for _ in range(200):
            if done():
                break
            await asyncio.sleep(0.01)
        await mgr.shutdown()
        mgr.adapter.ap_event.set()  # wake the waiting thread, or asyncio.run waits for it

    asyncio.run(scenario())


def test_watcher_reacts_to_a_join_event(tmp_path):
    store, fake, mgr = _manager(tmp_path, iot_router(), segment_interval=60.0)
    try:
        fake.all_sta_output = JOINED
        fake.ap_event.set()
        _run_until(mgr, lambda: fake.segments.main == {PHONE})
        assert fake.segments.main == {PHONE}
    finally:
        store.close()


def test_watcher_survives_an_adapter_error(tmp_path):
    store, fake, mgr = _manager(tmp_path, iot_router(), segment_interval=0.01)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("unexpected")
        return JOINED

    fake.read_ap_stations = flaky
    try:
        _run_until(mgr, lambda: fake.segments.main == {PHONE})
        assert fake.segments.main == {PHONE} and len(calls) >= 2
    finally:
        store.close()


def test_linux_isolation_does_not_depend_on_arp_offload(monkeypatch):
    """Seen on the Pi: the driver sets arpoe back to 1 about a second after hostapd starts; ap_isolate stays."""
    from manager.adapters import brcm
    from manager.adapters.linux import LinuxAdapter

    chip = {"ap_isolate": 1, "arpoe": 1}
    monkeypatch.setattr(brcm, "get_u32", lambda interface, name: chip[name])
    adapter = LinuxAdapter()
    assert adapter.is_wifi_isolation_enforced() is True
    assert adapter.is_arp_offload_off() is False
    chip.update(ap_isolate=0, arpoe=0)
    assert adapter.is_wifi_isolation_enforced() is False
    assert adapter.is_arp_offload_off() is True


def test_step_turns_arp_offload_off_again_without_calling_it_lost_isolation(tmp_path, caplog):
    store, fake, mgr = _manager(tmp_path, iot_router())
    fake.arp_offload = True
    try:
        mgr.segment_step()
        assert fake.arp_offload is False
        assert "isolation was lost" not in caplog.text
    finally:
        store.close()


def test_slow_boot_with_arp_offload_back_on_is_still_healthy(tmp_path):
    store, fake, mgr = _manager(tmp_path, iot_router())
    try:
        assert boot_recover(store, fake, default_doc=DEFAULT, paths=Paths.resolve(
            state_dir=tmp_path, reset_flag=tmp_path / "factory-reset"))["action"] == "boot_ok"
        assert fake.arp_offload is True  # left to the watcher
    finally:
        store.close()
