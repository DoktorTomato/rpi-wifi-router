import type {
  ApiErrorPayload,
  ApplyResponse,
  AuditEntry,
  AuthMeResponse,
  CapabilitiesResponse,
  ConfigGetResponse,
  RouterStatus,
  SnapshotDetail,
  SnapshotSummary,
  ValidateResponse,
  ValidationProblem,
  WifiScanNetwork,
} from "./types";

export class ApiClientError extends Error {
  status: number;
  errorType: string;
  problems: ValidationProblem[];
  stage?: string;
  rolledBack?: boolean;
  retryAfter?: number;
  isNetworkError: boolean;

  constructor(
    message: string,
    opts: {
      status?: number;
      errorType?: string;
      problems?: ValidationProblem[];
      stage?: string;
      rolledBack?: boolean;
      retryAfter?: number;
      isNetworkError?: boolean;
    } = {},
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = opts.status ?? 0;
    this.errorType = opts.errorType ?? "UNKNOWN_ERROR";
    this.problems = opts.problems ?? [];
    this.stage = opts.stage;
    this.rolledBack = opts.rolledBack;
    this.retryAfter = opts.retryAfter;
    this.isNetworkError = opts.isNetworkError ?? false;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.method && init.method !== "GET") {
    headers.set("X-Requested-With", "XMLHttpRequest");
    if (init.body !== undefined && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
  }

  let response: Response;
  try {
    response = await fetch(path, {
      credentials: "same-origin",
      ...init,
      headers,
    });
  } catch (err) {
    throw new ApiClientError(
      err instanceof Error ? err.message : "Network connection lost",
      { status: 0, errorType: "NETWORK_ERROR", isNetworkError: true },
    );
  }

  const text = await response.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    const payload = (parsed && typeof parsed === "object" ? parsed : {}) as Partial<ApiErrorPayload>;
    throw new ApiClientError(
      payload.message || `Request failed (${response.status})`,
      {
        status: response.status,
        errorType: payload.error_type || "HTTP_ERROR",
        problems: payload.problems || [],
        stage: payload.stage,
        rolledBack: payload.rolled_back,
        retryAfter: payload.retry_after,
      },
    );
  }

  return parsed as T;
}

export const api = {
  // Auth
  authMe: () => request<AuthMeResponse>("/api/auth/me"),
  login: (password: string) =>
    request<AuthMeResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),
  logout: () =>
    request<{ ok: boolean }>("/api/auth/logout", {
      method: "POST",
    }),
  changePassword: (currentPassword: string, newPassword: string) =>
    request<{ ok: boolean; password_is_default: boolean }>("/api/auth/password", {
      method: "POST",
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
      }),
    }),

  // Status & capabilities
  getStatus: () => request<RouterStatus>("/api/status"),
  getCapabilities: (country?: string) => {
    const query = country ? `?country=${encodeURIComponent(country)}` : "";
    return request<CapabilitiesResponse>(`/api/capabilities${query}`);
  },

  // Config
  getConfig: () => request<ConfigGetResponse>("/api/config"),
  validateConfig: (patch: Record<string, unknown>, replace = false) =>
    request<ValidateResponse>("/api/config/validate", {
      method: "POST",
      body: JSON.stringify({ patch, replace }),
    }),
  applyConfig: (
    patch: Record<string, unknown>,
    opts: { replace?: boolean; completeSetup?: boolean; reason?: string } = {},
  ) =>
    request<ApplyResponse>("/api/config/apply", {
      method: "POST",
      body: JSON.stringify({
        patch,
        replace: opts.replace ?? false,
        complete_setup: opts.completeSetup ?? false,
        reason: opts.reason,
      }),
    }),
  confirmConfig: (token: string) =>
    request<{ status: string; version: number }>("/api/config/confirm", {
      method: "POST",
      body: JSON.stringify({ token }),
    }),
  rollbackConfig: (reason?: string) =>
    request<{ status: string; version: number }>("/api/config/rollback", {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  resetConfig: (reason?: string) =>
    request<{ status: string; version: number; auth_reset: boolean }>("/api/config/reset", {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  // Wi-Fi scan (station uplink picker)
  scanWifi: () =>
    request<{ networks: WifiScanNetwork[] }>("/api/wifi/scan", {
      method: "POST",
    }),

  // History & Audit
  listHistory: (limit = 20) =>
    request<{ snapshots: SnapshotSummary[] }>(`/api/history?limit=${limit}`),
  getHistory: (id: number) => request<SnapshotDetail>(`/api/history/${id}`),
  rollbackHistory: (id: number, reason?: string) =>
    request<ApplyResponse>(`/api/history/${id}/rollback`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  listAudit: (limit = 100) =>
    request<{ entries: AuditEntry[] }>(`/api/audit?limit=${limit}`),
};
