import { useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import { api, ApiError, errorText } from './api/client';
import { useRun } from './api/useRun';
import { transformOf } from './components/AlignmentPreview';
import CameraPanel from './components/CameraPanel';
import { Badge, entityDetail, MonitorPanel, ScenePanel, TimelinePanel, toolNames } from './components/ConsolePanels';
import type { MonitorTab, SceneTab } from './components/ConsolePanels';
import { Modal, NoFlyZones, SiteDialog } from './components/Dialogs';
import OsHeader from './components/OsHeader';
import type { OsView } from './components/OsHeader';
import HomePortal from './components/HomePortal';
import FleetManagementView from './components/FleetManagementView';
import SingleControlView from './components/SingleControlView';
import MissionDrawer from './components/MissionDrawer';
import type { DrawerLocation } from './components/MissionDrawer';
import DispatchCard from './components/DispatchCard';
import type { MapMenu } from './components/DispatchCard';
import { taskChoices } from './components/TaskItemFields';
import FloatingPanel from './components/FloatingPanel';
import type { PanelState } from './components/FloatingPanel';
import Icon from './components/Icon';
import { geometryFields } from './components/SchemaForm';
import type { PickMapPoint } from './components/SchemaForm';
import MapSurface, { engines, makeRegistry } from './map/MapSurface';
import type { Basemap, CameraInfo, CursorInfo, DrawTool, EntitySelection, Layers, MapSceneSnapshot, ViewMode } from './map/types';
import type { ClockMode, Config, Drone, ExternalMap, FleetEntry, FleetTransform, Frame, Health, Issue, MissionRequest, Obstacle, PlanNode, PluginGroups, PointENU, RecoveryAction, Selection, SpatialTaskItem, Validation, XY } from './types';
import { clockLabel, online, statusLabel } from './utils/labels';
import { drawingMetrics } from './utils/geo';
import { useAirspaceDraft } from './state/useAirspaceDraft';
import { rememberMission, savedMission, usePresets } from './state/usePresets';
import type { TaskSetup } from './state/usePresets';
import { locateIssue } from './state/validationLocation';
import { parseReplayArchive, serializeReplayArchive } from './state/replayArchive';

const defaults: Frame = { mode: 'indoor', geo_origin: null, geofence_polygon: [], no_fly_zones: [], min_alt: .5, max_alt: 50 };
const initialGroups: PluginGroups = { task: [], planner: [], skill: [], monitor: [], drone: [] };
const initialLayers: Layers = { fence: true, obstacles: true, items: true, plan: true, tracks: true, labels: true, coverage: true };
const initialPanels: Record<'left' | 'right' | 'bottom' | 'camera', PanelState> = {
  left: { open: true, folded: false, z: 21 },
  right: { open: true, folded: false, z: 22 },
  bottom: { open: true, folded: true, z: 20 },
  camera: { open: false, folded: false, z: 23 },
};
type Panel = keyof typeof initialPanels;
type RunContext = { id: string; frame: Frame; mapId?: string; mapName?: string; items: SpatialTaskItem[]; drones: string[] };
type ReplayContext = { fileName: string; mapName?: string; frame: Frame; obstacles: Obstacle[]; items: SpatialTaskItem[]; clockMode?: ClockMode };
const runContextKey = 'ump-run-context';
const EMPTY_SELECTION: EntitySelection = { kind: 'none', id: null };
const emptyObstacles: Obstacle[] = [];
const emptyDraft: PointENU[] = [];
const boundedAlt = (frame: Frame) => Math.min(frame.max_alt, Math.max(frame.min_alt, 3));
const needsFastTelemetry = (drone: Drone) => online(drone) && (
  ['EXECUTING', 'RTL', 'HOVERING'].includes(drone.status) || drone.pose.z > .05 || !!drone.active_cmd_id
);
function isPoint(value: unknown): value is PointENU {
  return !!value && typeof value === 'object' && 'x' in value && 'y' in value && 'z' in value &&
    [value.x, value.y, value.z].every(Number.isFinite);
}

function savedRun(id: string): RunContext | undefined {
  try {
    const saved = JSON.parse(sessionStorage.getItem(runContextKey) ?? 'null') as RunContext | null;
    if (saved?.id === id) return saved;
  } catch { /* 共享运行以服务端状态为准，会话存储补充本页启动时的配置。 */ }
}

export default function App() {
  const [view, setView] = useState<OsView>('home');
  const [fleet, setFleet] = useState<FleetEntry[]>([]);
  const [fleetError, setFleetError] = useState('');
  const [controlId, setControlId] = useState('');
  const fleetVersion = useRef(0);
  const [saved] = useState(savedMission);
  const presets = usePresets();
  const [registry] = useState(makeRegistry);
  const [plugins, setPlugins] = useState(initialGroups);
  const [loadingPlugins, setLoadingPlugins] = useState(false);
  const pluginsRequest = useRef(false);
  const [filtered, setFiltered] = useState<{ taskId: string; mode: Frame['mode']; groups: PluginGroups }>();
  const [taskId, setTaskId] = useState(saved.task_plugin_id ?? '');
  const [taskValue, setTaskValue] = useState<Config>(saved.task_config ?? {});
  const [plannerId, setPlannerId] = useState(saved.planner_plugin_id ?? '');
  const [plannerValue, setPlannerValue] = useState<Config>(saved.planner_config ?? {});
  const [monitors, setMonitors] = useState<Selection[]>(saved.monitors ?? []);
  const [maps, setMaps] = useState<ExternalMap[]>([]);
  const [activeMap, setActiveMap] = useState<ExternalMap | null>(null);
  const airspace = useAirspaceDraft(activeMap);
  const [inline, setInline] = useState<Frame>(saved.frame ?? defaults);
  const [alignment, setAlignment] = useState<FleetTransform>(transformOf(saved.frame ?? defaults));
  const [telemetryFrame, setTelemetryFrame] = useState<Frame>(defaults);
  const [runFrame, setRunFrame] = useState<Frame | null>(null);
  const [runMapId, setRunMapId] = useState<string>();
  const [runMapName, setRunMapName] = useState<string>();
  const [runItems, setRunItems] = useState<SpatialTaskItem[]>([]);
  const [runObstacles, setRunObstacles] = useState(emptyObstacles);
  const [replayContext, setReplayContext] = useState<ReplayContext | null>(null);
  const [restDrones, setDrones] = useState<Drone[]>([]);
  const [selectedDrones, setSelectedDrones] = useState<string[]>(saved.drone_ids ?? []);
  const chosenOnce = useRef(!!saved.drone_ids?.length);
  const [items, setItems] = useState<SpatialTaskItem[]>(saved.items ?? []);
  const [checked, setChecked] = useState<{ key: string; result: Validation }>();
  const [drawer, setDrawer] = useState(false);
  const [location, setLocation] = useState<DrawerLocation>({ section: 'task' });
  const [dialog, setDialog] = useState<'site' | 'launch' | 'plugin-health' | null>(null);
  const [siteFocus, setSiteFocus] = useState<string>();
  const [health, setHealth] = useState<Health>();
  const [restoring, setRestoring] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [toast, setToast] = useState<{ text: string; warn: boolean }>();
  const [alerts, setAlerts] = useState<{ id: string; text: string }[]>([]);
  const knownAlerts = useRef(new Set<string>());
  const [theme, setTheme] = useState<'dark' | 'light'>(() => localStorage.getItem('ump-theme') === 'light' ? 'light' : 'dark');
  const [engine, setEngine] = useState('cesium-3d');
  const [viewMode, setViewMode] = useState<ViewMode>('3d');
  const [basemap, setBasemap] = useState<Basemap>(() => saved.frame?.mode === 'outdoor' ? 'tianditu-img' : 'dark-grid');
  const [grid, setGrid] = useState(true);
  const [layers, setLayers] = useState(initialLayers);
  const [panels, setPanels] = useState(initialPanels);
  const zIndex = useRef(22);
  const [focused, setFocused] = useState(false);
  const [sceneTab, setSceneTab] = useState<SceneTab>('entities');
  const [monitorTab, setMonitorTab] = useState<MonitorTab>('fleet');
  const [cameraDroneId, setCameraDroneId] = useState('');
  const [followDroneId, setFollowDroneId] = useState<string | null>(null);
  const [selection, setSelection] = useState<EntitySelection>(EMPTY_SELECTION);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [diagnosticItem, setDiagnosticItem] = useState<SpatialTaskItem>();
  const [tool, setTool] = useState<DrawTool>('select');
  const [schemaName, setSchemaName] = useState<string>();
  const [monitorPick, setMonitorPick] = useState<{
    label: string; apply: (point: PointENU) => void; monitors: Selection[]; frame: Frame;
  }>();
  const monitorPicker = useRef<PickMapPoint>();
  const [draft, setDraft] = useState<PointENU[]>([]);
  const [menu, setMenu] = useState<MapMenu>();
  const [cursor, setCursor] = useState<CursorInfo>();
  const [camera, setCamera] = useState<CameraInfo>({ height: 600, headingDeg: 0, pitchDeg: -60, scaleLabel: '—', scalePx: 60 });
  const [safeTop, setSafeTop] = useState(60);
  const header = useRef<HTMLElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const refreshSequence = useRef(0);
  const pendingRefresh = useRef<{ generation: number; result: Promise<Drone[]> }>();
  const fitNext = useRef(false);
  const run = useRun();
  const { replayMode } = run;
  const drawerOpen = drawer && !replayMode;
  const baseFrame = activeMap?.frame ?? inline;
  const frame = airspace.draft?.frame ?? baseFrame;
  const reviewing = run.playbackIndex !== null;
  const showRun = run.running || reviewing;
  const displayFrame = replayContext?.frame ?? (showRun && runFrame ? runFrame : frame);
  const displayTool = replayMode ? 'select' : tool;
  const displayDraft = replayMode ? emptyDraft : draft;
  // 任务控制、连接和相机始终取实时机群，历史帧只驱动地图和监控展示。
  const liveDrones = useMemo(() => run.running && run.liveWorld ? Object.values(run.liveWorld.drones) : restDrones,
    [run.running, run.liveWorld, restDrones]);
  const historicalWorld = reviewing ? run.world : null;
  const historicalDrones = useMemo(() => historicalWorld && Object.values(historicalWorld.drones), [historicalWorld]);
  const drones = historicalDrones ?? liveDrones;
  const choices = useMemo(() => taskChoices(liveDrones), [liveDrones]);
  const runDroneIds = new Set(run.log.droneIds ?? Object.values(run.livePlan?.nodes ?? {}).map(node => node.drone_id));
  const canRecover = (drone: Drone) => runDroneIds.has(drone.drone_id) && drone.status === 'HOVERING' && !drone.active_cmd_id;
  const canReturn = !replayMode && (run.running || (run.log.state === 'ABORTED' && !busy && restDrones.some(canRecover)));
  const targets = useMemo(() => Object.values(run.world?.targets ?? {}), [run.world]);
  const obstacles = replayContext?.obstacles ?? (reviewing ? runObstacles : activeMap?.obstacles ?? emptyObstacles);
  const task = plugins.task.find(plugin => plugin.id === taskId);
  const taskCompatible = !!task && (!task.supported_modes.length || task.supported_modes.includes(frame.mode));
  const filterMatches = filtered?.taskId === task?.id && filtered?.mode === frame.mode;
  const compatible = taskCompatible && filterMatches ? filtered!.groups : initialGroups;
  const filtering = taskCompatible && !filterMatches;
  const planner = compatible.planner.find(plugin => plugin.id === plannerId);
  const currentPlannerId = useRef(plannerId);
  currentPlannerId.current = plannerId;
  const schemaFields = useMemo(() => taskCompatible ? geometryFields(task!.config_json_schema) : [], [task, taskCompatible]);
  const mappedItems = useMemo<SpatialTaskItem[]>(() => schemaFields.flatMap<SpatialTaskItem>(field => {
    const value = taskValue[field.name];
    if (field.shape === 'point' && isPoint(value)) return [{ item_id: field.label, kind: 'point', geometry: [value] }];
    if (!Array.isArray(value)) return [];
    if (field.shape === 'polygon' && value.every(pair => Array.isArray(pair) && pair.length === 2 && pair.every(Number.isFinite))) {
      return value.length > 2 ? [{ item_id: field.label, kind: 'area',
        geometry: value.map(([x, y]) => ({ x, y, z: boundedAlt(frame) })) }] : [];
    }
    if (field.shape === 'points') return value.flatMap((point, index) => isPoint(point)
      ? [{ item_id: field.label + ' ' + (index + 1), kind: 'point' as const, geometry: [point] }] : []);
    return [];
  }), [schemaFields, taskValue, frame]);
  const setup = useMemo<TaskSetup>(() => ({ items, drone_ids: selectedDrones, task_plugin_id: taskId,
    task_config: taskValue, planner_plugin_id: plannerId, planner_config: plannerValue, monitors }),
    [items, selectedDrones, taskId, taskValue, plannerId, plannerValue, monitors]);
  const alignmentPending = Object.entries(transformOf(baseFrame)).some(([key, value]) => value !== alignment[key as keyof FleetTransform]);
  const validationKey = useMemo(() => JSON.stringify([activeMap?.map_id, frame, alignment, setup]), [activeMap?.map_id, frame, alignment, setup]);
  const currentValidationKey = useRef(validationKey);
  currentValidationKey.current = validationKey;
  const validation = checked?.key === validationKey ? checked.result : null;
  const setupItems = useMemo(() => [...items, ...mappedItems,
    ...(diagnosticItem && !items.some(item => item.item_id === diagnosticItem.item_id) &&
      !mappedItems.some(item => item.item_id === diagnosticItem.item_id) ? [diagnosticItem] : [])],
    [items, mappedItems, diagnosticItem]);
  const sceneItems = replayContext?.items ?? (showRun ? runItems : setupItems);
  const showRunLayers = showRun || runMapId === activeMap?.map_id;
  const selectedRoute = useMemo(() => {
    if (!selectedNodeId || !run.plan || !showRunLayers) return undefined;
    const node = run.plan.nodes[selectedNodeId];
    if (!node?.drone_id) return undefined;
    const params = node.skill_params;
    const routes = run.nodeRoutes;
    const points = Object.hasOwn(routes, node.node_id) ? routes[node.node_id] :
      isPoint(params?.point) ? [params.point] : isPoint(params) ? [params] : [];
    if (!points.length) return undefined;
    const previous = node.depends_on.find(id => run.plan?.nodes[id]?.drone_id === node.drone_id &&
      Object.hasOwn(routes, id) && routes[id].length);
    const entry = previous !== undefined ? routes[previous].at(-1) : undefined;
    return entry ? [entry, ...points] : points;
  }, [selectedNodeId, run.plan, run.nodeRoutes, showRunLayers]);
  const contextPoint = reviewing ? null : menu?.point ?? null;
  const scene = useMemo<MapSceneSnapshot>(() => ({
    frame: displayFrame, obstacles, items: sceneItems, drones, targets, plan: run.plan,
    tracks: run.tracks, dynamicNfz: run.world?.dynamic_nfz ?? [], layers, theme, selection, tool: displayTool, followDroneId, selectedRoute,
    coverage: showRunLayers ? run.world?.blackboard : undefined, instantPose: reviewing,
    draft: displayTool !== 'select' && displayDraft.length && cursor ? [...displayDraft, { ...cursor.enu, z: 0 }] : displayDraft,
    contextPoint,
  }), [displayFrame, obstacles, sceneItems, drones, targets, run.plan, run.tracks, run.world, showRunLayers, reviewing,
    layers, theme, selection, displayTool, followDroneId, selectedRoute, displayDraft, displayTool !== 'select' ? cursor : null, contextPoint]);

  function notify(text: string, warn = false) { setToast({ text, warn }); }
  function failed(reason: unknown) {
    const message = errorText(reason);
    setError(message);
    notify(message, true);
  }
  function updateDrones(next: Drone[]) {
    setDrones(next);
    const ids = next.filter(online).map(drone => drone.drone_id);
    if (!chosenOnce.current && ids.length) { chosenOnce.current = true; setSelectedDrones(ids); }
  }
  function requestDrones() {
    const generation = refreshSequence.current;
    const result = api.drones().then(drones => {
      if (generation === refreshSequence.current) updateDrones(drones);
      return drones;
    }).finally(() => { pendingRefresh.current = undefined; });
    return pendingRefresh.current = { generation, result };
  }
  async function refreshFleet() {
    const generation = ++fleetVersion.current;
    try {
      const entries = await api.fleet();
      if (fleetVersion.current === generation) { setFleet(entries); setFleetError(''); }
      return entries;
    } catch (reason) {
      if (fleetVersion.current === generation) setFleetError(errorText(reason));
      throw reason;
    }
  }
  function fleetChanged(entries: FleetEntry[]) {
    fleetVersion.current++;
    setFleet(entries);
    setFleetError('');
    refreshSequence.current++;
    if (!run.running) void refresh();
  }
  function switchView(next: OsView) {
    setDialog(null); setMenu(undefined); setView(next);
  }
  async function refresh(announce = false): Promise<Drone[] | undefined> {
    const generation = refreshSequence.current;
    try {
      let request = pendingRefresh.current ?? requestDrones();
      if (request.generation !== generation) {
        // 地图切换时让旧请求先结束，同一时刻最多一个 GET /api/drones。
        await request.result.catch(() => undefined);
        if (generation !== refreshSequence.current) return;
        request = pendingRefresh.current ?? requestDrones();
      }
      const result = await request.result;
      if (generation !== refreshSequence.current) return;
      if (announce) notify('已刷新机群遥测');
      return result;
    } catch (reason) { if (announce) failed(reason); }
  }
  async function refreshPlugins() {
    if (pluginsRequest.current) return;
    pluginsRequest.current = true;
    setLoadingPlugins(true);
    try {
      const next = await api.plugins();
      setFiltered(undefined);
      setChecked(undefined);
      setPlugins(next);
    } catch (reason) { failed(reason); }
    finally { pluginsRequest.current = false; setLoadingPlugins(false); }
  }
  useEffect(() => {
    void refreshPlugins();
    api.maps().then(setMaps).catch(failed);
    const map = api.activeMap().then(active => {
      setActiveMap(active);
      if (active) {
        fitNext.current = true;
        setAlignment(transformOf(active.frame));
        setTelemetryFrame(active.frame);
        setBasemap(active.frame.mode === 'outdoor' ? 'tianditu-img' : 'dark-grid');
      }
      return active;
    }).catch(reason => { failed(reason); return null; });
    void api.healthz().then(async result => {
      setHealth(result);
      const id = result.active_run_id;
      if (!id) { await map; return; }
      const [status, active] = await Promise.all([api.status(id), map]);
      const context = savedRun(id);
      const mission = status.validation?.mission;
      const ids = mission?.assigned_drone_ids ?? context?.drones ??
        [...new Set(Object.values(status.active_graph?.nodes ?? {}).flatMap(node => node.drone_id === null ? [] : [node.drone_id]))];
      setRunFrame(mission?.frame ?? context?.frame ?? active?.frame ?? defaults);
      setRunItems(mission?.items ?? context?.items ?? []);
      setRunMapId(context?.mapId ?? active?.map_id);
      setRunMapName(context?.mapName ?? active?.name);
      setRunObstacles(active?.obstacles ?? emptyObstacles);
      if (ids.length) { chosenOnce.current = true; setSelectedDrones(ids); }
      run.begin(id, ids.length ? ids : undefined, status);
    }).catch(failed).finally(() => setRestoring(false));
  }, []);
  const fastTelemetry = restDrones.some(needsFastTelemetry);
  useEffect(() => {
    let closed = false;
    let timer: number;
    async function poll() {
      await refreshFleet().catch(() => undefined);
      if (!closed) timer = window.setTimeout(poll, view === 'control' ? 250 : 1500);
    }
    void poll();
    return () => { closed = true; window.clearTimeout(timer); };
  }, [view]);
  useEffect(() => {
    if (run.running || replayMode) { refreshSequence.current++; return; }
    if (runFrame && run.id) setTelemetryFrame(runFrame);
    const interval = fastTelemetry ? 240 : 2000;
    let disposed = false;
    let timer: number;
    async function poll() {
      const started = performance.now();
      await refresh();
      if (!disposed) timer = window.setTimeout(poll, Math.max(0, interval - (performance.now() - started)));
    }
    void poll();
    return () => { disposed = true; clearTimeout(timer); };
  }, [run.running, replayMode, fastTelemetry]);
  useEffect(() => {
    // 仅给空选择设默认值，已选择或从预设载入的任务由操作员控制。
    if (taskId) return;
    const next = plugins.task.find(plugin => !plugin.supported_modes.length || plugin.supported_modes.includes(frame.mode));
    if (next) setTaskId(next.id);
  }, [plugins, frame.mode, taskId]);
  useEffect(() => {
    if (!task || !taskCompatible) return;
    const controller = new AbortController();
    const mode = frame.mode;
    api.plugins(task.id, mode, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      if (!result.planner.some(plugin => plugin.id === currentPlannerId.current)) {
        setPlannerId(result.planner[0]?.id ?? '');
        setPlannerValue({});
      }
      setMonitors(previous => previous.filter(entry => result.monitor.some(plugin => plugin.id === entry.plugin_id)));
      setFiltered({ taskId: task.id, mode, groups: result });
    }).catch(reason => {
      if (controller.signal.aborted) return;
      setFiltered({ taskId: task.id, mode, groups: initialGroups });
      failed(reason);
    });
    return () => controller.abort();
  }, [task, taskCompatible, frame.mode]);
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem('ump-theme', theme); }, [theme]);
  useEffect(() => {
    const bar = header.current;
    if (!bar) return;
    const measure = () => setSafeTop(Math.ceil(bar.getBoundingClientRect().height) + 8);
    const observer = new ResizeObserver(measure);
    observer.observe(bar);
    measure();
    return () => observer.disconnect();
  }, [view]);
  useEffect(() => {
    if (fitNext.current) { fitNext.current = false; registry.active?.fitScene(); }
  }, [frame, replayContext, registry]);
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(undefined), 3800);
    return () => clearTimeout(timer);
  }, [toast]);
  useEffect(() => { if (!run.running || reviewing) setMenu(undefined); }, [run.running, reviewing]);
  function persistentAlert(id: string, text: string) {
    if (knownAlerts.current.has(id)) return;
    knownAlerts.current.add(id);
    setAlerts(previous => [...previous, { id, text }]);
  }
  useEffect(() => {
    for (const event of run.liveEvents) if (event.severity === 'CRITICAL') {
      const id = event.event_type === 'EMERGENCY_STOP' ? 'stop:' + run.id : event.event_id;
      const reason = typeof event.payload.reason === 'string' ? ' · ' + event.payload.reason : '';
      persistentAlert(id, statusLabel(event.event_type) + ' · ' + event.source + reason);
    }
    const lastEvent = run.liveEvents.at(-1);
    if (lastEvent && lastEvent.severity !== 'CRITICAL') {
      notify(statusLabel(lastEvent.event_type) + ' · ' + lastEvent.source, lastEvent.severity === 'WARN');
    }
  }, [run.liveEvents]);
  useEffect(() => {
    if (replayMode || !run.log.failure_reason) return;
    const id = run.log.failure_reason === '操作员急停' ? 'stop:' + run.id : 'failure:' + run.id + ':' + run.log.failure_reason;
    persistentAlert(id, run.log.failure_reason);
  }, [replayMode, run.id, run.log.failure_reason]);
  useEffect(() => { setDiagnosticItem(undefined); }, [validationKey]);
  useEffect(() => { setSelectedNodeId(null); }, [run.id]);

  const patchPanel = (id: Panel, values: Partial<PanelState>) =>
    setPanels(previous => ({ ...previous, [id]: { ...previous[id], ...values } }));
  const showPanel = (id: Panel) => { setFocused(false); patchPanel(id, { open: true, folded: false, z: ++zIndex.current }); };
  function focusMap(point: PointENU) {
    setFollowDroneId(null);
    registry.active?.flyTo(point);
  }
  function select(value: EntitySelection, focus = false) {
    setSelection(value);
    setSelectedNodeId(null);
    if (value.kind === 'none') return;
    setMonitorTab('details'); showPanel('right');
    const detail = entityDetail(value, drones, targets, sceneItems, obstacles);
    if (focus && detail?.point) focusMap(detail.point);
  }

  function drawInto(next: DrawTool, field?: string) {
    if (replayMode) return;
    if ((run.running || busy || restoring) && next !== 'select') return;
    if (next === 'select') { exitDrawing(); return; }
    setTool(next); setDraft([]); setMenu(undefined); setSchemaName(field); setMonitorPick(undefined);
    if (dialog === 'site') setDialog(null);
    if (!drawer && !field) { setSceneTab('draw'); showPanel('left'); }
  }
  function exitDrawing() {
    setTool('select'); setDraft([]); setSchemaName(undefined); setMonitorPick(undefined);
  }
  // RJSF 可能复用未变化的字段组件，从 ref 读取当前配置再开始选点。
  monitorPicker.current = (label, apply) => {
    if (replayMode || run.running || busy || restoring) return;
    drawInto('point');
    setMonitorPick({ label, apply, monitors, frame });
  };
  // 配置被编辑或切换坐标系后，旧表单的回填函数可能已指向其他数组项。
  useEffect(() => {
    if (monitorPick && (monitorPick.monitors !== monitors || monitorPick.frame !== frame || !drawer || run.running)) exitDrawing();
  }, [monitorPick, monitors, frame, drawer, run.running]);
  function completeDrawing(points: PointENU[]) {
    if (replayMode || tool === 'select' || run.running || busy) return;
    if (monitorPick) {
      if (!points.length) return;
      if (monitorPick.monitors === monitors && monitorPick.frame === frame) monitorPick.apply(points[0]);
      exitDrawing();
      return;
    }
    const clean = points.filter((point, index) => !points.slice(0, index).some(previous => Math.hypot(previous.x - point.x, previous.y - point.y) < .09));
    const minimum = tool === 'point' ? 1 : tool === 'corridor' ? 2 : 3;
    if (clean.length < minimum) { notify('至少需要 ' + minimum + ' 个不同的顶点。', true); return; }
    const geometry = clean.map(point => ({ ...point, z: boundedAlt(frame) }));
    const pairs = clean.map(point => [point.x, point.y] as XY);
    if (tool === 'fence' || tool === 'nfz') {
      if (drawingMetrics(clean).area === 0) { notify('请画出有面积的空域。', true); return; }
      editAirspace(previous => tool === 'fence' ? { ...previous, geofence_polygon: pairs } :
        { ...previous, no_fly_zones: [...previous.no_fly_zones, pairs] });
    } else if (schemaName) {
      const field = schemaFields.find(entry => entry.name === schemaName);
      setTaskValue(previous => ({ ...previous, [schemaName]: field?.shape === 'point' ? geometry[0]
        : field?.shape === 'points' ? [...(Array.isArray(previous[schemaName]) ? previous[schemaName] : []), geometry[0]] : pairs }));
    } else {
      const kind = tool;
      const id = kind + '_' + crypto.randomUUID().slice(0, 7);
      setItems(previous => [...previous, { item_id: id, kind, geometry, priority: 1 }]);
    }
    exitDrawing();
  }
  function mapClick(point: PointENU) {
    if (replayMode) return;
    setMenu(undefined);
    if (tool === 'point') completeDrawing([point]);
    else if (tool !== 'select') setDraft(previous => {
      const tail = previous.at(-1);
      return tail && Math.hypot(tail.x - point.x, tail.y - point.y) < .09 ? previous : [...previous, point];
    });
  }
  const undoPoint = () => setDraft(previous => previous.slice(0, -1));
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (view !== 'mission' || replayMode || event.defaultPrevented || event.isComposing || event.metaKey || event.ctrlKey || event.altKey || dialog) return;
      if (event.target instanceof Element && event.target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])')) return;
      if (event.key === 'Escape') {
        setMenu(undefined);
        if (tool !== 'select') { event.preventDefault(); exitDrawing(); }
      } else if (tool !== 'select' && event.key === 'Backspace') {
        event.preventDefault(); undoPoint();
      } else if (tool !== 'select' && tool !== 'point' && event.key === 'Enter') {
        event.preventDefault(); completeDrawing(draft);
      }
    }
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  });
  function editAirspace(change: (frame: Frame) => Frame) {
    if (replayMode || busy || run.running) return;
    if (activeMap) airspace.edit(change);
    else {
      const next = change(inline);
      setInline(next);
      if (next.mode !== inline.mode) setBasemap(next.mode === 'outdoor' ? 'tianditu-img' : 'dark-grid');
    }
  }
  function removeZone(index: number) {
    editAirspace(previous => ({ ...previous, no_fly_zones: previous.no_fly_zones.filter((_, current) => current !== index) }));
  }
  async function showActiveMap(active: ExternalMap, fit: boolean) {
    refreshSequence.current++;
    fitNext.current = fit;
    setActiveMap(active);
    setAlignment(transformOf(active.frame));
    setTelemetryFrame(active.frame);
    if (fit) setBasemap(active.frame.mode === 'outdoor' ? 'tianditu-img' : 'dark-grid');
    await refresh();
    return active;
  }
  async function activate(id: string, transform?: FleetTransform, fit = true) {
    refreshSequence.current++;
    return showActiveMap(await api.activateMap(id, transform), fit);
  }
  function importMapFromSim() {
    void mapAction(async () => {
      refreshSequence.current++;
      const active = await api.importMapFromSim();
      await showActiveMap(active, true);
      setMaps(await api.maps());
      notify('已激活地图 ' + active.name);
    });
  }
  async function mapAction(work: () => Promise<unknown>) {
    if (replayMode) return;
    setBusy(true); setError('');
    try { await work(); } catch (reason) { failed(reason); } finally { setBusy(false); }
  }
  function saveEditedMap() {
    const pending = airspace.draft;
    if (replayMode || !activeMap || !pending || run.running || busy) return;
    const name = pending.name.trim();
    if (!name) { notify('请填写空域修订名称。', true); return; }
    if (pending.frame.min_alt > pending.frame.max_alt) {
      notify('请检查空域的最低和最高高度。', true); return;
    }
    void mapAction(async () => {
      const imported = await api.importMap({ ...activeMap, map_id: pending.id, name, frame: pending.frame });
      await activate(imported.map_id, transformOf(pending.frame), false);
      airspace.discard();
      setMaps(await api.maps());
      notify('已保存并激活 ' + imported.name);
    });
  }
  function open(which: 'site') {
    if (replayMode) return;
    setError(''); setDialog(which); setMenu(undefined); setSiteFocus(undefined);
  }
  function navigate(next: DrawerLocation) {
    setDrawer(true); setLocation(next);
  }
  function focusIssue(issue: Issue) {
    const result = validation ?? run.log.validation;
    const compiled = result?.mission?.items ?? [];
    const { destination, item, droneId } = locateIssue(issue, [...items, ...compiled, ...mappedItems], liveDrones, selectedDrones, monitors);
    if (destination.section === 'site') { open('site'); setSiteFocus(destination.field); }
    else navigate(destination);
    setSelectedNodeId(null);
    if (item) {
      setDiagnosticItem(item);
      setSelection({ kind: 'item', id: item.item_id });
      if (item.geometry.length === 1) focusMap(item.geometry[0]);
      else if (item.geometry.length > 1) { setFollowDroneId(null); registry.active?.fitScene(item.geometry); }
    } else if (droneId) {
      setSelection({ kind: 'drone', id: droneId });
      const drone = liveDrones.find(entry => entry.drone_id === droneId);
      if (drone) focusMap(drone.pose);
    }
  }
  function loadSetup(next: TaskSetup) {
    exitDrawing();
    setTaskId(next.task_plugin_id); setTaskValue(next.task_config);
    setPlannerId(next.planner_plugin_id); setPlannerValue(next.planner_config);
    setMonitors(next.monitors); setItems(next.items);
    chosenOnce.current = true; setSelectedDrones(next.drone_ids);
    setSelection(EMPTY_SELECTION); setChecked(undefined);
  }
  function pickTask(id: string) {
    if (id === taskId || run.running) return;
    exitDrawing();
    setChecked(undefined);
    setFiltered(undefined);
    setPlannerId('');
    setPlannerValue({});
    setTaskId(id);
    setTaskValue({});
  }
  function recoverDrone(id: string, action: RecoveryAction) {
    if (reviewing || replayMode) return;
    void mapAction(async () => {
      await api.recoverDrone(id, action);
      await refresh();
      notify(id + (action === 'standby' ? ' 已恢复待命' : ' 已发送返航指令'));
    });
  }
  const launchBlocked = !!airspace.draft || alignmentPending || tool !== 'select';
  function missionBody(): MissionRequest {
    return { ...(!activeMap && { frame: inline }), ...setup };
  }
  async function precheck() {
    if (replayMode || busy || restoring || run.running || filtering) return;
    const key = validationKey;
    const issues: Issue[] = [];
    if (airspace.draft) issues.push({ code: 'AIRSPACE_DRAFT', location: 'frame', message: '请先保存或放弃空域草稿。' });
    if (alignmentPending) issues.push({ code: 'ALIGNMENT_PENDING', location: 'frame.fleet_transform', message: '请先应用机群对齐。' });
    if (tool !== 'select') issues.push({ code: 'DRAW_PENDING', location: 'items', message: '请先完成或退出当前标绘。' });
    if (!task) issues.push({ code: 'NO_TASK', location: 'task_plugin_id', message: '请选择任务插件。' });
    else if (!taskCompatible) issues.push({ code: 'INCOMPATIBLE_TASK_MODE', location: 'task_plugin_id', message: '该任务插件不支持当前场地模式。' });
    if (!planner) issues.push({ code: 'NO_PLANNER', location: 'planner_plugin_id', message: '请选择兼容规划器。' });
    if (!selectedDrones.length) issues.push({ code: 'NO_ASSIGNED_DRONES', location: 'drone_ids', message: '请至少选择一架无人机。' });
    navigate({ section: 'result' });
    setError('');
    setChecked(undefined);
    if (issues.length) {
      setChecked({ key, result: { ok: false, issues, skill_mapping: {} } });
      setLocation({ section: 'result', focusIssue: true });
      return;
    }
    setBusy(true);
    try {
      const result = await api.validate(missionBody());
      if (currentValidationKey.current === key) setChecked({ key, result });
    } catch (reason) {
      const result = reason instanceof ApiError && reason.validation ? reason.validation :
        { ok: false, issues: [{ code: 'PRECHECK_REQUEST', location: '', message: errorText(reason) }], skill_mapping: {} };
      if (currentValidationKey.current === key) setChecked({ key, result });
    } finally {
      setBusy(false);
      if (currentValidationKey.current === key) setLocation({ section: 'result', focusIssue: true });
    }
  }
  function requestLaunch() {
    if (replayMode || busy || restoring || run.running || filtering) return;
    if (validation?.ok && !launchBlocked) setDialog('launch');
    else void precheck();
  }
  async function launch() {
    if (replayMode || busy || run.running || launchBlocked || !validation?.ok) return;
    const body = missionBody(), check = validation;
    setBusy(true); setError('');
    try {
      const response = await api.start(body);
      const context: RunContext = { id: response.run_id, frame: check.mission?.frame ?? body.frame ?? baseFrame,
        mapId: activeMap?.map_id, mapName: activeMap?.name,
        items: check.mission?.items ?? setupItems, drones: check.mission?.assigned_drone_ids ?? body.drone_ids };
      setRunFrame(context.frame);
      setRunMapId(context.mapId);
      setRunMapName(context.mapName);
      setRunItems(context.items);
      setRunObstacles(activeMap?.obstacles ?? emptyObstacles);
      setDialog(null); setDrawer(false); exitDrawing(); setChecked(undefined);
      setMonitorTab('fleet'); showPanel('right');
      run.begin(response.run_id, context.drones);
      try {
        sessionStorage.setItem(runContextKey, JSON.stringify(context));
        rememberMission(body);
      } catch { /* 运行已在服务端开始，浏览器存储只补充刷新后的上下文。 */ }
      notify('任务已启动');
    } catch (reason) {
      setDialog(null);
      const result = reason instanceof ApiError && reason.validation ? reason.validation :
        { ok: false, issues: [{ code: 'LAUNCH_REQUEST', location: '', message: errorText(reason) }], skill_mapping: {} };
      setChecked({ key: validationKey, result });
      navigate({ section: 'result', focusIssue: true });
    } finally { setBusy(false); }
  }
  function pickNode(node: PlanNode) {
    setSelectedNodeId(node.node_id);
    setSelection(node.drone_id ? { kind: 'drone', id: node.drone_id } : EMPTY_SELECTION);
  }
  async function stop(mode: 'HOVER' | 'RTL') {
    if (replayMode || !run.id) return;
    if (run.running) {
      try {
        await api.stop(run.id, mode);
        persistentAlert('stop:' + run.id, mode === 'HOVER' ? '已提交悬停急停' : '已提交返航急停');
      }
      catch (reason) { failed(reason); }
      return;
    }
    if (mode !== 'RTL' || !canReturn) return;
    await mapAction(async () => {
      const fleet = await refresh();
      if (!fleet) throw new ApiError('暂时无法读取返航机群状态。');
      const hovering = fleet.filter(canRecover);
      const results = await Promise.allSettled(hovering.map(drone => api.recoverDrone(drone.drone_id, 'RTL')));
      await refresh();
      if (!hovering.length) {
        notify('本次任务已没有等待返航的悬停无人机');
        return;
      }
      const messages = results.map((result, index) => {
        const id = hovering[index].drone_id;
        return result.status === 'fulfilled' ? id + ' 已发送返航指令' : id + ' 返航失败：' + errorText(result.reason);
      });
      if (results.some(result => result.status === 'rejected')) throw new ApiError(messages.join('。'));
      notify(messages.join('。'));
    });
  }
  async function inject(kind: 'TARGET_DETECTED' | 'NEW_TASK_ITEM', payload: Config) {
    if (replayMode || !run.id || !run.running || reviewing) throw new ApiError('任务当前无法接收事件。');
    const response = await api.inject(run.id, kind, payload);
    setMenu(current => current === menu ? undefined : current);
    notify(response.published ? '事件已提交给任务调度器' : '同类事件已提交，请稍候');
  }
  function updateItem(id: string, changes: Partial<SpatialTaskItem>) {
    const nextId = changes.item_id ?? id;
    setItems(previous => previous.map(item => {
      const next = item.item_id === id ? { ...item, ...changes } : item;
      return nextId !== id && next.dependencies?.includes(id)
        ? { ...next, dependencies: next.dependencies.map(dependency => dependency === id ? nextId : dependency) } : next;
    }));
    if (nextId !== id && selection.kind === 'item' && selection.id === id) setSelection({ kind: 'item', id: nextId });
  }

  function saveReplay() {
    try {
      const snapshot = run.snapshotForArchive();
      if (!snapshot) throw new Error('当前没有可保存的回看帧。');
      const archive = serializeReplayArchive({ ...snapshot, savedAt: new Date().toISOString(),
        frame: replayContext?.frame ?? runFrame ?? baseFrame, obstacles: replayContext?.obstacles ?? runObstacles,
        items: replayContext?.items ?? runItems, mapName: replayContext ? replayContext.mapName : runMapName,
        clockMode: replayContext ? replayContext.clockMode : health?.clock_mode });
      const date = archive.saved_at.slice(0, 19).replace(/[-:]/g, '').replace('T', '_');
      const id = archive.run_id.replace(/[\\/:*?"<>|]/g, '-');
      const link = document.createElement('a');
      const url = URL.createObjectURL(new Blob([JSON.stringify(archive)], { type: 'application/json' }));
      try {
        link.href = url;
        link.download = 'ump-replay-' + id + '-' + date + '.json';
        link.click();
      } finally { window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
      notify('已保存回看文件（' + archive.frames.length + ' 帧）');
    } catch (reason) { notify('保存回看失败：' + errorText(reason), true); }
  }

  async function loadReplayFile(file: File) {
    if (run.running || busy || restoring) return;
    setBusy(true);
    try {
      const contents = await file.text().catch(() => { throw new Error('无法读取所选文件。'); });
      let raw: unknown;
      try { raw = JSON.parse(contents); } catch { throw new Error('文件内容不是有效的 JSON。'); }
      const { timeline, events, runId, log, ...context } = parseReplayArchive(raw);
      // 回放只切换展示数据，保留活动地图、任务表单和正在标绘的草稿。
      fitNext.current = true;
      setReplayContext({ ...context, fileName: file.name });
      setSelection(EMPTY_SELECTION); setSelectedNodeId(null); setFollowDroneId(null); setCursor(undefined); setMenu(undefined);
      setDialog(null);
      run.loadReplay(timeline, events, runId, log);
      showPanel('bottom');
      notify('已载入回放：' + file.name + '（' + timeline.frames.length + ' 帧）');
    } catch (reason) { notify('加载回放失败：' + errorText(reason), true); }
    finally { setBusy(false); }
  }

  function exitReplay() {
    fitNext.current = true;
    setReplayContext(null);
    setSelection(EMPTY_SELECTION); setSelectedNodeId(null); setFollowDroneId(null); setCursor(undefined);
    run.exitReplay();
  }

  const chosen = entityDetail(selection, drones, targets, sceneItems, obstacles);
  const metrics = drawingMetrics(draft);
  const toggleFocus = () => setFocused(value => !value);
  const restoringRun = restoring && !!health?.active_run_id;
  return <div className="os-shell">
    <OsHeader view={view} navigate={switchView} theme={theme} toggleTheme={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
      clock={health?.clock_mode} connected={fleet.length} activated={fleet.filter(drone => drone.activated).length}
      running={run.running || restoringRun} state={restoringRun ? '同步中' : run.log.state} />
    <div className="os-content">
    {view === 'home' && <HomePortal fleet={fleet} site={activeMap?.name ?? '内联场地'} runState={run.log.state}
      navigate={switchView} error={fleetError} />}
    {view === 'fleet' && <FleetManagementView entries={fleet} plugins={plugins.drone} running={run.running || restoringRun}
      refresh={refreshFleet} onChange={fleetChanged} error={fleetError}
      openControl={id => { setControlId(id); switchView('control'); }} />}
    {view === 'control' && <SingleControlView fleet={fleet} selectedId={controlId} setSelectedId={setControlId}
      frame={baseFrame} obstacles={activeMap?.obstacles ?? emptyObstacles} theme={theme} running={run.running || restoringRun}
      openFleet={() => switchView('fleet')} />}
    {view === 'mission' && <main className={'console' + (drawerOpen ? ' with-drawer' : '')} style={{ '--safe-top': safeTop + 'px' } as CSSProperties}>
    <header className="command-bar" ref={header}>
      <div className="command-group command-setup">
        <button disabled={replayMode} aria-expanded={drawerOpen} aria-controls="mission-drawer" onClick={() => { setDrawer(value => !value); setMenu(undefined); }}>
          <Icon name="config" />任务编排</button>
        <button disabled={replayMode} onClick={() => open('site')}><Icon name="map" />场地与对齐</button>
        {replayContext ? <div className="command-replay">
          <span className="badge replay-label">离线回放</span>
          {replayContext.mapName && <span className="replay-file" title={replayContext.mapName}>{replayContext.mapName}</span>}
          <button type="button" className="replay-exit" disabled={busy} onClick={exitReplay}>退出回放</button>
        </div> : <button className="summary-pill" onClick={() => open('site')} title={activeMap?.name ?? '内联场地'}>
          <span>{activeMap?.name ?? '内联场地'}</span><Badge state={run.log.state} /></button>}
      </div>
      <div className="command-group command-options">
        {!replayMode && <button className="online-pill" onClick={() => switchView('fleet')}>
          <i className={liveDrones.some(online) ? 'online' : ''} />已激活可用 {liveDrones.filter(online).length} 架 · 管理机群</button>}
        {replayContext ? <span className="pill">{clockLabel(replayContext.clockMode)}</span> :
          health && <span className="pill" title={health.loaded_plugins + ' 个插件已加载'}>{clockLabel(health.clock_mode)}</span>}
        {!replayMode && health?.status === 'degraded' && !!health.plugin_errors.length &&
          <button className="danger plugin-health" onClick={() => setDialog('plugin-health')}>插件降级 · {health.plugin_errors.length}</button>}
        <select aria-label="地图引擎" value={engine} onChange={event => { setEngine(event.target.value); setMenu(undefined); }}>
          {engines.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
      </div>
      <div className="command-group command-layout" aria-label="浮动面板管理">
        {([['left', '场景'], ['right', '监控'], ['bottom', '时间轴'], ['camera', '相机']] as [Panel, string][]).map(([id, label]) =>
          <button key={id} aria-pressed={panels[id].open && !focused} onClick={() => {
            if (panels[id].open && !focused && !panels[id].folded) patchPanel(id, { open: false }); else showPanel(id);
          }}>{label}</button>)}
        <button aria-pressed={focused} onClick={toggleFocus}>专注地图</button>
        <button onClick={() => { setPanels(initialPanels); setFocused(false); zIndex.current = 22; }}>复位布局</button>
      </div>
      <div className="command-group command-execute">
        <button className="primary" disabled={replayMode || restoring || run.running || busy || filtering} onClick={requestLaunch}>
          <Icon name="play" />启动任务</button>
      </div>
      <div className="command-group command-safety" role="group" aria-label="安全控制区">
        <span>安全控制</span>
        <button className="danger" disabled={!run.running} onClick={() => void stop('HOVER')}><Icon name="pause" />悬停急停</button>
        <button className="danger" disabled={!canReturn} onClick={() => void stop('RTL')}><Icon name="home" />{run.running ? '返航急停' : '返航'}</button>
      </div>
    </header>
    <input ref={fileInput} type="file" hidden accept=".geojson,.json,application/json" aria-label="选择地图文件" onChange={event => {
      const file = event.target.files?.[0];
      event.target.value = '';
      if (!file || replayMode || airspace.draft || busy || run.running) return;
      void mapAction(async () => {
        let data: unknown;
        try { data = JSON.parse(await file.text()); } catch { throw new ApiError('地图文件不是有效的 JSON。'); }
        const hasName = data && typeof data === 'object' && ('name' in data || 'properties' in data &&
          data.properties && typeof data.properties === 'object' && 'name' in data.properties);
        const imported = await api.importMap(data, hasName ? undefined : file.name.replace(/\.(geojson|json)$/i, ''));
        setMaps(await api.maps());
        await activate(imported.map_id);
        notify('已激活地图 ' + imported.name);
      });
    }} />
    <div className="map-workspace">
    <MapSurface registry={registry} engine={engine} scene={scene} mode={viewMode} basemap={replayMode ? 'dark-grid' : basemap} grid={grid}
      onFallback={() => { setEngine('flat-2d'); notify('Cesium 地图无法渲染，已切换到 ENU 平面。', true); }}
      callbacks={{ onCursorMove: setCursor, onCameraChange: setCamera, onMapClick: mapClick,
        onMapDblClick: () => completeDrawing(draft), onSelectEntity: (kind, id) => select({ kind, id }),
        onContextMenu: (point, x, y) => {
          if (!replayMode && run.running && !reviewing) setMenu({ point, x, y });
        } }} />
    <div className="map-toolbar">
    {!replayMode && !!alerts.length && <aside className="critical-banner" role="alert">
      <div><strong>严重告警</strong><ul>{alerts.map(alert => <li key={alert.id}>{alert.text}</li>)}</ul></div>
      <button aria-label="关闭严重告警" onClick={() => setAlerts([])}>×</button>
    </aside>}
    <nav className="quick-tools" aria-label="快捷地图操作">
      <button onClick={() => { setFollowDroneId(null); registry.active?.fitScene(drones.length ? drones.map(drone => drone.pose) : undefined); }}>
        <Icon name="locate" />定位机队</button>
      <button onClick={toggleFocus}><Icon name="focus" />{focused ? '退出专注' : '专注地图'}</button>
      <button disabled={replayMode} onClick={() => { setSceneTab('draw'); showPanel('left'); }}><Icon name="draw" />标绘工具</button>
      <button onClick={() => { setSceneTab('layers'); showPanel('left'); }}><Icon name="layers" />业务图层</button>
    </nav>
    {!replayMode && airspace.draft && <section className="airspace-draft" aria-label="空域草稿">
      <strong>空域草稿</strong>
      <fieldset className="setup-fields" disabled={busy || run.running || restoring}>
        <label>修订名称<input aria-label="空域修订名称" value={airspace.draft.name}
          onChange={event => airspace.rename(event.target.value)} /></label>
        <details><summary>静态禁飞区 · {frame.no_fly_zones.length} 个</summary>
          <NoFlyZones zones={frame.no_fly_zones} remove={removeZone} /></details>
        <button onClick={() => { exitDrawing(); airspace.discard(); }}>放弃草稿</button>
        <button className="primary" disabled={tool !== 'select'} onClick={saveEditedMap}>保存并激活空域版本</button>
      </fieldset>
    </section>}
    {!replayMode && tool !== 'select' && <div className="draw-banner">
      <Icon name="draw" /><b>{monitorPick ? '地图选点 · ' + monitorPick.label :
        toolNames[tool] + (schemaName ? ' · ' + (schemaFields.find(field => field.name === schemaName)?.label ?? '') : '')}</b>
      {monitorPick ? <span>单击地图确定位置</span> : <span>{draft.length} 个顶点 · {metrics.length.toFixed(2)} m</span>}
      {draft.length >= 3 && ['area', 'fence', 'nfz'].includes(tool) && <span>面积 {metrics.area.toFixed(2)} m²</span>}
      {tool !== 'point' && <button disabled={!draft.length} onClick={undoPoint}>撤销上一点</button>}
      {tool !== 'point' && <button onClick={() => completeDrawing(draft)}>完成标绘</button>}
      <button onClick={exitDrawing}>退出标绘</button>
    </div>}
    </div>
    {(!focused && (!drawerOpen || displayTool === 'select')) && <>
      <FloatingPanel title="场景与标绘" icon={<Icon name="layers" />} dock="left" panel={panels.left} safeTop={safeTop}
        onChange={values => patchPanel('left', values)} onRaise={() => patchPanel('left', { z: ++zIndex.current })}>
        <ScenePanel tab={sceneTab} setTab={setSceneTab} drones={drones} targets={targets} readOnly={replayMode}
          items={!replayMode && sceneTab === 'draw' ? items : sceneItems}
          obstacles={obstacles} layers={layers} changeLayer={key => setLayers(previous => ({ ...previous, [key]: !previous[key] }))}
          tool={displayTool} drawInto={drawInto} selection={selection} select={select} running={run.running || restoring || busy} choices={choices}
          updateItem={updateItem}
          removeItem={id => setItems(previous => previous.filter(item => item.item_id !== id))} />
      </FloatingPanel>
      <FloatingPanel title="运行监控与详情" icon={<Icon name="monitor" />} dock="right" panel={panels.right} safeTop={safeTop}
        onChange={values => patchPanel('right', values)} onRaise={() => patchPanel('right', { z: ++zIndex.current })}>
        <MonitorPanel tab={monitorTab} setTab={setMonitorTab} run={run} drones={drones} frame={displayFrame}
          detail={chosen} focus={focusMap} validation={replayMode ? null : validation} onIssue={focusIssue} error={replayMode ? '' : error}
          followId={followDroneId} follow={id => setFollowDroneId(previous => previous === id ? null : id)}
          showCamera={id => { setCameraDroneId(id); showPanel('camera'); }} recover={recoverDrone} busy={busy || restoring} />
      </FloatingPanel>
      <FloatingPanel title="执行时间轴" icon={<Icon name="timeline" />} dock="bottom" panel={panels.bottom} safeTop={safeTop}
        onChange={values => patchPanel('bottom', values)} onRaise={() => patchPanel('bottom', { z: ++zIndex.current })}>
        <TimelinePanel run={run} clockMode={replayContext ? replayContext.clockMode : health?.clock_mode}
          selectedNodeId={selectedNodeId} pickNode={pickNode} archive={{ fileName: replayContext?.fileName,
            loadDisabled: busy || restoring, save: saveReplay, load: file => void loadReplayFile(file), exit: exitReplay }} />
      </FloatingPanel>
    </>}
    <CameraPanel drones={liveDrones} reviewing={reviewing} replayMode={replayMode} selection={cameraDroneId} setSelection={setCameraDroneId}
      panel={focused ? { ...panels.camera, open: false } : panels.camera} safeTop={safeTop}
      onChange={values => patchPanel('camera', values)} onRaise={() => patchPanel('camera', { z: ++zIndex.current })} />
    <nav className="map-controls" aria-label="地图工具">
      <button title="指北" className="compass" onClick={() => registry.active?.northUp()}>
        <span style={{ transform: 'rotate(' + -camera.headingDeg + 'deg)' }}>▲<small>N</small></span></button>
      <button title="放大" onClick={() => registry.active?.zoomIn()}><Icon name="plus" /></button>
      <button title="缩小" onClick={() => registry.active?.zoomOut()}><Icon name="minus" /></button>
      <button title="初始视角" onClick={() => { setFollowDroneId(null); registry.active?.resetView(); }}><Icon name="home" /></button>
      <button title="切换 3D / 2D" disabled={engine === 'flat-2d'} onClick={() => setViewMode(viewMode === '3d' ? '2d' : '3d')}>
        {engine === 'flat-2d' ? '2D' : viewMode.toUpperCase()}</button>
      {!replayMode && <details className="basemap-picker"><summary title="切换底图"><Icon name="layers" /></summary><div>
        {([['tianditu-img', '天地图影像'], ['tianditu-vec', '天地图矢量'], ['dark-grid', '离线网格']] as [Basemap, string][]).map(([id, label]) =>
          <button key={id} className={basemap === id ? 'selected' : ''} onClick={event => {
            setBasemap(id); event.currentTarget.closest('details')!.open = false;
          }}>{label}</button>)}
      </div></details>}
      <button title="ENU 网格" aria-pressed={grid} onClick={() => setGrid(!grid)}><Icon name="grid" /></button>
      <button title="全屏" onClick={() => {
        const action = document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
        action.catch(failed);
      }}><Icon name="focus" /></button>
    </nav>
    <div className="legend"><span className="plan">计划航线</span><span className="track">实测轨迹</span>
      <span className="nfz">禁飞区</span><span className="area">作业区</span></div>
    <footer className="status-bar">
      <span className="scale" style={{ width: Math.max(44, camera.scalePx) }}>{camera.scaleLabel}</span>
      <div className="status-values"><span>经 {cursor?.lon?.toFixed(5) ?? '—'}°</span><span>纬 {cursor?.lat?.toFixed(5) ?? '—'}°</span>
        <span>ENU {cursor ? cursor.enu.x.toFixed(1) + ', ' + cursor.enu.y.toFixed(1) : '—'} m</span>
        <span>视高 {camera.height.toFixed(0)} m</span><span>方位 {camera.headingDeg.toFixed(0)}°</span>
        <span>俯仰 {camera.pitchDeg.toFixed(0)}°</span><strong>{displayFrame.mode === 'outdoor' ? '室外 WGS84' : '室内 ENU'}</strong>
      </div>
    </footer>
    </div>
    {menu && run.running && !reviewing && <DispatchCard key={menu.x + ':' + menu.y + ':' + menu.point.x + ':' + menu.point.y}
      menu={menu} safeTop={safeTop + (header.current?.getBoundingClientRect().top ?? 0)} altitude={boundedAlt(displayFrame)}
      choices={choices} close={() => setMenu(undefined)} submit={inject} />}
    {toast && <aside className={'toast ' + (toast.warn ? 'warn' : '')} role="status"><span>{toast.text}</span>
      <button aria-label="关闭提示" onClick={() => setToast(undefined)}>×</button></aside>}
    <MissionDrawer open={drawerOpen} close={() => setDrawer(false)} location={location} navigate={navigate}
      task={task} taskId={taskId} tasks={plugins.task} mode={frame.mode} taskCompatible={taskCompatible}
      taskValue={taskValue} setTask={setTaskValue} pickTask={pickTask}
      refreshPlugins={() => void refreshPlugins()} loadingPlugins={loadingPlugins}
      planner={planner} planners={compatible.planner} plannerValue={plannerValue} setPlanner={setPlannerValue}
      pickPlanner={id => { if (id !== plannerId) { setPlannerId(id); setPlannerValue({}); } }}
      monitors={monitors} monitorOptions={compatible.monitor} setMonitors={setMonitors}
      drones={liveDrones} selectedDrones={selectedDrones} toggleDrone={id => {
        chosenOnce.current = true;
        setSelectedDrones(current => current.includes(id) ? current.filter(value => value !== id) : [...current, id]);
      }} refresh={() => void refresh(true)} items={items} clearItems={() => { setItems([]); setSelection(EMPTY_SELECTION); }}
      focusItem={id => select({ kind: 'item', id }, true)} hasSchemaGeometry={mappedItems.length > 0}
      drawInto={drawInto} schemaFields={schemaFields} pickMonitorPoint={(label, apply) => monitorPicker.current?.(label, apply)}
      validation={validation} onIssue={focusIssue} validate={() => void precheck()} launch={requestLaunch}
      blocked={launchBlocked} busy={busy || restoring} running={run.running} filtering={filtering}
      setup={setup} presets={presets} loadSetup={loadSetup} />
    {dialog === 'site' && <SiteDialog active={activeMap} maps={maps} frame={frame} editAirspace={editAirspace}
      draft={!!airspace.draft} focusField={siteFocus} chosenMap={id => void mapAction(() => activate(id))}
      importMap={() => fileInput.current?.click()} importMapFromSim={importMapFromSim} drones={liveDrones}
      refresh={() => void refresh(true)} transform={alignment} setTransform={setAlignment} telemetryFrame={telemetryFrame}
      applyAlignment={() => void mapAction(async () => {
        if (activeMap) await activate(activeMap.map_id, alignment, false);
        else setInline({ ...inline, fleet_transform: alignment, mocap_transform: alignment });
        notify(activeMap ? '机群对齐已应用' : '机群对齐已写入任务场地');
      })} drawInto={drawInto} removeZone={removeZone} error={error} busy={busy || restoring}
      running={run.running} close={() => setDialog(null)} />}
    {dialog === 'launch' && <Modal title="发射前确认" small onClose={() => { if (!busy) setDialog(null); }} footer={<>
      <button disabled={busy} onClick={() => setDialog(null)}>返回编排</button>
      <button className="primary" disabled={busy || launchBlocked || !validation?.ok} onClick={() => void launch()}>确认启动任务</button>
    </>}>
      <dl className="detail launch-summary">
        <div><dt>场地</dt><dd>{activeMap?.name ?? '内联场地'}</dd></div>
        <div><dt>参与机群</dt><dd>{validation?.mission?.assigned_drone_ids.length ?? selectedDrones.length} 架</dd></div>
        <div><dt>任务插件</dt><dd>{task?.name || task?.id}</dd></div>
        <div><dt>规划器</dt><dd>{planner?.name || planner?.id}</dd></div>
        <div><dt>监控器</dt><dd>{monitors.map(entry => compatible.monitor.find(plugin => plugin.id === entry.plugin_id)?.name || entry.plugin_id).join('、') || '未手动配置'}</dd></div>
      </dl>
    </Modal>}
    {dialog === 'plugin-health' && health && <Modal title="插件加载失败" onClose={() => setDialog(null)}>
      <div className="plugin-errors">{health.plugin_errors.map(({ path, plugin_id, error }, index) =>
        <article className="telemetry" key={path + ':' + index}>
          {plugin_id && <strong>{plugin_id}</strong>}<code>{path}</code><p>{error}</p>
        </article>)}</div>
    </Modal>}
    </main>}
    </div>
  </div>;
}
