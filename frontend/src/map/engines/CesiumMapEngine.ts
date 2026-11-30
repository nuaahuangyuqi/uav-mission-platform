import type { BoundingSphere, Cartesian2, Cartesian3, ConstantPositionProperty, ConstantProperty, Entity, Matrix4, Model, Polyline, PolylineCollection, Primitive, ScreenSpaceEventHandler, Viewer } from 'cesium';
import type { Drone } from '../../types';
import { llaToEnu } from '../../utils/geo';
import { droneStatusLabel } from '../../utils/labels';
import { DRONE_HEADING_MARKER_PX, droneHeadingMarker } from '../droneHeadingMarker';
import { boundsPoints, createCoverageCache, DRONE_FOOTPRINT_M, entityKey, ground, originOf, scaleInfo, sceneShapes, siteGrid, targetMarkerStyle } from '../scene';
import type { Shape } from '../scene';
import type { Basemap, EntitySelection, IMapEngine, MapEngineCallbacks, MapSceneSnapshot, PointENU, ViewMode } from '../types';

type Cesium = NonNullable<Window['Cesium']>;
const token = '4d5ecb1592c245eac315e9885c706605';
const zero = { x: 0, y: 0, z: 0 };
const modelUrl = '/assets/models/quadcopter.glb';
const modelWidthMeters = 0.68444115;
const modelLengthMeters = 0.56967190;
const modelSkidBottom = 0.01199999824;
const maximumZoomDistance = 250_000;
const minPoseBlendMs = 180;
const maxPoseBlendMs = 420;
const initialPoseIntervalMs = 250;
const aircraftKey = (id: string) => entityKey('drone', JSON.stringify(id));
const ring = Array.from({ length: 64 }, (_, index) => {
  const angle = index * Math.PI / 32;
  return [Math.cos(angle) * DRONE_FOOTPRINT_M * .9, Math.sin(angle) * DRONE_FOOTPRINT_M * .9];
});
type Aircraft = {
  from: PointENU; to: PointENU; pose: PointENU; startedAt: number; blendMs: number;
  lastSample: Drone; lastSampleAt: number; sampleIntervalMs: number;
  position: ConstantPositionProperty; rotation: ConstantProperty;
  stem: Polyline; footprint: Polyline; style: string;
};

function samePose(a: PointENU, b: PointENU) {
  return a.x === b.x && a.y === b.y && a.z === b.z && (a.yaw ?? 0) === (b.yaw ?? 0);
}

export class CesiumMapEngine implements IMapEngine {
  readonly id = 'cesium-3d';
  readonly label = 'Cesium 3D 地球';
  private cesium!: Cesium;
  private viewer?: Viewer;
  private events?: ScreenSpaceEventHandler;
  private callbacks?: MapEngineCallbacks;
  private scene?: MapSceneSnapshot;
  private host?: HTMLElement;
  private mode: ViewMode = '3d';
  private preset: Basemap = 'dark-grid';
  private gridVisible = true;
  private gridLines?: PolylineCollection;
  private gridMarkers: Entity[] = [];
  private gridSignature = '';
  private draftLine!: Polyline;
  private enuFrame!: Matrix4;
  private entities = new Map<string, Entity>();
  private selections = new Map<string, EntitySelection>();
  private models = new Map<string, Model>();
  private modelFailures = new Set<string>();
  private labelImages = new Map<string, HTMLCanvasElement>();
  private shapeSignatures = new Map<string, string>();
  private readCoverage = createCoverageCache();
  private drawnCoverage?: Shape[];
  private coveragePrimitive?: Primitive;
  private aircraftLines!: PolylineCollection;
  private aircraft = new Map<string, Aircraft>();
  private movingAircraft = new Set<string>();
  private followed?: { id: string; position: Cartesian3 };
  private lastCamera = 0;
  private lastMove = 0;

