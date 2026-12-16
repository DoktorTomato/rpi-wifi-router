# IoT isolation feasibility on Pi 4 onboard Wi-Fi: results

Date: 2026-12-15. Tested by Claude Code over SSH on `eth0`.

**Verdict: enforced IoT isolation works on the onboard Wi-Fi, with one SSID and two passwords.** No USB adapter, kernel change or new package is needed. It depends on two firmware settings that hostapd cannot set on this kernel.

**Clients.** Laptop: ThinkPad T14 (Linux), joined with the IoT password. Phone: Samsung S25 Ultra, joined with the main password. The laptop ran a loop that pinged the phone, the Pi and 1.1.1.1 and tried the Pi's ports, and sent each result to the Pi. The Pi counted the same packets with nftables and a small Python sniffer (`tcpdump` is not installed).

## Baseline (E0)

- Kernel `6.12.25+rpt-rpi-v8`, hostapd 2.10, dnsmasq 2.90, nftables 1.0.6, iw 5.19, Bookworm.
- Wi-Fi firmware `7.45.265 (28bca26 CY)`, 2023-08-29, package `1:20240709-2~bpo12+1+rpt3`, "standard" variant.
- `ap_isolate` string in driver: **no**. In the firmware file: **no**, but the running firmware does know it (see E2). The name is probably in the chip's ROM part (the build tag says `43455c0-roml`).
- `iw list` against `docs/iw-list.txt`: only channel and regulatory lines differ. Still `#{ AP } <= 1`.

## Results

| Exp | Result | Evidence | Notes |
|-----|--------|----------|-------|
| E1 second SSID | **fail** | With one AP up: `iw phy phy0 interface add wlan0_iot type __ap` gives `Device or resource busy (-16)`; dmesg `iface validation failed: err=-16`. hostapd `bss=` with an explicit `bssid=`: `Failed to create interface wlan0_iot: -16`. | `iw ... add` returns 0 while `wlan0` is not an AP. That is not a pass: the second AP is refused in either order. |
| E2 `ap_isolate=1` in hostapd.conf | **fail** | hostapd starts (`AP-ENABLED`), its log is the same as without the line, and the firmware still reads `ap_isolate = 0`. | Silently ignored. |
| E2b `ap_isolate=1` written to the firmware | **pass** | Off: laptop reaches phone, and the Pi sees 0 of those pings. On: every ping fails, while gateway, internet and DNS stay OK. Switched off and on again with the same result. | Off proves that the chip passes frames directly between clients. On, the blocked unicast frames are handed to the Pi (5 and 8 counted). |
| E3 `wpa_psk_file` + `keyid` | **pass** | `AP-STA-CONNECTED d4:94:a9:30:5e:26 keyid=iot`, `AP-STA-CONNECTED ee:d0:78:0e:c8:3f keyid=main`. `all_sta` also shows `keyid=`. | Wrong-password rejection was not tried. Different passwords alone do **not** isolate: the E2b "off" run was IoT password against main password. |
| E4 two subnets on one interface | **pass** | The laptop got `192.168.20.73` with internet, the phone kept `192.168.10.63`. From .20 to .10 through the gateway: dropped by the forward chain. | Bypass: an IoT device that keeps a `192.168.10.x` address talks directly to main devices when `ap_isolate` is 0 (the E2b "off" run). So subnets alone are not enough. |
| E5 rules as suggested | **partial** | Web UI and SSH over IPv4 blocked, DNS and internet OK, but **SSH over IPv6 still worked**. | See "Corrections". |
| E5 corrected rules | **pass** | SSH over IPv6 blocked too. Anti-spoofing: with the IoT MAC and a main-LAN address, 206 packets dropped. | |
| E6 hairpin through the Pi, as suggested | **fail** | The client gets no ARP answer for the other client, and the Pi never receives the ARP request. | The chip's ARP offload (`arpoe = 1`) discards it. |
| E6 hairpin with `arpoe=0` | **pass** | Ping works again, the client sees the Pi's MAC for the phone, and the forward rule counts the packets. Without the accept rule, or with `arpoe=1`, it fails. | Traffic between main devices now goes through the firewall. |
| Full design together | **pass** | 15 reports in 90 s, all identical: internet and DNS OK; phone, gateway ping, web UI, SSH (IPv4 and IPv6) blocked. | Last report with the same result came over 5 minutes later. **Main LAN to IoT is not tested:** the rule was loaded, but no ping was sent from the phone. |

## The two firmware settings

The `brcmfmac` driver accepts a Broadcom vendor command over nl80211 (OUI `0x001018`, subcommand 1) that reads or writes a firmware variable. `iw` can send it, so nothing has to be installed. The payload is five 32-bit little-endian numbers followed by the data:

    cmd (262 = get, 263 = set), length, offset 20, set flag (0/1), 0, then "ap_isolate\0" + 32-bit value

    iw dev wlan0 vendor recv 0x001018 0x01 -     # payload on stdin

