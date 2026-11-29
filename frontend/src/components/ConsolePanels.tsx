import type { ReactNode } from 'react';
import type { Run } from '../api/useRun';
import type { DrawTool, EntitySelection, Layers } from '../map/types';
import { layerNames } from '../map/types';
import type { Drone, Frame, Obstacle, PointENU, SpatialTaskItem, Target, Validation } from '../types';
import { enuToLla } from '../utils/geo';
import { droneStatusLabel, skillLabel, statusLabel } from '../utils/labels';
import { ValidationView } from './Dialogs';
import Icon from './Icon';

export type SceneTab = 'entities' | 'layers' | 'draw';
export type MonitorTab = 'fleet' | 'events' | 'details';
export const toolNames: Record<DrawTool, string> = {
  select: '点选 / 平移', area: '绘制区域', corridor: '绘制走廊', point: '落点',
  fence: '绘制电子围栏', nfz: '绘制禁飞区',
};
const itemNames: Record<SpatialTaskItem['kind'], string> = {
  area: '区域', corridor: '走廊', point: '任务点', depot: '站点', dynamic_target: '动态目标',
};
export const online = (drone: Drone) => drone.status !== 'OFFLINE';
export function Badge({ state, label = statusLabel(state) }: { state: string; label?: string }) {
  return <span className={'badge state-' + state.toLowerCase()}>{label}</span>;
}
const displayPose = (pose: PointENU) => [pose.x, pose.y, pose.z].map(number => number.toFixed(2)).join(' / ');
function Tabs<T extends string>({ current, set, options }: { current: T; set: (value: T) => void; options: [T, string][] }) {
  return <nav className="tabs">{options.map(([key, name]) =>
    <button key={key} aria-pressed={current === key} className={current === key ? 'selected' : ''} onClick={() => set(key)}>{name}</button>)}</nav>;
}
type SceneProps = {
  tab: SceneTab; setTab: (tab: SceneTab) => void; drones: Drone[]; targets: Target[]; items: SpatialTaskItem[];
  obstacles: Obstacle[]; layers: Layers; changeLayer: (key: keyof Layers) => void; tool: DrawTool;
  drawInto: (tool: DrawTool) => void; selection: EntitySelection; select: (selection: EntitySelection, focus?: boolean) => void;
  updateItem: (id: string, change: Partial<SpatialTaskItem>) => void; removeItem: (id: string) => void; running: boolean;
};
export function ScenePanel(p: SceneProps) {
  return <>
    <Tabs current={p.tab} set={p.setTab} options={ [['entities', '机队与实体'], ['layers', '图层'], ['draw', '标绘']] } />
    {p.tab === 'entities' && <div className="panel-body">
      <div className="section-head"><h4>在线机群</h4><span className="count">{p.drones.filter(online).length} / {p.drones.length} 在线</span></div>
      {!p.drones.length && <p className="panel-empty">暂无无人机，请通过「服务与连接」接入。</p>}
      {p.drones.map(drone => <button key={drone.drone_id} className={'entity-row ' + (p.selection.id === drone.drone_id ? 'selected' : '')}
        onClick={() => p.select({ kind: 'drone', id: drone.drone_id }, true)}>
        <span className="tile-icon"><Icon name="drone" /></span>
        <span><strong>{drone.drone_id}</strong><small>ENU {displayPose(drone.pose)} m</small></span>
        <span className="entity-status"><b>{drone.battery_pct.toFixed(0)}%</b><small>{droneStatusLabel(drone)}</small></span>
      </button>)}
      <div className="section-head sub"><h4>发现目标</h4><span className="count">{p.targets.length}</span></div>
      {p.targets.length === 0 && <p className="panel-empty">暂无目标上报</p>}
      {p.targets.map(target => <button className="entity-row" key={target.target_id}
        onClick={() => p.select({ kind: 'target', id: target.target_id }, true)}>
        <span className="tile-icon target"><Icon name="target" /></span><span><strong>{target.label}</strong>
          <small>{target.confirmed ? '已确认' : '待确认'}</small></span>
      </button>)}
      <div className="section-head sub"><h4>任务几何与障碍</h4><span className="count">{p.items.length + p.obstacles.length}</span></div>
      {!p.items.length && !p.obstacles.length && <p className="panel-empty">从地图导入障碍，或使用标绘添加作业区。</p>}
      {p.items.map(item => <button className="list-row plain" key={item.item_id}
        onClick={() => p.select({ kind: 'item', id: item.item_id }, true)}>{item.item_id}<span>{itemNames[item.kind]}</span></button>)}
      {p.obstacles.map(item => <button className="list-row plain" key={item.obstacle_id}
        onClick={() => p.select({ kind: 'obstacle', id: item.obstacle_id }, true)}>{item.name || item.obstacle_id}<span>障碍物</span></button>)}
    </div>}
    {p.tab === 'layers' && <div className="panel-body layer-rows">{Object.entries(layerNames).map(([key, name]) =>
      <label key={key}><span><Icon name="layers" />{name}</span><input type="checkbox"
        checked={p.layers[key as keyof Layers]} onChange={() => p.changeLayer(key as keyof Layers)} /></label>)}</div>}
    {p.tab === 'draw' && <div className="panel-body">
      <div className="tool-grid">{(Object.entries(toolNames) as [DrawTool, string][]).map(([key, label]) => <button key={key}
        className={p.tool === key ? 'selected' : ''} disabled={p.running && key !== 'select'} onClick={() => p.drawInto(key)}>{label}</button>)}</div>
      <p className="muted">单击采点。线和面双击完成，也可用地图上的完成按钮。</p>
      {p.items.map(item => <div className="item-edit" key={item.item_id}>
        <b>{item.item_id} <small>{itemNames[item.kind]}</small></b>
        <label>优先级<input type="number" min={1} max={10} value={item.priority ?? 1} disabled={p.running}
          onChange={event => { const n = event.target.valueAsNumber; if (n >= 1 && n <= 10) p.updateItem(item.item_id, { priority: n }); }} /></label>
        <label>高度 (m)<input type="number" step=".5" value={item.geometry[0]?.z ?? 0} disabled={p.running}
          onChange={event => { const z = event.target.valueAsNumber; if (Number.isFinite(z)) p.updateItem(item.item_id,
            { geometry: item.geometry.map(point => ({ ...point, z })) }); }} /></label>
        <button className="danger-text" disabled={p.running} onClick={() => p.removeItem(item.item_id)}>删除</button>
      </div>)}
    </div>}
  </>;
}