  mount(host: HTMLElement, callbacks: MapEngineCallbacks) {
    const C = window.Cesium;
    if (!C) throw new Error('Cesium 运行时加载失败');
    this.cesium = C;
    this.host = host;
    this.callbacks = callbacks;
    const viewer = new C.Viewer(host, {
      animation: false, timeline: false, geocoder: false, homeButton: false, sceneModePicker: false,
      baseLayerPicker: false, navigationHelpButton: false, fullscreenButton: false, infoBox: false,
      selectionIndicator: false, skyBox: false, skyAtmosphere: false,
      // 1.86 运行时支持 false，随包声明只列出了 ImageryProvider。
      imageryProvider: false as unknown as import('cesium').ImageryProvider,
      scene3DOnly: false, requestRenderMode: true, maximumRenderTimeChange: Infinity, showRenderLoopErrors: false,
    });
    this.viewer = viewer;
    this.updateEnuFrame();
    // 动态投影在局部米制坐标下写入同一批图元，避免近景精度损失和异步重建带来的跳动。
    this.aircraftLines = viewer.scene.primitives.add(new C.PolylineCollection({ modelMatrix: this.enuFrame }));
    const drawing = viewer.scene.primitives.add(new C.PolylineCollection());
    this.draftLine = drawing.add({ show: false, width: 2, material: C.Material.fromType('PolylineDash', {
      color: C.Color.fromCssColorString('#d3fbff'), dashLength: 14,
    }) });
    viewer.scene.globe.baseColor = C.Color.fromCssColorString('#0b1220');
    viewer.scene.backgroundColor = C.Color.fromCssColorString('#0b1220');
    if (viewer.scene.sun) viewer.scene.sun.show = false;
    if (viewer.scene.moon) viewer.scene.moon.show = false;
    viewer.scene.fog.enabled = false;
    viewer.scene.globe.enableLighting = false;
    const controller = viewer.scene.screenSpaceCameraController;
    controller.minimumZoomDistance = 2;
    controller.maximumZoomDistance = maximumZoomDistance;
    // 随包 Cesium 1.86 仍会对惯性系数 0 做余速衰减，只有到 1 才跳过惯性分支。
    controller.inertiaSpin = controller.inertiaTranslate = controller.inertiaZoom = 1;
    // 相机以椭球为手势参照，拖动和缩放时不从深度缓冲区拾取无人机等前景物体。
    viewer.scene.useDepthPicking = false;
    viewer.screenSpaceEventHandler.removeInputAction(C.ScreenSpaceEventType.LEFT_DOUBLE_CLICK);
    viewer.screenSpaceEventHandler.removeInputAction(C.ScreenSpaceEventType.LEFT_CLICK);
    viewer.camera.moveEnd.addEventListener(() => this.reportCamera(true));
    viewer.scene.preUpdate.addEventListener(this.animateAircraft);
    viewer.scene.postRender.addEventListener(() => this.reportCamera());
    viewer.scene.renderError.addEventListener((_scene: unknown, error: unknown) => callbacks.onFailure?.(error));
    host.addEventListener('contextmenu', this.preventMenu);
    host.addEventListener('pointerdown', this.interruptFlight, true);
    host.addEventListener('wheel', this.interruptFlight, { capture: true, passive: true });
    this.events = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
    this.installHandlers();
    this.resetView();
  }

  unmount() {
    this.host?.removeEventListener('contextmenu', this.preventMenu);
    this.host?.removeEventListener('pointerdown', this.interruptFlight, true);
    this.host?.removeEventListener('wheel', this.interruptFlight, true);
    this.events?.destroy();
    if (this.viewer && !this.viewer.isDestroyed()) this.viewer.destroy();
    this.viewer = undefined;
    this.coveragePrimitive = undefined;
    this.drawnCoverage = undefined;
    this.entities.clear();
    this.models.clear();
  }

