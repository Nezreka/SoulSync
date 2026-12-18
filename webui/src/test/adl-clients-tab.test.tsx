/**
 * the Clients tab: sub-tab per client, live health dots, progress rows,
 * actions — and the rule that a failed fetch SHOWS ITS ERROR instead of
 * sitting on "loading…" forever (the bug that shipped first).
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { AdlClientsTab } from '@/routes/active-downloads/-ui/adl-clients';
import { server } from '@/test/msw';

const TORRENT_OK = {
  success: true,
  configured: true,
  type: 'qbittorrent',
  connected: true,
  items: [
    {
      id: 'HASH1',
      name: 'Movie.2026.1080p.mkv',
      state: 'downloading',
      progress: 0.42,
      size: 1_000_000_000,
      downloaded: 420_000_000,
      download_speed: 5_000_000,
      upload_speed: 0,
      seeders: 12,
      soulsync: { kind: 'movie', title: 'Movie (2026)' },
    },
    {
      id: 'HASH2',
      name: 'someone.elses.iso',
      state: 'paused',
      progress: 1,
      size: 1,
      downloaded: 1,
      download_speed: 0,
      upload_speed: 0,
    },
  ],
};

const SLSKD_OK = {
  success: true,
  configured: true,
  connected: true,
  items: [
    {
      id: 'd9',
      filename: 'Music\\Artist\\song.flac',
      username: 'peer1',
      state: 'InProgress',
      progress: 30,
      size: 100,
      transferred: 30,
      speed: 5,
    },
  ],
};

const SLSKD_WITH_UPLOADS = {
  ...SLSKD_OK,
  uploads: [
    {
      id: 'u1',
      filename: 'Shared\\give.flac',
      username: 'leecher9',
      state: 'InProgress',
      progress: 55,
      size: 200,
      transferred: 110,
      speed: 42,
    },
  ],
  counts: { downloads_completed: 250, uploads_completed: 14000 },
};

const UNCONFIGURED = { success: true, configured: false, connected: false, items: [] };

let toasts: string[] = [];

function mockAll({
  torrent = TORRENT_OK,
  usenet = UNCONFIGURED,
  slskd = SLSKD_OK,
}: Record<string, Record<string, unknown>> = {}) {
  server.use(
    http.get('/api/clients/torrent', () => HttpResponse.json(torrent)),
    http.get('/api/clients/usenet', () => HttpResponse.json(usenet)),
    http.get('/api/clients/slskd', () => HttpResponse.json(slskd)),
  );
}

function pill(container: HTMLElement, key: string) {
  return container.querySelector(`[data-seg="${key}"]`) as HTMLElement;
}
/** pause, resume, remove and cancel live behind each card's ⋯ menu. */
async function menuItem(title: string, item: string) {
  fireEvent.click(screen.getByRole('button', { name: `More actions for ${title}` }));
  // the 1s default ran out on a loaded ci runner (oct 20, "Cancel transfer"),
  // the menu opens fine locally every time
  return screen.findByRole('menuitem', { name: item }, { timeout: 5000 });
}

beforeEach(() => {
  toasts = [];
  window.showToast = vi.fn((message: string) => {
    toasts.push(message);
  });
  window.showConfirmDialog = vi.fn(() => Promise.resolve(true));
});

