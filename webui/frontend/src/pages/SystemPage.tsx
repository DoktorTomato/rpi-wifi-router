import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { KeyRound, Save, Sparkles } from "lucide-react";
import { ApiClientError, api } from "../api/client";
import type { ConfigGetResponse } from "../api/types";
import { Mascot } from "../components/Mascot";
import { RiskConfirmModal } from "../components/RiskConfirmModal";
import { Field, SectionCard, ValidationSummary, inputClass } from "../components/ui";
import { useAuth } from "../context/AuthContext";
import { useStatus } from "../context/StatusContext";
import { useToast } from "../context/ToastContext";
import { useApplyWorkflow } from "../hooks/useApplyWorkflow";
import { problemFor } from "../utils/format";

export function SystemPage() {
  const { status, capabilities, refreshStatus } = useStatus();
  const { markPasswordChanged, clearAuthenticated } = useAuth();
  const { pushToast } = useToast();
  const navigate = useNavigate();
  const workflow = useApplyWorkflow();

  const [cfgData, setCfgData] = useState<ConfigGetResponse | null>(null);
  const [hostname, setHostname] = useState("");
  const [country, setCountry] = useState("UA");
  const [confirmTimeout, setConfirmTimeout] = useState(180);

  // Admin password form
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [pwSaving, setPwSaving] = useState(false);
  const [pwError, setPwError] = useState<string | null>(null);

  // Factory reset modal
  const [resetOpen, setResetOpen] = useState(false);
  const [resetPhrase, setResetPhrase] = useState("");
  const [resetting, setResetting] = useState(false);

  const loadConfig = async () => {
    const data = await api.getConfig();
    setCfgData(data);
    setHostname(data.config.shared.hostname);
    setCountry(data.config.shared.country);
    setConfirmTimeout(data.config.shared.confirm_timeout);
  };

  useEffect(() => {
    void loadConfig();
  }, []);

  const handleSharedSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!cfgData) return;
    await workflow.submitPatch(
      {
        shared: {
          hostname: hostname.trim(),
          country,
          confirm_timeout: Number(confirmTimeout),
        },
      },
      {
        confirmTimeout: Number(confirmTimeout),
        reason: "Updated shared system settings",
        reconnectPreview: [
          `If in Bridge mode, access the router at http://${hostname.trim()}.local`,
          "Click Confirm & Keep in the amber banner to make the change permanent.",
        ],
        onSuccess: async () => {
          await loadConfig();
        },
      },
    );
  };

  const handlePasswordSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwError(null);
    if (newPassword.length < 8) {
      setPwError("New password must be at least 8 characters long.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setPwError("New passwords do not match.");
      return;
    }
    setPwSaving(true);
    try {
      await api.changePassword(currentPassword, newPassword);
      markPasswordChanged();
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      pushToast("success", "Admin password updated", "Your session has been refreshed.");
    } catch (err) {
      setPwError(err instanceof ApiClientError ? err.message : "Failed to update password");
    } finally {
      setPwSaving(false);
    }
  };

  const handleFactoryReset = async () => {
    setResetting(true);
    try {
      await api.resetConfig("factory reset from Web UI");
      pushToast(
        "info",
        "Factory reset complete",
        "Router restored to RPi-Router-Setup and admin password reset to default.",
      );
      clearAuthenticated();
      await refreshStatus();
      navigate("/login", { replace: true });
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        pushToast(
          "info",
          "Factory reset triggered",
          'Reconnect to Wi-Fi "RPi-Router-Setup" (passphrase: rpi-router-setup) and sign in with "admin".',
        );
        clearAuthenticated();
        navigate("/login", { replace: true });
        return;
      }
      pushToast(
        "error",
        "Factory reset failed",
        err instanceof ApiClientError ? err.message : "Unexpected error",
      );
    } finally {
      setResetting(false);
      setResetOpen(false);
      setResetPhrase("");
    }
  };

  if (!cfgData) {
    return <div className="p-6 text-sm text-slate-500">Loading system settings...</div>;
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-4">
        <Mascot name="cat_suit" size={80} />
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900">System</h1>
          <p className="mt-0.5 text-sm text-slate-500">
            Global router settings, Web UI administrator credentials, and factory recovery.
          </p>
        </div>
      </div>

      <ValidationSummary problems={workflow.problems} />

      <form onSubmit={handleSharedSubmit}>
        <SectionCard
          title="Shared Device Settings"
          description="Applied across all operation modes."
        >
          <div className="grid gap-5 sm:grid-cols-3">
            <Field
              label="Hostname"
              htmlFor="sys-hostname"
              hint="Used for mDNS (<hostname>.local) and /etc/hostname."
              error={problemFor(workflow.problems, "shared.hostname")}
            >
              <input
                id="sys-hostname"
                type="text"
                required
                value={hostname}
                onChange={(e) => setHostname(e.target.value)}
                className={inputClass(Boolean(problemFor(workflow.problems, "shared.hostname")))}
              />
            </Field>

            <Field
              label="Wi-Fi Country Code"
              htmlFor="sys-country"
              hint="Regulatory domain (ISO 3166-1 alpha-2)."
              error={problemFor(workflow.problems, "shared.country")}
            >
              <select
                id="sys-country"
                value={country}
                onChange={(e) => setCountry(e.target.value)}
                className={inputClass(Boolean(problemFor(workflow.problems, "shared.country")))}
              >
                {(capabilities?.wifi.countries ?? [country]).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </Field>

            <Field
              label="Commit-Confirm Window (seconds)"
              htmlFor="sys-timeout"
              hint="30–600 seconds before risky changes auto-rollback."
              error={problemFor(workflow.problems, "shared.confirm_timeout")}
            >
              <input
                id="sys-timeout"
                type="number"
                min={30}
                max={600}
                required
                value={confirmTimeout}
                onChange={(e) => setConfirmTimeout(Number(e.target.value))}
                className={inputClass(Boolean(problemFor(workflow.problems, "shared.confirm_timeout")))}
              />
            </Field>
          </div>

          <div className="mt-6 flex justify-end border-t border-slate-100 pt-4">
            <button
              type="submit"
              disabled={workflow.validating || workflow.applying || Boolean(status?.pending_confirm)}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-xs hover:bg-indigo-700 disabled:opacity-50"
            >
              <Save className="h-4 w-4" />
              Save Shared Settings
            </button>
          </div>
        </SectionCard>
      </form>

      <div className="grid gap-6 lg:grid-cols-2">
        <form onSubmit={handlePasswordSubmit}>
          <SectionCard
            title="Web UI Admin Password"
            description="Stored hashed (scrypt) in the unprivileged router-web state directory."
            icon={<Mascot name="pig_hacker" size={68} />}
            badge={<KeyRound className="h-4 w-4 text-slate-400" />}
          >
            <div className="space-y-4">
              <Field label="Current password" htmlFor="pw-current">
                <input
                  id="pw-current"
                  type="password"
                  required
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  className={inputClass()}
                />
              </Field>
              <Field label="New password" htmlFor="pw-new" hint="Minimum 8 characters.">
                <input
                  id="pw-new"
                  type="password"
                  required
                  minLength={8}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  className={inputClass()}
                />
              </Field>
              <Field label="Confirm new password" htmlFor="pw-confirm">
                <input
                  id="pw-confirm"
                  type="password"
                  required
                  minLength={8}
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className={inputClass()}
                />
              </Field>

              {pwError && (
                <p className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-800">
                  {pwError}
                </p>
              )}

              <button
                type="submit"
                disabled={pwSaving}
                className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
              >
                {pwSaving ? "Updating..." : "Update Password"}
              </button>
            </div>
          </SectionCard>
        </form>

        <div className="space-y-6">
          <SectionCard
            title="Quick Setup Wizard"
            description="Re-run the guided setup flow at any time."
            icon={<Mascot name="chicken_wizard" size={72} wide />}
          >
            <p className="text-sm text-slate-600">
              Walk through operation mode, Wi-Fi SSID &amp; passphrase, and LAN/management addressing step by step.
            </p>
            <Link
              to="/setup"
              className="mt-4 inline-flex items-center gap-2 rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-2 text-sm font-semibold text-indigo-700 hover:bg-indigo-100"
            >
              <Sparkles className="h-4 w-4" />
              Open Setup Wizard
            </Link>
          </SectionCard>

          <section className="rounded-xl border border-rose-200 bg-white shadow-xs">
            <div className="flex items-center gap-3.5 border-b border-rose-100 px-5 py-4">
              <Mascot name="chicken_angry" size={72} />
              <div>
                <h2 className="text-base font-semibold text-rose-950">Danger Zone: Factory Reset</h2>
                <p className="text-xs text-rose-700">Immediate reset — bypasses commit-confirm</p>
              </div>
            </div>
            <div className="p-5">
              <p className="text-sm text-slate-600">
                Restores <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-xs">config/default.json</code>{" "}
                (Router mode, Wi-Fi <code className="font-mono text-xs">RPi-Router-Setup</code>, LAN{" "}
                <code className="font-mono text-xs">192.168.10.1/24</code>) and resets the Web UI admin password back to{" "}
                <code className="font-mono text-xs">admin</code>.
              </p>
              <button
                type="button"
                onClick={() => setResetOpen(true)}
                className="mt-4 rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white shadow-xs hover:bg-rose-700"
              >
                Factory Reset Router
              </button>
            </div>
          </section>
        </div>
      </div>

      {resetOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs">
          <div className="w-full max-w-md rounded-2xl border border-rose-200 bg-white p-6 shadow-2xl">
            <div className="flex items-center gap-3.5">
              <Mascot name="chicken_angry" size={84} />
              <h3 className="text-base font-bold text-rose-950">Confirm Factory Reset</h3>
            </div>
            <p className="mt-2 text-sm text-slate-600">
              All active network rules, Wi-Fi settings, DHCP reservations, port forwards, and your Web UI admin
              password will be reset immediately. This cannot be undone by commit-confirm.
            </p>
            <div className="mt-4">
              <label htmlFor="confirm-reset-input" className="block text-xs font-medium text-slate-700">
                Type <code className="font-mono font-bold text-rose-700">RESET</code> to confirm:
              </label>
              <input
                id="confirm-reset-input"
                type="text"
                value={resetPhrase}
                onChange={(e) => setResetPhrase(e.target.value)}
                placeholder="RESET"
                className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm focus:border-rose-500 focus:outline-none focus:ring-2 focus:ring-rose-100"
              />
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                disabled={resetting}
                onClick={() => {
                  setResetOpen(false);
                  setResetPhrase("");
                }}
                className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={resetting || resetPhrase !== "RESET"}
                onClick={() => void handleFactoryReset()}
                className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-700 disabled:opacity-40"
              >
                {resetting ? "Resetting..." : "Reset Everything"}
              </button>
            </div>
          </div>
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
