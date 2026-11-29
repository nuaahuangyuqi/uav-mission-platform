import type { ClockMode, Frame, Obstacle, PlanGraph, PointENU, RunState, SpatialTaskItem, SystemEvent, World, XY } from '../types';
import type { TimelineHistory, Tracks } from './timelineHistory';

type ArchiveLog = RunState & { droneIds?: string[] };
type ReplayContext = { frame: Frame; obstacles: Obstacle[]; items: SpatialTaskItem[]; clockMode?: ClockMode; mapName?: string };
type ArchiveFrame = {
  timestamp: number;
  elapsed_sec: number;
  world: World;
  plan_index: number | null;
  node_routes_index: number;
  track_counts: Record<string, number>;
  covered_pool_index: number | null;
  covered_cell_count: number;
};
export type ReplayArchiveV1 = {
  schema_version: 1;
  saved_at: string;
  run_id: string;
  run_state: ArchiveLog;
  clock_mode?: ClockMode;
  map_name?: string;
  frame: Frame;
  obstacles: Obstacle[];
  items: SpatialTaskItem[];
  tracks: Tracks;
  track_dropped: Record<string, number>;
  covered_pools: XY[][];
  plans: PlanGraph[];
  node_routes_pool: Tracks[];
  events: SystemEvent[];
  frames: ArchiveFrame[];
};
type ReplayInput = ReplayContext & { timeline: TimelineHistory; allEvents: SystemEvent[]; runId: string; log: ArchiveLog; savedAt: string };
type ParsedReplay = ReplayContext & { timeline: TimelineHistory; events: SystemEvent[]; runId: string; log: ArchiveLog };

function poolIndex<T>(indices: Map<T, number>, value: T): number {
  const existing = indices.get(value);
  if (existing !== undefined) return existing;
  const index = indices.size;
  indices.set(value, index);
  return index;
}

export function serializeReplayArchive(input: ReplayInput): ReplayArchiveV1 {
  const { timeline, allEvents, runId, log, savedAt, frame, obstacles, items, clockMode, mapName } = input;
  if (!timeline.frames.length) throw new Error('当前没有可保存的回看帧。');
  const { state, failure_reason, finished, validation, droneIds } = log;
  const plans = new Map<PlanGraph, number>();
  const routes = new Map<Tracks, number>();
  const coverage = new Map<XY[], number>();
  // 按引用为共享对象编号，帧只记录编号和截止长度。
  const frames: ArchiveFrame[] = timeline.frames.map(entry => ({
    timestamp: entry.timestamp, elapsed_sec: entry.elapsedSec, world: entry.world,
    plan_index: entry.plan ? poolIndex(plans, entry.plan) : null,
    node_routes_index: poolIndex(routes, entry.nodeRoutes), track_counts: entry.trackCounts,
    covered_pool_index: entry.coveredCellsPool ? poolIndex(coverage, entry.coveredCellsPool) : null,
    covered_cell_count: entry.coveredCellsPool ? entry.coveredCellCount : 0,
  }));
  return {
    schema_version: 1, saved_at: savedAt, run_id: runId,
    run_state: { state, failure_reason, finished, validation, droneIds }, clock_mode: clockMode, map_name: mapName,
    frame, obstacles, items, tracks: timeline.tracks, track_dropped: timeline.trackDropped,
    covered_pools: [...coverage.keys()], plans: [...plans.keys()], node_routes_pool: [...routes.keys()],
    events: allEvents, frames,
  };
}

type JsonObject = Record<string, unknown>;
const object = (value: unknown): value is JsonObject => !!value && typeof value === 'object' && !Array.isArray(value);
const string = (value: unknown): value is string => typeof value === 'string';
const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
const count = (value: unknown): value is number => finite(value) && Number.isSafeInteger(value) && value >= 0;
const boolean = (value: unknown): value is boolean => typeof value === 'boolean';
const nullable = <T>(value: unknown, check: (entry: unknown) => entry is T): value is T | null => value === null || check(value);
const optional = <T>(value: unknown, check: (entry: unknown) => entry is T): value is T | undefined => value === undefined || check(value);
const list = <T>(value: unknown, check: (entry: unknown) => entry is T): value is T[] => Array.isArray(value) && value.every(check);
const dictionary = <T>(value: unknown, check: (entry: unknown) => entry is T): value is Record<string, T> =>
  object(value) && Object.values(value).every(check);
