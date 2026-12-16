"""Read and write firmware variables of the Pi's Broadcom Wi-Fi chip (brcmfmac).

hostapd's ap_isolate option is silently ignored by this driver, so the firmware variable is set directly,
through the driver's nl80211 vendor command. hostapd.service also runs this file as a script with the
system Python, so it must only use the standard library:

    brcm.py wlan0 ap_isolate=1 arpoe=0
"""
from __future__ import annotations

import re
import struct
import subprocess
import sys
import time

VENDOR_OUI = "0x001018"
VENDOR_SUBCMD = "0x01"
CMD_GET_VAR = 262
CMD_SET_VAR = 263
HEADER = "<IiIII"  # command, data length, data offset, is_set, magic
NETLINK_HEADER = 4  # every reply starts with the attribute header

# ap_isolate: the chip does not pass frames between clients.
# arpoe: ARP offload. While it is on, the chip drops ARP requests instead of handing them to Linux,
# which breaks proxy ARP.
ISOLATION_ON = {"ap_isolate": 1, "arpoe": 0}
ISOLATION_OFF = {"ap_isolate": 0, "arpoe": 1}

ATTEMPTS = 5
RETRY_DELAY = 0.5


class BrcmError(RuntimeError):
    """The chip or the driver refused a command."""


def _payload(command: int, is_set: int, data: bytes) -> bytes:
    return struct.pack(HEADER, command, len(data), struct.calcsize(HEADER), is_set, 0) + data


def encode_get(name: str, size: int = 64) -> bytes:
    return _payload(CMD_GET_VAR, 0, (name.encode("ascii") + b"\0").ljust(size, b"\0"))


def encode_set(name: str, value: int) -> bytes:
    return _payload(CMD_SET_VAR, 1, name.encode("ascii") + b"\0" + struct.pack("<I", value))


def decode_u32(output: bytes) -> int:
    try:
        reply = b"".join(
            bytes.fromhex(part.decode("ascii")) for part in re.findall(rb"^vendor response:(.*)$", output, re.M)
        )
    except ValueError as exc:
        raise BrcmError("unreadable reply from the Wi-Fi chip") from exc
    if len(reply) < NETLINK_HEADER + 4:
        raise BrcmError("the Wi-Fi chip returned no value")
    return struct.unpack_from("<I", reply, NETLINK_HEADER)[0]


def _send(interface: str, payload: bytes) -> bytes:
    args = ["iw", "dev", interface, "vendor", "recv", VENDOR_OUI, VENDOR_SUBCMD, "-"]
    try:
        proc = subprocess.run(args, input=payload, capture_output=True, timeout=5.0, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise BrcmError("iw failed: %s" % exc) from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()
        raise BrcmError("iw exited %d: %s" % (proc.returncode, detail))
    return proc.stdout


def get_u32(interface: str, name: str) -> int:
    return decode_u32(_send(interface, encode_get(name)))


def set_u32(interface: str, name: str, value: int) -> None:
    _send(interface, encode_set(name, value))


def apply(interface: str, values: dict[str, int]) -> None:
    """Set each variable and read it back. Right after hostapd starts, the chip can still be busy: retry."""
    for name, value in values.items():
        problem = None
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(RETRY_DELAY)
            try:
                set_u32(interface, name, value)
                actual = get_u32(interface, name)
            except BrcmError as exc:
                problem = str(exc)
                continue
            if actual == value:
                problem = None
                break
            problem = "%s is %d after setting it to %d" % (name, actual, value)
        if problem is not None:
            raise BrcmError("cannot set %s=%d on %s: %s" % (name, value, interface, problem))


def main(argv: list[str]) -> int:
    try:
        interface = argv[0]
        values = {name: int(value) for name, value in (item.split("=") for item in argv[1:])}
        if not values:
            raise ValueError
    except (IndexError, ValueError):
        print("usage: brcm.py <interface> name=number ...", file=sys.stderr)
        return 2
    try:
        apply(interface, values)
    except BrcmError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