describe('AdlClientsTab', () => {
  it('renders three pills with health dots; soulseek opens first', async () => {
    mockAll();
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.querySelector('.dlc-dot-ok')).not.toBeNull());
    expect(container.querySelectorAll('[aria-label="Download clients"] [data-seg]')).toHaveLength(
      3,
    );
    // soulseek is the active tab: its transfer renders, filename basename first
    expect(container.textContent).toContain('song.flac');
    expect(container.textContent).toContain('from peer1');
    // usenet is unconfigured: gray dot, no count
    expect(pill(container, 'usenet').querySelector('.dlc-dot-off')).not.toBeNull();
    expect(pill(container, 'usenet').querySelector('b')).toBeNull();
  });

  it('the speed total counts only transfers moving now (#2364)', async () => {
    // slskd keeps a finished transfer's average speed; summed, it read 485 MB/s
    mockAll({
      slskd: {
        ...SLSKD_OK,
        items: [
          ...SLSKD_OK.items,
          {
            id: 'd10',
            filename: 'Music\\Artist\\done.flac',
            username: 'peer2',
            state: 'Completed, Succeeded',
            progress: 100,
            size: 100,
            transferred: 100,
            speed: 485_000_000,
          },
        ],
      },
    });
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.textContent).toContain('done.flac'));
    expect(container.textContent).toContain('↓ 5 B/s');
    expect(container.textContent).not.toMatch(/↓ [\d.]+ MB\/s/);
  });

  it('an empty client keeps the dot between its name and the summary', async () => {
    mockAll({ slskd: { ...SLSKD_OK, items: [] } });
    const { container } = render(<AdlClientsTab />);
    await waitFor(() =>
      expect(container.querySelector('.dlc-strip-line')?.textContent).toBe(
        'slskd · Nothing in the list',
      ),
    );
  });

  it('switching pills swaps the list', async () => {
    mockAll();
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.textContent).toContain('song.flac'));
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie.2026.1080p.mkv'));
    expect(container.textContent).not.toContain('song.flac');
    expect(container.textContent).toContain('qBittorrent');
    expect(container.textContent).toContain('12 seeders');
  });

  it('rows carry a progress bar sized to the transfer', async () => {
    mockAll();
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.textContent).toContain('song.flac'));
    const fill = container.querySelector('.dlc-client-row .dlc-rowbar i') as HTMLElement;
    // slskd reports 0-100 already
    expect(fill.style.width).toBe('30%');
    expect(container.textContent).toContain('30%');
  });

  it('a failed fetch shows its error text, never an eternal loading state', async () => {
    mockAll({});
    server.use(
      http.get('/api/clients/slskd', () =>
        HttpResponse.json({ success: false, error: 'boom from the bridge' }),
      ),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() =>
      expect(container.textContent).toContain("Couldn't ask the SoulSync server"),
    );
    expect(container.textContent).toContain('boom from the bridge');
    expect(container.textContent).not.toContain('Checking the client');
    expect(pill(container, 'soulseek').querySelector('.dlc-dot-bad')).not.toBeNull();
  });

  it('an http 500 also surfaces instead of spinning', async () => {
    mockAll({});
    server.use(
      http.get('/api/clients/slskd', () =>
        HttpResponse.json({ error: 'internal' }, { status: 500 }),
      ),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() =>
      expect(container.textContent).toContain("Couldn't ask the SoulSync server"),
    );
  });

  it('an unreachable client reports the adapter error', async () => {
    mockAll({
      torrent: {
        success: true,
        configured: true,
        type: 'qbittorrent',
        connected: false,
        error: 'connection refused',
        items: [],
      },
    });
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('connection refused'));
    expect(container.textContent).toContain("Can't reach the torrent client");
    expect(pill(container, 'torrent').getAttribute('title')).toBe('unreachable');
  });

  it('pause fires the action endpoint for the right torrent', async () => {
    mockAll();
    let body: unknown;
    server.use(
      http.post('/api/clients/torrent/action', async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ success: true });
      }),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie (2026)'));
    // a download soulsync follows leads with pause/resume
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(body).toBeTruthy());
    expect(body).toEqual({ id: 'HASH1', action: 'pause', delete_files: false });
    expect(toasts[0]).toBe('Pause ok');
  });

  it('a paused row offers resume instead of pause', async () => {
    mockAll();
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('someone.elses.iso'));
    expect(await menuItem('someone.elses.iso', 'Resume')).toBeTruthy();
  });

  it('a finished torrent you paused reads paused and offers resume (#2125)', async () => {
    mockAll({
      torrent: {
        ...TORRENT_OK,
        items: [{ ...TORRENT_OK.items[0], state: 'completed', progress: 1, paused: true }],
      },
    });
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie (2026)'));
    // it used to read Complete and keep offering Pause, which had nothing to pause
    expect(screen.getByRole('button', { name: 'Resume' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull();
    expect(container.querySelector('.dlc-client-row')?.textContent).toContain('Paused');
  });

  it('remove asks about the files and carries the answer', async () => {
    mockAll();
    let body: unknown;
    server.use(
      http.post('/api/clients/torrent/action', async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ success: true });
      }),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie (2026)'));
    fireEvent.click(await menuItem('Movie (2026)', 'Remove…'));
    await waitFor(() => expect(body).toBeTruthy());
    expect(body).toEqual({ id: 'HASH1', action: 'remove', delete_files: true });
  });

  it('slskd rows cancel with username and id', async () => {
    mockAll();
    let body: unknown;
    server.use(
      http.post('/api/clients/slskd/action', async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ success: true });
      }),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.textContent).toContain('song.flac'));
    fireEvent.click(await menuItem('song.flac', 'Cancel transfer'));
    await waitFor(() => expect(body).toBeTruthy());
    expect(body).toEqual({ id: 'd9', username: 'peer1', action: 'cancel', remove: true });
  });

  it('a card expands on click to show everything the client reports', async () => {
    mockAll();
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie (2026)'));
    // collapsed: no detail grid
    expect(container.querySelector('.dlc-client-sheet')).toBeNull();
    const card = container.querySelector('.dlc-client-row') as HTMLElement;
    fireEvent.click(card);
    const details = container.querySelector('.dlc-client-sheet') as HTMLElement;
    expect(details).not.toBeNull();
    expect(details.textContent).toContain('Hash');
    expect(details.textContent).toContain('HASH1');
    expect(details.textContent).toContain('Seeders');
    // click again folds it back up
    fireEvent.click(card);
    expect(container.querySelector('.dlc-client-sheet')).toBeNull();
  });

  it('clicking an action button does not toggle the card', async () => {
    mockAll();
    server.use(
      http.post('/api/clients/torrent/action', () => HttpResponse.json({ success: true })),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie (2026)'));
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    expect(container.querySelector('.dlc-client-sheet')).toBeNull();
  });

  it('empty detail values are dropped from the grid', async () => {
    mockAll();
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.textContent).toContain('song.flac'));
    fireEvent.click(container.querySelector('.dlc-client-row') as HTMLElement);
    const details = container.querySelector('.dlc-client-sheet') as HTMLElement;
    // the slskd fixture has no file_path/soulsync - those labels must not render
    expect(details.textContent).toContain('Remote path');
    expect(details.textContent).toContain('Music\\Artist\\song.flac');
    expect(details.textContent).not.toContain('Local file');
    expect(details.textContent).not.toContain('SoulSync');
  });

  it('labels soulsync rows and external rows differently', async () => {
    mockAll();
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie (2026)'));
    // a followed row wears its tag; a stranger's row wears nothing
    const owners = [...container.querySelectorAll('.dlc-owner')].map((el) => el.textContent);
    expect(owners).toEqual(['SoulSync · Movie']);
  });
});

