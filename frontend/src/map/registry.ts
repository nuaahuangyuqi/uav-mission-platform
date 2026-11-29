import type { IMapEngine, MapEngineCallbacks, MapSceneSnapshot } from './types';

export class MapEngineRegistry {
  private factories = new Map<string, () => IMapEngine>();
  private snapshot?: MapSceneSnapshot;
  active?: IMapEngine;

  register(id: string, factory: () => IMapEngine) { this.factories.set(id, factory); }

  switchTo(id: string, host: HTMLElement, callbacks: MapEngineCallbacks) {
    const engine = this.factories.get(id)?.();
    if (!engine) throw new Error('地图引擎不可用');
    this.unmount();
    try {
      engine.mount(host, callbacks);
      if (this.snapshot) engine.render(this.snapshot);
      this.active = engine;
    } catch (error) {
      engine.unmount();
      host.replaceChildren();
      throw error;
    }
    return engine;
  }

  render(snapshot: MapSceneSnapshot) {
    this.snapshot = snapshot;
    this.active?.render(snapshot);
  }

  unmount() { this.active?.unmount(); this.active = undefined; }
}