const strings = (value: unknown): value is string[] => list(value, string);
const xy = (value: unknown): value is XY => Array.isArray(value) && value.length === 2 && finite(value[0]) && finite(value[1]);
const polygon = (value: unknown): value is XY[] => list(value, xy);
const point = (value: unknown): value is PointENU => object(value) && finite(value.x) && finite(value.y) && finite(value.z) &&
  (value.yaw === undefined || nullable(value.yaw, finite));
const points = (value: unknown): value is PointENU[] => list(value, point);
const tracks = (value: unknown): value is Tracks => dictionary(value, points);
const indexIn = (value: unknown, pool: unknown[]): value is number => count(value) && value < pool.length;
const transform = (value: unknown): boolean => value == null || object(value) &&
  finite(value.offset_x) && finite(value.offset_y) && finite(value.offset_z) && finite(value.yaw_offset);

function isFrame(value: unknown): value is Frame {
  return object(value) && (value.mode === 'indoor' || value.mode === 'outdoor') &&
    (value.geo_origin === null ? value.mode === 'indoor' : object(value.geo_origin) &&
      finite(value.geo_origin.lat) && finite(value.geo_origin.lon) && finite(value.geo_origin.alt_amsl)) &&
    transform(value.fleet_transform) && transform(value.mocap_transform) &&
    polygon(value.geofence_polygon) && list(value.no_fly_zones, polygon) &&
    finite(value.min_alt) && finite(value.max_alt) && value.min_alt <= value.max_alt;
}
function isObstacle(value: unknown): value is Obstacle {
  return object(value) && string(value.obstacle_id) && string(value.name) && polygon(value.polygon) &&
    (value.height === undefined || nullable(value.height, finite));
}
function isItem(value: unknown): value is SpatialTaskItem {
  return object(value) && string(value.item_id) && string(value.kind) &&
    ['area', 'corridor', 'point', 'depot', 'dynamic_target'].includes(value.kind) && points(value.geometry) &&
    optional(value.priority, finite) && optional(value.required_payloads, strings) && optional(value.dependencies, strings) &&
    optional(value.metadata, object);
}
function isLog(value: unknown): value is ArchiveLog {
  if (!object(value) || !string(value.state) || !nullable(value.failure_reason, string) ||
    !optional(value.finished, boolean) || !optional(value.droneIds, strings)) return false;
  const check = value.validation;
  if (check == null) return true;
  if (!object(check)) return false;
  const mission = check.mission;
  return boolean(check.ok) &&
    Array.isArray(check.issues) && check.issues.every(issue =>
      object(issue) && string(issue.code) && string(issue.location) && string(issue.message)) &&
    object(check.skill_mapping) && Object.values(check.skill_mapping).every(entry => dictionary(entry, string)) &&
    (mission == null || object(mission) && isFrame(mission.frame) && list(mission.items, isItem) && strings(mission.assigned_drone_ids));
}
function isEvent(value: unknown): value is SystemEvent {
  return object(value) && string(value.event_id) && string(value.event_type) && string(value.source) &&
    finite(value.timestamp) && (value.severity === 'INFO' || value.severity === 'WARN' || value.severity === 'CRITICAL') &&
    object(value.payload) && optional(value.trigger_replan, boolean);
}
function isPlan(value: unknown): value is PlanGraph {
  return object(value) && count(value.version) && object(value.nodes) && optional(value.waypoints, tracks) &&
    Object.values(value.nodes).every(node => object(node) && string(node.node_id) && string(node.status) &&
      nullable(node.drone_id, string) && nullable(node.skill_name, string) && nullable(node.item_id, string) &&
      finite(node.progress) && strings(node.depends_on) && optional(node.skill_params, object) &&
      (node.loop_target_node_id === undefined || nullable(node.loop_target_node_id, string)));
}
function isWorld(value: unknown): value is World {
  if (!object(value) || !finite(value.timestamp) || !finite(value.elapsed_sec) ||
    !object(value.drones) || !object(value.targets) || !dictionary(value.area_coverage_ratio, finite) ||
    !list(value.dynamic_nfz, polygon) || !object(value.partial_progress)) return false;
  const board = value.blackboard;
  return (board === undefined || object(board) && !Object.hasOwn(board, 'covered_cells') &&
    optional(board.coverage_cell_size_m, finite) &&
    (board.camera_footprints === undefined || dictionary(board.camera_footprints, polygon)) &&
    (board.visual_coverage_ratio === undefined || finite(board.visual_coverage_ratio) || dictionary(board.visual_coverage_ratio, finite))) &&
    Object.values(value.drones).every(drone => object(drone) && string(drone.drone_id) && string(drone.status) &&
      point(drone.pose) && finite(drone.battery_pct) && strings(drone.payloads) && optional(drone.capabilities, strings) &&
      nullable(drone.active_node_id, string) && nullable(drone.active_cmd_id, string) &&
      (drone.home_pose === undefined || nullable(drone.home_pose, point))) &&
    Object.values(value.targets).every(target => object(target) && string(target.target_id) && string(target.label) &&
      point(target.pose) && boolean(target.confirmed) && finite(target.confidence) &&
      string(target.discovered_by) && finite(target.timestamp)) &&
    Object.values(value.partial_progress).every(progress =>
      object(progress) && count(progress.completed_steps) && count(progress.total_steps));
}
function requireField(condition: unknown, field: string): asserts condition {
  if (!condition) throw new Error('回放文件无效：' + field + '。');
}