| Setting | Why | After a hostapd restart |
|---|---|---|
| `ap_isolate=1` | Stops the chip passing frames directly between clients | kept |
| `arpoe=0` | Lets ARP requests reach Linux, so `proxy_arp_pvlan` can answer them | **back to 1** |

So both must be set after **every** hostapd start (`ExecStartPost`), and then **read back**. If either value is wrong, the UI should report IoT isolation as not enforced. Turning IoT off must write `ap_isolate=0`, or main devices stay cut off from each other. After a reboot both are set again (see "Implementation test").

**Why hostapd's own setting does nothing.** hostapd passes `ap_isolate` to the kernel through cfg80211's `change_bss` call, and each driver must implement that call. Cypress proposed it for `brcmfmac` in 2020 ("add change_bss to support AP isolation"), an OpenWrt bug report from 2021 describes the same symptom, and Infineon sent a new series in 2025 (merge status not found). This Pi's driver has no `ap_isolate` string, which fits. The firmware has the switch, but the driver has no wire to it.

- <https://lore.kernel.org/linux-wireless/20200901063237.15549-1-wright.feng@cypress.com/>
- <https://lists.openwrt.org/pipermail/openwrt-bugs/2021-April/002163.html>
- <https://lore.kernel.org/linux-wireless/1746948ecc8.279b.9b12b7fc0a3841636cfb5e919b41b954@broadcom.com/>

## Corrections to the suggested design

1. Set `ap_isolate` through the firmware, not in hostapd.conf.
2. Also set `arpoe=0`. Without it the proxy ARP part does not work.
3. Match IoT devices by `ether saddr @iot_macs` in the input rules, not by `ip saddr 192.168.20.0/24`. The IPv4 match lets IPv6 through.
4. Accept `ct state established,related` before the IoT input drop. Without it, replies to connections the Pi itself starts are dropped (the Pi could not ping the laptop).
5. Generate the IoT rules into `/etc/nftables.conf`. It starts with `flush ruleset`, so a separate table disappears on every reload.
6. Add an accept rule for main LAN to IoT, and one for main LAN to main LAN (the hairpin).

## Decision table

**Row 2: E1 fail, E2 pass (through the firmware command), E3 pass.** One SSID; the IoT password picks the segment (`keyid` fills the nft set and the dnsmasq tag); `ap_isolate` + `proxy_arp_pvlan`. Enforced isolation.

The plan is in `docs/superpowers/plans/2026-12-15-iot-isolation.md`. It also covers three points that the test rules left open: devices that are not classified yet, private networks behind the WAN, and forged ARP.

Solved in the plan: `keyid` is known only when a device joins, but DHCP follows at once. The manager must put the MAC in the IoT set before the device gets an address, or disconnect it once so that it rejoins.

## Limitations to state at the defense

- **Broadcast and multicast** between clients are no longer relayed by the chip, so discovery (AirPlay, Chromecast, printers) will probably break, also between main devices. Not tested.
- All traffic between Wi-Fi clients crosses the radio twice and uses the Pi's CPU, so it is slower. Not measured.
- The group key is shared on one SSID, so a hacked IoT device can send forged broadcast frames straight to main devices. Only a separate network (second radio) fixes this.
- A device that knows the main password is a main device. The password is the boundary.
- Airtime, channel and band are shared. If IoT needs 2.4 GHz, main devices use 2.4 GHz too.
- Both firmware variables are undocumented. Check them again after firmware or kernel updates.
- IPv6 between main devices is not routed by the hairpin, which is IPv4 only.
- Short test: two clients, a few minutes per setting, 2.4 GHz only. During one switch to `arpoe=0` the laptop left the network (the laptop sent the disconnect). The user confirmed that it had gone to sleep. It stayed connected with the same setting afterwards.

## Implementation test

Date: 2026-12-15, 21:38 to 22:26 (Pi clock), with the finished version installed on the Pi. Same laptop and phone. The laptop ran a script that tries each target once and sends the result to the Pi. 262 automated tests pass on the Mac and on the Pi.

### Isolation

Laptop on the IoT password, phone on the main one. The targets were checked to answer first, so "blocked" does not mean "asleep".

| Target | 5 GHz, ch 36 (3 runs) | 2.4 GHz, ch 6 (1 run) |
|---|---|---|
| Internet, DNS | open | open |
| Phone | blocked | blocked |
| Pi: web UI and SSH on `192.168.20.1` and `192.168.10.1`, SSH on `192.168.2.2` and over IPv6 | blocked | blocked |
| Mac behind the WAN port (`192.168.2.1`) | blocked | blocked |
| Any answer to an IPv6 multicast ping | blocked | blocked |
| With a forged `192.168.10.200`: phone, Pi SSH, phone directly by its MAC address | blocked | blocked |

