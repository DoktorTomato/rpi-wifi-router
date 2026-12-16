"""Which password each Wi-Fi device used, and what the firewall and dnsmasq are told about it."""
import json

import pytest

from conftest import iot_router
from manager.adapters import FakeAdapter, LinuxAdapter, linux
from manager.adapters.base import AdapterError
from manager.core.render import render
from manager.core.segments import Segments, hosts_file, nft_script, parse_all_sta, parse_hosts_file, parse_nft_set
from manager.runtime.segments import sync_segments

ALL_STA = """d4:94:a9:30:5e:26
flags=[AUTH][ASSOC][AUTHORIZED]
AKMSuiteSelector=00-0f-ac-2
keyid=iot
EE:D0:78:0E:C8:3F
flags=[AUTH][ASSOC][AUTHORIZED]
keyid=main
02:00:00:00:00:09
flags=[AUTH][ASSOC]
keyid=iot
"""
LAPTOP, PHONE = "d4:94:a9:30:5e:26", "ee:d0:78:0e:c8:3f"
NOBODY = Segments(frozenset(), frozenset())


@pytest.fixture
def iot_fake():
    fake = FakeAdapter()
    fake.write_files(render(iot_router()))
    for unit in ("hostapd", "dnsmasq", "nftables"):
        fake.service_action(unit, "enable")
    fake.actions.clear()
    return fake


def test_parse_ignores_a_station_that_has_not_proved_its_password():
    # During the handshake hostapd already prints a keyid: its first key, not the one the device used.
    assert parse_all_sta(ALL_STA) == Segments(main=frozenset({PHONE}), iot=frozenset({LAPTOP}))


