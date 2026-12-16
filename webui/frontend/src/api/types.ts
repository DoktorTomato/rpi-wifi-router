export interface ValidationProblem {
  path: string;
  message: string;
}

export interface ApiErrorPayload {
  error_type: string;
  message: string;
  problems?: ValidationProblem[];
  stage?: string;
  rolled_back?: boolean;
  retry_after?: number;
}

export interface AuthMeResponse {
  authenticated: boolean;
  username: string | null;
  password_is_default: boolean;
}

export interface PendingConfirmInfo {
  token: string;
  expires_at: string;
  remaining_seconds: number;
  risky: string[];
  target_version: number;
  waits_for_dfs: boolean;
}

export interface WanStatus {
  interface: string;
  has_ip: boolean;
  address: string | null;
  has_default_route: boolean;
  gateway: string | null;
}

export interface InterfaceInfo {
  name: string;
  state: string;
  mac: string | null;
  ipv4: string[];
  speed_mbps: number | null;
  rx_bytes: number;
  tx_bytes: number;
}

export interface WifiStation {
  mac: string;
  signal_dbm: number | null;
  rx_bytes: number;
  tx_bytes: number;
  connected_seconds: number | null;
}

export interface WifiStatus {
  interface: string;
  ssid: string | null;
  band: "2.4" | "5" | string | null;
  channel: number | null;
  dfs: boolean;
  state: string;
  stations: WifiStation[];
}

export interface DhcpLease {
  mac: string;
  ip: string;
  hostname: string | null;
  expires_at: number;
}

export interface MergedClient {
  mac: string;
  ip: string | null;
  hostname: string | null;
  connected_wifi: boolean;
  signal_dbm: number | null;
  lease_expires_at: number | null;
  segment: "main" | "iot" | null;
}

export interface UplinkStatus {
  connected: boolean;
  ssid?: string | null;
  bssid?: string;
  frequency_mhz?: number | null;
  signal_dbm?: number | null;
}

export interface RouterStatus {
  mode: "router" | "bridge" | "station";
  config_version: number;
  apply_state: string;
  pending_confirm: PendingConfirmInfo | null;
  needs_setup: boolean;
  setup_completed: boolean;
  using_default_passphrase: boolean;
  uptime_seconds: number;
  wan: WanStatus;
  interfaces: InterfaceInfo[];
  wifi: WifiStatus;
  uplink: UplinkStatus | null;
  iot: { enabled: boolean; enforced: boolean };
  warnings: string[];
  dhcp_leases: DhcpLease[];
  clients: MergedClient[];
  services: Record<string, string>;
}

export interface CapabilityFlag {
  supported: boolean;
  reason: string | null;
}

export interface ChannelOption {
  channel: number;
  dfs: boolean;
  allowed: boolean;
}

export interface CapabilitiesResponse {
  modes: {
    router: CapabilityFlag;
    bridge: CapabilityFlag;
    station: CapabilityFlag;
  };
  features: {
    iot: CapabilityFlag;
  };
  wifi: {
    ap: boolean;
    dfs: boolean;
    countries: string[];
    country: string;
    channels: {
      "2.4": ChannelOption[];
      "5": ChannelOption[];
    };
  };
}

export interface WifiConfig {
  ssid: string;
  passphrase?: string;
  psk_set?: boolean;
  band: "2.4" | "5";
  channel: number;
  security: "wpa2-psk";
}

export interface DhcpReservation {
  mac: string;
  ip: string;
  hostname?: string;
}

export interface PortForward {
  protocol: "tcp" | "udp";
  external_port: number;
  external_port_end?: number;
  internal_ip: string;
  internal_port?: number;
}

export interface WanConfig {
  method: "dhcp" | "static";
  address?: string;
  prefix?: number;
  gateway?: string;
}

export interface IotConfig {
  enabled: boolean;
  passphrase?: string;
  psk_set?: boolean;
  address?: string;
  prefix?: number;
  range_start?: string;
  range_end?: string;
  lease_time?: string;
  allow_device_to_device?: boolean;
}

export interface RouterProfile {
  wan: WanConfig;
  lan: {
    address: string;
    prefix: number;
    dhcp: {
      enabled: boolean;
      range_start: string;
      range_end: string;
      lease_time: string;
      reservations: DhcpReservation[];
    };
    dns: {
      cache_size: number;
      upstreams: string[];
    };
  };
  wifi: WifiConfig;
  nat: { enabled: boolean };
  port_forwards: PortForward[];
  wan_ssh: boolean;
  iot: IotConfig;
}

export interface UplinkConfig {
  ssid: string;
  security: "wpa2-psk" | "wpa3-sae" | "open";
  passphrase?: string;
  psk_set?: boolean;
  hidden: boolean;
}

export interface StationProfile {
  uplink: UplinkConfig;
  wan: WanConfig;
  lan: RouterProfile["lan"];
  wan_ssh: boolean;
}

export interface WifiScanNetwork {
  ssid: string;
  channel: number;
  signal: number;
  security: UplinkConfig["security"];
}

export interface BridgeManagement {
  method: "dhcp" | "static";
  address?: string;
  prefix?: number;
  gateway?: string;
  dns?: string[];
}

export interface BridgeProfile {
  management: BridgeManagement;
  wifi: WifiConfig;
}

export interface RouterConfigDocument {
  schema_version: 2;
  active_mode: "router" | "bridge" | "station";
  shared: {
    hostname: string;
    country: string;
    confirm_timeout: number;
  };
  profiles: {
    router: RouterProfile;
    bridge: BridgeProfile;
    station: StationProfile;
  };
}

export interface ConfigGetResponse {
  version: number;
  config: RouterConfigDocument;
  setup_completed: boolean;
  using_default_passphrase: boolean;
  default_passphrase_profiles?: Record<string, boolean>;
  needs_setup: boolean;
}

export interface ValidateResponse {
  valid: boolean;
  problems: ValidationProblem[];
  changed: boolean;
  risky: string[];
  waits_for_dfs: boolean;
}

export interface ApplyResponse {
  status: "no_changes" | "committed" | "pending_confirm";
  version: number;
  risky: string[];
  waits_for_dfs: boolean;
  confirm_token: string | null;
  expires_at: string | null;
  remaining_seconds: number | null;
}

export interface SnapshotSummary {
  id: number;
  created_at: string;
  active_mode: string;
  is_current: boolean;
  is_lkg: boolean;
  actor: string | null;
  reason: string | null;
}

export interface SnapshotDetail extends SnapshotSummary {
  config: RouterConfigDocument;
}

export interface AuditEntry {
  id: number;
  timestamp: string;
  action: string;
  actor: string | null;
  reason: string | null;
  result: string;
  details: Record<string, unknown> | null;
}
