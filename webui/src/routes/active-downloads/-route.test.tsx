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
  return render(<AppRouterProvider router={router} queryClient={queryClient} />);
}

const row = (over: Record<string, unknown> = {}) => ({
  task_id: 't1',
  title: 'Xtal',
  artist: 'Aphex Twin',
  album: 'SAW',
  artwork: '',
  status: 'downloading',
  progress: 40,
  error: null,
  verification_status: null,
  batch_id: '',
  batch_name: '',
  batch_source: '',
  playlist_id: 'p1',
  track_index: 0,
  batch_total: 1,
  timestamp: 0,
  priority: 0,
  quality: '',
  is_persistent_history: false,
  ...over,
});

function stub({
  downloads = [] as unknown[],
  batches = [] as unknown[],
  history = [] as unknown[],
  quarantine = [] as unknown[],
  acoustid = { success: true, acoustid_enabled: true, require_verified: false },
} = {}) {
  server.use(
    http.get('/api/downloads/all', () => HttpResponse.json({ success: true, downloads, batches })),
    http.get('/api/downloads/batch-history', () => HttpResponse.json({ success: true, history })),
    http.get('/api/verification/config', () => HttpResponse.json(acoustid)),
    http.get('/api/quarantine/list', () =>
      HttpResponse.json({ success: true, entries: quarantine }),
    ),
  );
}

