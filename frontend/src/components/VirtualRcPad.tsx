import { useEffect, useRef, useState } from 'react';
import type { PointerEvent } from 'react';
import { api, errorText } from '../api/client';
import {
  center, isDriveKey, limitVector, loadRcSpeeds, minRcSpeed, mixRcInput, saveRcSpeeds,
  speedControls, speedPresets, stickKeys, zero,
} from '../state/virtualRc';
import type { Direction, Gear, Mode, RcSpeeds, Stick, StickSide } from '../state/virtualRc';
import type { ControlFrame, Drone, SingleCommand } from '../types';

const idle = { left: center, right: center, held: new Set<string>(), moving: false };
const gears: Record<string, Gear> = { Digit1: 1, Digit2: 2, Digit3: 3 };
const presetLabels = { 1: '平稳', 2: '标准', 3: '运动' };
const directionGlyph: Record<Direction, string> = { up: '↑', left: '←', right: '→', down: '↓' };
const directionList: Direction[] = ['up', 'left', 'right', 'down'];
const reconnectDelays = [300, 800, 1500];

function RcDial({ side, mode, stick, held, disabled, change }: {
  side: StickSide; mode: Mode; stick: Stick; held: Set<string>; disabled: boolean;
  change: (stick: Stick) => void;
}) {
  const pointer = useRef<number>();
  const left = side === 'left';
  const throttle = left === (mode === 2);
  const title = left ? '左摇杆' : '右摇杆';
  const vertical = throttle ? '升降' : '前后';
  const horizontal = left ? '偏航' : '横移';
  const directions = {
    up: throttle ? '上升' : '前进', down: throttle ? '下降' : '后退',
    left: left ? '向左旋转' : '向左平移', right: left ? '向右旋转' : '向右平移',
  };
  useEffect(() => { if (disabled) pointer.current = undefined; }, [disabled]);

  function move(event: PointerEvent<HTMLDivElement>) {
    if (disabled || pointer.current !== event.pointerId) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const radius = rect.width * .34;
    const next = limitVector((event.clientX - rect.left - rect.width / 2) / radius,
      (rect.top + rect.height / 2 - event.clientY) / radius);
    change(Math.hypot(next.x, next.y) < .12 ? center : next);
  }

  function release(event: PointerEvent<HTMLDivElement>) {
    if (pointer.current !== event.pointerId) return;
    pointer.current = undefined;
    change(center);
  }

  return <div className="rc-stick">
    <strong>{title}</strong>
    <div className="rc-dial" role="group" aria-label={title + ' · ' + vertical + ' / ' + horizontal} aria-disabled={disabled}
      onPointerDown={event => {
        if (disabled || event.button !== 0 || pointer.current !== undefined) return;
        event.preventDefault();
        pointer.current = event.pointerId;
        event.currentTarget.setPointerCapture(event.pointerId);
        move(event);
      }} onPointerMove={move} onPointerUp={release} onPointerCancel={release} onLostPointerCapture={release}>
      {directionList.map(direction => {
        const key = stickKeys[side][direction];
        const engaged = direction === 'up' ? stick.y > 0 : direction === 'down' ? stick.y < 0 :
          direction === 'left' ? stick.x < 0 : stick.x > 0;
        return <span key={key} className={'rc-direction rc-direction-' + direction + (engaged || held.has(key) ? ' held' : '')}
          title={directions[direction]}>
          <span aria-hidden="true">{directionGlyph[direction]}</span><kbd aria-label={directions[direction]}>{key.slice(3)}</kbd>
        </span>;
      })}
      <div className="rc-deadzone" />
      <div className="rc-knob" style={{ transform: 'translate(' + (stick.x * 82 - 50) + '%, ' + (-stick.y * 82 - 50) + '%)' }} />
    </div>
    <span className="rc-axis-label">{vertical} / {horizontal}</span>
  </div>;
}

