import { useEffect, useRef } from 'react';
import { CesiumMapEngine } from './engines/CesiumMapEngine';
import { FlatEnuCanvasEngine } from './engines/FlatEnuCanvasEngine';
import { MapEngineRegistry } from './registry';
import type { Basemap, MapEngineCallbacks, MapSceneSnapshot, ViewMode } from './types';

export const engines = [
  { id: 'cesium-3d', label: 'Cesium 3D 地球', create: () => new CesiumMapEngine() },
  { id: 'flat-2d', label: '2D ENU 平面', create: () => new FlatEnuCanvasEngine() },
];
export function makeRegistry() {
  const registry = new MapEngineRegistry();
  for (const engine of engines) registry.register(engine.id, engine.create);
  return registry;
}
export default function MapSurface({ registry, engine, scene, callbacks, mode, basemap, grid, onFallback }: {
  registry: MapEngineRegistry; engine: string; scene: MapSceneSnapshot; callbacks: MapEngineCallbacks;
  mode: ViewMode; basemap: Basemap; grid: boolean; onFallback: () => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const latest = useRef(callbacks);
  latest.current = callbacks;
  const fallback = useRef(onFallback);
  fallback.current = onFallback;
  useEffect(() => {
    const div = host.current!;
    const recover = (error: unknown) => {
      console.warn('地图引擎 ' + engine + ' 加载失败', error);
      fallback.current();
    };
    try {
      div.dataset.engine = engine;
      registry.switchTo(engine, div, {
        onFailure: recover,
        onBasemapChange: (...args) => latest.current.onBasemapChange?.(...args),
        onMapClick: (...args) => latest.current.onMapClick(...args),
        onMapDblClick: () => latest.current.onMapDblClick(),
        onSelectEntity: (...args) => latest.current.onSelectEntity(...args),
        onContextMenu: (...args) => latest.current.onContextMenu(...args),
        onCameraChange: (...args) => latest.current.onCameraChange(...args),
        onCursorMove: (...args) => latest.current.onCursorMove(...args),
      });
    } catch (error) {
      if (engine === 'flat-2d') throw error;
      recover(error);
    }
    const observer = new ResizeObserver(() => registry.active?.resize());
    observer.observe(div);
    return () => { observer.disconnect(); registry.unmount(); };
  }, [engine, registry]);
  useEffect(() => { registry.render(scene); }, [registry, scene]);
  useEffect(() => {
    registry.active?.setViewMode(mode);
    registry.active?.setBasemap(basemap);
    registry.active?.setGridVisible(grid);
  }, [registry, engine, mode, basemap, grid]);
  return <div ref={host} className={'map-host tool-' + scene.tool} aria-label="任务地图" />;
}
