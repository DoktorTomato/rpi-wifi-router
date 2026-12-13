import { ExternalLink, Loader2, Wifi } from "lucide-react";
import { useStatus } from "../context/StatusContext";

export function ReconnectModal() {
  const { reconnectHint, clearReconnectWatch, refreshStatus } = useStatus();
  if (!reconnectHint) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4 backdrop-blur-xs">
      <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl">
        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600">
            <Loader2 className="h-6 w-6 animate-spin" />
          </div>
          <div>
            <h3 className="text-base font-semibold text-slate-900">{reconnectHint.title}</h3>
            <p className="text-xs text-slate-500">Waiting for router connectivity to return...</p>
          </div>
        </div>

        <div className="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4">
          <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-slate-700">
            <Wifi className="h-4 w-4 text-indigo-600" />
            Reconnection steps
          </div>
          <ol className="mt-2 list-decimal space-y-1.5 pl-5 text-sm text-slate-700">
            {reconnectHint.steps.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
        </div>

        {reconnectHint.newUrl && (
          <a
            href={reconnectHint.newUrl}
            className="mt-4 flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700"
          >
            Open {reconnectHint.newUrl}
            <ExternalLink className="h-4 w-4" />
          </a>
        )}

        <div className="mt-4 flex items-center justify-between text-xs text-slate-500">
          <span>Auto-checking router status every 1.5s</span>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => void refreshStatus()}
              className="font-medium text-indigo-600 hover:text-indigo-800"
            >
              Retry now
            </button>
            <button
              type="button"
              onClick={clearReconnectWatch}
              className="font-medium text-slate-500 hover:text-slate-700"
            >
              Dismiss
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
