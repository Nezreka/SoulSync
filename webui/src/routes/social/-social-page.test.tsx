import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import type { SocialTab } from './-side';

import { managerStage } from '../player/-ui/manager-stage';
import { SocialPage } from './-social-page';

let friends = true;
let links = true;
vi.mock('@/platform/shell/my-permissions', async (load) => ({
  ...(await load<object>()),
  usePermOn: (id: string) => id === 'share.links' && links,
  usePermNotOff: () => friends,
}));
vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<object>()),
  useNavigate: () => () => {},
  Link: ({ to, children }: Record<string, never>) => <a href={to}>{children}</a>,
}));

const person = (handle: string) => ({
  profile_id: `p-${handle}`,
  handle,
  display_name: handle.toUpperCase(),
  bio: '',
  avatar_data_url: '',
  avatar_color: '#0090ff',
  source: 'metasync',
  presence: null,
  taste_match: null,
  stats_snapshot: null,
});
const FOLLOW = {
  id: 9,
  name: 'Road Songs',
  mode: 'mirror',
  origin: 'https://them.example',
  origin_fingerprint: null,
  claimed: false,
  playlist_id: 44,
  state: 'ok',
  track_count: 3,
  cover: '/api/playlist-covers/road',
  last_synced_at: Date.now() / 1000 - 3 * 3600,
  created_at: 1,
};

let overview: Record<string, unknown>;
let follows: unknown[];
let asked: string[];
beforeEach(() => {
  friends = true;
  links = true;
  asked = [];
  follows = [FOLLOW];
  overview = {
    success: true,
    profile: null,
    household: [],
    friends: [person('owl')],
    incoming: [],
    outgoing: [],
    blocked: [],
    baselines_telemetry: null,
    configured: true,
  };
  const answer = (name: string, body: () => Record<string, unknown>) => () => {
    asked.push(name);
    return HttpResponse.json({ success: true, ...body() });
  };
  server.use(
    http.get(
      '/api/social/overview',
      answer('overview', () => overview),
    ),
    http.get(
      '/api/playlist-follows',
      answer('follows', () => ({ follows })),
    ),
    http.get(
      '/api/share-links',
      answer('links', () => ({ links: [] })),
    ),
    http.get(
      '/api/link-copies',
      answer('copies', () => ({ copies: [] })),
    ),
    http.get('/api/player/playlists', () =>
      HttpResponse.json({
        success: true,
        yours: [
          { id: 1, name: 'Mine', kind: 'yours', liked: false, track_count: 4, cover_tiles: [] },
          {
            id: 2,
            name: 'Liked Songs',
            kind: 'yours',
            liked: true,
            track_count: 4,
            cover_tiles: [],
          },
          {
            id: 3,
            name: 'Lent to me',
            kind: 'yours',
            role: 'viewer',
            liked: false,
            track_count: 4,
            cover_tiles: [],
          },
        ],
        mirrored: [
          {
            id: 4,
            name: 'From Spotify',
            kind: 'mirrored',
            source: 'spotify',
            liked: false,
            track_count: 9,
            cover_tiles: [],
          },
          {
            id: 5,
            name: 'Somebody else’s',
            kind: 'mirrored',
            source: 'shared',
            liked: false,
            track_count: 9,
            cover_tiles: [],
          },
        ],
        folders: [],
      }),
    ),
  );
});

const show = (tab?: SocialTab, more: { isAdmin?: boolean; media?: 'video' | 'games' } = {}) => {
  const onTab = vi.fn();
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <SocialPage
        profileId={4}
        isAdmin={!!more.isAdmin}
        media={more.media}
        tab={tab}
        onTab={onTab}
      />
    </QueryClientProvider>,
  );
  return onTab;
};
const tabs = () => screen.getAllByRole('tab').map((x) => x.textContent?.replace(/\d+$/, ''));

