import { useEffect, useRef, useState } from 'react';
import type { MissionStatus, PlanGraph, PointENU, RunState, Stream, SystemEvent, World } from '../types';
import { api } from './client';

const TERMINAL = ['COMPLETED', 'ABORTED', 'FAILED'];
const trackKey = 'ump-run-tracks';
type Tracks = Record<string, PointENU[]>;
function restoredTracks(runId: string): Tracks {
  try {
    const saved = JSON.parse(sessionStorage.getItem(trackKey) ?? 'null');
    return saved?.id === runId ? saved.tracks : {};
  } catch { return {}; }
}
function appendTracks(previous: Tracks, world: World) {
  let tracks = previous;
  for (const drone of Object.values(world.drones)) {
    const trail = Object.hasOwn(previous, drone.drone_id) ? previous[drone.drone_id] : [];
    const last = trail.at(-1);
    if (!last || Math.hypot(drone.pose.x - last.x, drone.pose.y - last.y, drone.pose.z - last.z) > .05) {
      if (tracks === previous) tracks = Object.assign(Object.create(null) as Tracks, previous);
      tracks[drone.drone_id] = [...trail.slice(-1499), drone.pose];
    }
  }
  return tracks;
}

export function useRun() {
  const [id, setId] = useState<string | null>(null);
  const [world, setWorld] = useState<World | null>(null);
  const [plan, setPlan] = useState<PlanGraph | null>(null);
  const [nodeRoutes, setNodeRoutes] = useState<Record<string, PointENU[]>>({});
  const [log, setLog] = useState<RunState & { droneIds?: string[] }>({ state: 'IDLE', failure_reason: null });
  const [events, setEvents] = useState<SystemEvent[]>([]);
  const [tracks, setTracks] = useState<Tracks>({});
  const latestTracks = useRef(tracks);
  const [link, setLink] = useState('待命');
  const running = !!id && !log.finished && !(TERMINAL.includes(log.state) && log.finished !== false);

  function begin(runId: string, droneIds?: string[], status?: MissionStatus) {
    latestTracks.current = status ? restoredTracks(runId) : {};
    setWorld(null); setPlan(status?.active_graph ?? null); setEvents([]); setTracks(latestTracks.current); setLink('连接中');
    setNodeRoutes(status?.active_graph?.waypoints ?? {});
    setLog(status ? { ...status, droneIds } : { state: 'PRECHECK', failure_reason: null, finished: false, droneIds });
    setId(runId);
  }

  useEffect(() => {
    if (!id) return;
    const runId = id;
    let socket: WebSocket;
    let timer: number;
    let disposed = false, finished = false;
    function saveTracks() {
      try { sessionStorage.setItem(trackKey, JSON.stringify({ id: runId, tracks: latestTracks.current })); }
      catch { /* 浏览器可能禁用会话存储，实时遥测仍按原方式更新。 */ }
    }
    function open() {
      socket = api.subscribe(runId);
      socket.onopen = () => setLink('遥测已连接');
      socket.onmessage = ({ data }) => {
        if (disposed) return;
        const frame = JSON.parse(data as string) as Stream;
        switch (frame.type) {
          case 'world_snapshot':
            setWorld(frame.data);
            latestTracks.current = appendTracks(latestTracks.current, frame.data);
            setTracks(latestTracks.current);
            break;
          case 'plan_graph':
            setPlan(frame.data);
            // WebSocket 只发送仍活动的航段，保留最后一次航段以便选中已结束的节点。
            if (frame.data.waypoints) setNodeRoutes(previous => ({ ...previous, ...frame.data.waypoints }));
            break;
          case 'event': setEvents(previous => [...previous.slice(-199), frame.data]); break;
          case 'log':
            setLog(previous => ({ ...frame.data, droneIds: previous.droneIds }));
            if (frame.data.finished) { finished = true; setLink('遥测已归档'); socket.close(); }
            break;
        }
      };
      socket.onclose = () => {
        if (disposed || finished) return;
        setLink('遥测重连中');
        timer = window.setTimeout(async () => {
          try {
            const status = await api.status(runId);
            if (disposed) return;
            if (TERMINAL.includes(status.state)) {
              finished = true;
              setLog(previous => ({ ...status, finished: true, droneIds: previous.droneIds }));
              if (status.active_graph) setPlan(previous => ({ ...status.active_graph!, waypoints: previous?.waypoints }));
              setLink('任务已结束');
              return;
            }
          } catch { /* HTTP 与 WS 共用服务，等下一次连接恢复。 */ }
          if (!disposed) open();
        }, 1200);
      };
    }
    window.addEventListener('pagehide', saveTracks);
    open();
    return () => {
      disposed = true; clearTimeout(timer);
      window.removeEventListener('pagehide', saveTracks);
      socket.close();
    };
  }, [id]);

  return { id, world, plan, nodeRoutes, log, events, tracks, link, running, begin };
}
export type Run = ReturnType<typeof useRun>;
