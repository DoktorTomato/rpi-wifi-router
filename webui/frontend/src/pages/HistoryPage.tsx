import { useEffect, useState } from "react";
import { Eye, FileText, History as HistoryIcon, RefreshCw, RotateCcw, X } from "lucide-react";
import { ApiClientError, api } from "../api/client";
import type { AuditEntry, SnapshotDetail, SnapshotSummary } from "../api/types";
import { Mascot } from "../components/Mascot";
import { SectionCard, StatusPill } from "../components/ui";
import { useStatus } from "../context/StatusContext";
import { useToast } from "../context/ToastContext";
import { formatTimestamp } from "../utils/format";

export function HistoryPage() {
  const { status, refreshStatus, startReconnectWatch } = useStatus();
  const { pushToast } = useToast();

  const [tab, setTab] = useState<"snapshots" | "audit">("snapshots");
  const [snapshots, setSnapshots] = useState<SnapshotSummary[]>([]);
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);
  const [loading, setLoading] = useState(true);

  const [inspected, setInspected] = useState<SnapshotDetail | null>(null);
  const [inspectLoading, setInspectLoading] = useState(false);

  const [confirmRestore, setConfirmRestore] = useState<SnapshotSummary | null>(null);
  const [restoring, setRestoring] = useState(false);

  const loadData = async () => {
    setLoading(true);
    try {
      const [h, a] = await Promise.all([api.listHistory(25), api.listAudit(100)]);
      setSnapshots(h.snapshots);
      setAuditEntries(a.entries);
    } catch (err) {
      pushToast(
        "error",
        "Failed to load history",
        err instanceof ApiClientError ? err.message : "Could not reach manager",
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadData();
  }, [status?.config_version]);

  const handleInspect = async (id: number) => {
    setInspectLoading(true);
    try {
      const detail = await api.getHistory(id);
      setInspected(detail);
    } catch (err) {
      pushToast(
        "error",
        "Failed to load snapshot",
        err instanceof ApiClientError ? err.message : "Snapshot unavailable",
      );
    } finally {
      setInspectLoading(false);
    }
  };

  const handleRestore = async (snap: SnapshotSummary) => {
    setRestoring(true);
    try {
      const res = await api.rollbackHistory(snap.id, `Restored snapshot v${snap.id} from Web UI`);
      setConfirmRestore(null);
      await refreshStatus();
      await loadData();
      if (res.status === "pending_confirm") {
        pushToast(
          "info",
          "Snapshot restored — confirm to keep",
          `Click Confirm & Keep within ${res.remaining_seconds ?? 60}s to keep snapshot v${snap.id}.`,
        );
      } else if (res.status === "no_changes") {
        pushToast("info", "No differences", "Current configuration already matches this snapshot.");
      } else {
        pushToast("success", "Snapshot restored", `Active configuration is now v${res.version}.`);
      }
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        setConfirmRestore(null);
        startReconnectWatch({
          title: `Restoring Snapshot v${snap.id}`,
          steps: [
            "Network interfaces are reconfiguring to match the historical snapshot.",
            "Reconnect to the previous Wi-Fi or management address.",
            "Click Confirm & Keep in the amber banner if prompted.",
          ],
        });
        return;
      }
      pushToast(
        "error",
        "Restore failed",
        err instanceof ApiClientError ? err.message : "Unexpected error",
      );
    } finally {
      setRestoring(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-4">
          <Mascot name="cat_suit" size={80} />
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-slate-900">History &amp; Audit</h1>
            <p className="mt-0.5 text-sm text-slate-500">
              Inspect saved configuration snapshots, roll back to a previous version, or review audit events.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-2xs">
            <button
              type="button"
              onClick={() => setTab("snapshots")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                tab === "snapshots" ? "bg-indigo-600 text-white" : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              <HistoryIcon className="h-3.5 w-3.5" /> Snapshots ({snapshots.length})
            </button>
            <button
              type="button"
              onClick={() => setTab("audit")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                tab === "audit" ? "bg-indigo-600 text-white" : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              <FileText className="h-3.5 w-3.5" /> Audit Log ({auditEntries.length})
            </button>
          </div>
          <button
            type="button"
            onClick={() => void loadData()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
        </div>
      </div>

      {tab === "snapshots" ? (
        <SectionCard
          title="Configuration Snapshots"
          description="Last 10 snapshots are retained automatically; Current and Last Known Good are never pruned."
        >
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead>
                <tr className="text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                  <th className="pb-2.5 pr-4">Version</th>
                  <th className="pb-2.5 pr-4">Timestamp</th>
                  <th className="pb-2.5 pr-4">Mode</th>
                  <th className="pb-2.5 pr-4">Actor &amp; Note</th>
                  <th className="pb-2.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {loading ? (
                  <tr>
                    <td colSpan={5} className="py-8 text-center text-slate-500">
                      Loading snapshots...
                    </td>
                  </tr>
                ) : snapshots.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-8 text-center text-slate-500">
                      <div className="flex flex-col items-center gap-2">
                        <Mascot name="chicken" size={88} />
                        <span>No snapshots found.</span>
                      </div>
                    </td>
                  </tr>
                ) : (
                  snapshots.map((snap) => (
                    <tr key={snap.id} className="hover:bg-slate-50/70">
                      <td className="py-3 pr-4">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono font-semibold text-slate-900">v{snap.id}</span>
                          {snap.is_current && <StatusPill tone="green">Current</StatusPill>}
                          {snap.is_lkg && <StatusPill tone="blue">LKG</StatusPill>}
                        </div>
                      </td>
                      <td className="py-3 pr-4 text-xs text-slate-600">{formatTimestamp(snap.created_at)}</td>
                      <td className="py-3 pr-4">
                        <StatusPill tone="slate">
                          <span className="capitalize">{snap.active_mode}</span>
                        </StatusPill>
                      </td>
                      <td className="py-3 pr-4 text-xs text-slate-600">
                        <p className="font-medium text-slate-800">{snap.reason || "—"}</p>
                        {snap.actor && <p className="font-mono text-[11px] text-slate-400">{snap.actor}</p>}
                      </td>
                      <td className="py-3 text-right">
                        <div className="inline-flex items-center gap-2">
                          <button
                            type="button"
                            disabled={inspectLoading}
                            onClick={() => void handleInspect(snap.id)}
                            className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                          >
                            <Eye className="h-3.5 w-3.5" /> Inspect
                          </button>
                          {!snap.is_current && (
                            <button
                              type="button"
                              disabled={Boolean(status?.pending_confirm)}
                              onClick={() => setConfirmRestore(snap)}
                              className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
                            >
                              <RotateCcw className="h-3.5 w-3.5" /> Restore
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </SectionCard>
      ) : (
        <SectionCard
          title="Audit Log"
          description="Chronological record of configuration applies, confirmations, rollbacks, and recoveries."
        >
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead>
                <tr className="text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                  <th className="pb-2.5 pr-4">Time</th>
                  <th className="pb-2.5 pr-4">Action</th>
                  <th className="pb-2.5 pr-4">Result</th>
                  <th className="pb-2.5 pr-4">Actor</th>
                  <th className="pb-2.5">Reason / Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {auditEntries.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-8 text-center text-slate-500">
                      <div className="flex flex-col items-center gap-2">
                        <Mascot name="chicken" size={88} />
                        <span>No audit entries recorded yet.</span>
                      </div>
                    </td>
                  </tr>
                ) : (
                  auditEntries.map((entry) => {
                    const tone =
                      entry.result === "committed" || entry.result === "ok"
                        ? "green"
                        : entry.result === "pending_confirm" || entry.result === "rolled_back"
                          ? "amber"
                          : entry.result === "failed"
                            ? "red"
                            : "slate";
                    return (
                      <tr key={entry.id} className="hover:bg-slate-50/70">
                        <td className="whitespace-nowrap py-2.5 pr-4 text-xs text-slate-500">
                          {formatTimestamp(entry.timestamp)}
                        </td>
                        <td className="py-2.5 pr-4 font-mono text-xs font-semibold text-slate-900">
                          {entry.action}
                        </td>
                        <td className="py-2.5 pr-4">
                          <StatusPill tone={tone}>{entry.result}</StatusPill>
                        </td>
                        <td className="py-2.5 pr-4 font-mono text-xs text-slate-600">{entry.actor || "system"}</td>
                        <td className="py-2.5 text-xs text-slate-600">
                          <span>{entry.reason || "—"}</span>
                          {entry.details && Object.keys(entry.details).length > 0 && (
                            <code className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-500">
                              {JSON.stringify(entry.details)}
                            </code>
                          )}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </SectionCard>
      )}

      {/* Inspect Snapshot Modal */}
      {inspected && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs">
          <div className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-2xl border border-slate-200 bg-white shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
              <div className="flex items-center gap-3.5">
                <Mascot name="pug_glasses" size={68} />
                <div>
                  <h3 className="text-base font-semibold text-slate-900">
                    Snapshot v{inspected.id} ({inspected.active_mode})
                  </h3>
                  <p className="text-xs text-slate-500">
                    {formatTimestamp(inspected.created_at)} · Secrets masked (psk_set)
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setInspected(null)}
                className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="overflow-auto p-5">
              <pre className="rounded-xl bg-slate-900 p-4 font-mono text-xs leading-relaxed text-slate-100">
                {JSON.stringify(inspected.config, null, 2)}
              </pre>
            </div>
          </div>
        </div>
      )}

      {/* Confirm Snapshot Restore Modal */}
      {confirmRestore && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs">
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl">
            <div className="flex items-center gap-3.5">
              <Mascot name="cat_suit" size={72} />
              <h3 className="text-base font-semibold text-slate-900">Restore Snapshot v{confirmRestore.id}?</h3>
            </div>
            <p className="mt-2 text-sm text-slate-600">
              This will restore all profiles (including their stored Wi-Fi passphrases) and switch mode to{" "}
              <strong className="capitalize">{confirmRestore.active_mode}</strong>. If the rollback modifies the
              management path, commit-confirm protection will activate.
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                disabled={restoring}
                onClick={() => setConfirmRestore(null)}
                className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={restoring}
                onClick={() => void handleRestore(confirmRestore)}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {restoring ? "Restoring..." : "Restore Snapshot"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
