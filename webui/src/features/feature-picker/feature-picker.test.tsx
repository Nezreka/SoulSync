/**
 * #1909: the "Make SoulSync yours" picker. Each switch saves on its own, a
 * failed save puts the switch back, presets save in one go, and nobody gets
 * a switch for a page they can't open.
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { installFeatures } from '@/shell/features';
import { HttpResponse, http, server } from '@/test/msw';

import { FeaturePicker, reachable } from './feature-picker';

const FEATURES = [
  { id: 'discover', label: 'Discover', desc: 'Picks.', group: 'music', pages: ['discover'] },
  {
    id: 'charts',
    label: 'Charts',
    desc: 'Top songs.',
    group: 'music',
    pages: ['charts'],
    parent: 'discover',
  },
  { id: 'music_videos', label: 'Music videos', desc: 'Videos.', group: 'music', pages: [] },
  { id: 'podcasts', label: 'Podcasts', desc: 'Shows.', group: 'more', pages: ['podcasts'] },
  { id: 'video', label: 'Movies & TV', desc: 'Video.', group: 'more', pages: ['video-dashboard'] },
  { id: 'tools', label: 'Tools', desc: 'Repair.', group: 'advanced', pages: ['tools'] },
  {
    id: 'video_calendar',
    label: 'Calendar',
    desc: 'Dates.',
    group: 'video',
    pages: ['video-calendar'],
  },
];
const SIMPLE = ['music_videos', 'podcasts', 'video', 'tools', 'video_calendar'];

function payload(off: string[]) {
  return {
    success: true,
    features: FEATURES,
    groups: [
      { id: 'music', label: 'Music' },
      { id: 'more', label: 'More than music' },
      { id: 'video', label: 'Movies & TV' },
      { id: 'advanced', label: 'For tinkerers' },
    ],
    presets: [
      { id: 'full', label: 'Everything', desc: 'All of it.', off: [] },
      { id: 'simple', label: 'Simple', desc: 'Less.', off: SIMPLE },
    ],
    off,
    preset: 'custom',
    hidden_pages: FEATURES.filter((f) => off.includes(f.id)).flatMap((f) => f.pages),
  };
}

type G = { isPageAllowed?: unknown; profileAllowedSides?: unknown };
let posts: unknown[] = [];
let stored: string[] = [];

beforeEach(() => {
  posts = [];
  stored = [];
  localStorage.clear();
  document.body.innerHTML =
    '<nav class="sidebar-nav"><a class="nav-button" data-page="podcasts"></a></nav>';
  server.use(
    http.get('*/api/profiles/me/features', () => HttpResponse.json(payload(stored))),
    http.post('*/api/profiles/me/features', async ({ request }) => {
      const body = (await request.json()) as { off?: string[]; preset?: string };
      posts.push(body);
      stored = body.preset === 'simple' ? SIMPLE : body.preset === 'full' ? [] : (body.off ?? []);
      return HttpResponse.json(payload(stored));
    }),
  );
  installFeatures();
  // a locked case below leaves the shell locked; every case starts unlocked
  return window.SoulSyncFeatures?.load().then(() => undefined);
});

afterEach(() => {
  delete (window as G).isPageAllowed;
  delete (window as G).profileAllowedSides;
});

async function openPicker() {
  render(<FeaturePicker />);
  await act(async () => window.openFeaturePicker?.());
  await screen.findByText('Make SoulSync yours');
  await screen.findByText('Podcasts');
}

const switchFor = (name: string) => screen.getByRole('switch', { name });

