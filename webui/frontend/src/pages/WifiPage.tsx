import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Eye, EyeOff, Save, Wifi } from "lucide-react";
import { api } from "../api/client";
import type { CapabilitiesResponse, ConfigGetResponse } from "../api/types";
import { Mascot } from "../components/Mascot";
import { RiskConfirmModal } from "../components/RiskConfirmModal";
import { Field, SectionCard, StatusPill, ValidationSummary, inputClass } from "../components/ui";
import { useStatus } from "../context/StatusContext";
import { useApplyWorkflow } from "../hooks/useApplyWorkflow";
import { problemFor } from "../utils/format";

const DEFAULT_WIFI_PSK = "rpi-router-setup";

export function WifiPage() {
  const { status, capabilities: globalCaps, refreshCapabilities } = useStatus();
  const workflow = useApplyWorkflow();

  const [cfgData, setCfgData] = useState<ConfigGetResponse | null>(null);
  const [caps, setCaps] = useState<CapabilitiesResponse | null>(globalCaps);
  const [loading, setLoading] = useState(true);
  const [selectedProfile, setSelectedProfile] = useState<"router" | "bridge">("router");

  const [ssid, setSsid] = useState("");
  const [passphrase, setPassphrase] = useState("");
  const [showPassphrase, setShowPassphrase] = useState(false);
  const [country, setCountry] = useState("UA");
  const [band, setBand] = useState<"2.4" | "5">("2.4");
  const [channel, setChannel] = useState<number>(6);

  const loadFormFromConfig = (data: ConfigGetResponse, profileKey: "router" | "bridge") => {
    const wifi = data.config.profiles[profileKey].wifi;
    setSsid(wifi.ssid);
    setPassphrase("");
    setCountry(data.config.shared.country);
    setBand(wifi.band);
    setChannel(wifi.channel);
  };

  const fetchConfig = async (keepSelected?: "router" | "bridge") => {
    setLoading(true);
    try {
      const data = await api.getConfig();
      setCfgData(data);
      const profileKey =
        keepSelected ?? (data.config.active_mode === "bridge" ? "bridge" : "router");
      setSelectedProfile(profileKey);
      loadFormFromConfig(data, profileKey);
      const c = await refreshCapabilities(data.config.shared.country);
      if (c) setCaps(c);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void fetchConfig();
  }, []);

  const handleCountryChange = async (nextCountry: string) => {
    setCountry(nextCountry);
    const nextCaps = await api.getCapabilities(nextCountry);
    setCaps(nextCaps);
  };

  const handleProfileSwitch = (profileKey: "router" | "bridge") => {
    setSelectedProfile(profileKey);
    workflow.setProblems([]);
    if (cfgData) loadFormFromConfig(cfgData, profileKey);
  };

  const channelOptions = useMemo(() => {
    return caps?.wifi.channels[band] ?? [];
  }, [caps, band]);

  const handleBandChange = (nextBand: "2.4" | "5") => {
    setBand(nextBand);
    const nextList = caps?.wifi.channels[nextBand] ?? [];
    const firstAllowed = nextList.find((c) => c.allowed);
    if (firstAllowed && !nextList.some((c) => c.channel === channel && c.allowed)) {
      setChannel(firstAllowed.channel);
    }
  };

  const selectedChannelInfo = channelOptions.find((c) => c.channel === channel);
  const activeMode = cfgData?.config.active_mode ?? status?.mode ?? "router";
  const editingActive = selectedProfile === activeMode;
  const selectedUsesDefaultPsk = cfgData?.default_passphrase_profiles?.[selectedProfile] ?? false;
  const wifiBasePath = `profiles.${selectedProfile}.wifi`;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!cfgData) return;
    if (passphrase === DEFAULT_WIFI_PSK) {
      workflow.setProblems([
        {
          path: `${wifiBasePath}.passphrase`,
          message: "Please choose a passphrase other than the factory default.",
        },
      ]);
      return;
    }

    const wifiPatch: Record<string, unknown> = {
      ssid: ssid.trim(),
      band,
      channel: Number(channel),
      security: "wpa2-psk",
    };
    if (passphrase.length > 0) {
      wifiPatch.passphrase = passphrase;
    }

    const patch: Record<string, unknown> = {
      profiles: {
        [selectedProfile]: {
          wifi: wifiPatch,
        },
      },
    };
    if (country !== cfgData.config.shared.country) {
      patch.shared = { country };
    }

    await workflow.submitPatch(patch, {
      confirmTimeout: cfgData.config.shared.confirm_timeout,
      reason: `Updated ${selectedProfile} Wi-Fi settings`,
      reconnectTitle: "Reconfiguring Wi-Fi Access Point",
      reconnectPreview: [
        `Reconnect your device to Wi-Fi network "${ssid.trim()}".`,
        ...(passphrase ? ["Use the new Wi-Fi passphrase you just entered."] : []),
        "Return to this page and click Confirm & Keep before the timer expires.",
      ],
      onSuccess: async () => {
        await fetchConfig(selectedProfile);
      },
    });
  };

  if (loading || !cfgData) {
    return <div className="p-6 text-sm text-slate-500">Loading Wi-Fi configuration...</div>;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Wi-Fi Access Point</h1>
          <p className="mt-0.5 text-sm text-slate-500">
            Configure SSID, WPA2-PSK security, frequency band, regulatory country, and radio channel.
          </p>
        </div>
        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-2xs">
          {(["router", "bridge"] as const).map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => handleProfileSwitch(key)}
              className={`rounded-md px-3 py-1.5 text-xs font-semibold capitalize transition ${
                selectedProfile === key
                  ? "bg-indigo-600 text-white"
                  : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              {key} profile {activeMode === key ? "(Active)" : ""}
            </button>
          ))}
        </div>
      </div>

      <ValidationSummary problems={workflow.problems} />

      <form onSubmit={handleSubmit} className="space-y-6">
        <SectionCard
          title={`${selectedProfile === "router" ? "Router" : "Bridge"} Wi-Fi Settings`}
          description={
            editingActive
              ? "Changes apply immediately to wlan0 and trigger commit-confirm protection."
              : "Editing an inactive profile saves settings without restarting live Wi-Fi."
          }
          badge={
            <StatusPill tone={editingActive ? "green" : "slate"}>
              {editingActive ? "Active Profile" : "Inactive Profile"}
            </StatusPill>
          }
        >
          {selectedUsesDefaultPsk && (
            <div className="mb-5 flex items-center gap-3.5 rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-900">
              <Mascot name="pig_hacker" size={68} />
              <p>
                The <span className="font-semibold capitalize">{selectedProfile}</span> profile still uses the factory
                default Wi-Fi passphrase (<code className="font-mono">rpi-router-setup</code>). Enter a new passphrase
                below before using this mode.
              </p>
            </div>
          )}
          <div className="grid gap-5 sm:grid-cols-2">
            <Field
              label="Network Name (SSID)"
              htmlFor="wifi-ssid"
              hint="1–32 UTF-8 bytes"
              error={problemFor(workflow.problems, `${wifiBasePath}.ssid`)}
            >
              <input
                id="wifi-ssid"
                type="text"
                required
                maxLength={32}
                value={ssid}
                onChange={(e) => setSsid(e.target.value)}
                className={inputClass(Boolean(problemFor(workflow.problems, `${wifiBasePath}.ssid`)))}
              />
            </Field>

            <Field
              label="WPA2-PSK Passphrase"
              htmlFor="wifi-psk"
              hint={
                selectedUsesDefaultPsk
                  ? "Currently set to the factory default. Enter a new 8–63 character passphrase."
                  : cfgData.config.profiles[selectedProfile].wifi.psk_set
                    ? "Passphrase is stored securely in the manager database. Leave blank to keep current."
                    : "8–63 printable ASCII characters."
              }
              error={problemFor(workflow.problems, `${wifiBasePath}.passphrase`)}
            >
              <div className="relative">
                <input
                  id="wifi-psk"
                  type={showPassphrase ? "text" : "password"}
                  value={passphrase}
                  onChange={(e) => setPassphrase(e.target.value)}
                  placeholder="Leave blank to keep current passphrase"
                  className={`${inputClass(
                    Boolean(problemFor(workflow.problems, `${wifiBasePath}.passphrase`)),
                  )} pr-10`}
                />
                <button
                  type="button"
                  onClick={() => setShowPassphrase((v) => !v)}
                  className="absolute right-2.5 top-2 rounded p-0.5 text-slate-400 hover:text-slate-600"
                  aria-label="Toggle passphrase visibility"
                >
                  {showPassphrase ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </Field>

            <Field
              label="Regulatory Country (Shared)"
              htmlFor="wifi-country"
              hint="Applies globally across profiles and determines allowed channels."
              error={problemFor(workflow.problems, "shared.country")}
            >
              <select
                id="wifi-country"
                value={country}
                onChange={(e) => void handleCountryChange(e.target.value)}
                className={inputClass(Boolean(problemFor(workflow.problems, "shared.country")))}
              >
                {(caps?.wifi.countries ?? [country]).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </Field>

            <Field
              label="Frequency Band"
              htmlFor="wifi-band"
              hint="2.4 GHz offers longer range; 5 GHz offers higher throughput."
              error={problemFor(workflow.problems, `${wifiBasePath}.band`)}
            >
              <select
                id="wifi-band"
                value={band}
                onChange={(e) => handleBandChange(e.target.value as "2.4" | "5")}
                className={inputClass(Boolean(problemFor(workflow.problems, `${wifiBasePath}.band`)))}
              >
                <option value="2.4">2.4 GHz (802.11g/n)</option>
                <option value="5">5 GHz (802.11a/n/ac)</option>
              </select>
            </Field>

            <Field
              label="Channel"
              htmlFor="wifi-channel"
              hint={
                caps?.wifi.dfs
                  ? "DFS channels require radar detection before broadcasting."
                  : "DFS channels are disabled on this hardware."
              }
              error={problemFor(workflow.problems, `${wifiBasePath}.channel`)}
            >
              <select
                id="wifi-channel"
                value={channel}
                onChange={(e) => setChannel(Number(e.target.value))}
                className={inputClass(Boolean(problemFor(workflow.problems, `${wifiBasePath}.channel`)))}
              >
                {channelOptions.map((opt) => (
                  <option key={opt.channel} value={opt.channel} disabled={!opt.allowed}>
                    Channel {opt.channel}
                    {opt.dfs ? (opt.allowed ? " (DFS)" : " (DFS — unsupported)") : ""}
                  </option>
                ))}
              </select>
            </Field>

            <Field label="Security" hint="WPA3 transition is planned for a future release.">
              <div className="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-600">
                <Wifi className="h-4 w-4 text-slate-400" />
                WPA2-PSK (CCMP / AES)
              </div>
            </Field>
          </div>

          {selectedChannelInfo?.dfs && (
            <div className="mt-4 flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-900">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
              <p>
                Channel {selectedChannelInfo.channel} uses Dynamic Frequency Selection (DFS). After applying,
                hostapd will perform radar detection (CAC) for ~60 seconds before the Wi-Fi network appears.
              </p>
            </div>
          )}

          <div className="mt-6 flex items-center justify-end gap-3 border-t border-slate-100 pt-4">
            <button
              type="button"
              onClick={() => loadFormFromConfig(cfgData, selectedProfile)}
              className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Discard
            </button>
            <button
              type="submit"
              disabled={workflow.validating || workflow.applying || Boolean(status?.pending_confirm)}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-xs hover:bg-indigo-700 disabled:opacity-50"
            >
              <Save className="h-4 w-4" />
              {workflow.validating ? "Validating..." : workflow.applying ? "Applying..." : "Save Wi-Fi Settings"}
            </button>
          </div>
        </SectionCard>
      </form>

      <RiskConfirmModal
        open={Boolean(workflow.pendingRisk)}
        risky={workflow.pendingRisk?.validation.risky ?? []}
        waitsForDfs={workflow.pendingRisk?.validation.waits_for_dfs ?? false}
        confirmTimeout={cfgData.config.shared.confirm_timeout}
        reconnectPreview={workflow.pendingRisk?.opts.reconnectPreview}
        applying={workflow.applying}
        onCancel={workflow.cancelRiskApply}
        onConfirmApply={workflow.confirmRiskApply}
      />
    </div>
  );
}