describe('the tracker (#2123)', () => {
  const WITH_TRACKERS = {
    ...TORRENT_OK,
    items: [
      {
        ...TORRENT_OK.items[0],
        tracker: 'tracker.example.org',
        soulsync: { kind: 'movie', title: 'Movie (2026)', indexer: 'YGGTorrent' },
      },
      { ...TORRENT_OK.items[1], tracker: 'open.tracker.cl' },
    ],
  };

  it('names the indexer a soulsync grab came from, else the client tracker', async () => {
    mockAll({ torrent: WITH_TRACKERS });
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie (2026)'));
    const rows = Array.from(container.querySelectorAll('.dlc-client-row'));
    expect(rows[0].textContent).toContain('YGGTorrent');
    expect(rows[1].textContent).toContain('open.tracker.cl');
  });

  it('lists indexer and tracker under seeding time in the sheet', async () => {
    mockAll({ torrent: WITH_TRACKERS });
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie (2026)'));
    fireEvent.click(container.querySelector('.dlc-client-row') as HTMLElement);
    const sheet = container.querySelector('.dlc-client-sheet') as HTMLElement;
    expect(sheet.textContent).toContain('Indexer');
    expect(sheet.textContent).toContain('YGGTorrent');
    expect(sheet.textContent).toContain('Tracker');
    expect(sheet.textContent).toContain('tracker.example.org');
  });
});

describe('the toolbar', () => {
  it('search filters the list by name', async () => {
    mockAll({
      torrent: {
        ...TORRENT_OK,
        items: [
          ...TORRENT_OK.items,
          { ...TORRENT_OK.items[1], id: 'HASH3', name: 'Different.Show.mkv' },
        ],
      },
    });
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie.2026.1080p.mkv'));
    fireEvent.change(container.querySelector('.dlc-search-input') as HTMLElement, {
      target: { value: 'different' },
    });
    expect(container.textContent).toContain('Different.Show.mkv');
    expect(container.textContent).not.toContain('Movie.2026.1080p.mkv');
    expect(container.textContent).toContain('1 shown');
  });

  it('state chips filter and show counts', async () => {
    mockAll();
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie.2026.1080p.mkv'));
    const chips = [...container.querySelectorAll('[aria-label="State"] .dlh-chip')].map(
      (c) => c.textContent,
    );
    expect(chips).toContain('Downloading1');
    expect(chips).toContain('Paused1');
    const pausedChip = container.querySelector('[data-chip="paused"]');
    fireEvent.click(pausedChip as HTMLElement);
    expect(container.textContent).toContain('someone.elses.iso');
    expect(container.textContent).not.toContain('Movie.2026.1080p.mkv');
  });

  it('aggregates the visible download speed', async () => {
    mockAll();
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('shown'));
    expect(container.querySelector('.dlc-strip-big strong')?.textContent).toContain('4.8 MB/s');
  });
});

