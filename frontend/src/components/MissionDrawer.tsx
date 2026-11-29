import { useEffect, useRef, useState } from 'react';
import type { Dispatch, SetStateAction } from 'react';
import type { DrawTool } from '../map/types';
import { exportPreset, parsePreset } from '../state/usePresets';
import type { Preset, TaskSetup, usePresets } from '../state/usePresets';
import type { Config, Drone, Frame, Issue, Plugin, Selection, SpatialTaskItem, Validation } from '../types';
import { droneStatusLabel, online } from '../utils/labels';
import { PluginPicker, ValidationView } from './Dialogs';
import DroneCapabilities from './DroneCapabilities';
import Icon from './Icon';
import SchemaForm, { schemaFieldTitles } from './SchemaForm';
import type { GeometryField, PickMapPoint } from './SchemaForm';

export type DrawerSection = 'task' | 'fleet' | 'planner' | 'monitor' | 'result';
export type DrawerLocation = { section: DrawerSection; fieldId?: string; focusIssue?: boolean };
const steps = [['task', '① 任务与几何'], ['fleet', '② 机群、规划与监控'], ['result', '③ 预检与发射']] as const;

function PresetsPanel({ presets, setup, load, disabled }: {
  presets: ReturnType<typeof usePresets>; setup: TaskSetup; load: (setup: TaskSetup) => void; disabled: boolean;
}) {
  const [name, setName] = useState('');
  const [chosen, setChosen] = useState('');
  const [status, setStatus] = useState<{ text: string; error?: boolean }>();
  const fileInput = useRef<HTMLInputElement>(null);
  const selected = presets.presets.find(preset => preset.name === chosen);

  function action(work: () => void, success: string) {
    try { work(); setStatus({ text: success }); }
    catch (reason) { setStatus({ text: reason instanceof Error ? reason.message : '预设操作失败。', error: true }); }
  }
  function apply(preset: Preset) {
    load(preset.setup); setName(preset.name);
    setStatus({ text: '已载入 ' + preset.name });
  }
  return <section className="setup-section presets-panel">
    <h3>任务预设</h3>
    <fieldset className="setup-fields" disabled={disabled}>
      <label className="field">预设名称<input value={name} onChange={event => setName(event.target.value)} /></label>
      <div className="field-row">
        <button onClick={() => action(() => { presets.save({ name, setup }); setChosen(name.trim()); }, '已保存预设')}>保存当前预设</button>
        <button onClick={() => exportPreset({ name: name.trim() || 'UMP 任务配置', setup })}>导出当前配置</button>
        <button onClick={() => fileInput.current?.click()}>导入任务配置</button>
      </div>
      <input type="file" hidden accept=".json,application/json" ref={fileInput} aria-label="选择任务配置文件" onChange={async event => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (!file) return;
        try { apply(parsePreset(await file.text(), file.name)); }
        catch (reason) { setStatus({ text: reason instanceof Error ? reason.message : '无法导入任务配置。', error: true }); }
      }} />
      <label className="field">已保存预设<select value={chosen} onChange={event => setChosen(event.target.value)}>
        <option value="">选择预设</option>{presets.presets.map(preset => <option key={preset.name}>{preset.name}</option>)}
      </select></label>
      <div className="field-row">
        <button disabled={!selected} onClick={() => selected && apply(selected)}>载入预设</button>
        <button disabled={!selected} className="danger-text" onClick={() => action(() => { presets.remove(chosen); setChosen(''); }, '已删除预设')}>删除预设</button>
      </div>
    </fieldset>
    {status && <p className={status.error ? 'danger-text' : 'muted'} role={status.error ? 'alert' : 'status'}>{status.text}</p>}
  </section>;
}

