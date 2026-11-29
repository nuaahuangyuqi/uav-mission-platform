import type { BoundingSphere, Cartesian2, Cartesian3, Entity, Model, ScreenSpaceEventHandler, Viewer } from 'cesium';
import { enuToLla, llaToEnu } from '../../utils/geo';
import { droneStatusLabel } from '../../utils/labels';
import { boundsPoints, DRONE_FOOTPRINT_M, entityKey, gridStep, originOf, scaleInfo, sceneShapes } from '../scene';
import type { Basemap, EntitySelection, IMapEngine, MapEngineCallbacks, MapSceneSnapshot, PointENU, ViewMode } from '../types';

type Cesium = NonNullable<Window['Cesium']>;
const token = '4d5ecb1592c245eac315e9885c706605';
const zero = { x: 0, y: 0, z: 0 };
const modelUrl = '/assets/models/quadcopter.glb';
const modelWidthMeters = 0.68444115;
const modelLengthMeters = 0.56967190;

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
  private gridKeys = new Set<string>();
  private gridSignature = '';
  private entities = new Map<string, Entity>();
  private selections = new Map<string, EntitySelection>();
  private models = new Map<string, Model>();
  private modelFailures = new Set<string>();
  private labelImages = new Map<string, HTMLCanvasElement>();
  private shapeSignatures = new Map<string, string>();
  private lastCamera = 0;
  private lastMove = 0;
  private failures = 0;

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
    viewer.scene.globe.baseColor = C.Color.fromCssColorString('#0b1220');
    viewer.scene.backgroundColor = C.Color.fromCssColorString('#0b1220');
    if (viewer.scene.sun) viewer.scene.sun.show = false;
    if (viewer.scene.moon) viewer.scene.moon.show = false;
    viewer.scene.fog.enabled = false;
    viewer.scene.globe.enableLighting = false;
    viewer.scene.screenSpaceCameraController.minimumZoomDistance = 2;
    viewer.screenSpaceEventHandler.removeInputAction(C.ScreenSpaceEventType.LEFT_DOUBLE_CLICK);
    viewer.screenSpaceEventHandler.removeInputAction(C.ScreenSpaceEventType.LEFT_CLICK);
    viewer.camera.moveEnd.addEventListener(() => { this.reportCamera(true); this.drawGrid(); });
    viewer.scene.postRender.addEventListener(() => this.reportCamera());
    viewer.scene.renderError.addEventListener((_scene: unknown, error: unknown) => callbacks.onFailure?.(error));
    host.addEventListener('contextmenu', this.preventMenu);
    this.events = new C.ScreenSpaceEventHandler(viewer.scene.canvas);
    this.installHandlers();
    this.resetView();
  }

  unmount() {
    this.host?.removeEventListener('contextmenu', this.preventMenu);
    this.events?.destroy();
    if (this.viewer && !this.viewer.isDestroyed()) this.viewer.destroy();
    this.viewer = undefined;
    this.entities.clear();
    this.models.clear();
  }

  render(scene: MapSceneSnapshot) {
    const viewer = this.viewer;
    if (!viewer) return;
    const first = !this.scene;
    const changed = JSON.stringify(originOf(this.scene)) !== JSON.stringify(originOf(scene));
    this.scene = scene;
    const C = this.cesium;
    const background = C.Color.fromCssColorString(scene.theme === 'light' ? '#dce5f0' : '#0b1220');
    viewer.scene.globe.baseColor = background;
    viewer.scene.backgroundColor = background;
    const live = new Set<string>();
    const mark = (key: string, options: Entity.ConstructorOptions, selection?: EntitySelection) => {
      live.add(key);
      this.mark(key, options);
      if (selection) this.selections.set(key, selection);
    };
    viewer.entities.suspendEvents();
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
        const points = shape.ground ? shape.points.map(point => ({ ...point, z: 0.12 })) : shape.points;
        const positions = points.map(point => this.cartesian(point));
        const outline = shape.polygon && positions.length > 2 ? [...positions, positions[0]] : positions;
        mark(id, {
          position: positions[0],
          ...(shape.polygon && positions.length > 2 && {
            polygon: { hierarchy: new C.PolygonHierarchy(positions), material: color.withAlpha(shape.height ? .28 : .2),
              perPositionHeight: shape.height === undefined, height: shape.height ? originOf(scene).alt_amsl + .1 : undefined,
              extrudedHeight: shape.height ? originOf(scene).alt_amsl + shape.height : undefined },
          }),
          ...(!shape.fillOnly && outline.length > 1 && {
            polyline: { positions: outline, width: selected ? 3 : 2, material: line, arcType: C.ArcType.NONE },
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
      const color = C.Color.fromCssColorString(target.confirmed ? '#56e49b' : '#ffb760');
      mark(id, { position: this.cartesian(target.pose), billboard: {
        image: '/icons/target.svg', width: 30, height: 30, color, disableDepthTestDistance: Infinity,
      }, label: { text: target.label, fillColor: color, font: '13px sans-serif', showBackground: true,
        pixelOffset: new C.Cartesian2(0, -24), disableDepthTestDistance: Infinity } }, { kind: 'target', id: target.target_id });
    }
    const droneKeys = new Set<string>();
    for (const drone of scene.drones) {
      const id = entityKey('drone', drone.drone_id);
      droneKeys.add(id);
      const pose = drone.pose;
      const position = this.cartesian(pose);
      const online = drone.status !== 'OFFLINE';
      const model = this.updateModel(id, position, pose.yaw ?? 0, online);
      const selected = scene.selection.kind === 'drone' && scene.selection.id === drone.drone_id;
      if (model) model.color = selected ? C.Color.CYAN : C.Color.WHITE;
      mark(id, { position, billboard: { image: '/icons/uav.svg', width: DRONE_FOOTPRINT_M, height: DRONE_FOOTPRINT_M,
        sizeInMeters: true, show: !model?.ready || this.mode === '2d',
        color: selected ? C.Color.CYAN : online ? C.Color.WHITE : C.Color.GRAY,
        rotation: (pose.yaw ?? 0) - Math.PI / 2, disableDepthTestDistance: Infinity },
      }, { kind: 'drone', id: drone.drone_id });
      if (pose.z > .1) mark(id + '-drop', { polyline: { positions: [position, this.cartesian({ ...pose, z: .05 })],
        width: 1, material: C.Color.CYAN.withAlpha(.65), arcType: C.ArcType.NONE } });
      if (scene.layers.labels) mark(id + '-label', { position, billboard: {
        image: this.labelPlate(id, drone.drone_id + ' · ' + drone.battery_pct.toFixed(0) + '% · ' + droneStatusLabel(drone)),
        pixelOffset: new C.Cartesian2(0, -34), disableDepthTestDistance: Infinity,
      } }, { kind: 'drone', id: drone.drone_id });
    }
    for (const [id, model] of this.models) if (!droneKeys.has(id)) {
      viewer.scene.primitives.remove(model); this.models.delete(id); this.modelFailures.delete(id);
    }
    for (const [id, entity] of this.entities) if (!live.has(id) && !this.gridKeys.has(id)) {
      viewer.entities.remove(entity); this.entities.delete(id); this.selections.delete(id); this.shapeSignatures.delete(id);
    }
    viewer.entities.resumeEvents();
    this.drawGrid();
    viewer.scene.requestRender();
    if (changed || first) {
      if (boundsPoints(scene).length) this.fitScene();
      else this.resetView();
    }
  }

  setViewMode(mode: ViewMode) {
    const viewer = this.viewer;
    if (!viewer || this.mode === mode) return;
    const center = this.centerOnGround();
    const height = viewer.camera.positionCartographic.height;
    this.mode = mode;
    if (mode === '2d') viewer.scene.morphTo2D(0);
    else viewer.scene.morphTo3D(0);
    this.setCamera(center ?? zero, Math.max(8, height - originOf(this.scene).alt_amsl));
    if (this.scene) this.render(this.scene);
  }
  setBasemap(preset: Basemap) {
    const viewer = this.viewer;
    if (!viewer || this.preset === preset) return;
    this.preset = preset;
    this.failures = 0;
    viewer.imageryLayers.removeAll();
    if (preset !== 'dark-grid') {
      const layers = preset === 'tianditu-img' ? ['img', 'cia'] : ['vec', 'cva'];
      for (const layer of layers) {
        const provider = new this.cesium.UrlTemplateImageryProvider({
          url: 'https://t{s}.tianditu.gov.cn/' + layer + '_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=' + layer +
            '&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk=' + token,
          subdomains: ['0', '1', '2', '3', '4', '5', '6', '7'], maximumLevel: 18,
          credit: '天地图',
        });
        provider.errorEvent.addEventListener((error: { retry: boolean }) => {
          error.retry = false;
          if (++this.failures >= 3) queueMicrotask(() => {
            if (this.preset !== preset || this.viewer !== viewer) return;
            this.setBasemap('dark-grid');
            this.callbacks?.onBasemapChange?.('dark-grid');
          });
        });
        viewer.imageryLayers.addImageryProvider(provider);
      }
    }
    this.drawGrid();
    viewer.scene.requestRender();
  }
  setGridVisible(visible: boolean) { this.gridVisible = visible; this.drawGrid(); }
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
      duration: .55, offset: new C.HeadingPitchRange(0, C.Math.toRadians(this.mode === '2d' ? -90 : -60), range),
    });
    viewer.scene.requestRender();
  }
  private setCamera(point: PointENU, height: number) {
    const viewer = this.viewer;
    if (!viewer) return;
    const C = this.cesium;
    if (this.mode === '2d') {
      viewer.camera.setView({ destination: this.cartesian({ ...point, z: height }), orientation: {
        heading: 0, pitch: -Math.PI / 2, roll: 0,
      } });
    } else {
      viewer.camera.setView({ destination: this.cartesian({ ...point, y: point.y - height / Math.sqrt(3), z: height }),
        orientation: { heading: 0, pitch: -Math.PI / 3, roll: 0 } });
    }
    this.reportCamera(true);
    this.drawGrid();
    viewer.scene.requestRender();
  }
  private zoom(factor: number) {
    const viewer = this.viewer;
    if (!viewer) return;
    const height = Math.max(3, viewer.camera.positionCartographic.height - originOf(this.scene).alt_amsl);
    if (factor < 1 && height <= 3) return;
    viewer.camera.zoomIn(height * (1 - factor));
    this.reportCamera(true);
    this.drawGrid();
    viewer.scene.requestRender();
  }
  private cartesian(point: PointENU) {
    const [lat, lon, height] = enuToLla(originOf(this.scene), point);
    return this.cesium.Cartesian3.fromDegrees(lon, lat, height);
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
  private drawGrid() {
    const viewer = this.viewer;
    if (!viewer) return;
    const origin = originOf(this.scene);
    const step = gridStep(this.metersPerPixel());
    const center = this.centerOnGround() ?? zero;
    const i = Math.round(center.x / step), j = Math.round(center.y / step);
    const show = this.gridVisible;
    const light = this.scene?.theme === 'light';
    const signature = JSON.stringify([origin, step, i, j, show, light]);
    if (signature === this.gridSignature) return;
    this.gridSignature = signature;
    for (const id of this.gridKeys) {
      viewer.entities.removeById(id); this.entities.delete(id);
    }
    this.gridKeys.clear();
    if (show) {
      const C = this.cesium;
      const edge = 18;
      const left = Math.min(0, (i - edge) * step), right = Math.max(0, (i + edge) * step);
      const bottom = Math.min(0, (j - edge) * step), top = Math.max(0, (j + edge) * step);
      const line = (id: string, a: PointENU, b: PointENU, axis: boolean) => {
        this.gridKeys.add(id);
        this.mark(id, { polyline: { positions: [this.cartesian(a), this.cartesian(b)], width: axis ? 2 : 1,
          material: C.Color.fromCssColorString(axis ? (light ? '#6385a1' : '#447d96') : (light ? '#a5b9d0' : '#213652')),
          arcType: C.ArcType.NONE } });
      };
      for (let k = -edge; k <= edge; k++) {
        const x = (i + k) * step, y = (j + k) * step;
        if (x !== 0) line('grid-x' + k, { x, y: (j - edge) * step, z: .04 }, { x, y: (j + edge) * step, z: .04 }, false);
        if (y !== 0) line('grid-y' + k, { x: (i - edge) * step, y, z: .04 }, { x: (i + edge) * step, y, z: .04 }, false);
      }
      line('grid-e', { x: left, y: 0, z: .09 }, { x: right, y: 0, z: .09 }, true);
      line('grid-n', { x: 0, y: bottom, z: .09 }, { x: 0, y: top, z: .09 }, true);
      for (const [id, point, text] of [['east', { x: step, y: 0, z: .1 }, 'E ↗'],
        ['north', { x: 0, y: step, z: .1 }, 'N ↑'], ['origin', { ...zero, z: .1 }, '原点']] as const) {
        this.gridKeys.add(id);
        this.mark(id, { position: this.cartesian(point), label: { text, font: '12px monospace',
          fillColor: C.Color.fromCssColorString(light ? '#315d7f' : '#7ca9ba'), pixelOffset: new C.Cartesian2(12, 12) } });
      }
    }
    viewer.scene.requestRender();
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
  private updateModel(id: string, position: Cartesian3, yaw: number, online: boolean) {
    if (this.modelFailures.has(id)) return;
    const C = this.cesium;
    const matrix = C.Transforms.headingPitchRollToFixedFrame(position, new C.HeadingPitchRoll(-yaw, 0, 0));
    // 该 glTF 的 Z 向机头对应 Cesium 本地 X；X 向宽度对应本地 Y。
    C.Matrix4.multiplyByScale(matrix, new C.Cartesian3(
      DRONE_FOOTPRINT_M / modelLengthMeters, DRONE_FOOTPRINT_M / modelWidthMeters,
      DRONE_FOOTPRINT_M / modelWidthMeters,
    ), matrix);
    let model = this.models.get(id);
    if (!model) {
      try {
        model = C.Model.fromGltf({ id, url: modelUrl, modelMatrix: matrix, minimumPixelSize: 0 });
        this.models.set(id, model);
        this.viewer!.scene.primitives.add(model);
        const current = model;
        current.readyPromise.then(() => {
          if (this.viewer && this.models.get(id) === current && this.scene) this.render(this.scene);
        }, () => {
          if (!this.viewer || this.models.get(id) !== current) return;
          this.modelFailures.add(id);
          this.models.delete(id);
          this.viewer.scene.primitives.remove(current);
          if (this.scene) this.render(this.scene);
        });
      } catch {
        this.modelFailures.add(id);
        return;
      }
    }
    model.modelMatrix = matrix;
    model.show = online && this.mode === '3d';
    return online ? model : undefined;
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
