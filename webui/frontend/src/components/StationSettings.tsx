import { useEffect, useState } from "react";
import { Save, Search } from "lucide-react";
import { ApiClientError, api } from "../api/client";
import type { StationProfile, UplinkConfig, ValidationProblem, WifiScanNetwork } from "../api/types";
import { problemFor } from "../utils/format";
import { Field, SectionCard, inputClass } from "./ui";

const BASE = "profiles.station";

const SECURITY_LABELS: Record<UplinkConfig["security"], string> = {
  "wpa2-psk": "WPA2 Personal",
  "wpa3-sae": "WPA3 Personal",
  open: "Open (no password)",
};

function cleanIpList(raw: string): string[] {
  return raw
    .split(/[,\s]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function StationSettings({
  profile,
  isActive,
  busy,
  problems,
  onSubmit,
}: {
  profile: StationProfile;
  isActive: boolean;
  busy: boolean;
  problems: ValidationProblem[];
  onSubmit: (patch: Record<string, unknown>, reason: string) => Promise<void>;
}) {
  const [draft, setDraft] = useState<StationProfile>(() => structuredClone(profile));
  const [passphrase, setPassphrase] = useState("");
  const [dnsText, setDnsText] = useState(profile.lan.dns.upstreams.join(", "));
  const [scanning, setScanning] = useState(false);
  const [scanError, setScanError] = useState<string | null>(null);
  const [networks, setNetworks] = useState<WifiScanNetwork[] | null>(null);

  const reset = () => {
    setDraft(structuredClone(profile));
    setPassphrase("");
    setDnsText(profile.lan.dns.upstreams.join(", "));
  };
  useEffect(reset, [profile]);

  const err = (path: string) => problemFor(problems, `${BASE}.${path}`);
  const setUplink = (changes: Partial<UplinkConfig>) => setDraft({ ...draft, uplink: { ...draft.uplink, ...changes } });
  const setLan = (changes: Partial<StationProfile["lan"]>) => setDraft({ ...draft, lan: { ...draft.lan, ...changes } });
  const setDhcp = (changes: Partial<StationProfile["lan"]["dhcp"]>) =>
    setLan({ dhcp: { ...draft.lan.dhcp, ...changes } });

  const scan = async () => {
    setScanning(true);
    setScanError(null);
    try {
      setNetworks((await api.scanWifi()).networks);
    } catch (e) {
      setScanError(e instanceof ApiClientError ? e.message : "Scan failed");
    } finally {
      setScanning(false);
    }
  };

  const isOpen = draft.uplink.security === "open";
  // The saved password is never sent to the browser. Only a new one is sent; empty keeps the old one.
  const keepsSavedPassword = profile.uplink.psk_set && !isOpen && passphrase === "";

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const uplink: Record<string, unknown> = {
      ssid: draft.uplink.ssid,
      security: draft.uplink.security,
      hidden: draft.uplink.hidden,
    };
    if (isOpen) uplink.passphrase = null;
    else if (passphrase) uplink.passphrase = passphrase;

    const wan: Record<string, unknown> =
      draft.wan.method === "dhcp"
        ? { method: "dhcp", address: null, prefix: null, gateway: null }
        : {
            method: "static",
            address: (draft.wan.address ?? "").trim(),
            prefix: Number(draft.wan.prefix ?? 24),
            gateway: (draft.wan.gateway ?? "").trim(),
          };

    await onSubmit(
      {
        profiles: {
          station: {
            uplink,
            wan,
            lan: {
              address: draft.lan.address.trim(),
              prefix: Number(draft.lan.prefix),
              dhcp: {
                enabled: draft.lan.dhcp.enabled,
                range_start: draft.lan.dhcp.range_start.trim(),
                range_end: draft.lan.dhcp.range_end.trim(),
                lease_time: draft.lan.dhcp.lease_time.trim(),
              },
              dns: { upstreams: cleanIpList(dnsText) },
            },
            wan_ssh: draft.wan_ssh,
          },
        },
      },
      "Updated station network configuration",
    );
    setPassphrase("");
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <SectionCard
        title="Upstream Wi-Fi (wlan0)"
        description="The existing Wi-Fi network this Pi joins as a client. Its internet is shared with the Ethernet port."
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Network name (SSID)" htmlFor="st-ssid" error={err("uplink.ssid")}>
            <div className="flex gap-2">
              <input
                id="st-ssid"
                type="text"
                required
                value={draft.uplink.ssid}
                onChange={(e) => setUplink({ ssid: e.target.value })}
                className={inputClass(Boolean(err("uplink.ssid")))}
              />
              <button
                type="button"
                onClick={() => void scan()}
                disabled={scanning || busy}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                <Search className="h-3.5 w-3.5" />
                {scanning ? "Scanning..." : "Scan"}
              </button>
            </div>
          </Field>
          <Field label="Security" htmlFor="st-sec" error={err("uplink.security")}>
            <select
              id="st-sec"
              value={draft.uplink.security}
              onChange={(e) => setUplink({ security: e.target.value as UplinkConfig["security"] })}
              className={inputClass()}
            >
              {Object.entries(SECURITY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </Field>
        </div>

        <p className="mt-2 text-xs text-slate-500">
          {isActive
            ? "Scanning uses the Wi-Fi client that is already running."
            : "Scanning briefly interrupts this router's Wi-Fi."}
        </p>
        {scanError && <p className="mt-2 text-xs font-medium text-rose-600">{scanError}</p>}
        {networks && (
          <div className="mt-3 max-h-56 overflow-y-auto rounded-lg border border-slate-200">
            {networks.length === 0 ? (
              <p className="p-3 text-xs text-slate-500">No networks found.</p>
            ) : (
              networks.map((n) => (
                <button
                  key={n.ssid}
                  type="button"
                  onClick={() => {
                    setUplink({ ssid: n.ssid, security: n.security, hidden: false });
                    setNetworks(null);
                  }}
                  className="flex w-full items-center justify-between gap-3 border-b border-slate-100 px-3 py-2 text-left text-sm last:border-0 hover:bg-indigo-50"
                >
                  <span className="truncate font-medium text-slate-900">{n.ssid}</span>
                  <span className="shrink-0 text-xs text-slate-500">
                    {SECURITY_LABELS[n.security]} · ch {n.channel} · {n.signal}%
                  </span>
                </button>
              ))
            )}
          </div>
        )}

        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          {!isOpen && (
            <Field
              label="Password"
              htmlFor="st-pass"
              hint={keepsSavedPassword ? "A password is saved. Leave empty to keep it unchanged." : "8–63 characters."}
              error={err("uplink.passphrase") ?? err("uplink")}
            >
              <input
                id="st-pass"
                type="password"
                autoComplete="new-password"
                placeholder={keepsSavedPassword ? "unchanged" : ""}
                value={passphrase}
                onChange={(e) => setPassphrase(e.target.value)}
                className={inputClass(Boolean(err("uplink.passphrase") ?? err("uplink")))}
              />
            </Field>
          )}
          <Field label="Hidden network">
            <label className="mt-2 inline-flex cursor-pointer items-center gap-2.5 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={draft.uplink.hidden}
                onChange={(e) => setUplink({ hidden: e.target.checked })}
                className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
              />
              The network does not broadcast its name
            </label>
          </Field>
        </div>
      </SectionCard>

      <SectionCard title="WAN address on Wi-Fi" description="How wlan0 gets its address on the upstream network.">
        <div className="grid gap-4 sm:grid-cols-4">
          <Field label="Method" htmlFor="st-wan-method">
            <select
              id="st-wan-method"
              value={draft.wan.method}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  wan:
                    e.target.value === "dhcp"
                      ? { method: "dhcp" }
                      : {
                          method: "static",
                          address: draft.wan.address ?? "192.168.1.2",
                          prefix: draft.wan.prefix ?? 24,
                          gateway: draft.wan.gateway ?? "192.168.1.1",
                        },
                })
              }
              className={inputClass()}
            >
              <option value="dhcp">DHCP (Automatic)</option>
              <option value="static">Static IPv4</option>
            </select>
          </Field>
          {draft.wan.method === "static" &&
            (["address", "prefix", "gateway"] as const).map((key) => (
              <Field key={key} label={{ address: "IPv4 Address", prefix: "Prefix", gateway: "Gateway" }[key]} htmlFor={`st-wan-${key}`} error={err(`wan.${key}`)}>
                <input
                  id={`st-wan-${key}`}
                  type={key === "prefix" ? "number" : "text"}
                  required
                  value={draft.wan[key] ?? ""}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      wan: { ...draft.wan, [key]: key === "prefix" ? Number(e.target.value) : e.target.value },
                    })
                  }
                  className={inputClass(Boolean(err(`wan.${key}`)))}
                />
              </Field>
            ))}
        </div>
      </SectionCard>

      <SectionCard
        title="Ethernet LAN (eth0)"
        description="The wired network for your devices. Pick a subnet different from the upstream Wi-Fi's."
      >
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Pi LAN IP" htmlFor="st-lan-ip" error={err("lan.address")}>
            <input
              id="st-lan-ip"
              type="text"
              required
              value={draft.lan.address}
              onChange={(e) => setLan({ address: e.target.value })}
              className={inputClass(Boolean(err("lan.address")))}
            />
          </Field>
          <Field label="Subnet Prefix" htmlFor="st-lan-prefix" error={err("lan.prefix")}>
            <input
              id="st-lan-prefix"
              type="number"
              min={16}
              max={30}
              required
              value={draft.lan.prefix}
              onChange={(e) => setLan({ prefix: Number(e.target.value) })}
              className={inputClass(Boolean(err("lan.prefix")))}
            />
          </Field>
          <Field label="DHCP Server">
            <label className="mt-2 inline-flex cursor-pointer items-center gap-2.5 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={draft.lan.dhcp.enabled}
                onChange={(e) => setDhcp({ enabled: e.target.checked })}
                className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
              />
              Enable dnsmasq DHCP
            </label>
          </Field>
          <Field label="Lease Time" htmlFor="st-lease" hint="e.g. 12h, 30m, 1d" error={err("lan.dhcp.lease_time")}>
            <input
              id="st-lease"
              type="text"
              required
              value={draft.lan.dhcp.lease_time}
              onChange={(e) => setDhcp({ lease_time: e.target.value })}
              className={inputClass(Boolean(err("lan.dhcp.lease_time")))}
            />
          </Field>
          <Field label="DHCP Range Start" htmlFor="st-start" error={err("lan.dhcp.range_start")}>
            <input
              id="st-start"
              type="text"
              required
              value={draft.lan.dhcp.range_start}
              onChange={(e) => setDhcp({ range_start: e.target.value })}
              className={inputClass(Boolean(err("lan.dhcp.range_start")))}
            />
          </Field>
          <Field label="DHCP Range End" htmlFor="st-end" error={err("lan.dhcp.range_end")}>
            <input
              id="st-end"
              type="text"
              required
              value={draft.lan.dhcp.range_end}
              onChange={(e) => setDhcp({ range_end: e.target.value })}
              className={inputClass(Boolean(err("lan.dhcp.range_end")))}
            />
          </Field>
          <Field
            label="Upstream DNS (optional)"
            htmlFor="st-dns"
            hint="Required with a static WAN address. Comma-separated."
            error={err("lan.dns.upstreams")}
          >
            <input
              id="st-dns"
              type="text"
              placeholder="1.1.1.1, 8.8.8.8"
              value={dnsText}
              onChange={(e) => setDnsText(e.target.value)}
              className={`${inputClass(Boolean(err("lan.dns.upstreams")))} font-mono`}
            />
          </Field>
          <Field label="SSH from upstream">
            <label className="mt-2 inline-flex cursor-pointer items-center gap-2.5 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={draft.wan_ssh}
                onChange={(e) => setDraft({ ...draft, wan_ssh: e.target.checked })}
                className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
              />
              Allow SSH on wlan0
            </label>
          </Field>
        </div>

        <div className="mt-6 flex items-center justify-end gap-3 border-t border-slate-100 pt-4">
          <button
            type="button"
            onClick={reset}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Discard
          </button>
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-sm font-semibold text-white shadow-xs hover:bg-indigo-700 disabled:opacity-50"
          >
            <Save className="h-4 w-4" />
            Save Station Settings
          </button>
        </div>
      </SectionCard>
    </form>
  );
}