  render(scene: MapSceneSnapshot) {
    const viewer = this.viewer;
    if (!viewer) return;
    const first = !this.scene;
    const sampledAt = performance.now();
    const changed = JSON.stringify(originOf(this.scene)) !== JSON.stringify(originOf(scene));
    const themeChanged = scene.theme !== this.scene?.theme;
    this.scene = scene;
    const C = this.cesium;
    if (changed) {
      this.updateEnuFrame();
      this.aircraftLines.modelMatrix = this.enuFrame;
      this.followed = undefined;
    }
    if (themeChanged) {
      const background = C.Color.fromCssColorString(scene.theme === 'light' ? '#dce5f0' : '#0b1220');
      viewer.scene.globe.baseColor = background;
      viewer.scene.backgroundColor = background;
    }
    const live = new Set<string>();
    let redraw = themeChanged || changed;
    const wasDrawing = this.draftLine.show;
    this.draftLine.show = scene.draft.length > 1;
    redraw ||= wasDrawing !== this.draftLine.show;
    const mark = (key: string, options: Entity.ConstructorOptions, selection?: EntitySelection) => {
      redraw = true;
      live.add(key);
      this.mark(key, options);
      if (selection) this.selections.set(key, selection);
    };
    viewer.entities.suspendEvents();
    redraw = this.syncCoverage(this.readCoverage(scene), changed) || redraw;
    for (const shape of sceneShapes(scene)) {
      if (!shape.points.length) continue;
      const id = shape.key;
      live.add(id);
      const selected = shape.selection?.id === scene.selection.id && shape.selection?.kind === scene.selection.kind;
      const signature = JSON.stringify([shape, selected]);
      if (changed || this.shapeSignatures.get(id) !== signature) {
        this.shapeSignatures.set(id, signature);
        const color = C.Color.fromCssColorString(selected ? '#edfbff' : shape.color);
        const line = shape.dash ? new C.PolylineDashMaterialProperty({ color, dashLength: 14 }) : color;
        const positions = shape.points.map(point => this.cartesian(point));
        const outline = shape.polygon && positions.length > 2 ? [...positions, positions[0]] : positions;
        // 实体障碍物写入深度，才能挡住视线后方的半透明覆盖网格。
        const opacity = shape.height && shape.selection?.kind === 'obstacle' ? 1 : shape.opacity ?? (shape.height ? .28 : .2);
        // 草稿随鼠标更新，直接移动预览折线，避免异步重建实体时只能看到顶点。
        if (id === 'draft') { this.draftLine.positions = positions; redraw = true; }
        mark(id, {
          position: positions[0],
          ...(shape.polygon && positions.length > 2 && {
            polygon: {
              hierarchy: new C.PolygonHierarchy(shape.height
                ? shape.points.map(point => this.cartesian({ ...point, z: shape.height! })) : positions),
              material: color.withAlpha(opacity),
              perPositionHeight: true, arcType: C.ArcType.NONE,
              extrudedHeight: shape.height ? originOf(scene).alt_amsl + ground.solid : undefined,
              outline: shape.outline, outlineColor: color,
            },
          }),
          ...(id !== 'draft' && !shape.fillOnly && outline.length > 1 && {
            polyline: { positions: outline, width: shape.width ?? (selected ? 3 : 2), material: line, arcType: C.ArcType.NONE },
          }),
          ...(positions.length === 1 && { point: { pixelSize: 10, color, outlineColor: C.Color.WHITE, outlineWidth: 1,
            disableDepthTestDistance: Infinity } }),
          ...(shape.label && { label: { text: shape.label, fillColor: color, font: '12px sans-serif',
            pixelOffset: new C.Cartesian2(15, -12), disableDepthTestDistance: Infinity } }),
        }, shape.selection);
      }
      if (id === 'draft') shape.points.forEach((point, index) => mark('draft-vertex-' + index, {
        position: this.cartesian(point), point: { pixelSize: 8, color: C.Color.CYAN, disableDepthTestDistance: Infinity },
      }));
    }
    for (const target of scene.targets) {
      const id = entityKey('target', target.target_id);
      live.add(id);
      const { text, color: markerColor, fallback } = targetMarkerStyle(target);
      const signature = JSON.stringify([target.pose, markerColor, fallback, text]);
      if (!changed && this.shapeSignatures.get(id) === signature) continue;
      this.shapeSignatures.set(id, signature);
      const customColor = markerColor ? C.Color.fromCssColorString(markerColor) : undefined;
      const color = customColor ?? C.Color.fromCssColorString(fallback);
      mark(id, { position: this.cartesian(target.pose),
        ...(customColor ? { point: { pixelSize: 14, color, outlineColor: C.Color.WHITE,
          outlineWidth: 1, disableDepthTestDistance: Infinity } } : { billboard: {
          image: '/icons/target.svg', width: 30, height: 30, color, disableDepthTestDistance: Infinity,
        } }),
        label: { text, fillColor: color, font: '13px sans-serif', showBackground: true,
        pixelOffset: new C.Cartesian2(0, -24), disableDepthTestDistance: Infinity } }, { kind: 'target', id: target.target_id });
    }
    const droneKeys = new Set<string>();
    for (const drone of scene.drones) {
      const id = aircraftKey(drone.drone_id);
      droneKeys.add(id);
      live.add(id);
      live.add(id + '-label');
      const selected = scene.selection.kind === 'drone' && scene.selection.id === drone.drone_id;
      redraw = this.syncAircraft(id, drone, selected, scene.layers.labels, changed, sampledAt, scene.instantPose) || redraw;
    }
    for (const [id, aircraft] of this.aircraft) if (!droneKeys.has(id)) {
      const model = this.models.get(id);
      if (model) viewer.scene.primitives.remove(model);
      this.aircraftLines.remove(aircraft.stem);
      this.aircraftLines.remove(aircraft.footprint);
      this.movingAircraft.delete(id);
      this.aircraft.delete(id); this.models.delete(id); this.modelFailures.delete(id); this.labelImages.delete(id);
    }
    for (const [id, entity] of this.entities) if (!live.has(id)) {
      redraw = true;
      viewer.entities.remove(entity); this.entities.delete(id); this.selections.delete(id); this.shapeSignatures.delete(id);
    }
    viewer.entities.resumeEvents();
    this.buildGrid();
    if (changed || first) {
      if (boundsPoints(scene).length) this.fitScene();
      else this.resetView();
    }
    if (this.moveFollowCamera()) redraw = true;
    if (redraw) viewer.scene.requestRender();
  }

