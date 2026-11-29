import type { Origin, PointENU, XY } from '../types';
import type { EntitySelection, MapSceneSnapshot } from './types';

export const DEFAULT_ORIGIN: Origin = { lon: 118.789846, lat: 31.938635, alt_amsl: 0 };
export const DRONE_FOOTPRINT_M = 0.30;
export const originOf = (scene?: MapSceneSnapshot) => scene?.frame.geo_origin ?? DEFAULT_ORIGIN;
export const flatPoints = (points: XY[]): PointENU[] => points.map(([x, y]) => ({ x, y, z: 0 }));
export const entityKey = (kind: EntitySelection['kind'], id: string) => kind + ':' + id;
export type Shape = {
  key: string; points: PointENU[]; color: string; dash?: boolean; polygon?: boolean;
  height?: number; label?: string; selection?: EntitySelection; ground?: boolean; fillOnly?: boolean;
};

function coverageShapes(scene: MapSceneSnapshot): Shape[] {
  const coverage = scene.coverage;
  if (!coverage) return [];
  const shapes: Shape[] = [];
  const size = coverage.coverage_cell_size_m ?? 0;
  if (size > 0) {
    const rows = new Map<number, number[]>();
    for (const [x, y] of coverage.covered_cells ?? []) {
      const column = Math.floor(x / size), row = Math.floor(y / size);
      const columns = rows.get(row);
      if (columns) columns.push(column);
      else rows.set(row, [column]);
    }
    // 相邻格子合并成一条矩形，减少 Cesium 实体和 Canvas 绘制次数。
    for (const [row, columns] of rows) {
      columns.sort((a, b) => a - b);
      for (let index = 0; index < columns.length; index++) {
        const first = columns[index];
        while (index + 1 < columns.length && columns[index + 1] <= columns[index] + 1) index++;
        const x1 = first * size, x2 = (columns[index] + 1) * size;
        const y1 = row * size, y2 = (row + 1) * size;
        const corners: XY[] = [[x1, y1], [x2, y1], [x2, y2], [x1, y2]];
        shapes.push({ key: 'covered-' + row + ':' + first, color: '#43e6a7', polygon: true, fillOnly: true,
          points: corners.map(([x, y]) => ({ x, y, z: 0.06 })) });
      }
    }
  }
  for (const drone of scene.drones) {
    const polygon = coverage.camera_footprints?.[drone.drone_id];
    if (polygon?.length === 4 && drone.status !== 'OFFLINE' && drone.pose.z > 0) {
      shapes.push({ key: 'footprint-' + drone.drone_id, color: '#80d8ff', polygon: true, dash: true,
        points: polygon.map(([x, y]) => ({ x, y, z: 0.18 })) });
    }
  }
  return shapes;
}

export function sceneShapes(scene: MapSceneSnapshot): Shape[] {
  const { frame, layers } = scene;
  const shapes = layers.coverage ? coverageShapes(scene) : [];
  if (layers.fence && frame.geofence_polygon.length > 1) {
    const points = flatPoints(frame.geofence_polygon);
    shapes.push({ key: 'fence', points: [...points, points[0]], color: '#f4c477', dash: true, ground: true });
  }
  if (layers.obstacles) {
    const known = new Set(scene.obstacles.map(obstacle => JSON.stringify(obstacle.polygon)));
    for (const [index, polygon] of frame.no_fly_zones.entries()) {
      if (known.has(JSON.stringify(polygon))) continue;
      shapes.push({ key: 'static-zone-' + index, points: flatPoints(polygon), color: '#fa7651', polygon: true, height: 6 });
    }
    for (const [index, polygon] of scene.dynamicNfz.entries()) {
      shapes.push({ key: 'dynamic-zone-' + index, points: flatPoints(polygon), color: '#ff9b58', polygon: true, height: 10 });
    }
    for (const obstacle of scene.obstacles) {
      shapes.push({ key: entityKey('obstacle', obstacle.obstacle_id), points: flatPoints(obstacle.polygon), color: '#ee616d',
        polygon: true, height: obstacle.height ?? undefined, selection: { id: obstacle.obstacle_id, kind: 'obstacle' } });
    }
  }
  if (layers.items) for (const item of scene.items) {
    shapes.push({ key: entityKey('item', item.item_id), points: item.geometry, polygon: item.kind === 'area',
      color: item.kind === 'area' ? '#40e2cf' : item.kind === 'corridor' ? '#6caaff' : '#ffc26a',
      label: item.item_id, selection: { id: item.item_id, kind: 'item' }, ground: item.kind === 'area' });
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
  if (layers.tracks) for (const [id, points] of Object.entries(scene.tracks)) {
    if (points.length > 1) shapes.push({ key: 'track-' + id, points, color: '#51f0e6' });
  }
  if (scene.draft.length) shapes.push({ key: 'draft', points: scene.draft, color: '#d3fbff', dash: true });
  if (scene.contextPoint) shapes.push({ key: 'menu', points: [scene.contextPoint], color: '#f4c477' });
  return shapes;
}

export function boundsPoints(scene: MapSceneSnapshot): PointENU[] {
  return [
    ...flatPoints(scene.frame.geofence_polygon),
    ...scene.frame.no_fly_zones.flatMap(flatPoints),
    ...scene.dynamicNfz.flatMap(flatPoints),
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
export function gridStep(metersPerPixel: number) {
  return 10 ** Math.round(Math.log10(Math.max(metersPerPixel * 70, 0.01)));
}
