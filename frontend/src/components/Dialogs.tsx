import { useEffect, useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { Config, Drone, ExternalMap, FleetTransform, Frame, Plugin, RecoveryAction, Selection, SpatialTaskItem, Validation, XY } from '../types';
import type { DrawTool } from '../map/types';
import { droneStatusLabel, locationLabel } from '../utils/labels';
import AlignmentPreview, { transformOf } from './AlignmentPreview';
import Icon from './Icon';
import SchemaForm, { geometryFields, schemaFieldTitles } from './SchemaForm';

export function Modal({ title, onClose, children, footer, small = false }: {
  title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; small?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => { ref.current?.showModal(); }, []);
  return <dialog ref={ref} className={'modal ' + (small ? 'small' : '')} aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); onClose(); }}
    onClick={event => { if (event.target === ref.current) onClose(); }}>
    <div className="modal-shell">
      <header><h2 id={titleId}>{title}</h2><button aria-label="关闭弹窗" onClick={onClose}>×</button></header>
      <div className="modal-body">{children}</div>
      {footer && <footer>{footer}</footer>}
    </div>
  </dialog>;
}

export function ValidationView({ result, fieldTitles }: { result: Validation; fieldTitles?: Record<string, string> }) {
  return <div className={'validation ' + (result.ok ? 'ok' : 'error')} role="status">
    <strong>{result.ok ? '任务预检通过' : '任务预检未通过'}</strong>
    {result.issues.map((issue, index) => <div className="issue" key={index}>
      <code>{issue.code}</code><small>{locationLabel(issue.location, fieldTitles)}</small><span>{issue.message}</span>
    </div>)}
    {Object.entries(result.skill_mapping).map(([id, skills]) => <div className="skill-map" key={id}>
      <b>{id}</b>{Object.entries(skills).map(([skill, mode]) => <span className="pill" key={skill}>
        {skill} · {mode === 'native' ? '原生' : '降级执行'}
      </span>)}
    </div>)}
  </div>;
}

function PluginPicker({ options, selected, onSelect, empty }: {
  options: Plugin[]; selected: string; onSelect: (id: string) => void; empty: string;
}) {
  return options.length ? <div className="plugin-cards">{options.map(plugin =>
    <button className={'plugin-card ' + (selected === plugin.id ? 'selected' : '')} key={plugin.id}
      aria-pressed={selected === plugin.id} onClick={() => onSelect(plugin.id)}>
      <strong>{plugin.name || plugin.id}</strong><small>{plugin.description}</small>
      {!!plugin.supported_modes.length && <span>{plugin.supported_modes.map(mode => mode === 'indoor' ? '室内' : '室外').join(' / ')}</span>}
    </button>)}</div> : <p className="muted">{empty}</p>;
}

function NumberField({ label, value, onChange, step = .1 }: {
  label: string; value: number; onChange: (value: number) => void; step?: number;
}) {
  return <label className="field">{label}<input type="number" step={step} value={value}
    onChange={event => { if (Number.isFinite(event.target.valueAsNumber)) onChange(event.target.valueAsNumber); }} /></label>;
}

function BoundaryField({ label, value, onChange }: { label: string; value: XY[] | XY[][]; onChange: (value: unknown) => void }) {
  const [draft, setDraft] = useState<string>();
  const [invalid, setInvalid] = useState(false);
  return <label className="field">{label}
    <textarea aria-invalid={invalid} rows={2} value={draft ?? JSON.stringify(value)}
      onChange={event => {
        const input = event.target.value;
        setDraft(input);
        try {
          const parsed: unknown = JSON.parse(input);
          onChange(parsed);
          setInvalid(false);
        } catch { setInvalid(true); }
      }} onBlur={() => { if (!invalid) setDraft(undefined); }} />
    {invalid && <small className="danger-text">请输入有效的 ENU 坐标数组。</small>}
  </label>;
}
const isPoint = (value: unknown): value is XY => Array.isArray(value) && value.length === 2 && value.every(Number.isFinite);
const isPolygon = (value: unknown): value is XY[] => Array.isArray(value) && value.every(isPoint);
const defaultOrigin = { lat: 31.938635, lon: 118.789846, alt_amsl: 0 };