describe('the category filter', () => {
  const CATEGORIZED = {
    ...TORRENT_OK,
    items: [
      { ...TORRENT_OK.items[0], category: 'SoulSync Movies' },
      { ...TORRENT_OK.items[1], category: 'ebooks' },
      { ...TORRENT_OK.items[1], id: 'HASH3', name: 'Blaze.m4b', category: 'SoulSync Audiobooks' },
      { ...TORRENT_OK.items[1], id: 'HASH4', name: 'loose.iso' },
    ],
  };

  async function openTorrents() {
    const view = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(view.container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(view.container, 'torrent'));
    await waitFor(() => expect(view.container.textContent).toContain('Movie.2026.1080p.mkv'));
    return view.container;
  }

  it("lists the client's own categories, including torrents with none", async () => {
    mockAll({ torrent: CATEGORIZED });
    const container = await openTorrents();
    const picker = screen.getByRole('combobox', { name: 'Category' });
    const options = [...picker.querySelectorAll('option')].map((o) => o.textContent);
    expect(options).toEqual([
      'All categories',
      'ebooks (1)',
      'SoulSync Audiobooks (1)',
      'SoulSync Movies (1)',
      'No category (1)',
    ]);
    expect(container.textContent).toContain('4 shown');
  });

  it('a category narrows the list and the owner counts', async () => {
    mockAll({ torrent: CATEGORIZED });
    const container = await openTorrents();
    fireEvent.change(screen.getByRole('combobox', { name: 'Category' }), {
      target: { value: 'SoulSync Audiobooks' },
    });
    expect(container.textContent).toContain('Blaze.m4b');
    expect(container.textContent).not.toContain('Movie.2026.1080p.mkv');
    expect(container.textContent).toContain('1 shown');
    // "Not in SoulSync" counts only the chosen category
    expect(screen.getByRole('radio', { name: 'Not in SoulSync1' })).toBeTruthy();
  });

  it('pause all respects the category', async () => {
    mockAll({ torrent: CATEGORIZED });
    let body: unknown;
    server.use(
      http.post('/api/clients/torrent/action', async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ success: true, done: 1, failed: [] });
      }),
    );
    await openTorrents();
    fireEvent.change(screen.getByRole('combobox', { name: 'Category' }), {
      target: { value: 'ebooks' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Client actions' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: /^Pause all shown/ }));
    await waitFor(() => expect(body).toBeTruthy());
    expect(body).toEqual({ ids: ['HASH2'], action: 'pause', delete_files: false });
  });

  it('no picker when the client reports no categories', async () => {
    mockAll();
    await openTorrents();
    expect(screen.queryByRole('combobox', { name: 'Category' })).toBeNull();
  });
});

describe('bulk actions', () => {
  it('pause all sends every visible id in one request', async () => {
    mockAll();
    let body: unknown;
    server.use(
      http.post('/api/clients/torrent/action', async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ success: true, done: 2, failed: [] });
      }),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    await waitFor(() => expect(container.textContent).toContain('Movie.2026.1080p.mkv'));
    fireEvent.click(screen.getByRole('button', { name: 'Client actions' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: /^Pause all shown/ }));
    await waitFor(() => expect(body).toBeTruthy());
    expect(body).toEqual({ ids: ['HASH1', 'HASH2'], action: 'pause', delete_files: false });
    expect(toasts[0]).toBe('Pause all: 2 ok');
  });
});

describe('the add box', () => {
  it('sends a magnet to the torrent client and clears on success', async () => {
    mockAll();
    let body: unknown;
    server.use(
      http.post('/api/clients/torrent/add', async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({ success: true, ref: 'NEWHASH' });
      }),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(container, 'torrent'));
    // the input opens from the Add button
    fireEvent.click(await screen.findByRole('button', { name: 'Add torrent' }));
    await waitFor(() => expect(container.querySelector('.dlc-addbox-input')).not.toBeNull());
    const input = container.querySelector('.dlc-addbox-input') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'magnet:?xt=urn:btih:abc' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(body).toBeTruthy());
    expect(body).toEqual({ url: 'magnet:?xt=urn:btih:abc' });
    // success closes the box
    await waitFor(() => expect(container.querySelector('.dlc-addbox-input')).toBeNull());
    expect(toasts[0]).toBe('Sent to the torrent client');
  });
});

describe('slskd extras', () => {
  it('uploads view lists who is pulling from this install, read-only', async () => {
    mockAll({ slskd: SLSKD_WITH_UPLOADS });
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.textContent).toContain('song.flac'));
    const upSwitch = container.querySelector('[data-seg="uploads"]') as HTMLElement;
    expect(upSwitch.textContent).toBe('Uploads1');
    fireEvent.click(upSwitch);
    await waitFor(() => expect(container.textContent).toContain('give.flac'));
    expect(container.textContent).toContain('to leecher9');
    // read-only: an upload row has nothing to cancel, so no menu at all
    expect(screen.queryByRole('button', { name: 'More actions for give.flac' })).toBeNull();
    // the 14k completed uploads the server trimmed are named, not hidden
    expect(container.textContent).toContain('14000 completed trimmed');
  });

  it('clear completed asks slskd and reloads', async () => {
    mockAll({ slskd: SLSKD_WITH_UPLOADS });
    const hit = vi.fn();
    server.use(
      http.post('/api/clients/slskd/clear-completed', () => {
        hit();
        return HttpResponse.json({ success: true });
      }),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.textContent).toContain('song.flac'));
    fireEvent.click(screen.getByRole('button', { name: 'Client actions' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Clear finished transfers' }));
    await waitFor(() => expect(hit).toHaveBeenCalled());
    expect(toasts[0]).toBe('Clear completed ok');
  });
});

