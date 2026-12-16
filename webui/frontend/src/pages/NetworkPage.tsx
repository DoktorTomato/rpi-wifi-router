import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRightLeft,
  Eye,
  EyeOff,
  Lock,
  Plus,
  Radio,
  Router as RouterIcon,
  Save,
  Shield,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import type {
  BridgeProfile,
  ConfigGetResponse,
  DhcpReservation,
  PortForward,
  RouterProfile,
} from "../api/types";
import { IotSettings, iotPatch, iotProblems } from "../components/IotSettings";
import { RiskConfirmModal } from "../components/RiskConfirmModal";
import { StationSettings } from "../components/StationSettings";
import { Field, SectionCard, StatusPill, ValidationSummary, inputClass } from "../components/ui";
import { useStatus } from "../context/StatusContext";
import { useApplyWorkflow } from "../hooks/useApplyWorkflow";
import { problemFor } from "../utils/format";

const DEFAULT_WIFI_PSK = "rpi-router-setup";

type Mode = "router" | "bridge" | "station";

const MODE_NAMES: Record<Mode, string> = { router: "Router", bridge: "Bridge", station: "Station" };

function cleanIpList(raw: string): string[] {
  return raw
    .split(/[,\s]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function NetworkPage() {
  const { status, capabilities } = useStatus();
  const workflow = useApplyWorkflow();

  const [cfgData, setCfgData] = useState<ConfigGetResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [editTab, setEditTab] = useState<Mode>("router");

  // Router profile draft
  const [routerDraft, setRouterDraft] = useState<RouterProfile | null>(null);
  const [routerDnsText, setRouterDnsText] = useState("");
  const [iotPassphrase, setIotPassphrase] = useState("");

  // Bridge profile draft
  const [bridgeDraft, setBridgeDraft] = useState<BridgeProfile | null>(null);
  const [bridgeDnsText, setBridgeDnsText] = useState("");

  // Modal state when switching to a mode that still uses the factory default Wi-Fi passphrase
  const [switchPskTarget, setSwitchPskTarget] = useState<"router" | "bridge" | null>(null);
  const [switchSsid, setSwitchSsid] = useState("");
  const [switchPsk, setSwitchPsk] = useState("");
  const [showSwitchPsk, setShowSwitchPsk] = useState(false);
  const [switchPskError, setSwitchPskError] = useState<string | null>(null);

  const hydrate = (data: ConfigGetResponse, keepTab?: Mode) => {
    const r = structuredClone(data.config.profiles.router);
    const b = structuredClone(data.config.profiles.bridge);
    setRouterDraft(r);
    setRouterDnsText(r.lan.dns.upstreams.join(", "));
    setIotPassphrase("");
    setBridgeDraft(b);
    setBridgeDnsText((b.management.dns ?? []).join(", "));
    setEditTab(keepTab ?? data.config.active_mode);
  };

  const loadConfig = async (keepTab?: Mode) => {
    setLoading(true);
    try {
      const data = await api.getConfig();
      setCfgData(data);
      hydrate(data, keepTab);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadConfig();
  }, []);

  if (loading || !cfgData || !routerDraft || !bridgeDraft) {
    return <div className="p-6 text-sm text-slate-500">Loading network configuration...</div>;
  }

  // Live status first: a rollback from the confirm banner (or the timer) changes the mode without
  // this page reloading its config.
  const activeMode = status?.mode ?? cfgData.config.active_mode;
  const confirmTimeout = cfgData.config.shared.confirm_timeout;
  const hostname = cfgData.config.shared.hostname;

  const submitModeSwitch = async (targetMode: Mode, wifiOverride?: { ssid: string; passphrase: string }) => {
    const targetLanIp = cfgData.config.profiles.router.lan.address;
    const stationLanIp = cfgData.config.profiles.station.lan.address;
    const targetBridge = cfgData.config.profiles.bridge.management;
    const bridgeUrl =
      targetBridge.method === "static" && targetBridge.address
        ? `http://${targetBridge.address}`
        : `http://${hostname}.local`;

    const patch: Record<string, unknown> = { active_mode: targetMode };
    if (wifiOverride) {
      patch.profiles = {
        [targetMode]: {
          wifi: {
            ssid: wifiOverride.ssid,
            passphrase: wifiOverride.passphrase,
          },
        },
      };
    }

    let reconnectPreview: string[];
    let newUrl: string;
    if (targetMode === "station") {
      newUrl = `http://${stationLanIp}`;
      reconnectPreview = [
        "Unplug the internet cable from the Pi's Ethernet port and plug in your computer instead.",
        `Open ${newUrl} and click Confirm & Keep within ${confirmTimeout} seconds, or the Pi switches back automatically.`,
      ];
    } else {
      const targetSsid = wifiOverride?.ssid ?? cfgData.config.profiles[targetMode].wifi.ssid;
      const joinWifi = `Connect to Wi-Fi "${targetSsid}"${wifiOverride ? " using your new passphrase" : ""}`;
      if (targetMode === "bridge") {
        newUrl = bridgeUrl;
        reconnectPreview = [
          `${joinWifi} or the upstream Ethernet network.`,
          `Open ${bridgeUrl} (your router will get its management IP from ${
            targetBridge.method === "static" ? "its static bridge address" : "upstream DHCP"
          }).`,
          "Click Confirm & Keep in the amber banner to finalize Bridge mode.",
        ];
      } else {
        newUrl = `http://${targetLanIp}`;
        reconnectPreview = [`${joinWifi}.`, `Open ${newUrl} and click Confirm & Keep to finalize Router mode.`];
      }
    }

    await workflow.submitPatch(patch, {
      confirmTimeout,
      reason: `Switched operation mode to ${targetMode}`,
      reconnectTitle: `Switching to ${MODE_NAMES[targetMode]} Mode`,
      reconnectPreview,
      newUrl,
      onSuccess: async () => {
        await loadConfig(targetMode);
      },
    });
  };

  const handleModeActivate = async (targetMode: Mode) => {
    if (targetMode === activeMode) return;
    if (targetMode === "station") {
      await submitModeSwitch(targetMode); // no access point, so no AP passphrase to replace
      return;
    }
    const targetUsesDefaultPsk = cfgData.default_passphrase_profiles?.[targetMode] ?? false;
    if (targetUsesDefaultPsk) {
      const targetWifi = cfgData.config.profiles[targetMode].wifi;
      setSwitchSsid(targetWifi.ssid === "RPi-Router-Setup" ? "My-RPi-Router" : targetWifi.ssid);
      setSwitchPsk("");
      setShowSwitchPsk(false);
      setSwitchPskError(null);
      setSwitchPskTarget(targetMode);
      return;
    }
    await submitModeSwitch(targetMode);
  };

  const handleConfirmSwitchWithPsk = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!switchPskTarget) return;
    setSwitchPskError(null);
    const trimmedSsid = switchSsid.trim();
    if (!trimmedSsid) {
      setSwitchPskError("Wi-Fi SSID is required.");
      return;
    }
    if (switchPsk.length < 8 || switchPsk.length > 63) {
      setSwitchPskError("Wi-Fi passphrase must be between 8 and 63 ASCII characters.");
      return;
    }
    if (switchPsk === DEFAULT_WIFI_PSK) {
      setSwitchPskError("Please choose a passphrase other than the factory default.");
      return;
    }
    const target = switchPskTarget;
    setSwitchPskTarget(null);
    await submitModeSwitch(target, { ssid: trimmedSsid, passphrase: switchPsk });
  };

  const handleSaveRouter = async (e: React.FormEvent) => {
    e.preventDefault();
    const missing = iotProblems(routerDraft.iot, iotPassphrase);
    if (missing.length > 0) {
      workflow.setProblems(missing);
      return;
    }
    const wanPatch: Record<string, unknown> =
      routerDraft.wan.method === "dhcp"
        ? { method: "dhcp", address: null, prefix: null, gateway: null }
        : {
            method: "static",
            address: (routerDraft.wan.address ?? "").trim(),
            prefix: Number(routerDraft.wan.prefix ?? 24),
            gateway: (routerDraft.wan.gateway ?? "").trim(),
          };

    const reservations: DhcpReservation[] = routerDraft.lan.dhcp.reservations.map((r) => {
      const entry: DhcpReservation = {
        mac: r.mac.trim(),
        ip: r.ip.trim(),
      };
      if (r.hostname && r.hostname.trim()) {
        entry.hostname = r.hostname.trim();
      }
      return entry;
    });

    const portForwards: PortForward[] = routerDraft.port_forwards.map((pf) => {
      const rule: PortForward = {
        protocol: pf.protocol,
        external_port: Number(pf.external_port),
        internal_ip: pf.internal_ip.trim(),
      };
      if (pf.external_port_end) {
        rule.external_port_end = Number(pf.external_port_end);
      } else if (pf.internal_port) {
        rule.internal_port = Number(pf.internal_port);
      }
      return rule;
    });

    const patch = {
      profiles: {
        router: {
          wan: wanPatch,
          lan: {
            address: routerDraft.lan.address.trim(),
            prefix: Number(routerDraft.lan.prefix),
            dhcp: {
              enabled: routerDraft.lan.dhcp.enabled,
              range_start: routerDraft.lan.dhcp.range_start.trim(),
              range_end: routerDraft.lan.dhcp.range_end.trim(),
              lease_time: routerDraft.lan.dhcp.lease_time.trim(),
              reservations,
            },
            dns: {
              cache_size: Number(routerDraft.lan.dns.cache_size),
              upstreams: cleanIpList(routerDnsText),
            },
          },
          nat: { enabled: routerDraft.nat.enabled },
          port_forwards: portForwards,
          wan_ssh: routerDraft.wan_ssh,
          iot: iotPatch(routerDraft.iot, iotPassphrase),
        },
      },
    };

    const lanChanged = routerDraft.lan.address.trim() !== cfgData.config.profiles.router.lan.address;
    const newUrl = lanChanged ? `http://${routerDraft.lan.address.trim()}` : undefined;

    await workflow.submitPatch(patch, {
      confirmTimeout,
      reason: "Updated router network configuration",
      reconnectTitle: "Applying Router Network Settings",
      reconnectPreview: [
        ...(lanChanged
          ? [`Reconnect to the router at its new LAN IP: http://${routerDraft.lan.address.trim()}`]
          : ["Wait for network interfaces to reload and refresh your connection."]),
        ...(routerDraft.iot.enabled
          ? ["If the Wi-Fi drops, rejoin with the main password. Devices on the IoT password cannot open this page."]
          : []),
        "Click Confirm & Keep in the amber banner before the timer expires.",
      ],
      newUrl,
      onSuccess: async () => {
        await loadConfig("router");
      },
    });
  };

  const handleSaveBridge = async (e: React.FormEvent) => {
    e.preventDefault();
    const mgmt = bridgeDraft.management;
    const dnsList = cleanIpList(bridgeDnsText);
    const mgmtPatch: Record<string, unknown> =
      mgmt.method === "dhcp"
        ? { method: "dhcp", address: null, prefix: null, gateway: null, dns: null }
        : {
            method: "static",
            address: (mgmt.address ?? "").trim(),
            prefix: Number(mgmt.prefix ?? 24),
            gateway: mgmt.gateway?.trim() ? mgmt.gateway.trim() : null,
            dns: dnsList.length > 0 ? dnsList : null,
          };

    const targetUrl =
      mgmt.method === "static" && mgmt.address?.trim()
        ? `http://${mgmt.address.trim()}`
        : `http://${hostname}.local`;

    await workflow.submitPatch(
      {
        profiles: {
          bridge: {
            management: mgmtPatch,
          },
        },
      },
      {
        confirmTimeout,
        reason: "Updated bridge management settings",
        reconnectTitle: "Applying Bridge Management Settings",
        reconnectPreview: [
          `Open ${targetUrl} on the bridged network.`,
          "Click Confirm & Keep in the amber banner before the timer expires.",
        ],
        newUrl: targetUrl,
        onSuccess: async () => {
          await loadConfig("bridge");
        },
      },
    );
  };

  const stationCap = capabilities?.modes.station;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">Network &amp; Operation Mode</h1>
        <p className="mt-0.5 text-sm text-slate-500">
          Switch between Router, Bridge and Station modes, and configure WAN, LAN, DHCP, DNS, NAT, and Port Forwarding.
        </p>
      </div>

      {/* Mode selector cards */}
      <div className="grid gap-4 md:grid-cols-3">
        {(
          [
            {
              key: "router",
              title: "Router / Access Point",
              desc: "eth0 is WAN; wlan0 is LAN with NAT, DHCP, DNS caching, and port forwarding.",
              icon: RouterIcon,
              supported: capabilities?.modes.router.supported ?? true,
              reason: capabilities?.modes.router.reason ?? null,
            },
            {
              key: "bridge",
              title: "L2 Bridge",
              desc: "Bridges eth0 and wlan0 into br0 without NAT; upstream network provides DHCP.",
              icon: ArrowRightLeft,
              supported: capabilities?.modes.bridge.supported ?? true,
              reason: capabilities?.modes.bridge.reason ?? null,
            },
            {
              key: "station",
              title: "Station (Wi-Fi Client)",
              desc: "Connects wlan0 to upstream Wi-Fi and routes Ethernet clients.",
              icon: Radio,
              supported: stationCap?.supported ?? true,
              reason: stationCap?.reason ?? null,
            },
          ] as const
        ).map((m) => {
          const isActive = activeMode === m.key;
          const Icon = m.icon;
          return (
            <div
              key={m.key}
              className={`flex flex-col justify-between rounded-xl border p-4 shadow-xs transition ${
                isActive
                  ? "border-indigo-500 bg-indigo-50/40 ring-1 ring-indigo-500"
                  : m.supported
                    ? "border-slate-200 bg-white"
                    : "border-slate-200 bg-slate-50/80 opacity-75"
              }`}
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Icon className={`h-4 w-4 ${isActive ? "text-indigo-600" : "text-slate-500"}`} />
                    <h3 className="text-sm font-semibold text-slate-900">{m.title}</h3>
                  </div>
                  {isActive ? (
                    <StatusPill tone="green">Active</StatusPill>
                  ) : !m.supported ? (
                    <StatusPill tone="slate">Unavailable</StatusPill>
                  ) : null}
                </div>
                <p className="mt-2 text-xs text-slate-600">{m.desc}</p>
                {!m.supported && m.reason && (
                  <p className="mt-2 text-xs font-medium text-slate-500">{m.reason}</p>
                )}
              </div>

              <div className="mt-4">
                {isActive ? (
                  <span className="text-xs font-semibold text-indigo-700">Currently running</span>
                ) : m.supported ? (
                  <button
                    type="button"
                    disabled={workflow.validating || workflow.applying || Boolean(status?.pending_confirm)}
                    onClick={() => void handleModeActivate(m.key)}
                    className="w-full rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-xs font-semibold text-indigo-700 transition hover:bg-indigo-50 disabled:opacity-50"
                  >
                    Switch to {MODE_NAMES[m.key]} Mode
                  </button>
                ) : (
                  <button
                    type="button"
                    disabled
                    className="inline-flex w-full cursor-not-allowed items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-slate-100 px-3 py-1.5 text-xs font-medium text-slate-400"
                  >
                    <Lock className="h-3 w-3" /> Not available yet
                  </button>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* Profile Editor Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-3">
        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-2xs">
          {(["router", "bridge", "station"] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              onClick={() => {
                setEditTab(tab);
                workflow.setProblems([]);
              }}
              className={`rounded-md px-3.5 py-1.5 text-xs font-semibold capitalize transition ${
                editTab === tab ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              {tab} Profile {activeMode === tab ? "(Active)" : "(Inactive)"}
            </button>
          ))}
        </div>
        <p className="text-xs text-slate-500">
          {editTab === activeMode
            ? "Changes affect live system services immediately."
            : "Editing an inactive profile stores settings safely without touching running services."}
        </p>
      </div>

      <ValidationSummary problems={workflow.problems} />

      {editTab === "station" ? (
        <StationSettings
          profile={cfgData.config.profiles.station}
          isActive={activeMode === "station"}
          busy={workflow.validating || workflow.applying || Boolean(status?.pending_confirm)}
          problems={workflow.problems}
          onSubmit={async (patch, reason) => {
            const lanIp = (patch.profiles as { station: { lan: { address: string } } }).station.lan.address;
            const lanChanged = lanIp !== cfgData.config.profiles.station.lan.address;
            await workflow.submitPatch(patch, {
              confirmTimeout,
              reason,
              reconnectTitle: "Applying Station Settings",
              reconnectPreview: [
                lanChanged
                  ? `Reconnect to the Pi at its new Ethernet IP: http://${lanIp}`
                  : "Wait for the Ethernet network to reload and refresh your connection.",
                "Click Confirm & Keep in the amber banner before the timer expires.",
              ],
              newUrl: lanChanged ? `http://${lanIp}` : undefined,
              onSuccess: async () => {
                await loadConfig("station");
              },
            });
          }}
        />
      ) : editTab === "router" ? (
        <form onSubmit={handleSaveRouter} className="space-y-6">
          {/* WAN */}
          <SectionCard
            title="WAN Uplink (eth0)"
            description="Upstream Ethernet addressing mode."
          >
            <div className="grid gap-4 sm:grid-cols-4">
              <Field label="Method" htmlFor="wan-method">
                <select
                  id="wan-method"
                  value={routerDraft.wan.method}
                  onChange={(e) => {
                    const method = e.target.value as "dhcp" | "static";
                    setRouterDraft({
                      ...routerDraft,
                      wan:
                        method === "dhcp"
                          ? { method: "dhcp" }
                          : {
                              method: "static",
                              address: routerDraft.wan.address ?? "192.168.1.2",
                              prefix: routerDraft.wan.prefix ?? 24,
                              gateway: routerDraft.wan.gateway ?? "192.168.1.1",
                            },
                    });
                  }}
                  className={inputClass()}
                >
                  <option value="dhcp">DHCP (Automatic)</option>
                  <option value="static">Static IPv4</option>
                </select>
              </Field>

              {routerDraft.wan.method === "static" && (
                <>
                  <Field
                    label="IPv4 Address"
                    htmlFor="wan-ip"
                    error={problemFor(workflow.problems, "profiles.router.wan.address")}
                  >
                    <input
                      id="wan-ip"
                      type="text"
                      required
                      value={routerDraft.wan.address ?? ""}
                      onChange={(e) =>
                        setRouterDraft({
                          ...routerDraft,
                          wan: { ...routerDraft.wan, address: e.target.value },
                        })
                      }
                      className={inputClass(Boolean(problemFor(workflow.problems, "profiles.router.wan.address")))}
                    />
                  </Field>
                  <Field
                    label="Prefix (/16–/30)"
                    htmlFor="wan-prefix"
                    error={problemFor(workflow.problems, "profiles.router.wan.prefix")}
                  >
                    <input
                      id="wan-prefix"
                      type="number"
                      min={16}
                      max={30}
                      required
                      value={routerDraft.wan.prefix ?? 24}
                      onChange={(e) =>
                        setRouterDraft({
                          ...routerDraft,
                          wan: { ...routerDraft.wan, prefix: Number(e.target.value) },
                        })
                      }
                      className={inputClass(Boolean(problemFor(workflow.problems, "profiles.router.wan.prefix")))}
                    />
                  </Field>
                  <Field
                    label="Gateway"
                    htmlFor="wan-gw"
                    error={problemFor(workflow.problems, "profiles.router.wan.gateway")}
                  >
                    <input
                      id="wan-gw"
                      type="text"
                      required
                      value={routerDraft.wan.gateway ?? ""}
                      onChange={(e) =>
                        setRouterDraft({
                          ...routerDraft,
                          wan: { ...routerDraft.wan, gateway: e.target.value },
                        })
                      }
                      className={inputClass(Boolean(problemFor(workflow.problems, "profiles.router.wan.gateway")))}
                    />
                  </Field>
                </>
              )}
            </div>
          </SectionCard>

          {/* LAN & DHCP */}
          <SectionCard
            title="LAN & DHCP Server (wlan0)"
            description="Router LAN subnet, dynamic lease pool, and static MAC reservations."
          >
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field
                label="Router LAN IP"
                htmlFor="lan-ip"
                error={problemFor(workflow.problems, "profiles.router.lan.address")}
              >
                <input
                  id="lan-ip"
                  type="text"
                  required
                  value={routerDraft.lan.address}
                  onChange={(e) =>
                    setRouterDraft({
                      ...routerDraft,
                      lan: { ...routerDraft.lan, address: e.target.value },
                    })
                  }
                  className={inputClass(Boolean(problemFor(workflow.problems, "profiles.router.lan.address")))}
                />
              </Field>
              <Field
                label="Subnet Prefix"
                htmlFor="lan-prefix"
                error={problemFor(workflow.problems, "profiles.router.lan.prefix")}
              >
                <input
                  id="lan-prefix"
                  type="number"
                  min={16}
                  max={30}
                  required
                  value={routerDraft.lan.prefix}
                  onChange={(e) =>
                    setRouterDraft({
                      ...routerDraft,
                      lan: { ...routerDraft.lan, prefix: Number(e.target.value) },
                    })
                  }
                  className={inputClass(Boolean(problemFor(workflow.problems, "profiles.router.lan.prefix")))}
                />
              </Field>
              <Field label="DHCP Server">
                <label className="mt-2 inline-flex cursor-pointer items-center gap-2.5 text-sm text-slate-700">
                  <input
                    type="checkbox"
                    checked={routerDraft.lan.dhcp.enabled}
                    onChange={(e) =>
                      setRouterDraft({
                        ...routerDraft,
                        lan: {
                          ...routerDraft.lan,
                          dhcp: { ...routerDraft.lan.dhcp, enabled: e.target.checked },
                        },
                      })
                    }
                    className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                  />
                  Enable dnsmasq DHCP
                </label>
              </Field>
              <Field
                label="Lease Time"
                htmlFor="dhcp-lease"
                hint="e.g. 12h, 30m, 1d"
                error={problemFor(workflow.problems, "profiles.router.lan.dhcp.lease_time")}
              >
                <input
                  id="dhcp-lease"
                  type="text"
                  required
                  value={routerDraft.lan.dhcp.lease_time}
                  onChange={(e) =>
                    setRouterDraft({
                      ...routerDraft,
                      lan: {
                        ...routerDraft.lan,
                        dhcp: { ...routerDraft.lan.dhcp, lease_time: e.target.value },
                      },
                    })
                  }
                  className={inputClass(Boolean(problemFor(workflow.problems, "profiles.router.lan.dhcp.lease_time")))}
                />
              </Field>
            </div>

            {routerDraft.lan.dhcp.enabled && (
              <>
                <div className="mt-4 grid gap-4 sm:grid-cols-2">
                  <Field
                    label="DHCP Range Start"
                    htmlFor="dhcp-start"
                    error={problemFor(workflow.problems, "profiles.router.lan.dhcp.range_start")}
                  >
                    <input
                      id="dhcp-start"
                      type="text"
                      required
                      value={routerDraft.lan.dhcp.range_start}
                      onChange={(e) =>
                        setRouterDraft({
                          ...routerDraft,
                          lan: {
                            ...routerDraft.lan,
                            dhcp: { ...routerDraft.lan.dhcp, range_start: e.target.value },
                          },
                        })
                      }
                      className={inputClass(
                        Boolean(problemFor(workflow.problems, "profiles.router.lan.dhcp.range_start")),
                      )}
                    />
                  </Field>
                  <Field
                    label="DHCP Range End"
                    htmlFor="dhcp-end"
                    error={problemFor(workflow.problems, "profiles.router.lan.dhcp.range_end")}
                  >
                    <input
                      id="dhcp-end"
                      type="text"
                      required
                      value={routerDraft.lan.dhcp.range_end}
                      onChange={(e) =>
                        setRouterDraft({
                          ...routerDraft,
                          lan: {
                            ...routerDraft.lan,
                            dhcp: { ...routerDraft.lan.dhcp, range_end: e.target.value },
                          },
                        })
                      }
                      className={inputClass(
                        Boolean(problemFor(workflow.problems, "profiles.router.lan.dhcp.range_end")),
                      )}
                    />
                  </Field>
                </div>

                {/* Static Reservations */}
                <div className="mt-6 border-t border-slate-100 pt-5">
                  <div className="flex items-center justify-between">
                    <div>
                      <h3 className="text-sm font-semibold text-slate-900">Static DHCP Reservations</h3>
                      <p className="text-xs text-slate-500">Always assign a fixed LAN IP to a given MAC address.</p>
                    </div>
                    <button
                      type="button"
                      onClick={() =>
                        setRouterDraft({
                          ...routerDraft,
                          lan: {
                            ...routerDraft.lan,
                            dhcp: {
                              ...routerDraft.lan.dhcp,
                              reservations: [
                                ...routerDraft.lan.dhcp.reservations,
                                { mac: "", ip: "", hostname: "" },
                              ],
                            },
                          },
                        })
                      }
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                    >
                      <Plus className="h-3.5 w-3.5" /> Add Reservation
                    </button>
                  </div>

                  {routerDraft.lan.dhcp.reservations.length > 0 && (
                    <div className="mt-3 space-y-2.5">
                      {routerDraft.lan.dhcp.reservations.map((res, idx) => {
                        const base = `profiles.router.lan.dhcp.reservations.${idx}`;
                        return (
                          <div
                            key={idx}
                            className="grid items-start gap-2 rounded-lg border border-slate-200 bg-slate-50/70 p-3 sm:grid-cols-12"
                          >
                            <div className="sm:col-span-4">
                              <input
                                type="text"
                                required
                                placeholder="aa:bb:cc:dd:ee:ff"
                                value={res.mac}
                                onChange={(e) => {
                                  const next = [...routerDraft.lan.dhcp.reservations];
                                  next[idx] = { ...next[idx], mac: e.target.value };
                                  setRouterDraft({
                                    ...routerDraft,
                                    lan: { ...routerDraft.lan, dhcp: { ...routerDraft.lan.dhcp, reservations: next } },
                                  });
                                }}
                                className={`${inputClass(Boolean(problemFor(workflow.problems, `${base}.mac`)))} font-mono text-xs`}
                              />
                              {problemFor(workflow.problems, `${base}.mac`) && (
                                <p className="mt-1 text-[11px] text-rose-600">
                                  {problemFor(workflow.problems, `${base}.mac`)}
                                </p>
                              )}
                            </div>
                            <div className="sm:col-span-3">
                              <input
                                type="text"
                                required
                                placeholder="192.168.10.20"
                                value={res.ip}
                                onChange={(e) => {
                                  const next = [...routerDraft.lan.dhcp.reservations];
                                  next[idx] = { ...next[idx], ip: e.target.value };
                                  setRouterDraft({
                                    ...routerDraft,
                                    lan: { ...routerDraft.lan, dhcp: { ...routerDraft.lan.dhcp, reservations: next } },
                                  });
                                }}
                                className={`${inputClass(Boolean(problemFor(workflow.problems, `${base}.ip`)))} font-mono text-xs`}
                              />
                              {problemFor(workflow.problems, `${base}.ip`) && (
                                <p className="mt-1 text-[11px] text-rose-600">
                                  {problemFor(workflow.problems, `${base}.ip`)}
                                </p>
                              )}
                            </div>
                            <div className="sm:col-span-4">
                              <input
                                type="text"
                                placeholder="hostname (optional)"
                                value={res.hostname ?? ""}
                                onChange={(e) => {
                                  const next = [...routerDraft.lan.dhcp.reservations];
                                  next[idx] = { ...next[idx], hostname: e.target.value };
                                  setRouterDraft({
                                    ...routerDraft,
                                    lan: { ...routerDraft.lan, dhcp: { ...routerDraft.lan.dhcp, reservations: next } },
                                  });
                                }}
                                className={`${inputClass(Boolean(problemFor(workflow.problems, `${base}.hostname`)))} text-xs`}
                              />
                            </div>
                            <div className="flex justify-end sm:col-span-1">
                              <button
                                type="button"
                                onClick={() => {
                                  const next = routerDraft.lan.dhcp.reservations.filter((_, i) => i !== idx);
                                  setRouterDraft({
                                    ...routerDraft,
                                    lan: { ...routerDraft.lan, dhcp: { ...routerDraft.lan.dhcp, reservations: next } },
                                  });
                                }}
                                className="rounded-lg p-2 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                                aria-label="Remove reservation"
                              >
                                <Trash2 className="h-4 w-4" />
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              </>
            )}
          </SectionCard>

          {/* DNS */}
          <SectionCard
            title="DNS Caching Resolver"
            description="dnsmasq local DNS cache and optional upstream servers."
          >
            <div className="grid gap-4 sm:grid-cols-2">
              <Field
                label="Cache Size (entries)"
                htmlFor="dns-cache"
                hint="0 disables caching; max 10000."
                error={problemFor(workflow.problems, "profiles.router.lan.dns.cache_size")}
              >
                <input
                  id="dns-cache"
                  type="number"
                  min={0}
                  max={10000}
                  required
                  value={routerDraft.lan.dns.cache_size}
                  onChange={(e) =>
                    setRouterDraft({
                      ...routerDraft,
                      lan: {
                        ...routerDraft.lan,
                        dns: { ...routerDraft.lan.dns, cache_size: Number(e.target.value) },
                      },
                    })
                  }
                  className={inputClass(Boolean(problemFor(workflow.problems, "profiles.router.lan.dns.cache_size")))}
                />
              </Field>
              <Field
                label="Upstream DNS Servers"
                htmlFor="dns-upstreams"
                hint={
                  routerDraft.wan.method === "static"
                    ? "Required when WAN is static (comma-separated, up to 4 IPv4 addresses, e.g. 1.1.1.1, 8.8.8.8)."
                    : "Optional comma-separated IPv4 servers (max 4). Leave empty to inherit WAN DHCP DNS."
                }
                error={problemFor(workflow.problems, "profiles.router.lan.dns.upstreams")}
              >
                <input
                  id="dns-upstreams"
                  type="text"
                  placeholder="1.1.1.1, 8.8.8.8"
                  value={routerDnsText}
                  onChange={(e) => setRouterDnsText(e.target.value)}
                  className={`${inputClass(
                    Boolean(problemFor(workflow.problems, "profiles.router.lan.dns.upstreams")),
                  )} font-mono`}
                />
              </Field>
            </div>
          </SectionCard>

          {/* NAT, Firewall & Port Forwards */}
          <SectionCard
            title="Firewall, NAT & Port Forwarding"
            description="nftables masquerading, WAN SSH access, and DNAT port-forwarding rules."
            badge={<Shield className="h-4 w-4 text-slate-400" />}
          >
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 p-3.5 hover:bg-slate-50">
                <input
                  type="checkbox"
                  checked={routerDraft.nat.enabled}
                  onChange={(e) =>
                    setRouterDraft({ ...routerDraft, nat: { enabled: e.target.checked } })
                  }
                  className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
                <div>
                  <span className="block text-sm font-semibold text-slate-900">Enable NAT (Masquerade)</span>
                  <span className="text-xs text-slate-500">Required for LAN clients to reach the internet and for port forwarding.</span>
                </div>
              </label>

              <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 p-3.5 hover:bg-slate-50">
                <input
                  type="checkbox"
                  checked={routerDraft.wan_ssh}
                  onChange={(e) =>
                    setRouterDraft({ ...routerDraft, wan_ssh: e.target.checked })
                  }
                  className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                />
                <div>
                  <span className="block text-sm font-semibold text-slate-900">Allow SSH from WAN (TCP 22)</span>
                  <span className="text-xs text-slate-500">
                    Disabled by default for security. Changing this triggers commit-confirm.
                  </span>
                </div>
              </label>
            </div>

            <div className="mt-6 border-t border-slate-100 pt-5">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">Port Forwarding Rules</h3>
                  <p className="text-xs text-slate-500">
                    Forward single ports (with optional internal port translation) or port ranges to a LAN host.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    setRouterDraft({
                      ...routerDraft,
                      port_forwards: [
                        ...routerDraft.port_forwards,
                        { protocol: "tcp", external_port: 8080, internal_ip: "" },
                      ],
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  <Plus className="h-3.5 w-3.5" /> Add Rule
                </button>
              </div>

              {routerDraft.port_forwards.length > 0 && (
                <div className="mt-3 space-y-2.5">
                  {routerDraft.port_forwards.map((pf, idx) => {
                    const base = `profiles.router.port_forwards.${idx}`;
                    const isRange = Boolean(pf.external_port_end);
                    return (
                      <div
                        key={idx}
                        className="grid items-start gap-2 rounded-lg border border-slate-200 bg-slate-50/70 p-3 sm:grid-cols-12"
                      >
                        <div className="sm:col-span-2">
                          <label className="mb-1 block text-[11px] font-medium text-slate-500">Proto</label>
                          <select
                            value={pf.protocol}
                            onChange={(e) => {
                              const next = [...routerDraft.port_forwards];
                              next[idx] = { ...next[idx], protocol: e.target.value as "tcp" | "udp" };
                              setRouterDraft({ ...routerDraft, port_forwards: next });
                            }}
                            className={`${inputClass()} text-xs uppercase`}
                          >
                            <option value="tcp">TCP</option>
                            <option value="udp">UDP</option>
                          </select>
                        </div>

                        <div className="sm:col-span-2">
                          <label className="mb-1 block text-[11px] font-medium text-slate-500">Ext Port</label>
                          <input
                            type="number"
                            min={1}
                            max={65535}
                            required
                            value={pf.external_port || ""}
                            onChange={(e) => {
                              const next = [...routerDraft.port_forwards];
                              next[idx] = { ...next[idx], external_port: Number(e.target.value) };
                              setRouterDraft({ ...routerDraft, port_forwards: next });
                            }}
                            className={`${inputClass(Boolean(problemFor(workflow.problems, `${base}.external_port`)))} font-mono text-xs`}
                          />
                        </div>

                        <div className="sm:col-span-2">
                          <label className="mb-1 block text-[11px] font-medium text-slate-500">Ext End (opt)</label>
                          <input
                            type="number"
                            min={1}
                            max={65535}
                            placeholder="Range"
                            value={pf.external_port_end ?? ""}
                            onChange={(e) => {
                              const val = e.target.value ? Number(e.target.value) : undefined;
                              const next = [...routerDraft.port_forwards];
                              next[idx] = {
                                ...next[idx],
                                external_port_end: val,
                                internal_port: val ? undefined : next[idx].internal_port,
                              };
                              setRouterDraft({ ...routerDraft, port_forwards: next });
                            }}
                            className={`${inputClass(Boolean(problemFor(workflow.problems, `${base}.external_port_end`)))} font-mono text-xs`}
                          />
                        </div>

                        <div className="sm:col-span-3">
                          <label className="mb-1 block text-[11px] font-medium text-slate-500">Internal IP</label>
                          <input
                            type="text"
                            required
                            placeholder="192.168.10.20"
                            value={pf.internal_ip}
                            onChange={(e) => {
                              const next = [...routerDraft.port_forwards];
                              next[idx] = { ...next[idx], internal_ip: e.target.value };
                              setRouterDraft({ ...routerDraft, port_forwards: next });
                            }}
                            className={`${inputClass(Boolean(problemFor(workflow.problems, `${base}.internal_ip`)))} font-mono text-xs`}
                          />
                        </div>

                        <div className="sm:col-span-2">
                          <label className="mb-1 block text-[11px] font-medium text-slate-500">Int Port (opt)</label>
                          <input
                            type="number"
                            min={1}
                            max={65535}
                            disabled={isRange}
                            placeholder={isRange ? "Same" : "Same"}
                            value={pf.internal_port ?? ""}
                            onChange={(e) => {
                              const val = e.target.value ? Number(e.target.value) : undefined;
                              const next = [...routerDraft.port_forwards];
                              next[idx] = { ...next[idx], internal_port: val };
                              setRouterDraft({ ...routerDraft, port_forwards: next });
                            }}
                            className={`${inputClass(Boolean(problemFor(workflow.problems, `${base}.internal_port`)))} font-mono text-xs disabled:bg-slate-100`}
                          />
                        </div>

                        <div className="flex justify-end pt-5 sm:col-span-1">
                          <button
                            type="button"
                            onClick={() => {
                              const next = routerDraft.port_forwards.filter((_, i) => i !== idx);
                              setRouterDraft({ ...routerDraft, port_forwards: next });
                            }}
                            className="rounded-lg p-2 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                            aria-label="Remove port forward"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </SectionCard>

          <IotSettings
            iot={routerDraft.iot}
            onChange={(iot) => setRouterDraft({ ...routerDraft, iot })}
            passphrase={iotPassphrase}
            onPassphraseChange={setIotPassphrase}
            problems={workflow.problems}
            capability={capabilities?.features.iot}
            live={status?.iot}
            band={cfgData.config.profiles.router.wifi.band}
          />

          <div className="flex items-center justify-end gap-3">
            <button
              type="button"
              onClick={() => hydrate(cfgData, "router")}
              className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Discard
            </button>
            <button
              type="submit"
              disabled={workflow.validating || workflow.applying || Boolean(status?.pending_confirm)}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-sm font-semibold text-white shadow-xs hover:bg-indigo-700 disabled:opacity-50"
            >
              <Save className="h-4 w-4" />
              {workflow.validating ? "Validating..." : workflow.applying ? "Applying..." : "Save Router Settings"}
            </button>
          </div>
        </form>
      ) : (
        <form onSubmit={handleSaveBridge} className="space-y-6">
          <SectionCard
            title="Bridge Management Interface (br0)"
            description="IP address used to reach SSH and this Web UI when running in Bridge mode."
          >
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field label="Addressing Method" htmlFor="br-method">
                <select
                  id="br-method"
                  value={bridgeDraft.management.method}
                  onChange={(e) => {
                    const method = e.target.value as "dhcp" | "static";
                    setBridgeDraft({
                      ...bridgeDraft,
                      management:
                        method === "dhcp"
                          ? { method: "dhcp" }
                          : {
                              method: "static",
                              address: bridgeDraft.management.address ?? "192.168.1.50",
                              prefix: bridgeDraft.management.prefix ?? 24,
                              gateway: bridgeDraft.management.gateway ?? "192.168.1.1",
                              dns: bridgeDraft.management.dns ?? [],
                            },
                    });
                  }}
                  className={inputClass()}
                >
                  <option value="dhcp">DHCP (via {hostname}.local)</option>
                  <option value="static">Static IPv4</option>
                </select>
              </Field>

              {bridgeDraft.management.method === "static" && (
                <>
                  <Field
                    label="Management IP"
                    htmlFor="br-ip"
                    error={problemFor(workflow.problems, "profiles.bridge.management.address")}
                  >
                    <input
                      id="br-ip"
                      type="text"
                      required
                      value={bridgeDraft.management.address ?? ""}
                      onChange={(e) =>
                        setBridgeDraft({
                          ...bridgeDraft,
                          management: { ...bridgeDraft.management, address: e.target.value },
                        })
                      }
                      className={inputClass(
                        Boolean(problemFor(workflow.problems, "profiles.bridge.management.address")),
                      )}
                    />
                  </Field>
                  <Field
                    label="Prefix (/16–/30)"
                    htmlFor="br-prefix"
                    error={problemFor(workflow.problems, "profiles.bridge.management.prefix")}
                  >
                    <input
                      id="br-prefix"
                      type="number"
                      min={16}
                      max={30}
                      required
                      value={bridgeDraft.management.prefix ?? 24}
                      onChange={(e) =>
                        setBridgeDraft({
                          ...bridgeDraft,
                          management: { ...bridgeDraft.management, prefix: Number(e.target.value) },
                        })
                      }
                      className={inputClass(
                        Boolean(problemFor(workflow.problems, "profiles.bridge.management.prefix")),
                      )}
                    />
                  </Field>
                  <Field
                    label="Gateway (optional)"
                    htmlFor="br-gw"
                    error={problemFor(workflow.problems, "profiles.bridge.management.gateway")}
                  >
                    <input
                      id="br-gw"
                      type="text"
                      value={bridgeDraft.management.gateway ?? ""}
                      onChange={(e) =>
                        setBridgeDraft({
                          ...bridgeDraft,
                          management: { ...bridgeDraft.management, gateway: e.target.value },
                        })
                      }
                      className={inputClass(
                        Boolean(problemFor(workflow.problems, "profiles.bridge.management.gateway")),
                      )}
                    />
                  </Field>
                </>
              )}
            </div>

            {bridgeDraft.management.method === "static" && (
              <div className="mt-4">
                <Field
                  label="DNS Servers (optional)"
                  htmlFor="br-dns"
                  hint="Comma-separated IPv4 addresses (up to 4)."
                >
                  <input
                    id="br-dns"
                    type="text"
                    placeholder="1.1.1.1, 8.8.8.8"
                    value={bridgeDnsText}
                    onChange={(e) => setBridgeDnsText(e.target.value)}
                    className={`${inputClass()} font-mono`}
                  />
                </Field>
              </div>
            )}

            <div className="mt-6 flex items-center justify-end gap-3 border-t border-slate-100 pt-4">
              <button
                type="button"
                onClick={() => hydrate(cfgData, "bridge")}
                className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Discard
              </button>
              <button
                type="submit"
                disabled={workflow.validating || workflow.applying || Boolean(status?.pending_confirm)}
                className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-sm font-semibold text-white shadow-xs hover:bg-indigo-700 disabled:opacity-50"
              >
                <Save className="h-4 w-4" />
                Save Bridge Settings
              </button>
            </div>
          </SectionCard>
        </form>
      )}

      {switchPskTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs">
          <form
            onSubmit={handleConfirmSwitchWithPsk}
            className="w-full max-w-md rounded-2xl border border-amber-200 bg-white p-6 shadow-2xl"
          >
            <div className="flex items-start gap-3">
              <div className="rounded-lg bg-amber-100 p-2 text-amber-800">
                <AlertTriangle className="h-5 w-5" />
              </div>
              <div>
                <h3 className="text-base font-bold text-slate-900">
                  Set Wi-Fi Passphrase for {switchPskTarget === "bridge" ? "Bridge" : "Router"} Mode
                </h3>
                <p className="mt-1 text-xs text-slate-600">
                  The {switchPskTarget} profile still uses the factory default Wi-Fi passphrase (
                  <code className="font-mono">rpi-router-setup</code>). Set a secure passphrase before switching modes.
                </p>
              </div>
            </div>

            <div className="mt-4 space-y-3">
              <Field label="Wi-Fi Network Name (SSID)" htmlFor="switch-mode-ssid">
                <input
                  id="switch-mode-ssid"
                  type="text"
                  required
                  maxLength={32}
                  value={switchSsid}
                  onChange={(e) => setSwitchSsid(e.target.value)}
                  className={inputClass()}
                />
              </Field>
              <Field
                label="New Wi-Fi Passphrase (WPA2-PSK)"
                htmlFor="switch-mode-psk"
                hint="8–63 printable ASCII characters; cannot be the factory default."
              >
                <div className="relative">
                  <input
                    id="switch-mode-psk"
                    type={showSwitchPsk ? "text" : "password"}
                    required
                    value={switchPsk}
                    onChange={(e) => setSwitchPsk(e.target.value)}
                    placeholder="Enter strong Wi-Fi passphrase"
                    className={`${inputClass()} pr-10`}
                  />
                  <button
                    type="button"
                    onClick={() => setShowSwitchPsk((v) => !v)}
                    className="absolute right-2.5 top-2 rounded p-0.5 text-slate-400 hover:text-slate-600"
                    aria-label="Toggle passphrase visibility"
                  >
                    {showSwitchPsk ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </button>
                </div>
              </Field>
            </div>

            {switchPskError && (
              <p className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-800">
                {switchPskError}
              </p>
            )}

            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setSwitchPskTarget(null)}
                className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
              >
                Continue Switch
              </button>
            </div>
          </form>
        </div>
      )}

      <RiskConfirmModal
        open={Boolean(workflow.pendingRisk)}
        risky={workflow.pendingRisk?.validation.risky ?? []}
        waitsForDfs={workflow.pendingRisk?.validation.waits_for_dfs ?? false}
        confirmTimeout={confirmTimeout}
        reconnectPreview={workflow.pendingRisk?.opts.reconnectPreview}
        applying={workflow.applying}
        onCancel={workflow.cancelRiskApply}
        onConfirmApply={workflow.confirmRiskApply}
      />
    </div>
  );
}
