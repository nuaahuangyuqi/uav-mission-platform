import type { FleetEntry } from '../types';
import type { OsView } from './OsHeader';
import { viewLabels } from './OsHeader';
import { statusLabel } from '../utils/labels';
import Icon from './Icon';

export default function HomePortal({ fleet, site, runState, navigate, error }: {
  fleet: FleetEntry[]; site: string; runState: string; navigate: (view: OsView) => void; error: string;
}) {
  const active = fleet.filter(entry => entry.activated);
  const available = active.filter(entry => entry.connection_status === 'CONNECTED' && entry.display_status !== 'FAULT');
  const cards = [
    { view: 'fleet', icon: 'layers', summary: '已接入 ' + fleet.length + ' 架 · 待认证 ' +
      fleet.filter(entry => entry.auth_status === 'PENDING').length + ' 架 · 已激活 ' + active.length + ' 架' },
    { view: 'control', icon: 'drone', summary: '可用已激活无人机 ' + available.length + ' 架 · 地图打点 / 虚拟遥控' },
    { view: 'mission', icon: 'map', summary: site + ' · ' + statusLabel(runState) },
  ] as const;
  return <main className="os-home">
    <section className="os-home-main">
      <h1>OS 主控台</h1>
      {error && <p role="status" className="danger-text">{error}</p>}
      <div className="os-cards">
        {cards.map(card => <button className="os-card" key={card.view} onClick={() => navigate(card.view)}>
          <span className="os-card-icon"><Icon name={card.icon} size={26} /></span>
          <strong>{viewLabels[card.view]}</strong><span>{card.summary}</span><span className="os-card-arrow" aria-hidden>↗</span>
        </button>)}
      </div>
    </section>
    <section className="os-roadmap" aria-label="规划建设中的模块">
      <h2>规划建设中 <small>敬请期待</small></h2>
      <ul>{['集群通信', '算力调度', '数字孪生', '无人机安全', '数据管理'].map(label => <li key={label}>{label}</li>)}</ul>
    </section>
  </main>;
}
