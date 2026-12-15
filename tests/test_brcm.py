import subprocess

import pytest

from manager.adapters import brcm
from manager.adapters.brcm import BrcmError, decode_u32, encode_get, encode_set


def test_set_payload():
    assert encode_set("ap_isolate", 1).hex() == (
        "070100000f00000014000000010000000000000061705f69736f6c6174650001000000"
    )


def test_get_payload_is_padded_to_the_reply_size():
    payload = encode_get("arpoe", 64)
    assert payload[:20].hex() == "0601000040000000140000000000000000000000"
    assert payload[20:] == b"arpoe" + bytes(59)


def test_decode_skips_the_netlink_header():
    out = (b"vendor response: 44 00 02 00 01 00 00 00 73 6f 6c 61 74 65 00 00 \n"
           b"vendor response: 00 00 00 00 06 00 01 00 40 00 00 00 \n\n")
    assert decode_u32(out) == 1


@pytest.mark.parametrize("output", [b"", b"vendor response: 44 00 02 00 \n", b"vendor response: zz\n"])
def test_decode_rejects_a_reply_without_a_value(output):
    with pytest.raises(BrcmError):
        decode_u32(output)


def test_main_fails_when_the_value_does_not_stick(monkeypatch):
    monkeypatch.setattr(brcm, "set_u32", lambda *a: None)
    monkeypatch.setattr(brcm, "get_u32", lambda *a: 0)
    monkeypatch.setattr(brcm.time, "sleep", lambda s: None)
    assert brcm.main(["wlan0", "ap_isolate=1"]) == 1
    assert brcm.main(["wlan0", "ap_isolate=0"]) == 0


def test_main_retries_while_the_chip_is_busy(monkeypatch):
    calls = []

    def busy_twice(*args):
        calls.append(args)
        if len(calls) < 3:
            raise BrcmError("busy")

    monkeypatch.setattr(brcm, "set_u32", busy_twice)
    monkeypatch.setattr(brcm, "get_u32", lambda *a: 1)
    monkeypatch.setattr(brcm.time, "sleep", lambda s: None)
    assert brcm.main(["wlan0", "ap_isolate=1"]) == 0
    assert len(calls) == 3


@pytest.mark.parametrize("argv", [[], ["wlan0"], ["wlan0", "ap_isolate"], ["wlan0", "ap_isolate=on"]])
def test_main_rejects_bad_arguments(argv):
    assert brcm.main(argv) == 2


def test_iw_failure_is_a_brcm_error(monkeypatch):
    def failed(args, **kwargs):
        return subprocess.CompletedProcess(args, 237, b"", b"command failed: Operation not supported (-95)")

    monkeypatch.setattr(brcm.subprocess, "run", failed)
    with pytest.raises(BrcmError, match="Operation not supported"):
        brcm.get_u32("wlan0", "ap_isolate")
