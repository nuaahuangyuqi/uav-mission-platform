import type { Config, ConnectRequest, DiscoveredDrone, Drone, DroneCameraInfo, ExternalMap, FleetEntry, FleetTransform, Frame, Health, Issue, MissionRequest, MissionStatus, PluginGroups, RecoveryAction, SingleCommand, Validation } from '../types';
import { readableMessage } from '../utils/labels';

export class ApiError extends Error {
  constructor(message: string, readonly validation?: Validation) { super(message); }
}

function isValidation(value: unknown): value is Validation {
  return !!value && typeof value === 'object' && 'issues' in value && Array.isArray(value.issues);
}
async function request<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch('/api' + path, {
      ...body !== undefined && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError('无法连接平台服务，请检查后端连接。');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    if (isValidation(detail)) throw new ApiError('任务预检未通过。', detail);
    if (Array.isArray(detail)) {
      const issues: Issue[] = detail.map(entry => ({
        code: entry.type ?? 'INVALID_REQUEST', location: (entry.loc ?? []).join('.'), message: readableMessage(entry.msg ?? ''),
      }));
      throw new ApiError('提交的参数有误。', { ok: false, issues, skill_mapping: {} });
    }
    throw new ApiError(typeof detail === 'string' ? detail : '平台请求失败（HTTP ' + response.status + '）。');
  }
  if (data === null && path !== '/maps/active') throw new ApiError('平台返回了无法读取的数据。');
  return data as T;
}

const mission = (id: string) => '/missions/' + encodeURIComponent(id);
const drone = (id: string) => '/drones/' + encodeURIComponent(id);
const socket = (path: string) => new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws' + path);
export const api = {
  plugins(task?: string, mode?: Frame['mode'], signal?: AbortSignal) {
    const params = new URLSearchParams();
    if (task) params.set('task_id', task);
    if (mode) params.set('mode', mode);
    return request<PluginGroups>('/plugins' + (params.size ? '?' + params : ''), undefined, signal);
  },
  drones: () => request<Drone[]>('/drones'),
  healthz: () => request<Health>('/healthz'),
  cameraInfo: (id: string, signal: AbortSignal) =>
    request<DroneCameraInfo>('/drones/' + encodeURIComponent(id) + '/camera/info', undefined, signal),
  async cameraFrame(id: string, kind: 'rgb' | 'depth', signal: AbortSignal): Promise<Blob | null> {
    const response = await fetch('/api/drones/' + encodeURIComponent(id) + '/camera/' + kind, { signal, cache: 'no-store' });
    if (response.status === 404) return null;
    if (!response.ok) throw new ApiError('暂时无法读取机载相机画面。');
    return response.blob();
  },
  fleet: () => request<FleetEntry[]>('/fleet'),
  discoverFleet: (timeoutSec?: number) =>
    request<DiscoveredDrone[]>('/fleet/discover', { timeout_sec: timeoutSec }),
  connect: (body: ConnectRequest) => request<FleetEntry[]>('/fleet/connect', { ...body, activate: false, auth_status: 'PENDING' }),
  connectAndActivate: (drones: NonNullable<ConnectRequest['drones']>) =>
    request<FleetEntry[]>('/fleet/connect', { drones, auto_authenticate: true, auto_activate: true }),
  authenticate: (drone_ids: string[], action: 'approve' | 'reject' | 'revoke', credential?: string, note?: string) =>
    request<FleetEntry[]>('/fleet/authenticate', { drone_ids, action, method: credential ? 'token' : 'auto_handshake', credential, note }),
  activateFleet: (drone_ids: string[], activated: boolean) => request<FleetEntry[]>('/fleet/activate', { drone_ids, activated }),
  disconnectFleet: (drone_ids: string[]) => request<FleetEntry[]>('/fleet/disconnect', { drone_ids }),
  command: (id: string, skill_name: string, params: Config) => request<SingleCommand>(drone(id) + '/commands', { skill_name, params }),
  commands: (id: string) => request<{ active: SingleCommand | null; commands: SingleCommand[] }>(drone(id) + '/commands'),
  cancelCommand: (id: string) => request<{ cancelled: boolean }>(drone(id) + '/commands/cancel', {}),
  emergency: (id: string, mode: 'HOVER' | 'RTL') => request<{ accepted: boolean }>(drone(id) + '/emergency_stop', { mode }),
  controlSocket: (id: string) => socket(drone(id) + '/control'),
  recoverDrone: (id: string, action: RecoveryAction) =>
    request<{ drone_id: string; action: RecoveryAction }>('/drones/' + encodeURIComponent(id) + '/recover', { action }),
  maps: () => request<ExternalMap[]>('/maps'),
  activeMap: () => request<ExternalMap | null>('/maps/active'),
  importMap: (body: unknown, name?: string) => request<ExternalMap>('/maps/import' + (name ? '?name=' + encodeURIComponent(name) : ''), body),
  importMapFromSim: () => request<ExternalMap>('/maps/import_from_sim', {}),
  activateMap: (id: string, transform?: FleetTransform) =>
    request<ExternalMap>('/maps/' + encodeURIComponent(id) + '/activate', transform ? { fleet_transform: transform } : {}),
  validate: (body: MissionRequest) => request<Validation>('/missions/validate', body),
  start: (body: MissionRequest) => request<{ run_id: string }>('/missions/start', body),
  status: (id: string) => request<MissionStatus>(mission(id)),
  stop: (id: string, mode: 'HOVER' | 'RTL') => request<{ run_id: string }>(mission(id) + '/stop', { mode }),
  inject: (id: string, event_type: 'TARGET_DETECTED' | 'NEW_TASK_ITEM', payload: Config) =>
    request<{ published: boolean }>(mission(id) + '/inject_event', { event_type, trigger_replan: true, payload }),
  subscribe: (id: string) => socket(mission(id)),
};
export const errorText = (error: unknown) => error instanceof Error ? error.message : '操作失败。';
