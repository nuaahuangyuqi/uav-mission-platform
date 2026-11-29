import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { MissionStatus, PlanGraph, PointENU, RunState, Stream, SystemEvent, World } from '../types';
import { api } from './client';
import { createTimeline, recordFrame, restoreTracks, restoreWorld, seekFrame } from '../state/timelineHistory';
import type { TimelineHistory, Tracks } from '../state/timelineHistory';

const TERMINAL = ['COMPLETED', 'ABORTED', 'FAILED'];
const PLAYBACK_INTERVAL_MS = 250;
const trackKey = 'ump-run-tracks';
type Graph = { plan: PlanGraph | null; nodeRoutes: Record<string, PointENU[]> };
type RunLog = RunState & { droneIds?: string[] };
const idleLog: RunLog = { state: 'IDLE', failure_reason: null };
const emptyGraph: Graph = { plan: null, nodeRoutes: {} };
const emptyEvents: SystemEvent[] = [];
function restoredTracks(runId: string): Tracks {
  try {
    const saved = JSON.parse(sessionStorage.getItem(trackKey) ?? 'null');
    return saved?.id === runId ? saved.tracks : {};
  } catch { return {}; }
}

export function useRun() {
  const [id, setId] = useState<string | null>(null);
  const [replayMode, setReplayMode] = useState(false);
  const currentRun = useRef<string | null>(null);
  const [liveWorld, setWorld] = useState<World | null>(null);
  const [graph, setGraph] = useState(emptyGraph);
  const latestGraph = useRef(graph);
  const [log, setLog] = useState(idleLog);
  const [allEvents, setEvents] = useState(emptyEvents);
  const latestEvents = useRef(allEvents);
  const [timeline, setTimeline] = useState(createTimeline);
  const latestTimeline = useRef(timeline);
  const [playing, setPlaying] = useState(false);
  const [link, setLink] = useState('待命');
  const running = !replayMode && !!id && !log.finished && !(TERMINAL.includes(log.state) && log.finished !== false);
  const allowLive = !replayMode;
  const { frames, tracks, trackDropped, playbackIndex } = timeline;
  const reviewing = playbackIndex !== null;
  const selectedFrame = reviewing ? frames[playbackIndex] : undefined;
  const playbackWorld = useMemo(() => selectedFrame && restoreWorld(selectedFrame), [selectedFrame]);
  // 新轨迹只会落在选中帧的截止点之后。只有头部裁剪或换帧需要重建切片。
  const playbackTracks = useMemo(() => selectedFrame && restoreTracks(selectedFrame, tracks, trackDropped),
    [selectedFrame, trackDropped]);
  const liveEvents = useMemo(() => replayMode ? emptyEvents : allEvents.slice(-200), [allEvents, replayMode]);
  const timelineEvents = useMemo(() => allEvents.filter(event => event.severity !== 'INFO' ||
    event.event_type === 'TARGET_DETECTED' || event.event_type.startsWith('REPLAN') || event.trigger_replan), [allEvents]);
  const cutoff = selectedFrame?.timestamp;
  const events = useMemo(() => cutoff === undefined ? liveEvents : allEvents.filter(event => event.timestamp <= cutoff),
    [allEvents, cutoff, liveEvents]);

  const updateTimeline = useCallback((next: TimelineHistory) => {
    latestTimeline.current = next;
    setTimeline(next);
  }, []);
  function updateGraph(next: Graph) {
    latestGraph.current = next;
    setGraph(next);
  }
  function updateEvents(next: SystemEvent[]) {
    latestEvents.current = next;
    setEvents(next);
  }
  const seek = useCallback((index: number) => {
    setPlaying(false);
    updateTimeline(seekFrame(latestTimeline.current, index, { allowLive }));
  }, [allowLive, updateTimeline]);
  const returnToLive = useCallback(() => seek(Infinity), [seek]);

  function togglePlayback() {
    if (playing) { setPlaying(false); return; }
    const current = latestTimeline.current;
    if (current.frames.length < 2) return;
    if (current.playbackIndex === null || current.playbackIndex === current.frames.length - 1) {
      updateTimeline(seekFrame(current, 0, { allowLive }));
    }
    setPlaying(true);
  }

  useEffect(() => {
    if (!playing || !reviewing) return;
    const timer = window.setInterval(() => {
      const current = latestTimeline.current;
      if (current.playbackIndex === null) return;
      const next = seekFrame(current, current.playbackIndex + 1, { allowLive });
      updateTimeline(next);
      if (next.playbackIndex === null || next.playbackIndex === next.frames.length - 1) setPlaying(false);
    }, PLAYBACK_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [playing, reviewing, allowLive, updateTimeline]);

  function begin(runId: string, droneIds?: string[], status?: MissionStatus) {
    currentRun.current = runId;
    setReplayMode(false);
    updateTimeline(createTimeline(status ? restoredTracks(runId) : undefined));
    updateGraph({ plan: status?.active_graph ?? null, nodeRoutes: status?.active_graph?.waypoints ?? {} });
    setWorld(null); updateEvents(emptyEvents); setPlaying(false); setLink('连接中');
    setLog(status ? { ...status, droneIds } : { state: 'PRECHECK', failure_reason: null, finished: false, droneIds });
    setId(runId);
  }

  function snapshotForArchive() {
    return id ? { runId: id, log, timeline: latestTimeline.current, allEvents: latestEvents.current } : null;
  }

  function loadReplay(timeline: TimelineHistory, events: SystemEvent[], runId: string, log: RunLog) {
    // 先让旧 WebSocket 回调失效，等 effect 清理连接。即使文件运行 ID 与旧连接相同也不会串流。
    currentRun.current = null;
    setReplayMode(true);
    setPlaying(false);
    updateTimeline(seekFrame(timeline, Infinity, { allowLive: false }));
    updateEvents(events);
    updateGraph(emptyGraph);
    setWorld(null);
    setId(runId); setLog(log); setLink('离线回放');
  }

  function exitReplay() {
    setReplayMode(false);
    setPlaying(false);
    updateTimeline(createTimeline());
    updateEvents(emptyEvents);
    setId(null); setLog(idleLog); setLink('待命');
  }

  useEffect(() => {
    if (!id || replayMode) return;
    const runId = id;
    let socket: WebSocket;
    let timer: number;
    let disposed = false, finished = false;
    const active = () => !disposed && currentRun.current === runId;
    function saveTracks() {
      if (!active()) return;
      const tracks = Object.fromEntries(Object.entries(latestTimeline.current.tracks)
        .map(([droneId, trail]) => [droneId, trail.slice(-1500)]));
      try { sessionStorage.setItem(trackKey, JSON.stringify({ id: runId, tracks })); }
      catch { /* 浏览器可能禁用会话存储，实时遥测仍按原方式更新。 */ }
    }
    function open() {
      socket = api.subscribe(runId);
      socket.onopen = () => {
        if (!active()) return;
        returnToLive();
        setLink('遥测已连接');
      };
      socket.onmessage = ({ data }) => {
        if (!active()) return;
        const frame = JSON.parse(data as string) as Stream;
        const { plan, nodeRoutes } = latestGraph.current;
        switch (frame.type) {
          case 'world_snapshot':
            updateTimeline(recordFrame(latestTimeline.current, frame.data, plan, nodeRoutes));
            setWorld(frame.data);
            break;
          case 'plan_graph':
            // WebSocket 只发送仍活动的航段，保留最后一次航段以便选中已结束的节点。
            updateGraph({ plan: frame.data, nodeRoutes: frame.data.waypoints ? { ...nodeRoutes, ...frame.data.waypoints } : nodeRoutes });
            break;
          case 'event': updateEvents([...latestEvents.current, frame.data]); break;
          case 'log':
            setLog(previous => ({ ...frame.data, droneIds: previous.droneIds }));
            if (frame.data.finished) { finished = true; setLink('遥测已归档'); socket.close(); }
            break;
        }
      };
      socket.onclose = () => {
        if (!active() || finished) return;
        setLink('遥测重连中');
        timer = window.setTimeout(async () => {
          try {
            const status = await api.status(runId);
            if (!active()) return;
            if (TERMINAL.includes(status.state)) {
              finished = true;
              setLog(previous => ({ ...status, finished: true, droneIds: previous.droneIds }));
              if (status.active_graph) updateGraph({ plan: { ...status.active_graph, waypoints: latestGraph.current.plan?.waypoints },
                nodeRoutes: latestGraph.current.nodeRoutes });
              setLink('任务已结束');
              return;
            }
          } catch { /* HTTP 与 WS 共用服务，等下一次连接恢复。 */ }
          if (active()) open();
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
  }, [id, replayMode, returnToLive, updateTimeline]);

  return {
    id, log, link, running, begin, liveWorld, livePlan: graph.plan, liveEvents,
    world: playbackWorld ?? liveWorld,
    plan: selectedFrame ? selectedFrame.plan : graph.plan,
    nodeRoutes: selectedFrame ? selectedFrame.nodeRoutes : graph.nodeRoutes,
    tracks: playbackTracks ?? tracks, events,
    history: frames, timelineEvents, playbackIndex, playing, seek, returnToLive, togglePlayback,
    replayMode, snapshotForArchive, loadReplay, exitReplay,
  };
}
export type Run = ReturnType<typeof useRun>;
