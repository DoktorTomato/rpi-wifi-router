import type { ValidationProblem } from "../api/types";

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const idx = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  const val = bytes / Math.pow(1024, idx);
  return `${val >= 100 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}

export function formatUptime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0m";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (d > 0) return `${d}d ${h}h ${m}m`;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

export function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function formatLeaseExpiry(epochSeconds: number | null): string {
  if (!epochSeconds) return "—";
  if (epochSeconds === 0) return "Infinite";
  const diff = epochSeconds - Math.floor(Date.now() / 1000);
  if (diff <= 0) return "Expired";
  return `in ${formatUptime(diff)}`;
}

export function problemFor(problems: ValidationProblem[], path: string): string | undefined {
  return problems.find((p) => p.path === path)?.message;
}

export function riskLabel(risk: string): string {
  const map: Record<string, string> = {
    mode: "Operation mode switch",
    wifi: "Wi-Fi AP configuration",
    lan: "LAN IP / subnet",
    wan: "WAN uplink settings",
    wan_ssh: "WAN SSH firewall access",
    bridge: "Bridge management network",
    hostname: "Device hostname (mDNS)",
    "no previous configuration": "Initial system apply",
  };
  return map[risk] ?? risk;
}

export function signalQuality(dbm: number | null): { label: string; color: string; bars: number } {
  if (dbm === null) return { label: "—", color: "text-slate-400", bars: 0 };
  if (dbm >= -55) return { label: `${dbm} dBm`, color: "text-emerald-600", bars: 4 };
  if (dbm >= -67) return { label: `${dbm} dBm`, color: "text-emerald-500", bars: 3 };
  if (dbm >= -78) return { label: `${dbm} dBm`, color: "text-amber-600", bars: 2 };
  return { label: `${dbm} dBm`, color: "text-rose-600", bars: 1 };
}
