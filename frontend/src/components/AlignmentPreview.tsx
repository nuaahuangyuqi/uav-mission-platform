import { useEffect, useRef } from 'react';
import type { Drone, FleetTransform, Frame, PointENU, XY } from '../types';

export const identityTransform: FleetTransform = { offset_x: 0, offset_y: 0, offset_z: 0, yaw_offset: 0 };
export function transformOf(frame: Frame) { return frame.fleet_transform ?? frame.mocap_transform ?? identityTransform; }
function rotate(x: number, y: number, angle: number): XY {
  return [x * Math.cos(angle) - y * Math.sin(angle), x * Math.sin(angle) + y * Math.cos(angle)];
}
function previewPose(pose: PointENU, previous: FleetTransform, next: FleetTransform): PointENU {
  // 遥测已应用活动对齐，预览先撤销活动刚体变换，再应用待提交的对齐。
  const raw = rotate(pose.x - previous.offset_x, pose.y - previous.offset_y, -previous.yaw_offset);
  const [x, y] = rotate(...raw, next.yaw_offset);
  return { x: x + next.offset_x, y: y + next.offset_y, z: pose.z - previous.offset_z + next.offset_z,
    yaw: (pose.yaw ?? 0) - previous.yaw_offset + next.yaw_offset };
}

export default function AlignmentPreview({ drones, frame, source, transform, onChange }: {
  drones: Drone[]; frame: Frame; source: FleetTransform; transform: FleetTransform; onChange: (value: FleetTransform) => void;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const projection = useRef({ cx: 0, cy: 0, scale: 1 });
  const drag = useRef<{ x: number; y: number; start: FleetTransform; rotate: boolean; scale: number }>();
  useEffect(() => {
    const canvas = ref.current!;
    function paint() {
      const w = canvas.clientWidth, h = canvas.clientHeight;
      if (!w || !h) return;
      const ratio = devicePixelRatio || 1;
      canvas.width = w * ratio; canvas.height = h * ratio;
      const ctx = canvas.getContext('2d')!;
      ctx.scale(ratio, ratio);
      const points = [...frame.geofence_polygon, ...frame.no_fly_zones.flat(),
        ...drones.map(drone => [drone.pose.x, drone.pose.y] as XY), [0, 0] as XY];
      if (!drag.current) {
        const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
        const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
        projection.current = { cx: (minX + maxX) / 2, cy: (minY + maxY) / 2,
          scale: Math.min((w - 44) / Math.max(maxX - minX, 12), (h - 44) / Math.max(maxY - minY, 12)) };
      }
      const { cx, cy, scale } = projection.current;
      const map = ([x, y]: XY): XY => [w / 2 + (x - cx) * scale, h / 2 - (y - cy) * scale];
      ctx.fillStyle = '#0b1828'; ctx.fillRect(0, 0, w, h);
      ctx.strokeStyle = '#223953'; ctx.beginPath();
      for (let x = w / 2 % 24; x < w; x += 24) { ctx.moveTo(x, 0); ctx.lineTo(x, h); }
      for (let y = h / 2 % 24; y < h; y += 24) { ctx.moveTo(0, y); ctx.lineTo(w, y); }
      ctx.stroke();
      const polygon = (vertices: XY[], color: string, fill: boolean) => {
        if (vertices.length < 2) return;
        ctx.beginPath(); ctx.moveTo(...map(vertices[0]));
        vertices.slice(1).forEach(point => ctx.lineTo(...map(point)));
        ctx.closePath(); ctx.strokeStyle = color; ctx.stroke();
        if (fill) { ctx.fillStyle = color + '44'; ctx.fill(); }
      };
      polygon(frame.geofence_polygon, '#e6bc71', false);
      frame.no_fly_zones.forEach(zone => polygon(zone, '#ed7373', true));
      ctx.font = '11px ui-monospace';
      for (const drone of drones) {
        const pose = previewPose(drone.pose, source, transform);
        const [x, y] = map([pose.x, pose.y]);
        ctx.fillStyle = '#64e7f6'; ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = '#64e7f6'; ctx.beginPath(); ctx.moveTo(x, y);
        ctx.lineTo(x + 13 * Math.cos(pose.yaw ?? 0), y - 13 * Math.sin(pose.yaw ?? 0)); ctx.stroke();
        ctx.fillText(drone.drone_id, x + 10, y + 12);
      }
      ctx.fillText('北 ↑', 12, 16);
    }
    paint();
    const observer = new ResizeObserver(paint);
    observer.observe(canvas);
    return () => observer.disconnect();
  }, [drones, frame, source, transform]);
  return <canvas ref={ref} className="alignment-preview" aria-label="机群对齐预览"
    onPointerDown={event => {
      event.currentTarget.setPointerCapture(event.pointerId);
      drag.current = { x: event.clientX, y: event.clientY, start: transform, rotate: event.shiftKey, scale: projection.current.scale };
    }}
    onPointerMove={event => {
      const state = drag.current;
      if (!state) return;
      const dx = event.clientX - state.x, dy = event.clientY - state.y;
      const next = state.rotate ? { ...state.start, yaw_offset: state.start.yaw_offset + dx * Math.PI / 360 }
        : { ...state.start, offset_x: +(state.start.offset_x + dx / state.scale).toFixed(2),
          offset_y: +(state.start.offset_y - dy / state.scale).toFixed(2) };
      onChange(next);
    }} onLostPointerCapture={() => { drag.current = undefined; }} />;
}
