import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';

function loadStateModule(name) {
  const source = readFileSync(new URL('../src/state/' + name + '.ts', import.meta.url), 'utf8');
  const { outputText } = ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ES2022,
  } });
  return import('data:text/javascript,' + encodeURIComponent(outputText));
}
const { FRAME_LIMIT, createTimeline, frameAtOrAfter, recordFrame, restoreTracks, restoreWorld, seekFrame } =
  await loadStateModule('timelineHistory');
const { serializeReplayArchive, parseReplayArchive } = await loadStateModule('replayArchive');

const pose = x => ({ x, y: 0, z: 1 });
const world = (timestamp, cells, x = timestamp) => ({
  timestamp, elapsed_sec: timestamp / 2,
  drones: { uav: { drone_id: 'uav', status: 'EXECUTING', battery_pct: 90, pose: pose(x), payloads: [],
    active_node_id: null, active_cmd_id: null } },
  targets: {}, area_coverage_ratio: {}, partial_progress: {}, dynamic_nfz: [],
  ...(cells && { blackboard: { covered_cells: cells } }),
});

const firstPlan = { version: 1, nodes: {} };
const secondPlan = { version: 2, nodes: {} };
const routes = { node: [pose(1)] };
const secondRoutes = { node: [pose(2)] };
let history = createTimeline();
assert.equal(seekFrame(history, 0).playbackIndex, null);
history = recordFrame(history, world(1, [[0, 0]]), firstPlan, routes);
history = recordFrame(history, world(2, [[0, 0], [1, 0], [1, 0]]), secondPlan, secondRoutes);
assert.equal(history.playbackIndex, null);
history = seekFrame(history, 0);
const first = history.frames[0];
const second = history.frames[1];
history = recordFrame(history, world(3, [[1, 0], [0, 0], [2, 0]]), secondPlan, secondRoutes);
assert.equal(history.playbackIndex, 0);
assert.equal(history.frames[0], first);
assert.equal(first.plan, firstPlan);
assert.equal(first.nodeRoutes, routes);
assert.equal(first.elapsedSec, .5);
assert.equal(Object.hasOwn(first.world.blackboard, 'covered_cells'), false);
assert.equal(first.coveredCellsPool, second.coveredCellsPool);
assert.deepEqual(restoreWorld(first).blackboard.covered_cells, [[0, 0]]);
const cells = restoreWorld(second).blackboard.covered_cells;
assert.deepEqual(cells, [[0, 0], [1, 0]]);
assert.equal(restoreWorld(second).blackboard.covered_cells, cells);
assert.equal(restoreTracks(first, history.tracks, history.trackDropped).uav[0], history.tracks.uav[0]);
assert.equal(restoreTracks(first, history.tracks, history.trackDropped).uav.length, 1);
assert.equal(frameAtOrAfter(history.frames, 1.25), 1);
assert.equal(frameAtOrAfter(history.frames, 9), history.frames.length);
assert.equal(seekFrame(history, history.frames.length - 1).playbackIndex, null);
assert.equal(seekFrame(history, Infinity).playbackIndex, null);

history = recordFrame(history, world(4, [[9, 0]]), secondPlan, secondRoutes);
assert.deepEqual(restoreWorld(history.frames.at(-1)).blackboard.covered_cells, [[9, 0]]);
assert.deepEqual(restoreWorld(second).blackboard.covered_cells, [[0, 0], [1, 0]]);
assert.deepEqual(createTimeline().frames, []);

const restored = Array.from({ length: 6000 }, (_, index) => pose(index));
let clipped = recordFrame(createTimeline({ uav: restored }), world(0, undefined, 5999), null, {});
const beforeClip = clipped.frames[0];
clipped = recordFrame(clipped, world(1, undefined, 6000), null, {});
const restoredTrail = restoreTracks(beforeClip, clipped.tracks, clipped.trackDropped).uav;
assert.equal(clipped.tracks.uav.length, 6000);
assert.equal(clipped.trackDropped.uav, 1);
assert.equal(restoredTrail[0], restored[1]);
assert.equal(restoredTrail.at(-1), restored.at(-1));

