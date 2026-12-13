import { useCallback, useState } from "react";
import { ApiClientError, api } from "../api/client";
import type { ApplyResponse, ValidateResponse, ValidationProblem } from "../api/types";
import { useStatus } from "../context/StatusContext";
import { useToast } from "../context/ToastContext";

export interface SubmitPatchOptions {
  replace?: boolean;
  completeSetup?: boolean;
  reason?: string;
  confirmTimeout?: number;
  reconnectTitle?: string;
  reconnectPreview?: string[];
  newUrl?: string;
  onSuccess?: (res: ApplyResponse) => void | Promise<void>;
}

interface PendingSubmission {
  patch: Record<string, unknown>;
  opts: SubmitPatchOptions;
  validation: ValidateResponse;
}

export function useApplyWorkflow() {
  const { refreshStatus, startReconnectWatch } = useStatus();
  const { pushToast } = useToast();

  const [problems, setProblems] = useState<ValidationProblem[]>([]);
  const [validating, setValidating] = useState(false);
  const [applying, setApplying] = useState(false);
  const [pendingRisk, setPendingRisk] = useState<PendingSubmission | null>(null);

  const executeApply = useCallback(
    async (submission: PendingSubmission, overrideReason?: string) => {
      const { patch, opts, validation } = submission;
      setApplying(true);
      setProblems([]);
      try {
        const res = await api.applyConfig(patch, {
          replace: opts.replace,
          completeSetup: opts.completeSetup,
          reason: overrideReason ?? opts.reason,
        });
        setPendingRisk(null);
        await refreshStatus();
        if (res.status === "no_changes") {
          pushToast("info", "No changes detected", "Configuration is already up to date.");
        } else if (res.status === "pending_confirm") {
          pushToast(
            "info",
            "Confirmation required",
            `Click "Confirm & Keep" within ${res.remaining_seconds ?? opts.confirmTimeout ?? 180}s to keep snapshot v${res.version}.`,
          );
        } else {
          const detail = validation.changed
            ? `Snapshot v${res.version} applied.`
            : `Saved inactive profile (snapshot v${res.version}); active services unchanged.`;
          pushToast("success", "Configuration saved", detail);
        }
        await opts.onSuccess?.(res);
      } catch (err) {
        if (err instanceof ApiClientError) {
          if (err.isNetworkError && validation.risky.length > 0) {
            setPendingRisk(null);
            startReconnectWatch({
              title: opts.reconnectTitle || "Applying network changes",
              steps:
                opts.reconnectPreview && opts.reconnectPreview.length > 0
                  ? opts.reconnectPreview
                  : [
                      "Your connection dropped while network interfaces reconfigured.",
                      "Reconnect to the router Wi-Fi or new IP address.",
                      "Once connected, click Confirm & Keep in the amber banner to make changes permanent.",
                    ],
              newUrl: opts.newUrl,
            });
            return;
          }
          if (err.problems.length > 0) {
            setProblems(err.problems);
          }
          pushToast("error", "Apply failed", err.message);
        } else {
          pushToast("error", "Apply failed", "Unexpected error while applying configuration");
        }
      } finally {
        setApplying(false);
      }
    },
    [pushToast, refreshStatus, startReconnectWatch],
  );

  const submitPatch = useCallback(
    async (patch: Record<string, unknown>, opts: SubmitPatchOptions = {}) => {
      setValidating(true);
      setProblems([]);
      try {
        const val = await api.validateConfig(patch, opts.replace ?? false);
        if (!val.valid) {
          setProblems(val.problems);
          pushToast("error", "Validation failed", "Please fix the highlighted configuration errors.");
          return false;
        }
        const submission: PendingSubmission = { patch, opts, validation: val };
        if (val.risky.length > 0) {
          setPendingRisk(submission);
          return true;
        }
        await executeApply(submission);
        return true;
      } catch (err) {
        const msg = err instanceof ApiClientError ? err.message : "Validation request failed";
        pushToast("error", "Validation error", msg);
        return false;
      } finally {
        setValidating(false);
      }
    },
    [executeApply, pushToast],
  );

  const confirmRiskApply = useCallback(
    async (reason?: string) => {
      if (!pendingRisk) return;
      await executeApply(pendingRisk, reason);
    },
    [executeApply, pendingRisk],
  );

  const cancelRiskApply = useCallback(() => {
    if (!applying) setPendingRisk(null);
  }, [applying]);

  return {
    problems,
    setProblems,
    validating,
    applying,
    pendingRisk,
    submitPatch,
    confirmRiskApply,
    cancelRiskApply,
  };
}