export function parseReplayArchive(raw: unknown): ParsedReplay {
  requireField(object(raw), '顶层必须是 JSON 对象');
  requireField(raw.schema_version === 1, '仅支持版本 1');
  const { saved_at, run_id, run_state, clock_mode, map_name, frame, obstacles, items, events,
    covered_pools, plans, node_routes_pool, track_dropped } = raw;
  const trailPool = raw.tracks;
  requireField(string(saved_at) && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/.test(saved_at) &&
    finite(Date.parse(saved_at)), '保存时间格式错误');
  requireField(string(run_id) && run_id.trim() && isLog(run_state), '运行编号或状态格式错误');
  requireField((clock_mode === undefined || clock_mode === 'sim' || clock_mode === 'realtime') && optional(map_name, string),
    '时钟模式或地图名称格式错误');
  requireField(isFrame(frame) && list(obstacles, isObstacle) && list(items, isItem), '场地、障碍物或任务项格式错误');
  requireField(tracks(trailPool) && dictionary(track_dropped, count), '轨迹池或裁剪偏移格式错误');
  requireField(list(covered_pools, polygon) && list(plans, isPlan) && list(node_routes_pool, tracks), '共享对象池格式错误');
  requireField(list(events, isEvent), '事件格式错误');
  requireField(list(raw.frames, object) && raw.frames.length > 0, '缺少有效的历史帧');
  const dropped: Record<string, number> = Object.assign(Object.create(null), track_dropped);

  let previousTimestamp = -Infinity;
  let cells: XY[] = [];
  const frames = raw.frames.map((entry, index): TimelineHistory['frames'][number] => {
    const label = '第 ' + (index + 1) + ' 帧';
    const { timestamp, elapsed_sec, world, plan_index, node_routes_index, track_counts, covered_pool_index, covered_cell_count } = entry;
    requireField(isWorld(world) && finite(timestamp) && timestamp === world.timestamp && timestamp >= previousTimestamp &&
      finite(elapsed_sec) && elapsed_sec === world.elapsed_sec, label + '的世界快照或时间格式错误');
    requireField((plan_index === null || indexIn(plan_index, plans)) && indexIn(node_routes_index, node_routes_pool) &&
      (covered_pool_index === null || indexIn(covered_pool_index, covered_pools)), label + '的共享池索引越界或无效');
    const coveredCellsPool = covered_pool_index === null ? undefined : covered_pools[covered_pool_index];
    requireField(count(covered_cell_count) && covered_cell_count <= (coveredCellsPool?.length ?? 0), label + '的覆盖格数量无效');
    requireField(dictionary(track_counts, count) && Object.entries(track_counts).every(([id, length]) =>
      Object.hasOwn(trailPool, id) && length <= trailPool[id].length + (dropped[id] ?? 0)), label + '的轨迹截止长度无效');
    previousTimestamp = timestamp;
    if (coveredCellsPool) cells = coveredCellsPool;
    return {
      timestamp, elapsedSec: elapsed_sec, world, plan: plan_index === null ? null : plans[plan_index],
      nodeRoutes: node_routes_pool[node_routes_index], trackCounts: track_counts, coveredCellsPool, coveredCellCount: covered_cell_count,
    };
  });
  // 还原每一帧的共享引用，同时把最近一次覆盖池挂回时间线。
  const timeline: TimelineHistory = {
    frames, tracks: trailPool, trackDropped: dropped, playbackIndex: frames.length - 1,
    coverage: { cells, keys: new Set(cells.map(cell => cell.join(','))), sourceLength: cells.length },
  };
  return { timeline, events, runId: run_id, log: run_state, frame, obstacles, items, clockMode: clock_mode, mapName: map_name };
}
