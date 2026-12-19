import type { Entry, PlexCollection } from './analysis';
export function match(entry: Entry, collections: PlexCollection[] | null, section = entry.library) {
  if (entry.kind !== 'collections' || entry.state !== 'Referenced')
    return { status: 'Inventory only' };
  if (!section) return { status: 'Unmapped' };
  if ([section, entry.name].includes('[redacted]') || !entry.matchable)
    return { status: 'Review title' };
  if (!collections) return { status: 'Not compared' };
  const hits = collections.filter(
    (c) => c.section === section && c.name === entry.name && c.server_id,
  );
  if (hits.length !== 1) return { status: hits.length ? 'Ambiguous' : 'No exact match' };
  const hit = hits[0];
  return {
    status: hit.managed ? 'Already managed' : hit.smart ? 'Smart collection' : 'Possible match',
    id: hit.server_id,
    count: hit.count,
  };
}
