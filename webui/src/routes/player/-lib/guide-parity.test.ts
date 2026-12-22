/**
 * the server schedules the guide for the tv and phone apps
 * (core/player/guide, a port of this guide's TypeScript). this runs the
 * TypeScript on a set of inputs and writes every channel's programs, so the
 * python test (tests/player/guide/test_parity.py) can check the port airs
 * the very same thing at the very same minute.
 *
 * GUIDE_PARITY_IN / GUIDE_PARITY_OUT point it at real inputs (gathered
 * from a server) for a full check; without them it runs the committed
 * fixture and compares with its committed result.
 */

import { readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { SavedChannel } from './channels';

import { decodeCatalog } from './catalog';
import { applyLineup, channelArt, marathonItems, marathonSeasons, type FullShow } from './channels';
import { guideChannelList, scheduledChannels } from './guide-assembly';
import { sharedCommercials } from './guide-schedule';
import { programsInWindow, setGuideClock } from './schedule';

// the same names as core/player/guide/assembly.py
const PLAYLIST_CHANNELS = 8;

interface ParityInputs {
  now: number;
  from: number;
  to: number;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  inputs: any;
}

const albumArt = (id: number | string) => `/api/library/v2/artwork/album/${id}?size=thumb`;

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function runGuide({ now, from, to, inputs }: ParityInputs): any {
  vi.setSystemTime(now);
  setGuideClock(inputs.clock);
  const catalog = decodeCatalog(inputs.catalog_wire ?? {});
  const today = Math.floor(now / 86_400_000) * 86_400_000;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const musicPool = (inputs.music_pool ?? []).map((song: any) => ({
    id: song.id,
    title: song.title,
    artist: song.artist_name,
    seconds: song.duration ? song.duration / 1000 : null,
    href: song.album_id ? `/player/music/album/${song.album_id}` : undefined,
    art: song.album_id ? albumArt(song.album_id) : null,
  }));
  const made: SavedChannel[] = inputs.made_list ?? [];
  const marathons = new Map<number, FullShow>();
  for (const [id, raw] of Object.entries(inputs.shows ?? {})) {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const show: any = (raw as any).display_title
      ? { ...(raw as any), title: (raw as any).display_title }
      : raw;
    marathons.set(Number(id), {
      title: show.title,
      episodes: marathonItems(show),
      seasons: marathonSeasons(show),
    });
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const people: Record<string, any> = inputs.people ?? {};
  const peopleFor = (spec: SavedChannel['spec']) => {
    const all = (spec.people ?? []).map((p) => people[String(p.id)]);
    if (!all.length || all.some((x) => !x)) return null;
    return {
      movies: new Set<number>(all.flatMap((x) => x.movies)),
      shows: new Set<number>(all.flatMap((x) => x.shows)),
    };
  };
  const all = guideChannelList({
    catalog,
    studioCollections: inputs.collections ?? [],
    musicPool,
    playlists: (inputs.playlists ?? []).slice(0, PLAYLIST_CHANNELS),
    seasons: inputs.seasons ?? [],
    musicChannels: inputs.music_channels ?? [],
    made,
    marathons,
    peopleFor,
    today,
    albumArt,
  });
  const lined = applyLineup(all, inputs.lineup ?? []);
  const channels = scheduledChannels(
    lined,
    today,
    sharedCommercials(inputs.commercials),
    inputs.premieres ?? [],
  );
  return channels.map((c) => ({
    id: c.id,
    number: c.number,
    name: c.name,
    kind: c.kind,
    blurb: c.blurb,
    music: !!c.music,
    ordered: !!c.ordered,
    art: channelArt(c),
    programs: programsInWindow(c.id, c.pool, from, to, { ...c.schedule, ordered: c.ordered }).map(
      (p) => [p.start, p.end, p.key, p.title, p.subtitle ?? null, p.art ?? null, !!p.premiere],
    ),
  }));
}

describe('the guide the server schedules is the guide this page schedules', () => {
  afterEach(() => {
    vi.useRealTimers();
    setGuideClock(null);
  });

  it('writes every program for the given inputs', () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    const input = process.env.GUIDE_PARITY_IN;
    const fixture = path.resolve(
      import.meta.dirname,
      '../../../../../tests/player/guide/fixture.json',
    );
    const parity: ParityInputs = JSON.parse(readFileSync(input || fixture, 'utf-8'));
    const out = runGuide(parity);
    if (process.env.GUIDE_PARITY_OUT) {
      writeFileSync(process.env.GUIDE_PARITY_OUT, JSON.stringify(out));
      return;
    }
    const expected = JSON.parse(
      readFileSync(fixture.replace('fixture.json', 'expected.json'), 'utf-8'),
    );
    expect(out).toEqual(expected);
  });
});