describe('match & import', () => {
  const SEEDING_UNKNOWN = {
    ...TORRENT_OK,
    items: [
      {
        id: 'HASH3',
        name: 'Andy.Weir.-.Project.Hail.Mary.2021.M4B-GRP',
        state: 'seeding',
        progress: 1,
        size: 900_000_000,
        downloaded: 900_000_000,
        download_speed: 0,
        upload_speed: 1000,
        // qbittorrent's "no estimate" sentinel: 100 days
        eta: 8_640_000,
        ratio: 1.4,
        content_path: '/data/Andy.Weir.-.Project.Hail.Mary.2021.M4B-GRP',
      },
      {
        id: 'HASH4',
        name: 'Nobody.Seeds.This.S01E01.1080p.WEB',
        state: 'downloading',
        progress: 0,
        size: 1,
        downloaded: 0,
        download_speed: 0,
        upload_speed: 0,
        eta: 8_640_000,
      },
    ],
  };

  async function openTorrents() {
    const view = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(view.container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(view.container, 'torrent'));
    return view;
  }

  it('matches an external torrent to a game on the chosen system', async () => {
    mockAll();
    let adopted: unknown;
    server.use(
      http.get('/api/clients/match/files', () => HttpResponse.json({ visible: true })),
      http.get('/api/games/downloads/match-systems', () =>
        HttpResponse.json({ systems: [{ code: 'ps2', name: 'PlayStation 2' }] }),
      ),
      http.get('/api/games/search', ({ request }) =>
        HttpResponse.json({
          results:
            new URL(request.url).searchParams.get('system') === 'ps2'
              ? [{ id: 42, name: 'Final Fantasy X', system: 'ps2', region: 'USA' }]
              : [],
        }),
      ),
      http.post('/api/games/downloads/adopt', async ({ request }) => {
        adopted = await request.json();
        return HttpResponse.json({ ok: true });
      }),
    );
    const view = render(<AdlClientsTab games />);
    await waitFor(() => expect(pill(view.container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(view.container, 'torrent'));
    fireEvent.click(await screen.findByRole('button', { name: 'Match & import' }));
    await screen.findByRole('option', { name: 'PlayStation 2' });
    fireEvent.change(screen.getByLabelText('Game system'), { target: { value: 'ps2' } });
    fireEvent.click(await screen.findByRole('radio', { name: /Final Fantasy X/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Match & import' }));
    await waitFor(() =>
      expect(adopted).toEqual({ source: 'torrent', client_ref: 'HASH2', game_id: 42 }),
    );
  });

  it('leads a download soulsync does not follow with match & import', async () => {
    mockAll();
    const { container } = await openTorrents();
    await waitFor(() => expect(container.textContent).toContain('someone.elses.iso'));
    expect(screen.getAllByRole('button', { name: 'Match & import' })).toHaveLength(1);
    // the one soulsync already follows leads with pause instead
    expect(screen.getByRole('button', { name: 'Pause' })).toBeTruthy();
  });

  it("never prints the client's no-estimate sentinel as a time left", async () => {
    mockAll({ torrent: SEEDING_UNKNOWN });
    const { container } = await openTorrents();
    await waitFor(() => expect(container.textContent).toContain('Project.Hail.Mary'));
    expect(container.textContent).not.toContain('2400h');
    expect(container.textContent).toContain('ratio 1.40');
    // nothing moving and nothing done: say what is actually happening
    expect(container.textContent).toContain('Waiting for peers');
  });

  it('matches an audiobook through its own adopt route', async () => {
    mockAll({ torrent: SEEDING_UNKNOWN });
    let adopted: unknown;
    server.use(
      http.get('/api/clients/match/suggest', () =>
        HttpResponse.json({
          success: true,
          kind: 'audiobook',
          query: 'Andy Weir Project Hail Mary',
          year: 2021,
          season: null,
          episode: null,
        }),
      ),
      http.get('/api/clients/match/files', () =>
        HttpResponse.json({ success: true, visible: true, reported_path: '/data/x' }),
      ),
      http.get('/api/audiobooks/search', () =>
        HttpResponse.json({
          success: true,
          source: 'audible',
          results: [
            {
              asin: 'B08G9PRS1K',
              title: 'Project Hail Mary',
              subtitle: '',
              authors: [],
              narrators: [],
              author_names: ['Andy Weir'],
              narrator_names: ['Ray Porter'],
              series: [],
              publisher: '',
              summary: '',
              short_summary: '',
              runtime_formatted: '16h 10m',
              genres: [],
              language: 'english',
              format_type: 'unabridged',
              is_adult: false,
            },
          ],
        }),
      ),
      http.post('/api/audiobooks/adopt', async ({ request }) => {
        adopted = await request.json();
        return HttpResponse.json({ success: true, ref: 'hash3' });
      }),
    );
    const { container } = await openTorrents();
    await waitFor(() => expect(container.textContent).toContain('Project.Hail.Mary'));
    fireEvent.click(screen.getAllByRole('button', { name: 'Match & import' })[0] as HTMLElement);

    // the guess picks the type and fills the search, and the results arrive
    const pick = await screen.findByRole('radio', { name: /Project Hail Mary/ });
    expect(screen.getByRole('radio', { name: 'Audiobook' }).getAttribute('aria-checked')).toBe(
      'true',
    );
    expect(screen.getByText('SoulSync can see the files')).toBeTruthy();
    const submit = screen.getByRole('button', { name: 'Pick a match' }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);

    fireEvent.click(pick);
    fireEvent.click(screen.getByRole('button', { name: 'Match & import' }));
    await waitFor(() => expect(adopted).toBeTruthy());
    expect(adopted).toEqual({
      source: 'torrent',
      client_ref: 'HASH3',
      asin: 'B08G9PRS1K',
      release_title: 'Andy.Weir.-.Project.Hail.Mary.2021.M4B-GRP',
      size_bytes: 900_000_000,
    });
    await waitFor(() =>
      expect(toasts.some((t) => t.startsWith('Matched to Project Hail Mary'))).toBe(true),
    );
  });

  it('matches a whole-show pack as the series, with no season (#2755)', async () => {
    mockAll({ torrent: SEEDING_UNKNOWN });
    let adopted: { kind?: string; search_ctx?: Record<string, unknown> } | undefined;
    server.use(
      http.get('/api/clients/match/suggest', () =>
        HttpResponse.json({
          success: true,
          kind: 'series',
          query: 'Hilda',
          year: 2018,
          season: null,
          episode: null,
        }),
      ),
      http.get('/api/clients/match/files', () => HttpResponse.json({ success: false })),
      http.get('/api/video/search', () =>
        HttpResponse.json({
          results: [{ kind: 'show', tmdb_id: 74081, title: 'Hilda', year: '2018' }],
        }),
      ),
      http.post('/api/video/downloads/adopt', async ({ request }) => {
        adopted = (await request.json()) as typeof adopted;
        return HttpResponse.json({ ok: true, id: 9 });
      }),
    );
    const { container } = await openTorrents();
    await waitFor(() => expect(container.textContent).toContain('Project.Hail.Mary'));
    fireEvent.click(screen.getAllByRole('button', { name: 'Match & import' })[0] as HTMLElement);
    fireEvent.click(await screen.findByRole('radio', { name: /Hilda/ }));
    expect(screen.getByRole('radio', { name: 'Whole show' }).getAttribute('aria-checked')).toBe(
      'true',
    );
    // a whole show asks for no season or episode
    expect(screen.queryByText('Season', { selector: 'span' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Match & import' }));
    await waitFor(() => expect(adopted).toBeTruthy());
    expect(adopted?.kind).toBe('show');
    expect(adopted?.search_ctx).toMatchObject({ scope: 'series', season: null, episode: null });
  });

  it("shows the server's reason when a match is refused", async () => {
    mockAll({ torrent: SEEDING_UNKNOWN });
    server.use(
      http.get('/api/clients/match/suggest', () =>
        HttpResponse.json({
          success: true,
          kind: 'movie',
          query: 'Dune',
          year: null,
          season: null,
          episode: null,
        }),
      ),
      http.get('/api/clients/match/files', () => HttpResponse.json({ success: false })),
      http.get('/api/video/search', () =>
        HttpResponse.json({
          results: [{ kind: 'movie', tmdb_id: 693134, title: 'Dune: Part Two', year: '2024' }],
        }),
      ),
      http.post('/api/video/downloads/adopt', () =>
        HttpResponse.json(
          { ok: false, error: 'SoulSync is already following this download.' },
          { status: 409 },
        ),
      ),
    );
    const { container } = await openTorrents();
    await waitFor(() => expect(container.textContent).toContain('Project.Hail.Mary'));
    fireEvent.click(screen.getAllByRole('button', { name: 'Match & import' })[0] as HTMLElement);
    fireEvent.click(await screen.findByRole('radio', { name: /Dune: Part Two/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Match & import' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'SoulSync is already following this download.',
    );
  });
});

describe('row layout guards', () => {
  // jsdom can't measure layout; this was measured in chromium at 400px
  const css = readFileSync(resolve(process.cwd(), 'static/downloads-premier.css'), 'utf8');

  it('drops the meta under the title on a phone instead of squeezing the title', () => {
    expect(css).toMatch(
      /@media \(max-width: 760px\) \{[^@]*?\.dlc-row \.dlc-meta \{\s*grid-column: 2 \/ 4;\s*grid-row: 2;/,
    );
  });
});

describe('soulseek and the owner filter', () => {
  const SLSKD_FOLDER = {
    success: true,
    configured: true,
    connected: true,
    items: [
      {
        id: 'a1',
        filename: 'Music\\Radiohead\\In Rainbows\\01 15 Step.flac',
        username: 'peer',
        state: 'Completed, Succeeded',
        progress: 100,
        size: 30,
        transferred: 30,
        speed: 0,
      },
      {
        id: 'a2',
        filename: 'Music\\Radiohead\\In Rainbows\\02 Bodysnatchers.flac',
        username: 'peer',
        state: 'Completed, Succeeded',
        progress: 100,
        size: 40,
        transferred: 40,
        speed: 0,
      },
      {
        id: 'b1',
        filename: 'Music\\Other\\x.flac',
        username: 'peer',
        state: 'InProgress',
        progress: 10,
        size: 5,
        transferred: 1,
        speed: 1,
      },
      {
        id: 'c1',
        filename: 'Music\\Mine\\song.flac',
        username: 'peer2',
        state: 'InProgress',
        progress: 10,
        size: 5,
        transferred: 1,
        speed: 1,
        soulsync: { kind: 'track', title: 'Song' },
      },
    ],
  };

  it('filters to what soulsync follows, or to the rest', async () => {
    mockAll({ slskd: SLSKD_FOLDER });
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.textContent).toContain('15 Step'));
    expect(screen.getByRole('radio', { name: /Not in SoulSync\s*3/ })).toBeTruthy();
    fireEvent.click(screen.getByRole('radio', { name: /^SoulSync's\s*1/ }));
    expect(container.textContent).not.toContain('15 Step');
    expect(container.textContent).toContain('song.flac');
    fireEvent.click(screen.getByRole('radio', { name: /Not in SoulSync/ }));
    expect(container.textContent).toContain('15 Step');
    expect(container.textContent).not.toContain('Mine');
  });

  it('matches a soulseek download as its whole folder', async () => {
    mockAll({ slskd: SLSKD_FOLDER });
    let sent: unknown;
    let filesQuery = '';
    server.use(
      http.get('/api/clients/match/suggest', () =>
        HttpResponse.json({
          success: true,
          kind: 'album',
          query: 'In Rainbows',
          year: null,
          season: null,
          episode: null,
        }),
      ),
      http.get('/api/clients/match/files', ({ request }) => {
        filesQuery = new URL(request.url).search;
        return HttpResponse.json({ success: true, visible: true, reported_path: 'In Rainbows' });
      }),
      http.get('/api/import/search/albums', () =>
        HttpResponse.json({
          success: true,
          albums: [{ id: 'alb1', name: 'In Rainbows', artist: 'Radiohead', source: 'deezer' }],
        }),
      ),
      http.post('/api/clients/match/music', async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ success: true, id: 1 });
      }),
    );
    const { container } = render(<AdlClientsTab />);
    await waitFor(() => expect(container.textContent).toContain('15 Step'));
    // the soulsync-followed row has no match button, the others lead with it
    expect(screen.getAllByRole('button', { name: 'Match & import' })).toHaveLength(3);
    fireEvent.click(screen.getAllByRole('button', { name: 'Match & import' })[0] as HTMLElement);
    fireEvent.click(await screen.findByRole('radio', { name: /In Rainbows\s*Radiohead/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Match & import' }));
    await waitFor(() => expect(sent).toBeTruthy());
    expect(sent).toMatchObject({
      client: 'soulseek',
      kind: 'album',
      username: 'peer',
      // both files of the folder, not the other folder from the same peer
      files: [
        'Music\\Radiohead\\In Rainbows\\01 15 Step.flac',
        'Music\\Radiohead\\In Rainbows\\02 Bodysnatchers.flac',
      ],
      match: { id: 'alb1', source: 'deezer' },
    });
    expect(decodeURIComponent(filesQuery)).toContain('username=peer');
  });
});

describe('bulk match & import', () => {
  const LOOSE = {
    ...TORRENT_OK,
    items: [
      ...TORRENT_OK.items.slice(0, 1),
      {
        id: 'HASH5',
        name: 'Stephen.King.-.Blaze.M4B',
        state: 'seeding',
        progress: 1,
        size: 300_000_000,
        downloaded: 300_000_000,
        download_speed: 0,
        upload_speed: 0,
      },
      {
        id: 'HASH6',
        name: 'Stephen.King.-.Just.After.Sunset.M4B',
        state: 'seeding',
        progress: 1,
        size: 400_000_000,
        downloaded: 400_000_000,
        download_speed: 0,
        upload_speed: 0,
      },
      {
        id: 'HASH7',
        name: 'zzz.unknown.blob',
        state: 'seeding',
        progress: 1,
        size: 1,
        downloaded: 1,
        download_speed: 0,
        upload_speed: 0,
      },
    ],
  };

  function book(asin: string, title: string) {
    return {
      asin,
      title,
      subtitle: '',
      authors: [],
      narrators: [],
      author_names: ['Stephen King'],
      narrator_names: [],
      series: [],
      publisher: '',
      summary: '',
      short_summary: '',
      runtime_formatted: '10h',
      genres: [],
      language: 'english',
      format_type: 'unabridged',
      is_adult: false,
    };
  }

  function mockCatalog(adopted: { client_ref: string; asin: string }[], refuse = '') {
    server.use(
      http.get('/api/clients/match/suggest', ({ request }) => {
        const name = new URL(request.url).searchParams.get('name') || '';
        if (name.startsWith('zzz')) {
          return HttpResponse.json({ success: true, kind: null, query: name });
        }
        return HttpResponse.json({
          success: true,
          kind: 'audiobook',
          query: name.includes('Blaze') ? 'Blaze' : 'Just After Sunset',
        });
      }),
      http.get('/api/audiobooks/search', ({ request }) => {
        const q = new URL(request.url).searchParams.get('q') || '';
        return HttpResponse.json({
          success: true,
          source: 'audible',
          results: q.includes('Blaze')
            ? [book('B-BLAZE', 'Blaze')]
            : [book('B-SUNSET', 'Just After Sunset'), book('B-OTHER', 'Full Dark, No Stars')],
        });
      }),
      http.post('/api/audiobooks/adopt', async ({ request }) => {
        const body = (await request.json()) as { client_ref: string; asin: string };
        adopted.push({ client_ref: body.client_ref, asin: body.asin });
        if (refuse && body.asin === refuse) {
          return HttpResponse.json(
            { success: false, error: "There's no audio in this download" },
            { status: 409 },
          );
        }
        return HttpResponse.json({ success: true, ref: body.client_ref });
      }),
    );
  }

  async function openNotInSoulSync() {
    const view = render(<AdlClientsTab />);
    await waitFor(() => expect(pill(view.container, 'torrent')).not.toBeNull());
    fireEvent.click(pill(view.container, 'torrent'));
    await waitFor(() => expect(view.container.textContent).toContain('Blaze'));
    fireEvent.click(screen.getByRole('radio', { name: /Not in SoulSync/ }));
    return view.container;
  }

  it('select all shown, review the guesses, import them in one go', async () => {
    mockAll({ torrent: LOOSE });
    const adopted: { client_ref: string; asin: string }[] = [];
    mockCatalog(adopted);
    await openNotInSoulSync();
    // the movie soulsync already follows has no checkbox
    expect(screen.queryByRole('checkbox', { name: /Movie\.2026/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Select all shown (3)' }));
    fireEvent.click(screen.getByRole('button', { name: 'Match & import 3' }));

    // each row gets its guess; the one nothing matched is left out
    await waitFor(() => expect(screen.getByText('No match found')).toBeTruthy());
    await waitFor(() => expect(screen.getByRole('button', { name: 'Import 2' })).toBeTruthy());
    expect(
      (screen.getByRole('checkbox', { name: 'Import zzz.unknown.blob' }) as HTMLInputElement)
        .checked,
    ).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: 'Import 2' }));
    await waitFor(() => expect(screen.getAllByText('Matched')).toHaveLength(2));
    expect(adopted).toEqual([
      { client_ref: 'HASH5', asin: 'B-BLAZE' },
      { client_ref: 'HASH6', asin: 'B-SUNSET' },
    ]);
    expect(screen.getByText(/2 matched/)).toBeTruthy();
  });

  it('an unticked row is not sent', async () => {
    mockAll({ torrent: LOOSE });
    const adopted: { client_ref: string; asin: string }[] = [];
    mockCatalog(adopted);
    await openNotInSoulSync();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select Stephen.King.-.Blaze.M4B' }));
    fireEvent.click(
      screen.getByRole('checkbox', { name: 'Select Stephen.King.-.Just.After.Sunset.M4B' }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Match & import 2' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Import 2' })).toBeTruthy());
    fireEvent.click(screen.getByRole('checkbox', { name: 'Import Stephen.King.-.Blaze.M4B' }));
    fireEvent.click(screen.getByRole('button', { name: 'Import 1' }));
    await waitFor(() => expect(screen.getAllByText('Matched')).toHaveLength(1));
    expect(adopted).toEqual([{ client_ref: 'HASH6', asin: 'B-SUNSET' }]);
  });

  it('a refused row shows why, and the rest still go', async () => {
    mockAll({ torrent: LOOSE });
    const adopted: { client_ref: string; asin: string }[] = [];
    mockCatalog(adopted, 'B-BLAZE');
    await openNotInSoulSync();
    fireEvent.click(screen.getByRole('button', { name: 'Select all shown (3)' }));
    fireEvent.click(screen.getByRole('button', { name: 'Match & import 3' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Import 2' })).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'Import 2' }));
    await waitFor(() => expect(screen.getByText(/1 matched, 1 refused/)).toBeTruthy());
    expect(screen.getByRole('alert').textContent).toContain("There's no audio in this download");
    expect(adopted).toHaveLength(2);
  });

  it('change swaps a guess for a hand-picked match', async () => {
    mockAll({ torrent: LOOSE });
    const adopted: { client_ref: string; asin: string }[] = [];
    mockCatalog(adopted);
    server.use(
      http.get('/api/clients/match/files', () =>
        HttpResponse.json({ success: true, visible: true, reported_path: '/data/x' }),
      ),
    );
    await openNotInSoulSync();
    fireEvent.click(
      screen.getByRole('checkbox', { name: 'Select Stephen.King.-.Just.After.Sunset.M4B' }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Match & import 1' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Change' }));
    // the normal match window, in pick-only mode
    fireEvent.click(await screen.findByRole('radio', { name: /Full Dark, No Stars/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Use this match' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Import 1' })).toBeTruthy());
    expect(screen.getByText('Full Dark, No Stars')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Import 1' }));
    await waitFor(() => expect(adopted).toEqual([{ client_ref: 'HASH6', asin: 'B-OTHER' }]));
  });
});
