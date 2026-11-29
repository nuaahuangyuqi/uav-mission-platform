import { useLayoutEffect, useRef, useState } from 'react';
import { errorText } from '../api/client';
import type { Config, PointENU } from '../types';
import TaskItemFields, { applyTaskFields, taskFields } from './TaskItemFields';
import type { TaskChoices } from './TaskItemFields';

export type MapMenu = { point: PointENU; x: number; y: number };
export default function DispatchCard({ menu, safeTop, altitude, choices, close, submit }: {
  menu: MapMenu; safeTop: number; altitude: number; choices: TaskChoices; close: () => void;
  submit: (kind: 'TARGET_DETECTED' | 'NEW_TASK_ITEM', payload: Config) => Promise<void>;
}) {
  const card = useRef<HTMLFormElement>(null);
  const [mode, setMode] = useState<'target' | 'task'>('target');
  const [label, setLabel] = useState('');
  const [targetAltitude, setTargetAltitude] = useState('0');
  const [priority, setPriority] = useState(1);
  const [fields, setFields] = useState(() => taskFields(altitude));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useLayoutEffect(() => {
    const node = card.current!;
    function position() {
      node.style.left = Math.max(8, Math.min(menu.x, window.innerWidth - node.offsetWidth - 8)) + 'px';
      node.style.top = Math.max(safeTop, Math.min(menu.y, window.innerHeight - node.offsetHeight - 8)) + 'px';
    }
    const observer = new ResizeObserver(position);
    observer.observe(node);
    window.addEventListener('resize', position);
    position();
    return () => { observer.disconnect(); window.removeEventListener('resize', position); };
  }, [menu, safeTop, mode]);

  async function send() {
    setBusy(true);
    setError('');
    try {
      if (mode === 'target') {
        await submit('TARGET_DETECTED', { point: { ...menu.point, z: Number(targetAltitude) }, label: label.trim() || '人工标记目标' });
      } else {
        const item = applyTaskFields({ item_id: 'dispatch_' + crypto.randomUUID(), kind: 'point', geometry: [menu.point], priority }, fields);
        await submit('NEW_TASK_ITEM', { item });
      }
    } catch (reason) { setError(errorText(reason)); }
    finally { setBusy(false); }
  }

  return <form className="map-menu" aria-label="动态调度" ref={card} onSubmit={event => { event.preventDefault(); void send(); }}>
    <div className="section-head"><code>ENU {menu.point.x.toFixed(1)}, {menu.point.y.toFixed(1)} m</code>
      <button type="button" aria-label="关闭地图菜单" onClick={close}>×</button></div>
    <nav className="tabs" aria-label="调度模式">{([['target', '注入目标'], ['task', '动态插单']] as const).map(([id, name]) =>
      <button key={id} type="button" disabled={busy} aria-pressed={mode === id} className={mode === id ? 'selected' : ''}
        onClick={() => { setMode(id); setError(''); }}>{name}</button>)}</nav>
    <fieldset disabled={busy}>
      {mode === 'target' ? <>
        <label className="field">标签<input value={label} placeholder="人工标记目标" onChange={event => setLabel(event.target.value)} /></label>
        <label className="field">高度 (m)<input type="number" required step="any" value={targetAltitude}
          onChange={event => setTargetAltitude(event.target.value)} /></label>
      </> : <>
        <label className="field">调度优先级<select value={priority} onChange={event => setPriority(Number(event.target.value))}>
          <option value={1}>普通排队（1）</option><option value={10}>紧急抢占（10）</option>
        </select></label>
        <TaskItemFields value={fields} change={setFields} choices={choices} />
      </>}
      {error && <p className="danger-text" role="alert">{error}</p>}
      <button className="primary" type="submit">{mode === 'target' ? '提交目标' : '提交插单'}</button>
    </fieldset>
  </form>;
}
