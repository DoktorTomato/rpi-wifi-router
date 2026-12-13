import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { ApiClientError, api } from "../api/client";
import type { CapabilitiesResponse, RouterStatus } from "../api/types";
import { useAuth } from "./AuthContext";

export interface ReconnectHint {
  title: string;
  steps: string[];
  newUrl?: string;
}

interface StatusContextValue {
  status: RouterStatus | null;
  capabilities: CapabilitiesResponse | null;
  statusError: string | null;
  lastUpdated: Date | null;
  refreshStatus: () => Promise<RouterStatus | null>;
  refreshCapabilities: (country?: string) => Promise<CapabilitiesResponse | null>;
  reconnectHint: ReconnectHint | null;
  startReconnectWatch: (hint: ReconnectHint) => void;
  clearReconnectWatch: () => void;
}

const StatusContext = createContext<StatusContextValue | null>(null);

export function StatusProvider({ children }: { children: React.ReactNode }) {
  const { authenticated, clearAuthenticated } = useAuth();
  const [status, setStatus] = useState<RouterStatus | null>(null);
  const [capabilities, setCapabilities] = useState<CapabilitiesResponse | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [reconnectHint, setReconnectHint] = useState<ReconnectHint | null>(null);
  const inflight = useRef(false);

  const refreshStatus = useCallback(async () => {
    if (!authenticated || inflight.current) return null;
    inflight.current = true;
    try {
      const next = await api.getStatus();
      setStatus(next);
      setStatusError(null);
      setLastUpdated(new Date());
      setReconnectHint(null);
      return next;
    } catch (err) {
      if (err instanceof ApiClientError && err.status === 401) {
        clearAuthenticated();
        setStatus(null);
        return null;
      }
      setStatusError(err instanceof Error ? err.message : "Unable to reach router");
      return null;
    } finally {
      inflight.current = false;
    }
  }, [authenticated, clearAuthenticated]);

  const refreshCapabilities = useCallback(
    async (country?: string) => {
      if (!authenticated) return null;
      try {
        const caps = await api.getCapabilities(country);
        setCapabilities(caps);
        return caps;
      } catch {
        return null;
      }
    },
    [authenticated],
  );

  useEffect(() => {
    if (!authenticated) {
      setStatus(null);
      setCapabilities(null);
      setStatusError(null);
      return;
    }
    void refreshStatus();
    void refreshCapabilities();

    const intervalMs = reconnectHint ? 1500 : 3000;
    const timer = window.setInterval(() => {
      if (!document.hidden || reconnectHint) {
        void refreshStatus();
      }
    }, intervalMs);

    const onVisibility = () => {
      if (!document.hidden) {
        void refreshStatus();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [authenticated, reconnectHint, refreshStatus, refreshCapabilities]);

  const startReconnectWatch = useCallback((hint: ReconnectHint) => {
    setReconnectHint(hint);
  }, []);

  const clearReconnectWatch = useCallback(() => {
    setReconnectHint(null);
  }, []);

  return (
    <StatusContext.Provider
      value={{
        status,
        capabilities,
        statusError,
        lastUpdated,
        refreshStatus,
        refreshCapabilities,
        reconnectHint,
        startReconnectWatch,
        clearReconnectWatch,
      }}
    >
      {children}
    </StatusContext.Provider>
  );
}

export function useStatus(): StatusContextValue {
  const ctx = useContext(StatusContext);
  if (!ctx) throw new Error("useStatus must be used within StatusProvider");
  return ctx;
}
