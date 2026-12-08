import type { Frame, Origin, PointENU, XY } from '../types';
import type { EntitySelection, MapSceneSnapshot } from './types';

export const DEFAULT_ORIGIN: Origin = { lon: 118.789846, lat: 31.938635, alt_amsl: 0 };
export const DRONE_FOOTPRINT_M = 0.30;
export const originOf = (scene?: MapSceneSnapshot) => scene?.frame.geo_origin ?? DEFAULT_ORIGIN;
export const ground = { floor: 0, solid: .01, grid: .03, task: .05, coverage: .09, fence: .13, footprint: .16 };
export const flatPoints = (points: XY[], z = 0): PointENU[] => points.map(([x, y]) => ({ x, y, z }));
export const entityKey = (kind: EntitySelection['kind'], id: string) => kind + ':' + id;
export type Shape = {
  key: string; points: PointENU[]; color: string; dash?: boolean; polygon?: boolean;
  height?: number; label?: string; selection?: EntitySelection; fillOnly?: boolean;
  outline?: boolean; opacity?: number; width?: number;
};

const emptyCoverage: Shape[] = [];

export function createCoverageCache() {
  let previous: { frame: Frame; size: number; cells: XY[]; shapes: Shape[] } | undefined;
  return (scene: MapSceneSnapshot): Shape[] => {
    const cells = scene.coverage?.covered_cells;
    const size = scene.coverage?.coverage_cell_size_m ?? 0;
    if (!scene.layers.coverage || !cells?.length || size <= 0) {
      previous = undefined;
      return emptyCoverage;
    }
    // WS 快照会重新反序列化数组。长度相等时逐点核对，避免同长度的新覆盖被误判为旧数据。
    if (previous?.frame === scene.frame && previous.size === size && (previous.cells === cells ||
      previous.cells.length === cells.length && cells.every(([x, y], i) => {
        const old = previous!.cells[i];
        return old[0] === x && old[1] === y;
      }))) {
      previous.cells = cells;
      return previous.shapes;
    }
    const rows = new Map<number, number[]>();
    for (const [x, y] of cells) {
      const column = Math.floor(x / size + 1e-6), row = Math.floor(y / size + 1e-6);
      const columns = rows.get(row);
      if (columns) columns.push(column);
      else rows.set(row, [column]);
    }
    const shapes: Shape[] = [];
    // 相邻格子合并成矩形，只有覆盖数据或场地变化时才重新排序。
    for (const [row, columns] of rows) {
      columns.sort((a, b) => a - b);
      for (let index = 0; index < columns.length; index++) {
        const first = columns[index];
        while (index + 1 < columns.length && columns[index + 1] <= columns[index] + 1) index++;
        const x1 = first * size, x2 = (columns[index] + 1) * size;
        const y1 = row * size, y2 = (row + 1) * size;
        shapes.push({ key: 'covered-' + row + ':' + first, color: '#43e6a7', polygon: true, fillOnly: true,
          points: flatPoints([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], ground.coverage) });
      }
    }
    previous = { frame: scene.frame, size, cells, shapes };
    return shapes;
  };
}

function addCameraFootprints(scene: MapSceneSnapshot, shapes: Shape[]) {
  const coverage = scene.coverage;
  if (!coverage) return;
  for (const drone of scene.drones) {
    const polygon = coverage.camera_footprints?.[drone.drone_id];
    if (polygon && polygon.length >= 3 && drone.status !== 'OFFLINE' && drone.pose.z > 0) {
      shapes.push({ key: 'footprint-' + drone.drone_id, color: '#80d8ff', polygon: true, dash: true,
        points: flatPoints(polygon, ground.footprint) });
    }
  }
}

