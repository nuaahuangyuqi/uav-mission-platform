import type { PlanGraph, PointENU, World, XY } from '../types';

export const FRAME_LIMIT = 2400;
const TRACK_LIMIT = 6000;
export type Tracks = Record<string, PointENU[]>;
type Counts = Record<string, number>;
type Coverage = { cells: XY[]; keys: Set<string>; sourceLength: number };

type TimelineFrame = {
  timestamp: number;
  elapsedSec: number;
  world: World;
  plan: PlanGraph | null;
  nodeRoutes: Tracks;
  trackCounts: Counts;
  coveredCellsPool?: XY[];
  coveredCellCount: number;
};
export type TimelineHistory = {
  frames: TimelineFrame[];
  tracks: Tracks;
  trackDropped: Counts;
  coverage: Coverage;
  playbackIndex: number | null;
};

const emptyCoverage = (): Coverage => ({ cells: [], keys: new Set(), sourceLength: 0 });
export function createTimeline(tracks: Tracks = {}): TimelineHistory {
  return { frames: [], tracks, trackDropped: Object.create(null), coverage: emptyCoverage(), playbackIndex: null };
}

function appendCoverage(previous: Coverage, cells?: XY[]): Coverage {
  if (!cells) return previous;
  // 服务端覆盖异常缩减时换一份池，之前的帧仍保留对旧池的引用。
  const pool = cells.length < previous.sourceLength ? emptyCoverage() : previous;
  for (const cell of cells) {
    const key = cell.join(',');
    if (pool.keys.has(key)) continue;
    pool.keys.add(key);
    pool.cells.push(cell);
  }
  pool.sourceLength = cells.length;
  return pool;
}

export function recordFrame(history: TimelineHistory, world: World, plan: PlanGraph | null, nodeRoutes: Tracks): TimelineHistory {
  let { tracks, trackDropped, playbackIndex } = history;
  const trackCounts: Counts = Object.create(null);
  for (const [id, trail] of Object.entries(tracks)) trackCounts[id] = trail.length + (trackDropped[id] ?? 0);
  for (const { drone_id: id, pose } of Object.values(world.drones)) {
    const trail = Object.hasOwn(tracks, id) ? tracks[id] : [];
    const last = trail.at(-1);
    if (last && Math.hypot(pose.x - last.x, pose.y - last.y, pose.z - last.z) <= .05) continue;
    if (tracks === history.tracks) tracks = Object.assign(Object.create(null) as Tracks, tracks);
    const clipped = Math.max(0, trail.length + 1 - TRACK_LIMIT);
    if (clipped) {
      if (trackDropped === history.trackDropped) trackDropped = Object.assign(Object.create(null) as Counts, trackDropped);
      trackDropped[id] = (trackDropped[id] ?? 0) + clipped;
    }
    tracks[id] = trail.slice(clipped);
    tracks[id].push(pose);
    trackCounts[id] = (trackCounts[id] ?? 0) + 1;
  }

  const { covered_cells: cells, ...blackboard } = world.blackboard ?? {};
  const coverage = appendCoverage(history.coverage, cells);
  const lightweightWorld = cells ? { ...world, blackboard } : world;
  const latest: TimelineFrame = { timestamp: world.timestamp, elapsedSec: world.elapsed_sec, world: lightweightWorld,
    plan, nodeRoutes, trackCounts, coveredCellsPool: cells ? coverage.cells : undefined, coveredCellCount: coverage.cells.length };
  let frames = history.frames;
  if (frames.length + 1 >= FRAME_LIMIT) {
    // 保留偶数下标及本次新帧，奇数下标回到前一个保留帧，避免降采样后跳到别的时段。
    frames = frames.filter((_, index) => index % 2 === 0);
    if (playbackIndex !== null) playbackIndex = Math.floor(playbackIndex / 2);
  }
  return { frames: [...frames, latest], tracks, trackDropped, coverage, playbackIndex };
}

export function seekFrame(history: TimelineHistory, index: number, { allowLive = true } = {}): TimelineHistory {
  const last = history.frames.length - 1;
  const playbackIndex = last < 0 || (allowLive && index >= last) ? null : Math.max(0, Math.min(last, Math.trunc(index)));
  return playbackIndex === history.playbackIndex ? history : { ...history, playbackIndex };
}

const coveredPrefixes = new WeakMap<XY[], { count: number; cells: XY[] }>();
export function restoreWorld(frame: TimelineFrame): World {
  const pool = frame.coveredCellsPool;
  if (!pool) return frame.world;
  // 相邻帧常共享同一覆盖前缀，每个池只缓存最近使用的切片。
  const count = frame.coveredCellCount;
  let prefix = coveredPrefixes.get(pool);
  if (prefix?.count !== count) {
    prefix = { count, cells: pool.slice(0, count) };
    coveredPrefixes.set(pool, prefix);
  }
  return { ...frame.world, blackboard: { ...frame.world.blackboard, covered_cells: prefix.cells } };
}

export function restoreTracks(frame: TimelineFrame, tracks: Tracks, dropped: Counts): Tracks {
  return Object.fromEntries(Object.entries(frame.trackCounts).map(([id, count]) =>
    [id, tracks[id].slice(0, Math.max(0, count - (dropped[id] ?? 0)))]));
}

export function frameAtOrAfter(frames: TimelineHistory['frames'], timestamp: number): number {
  let low = 0, high = frames.length;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (frames[middle].timestamp < timestamp) low = middle + 1;
    else high = middle;
  }
  return low;
}
