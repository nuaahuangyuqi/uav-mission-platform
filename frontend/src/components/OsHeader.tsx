import type { ClockMode } from '../types';
import { clockLabel, statusLabel } from '../utils/labels';
import Icon from './Icon';

export type OsView = 'home' | 'fleet' | 'control' | 'mission';

export const viewLabels: Record<OsView, string> = {
  home: '主控台', fleet: '集群管理', control: '单机控制', mission: '任务规划与调度',
};

export default function OsHeader({ view, navigate, theme, toggleTheme, clock, connected, activated, running, state }: {
  view: OsView; navigate: (view: OsView) => void; theme: 'light' | 'dark'; toggleTheme: () => void;
  clock?: ClockMode; connected: number; activated: number; running: boolean; state: string;
}) {
  return <header className="os-header">
    <button className="os-brand" title="返回 OS 主控台" onClick={() => navigate('home')}>
      <Icon name="drone" size={25} /><strong>UMP · 无人机集群操作系统</strong>
    </button>
    <nav aria-label="OS 模块" className="os-nav">
      {(Object.keys(viewLabels) as OsView[]).map(key =>
        <button key={key} aria-current={key === view ? 'page' : undefined} onClick={() => navigate(key)}>{viewLabels[key]}</button>)}
    </nav>
    <div className="os-indicators">
      <span>{clockLabel(clock)}</span>
      <span>已激活 <b>{activated}</b> / 已接入 <b>{connected}</b></span>
      {running && <button className="os-active-run" onClick={() => navigate('mission')}>任务运行中 · {statusLabel(state)}</button>}
      <button aria-label="切换配色" onClick={toggleTheme}>{theme === 'dark' ? '浅色' : '深色'}</button>
    </div>
  </header>;
}