type MissionDialogProps = {
  frame: Frame; onFrame: (frame: Frame) => void; active: ExternalMap | null; maps: ExternalMap[];
  chosenMap: (id: string) => void; importMap: () => void; importMapFromSim: () => void;
  drones: Drone[]; selectedDrones: string[]; toggleDrone: (id: string) => void; refresh: () => void;
  transform: FleetTransform; setTransform: (value: FleetTransform) => void; applyAlignment: () => void; telemetryFrame: Frame;
  tasks: Plugin[]; task?: Plugin; taskValue: Config; pickTask: (id: string) => void; setTask: (value: Config) => void;
  planners: Plugin[]; planner?: Plugin; plannerValue: Config; pickPlanner: (id: string) => void; setPlanner: (value: Config) => void;
  monitorOptions: Plugin[]; monitors: Selection[]; setMonitors: (values: Selection[]) => void;
  schemaFields: ReturnType<typeof geometryFields>; drawInto: (tool: DrawTool, field?: string) => void; items: SpatialTaskItem[];
  validation: Validation | null; error: string; busy: boolean; running: boolean; filtering: boolean;
  close: () => void; validate: () => void; start: () => void;
};

export function MissionDialog(p: MissionDialogProps) {
  const [zone, setZone] = useState('rules');
  const checkResult = useRef<HTMLDivElement>(null);
  const inlineFrame = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (p.validation || p.error) checkResult.current?.scrollIntoView({ block: 'nearest' });
  }, [p.validation, p.error]);
  const fieldTitles = Object.assign({}, ...[p.task, p.planner, ...p.monitorOptions]
    .map(plugin => plugin && schemaFieldTitles(plugin.config_json_schema)));
  function submit(action: () => void) {
    const invalid = inlineFrame.current?.querySelector<HTMLTextAreaElement>('textarea[aria-invalid="true"]');
    if (invalid) { invalid.focus(); return; }
    action();
  }
  const setOrigin = (key: keyof typeof defaultOrigin, value: number) =>
    p.onFrame({ ...p.frame, geo_origin: { ...(p.frame.geo_origin ?? defaultOrigin), [key]: value } });
  return <Modal title="配置任务" onClose={p.close} footer={<>
    <span className="muted">{p.items.length} 个外部任务项 · 已选 {p.selectedDrones.length} 架无人机</span>
    <button disabled={p.busy || p.filtering} onClick={() => submit(p.validate)}><Icon name="locate" />任务预检</button>
    <button className="primary" disabled={p.busy || p.running || p.filtering || !p.task || !p.planner}
      onClick={() => submit(p.start)}><Icon name="play" />确认并启动任务</button>
  </>}>
    <nav className="modal-nav" aria-label="任务配置区块">
      {[['rules', '任务规则'], ['map', '地图与空域'], ['fleet', '参与机群与对齐'], ['plugins', '规划与监控']].map(([id, label]) =>
        <button key={id} className={zone === id ? 'selected' : ''} onClick={() => {
          setZone(id);
          document.getElementById('setup-' + id)?.scrollIntoView({ block: 'start' });
        }}>{label}</button>)}
    </nav>
    <fieldset className="setup-fields" disabled={p.busy}>
    <section className="setup-section" id="setup-rules">
      <h3>任务类型与规则</h3>
      <PluginPicker options={p.tasks} selected={p.task?.id ?? ''} onSelect={p.pickTask} empty="当前场地没有可用任务插件。" />
      {p.task && <SchemaForm plugin={p.task} value={p.taskValue} onChange={p.setTask} idPrefix="task-config" />}
      <div className="field-row">
        {p.schemaFields.map(field => <button key={field.name} disabled={p.running} onClick={() => p.drawInto(field.shape === 'polygon' ? 'area' : 'point', field.name)}>
          <Icon name="draw" />标绘{field.label}</button>)}
        <button disabled={p.running} onClick={() => p.drawInto('area')}><Icon name="plus" />标绘外部任务项</button>
      </div>
      {!!p.items.length && <p className="muted">外部任务项：{p.items.map(item => item.item_id).join('、')}</p>}
    </section>
    <section className="setup-section" id="setup-map">
      <div className="section-head"><h3>外部地图与空域</h3></div>
      <div className="map-import-actions">
        <button disabled={p.running || p.busy} onClick={p.importMap}>导入 .geojson / .json</button>
        <button disabled={p.running || p.busy} onClick={p.importMapFromSim}>从仿真器导入地图</button>
      </div>
      <div className="plugin-cards">{p.maps.map(map => <div className="plugin-card" key={map.map_id}>
        <strong>{map.name}</strong><small>{map.frame.mode === 'outdoor' ? '室外' : '室内'} · {map.obstacles.length} 个障碍</small>
        <button disabled={p.running || p.busy || p.active?.map_id === map.map_id} onClick={() => p.chosenMap(map.map_id)}>
          {p.active?.map_id === map.map_id ? '当前活动地图' : '激活此地图'}</button>
      </div>)}</div>
      {!p.active && <div className="field-set" ref={inlineFrame}>
        <div className="field-row">
          <label className="field">场地模式<select value={p.frame.mode} onChange={event => {
            const mode = event.target.value as Frame['mode'];
            p.onFrame({ ...p.frame, mode, geo_origin: mode === 'outdoor' ? p.frame.geo_origin ?? defaultOrigin : null });
          }}><option value="indoor">室内 ENU</option><option value="outdoor">室外 WGS84</option></select></label>
          <NumberField label="最低高度 (m)" value={p.frame.min_alt} onChange={min_alt => p.onFrame({ ...p.frame, min_alt })} />
          <NumberField label="最高高度 (m)" value={p.frame.max_alt} onChange={max_alt => p.onFrame({ ...p.frame, max_alt })} />
        </div>
        {p.frame.mode === 'outdoor' && <div className="field-row">
          <NumberField label="原点经度" step={.000001} value={p.frame.geo_origin?.lon ?? defaultOrigin.lon} onChange={value => setOrigin('lon', value)} />
          <NumberField label="原点纬度" step={.000001} value={p.frame.geo_origin?.lat ?? defaultOrigin.lat} onChange={value => setOrigin('lat', value)} />
          <NumberField label="原点高程 (m)" value={p.frame.geo_origin?.alt_amsl ?? 0} onChange={value => setOrigin('alt_amsl', value)} />
        </div>}
        <BoundaryField label="电子围栏 ENU" value={p.frame.geofence_polygon} onChange={value => {
          if (!isPolygon(value)) throw new Error();
          p.onFrame({ ...p.frame, geofence_polygon: value });
        }} />
        <BoundaryField label="静态禁飞区 ENU" value={p.frame.no_fly_zones} onChange={value => {
          if (!Array.isArray(value) || !value.every(isPolygon)) throw new Error();
          p.onFrame({ ...p.frame, no_fly_zones: value });
        }} />
        <div className="field-row">
          <button onClick={() => p.onFrame({ ...p.frame, geofence_polygon: [[-50, -50], [50, -50], [50, 50], [-50, 50]] })}>填入默认围栏</button>
          <button disabled={p.running} onClick={() => p.drawInto('fence')}>标绘围栏</button>
          <button disabled={p.running} onClick={() => p.drawInto('nfz')}>标绘禁飞区</button>
        </div>
      </div>}
    </section>
    <section className="setup-section" id="setup-fleet">
      <div className="section-head"><h3>参与机群与地图对齐</h3><button disabled={p.running} onClick={p.refresh}>刷新遥测</button></div>
      {p.drones.length ? <div className="fleet-rows">{p.drones.map(drone => <label key={drone.drone_id} className="fleet-row">
        <input type="checkbox" disabled={drone.status === 'OFFLINE'} checked={p.selectedDrones.includes(drone.drone_id)}
          onChange={() => p.toggleDrone(drone.drone_id)} />
        <b>{drone.drone_id}</b><span>{droneStatusLabel(drone)} · {drone.battery_pct.toFixed(1)}%</span>
        <code>{[drone.pose.x, drone.pose.y, drone.pose.z].map(n => n.toFixed(2)).join(' / ')} m · {((drone.pose.yaw ?? 0) * 180 / Math.PI).toFixed(1)}°</code>
        <span>{drone.payloads.join(' / ') || '无载荷'}</span>
      </label>)}</div> : <p className="muted">请先在「服务与连接」接入无人机。</p>}
      <div className="field-row four">
        {(['offset_x', 'offset_y', 'offset_z', 'yaw_offset'] as const).map((key, index) => <NumberField key={key}
          label={['东向偏移 (m)', '北向偏移 (m)', '垂直偏移 (m)', '偏航 (°)'][index]}
          value={index === 3 ? +(p.transform[key] * 180 / Math.PI).toFixed(2) : p.transform[key]}
          onChange={value => p.setTransform({ ...p.transform, [key]: index === 3 ? value * Math.PI / 180 : value })} />)}
      </div>
      <AlignmentPreview drones={p.drones} frame={p.frame} source={transformOf(p.telemetryFrame)} transform={p.transform} onChange={p.setTransform} />
      <div className="section-head">
        <small className="muted">拖动预览平移 · Shift + 拖动旋转</small>
        <button disabled={p.running || p.busy} onClick={p.applyAlignment}>应用对齐到地图</button>
      </div>
    </section>
    <section className="setup-section" id="setup-plugins">
      <h3>兼容规划器与监控插件</h3>
      <PluginPicker options={p.planners} selected={p.planner?.id ?? ''} onSelect={p.pickPlanner}
        empty={p.filtering ? '查询兼容规划器…' : '当前任务没有兼容规划器。'} />
      {p.planner && <SchemaForm plugin={p.planner} value={p.plannerValue} onChange={p.setPlanner} idPrefix="planner-config" />}
      {!!p.monitorOptions.length && <h4>监控插件</h4>}
      {p.monitorOptions.map(plugin => {
        const current = p.monitors.find(entry => entry.plugin_id === plugin.id);
        return <div className="monitor-config" key={plugin.id}>
          <label><input type="checkbox" checked={!!current} onChange={() => p.setMonitors(current
            ? p.monitors.filter(entry => entry.plugin_id !== plugin.id) : [...p.monitors, { plugin_id: plugin.id, config: {} }])} />{plugin.name || plugin.id}</label>
          {current && <SchemaForm plugin={plugin} value={current.config} idPrefix={'monitor-' + plugin.id}
            onChange={config => p.setMonitors(p.monitors.map(entry => entry.plugin_id === plugin.id ? { ...entry, config } : entry))} />}
        </div>;
      })}
    </section>
    </fieldset>
    <div ref={checkResult}>
      {p.error && <p role="alert" className="danger-text">{p.error}</p>}
      {p.validation && <ValidationView result={p.validation} fieldTitles={fieldTitles} />}
    </div>
  </Modal>;
}

