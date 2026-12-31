/**
 * the artist list opens the way you left it (#2107): its view, sort and
 * filters, kept per profile. the route reads it before the page's own code
 * is there.
 */

/** the artist list's own params: what "the way you left it" means */
export const INDEX_PARAMS = [
  'view',
  'sort',
  'dir',
  'monitored',
  'letter',
  'source',
  'quality',
  'review',
  'completion',
  'missingMin',
  'missingMax',
  'pctMin',
  'pctMax',
  'credit',
] as const;

const INDEX_KEY = 'soulsync:library-index';

/** the index params that differ from a fresh list, for the next visit */
export function indexParamsOf(search: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const key of INDEX_PARAMS) {
    const value = search[key];
    if (value === undefined || value === '' || value === null) continue;
    if (key === 'view' && value === 'cards') continue;
    if (key === 'sort' && value === 'name') continue;
    if ((key === 'monitored' || key === 'letter') && value === 'all') continue;
    out[key] = value;
  }
  return out;
}

export function rememberIndex(
  profileId: number | null | undefined,
  search: Record<string, unknown>,
) {
  try {
    window.localStorage.setItem(
      `${INDEX_KEY}:${profileId ?? 0}`,
      JSON.stringify(indexParamsOf(search)),
    );
  } catch {
    /* private mode */
  }
}

export function recallIndex(profileId: number | null | undefined): Record<string, unknown> | null {
  try {
    const raw = window.localStorage.getItem(`${INDEX_KEY}:${profileId ?? 0}`);
    const parsed = raw ? (JSON.parse(raw) as unknown) : null;
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}
