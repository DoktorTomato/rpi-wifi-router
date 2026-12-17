import { useState } from "react";
import { Eye, EyeOff } from "lucide-react";
import type { CapabilityFlag, IotConfig, RouterStatus, ValidationProblem } from "../api/types";
import { problemFor } from "../utils/format";
import { Mascot } from "./Mascot";
import { Field, SectionCard, StatusPill, inputClass } from "./ui";

const BASE = "profiles.router.iot";

// Same values as config/default.json, for configs saved before the IoT segment existed.
const DEFAULTS = {
  address: "192.168.20.1",
  prefix: 24,
  range_start: "192.168.20.50",
  range_end: "192.168.20.150",
};

/** The iot section of a config patch. The password is included only when a new one was typed. */
export function iotPatch(iot: IotConfig, passphrase: string): Record<string, unknown> {
  if (!iot.enabled) return { enabled: false };
  const full = { ...DEFAULTS, ...iot };
  return {
    enabled: true,
    allow_device_to_device: Boolean(iot.allow_device_to_device),
    address: full.address.trim(),
    prefix: Number(full.prefix),
    range_start: full.range_start.trim(),
    range_end: full.range_end.trim(),
    ...(passphrase ? { passphrase } : {}),
  };
}

/** The server reports a missing password for the whole section, so it is checked here, next to the field. */
export function iotProblems(iot: IotConfig, passphrase: string): ValidationProblem[] {
  if (!iot.enabled || iot.psk_set || passphrase) return [];
  return [{ path: `${BASE}.passphrase`, message: "Set a password for IoT devices" }];
}

export function IotSettings({
  iot,
  onChange,
  passphrase,
  onPassphraseChange,
  problems,
  capability,
  live,
  band,
}: {
  iot: IotConfig;
  onChange: (iot: IotConfig) => void;
  passphrase: string;
  onPassphraseChange: (value: string) => void;
  problems: ValidationProblem[];
  capability?: CapabilityFlag;
  live?: RouterStatus["iot"];
  band: "2.4" | "5";
}) {
  const [showPassphrase, setShowPassphrase] = useState(false);
  const full = { ...DEFAULTS, ...iot };
  const unsupported = capability?.supported === false;
  const error = (field: string) => problemFor(problems, `${BASE}.${field}`);

  const textField = (field: "address" | "range_start" | "range_end", label: string, hint?: string) => (
    <Field label={label} htmlFor={`iot-${field}`} hint={hint} error={error(field)}>
      <input
        id={`iot-${field}`}
        type="text"
        required
        value={full[field]}
        onChange={(e) => onChange({ ...iot, [field]: e.target.value })}
        className={inputClass(Boolean(error(field)))}
      />
    </Field>
  );

  return (
    <SectionCard
      title="IoT Network Isolation"
      description="A second password for the same Wi-Fi network, for devices that should only reach the internet."
      icon={<Mascot name="pig_hacker" size={72} />}
      badge={
        !live?.enabled ? (
          <StatusPill tone="slate">Off</StatusPill>
        ) : live.enforced ? (
          <StatusPill tone="green">Enforced</StatusPill>
        ) : (
          <StatusPill tone="red">Not active</StatusPill>
        )
      }
    >
      <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 p-3.5 hover:bg-slate-50">
        <input
          type="checkbox"
          checked={iot.enabled}
          disabled={unsupported}
          onChange={(e) => onChange({ ...iot, enabled: e.target.checked })}
          className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
        />
        <div>
          <span className="block text-sm font-semibold text-slate-900">Enable IoT isolation</span>
          <span className="text-xs text-slate-500">
            {unsupported
              ? capability?.reason
              : "Devices that join with the IoT password get internet access only. They cannot reach your other devices or this page."}
          </span>
        </div>
      </label>

      {iot.enabled && !unsupported && (
        <div className="mt-4 space-y-4">
          <Field
            label="IoT Wi-Fi Password"
            htmlFor="iot-psk"
            hint={
              iot.psk_set
                ? "Stored securely in the manager database. Leave blank to keep current."
                : "8–63 printable ASCII characters, different from the main Wi-Fi password."
            }
            error={error("passphrase")}
          >
            <div className="relative">
              <input
                id="iot-psk"
                type={showPassphrase ? "text" : "password"}
                autoComplete="new-password"
                value={passphrase}
                onChange={(e) => onPassphraseChange(e.target.value)}
                placeholder={iot.psk_set ? "Leave blank to keep current password" : ""}
                className={`${inputClass(Boolean(error("passphrase")))} pr-10`}
              />
              <button
                type="button"
                onClick={() => setShowPassphrase((v) => !v)}
                className="absolute right-2.5 top-2 rounded p-0.5 text-slate-400 hover:text-slate-600"
                aria-label="Toggle IoT password visibility"
              >
                {showPassphrase ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            </div>
          </Field>

          <div className="grid gap-4 sm:grid-cols-4">
            {textField("address", "Router Address")}
            <Field label="Prefix (CIDR)" htmlFor="iot-prefix" error={error("prefix")}>
              <input
                id="iot-prefix"
                type="number"
                min={16}
                max={30}
                required
                value={full.prefix}
                onChange={(e) => onChange({ ...iot, prefix: Number(e.target.value) })}
                className={inputClass(Boolean(error("prefix")))}
              />
            </Field>
            {textField("range_start", "DHCP Range Start")}
            {textField("range_end", "DHCP Range End")}
          </div>

          <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 p-3.5 hover:bg-slate-50">
            <input
              type="checkbox"
              checked={Boolean(iot.allow_device_to_device)}
              onChange={(e) => onChange({ ...iot, allow_device_to_device: e.target.checked })}
              className="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
            />
            <div>
              <span className="block text-sm font-semibold text-slate-900">Allow IoT devices to talk to each other</span>
              <span className="text-xs text-slate-500">
                For smart home devices that control each other directly, for example a hub on the IoT password. They still
                cannot reach your main devices, but one hacked IoT device could attack the others.
              </span>
            </div>
          </label>

          <ul className="list-disc space-y-1 rounded-lg border border-amber-200 bg-amber-50 py-3 pl-8 pr-3.5 text-xs text-amber-900">
            <li>AirPlay, Chromecast and printer discovery may stop working between your Wi-Fi devices.</li>
            {band === "5" && <li>Many IoT devices only support 2.4 GHz and will not see this network.</li>}
          </ul>
        </div>
      )}
    </SectionCard>
  );
}
