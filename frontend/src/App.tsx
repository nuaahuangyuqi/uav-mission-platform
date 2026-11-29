import { useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import { api, ApiError, errorText } from './api/client';
import { useRun } from './api/useRun';
import { transformOf } from './components/AlignmentPreview';
import CameraPanel from './components/CameraPanel';
import { Badge, entityDetail, MonitorPanel, online, ScenePanel, TimelinePanel, toolNames } from './components/ConsolePanels';
import type { MonitorTab, SceneTab } from './components/ConsolePanels';
import { ConnectionsDialog, MissionDialog } from './components/Dialogs';
import FloatingPanel from './components/FloatingPanel';
import type { PanelState } from './components/FloatingPanel';
import Icon from './components/Icon';
import { geometryFields } from './components/SchemaForm';
import MapSurface, { engines, makeRegistry } from './map/MapSurface';
import type { Basemap, CameraInfo, CursorInfo, DrawTool, EntitySelection, Layers, MapSceneSnapshot, ViewMode } from './map/types';
import type { Config, Drone, ExternalMap, FleetTransform, Frame, MissionRequest, PluginGroups, PointENU, RecoveryAction, Selection, SpatialTaskItem, Validation, XY } from './types';
import { statusLabel } from './utils/labels';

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
type MapMenu = { point: PointENU; x: number; y: number };
const EMPTY_SELECTION: EntitySelection = { kind: 'none', id: null };
const boundedAlt = (frame: Frame) => Math.min(frame.max_alt, Math.max(frame.min_alt, 3));
function isPoint(value: unknown): value is PointENU {
  return !!value && typeof value === 'object' && 'x' in value && 'y' in value && 'z' in value &&
    [value.x, value.y, value.z].every(Number.isFinite);
}

function savedMission(): Partial<MissionRequest> {
  try { return JSON.parse(localStorage.getItem('ump-mission-setup') ?? '{}'); } catch { return {}; }
}

export default function App() {
  const [saved] = useState(savedMission);
  const [registry] = useState(makeRegistry);
  const [plugins, setPlugins] = useState(initialGroups);
  const [filtered, setFiltered] = useState<{ taskId: string; mode: Frame['mode']; groups: PluginGroups }>();
  const [taskId, setTaskId] = useState(saved.task_plugin_id ?? '');
  const [taskValue, setTaskValue] = useState<Config>(saved.task_config ?? {});
  const [plannerId, setPlannerId] = useState(saved.planner_plugin_id ?? '');
  const [plannerValue, setPlannerValue] = useState<Config>(saved.planner_config ?? {});
  const [monitors, setMonitors] = useState<Selection[]>(saved.monitors ?? []);
  const [maps, setMaps] = useState<ExternalMap[]>([]);
  const [activeMap, setActiveMap] = useState<ExternalMap | null>(null);
  const [inline, setInline] = useState<Frame>(saved.frame ?? defaults);
  const [alignment, setAlignment] = useState<FleetTransform>(transformOf(saved.frame ?? defaults));
  const [telemetryFrame, setTelemetryFrame] = useState<Frame>(defaults);
  const [runFrame, setRunFrame] = useState<Frame | null>(null);
  const [runMapId, setRunMapId] = useState<string>();
  const [runItems, setRunItems] = useState<SpatialTaskItem[]>([]);
  const [restDrones, setDrones] = useState<Drone[]>([]);
  const [selectedDrones, setSelectedDrones] = useState<string[]>(saved.drone_ids ?? []);
  const chosenOnce = useRef(!!saved.drone_ids?.length);
  const [items, setItems] = useState<SpatialTaskItem[]>(saved.items ?? []);
  const [validation, setValidation] = useState<Validation | null>(null);
  const [dialog, setDialog] = useState<'mission' | 'connections' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [toast, setToast] = useState<{ text: string; warn: boolean }>();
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
  const [selection, setSelection] = useState<EntitySelection>(EMPTY_SELECTION);
  const [tool, setTool] = useState<DrawTool>('select');
  const [schemaName, setSchemaName] = useState<string>();
  const [resumeEditor, setResumeEditor] = useState(false);
  const [draft, setDraft] = useState<PointENU[]>([]);
  const [menu, setMenu] = useState<MapMenu>();
  const [cursor, setCursor] = useState<CursorInfo>();
  const [camera, setCamera] = useState<CameraInfo>({ height: 600, headingDeg: 0, pitchDeg: -60, scaleLabel: '—', scalePx: 60 });
  const [safeTop, setSafeTop] = useState(60);
  const header = useRef<HTMLElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const refreshSequence = useRef(0);
  const fitNext = useRef(false);
  const run = useRun();
  const frame = activeMap?.frame ?? inline;
  const displayFrame = run.running && runFrame ? runFrame : frame;
  const drones = useMemo(() => run.running && run.world ? Object.values(run.world.drones) : restDrones,
    [run.running, run.world, restDrones]);
  const runDroneIds = new Set(run.log.droneIds ?? Object.values(run.plan?.nodes ?? {}).map(node => node.drone_id));
  const canRecover = (drone: Drone) => runDroneIds.has(drone.drone_id) && drone.status === 'HOVERING' && !drone.active_cmd_id;
  const canReturn = run.running || (run.log.state === 'ABORTED' && !busy && restDrones.some(canRecover));
  const targets = useMemo(() => Object.values(run.world?.targets ?? {}), [run.world]);
  const obstacles = activeMap?.obstacles ?? [];
  const availableTasks = plugins.task.filter(plugin => !plugin.supported_modes.length || plugin.supported_modes.includes(frame.mode));
  const task = availableTasks.find(plugin => plugin.id === taskId);
  const filterMatches = filtered?.taskId === task?.id && filtered?.mode === frame.mode;
  const compatible = filterMatches ? filtered!.groups : initialGroups;
  const filtering = !!task && !filterMatches;
  const planner = compatible.planner.find(plugin => plugin.id === plannerId);
  const schemaFields = useMemo(() => task ? geometryFields(task.config_json_schema) : [], [task]);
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
  const sceneItems = useMemo(() => run.running ? runItems : [...items, ...mappedItems], [run.running, runItems, items, mappedItems]);
  const scene = useMemo<MapSceneSnapshot>(() => ({
    frame: displayFrame, obstacles: activeMap?.obstacles ?? [], items: sceneItems, drones, targets, plan: run.plan,
    tracks: run.tracks, dynamicNfz: run.world?.dynamic_nfz ?? [], layers, theme, selection, tool,
    coverage: run.running || runMapId === activeMap?.map_id ? run.world?.blackboard : undefined,
    draft: tool !== 'select' && draft.length && cursor ? [...draft, { ...cursor.enu, z: 0 }] : draft,
    contextPoint: menu?.point ?? null,
  }), [displayFrame, activeMap, sceneItems, drones, targets, run.plan, run.tracks, run.world, run.running, runMapId, layers, theme, selection, tool, draft, cursor && tool !== 'select' ? cursor : null, menu]);

  function notify(text: string, warn = false) { setToast({ text, warn }); }
  function failed(reason: unknown) {
    const message = errorText(reason);
    setError(message);
    if (reason instanceof ApiError && reason.validation) setValidation(reason.validation);
    notify(message, true);
  }
  function updateDrones(next: Drone[]) {
    setDrones(next);
    const ids = next.filter(online).map(drone => drone.drone_id);
    if (!chosenOnce.current && ids.length) { chosenOnce.current = true; setSelectedDrones(ids); }
    else setSelectedDrones(previous => previous.every(id => ids.includes(id)) ? previous : previous.filter(id => ids.includes(id)));
  }
  async function refresh(announce = false) {
    const id = ++refreshSequence.current;
    try {
      const result = await api.drones();
      if (id === refreshSequence.current) {
        updateDrones(result);
        if (announce) notify('已刷新机群遥测');
      }
    } catch (reason) { if (announce) failed(reason); }
  }
  useEffect(() => {
    api.plugins().then(setPlugins).catch(failed);
    api.maps().then(setMaps).catch(failed);
    api.activeMap().then(active => {
      setActiveMap(active);
      if (active) {
        fitNext.current = true;
        setAlignment(transformOf(active.frame));
        setTelemetryFrame(active.frame);
        setBasemap(active.frame.mode === 'outdoor' ? 'tianditu-img' : 'dark-grid');
      }
    }).catch(failed);
  }, []);
  useEffect(() => {
    if (run.running) { refreshSequence.current++; return; }
    if (runFrame && run.id) setTelemetryFrame(runFrame);
    void refresh();
    const timer = window.setInterval(() => { void refresh(); }, 2000);
    return () => clearInterval(timer);
  }, [run.running]);
  useEffect(() => {
    if (task) return;
    const next = plugins.task.find(plugin => !plugin.supported_modes.length || plugin.supported_modes.includes(frame.mode));
    if (next?.id !== taskId) {
      setTaskId(next?.id ?? '');
      if (plugins.task.length) setTaskValue({});
    }
  }, [plugins, frame.mode, taskId, task]);
  useEffect(() => {
    if (!task) return;
    const controller = new AbortController();
    const mode = frame.mode;
    api.plugins(task.id, mode, controller.signal).then(result => {
      if (controller.signal.aborted) return;
      if (!result.planner.some(plugin => plugin.id === plannerId)) {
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
  }, [task, frame.mode]);
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem('ump-theme', theme); }, [theme]);
  useEffect(() => {
    const measure = () => setSafeTop(Math.ceil(header.current!.getBoundingClientRect().bottom) + 8);
    const observer = new ResizeObserver(measure);
    observer.observe(header.current!);
    measure();
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (fitNext.current) { fitNext.current = false; registry.active?.fitScene(); }
  }, [frame, registry]);
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(undefined), 3800);
    return () => clearTimeout(timer);
  }, [toast]);
  const lastEvent = run.events.at(-1);
  useEffect(() => {
    if (lastEvent) notify(statusLabel(lastEvent.event_type) + ' · ' + lastEvent.source, lastEvent.severity !== 'INFO');
  }, [lastEvent]);
  useEffect(() => {
    const listener = (event: KeyboardEvent) => { if (event.key === 'Escape') setMenu(undefined); };
    window.addEventListener('keydown', listener);
    return () => window.removeEventListener('keydown', listener);
  }, []);
  useEffect(() => { setValidation(null); }, [frame, items, alignment, selectedDrones, taskId, taskValue, plannerId, plannerValue, monitors]);

  const patchPanel = (id: Panel, values: Partial<PanelState>) =>
    setPanels(previous => ({ ...previous, [id]: { ...previous[id], ...values } }));
  const showPanel = (id: Panel) => { setFocused(false); patchPanel(id, { open: true, folded: false, z: ++zIndex.current }); };
  function select(value: EntitySelection, focus = false) {
    setSelection(value);
    if (value.kind === 'none') return;
    setMonitorTab('details'); showPanel('right');
    const detail = entityDetail(value, drones, targets, sceneItems, obstacles);
    if (focus && detail?.point) registry.active?.flyTo(detail.point);
  }

  function drawInto(next: DrawTool, field?: string) {
    if (run.running && next !== 'select') return;
    if (next === 'select') { exitDrawing(); return; }
    setTool(next); setDraft([]); setMenu(undefined); setSchemaName(field);
    if (dialog === 'mission') { setDialog(null); setResumeEditor(true); }
    else { setSceneTab('draw'); showPanel('left'); }
  }
  function exitDrawing() {
    setTool('select'); setDraft([]); setSchemaName(undefined);
    if (resumeEditor) { setResumeEditor(false); setDialog('mission'); }
  }
  function completeDrawing(points: PointENU[]) {
    if (tool === 'select') return;
    const clean = points.filter((point, index) => !points.slice(0, index).some(previous => Math.hypot(previous.x - point.x, previous.y - point.y) < .09));
    const minimum = tool === 'point' ? 1 : tool === 'corridor' ? 2 : 3;
    if (clean.length < minimum) { notify('至少需要 ' + minimum + ' 个不同的顶点。', true); return; }
    const geometry = clean.map(point => ({ ...point, z: boundedAlt(frame) }));
    const pairs = clean.map(point => [point.x, point.y] as XY);
    if (tool === 'fence' || tool === 'nfz') {
      if (activeMap) {
        // 活动地图的高度与障碍元数据随新版地图一起提交。
        const next = { ...frame, ...(tool === 'fence' ? { geofence_polygon: pairs } : { no_fly_zones: [...frame.no_fly_zones, pairs] }) };
        void saveEditedMap(next);
      } else setInline(tool === 'fence' ? { ...frame, geofence_polygon: pairs } :
        { ...frame, no_fly_zones: [...frame.no_fly_zones, pairs] });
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
    setMenu(undefined);
    if (tool === 'point') completeDrawing([point]);
    else if (tool !== 'select') setDraft(previous => {
      const tail = previous.at(-1);
      return tail && Math.hypot(tail.x - point.x, tail.y - point.y) < .09 ? previous : [...previous, point];
    });
  }
  async function showActiveMap(active: ExternalMap, fit: boolean) {
    fitNext.current = fit;
    setActiveMap(active);
    setAlignment(transformOf(active.frame));
    setTelemetryFrame(active.frame);
    if (fit) setBasemap(active.frame.mode === 'outdoor' ? 'tianditu-img' : 'dark-grid');
    await refresh();
    return active;
  }
  async function activate(id: string, transform = alignment, fit = true) {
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
    setBusy(true); setError('');
    try { await work(); } catch (reason) { failed(reason); } finally { setBusy(false); }
  }
  async function saveEditedMap(next: Frame) {
    if (!activeMap) return;
    await mapAction(async () => {
      const revised = { ...activeMap, map_id: activeMap.map_id + '-' + crypto.randomUUID().slice(0, 6), frame: next };
      const imported = await api.importMap(revised);
      setMaps(await api.maps());
      await activate(imported.map_id, transformOf(next), false);
      notify('已保存并激活空域修订地图');
    });
  }
  function open(ob: 'mission' | 'connections') { setError(''); setDialog(ob); setMenu(undefined); }
  function connect(body: Config) {
    void mapAction(async () => {
      refreshSequence.current++;
      await api.connect(body);
      if (activeMap) setTelemetryFrame(activeMap.frame);
      await refresh();
      notify('机群连接已更新');
    });
  }
  function recoverDrone(id: string, action: RecoveryAction) {
    void mapAction(async () => {
      await api.recoverDrone(id, action);
      await refresh();
      notify(id + (action === 'standby' ? ' 已恢复待命' : ' 已发送返航指令'));
    });
  }
  function missionBody(): MissionRequest {
    const appliedFrame = { ...frame, fleet_transform: alignment, mocap_transform: alignment };
    const transmitFrame = !activeMap || Object.entries(transformOf(activeMap.frame))
      .some(([key, value]) => value !== alignment[key as keyof FleetTransform]);
    return { ...(transmitFrame && { frame: appliedFrame }), items, drone_ids: selectedDrones,
      task_plugin_id: taskId, task_config: taskValue, planner_plugin_id: plannerId, planner_config: plannerValue,
      monitors: monitors.filter(entry => compatible.monitor.some(plugin => plugin.id === entry.plugin_id)) };
  }
  async function submit(start: boolean) {
    const body = missionBody();
    setBusy(true); setError('');
    try {
      if (!task || !planner || !body.drone_ids.length) {
        throw new ApiError('请选择任务类型、兼容规划器和参与无人机。');
      }
      const check = await api.validate(body);
      setValidation(check);
      if (!start || !check.ok) return;
      const response = await api.start(body);
      setRunFrame(check.mission?.frame ?? body.frame ?? frame);
      setRunMapId(activeMap?.map_id);
      setRunItems(check.mission?.items ?? sceneItems);
      setDialog(null); setTool('select'); setDraft([]); setSchemaName(undefined); setResumeEditor(false);
      setMonitorTab('fleet'); showPanel('right');
      run.begin(response.run_id, check.mission?.assigned_drone_ids ?? body.drone_ids);
      localStorage.setItem('ump-mission-setup', JSON.stringify(body));
      notify('任务已启动');
    } catch (reason) { failed(reason); } finally { setBusy(false); }
  }
  async function stop(mode: 'HOVER' | 'RTL') {
    if (!run.id) return;
    if (run.running) {
      try { await api.stop(run.id, mode); notify(mode === 'HOVER' ? '已提交悬停急停' : '已提交返航急停', true); }
      catch (reason) { failed(reason); }
      return;
    }
    if (mode !== 'RTL' || !canReturn) return;
    await mapAction(async () => {
      const hovering = (await api.drones()).filter(canRecover);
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
  async function inject(kind: 'TARGET_DETECTED' | 'NEW_TASK_ITEM') {
    if (!run.id || !menu || !run.running) return;
    const { point } = menu;
    setMenu(undefined);
    try {
      const payload = kind === 'TARGET_DETECTED' ? { point: { x: point.x, y: point.y, z: 0 }, label: '人工标记目标' }
        : { item: { item_id: 'urgent_' + Date.now(), kind: 'point', geometry: [{ ...point, z: boundedAlt(displayFrame) }], priority: 10 } };
      const response = await api.inject(run.id, kind, payload);
      notify(response.published ? '事件已提交给任务调度器' : '同类事件已提交，请稍候');
    } catch (reason) { failed(reason); }
  }

  const chosen = entityDetail(selection, drones, targets, sceneItems, obstacles);
  const toggleFocus = () => setFocused(value => !value);
  return <main className="console" style={{ '--safe-top': safeTop + 'px' } as CSSProperties}>
    <MapSurface registry={registry} engine={engine} scene={scene} mode={viewMode} basemap={basemap} grid={grid}
      onFallback={() => { setEngine('flat-2d'); notify('Cesium 地图无法渲染，已切换到 ENU 平面。', true); }}
      callbacks={{ onBasemapChange: setBasemap, onCursorMove: setCursor, onCameraChange: setCamera, onMapClick: mapClick,
        onMapDblClick: () => completeDrawing(draft), onSelectEntity: (kind, id) => select({ kind, id }),
        onContextMenu: (point, x, y) => {
          if (run.running) setMenu({ point, x: Math.min(innerWidth - 240, x), y: Math.max(safeTop, Math.min(innerHeight - 128, y)) });
        } }} />
    <header className="command-bar" ref={header}>
      <div className="brand"><span className="brand-icon"><Icon name="drone" size={26} /></span>
        <div><strong>UMP · 航迹控制台</strong><small>多无人机任务控制台</small></div></div>
      <div className="command-group command-setup">
        <button onClick={() => open('mission')}><Icon name="config" />配置任务</button>
        <button disabled={busy || run.running} onClick={() => fileInput.current?.click()}><Icon name="map" />导入地图</button>
        <button className="summary-pill" onClick={() => open('mission')} title={activeMap?.name ?? '内联场地'}>
          <span>{activeMap?.name ?? '内联场地'}</span><Badge state={run.log.state} /></button>
      </div>
      <div className="command-group command-options">
        <button className="online-pill" onClick={() => open('connections')} title="服务与连接">
          <i className={drones.some(online) ? 'online' : ''} />{drones.filter(online).length}/{drones.length} 在线</button>
        <select aria-label="地图引擎" value={engine} onChange={event => { setEngine(event.target.value); setMenu(undefined); }}>
          {engines.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
        <button onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>{theme === 'dark' ? '浅色' : '深色'}</button>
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
        <button className="primary" disabled={run.running || busy} onClick={() => open('mission')}><Icon name="play" />启动任务</button>
        <button className="danger" disabled={!run.running} onClick={() => void stop('HOVER')}><Icon name="pause" />悬停急停</button>
        <button className="danger" disabled={!canReturn} onClick={() => void stop('RTL')}><Icon name="home" />{run.running ? '返航急停' : '返航'}</button>
      </div>
    </header>
    <input ref={fileInput} type="file" hidden accept=".geojson,.json,application/json" aria-label="选择地图文件" onChange={event => {
      const file = event.target.files?.[0];
      event.target.value = '';
      if (!file) return;
      void mapAction(async () => {
        let data: unknown;
        try { data = JSON.parse(await file.text()); } catch { throw new ApiError('地图文件不是有效的 JSON。'); }
        const hasName = data && typeof data === 'object' && ('name' in data || 'properties' in data &&
          data.properties && typeof data.properties === 'object' && 'name' in data.properties);
        const imported = await api.importMap(data, hasName ? undefined : file.name.replace(/\.(geojson|json)$/i, ''));
        setMaps(await api.maps());
        await activate(imported.map_id, alignment);
        notify('已激活地图 ' + imported.name);
      });
    }} />
    <nav className="quick-tools" aria-label="快捷地图操作">
      <button onClick={() => registry.active?.fitScene(drones.length ? drones.map(drone => drone.pose) : undefined)}><Icon name="locate" />定位机队</button>
      <button onClick={toggleFocus}><Icon name="focus" />{focused ? '退出专注' : '专注地图'}</button>
      <button onClick={() => { setSceneTab('draw'); showPanel('left'); }}><Icon name="draw" />标绘工具</button>
      <button onClick={() => { setSceneTab('layers'); showPanel('left'); }}><Icon name="layers" />业务图层</button>
    </nav>
    {tool !== 'select' && <div className="draw-banner">
      <Icon name="draw" /><b>{toolNames[tool]}{schemaName ? ' · ' + (schemaFields.find(field => field.name === schemaName)?.label ?? '') : ''}</b>
      <span>{draft.length} 个顶点</span>{tool !== 'point' && <button onClick={() => completeDrawing(draft)}>完成标绘</button>}
      <button onClick={exitDrawing}>取消</button>
    </div>}
    {!focused && <>
      <FloatingPanel title="场景与标绘" icon={<Icon name="layers" />} dock="left" panel={panels.left} safeTop={safeTop}
        onChange={values => patchPanel('left', values)} onRaise={() => patchPanel('left', { z: ++zIndex.current })}>
        <ScenePanel tab={sceneTab} setTab={setSceneTab} drones={drones} targets={targets} items={sceneTab === 'draw' ? items : sceneItems}
          obstacles={obstacles} layers={layers} changeLayer={key => setLayers(previous => ({ ...previous, [key]: !previous[key] }))}
          tool={tool} drawInto={drawInto} selection={selection} select={select} running={run.running}
          updateItem={(id, changes) => setItems(previous => previous.map(item => item.item_id === id ? { ...item, ...changes } : item))}
          removeItem={id => setItems(previous => previous.filter(item => item.item_id !== id))} />
      </FloatingPanel>
      <FloatingPanel title="运行监控与详情" icon={<Icon name="monitor" />} dock="right" panel={panels.right} safeTop={safeTop}
        onChange={values => patchPanel('right', values)} onRaise={() => patchPanel('right', { z: ++zIndex.current })}>
        <MonitorPanel tab={monitorTab} setTab={setMonitorTab} run={run} drones={drones} frame={displayFrame}
          detail={chosen} focus={point => registry.active?.flyTo(point)} validation={validation} stop={stop}
          canReturn={canReturn} error={error} />
      </FloatingPanel>
      <FloatingPanel title="执行时间轴" icon={<Icon name="timeline" />} dock="bottom" panel={panels.bottom} safeTop={safeTop}
        onChange={values => patchPanel('bottom', values)} onRaise={() => patchPanel('bottom', { z: ++zIndex.current })}>
        <TimelinePanel run={run} />
      </FloatingPanel>
    </>}
    <CameraPanel drones={drones} panel={focused ? { ...panels.camera, open: false } : panels.camera} safeTop={safeTop}
      onChange={values => patchPanel('camera', values)} onRaise={() => patchPanel('camera', { z: ++zIndex.current })} />
    <nav className="map-controls" aria-label="地图工具">
      <button title="指北" className="compass" onClick={() => registry.active?.northUp()}>
        <span style={{ transform: 'rotate(' + -camera.headingDeg + 'deg)' }}>▲<small>N</small></span></button>
      <button title="放大" onClick={() => registry.active?.zoomIn()}><Icon name="plus" /></button>
      <button title="缩小" onClick={() => registry.active?.zoomOut()}><Icon name="minus" /></button>
      <button title="初始视角" onClick={() => registry.active?.resetView()}><Icon name="home" /></button>
      <button title="切换 3D / 2D" disabled={engine === 'flat-2d'} onClick={() => setViewMode(viewMode === '3d' ? '2d' : '3d')}>
        {engine === 'flat-2d' ? '2D' : viewMode.toUpperCase()}</button>
      <details className="basemap-picker"><summary title="切换底图"><Icon name="layers" /></summary><div>
        {([['tianditu-img', '天地图影像'], ['tianditu-vec', '天地图矢量'], ['dark-grid', '离线网格']] as [Basemap, string][]).map(([id, label]) =>
          <button key={id} className={basemap === id ? 'selected' : ''} onClick={event => {
            setBasemap(id); event.currentTarget.closest('details')!.open = false;
          }}>{label}</button>)}
      </div></details>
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
    {menu && run.running && <div className="map-menu" style={{ left: menu.x, top: menu.y }}>
      <div className="section-head"><code>{menu.point.x.toFixed(1)}, {menu.point.y.toFixed(1)} m</code>
        <button aria-label="关闭地图菜单" onClick={() => setMenu(undefined)}>×</button></div>
      <button onClick={() => void inject('TARGET_DETECTED')}><Icon name="target" />在此处注入疑似目标</button>
      <button onClick={() => void inject('NEW_TASK_ITEM')}><Icon name="pin" />动态插单紧急任务点</button>
    </div>}
    {toast && <aside className={'toast ' + (toast.warn ? 'warn' : '')} role="status"><span>{toast.text}</span>
      <button aria-label="关闭提示" onClick={() => setToast(undefined)}>×</button></aside>}
    {dialog === 'mission' && <MissionDialog frame={frame} onFrame={next => {
      setInline(next); if (next.mode !== frame.mode) setBasemap(next.mode === 'outdoor' ? 'tianditu-img' : 'dark-grid');
    }} active={activeMap} maps={maps} chosenMap={id => void mapAction(() => activate(id))}
      importMap={() => fileInput.current?.click()} importMapFromSim={importMapFromSim} drones={drones} selectedDrones={selectedDrones}
      toggleDrone={id => { chosenOnce.current = true; setSelectedDrones(current =>
        current.includes(id) ? current.filter(value => value !== id) : [...current, id]); }}
      refresh={() => void refresh(true)} transform={alignment} setTransform={setAlignment} telemetryFrame={telemetryFrame}
      applyAlignment={() => void mapAction(async () => {
        if (activeMap) await activate(activeMap.map_id, alignment, false);
        else setInline({ ...inline, fleet_transform: alignment, mocap_transform: alignment });
        notify(activeMap ? '机群对齐已应用' : '机群对齐已写入任务场地');
      })} tasks={availableTasks} task={task} taskValue={taskValue}
      pickTask={id => { if (taskId !== id) { setFiltered(undefined); setTaskId(id); setTaskValue({}); } }} setTask={setTaskValue}
      planners={compatible.planner} planner={planner} plannerValue={plannerValue}
      pickPlanner={id => { if (plannerId !== id) { setPlannerId(id); setPlannerValue({}); } }} setPlanner={setPlannerValue}
      monitorOptions={compatible.monitor} monitors={monitors} setMonitors={setMonitors} schemaFields={schemaFields}
      drawInto={drawInto} items={items} validation={validation} error={error} busy={busy} running={run.running} filtering={filtering}
      close={() => setDialog(null)} validate={() => void submit(false)} start={() => void submit(true)} />}
    {dialog === 'connections' && <ConnectionsDialog close={() => setDialog(null)} connect={connect} refresh={() => void refresh(true)} recover={recoverDrone}
      busy={busy} error={error} plugins={plugins.drone} drones={drones} running={run.running} />}
  </main>;
}
