import { render, screen } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AwaitingVideoTitle } from '@/routes/requests/-requests.types';

import { PickQueue, pickItems } from '@/routes/requests/-ui/pick-queue';

/**
 * PR 4 (anime requests, R-D6): anime apart on the video Requests page. Rows
 * the server marks anime read 'Anime' / 'Anime episode', the Media type
 * filter has Anime and Anime episodes (TV Shows and Episodes leave anime
 * out), the header names the anime limit, and Approve's hint follows
 * anime's own approval setting. Plus R16: the nav shows the page to a member
 * who asks for anime, and the pick queue labels anime.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/video/video-requests.js'), 'utf8');
const NAV = readFileSync(resolve(process.cwd(), 'static/profile-nav.js'), 'utf8');

type Win = Window & Record<string, unknown>;
const win = window as unknown as Win;
let payload: Record<string, unknown>;

function json(data: unknown, status = 200) {
  return Promise.resolve({
    ok: status < 400,
    status,
    json: () => Promise.resolve(data),
  } as Response);
}

const row = (id: number, kind: string, title: string, anime: boolean, extra = {}) => ({
  id,
  kind,
  tmdb_id: 100 + id,
  title,
  status: 'pending',
  profile_id: 5,
  requester_name: 'Maya',
  created_at: '2026-12-09 08:00:00',
  can_decide: true,
  anime,
  ...extra,
});

beforeEach(() => {
  document.body.innerHTML =
    '<div class="vreq-page"><div class="vreq-head"><h1>Requests</h1>' +
    '<p class="vreq-sub-h"></p></div><div data-vreq-toolbar></div><div data-vreq-list></div></div>';
  payload = {
    success: true,
    requests: [
      row(1, 'show', 'Frieren', true),
      row(2, 'episode', 'Frieren S01E02', true, { season_number: 1, episode_number: 2 }),
      row(3, 'show', 'Severance', false),
      row(4, 'movie', 'Dune', false),
    ],
    acquisition: { movie: 'auto', tv: 'auto', anime: 'manual' },
    quotas: {
      tv: { kind: 'tv', limit: 5, used: 1, remaining: 4, days: 7 },
      anime: { kind: 'anime', limit: 3, used: 1, remaining: 2, days: 7 },
    },
    pending: 4,
  };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url === '/api/video/requests') return json(payload);
      if (url === '/api/video/downloads/quality/profiles') return json({ profiles: [] });
      if (url === '/api/video/requests/options') return json({ success: true, modes: {} });
      if (url === '/api/video/requests/counts') return json({ success: true, pending: 4 });
      return json(null, 404);
    }),
  );
  (globalThis as Record<string, unknown>).currentProfile = { id: 5, is_admin: false };
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(JS)();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete (globalThis as Record<string, unknown>).currentProfile;
  delete win.VideoRequests;
  delete win.SoulSyncPerms;
  delete win.SoulSyncProfileNav;
});

async function shown() {
  document.dispatchEvent(
    new CustomEvent('soulsync:video-page-shown', { detail: 'video-requests' }),
  );
  await vi.waitFor(() =>
    expect(document.querySelectorAll('[data-vreq-row]').length).toBeGreaterThan(0),
  );
}
const card = (title: string) =>
  [...document.querySelectorAll<HTMLElement>('[data-vreq-row]')].find((el) =>
    el.querySelector('.vreq-title-t')?.textContent?.startsWith(title),
  ) as HTMLElement;
const visibleTitles = () =>
  [...document.querySelectorAll('[data-vreq-row] .vreq-title-t')].map((el) => el.textContent);

describe('the video requests page', () => {
  it('labels anime rows as anime', async () => {
    await shown();
    expect(card('Frieren S01E02').querySelector('.vreq-sub')?.textContent).toBe('Anime episode');
    expect(card('Severance').querySelector('.vreq-sub')?.textContent).toBe('TV Show');
    const frieren = [...document.querySelectorAll<HTMLElement>('[data-vreq-row]')].find(
      (el) => el.querySelector('.vreq-title-t')?.textContent === 'Frieren',
    ) as HTMLElement;
    expect(frieren.querySelector('.vreq-sub')?.textContent).toBe('Anime');
  });

  it('filters anime apart from tv', async () => {
    await shown();
    const sel = document.querySelector<HTMLSelectElement>('[data-vreq-filter="kind"]')!;
    const labels = [...sel.options].map((o) => o.textContent);
    expect(labels).toEqual(['All types', 'Movies', 'TV Shows', 'Anime', 'Anime episodes']);
    sel.value = 'show';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(visibleTitles()).toEqual(['Severance']);
    const again = document.querySelector<HTMLSelectElement>('[data-vreq-filter="kind"]')!;
    again.value = 'anime';
    again.dispatchEvent(new Event('change', { bubbles: true }));
    expect(visibleTitles()).toEqual(['Frieren']);
  });

  it('names the anime limit in the header', async () => {
    await shown();
    const line = document.querySelector('.vreq-quota')?.textContent || '';
    expect(line).toContain('4 of 5 TV requests left this week');
    expect(line).toContain('2 of 3 anime requests left this week');
  });

  it('Approve follows anime’s own setting', async () => {
    (globalThis as Record<string, unknown>).currentProfile = { id: 1, is_admin: true };
    await shown();
    const hint = (title: string) =>
      card(title).querySelector('[data-vreq-approve]')?.getAttribute('title') || '';
    expect(hint('Frieren S01E02')).toBe('Approve, then pick its release');
    expect(hint('Severance')).toBe('');
  });
});

describe('the nav', () => {
  function nav(perms: { anime: boolean; modes: Record<string, string> }) {
    // the real map has more; requestsVisible reads only these
    (window as unknown as Record<string, unknown>).SoulSyncPerms = {
      live: () => true,
      get: () => ({ profileId: 5, anime: perms.anime }),
      on: () => false,
      mode: (m: string) => perms.modes[m] || 'none',
    };
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    new Function(NAV)();
    const n = win.SoulSyncProfileNav as unknown as {
      requestsVisible: (p: unknown, side: string) => boolean;
    };
    return n.requestsVisible({ id: 5, is_admin: false }, 'video');
  }

  it('shows the video Requests page to a member who asks for anime', () => {
    expect(nav({ anime: true, modes: { movies: 'none', tv: 'none', anime: 'ask' } })).toBe(true);
  });

  it('not while the anime rows don’t count', () => {
    expect(nav({ anime: false, modes: { movies: 'none', tv: 'none', anime: 'ask' } })).toBe(false);
  });
});

describe('the pick queue', () => {
  const held = (over: Partial<AwaitingVideoTitle>): AwaitingVideoTitle => ({
    id: 7,
    kind: 'show',
    tmdb_id: 209867,
    title: 'Frieren',
    approved_at: '2026-12-09 08:00:00',
    requesters: ['Maya'],
    request_ids: [7],
    seasons: [{ season_number: 1, episodes: [1, 2] }],
    downloading: false,
    ...over,
  });

  it('labels an anime title as anime', () => {
    const items = pickItems({
      music: [],
      media: [],
      video: [held({ anime: true }), held({ id: 8, title: 'Severance', anime: false })],
    });
    render(
      <PickQueue
        items={items}
        loading={false}
        failed={false}
        busy={false}
        onRetry={() => undefined}
        onPicked={() => undefined}
        onBookGrabbed={() => undefined}
        onAuto={() => undefined}
      />,
    );
    expect(screen.getByText('Anime')).toBeTruthy();
    expect(screen.getByText('Show')).toBeTruthy();
  });
});
