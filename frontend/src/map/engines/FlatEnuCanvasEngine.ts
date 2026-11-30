import { llaToEnu, enuToLla } from '../../utils/geo';
import { droneStatusLabel } from '../../utils/labels';
import { DRONE_HEADING_MARKER_PX, droneHeadingMarker } from '../droneHeadingMarker';
import { boundsPoints, createCoverageCache, originOf, scaleInfo, sceneShapes, siteGrid, targetMarkerStyle } from '../scene';
import type { IMapEngine, MapEngineCallbacks, MapSceneSnapshot, PointENU, EntitySelection } from '../types';

const icon = (path: string) => { const image = new Image(); image.src = path; return image; };
const origin = { x: 0, y: 0, z: 0 };

export class FlatEnuCanvasEngine implements IMapEngine {
  private readCoverage = createCoverageCache();
  readonly id = 'flat-2d';
  readonly label = '2D ENU 平面';
  private canvas?: HTMLCanvasElement;
  private ctx?: CanvasRenderingContext2D;
  private callbacks?: MapEngineCallbacks;
  private scene?: MapSceneSnapshot;
  private center = { ...origin };
  private zoom = 1.4;
  private grid = true;
  private gridGeometry?: { signature: string; bounds: ReturnType<typeof siteGrid>; lines: Path2D; axes: Path2D };
  private followed?: { id: string; pose: PointENU };
  private frame = 0;
  private moveAt = 0;
  private hits: { path: Path2D; selection: EntitySelection }[] = [];
  private drag?: { x: number; y: number; moved: boolean };
  private target = icon('/icons/target.svg');

  mount(host: HTMLElement, callbacks: MapEngineCallbacks) {
    const canvas = document.createElement('canvas');
    canvas.className = 'flat-map';
    canvas.setAttribute('aria-label', '2D ENU 地图');
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('当前浏览器不支持 Canvas 2D');
    this.canvas = canvas;
    this.ctx = ctx;
    this.callbacks = callbacks;
    host.append(canvas);
    canvas.addEventListener('pointerdown', this.down);
    canvas.addEventListener('pointermove', this.move);
    canvas.addEventListener('pointerup', this.up);
    canvas.addEventListener('pointercancel', this.cancel);
    canvas.addEventListener('dblclick', this.double);
    canvas.addEventListener('contextmenu', this.context);
    canvas.addEventListener('wheel', this.wheel, { passive: false });
    this.target.onload = this.paint;
    this.buildGrid();
    this.resize();
  }

  unmount() {
    cancelAnimationFrame(this.frame);
    this.canvas?.remove();
    this.target.onload = null;
    this.canvas = undefined;
  }

