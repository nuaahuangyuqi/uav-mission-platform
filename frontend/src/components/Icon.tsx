const paths = {
  drone: 'M7 7l10 10M17 7L7 17M4.5 7a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm15 0a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm-15 15a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm15 0a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z',
  config: 'M8 5H5v16h14V5h-3M8 3h8v4H8zM8 11h8m-8 4h8',
  map: 'm3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3V6Zm6-3v15m6-12v15',
  locate: 'M12 2v4m0 12v4M2 12h4m12 0h4m-3 0a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-5 0a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z',
  focus: 'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5',
  draw: 'm4 15 11-11 5 5L9 20l-5 1 0-6Zm9-9 5 5',
  layers: 'm12 3 10 5-10 5L2 8l10-5ZM2 12l10 5 10-5M2 16l10 5 10-5',
  plus: 'M12 5v14M5 12h14',
  minus: 'M5 12h14',
  home: 'm3 10 9-7 9 7m-3-2v12H6V8m4 12v-6h4v6',
  grid: 'M4 4h16v16H4zM4 12h16m-8-8v16',
  monitor: 'M2 12h5l3-7 4 14 3-7h5',
  camera: 'M3 7h4l2-3h6l2 3h4v13H3zM16 13a4 4 0 1 1-8 0 4 4 0 0 1 8 0z',
  timeline: 'M4 6h16M4 12h9m-9 6h14M8 3v6m8 6v6',
  target: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 5a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z',
  pin: 'M12 22s7-6 7-13A7 7 0 0 0 5 9c0 7 7 13 7 13Zm0-10a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z',
  play: 'm8 4 12 8-12 8V4Z',
  pause: 'M9 5v14m6-14v14',
} as const;

export default function Icon({ name, size = 16 }: { name: keyof typeof paths; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]} /></svg>;
}
