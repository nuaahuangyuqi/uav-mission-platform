import { useRef } from 'react';
import type { PointerEvent, ReactNode } from 'react';

export type PanelState = { open: boolean; folded: boolean; z: number; x?: number; y?: number };
export type Dock = 'left' | 'right' | 'bottom' | 'camera';

export default function FloatingPanel({ title, icon, dock, panel, safeTop, onChange, onRaise, children }: {
  title: string; icon: ReactNode; dock: Dock; panel: PanelState; safeTop: number;
  onChange: (values: Partial<PanelState>) => void; onRaise: () => void; children: ReactNode;
}) {
  const ref = useRef<HTMLElement>(null);
  const drag = useRef<{ dx: number; dy: number }>();
  if (!panel.open) return null;
  const limit = (value: number, min: number, max: number) => Math.max(min, Math.min(value, max));
  function start(event: PointerEvent<HTMLElement>) {
    if (event.button !== 0 || (event.target as Element).closest('button')) return;
    const box = ref.current!.getBoundingClientRect();
    drag.current = { dx: event.clientX - box.left, dy: event.clientY - box.top };
    event.currentTarget.setPointerCapture(event.pointerId);
  }
  function move(event: PointerEvent<HTMLElement>) {
    if (!drag.current || !ref.current) return;
    const { width, height } = ref.current.getBoundingClientRect();
    const bounds = ref.current.parentElement!.getBoundingClientRect();
    onChange({
      x: limit(event.clientX - bounds.left - drag.current.dx, 8, bounds.width - width - 8),
      y: limit(event.clientY - bounds.top - drag.current.dy, safeTop, bounds.height - height - 36),
    });
  }
  const workspace = ref.current?.parentElement;
  const position = panel.x === undefined ? {} : {
    left: limit(panel.x, 8, (workspace?.clientWidth ?? innerWidth) - (ref.current?.offsetWidth ?? 300) - 8),
    top: limit(panel.y ?? safeTop, safeTop, (workspace?.clientHeight ?? innerHeight) - (ref.current?.offsetHeight ?? 45) - 36),
    right: 'auto', bottom: 'auto', transform: 'none',
  };
  return <section ref={ref} className={'floating-panel dock-' + dock + (panel.folded ? ' folded' : '')}
    aria-label={title} style={{ zIndex: panel.z, ...position }} onPointerDown={onRaise}>
    <header className="panel-head" onPointerDown={start} onPointerMove={move}
      onLostPointerCapture={() => { drag.current = undefined; }}>
      <strong>{icon}{title}</strong>
      <div className="panel-actions">
        <button type="button" title={(panel.folded ? '展开' : '折叠') + title} aria-expanded={!panel.folded}
          onClick={() => onChange({ folded: !panel.folded })}>{panel.folded ? '+' : '−'}</button>
        <button type="button" title={'关闭' + title} onClick={() => onChange({ open: false })}>×</button>
      </div>
    </header>
    {!panel.folded && <div className="panel-content">{children}</div>}
  </section>;
}
