import type { Entry, PlexCollection } from './analysis';

/** where the comparison left a definition. in: found, or confirmed. check: the
 *  title fits and it's yours to confirm. absent: compared, and not there. the
 *  others weren't compared at all, which says nothing about Plex */
export type Group = 'in' | 'check' | 'absent' | 'several' | 'title' | 'unmapped';
export interface Match {
  status: string;
  group?: Group;
  hit?: PlexCollection;
}
/** someone's own answer: a Plex collection's id, or NONE for "it isn't there" */
export const NONE = 'none';

export function match(
  entry: Entry,
  collections: PlexCollection[] | null,
  section = entry.library,
  answer?: string,
): Match {
  if (entry.kind !== 'collections' || entry.state !== 'Referenced')
    return { status: 'Inventory only' };
  if (!collections) return { status: section ? 'Not compared' : 'Unmapped' };
  if (!section || section === '[redacted]') return { status: 'Unmapped', group: 'unmapped' };
  const here = collections.filter((c) => c.section === section && c.server_id);
  if (answer === NONE) return { status: 'Not in Plex, you said', group: 'absent' };
  const chosen = answer && here.find((c) => c.server_id === answer);
  if (chosen) return { status: 'Confirmed match', group: 'in', hit: chosen };
  if (entry.name === '[redacted]' || !entry.matchable)
    return { status: 'Title not known', group: 'title' };
  const hits = here.filter((c) => c.name === entry.name);
  if (hits.length !== 1)
    return hits.length
      ? { status: 'Ambiguous', group: 'several' }
      : { status: 'No exact match', group: 'absent' };
  const hit = hits[0];
  if (entry.confirm) return { status: 'Possible match', group: 'check', hit };
  return {
    status: hit.managed ? 'Already managed' : hit.smart ? 'Smart collection' : 'Exact match',
    group: 'in',
    hit,
  };
}
