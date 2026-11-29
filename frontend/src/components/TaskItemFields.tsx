import { useId } from 'react';
import type { Config, Drone, SpatialTaskItem } from '../types';
import { nativeSkills, online, splitTags } from '../utils/labels';

type TaskFields = { altitude: string; payloads: string; nativeSkill: string; params: string };
export type TaskChoices = { payloads: string[]; skills: string[] };

export function taskChoices(drones: Drone[]): TaskChoices {
  const available = drones.filter(online);
  return {
    payloads: [...new Set(available.flatMap(drone => drone.payloads))].sort(),
    skills: [...new Set(available.flatMap(nativeSkills))].sort(),
  };
}

export function taskFields(altitude: number, item?: SpatialTaskItem): TaskFields {
  return { altitude: String(altitude), payloads: item?.required_payloads?.join(', ') ?? '',
    nativeSkill: typeof item?.metadata?.native_skill === 'string' ? item.metadata.native_skill : '',
    params: item?.metadata?.skill_params ? JSON.stringify(item.metadata.skill_params, null, 2) : '' };
}

export function applyTaskFields(item: SpatialTaskItem, fields: TaskFields): SpatialTaskItem {
  const z = Number(fields.altitude);
  if (!fields.altitude.trim() || !Number.isFinite(z)) throw new Error('请填写有效的高度。');
  const metadata = { ...item.metadata };
  const skill = fields.nativeSkill.trim();
  if (skill) metadata.native_skill = skill;
  else delete metadata.native_skill;
  if (fields.params.trim()) {
    let params: unknown;
    try { params = JSON.parse(fields.params); } catch { throw new Error('附加参数的 JSON 格式有误。'); }
    if (!params || typeof params !== 'object' || Array.isArray(params)) throw new Error('附加参数须填写为 JSON 对象。');
    metadata.skill_params = params as Config;
  } else delete metadata.skill_params;
  return { ...item, geometry: item.geometry.map(point => ({ ...point, z })), required_payloads: splitTags(fields.payloads), metadata };
}

export default function TaskItemFields({ value, change, choices }: {
  value: TaskFields; change: (value: TaskFields) => void; choices: TaskChoices;
}) {
  const list = useId();
  const tags = splitTags(value.payloads);
  return <>
    <label className="field">高度 (m)<input type="number" step="any" required value={value.altitude}
      onChange={event => change({ ...value, altitude: event.target.value })} /></label>
    <label className="field">所需载荷<input value={value.payloads} placeholder="可手填，多个用逗号分隔"
      onChange={event => change({ ...value, payloads: event.target.value })} /></label>
    {!!choices.payloads.length && <div className="chips">{choices.payloads.map(tag =>
      <button type="button" key={tag} aria-pressed={tags.includes(tag)} onClick={() => change({
        ...value, payloads: (tags.includes(tag) ? tags.filter(entry => entry !== tag) : [...tags, tag]).join(', '),
      })}>{tag}</button>)}</div>}
    <label className="field">原生动作<input list={list} value={value.nativeSkill} placeholder="选填，可手填"
      onChange={event => change({ ...value, nativeSkill: event.target.value })} /></label>
    <datalist id={list}>{choices.skills.map(skill => <option key={skill} value={skill} />)}</datalist>
    <label className="field">附加参数 (JSON)<textarea rows={2} value={value.params} placeholder="选填"
      onChange={event => change({ ...value, params: event.target.value })} /></label>
  </>;
}