describe('the feature picker', () => {
  it('lists every feature as on for a fresh profile', async () => {
    await openPicker();
    for (const f of FEATURES) expect(switchFor(f.label)).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByRole('radio', { name: /Everything/ })).toHaveAttribute(
      'aria-checked',
      'true',
    );
  });

  it('a switch saves on its own and the sidebar follows', async () => {
    await openPicker();
    fireEvent.click(switchFor('Podcasts'));
    await waitFor(() => expect(posts).toEqual([{ off: ['podcasts'] }]));
    await waitFor(() =>
      expect(
        document.querySelector('[data-page="podcasts"]')!.classList.contains('nav-feature-hidden'),
      ).toBe(true),
    );
    expect(switchFor('Podcasts')).toHaveAttribute('aria-checked', 'false');
  });

  it('a preset saves in one go and lights up', async () => {
    await openPicker();
    fireEvent.click(screen.getByRole('radio', { name: /Simple/ }));
    await waitFor(() => expect(posts).toEqual([{ preset: 'simple' }]));
    await waitFor(() =>
      expect(screen.getByRole('radio', { name: /Simple/ })).toHaveAttribute('aria-checked', 'true'),
    );
    expect(switchFor('Discover')).toHaveAttribute('aria-checked', 'true');
    expect(switchFor('Tools')).toHaveAttribute('aria-checked', 'false');
  });

  it('a failed save puts the switch back and says so', async () => {
    await openPicker();
    server.use(
      http.post('*/api/profiles/me/features', () =>
        HttpResponse.json({ success: false, error: 'nope' }, { status: 500 }),
      ),
    );
    fireEvent.click(switchFor('Tools'));
    await screen.findByText(/didn't save/);
    expect(switchFor('Tools')).toHaveAttribute('aria-checked', 'true');
  });

  it('offers charts only while discover is on, it lives under discover', async () => {
    await openPicker();
    expect(switchFor('Charts')).toBeInTheDocument();
    fireEvent.click(switchFor('Discover'));
    await waitFor(() => expect(screen.queryByRole('switch', { name: 'Charts' })).toBeNull());
    fireEvent.click(switchFor('Discover'));
    await screen.findByRole('switch', { name: 'Charts' });
  });

  it("offers the video side's own switches only while the side is on", async () => {
    await openPicker();
    expect(switchFor('Calendar')).toBeInTheDocument();
    fireEvent.click(switchFor('Movies & TV'));
    await waitFor(() => expect(screen.queryByRole('switch', { name: 'Calendar' })).toBeNull());
    fireEvent.click(switchFor('Movies & TV'));
    await screen.findByRole('switch', { name: 'Calendar' });
  });

  it('skips what the profile cannot open anyway', async () => {
    (window as G).isPageAllowed = (page: string) => page !== 'tools';
    (window as G).profileAllowedSides = () => 'music';
    await openPicker();
    expect(screen.queryByRole('switch', { name: 'Tools' })).toBeNull();
    expect(screen.queryByRole('switch', { name: 'Movies & TV' })).toBeNull();
    expect(screen.queryByRole('switch', { name: 'Calendar' })).toBeNull();
    // no pages of its own: lives inside pages they have
    expect(switchFor('Music videos')).toBeInTheDocument();
  });
});

describe('#2157: locked by an admin', () => {
  it('#2164: a stray open does nothing once the shell knows it is locked', async () => {
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json({ ...payload([]), locked: true, chosen: true }),
      ),
    );
    await window.SoulSyncFeatures?.load();
    render(<FeaturePicker />);
    await act(async () => window.openFeaturePicker?.());
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText('Make SoulSync yours')).toBeNull();
  });

  it('shows the choice read only and saves nothing', async () => {
    stored = ['podcasts'];
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json({ ...payload(stored), locked: true, chosen: true }),
      ),
    );
    await openPicker();
    await screen.findByText(/An admin set what this profile shows/);
    expect(switchFor('Podcasts')).toHaveAttribute('aria-checked', 'false');
    for (const f of FEATURES) expect(switchFor(f.label)).toHaveAttribute('data-disabled');
    expect(screen.getByRole('radio', { name: /Simple/ })).toBeDisabled();
    fireEvent.click(switchFor('Tools'));
    fireEvent.click(screen.getByRole('radio', { name: /Simple/ }));
    await new Promise((r) => setTimeout(r, 20));
    expect(posts).toEqual([]);
    expect(screen.queryByRole('button', { name: 'Reset to default' })).toBeNull();
    expect(screen.getByText(/Set by an admin/)).toBeInTheDocument();
  });

  it('reset goes back to the default, and hides once it follows it', async () => {
    stored = ['tools'];
    let following = false;
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json({ ...payload(stored), follows_default: following }),
      ),
      http.post('*/api/profiles/me/features', async ({ request }) => {
        posts.push(await request.json());
        stored = ['podcasts'];
        following = true;
        return HttpResponse.json({ ...payload(stored), follows_default: true });
      }),
    );
    await openPicker();
    fireEvent.click(await screen.findByRole('button', { name: 'Reset to default' }));
    await waitFor(() => expect(posts).toEqual([{ reset: true }]));
    await waitFor(() => expect(switchFor('Podcasts')).toHaveAttribute('aria-checked', 'false'));
    expect(switchFor('Tools')).toHaveAttribute('aria-checked', 'true');
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Reset to default' })).toBeNull(),
    );
  });

  it("the server's list of switches wins", async () => {
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json({ ...payload([]), offered: ['podcasts', 'tools'] }),
      ),
    );
    await openPicker();
    expect(switchFor('Tools')).toBeInTheDocument();
    expect(screen.queryByRole('switch', { name: 'Movies & TV' })).toBeNull();
    expect(screen.queryByRole('switch', { name: 'Discover' })).toBeNull();
  });
});