The first two 5 GHz runs did not record whether the forged address was really set. The third 5 GHz run and the 2.4 GHz run did.

### Behaviour

| Check | Result |
|---|---|
| Both devices on the main password | Everything open. Only "phone directly by its MAC address" stays blocked: the chip isolates, and the traffic goes through the Pi |
| Phone (main) opens a web page on the laptop (IoT) | works |
| Laptop changes from IoT to main and back | Access removed 0.15 s after it leaves; new address in the right subnet without manual steps |
| Laptop has a reservation for `192.168.10.60`, joins with the IoT password | still gets `192.168.20.73` |
| Port forward added while both are online | longest gap in ping replies 0.4 s |
| Manager stopped, laptop joins | no access for 40 s, no DHCP request passes the firewall; online 11 s after the manager starts |
| Reboot with IoT on | `boot_ok`, same settings, isolation enforced, SSH back after 27 s |
| IoT off | `ap_isolate=0`, `arpoe=1`, sysctls reset, ruleset identical to the one before IoT; the IoT password no longer works |
| IoT on, then Bridge, then rollback | isolation off in Bridge, enforced again afterwards |
| Time from joining to the DHCP answer | laptop 5.3, 5.5, 4.9, 2.0 s; phone 0.4, 0.3 s |

The laptop probably waits for its DHCP retry: its first request can arrive in the 0.1 s before the manager knows its password. This was not proved.

### Problems found on the Pi and fixed

1. **`dnsmasq` crashed on reload.** Version 2.90-4~deb12u2 can crash (SIGSEGV) when it gets SIGHUP, uses a `dhcp-hostsfile` and is serving DHCP. It happened during a channel change and DHCP stayed down. Reproduced in a separate network namespace, 12 s per case:

   | Case | Crashes |
   |---|---|
   | DHCP and DNS traffic, no reload | 0 |
   | Reload with that traffic | 37 in 89 reloads |
   | Reload, DHCP traffic only | 37 in 86 |
   | Reload, DNS traffic only | 0 in 114 |
   | Reload, no `dhcp-hostsfile` | 0 in 113 |
   | Restart instead of reload | 0 in 69 restarts |

   The manager now restarts `dnsmasq` (about 0.05 s), and only when a new IoT device appears or a device changes segment. systemd also starts it again after a crash.
2. **The health check was too strict.** The driver sets `arpoe` back to 1 about 1.2 s after every hostapd start, while `ap_isolate` stays 1. The check treated that as lost isolation, so a slow start could have rejected a good configuration. Now only `ap_isolate` counts as isolation, and the manager repairs `arpoe` within 5 s.

### Not tested

- Two IoT devices against each other. The chip setting and the firewall should block this too, but only one device at a time used the IoT password.
- A chip that refuses isolation at boot (only in automated tests).
- Discovery (AirPlay, Chromecast, printers), speed, and a long run.
- At power-on, up to 0.33 s pass between the start of the access point and `ap_isolate=1`. No device joined in that time.

## Restore check (feasibility test)

nftables ruleset, sysctls, services and `hostapd.conf` match the state before the tests. Both firmware settings are back to their defaults (`ap_isolate=0`, `arpoe=1`), and `My-RPi-Router` is back on channel 36. `eth0` now has `192.168.2.2` because the Mac's Internet Sharing was turned on during the tests. Not yet confirmed with a phone.

## Appendix: the test script (`iovar.py`)

Run as root: `python3 iovar.py ap_isolate` reads, `python3 iovar.py ap_isolate=1` writes.

```python
#!/usr/bin/env python3
"""get/set a brcmfmac firmware iovar through the driver's nl80211 vendor command (OUI 0x001018, subcmd 1)."""
import struct,subprocess,sys,re
def run(name,val=None,ifn="wlan0",n=64):
    data=name.encode()+b"\0"
    if val is None: cmd,s=262,0; pay=data.ljust(n,b"\0")
    else: cmd,s=263,1; pay=data+struct.pack("<I",val); n=len(pay)
    r=subprocess.run(["iw","dev",ifn,"vendor","recv","0x001018","0x01","-"],input=struct.pack("<IiIII",cmd,n,20,s,0)+pay,capture_output=True,text=False)
    b=b"".join(bytes.fromhex(l.split(b":",1)[1].decode()) for l in r.stdout.splitlines() if b":" in l)
    return r.returncode,b[4:],r.stderr.decode().strip()
for a in sys.argv[1:]:
    if "=" in a:
        k,v=a.split("="); c,b,e=run(k,int(v)); print("SET",a,"ok" if c==0 else "FAILED "+e)
    elif a.startswith("str:"):
        c,b,e=run(a[4:],n=1024); print(a, repr(b.split(b"\0")[0].decode(errors="replace")) if c==0 else "FAILED "+e)
    else:
        c,b,e=run(a); print("GET",a,"=",struct.unpack("<I",b[:4])[0] if c==0 else "FAILED "+e)
```