describe('Social on the manager', () => {
  it('has everything the player has, and says who is waiting', async () => {
    overview = {
      ...overview,
      incoming: [{ friendship_id: 'f1', profile: { ...person('kit') } }],
    };
    show();
    expect(tabs()).toEqual(['Friends', 'Catalog', 'Following', 'Your links', 'Your profile']);
    expect(await screen.findByText('OWL')).toBeTruthy();
    expect(screen.getByText('person wants', { exact: false }).textContent).toBe(
      '1 person wants to be friends',
    );
  });

  it('a friend’s card stays in the manager, on the side it was opened from', async () => {
    show('friends', { media: 'games' });
    const card = (await screen.findByText('OWL')).closest('a');
    expect(card?.getAttribute('href')).toBe('/social/owl?media=games');
  });

  it('a profile that may not have friends or give links sees neither, and nothing is asked', async () => {
    friends = false;
    links = false;
    show('friends');
    expect(tabs()).toEqual(['Catalog', 'Following']);
    expect(screen.queryByRole('button', { name: 'Share a playlist' })).toBeNull();
    await vi.waitFor(() => expect(asked).toContain('follows'));
    expect(asked).not.toContain('overview');
    expect(asked).not.toContain('links');
  });

  it('without metasync it says so, and an admin gets the way to connect it', async () => {
    overview = { ...overview, configured: false, friends: [] };
    show('friends', { isAdmin: true });
    expect(await screen.findByText('Friends on other servers need MetaSync')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Connect MetaSync' }).getAttribute('href')).toBe(
      '/settings?tab=connections&view=metasync',
    );
  });

  it('a mirrored playlist opens on the manager, and can be checked or let go', async () => {
    const synced = vi.fn();
    server.use(
      http.post('/api/playlist-follows/9/sync', () => {
        synced();
        return HttpResponse.json({ success: true, follow: FOLLOW, problem: null });
      }),
    );
    show('following');
    const row = within((await screen.findByText('Road Songs')).closest('li')!);
    expect(row.getByText('Mirrored · 3 songs · them.example · read 3 hours ago')).toBeTruthy();
    expect(row.getByText('Open').closest('a')?.getAttribute('href')).toBe('/sync?playlist=44');
    fireEvent.click(row.getByRole('button', { name: 'Check Road Songs for changes' }));
    await vi.waitFor(() => expect(synced).toHaveBeenCalledOnce());
    expect(await screen.findByText('Road Songs is up to date.')).toBeTruthy();
    fireEvent.click(row.getByRole('button', { name: 'Stop following Road Songs' }));
    expect(await screen.findByRole('dialog', { name: 'Stop following Road Songs?' })).toBeTruthy();
  });

  it('offers your own playlists to share: not liked songs, not one lent to you, not a followed one', async () => {
    show('links');
    fireEvent.click(screen.getByRole('button', { name: 'Share a playlist' }));
    const at = within(await screen.findByRole('dialog', { name: 'Share a playlist' }));
    await at.findByText('Mine');
    expect(at.getAllByRole('listitem').map((x) => x.textContent)).toEqual([
      'MMine4 songs',
      'FFrom Spotify9 songs · Spotify',
    ]);
  });
});

describe('where its links go', () => {
  it('what the manager has a page for stays, the rest plays in the player', () => {
    const at = managerStage('video');
    expect(at.href('/player/social')).toBe('/social?media=video');
    expect(at.href('/player/social/owl?tab=profile')).toBe('/social/owl?tab=profile&media=video');
    expect(at.href('/player/music/artist/12')).toBe('/artist-detail/library/12');
    expect(at.href('/player/music/album/12')).toBe('/player/music/album/12');
    expect(at.href('/player/socialite')).toBe('/player/socialite');
    expect(managerStage().href('/player/social')).toBe('/social');
    expect(at.playlist(7, true)).toBe('/sync?mine=7');
    expect(at.playlist(7, false)).toBe('/sync?playlist=7');
  });
});
