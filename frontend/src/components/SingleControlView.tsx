import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, errorText } from '../api/client';
import MapSurface, { makeRegistry } from '../map/MapSurface';
import type { Basemap, CameraInfo, CursorInfo, MapSceneSnapshot, ViewMode } from '../map/types';
import type { Config, Drone, FleetEntry, Frame, Obstacle, PointENU, SingleCommand } from '../types';
import { droneStatusLabel } from '../utils/labels';
import CameraPanel from './CameraPanel';
import type { PanelState } from './FloatingPanel';
import Icon from './Icon';
import VirtualRcPad from './VirtualRcPad';

const commandLabels: Record<string, string> = { TAKEOFF: '起飞', GOTO: '飞向目标', HOVER: '原地悬停',
  LAND: '降落', RTL: '返航', DROP_PAYLOAD: '投放模拟载荷' };
const commandStatus = { RUNNING: '执行中', SUCCEEDED: '已完成', FAILED: '失败', PREEMPTED: '已中断' };
const poseKeys = [
  { key: 'x', label: 'X (m)' }, { key: 'y', label: 'Y (m)' }, { key: 'z', label: 'Z (m)' },
  { key: 'yaw', label: 'Yaw (rad)' }, { key: 'speed', label: 'Speed (m/s)' },
] as const;
const layers = { fence: true, obstacles: true, items: true, plan: false, tracks: false, labels: true, coverage: false };
const initPanel: PanelState = { open: false, folded: false, z: 23 };
type MapMode = 'cesium-3d' | 'cesium-2d' | 'flat-2d';
const basemaps: Record<Basemap, string> = { 'dark-grid': '离线网格', 'tianditu-img': '天地图影像', 'tianditu-vec': '天地图矢量' };
const numberOrUndefined = (value: string) => value.trim() && Number.isFinite(Number(value)) ? Number(value) : undefined;