type Props = {
  open: boolean; close: () => void; location: DrawerLocation; navigate: (location: DrawerLocation) => void;
  task?: Plugin; taskId: string; tasks: Plugin[]; mode: Frame['mode']; taskCompatible: boolean;
  taskValue: Config; setTask: (value: Config) => void; pickTask: (id: string) => void;
  refreshPlugins: () => void; loadingPlugins: boolean;
  planner?: Plugin; planners: Plugin[]; plannerValue: Config; setPlanner: (value: Config) => void; pickPlanner: (id: string) => void;
  monitors: Selection[]; monitorOptions: Plugin[]; setMonitors: Dispatch<SetStateAction<Selection[]>>;
  drones: Drone[]; selectedDrones: string[]; toggleDrone: (id: string) => void; refresh: () => void;
  items: SpatialTaskItem[]; clearItems: () => void; focusItem: (id: string) => void; hasSchemaGeometry: boolean;
  drawInto: (tool: DrawTool, field?: string) => void; schemaFields: GeometryField[];
  pickMonitorPoint: PickMapPoint;
  validation: Validation | null; onIssue: (issue: Issue) => void; validate: () => void; launch: () => void;
  blocked: boolean; busy: boolean; running: boolean; filtering: boolean; setup: TaskSetup; presets: ReturnType<typeof usePresets>;
  loadSetup: (setup: TaskSetup) => void;
};

