/** Album order: the same music sources, in an order whole albums take */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  createSettingsStore,
  type SettingsPayload,
  type SettingsStore,
} from '../../settings-store';
import {
  AlbumOrder,
  albumLead,
  albumOrderOf,
  startingAlbumOrder,
  wholeAlbumSources,
} from './album-order';

const plugins = vi.hoisted(() => ({ list: [] as unknown[] }));
vi.mock('../plugins/api', () => ({
  getPlugins: async () => ({ ok: true, data: { plugins: plugins.list } }),
}));

const MUSIC = ['soulseek', 'deezer_dl', 'torrent', 'youtube', 'tidal'];
const WHOLE = wholeAlbumSources(false);

describe('the order the server runs', () => {
  // the same cases as tests/downloads/test_album_source_order.py
  it.each([
    [[], MUSIC],
    [
      ['soulseek', 'torrent'],
      ['soulseek', 'torrent', 'deezer_dl', 'youtube', 'tidal'],
    ],
    [
      ['TORRENT', ' soulseek '],
      ['torrent', 'soulseek', 'deezer_dl', 'youtube', 'tidal'],
    ],
    [
      ['deezer', 'torrent'],
      ['deezer_dl', 'torrent', 'soulseek', 'youtube', 'tidal'],
    ],
    [
      ['usenet', 'qobuz', 'torrent'],
      ['torrent', 'soulseek', 'deezer_dl', 'youtube', 'tidal'],
    ],
    [
      ['torrent', 'torrent', 'soulseek'],
      ['torrent', 'soulseek', 'deezer_dl', 'youtube', 'tidal'],
    ],
  ])('%j over the music order', (saved, expected) => {
    expect(albumOrderOf(MUSIC, saved)).toEqual(expected);
  });

  it('takes the whole-album sources at the top', () => {
    expect(albumLead(MUSIC, WHOLE)).toEqual(['soulseek']);
    expect(albumLead(['soulseek', 'torrent', 'deezer_dl'], WHOLE)).toEqual(['soulseek', 'torrent']);
    expect(albumLead(['deezer_dl', 'soulseek'], WHOLE)).toEqual([]);
    expect(albumLead(['youtube', 'soulseek'], wholeAlbumSources(true))).toEqual([
      'youtube',
      'soulseek',
    ]);
  });

  it('starts with the whole-album sources first', () => {
    expect(startingAlbumOrder(MUSIC, WHOLE)).toEqual([
      'soulseek',
      'torrent',
      'deezer_dl',
      'youtube',
      'tidal',
    ]);
  });
});

describe('Album order', () => {
  let store: SettingsStore;
  let posted: SettingsPayload[];

  beforeEach(() => {
    const sink: SettingsPayload[] = [];
    posted = sink;
    store = createSettingsStore({
      post: (body) => {
        sink.push(structuredClone(body));
        return Promise.resolve({ success: true });
      },
      delay: 0,
    });
  });

  const plan = () => document.querySelector('[data-album-plan]')!.textContent;

  it('says what an album does today, and turning it on puts torrent beside soulseek', async () => {
    store.hydrate({ download_source: { mode: 'hybrid', hybrid_order: MUSIC } });
    render(<AlbumOrder store={store} music={MUSIC} />);
    expect(plan()).toContain('tries Soulseek for the whole album first');
    const own = screen.getByRole('switch', { name: 'Albums use their own order' });
    expect(own).not.toBeChecked();
    await act(async () => {
      fireEvent.click(own);
    });
    expect(store.getState().settings.download_source).toMatchObject({
      album_hybrid_order: ['soulseek', 'torrent', 'deezer_dl', 'youtube', 'tidal'],
      hybrid_order: MUSIC, // singles keep theirs
    });
    expect(plan()).toContain('tries Soulseek and Torrent for the whole album first');
    expect(screen.getByRole('list', { name: 'Download order for albums' })).toBeInTheDocument();
    await act(async () => {
      await new Promise((r) => setTimeout(r, 5));
    });
    const saved = posted.at(-1)?.download_source as Record<string, unknown>;
    expect(saved.album_hybrid_order).toEqual([
      'soulseek',
      'torrent',
      'deezer_dl',
      'youtube',
      'tidal',
    ]);
  });

  it('turning it off goes back to the music order', async () => {
    store.hydrate({
      download_source: { mode: 'hybrid', hybrid_order: MUSIC, album_hybrid_order: ['torrent'] },
    });
    render(<AlbumOrder store={store} music={MUSIC} />);
    expect(plan()).toContain('tries Torrent and Soulseek');
    await act(async () => {
      fireEvent.click(screen.getByRole('switch', { name: 'Albums use their own order' }));
    });
    expect(
      (store.getState().settings.download_source as Record<string, unknown>).album_hybrid_order,
    ).toEqual([]);
    expect(plan()).toContain('tries Soulseek for the whole album first');
  });

  it('says so when nothing at the top fetches whole albums', () => {
    const order = ['deezer_dl', 'soulseek'];
    store.hydrate({ download_source: { mode: 'hybrid', hybrid_order: order } });
    render(<AlbumOrder store={store} music={order} />);
    expect(plan()).toContain('albums download track by track');
  });

  it('counts plugins in once one of them fetches whole albums', async () => {
    const order = ['plugin', 'deezer_dl'];
    const takes = { is_on: true, wants: [{ what: 'can:albums', text: '', allowed: true }] };
    store.hydrate({ download_source: { mode: 'hybrid', hybrid_order: order } });
    plugins.list = [{ ...takes, is_on: false }];
    const first = render(<AlbumOrder store={store} music={order} />);
    await act(async () => undefined);
    expect(plan()).toContain('albums download track by track');
    first.unmount();
    plugins.list = [takes];
    render(<AlbumOrder store={store} music={order} />);
    await act(async () => undefined);
    expect(plan()).toContain('tries Plugins for the whole album first');
  });

  it('is not shown with one source', () => {
    store.hydrate({ download_source: { mode: 'soulseek' } });
    const { container } = render(<AlbumOrder store={store} music={['soulseek']} />);
    expect(container).toBeEmptyDOMElement();
  });
});