export function ConnectionsDialog({ close, connect, refresh, recover, busy, error, plugins, drones, running }: {
  close: () => void; connect: (body: Config) => void; refresh: () => void; busy: boolean; error: string;
  recover: (id: string, action: RecoveryAction) => void;
  plugins: Plugin[]; drones: Drone[]; running: boolean;
}) {
  const [url, setUrl] = useState('');
  const [ids, setIds] = useState('');
  const [plugin, setPlugin] = useState('');
  const [replace, setReplace] = useState(false);
  return <Modal small title="服务与连接" onClose={close} footer={<>
    <button disabled={busy || running} onClick={refresh}>刷新遥测</button>
    <button disabled={busy || running} onClick={() => connect({})}>连接默认仿真机群</button>
    <button className="primary" disabled={busy || running} onClick={() => connect({
      ...url.trim() && { base_url: url.trim() },
      ...ids.trim() && { drone_ids: ids.split(/[,，]/).map(id => id.trim()).filter(Boolean) },
      ...plugin && { plugin_id: plugin }, replace,
    })}>连接机群</button>
  </>}>
    <label className="field">服务地址<input value={url} onChange={event => setUrl(event.target.value)} placeholder="http://127.0.0.1:9200" /></label>
    <label className="field">无人机 ID<input value={ids} onChange={event => setIds(event.target.value)} placeholder="逗号分隔，由服务提供" /></label>
    <label className="field">无人机适配器<select value={plugin} onChange={event => setPlugin(event.target.value)}>
      <option value="">使用平台默认</option>{plugins.map(entry => <option key={entry.id} value={entry.id}>{entry.name || entry.id}</option>)}
    </select></label>
    <label className="check"><input type="checkbox" checked={replace} onChange={event => setReplace(event.target.checked)} />用本次连接替换当前机群</label>
    <div className="fleet-rows">{drones.map(drone => <div key={drone.drone_id} className="list-row">
      <b>{drone.drone_id}</b><span>{droneStatusLabel(drone)} · {drone.battery_pct.toFixed(0)}%</span>
      <div className="field-row">
        <button disabled={busy || running || drone.status !== 'HOVERING' || drone.manual_standby || !!drone.active_cmd_id}
          title="允许悬停中的无人机接收下一项任务" onClick={() => recover(drone.drone_id, 'standby')}>恢复待命</button>
        <button disabled={busy || running || !['HOVERING', 'EXECUTING'].includes(drone.status)}
          onClick={() => recover(drone.drone_id, 'RTL')}>发送返航</button>
      </div>
    </div>)}</div>
    {error && <p className="danger-text" role="alert">{error}</p>}
  </Modal>;
}
