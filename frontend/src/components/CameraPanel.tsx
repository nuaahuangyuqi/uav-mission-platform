import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { Drone, DroneCameraInfo } from '../types';
import { online } from '../utils/labels';
import FloatingPanel from './FloatingPanel';
import type { PanelState } from './FloatingPanel';
import Icon from './Icon';

const FRAME_INTERVAL_MS = 1000 / 8;
const INFO_INTERVAL_MS = 1000;

export default function CameraPanel({ drones, reviewing, replayMode, selection, setSelection, panel, safeTop, onChange, onRaise }: {
  drones: Drone[]; panel: PanelState; safeTop: number;
  reviewing: boolean; replayMode: boolean;
  selection: string; setSelection: (id: string) => void;
  onChange: (values: Partial<PanelState>) => void; onRaise: () => void;
}) {
  const [kind, setKind] = useState<'rgb' | 'depth'>('rgb');
  const [live, setLive] = useState(true);
  const [frame, setFrame] = useState<{ source: string; url?: string; message?: string }>();
  const [cameraInfo, setCameraInfo] = useState<{ droneId: string; value: DroneCameraInfo }>();
  const pending = useRef<Promise<void>>();
  const capturedSource = useRef<string>();
  const available = drones.filter(online);
  const droneId = available.find(drone => drone.drone_id === selection)?.drone_id ?? available[0]?.drone_id;
  const visible = panel.open && !panel.folded;
  const source = JSON.stringify([droneId, kind]);

  useEffect(() => {
    if (replayMode || !visible || !droneId || (!live && capturedSource.current === source)) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    let lastInfoRequest = -Infinity;
    let loadingInfo = false;
    async function pull(id: string) {
      const started = performance.now();
      let retryInterval = INFO_INTERVAL_MS;
      let nextUrl: string | undefined;
      try {
        const image = await api.cameraFrame(id, kind, signal);
        if (signal.aborted) return;
        if (image) {
          if (!loadingInfo && started - lastInfoRequest >= INFO_INTERVAL_MS) {
            lastInfoRequest = started;
            loadingInfo = true;
            // 内参独立低频更新，图像不等待第二次 HTTP 往返。
            void api.cameraInfo(id, signal).then(value => {
              if (!signal.aborted) setCameraInfo({ droneId: id, value });
            }).catch(() => {}).finally(() => { loadingInfo = false; });
          }
          nextUrl = URL.createObjectURL(image);
          const decoded = new Image();
          decoded.src = nextUrl;
          await decoded.decode();
          if (signal.aborted) return;
          setFrame({ source, url: nextUrl });
          nextUrl = undefined;
          retryInterval = FRAME_INTERVAL_MS;
        } else {
          setFrame({ source, message: '当前无人机未提供机载相机画面' });
        }
        capturedSource.current = source;
      } catch {
        if (!signal.aborted) setFrame(previous => previous?.source === source && previous.url ? previous
          : { source, message: '暂时无法读取机载相机画面' });
      } finally {
        if (nextUrl) URL.revokeObjectURL(nextUrl);
      }
      if (live && !signal.aborted) {
        timer = window.setTimeout(start, Math.max(0, retryInterval - (performance.now() - started)));
      }
    }
    function start() {
      if (signal.aborted || !droneId) return;
      // 切换通道和无人机时，也先等待上一个已取消的请求退出。
      pending.current = Promise.resolve(pending.current).then(() => {
        if (!signal.aborted) return pull(droneId);
      });
    }
    start();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [replayMode, visible, droneId, kind, live, source]);

  useEffect(() => {
    const url = frame?.url;
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [frame?.url]);

  const current = frame?.source === source ? frame : undefined;
  const info = current?.url && cameraInfo?.droneId === droneId ? cameraInfo?.value : undefined;
  return <FloatingPanel title={reviewing && !replayMode ? '机载相机预览 · 实时画面' : '机载相机预览'} icon={<Icon name="camera" />} dock="camera"
    panel={panel} safeTop={safeTop} onChange={onChange} onRaise={onRaise}>
    {replayMode ? <p className="panel-empty">离线回放不含实时相机流</p> : <>
    <div className="camera-panel-controls">
      <label>无人机<select value={droneId ?? ''} disabled={!available.length} onChange={event => setSelection(event.target.value)}>
        {!available.length && <option value="">暂无在线无人机</option>}
        {available.map(drone => <option key={drone.drone_id}>{drone.drone_id}</option>)}
      </select></label>
      <label>画面<select value={kind} onChange={event => setKind(event.target.value === 'depth' ? 'depth' : 'rgb')}>
        <option value="rgb">RGB</option><option value="depth">深度图</option>
      </select></label>
      <label className="camera-live"><input type="checkbox" checked={live} onChange={event => setLive(event.target.checked)} />实时刷新</label>
    </div>
    <div className="camera-preview">
      {current?.url ? <img src={current.url} alt={droneId + (kind === 'rgb' ? ' RGB 画面' : ' 深度图')} />
        : <p role="status">{droneId ? current?.message ?? '正在读取相机画面…' : '暂无在线无人机'}</p>}
    </div>
    {info && <dl className="camera-info">
      <div><dt>分辨率</dt><dd>{info.width} × {info.height}</dd></div>
      <div><dt>FOV（水平 / 垂直）</dt><dd>{info.hfov_deg.toFixed(1)}° / {info.vfov_deg.toFixed(1)}°</dd></div>
      <div><dt>下倾角</dt><dd>{info.pitch_deg.toFixed(1)}°</dd></div>
      <div><dt>帧时间戳</dt><dd>{info.timestamp.toFixed(2)} s</dd></div>
    </dl>}
    </>}
  </FloatingPanel>;
}
