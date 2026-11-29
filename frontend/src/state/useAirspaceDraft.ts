import { useState } from 'react';
import type { ExternalMap, Frame } from '../types';

export function useAirspaceDraft(active: ExternalMap | null) {
  const [saved, setSaved] = useState<{ baseId: string; id: string; name: string; frame: Frame }>();
  const draft = saved?.baseId === active?.map_id ? saved : undefined;

  function edit(change: (frame: Frame) => Frame) {
    if (!active) return;
    const { map_id: baseId, name, frame } = active;
    const id = baseId + '-' + crypto.randomUUID().slice(0, 8);
    setSaved(previous => previous?.baseId === baseId
      ? { ...previous, frame: change(previous.frame) }
      : { baseId, id, name: name + ' 修订', frame: change(frame) });
  }

  return {
    draft, edit,
    rename: (name: string) => setSaved(previous => previous && { ...previous, name }),
    discard: () => setSaved(undefined),
  };
}