export default function VirtualRcPad({ droneId, drone, available, blockedReason, armed, setArmed, command, receive }: {
  droneId: string; drone: Drone | null; available: boolean; blockedReason?: string; armed: boolean; setArmed: (value: boolean) => void;
  command: SingleCommand | null; receive: (state: Drone | null, command: SingleCommand | null) => void;
}) {
  const [mode, setMode] = useState<Mode>(2);
  const [speeds, setSpeeds] = useState(loadRcSpeeds);
  const [connected, setConnected] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [display, setDisplay] = useState(idle);
  const [error, setError] = useState('');
  const heldKeys = useRef(new Set<string>());
  const pointers = useRef<Record<StickSide, Stick>>({ left: center, right: center });
  const activeMode = useRef<Mode>(2);
  const activeSpeeds = useRef(speeds);
  const braked = useRef(false);
  const currentReceiver = useRef(receive);
  const currentCommand = useRef(command);
  const currentAvailability = useRef(available);
  currentReceiver.current = receive;
  currentCommand.current = command;
  currentAvailability.current = available;
  const sendRef = useRef<() => void>(() => undefined);
  const clearRef = useRef<() => void>(() => undefined);
  const stopRef = useRef<() => void>(() => undefined);

  function changeSpeeds(value: RcSpeeds) {
    activeSpeeds.current = value;
    setSpeeds(value);
    sendRef.current();
    saveRcSpeeds(value);
  }

  useEffect(() => {
    if (!armed || blockedReason || !droneId) return;
    let socket: WebSocket | undefined;
    let closedLocally = false;
    let acceptingInput = false;
    let retryTimer: number | undefined;
    let retries = 0;
    let frame: ControlFrame = zero;
    const transmit = () => {
      if (socket?.readyState === WebSocket.OPEN && socket.bufferedAmount === 0) {
        socket.send(JSON.stringify({ type: 'rc', ...(currentAvailability.current ? frame : zero) }));
      }
    };
    function update() {
      const next = mixRcInput(heldKeys.current, pointers.current, activeMode.current, activeSpeeds.current);
      frame = braked.current ? zero : next.frame;
      setDisplay(braked.current ? idle : next);
      transmit();
    }
    function clear() {
      heldKeys.current.clear();
      pointers.current = { left: center, right: center };
      braked.current = false;
      frame = zero;
      setDisplay(idle);
      if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'rc', ...zero }));
    }
    function closeLocally() {
      closedLocally = true;
      acceptingInput = false;
      window.clearTimeout(retryTimer);
      clear();
      if (socket) {
        socket.onmessage = socket.onopen = socket.onclose = null;
        socket.close();
        socket = undefined;
      }
      setConnected(false);
      setReconnecting(false);
    }
    sendRef.current = update;
    clearRef.current = clear;
    stopRef.current = closeLocally;

    const editable = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';
    function down(event: KeyboardEvent) {
      if (document.activeElement?.closest(editable) || event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return;
      if (!isDriveKey(event.code) && !gears[event.code] && event.code !== 'Space') return;
      event.preventDefault();
      if (event.repeat || !acceptingInput) return;
      if (event.code === 'Space') {
        clear();
        braked.current = true;
        if (currentCommand.current?.status === 'RUNNING') {
          void api.cancelCommand(droneId).catch(failure => setError(errorText(failure)));
        }
        return;
      }
      if (!currentAvailability.current) return;
      if (gears[event.code]) { changeSpeeds(speedPresets[gears[event.code]]); return; }
      if (!braked.current) { heldKeys.current.add(event.code); update(); }
    }
    function up(event: KeyboardEvent) {
      if (event.code === 'Space') braked.current = false;
      if (heldKeys.current.delete(event.code)) update();
    }
    function focus(event: FocusEvent) {
      // 调速可作用于已压住的杆量。输入框聚焦期间仍拦截新的飞行按键。
      if (event.target instanceof Element && event.target.closest(editable) && !event.target.matches('[data-rc-speed]')) clear();
    }
    function hide() {
      if (document.hidden) { closeLocally(); setArmed(false); }
    }

    function connect() {
      if (closedLocally || document.hidden) return;
      const connection = socket = api.controlSocket(droneId);
      connection.onopen = () => transmit();
      connection.onmessage = event => {
        const data = JSON.parse(event.data);
        if (data.type === 'snapshot') {
          // 收到服务端快照后才视为重连成功，避免刚握手就断开时反复重试。
          retries = 0;
          acceptingInput = true;
          setConnected(true);
          setReconnecting(false);
          currentReceiver.current(data.telemetry, data.command);
        }
        if (data.type === 'error') setError(data.detail);
      };
      connection.onclose = event => {
        socket = undefined;
        acceptingInput = false;
        clear();
        setConnected(false);
        currentReceiver.current(null, null);
        if (closedLocally || document.hidden) return;
        if (event.code === 4403 || retries >= reconnectDelays.length) {
          setError(event.code === 4403 ? event.reason || '遥控权限被拒绝。' : '遥控重连失败，请重新启用摇杆。');
          setArmed(false);
          return;
        }
        setReconnecting(true);
        retryTimer = window.setTimeout(connect, reconnectDelays[retries++]);
      };
    }

    connect();
    const timer = window.setInterval(transmit, 50);
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    window.addEventListener('blur', clear);
    document.addEventListener('focusin', focus);
    document.addEventListener('visibilitychange', hide);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
      window.removeEventListener('blur', clear);
      document.removeEventListener('focusin', focus);
      document.removeEventListener('visibilitychange', hide);
      closeLocally();
      sendRef.current = clearRef.current = stopRef.current = () => undefined;
    };
  }, [armed, blockedReason, droneId, setArmed]);

  useEffect(() => { if (!available) clearRef.current(); }, [available]);

  function move(side: StickSide, value: Stick) {
    if (braked.current || !ready) return;
    pointers.current[side] = value;
    sendRef.current();
  }

  const ready = armed && connected && available && !blockedReason;
  const status = blockedReason ?? (!armed ? '遥控未启用' : reconnecting ? '正在重连遥控…' : !connected ? '正在连接遥控' :
    !available ? '遥测暂不可用，等待恢复…' :
    command?.status === 'PREEMPTED' && command.skill_name === 'GOTO' ? '摇杆已抢占航点' :
    drone && drone.pose.z <= 0.05 ? '地面上锁防滑' : display.moving || drone?.status === 'MANUAL' ? '手控飞行中' :
    command?.status === 'RUNNING' ? (command.skill_name === 'GOTO' ? '航点指令执行中 · 推杆可抢占' : '单步指令执行中') : '空中定点保持');

  return <section className="virtual-rc" aria-label="双摇杆控制">
    <div className="os-section-head"><h3>虚拟遥控器</h3>
      <button className={armed ? '' : 'primary'} disabled={Boolean(blockedReason)} aria-pressed={armed} onClick={() => {
        if (armed) stopRef.current();
        else setError('');
        setArmed(!armed);
      }}>{armed ? '停用摇杆' : '启用摇杆'}</button></div>
    <div className="rc-dials">
      <RcDial side="left" mode={mode} stick={display.left} held={display.held} disabled={!ready} change={value => move('left', value)} />
      <RcDial side="right" mode={mode} stick={display.right} held={display.held} disabled={!ready} change={value => move('right', value)} />
    </div>
    {error && <p role="alert" className="danger-text">{error}</p>}
    <div className="field-row rc-settings">
      <label className="field">杆位布局<select value={mode} onChange={event => {
        clearRef.current(); activeMode.current = Number(event.target.value) as Mode; setMode(activeMode.current);
      }}><option value={2}>美国手 Mode 2</option><option value={1}>日本手 Mode 1</option></select></label>
      <div className="field">速度预设
        <div className="fleet-row-actions" role="group" aria-label="速度预设">
          {([1, 2, 3] as const).map(gear => {
            const preset = speedPresets[gear];
            const selected = speedControls.every(({ key }) => speeds[key] === preset[key]);
            return <button key={gear} className={selected ? 'primary' : ''} aria-pressed={selected}
              onClick={() => changeSpeeds(preset)}>{gear} · {presetLabels[gear]}</button>;
          })}
        </div>
      </div>
      {speedControls.map(({ key, label, max, unit }) =>
        <label key={key} className="field">{label} · {speeds[key].toFixed(1)} {unit}
          <input type="range" data-rc-speed min={minRcSpeed} max={max} step={0.1} value={speeds[key]}
            aria-label={label} aria-valuetext={speeds[key].toFixed(1) + ' ' + unit}
            onChange={event => changeSpeeds({ ...activeSpeeds.current, [key]: event.target.valueAsNumber })} />
        </label>)}
    </div>
    <p className="rc-state"><span role="status">{status}</span>
      <button disabled={!ready} onClick={() => clearRef.current()}>回中</button></p>
    {ready && <p className="rc-key-help"><kbd>Space</kbd> 刹停 · 支持同时按键</p>}
  </section>;
}