def test_parse_ignores_an_unknown_keyid():
    assert parse_all_sta(f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=guest\n") == NOBODY


def test_nft_script():
    assert nft_script(Segments(frozenset({PHONE}), frozenset())).splitlines() == [
        "flush set inet filter main_macs",
        "flush set inet filter iot_macs",
        "flush set arp filter main_macs",
        "add element inet filter main_macs { ee:d0:78:0e:c8:3f }",
        "add element arp filter main_macs { ee:d0:78:0e:c8:3f }",
    ]


def test_hosts_file():
    text = hosts_file({LAPTOP, PHONE})
    assert text == f"{LAPTOP},set:iot\n{PHONE},set:iot\n"
    assert parse_hosts_file(text) == {LAPTOP, PHONE}
    assert hosts_file(frozenset()) == "" and parse_hosts_file("") == frozenset()


def test_parse_nft_set():
    listing = {"nftables": [{"metainfo": {"version": "1.0.6"}}, {"set": {"name": "main_macs", "elem": [PHONE]}}]}
    assert parse_nft_set(json.dumps(listing)) == {PHONE}
    del listing["nftables"][1]["set"]["elem"]  # nft leaves "elem" out when the set is empty
    assert parse_nft_set(json.dumps(listing)) == frozenset()


def test_dnsmasq_learns_the_device_before_the_firewall_opens(iot_fake):
    iot_fake.all_sta_output = ALL_STA
    sync_segments(iot_fake)
    kinds = [a[0] for a in iot_fake.actions if a[0] in ("iot-hosts", "nft-script")]
    assert kinds == ["iot-hosts", "nft-script"]
    assert iot_fake.iot_hosts == f"{LAPTOP},set:iot\n"


def test_no_writes_when_nothing_changed(iot_fake):
    iot_fake.all_sta_output = ALL_STA
    sync_segments(iot_fake)
    iot_fake.actions.clear()
    sync_segments(iot_fake)
    assert iot_fake.actions == []


def test_a_returning_iot_device_does_not_restart_dnsmasq(iot_fake):
    iot_fake.all_sta_output = ALL_STA
    sync_segments(iot_fake)
    iot_fake.actions.clear()
    iot_fake.all_sta_output = ""
    sync_segments(iot_fake)
    assert iot_fake.segments == NOBODY  # no access while it is away
    iot_fake.all_sta_output = ALL_STA
    sync_segments(iot_fake)
    assert [a[0] for a in iot_fake.actions] == ["nft-script", "nft-script"]


def test_a_known_iot_device_on_the_main_password_loses_its_tag(iot_fake):
    iot_fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=iot\n"
    sync_segments(iot_fake)
    iot_fake.all_sta_output = ""
    sync_segments(iot_fake)
    iot_fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"
    sync_segments(iot_fake)
    assert iot_fake.iot_hosts == ""


def test_a_main_device_does_not_restart_dnsmasq(iot_fake):
    iot_fake.all_sta_output = ALL_STA
    sync_segments(iot_fake)
    iot_fake.actions.clear()
    iot_fake.all_sta_output = ALL_STA + "02:00:00:00:00:10\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"
    sync_segments(iot_fake)
    assert [a[0] for a in iot_fake.actions] == ["nft-script"]  # a restart would interrupt DNS


def test_device_changes_segment(iot_fake):
    iot_fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"
    sync_segments(iot_fake)
    iot_fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=iot\n"
    sync_segments(iot_fake)
    assert iot_fake.segments == Segments(frozenset(), frozenset({PHONE}))


def test_a_moved_device_loses_the_old_access_first_and_has_to_rejoin(iot_fake):
    iot_fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"
    sync_segments(iot_fake)
    iot_fake.actions.clear()
    iot_fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=iot\n"
    sync_segments(iot_fake)
    assert [a[0] for a in iot_fake.actions] == ["nft-script", "iot-hosts", "nft-script", "hostapd"]
    assert "add element" not in iot_fake.actions[0][1]
    # It may still hold an address from its old subnet; only a new connection makes it ask DHCP again.
    assert iot_fake.actions[-1] == ("hostapd", "deauthenticate", PHONE)
    iot_fake.actions.clear()
    sync_segments(iot_fake)
    assert iot_fake.actions == []


def test_a_list_cut_short_does_not_remove_devices(iot_fake):
    # hostapd_cli walks the list station by station and stops silently when one leaves during the walk.
    iot_fake.all_sta_output = ALL_STA
    sync_segments(iot_fake)
    iot_fake.actions.clear()
    answers = [ALL_STA[:ALL_STA.index("EE:D0")], ALL_STA]
    iot_fake.read_ap_stations = lambda: answers.pop(0)
    sync_segments(iot_fake)
    assert iot_fake.actions == [] and iot_fake.segments.main == {PHONE}


def test_device_that_left_is_removed(iot_fake):
    iot_fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"
    sync_segments(iot_fake)
    iot_fake.all_sta_output = ""
    sync_segments(iot_fake)
    assert iot_fake.segments == NOBODY


def test_a_stale_hosts_file_does_not_survive_a_firewall_reload(iot_fake):
    iot_fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=iot\n"
    sync_segments(iot_fake)
    iot_fake.service_action("nftables", "reload")  # empties the sets while the phone is away
    iot_fake.all_sta_output = f"{PHONE}\nflags=[AUTH][ASSOC][AUTHORIZED]\nkeyid=main\n"
    sync_segments(iot_fake)
    assert iot_fake.iot_hosts == ""


def test_does_nothing_when_iot_is_off():
    fake = FakeAdapter()
    assert sync_segments(fake) is None and fake.actions == []


# --- Linux adapter ---


class _Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_linux_hosts_file_is_readable_by_dnsmasq_and_restarts_only_on_change(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(linux, "_run", lambda args, **kw: calls.append(list(args)) or _Proc())
    (tmp_path / "run").mkdir()
    adapter = LinuxAdapter(root=tmp_path)
    target = tmp_path / "run" / "rpi-router-iot-hosts"

    adapter.write_iot_hosts("", restart=False)
    assert target.read_text() == "" and calls == []
    adapter.write_iot_hosts(f"{LAPTOP},set:iot\n")
    assert target.read_text() == f"{LAPTOP},set:iot\n"
    assert target.stat().st_mode & 0o777 == 0o644
    adapter.write_iot_hosts(f"{LAPTOP},set:iot\n")
    # Never "reload": dnsmasq 2.90 can crash when it reads a dhcp-hostsfile again while serving DHCP.
    assert calls == [["systemctl", "restart", "dnsmasq"]]
    assert adapter.read_iot_hosts() == f"{LAPTOP},set:iot\n"


def test_linux_read_segments_is_none_without_the_sets(monkeypatch):
    monkeypatch.setattr(linux, "_run", lambda args, **kw: _Proc(1))
    assert LinuxAdapter().read_segments() is None


@pytest.mark.parametrize("proc", [
    _Proc(255, stderr="Failed to connect to hostapd"),
    _Proc(0, "'STA-FIRST' command timed out.\n"),  # exit code 0, message on stdout
    _Proc(0, f"{PHONE}\nflags=[AUTH]\n'STA-NEXT {PHONE}' command timed out.\n"),
    _Proc(0, "'STA-FIRST' command failed.\n"),
])
def test_linux_station_list_error_is_not_an_empty_list(monkeypatch, proc):
    # An empty answer would cut off every connected device.
    monkeypatch.setattr(linux, "_run", lambda args, **kw: proc)
    monkeypatch.setattr(LinuxAdapter, "is_service_active", lambda self, unit: True)
    with pytest.raises(AdapterError):
        LinuxAdapter().read_ap_stations()


def test_linux_retries_dnsmasq_after_a_failed_restart(tmp_path, monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append(list(args))
        if len(calls) == 1:
            raise AdapterError("dnsmasq is not running")
        return _Proc()

    monkeypatch.setattr(linux, "_run", run)
    adapter = LinuxAdapter(root=tmp_path)
    with pytest.raises(AdapterError):
        adapter.write_iot_hosts(f"{LAPTOP},set:iot\n")
    adapter.write_iot_hosts(f"{LAPTOP},set:iot\n")
    assert len(calls) == 2
