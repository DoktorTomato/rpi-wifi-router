"""Parse `nmcli -t -f SSID,CHAN,SIGNAL,SECURITY dev wifi list` output for the station-mode network picker."""
from __future__ import annotations

from typing import Any, Dict, List


def _split_terse(line: str) -> List[str]:
    """Split an nmcli terse line on unescaped ':' (nmcli writes ':' as '\\:' and '\\' as '\\\\')."""
    fields, current, escaped = [], [], False
    for char in line:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(char)
    fields.append("".join(current))
    return fields


def _security(flags: str) -> str:
    # A WPA2/WPA3 transition network accepts WPA2, which is the better-tested path on this chip.
    if "WPA2" in flags or "WPA1" in flags:
        return "wpa2-psk"
    if "WPA3" in flags or "SAE" in flags:
        return "wpa3-sae"
    if "WPA" in flags:
        return "wpa2-psk"
    return "open"


def parse_scan(raw: str) -> List[Dict[str, Any]]:
    """Visible networks, strongest first; hidden (empty) SSIDs dropped, one entry per SSID."""
    best: Dict[str, Dict[str, Any]] = {}
    for line in (raw or "").splitlines():
        fields = _split_terse(line)
        if len(fields) != 4 or not fields[0]:
            continue
        ssid, channel, signal, flags = fields
        try:
            entry = {"ssid": ssid, "channel": int(channel), "signal": int(signal), "security": _security(flags)}
        except ValueError:
            continue
        if ssid not in best or entry["signal"] > best[ssid]["signal"]:
            best[ssid] = entry
    return sorted(best.values(), key=lambda e: (-e["signal"], e["ssid"]))
