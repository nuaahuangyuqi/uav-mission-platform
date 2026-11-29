import { useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { Run } from '../api/useRun';
import type { DrawTool, EntitySelection, Layers } from '../map/types';
import { layerNames } from '../map/types';
import { frameAtOrAfter } from '../state/timelineHistory';
import type { ClockMode, Drone, Frame, Issue, Obstacle, PlanNode, PointENU, RecoveryAction, SpatialTaskItem, SystemEvent, Target, Validation } from '../types';
import { enuToLla } from '../utils/geo';
import { clockLabel, droneStatusLabel, online, skillLabel, statusLabel } from '../utils/labels';
import { ValidationView } from './Dialogs';
import Icon from './Icon';
import DroneCapabilities from './DroneCapabilities';
import TaskItemFields, { applyTaskFields, taskFields } from './TaskItemFields';
import type { TaskChoices } from './TaskItemFields';

export type SceneTab = 'entities' | 'layers' | 'draw';
export type MonitorTab = 'fleet' | 'events' | 'details';
export const toolNames: Record<DrawTool, string> = {
  select: '点选 / 平移', area: '绘制区域', corridor: '绘制走廊', point: '落点',
  fence: '绘制电子围栏', nfz: '绘制禁飞区',
};
const itemNames: Record<SpatialTaskItem['kind'], string> = {
  area: '区域', corridor: '走廊', point: '任务点', depot: '站点', dynamic_target: '动态目标',
};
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
  choices: TaskChoices; readOnly: boolean;
};
function ItemEditor({ item, existing, choices, running, update, remove }: {
  item: SpatialTaskItem; existing: SpatialTaskItem[]; choices: TaskChoices; running: boolean;
  update: (id: string, changes: Partial<SpatialTaskItem>) => void; remove: (id: string) => void;
}) {
  const [id, setId] = useState(item.item_id);
  const [priority, setPriority] = useState(String(item.priority ?? 1));
  const [fields, setFields] = useState(() => taskFields(item.geometry[0]?.z ?? 0, item));
  const [error, setError] = useState('');
  return <details className="item-edit">
    <summary><b>{item.item_id}</b> <small>{itemNames[item.kind]}</small></summary>
    <form onSubmit={event => {
      event.preventDefault();
      const nextId = id.trim();
      try {
        if (!nextId || existing.some(other => other !== item && other.item_id === nextId)) {
          throw new Error('任务项 ID 须非空且不重复。');
        }
        const next = applyTaskFields({ ...item, item_id: nextId, priority: Number(priority) }, fields);
        setId(nextId); setError(''); update(item.item_id, next);
      } catch (reason) { setError(reason instanceof Error ? reason.message : '无法保存任务项。'); }
    }}>
      <fieldset disabled={running}>
        <label className="field">任务项 ID<input required value={id} onChange={event => setId(event.target.value)} /></label>
        <label className="field">优先级（≥2 为高优抢占）<input type="number" min={1} max={10} step={1} required
          value={priority} onChange={event => setPriority(event.target.value)} /></label>
        <TaskItemFields value={fields} change={setFields} choices={choices} />
        {error && <p className="danger-text" role="alert">{error}</p>}
        <div className="field-row"><button type="submit">保存任务项</button>
          <button type="button" className="danger-text" onClick={() => remove(item.item_id)}>删除</button></div>
      </fieldset>
    </form>
  </details>;
}
export function ScenePanel(p: SceneProps) {
  const tab = p.readOnly && p.tab === 'draw' ? 'entities' : p.tab;
  const tabs: [SceneTab, string][] = [['entities', '机队与实体'], ['layers', '图层']];
  if (!p.readOnly) tabs.push(['draw', '标绘']);
  return <>
    <Tabs current={tab} set={p.setTab} options={tabs} />
    {tab === 'entities' && <div className="panel-body">
      <div className="section-head"><h4>{p.readOnly ? '记录机群' : '在线机群'}</h4>
        <span className="count">{p.readOnly ? p.drones.length + ' 架' : p.drones.filter(online).length + ' / ' + p.drones.length + ' 在线'}</span></div>
      {!p.drones.length && <p className="panel-empty">{p.readOnly ? '此帧未记录无人机。' : '暂无无人机，请通过「服务与连接」接入。'}</p>}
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
    {tab === 'layers' && <div className="panel-body layer-rows">{Object.entries(layerNames).map(([key, name]) =>
      <label key={key}><span><Icon name="layers" />{name}</span><input type="checkbox"
        checked={p.layers[key as keyof Layers]} onChange={() => p.changeLayer(key as keyof Layers)} /></label>)}</div>}
    {tab === 'draw' && <div className="panel-body">
      <div className="tool-grid">{(Object.entries(toolNames) as [DrawTool, string][]).map(([key, label]) => <button key={key}
        className={p.tool === key ? 'selected' : ''} disabled={p.running && key !== 'select'} onClick={() => p.drawInto(key)}>{label}</button>)}</div>
      <p className="muted">单击采点。线和面双击完成，也可用地图上的完成按钮。</p>
      {p.items.map(item => <ItemEditor key={item.item_id} item={item} existing={p.items} choices={p.choices} running={p.running}
        update={p.updateItem} remove={p.removeItem} />)}
    </div>}
  </>;
}

export type Detail = { title: string; point?: PointENU; fields: [string, ReactNode][] };
export function MonitorPanel({ tab, setTab, run, drones, frame, detail, focus, validation, onIssue, error,
  followId, follow, showCamera, recover, busy }: {
  tab: MonitorTab; setTab: (tab: MonitorTab) => void; run: Run; drones: Drone[]; frame: Frame; detail?: Detail;
  focus: (point: PointENU) => void; validation: Validation | null; onIssue: (issue: Issue) => void; error: string;
  followId: string | null; follow: (id: string) => void; showCamera: (id: string) => void;
  recover: (id: string, action: RecoveryAction) => void; busy: boolean;
}) {
  const ratios = run.world?.blackboard?.visual_coverage_ratio;
  const visualCoverage = typeof ratios === 'number' ? [['整体', ratios] as const] : Object.entries(ratios ?? {});
  const recoveryDisabled = busy || run.replayMode || run.playbackIndex !== null;
  return <>
    <div className="run-overview">
      <div className="section-head"><Badge state={run.log.state} /><small className="link-state">{run.link}</small></div>
      <div className="run-id"><code title={run.id ?? undefined}>{run.id ?? '尚未运行'}</code><span>PlanGraph {run.plan ? 'v' + run.plan.version : '—'}</span></div>
      {run.log.failure_reason && <p className="danger-text">{run.log.failure_reason}</p>}
    </div>
    <Tabs current={tab} set={setTab} options={ [['fleet', '任务与无人机'], ['events', '事件记录'], ['details', '选中对象详情']] } />
    <div className="panel-body">
      {tab === 'fleet' && <>
        {!drones.length && <p className="panel-empty">{run.replayMode ? '此帧未记录无人机。' : '机群接入后将在这里显示实时状态。'}</p>}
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
            <DroneCapabilities drone={drone} />
            {node && <div><small title={node.node_id}>{skillLabel(node.skill_name ?? 'SYNC_BARRIER')} · {statusLabel(node.status)}</small>
              <div className="metric"><progress max={1} value={node.progress} /><code>{Math.round(node.progress * 100)}%</code></div></div>}
            <div className="drone-actions">
              <button onClick={() => focus(drone.pose)}>聚焦</button>
              <button aria-pressed={followId === drone.drone_id} onClick={() => follow(drone.drone_id)}>
                {followId === drone.drone_id ? '取消跟随' : '跟随'}</button>
              <button disabled={run.replayMode || !online(drone)} onClick={() => showCamera(drone.drone_id)}>相机</button>
              {!run.running && drone.status === 'HOVERING' && !drone.manual_standby && !drone.active_cmd_id &&
                <button disabled={recoveryDisabled} onClick={() => recover(drone.drone_id, 'standby')}>恢复待命</button>}
              {!run.running && ['HOVERING', 'EXECUTING'].includes(drone.status) &&
                <button disabled={recoveryDisabled} onClick={() => recover(drone.drone_id, 'RTL')}>单机返航</button>}
            </div>
          </article>;
        })}
        {Object.entries(run.world?.area_coverage_ratio ?? {}).map(([area, ratio]) => <div className="telemetry" key={area}>
          <strong>{area}</strong><div className="metric"><span>覆盖</span><progress max={1} value={ratio} /><code>{(ratio * 100).toFixed(1)}%</code></div>
        </div>)}
        {visualCoverage.map(([area, ratio]) => <div className="telemetry" key={'visual:' + area}>
          <strong>{area}</strong><div className="metric"><span>视觉覆盖</span><progress max={1} value={ratio} />
            <code>{(ratio * 100).toFixed(1)}%</code></div>
        </div>)}
        {Object.entries(run.world?.partial_progress ?? {}).map(([id, progress]) => <div className="list-row" key={id}>
          <span>{id}</span><span>{progress.completed_steps} / {progress.total_steps} 微步</span></div>)}
      </>}
      {tab === 'events' && <>
        {error && <p className="danger-text">{error}</p>}
        {(run.log.validation ?? validation) && <ValidationView result={(run.log.validation ?? validation)!}
          onIssue={run.replayMode ? undefined : onIssue} />}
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

type ArchiveActions = {
  fileName?: string; loadDisabled: boolean;
  save: () => void; load: (file: File) => void; exit: () => void;
};

function TimelineScrubber({ run, archive }: { run: Run; archive: ArchiveActions }) {
  const { history, playbackIndex, playing, seek, togglePlayback, returnToLive, timelineEvents, replayMode } = run;
  const input = useRef<HTMLInputElement>(null);
  const loadDisabled = run.running || archive.loadDisabled;
  const maxIndex = Math.max(0, history.length - 1);
  const currentIndex = playbackIndex ?? maxIndex;
  const reviewing = playbackIndex !== null;
  const elapsed = history[currentIndex]?.elapsedSec ?? 0;
  const total = history.at(-1)?.elapsedSec ?? 0;
  const markers = useMemo(() => {
    const byFrame = new Map<number, SystemEvent[]>();
    for (const event of timelineEvents) {
      const index = frameAtOrAfter(history, event.timestamp);
      if (index === history.length) continue;
      const group = byFrame.get(index);
      if (group) group.push(event);
      else byFrame.set(index, [event]);
    }
    return [...byFrame];
  }, [history, timelineEvents]);
  return <div className="timeline-scrubber" role="group" aria-label="时间轴回看">
    <div className="timeline-toolbar">
      <span className={'badge timeline-mode ' + (replayMode ? 'replay-label' : reviewing ? 'replay' : 'live')}>
        {replayMode ? '离线回放' : reviewing ? '◷ 回看' : '● 实时'}</span>
      <div className="timeline-steps">
        <button type="button" onClick={() => seek(currentIndex - 1)} disabled={currentIndex === 0} title="上一帧" aria-label="上一帧">‹</button>
        <button type="button" onClick={togglePlayback} disabled={maxIndex === 0} title={playing ? '暂停' : '播放'}
          aria-label={playing ? '暂停' : '播放'}><Icon name={playing ? 'pause' : 'play'} size={14} /></button>
        <button type="button" onClick={() => seek(currentIndex + 1)} disabled={currentIndex === maxIndex}
          title="下一帧" aria-label="下一帧">›</button>
      </div>
      <code className="timeline-elapsed" aria-label="当前耗时 / 总耗时">{elapsed.toFixed(2)} s / {total.toFixed(2)} s</code>
      {reviewing && !replayMode && <button type="button" className="timeline-return" onClick={returnToLive}>回到实时</button>}
      <div className="timeline-archive-actions">
        <button type="button" onClick={archive.save} disabled={!history.length}>保存回看</button>
        <button type="button" onClick={() => input.current?.click()} disabled={loadDisabled}>加载回放</button>
        {replayMode && <button type="button" className="replay-exit" disabled={loadDisabled} onClick={archive.exit}>退出回放</button>}
      </div>
    </div>
    <input ref={input} type="file" accept=".json,application/json" aria-label="选择回放文件" hidden disabled={loadDisabled}
      onChange={event => {
        const file = event.currentTarget.files?.[0];
        event.currentTarget.value = '';
        if (file) archive.load(file);
      }} />
    <div className="timeline-slider">
      <div className="timeline-markers">
        {markers.map(([index, events]) => {
          const critical = events.some(event => event.severity === 'CRITICAL');
          const summary = events.map(event => {
            const reason = event.payload.reason;
            return [statusLabel(event.event_type), event.source, typeof reason === 'string' ? reason : ''].filter(Boolean).join(' · ');
          }).join('\n');
          const title = history[index].elapsedSec.toFixed(2) + ' s · ' + summary;
          return <button key={index} type="button" title={title} aria-label={title} onClick={() => seek(index)}
            className={'timeline-marker' + (critical ? ' critical' : '')}
            style={{ left: (maxIndex ? index / maxIndex * 100 : 0) + '%' }} />;
        })}
      </div>
      <input type="range" aria-label="回看位置" aria-valuetext={elapsed.toFixed(2) + ' 秒'} min={0} max={maxIndex}
        value={currentIndex} disabled={!history.length} onChange={event => seek(event.target.valueAsNumber)} />
    </div>
  </div>;
}

export function TimelinePanel({ run, clockMode, selectedNodeId, pickNode, archive }: {
  run: Run; clockMode?: ClockMode; selectedNodeId: string | null; pickNode: (node: PlanNode) => void; archive: ArchiveActions;
}) {
  const groups = new Map<string, NonNullable<Run['plan']>['nodes'][string][]>();
  for (const node of Object.values(run.plan?.nodes ?? {})) {
    const id = node.drone_id ?? '同步屏障';
    const nodes = groups.get(id) ?? [];
    nodes.push(node);
    groups.set(id, nodes);
  }
  return <div className="gantt">
    <TimelineScrubber run={run} archive={archive} />
    <div className="logical-clock"><span>{clockLabel(clockMode)}</span><code>{run.world?.timestamp.toFixed(2) ?? '—'} s</code>
      {run.replayMode && <span className="replay-file" title={archive.fileName ?? run.id ?? undefined}>{archive.fileName ?? run.id}</span>}
    </div>
    {!groups.size && <p className="panel-empty">{run.replayMode ? '此帧未记录执行节点。' : '启动后按无人机显示执行节点。'}</p>}
    {[...groups].map(([id, nodes]) => <div className="gantt-row" key={id}><b>{id}</b><div>{nodes.map(node =>
      <button className={'gantt-node state-' + node.status.toLowerCase()} key={node.node_id} type="button"
        aria-pressed={selectedNodeId === node.node_id} onClick={() => pickNode(node)}
        title={[node.node_id, statusLabel(node.status), ...node.depends_on].join(' · ')}
        style={{ '--progress': (node.progress * 100) + '%' } as React.CSSProperties}>
        {skillLabel(node.skill_name ?? 'SYNC_BARRIER')} <small>{statusLabel(node.status)}</small>
        <span className="gantt-dependency">{node.depends_on.length} 个前置</span>
        {node.node_type === 'SYNC_BARRIER' && <span className="gantt-dependency">同步屏障</span>}
        {node.loop_target_node_id && <span className="gantt-loop" title={'回到 ' + node.loop_target_node_id}>↻ 回环</span>}
        {node.repeat_in_loop === false && <span className="gantt-dependency">单次</span>}
      </button>)}</div></div>)}
  </div>;
}

export function entityDetail(selection: EntitySelection, drones: Drone[], targets: Target[], items: SpatialTaskItem[], obstacles: Obstacle[]): Detail | undefined {
  const id = selection.id;
  if (selection.kind === 'drone') {
    const drone = drones.find(entry => entry.drone_id === id);
    if (drone) return { title: drone.drone_id, point: drone.pose, fields: [
      ['状态', <Badge state={drone.status} label={droneStatusLabel(drone)} />], ['电量', drone.battery_pct.toFixed(1) + '%'],
      ['ENU 位置', displayPose(drone.pose) + ' m'], ['航向', (((drone.pose.yaw ?? 0) * 180) / Math.PI).toFixed(1) + '°'],
      ['适配器', drone.adapter_type ?? '—'], ['返航点', drone.home_pose ? displayPose(drone.home_pose) + ' m' : '—'],
      ['能力', <DroneCapabilities drone={drone} />], ['活动节点', drone.active_node_id ?? '—'], ['指令', drone.active_cmd_id ?? '—'],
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