describe('reachable', () => {
  const f = (pages: string[], id = 'x') => ({ id, label: '', desc: '', group: '', pages });
  it('needs one page the profile may open', () => {
    const g = { isPageAllowed: (p: string) => p === 'b' };
    expect(reachable(f(['a', 'b']), g)).toBe(true);
    expect(reachable(f(['a']), g)).toBe(false);
    expect(reachable(f([]), g)).toBe(true);
  });
  it('drops the video side for a music-only profile', () => {
    expect(reachable(f(['video-dashboard'], 'video'), { profileAllowedSides: () => 'music' })).toBe(
      false,
    );
    expect(reachable(f(['video-dashboard'], 'video'), { profileAllowedSides: () => 'both' })).toBe(
      true,
    );
  });
  it('never offers a video-only profile its only side (#2157)', () => {
    expect(reachable(f(['video-dashboard'], 'video'), { profileAllowedSides: () => 'video' })).toBe(
      false,
    );
  });
});

describe('pausing what nobody uses (admins)', () => {
  function adminServer(everyoneHid: boolean) {
    const bgPosts: unknown[] = [];
    let paused = false;
    const withBg = (off: string[]) => ({
      ...payload(off),
      background: {
        podcasts: { paused, everyone_hid: everyoneHid },
        audiobooks: { paused: false, everyone_hid: false },
      },
    });
    server.use(
      http.get('*/api/profiles/me/features', () => HttpResponse.json(withBg(['podcasts']))),
      http.post('*/api/profiles/me/features/background', async ({ request }) => {
        const body = (await request.json()) as { paused: boolean };
        bgPosts.push(body);
        paused = body.paused;
        return HttpResponse.json({ success: true, background: withBg(['podcasts']).background });
      }),
    );
    return bgPosts;
  }

  it('offers the pause once every profile hid the part', async () => {
    const posts = adminServer(true);
    await openPicker();
    const pause = await screen.findByRole('switch', { name: /Also pause its background jobs/ });
    expect(pause).toHaveAttribute('aria-checked', 'false');
    fireEvent.click(pause);
    await waitFor(() => expect(posts).toEqual([{ feature: 'podcasts', paused: true }]));
    await waitFor(() => expect(pause).toHaveAttribute('aria-checked', 'true'));
  });

  it('says why not when someone else still uses it', async () => {
    adminServer(false);
    await openPicker();
    await screen.findByText(/Other profiles still use podcasts/);
    expect(screen.queryByRole('switch', { name: /Also pause/ })).toBeNull();
  });

  it('a profile without the admin view sees neither', async () => {
    await openPicker();
    fireEvent.click(switchFor('Podcasts'));
    await waitFor(() => expect(posts).toEqual([{ off: ['podcasts'] }]));
    expect(screen.queryByText(/background jobs/)).toBeNull();
  });
});
