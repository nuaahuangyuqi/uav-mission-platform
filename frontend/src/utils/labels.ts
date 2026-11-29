import type { ClockMode, Drone, Issue } from '../types';

const statusNames: Record<string, string> = {
  IDLE: '待命', PRECHECK: '任务预检', PLANNING: '生成计划', EXECUTING: '执行中',
  REPLANNING: '重规划', COMPLETED: '任务完成', ABORTED: '任务中止',
  OFFLINE: '离线', HOVERING: '悬停中', RTL: '返航中', FAULT: '故障', MANUAL: '人工接管',
  PENDING: '待执行', READY: '就绪', RUNNING: '执行中', SUCCEEDED: '已完成',
  FAILED: '失败', PREEMPTED: '已抢占', SKIPPED: '已跳过',
  TARGET_DETECTED: '发现目标', TARGET_CONFIRMED: '目标已确认', NEW_TASK_ITEM: '新增任务项',
  NODE_SUCCEEDED: '节点完成', NODE_FAILED: '节点失败', LOW_BATTERY: '低电量',
  DRONE_OFFLINE: '无人机离线', MANUAL_TAKEOVER: '人工接管', OPERATOR_INJECT: '操作员注入事件',
  EMERGENCY_STOP: '紧急停止', PATCH_REJECTED: '已拒绝重规划补丁', GOAL_ACHIEVED: '任务目标达成',
};

const skillNames: Record<string, string> = {
  TAKEOFF: '起飞', GOTO: '飞往航点', HOVER: '悬停', RTL: '返航', LAND: '降落',
};

export const online = (drone: Drone) => drone.status !== 'OFFLINE';
export const nativeSkills = (drone: Drone) =>
  [...new Set(drone.capabilities ?? [])].filter(capability => !Object.hasOwn(skillNames, capability));
export const splitTags = (value: string) => [...new Set(value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean))];
export const clockLabel = (mode?: ClockMode) => mode === 'sim' ? '仿真时钟' : mode === 'realtime' ? '实时时钟' : '平台时钟';
export const statusLabel = (value: string) => statusNames[value] ?? value;
export const droneStatusLabel = (drone: Drone) => drone.manual_standby ? '待命（悬停）' : statusLabel(drone.status);
export const skillLabel = (value: string) => value === 'SYNC_BARRIER' ? '同步等待' : skillNames[value] ?? value;
export const capabilityLabel = (value: string) => ({ native: '原生支持', fallback: '可用基础动作执行' })[value] ?? value;
export const sourceLabel = (value: string) => value === 'scheduler' ? '调度器'
  : value === 'operator' || value.startsWith('operator:') ? '操作员' : value;

const fields: Record<string, string> = {
  body: '请求', frame: '场地', mode: '场地模式', geo_origin: '场地原点',
  lat: '纬度', lon: '经度', alt_amsl: '高程', min_alt: '最低高度', max_alt: '最高高度',
  geofence_polygon: '电子围栏', drone_ids: '无人机', assigned_drone_ids: '任务机群',
  task: '任务参数', task_config: '任务参数', task_plugin_id: '任务插件',
  planner: '规划参数', planner_config: '规划参数', planner_plugin_id: '规划器',
  monitors: '监控器', payload: '事件参数', point: '位置', target_id: '目标标识',
  nodes: '计划节点', patch: '重规划补丁',
};

export function locationLabel(location: string, schemaTitles: Record<string, string> = {}): string {
  return location.replace(/\[(\d+)\]/g, '.$1').split('.').filter(Boolean)
    .map(part => /^\d+$/.test(part) ? `第 ${Number(part) + 1} 项` : schemaTitles[part] ?? fields[part] ?? part)
    .join(' › ');
}

export function readableMessage(message: string, kind = ''): string {
  if (message.includes('\n') && /validation errors? for/.test(message)) return '参数格式不正确，请检查标记的输入。';
  const rules: [RegExp, string][] = [
    [/^Field required|must have required property/i, '此项必填。'],
    [/finite number/i, '请输入有限的数值。'],
    [/valid integer|must be integer/i, '请输入整数。'],
    [/valid number|must be number/i, '请输入数字。'],
    [/valid string|must be string/i, '请输入文字。'],
    [/valid list|must be array/i, '请填写列表。'],
    [/valid dictionary|must be object/i, '请填写完整的参数。'],
    [/valid boolean|must be boolean/i, '请选择是或否。'],
    [/^Input should be greater than or equal to (.+)$|^must be >= (.+)$/i, '数值不得小于 $1$2。'],
    [/^Input should be less than or equal to (.+)$|^must be <= (.+)$/i, '数值不得大于 $1$2。'],
    [/^Input should be greater than (.+)$|^must be > (.+)$/i, '数值必须大于 $1$2。'],
    [/^Input should be less than (.+)$|^must be < (.+)$/i, '数值必须小于 $1$2。'],
    [/at least (\d+) items?|fewer than (\d+) items?/i, '请至少填写 $1$2 项。'],
    [/at most (\d+) items?|more than (\d+) items?/i, '最多可填写 $1$2 项。'],
    [/at least (\d+) characters?|fewer than (\d+) characters?/i, '请至少输入 $1$2 个字符。'],
    [/must be equal to|^Input should be /i, '请选择允许的值。'],
  ];
  for (const [pattern, text] of rules) {
    const match = message.match(pattern);
    if (match) return text.replace(/\$(\d)/g, (_, index) => match[Number(index)] ?? '');
  }
  if (kind === 'required') return '此项必填。';
  if (/[\u3400-\u9fff]/.test(message)) return message.replace(/^Value error, /, '').replace(/\bIDLE\b/g, '待命');
  return message ? '此项格式不正确，请检查输入。' : '请检查输入。';
}

export function issueMessage(issue: Issue): string {
  if (issue.code === 'MISSING_PAYLOAD') return '机群缺少所需载荷。';
  if (issue.code === 'MISSING_SKILL') return `机群无法执行「${skillLabel(issue.location)}」。`;
  return readableMessage(issue.message);
}
