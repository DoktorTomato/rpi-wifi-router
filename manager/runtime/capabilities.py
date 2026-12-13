"""Hardware and regulatory capability reporting for the UI."""
from __future__ import annotations

from typing import Any, Dict

from ..core.channels import REGDB, Capabilities, regulatory_channels


def build_capabilities(caps: Capabilities, country: str) -> Dict[str, Any]:
    """Describe supported modes, features, and allowed Wi-Fi channels."""
    ap_reason = None if caps.ap else "Wi-Fi hardware does not support AP mode"
    channels: Dict[str, list] = {}
    for band in ("2.4", "5"):
        reg = regulatory_channels(country, band)
        channels[band] = [
            {
                "channel": ch,
                "dfs": needs_dfs,
                "allowed": caps.ap and (not needs_dfs or caps.dfs),
            }
            for ch, needs_dfs in sorted(reg.items())
        ]

    return {
        "modes": {
            "router": {"supported": caps.ap, "reason": ap_reason},
            "bridge": {"supported": caps.ap, "reason": ap_reason},
            "station": {"supported": False, "reason": "Station mode is not implemented yet"},
        },
        "features": {
            "iot": {"supported": False, "reason": "IoT isolation mechanism is not selected yet"},
        },
        "wifi": {
            "ap": caps.ap,
            "dfs": caps.dfs,
            "countries": sorted(REGDB.keys()),
            "country": country,
            "channels": channels,
        },
    }
