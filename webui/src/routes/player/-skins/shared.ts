/** the looks people on this server share (api/player.py) */

import { apiClient, readJson } from '@/app/api-client';

import { idFor, SHELF } from './shelf';
import { type Skin, takeSkin } from './skin';
import { same } from './store';

export interface SharedSkin {
  /** its name there. the skin may have another one here */
  id: string;
  skin: Skin;
  yours: boolean;
}

interface Row {
  skin?: unknown;
  yours?: boolean;
  profile?: { name?: string } | null;
}

/** the newest first. one made for a newer soulsync is left out */
export async function sharedSkins(signal?: AbortSignal): Promise<SharedSkin[]> {
  const body = await readJson<{ skins?: Row[] }>(apiClient.get('player/skins', { signal }));
  const out: SharedSkin[] = [];
  for (const row of body.skins ?? []) {
    const skin = takeSkin(row.skin);
    if (!skin || typeof skin === 'string') continue;
    const by = row.yours ? 'You' : (row.profile?.name ?? '').slice(0, 40) || 'somebody here';
    out.push({ id: skin.id, skin: { ...skin, by }, yours: !!row.yours });
  }
  return out;
}

export const shareSkin = (skin: Skin): Promise<unknown> =>
  readJson(apiClient.put(`player/skins/${encodeURIComponent(skin.id)}`, { json: skin }));

/** whoever took it keeps their copy */
export const unshareSkin = (id: string): Promise<unknown> =>
  readJson(apiClient.delete(`player/skins/${encodeURIComponent(id)}`));

/** what people share and isn't here yet, each under an id nothing here has */
export function offered(own: readonly Skin[], shared: readonly SharedSkin[]): SharedSkin[] {
  const taken = new Set([...SHELF, ...own].map((s) => s.id));
  return shared
    .filter((s) => !own.some((o) => same(o, s.skin) || (s.yours && o.id === s.id)))
    .map((s) => {
      const id = taken.has(s.skin.id) ? idFor(s.skin.name, taken) : s.skin.id;
      taken.add(id);
      return { ...s, skin: { ...s.skin, id } };
    });
}
