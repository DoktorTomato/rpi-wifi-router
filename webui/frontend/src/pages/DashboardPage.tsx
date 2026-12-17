import { Link } from "react-router-dom";
import {
  Activity,
  AlertTriangle,
  ArrowDownUp,
  Globe,
  Laptop,
  RefreshCw,
  Server,
  Wifi,
} from "lucide-react";
import { Mascot, type MascotName } from "../components/Mascot";
import { SectionCard, StatusPill } from "../components/ui";
import { useStatus } from "../context/StatusContext";
import {
  formatBytes,
  formatLeaseExpiry,
  formatUptime,
  signalQuality,
} from "../utils/format";

export function DashboardPage() {
  const { status, statusError, lastUpdated, refreshStatus } = useStatus();

  if (!status) {
    return (
      <div className="flex flex-col items-center rounded-xl border border-slate-200 bg-white p-8 text-center">
        <Mascot name={statusError ? "poodle_tired" : "chicken"} size={statusError ? 112 : 96} />
        <p className="mt-3 text-sm font-medium text-slate-700">
          {statusError ? `Could not load status: ${statusError}` : "Loading router telemetry..."}
        </p>
        <button
          type="button"
          onClick={() => void refreshStatus()}
          className="mt-4 inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Retry
        </button>
      </div>
    );
  }

  const serviceEntries = Object.entries(status.services);
  const hasFailedService = serviceEntries.some(
    ([, state]) =>
      state !== "active" &&
      state !== "inactive" &&
      state !== "dead" &&
      state !== "activating" &&
      state !== "reloading",
  );
  const moodMascot: MascotName =
    statusError || status.pending_confirm
      ? "poodle_tired"
      : !status.wan.has_ip || hasFailedService || (status.warnings?.length ?? 0) > 0
        ? "chicken_angry"
        : "chicken_thumbs_up";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-4">
          <Mascot name={moodMascot} size={84} />
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-slate-900">Dashboard</h1>
            <p className="mt-0.5 text-sm text-slate-500">
              Live telemetry from network interfaces, Wi-Fi stations, DHCP leases, and services.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-3">
          {lastUpdated && (
            <span className="text-xs text-slate-400">
              Updated {lastUpdated.toLocaleTimeString()}
            </span>
          )}
          <button
            type="button"
            onClick={() => void refreshStatus()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 shadow-2xs hover:bg-slate-50"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </button>
        </div>
      </div>

      {status.needs_setup && (
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-indigo-200 bg-indigo-50 p-4">
          <div className="flex items-center gap-4">
            <Mascot name="chicken_wizard" size={80} wide />
            <div>
              <h2 className="text-sm font-semibold text-indigo-950">Finish initial router setup</h2>
              <p className="mt-0.5 text-xs text-indigo-800">
                Use the Quick Setup Wizard to configure your mode, Wi-Fi SSID, and secure passphrase.
              </p>
            </div>
          </div>
          <Link
            to="/setup"
            className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white shadow-xs hover:bg-indigo-700"
          >
            Launch Setup Wizard
          </Link>
        </div>
      )}

      {status.warnings?.map((w) => (
        <div key={w} className="flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
          <span>{w}</span>
        </div>
      ))}

      {/* KPI Cards */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">WAN Uplink</span>
            <Globe className="h-4 w-4 text-indigo-600" />
          </div>
          <div className="mt-2 flex items-center gap-2">
            <span className="font-mono text-base font-bold text-slate-900">
              {status.wan.address || "No IP"}
            </span>
            <StatusPill tone={status.wan.has_ip && status.wan.has_default_route ? "green" : "amber"}>
              {status.wan.has_ip ? "Online" : "Down"}
            </StatusPill>
          </div>
          <p className="mt-1.5 text-xs text-slate-500">
            {status.wan.interface} · GW {status.wan.gateway || "—"}
          </p>
        </div>

        {status.mode === "station" ? (
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">Upstream Wi-Fi</span>
            <Wifi className="h-4 w-4 text-emerald-600" />
          </div>
          <div className="mt-2 flex items-center gap-2">
            <span className="truncate text-base font-bold text-slate-900">
              {status.uplink?.ssid || "—"}
            </span>
            <StatusPill tone={status.uplink?.connected ? "green" : "amber"}>
              {status.uplink?.connected ? "Connected" : "Not connected"}
            </StatusPill>
          </div>
          <p className="mt-1.5 text-xs text-slate-500">
            {status.uplink?.frequency_mhz ? `${status.uplink.frequency_mhz >= 5000 ? "5" : "2.4"} GHz` : "—"}
            {" · "}
            {status.uplink?.signal_dbm != null ? `${status.uplink.signal_dbm} dBm` : "no signal"}
          </p>
        </div>
        ) : (
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">Wi-Fi AP</span>
            <Wifi className="h-4 w-4 text-emerald-600" />
          </div>
          <div className="mt-2 flex items-center gap-2">
            <span className="truncate text-base font-bold text-slate-900">
              {status.wifi.ssid || "—"}
            </span>
            <StatusPill tone={status.wifi.state === "up" ? "green" : "red"}>
              {status.wifi.state}
            </StatusPill>
          </div>
          <p className="mt-1.5 text-xs text-slate-500">
            {status.wifi.band ? `${status.wifi.band} GHz` : "—"} · Ch {status.wifi.channel ?? "—"}
            {status.wifi.dfs ? " (DFS)" : ""}
          </p>
        </div>
        )}

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">Connected Clients</span>
            <Laptop className="h-4 w-4 text-blue-600" />
          </div>
          <p className="mt-2 text-2xl font-bold text-slate-900">{status.clients.length}</p>
          <p className="mt-1 text-xs text-slate-500">
            {status.mode === "station"
              ? `Ethernet · ${status.dhcp_leases.length} DHCP leases`
              : `${status.wifi.stations.length} Wi-Fi · ${status.dhcp_leases.length} DHCP leases`}
          </p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">System Health</span>
            <Activity className="h-4 w-4 text-slate-600" />
          </div>
          <p className="mt-2 text-base font-bold capitalize text-slate-900">
            {status.mode} Mode
          </p>
          <p className="mt-1.5 text-xs text-slate-500">
            Uptime {formatUptime(status.uptime_seconds)} · Config v{status.config_version}
          </p>
        </div>
      </div>

      {/* Interfaces Table */}
      <SectionCard
        title="Network Interfaces"
        description="Link state, IPv4 addresses, and byte counters."
        badge={
          <span className="inline-flex items-center gap-1 text-xs text-slate-400">
            <ArrowDownUp className="h-3.5 w-3.5" /> Live
          </span>
        }
      >
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead>
              <tr className="text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                <th className="pb-2.5 pr-4">Interface</th>
                <th className="pb-2.5 pr-4">State</th>
                <th className="pb-2.5 pr-4">IPv4</th>
                <th className="pb-2.5 pr-4">MAC</th>
                <th className="pb-2.5 pr-4">Speed</th>
                <th className="pb-2.5 text-right">RX / TX</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {status.interfaces.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-slate-500">
                    No network interfaces reported.
                  </td>
                </tr>
              ) : (
                status.interfaces.map((iface) => (
                  <tr key={iface.name} className="hover:bg-slate-50/70">
                    <td className="py-3 pr-4 font-mono font-semibold text-slate-900">{iface.name}</td>
                    <td className="py-3 pr-4">
                      <StatusPill
                        tone={iface.state === "up" ? "green" : iface.state === "down" ? "red" : "slate"}
                      >
                        {iface.state}
                      </StatusPill>
                    </td>
                    <td className="py-3 pr-4 font-mono text-xs text-slate-700">
                      {iface.ipv4.length > 0 ? iface.ipv4.join(", ") : "—"}
                    </td>
                    <td className="py-3 pr-4 font-mono text-xs text-slate-500">{iface.mac || "—"}</td>
                    <td className="py-3 pr-4 text-xs text-slate-600">
                      {iface.speed_mbps ? `${iface.speed_mbps} Mbps` : "—"}
                    </td>
                    <td className="py-3 text-right font-mono text-xs text-slate-700">
                      {formatBytes(iface.rx_bytes)} / {formatBytes(iface.tx_bytes)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </SectionCard>

      <div className="grid gap-6 lg:grid-cols-3">
        {/* Connected Clients */}
        <div className="lg:col-span-2">
          <SectionCard
            title="Connected Clients"
            description="Associated Wi-Fi stations merged with active DHCP leases by MAC address."
          >
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead>
                  <tr className="text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <th className="pb-2.5 pr-4">Device</th>
                    <th className="pb-2.5 pr-4">IP Address</th>
                    <th className="pb-2.5 pr-4">Wi-Fi Signal</th>
                    <th className="pb-2.5 text-right">Lease Expires</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {status.clients.length === 0 ? (
                    <tr>
                      <td colSpan={4} className="py-6 text-center text-slate-500">
                        <div className="flex flex-col items-center gap-2">
                          <Mascot name="chicken" size={88} />
                          <span>No clients connected right now.</span>
                        </div>
                      </td>
                    </tr>
                  ) : (
                    status.clients.map((client) => {
                      const sig = signalQuality(client.signal_dbm);
                      return (
                        <tr key={client.mac} className="hover:bg-slate-50/70">
                          <td className="py-3 pr-4">
                            <div className="flex items-center gap-2">
                              <p className="font-medium text-slate-900">{client.hostname || "Unknown device"}</p>
                              {client.segment === "iot" && <StatusPill tone="blue">IoT</StatusPill>}
                            </div>
                            <p className="font-mono text-xs text-slate-500">{client.mac}</p>
                          </td>
                          <td className="py-3 pr-4 font-mono text-xs text-slate-700">{client.ip || "—"}</td>
                          <td className="py-3 pr-4">
                            {client.connected_wifi ? (
                              <span className={`font-mono text-xs font-semibold ${sig.color}`}>
                                {sig.label}
                              </span>
                            ) : (
                              <span className="text-xs text-slate-400">Lease only</span>
                            )}
                          </td>
                          <td className="py-3 text-right text-xs text-slate-600">
                            {formatLeaseExpiry(client.lease_expires_at)}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </SectionCard>
        </div>

        {/* System Services */}
        <SectionCard
          title="Linux Services"
          description="Systemd service status."
          badge={<Server className="h-4 w-4 text-slate-400" />}
        >
          <ul className="divide-y divide-slate-100">
            {serviceEntries.map(([name, state]) => {
              const tone =
                state === "active"
                  ? "green"
                  : state === "inactive" || state === "dead"
                    ? "slate"
                    : state === "activating" || state === "reloading"
                      ? "amber"
                      : "red";
              return (
                <li key={name} className="flex items-center justify-between py-2.5">
                  <span className="font-mono text-sm text-slate-800">{name}</span>
                  <StatusPill tone={tone}>{state}</StatusPill>
                </li>
              );
            })}
          </ul>
        </SectionCard>
      </div>
    </div>
  );
}
