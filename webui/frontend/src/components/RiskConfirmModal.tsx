import { useState } from "react";
import { AlertTriangle, ShieldAlert, X } from "lucide-react";
import { riskLabel } from "../utils/format";

export interface RiskConfirmModalProps {
  open: boolean;
  title?: string;
  risky: string[];
  waitsForDfs: boolean;
  confirmTimeout: number;
  reconnectPreview?: string[];
  applying: boolean;
  onCancel: () => void;
  onConfirmApply: (reason?: string) => void;
}

export function RiskConfirmModal({
  open,
  title = "Apply risky network changes?",
  risky,
  waitsForDfs,
  confirmTimeout,
  reconnectPreview,
  applying,
  onCancel,
  onConfirmApply,
}: RiskConfirmModalProps) {
  const [reason, setReason] = useState("");

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs">
      <div className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white shadow-2xl">
        <div className="flex items-start justify-between gap-3 border-b border-slate-100 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="rounded-lg bg-amber-100 p-2 text-amber-700">
              <ShieldAlert className="h-5 w-5" />
            </div>
            <div>
              <h3 className="text-base font-semibold text-slate-900">{title}</h3>
              <p className="text-xs text-slate-500">Commit-confirm rollback protection will activate</p>
            </div>
          </div>
          <button
            type="button"
            disabled={applying}
            onClick={onCancel}
            className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-40"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="space-y-4 px-5 py-4 text-sm text-slate-700">
          <p>
            This change affects the management path and may briefly disconnect your browser. You will have{" "}
            <strong className="font-semibold text-slate-900">{confirmTimeout} seconds</strong> after applying
            to click <strong>Confirm &amp; Keep</strong> — otherwise the router will automatically roll back.
          </p>

          <div className="rounded-xl border border-amber-200 bg-amber-50 p-3.5">
            <p className="text-xs font-semibold uppercase tracking-wide text-amber-900">
              Affected risk categories
            </p>
            <ul className="mt-1.5 list-disc space-y-1 pl-5 text-xs text-amber-950">
              {risky.map((r) => (
                <li key={r}>{riskLabel(r)}</li>
              ))}
            </ul>
          </div>

          {waitsForDfs && (
            <div className="flex items-start gap-2.5 rounded-xl border border-indigo-200 bg-indigo-50 p-3.5 text-xs text-indigo-950">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-indigo-700" />
              <p>
                <strong>DFS Channel Selected:</strong> Radar clearance (CAC) can take up to 60 seconds before
                Wi-Fi broadcasts. The confirm countdown starts only after the AP is operational.
              </p>
            </div>
          )}

          {reconnectPreview && reconnectPreview.length > 0 && (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-700">
              <p className="font-semibold text-slate-900">After applying, reconnect using:</p>
              <ul className="mt-1.5 list-disc space-y-1 pl-5">
                {reconnectPreview.map((step, i) => (
                  <li key={i}>{step}</li>
                ))}
              </ul>
            </div>
          )}

          <div>
            <label className="block text-xs font-medium text-slate-600" htmlFor="apply-reason">
              Audit note (optional)
            </label>
            <input
              id="apply-reason"
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="e.g. Updated Wi-Fi channel and SSID"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-100"
            />
          </div>
        </div>

        <div className="flex items-center justify-end gap-2.5 border-t border-slate-100 px-5 py-3.5">
          <button
            type="button"
            disabled={applying}
            onClick={onCancel}
            className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={applying}
            onClick={() => onConfirmApply(reason.trim() || undefined)}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-xs hover:bg-indigo-700 disabled:opacity-50"
          >
            {applying ? "Applying..." : "Apply Changes"}
          </button>
        </div>
      </div>
    </div>
  );
}
