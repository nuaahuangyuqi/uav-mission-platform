import type { ControlFrame } from '../types';

export type Stick = { x: number; y: number };
export type StickSide = 'left' | 'right';
export type Mode = 1 | 2;
export type Gear = 1 | 2 | 3;
export type Direction = 'up' | 'left' | 'right' | 'down';
export type RcSpeeds = { horizontalSpeed: number; verticalSpeed: number; yawRate: number };

export const center: Stick = { x: 0, y: 0 };
export const zero: ControlFrame = { forward_mps: 0, right_mps: 0, up_mps: 0, yaw_rate_rps: 0 };
export const speedPresets: Record<Gear, RcSpeeds> = {
  1: { horizontalSpeed: 1.2, verticalSpeed: 0.6, yawRate: 0.7 },
  2: { horizontalSpeed: 2.5, verticalSpeed: 1.1, yawRate: 1.4 },
  3: { horizontalSpeed: 3.5, verticalSpeed: 1.6, yawRate: 2.0 },
};
export const speedControls = [
  { key: 'horizontalSpeed', label: '水平速度', max: 3.5, unit: 'm/s' },
  { key: 'verticalSpeed', label: '垂直速度', max: 1.6, unit: 'm/s' },
  { key: 'yawRate', label: '偏航角速度', max: 2.0, unit: 'rad/s' },
] as const;
export const minRcSpeed = 0.2;
const speedStorageKey = 'ump.virtualRc.speeds';

export function loadRcSpeeds(): RcSpeeds {
  const settings = { ...speedPresets[1] };
  try {
    const saved = JSON.parse(localStorage.getItem(speedStorageKey) ?? '{}');
    for (const { key, max } of speedControls) {
      const value = saved?.[key];
      if (typeof value === 'number' && Number.isFinite(value)) {
        settings[key] = Math.round(Math.max(minRcSpeed, Math.min(max, value)) * 10) / 10;
      }
    }
  } catch {
    // 浏览器禁用存储或旧记录损坏时仍可使用默认预设。
  }
  return settings;
}

export function saveRcSpeeds(settings: RcSpeeds): void {
  try {
    localStorage.setItem(speedStorageKey, JSON.stringify(settings));
  } catch {
    // 存储不可用时，当前页面的速度调整仍然有效。
  }
}
export const stickKeys = {
  left: { up: 'KeyW', left: 'KeyA', right: 'KeyD', down: 'KeyS' },
  right: { up: 'KeyI', left: 'KeyJ', right: 'KeyL', down: 'KeyK' },
} as const;
const arrowAliases: Record<string, string> = {
  ArrowUp: 'KeyI', ArrowLeft: 'KeyJ', ArrowRight: 'KeyL', ArrowDown: 'KeyK',
};
const driveKeys = new Set<string>([...Object.values(stickKeys.left), ...Object.values(stickKeys.right)]);

export function isDriveKey(code: string): boolean {
  return driveKeys.has(code) || Object.hasOwn(arrowAliases, code);
}

export function limitVector(x: number, y: number): Stick {
  const norm = Math.max(1, Math.hypot(x, y));
  return { x: x / norm, y: y / norm };
}

export function mixRcInput(held: ReadonlySet<string>, pointers: Record<StickSide, Stick>, mode: Mode, speeds: RcSpeeds) {
  // 物理按键分别记录，别名映射后再合并，松开一个键不影响仍按住的替代键。
  const keys = new Set([...held].map(key => arrowAliases[key] ?? key));
  const axis = (plus: string, minus: string) => Number(keys.has(plus)) - Number(keys.has(minus));
  const clamp = (value: number) => Math.min(1, Math.max(-1, value));
  const { left: leftKeys, right: rightKeys } = stickKeys;
  const left = {
    x: clamp(axis(leftKeys.right, leftKeys.left) + pointers.left.x),
    y: clamp(axis(leftKeys.up, leftKeys.down) + pointers.left.y),
  };
  const right = {
    x: clamp(axis(rightKeys.right, rightKeys.left) + pointers.right.x),
    y: clamp(axis(rightKeys.up, rightKeys.down) + pointers.right.y),
  };
  const horizontal = limitVector(right.x, mode === 2 ? right.y : left.y);
  const vertical = mode === 2 ? left.y : right.y;
  const frame: ControlFrame = {
    forward_mps: horizontal.y * speeds.horizontalSpeed,
    right_mps: horizontal.x * speeds.horizontalSpeed,
    up_mps: vertical * speeds.verticalSpeed,
    yaw_rate_rps: left.x * speeds.yawRate,
  };
  return { frame, left, right, held: keys, moving: Object.values(frame).some(Boolean) };
}
