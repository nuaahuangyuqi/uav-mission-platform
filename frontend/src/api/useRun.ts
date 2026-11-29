import { useEffect, useState } from 'react';
import type { PlanGraph, PointENU, RunState, Stream, SystemEvent, World } from '../types';
import { api } from './client';

const TERMINAL = ['COMPLETED', 'ABORTED', 'FAILED'];
function appendTracks(previous: Record<string, PointENU[]>, world: World) {
  const tracks = { ...previous };
  for (const drone of Object.values(world.drones)) {
    const trail = tracks[drone.drone_id] ?? [];
    const last = trail.at(-1);
    if (!last || Math.hypot(drone.pose.x - last.x, drone.pose.y - last.y, drone.pose.z - last.z) > .05) {
      tracks[drone.drone_id] = [...trail.slice(-1499), drone.pose];
    }
  }
  return tracks;
}

export function useRun() {
  const [id, setId] = useState<string | null>(null);
  const [world, setWorld] = useState<World | null>(null);
  const [plan, setPlan] = useState<PlanGraph | null>(null);
  const [log, setLog] = useState<RunState & { droneIds?: string[] }>({ state: 'IDLE', failure_reason: null });
  const [events, setEvents] = useState<SystemEvent[]>([]);
  const [tracks, setTracks] = useState<Record<string, PointENU[]>>({});
  const [link, setLink] = useState('待命');
  const running = !!id && !log.finished && !(TERMINAL.includes(log.state) && log.finished !== false);

  function begin(runId: string, droneIds: string[]) {
    setWorld(null); setPlan(null); setEvents([]); setTracks({}); setLink('连接中');
    setLog({ state: 'PRECHECK', failure_reason: null, finished: false, droneIds });
    setId(runId);
  }

  useEffect(() => {
    if (!id) return;
    const runId = id;
    let socket: WebSocket;
    let timer: number;
    let disposed = false, finished = false;
    function open() {
      socket = api.subscribe(runId);
      socket.onopen = () => setLink('遥测已连接');
      socket.onmessage = ({ data }) => {
        const frame = JSON.parse(data as string) as Stream;
        switch (frame.type) {
          case 'world_snapshot':
            setWorld(frame.data);
            setTracks(previous => appendTracks(previous, frame.data));
            break;
          case 'plan_graph': setPlan(frame.data); break;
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
    open();
    return () => { disposed = true; clearTimeout(timer); socket.close(); };
  }, [id]);

  return { id, world, plan, log, events, tracks, link, running, begin };
}
export type Run = ReturnType<typeof useRun>;
