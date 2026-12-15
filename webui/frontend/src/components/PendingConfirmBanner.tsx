import { useEffect, useState } from "react";
import { AlertTriangle, Check, RotateCcw } from "lucide-react";
import { ApiClientError, api } from "../api/client";
import type { PendingConfirmInfo } from "../api/types";
import { useStatus } from "../context/StatusContext";
import { useToast } from "../context/ToastContext";
import { formatUptime, riskLabel } from "../utils/format";

export function PendingConfirmBanner({ pending }: { pending: PendingConfirmInfo }) {
  const { refreshStatus } = useStatus();
  const { pushToast } = useToast();
  const [secondsLeft, setSecondsLeft] = useState(pending.remaining_seconds);
  const [busy, setBusy] = useState<"confirm" | "rollback" | null>(null);

  useEffect(() => {
    const computeRemaining = () => {
      const targetMs = Date.parse(pending.expires_at);
      if (Number.isFinite(targetMs)) {
        return Math.max(0, Math.ceil((targetMs - Date.now()) / 1000));
      }
      return pending.remaining_seconds;
    };
    setSecondsLeft(computeRemaining());
    const id = window.setInterval(() => {
      setSecondsLeft((prev) => Math.max(0, prev - 1));
    }, 1000);
    return () => window.clearInterval(id);
  }, [pending.token, pending.expires_at, pending.remaining_seconds]);

  const handleConfirm = async () => {
    setBusy("confirm");
    try {
      const res = await api.confirmConfig(pending.token);
      pushToast("success", "Changes confirmed", `Snapshot v${res.version} is now permanent.`);
      await refreshStatus();
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Failed to confirm changes";
      pushToast("error", "Confirm failed", msg);
      await refreshStatus();
    } finally {
      setBusy(null);
    }
  };

  const handleRollback = async () => {
    setBusy("rollback");
    try {
      const res = await api.rollbackConfig("manual rollback from Web UI");
      pushToast("info", "Changes rolled back", `Restored snapshot v${res.version}.`);
      await refreshStatus();
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Rollback failed";
      pushToast("error", "Rollback failed", msg);
      await refreshStatus();
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="sticky top-0 z-30 border-b border-amber-300 bg-amber-50/95 backdrop-blur-sm">
      <div className="mx-auto flex max-w-6xl flex-col gap-3 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:px-6">
        <div className="flex items-start gap-3">
          <div className="mt-0.5 rounded-lg bg-amber-100 p-2 text-amber-800">
            <AlertTriangle className="h-5 w-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-semibold text-amber-950">
                Confirm configuration changes (v{pending.target_version})
              </p>
              <span className="rounded-md bg-amber-200/80 px-2 py-0.5 font-mono text-xs font-bold text-amber-950">
                {formatUptime(secondsLeft)} remaining
              </span>
            </div>
            <p className="mt-0.5 text-xs text-amber-900">
              If not confirmed before the timer expires, the router will automatically roll back.
              {pending.risky.length > 0 && (
                <> Affected: {pending.risky.map(riskLabel).join(", ")}.</>
              )}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            disabled={busy !== null}
            onClick={handleRollback}
            className="inline-flex items-center gap-1.5 rounded-lg border border-amber-300 bg-white px-3.5 py-2 text-xs font-semibold text-amber-950 shadow-2xs transition hover:bg-amber-100 disabled:opacity-50"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {busy === "rollback" ? "Rolling back..." : "Rollback Now"}
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={handleConfirm}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-emerald-700 disabled:opacity-50"
          >
            <Check className="h-3.5 w-3.5" />
            {busy === "confirm" ? "Confirming..." : "Confirm & Keep"}
          </button>
        </div>
      </div>
    </div>
  );
}
