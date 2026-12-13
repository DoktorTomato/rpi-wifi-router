import React, { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { StatusProvider, useStatus } from "./context/StatusContext";
import { ToastProvider } from "./context/ToastContext";
import { DashboardPage } from "./pages/DashboardPage";
import { HistoryPage } from "./pages/HistoryPage";
import { LoginPage } from "./pages/LoginPage";
import { NetworkPage } from "./pages/NetworkPage";
import { SetupWizardPage } from "./pages/SetupWizardPage";
import { SystemPage } from "./pages/SystemPage";
import { WifiPage } from "./pages/WifiPage";

function ProtectedLayout({ children }: { children: React.ReactNode }) {
  const { loading, authenticated } = useAuth();
  const { status } = useStatus();
  const location = useLocation();
  const navigate = useNavigate();

  // Gently redirect to Quick Setup once per session when needs_setup is true
  useEffect(() => {
    if (!authenticated || !status) return;
    if (status.needs_setup && location.pathname === "/" && !sessionStorage.getItem("setup_redirected")) {
      sessionStorage.setItem("setup_redirected", "1");
      navigate("/setup", { replace: true });
    }
  }, [authenticated, status, location.pathname, navigate]);

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 text-sm text-slate-500">
        Loading router console...
      </div>
    );
  }

  if (!authenticated) {
    return <Navigate to="/login" replace />;
  }

  return <AppShell>{children}</AppShell>;
}

export function App() {
  return (
    <BrowserRouter>
      <ToastProvider>
        <AuthProvider>
          <StatusProvider>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route
                path="/"
                element={
                  <ProtectedLayout>
                    <DashboardPage />
                  </ProtectedLayout>
                }
              />
              <Route
                path="/network"
                element={
                  <ProtectedLayout>
                    <NetworkPage />
                  </ProtectedLayout>
                }
              />
              <Route
                path="/wifi"
                element={
                  <ProtectedLayout>
                    <WifiPage />
                  </ProtectedLayout>
                }
              />
              <Route
                path="/history"
                element={
                  <ProtectedLayout>
                    <HistoryPage />
                  </ProtectedLayout>
                }
              />
              <Route
                path="/system"
                element={
                  <ProtectedLayout>
                    <SystemPage />
                  </ProtectedLayout>
                }
              />
              <Route
                path="/setup"
                element={
                  <ProtectedLayout>
                    <SetupWizardPage />
                  </ProtectedLayout>
                }
              />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </StatusProvider>
        </AuthProvider>
      </ToastProvider>
    </BrowserRouter>
  );
}

export default App;