export function sceneShapes(scene: MapSceneSnapshot, covered: Shape[] = emptyCoverage): Shape[] {
  const { frame, layers } = scene;
  const shapes: Shape[] = [];
  if (layers.fence && frame.geofence_polygon.length >= 3) {
    shapes.push({ key: 'site-floor', points: flatPoints(frame.geofence_polygon, ground.floor), polygon: true,
      fillOnly: true, color: scene.theme === 'light' ? '#7b929b' : '#506574', opacity: .22 });
  }
  if (layers.items) for (const item of scene.items) {
    if (item.kind !== 'area') continue;
    shapes.push({ key: entityKey('item', item.item_id), polygon: true,
      points: item.geometry.map(point => ({ ...point, z: ground.task })), color: '#40e2cf',
      label: item.item_id, selection: { id: item.item_id, kind: 'item' } });
  }
  if (layers.coverage) shapes.push(...covered);
  if (layers.fence && frame.geofence_polygon.length > 1) {
    const points = flatPoints(frame.geofence_polygon, ground.fence);
    shapes.push({ key: 'fence', points: [...points, points[0]], color: '#f4c477', dash: true });
  }
  if (layers.coverage) addCameraFootprints(scene, shapes);
  if (layers.obstacles) {
    const known = new Set(scene.obstacles.map(obstacle => JSON.stringify(obstacle.polygon)));
    for (const [index, polygon] of frame.no_fly_zones.entries()) {
      if (known.has(JSON.stringify(polygon))) continue;
      shapes.push({ key: 'static-zone-' + index, points: flatPoints(polygon, ground.solid), color: '#fa7651', polygon: true, height: 6, outline: true });
    }
    for (const [index, polygon] of scene.dynamicNfz.entries()) {
      shapes.push({ key: 'dynamic-zone-' + index, points: flatPoints(polygon, ground.solid), color: '#ff9b58', polygon: true, height: 10, outline: true });
    }
    for (const obstacle of scene.obstacles) {
      shapes.push({ key: entityKey('obstacle', obstacle.obstacle_id), points: flatPoints(obstacle.polygon, ground.solid), color: '#ee616d',
        polygon: true, height: obstacle.height ?? undefined, outline: true, selection: { id: obstacle.obstacle_id, kind: 'obstacle' } });
    }
  }
  if (layers.items) for (const item of scene.items) {
    if (item.kind === 'area') continue;
    shapes.push({ key: entityKey('item', item.item_id), points: item.geometry,
      color: item.kind === 'corridor' ? '#6caaff' : '#ffc26a',
      label: item.item_id, selection: { id: item.item_id, kind: 'item' } });
  }
  if (layers.plan && scene.plan?.waypoints) {
    const { nodes, waypoints } = scene.plan;
    for (const [id, points] of Object.entries(waypoints)) {
      if (!points.length) continue;
      // 重规划后节点字典的顺序不等于同机执行顺序，只连接图上直接相邻的航段。
      const node = nodes[id];
      const parent = node?.depends_on.find(key => nodes[key]?.drone_id === node.drone_id && waypoints[key]?.length);
      const previous = parent ? waypoints[parent].at(-1) : undefined;
      shapes.push({ key: 'plan-' + id, points: previous ? [previous, ...points] : points, color: '#54baff', dash: true });
    }
  }
  if (scene.selectedRoute?.length) shapes.push({ key: 'selected-node-route', points: scene.selectedRoute, color: '#ffda79', width: 4 });
  if (scene.controlTarget) {
    const { point, from } = scene.controlTarget;
    const distance = Math.hypot(point.x - from.x, point.y - from.y).toFixed(1);
    shapes.push({ key: 'control-target-guide', points: [from, point], color: '#55dfd6', dash: true, width: 2 });
    shapes.push({ key: 'control-target-point', points: [point], color: '#55dfd6', label: '目标 · ' + distance + ' m' });
  }
  if (layers.tracks) for (const [id, points] of Object.entries(scene.tracks)) {
    if (points.length > 1) shapes.push({ key: 'track-' + id, points, color: '#51f0e6' });
  }
  if (scene.draft.length) shapes.push({ key: 'draft', color: '#d3fbff', dash: true,
    points: scene.draft.map(point => ({ ...point, z: ground.footprint + .015 })) });
  if (scene.contextPoint) shapes.push({ key: 'menu', points: [scene.contextPoint], color: '#f4c477' });
  return shapes;
}

export function boundsPoints(scene: MapSceneSnapshot): PointENU[] {
  return [
    ...flatPoints(scene.frame.geofence_polygon),
    ...scene.frame.no_fly_zones.flatMap(polygon => flatPoints(polygon)),
    ...scene.dynamicNfz.flatMap(polygon => flatPoints(polygon)),
    ...scene.obstacles.flatMap(obstacle => flatPoints(obstacle.polygon)),
    ...scene.items.flatMap(item => item.geometry),
    ...scene.drones.map(drone => drone.pose), ...scene.targets.map(target => target.pose),
  ];
}

export function scaleInfo(metersPerPixel: number) {
  const power = 10 ** Math.floor(Math.log10(Math.max(metersPerPixel * 95, 0.001)));
  const distance = ([5, 2, 1].find(value => value * power <= metersPerPixel * 110) ?? 1) * power;
  return { scalePx: Math.min(140, distance / metersPerPixel),
    scaleLabel: distance >= 1000 ? distance / 1000 + ' km' : Number(distance.toPrecision(3)) + ' m' };
}
export function siteGrid(frame?: Frame, spacing?: 2 | 10) {
  const outdoor = frame?.mode === 'outdoor';
  const step = spacing ?? (outdoor ? 10 : 2);
  let left = 0, right = 0, bottom = 0, top = 0;
  const fence = frame?.geofence_polygon;
  if (!fence?.length) {
    const edge = outdoor ? 200 : 50;
    return { step, left: -edge, right: edge, bottom: -edge, top: edge };
  }
  for (const [x, y] of fence) {
    left = Math.min(left, x); right = Math.max(right, x);
    bottom = Math.min(bottom, y); top = Math.max(top, y);
  }
  const margin = step * 3;
  return { step, left: Math.floor((left - margin) / step) * step, right: Math.ceil((right + margin) / step) * step,
    bottom: Math.floor((bottom - margin) / step) * step, top: Math.ceil((top + margin) / step) * step };
}
