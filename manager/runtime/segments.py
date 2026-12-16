"""Keep the firewall and dnsmasq in step with the devices connected to the access point."""
from __future__ import annotations

import logging
import threading
from typing import Optional

from ..adapters.base import SystemAdapter
from ..core.segments import Segments, hosts_file, nft_script, parse_all_sta, parse_hosts_file

LOG = logging.getLogger("manager.segments")

_lock = threading.Lock()  # the watcher thread and an apply can run at the same time

# Held while the chip's isolation setting is written, so a repair cannot undo "turn it off".
isolation_lock = threading.Lock()


def sync_segments(adapter: SystemAdapter) -> Optional[Segments]:
    """Make the nftables sets match hostapd's device list. None when the IoT segment is off.

    Works from the full list, not from single events, so a missed event, a manager restart or a firewall
    reload (which empties the sets) is repaired by the next call.
    """
    with _lock:
        current = adapter.read_segments()
        if current is None:
            return None
        wanted = parse_all_sta(adapter.read_ap_stations())
        if (current.main | current.iot) - (wanted.main | wanted.iot):
            # hostapd_cli walks the list and stops early when a station leaves during the walk. Make sure.
            wanted = parse_all_sta(adapter.read_ap_stations())
        if wanted == current:
            return current
        kept = current.common(wanted)
        if kept != current:
            adapter.apply_nft_script(nft_script(kept))  # take old access away first
        # Then dnsmasq: once the firewall lets a device in, its DHCP request must get the right range.
        # A change restarts dnsmasq, so devices stay in the file after they leave. It only chooses the address
        # range; access comes from the firewall sets.
        known = parse_hosts_file(adapter.read_iot_hosts() or "")
        adapter.write_iot_hosts(hosts_file((known - wanted.main) | wanted.iot))
        if wanted != kept:
            adapter.apply_nft_script(nft_script(wanted))
        for mac in sorted((current.main & wanted.iot) | (current.iot & wanted.main)):
            # It may still hold an address from the old subnet. Only a new connection makes it ask DHCP again.
            adapter.deauthenticate(mac)
        LOG.info(
            "Wi-Fi segments changed: main +%s -%s, iot +%s -%s",
            sorted(wanted.main - current.main),
            sorted(current.main - wanted.main),
            sorted(wanted.iot - current.iot),
            sorted(current.iot - wanted.iot),
        )
        return wanted
