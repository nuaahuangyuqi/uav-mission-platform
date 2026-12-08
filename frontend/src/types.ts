import type { RJSFSchema } from '@rjsf/utils';

export type PointENU = { x: number; y: number; z: number; yaw?: number | null };
export type Point = PointENU;
export type XY = [number, number];
export type Origin = { lat: number; lon: number; alt_amsl: number };
export type FleetTransform = { offset_x: number; offset_y: number; offset_z: number; yaw_offset: number };
export type Frame = {
  mode: 'indoor' | 'outdoor';
  geo_origin: Origin | null;
  mocap_transform?: FleetTransform | null;
  fleet_transform?: FleetTransform | null;
  geofence_polygon: XY[];
  no_fly_zones: XY[][];
  min_alt: number;
  max_alt: number;
};
export type Obstacle = { obstacle_id: string; name: string; polygon: XY[]; height?: number | null };
export type ExternalMap = { map_id: string; name: string; description: string; frame: Frame; obstacles: Obstacle[] };
export type SpatialTaskItem = {
  item_id: string; kind: 'area' | 'corridor' | 'point' | 'depot' | 'dynamic_target';
  geometry: PointENU[]; priority?: number; required_payloads?: string[]; dependencies?: string[];
  metadata?: Config & { native_skill?: string; skill_params?: Config };
};
export type Plugin = {
  id: string;
  name: string;
  description: string;
  supported_modes: Frame['mode'][];
  supported_tasks?: string[];
  config_json_schema: RJSFSchema;
};
export type Category = 'task' | 'planner' | 'monitor' | 'skill' | 'drone';
export type PluginGroups = Record<Category, Plugin[]>;
export type Config = Record<string, unknown>;
export type Selection = { plugin_id: string; config: Config };
export type Drone = {
  drone_id: string; status: string; battery_pct: number; pose: PointENU; payloads: string[];
  active_node_id: string | null; active_cmd_id: string | null;
  manual_standby?: boolean;
  capabilities?: string[]; adapter_type?: string; home_pose?: PointENU | null;
};
export type DroneConnectSpec = {
  drone_id: string; plugin_id?: string; config?: Config;
};
export type DiscoveredDrone = {
  plugin_id: string; plugin_name: string; suggested_drone_id: string;
  endpoint: string; config: Config; summary: string; details: Config;
};
export type ConnectRequest = {
  drones?: DroneConnectSpec[]; drone_ids?: string[]; plugin_id?: string; config?: Config;
  replace?: boolean; activate?: boolean; auth_status?: 'PENDING';
};
export type FleetEntry = {
  drone_id: string; plugin_id: string; config_summary: Config;
  connection_status: 'CONNECTED' | 'DISCONNECTED' | 'OFFLINE';
  auth_status: 'PENDING' | 'AUTHENTICATED' | 'REJECTED'; auth_note: string | null;
  auth_method: string | null; updated_at: number | null; authenticated_at: number | null;
  display_status: 'CONNECTED_INACTIVE' | 'ACTIVE_IDLE' | 'ACTIVE_FLYING' | 'OFFLINE' | 'FAULT' | 'REJECTED';
  activated: boolean; telemetry: Drone | null; capabilities: string[]; payloads: string[];
  manual_control_supported: boolean; single_command_supported?: boolean;
  priority_land_supported?: boolean; default_manual_takeoff_altitude_m?: number;
};
export type SingleCommand = {
  cmd_id: string; skill_name: string; status: 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'PREEMPTED';
  progress: number; error: string | null;
};
export type ControlFrame = { forward_mps: number; right_mps: number; up_mps: number; yaw_rate_rps: number };
export type ClockMode = 'sim' | 'realtime';
export type Health = {
  status: 'ok' | 'degraded'; clock_mode: ClockMode; online_drones: number; total_drones: number;
  active_run_id: string | null; loaded_plugins: number;
  plugin_errors: { path: string; plugin_id: string | null; error: string }[];
};
export type DroneCameraInfo = {
  width: number; height: number; hfov_deg: number; vfov_deg: number; pitch_deg: number; timestamp: number;
};
export type RecoveryAction = 'standby' | 'RTL';
export type Target = {
  target_id: string; label: string; pose: PointENU; confirmed: boolean; confidence: number;
  discovered_by: string; timestamp: number;
};
export type World = {
  timestamp: number; elapsed_sec: number; drones: Record<string, Drone>; targets: Record<string, Target>;
  area_coverage_ratio: Record<string, number>; dynamic_nfz: XY[][];
  partial_progress: Record<string, { completed_steps: number; total_steps: number }>;
  blackboard?: {
    camera_footprints?: Record<string, XY[]>;
    covered_cells?: XY[];
    coverage_cell_size_m?: number;
    visual_coverage_ratio?: Record<string, number> | number;
  };
};
export type PlanNode = {
  node_id: string; drone_id: string | null; status: string; progress: number; skill_name: string | null;
  item_id: string | null; depends_on: string[];
  node_type?: 'SKILL' | 'SYNC_BARRIER'; skill_params?: Config;
  loop_target_node_id?: string | null; repeat_in_loop?: boolean;
};
export type PlanGraph = { version: number; nodes: Record<string, PlanNode>; waypoints?: Record<string, PointENU[]> };
export type Issue = { code: string; location: string; message: string };
export type Validation = { ok: boolean; issues: Issue[]; skill_mapping: Record<string, Record<string, string>>;
  mission?: { frame: Frame; items: SpatialTaskItem[]; assigned_drone_ids: string[] } | null };
export type RunState = { state: string; failure_reason: string | null; finished?: boolean; validation?: Validation | null };
export type MissionStatus = RunState & { run_id: string; active_graph: PlanGraph | null };
export type SystemEvent = {
  event_id: string; event_type: string; source: string; timestamp: number;
  severity: 'INFO' | 'WARN' | 'CRITICAL'; payload: Config; trigger_replan?: boolean;
};
export type Stream = (
  | { type: 'world_snapshot'; data: World }
  | { type: 'plan_graph'; data: PlanGraph }
  | { type: 'event'; data: SystemEvent }
  | { type: 'log'; data: RunState }
) & { timestamp: number };
export type MissionRequest = {
  frame?: Frame; drone_ids: string[]; items: SpatialTaskItem[];
  task_plugin_id: string; task_config: Config; planner_plugin_id: string; planner_config: Config; monitors: Selection[];
};