export default function SingleControlView({ fleet, selectedId, setSelectedId, frame, obstacles, theme, running, openFleet }: {
  fleet: FleetEntry[]; selectedId: string; setSelectedId: (id: string) => void; frame: Frame;
  obstacles: Obstacle[]; theme: 'dark' | 'light'; running: boolean; openFleet: () => void;
}) {
  const [registry] = useState(makeRegistry);
  const [mapMode, setMapMode] = useState<MapMode>('cesium-3d');
  const [basemap, setBasemap] = useState<Basemap>(frame.mode === 'outdoor' ? 'tianditu-img' : 'dark-grid');
  const [grid, setGrid] = useState<'off' | '2' | '10'>(frame.mode === 'outdoor' ? '10' : '2');
  const [cursor, setCursor] = useState<CursorInfo>();
  const [camera, setCamera] = useState<CameraInfo>({ height: 600, headingDeg: 0, pitchDeg: -60, scaleLabel: '—', scalePx: 60 });
  const [collapsed, setCollapsed] = useState(false);
  const [follow, setFollow] = useState(false);
  const [picking, setPicking] = useState(false);
  const [cameraPanel, setCameraPanel] = useState(initPanel);
  const [cameraId, setCameraId] = useState('');
  const [armedId, setArmedId] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [pollError, setPollError] = useState('');
  const [mapNotice, setMapNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [landingId, setLandingId] = useState<string | null>(null);
  const [draft, setDraft] = useState({ x: '', y: '', z: '', yaw: '', speed: '1.5' });
  const [takeoffHeight, setTakeoffHeight] = useState('2.5');
  const [hoverSec, setHoverSec] = useState('');
  const [history, setHistory] = useState<{ id: string; items: SingleCommand[]; active: SingleCommand | null }>();
  const [wire, setWire] = useState<{ id: string; state: Drone | null; command: SingleCommand | null }>();

  const active = useMemo(() => fleet.filter(entry => entry.activated), [fleet]);
  const entry = active.find(drone => drone.drone_id === selectedId) ?? active[0];
  const id = entry?.drone_id ?? '';
  const armed = Boolean(id && armedId === id);
  const setArmed = useCallback((value: boolean) => setArmedId(value && id ? id : null), [id]);
  const state = armed && wire?.id === id && wire.state ? wire.state : entry?.telemetry ?? null;
  const available = Boolean(state && entry?.connection_status === 'CONNECTED' && !['OFFLINE', 'FAULT'].includes(state.status));
  const priorityLand = entry?.priority_land_supported === true;
  const defaultTakeoffHeight = entry?.default_manual_takeoff_altitude_m ?? 2.5;
  const rcLockReason = running ? '任务运行中，摇杆已锁定。' : !entry ? '请选择已激活的无人机。'
    : !entry.manual_control_supported ? '当前适配器不支持虚拟遥控。' : undefined;
  const rcBlockedReason = rcLockReason ?? (!armed && !available ? '遥测不可用，摇杆已锁定。' : undefined);
  const stepsSupported = entry?.single_command_supported ?? entry?.manual_control_supported ?? false;
  const controlsLocked = running || busy || !available || !stepsSupported;
  const items = history?.id === id ? history.items : [];
  const activeCommand = armed && wire?.id === id ? wire.command : history?.id === id ? history.active : null;
  const canLandNow = priorityLand && landingId !== id && activeCommand?.skill_name !== 'LAND';
  const recent = activeCommand ?? items.find(command => command.status !== 'RUNNING') ?? null;
  const x = numberOrUndefined(draft.x), y = numberOrUndefined(draft.y), z = numberOrUndefined(draft.z);
  const yaw = numberOrUndefined(draft.yaw), speed = numberOrUndefined(draft.speed);
  const target: PointENU | undefined = x !== undefined && y !== undefined && z !== undefined && z >= 0
    ? { x, y, z, ...(yaw !== undefined && { yaw }) } : undefined;
  const range = target && state ? Math.hypot(target.x - state.pose.x, target.y - state.pose.y) : undefined;
  const validTarget = target && target.z >= frame.min_alt && target.z <= frame.max_alt && speed !== undefined
    && speed > 0 && (!draft.yaw || yaw !== undefined && Math.abs(yaw) <= Math.PI);
  const displayed = active.flatMap(drone => {
    const telemetry = drone.drone_id === id ? state : drone.telemetry;
    return telemetry ? [telemetry] : [];
  });
  const engine = mapMode === 'flat-2d' ? 'flat-2d' : 'cesium-3d';
  const mode: ViewMode = mapMode === 'cesium-3d' ? '3d' : '2d';

  useEffect(() => {
    setArmedId(null); setWire(undefined); setPicking(false); setError(''); setPollError('');
    setDraft({ x: '', y: '', z: '', yaw: '', speed: '1.5' });
    setCameraId(id);
  }, [id]);

  useEffect(() => {
    setTakeoffHeight(String(defaultTakeoffHeight));
  }, [id, defaultTakeoffHeight]);

  useEffect(() => {
    if (!armed) return;
    if (rcLockReason) { setArmedId(null); return; }
    if (available) return;
    const timer = window.setTimeout(() => setArmedId(null), 1500);
    return () => window.clearTimeout(timer);
  }, [armed, available, rcLockReason]);

  useEffect(() => {
    if (!id || !stepsSupported) { setPollError(''); return; }
    let stopped = false;
    let timer: number;
    async function poll() {
      try {
        const result = await api.commands(id);
        if (!stopped) {
          setHistory({ id, items: result.commands, active: result.active });
          setPollError('');
        }
      } catch (failure) {
        if (!stopped) setPollError(errorText(failure));
      } finally {
        if (!stopped) timer = window.setTimeout(poll, 450);
      }
    }
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [id, stepsSupported]);

  async function act(action: () => Promise<unknown>) {
    setBusy(true); setError('');
    try {
      await action();
    } catch (failure) { setError(errorText(failure)); }
    finally { setBusy(false); }
  }

  function send(skill: string, params: Config = {}) {
    if (controlsLocked) return;
    void act(async () => {
      const command = await api.command(id, skill, params);
      setHistory(previous => ({ id, active: command, items: [command, ...(previous?.id === id ? previous.items : [])] }));
    });
  }

  function landNow() {
    if (!canLandNow) return;
    setArmed(false);
    setLandingId(id);
    setError('');
    void api.command(id, 'LAND', {}).then(command => {
      setHistory(previous => ({
        id, active: command.status === 'RUNNING' ? command : null,
        items: [command, ...(previous?.id === id ? previous.items.filter(item => item.cmd_id !== command.cmd_id) : [])],
      }));
    }).catch(failure => setError(errorText(failure))).finally(() => {
      setLandingId(current => current === id ? null : current);
    });
  }

  function emergency(mode: 'HOVER' | 'RTL') {
    setArmed(false);
    void act(() => api.emergency(id, mode));
  }

  const scene: MapSceneSnapshot = {
    frame, obstacles, items: [], dynamicNfz: [], drones: displayed, targets: [], plan: null, tracks: {},
    theme, layers, selection: { kind: 'drone', id: id || null }, tool: picking ? 'point' : 'select',
    followDroneId: follow && state ? id : null, draft: [], contextPoint: null,
    gridStep: grid === 'off' ? undefined : Number(grid) as 2 | 10,
    controlTarget: target && state ? { point: target, from: state.pose } : undefined,
  };
  function choose(id: string) {
    setArmed(false); setSelectedId(id);
  }
  function pick(point: PointENU) {
    if (!picking || controlsLocked) return;
    setDraft(previous => ({ ...previous, x: point.x.toFixed(2), y: point.y.toFixed(2),
      z: previous.z || Math.min(frame.max_alt, Math.max(frame.min_alt, state?.pose.z || defaultTakeoffHeight)).toFixed(2) }));
    setPicking(false);
  }

  return <main className="console single-control-view">
    <MapSurface registry={registry} engine={engine} scene={scene} mode={mode} basemap={basemap} grid={grid !== 'off'}
      onFallback={() => { setMapMode('flat-2d'); setMapNotice('Cesium 加载失败，已切换到 ENU 平面。'); }}
      callbacks={{ onMapClick: pick, onMapDblClick: () => undefined, onCameraChange: setCamera, onCursorMove: setCursor,
        onContextMenu: () => undefined, onSelectEntity: (kind, entityId) => {
          if (kind === 'drone' && entityId && !picking) choose(entityId);
        } }} />
    <nav className="control-map-options" aria-label="地图显示设置">
      <select aria-label="地图引擎" value={mapMode} onChange={event => { setMapNotice(''); setMapMode(event.target.value as MapMode); }}>
        <option value="cesium-3d">Cesium 3D</option><option value="cesium-2d">Cesium 2D</option>
        <option value="flat-2d">平面 ENU</option>
      </select>
      <select aria-label="底图" disabled={engine === 'flat-2d'} value={basemap} onChange={event => setBasemap(event.target.value as Basemap)}>
        {Object.entries(basemaps).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      <select aria-label="ENU 网格间距" value={grid} onChange={event => setGrid(event.target.value as typeof grid)}>
        <option value="2">2 m 网格</option><option value="10">10 m 网格</option><option value="off">关闭网格</option>
      </select>
    </nav>
    <aside className="control-cockpit" aria-label="单机操控舱">
      <header className="os-section-head"><h1>单机控制</h1>
        {priorityLand && <button className="danger" disabled={!canLandNow} onClick={landNow}>立即降落</button>}
        {collapsed && armed && <button aria-label="释放虚拟遥控" onClick={() => setArmed(false)}>释放虚拟遥控</button>}
        <button aria-expanded={!collapsed} onClick={() => setCollapsed(!collapsed)}>{collapsed ? '展开操控舱' : '折叠操控舱'}</button></header>
      {running && <p className="operation-lock" role="status">全局任务运行中，单机控制已锁定</p>}
      <div className="control-cockpit-content" hidden={collapsed}>
        {!active.length ? <p className="os-empty">暂无已激活无人机。<button onClick={openFleet}>管理机群</button></p> : <>
          <div className="field-row control-selection">
            <label className="field">目标机<select value={id} onChange={event => choose(event.target.value)}>
              {active.map(value => <option key={value.drone_id} value={value.drone_id}>{value.drone_id}</option>)}
            </select></label>
            <button disabled={!state} aria-pressed={follow} onClick={() => {
              if (!follow && state) registry.active?.flyTo(state.pose);
              setFollow(!follow);
            }}>视角跟随</button>
            <button disabled={!state} aria-pressed={cameraPanel.open} onClick={() => {
              setCameraId(id); setCameraPanel(previous => ({ ...previous, open: !previous.open, folded: false }));
            }}><Icon name="camera" />相机</button>
          </div>
          {state ? <>
            <dl className="control-readouts">
              <div><dt>X / Y</dt><dd>{state.pose.x.toFixed(2)} / {state.pose.y.toFixed(2)} m</dd></div>
              <div><dt>Z / Yaw</dt><dd>{state.pose.z.toFixed(2)} m / {state.pose.yaw?.toFixed(2) ?? '—'} rad</dd></div>
              <div><dt>电量</dt><dd>{state.battery_pct.toFixed(0)}%</dd></div>
              <div><dt>状态</dt><dd>{droneStatusLabel(state)}</dd></div>
            </dl>
            {state.payloads.length > 0 && <div className="fleet-tags" aria-label="载荷">{state.payloads.map(payload => <span key={payload}>{payload}</span>)}</div>}
          </> : <p className="muted">当前无人机遥测不可用。</p>}
          <div className="control-stops">
            <button className="danger" disabled={busy || running || !state || priorityLand && !canLandNow}
              onClick={() => emergency('HOVER')}>悬停急停</button>
            <button className="danger" disabled={busy || running || !available || !stepsSupported || priorityLand && !canLandNow}
              onClick={() => emergency('RTL')}>一键返航</button>
          </div>
        </>}
        <VirtualRcPad key={id} droneId={id} drone={state} available={available} blockedReason={rcBlockedReason} armed={armed}
          setArmed={setArmed} command={recent} receive={(current, command) => setWire({ id, state: current, command })} />
        {entry && stepsSupported && <>
            <fieldset disabled={controlsLocked} className="control-fields">
              <legend>目标航点</legend>
              <div className="control-field-grid">{poseKeys.map(({ key, label }) => <label className="field" key={key}>{label}
                <input type="number" step="any" value={draft[key]} onChange={event => {
                  const value = event.target.value;
                  setDraft(previous => ({ ...previous, [key]: value }));
                }} />
              </label>)}</div>
              <div className="field-row">
                <button aria-pressed={picking} onClick={() => setPicking(!picking)}><Icon name="pin" />{picking ? '取消地图点选' : '地图点选目标'}</button>
                {range !== undefined && <span className="muted">水平距离 {range.toFixed(1)} m</span>}
              </div>
            </fieldset>
            <fieldset disabled={controlsLocked} className="control-fields">
              <legend>逐步指令</legend>
              <div className="control-field-grid">
                <label className="field">起飞高度 (m)<input type="number" min={frame.min_alt} max={frame.max_alt} step="any" value={takeoffHeight}
                  onChange={event => setTakeoffHeight(event.target.value)} /></label>
                <label className="field">悬停时长 (s)<input type="number" min="0" step="any" value={hoverSec} placeholder="持续悬停"
                  onChange={event => setHoverSec(event.target.value)} /></label>
              </div>
              <div className="control-command-grid">
                {['TAKEOFF', 'GOTO', 'HOVER', 'LAND', 'RTL', ...entry.capabilities.filter(skill => !['TAKEOFF', 'GOTO', 'HOVER', 'LAND', 'RTL'].includes(skill))]
                  .filter(skill => !priorityLand || skill !== 'LAND')
                  .map(skill => {
                    const height = numberOrUndefined(takeoffHeight);
                    const duration = numberOrUndefined(hoverSec);
                    const needsPoint = skill === 'GOTO' || skill === 'DROP_PAYLOAD';
                    const invalid = !entry.capabilities.includes(skill) || needsPoint && !validTarget
                      || skill === 'TAKEOFF' && (height === undefined || height < frame.min_alt || height > frame.max_alt || height <= 0)
                      || skill === 'HOVER' && Boolean(hoverSec) && (duration === undefined || duration < 0);
                    return <button key={skill} className={skill === 'GOTO' ? 'primary' : ''} disabled={Boolean(invalid)} onClick={() => {
                      const params = skill === 'GOTO' ? { ...target, speed } : skill === 'TAKEOFF' ? { altitude: height }
                        : skill === 'HOVER' && duration !== undefined ? { duration }
                        : skill === 'DROP_PAYLOAD' ? { point: target, speed } : {};
                      send(skill, params);
                    }}>{commandLabels[skill] ?? skill}</button>;
                  })}
              </div>
            </fieldset>
            {(activeCommand || items.length > 0) && <div className="control-progress">
              {activeCommand && <div className="field-row">
                <label>{commandLabels[activeCommand.skill_name] ?? activeCommand.skill_name}
                  <progress aria-label="当前指令进度" value={activeCommand.progress} max={1} /></label>
                <button disabled={controlsLocked} onClick={() => void act(() => api.cancelCommand(id))}>取消刹停</button>
              </div>}
              {items.length > 0 && <details><summary>最近单步指令</summary><ul className="command-history">
                {items.slice(0, 10).map(command => <li key={command.cmd_id}>
                  <span>{commandLabels[command.skill_name] ?? command.skill_name}</span>
                  <span>{commandStatus[command.status]} · {Math.round(command.progress * 100)}%</span>
                  {command.error && <small className="danger-text">{command.error}</small>}
                </li>)}
              </ul></details>}
            </div>}
        </>}
        {entry && !stepsSupported && <p className="muted">此适配器未开放仿真单步指令。</p>}
        {(error || mapNotice) && <p role="alert" className="danger-text">{error || mapNotice}</p>}
        {pollError && <p role="alert" className="danger-text">{pollError}</p>}
      </div>
    </aside>
    <CameraPanel drones={state ? [state] : []} reviewing={false} replayMode={false} selection={cameraId} setSelection={setCameraId}
      panel={cameraPanel} safeTop={14} onChange={values => setCameraPanel(previous => ({ ...previous, ...values }))}
      onRaise={() => setCameraPanel(previous => ({ ...previous, z: 26 }))} />
    <nav className="map-controls" aria-label="地图工具">
      <button title="指北" className="compass" onClick={() => registry.active?.northUp()}>
        <span style={{ transform: 'rotate(' + -camera.headingDeg + 'deg)' }}>▲<small>N</small></span></button>
      <button title="放大" onClick={() => registry.active?.zoomIn()}><Icon name="plus" /></button>
      <button title="缩小" onClick={() => registry.active?.zoomOut()}><Icon name="minus" /></button>
      <button title="定位目标机" disabled={!state} onClick={() => { if (state) registry.active?.flyTo(state.pose); }}><Icon name="locate" /></button>
      <button title="适配场地" onClick={() => { setFollow(false); registry.active?.fitScene(); }}><Icon name="home" /></button>
    </nav>
    <footer className="status-bar">
      <span className="scale" style={{ width: Math.max(44, camera.scalePx) }}>{camera.scaleLabel}</span>
      <div className="status-values"><span>ENU {cursor ? cursor.enu.x.toFixed(1) + ', ' + cursor.enu.y.toFixed(1) : '—'} m</span>
        <span>视高 {camera.height.toFixed(0)} m</span><span>方位 {camera.headingDeg.toFixed(0)}°</span>
        <strong>{frame.mode === 'outdoor' ? '室外 WGS84' : '室内 ENU'}</strong>
        {picking && <span>在地图上单击选取目标</span>}</div>
    </footer>
  </main>;
}
