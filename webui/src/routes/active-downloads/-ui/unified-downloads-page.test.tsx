import { createMemoryHistory } from '@tanstack/react-router';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

function renderRoute(path = '/active-downloads') {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [path] });
  const router = createAppRouter({ history, queryClient });
  render(<AppRouterProvider router={router} queryClient={queryClient} />);
  return router;
}

function stub() {
  server.use(
    // music view
    http.get('/api/downloads/all', () =>
      HttpResponse.json({ success: true, downloads: [], batches: [] }),
    ),
    http.get('/api/downloads/batch-history', () =>
      HttpResponse.json({ success: true, history: [] }),
    ),
    http.get('/api/verification/config', () =>
      HttpResponse.json({ success: true, acoustid_enabled: true, require_verified: false }),
    ),
    http.get('/api/review-queue/summary', () =>
      HttpResponse.json({ success: true, quarantine: 0, unverified: 0, total: 0 }),
    ),
    // video view
    http.get('/api/video/downloads/active', () => HttpResponse.json({ downloads: [] })),
    http.get('/api/video/downloads/recycle', () => HttpResponse.json({ items: [] })),
    http.get('/api/video/downloads/history', () =>
      HttpResponse.json({
        success: true,
        items: [],
        counts: { total: 0, movie: 0, show: 0, youtube: 0 },
        pagination: { total_pages: 1 },
      }),
    ),
    // games view
    http.get('/api/games/downloads', () =>
      HttpResponse.json({
        downloads: [],
        jobs: [],
        counts: {
          total: 0,
          active: 0,
          queued: 0,
          downloading: 0,
          extracting: 0,
          verifying: 0,
          completed: 0,
          failed: 0,
          hash_failed: 0,
          set_extractions: 0,
          verifications_passed: 0,
          verifications_failed: 0,
        },
      }),
    ),
    http.get('/api/games/downloads/blocklist', () => HttpResponse.json({ releases: [] })),
  );
}

beforeEach(() => {
  window.SoulSyncWebShellBridge = createShellBridge();
  stub();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  delete window.SOULSYNC_SIDES_OFF;
});

const switcher = () => screen.getByRole('tablist', { name: 'Downloads media' });
const musicTab = () => screen.getByRole('tab', { name: 'Music' });
const videoTab = () => screen.getByRole('tab', { name: 'Video' });
const gamesTab = () => screen.getByRole('tab', { name: 'Games' });

describe('the video downloads library filter (#2029)', () => {
  const row = (id: number, title: string, lib: string | null) => ({
    id,
    kind: 'movie',
    title,
    status: 'downloading',
    progress: 10,
    video_library_name: lib,
  });

  it('filters by library once two libraries show up', async () => {
    server.use(
      http.get('/api/video/downloads/active', () =>
        HttpResponse.json({
          downloads: [row(1, 'Heat', 'Movies'), row(2, 'Heat 4K', 'Movies 4K'), row(3, 'Up', null)],
        }),
      ),
    );
    renderRoute('/active-downloads?media=video');
    const sel = (await screen.findByRole('combobox', {
      name: "Show one library's downloads",
    })) as HTMLSelectElement;
    expect([...sel.options].map((o) => o.textContent)).toEqual(['All', 'Movies', 'Movies 4K']);
    const titles = () => [...document.querySelectorAll('.dlc-title')].map((t) => t.textContent);
    await waitFor(() => expect(titles()).toContain('Heat'));
    act(() => {
      sel.value = 'Movies 4K';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    });
    await waitFor(() => expect(titles()).toEqual(['Heat 4K']));
  });

  it('has no filter with one library', async () => {
    server.use(
      http.get('/api/video/downloads/active', () =>
        HttpResponse.json({ downloads: [row(1, 'Heat', 'Movies')] }),
      ),
    );
    renderRoute('/active-downloads?media=video');
    await waitFor(() => expect(document.querySelectorAll('.dlc-title')).toHaveLength(1));
    expect(screen.queryByRole('combobox', { name: "Show one library's downloads" })).toBeNull();
  });
});

