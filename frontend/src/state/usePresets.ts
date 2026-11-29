import { useState } from 'react';
import type { Config, MissionRequest } from '../types';

export type TaskSetup = Omit<MissionRequest, 'frame'>;
export type Preset = { name: string; setup: TaskSetup };
const setupKey = 'ump-mission-setup';
const presetsKey = 'ump-mission-presets';

export function savedMission(): Partial<MissionRequest> {
  try { return JSON.parse(localStorage.getItem(setupKey) ?? '{}') ?? {}; } catch { return {}; }
}
export function rememberMission(body: MissionRequest) {
  localStorage.setItem(setupKey, JSON.stringify(body));
}

const record = (value: unknown): value is Config => !!value && typeof value === 'object' && !Array.isArray(value);
const strings = (value: unknown): value is string[] => Array.isArray(value) && value.every(entry => typeof entry === 'string');

function readSetup(raw: unknown): TaskSetup {
  if (!record(raw) || typeof raw.task_plugin_id !== 'string' || typeof raw.planner_plugin_id !== 'string' ||
    !record(raw.task_config) || !record(raw.planner_config) || !strings(raw.drone_ids) ||
    !Array.isArray(raw.monitors) || !raw.monitors.every(entry => record(entry) && typeof entry.plugin_id === 'string' && record(entry.config)) ||
    !Array.isArray(raw.items) || !raw.items.every(item =>
      record(item) && typeof item.item_id === 'string' && !!item.item_id.trim() &&
      ['area', 'point', 'corridor', 'depot', 'dynamic_target'].includes(String(item.kind)) &&
      Array.isArray(item.geometry) && item.geometry.every(point => record(point) &&
        [point.x, point.y, point.z].every(Number.isFinite) && (point.yaw == null || Number.isFinite(point.yaw))) &&
      (item.required_payloads === undefined || strings(item.required_payloads)) &&
      (item.metadata === undefined || record(item.metadata)) &&
      (item.dependencies === undefined || strings(item.dependencies)) &&
      (item.priority === undefined || Number.isInteger(item.priority) && Number(item.priority) >= 1 && Number(item.priority) <= 10))) {
    throw new Error('任务配置 JSON 格式不正确，请选择导出的任务配置文件。');
  }
  const { task_plugin_id, task_config, planner_plugin_id, planner_config, drone_ids, monitors, items } = raw;
  return { task_plugin_id, task_config, planner_plugin_id, planner_config, drone_ids, monitors, items };
}

export function parsePreset(text: string, fileName: string): Preset {
  let data: unknown;
  try { data = JSON.parse(text); } catch { throw new Error('文件内容不是有效的 JSON。'); }
  const name = (record(data) && typeof data.name === 'string' && data.name.trim()) || fileName.replace(/\.json$/i, '');
  return { name, setup: readSetup(record(data) && 'setup' in data ? data.setup : data) };
}

export function exportPreset(preset: Preset) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(preset, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = (preset.name.trim() || 'UMP 任务配置').replace(/[\\/:*?"<>|]/g, '-') + '.json';
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function usePresets() {
  const [presets, setPresets] = useState<Preset[]>(() => {
    try {
      const entries = JSON.parse(localStorage.getItem(presetsKey) ?? '[]');
      return Array.isArray(entries) ? entries.map(entry => ({ name: String(entry.name), setup: readSetup(entry.setup) })) : [];
    } catch { return []; }
  });

  function persist(next: Preset[]) {
    try { localStorage.setItem(presetsKey, JSON.stringify(next)); }
    catch { throw new Error('浏览器无法保存任务预设。'); }
    setPresets(next);
  }
  return {
    presets,
    save(preset: Preset) {
      const name = preset.name.trim();
      if (!name) throw new Error('请填写预设名称。');
      if (presets.some(entry => entry.name === name)) throw new Error('已有同名预设，请使用其他名称。');
      persist([...presets, { ...preset, name }]);
    },
    remove: (name: string) => persist(presets.filter(entry => entry.name !== name)),
  };
}