  render(scene: MapSceneSnapshot) {
    const first = !this.scene || JSON.stringify(originOf(this.scene)) !== JSON.stringify(originOf(scene));
    this.scene = scene;
    this.buildGrid();
    if (first) this.fitScene();
    const drone = scene.drones.find(drone => drone.drone_id === scene.followDroneId);
    if (drone) {
      if (!first && this.followed?.id === drone.drone_id) {
        this.center.x += drone.pose.x - this.followed.pose.x;
        this.center.y += drone.pose.y - this.followed.pose.y;
      } else this.center = { ...drone.pose };
      this.followed = { id: drone.drone_id, pose: drone.pose };
    } else this.followed = undefined;
    this.paint();
  }
  setViewMode() { this.camera(); }
  setBasemap() { this.paint(); }
  setGridVisible(visible: boolean) { this.grid = visible; this.paint(); }
  zoomIn() { this.changeZoom(1.5); }
  zoomOut() { this.changeZoom(1 / 1.5); }
  resize() {
    const canvas = this.canvas;
    if (!canvas) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(canvas.clientWidth * ratio);
    canvas.height = Math.round(canvas.clientHeight * ratio);
    this.ctx?.setTransform(ratio, 0, 0, ratio, 0, 0);
    this.camera();
    this.paint();
  }
  resetView() { this.center = { ...origin }; this.zoom = 1.4; this.camera(); this.paint(); }
  northUp() { this.camera(); }
  fitScene(points = this.scene ? boundsPoints(this.scene) : []) {
    if (!this.canvas) return;
    if (!points.length) return this.resetView();
    const xs = points.map(p => p.x), ys = points.map(p => p.y);
    const left = Math.min(...xs), right = Math.max(...xs), top = Math.max(...ys), bottom = Math.min(...ys);
    this.center = { x: (left + right) / 2, y: (top + bottom) / 2, z: 0 };
    this.zoom = Math.min(24, Math.min(this.canvas.clientWidth, this.canvas.clientHeight) * .54 /
      Math.max(right - left, top - bottom, 6));
    this.camera();
    this.paint();
  }
  flyTo(point: PointENU) {
    this.center = { ...point };
    this.zoom = Math.max(8, this.zoom);
    this.camera();
    this.paint();
  }
  private changeZoom(factor: number) {
    this.zoom = Math.min(250, Math.max(.002, this.zoom * factor));
    this.camera();
    this.paint();
  }
  private camera() {
    this.callbacks?.onCameraChange({ height: (this.canvas?.clientHeight ?? 600) / this.zoom,
      headingDeg: 0, pitchDeg: -90, ...scaleInfo(1 / this.zoom) });
  }
  private project(point: PointENU): [number, number] {
    return [(point.x - this.center.x) * this.zoom + this.canvas!.clientWidth / 2,
      (this.center.y - point.y) * this.zoom + this.canvas!.clientHeight / 2];
  }
  private unproject(x: number, y: number): PointENU {
    return { x: (x - this.canvas!.clientWidth / 2) / this.zoom + this.center.x,
      y: this.center.y - (y - this.canvas!.clientHeight / 2) / this.zoom, z: 0 };
  }
  private down = (event: PointerEvent) => {
    if (event.button !== 0) return;
    this.drag = { x: event.offsetX, y: event.offsetY, moved: false };
    this.canvas!.setPointerCapture(event.pointerId);
  };
  private move = (event: PointerEvent) => {
    const drag = this.drag;
    if (drag && (drag.moved || Math.hypot(event.offsetX - drag.x, event.offsetY - drag.y) > 3)) {
      this.center.x -= (event.offsetX - drag.x) / this.zoom;
      this.center.y += (event.offsetY - drag.y) / this.zoom;
      drag.x = event.offsetX; drag.y = event.offsetY; drag.moved = true;
      this.paint();
    }
    if (performance.now() - this.moveAt < 38) return;
    this.moveAt = performance.now();
    const enu = this.unproject(event.offsetX, event.offsetY);
    const [lat, lon, alt] = enuToLla(originOf(this.scene), enu);
    this.callbacks?.onCursorMove({ enu, lat, lon, alt });
  };
  private up = (event: PointerEvent) => {
    if (event.button !== 0 || !this.drag) return;
    const moved = this.drag.moved;
    this.drag = undefined;
    if (moved) return;
    const point = this.unproject(event.offsetX, event.offsetY);
    if (this.scene?.tool !== 'select') { this.callbacks?.onMapClick(point); return; }
    const ctx = this.ctx!;
    ctx.save();
    ctx.resetTransform();
    ctx.lineWidth = 12;
    const hit = [...this.hits].reverse().find(({ path }) =>
      ctx.isPointInPath(path, event.offsetX, event.offsetY) || ctx.isPointInStroke(path, event.offsetX, event.offsetY));
    ctx.restore();
    this.callbacks?.onSelectEntity(hit?.selection.kind ?? 'none', hit?.selection.id ?? null);
    this.callbacks?.onMapClick(point);
  };
  private cancel = () => { this.drag = undefined; };
  private double = () => this.callbacks?.onMapDblClick();
  private context = (event: MouseEvent) => {
    event.preventDefault();
    this.callbacks?.onContextMenu(this.unproject(event.offsetX, event.offsetY), event.clientX, event.clientY);
  };
  private wheel = (event: WheelEvent) => { event.preventDefault(); this.changeZoom(event.deltaY < 0 ? 1.18 : 1 / 1.18); };
  private paint = () => {
    cancelAnimationFrame(this.frame);
    this.frame = requestAnimationFrame(() => this.draw());
  };
  private draw() {
    const { canvas, ctx, scene } = this;
    if (!canvas || !ctx) return;
    const width = canvas.clientWidth, height = canvas.clientHeight;
    const light = scene?.theme === 'light';
    ctx.fillStyle = light ? '#dce5f0' : '#0b1220';
    ctx.fillRect(0, 0, width, height);
    if (this.grid) this.drawGrid(ctx, light);
    this.hits = [];
    if (!scene) return;
    for (const shape of sceneShapes(scene, this.readCoverage(scene))) {
      if (!shape.points.length) continue;
      const path = new Path2D();
      const mapped = shape.points.map(point => this.project(point));
      if (mapped.length === 1) path.arc(...mapped[0], 5, 0, Math.PI * 2);
      else {
        path.moveTo(...mapped[0]);
        for (const point of mapped.slice(1)) path.lineTo(...point);
        if (shape.polygon) path.closePath();
      }
      const selected = shape.selection?.id === scene.selection.id && shape.selection?.kind === scene.selection.kind;
      ctx.strokeStyle = selected ? '#f4fafc' : shape.color;
      ctx.lineWidth = shape.width ?? (selected ? 3 : 1.8);
      ctx.setLineDash(shape.dash ? [6, 5] : []);
      if (shape.polygon || mapped.length === 1) {
        ctx.fillStyle = shape.polygon ? shape.color + Math.round(255 * (shape.opacity ?? .2)).toString(16).padStart(2, '0') : shape.color;
        ctx.fill(path);
      }
      if (!shape.fillOnly) ctx.stroke(path);
      ctx.setLineDash([]);
      if (shape.key === 'draft') for (const point of mapped) this.dot(ctx, point, '#d3fbff', 4);
      if (shape.selection) this.hits.push({ path, selection: shape.selection });
      if (shape.label) this.paintLabel(ctx, mapped[0], shape.label, shape.color, false);
    }
    for (const target of scene.targets) {
      const { text, color, fallback } = targetMarkerStyle(target);
      const markerColor = color && CSS.supports('color', color) ? color : undefined;
      this.marker(ctx, target.pose, text, markerColor ?? fallback, { kind: 'target', id: target.target_id }, true, markerColor);
    }
    for (const drone of scene.drones) this.marker(ctx, drone.pose,
      scene.layers.labels ? [drone.drone_id, drone.battery_pct.toFixed(0) + '%', droneStatusLabel(drone)].join(' · ') : '',
      drone.status === 'OFFLINE' ? '#8393a1' : '#58e9ff', { kind: 'drone', id: drone.drone_id }, drone.status !== 'OFFLINE');
  }
  private buildGrid() {
    const bounds = siteGrid(this.scene?.frame);
    const signature = JSON.stringify([originOf(this.scene), bounds]);
    if (this.gridGeometry?.signature === signature) return;
    const { step, left, right, bottom, top } = bounds;
    const lines = new Path2D(), axes = new Path2D();
    for (let x = left; x <= right; x += step) if (x) { lines.moveTo(x, bottom); lines.lineTo(x, top); }
    for (let y = bottom; y <= top; y += step) if (y) { lines.moveTo(left, y); lines.lineTo(right, y); }
    axes.moveTo(left, 0); axes.lineTo(right, 0);
    axes.moveTo(0, bottom); axes.lineTo(0, top);
    this.gridGeometry = { signature, bounds, lines, axes };
  }
  private drawGrid(ctx: CanvasRenderingContext2D, light: boolean) {
    const { bounds, lines, axes } = this.gridGeometry!;
    const point = this.project(origin);
    // 缩放和平移只改变绘制变换，两个 Path2D 始终保留米制坐标。
    ctx.save();
    ctx.translate(...point);
    ctx.scale(this.zoom, -this.zoom);
    ctx.lineWidth = 1 / this.zoom;
    ctx.strokeStyle = light ? '#a6bbd3' : '#1b2e45';
    ctx.stroke(lines);
    ctx.lineWidth = 1.5 / this.zoom;
    ctx.strokeStyle = light ? '#5e88ac' : '#3c7c95';
    ctx.stroke(axes);
    ctx.restore();
    const color = light ? '#315b84' : '#77bdd1';
    this.dot(ctx, point, color, 3);
    this.paintLabel(ctx, point, '原点', color, false);
    this.paintLabel(ctx, this.project({ x: bounds.right, y: 0, z: 0 }), 'E', color, false);
    this.paintLabel(ctx, this.project({ x: 0, y: bounds.top, z: 0 }), 'N', color, false);
  }
  private dot(ctx: CanvasRenderingContext2D, point: [number, number], color: string, radius: number) {
    ctx.fillStyle = color; ctx.beginPath(); ctx.arc(...point, radius, 0, Math.PI * 2); ctx.fill();
  }
  private marker(ctx: CanvasRenderingContext2D, point: PointENU, label: string, color: string,
    selection: EntitySelection, online = true, markerColor?: string) {
    const pixel = this.project(point);
    const [x, y] = pixel;
    const drone = selection.kind === 'drone';
    const size = drone ? DRONE_HEADING_MARKER_PX : 20;
    const path = new Path2D();
    path.arc(x, y, Math.max(15, size / Math.SQRT2), 0, Math.PI * 2);
    this.hits.push({ path, selection });
    const selected = selection.id === this.scene?.selection.id && selection.kind === this.scene.selection.kind;
    if (drone) {
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(Math.PI / 2 - (point.yaw ?? 0));
      ctx.drawImage(droneHeadingMarker(online, selected), -size / 2, -size / 2, size, size);
      ctx.restore();
    } else {
      ctx.save();
      ctx.globalAlpha = 0.27;
      this.dot(ctx, pixel, color, 14);
      ctx.restore();
      if (selected) { ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke(path); }
      if (markerColor) {
        this.dot(ctx, pixel, markerColor, 6);
      } else if (this.target.complete && this.target.naturalWidth) {
        ctx.drawImage(this.target, x - size / 2, y - size / 2, size, size);
      } else this.dot(ctx, pixel, color, 5);
    }
    if (label) this.paintLabel(ctx, pixel, label, color, drone);
  }
  private paintLabel(ctx: CanvasRenderingContext2D, [x, y]: [number, number], text: string, color: string, plate: boolean) {
    ctx.font = '600 11px ui-monospace, sans-serif';
    const w = ctx.measureText(text).width + 14;
    if (plate) {
      const gradient = ctx.createLinearGradient(0, y - 37, 0, y - 16);
      gradient.addColorStop(0, '#13629b'); gradient.addColorStop(1, '#067e88');
      ctx.fillStyle = gradient; ctx.fillRect(x - w / 2, y - 37, w, 20);
    }
    ctx.fillStyle = plate ? '#ecfaff' : color;
    ctx.textAlign = 'center';
    ctx.fillText(text, x, y - (plate ? 23 : 12));
    ctx.textAlign = 'start';
  }
}
