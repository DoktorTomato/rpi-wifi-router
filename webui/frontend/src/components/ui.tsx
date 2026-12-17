import React from "react";

export function SectionCard({
  title,
  description,
  icon,
  actions,
  badge,
  children,
}: {
  title: string;
  description?: string;
  icon?: React.ReactNode;
  actions?: React.ReactNode;
  badge?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
        <div className="flex items-center gap-3">
          {icon}
          <div>
            <div className="flex items-center gap-2.5">
              <h2 className="text-base font-semibold text-slate-900">{title}</h2>
              {badge}
            </div>
            {description && <p className="mt-0.5 text-sm text-slate-500">{description}</p>}
          </div>
        </div>
        {actions && <div className="flex items-center gap-2">{actions}</div>}
      </div>
      <div className="p-5">{children}</div>
    </section>
  );
}

export function Field({
  label,
  hint,
  error,
  htmlFor,
  children,
}: {
  label: string;
  hint?: string;
  error?: string;
  htmlFor?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-1.5">
      <label htmlFor={htmlFor} className="block text-sm font-medium text-slate-700">
        {label}
      </label>
      {children}
      {error ? (
        <p className="text-xs font-medium text-rose-600">{error}</p>
      ) : hint ? (
        <p className="text-xs text-slate-500">{hint}</p>
      ) : null}
    </div>
  );
}

export const inputClass = (hasError?: boolean) =>
  `block w-full rounded-lg border px-3 py-2 text-sm text-slate-900 shadow-2xs transition focus:outline-none focus:ring-2 ${
    hasError
      ? "border-rose-400 bg-rose-50/40 focus:border-rose-500 focus:ring-rose-200"
      : "border-slate-300 bg-white focus:border-indigo-500 focus:ring-indigo-100"
  }`;

export function StatusPill({
  tone,
  children,
}: {
  tone: "green" | "amber" | "red" | "blue" | "slate";
  children: React.ReactNode;
}) {
  const styles = {
    green: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
    amber: "bg-amber-50 text-amber-800 ring-amber-600/20",
    red: "bg-rose-50 text-rose-700 ring-rose-600/20",
    blue: "bg-indigo-50 text-indigo-700 ring-indigo-600/20",
    slate: "bg-slate-100 text-slate-700 ring-slate-500/20",
  }[tone];
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${styles}`}>
      {children}
    </span>
  );
}

export function ValidationSummary({
  problems,
}: {
  problems: Array<{ path: string; message: string }>;
}) {
  if (!problems.length) return null;
  return (
    <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-900">
      <p className="font-semibold">Configuration has validation errors:</p>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-xs">
        {problems.map((p, idx) => (
          <li key={`${p.path}-${idx}`}>
            <span className="font-mono font-semibold">{p.path || "config"}</span>: {p.message}
          </li>
        ))}
      </ul>
    </div>
  );
}