  setViewMode(mode: ViewMode) {
    const viewer = this.viewer;
    if (!viewer || this.mode === mode) return;
    const center = this.centerOnGround();
    const height = viewer.camera.positionCartographic.height;
    this.mode = mode;
    this.aircraftLines.show = mode === '3d';
    this.followed = undefined;
    if (mode === '2d') viewer.scene.morphTo2D(0);
    else viewer.scene.morphTo3D(0);
    this.setCamera(center ?? zero, Math.max(8, height - originOf(this.scene).alt_amsl));
    if (this.scene) this.render(this.scene);
  }
  setBasemap(preset: Basemap) {
    const viewer = this.viewer;
    if (!viewer || this.preset === preset) return;
    this.preset = preset;
    viewer.imageryLayers.removeAll();
    if (preset !== 'dark-grid') {
      const layers = preset === 'tianditu-img' ? ['img', 'cia'] : ['vec', 'cva'];
      for (const layer of layers) {
        const provider = new this.cesium.UrlTemplateImageryProvider({
          url: 'https://t{s}.tianditu.gov.cn/' + layer + '_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=' + layer +
            '&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk=' + token,
          subdomains: ['0', '1', '2', '3', '4', '5', '6', '7'],
          tilingScheme: new this.cesium.WebMercatorTilingScheme(), minimumLevel: 1, maximumLevel: 18,
          credit: '天地图',
        });
        // 影像和注记分别保留已加载的瓦片。单块失败交给 Cesium 的瓦片生命周期处理。
        provider.errorEvent.addEventListener(error => { error.retry = false; });
        const requestImage = provider.requestImage.bind(provider);
        // Cesium 1.86 的失败瓦片会回查父级，直到 0 级。拦下天地图服务范围外的父瓦片。
        provider.requestImage = (x, y, level, request) => level < provider.minimumLevel
          ? Promise.reject(new Error('天地图没有该瓦片层级')) : requestImage(x, y, level, request);
        viewer.imageryLayers.addImageryProvider(provider);
      }
    }
    viewer.scene.requestRender();
  }
  setGridVisible(visible: boolean) {
    if (visible === this.gridVisible) return;
    this.gridVisible = visible;
    if (this.gridLines) this.gridLines.show = visible;
    for (const marker of this.gridMarkers) marker.show = visible;
    this.viewer?.scene.requestRender();
  }
  zoomIn() { this.zoom(.67); }
  zoomOut() { this.zoom(1.5); }
  resize() { this.viewer?.resize(); this.viewer?.scene.requestRender(); this.reportCamera(true); }
  fitScene(points = this.scene ? boundsPoints(this.scene) : []) {
    if (!this.viewer) return;
    if (!points.length) return this.resetView();
    const sphere = this.cesium.BoundingSphere.fromPoints(points.map(point => this.cartesian(point)));
    this.flySphere(sphere, Math.max(sphere.radius * 3.6, 16));
  }
  flyTo(point: PointENU) { this.flySphere(new this.cesium.BoundingSphere(this.cartesian(point), 3), 24); }
  resetView() { this.setCamera(zero, 600); }
  northUp() {
    if (!this.viewer) return;
    const center = this.centerOnGround() ?? zero;
    this.setCamera(center, Math.max(8, this.viewer.camera.positionCartographic.height - originOf(this.scene).alt_amsl));
  }
  private flySphere(sphere: BoundingSphere, range: number) {
    const viewer = this.viewer;
    if (!viewer) return;
    const C = this.cesium;
    viewer.camera.flyToBoundingSphere(sphere, {
      duration: .55, offset: new C.HeadingPitchRange(0, C.Math.toRadians(this.mode === '2d' ? -90 : -60), Math.min(range, maximumZoomDistance)),
    });
    viewer.scene.requestRender();
  }
  private setCamera(point: PointENU, height: number) {
    const viewer = this.viewer;
    if (!viewer) return;
    const C = this.cesium;
    height = Math.min(height, maximumZoomDistance);
    if (this.mode === '2d') {
      viewer.camera.setView({ destination: this.cartesian({ ...point, z: height }), orientation: {
        heading: 0, pitch: -Math.PI / 2, roll: 0,
      } });
    } else {
      viewer.camera.setView({ destination: this.cartesian({ ...point, y: point.y - height / Math.sqrt(3), z: height }),
        orientation: { heading: 0, pitch: -Math.PI / 3, roll: 0 } });
    }
    this.reportCamera(true);
    viewer.scene.requestRender();
  }
  private zoom(factor: number) {
    const viewer = this.viewer;
    if (!viewer) return;
    const height = this.mode === '2d' ? viewer.camera.getMagnitude()
      : viewer.camera.positionCartographic.height - originOf(this.scene).alt_amsl;
    const next = Math.max(3, Math.min(maximumZoomDistance, height * factor));
    if (next === height) return;
    viewer.camera.cancelFlight();
    viewer.camera.zoomIn(height - next);
    this.reportCamera(true);
    viewer.scene.requestRender();
  }
  private updateEnuFrame() {
    const C = this.cesium;
    const { lon, lat, alt_amsl } = originOf(this.scene);
    this.enuFrame = C.Transforms.eastNorthUpToFixedFrame(C.Cartesian3.fromDegrees(lon, lat, alt_amsl));
  }
  private cartesian(point: PointENU) {
    const C = this.cesium;
    return C.Matrix4.multiplyByPoint(this.enuFrame, new C.Cartesian3(point.x, point.y, point.z), new C.Cartesian3());
  }
  private projectGridPoint(position: Cartesian2) {
    const viewer = this.viewer!;
    const C = this.cesium, origin = originOf(this.scene);
    let picked;
    if (this.mode === '3d') {
      // 斜视时直接拾取零椭球高会让高海拔场地的标绘横向偏移。
      const ray = viewer.camera.getPickRay(position);
      const anchor = this.cartesian(zero);
      const up = viewer.scene.globe.ellipsoid.geodeticSurfaceNormal(anchor, new C.Cartesian3());
      picked = ray && C.IntersectionTests.rayPlane(ray, C.Plane.fromPointNormal(anchor, up));
    } else {
      picked = viewer.camera.pickEllipsoid(position, viewer.scene.globe.ellipsoid);
    }
    if (!picked) return;
    const lla = C.Cartographic.fromCartesian(picked);
    const lat = C.Math.toDegrees(lla.latitude), lon = C.Math.toDegrees(lla.longitude);
    const enu = llaToEnu(origin, lat, lon, this.mode === '3d' ? lla.height : origin.alt_amsl);
    enu.z = 0;
    return { enu, lat, lon, alt: origin.alt_amsl };
  }
  private centerOnGround() {
    const canvas = this.viewer?.scene.canvas;
    if (canvas) return this.projectGridPoint(new this.cesium.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2))?.enu;
  }
  private metersPerPixel() {
    const viewer = this.viewer!;
    const canvas = viewer.scene.canvas;
    const x = canvas.clientWidth / 2, y = canvas.clientHeight / 2;
    const a = this.projectGridPoint(new this.cesium.Cartesian2(x, y));
    const b = this.projectGridPoint(new this.cesium.Cartesian2(x + 30, y));
    if (a && b) return Math.max(.0001, Math.hypot(a.enu.x - b.enu.x, a.enu.y - b.enu.y) / 30);
    return Math.max(.001, viewer.camera.positionCartographic.height / Math.max(1, canvas.clientHeight));
  }
  private reportCamera(force = false) {
    if (!this.viewer || !force && performance.now() - this.lastCamera < 100) return;
    this.lastCamera = performance.now();
    const camera = this.viewer.camera;
    this.callbacks?.onCameraChange({ height: camera.positionCartographic.height, headingDeg: this.cesium.Math.toDegrees(camera.heading),
      pitchDeg: this.cesium.Math.toDegrees(camera.pitch), ...scaleInfo(this.metersPerPixel()) });
  }
  private buildGrid() {
    const viewer = this.viewer!;
    const C = this.cesium;
    const bounds = siteGrid(this.scene?.frame);
    const light = this.scene?.theme === 'light';
    const signature = JSON.stringify([originOf(this.scene), bounds, light]);
    if (signature === this.gridSignature) return;
    this.gridSignature = signature;
    if (this.gridLines) viewer.scene.primitives.remove(this.gridLines);
    for (const marker of this.gridMarkers) viewer.entities.remove(marker);
    const lines = new C.PolylineCollection({ show: this.gridVisible });
    const { step, left, right, bottom, top } = bounds;
    const material = C.Material.fromType('Color', { color: C.Color.fromCssColorString(light ? '#a5b9d0' : '#28415d') });
    const axisMaterial = C.Material.fromType('Color', { color: C.Color.fromCssColorString(light ? '#5b809c' : '#528da7') });
    const line = (x1: number, y1: number, x2: number, y2: number, axis = false) => {
      lines.add({
        positions: [this.cartesian({ x: x1, y: y1, z: ground.grid }), this.cartesian({ x: x2, y: y2, z: ground.grid })],
        width: axis ? 2 : 1, material: axis ? axisMaterial : material,
      });
    };
    for (let x = left; x <= right; x += step) if (x) line(x, bottom, x, top);
    for (let y = bottom; y <= top; y += step) if (y) line(left, y, right, y);
    line(left, 0, right, 0, true);
    line(0, bottom, 0, top, true);
    this.gridLines = viewer.scene.primitives.add(lines);
    this.gridMarkers = ([[right, 0, 'E'], [0, top, 'N'], [0, 0, '原点']] as const).map(([x, y, text]) => {
      const color = C.Color.fromCssColorString(light ? '#315d7f' : '#8ec4d6');
      return viewer.entities.add({ show: this.gridVisible,
        position: this.cartesian({ x, y, z: ground.grid }),
        point: text === '原点' ? { pixelSize: 6, color } : undefined,
        label: { text, font: '12px monospace', fillColor: color, pixelOffset: new C.Cartesian2(9, -11) },
      });
    });
    viewer.scene.requestRender();
  }

  private syncCoverage(shapes: Shape[], originChanged: boolean) {
    if (!originChanged && shapes === this.drawnCoverage) return false;
    const C = this.cesium;
    const primitives = this.viewer!.scene.primitives;
    const previous = this.coveragePrimitive;
    // 同一帧先加新批次，再删旧批次，避免 Entity 在异步生成几何时留出空帧。
    this.coveragePrimitive = shapes.length ? primitives.add(new C.Primitive({
      geometryInstances: shapes.map(shape => new C.GeometryInstance({
        geometry: new C.PolygonGeometry({
          polygonHierarchy: new C.PolygonHierarchy(shape.points.map(point => this.cartesian(point))),
          vertexFormat: C.PerInstanceColorAppearance.FLAT_VERTEX_FORMAT,
          perPositionHeight: true, arcType: C.ArcType.NONE,
        }),
        attributes: { color: C.ColorGeometryInstanceAttribute.fromColor(C.Color.fromCssColorString(shape.color).withAlpha(.2)) },
      })),
      appearance: new C.PerInstanceColorAppearance({
        flat: true, translucent: true, renderState: { depthTest: { enabled: true }, depthMask: false },
      }),
      asynchronous: false, allowPicking: false,
    })) : undefined;
    if (previous) primitives.remove(previous);
    this.drawnCoverage = shapes;
    return true;
  }

  private syncAircraft(id: string, drone: Drone, selected: boolean, labels: boolean, reproject: boolean, sampledAt: number,
    instantPose = false) {
    const C = this.cesium;
    const online = drone.status !== 'OFFLINE';
    let aircraft = this.aircraft.get(id);
    if (!aircraft) {
      const { pose } = drone;
      aircraft = {
        from: pose, to: pose, pose, startedAt: 0, style: '', blendMs: initialPoseIntervalMs,
        lastSample: drone, lastSampleAt: sampledAt, sampleIntervalMs: initialPoseIntervalMs,
        position: new C.ConstantPositionProperty(), rotation: new C.ConstantProperty(),
        stem: this.aircraftLines.add({ id, width: 2, show: false, material: C.Material.fromType('Color') }),
        footprint: this.aircraftLines.add({ id, width: 2, loop: true, material: C.Material.fromType('Color') }),
      };
      this.aircraft.set(id, aircraft);
      reproject = true;
    }
    // 地图也可能因选择或相机状态重绘，只有新的遥测对象才计入到达周期。
    if (!instantPose && aircraft.lastSample !== drone) {
      const dt = sampledAt - aircraft.lastSampleAt;
      aircraft.lastSample = drone;
      aircraft.lastSampleAt = sampledAt;
      if (dt > 0 && dt <= maxPoseBlendMs * 2) {
        const observed = Math.min(maxPoseBlendMs, dt);
        aircraft.sampleIntervalMs += (observed - aircraft.sampleIntervalMs) * .25;
      }
      // 低频待命切换时不把整段空闲算入平滑周期。
      const observed = dt <= maxPoseBlendMs * 2 ? dt : aircraft.sampleIntervalMs;
      if (!samePose(aircraft.to, drone.pose)) {
        aircraft.blendMs = Math.min(maxPoseBlendMs, Math.max(minPoseBlendMs, observed, aircraft.sampleIntervalMs + 15));
      }
    }
    // 回看直接定位并取消尚未结束的插值，拖动速度也不参与实时遥测间隔估算。
    if (reproject || instantPose) {
      this.movingAircraft.delete(id);
      aircraft.from = aircraft.to = drone.pose;
      this.positionAircraft(id, aircraft, drone.pose);
    } else if (!samePose(aircraft.to, drone.pose)) {
      aircraft.from = aircraft.pose;
      aircraft.to = drone.pose;
      aircraft.startedAt = sampledAt;
      this.movingAircraft.add(id);
    }
    const model = this.models.get(id) ?? (online && this.mode === '3d' ? this.createModel(id) : undefined);
    if (model) {
      model.show = online && this.mode === '3d';
      model.color = selected ? C.Color.CYAN : C.Color.WHITE;
    }
    const flat = this.mode === '2d';
    const billboard = flat || !online || !model?.ready;
    const label = labels ? drone.drone_id + ' · ' + drone.battery_pct.toFixed(0) + '% · ' + droneStatusLabel(drone) : '';
    const style = JSON.stringify([selected, online, billboard, this.mode, label]);
    if (aircraft.style === style) return reproject || instantPose;
    aircraft.style = style;
    if (model?.show) model.modelMatrix = this.modelMatrix(aircraft.pose);
    const selection: EntitySelection = { kind: 'drone', id: drone.drone_id };
    const color = selected ? C.Color.CYAN : online ? C.Color.WHITE : C.Color.GRAY;
    const size = flat ? DRONE_HEADING_MARKER_PX : DRONE_FOOTPRINT_M;
    this.mark(id, { position: aircraft.position, billboard: {
      image: flat ? droneHeadingMarker(online, selected) : '/icons/uav.svg',
      width: size, height: size, sizeInMeters: !flat, show: billboard,
      color: flat ? C.Color.WHITE : color, rotation: aircraft.rotation, disableDepthTestDistance: Infinity,
    } });
    this.mark(id + '-label', { position: aircraft.position, billboard: label ? {
      image: this.labelPlate(id, label), pixelOffset: new C.Cartesian2(0, -34), disableDepthTestDistance: Infinity,
    } : undefined });
    aircraft.stem.material.uniforms.color = color.withAlpha(.65);
    aircraft.footprint.material.uniforms.color = color.withAlpha(.8);
    this.selections.set(id, selection);
    this.selections.set(id + '-label', selection);
    return true;
  }

  private animateAircraft = () => {
    if (!this.movingAircraft.size) return;
    // Cesium 处理完相机输入后才插值，再在同一帧绘制模型、投影和标签。
    const now = performance.now();
    for (const id of this.movingAircraft) {
      const aircraft = this.aircraft.get(id)!;
      const { from, to } = aircraft;
      const factor = Math.max(0, Math.min(1, (now - aircraft.startedAt) / aircraft.blendMs));
      const yaw = from.yaw ?? 0;
      const turn = (to.yaw ?? 0) - yaw;
      // 偏航跨过 ±π 时走最短角度，模型、标签和地面投影共用同一帧位姿。
      this.positionAircraft(id, aircraft, factor === 1 ? to : {
        x: from.x + (to.x - from.x) * factor, y: from.y + (to.y - from.y) * factor,
        z: from.z + (to.z - from.z) * factor, yaw: yaw + Math.atan2(Math.sin(turn), Math.cos(turn)) * factor,
      });
      if (factor === 1) this.movingAircraft.delete(id);
    }
    this.moveFollowCamera();
    this.viewer?.scene.requestRender();
  };

  private positionAircraft(id: string, aircraft: Aircraft, pose: PointENU) {
    const C = this.cesium;
    const previous = aircraft.pose;
    const position = this.cartesian(pose);
    aircraft.pose = pose;
    aircraft.position.setValue(position);
    aircraft.rotation.setValue((pose.yaw ?? 0) - Math.PI / 2);
    aircraft.stem.show = pose.z > .06;
    if (aircraft.stem.show) aircraft.stem.positions = [
      new C.Cartesian3(pose.x, pose.y, pose.z), new C.Cartesian3(pose.x, pose.y, ground.footprint),
    ];
    if (!aircraft.footprint.positions.length || previous.x !== pose.x || previous.y !== pose.y) {
      aircraft.footprint.positions = ring.map(([x, y]) => new C.Cartesian3(pose.x + x, pose.y + y, ground.footprint));
    }
    const model = this.models.get(id);
    if (model?.show) model.modelMatrix = this.modelMatrix(pose);
  }

  private moveFollowCamera() {
    const id = this.scene?.followDroneId;
    const aircraft = id ? this.aircraft.get(aircraftKey(id)) : undefined;
    if (!id || !aircraft) { this.followed = undefined; return false; }
    const C = this.cesium;
    const { camera, scene } = this.viewer!;
    const position = this.cartesian(aircraft.pose);
    const previous = this.followed;
    if (previous?.id !== id) {
      camera.cancelFlight();
      const range = this.mode === '2d' ? camera.getMagnitude() : C.Cartesian3.distance(camera.positionWC, position);
      camera.viewBoundingSphere(new C.BoundingSphere(position, 1), new C.HeadingPitchRange(
        camera.heading, Math.min(camera.pitch, -.15), Math.max(12, Math.min(range, maximumZoomDistance)),
      ));
      camera.lookAtTransform(C.Matrix4.IDENTITY);
    } else {
      if (C.Cartesian3.equals(previous.position, position)) return false;
      if (this.mode === '3d') {
        const delta = C.Cartesian3.subtract(position, previous.position, new C.Cartesian3());
        C.Cartesian3.add(camera.position, camera.worldToCameraCoordinatesVector(delta), camera.position);
      } else {
        const project = (point: Cartesian3) => scene.mapProjection.project(C.Cartographic.fromCartesian(point));
        const current = project(position), old = project(previous.position);
        camera.position.x += current.x - old.x;
        camera.position.y += current.y - old.y;
      }
    }
    this.followed = { id, position };
    return true;
  }

  private mark(id: string, options: Entity.ConstructorOptions) {
    const previous = this.entities.get(id);
    if (previous) {
      // merge() 只填空值，随遥测变化的属性需要替换。
      const next = new this.cesium.Entity(options);
      previous.position = next.position;
      previous.billboard = next.billboard;
      previous.label = next.label;
      previous.polyline = next.polyline;
      previous.polygon = next.polygon;
      previous.point = next.point;
      return;
    }
    this.entities.set(id, this.viewer!.entities.add({ id, ...options }));
  }
  private modelMatrix(pose: PointENU) {
    const C = this.cesium;
    const rotation = C.Matrix3.fromRotationZ(pose.yaw ?? 0);
    const local = C.Matrix4.fromRotationTranslation(rotation, new C.Cartesian3(pose.x, pose.y, pose.z));
    const matrix = C.Matrix4.multiply(this.enuFrame, local, new C.Matrix4());
    // glTF 的 X/Z 机体外廓归一至 30 cm，Y 向起落架底面转换到 Cesium 局部 Z 后对齐 ENU 零高。
    const widthScale = DRONE_FOOTPRINT_M / modelWidthMeters;
    C.Matrix4.multiplyByScale(matrix, new C.Cartesian3(DRONE_FOOTPRINT_M / modelLengthMeters, widthScale, widthScale), matrix);
    return C.Matrix4.multiplyByTranslation(matrix, new C.Cartesian3(0, 0, -modelSkidBottom), matrix);
  }

  private createModel(id: string) {
    if (this.modelFailures.has(id)) return;
    let model: Model;
    try {
      model = this.cesium.Model.fromGltf({ id, url: modelUrl, minimumPixelSize: 0 });
      this.viewer!.scene.primitives.add(model);
      this.models.set(id, model);
    } catch {
      this.modelFailures.add(id);
      return;
    }
    model.readyPromise.then(() => {
      if (this.viewer && this.models.get(id) === model && this.scene) this.render(this.scene);
    }, () => {
      if (!this.viewer || this.models.get(id) !== model) return;
      this.modelFailures.add(id);
      this.models.delete(id);
      this.viewer.scene.primitives.remove(model);
      if (this.scene) this.render(this.scene);
    });
    return model;
  }
  private labelPlate(id: string, text: string) {
    const cached = this.labelImages.get(id);
    if (cached?.dataset.text === text) return cached;
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d')!;
    ctx.font = '600 12px sans-serif';
    canvas.width = Math.ceil(ctx.measureText(text).width) + 18;
    canvas.height = 24;
    ctx.font = '600 12px sans-serif';
    const gradient = ctx.createLinearGradient(0, 0, 0, 24);
    gradient.addColorStop(0, '#155282'); gradient.addColorStop(1, '#0e8994');
    ctx.fillStyle = gradient; ctx.strokeStyle = '#55e5ff';
    ctx.beginPath(); ctx.roundRect(.5, .5, canvas.width - 1, 23, 5); ctx.fill(); ctx.stroke();
    ctx.fillStyle = '#ecfcff'; ctx.textBaseline = 'middle'; ctx.fillText(text, 9, 12);
    canvas.dataset.text = text;
    this.labelImages.set(id, canvas);
    return canvas;
  }
  private preventMenu = (event: MouseEvent) => event.preventDefault();
  private interruptFlight = () => this.viewer?.camera.cancelFlight();
  private installHandlers() {
    const C = this.cesium, handler = this.events!, viewer = this.viewer!, callbacks = this.callbacks!;
    handler.setInputAction(({ position }: { position: Cartesian2 }) => {
      const ground = this.projectGridPoint(position);
      if (this.scene?.tool === 'select') {
        const picked = viewer.scene.pick(position);
        const key = typeof picked?.id === 'string' ? picked.id : picked?.id?.id;
        const selected = this.selections.get(key);
        callbacks.onSelectEntity(selected?.kind ?? 'none', selected?.id ?? null);
      }
      if (ground) callbacks.onMapClick(ground.enu);
    }, C.ScreenSpaceEventType.LEFT_CLICK);
    handler.setInputAction(() => callbacks.onMapDblClick(), C.ScreenSpaceEventType.LEFT_DOUBLE_CLICK);
    handler.setInputAction(({ position }: { position: Cartesian2 }) => {
      const ground = this.projectGridPoint(position);
      if (!ground) return;
      const rect = viewer.scene.canvas.getBoundingClientRect();
      callbacks.onContextMenu(ground.enu, rect.left + position.x, rect.top + position.y);
    }, C.ScreenSpaceEventType.RIGHT_CLICK);
    handler.setInputAction(({ endPosition }: { endPosition: Cartesian2 }) => {
      if (performance.now() - this.lastMove < 38) return;
      this.lastMove = performance.now();
      const ground = this.projectGridPoint(endPosition);
      if (ground) callbacks.onCursorMove(ground);
    }, C.ScreenSpaceEventType.MOUSE_MOVE);
  }
}
