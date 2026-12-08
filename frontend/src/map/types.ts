import type { Drone, Frame, Obstacle, PlanGraph, PointENU, SpatialTaskItem, Target, World, XY } from '../types';

export type { PointENU };
export type ViewMode = '3d' | '2d';
export type Basemap = 'tianditu-img' | 'tianditu-vec' | 'dark-grid';
export type EntityKind = 'drone' | 'target' | 'item' | 'obstacle' | 'none';
export type EntitySelection = { kind: EntityKind; id: string | null };
export type DrawTool = 'select' | 'area' | 'corridor' | 'point' | 'fence' | 'nfz';
export const layerNames = { fence: '电子围栏', obstacles: '障碍 / 禁飞区', items: '任务几何',
  plan: '计划航线', tracks: '实测轨迹', labels: '无人机标签', coverage: '相机视野与覆盖' };
export type Layers = Record<keyof typeof layerNames, boolean>;
export type CursorInfo = { lon?: number; lat?: number; enu: PointENU; alt?: number };
export type CameraInfo = { height: number; headingDeg: number; pitchDeg: number; scaleLabel: string; scalePx: number; fps?: number };
export type MapSceneSnapshot = {
  frame: Frame; obstacles: Obstacle[]; items: SpatialTaskItem[]; dynamicNfz: XY[][];
  drones: Drone[]; targets: Target[]; plan: PlanGraph | null; tracks: Record<string, PointENU[]>;
  instantPose?: boolean;
  coverage?: World['blackboard'];
  layers: Layers; selection: EntitySelection; theme: 'dark' | 'light'; tool: DrawTool;
  followDroneId: string | null;
  selectedRoute?: PointENU[];
  gridStep?: 2 | 10;
  controlTarget?: { point: PointENU; from: PointENU };
  draft: PointENU[]; contextPoint: PointENU | null;
};
export interface MapEngineCallbacks {
  onFailure?(error: unknown): void;
  onCursorMove(info: CursorInfo): void;
  onCameraChange(info: CameraInfo): void;
  onSelectEntity(kind: EntityKind, id: string | null): void;
  onMapClick(point: PointENU): void;
  onMapDblClick(): void;
  onContextMenu(point: PointENU, screenX: number, screenY: number): void;
}
export interface IMapEngine {
  readonly id: string;
  readonly label: string;
  mount(host: HTMLElement, callbacks: MapEngineCallbacks): void;
  unmount(): void;
  render(scene: MapSceneSnapshot): void;
  setViewMode(mode: ViewMode): void;
  setBasemap(preset: Basemap): void;
  setGridVisible(visible: boolean): void;
  zoomIn(): void;
  zoomOut(): void;
  fitScene(points?: PointENU[]): void;
  flyTo(point: PointENU): void;
  resize(): void;
  resetView(): void;
  northUp(): void;
}