beforeEach(() => {
  window.SoulSyncWebShellBridge = createShellBridge();
  stub();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

/** The page is on screen once its title has painted. */
// the page name: the first view's pill is called Downloads too
const settled = () => screen.findByRole('heading', { level: 1, name: 'Downloads' });

describe('the active-downloads route', () => {
  it('renders without the shell’s .page class', async () => {
    // `.page { display: none }` and the shell only adds `.active` for legacy
    // pages, so a React page wearing it renders invisibly with every other
    // test still green. This is the label-detail trap.
    const { container } = renderRoute();
    await settled();
    const host = document.getElementById('webui-react-root') ?? container;
    expect(host.querySelector('.page')).toBeNull();
  });

  it('renders the layout the stylesheet expects', async () => {
    const { container } = renderRoute();
    await settled();
    expect(container.querySelector('.adl-layout')).not.toBeNull();
    expect(container.querySelector('.adl-main')).not.toBeNull();
    expect(container.querySelector('.adl-container')).not.toBeNull();
    // the 366px side panel is dead — batches are groups in the main list now
    expect(container.querySelector('#adl-batch-panel')).toBeNull();
    expect(container.querySelector('#adl-view-tabs')).not.toBeNull();
  });

  it('keeps the ids the helper tour points at', async () => {
    // helper.js targets .adl-container, #adl-filter-pills, #adl-count,
    // #adl-list and #adl-actions. querySelector returns null for a missing one
    // and the tour step silently highlights nothing.
    const { container } = renderRoute();
    await settled();
    expect(container.querySelector('.adl-container')).not.toBeNull();
    expect(container.querySelector('#adl-filter-pills')).not.toBeNull();
    expect(container.querySelector('#adl-list')).not.toBeNull();
    expect(container.querySelector('#adl-actions')).not.toBeNull();
    expect(container.querySelector('#adl-count')).not.toBeNull();
  });

  it('lists what the server sent', async () => {
    stub({ downloads: [row(), row({ task_id: 't2', title: 'Tha', status: 'completed' })] });
    const { container } = renderRoute();
    await settled();

    await waitFor(() => expect(container.querySelectorAll('.dlc-row')).toHaveLength(2));
    // the counts live on the filter chips; a zero chip shows no number
    const chip = (f: string) =>
      container.querySelector(`#adl-filter-pills [data-filter="${f}"] b`)?.textContent ?? '';
    expect([chip('all'), chip('active'), chip('queued'), chip('completed')]).toEqual([
      '2',
      '1',
      '',
      '1',
    ]);
  });

  it('shows the empty state with nothing to list', async () => {
    const { container } = renderRoute();
    await settled();
    await waitFor(() => expect(container.querySelector('#adl-empty')).not.toBeNull());
    expect(container.querySelector('#adl-empty')?.textContent).toContain('Nothing downloading');
  });

  it('filters the list when a pill is clicked', async () => {
    stub({
      downloads: [
        row({ task_id: 'a', status: 'downloading' }),
        row({ task_id: 'b', status: 'completed' }),
      ],
    });
    const { container } = renderRoute();
    await settled();
    await waitFor(() => expect(container.querySelectorAll('.dlc-row')).toHaveLength(2));

    const completed = container.querySelector('[data-filter="completed"]') as HTMLElement;
    act(() => completed.click());

    await waitFor(() => expect(container.querySelectorAll('.dlc-row')).toHaveLength(1));
    expect(container.querySelector('.dlc-title')?.textContent).toBe('Xtal');
  });

  it('renders a batch as a list group with the panel card promoted to its header', async () => {
    stub({
      batches: [
        {
          batch_id: 'b1',
          playlist_id: 'p1',
          batch_name: 'My Batch',
          source_page: 'wishlist',
          phase: 'downloading',
          total: 10,
          completed: 3,
          failed: 0,
          active: 1,
          queued: 6,
        },
      ],
      downloads: [row({ task_id: 'bt1', batch_id: 'b1', batch_name: 'My Batch' })],
    });
    const withBatch = renderRoute();
    await settled();
    await waitFor(() => expect(withBatch.container.querySelector('.dlc-group')).not.toBeNull());
    expect(withBatch.container.querySelector('.dlc-gtitle')?.textContent).toBe('My Batch');
    expect(withBatch.container.querySelector('.dlc-gphase')?.textContent).toContain('3/10 tracks');
    // live batch groups start open, with real rows inside
    expect(withBatch.container.querySelectorAll('.dlc-group-rows .dlc-row')).toHaveLength(1);
  });

  it('shows the review banner and quarantine rows under the ⚠ filter', async () => {
    stub({
      downloads: [row({ task_id: 'u1', status: 'completed', verification_status: 'unverified' })],
      quarantine: [
        {
          id: 'q1',
          filename: 'bad.quarantined',
          original_filename: 'bad.flac',
          reason: 'duration mismatch',
          expected_track: 'Broken',
          expected_artist: 'Someone',
          group_key: 'g1',
          timestamp: '2026-07-30T10:00:00Z',
          size_bytes: 1,
          has_full_context: true,
          trigger: 'integrity',
          source_username: 'peer',
          source_filename: 'peer/bad.flac',
          thumb_url: '',
          quality: 'FLAC',
        },
      ],
    });
    const { container } = renderRoute();
    await settled();

    const review = container.querySelector('[data-filter="unverified"]') as HTMLElement;
    act(() => review.click());

    await waitFor(() => expect(container.querySelector('#verif-subview-banner')).not.toBeNull());
    // Unverified sub-view first.
    expect(container.querySelector('.dlc-tag-warn')?.textContent).toBe('Not confirmed');

    const quarPill = container.querySelector(
      '#verif-subview-banner [data-seg="quarantine"]',
    ) as HTMLElement;
    act(() => quarPill.click());

    await waitFor(() =>
      expect(container.querySelector('[data-quarantine-id="q1"]')).not.toBeNull(),
    );
    expect(container.querySelector('.dlc-tag-bad')?.textContent).toBe('Failed integrity check');
  });

  it('?open=recycle lands on the music recycle bin, then drops the param (#2128)', async () => {
    server.use(
      http.get('/api/deleted-files', () =>
        HttpResponse.json({ success: true, entries: [], total: 0, retention_days: 30 }),
      ),
    );
    const queryClient = createTestQueryClient();
    const history = createMemoryHistory({
      initialEntries: ['/active-downloads?media=music&open=recycle'],
    });
    const router = createAppRouter({ history, queryClient });
    const { container } = render(<AppRouterProvider router={router} queryClient={queryClient} />);
    await settled();
    await waitFor(() => expect(container.querySelector('#verif-subview-banner')).not.toBeNull());
    await waitFor(() => {
      const on = container.querySelector('#verif-subview-banner [aria-selected="true"]');
      expect(on?.textContent).toContain('Deleted');
    });
    await waitFor(() => expect(router.state.location.search).toEqual({ media: 'music' }));
  });

  it.each([
    ['review', 'Unverified'],
    ['quarantine', 'Quarantine'],
  ])("?open=%s, from the dashboard's row, lands on that review list", async (open, label) => {
    const queryClient = createTestQueryClient();
    const history = createMemoryHistory({
      initialEntries: [`/active-downloads?media=music&open=${open}`],
    });
    const router = createAppRouter({ history, queryClient });
    const { container } = render(<AppRouterProvider router={router} queryClient={queryClient} />);
    await settled();
    await waitFor(() => {
      const on = container.querySelector('#verif-subview-banner [aria-selected="true"]');
      expect(on?.textContent).toContain(label);
    });
    await waitFor(() => expect(router.state.location.search).toEqual({ media: 'music' }));
  });

  it('collapses to quarantine-only when require_verified is on', async () => {
    // Not just when AcoustID is off — with require_verified the unverified
    // queue can never have anything in it.
    stub({ acoustid: { success: true, acoustid_enabled: true, require_verified: true } });
    const { container } = renderRoute();
    await settled();

    await waitFor(() =>
      expect(container.querySelector('[data-filter="unverified"]')?.textContent).toBe('Quarantine'),
    );

    act(() => (container.querySelector('[data-filter="unverified"]') as HTMLElement).click());
    await waitFor(() => expect(container.querySelector('#verif-subview-banner')).not.toBeNull());
    const pills = [...container.querySelectorAll('#verif-subview-banner .dlc-seg-btn')];
    // unverified is gone; quarantine and the deleted bin remain
    expect(pills).toHaveLength(2);
    expect(pills[0].textContent).toContain('Quarantine');
    expect(pills[1].textContent).toContain('Deleted');
  });

  it('the review badge counts only what the views can show', async () => {
    // "hundreds in the quarantine badge, list empty" (aug 25): with no
    // unverified view possible, unverified rows must not inflate the pill
    stub({ acoustid: { success: true, acoustid_enabled: false, require_verified: false } });
    server.use(
      http.get('/api/review-queue/summary', () =>
        HttpResponse.json({ success: true, quarantine: 2, unverified: 300, total: 302 }),
      ),
    );
    const { container } = renderRoute();
    await settled();
    await waitFor(() =>
      expect(container.querySelector('[data-filter="unverified"] .dlh-badge')?.textContent).toBe(
        '2',
      ),
    );
  });

  it('has no action menu when there is nothing to act on', async () => {
    const { container } = renderRoute();
    await settled();
    await waitFor(() => expect(container.querySelector('#adl-empty')).not.toBeNull());
    expect(container.querySelector('#adl-actions .dlc-more')).toBeNull();
  });

  it('puts cancel all and clear finished in the menu once there is work and history', async () => {
    stub({
      downloads: [row({ status: 'queued' }), row({ task_id: 't2', status: 'completed' })],
    });
    const { container } = renderRoute();
    await settled();
    await waitFor(() => expect(container.querySelector('#adl-actions .dlc-more')).not.toBeNull());
    fireEvent.click(container.querySelector('#adl-actions .dlc-more') as HTMLElement);
    expect(document.querySelector('.lib-menu .dlh-act-cancel-all')?.textContent).toContain(
      'Cancel all (1)',
    );
    expect(document.querySelector('.lib-menu .dlh-act-clear')?.textContent).toContain(
      'Clear finished (1)',
    );
  });

  it('clears failed rows without asking, and without retrying them', async () => {
    const posted: unknown[] = [];
    server.use(
      http.post('/api/downloads/clear-completed', async ({ request }) => {
        posted.push(await request.json());
        return HttpResponse.json({ success: true, cleared: 1, total_cleared: 1 });
      }),
    );
    const confirm = vi.fn(async () => true);
    window.showConfirmDialog = confirm;
    stub({
      downloads: [
        row({ task_id: 'f1', status: 'failed', error: 'No sources' }),
        row({ task_id: 'c1', status: 'completed' }),
      ],
    });
    const { container } = renderRoute();
    await settled();
    await waitFor(() => expect(container.querySelector('#adl-actions .dlc-more')).not.toBeNull());
    fireEvent.click(container.querySelector('#adl-actions .dlc-more') as HTMLElement);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Clear failed (1)' }));
    await waitFor(() => expect(posted).toEqual([{ scope: 'failed' }]));
    expect(confirm).not.toHaveBeenCalled();
  });

  it('offers Remove from list on a failed row and posts its task id', async () => {
    const posted: unknown[] = [];
    server.use(
      http.post('/api/downloads/remove', async ({ request }) => {
        posted.push(await request.json());
        return HttpResponse.json({ success: true });
      }),
    );
    stub({ downloads: [row({ task_id: 'f1', status: 'failed', error: 'No sources' })] });
    const { container } = renderRoute();
    await settled();
    const failedRow = await waitFor(() => {
      const el = container.querySelector('[data-task-id="f1"]');
      expect(el).not.toBeNull();
      return el as HTMLElement;
    });
    fireEvent.click(failedRow.querySelector('.dlc-more') as HTMLElement);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Remove from list' }));
    await waitFor(() => expect(posted).toEqual([{ task_id: 'f1' }]));
  });

  it('survives every endpoint failing', async () => {
    // A downloads page that white-screens because one poll 500'd is worse
    // than one showing an empty list.
    server.use(
      http.get('/api/downloads/all', () => HttpResponse.error()),
      http.get('/api/downloads/batch-history', () => HttpResponse.error()),
      http.get('/api/verification/config', () => HttpResponse.error()),
      http.get('/api/quarantine/list', () => HttpResponse.error()),
    );
    const { container } = renderRoute();
    await settled();
    await waitFor(() => expect(container.querySelector('#adl-empty')).not.toBeNull());
    expect(container.querySelector('.adl-layout')).not.toBeNull();
  });
});