describe('the unified downloads page', () => {
  it('shows the Music | Video switcher with Music active by default', async () => {
    renderRoute('/active-downloads');
    // the router's beforeLoad is async — wait for the first paint
    await screen.findByRole('tab', { name: 'Music' });
    expect(switcher()).toBeInTheDocument();
    expect(musicTab()).toHaveAttribute('aria-selected', 'true');
    expect(videoTab()).toHaveAttribute('aria-selected', 'false');
    // the music page underneath still renders its own tabs
    await screen.findByRole('tab', { name: /Downloads/ });
  });

  it("doesn't ask a side that is off how much it is downloading", async () => {
    const asked: string[] = [];
    server.use(
      http.get('/api/video/downloads/active', () => {
        asked.push('video');
        return HttpResponse.json({ downloads: [] });
      }),
      http.get('/api/games/downloads', () => {
        asked.push('games');
        return HttpResponse.json({ downloads: [], jobs: [], counts: { active: 0 } });
      }),
    );
    window.SOULSYNC_SIDES_OFF = ['games'];
    renderRoute();
    // the side that is on answers, and by then the other was never asked
    await waitFor(() => expect(asked).toContain('video'));
    await waitFor(() => expect(videoTab().textContent).toContain('idle'));
    expect(asked).not.toContain('games');
    expect(screen.queryByRole('tab', { name: 'Games' })).toBeNull();
  });

  it('lands on the video view for ?media=video', async () => {
    renderRoute('/active-downloads?media=video');
    await screen.findByRole('tab', { name: 'Video' });
    expect(videoTab()).toHaveAttribute('aria-selected', 'true');
    // the video view's header: history button + its own filter pills
    await screen.findByRole('button', { name: /History/ });
    expect(document.querySelector('[data-vdl-root]')).not.toBeNull();
    expect(screen.getByRole('button', { name: 'Completed' })).toBeInTheDocument();
  });

  it('falls back to music for a bogus ?media=', async () => {
    renderRoute('/active-downloads?media=bogus');
    await screen.findByRole('tab', { name: 'Music' });
    expect(musicTab()).toHaveAttribute('aria-selected', 'true');
    await screen.findByRole('tab', { name: /Downloads/ });
  });

  it('switching to Video navigates to ?media=video and shows the video view', async () => {
    const router = renderRoute('/active-downloads');
    await screen.findByRole('tab', { name: /Downloads/ });
    await act(async () => {
      videoTab().click();
    });
    await waitFor(() => {
      expect(router.state.location.search).toMatchObject({ media: 'video' });
    });
    expect(videoTab()).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(document.querySelector('[data-vdl-root]')).not.toBeNull());
  });

  it('switching back to Music drops the param and shows the music view', async () => {
    renderRoute('/active-downloads?media=video');
    await waitFor(() => expect(document.querySelector('[data-vdl-root]')).not.toBeNull());
    await act(async () => {
      musicTab().click();
    });
    expect(musicTab()).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(document.querySelector('[data-vdl-root]')).toBeNull());
    await screen.findByRole('tab', { name: /Downloads/ });
  });

  it('lands on the games view for ?media=games with set extraction and hash verification tabs', async () => {
    server.use(
      http.get('/api/games/downloads', () =>
        HttpResponse.json({
          downloads: [
            {
              id: 10,
              wishlist_id: 1,
              game_id: 1,
              game_name: 'Alpha Quest (USA)',
              system: 'snes',
              system_name: 'Super Nintendo',
              source: 'soulseek',
              release_title: 'Alpha Quest (USA).sfc',
              indexer_name: null,
              size_bytes: 65536,
              is_set_pack: false,
              is_upgrade: false,
              upgrade_reason: null,
              status: 'completed',
              progress: 100,
              speed_bps: 0,
              eta_seconds: null,
              error: null,
              verification_status: 'passed',
              verification_detail: 'DAT hash verified (1 ROM(s) filed)',
              filed_filename: 'Alpha Quest (USA).sfc',
              seeding_status: 'none',
              created_at: '2026-12-12T10:00:00Z',
              completed_at: '2026-12-12T10:01:00Z',
              updated_at: '2026-12-12T10:01:00Z',
            },
          ],
          jobs: [
            {
              id: 1,
              download_id: 10,
              game_id: 1,
              game_name: 'Alpha Quest (USA)',
              system: 'snes',
              job_type: 'set_extraction',
              source: 'torrent',
              title: 'No-Intro SNES Complete Set',
              status: 'completed',
              detail: 'Extracted 1 wanted ROM(s)',
              stats: { inspected: 120, wanted_extracted: 1, unwanted_skipped: 119 },
              created_at: '2026-12-12T10:00:00Z',
              updated_at: '2026-12-12T10:00:00Z',
            },
            {
              id: 2,
              download_id: 10,
              game_id: 1,
              game_name: 'Alpha Quest (USA)',
              system: 'snes',
              job_type: 'hash_verification',
              source: 'soulseek',
              title: 'Alpha Quest (USA).sfc',
              status: 'passed',
              detail: 'hash verified against the DAT',
              stats: { sha1: 'abc123' },
              created_at: '2026-12-12T10:01:00Z',
              updated_at: '2026-12-12T10:01:00Z',
            },
            {
              id: 3,
              download_id: 11,
              game_id: 2,
              game_name: 'Beta Saga (Europe)',
              system: 'snes',
              job_type: 'hash_verification',
              source: 'torrent',
              title: 'Beta Saga [b1].sfc',
              status: 'failed',
              detail: 'bad_dump: filename carries a bad-dump marker',
              stats: { classification: 'bad_dump' },
              created_at: '2026-12-12T10:02:00Z',
              updated_at: '2026-12-12T10:02:00Z',
            },
          ],
          counts: {
            total: 1,
            active: 0,
            queued: 0,
            downloading: 0,
            extracting: 0,
            verifying: 0,
            completed: 1,
            failed: 0,
            hash_failed: 0,
            set_extractions: 1,
            verifications_passed: 1,
            verifications_failed: 1,
          },
        }),
      ),
    );
    renderRoute('/active-downloads?media=games');
    await screen.findByRole('tab', { name: 'Games' });
    expect(gamesTab()).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(document.querySelector('[data-gdl-root]')).not.toBeNull());
    expect(await screen.findByText('Alpha Quest (USA)')).toBeInTheDocument();
    // Switch to Set Extractions job tab
    await act(async () => {
      screen.getByRole('tab', { name: /Set Extractions/ }).click();
    });
    expect(await screen.findByText('No-Intro SNES Complete Set')).toBeInTheDocument();
    // Switch to Hash Verification job tab (passed / failed)
    await act(async () => {
      screen.getByRole('tab', { name: /Hash Verification/ }).click();
    });
    expect(await screen.findByText('Beta Saga [b1].sfc')).toBeInTheDocument();
    expect(document.querySelector('[data-gdl-job="2"] [data-slot="badge"]')?.textContent).toBe(
      'Passed',
    );
    expect(document.querySelector('[data-gdl-job="3"] [data-slot="badge"]')?.textContent).toBe(
      'Failed',
    );
  });

  it('says plainly when a game download is stuck, and offers try another and keep waiting', async () => {
    const hits: string[] = [];
    const row = (id: number, name: string, stall: unknown, status = 'downloading') => ({
      id,
      wishlist_id: id,
      game_id: id,
      game_name: name,
      system: 'snes',
      system_name: 'Super Nintendo',
      source: 'torrent',
      release_title: `${name} SNES`,
      indexer_name: 'Tracker',
      size_bytes: 65536,
      is_set_pack: false,
      is_upgrade: false,
      upgrade_reason: null,
      status,
      progress: 0,
      speed_bps: 0,
      eta_seconds: null,
      error: status === 'failed' ? 'No seeds or peers for 46 min' : null,
      verification_status: 'pending',
      verification_detail: null,
      filed_filename: null,
      seeding_status: 'none',
      stall,
      attempt: 3,
      blocklisted: status === 'failed',
      created_at: '2026-12-12T10:00:00Z',
      completed_at: null,
      updated_at: '2026-12-12T10:00:00Z',
    });
    server.use(
      http.get('/api/games/downloads', () =>
        HttpResponse.json({
          downloads: [
            row(21, 'Stuck Quest', {
              kind: 'no_peers',
              text: 'No peers for 32 min, trying another release in 13 min',
              attempt: 1,
              snoozed: false,
              can_snooze: true,
            }),
            row(22, 'Queued Kart', {
              kind: 'queued',
              text: "Waiting in the download client's queue",
              attempt: 1,
              snoozed: false,
              can_snooze: false,
            }),
            row(
              23,
              'Gone Saga',
              {
                kind: 'gave_up',
                text: 'Stalled, tried 3 releases',
                attempt: 3,
                snoozed: false,
                can_snooze: false,
              },
              'failed',
            ),
          ],
          jobs: [],
          counts: {
            total: 3,
            active: 2,
            queued: 0,
            downloading: 2,
            extracting: 0,
            verifying: 0,
            completed: 0,
            failed: 1,
            hash_failed: 0,
            set_extractions: 0,
            verifications_passed: 0,
            verifications_failed: 0,
          },
        }),
      ),
      http.post('/api/games/downloads/:id/retry', async ({ params, request }) => {
        const body = (await request.json()) as { delete_files?: boolean };
        hits.push(`retry ${String(params.id)}${body.delete_files ? ' delete' : ''}`);
        return HttpResponse.json({ outcome: 'retrying', reason: 'skipped', download: null });
      }),
      http.post('/api/games/downloads/:id/allow-again', ({ params }) => {
        hits.push(`allow ${String(params.id)}`);
        return HttpResponse.json({ allowed: true });
      }),
      http.post('/api/games/downloads/:id/keep-waiting', ({ params }) => {
        hits.push(`keep ${String(params.id)}`);
        return HttpResponse.json({ download: null });
      }),
    );
    // the SoulSync confirm: no the first time, then yes
    const answers = [false, true, true];
    const asked: { message?: string; destructive?: boolean }[] = [];
    window.showConfirmDialog = (opts) => {
      asked.push(opts ?? {});
      return Promise.resolve(answers.shift() ?? false);
    };
    renderRoute('/active-downloads?media=games');
    expect(
      await screen.findByText('No peers for 32 min, trying another release in 13 min'),
    ).toBeInTheDocument();
    expect(screen.getByText("Waiting in the download client's queue")).toBeInTheDocument();
    expect(
      screen.getByText('Stalled, tried 3 releases · No seeds or peers for 46 min'),
    ).toBeInTheDocument();
    // only the stuck one gets the button on its row (the queued one is the client's call)
    const stuckRow = document.querySelector('[data-gdl-row="21"]') as HTMLElement;
    const queuedRow = document.querySelector('[data-gdl-row="22"]') as HTMLElement;
    expect(queuedRow.textContent).not.toContain('Try another');
    const tryAnother = () =>
      Array.from(stuckRow.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Try another'),
      ) as HTMLButtonElement;
    // asked first, and nothing happens on no
    await act(async () => {
      tryAnother().click();
    });
    await waitFor(() => expect(asked).toHaveLength(1));
    expect(asked[0].message).toContain('What it has downloaded stays on disk');
    expect(asked[0].destructive).toBe(false);
    expect(hits).toEqual([]);
    // yes: dropped, its files kept
    await act(async () => {
      tryAnother().click();
    });
    await waitFor(() => expect(hits).toContain('retry 21'));
    // the queued one only has it in its menu, behind the confirm, here with delete
    await act(async () => {
      fireEvent.click(queuedRow.querySelector('.dlc-more') as HTMLElement);
    });
    await act(async () => {
      fireEvent.click(
        screen.getByRole('menuitem', { name: 'Try another release and delete this one' }),
      );
    });
    await waitFor(() => expect(hits).toContain('retry 22 delete'));
    expect(asked[2].destructive).toBe(true);
    // a release given up on can be allowed again
    await act(async () => {
      fireEvent.click(
        (document.querySelector('[data-gdl-row="23"]') as HTMLElement).querySelector(
          '.dlc-more',
        ) as HTMLElement,
      );
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('menuitem', { name: 'Allow this release again' }));
    });
    await waitFor(() => expect(hits).toContain('allow 23'));
    // the drawer has keep waiting
    await act(async () => {
      stuckRow.click();
    });
    await act(async () => {
      screen.getByRole('button', { name: 'Keep waiting' }).click();
    });
    await waitFor(() => expect(hits).toContain('keep 21'));
    Reflect.deleteProperty(window, 'showConfirmDialog');
    // a long walk through the page: 11 s alone, so give it room under load
  }, 30_000);

  it('lists blocked releases after clear failed, with allow again and allow all', async () => {
    const hits: string[] = [];
    const blocked = (id: number, gameId: number, name: string, skipped = false) => ({
      id,
      game_id: gameId,
      game_name: name,
      release_title: `${name} r${id}`,
      source: 'torrent',
      reason: 'No seeds or peers for 46 min',
      skipped_by_user: skipped,
      created_at: '2026-12-12T10:00:00Z',
    });
    server.use(
      http.get('/api/games/downloads/blocklist', () =>
        HttpResponse.json({
          releases: [
            blocked(31, 7, 'Stuck Quest'),
            blocked(30, 7, 'Stuck Quest', true),
            blocked(29, 8, 'Lone Kart'),
          ],
        }),
      ),
      http.post('/api/games/downloads/:id/allow-again', ({ params }) => {
        hits.push(`allow ${String(params.id)}`);
        return HttpResponse.json({ allowed: true });
      }),
      http.post('/api/games/downloads/blocklist/clear', async ({ request }) => {
        const body = (await request.json()) as { game_id?: number };
        hits.push(`clear ${String(body.game_id)}`);
        return HttpResponse.json({ cleared: 2 });
      }),
    );
    renderRoute('/active-downloads?media=games');
    const tab = await screen.findByRole('tab', { name: /Blocked releases/ });
    await act(async () => {
      tab.click();
    });
    expect(await screen.findByText('Stuck Quest r31')).toBeInTheDocument();
    expect(screen.getByText('Stuck Quest · You skipped it')).toBeInTheDocument();
    expect(screen.getByText('Lone Kart · No seeds or peers for 46 min')).toBeInTheDocument();
    const rowOf = (id: number) =>
      document.querySelector(`[data-blocked-id="${id}"]`) as HTMLElement;
    const button = (id: number, label: string) =>
      Array.from(rowOf(id).querySelectorAll('button')).find((b) =>
        b.textContent?.startsWith(label),
      ) as HTMLButtonElement | undefined;
    // one game's releases share an allow all; a game with one release doesn't need it
    expect(button(29, 'Allow all')).toBeUndefined();
    await act(async () => {
      button(29, 'Allow again')?.click();
    });
    await waitFor(() => expect(hits).toContain('allow 29'));
    await act(async () => {
      button(31, 'Allow all 2')?.click();
    });
    await waitFor(() => expect(hits).toContain('clear 7'));
  });

  it("shows the paused breaker and each wish's attempts, with resume and reset", async () => {
    const hits: string[] = [];
    let paused = true;
    const counts = {
      total: 0,
      active: 0,
      queued: 0,
      downloading: 0,
      extracting: 0,
      verifying: 0,
      completed: 0,
      failed: 0,
      hash_failed: 0,
      set_extractions: 0,
      verifications_passed: 0,
      verifications_failed: 0,
    };
    server.use(
      http.get('/api/games/downloads', () =>
        HttpResponse.json({
          downloads: [],
          jobs: [],
          counts,
          guard: {
            paused,
            reason: paused
              ? '31 game downloads started in 10 minutes, more than the 30 limit.'
              : null,
            paused_at: null,
            limit: 30,
            window_min: 10,
            recent_grabs: 31,
          },
          wishes: [
            {
              wishlist_id: 34,
              game_id: 31254,
              game_name: 'Legend of Zelda, The (Europe) (Rev 1) (Virtual Console)',
              system: 'nes',
              status: 'not_found',
              monitored: true,
              attempts: 8,
              budget: 8,
              search_misses: 0,
              stopped_reason: 'Stopped after 8 downloads: none verified as this game.',
              stopped_at: '2026-12-17T10:00:00Z',
              last_result: null,
              last_searched_at: null,
              blocked_count: 2,
              active_count: 1,
            },
          ],
        }),
      ),
      http.post('/api/games/downloads/resume', () => {
        hits.push('resume');
        paused = false;
        return HttpResponse.json({ paused: false });
      }),
      http.get('/api/games/downloads/wishes/34/blocklist', () =>
        HttpResponse.json({
          entries: [
            {
              id: 1,
              kind: 'ref',
              label: 'The Legend of Zelda.nes',
              reason: 'Rejected',
              created_at: null,
            },
            { id: 2, kind: 'peer', label: 'gtdave', reason: '3 failures', created_at: null },
          ],
        }),
      ),
      http.post('/api/games/downloads/wishes/34/reset', async ({ request }) => {
        const body = (await request.json()) as { clear_blocklist?: boolean };
        hits.push(body.clear_blocklist ? 'clear-blocklist' : 'reset');
        return HttpResponse.json({
          wishlist_id: 34,
          status: 'wanted',
          blocklist_cleared: Boolean(body.clear_blocklist),
        });
      }),
      http.post('/api/games/downloads/wishes/34/loop-cleanup', () => {
        hits.push('cleanup');
        return HttpResponse.json({
          wishlist_id: 34,
          game_name: 'Zelda',
          active: 1,
          cancelled: 1,
          downloads: 9,
          rewritten: [{ file: 'nes/Zelda.nes', times: 290 }],
          duplicates: [],
          slskd_leftovers: [],
          slskd_leftover_bytes: 0,
        });
      }),
    );
    window.showConfirmDialog = vi.fn(() => Promise.resolve(true));
    renderRoute('/active-downloads?media=games');
    expect(await screen.findByText('Game downloads are paused.')).toBeInTheDocument();
    await act(async () => {
      screen.getByRole('button', { name: 'Resume downloads' }).click();
    });
    await waitFor(() => expect(hits).toContain('resume'));
    await waitFor(() => expect(screen.queryByText('Game downloads are paused.')).toBeNull());

    const tab = await screen.findByRole('tab', { name: /Wish attempts/ });
    await act(async () => {
      tab.click();
    });
    expect(await screen.findByText(/8 of 8 downloads used/)).toBeInTheDocument();
    expect(screen.getByText(/Stopped after 8 downloads/)).toBeInTheDocument();
    await act(async () => {
      screen.getByRole('button', { name: 'Blocklist' }).click();
    });
    expect(await screen.findByText('gtdave')).toBeInTheDocument();
    await act(async () => {
      screen.getByRole('button', { name: 'Reset attempts' }).click();
    });
    await waitFor(() => expect(hits).toContain('reset'));
    await act(async () => {
      screen.getByRole('button', { name: 'Clear blocklist' }).click();
    });
    await waitFor(() => expect(hits).toContain('clear-blocklist'));
    await act(async () => {
      screen.getByRole('button', { name: 'Stop its downloads' }).click();
    });
    await waitFor(() => expect(hits).toContain('cleanup'));
    expect(window.showConfirmDialog).toHaveBeenCalled();
    expect(
      await screen.findByText(/written more than once \(nes\/Zelda\.nes: 290 times\)/),
    ).toBeInTheDocument();
    Reflect.deleteProperty(window, 'showConfirmDialog');
  }, 30_000);
});