export default function MissionDrawer(p: Props) {
  const { section, fieldId, focusIssue } = p.location;
  const fleetStep = section === 'fleet' || section === 'planner' || section === 'monitor';
  const current = fleetStep ? 'fleet' : section;
  const editable = !p.running && !p.busy;
  const modeLabel = p.mode === 'indoor' ? '室内 ENU' : '室外 WGS84';
  const fieldTitles = Object.assign({}, ...[p.task, p.planner, ...p.monitorOptions]
    .map(plugin => plugin && schemaFieldTitles(plugin.config_json_schema)));
  useEffect(() => {
    if (!p.open) return;
    const sectionNode = document.getElementById('setup-' + section);
    const node = (focusIssue && sectionNode?.querySelector<HTMLElement>('.issue-link')) ||
      (fieldId && document.getElementById(fieldId)) || sectionNode;
    node?.focus({ preventScroll: true });
    node?.scrollIntoView({ block: 'nearest' });
  }, [p.open, p.location]);

  return <aside className="mission-drawer" hidden={!p.open} id="mission-drawer" aria-label="任务编排">
    <header className="section-head"><h2><Icon name="config" />任务编排</h2>
      <button aria-label="关闭任务编排" onClick={p.close}>×</button></header>
    <nav className="mission-steps" aria-label="编排步骤">{steps.map(([id, name]) =>
      <button key={id} aria-current={current === id ? 'step' : undefined}
        className={current === id ? 'selected' : ''} onClick={() => p.navigate({ section: id })}>{name}</button>)}</nav>
    <div className="mission-scroll">
      <section className="setup-section" id="setup-task" tabIndex={-1} hidden={current !== 'task'}>
          <h3>任务类型与几何</h3>
          <div className="task-plugin-picker">
            <div className="section-head"><b>已加载 {p.tasks.length} 个任务插件</b>
              <button type="button" disabled={p.loadingPlugins || p.running} onClick={p.refreshPlugins}>
                {p.loadingPlugins ? '正在刷新…' : '刷新插件列表'}</button></div>
            <label className="field">任务插件<select id="task-plugin-select" value={p.taskId} disabled={p.running}
              onChange={event => p.pickTask(event.target.value)}>
              <option value="" disabled>选择任务插件</option>
              {p.taskId && !p.task && <option value={p.taskId} disabled>{p.taskId}（未加载）</option>}
              {p.tasks.map(plugin => {
                const supported = !plugin.supported_modes.length || plugin.supported_modes.includes(p.mode);
                return <option key={plugin.id} value={plugin.id} disabled={!supported}>
                  {plugin.name || plugin.id}{supported ? '' : '（不支持' + modeLabel + '）'}</option>;
              })}
            </select></label>
            {p.task && !p.taskCompatible && <p className="danger-text">当前任务插件不支持{modeLabel}，请选择其他插件或切换场地。</p>}
            <small>规划器 {p.planner?.name || p.planner?.id || (p.filtering ? '查询中' : '待选择')}</small>
          </div>
          <fieldset className="setup-fields" disabled={!editable}>
          <div className="field-row">
            {p.schemaFields.map(field => <button key={field.name} onClick={() => p.drawInto(field.shape === 'polygon' ? 'area' : 'point', field.name)}>
              <Icon name="draw" />标绘{field.label}</button>)}
            <button onClick={() => p.drawInto('area')}><Icon name="plus" />标绘外部任务项</button>
          </div>
          {!!p.items.length && <section className="external-items">
            <div className="section-head"><b>外部任务项 · {p.items.length}</b><button onClick={p.clearItems}>清空外部任务项</button></div>
            {p.hasSchemaGeometry && <p className="muted">默认编译会用外部任务项替代表单生成的几何。清空外部项后可使用表单几何，最终结果以预检为准。</p>}
            <ul>{p.items.map(item => <li key={item.item_id}><button onClick={() => p.focusItem(item.item_id)}>{item.item_id}</button></li>)}</ul>
          </section>}
          {p.taskCompatible && p.task && <SchemaForm key={p.task.id} plugin={p.task} value={p.taskValue} onChange={p.setTask} idPrefix="task-config" />}
          </fieldset>
      </section>
      <fieldset className="setup-fields" disabled={!editable} hidden={!fleetStep}>
        <section className="setup-section" id="setup-fleet" tabIndex={-1}>
          <div className="section-head"><h3>参与机群</h3><button onClick={p.refresh}>刷新遥测</button></div>
          {!p.drones.length && <p className="muted">请先在「服务与连接」接入无人机。</p>}
          <div className="fleet-rows">{p.drones.map(drone => <label key={drone.drone_id} className="fleet-row">
            <input type="checkbox" id={'fleet-' + drone.drone_id} disabled={!online(drone) && !p.selectedDrones.includes(drone.drone_id)}
              checked={p.selectedDrones.includes(drone.drone_id)} onChange={() => p.toggleDrone(drone.drone_id)} />
            <b>{drone.drone_id}</b><span>{droneStatusLabel(drone)} · {drone.battery_pct.toFixed(1)}%</span>
            <DroneCapabilities drone={drone} />
          </label>)}
          {p.selectedDrones.filter(id => !p.drones.some(drone => drone.drone_id === id)).map(id =>
            <label key={id} className="fleet-row"><input type="checkbox" checked id={'fleet-' + id} onChange={() => p.toggleDrone(id)} />
              <b>{id}</b><span>未接入</span></label>)}</div>
        </section>
        <section className="setup-section" id="setup-planner" tabIndex={-1}>
          <h3>兼容规划器</h3>
          <PluginPicker options={p.planners} selected={p.planner?.id ?? ''} onSelect={p.pickPlanner}
            empty={p.filtering ? '查询兼容规划器…' : '当前任务没有兼容规划器。'} />
          {p.planner && <SchemaForm plugin={p.planner} value={p.plannerValue} onChange={p.setPlanner} idPrefix="planner-config" />}
        </section>
        <section className="setup-section" id="setup-monitor" tabIndex={-1}>
          <h3>监控插件</h3>
          {p.monitorOptions.map(plugin => {
            const current = p.monitors.find(entry => entry.plugin_id === plugin.id);
            return <div className="monitor-config" key={plugin.id}>
              <label><input id={'monitor-switch-' + plugin.id} type="checkbox" checked={!!current} onChange={() => p.setMonitors(current
                ? p.monitors.filter(entry => entry.plugin_id !== plugin.id)
                : [...p.monitors, { plugin_id: plugin.id, config: {} }])} />{plugin.name || plugin.id}</label>
              {current && <SchemaForm plugin={plugin} value={current.config} idPrefix={'monitor-' + plugin.id}
                pickMapPoint={p.pickMonitorPoint}
                onChange={config => p.setMonitors(previous => previous.map(entry => entry.plugin_id === plugin.id ? { ...entry, config } : entry))} />}
            </div>;
          })}
          {!p.monitorOptions.length && <p className="muted">当前场地没有可选的监控插件。</p>}
        </section>
      </fieldset>
      <div hidden={current !== 'result'}>
        <section className="setup-section" id="setup-result" tabIndex={-1}>
          <h3>当前配置预检</h3>
          {p.validation ? <ValidationView result={p.validation} fieldTitles={fieldTitles} onIssue={p.onIssue} /> :
            <p className="muted">当前配置待预检。</p>}
        </section>
        <PresetsPanel presets={p.presets} setup={p.setup} load={p.loadSetup} disabled={!editable} />
      </div>
    </div>
    <footer>
      <button disabled={!editable || p.filtering} onClick={p.validate}>任务预检</button>
      <button className="primary" disabled={!editable || p.filtering || p.blocked || !p.validation?.ok} onClick={p.launch}>
        <Icon name="play" />发射确认</button>
    </footer>
  </aside>;
}
