import { describe, expect, it } from 'vitest';

import type { LibRelease } from '../-player.types';

import { pageReleases } from './music';

const rel = (id: number, origin: string, present = 0): LibRelease => ({
  id,
  title: `R${id}`,
  image_url: null,
  origin,
  tracks_present: present,
});
const all = [rel(1, 'discography'), rel(2, 'library'), rel(3, 'discography', 4)];
const ids = (list: LibRelease[]) => list.map((r) => r.id);

describe("an artist's releases (#2994)", () => {
  it('lists what is here first, then the rest', () => {
    expect(ids(pageReleases(all, { status: 'ready' }))).toEqual([2, 3, 1]);
    expect(ids(pageReleases(all, { status: 'pending' }))).toEqual([2, 3, 1]);
  });

  it('only what is here when the server says so, or is older', () => {
    expect(ids(pageReleases(all, { status: 'off' }))).toEqual([2, 3]);
    expect(ids(pageReleases(all, undefined))).toEqual([2, 3]);
  });
});
