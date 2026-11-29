import { useEffect, useId, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { Config, ConnectRequest, Drone, DroneConnectSpec, ExternalMap, FleetTransform, Frame, Issue, Plugin, PointENU, Validation, XY } from '../types';
import type { DrawTool } from '../map/types';
import { locationLabel, splitTags } from '../utils/labels';
import AlignmentPreview, { transformOf } from './AlignmentPreview';
import SchemaForm from './SchemaForm';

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

export function ValidationView({ result, fieldTitles, onIssue }: {
  result: Validation; fieldTitles?: Record<string, string>; onIssue?: (issue: Issue) => void;
}) {
  return <div className={'validation ' + (result.ok ? 'ok' : 'error')} role="status">
    <strong>{result.ok ? '任务预检通过' : '任务预检未通过'}</strong>
    {result.issues.map((issue, index) => {
      const contents = <><code>{issue.code}</code><small>{locationLabel(issue.location, fieldTitles)}</small><span>{issue.message}</span></>;
      return onIssue
        ? <button type="button" className="issue issue-link" key={index} onClick={() => onIssue(issue)}>{contents}</button>
        : <div className="issue" key={index}>{contents}</div>;
    })}
    {Object.entries(result.skill_mapping).map(([id, skills]) => <div className="skill-map" key={id}>
      <b>{id}</b>{Object.entries(skills).map(([skill, mode]) => <span className="pill" key={skill}>
        {skill} · {mode === 'native' ? '原生' : '降级执行'}
      </span>)}
    </div>)}
  </div>;
}

export function PluginPicker({ options, selected, onSelect, empty }: {
  options: Plugin[]; selected: string; onSelect: (id: string) => void; empty: string;
}) {
  return options.length ? <div className="plugin-cards">{options.map(plugin =>
    <button type="button" className={'plugin-card ' + (selected === plugin.id ? 'selected' : '')} key={plugin.id}
      aria-pressed={selected === plugin.id} onClick={() => onSelect(plugin.id)}>
      <strong>{plugin.name || plugin.id}</strong><small>{plugin.description}</small>
      {!!plugin.supported_modes.length && <span>{plugin.supported_modes.map(mode => mode === 'indoor' ? '室内' : '室外').join(' / ')}</span>}
    </button>)}</div> : <p className="muted">{empty}</p>;
}

function NumberField({ id, label, value, onChange, step = .1 }: {
  id?: string; label: string; value: number; onChange: (value: number) => void; step?: number;
}) {
  return <label className="field">{label}<input id={id} type="number" step={step} value={value}
    onChange={event => { if (Number.isFinite(event.target.valueAsNumber)) onChange(event.target.valueAsNumber); }} /></label>;
}

function BoundaryField({ id, label, value, onChange }: { id?: string; label: string; value: XY[] | XY[][]; onChange: (value: unknown) => void }) {
  const [draft, setDraft] = useState<string>();
  const [invalid, setInvalid] = useState(false);
  return <label className="field">{label}
    <textarea id={id} aria-invalid={invalid} rows={2} value={draft ?? JSON.stringify(value)}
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

export function NoFlyZones({ zones, remove }: { zones: XY[][]; remove: (index: number) => void }) {
  return <ol className="nfz-list">{zones.map((zone, index) => <li key={index}>
    <span>禁飞区 {index + 1} · {zone.length} 个顶点</span><button type="button" className="danger-text"
      onClick={() => remove(index)} aria-label={'删除禁飞区 ' + (index + 1)}>删除</button>
  </li>)}</ol>;
}

type SiteDialogProps = {
  frame: Frame; editAirspace: (change: (frame: Frame) => Frame) => void;
  active: ExternalMap | null; maps: ExternalMap[]; draft: boolean; focusField?: string;
  chosenMap: (id: string) => void; importMap: () => void; importMapFromSim: () => void;
  drones: Drone[]; refresh: () => void; transform: FleetTransform; setTransform: (value: FleetTransform) => void;
  applyAlignment: () => void; telemetryFrame: Frame; drawInto: (tool: DrawTool) => void;
  removeZone: (index: number) => void; error: string; busy: boolean; running: boolean; close: () => void;
};

export function SiteDialog(p: SiteDialogProps) {
  useEffect(() => {
    if (p.focusField === undefined) return;
    const node = document.getElementById('site-' + p.focusField) ?? document.getElementById('site-airspace');
    node?.focus();
    node?.scrollIntoView({ block: 'nearest' });
  }, [p.focusField]);
  const setOrigin = (key: keyof typeof defaultOrigin, value: number) =>
    p.editAirspace(frame => ({ ...frame, geo_origin: { ...(frame.geo_origin ?? defaultOrigin), [key]: value } }));
  const disabled = p.busy || p.running;
  return <Modal title="场地与对齐" onClose={p.close}>
    <fieldset className="setup-fields" disabled={disabled}>
      <section className="setup-section">
        <h3>活动地图</h3>
        {p.draft && <p className="muted">请先保存或放弃空域草稿，再切换地图或应用对齐。</p>}
        <div className="map-import-actions">
          <button disabled={p.draft} onClick={p.importMap}>导入 .geojson / .json</button>
          <button disabled={p.draft} onClick={p.importMapFromSim}>从仿真器导入地图</button>
        </div>
        <div className="plugin-cards">{p.maps.map(map => <div className="plugin-card" key={map.map_id}>
          <strong>{map.name}</strong><small>{map.frame.mode === 'outdoor' ? '室外' : '室内'} · {map.obstacles.length} 个障碍</small>
          <button disabled={p.draft || p.active?.map_id === map.map_id} onClick={() => p.chosenMap(map.map_id)}>
            {p.active?.map_id === map.map_id ? '当前活动地图' : '激活此地图'}</button>
        </div>)}</div>
      </section>
      <section className="setup-section">
        <h3 id="site-airspace" tabIndex={-1}>{p.active ? '活动地图空域' : '内联场地'}</h3>
        <div className="field-row">
          {!p.active && <label className="field">场地模式<select id="site-mode" value={p.frame.mode} onChange={event => {
            const mode = event.target.value as Frame['mode'];
            p.editAirspace(frame => ({ ...frame, mode, geo_origin: mode === 'outdoor' ? frame.geo_origin ?? defaultOrigin : null }));
          }}><option value="indoor">室内 ENU</option><option value="outdoor">室外 WGS84</option></select></label>}
          <NumberField id="site-min_alt" label="最低高度 (m)" value={p.frame.min_alt}
            onChange={min_alt => p.editAirspace(frame => ({ ...frame, min_alt }))} />
          <NumberField id="site-max_alt" label="最高高度 (m)" value={p.frame.max_alt}
            onChange={max_alt => p.editAirspace(frame => ({ ...frame, max_alt }))} />
        </div>
        {!p.active && p.frame.mode === 'outdoor' && <div className="field-row">
          <NumberField id="site-geo_origin" label="原点经度" step={.000001} value={p.frame.geo_origin?.lon ?? defaultOrigin.lon} onChange={value => setOrigin('lon', value)} />
          <NumberField label="原点纬度" step={.000001} value={p.frame.geo_origin?.lat ?? defaultOrigin.lat} onChange={value => setOrigin('lat', value)} />
          <NumberField label="原点高程 (m)" value={p.frame.geo_origin?.alt_amsl ?? 0} onChange={value => setOrigin('alt_amsl', value)} />
        </div>}
        <BoundaryField id="site-geofence_polygon" label="电子围栏 ENU" value={p.frame.geofence_polygon} onChange={value => {
          if (!isPolygon(value)) throw new Error();
          p.editAirspace(frame => ({ ...frame, geofence_polygon: value }));
        }} />
        <details><summary id="site-no_fly_zones">静态禁飞区 · {p.frame.no_fly_zones.length} 个</summary>
          <NoFlyZones zones={p.frame.no_fly_zones} remove={p.removeZone} />
          {!p.active && <BoundaryField label="静态禁飞区 ENU" value={p.frame.no_fly_zones} onChange={value => {
            if (!Array.isArray(value) || !value.every(isPolygon)) throw new Error();
            p.editAirspace(frame => ({ ...frame, no_fly_zones: value }));
          }} />}
        </details>
        <div className="field-row">
          {!p.active && <button onClick={() => p.editAirspace(frame => ({
            ...frame, geofence_polygon: [[-50, -50], [50, -50], [50, 50], [-50, 50]],
          }))}>填入默认围栏</button>}
          <button onClick={() => p.drawInto('fence')}>标绘围栏</button>
          <button onClick={() => p.drawInto('nfz')}>标绘禁飞区</button>
        </div>
      </section>
      <section className="setup-section">
        <div className="section-head"><h3 id="site-fleet_transform" tabIndex={-1}>机群对齐</h3><button onClick={p.refresh}>刷新遥测</button></div>
        <div className="field-row four">
          {(['offset_x', 'offset_y', 'offset_z', 'yaw_offset'] as const).map((key, index) => <NumberField key={key}
            label={['东向偏移 (m)', '北向偏移 (m)', '垂直偏移 (m)', '偏航 (°)'][index]}
            value={index === 3 ? +(p.transform[key] * 180 / Math.PI).toFixed(2) : p.transform[key]}
            onChange={value => p.setTransform({ ...p.transform, [key]: index === 3 ? value * Math.PI / 180 : value })} />)}
        </div>
        <AlignmentPreview drones={p.drones} frame={p.frame} source={transformOf(p.telemetryFrame)} transform={p.transform}
          onChange={value => { if (!disabled) p.setTransform(value); }} />
        <div className="section-head"><small className="muted">拖动预览平移 · Shift + 拖动旋转</small>
          <button disabled={p.draft} onClick={p.applyAlignment}>应用对齐到地图</button></div>
      </section>
    </fieldset>
    {p.error && <p role="alert" className="danger-text">{p.error}</p>}
  </Modal>;
}

type ConnectionRow = {
  key: string; id: string; pluginId: string; url: string; tags?: string; config: Config; initial?: PointENU; advanced?: boolean;
};
const newConnectionRow = (): ConnectionRow =>
  ({ key: crypto.randomUUID(), id: '', pluginId: '', url: '', config: {} });
const connectFields = new Set(['drone_id', 'base_url', 'payloads', 'initial_pose']);

export function ConnectionsDialog({ close, connect, refresh, busy, error, plugins, drones, running }: {
  close: () => void; connect: (body: ConnectRequest) => void; refresh: () => void; busy: boolean; error: string;
  plugins: Plugin[]; drones: Drone[]; running: boolean;
}) {
  const [rows, setRows] = useState(() => [newConnectionRow()]);
  const [replace, setReplace] = useState(false);
  const [inputError, setInputError] = useState('');
  const disabled = busy || running;
  const edit = (key: string, changes: Partial<ConnectionRow>) =>
    setRows(previous => previous.map(row => row.key === key ? { ...row, ...changes } : row));

  function submit() {
    const ids = rows.map(row => row.id.trim());
    if (ids.some(id => !id) || new Set(ids).size !== ids.length) {
      setInputError('每行须填写非空且不重复的无人机 ID。');
      return;
    }
    setInputError('');
    const specs: DroneConnectSpec[] = rows.map((row, index) => ({
      drone_id: ids[index], plugin_id: row.pluginId || undefined, base_url: row.url.trim() || undefined,
      initial_pose: row.initial, payloads: row.tags === undefined ? undefined : splitTags(row.tags), config: row.config,
    }));
    connect({ drones: specs, replace });
  }

  return <Modal title="服务与连接" onClose={close} footer={<>
    <button disabled={disabled} onClick={refresh}>刷新遥测</button>
    <button disabled={disabled} onClick={() => { setInputError(''); connect({ replace }); }}>连接默认仿真机群</button>
    <button className="primary" disabled={disabled || (!rows.length && !replace)} onClick={submit}>连接机群</button>
  </>}>
    <fieldset disabled={disabled}>
      <div className="field-row">
        <button onClick={() => setRows(previous => [...previous, newConnectionRow()])}>新增无人机</button>
        <button disabled={!drones.length} onClick={() => {
          setInputError('');
          setRows(drones.map(drone => ({ ...newConnectionRow(), id: drone.drone_id,
            pluginId: plugins.some(plugin => plugin.id === drone.adapter_type) ? drone.adapter_type! : '',
            tags: drone.payloads.join(', '),
          })));
        }}>载入当前机群</button>
        <label className="check"><input type="checkbox" checked={replace} onChange={event => setReplace(event.target.checked)} />替换当前机群</label>
      </div>
      {rows.map((row, index) => {
        const plugin = plugins.find(entry => entry.id === row.pluginId);
        const schema = plugin?.config_json_schema;
        const extra = Object.fromEntries(Object.entries(schema?.properties ?? {}).filter(([name]) => !connectFields.has(name)));
        return <section className="connection-row" key={row.key} aria-label={'无人机配置 ' + (index + 1)}>
          <div className="field-row">
            <label className="field">无人机 ID<input value={row.id} onChange={event => edit(row.key, { id: event.target.value })} /></label>
            <label className="field">适配器<select value={row.pluginId}
              onChange={event => edit(row.key, { pluginId: event.target.value, config: {} })}>
              <option value="">沿用当前或平台默认</option>
              {plugins.map(entry => <option key={entry.id} value={entry.id}>{entry.name || entry.id}</option>)}
            </select></label>
            <button className="danger-text" onClick={() => setRows(previous => previous.filter(entry => entry.key !== row.key))}>删除行</button>
          </div>
          <div className="field-row">
            <label className="field">服务地址<input type="url" value={row.url} placeholder="留空沿用现有设置"
              onChange={event => edit(row.key, { url: event.target.value })} /></label>
            <label className="field">载荷标签<input value={row.tags ?? ''} placeholder="多个用逗号分隔"
              onChange={event => edit(row.key, { tags: event.target.value })} /></label>
          </div>
          <label className="check"><input type="checkbox" checked={!!row.initial} onChange={event =>
            edit(row.key, { initial: event.target.checked ? { x: 0, y: 0, z: 0, yaw: 0 } : undefined })} />设置初位</label>
          {row.initial && <div className="field-row four">
            {(['x', 'y', 'z', 'yaw'] as const).map((axis, i) => <NumberField key={axis}
              label={['东 (m)', '北 (m)', '高 (m)', '航向 (rad)'][i]} value={row.initial?.[axis] ?? 0}
              onChange={value => edit(row.key, { initial: { ...row.initial!, [axis]: value } })} />)}
          </div>}
          {plugin && Object.keys(extra).length > 0 && <details onToggle={event => edit(row.key, { advanced: event.currentTarget.open })}>
            <summary>适配器配置</summary>
            {row.advanced && <SchemaForm plugin={{ ...plugin, config_json_schema: { ...schema, properties: extra,
              required: schema?.required?.filter((name: string) => !connectFields.has(name)) } }}
              value={row.config} onChange={config => edit(row.key, { config })} idPrefix={'adapter-' + row.key} />}
          </details>}
        </section>;
      })}
    </fieldset>
    {(inputError || error) && <p className="danger-text" role="alert">{inputError || error}</p>}
  </Modal>;
}
