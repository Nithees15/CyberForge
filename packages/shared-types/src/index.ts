// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Shared API types.
 *
 * These mirror the Pydantic schemas in `apps/backend/app/schemas/`. They are
 * hand-maintained rather than generated: the OpenAPI schema is available at
 * `/api/v1/openapi.json` for anyone who prefers codegen, but a curated set
 * produces far better editor hints than generated unions, and the surface is
 * small enough to keep honest. `npm run typecheck` in the frontend catches
 * drift the moment a response stops matching.
 */

// ============================================================ primitives

export type UUID = string;
/** ISO-8601 timestamp, always UTC. */
export type ISODateTime = string;

export interface PageMeta {
  total: number;
  page: number;
  page_size: number;
  pages: number;
  has_next: boolean;
  has_previous: boolean;
}

export interface Page<T> {
  items: T[];
  meta: PageMeta;
}

/** RFC 9457 Problem Details — the shape of every error response. */
export interface ProblemDetail {
  type: string;
  title: string;
  status: number;
  detail: string;
  instance?: string;
  code: string;
  errors?: Array<{ field: string; message: string; type: string }>;
  request_id?: string;
  [key: string]: unknown;
}

export interface MessageResponse {
  message: string;
  detail?: string | null;
}

// =============================================================== auth

export type Role = 'administrator' | 'instructor' | 'researcher' | 'student' | 'guest';

export interface LoginRequest {
  identifier: string;
  password: string;
  remember_me?: boolean;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  expires_at: ISODateTime;
  refresh_token?: string | null;
  csrf_token?: string | null;
}

export interface CurrentUser {
  id: UUID;
  email: string;
  username: string;
  full_name: string | null;
  role: Role | string;
  is_active: boolean;
  is_superuser: boolean;
  avatar_url: string | null;
  permissions: string[];
  preferences: Record<string, unknown>;
  last_login_at: ISODateTime | null;
  created_at: ISODateTime;
}

export interface SessionInfo {
  id: string;
  created_at: ISODateTime;
  expires_at: ISODateTime;
  ip_address: string | null;
  user_agent: string | null;
  is_current: boolean;
}

export interface PermissionMatrix {
  roles: Record<string, string[]>;
  all_permissions: string[];
  descriptions: Record<string, string>;
}

// =============================================================== users

