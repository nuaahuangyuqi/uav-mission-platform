import { useState } from 'react';
import type { RJSFSchema } from '@rjsf/utils';
import { api, errorText } from '../api/client';
import type { Config, ConnectRequest, DiscoveredDrone, FleetEntry, Plugin } from '../types';
import { droneStatusLabel } from '../utils/labels';
import SchemaForm from './SchemaForm';

const tabs = { connect: '无人机接入', auth: '无人机认证', status: '状态与激活控制' } as const;
type Tab = keyof typeof tabs;
type DiscoveryRow = DiscoveredDrone & { key: string; drone_id: string; selected: boolean };
const authLabels = { PENDING: '待认证', AUTHENTICATED: '已认证', REJECTED: '已拒绝' };
const offlineLabels = { CONNECTED: '已连接', DISCONNECTED: '未连接', OFFLINE: '离线' };
const hidden = '—（未激活隐藏）';

function isBusy(entry: FleetEntry) {
  return entry.display_status === 'ACTIVE_FLYING' || Boolean(entry.telemetry?.active_cmd_id)
    || (entry.telemetry?.pose.z ?? 0) > 0.05;
}

export default function FleetManagementView({ entries, plugins, running, refresh, onChange, openControl, error }: {
  entries: FleetEntry[]; plugins: Plugin[]; running: boolean; refresh: () => Promise<FleetEntry[]>;
  onChange: (entries: FleetEntry[]) => void; openControl: (id: string) => void; error: string;
}) {
  const [tab, setTab] = useState<Tab>('connect');
  const [checked, setChecked] = useState<string[]>([]);
  const [mode, setMode] = useState<'ids' | 'range'>('ids');
  const [explicitIds, setExplicitIds] = useState('');
  const [prefix, setPrefix] = useState('uav_');
  const [first, setFirst] = useState('1');
  const [last, setLast] = useState('10');
  const [pluginId, setPluginId] = useState('');
  const [config, setConfig] = useState<Config>({});
  const [increment, setIncrement] = useState('');
  const [credential, setCredential] = useState('');
  const [note, setNote] = useState('');
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');
  const [failed, setFailed] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [scanResults, setScanResults] = useState<DiscoveryRow[] | null>(null);
  const [scanError, setScanError] = useState('');
  const selected = entries.filter(entry => checked.includes(entry.drone_id));
  const ids = selected.map(entry => entry.drone_id);
  const plugin = plugins.find(entry => entry.id === pluginId);
  const schema = plugin?.config_json_schema;
  const advancedConfig = schema?.['x-ump-advanced-config'] === true;
  const idField = schema?.properties?.drone_id;
  const schemaId: unknown = idField && typeof idField === 'object' ? (idField as RJSFSchema).default : undefined;
  const defaultId = advancedConfig && typeof schemaId === 'string' ? schemaId : '';
  const fields = Object.fromEntries(Object.entries(schema?.properties ?? {}).filter(([name]) => name !== 'drone_id'));
  const defaults: Config = {};
  const numeric = [];
  for (const [key, value] of Object.entries(fields)) {
    if (typeof value !== 'object' || value === null) continue;
    const field = value as RJSFSchema;
    if (advancedConfig && field.default !== undefined) defaults[key] = field.default;
    if (field.type === 'integer' || field.type === 'number') numeric.push({ key, title: field.title ?? key });
  }
  const locked = pending || running;

  async function modify(action: () => Promise<FleetEntry[]>, success: string, publish = true) {
    setPending(true); setFailed(false); setMessage('');
    try {
      const updated = await action();
      if (publish) onChange(updated);
      setChecked(previous => previous.filter(id => updated.some(entry => entry.drone_id === id)));
      setMessage(success);
      return updated;
    } catch (failure) { setFailed(true); setMessage(errorText(failure)); }
    finally { setPending(false); }
  }

  async function scanFleet() {
    setScanning(true);
    setScanError('');
    try {
      const results = await api.discoverFleet(1);
      setScanResults(results.map(drone => ({
        ...drone, key: JSON.stringify([drone.plugin_id, drone.endpoint]),
        drone_id: drone.suggested_drone_id, selected: false,
      })));
    } catch (failure) { setScanError(errorText(failure)); }
    finally { setScanning(false); }
  }

  function updateDiscovery(key: string, changes: Partial<Pick<DiscoveryRow, 'selected' | 'drone_id'>>) {
    setScanResults(rows => rows?.map(row => row.key === key ? { ...row, ...changes } : row) ?? null);
  }

  function connectDiscovered(rows: DiscoveryRow[], activateNow = false) {
    const drones = rows.map(({ drone_id, plugin_id, config }) => ({ drone_id: drone_id.trim(), plugin_id, config }));
    const names = new Set(drones.map(drone => drone.drone_id));
    if (!names.size || names.has('') || names.size !== drones.length || names.size > 100) {
      setScanError('每批填写 1–100 个不重复的无人机 ID。'); return;
    }
    setScanError('');
    const connected = new Set(rows.map(row => row.key));
    void modify(async () => {
      const updated = await (activateNow ? api.connectAndActivate(drones) : api.connect({ drones }));
      setScanResults(previous => previous?.filter(row => !connected.has(row.key)) ?? null);
      return updated;
    }, activateNow ? '无人机已接入并激活。' : '接入已提交，请核验新登记的无人机。').then(updated => {
      if (!updated || !activateNow) return;
      if (drones.length === 1 && updated.some(entry => entry.drone_id === drones[0].drone_id && entry.activated)) {
        openControl(drones[0].drone_id);
      } else {
        setTab('status');
      }
    });
  }

  function submit() {
    const start = Number(first), end = Number(last);
    if (mode === 'range' && (!prefix.trim() || !first.trim() || !last.trim() || !Number.isSafeInteger(start)
      || !Number.isSafeInteger(end) || start < 0 || end < start || end - start >= 100)) {
      setFailed(true); setMessage('请输入有效的前缀和编号范围，每批最多 100 架。'); return;
    }
    const names = mode === 'ids' ? (explicitIds.trim() || defaultId).split(/[,，\s]+/).filter(Boolean)
      : Array.from({ length: end - start + 1 }, (_, index) => prefix.trim() + (start + index));
    if (!names.length || names.length > 100 || new Set(names).size !== names.length) {
      setFailed(true); setMessage('每批填写 1–100 个不重复的无人机 ID。'); return;
    }
    let body: ConnectRequest;
    if (increment) {
      const startValue = config[increment];
      if (typeof startValue !== 'number' || !Number.isFinite(startValue)) {
        setFailed(true); setMessage('请在适配器表单中填写递增字段的起始值。'); return;
      }
      body = { drones: names.map((drone_id, index) => ({
        drone_id, plugin_id: pluginId || undefined, config: { ...config, [increment]: startValue + index },
      })) };
    } else {
      body = { drone_ids: names, plugin_id: pluginId || undefined, config };
    }
    setConfig(Object.fromEntries(Object.entries(config).filter(([key]) =>
      !(typeof fields[key] === 'object' && (fields[key] as RJSFSchema).writeOnly))));
    void modify(() => api.connect(body), '接入已提交，请核验新登记的无人机。');
  }

  const authenticate = (targets: string[], action: 'approve' | 'reject' | 'revoke') => {
    const secret = action === 'approve' ? credential || undefined : undefined;
    if (action === 'approve') setCredential('');
    void modify(() => api.authenticate(targets, action, secret, note.trim() || undefined), '认证记录已更新。');
  };
  const activate = (targets: string[], activated: boolean) =>
    void modify(() => api.activateFleet(targets, activated), activated ? '已激活所选无人机。' : '已取消激活。');
  const disconnect = (targets: string[]) =>
    void modify(() => api.disconnectFleet(targets), '已断开所选无人机。');
  const authButtons = (targets: FleetEntry[]) => <>
    <button disabled={pending || !targets.length || targets.some(entry => entry.connection_status !== 'CONNECTED')}
      onClick={() => authenticate(targets.map(entry => entry.drone_id), 'approve')}>核验认证</button>
    <button disabled={locked || !targets.length || targets.some(isBusy)}
      onClick={() => authenticate(targets.map(entry => entry.drone_id), 'reject')}>拒绝认证</button>
    <button disabled={locked || !targets.length || targets.some(isBusy)}
      onClick={() => authenticate(targets.map(entry => entry.drone_id), 'revoke')}>撤销认证</button>
  </>;
  const activeButtons = (targets: FleetEntry[]) => {
    const eligible = targets.length > 0 && targets.every(entry => entry.auth_status === 'AUTHENTICATED'
      && entry.connection_status === 'CONNECTED' && entry.display_status !== 'FAULT' && !isBusy(entry));
    const hint = targets.some(entry => entry.auth_status !== 'AUTHENTICATED') ? '请先核验认证'
      : targets.some(isBusy) || running ? '任务或飞行中，激活状态已锁定' : '须已连接且无故障';
    return <>
      <span title={!eligible || running ? hint : undefined}><button disabled={locked || !eligible || targets.every(entry => entry.activated)}
        onClick={() => activate(targets.map(entry => entry.drone_id), true)}>激活</button></span>
      <button disabled={locked || !targets.some(entry => entry.activated) || targets.some(isBusy)}
        onClick={() => activate(targets.map(entry => entry.drone_id), false)}>取消激活</button>
    </>;
  };

  const configForm = plugin && Object.keys(fields).length > 0 &&
    <SchemaForm plugin={{ ...plugin, config_json_schema: {
      ...schema, properties: fields, required: schema?.required?.filter((name: string) => name !== 'drone_id'),
    } }} populateDefaults={false} value={advancedConfig ? { ...defaults, ...config } : config}
      onChange={setConfig} idPrefix="fleet-template" />;
  const incrementField = numeric.length > 0 &&
    <label className="field">逐机递增字段<select value={increment} onChange={event => setIncrement(event.target.value)}>
      <option value="">复用全部模板值</option>
      {numeric.map(({ key, title }) => <option key={key} value={key}>{title}（逐机 +1）</option>)}
    </select></label>;

  return <main className="fleet-workbench">
    <div className="os-section-head"><h1>集群管理</h1>
      <button disabled={pending} onClick={() => void modify(refresh, '已刷新机群。', false)}>刷新机群</button></div>
    <div className="fleet-stats">
      <span>已接入 <b>{entries.length}</b></span><span>待认证 <b>{entries.filter(entry => entry.auth_status === 'PENDING').length}</b></span>
      <span>已激活 <b>{entries.filter(entry => entry.activated).length}</b></span>
    </div>
    <nav className="fleet-tabs" aria-label="集群管理页签">
      {(Object.keys(tabs) as Tab[]).map(key => <button key={key} aria-current={tab === key ? 'page' : undefined}
        onClick={() => { setTab(key); setChecked([]); setMessage(''); }}>{tabs[key]}</button>)}
    </nav>
    {tab === 'connect' && <section className="fleet-card" aria-busy={scanning}>
      <div className="os-section-head"><h2>局域网自动发现</h2>
        <div className="field-row fleet-row-actions">
          <button disabled={scanning || pending} onClick={() => void scanFleet()}>
            {scanning ? '正在扫描…' : '扫描局域网无人机'}
          </button>
          {!!scanResults?.length && <>
            <button disabled={locked || scanning || !scanResults.some(row => row.selected)}
              onClick={() => connectDiscovered(scanResults.filter(row => row.selected))}>一键接入所选</button>
            <button className="primary" disabled={locked || scanning || !scanResults.some(row => row.selected)}
              onClick={() => connectDiscovered(scanResults.filter(row => row.selected), true)}>接入并激活所选</button>
          </>}
        </div>
      </div>
      {scanError && <p className="danger-text" role="alert">{scanError}</p>}
      {scanResults?.length === 0 && !scanning && !scanError && <p className="muted">
        暂无待接入设备。请确认本机已连上无人机所在的网络，也可以在下方选择适配器并填写地址。
      </p>}
      {!!scanResults?.length && <div className="fleet-table-scroll">
        <table className="fleet-table fleet-table-connect fleet-discovery-table">
          <thead><tr><th className="fleet-col-select" scope="col">选</th><th className="fleet-col-id" scope="col">无人机 ID</th>
            <th scope="col">适配器与地址</th><th scope="col">摘要</th><th className="fleet-col-actions" scope="col">操作</th></tr></thead>
          <tbody>{scanResults.map(row => <tr key={row.key}>
            <td><input type="checkbox" aria-label={`选择 ${row.drone_id || row.endpoint}`}
              checked={row.selected} disabled={locked || scanning}
              onChange={event => updateDiscovery(row.key, { selected: event.target.checked })} /></td>
            <td><input value={row.drone_id} aria-label={`${row.endpoint} 的无人机 ID`} disabled={locked || scanning}
              onChange={event => updateDiscovery(row.key, { drone_id: event.target.value })} /></td>
            <th scope="row">{row.plugin_name || row.plugin_id}<small><code>{row.endpoint}</code></small></th>
            <td>{row.summary || '—'}</td>
            <td><div className="fleet-row-actions">
              <button disabled={locked || scanning} onClick={() => connectDiscovered([row])}>一键接入</button>
              <button className="primary" disabled={locked || scanning}
                onClick={() => connectDiscovered([row], true)}>一键接入并激活</button>
            </div></td>
          </tr>)}</tbody>
        </table>
      </div>}
    </section>}
    {tab === 'connect' && <section className="fleet-card">
      <h2>批量接入</h2>
      <fieldset disabled={locked}>
        <div className="field-row">
          <label className="field">ID 输入<select value={mode} onChange={event => setMode(event.target.value as typeof mode)}>
            <option value="ids">单机或 ID 列表</option><option value="range">前缀与编号范围</option>
          </select></label>
          {mode === 'ids' ? <label className="field wide-field">无人机 ID<input value={explicitIds} placeholder={defaultId || 'uav_1, uav_2'}
            onChange={event => setExplicitIds(event.target.value)} /></label> : <>
            <label className="field">前缀<input value={prefix} onChange={event => setPrefix(event.target.value)} /></label>
            <label className="field">起始编号<input type="number" min="0" value={first} onChange={event => setFirst(event.target.value)} /></label>
            <label className="field">结束编号<input type="number" min="0" value={last} onChange={event => setLast(event.target.value)} /></label>
          </>}
          <label className="field">连接适配器<select value={pluginId} onChange={event => {
            setPluginId(event.target.value); setConfig({}); setIncrement('');
          }}><option value="">平台默认适配器</option>
            {plugins.map(entry => <option key={entry.id} value={entry.id}>{entry.name || entry.id}</option>)}
          </select></label>
        </div>
        {advancedConfig && configForm ? <details className="fleet-advanced" key={pluginId}>
          <summary>高级连接设置</summary>
          {configForm}
          {incrementField}
        </details> : configForm}
        <div className="field-row">
          {!advancedConfig && incrementField}
          <button className="primary" onClick={submit}>接入机群</button>
          <button onClick={() => void modify(() => api.connect({}), '已请求接入默认仿真机群。')}>接入默认仿真机群</button>
        </div>
      </fieldset>
    </section>}
    {tab === 'auth' && <section className="fleet-card field-row">
      <label className="field">认证密钥<input type="password" autoComplete="off" value={credential}
        onChange={event => setCredential(event.target.value)} placeholder="平台启用密钥时填写" /></label>
      <label className="field wide-field">认证备注<input value={note} maxLength={512} onChange={event => setNote(event.target.value)} /></label>
    </section>}
    <section className="fleet-card">
      <div className="os-section-head"><h2>{tabs[tab]}</h2>
        <div className="field-row fleet-row-actions">
          {tab === 'connect' && <button className="danger" disabled={locked || !ids.length || selected.some(isBusy)}
            onClick={() => disconnect(ids)}>断开所选</button>}
          {tab === 'auth' && authButtons(selected)}
          {tab === 'status' && activeButtons(selected)}
        </div></div>
      {running && <p className="muted">任务运行中，机群变更已锁定。</p>}
      {tab === 'status' && entries.some(entry => entry.auth_status !== 'AUTHENTICATED') &&
        <p className="muted">待认证或已拒绝的无人机须先通过核验才能激活。</p>}
      {!entries.length ? <p className="os-empty">暂无已接入无人机。</p> : <div className="fleet-table-scroll">
        <table className={'fleet-table fleet-table-' + tab}>
          <colgroup>
            <col className="fleet-col-select" /><col className="fleet-col-id" /><col className="fleet-col-state" />
            {tab === 'status' ? <>
              <col className="fleet-col-pose" /><col className="fleet-col-battery" /><col className="fleet-col-capabilities" />
            </> : <>
              <col className="fleet-col-endpoint" />{tab === 'auth' && <col className="fleet-col-auth" />}
            </>}
            <col className="fleet-col-actions" />
          </colgroup>
          <thead><tr>
          <th scope="col"><input type="checkbox" aria-label="选择全部无人机" checked={selected.length === entries.length}
            onChange={event => setChecked(event.target.checked ? entries.map(entry => entry.drone_id) : [])} /></th>
          <th scope="col">无人机</th><th scope="col">状态</th>
          {tab === 'status' ? <><th scope="col">X / Y / Z / Yaw</th><th scope="col">电量</th><th scope="col">载荷 / 能力</th></>
            : <><th scope="col">连接端点</th>{tab === 'auth' && <th scope="col">认证时间 / 说明</th>}</>}
          <th scope="col">操作</th>
        </tr></thead><tbody>{entries.map(entry => {
          const state = entry.activated ? entry.telemetry : null;
          const status = entry.display_status === 'CONNECTED_INACTIVE' ? '已连接未激活'
            : state ? droneStatusLabel(state) : offlineLabels[entry.connection_status];
          const updated = entry.authenticated_at ?? entry.updated_at;
          return <tr key={entry.drone_id}>
            <td><input type="checkbox" aria-label={'选择 ' + entry.drone_id} checked={checked.includes(entry.drone_id)}
              onChange={event => setChecked(event.target.checked ? [...checked, entry.drone_id] : checked.filter(id => id !== entry.drone_id))} /></td>
            <th scope="row"><strong>{entry.drone_id}</strong><small>{entry.plugin_id}</small></th>
            <td><span className={'fleet-badge ' + (entry.activated ? 'fleet-live' : '')}>
              {tab === 'auth' ? authLabels[entry.auth_status] : status}</span></td>
            {tab === 'status' ? <>
              <td>{!entry.activated ? hidden : state ? <code>{[state.pose.x, state.pose.y, state.pose.z, state.pose.yaw].map(value => value?.toFixed(2) ?? '—').join(' / ')}</code> : '—'}</td>
              <td>{!entry.activated ? hidden : state ? state.battery_pct.toFixed(0) + '%' : '—'}</td>
              <td><div className="fleet-tags">{[...(entry.payloads ?? []), ...entry.capabilities].map((value, index) =>
                <span key={index}>{value}</span>)}</div></td>
            </> : <>
              <td><small>{Object.values(entry.config_summary).join(' · ') || '—'}</small></td>
              {tab === 'auth' && <td><small>{updated == null ? '—' : updated.toFixed(1) + ' s（平台时钟）'}</small>
                {entry.auth_note && <p>{entry.auth_note}</p>}</td>}
            </>}
            <td><div className="fleet-row-actions">
              {tab === 'connect' && <button className="danger" disabled={locked || isBusy(entry)}
                onClick={() => disconnect([entry.drone_id])}>断开</button>}
              {tab === 'auth' && authButtons([entry])}
              {tab === 'status' && <>{activeButtons([entry])}
                <button disabled={!entry.activated || !state} onClick={() => openControl(entry.drone_id)}>进入单机控制</button></>}
            </div></td>
          </tr>;
        })}</tbody></table>
      </div>}
    </section>
    {(message || error) && <p className={failed || error ? 'danger-text' : 'muted'} role={failed ? 'alert' : 'status'}>{message || error}</p>}
  </main>;
}