let long = createTimeline();
const stationary = { drones: {} };
for (let i = 0; i < FRAME_LIMIT - 1; i++) {
  long = recordFrame(long, { ...stationary, timestamp: i, elapsed_sec: i }, null, {});
}
long = seekFrame(long, 101);
long = recordFrame(long, { ...stationary, timestamp: FRAME_LIMIT - 1, elapsed_sec: FRAME_LIMIT - 1 }, null, {});
assert.ok(long.frames.length < FRAME_LIMIT);
assert.equal(long.frames[0].timestamp, 0);
assert.equal(long.frames.at(-1).timestamp, FRAME_LIMIT - 1);
assert.equal(long.playbackIndex, 50);
assert.equal(long.frames[long.playbackIndex].timestamp, 100);

console.log('时间线断言通过：记录与定位、共享切片、覆盖重置、轨迹裁剪、2:1 降采样与实时模式。');

const polygon = [[0, 0], [4, 0], [0, 4]];
const frame = { mode: 'indoor', geo_origin: null, geofence_polygon: polygon, no_fly_zones: [], min_alt: 0, max_alt: 50 };
const obstacles = [{ obstacle_id: 'wall', name: '障碍物', polygon, height: 2 }];
const items = [{ item_id: 'point', kind: 'point', geometry: [pose(3)] }];
const allEvents = Array.from({ length: 201 }, (_, index) => ({
  event_id: String(index), timestamp: index / 100, event_type: 'TARGET_DETECTED', source: 'monitor', severity: 'INFO', payload: {},
}));
const log = { state: 'EXECUTING', failure_reason: null, finished: false, droneIds: ['uav'] };
const input = { timeline: history, allEvents, runId: 'run-offline', log, savedAt: '2026-11-30T02:30:00.000Z',
  frame, obstacles, items, clockMode: 'sim', mapName: '实验场' };
const json = archive => JSON.parse(JSON.stringify(archive));
const archive = json(serializeReplayArchive(input));
assert.equal(archive.plans.length, 2);
assert.equal(archive.node_routes_pool.length, 2);
assert.equal(archive.covered_pools.length, 2);
assert.equal(Object.hasOwn(archive.frames[0].world.blackboard, 'covered_cells'), false);
const replay = parseReplayArchive(archive);
const [a, b, c, d] = replay.timeline.frames;
assert.equal(b.plan, c.plan);
assert.equal(b.nodeRoutes, c.nodeRoutes);
assert.equal(a.coveredCellsPool, c.coveredCellsPool);
assert.notEqual(c.coveredCellsPool, d.coveredCellsPool);
assert.deepEqual(restoreWorld(b).blackboard.covered_cells, [[0, 0], [1, 0]]);
assert.deepEqual(restoreWorld(d).blackboard.covered_cells, [[9, 0]]);
assert.deepEqual([replay.runId, replay.log, replay.frame, replay.obstacles, replay.items, replay.clockMode, replay.mapName, replay.events],
  [input.runId, log, frame, obstacles, items, 'sim', '实验场', allEvents]);
assert.equal(replay.timeline.playbackIndex, 3);
const offline = { allowLive: false };
assert.equal(seekFrame(replay.timeline, -4, offline).playbackIndex, 0);
assert.equal(seekFrame(replay.timeline, Infinity, offline).playbackIndex, 3);
const clippedArchive = parseReplayArchive(json(serializeReplayArchive({ ...input, timeline: clipped }))).timeline;
assert.equal(clippedArchive.trackDropped.uav, 1);
assert.deepEqual(restoreTracks(clippedArchive.frames[0], clippedArchive.tracks, clippedArchive.trackDropped).uav, restoredTrail);
assert.throws(() => parseReplayArchive({ ...archive, schema_version: 2 }), /仅支持版本 1/);
assert.throws(() => parseReplayArchive({ ...archive, frames: [] }), /缺少有效的历史帧/);
for (const key of ['plan_index', 'node_routes_index', 'covered_pool_index']) {
  assert.throws(() => parseReplayArchive({ ...archive, frames: [{ ...archive.frames[0], [key]: 999 }] }), /共享池索引越界/);
}
assert.throws(() => parseReplayArchive({ ...archive, obstacles: [{ ...obstacles[0], polygon: [[1, '坏值']] }] }), /障碍物或任务项格式错误/);

console.log('回放档案断言通过：JSON 往返、共享池与轨迹偏移还原、全量事件、离线末帧钳位和损坏结构校验。');