export type Detail = { title: string; point?: PointENU; fields: [string, ReactNode][] };
export function MonitorPanel({ tab, setTab, run, drones, frame, detail, focus, validation, stop, canReturn, error }: {
  tab: MonitorTab; setTab: (tab: MonitorTab) => void; run: Run; drones: Drone[]; frame: Frame; detail?: Detail;
  focus: (point: PointENU) => void; validation: Validation | null; stop: (mode: 'HOVER' | 'RTL') => void;
  canReturn: boolean; error: string;
}) {
  return <>
    <div className="run-overview">
      <div className="section-head"><Badge state={run.log.state} /><small className="link-state">{run.link}</small></div>
      <div className="run-id"><code title={run.id ?? undefined}>{run.id ?? '尚未运行'}</code><span>PlanGraph {run.plan ? 'v' + run.plan.version : '—'}</span></div>
      {run.log.failure_reason && <p className="danger-text">{run.log.failure_reason}</p>}
      <div className="field-row">
        <button className="danger" disabled={!run.running} onClick={() => stop('HOVER')}>悬停</button>
        <button className="danger" disabled={!canReturn} onClick={() => stop('RTL')}>返航</button>
      </div>
    </div>
    <Tabs current={tab} set={setTab} options={ [['fleet', '任务与无人机'], ['events', '事件记录'], ['details', '选中对象详情']] } />
    <div className="panel-body">
      {tab === 'fleet' && <>
        {!drones.length && <p className="panel-empty">机群接入后将在这里显示实时状态。</p>}
        {drones.map(drone => {
          const nodes = Object.values(run.plan?.nodes ?? {});
          const node = nodes.find(node => node.node_id === drone.active_node_id) ??
            nodes.find(node => node.drone_id === drone.drone_id && node.status === 'RUNNING');
          const [lat, lon] = frame.geo_origin ? enuToLla(frame.geo_origin, drone.pose) : [];
          return <article className="telemetry" key={drone.drone_id}>
            <div className="section-head"><b>{drone.drone_id}</b><Badge state={drone.status} label={droneStatusLabel(drone)} /></div>
            <div className="metric"><span>电量</span><progress max={100} value={drone.battery_pct} /><code>{drone.battery_pct.toFixed(0)}%</code></div>
            <code>ENU {displayPose(drone.pose)} m</code>
            {lat !== undefined && lon !== undefined && <code>经 {lon.toFixed(6)}° · 纬 {lat.toFixed(6)}°</code>}
            <div className="chips">{drone.payloads.map(payload => <span className="pill" key={payload}>{payload}</span>)}</div>
            {node && <div><small title={node.node_id}>{skillLabel(node.skill_name ?? 'SYNC_BARRIER')} · {statusLabel(node.status)}</small>
              <div className="metric"><progress max={1} value={node.progress} /><code>{Math.round(node.progress * 100)}%</code></div></div>}
          </article>;
        })}
        {Object.entries(run.world?.area_coverage_ratio ?? {}).map(([area, ratio]) => <div className="telemetry" key={area}>
          <strong>{area}</strong><div className="metric"><span>覆盖</span><progress max={1} value={ratio} /><code>{(ratio * 100).toFixed(1)}%</code></div>
        </div>)}
        {Object.entries(run.world?.partial_progress ?? {}).map(([id, progress]) => <div className="list-row" key={id}>
          <span>{id}</span><span>{progress.completed_steps} / {progress.total_steps} 微步</span></div>)}
      </>}
      {tab === 'events' && <>
        {error && <p className="danger-text">{error}</p>}
        {(run.log.validation ?? validation) && <ValidationView result={(run.log.validation ?? validation)!} />}
        {!run.events.length && <p className="panel-empty">暂无运行事件</p>}
        <ol className="events">{[...run.events].reverse().map(event => <li key={event.event_id} className={event.severity.toLowerCase()}>
          <div><strong>{statusLabel(event.event_type)}</strong><code>{event.timestamp.toFixed(2)} s</code></div>
          <small>{event.source} · {event.severity}</small>
          {!!Object.keys(event.payload).length && <details><summary>事件数据</summary><pre>{JSON.stringify(event.payload, null, 2)}</pre></details>}
        </li>)}</ol>
      </>}
      {tab === 'details' && (detail ? <>
        <div className="section-head"><h4>{detail.title}</h4>{detail.point && <button onClick={() => focus(detail.point!)}>聚焦地图</button>}</div>
        <dl className="detail">{detail.fields.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
      </> : <p className="panel-empty">在地图上或场景列表中选择对象。</p>)}
    </div>
  </>;
}

export function TimelinePanel({ run }: { run: Run }) {
  const groups = new Map<string, NonNullable<Run['plan']>['nodes'][string][]>();
  for (const node of Object.values(run.plan?.nodes ?? {})) {
    const id = node.drone_id ?? '同步屏障';
    const nodes = groups.get(id) ?? [];
    nodes.push(node);
    groups.set(id, nodes);
  }
  return <div className="gantt">
    <div className="logical-clock"><span>仿真时钟</span><code>{run.world?.timestamp.toFixed(2) ?? '—'} s</code>
      <span>任务耗时</span><code>{run.world?.elapsed_sec.toFixed(2) ?? '—'} s</code></div>
    {!groups.size && <p className="panel-empty">启动后按无人机显示执行节点。</p>}
    {[...groups].map(([id, nodes]) => <div className="gantt-row" key={id}><b>{id}</b><div>{nodes.map(node =>
      <span className={'gantt-node state-' + node.status.toLowerCase()} key={node.node_id}
        title={node.node_id + ' · ' + statusLabel(node.status)} style={{ '--progress': (node.progress * 100) + '%' } as React.CSSProperties}>
        {skillLabel(node.skill_name ?? 'SYNC_BARRIER')} <small>{statusLabel(node.status)}</small></span>)}</div></div>)}
  </div>;
}

export function entityDetail(selection: EntitySelection, drones: Drone[], targets: Target[], items: SpatialTaskItem[], obstacles: Obstacle[]): Detail | undefined {
  const id = selection.id;
  if (selection.kind === 'drone') {
    const drone = drones.find(entry => entry.drone_id === id);
    if (drone) return { title: drone.drone_id, point: drone.pose, fields: [
      ['状态', <Badge state={drone.status} label={droneStatusLabel(drone)} />], ['电量', drone.battery_pct.toFixed(1) + '%'],
      ['ENU 位置', displayPose(drone.pose) + ' m'], ['航向', (((drone.pose.yaw ?? 0) * 180) / Math.PI).toFixed(1) + '°'],
      ['载荷', drone.payloads.join(' / ') || '无'], ['活动节点', drone.active_node_id ?? '—'], ['指令', drone.active_cmd_id ?? '—'],
    ] };
  }
  if (selection.kind === 'target') {
    const target = targets.find(entry => entry.target_id === id);
    if (target) return { title: target.label, point: target.pose, fields: [['标识', target.target_id],
      ['位置', displayPose(target.pose) + ' m'], ['状态', target.confirmed ? '已确认' : '待确认'],
      ['置信度', (target.confidence * 100).toFixed(0) + '%'], ['发现者', target.discovered_by]] };
  }
  if (selection.kind === 'item') {
    const item = items.find(entry => entry.item_id === id);
    if (item) return { title: item.item_id, point: item.geometry[0], fields: [['类型', itemNames[item.kind]],
      ['顶点', item.geometry.length], ['高度', (item.geometry[0]?.z ?? 0) + ' m'], ['优先级', item.priority ?? 1],
      ['所需载荷', item.required_payloads?.join(' / ') || '—']] };
  }
  if (selection.kind === 'obstacle') {
    const obstacle = obstacles.find(entry => entry.obstacle_id === id);
    if (obstacle) return { title: obstacle.name || obstacle.obstacle_id,
      point: obstacle.polygon[0] && { x: obstacle.polygon[0][0], y: obstacle.polygon[0][1], z: 0 },
      fields: [['标识', obstacle.obstacle_id], ['顶点', obstacle.polygon.length], ['高度', obstacle.height ?? '—']] };
  }
}
