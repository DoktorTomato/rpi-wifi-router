import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api } from "../api/client";
import type { AuthMeResponse } from "../api/types";

interface AuthContextValue {
  loading: boolean;
  authenticated: boolean;
  username: string | null;
  passwordIsDefault: boolean;
  refreshAuth: () => Promise<AuthMeResponse | null>;
  login: (password: string) => Promise<void>;
  logout: () => Promise<void>;
  markPasswordChanged: () => void;
  clearAuthenticated: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [loading, setLoading] = useState(true);
  const [authenticated, setAuthenticated] = useState(false);
  const [username, setUsername] = useState<string | null>(null);
  const [passwordIsDefault, setPasswordIsDefault] = useState(false);

  const refreshAuth = useCallback(async () => {
    try {
      const me = await api.authMe();
      setAuthenticated(me.authenticated);
      setUsername(me.username);
      setPasswordIsDefault(me.password_is_default);
      return me;
    } catch {
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  const login = useCallback(async (password: string) => {
    const me = await api.login(password);
    setAuthenticated(me.authenticated);
    setUsername(me.username);
    setPasswordIsDefault(me.password_is_default);
  }, []);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } finally {
      setAuthenticated(false);
      setUsername(null);
    }
  }, []);

  const markPasswordChanged = useCallback(() => {
    setPasswordIsDefault(false);
  }, []);

  const clearAuthenticated = useCallback(() => {
    setAuthenticated(false);
    setUsername(null);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        loading,
        authenticated,
        username,
        passwordIsDefault,
        refreshAuth,
        login,
        logout,
        markPasswordChanged,
        clearAuthenticated,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
