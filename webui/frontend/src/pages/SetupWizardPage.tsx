import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  ArrowRightLeft,
  Check,
  CheckCircle2,
  Eye,
  EyeOff,
  Lock,
  Radio,
  Router as RouterIcon,
  ShieldCheck,
} from "lucide-react";
import { ApiClientError, api } from "../api/client";
import type { CapabilitiesResponse, ConfigGetResponse, ValidateResponse } from "../api/types";
import { Mascot } from "../components/Mascot";
import { Field, SectionCard, StatusPill, ValidationSummary, inputClass } from "../components/ui";
import { useAuth } from "../context/AuthContext";
import { useStatus } from "../context/StatusContext";
import { useToast } from "../context/ToastContext";
import { problemFor, riskLabel } from "../utils/format";

const DEFAULT_WIFI_PSK = "rpi-router-setup";

const STEPS = [
  { id: 1, title: "Admin Password" },
  { id: 2, title: "Operation Mode" },
  { id: 3, title: "Wi-Fi Network" },
  { id: 4, title: "Network & Review" },
];

export function SetupWizardPage() {
  const { passwordIsDefault, markPasswordChanged } = useAuth();
  const { status, refreshStatus, startReconnectWatch } = useStatus();
  const { pushToast } = useToast();
  const navigate = useNavigate();

  const [step, setStep] = useState(1);
  const [loading, setLoading] = useState(true);
  const [cfgData, setCfgData] = useState<ConfigGetResponse | null>(null);
  const [caps, setCaps] = useState<CapabilitiesResponse | null>(null);

  // Step 1: Admin Password
  const [currentAdminPw, setCurrentAdminPw] = useState("admin");
  const [newAdminPw, setNewAdminPw] = useState("");
  const [confirmAdminPw, setConfirmAdminPw] = useState("");
  const [adminPwError, setAdminPwError] = useState<string | null>(null);
  const [savingPw, setSavingPw] = useState(false);

  // Step 2: Mode
  const [mode, setMode] = useState<"router" | "bridge">("router");

  // Step 3: Wi-Fi
  const [ssid, setSsid] = useState("My-RPi-Router");
  const [wifiPsk, setWifiPsk] = useState("");
  const [showWifiPsk, setShowWifiPsk] = useState(false);
  const [country, setCountry] = useState("UA");
  const [band, setBand] = useState<"2.4" | "5">("2.4");
  const [channel, setChannel] = useState<number>(6);
  const [wifiStepError, setWifiStepError] = useState<string | null>(null);

  // Step 4: Network
  const [hostname, setHostname] = useState("rpi-router");
  const [confirmTimeout, setConfirmTimeout] = useState(180);
  const [lanAddress, setLanAddress] = useState("192.168.10.1");
  const [lanPrefix, setLanPrefix] = useState(24);
  const [dhcpStart, setDhcpStart] = useState("192.168.10.50");
  const [dhcpEnd, setDhcpEnd] = useState("192.168.10.150");
  const [bridgeMethod, setBridgeMethod] = useState<"dhcp" | "static">("dhcp");
  const [bridgeIp, setBridgeIp] = useState("192.168.1.50");
  const [bridgePrefix, setBridgePrefix] = useState(24);
  const [bridgeGateway, setBridgeGateway] = useState("192.168.1.1");

  const [validation, setValidation] = useState<ValidateResponse | null>(null);
  const [validating, setValidating] = useState(false);
  const [applying, setApplying] = useState(false);

  useEffect(() => {
    const init = async () => {
      try {
        const data = await api.getConfig();
        setCfgData(data);
        const active = data.config.active_mode === "bridge" ? "bridge" : "router";
        setMode(active);
        const activeWifi = data.config.profiles[active].wifi;
        setSsid(activeWifi.ssid === "RPi-Router-Setup" ? "My-RPi-Router" : activeWifi.ssid);
        setCountry(data.config.shared.country);
        setBand(activeWifi.band);
        setChannel(activeWifi.channel);
        setHostname(data.config.shared.hostname);
        setConfirmTimeout(data.config.shared.confirm_timeout);

        const r = data.config.profiles.router;
        setLanAddress(r.lan.address);
        setLanPrefix(r.lan.prefix);
        setDhcpStart(r.lan.dhcp.range_start);
        setDhcpEnd(r.lan.dhcp.range_end);

        const b = data.config.profiles.bridge.management;
        setBridgeMethod(b.method);
        if (b.address) setBridgeIp(b.address);
        if (b.prefix) setBridgePrefix(b.prefix);
        if (b.gateway) setBridgeGateway(b.gateway);

        const c = await api.getCapabilities(data.config.shared.country);
        setCaps(c);
      } finally {
        setLoading(false);
      }
    };
    void init();
  }, []);

  const channelOptions = useMemo(() => caps?.wifi.channels[band] ?? [], [caps, band]);

  const selectedModeUsesDefaultPsk = cfgData
    ? (cfgData.default_passphrase_profiles?.[mode] ?? cfgData.using_default_passphrase)
    : true;

  const handleSelectMode = (nextMode: "router" | "bridge") => {
    setMode(nextMode);
    setWifiStepError(null);
    if (!cfgData) return;
    const nextWifi = cfgData.config.profiles[nextMode].wifi;
    setSsid(nextWifi.ssid === "RPi-Router-Setup" ? "My-RPi-Router" : nextWifi.ssid);
    setBand(nextWifi.band);
    setChannel(nextWifi.channel);
  };

  const buildPatch = (): Record<string, unknown> => {
    const wifiPatch: Record<string, unknown> = {
      ssid: ssid.trim(),
      band,
      channel: Number(channel),
      security: "wpa2-psk",
    };
    if (wifiPsk.length > 0) {
      wifiPatch.passphrase = wifiPsk;
    }

    if (mode === "router") {
      return {
        active_mode: "router",
        shared: { hostname: hostname.trim(), country, confirm_timeout: Number(confirmTimeout) },
        profiles: {
          router: {
            lan: {
              address: lanAddress.trim(),
              prefix: Number(lanPrefix),
              dhcp: {
                enabled: true,
                range_start: dhcpStart.trim(),
                range_end: dhcpEnd.trim(),
              },
            },
            wifi: wifiPatch,
          },
        },
      };
    }

    return {
      active_mode: "bridge",
      shared: { hostname: hostname.trim(), country, confirm_timeout: Number(confirmTimeout) },
      profiles: {
        bridge: {
          management:
            bridgeMethod === "dhcp"
              ? { method: "dhcp", address: null, prefix: null, gateway: null, dns: null }
              : {
                  method: "static",
                  address: bridgeIp.trim(),
                  prefix: Number(bridgePrefix),
                  gateway: bridgeGateway.trim() || null,
                },
          wifi: wifiPatch,
        },
      },
    };
  };

  const runDryValidation = async () => {
    setValidating(true);
    try {
      const val = await api.validateConfig(buildPatch());
      setValidation(val);
      return val;
    } catch (err) {
      pushToast(
        "error",
        "Validation failed",
        err instanceof ApiClientError ? err.message : "Could not validate settings",
      );
      return null;
    } finally {
      setValidating(false);
    }
  };

  const handleStep1Next = async () => {
    setAdminPwError(null);
    if (!passwordIsDefault && !newAdminPw) {
      setStep(2);
      return;
    }
    if (newAdminPw.length < 8) {
      setAdminPwError("New admin password must be at least 8 characters long.");
      return;
    }
    if (newAdminPw !== confirmAdminPw) {
      setAdminPwError("Passwords do not match.");
      return;
    }
    setSavingPw(true);
    try {
      await api.changePassword(currentAdminPw, newAdminPw);
      markPasswordChanged();
      pushToast("success", "Admin password set", "Proceeding to operation mode selection.");
      setStep(2);
    } catch (err) {
      setAdminPwError(err instanceof ApiClientError ? err.message : "Failed to update admin password");
    } finally {
      setSavingPw(false);
    }
  };

  const handleStep3Next = async () => {
    setWifiStepError(null);
    if (!ssid.trim()) {
      setWifiStepError("Wi-Fi SSID is required.");
      return;
    }
    if (selectedModeUsesDefaultPsk && !wifiPsk) {
      const modeLabel = mode === "bridge" ? "Bridge" : "Router";
      setWifiStepError(
        `You must set a new Wi-Fi passphrase for ${modeLabel} mode (it still uses the factory default).`,
      );
      return;
    }
    if (wifiPsk && (wifiPsk.length < 8 || wifiPsk.length > 63)) {
      setWifiStepError("Wi-Fi passphrase must be between 8 and 63 ASCII characters.");
      return;
    }
    if (wifiPsk === DEFAULT_WIFI_PSK) {
      setWifiStepError("Please choose a passphrase other than the factory default.");
      return;
    }
    setStep(4);
    await runDryValidation();
  };

  const handleFinish = async () => {
    const val = await runDryValidation();
    if (!val || !val.valid) {
      pushToast("error", "Cannot finish setup", "Fix the validation errors listed below.");
      return;
    }

    const patch = buildPatch();
    const targetUrl =
      mode === "router"
        ? `http://${lanAddress.trim()}`
        : bridgeMethod === "static"
          ? `http://${bridgeIp.trim()}`
          : `http://${hostname.trim()}.local`;

    setApplying(true);
    try {
      const res = await api.applyConfig(patch, {
        completeSetup: true,
        reason: "Quick Setup Wizard",
      });
      await refreshStatus();
      if (res.status === "pending_confirm") {
        pushToast(
          "info",
          "Setup applied — confirm to keep",
          `Connect to "${ssid.trim()}" and click Confirm & Keep within ${res.remaining_seconds ?? confirmTimeout}s to finalize.`,
        );
      } else {
        pushToast("success", "Setup complete", `Router configured (snapshot v${res.version}).`);
      }
      navigate("/", { replace: true });
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        startReconnectWatch({
          title: "Applying Quick Setup Configuration",
          steps: [
            `Connect your device to Wi-Fi network "${ssid.trim()}" using your new passphrase.`,
            `Open ${targetUrl} in your browser.`,
            "Click Confirm & Keep in the amber banner to make setup permanent.",
          ],
          newUrl: targetUrl,
        });
        return;
      }
      pushToast(
        "error",
        "Setup failed",
        err instanceof ApiClientError ? err.message : "Unexpected apply error",
      );
    } finally {
      setApplying(false);
    }
  };

  if (loading || !cfgData) {
    return <div className="p-6 text-sm text-slate-500">Loading Quick Setup Wizard...</div>;
  }

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div className="flex flex-wrap items-center gap-4">
        <Mascot name="chicken_wizard" size={92} wide />
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">Quick Setup Wizard</h1>
          <p className="text-sm text-slate-500">
            Configure admin credentials, operation mode, Wi-Fi security, and addressing.
          </p>
        </div>
      </div>

      {/* Stepper */}
      <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {STEPS.map((s) => {
          const done = step > s.id;
          const active = step === s.id;
          return (
            <li
              key={s.id}
              className={`flex items-center gap-2 rounded-xl border px-3 py-2.5 text-xs font-semibold ${
                active
                  ? "border-indigo-500 bg-indigo-50 text-indigo-800"
                  : done
                    ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                    : "border-slate-200 bg-white text-slate-500"
              }`}
            >
              <span
                className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] ${
                  active
                    ? "bg-indigo-600 text-white"
                    : done
                      ? "bg-emerald-600 text-white"
                      : "bg-slate-200 text-slate-600"
                }`}
              >
                {done ? <Check className="h-3 w-3" /> : s.id}
              </span>
              <span className="truncate">{s.title}</span>
            </li>
          );
        })}
      </ol>

      {/* Step 1: Admin Password */}
      {step === 1 && (
        <SectionCard
          title="Step 1: Set Web UI Admin Password"
          description={
            passwordIsDefault
              ? "Replace the default admin password before configuring your network."
              : "Your admin password is already customized. You can update it now or continue."
          }
          badge={
            !passwordIsDefault ? (
              <StatusPill tone="green">
                <CheckCircle2 className="h-3.5 w-3.5" /> Already set
              </StatusPill>
            ) : undefined
          }
        >
          <div className="space-y-4">
            {passwordIsDefault ? (
              <>
                <Field label="Current password" htmlFor="wiz-cur-pw">
                  <input
                    id="wiz-cur-pw"
                    type="password"
                    value={currentAdminPw}
                    onChange={(e) => setCurrentAdminPw(e.target.value)}
                    className={inputClass()}
                  />
                </Field>
                <div className="grid gap-4 sm:grid-cols-2">
                  <Field label="New admin password" htmlFor="wiz-new-pw" hint="At least 8 characters.">
                    <input
                      id="wiz-new-pw"
                      type="password"
                      value={newAdminPw}
                      onChange={(e) => setNewAdminPw(e.target.value)}
                      className={inputClass()}
                    />
                  </Field>
                  <Field label="Confirm new password" htmlFor="wiz-conf-pw">
                    <input
                      id="wiz-conf-pw"
                      type="password"
                      value={confirmAdminPw}
                      onChange={(e) => setConfirmAdminPw(e.target.value)}
                      className={inputClass()}
                    />
                  </Field>
                </div>
              </>
            ) : (
              <div className="flex items-center gap-3.5 rounded-lg border border-emerald-200 bg-emerald-50 p-3.5 text-sm text-emerald-900">
                <Mascot name="chicken_thumbs_up" size={68} />
                <p>
                  Your Web UI admin password is already configured. Click Next to continue, or change it later in System settings.
                </p>
              </div>
            )}

            {adminPwError && (
              <p className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-800">
                {adminPwError}
              </p>
            )}

            <div className="flex justify-end pt-2">
              <button
                type="button"
                disabled={savingPw}
                onClick={() => void handleStep1Next()}
                className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {savingPw ? "Saving..." : passwordIsDefault ? "Save & Continue" : "Next"}
                <ArrowRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        </SectionCard>
      )}

      {/* Step 2: Operation Mode */}
      {step === 2 && (
        <SectionCard
          title="Step 2: Choose Operation Mode"
          description="Select how Ethernet (eth0) and Wi-Fi (wlan0) should work together."
        >
          <div className="grid gap-4 sm:grid-cols-3">
            <button
              type="button"
              onClick={() => handleSelectMode("router")}
              className={`rounded-xl border p-4 text-left transition ${
                mode === "router"
                  ? "border-indigo-500 bg-indigo-50/50 ring-1 ring-indigo-500"
                  : "border-slate-200 bg-white hover:border-slate-300"
              }`}
            >
              <RouterIcon className="h-5 w-5 text-indigo-600" />
              <p className="mt-2.5 text-sm font-semibold text-slate-900">Router / Access Point</p>
              <p className="mt-1 text-xs text-slate-600">
                Ethernet is WAN, Wi-Fi is a private LAN with NAT, DHCP, DNS cache, and port forwarding.
              </p>
            </button>

            <button
              type="button"
              onClick={() => handleSelectMode("bridge")}
              className={`rounded-xl border p-4 text-left transition ${
                mode === "bridge"
                  ? "border-indigo-500 bg-indigo-50/50 ring-1 ring-indigo-500"
                  : "border-slate-200 bg-white hover:border-slate-300"
              }`}
            >
              <ArrowRightLeft className="h-5 w-5 text-indigo-600" />
              <p className="mt-2.5 text-sm font-semibold text-slate-900">Bridge Mode</p>
              <p className="mt-1 text-xs text-slate-600">
                L2 bridge between Ethernet and Wi-Fi without NAT. Upstream router handles DHCP.
              </p>
            </button>

            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 opacity-70">
              <div className="flex items-center justify-between">
                <Radio className="h-5 w-5 text-slate-400" />
                <Lock className="h-3.5 w-3.5 text-slate-400" />
              </div>
              <p className="mt-2.5 text-sm font-semibold text-slate-700">Station Mode</p>
              <p className="mt-1 text-xs text-slate-500">
                Station mode is configured on the Network page after setup.
              </p>
            </div>
          </div>

          <div className="mt-6 flex items-center justify-between">
            <button
              type="button"
              onClick={() => setStep(1)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              <ArrowLeft className="h-4 w-4" /> Back
            </button>
            <button
              type="button"
              onClick={() => setStep(3)}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
            >
              Next <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </SectionCard>
      )}

      {/* Step 3: Wi-Fi */}
      {step === 3 && (
        <SectionCard
          title="Step 3: Configure Wi-Fi Access Point"
          description="Set a unique SSID and a strong WPA2-PSK passphrase."
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Wi-Fi Network Name (SSID)" htmlFor="wiz-ssid">
              <input
                id="wiz-ssid"
                type="text"
                maxLength={32}
                value={ssid}
                onChange={(e) => setSsid(e.target.value)}
                className={inputClass()}
              />
            </Field>

            <Field
              label="Wi-Fi Passphrase (WPA2-PSK)"
              htmlFor="wiz-psk"
              hint={
                selectedModeUsesDefaultPsk
                  ? `Required: ${mode === "bridge" ? "Bridge" : "Router"} mode still uses the factory default passphrase. Enter 8–63 characters.`
                  : "Leave blank to keep this profile's existing passphrase, or enter a new one."
              }
            >
              <div className="relative">
                <input
                  id="wiz-psk"
                  type={showWifiPsk ? "text" : "password"}
                  value={wifiPsk}
                  onChange={(e) => setWifiPsk(e.target.value)}
                  placeholder="Enter strong Wi-Fi password"
                  className={`${inputClass()} pr-10`}
                />
                <button
                  type="button"
                  onClick={() => setShowWifiPsk((v) => !v)}
                  className="absolute right-2.5 top-2 rounded p-0.5 text-slate-400 hover:text-slate-600"
                >
                  {showWifiPsk ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </Field>

            <Field label="Country" htmlFor="wiz-country">
              <select
                id="wiz-country"
                value={country}
                onChange={async (e) => {
                  const next = e.target.value;
                  setCountry(next);
                  const c = await api.getCapabilities(next);
                  setCaps(c);
                }}
                className={inputClass()}
              >
                {(caps?.wifi.countries ?? [country]).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </Field>

            <div className="grid grid-cols-2 gap-3">
              <Field label="Band" htmlFor="wiz-band">
                <select
                  id="wiz-band"
                  value={band}
                  onChange={(e) => {
                    const nb = e.target.value as "2.4" | "5";
                    setBand(nb);
                    const first = caps?.wifi.channels[nb].find((c) => c.allowed);
                    if (first) setChannel(first.channel);
                  }}
                  className={inputClass()}
                >
                  <option value="2.4">2.4 GHz</option>
                  <option value="5">5 GHz</option>
                </select>
              </Field>
              <Field label="Channel" htmlFor="wiz-ch">
                <select
                  id="wiz-ch"
                  value={channel}
                  onChange={(e) => setChannel(Number(e.target.value))}
                  className={inputClass()}
                >
                  {channelOptions.map((opt) => (
                    <option key={opt.channel} value={opt.channel} disabled={!opt.allowed}>
                      Ch {opt.channel}
                      {opt.dfs ? " (DFS)" : ""}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
          </div>

          {wifiStepError && (
            <p className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-800">
              {wifiStepError}
            </p>
          )}

          <div className="mt-6 flex items-center justify-between">
            <button
              type="button"
              onClick={() => setStep(2)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              <ArrowLeft className="h-4 w-4" /> Back
            </button>
            <button
              type="button"
              onClick={() => void handleStep3Next()}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
            >
              Next: Network &amp; Review <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </SectionCard>
      )}

      {/* Step 4: Network & Review */}
      {step === 4 && (
        <SectionCard
          title="Step 4: Addressing & Review"
          description="Verify addressing settings and apply with commit-confirm safety."
        >
          <div className="space-y-5">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field
                label="Router Hostname"
                htmlFor="wiz-host"
                error={problemFor(validation?.problems ?? [], "shared.hostname")}
              >
                <input
                  id="wiz-host"
                  type="text"
                  value={hostname}
                  onChange={(e) => setHostname(e.target.value)}
                  className={inputClass(Boolean(problemFor(validation?.problems ?? [], "shared.hostname")))}
                />
              </Field>
              <Field
                label="Commit-Confirm Window (seconds)"
                htmlFor="wiz-confirm-timeout"
                hint="Time allowed to reconnect to the new Wi-Fi and click Confirm & Keep (30–600s)."
                error={problemFor(validation?.problems ?? [], "shared.confirm_timeout")}
              >
                <input
                  id="wiz-confirm-timeout"
                  type="number"
                  min={30}
                  max={600}
                  value={confirmTimeout}
                  onChange={(e) => setConfirmTimeout(Number(e.target.value))}
                  className={inputClass(
                    Boolean(problemFor(validation?.problems ?? [], "shared.confirm_timeout")),
                  )}
                />
              </Field>
            </div>

            {mode === "router" ? (
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Field
                  label="LAN IP"
                  htmlFor="wiz-lan-ip"
                  error={problemFor(validation?.problems ?? [], "profiles.router.lan.address")}
                >
                  <input
                    id="wiz-lan-ip"
                    type="text"
                    value={lanAddress}
                    onChange={(e) => setLanAddress(e.target.value)}
                    className={inputClass()}
                  />
                </Field>
                <Field label="Prefix" htmlFor="wiz-lan-prefix">
                  <input
                    id="wiz-lan-prefix"
                    type="number"
                    min={16}
                    max={30}
                    value={lanPrefix}
                    onChange={(e) => setLanPrefix(Number(e.target.value))}
                    className={inputClass()}
                  />
                </Field>
                <Field
                  label="DHCP Start"
                  htmlFor="wiz-dhcp-s"
                  error={problemFor(validation?.problems ?? [], "profiles.router.lan.dhcp.range_start")}
                >
                  <input
                    id="wiz-dhcp-s"
                    type="text"
                    value={dhcpStart}
                    onChange={(e) => setDhcpStart(e.target.value)}
                    className={inputClass()}
                  />
                </Field>
                <Field
                  label="DHCP End"
                  htmlFor="wiz-dhcp-e"
                  error={problemFor(validation?.problems ?? [], "profiles.router.lan.dhcp.range_end")}
                >
                  <input
                    id="wiz-dhcp-e"
                    type="text"
                    value={dhcpEnd}
                    onChange={(e) => setDhcpEnd(e.target.value)}
                    className={inputClass()}
                  />
                </Field>
              </div>
            ) : (
              <div className="grid gap-4 sm:grid-cols-4">
                <Field label="Bridge Management" htmlFor="wiz-br-m">
                  <select
                    id="wiz-br-m"
                    value={bridgeMethod}
                    onChange={(e) => setBridgeMethod(e.target.value as "dhcp" | "static")}
                    className={inputClass()}
                  >
                    <option value="dhcp">DHCP ({hostname}.local)</option>
                    <option value="static">Static IPv4</option>
                  </select>
                </Field>
                {bridgeMethod === "static" && (
                  <>
                    <Field label="Bridge IP" htmlFor="wiz-br-ip">
                      <input
                        id="wiz-br-ip"
                        type="text"
                        value={bridgeIp}
                        onChange={(e) => setBridgeIp(e.target.value)}
                        className={inputClass()}
                      />
                    </Field>
                    <Field label="Prefix" htmlFor="wiz-br-pref">
                      <input
                        id="wiz-br-pref"
                        type="number"
                        min={16}
                        max={30}
                        value={bridgePrefix}
                        onChange={(e) => setBridgePrefix(Number(e.target.value))}
                        className={inputClass()}
                      />
                    </Field>
                    <Field label="Gateway" htmlFor="wiz-br-gw">
                      <input
                        id="wiz-br-gw"
                        type="text"
                        value={bridgeGateway}
                        onChange={(e) => setBridgeGateway(e.target.value)}
                        className={inputClass()}
                      />
                    </Field>
                  </>
                )}
              </div>
            )}

            <ValidationSummary problems={validation?.problems ?? []} />

            {/* Summary box */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-700">
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 font-semibold text-slate-900">
                  <ShieldCheck className="h-4 w-4 text-emerald-600" />
                  Setup Summary
                </span>
                <button
                  type="button"
                  disabled={validating}
                  onClick={() => void runDryValidation()}
                  className="font-semibold text-indigo-600 hover:text-indigo-800"
                >
                  {validating ? "Checking..." : "Re-validate"}
                </button>
              </div>
              <dl className="mt-2.5 grid gap-2 sm:grid-cols-2">
                <div>
                  <dt className="text-slate-500">Mode</dt>
                  <dd className="font-semibold capitalize text-slate-900">{mode}</dd>
                </div>
                <div>
                  <dt className="text-slate-500">Wi-Fi SSID</dt>
                  <dd className="font-semibold text-slate-900">
                    {ssid} ({band} GHz, Ch {channel})
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Management Address</dt>
                  <dd className="font-mono font-semibold text-slate-900">
                    {mode === "router"
                      ? `http://${lanAddress}`
                      : bridgeMethod === "static"
                        ? `http://${bridgeIp}`
                        : `http://${hostname}.local`}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Commit-Confirm Protection</dt>
                  <dd className="font-semibold text-slate-900">
                    {validation?.risky.length
                      ? `Active (${validation.risky.map(riskLabel).join(", ")})`
                      : "Automatic"}
                  </dd>
                </div>
              </dl>
            </div>

            <div className="flex items-center justify-between pt-2">
              <button
                type="button"
                disabled={applying}
                onClick={() => setStep(3)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                <ArrowLeft className="h-4 w-4" /> Back
              </button>
              <button
                type="button"
                disabled={applying || validating || Boolean(status?.pending_confirm)}
                onClick={() => void handleFinish()}
                className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-5 py-2 text-sm font-semibold text-white shadow-xs hover:bg-emerald-700 disabled:opacity-50"
              >
                <Check className="h-4 w-4" />
                {applying ? "Applying Setup..." : "Apply & Finish Setup"}
              </button>
            </div>
          </div>
        </SectionCard>
      )}
    </div>
  );
}
