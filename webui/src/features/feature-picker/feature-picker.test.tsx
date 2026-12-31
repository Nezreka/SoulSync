/**
 * #1909: the "Make SoulSync yours" picker. Each switch saves on its own, a
 * failed save puts the switch back, presets save in one go, and nobody gets
 * a switch for a page they can't open.
 */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
  await screen.findAllByText('Podcasts');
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

describe('turning a side off for the whole server (admins)', () => {
  /** the server's switches: which sides it lists, who else uses them */
  function sideServer(state: Record<string, { off?: boolean; others?: number }>) {
    const sent: unknown[] = [];
    const body = () => ({
      background: Object.fromEntries(
        Object.entries(state).map(([id, s]) => [
          id,
          { paused: !!s.off, everyone_hid: false, off: !!s.off, others: s.others ?? 0 },
        ]),
      ),
      music_only: { on: false, fixed: false, others: 0 },
    });
    const off = () => Object.keys(state).filter((id) => state[id].off);
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json({
          ...payload([]),
          ...body(),
          sides_off: off(),
          hidden_pages: FEATURES.filter((f) => off().includes(f.id)).flatMap((f) => f.pages),
        }),
      ),
      http.post('*/api/profiles/me/features/background', async ({ request }) => {
        const asked = (await request.json()) as { side: string; on: boolean };
        sent.push(asked);
        state[asked.side] = { ...state[asked.side], off: !asked.on };
        return HttpResponse.json({ success: true, ...body() });
      }),
    );
    return sent;
  }
  const whole = () => within(screen.getByRole('region', { name: 'For the whole server' }));

  it('#3051: one switch turns a side off for everyone, and back on', async () => {
    const sent = sideServer({ video: {}, games: {}, podcasts: {} });
    await openPicker();
    // on for me too, in the list below
    expect(screen.getAllByRole('switch', { name: 'Podcasts' })).toHaveLength(2);
    fireEvent.click(whole().getByRole('switch', { name: 'Podcasts' }));
    await waitFor(() => expect(sent).toEqual([{ side: 'podcasts', on: false }]));
    await whole().findByText('Off for everyone. Nothing of it runs.');
    // gone from the menu and from my own list, its switch stays up here
    await waitFor(() =>
      expect(document.querySelector('[data-page="podcasts"]')).toHaveClass('nav-feature-hidden'),
    );
    expect(screen.getAllByRole('switch', { name: 'Podcasts' })).toHaveLength(1);
    expect(whole().getByRole('switch', { name: 'Movies & TV' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    await waitFor(() =>
      expect(whole().getByRole('switch', { name: 'Podcasts' })).not.toHaveAttribute(
        'data-disabled',
      ),
    );
    fireEvent.click(whole().getByRole('switch', { name: 'Podcasts' }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1]).toEqual({ side: 'podcasts', on: true });
    await waitFor(() =>
      expect(document.querySelector('[data-page="podcasts"]')).not.toHaveClass(
        'nav-feature-hidden',
      ),
    );
  });

  it('#3051: asks first when someone else uses it, and only when turning it off', async () => {
    const sent = sideServer({ podcasts: { others: 1 } });
    const asked: { title: string; message: string }[] = [];
    let answer = false;
    (window as { showConfirmDialog?: unknown }).showConfirmDialog = async (o: {
      title: string;
      message: string;
    }) => {
      asked.push(o);
      return answer;
    };
    try {
      await openPicker();
      const sw = () => whole().getByRole('switch', { name: 'Podcasts' });
      fireEvent.click(sw());
      await waitFor(() => expect(asked).toHaveLength(1));
      expect(asked[0].title).toBe('Turn off Podcasts for everyone?');
      expect(asked[0].message).toMatch(/^1 other profile still uses it/);
      expect(sent).toEqual([]);
      expect(sw()).toHaveAttribute('aria-checked', 'true');
      answer = true;
      fireEvent.click(sw());
      await waitFor(() => expect(sent).toHaveLength(1));
      await waitFor(() => expect(sw()).toHaveAttribute('aria-checked', 'false'));
      await waitFor(() => expect(sw()).not.toHaveAttribute('data-disabled'));
      fireEvent.click(sw());
      await waitFor(() => expect(sent).toHaveLength(2));
      expect(asked).toHaveLength(2);
    } finally {
      delete (window as { showConfirmDialog?: unknown }).showConfirmDialog;
    }
  });

  it('#3051: music has its switch too, and never offers to free its space', async () => {
    const sent = sideServer({ music: {}, video: {}, podcasts: {} });
    await openPicker();
    fireEvent.click(whole().getByRole('switch', { name: 'Music' }));
    await waitFor(() => expect(sent).toEqual([{ side: 'music', on: false }]));
    await whole().findByText('Off for everyone. Nothing of it runs.');
    expect(screen.queryByText(/free up space/i)).toBeNull();
    // the ready-made picks are music's
    expect(screen.queryByRole('radiogroup', { name: 'Start from' })).toBeNull();
  });

  it('#3051: the last one on stays on', async () => {
    const sent = sideServer({ music: { off: true }, video: {}, podcasts: { off: true } });
    await openPicker();
    const last = whole().getByRole('switch', { name: 'Movies & TV' });
    expect(last).toHaveAttribute('data-disabled');
    fireEvent.click(last);
    expect(whole().getByText('The only one on. Turn another one on first.')).toBeTruthy();
    expect(sent).toEqual([]);
  });

  it('offers free up space only once the side is off, and asks first (#2783)', async () => {
    const frees: unknown[] = [];
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json({
          ...payload(['video']),
          background: { video: { paused: true, everyone_hid: true, off: true } },
          music_only: { on: false, fixed: false, others: 0 },
        }),
      ),
      http.get('*/api/sides/video/space', () =>
        HttpResponse.json({
          success: true,
          note: '',
          total_bytes: 3 * 1024 * 1024,
          items: [
            {
              id: 'chapter_pictures',
              label: 'Chapter pictures',
              detail: 'd',
              bytes: 1048576,
              kind: 'cache',
              default: true,
            },
            {
              id: 'database',
              label: 'Video library database',
              detail: 'd',
              bytes: 2097152,
              kind: 'database',
              default: false,
            },
          ],
        }),
      ),
      http.post('*/api/sides/video/space', async ({ request }) => {
        frees.push(await request.json());
        return HttpResponse.json({
          success: true,
          freed_bytes: 3145728,
          backups: ['video_library.db.backup_1'],
          errors: [],
        });
      }),
    );
    const asked: { message: string }[] = [];
    let answer = false;
    (window as { showConfirmDialog?: unknown }).showConfirmDialog = async (o: {
      message: string;
    }) => {
      asked.push(o);
      return answer;
    };
    try {
      await openPicker();
      fireEvent.click(await screen.findByRole('button', { name: 'Free up space' }));
      const db = await screen.findByRole('checkbox', { name: /Video library database/ });
      // the database is never ticked for you
      expect(db).not.toBeChecked();
      expect(screen.getByRole('checkbox', { name: /Chapter pictures/ })).toBeChecked();
      fireEvent.click(db);
      fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
      await waitFor(() => expect(asked).toHaveLength(1));
      expect(asked[0].message).toMatch(/backup of the database is made first/);
      // said no: nothing sent
      expect(frees).toEqual([]);
      answer = true;
      fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
      await waitFor(() => expect(frees).toEqual([{ items: ['chapter_pictures', 'database'] }]));
      await screen.findByText(/Freed 3.0 MB. Backup kept: video_library.db.backup_1./);
    } finally {
      delete (window as { showConfirmDialog?: unknown }).showConfirmDialog;
    }
  });

  it('puts back a kept games backup from the card (#2783)', async () => {
    const restores: unknown[] = [];
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json({
          ...payload(['podcasts']),
          background: { podcasts: { paused: true, everyone_hid: true, off: true } },
          music_only: { on: false, fixed: false, others: 0 },
        }),
      ),
      http.get('*/api/sides/podcasts/backups', () =>
        HttpResponse.json({ success: true, backups: [] }),
      ),
    );
    await openPicker();
    await screen.findByRole('button', { name: 'Free up space' });
    // podcasts restore nothing here: no list, no button
    expect(screen.queryByRole('button', { name: 'Restore' })).toBeNull();
    server.use(
      http.get('*/api/sides/games/backups', () =>
        HttpResponse.json({
          success: true,
          backups: [
            {
              name: 'games_library.db.backup_20261215_120000',
              label: 'before Free up space, Dec 15 2026',
              size_bytes: 2048,
              created_at: '2026-12-15T12:00:00',
            },
          ],
        }),
      ),
      http.post('*/api/sides/games/backups/restore', async ({ request }) => {
        restores.push(await request.json());
        return HttpResponse.json({ success: true, restored: 'x' });
      }),
    );
    (window as { showConfirmDialog?: unknown }).showConfirmDialog = async () => true;
    try {
      const { KeptBackups } = await import('./free-up-space');
      render(<KeptBackups side="games" label="Games" />);
      await screen.findByText(/Before Free up space, Dec 15 2026/);
      fireEvent.click(screen.getByRole('button', { name: 'Restore' }));
      await waitFor(() =>
        expect(restores).toEqual([{ name: 'games_library.db.backup_20261215_120000' }]),
      );
      await screen.findByText(/Restored. Turn Games back on/);
    } finally {
      delete (window as { showConfirmDialog?: unknown }).showConfirmDialog;
    }
  });

  it('no free up space while the side still runs', async () => {
    sideServer({ podcasts: {} });
    await openPicker();
    await waitFor(() => whole().getByRole('switch', { name: 'Podcasts' }));
    expect(screen.queryByRole('button', { name: 'Free up space' })).toBeNull();
  });

  /** music only (#2973): the server's answer to an admin, and what was sent */
  function musicOnlyServer(state: { on?: boolean; fixed?: boolean; others?: number }) {
    const sent: unknown[] = [];
    const music = { on: false, fixed: false, others: 0, ...state };
    const body = () => ({
      background: { podcasts: { paused: music.on, everyone_hid: false, off: music.on } },
      music_only: { ...music },
    });
    server.use(
      http.get('*/api/profiles/me/features', () =>
        HttpResponse.json({
          ...payload([]),
          ...body(),
          sides_off: music.on ? ['podcasts'] : [],
          hidden_pages: music.on ? ['podcasts'] : [],
        }),
      ),
      http.post('*/api/profiles/me/features/background', async ({ request }) => {
        const asked = (await request.json()) as { music_only: boolean };
        sent.push(asked);
        music.on = asked.music_only;
        return HttpResponse.json({ success: true, ...body() });
      }),
    );
    return sent;
  }
  const inMenu = () =>
    !document.querySelector('[data-page="podcasts"]')!.classList.contains('nav-feature-hidden');

  it('music only is one switch, and the menu follows at once', async () => {
    const sent = musicOnlyServer({});
    await openPicker();
    expect(inMenu()).toBe(true);
    fireEvent.click(switchFor('Music only'));
    await waitFor(() => expect(sent).toEqual([{ music_only: true }]));
    await waitFor(() => expect(inMenu()).toBe(false));
    expect(switchFor('Music only')).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(switchFor('Music only'));
    await waitFor(() => expect(sent).toEqual([{ music_only: true }, { music_only: false }]));
    await waitFor(() => expect(inMenu()).toBe(true));
  });

  it('music only asks first when other people would lose something', async () => {
    const sent = musicOnlyServer({ others: 2 });
    const asked: string[] = [];
    let answer = false;
    (window as { showConfirmDialog?: unknown }).showConfirmDialog = async (o: {
      message: string;
    }) => {
      asked.push(o.message);
      return answer;
    };
    try {
      await openPicker();
      fireEvent.click(switchFor('Music only'));
      await waitFor(() => expect(asked).toHaveLength(1));
      expect(asked[0]).toMatch(/^2 other profiles still use movies & TV/);
      expect(sent).toEqual([]);
      expect(switchFor('Music only')).toHaveAttribute('aria-checked', 'false');
      answer = true;
      fireEvent.click(switchFor('Music only'));
      await waitFor(() => expect(sent).toEqual([{ music_only: true }]));
    } finally {
      delete (window as { showConfirmDialog?: unknown }).showConfirmDialog;
    }
  });

  it('music only set on the server itself says so, and nothing here changes it', async () => {
    musicOnlyServer({ on: true, fixed: true });
    await openPicker();
    await screen.findByText(/Set by SOULSYNC_MUSIC_ONLY/);
    expect(switchFor('Music only')).toHaveAttribute('data-disabled');
    expect(whole().getByRole('switch', { name: 'Podcasts' })).toHaveAttribute('data-disabled');
  });

  it("says the server's own reason when it can't switch now", async () => {
    musicOnlyServer({ on: true });
    server.use(
      http.post('*/api/profiles/me/features/background', () =>
        HttpResponse.json({ success: false, error: 'A restore is running.' }, { status: 409 }),
      ),
    );
    await openPicker();
    fireEvent.click(switchFor('Music only'));
    await screen.findByText('A restore is running.');
    expect(switchFor('Music only')).toHaveAttribute('aria-checked', 'true');
  });

  it('a profile without the admin view sees neither', async () => {
    await openPicker();
    fireEvent.click(switchFor('Podcasts'));
    await waitFor(() => expect(posts).toEqual([{ off: ['podcasts'] }]));
    expect(screen.queryByText(/whole server/i)).toBeNull();
    expect(screen.queryByRole('switch', { name: 'Music only' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Free up space' })).toBeNull();
  });
});