export interface User {
  id: UUID;
  email: string;
  username: string;
  full_name: string | null;
  role: string;
  is_active: boolean;
  is_superuser: boolean;
  is_verified: boolean;
  avatar_url: string | null;
  bio: string | null;
  last_login_at: ISODateTime | null;
  last_seen_at: ISODateTime | null;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface UserDetail extends User {
  preferences: Record<string, unknown>;
  failed_login_count: number;
  locked_until: ISODateTime | null;
  is_locked: boolean;
  permissions: string[];
  lab_count: number;
  active_session_count: number;
  /** Set when the account is soft-deleted; restore applies only to these. */
  deleted_at: ISODateTime | null;
}

export interface UserStats {
  total: number;
  active: number;
  inactive: number;
  locked: number;
  by_role: Record<string, number>;
  created_last_30_days: number;
}

// ================================================================ labs

export type LabStatus =
  | 'draft'
  | 'provisioning'
  | 'running'
  | 'sleeping'
  | 'stopping'
  | 'stopped'
  | 'archived'
  | 'error';

export type LabAction =
  | 'start'
  | 'stop'
  | 'sleep'
  | 'resume'
  | 'restart'
  | 'archive'
  | 'unarchive'
  | 'snapshot'
  | 'restore';

export type LabDifficulty = 'beginner' | 'intermediate' | 'advanced' | 'expert';
export type LabVisibility = 'private' | 'shared' | 'public';

export type LabCategory =
  | 'web'
  | 'network'
  | 'forensics'
  | 'reverse_engineering'
  | 'cryptography'
  | 'malware'
  | 'cloud'
  | 'active_directory'
  | 'osint'
  | 'blue_team'
  | 'red_team'
  | 'general';

export type ServiceState =
  | 'pending'
  | 'created'
  | 'running'
  | 'paused'
  | 'restarting'
  | 'exited'
  | 'dead'
  | 'removing'
  | 'unknown';

export interface PortMapping {
  container: number;
  host?: number | null;
  protocol?: string;
  description?: string | null;
}

export interface VolumeMount {
  source: string;
  target: string;
  type?: 'volume' | 'bind' | 'tmpfs';
  mode?: 'rw' | 'ro';
}

/**
 * An address a running service is actually reachable on.
 *
 * Computed by the server, never derived in the client: whether a published port
 * works depends on the carrying network being routed (ADR-0033), and that rule
 * has exactly one implementation.
 */
export interface ServiceEndpoint {
  url: string;
  host_port: number;
  container_port?: number | null;
  protocol: string;
}

export interface LabServiceModel {
  id: UUID;
  lab_id: UUID;
  /** Empty unless the service is running, published, and on a routed network. */
  endpoints?: ServiceEndpoint[];
  name: string;
  description: string | null;
  image: string;
  command: string | null;
  entrypoint: string | null;
  working_dir: string | null;
  user: string | null;
  environment: Record<string, string>;
  ports: PortMapping[];
  volumes: VolumeMount[];
  networks: string[];
  capabilities: Record<string, unknown>;
  healthcheck: Record<string, unknown>;
  cpu_limit: number | null;
  memory_limit_mb: number | null;
  restart_policy: string;
  position: number;
  is_entrypoint: boolean;
  container_id: string | null;
  container_name: string | null;
  state: ServiceState;
  health: string | null;
  last_started_at: ISODateTime | null;
  last_exit_code: number | null;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface LabSummary {
  id: UUID;
  slug: string;
  name: string;
  description: string | null;
  status: LabStatus;
  status_message: string | null;
  category: string;
  difficulty: string;
  visibility: string;
  owner_id: UUID;
  owner_username: string | null;
  service_count: number;
  tags: string[];
  is_favorite: boolean;
  memory_limit_mb: number | null;
  cpu_limit: number | null;
  last_activity_at: ISODateTime | null;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface Lab extends LabSummary {
  /** Network declarations. Undeclared networks are isolated (ADR-0033). */
  networks_spec: LabNetworkSpec[];
  objective: string | null;
  template_id: UUID | null;
  cloned_from_id: UUID | null;
  disk_limit_mb: number | null;
  auto_sleep_minutes: number | null;
  started_at: ISODateTime | null;
  stopped_at: ISODateTime | null;
  slept_at: ISODateTime | null;
  archived_at: ISODateTime | null;
  total_runtime_seconds: number;
  revision: number;
  config: Record<string, unknown>;
  services: LabServiceModel[];
  snapshot_count: number;
  /** Lifecycle verbs legal in the current state — disable the rest in the UI. */
  allowed_actions: LabAction[];
}

export interface ServiceCapabilities {
  add?: string[];
  drop?: string[];
  /** Effectively root on the host. Requires an elevated permission to set. */
  privileged?: boolean;
}

export interface HealthcheckSpec {
  test: string[];
  interval_seconds?: number;
  timeout_seconds?: number;
  retries?: number;
  start_period_seconds?: number;
}

/** Mirrors `LabServiceCreate` on the API, so the editor can round-trip a service. */
export interface LabServiceInput {
  name: string;
  description?: string | null;
  image: string;
  command?: string | null;
  entrypoint?: string | null;
  working_dir?: string | null;
  user?: string | null;
  environment?: Record<string, string>;
  ports?: PortMapping[];
  volumes?: VolumeMount[];
  networks?: string[];
  capabilities?: ServiceCapabilities;
  healthcheck?: HealthcheckSpec | null;
  cpu_limit?: number | null;
  memory_limit_mb?: number | null;
  restart_policy?: string;
  position?: number;
  is_entrypoint?: boolean;
}

/** Convenience alias — `LabServiceModel` is the wire shape. */
export type LabService = LabServiceModel;

/** One network declared on a lab. Isolated unless explicitly routed (ADR-0033). */
export interface LabNetworkSpec {
  name: string;
  internal: boolean;
  subnet?: string | null;
  description?: string | null;
}

export interface LabCreateInput {
  networks_spec?: LabNetworkSpec[];
  name: string;
  slug?: string | null;
  description?: string | null;
  objective?: string | null;
  category?: LabCategory;
  difficulty?: LabDifficulty;
  visibility?: LabVisibility;
  cpu_limit?: number | null;
  memory_limit_mb?: number | null;
  disk_limit_mb?: number | null;
  auto_sleep_minutes?: number | null;
  tags?: string[];
  config?: Record<string, unknown>;
  services?: LabServiceInput[];
  template_id?: string | null;
}

export type LabUpdateInput = Partial<Omit<LabCreateInput, 'services' | 'slug' | 'template_id'>>;

export interface LabActionResult {
  result: {
    lab_id: string;
    action: string;
    status: string;
    succeeded: string[];
    failed: Record<string, string>;
    message: string;
    partial: boolean;
  };
  lab: Lab;
}

export type LabStatusCounts = Record<LabStatus, number>;

export interface Tag {
  id: UUID;
  name: string;
  color: string;
  description: string | null;
  lab_count?: number;
}

export interface LabTemplate {
  id: UUID;
  slug: string;
  name: string;
  summary: string | null;
  description: string | null;
  category: string;
  difficulty: string;
  icon: string | null;
  version: string;
  author: string | null;
  is_builtin: boolean;
  source_plugin: string | null;
  usage_count: number;
  estimated_memory_mb: number | null;
  estimated_duration_minutes: number | null;
  service_count: number;
  created_at: ISODateTime;
  spec?: Record<string, unknown>;
  /** Free-form discovery labels — `dvwa`, `sqli`, `beginner-friendly`. */
  tags: string[];
  /** MITRE ATT&CK technique **ids** (`T1190`, `T1059.004`). Never names: ids
   *  are stable across ATT&CK releases and names are not. */
  attack: string[];
}

/**
 * How a lab decides whether its objective has been met.
 *
 * `http` and `tcp` run from *inside* the lab, so an isolated lab is still
 * gradeable. `flag` compares against an environment variable on a service.
 */
export interface SuccessCheck {
  type: 'http' | 'tcp' | 'flag' | 'container';
  service?: string | null;
  port?: number | null;
  path?: string | null;
  expect_status?: number | null;
  expect_body?: string | null;
  value_env?: string | null;
  hint?: string | null;
}

export interface VerifyResult {
  passed: boolean;
  /** True when no verdict was possible — a missing or malformed check. This is
   *  neither a pass nor a failure and must not be reported as either. */
  unverifiable: boolean;
  detail: string;
  hint: string | null;
  checked_at: ISODateTime;
}

export interface AttackTechniqueCoverage {
  technique_id: string;
  count: number;
  templates: { slug: string; name: string }[];
}

export interface AttackCoverage {
  techniques: AttackTechniqueCoverage[];
  technique_count: number;
  template_count: number;
  /** Templates carrying at least one technique. The gap between this and
   *  `template_count` is the honest measure of how complete the mapping is. */
  templates_tagged: number;
}

// =========================================================== snapshots

export type SnapshotStatus = 'pending' | 'creating' | 'ready' | 'restoring' | 'failed';

export interface Snapshot {
  id: UUID;
  lab_id: UUID;
  name: string;
  description: string | null;
  kind: string;
  status: SnapshotStatus;
  status_message: string | null;
  lab_status_at_capture: string | null;
  size_bytes: number;
  checksum: string | null;
  created_by_id: UUID | null;
  restored_at: ISODateTime | null;
  restore_count: number;
  created_at: ISODateTime;
  /** Whether the volume contents were captured, not just the definition.
   *  False for every snapshot taken before volume capture existed. */
  captures_volume_data: boolean;
  volume_archive_count: number;
  manifest?: Record<string, unknown>;
  storage_key?: string | null;
}

// ========================================================== containers

export interface ContainerPort {
  container_port: number;
  host_port: number | null;
  protocol: string;
  host_ip: string | null;
}

export interface ContainerSummary {
  id: string;
  short_id: string;
  name: string;
  image: string;
  image_id: string | null;
  state: string;
  status: string;
  health: string | null;
  created_at: ISODateTime | null;
  started_at: ISODateTime | null;
  labels: Record<string, string>;
  networks: string[];
  ports: ContainerPort[];
  lab_id: string | null;
  lab_name: string | null;
  service_name: string | null;
  managed: boolean;
}

export interface ContainerDetail extends ContainerSummary {
  command: string | null;
  entrypoint: string | null;
  working_dir: string | null;
  user: string | null;
  /** Credential-looking values are masked server-side. */
  environment: Record<string, string>;
  mounts: Array<{ source: string; destination: string; mode: string; type: string; rw: boolean }>;
  restart_policy: string | null;
  restart_count: number;
  exit_code: number | null;
  platform: string | null;
  resource_limits: Record<string, unknown>;
  network_settings: Record<string, unknown>;
}

export interface ContainerStats {
  container_id: string;
  name: string;
  cpu_percent: number;
  memory_usage_bytes: number;
  memory_limit_bytes: number;
  memory_percent: number;
  network_rx_bytes: number;
  network_tx_bytes: number;
  block_read_bytes: number;
  block_write_bytes: number;
  pids: number;
  sampled_at: ISODateTime;
}

export interface ContainerLogs {
  container_id: string;
  lines: string[];
  truncated: boolean;
  tail: number;
  since: ISODateTime | null;
}

export interface DockerInfo {
  available: boolean;
  version: string | null;
  api_version: string | null;
  os: string | null;
  architecture: string | null;
  kernel_version: string | null;
  total_memory_bytes: number | null;
  cpus: number | null;
  containers_total: number;
  containers_running: number;
  containers_paused: number;
  containers_stopped: number;
  images_total: number;
  volumes_total: number;
  networks_total: number;
  server_error: string | null;
  checked_at: ISODateTime;
}

export interface ImageSummary {
  id: string;
  short_id: string;
  tags: string[];
  size_bytes: number;
  created_at: ISODateTime | null;
  architecture: string | null;
  os: string | null;
  in_use: boolean;
  labels: Record<string, string>;
}

export type ImageBuildStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';

export interface BuildContextFile {
  /** Relative to the Dockerfile. There is no directory upload — a `build: ./app`
   *  path is on the author's machine, not the server. */
  path: string;
  content: string;
}

export interface ImageBuild {
  id: UUID;
  reference: string;
  status: ImageBuildStatus;
  status_message: string | null;
  image_id: string | null;
  size_bytes: number;
  job_id: UUID | null;
  requested_by_id: UUID | null;
  started_at: ISODateTime | null;
  finished_at: ISODateTime | null;
  duration_ms: number | null;
  created_at: ISODateTime;
  /** Byte length of the log, so a client knows what to ask for without
   *  fetching it. */
  log_bytes: number;
}

export interface ImageBuildDetail extends ImageBuild {
  dockerfile: string;
  build_args: Record<string, string>;
}

/** A byte-offset slice of a build log. Offsets rather than line numbers: the
 *  log is appended to while being read, and a line cursor breaks the moment a
 *  partial line is flushed. */
export interface ImageBuildLog {
  build_id: UUID;
  status: ImageBuildStatus;
  offset: number;
  next_offset: number;
  chunk: string;
  /** Terminal *and* fully consumed — the signal to stop polling. */
  complete: boolean;
}

export interface VolumeSummary {
  name: string;
  driver: string;
  mountpoint: string | null;
  created_at: ISODateTime | null;
  labels: Record<string, string>;
  scope: string;
  size_bytes: number | null;
  in_use: boolean;
  managed: boolean;
}

// ============================================================ networks

export interface Network {
  id: UUID;
  name: string;
  description: string | null;
  driver: string;
  scope: string;
  subnet: string | null;
  gateway: string | null;
  ip_range: string | null;
  internal: boolean;
  attachable: boolean;
  enable_ipv6: boolean;
  isolation_level: string;
  docker_network_id: string | null;
  docker_name: string | null;
  is_provisioned: boolean;
  lab_id: UUID | null;
  labels: Record<string, unknown>;
  last_synced_at: ISODateTime | null;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface NetworkDetail extends Network {
  firewall_rules: FirewallRule[];
  connected_containers: Array<Record<string, unknown>>;
  options: Record<string, unknown>;
}

export interface FirewallRule {
  id: UUID;
  network_id: UUID;
  name: string;
  description: string | null;
  direction: 'ingress' | 'egress';
  action: 'allow' | 'deny' | 'log';
  protocol: 'tcp' | 'udp' | 'icmp' | 'any';
  source_cidr: string | null;
  destination_cidr: string | null;
  port_range: string | null;
  priority: number;
  enabled: boolean;
  /** `docker_internal` = genuinely enforced; `advisory` = recorded only. */
  enforcement: string;
  created_at: ISODateTime;
}

export interface TopologyNode {
  id: string;
  label: string;
  kind: 'network' | 'container' | 'lab' | 'host';
  status: string | null;
  detail: Record<string, unknown>;
}

export interface TopologyEdge {
  source: string;
  target: string;
  label: string | null;
  kind: string;
}

export interface NetworkTopology {
  nodes: TopologyNode[];
  edges: TopologyEdge[];
  generated_at: ISODateTime;
  docker_available: boolean;
}

// ============================================================= storage

export interface StorageObject {
  id: UUID;
  bucket: string;
  object_key: string;
  filename: string;
  kind: string;
  content_type: string;
  size_bytes: number;
  size_human: string;
  checksum_sha256: string | null;
  backend: string;
  owner_id: UUID | null;
  lab_id: UUID | null;
  expires_at: ISODateTime | null;
  download_count: number;
  created_at: ISODateTime;
}

export interface StorageUsage {
  total_bytes: number;
  total_bytes_human: string;
  total_objects: number;
  by_kind: Array<{ kind: string; count: number; bytes: number; bytes_human: string }>;
  backend: string;
  backend_available: boolean;
  capacity_bytes: number | null;
  free_bytes: number | null;
}

// ============================================================= reports

export type ReportFormat = 'markdown' | 'html' | 'json';

export type ReportKind =
  | 'lab_summary'
  | 'system_status'
  | 'audit_trail'
  | 'resource_usage'
  | 'snapshot_inventory'
  | 'full_export';

export interface Report {
  id: UUID;
  title: string;
  kind: string;
  format: string;
  status: 'pending' | 'generating' | 'ready' | 'failed';
  status_message: string | null;
  lab_id: UUID | null;
  generated_by_id: UUID | null;
  storage_object_id: UUID | null;
  size_bytes: number;
  summary: Record<string, unknown>;
  has_inline_preview: boolean;
  generated_at: ISODateTime | null;
  duration_ms: number | null;
  created_at: ISODateTime;
  parameters?: Record<string, unknown>;
  rendered?: string | null;
}

// ============================================================= plugins

export type PluginStatus =
  | 'discovered'
  | 'installed'
  | 'active'
  | 'disabled'
  | 'error'
  | 'incompatible';

export interface Plugin {
  id: UUID;
  slug: string;
  name: string;
  version: string;
  description: string | null;
  author: string | null;
  homepage: string | null;
  license: string | null;
  icon: string | null;
  status: PluginStatus;
  enabled: boolean;
  capabilities: string[];
  api_version: string;
  source: string;
  available_version: string | null;
  has_update: boolean;
  installed_at: ISODateTime | null;
  last_loaded_at: ISODateTime | null;
  load_error: string | null;
  created_at: ISODateTime;
  manifest?: Record<string, unknown>;
  settings?: Record<string, unknown>;
  install_path?: string;
  mounted_routes?: string[];
}

export interface MarketplaceEntry {
  slug: string;
  name: string;
  version: string;
  description: string | null;
  author: string | null;
  icon: string | null;
  capabilities: string[];
  installed: boolean;
  installed_version: string | null;
  update_available: boolean;
  source: string;
  tags: string[];
}

export interface Marketplace {
  entries: MarketplaceEntry[];
  total: number;
  source: string;
  /** Always false in v1 — no remote repository is contacted. */
  remote_enabled: boolean;
  generated_at: ISODateTime;
}

export interface PluginWidget {
  id: string;
  title: string;
  component: string;
  default_size: 'small' | 'medium' | 'large' | 'full';
  description: string | null;
  plugin: string;
}

export interface PluginPage {
  path: string;
  title: string;
  component: string;
  icon: string | null;
  nav_section: string;
  required_permission: string | null;
  plugin: string;
}

export interface PluginTheme {
  id: string;
  name: string;
  mode: 'dark' | 'light';
  tokens: Record<string, string>;
  plugin: string;
}

export interface PluginRuntime {
  api_version: string;
  loaded: string[];
  failed: Record<string, string>;
  mounted_routes: Record<string, string[]>;
  widgets: PluginWidget[];
  pages: PluginPage[];
  themes: PluginTheme[];
}

// ============================================================== system

export interface CpuMetrics {
  percent: number;
  count_physical: number;
  count_logical: number;
  per_core_percent: number[];
  load_average: number[] | null;
  frequency_mhz: number | null;
  /** True for the first sample after boot (a since-boot average, not an interval). */
  warming_up: boolean;
}

export interface MemoryMetrics {
  total_bytes: number;
  available_bytes: number;
  used_bytes: number;
  free_bytes: number;
  percent: number;
  swap_total_bytes: number;
  swap_used_bytes: number;
  swap_percent: number;
}

export interface DiskMetrics {
  path: string;
  device: string | null;
  filesystem: string | null;
  total_bytes: number;
  used_bytes: number;
  free_bytes: number;
  percent: number;
}

export interface ProcessMetrics {
  pid: number;
  rss_bytes: number;
  vms_bytes: number;
  cpu_percent: number;
  threads: number;
  open_files: number | null;
  uptime_seconds: number;
}

export interface DockerResourceMetrics {
  available: boolean;
  containers_running: number;
  containers_paused: number;
  containers_stopped: number;
  containers_total: number;
  images: number;
  volumes: number;
  networks: number;
  error: string | null;
}

export interface ResourceSnapshot {
  captured_at: ISODateTime;
  cached: boolean;
  hostname: string | null;
  platform: string | null;
  boot_time: ISODateTime | null;
  cpu: CpuMetrics;
  memory: MemoryMetrics;
  disks: DiskMetrics[];
  disk_io: { read_bytes: number; write_bytes: number; read_count: number; write_count: number } | null;
  network_io: {
    bytes_sent: number;
    bytes_received: number;
    packets_sent: number;
    packets_received: number;
    errors_in: number;
    errors_out: number;
  } | null;
  process: ProcessMetrics;
  docker: DockerResourceMetrics;
}

export interface ResourceAvailability {
  cpu_cores_available: number;
  memory_available_mb: number;
  disk_available_mb: number;
  can_start_lab: boolean;
  reason: string | null;
  allocated_memory_mb: number;
  allocated_cpu_cores: number;
}

export interface ServiceStatus {
  name: string;
  status: 'up' | 'down' | 'degraded' | 'disabled' | string;
  detail: string | null;
  version?: string | null;
  latency_ms?: number | null;
}

export interface ActivityItem {
  id: UUID;
  verb: string;
  summary: string;
  actor_label: string | null;
  object_type: string | null;
  object_id: string | null;
  object_label: string | null;
  icon: string | null;
  severity: string;
  created_at: ISODateTime;
}

export interface DashboardSummary {
  generated_at: ISODateTime;
  labs: Record<string, number>;
  labs_total: number;
  containers: Record<string, number>;
  networks_total: number;
  snapshots_total: number;
  snapshots_size_bytes: number;
  storage_bytes: number;
  users_total: number;
  plugins_active: number;
  unread_notifications: number;
  resources: ResourceSnapshot;
  services: ServiceStatus[];
  recent_activity: ActivityItem[];
  availability: ResourceAvailability;
}

export interface SystemInfo {
  project_name: string;
  version: string;
  environment: string;
  api_version: string;
  started_at: ISODateTime;
  uptime_seconds: number;
  python_version: string;
  platform: string;
  hostname: string | null;
  /** Capability flags — the UI hides whole sections when one is false. */
  features: Record<string, boolean>;
}

export interface SystemSetting {
  key: string;
  value: Record<string, unknown>;
  description: string | null;
  category: string;
  is_public: boolean;
  updated_at: ISODateTime;
}

export interface UpdateInfo {
  current_version: string;
  latest_version: string | null;
  update_available: boolean;
  /** Always false in v1 — CyberForge never contacts a remote update server. */
  check_performed: boolean;
  checked_at: ISODateTime | null;
  notes: string | null;
}

export interface Notification {
  id: UUID;
  level: 'info' | 'success' | 'warning' | 'error' | 'critical';
  category: string;
  title: string;
  body: string | null;
  action_url: string | null;
  action_label: string | null;
  read_at: ISODateTime | null;
  is_read: boolean;
  occurrences: number;
  created_at: ISODateTime;
}

export interface AuditLogEntry {
  id: UUID;
  actor_id: UUID | null;
  actor_username: string | null;
  actor_role: string | null;
  action: string;
  result: 'success' | 'failure' | 'denied';
  resource_type: string | null;
  resource_id: string | null;
  resource_label: string | null;
  message: string | null;
  ip_address: string | null;
  user_agent: string | null;
  request_id: string | null;
  context: Record<string, unknown>;
  created_at: ISODateTime;
}

export interface AuditStats {
  total_last_24h: number;
  failures_last_24h: number;
  denied_last_24h: number;
  top_actions: Array<{ action: string; count: number }>;
}

export interface HealthResponse {
  status: 'healthy' | 'degraded' | 'unhealthy';
  version: string;
  environment: string;
  uptime_seconds: number;
  timestamp: ISODateTime;
  components: Array<{
    name: string;
    status: string;
    detail: string | null;
    latency_ms: number | null;
  }>;
}

// ================================================================== AI

export interface AICapability {
  name: string;
  description: string;
  /** Always false in v1 — no AI provider ships with this release. */
  implemented: boolean;
  provider: string | null;
  planned_for: string | null;
}

export interface AIStatus {
  enabled: boolean;
  provider: string;
  model: string | null;
  reachable: boolean;
  message: string;
  capabilities: AICapability[];
  checked_at: ISODateTime;
}

// ============================================================ ENTERPRISE
//
// Types for the enterprise feature set: MFA, single sign-on, teams, quotas,
// custom roles, webhooks, background jobs, image scanning and the pen-testing
// domain (engagements, findings, evidence).

// ------------------------------------------------------------------- MFA

export interface MfaStatus {
  enabled: boolean;
  enrolment_pending: boolean;
  required: boolean;
  label: string | null;
  last_used_at: ISODateTime | null;
  recovery_codes_remaining: number;
}

/** Returned exactly once, at enrolment. The secret is never retrievable again. */
export interface MfaEnrolment {
  method_id: string;
  secret: string;
  provisioning_uri: string;
  recovery_codes: string[];
}

// ------------------------------------------------------------------- SSO

/** Shown on the unauthenticated login screen — no configuration leaks. */
export interface SSOProviderSummary {
  slug: string;
  name: string;
  kind: string;
}

export interface IdentityProvider {
  id: string;
  slug: string;
  name: string;
  kind: string;
  enabled: boolean;
  issuer: string;
  client_id: string;
  scopes: string[];
  role_mapping: Record<string, unknown>;
  default_role: string;
  auto_provision: boolean;
  allowed_domains: string[];
  last_login_at: ISODateTime | null;
  login_count: number;
  created_at: ISODateTime;
}

// ----------------------------------------------------------------- teams

export interface Team {
  id: string;
  slug: string;
  name: string;
  description: string | null;
  color: string;
  max_labs: number | null;
  max_running_labs: number | null;
  max_memory_mb: number | null;
  max_storage_mb: number | null;
  member_count: number;
  created_at: ISODateTime;
}

export interface TeamMember {
  user_id: string;
  username: string | null;
  full_name: string | null;
  team_role: 'owner' | 'member';
  created_at: ISODateTime;
}

// ---------------------------------------------------------------- quotas

/** `0` means unlimited. `source` says which scope each limit came from. */
export interface Quota {
  max_labs: number;
  max_running_labs: number;
  max_memory_mb: number;
  max_storage_mb: number;
  source: Record<string, string>;
  used_labs: number;
  used_running_labs: number;
  used_memory_mb: number;
  used_storage_mb: number;
}

// ----------------------------------------------------------- custom roles

export interface CustomRole {
  id: string;
  slug: string;
  name: string;
  description: string | null;
  permissions: string[];
  inherits_role: string | null;
  is_system: boolean;
  created_at: ISODateTime;
}

// -------------------------------------------------------------- webhooks

export interface Webhook {
  id: string;
  name: string;
  url: string;
  events: string[];
  enabled: boolean;
  consecutive_failures: number;
  disabled_reason: string | null;
  last_delivery_at: ISODateTime | null;
  last_status_code: number | null;
  created_at: ISODateTime;
}

/** The signing secret appears in this response and nowhere else. */
export interface WebhookCreated extends Webhook {
  secret: string;
}

export interface WebhookDelivery {
  id: string;
  event: string;
  attempt: number;
  succeeded: boolean;
  status_code: number | null;
  error: string | null;
  duration_ms: number | null;
  created_at: ISODateTime;
}

// ------------------------------------------------------------------ jobs

export type JobStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'dead' | 'cancelled';

export interface Job {
  id: string;
  kind: string;
  status: JobStatus;
  priority: number;
  attempts: number;
  max_attempts: number;
  run_after: ISODateTime;
  started_at: ISODateTime | null;
  finished_at: ISODateTime | null;
  duration_ms: number | null;
  last_error: string | null;
  result: Record<string, unknown>;
  created_at: ISODateTime;
}

export interface JobQueueStats {
  pending: number;
  running: number;
  succeeded: number;
  failed: number;
  dead: number;
  cancelled: number;
  registered_kinds: string[];
  worker_running: boolean;
}

// -------------------------------------------------------- image scanning

export interface ImageScan {
  id: string;
  reference: string;
  digest: string | null;
  scanner: string;
  status: 'pending' | 'running' | 'completed' | 'failed' | 'unavailable';
  status_message: string | null;
  critical_count: number;
  high_count: number;
  medium_count: number;
  low_count: number;
  unknown_count: number;
  total_count: number;
  worst_severity: string;
  vulnerabilities: Array<Record<string, unknown>>;
  scanned_at: ISODateTime | null;
  created_at: ISODateTime;
}

// ----------------------------------------------------------- engagements

export type EngagementStatus =
  | 'draft'
  | 'scoping'
  | 'active'
  | 'reporting'
  | 'complete'
  | 'cancelled';

export type Methodology = 'black_box' | 'grey_box' | 'white_box';

export interface Target {
  id: string;
  engagement_id: string;
  identifier: string;
  kind: string;
  description: string | null;
  criticality: 'critical' | 'high' | 'medium' | 'low';
  lab_id: string | null;
  in_scope: boolean;
  created_at: ISODateTime;
}

export interface Engagement {
  id: string;
  slug: string;
  name: string;
  client_name: string | null;
  description: string | null;
  status: EngagementStatus;
  kind: string;
  methodology: Methodology;
  scope_in: string[];
  scope_out: string[];
  rules_of_engagement: string | null;
  starts_on: string | null;
  ends_on: string | null;
  owner_id: string;
  targets: Target[];
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface EngagementInput {
  name: string;
  slug?: string;
  client_name?: string | null;
  description?: string | null;
  kind?: string;
  methodology?: Methodology;
  scope_in?: string[];
  scope_out?: string[];
  rules_of_engagement?: string | null;
  starts_on?: string | null;
  ends_on?: string | null;
}

export interface EngagementStatistics {
  total_findings: number;
  open_findings: number;
  by_severity: Record<string, number>;
  by_status: Record<string, number>;
  targets: number;
  /** Weighted so one critical is not washed out by many informational findings. */
  risk_score: number;
  highest_severity: string;
}

// -------------------------------------------------------------- findings

export type Severity = 'critical' | 'high' | 'medium' | 'low' | 'info';

export type FindingStatus =
  | 'open'
  | 'confirmed'
  | 'remediated'
  | 'accepted_risk'
  | 'false_positive'
  | 'duplicate';

export interface Evidence {
  id: string;
  finding_id: string;
  kind: 'screenshot' | 'pcap' | 'log' | 'request_response' | 'command_output' | 'file' | 'note';
  caption: string | null;
  content: string | null;
  content_language: string | null;
  storage_object_id: string | null;
  position: number;
  checksum_sha256: string | null;
  created_at: ISODateTime;
}

export interface Finding {
  id: string;
  engagement_id: string;
  /** Sequential per engagement (F-001, F-002) — what a report references. */
  reference: string;
  title: string;
  severity: Severity;
  cvss_vector: string | null;
  cvss_score: number | null;
  status: FindingStatus;
  summary: string | null;
  description: string | null;
  reproduction: string | null;
  impact: string | null;
  remediation: string | null;
  cwe_ids: string[];
  cve_ids: string[];
  owasp_categories: string[];
  references: string[];
  affected_components: string[];
  target_id: string | null;
  lab_id: string | null;
  discovered_by_id: string | null;
  discovered_at: ISODateTime | null;
  remediated_at: ISODateTime | null;
  retested_at: ISODateTime | null;
  retest_result: 'passed' | 'failed' | null;
  evidence: Evidence[];
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface FindingInput {
  title: string;
  severity?: Severity;
  cvss_vector?: string | null;
  status?: FindingStatus;
  summary?: string | null;
  description?: string | null;
  reproduction?: string | null;
  impact?: string | null;
  remediation?: string | null;
  cwe_ids?: string[];
  cve_ids?: string[];
  owasp_categories?: string[];
  references?: string[];
  affected_components?: string[];
  target_id?: string | null;
  lab_id?: string | null;
  template_id?: string | null;
}

export interface FindingTemplate {
  id: string;
  slug: string;
  title: string;
  severity: Severity;
  cvss_vector: string | null;
  category: string;
  summary: string | null;
  description: string | null;
  impact: string | null;
  remediation: string | null;
  cwe_ids: string[];
  owasp_categories: string[];
  references: string[];
  is_builtin: boolean;
  usage_count: number;
}

export interface CvssResult {
  vector: string;
  score: number;
  severity: Severity;
}

// ------------------------------------------------------------- integrity

export interface AuditChainVerification {
  valid: boolean;
  checked: number;
  detail: string;
  head_sequence: number | null;
  head_hash: string | null;
  broken_at_sequence: number | null;
  broken_entry_id: string | null;
}

export interface SessionPolicy {
  idle_timeout_seconds: number;
  absolute_timeout_seconds: number;
  max_concurrent_sessions: number;
  mfa_required_globally: boolean;
  mfa_enforce_for_admins: boolean;
  sso_enabled: boolean;
}

// ============================================================== CONTROL
//
// Types for the control surfaces exposed in the browser UI.

export interface ApiKeyResponse {
  id: string;
  name: string;
  /** Visible prefix, for identifying a key without revealing it. */
  prefix: string;
  scopes: string[];
  last_used_at: ISODateTime | null;
  expires_at: ISODateTime | null;
  revoked_at: ISODateTime | null;
  created_at: ISODateTime;
}

/** Returned exactly once, at creation. The secret is never retrievable again. */
export interface ApiKeyCreated extends ApiKeyResponse {
  key: string;
}

export interface ExecRequest {
  command: string[];
  working_dir?: string | null;
  user?: string | null;
  timeout_seconds?: number;
  environment?: Record<string, string>;
}

export interface ExecResult {
  container_id: string;
  exit_code: number;
  stdout: string;
  stderr: string;
  duration_ms: number;
  truncated: boolean;
}

export interface StorageStatus {
  backend: string;
  available: boolean;
  detail: string | null;
  bucket: string | null;
  endpoint: string | null;
}

/** One historical host-resource observation. */
export interface ResourceSample {
  id: string;
  cpu_percent: number;
  cpu_count: number;
  load_average_1m: number | null;
  memory_total_bytes: number;
  memory_used_bytes: number;
  memory_percent: number;
  swap_used_bytes: number;
  disk_total_bytes: number;
  disk_used_bytes: number;
  disk_percent: number;
  process_rss_bytes: number;
  containers_running: number;
  containers_total: number;
  labs_running: number;
  created_at: ISODateTime;
}

/** Alias — the API calls firewall entries "rules" on the network resource. */
export type NetworkRule = FirewallRule;

/** Alias — `ImageSummary` is the wire shape. */
export type ImageInfo = ImageSummary;

export interface PruneResult {
  removed: string[];
  reclaimed_bytes: number;
}

export interface PresignedUrl {
  url: string;
  expires_at: ISODateTime;
}

/** Registry search. `reachable: false` is a normal answer on an offline host. */
export interface RegistrySearchResult {
  name: string;
  description: string | null;
  stars: number;
  official: boolean;
  automated: boolean;
}

export interface RegistrySearchResponse {
  results: RegistrySearchResult[];
  reachable: boolean;
}

export interface RegistryTag {
  name: string;
  size_bytes: number;
  last_updated: string | null;
}

export interface RegistryTagsResponse {
  tags: RegistryTag[];
  reachable: boolean;
}
// =========================================================== challenges / CTF

export type FlagMode = 'static' | 'per_instance';

export interface Challenge {
  id: UUID;
  slug: string;
  name: string;
  description: string | null;
  category: string;
  difficulty: string;
  points: number;
  /** What a solve is worth right now — differs from `points` under dynamic scoring. */
  current_points: number;
  flag_mode: FlagMode;
  max_attempts: number;
  is_published: boolean;
  event_id: UUID | null;
  solves: number;
  /** This viewer's state, not global. */
  solved: boolean;
  attempts_used: number;
  created_at: ISODateTime;
}

export interface SubmissionResult {
  correct: boolean;
  already_solved: boolean;
  points_awarded: number;
  attempts_used: number;
  attempts_remaining: number | null;
  detail: string;
}

export interface Hint {
  id: UUID;
  cost: number;
  position: number;
  /** Present only once unlocked; absent, not null, otherwise. */
  body?: string | null;
  unlocked: boolean;
}

export interface ScoreboardEntry {
  rank: number;
  user_id: UUID;
  username: string;
  points: number;
  gross_points: number;
  hint_cost: number;
  solves: number;
  last_solve_at: ISODateTime | null;
}

export interface Scoreboard {
  event_id: UUID | null;
  /** True when the viewer is seeing a frozen board. */
  frozen: boolean;
  frozen_at: ISODateTime | null;
  generated_at: ISODateTime;
  entries: ScoreboardEntry[];
}

export interface CtfEvent {
  id: UUID;
  slug: string;
  name: string;
  description: string | null;
  starts_at: ISODateTime | null;
  ends_at: ISODateTime | null;
  freeze_at: ISODateTime | null;
  scoring_mode: 'static' | 'dynamic';
  scoreboard_mode: 'individual' | 'team';
  is_published: boolean;
  status: string;
  created_at: ISODateTime;
}

// =========================================================== exposure / workbench

export interface Exposure {
  id: UUID;
  lab_id: UUID;
  service_name: string;
  host_port: number;
  container_port: number;
  url: string;
  status: string;
  reason: string;
  expires_at: ISODateTime;
  created_at: ISODateTime;
  /** True until the lab restarts — a published port is fixed at create time. */
  restart_required?: boolean;
}

export interface WorkbenchResult {
  request: Record<string, unknown>;
  status_code: number;
  reachable: boolean;
  headers: Record<string, string>;
  body: string;
  body_bytes: number;
  truncated: boolean;
  stderr: string;
}

export interface SavedRequest {
  id: UUID;
  name: string;
  lab_id: UUID | null;
  service_name: string;
  method: string;
  port: number;
  path: string;
  headers: Record<string, string>;
  body: string | null;
  created_at: ISODateTime;
}

export interface PayloadEntry {
  id: UUID;
  category: string;
  name: string;
  payload: string;
  description: string | null;
  is_builtin: boolean;
}
