import React, { useState } from "react";
import { NavLink, useNavigate } from "react-router-dom";
import {
  Activity,
  AlertTriangle,
  History,
  LogOut,
  Menu,
  Network,
  Router,
  Settings,
  Sparkles,
  Wifi,
  X,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useStatus } from "../context/StatusContext";
import { formatUptime } from "../utils/format";
import { PendingConfirmBanner } from "./PendingConfirmBanner";
import { ReconnectModal } from "./ReconnectModal";
import { StatusPill } from "./ui";

const NAV_ITEMS = [
  { to: "/", label: "Dashboard", icon: Activity, end: true },
  { to: "/network", label: "Network & Mode", icon: Network },
  { to: "/wifi", label: "Wi-Fi", icon: Wifi },
  { to: "/history", label: "History & Audit", icon: History },
  { to: "/system", label: "System", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const { logout } = useAuth();
  const { status, statusError } = useStatus();
  const navigate = useNavigate();
  const [mobileOpen, setMobileOpen] = useState(false);

  const handleLogout = async () => {
    await logout();
    navigate("/login");
  };

  const navContent = (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2.5 border-b border-slate-200 px-5 py-4">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-xs">
          <Router className="h-5 w-5" />
        </div>
        <div>
          <p className="text-sm font-bold text-slate-900">RPi Router</p>
          <p className="text-xs text-slate-500">Network Console</p>
        </div>
      </div>

      <nav className="flex-1 space-y-1 px-3 py-4">
        {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
          <NavLink
            key={to}
            to={to}
            end={end}
            onClick={() => setMobileOpen(false)}
            className={({ isActive }) =>
              `flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition ${
                isActive
                  ? "bg-indigo-50 text-indigo-700"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              }`
            }
          >
            <Icon className="h-4 w-4 shrink-0" />
            <span>{label}</span>
          </NavLink>
        ))}

        <div className="pt-3">
          <NavLink
            to="/setup"
            onClick={() => setMobileOpen(false)}
            className={({ isActive }) =>
              `flex items-center justify-between rounded-lg px-3 py-2.5 text-sm font-medium transition ${
                isActive
                  ? "bg-indigo-50 text-indigo-700"
                  : status?.needs_setup
                    ? "bg-amber-50 text-amber-900 hover:bg-amber-100"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              }`
            }
          >
            <span className="flex items-center gap-3">
              <Sparkles className="h-4 w-4 shrink-0" />
              Quick Setup
            </span>
            {status?.needs_setup && (
              <span className="rounded-full bg-amber-200 px-2 py-0.5 text-[10px] font-bold uppercase text-amber-900">
                Action
              </span>
            )}
          </NavLink>
        </div>
      </nav>

      <div className="border-t border-slate-200 p-3">
        <button
          type="button"
          onClick={handleLogout}
          className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900"
        >
          <LogOut className="h-4 w-4" />
          Sign out
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-slate-50">
      {/* Desktop sidebar */}
      <aside className="hidden w-64 shrink-0 border-r border-slate-200 bg-white lg:block">
        <div className="sticky top-0 h-screen">{navContent}</div>
      </aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="fixed inset-0 bg-slate-900/40" onClick={() => setMobileOpen(false)} />
          <aside className="relative z-10 w-64 max-w-[80vw] bg-white shadow-xl">
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="absolute right-3 top-3.5 rounded-md p-1.5 text-slate-500 hover:bg-slate-100"
              aria-label="Close menu"
            >
              <X className="h-5 w-5" />
            </button>
            {navContent}
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top bar */}
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
              aria-label="Open menu"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="flex flex-wrap items-center gap-2">
              {status ? (
                <>
                  <StatusPill tone="blue">
                    Mode: <span className="capitalize">{status.mode}</span>
                  </StatusPill>
                  <StatusPill tone="slate">Config v{status.config_version}</StatusPill>
                  <span className="hidden text-xs text-slate-500 sm:inline">
                    Uptime {formatUptime(status.uptime_seconds)}
                  </span>
                </>
              ) : (
                <span className="text-xs text-slate-500">Connecting to router...</span>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            {statusError && (
              <StatusPill tone="red">Manager offline</StatusPill>
            )}
            {status && !statusError && (
              <StatusPill tone={status.apply_state === "idle" ? "green" : "amber"}>
                {status.apply_state.replace("_", " ")}
              </StatusPill>
            )}
          </div>
        </header>

        {/* Commit-confirm global banner */}
        {status?.pending_confirm && <PendingConfirmBanner pending={status.pending_confirm} />}

        {/* Default passphrase security warning */}
        {status?.using_default_passphrase && !status.pending_confirm && (
          <div className="border-b border-amber-200 bg-amber-50 px-4 py-2.5 sm:px-6">
            <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2 text-xs text-amber-950">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0 text-amber-700" />
                <span>
                  This router is still using the factory default Wi-Fi passphrase. Complete Quick Setup or change the passphrase to secure your network.
                </span>
              </div>
              <NavLink
                to="/setup"
                className="font-semibold text-amber-900 underline underline-offset-2 hover:text-amber-700"
              >
                Open Quick Setup
              </NavLink>
            </div>
          </div>
        )}

        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6">{children}</main>
      </div>

      <ReconnectModal />
    </div>
  );
}
