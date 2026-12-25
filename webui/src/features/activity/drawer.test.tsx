/**
 * The Activity drawer (#2769): opened through window.SoulSyncJobs (the
 * bell), it lists the running jobs and the recent ones from /api/jobs,
 * shows a control only where the server offered it, sends it to that job by
 * its id, and opens again after a refresh on the same job without ever
 * starting one.
 */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import type { ActivityJob, ActivityPayload } from './api';

import { elapsedNow, formatDuration, fraction, progressText } from './format';
import { JobsActivityHost, OPEN_KEY, installJobsApi, rememberedTab } from './host';

const NOW = Date.now() / 1000;

function job(over: Partial<ActivityJob>): ActivityJob {
  return {
    key: 'games:abc',
    source: 'games',
    id: 'abc',
    type: 'Game indexing',
    title: 'Index Batocera',
    scope: 'Batocera',
    state: 'running',
    phase: 'Hashing SNES',
    started_at: NOW - 600,
    finished_at: null,
    elapsed_s: 600,
    progress: { done: 40, total: 100, unit: 'files' },
    summary: '',
    error: null,
    link: { href: '/games/import', label: 'Open Games import' },
    owner: null,
    controls: ['pause', 'cancel'],
    ...over,
  };
}

function payload(over: Partial<ActivityPayload> = {}): ActivityPayload {
  const active = over.active ?? [job({})];
  const waiting = active.filter((a) => a.state === 'paused' || a.state === 'interrupted').length;
  return {
    success: true,
    running: active.length - waiting,
    waiting,
    active,
    sources: [
      { key: 'games', label: 'Games' },
      { key: 'automations', label: 'Automations' },
    ],
    is_admin: true,
    days: 7,
    ...over,
  };
}

interface Hits {
  reads: string[];
  posts: string[];
}

function serve(body: () => ActivityPayload): Hits {
  const hits: Hits = { reads: [], posts: [] };
  server.use(
    http.get('*/api/jobs', ({ request }) => {
      const url = new URL(request.url);
      hits.reads.push(url.search);
      const b = body();
      if (url.searchParams.get('history') === '0') {
        const { history: _drop, ...rest } = b;
        return HttpResponse.json(rest);
      }
      return HttpResponse.json({ history: [], ...b });
    }),
    http.post('*/api/jobs/:source/:id/:action', ({ params }) => {
      hits.posts.push(`${params.source}/${params.id}/${params.action}`);
      return HttpResponse.json({
        success: true,
        job: job({ state: 'paused', controls: ['resume', 'cancel'] }),
      });
    }),
  );
  return hits;
}

function mount() {
  installJobsApi();
  render(<JobsActivityHost />);
  return window.SoulSyncJobs!;
}

beforeEach(() => window.sessionStorage.clear());
afterEach(() => {
  delete window.SoulSyncJobs;
  Reflect.deleteProperty(window, 'showConfirmDialog');
  window.sessionStorage.clear();
});

describe('the Activity drawer', () => {
  it('lists the running job with its type, scope, state, progress and link', async () => {
    serve(() => payload());
    const api = mount();
    expect(screen.queryByRole('dialog')).toBeNull();
    act(() => api.open());
    const dialog = await screen.findByRole('dialog', { name: 'Activity' });
    const row = await within(dialog).findByText('Index Batocera');
    const item = row.closest('li')!;
    expect(within(item).getByText('Game indexing')).toBeInTheDocument();
    expect(within(item).getByText(/Batocera/, { selector: 'span' })).toBeInTheDocument();
    expect(within(item).getByText('Running')).toBeInTheDocument();
    expect(within(item).getByText('Hashing SNES')).toBeInTheDocument();
    expect(within(item).getByRole('progressbar')).toHaveAttribute('aria-valuenow', '40');
    expect(within(item).getByText(/40 of 100 files/)).toBeInTheDocument();
    expect(within(item).getByRole('button', { name: /Open Games import/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Running\s*1/ })).toBeInTheDocument();
  });

  it('shows only the controls the server offered, and sends one to that job', async () => {
    const hits = serve(() =>
      payload({
        active: [
          job({}),
          job({
            key: 'automations:7',
            source: 'automations',
            id: '7',
            type: 'Automation',
            title: 'Nightly mix',
            controls: [],
            link: null,
          }),
        ],
      }),
    );
    const api = mount();
    act(() => api.open());
    const auto = (await screen.findByText('Nightly mix')).closest('li')!;
    expect(within(auto).queryByRole('button')).toBeNull();
    const games = screen.getByText('Index Batocera').closest('li')!;
    expect(within(games).queryByRole('button', { name: 'Resume' })).toBeNull();
    fireEvent.click(within(games).getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(hits.posts).toEqual(['games/abc/pause']));
  });

  it('says why when the server refuses a control', async () => {
    serve(() => payload());
    server.use(
      http.post('*/api/jobs/:source/:id/:action', () =>
        HttpResponse.json(
          { success: false, error: 'Only an admin can change this job.' },
          { status: 403 },
        ),
      ),
    );
    window.showConfirmDialog = vi.fn(async () => true);
    const api = mount();
    act(() => api.open());
    const games = (await screen.findByText('Index Batocera')).closest('li')!;
    fireEvent.click(within(games).getByRole('button', { name: 'Cancel' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Only an admin can change this job.',
    );
  });

  it('a cancel asks first, in the SoulSync confirm modal, and No sends nothing', async () => {
    const hits = serve(() => payload());
    const confirm = vi.fn(async () => false);
    window.showConfirmDialog = confirm;
    const api = mount();
    act(() => api.open());
    const games = (await screen.findByText('Index Batocera')).closest('li')!;
    fireEvent.click(within(games).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0]).toEqual([
      expect.objectContaining({ confirmText: 'Cancel job', destructive: true }),
    ]);
    expect(hits.posts).toEqual([]);
    confirm.mockResolvedValueOnce(true);
    fireEvent.click(within(games).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(hits.posts).toEqual(['games/abc/cancel']));
  });

  it('a paused or interrupted job is under Needs you, and says how long it ran', async () => {
    serve(() =>
      payload({
        active: [
          job({}),
          job({
            key: 'games:p',
            id: 'p',
            title: 'Index Retro',
            state: 'interrupted',
            elapsed_s: 2700,
            controls: ['resume', 'cancel'],
          }),
        ],
      }),
    );
    const api = mount();
    act(() => api.open());
    const needs = await screen.findByRole('region', { name: 'Needs you' });
    const item = within(needs).getByText('Index Retro').closest('li')!;
    expect(within(item).getByText(/ran 45m/)).toBeInTheDocument();
    expect(within(item).queryByText(/running 45m/)).toBeNull();
    expect(within(needs).queryByText('Index Batocera')).toBeNull();
    expect(screen.getByRole('list', { name: 'Running jobs' })).toHaveTextContent('Index Batocera');
    expect(screen.getByRole('list', { name: 'Running jobs' })).not.toHaveTextContent('Index Retro');
  });

  it('a failed library upgrade says Failed and why, and an admin retries it here', async () => {
    let admin = true;
    serve(() =>
      payload({
        is_admin: admin,
        active: [
          job({
            key: 'library-upgrade:upgrade-3',
            source: 'library-upgrade',
            id: 'upgrade-3',
            type: 'Library upgrade',
            title: 'The library upgrade failed',
            state: 'interrupted',
            error: 'disk full',
            controls: [],
            link: { href: '/library', label: 'Open Library' },
          }),
        ],
      }),
    );
    const asked: string[] = [];
    server.use(
      http.post('*/api/library/v2/import', async ({ request }) => {
        asked.push(await request.text());
        return HttpResponse.json(
          { success: false, error: 'Import already running' },
          { status: 409 },
        );
      }),
    );
    const api = mount();
    act(() => api.open());
    const needs = await screen.findByRole('region', { name: 'Needs you' });
    expect(within(needs).getByText('Failed')).toBeInTheDocument();
    expect(within(needs).queryByText('Stopped by a restart')).toBeNull();
    expect(within(needs).getByText('disk full')).toBeInTheDocument();
    fireEvent.click(within(needs).getByRole('button', { name: 'Retry now' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Import already running');
    // no reset, no force: it goes on from where it stopped
    expect(asked).toEqual(['']);
    admin = false;
    act(() => {
      window.dispatchEvent(new CustomEvent('ss:jobs-changed'));
    });
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Retry now' })).toBeNull());
    expect(screen.getByText('disk full')).toBeInTheDocument();
  });

  it('Show system is off until an admin turns it on, then the history asks for it', async () => {
    const hits = serve(() => payload({ active: [] }));
    const api = mount();
    act(() => api.open('recent'));
    const chip = await screen.findByRole('button', { name: 'Show system' });
    expect(chip).toHaveAttribute('aria-pressed', 'false');
    expect(hits.reads.some((q) => q.includes('system=1'))).toBe(false);
    fireEvent.click(chip);
    await waitFor(() => expect(hits.reads.some((q) => q.includes('system=1'))).toBe(true));
  });

  it('a member gets no Show system chip', async () => {
    serve(() => payload({ active: [], is_admin: false }));
    const api = mount();
    act(() => api.open('recent'));
    await screen.findByText('Nothing finished lately');
    expect(screen.queryByRole('button', { name: 'Show system' })).toBeNull();
  });

  it('Recent lists finished, failed and cancelled jobs with their summaries', async () => {
    serve(() =>
      payload({
        active: [],
        history: [
          job({
            key: 'games:old',
            id: 'old',
            state: 'done',
            finished_at: NOW - 60,
            summary: '120 verified',
            controls: [],
          }),
          job({
            key: 'automations:run-3',
            source: 'automations',
            id: 'run-3',
            type: 'Automation',
            title: 'Wishlist',
            state: 'failed',
            error: 'no source answered',
            controls: [],
            link: null,
          }),
        ],
      }),
    );
    const api = mount();
    act(() => api.open('recent'));
    expect(await screen.findByText('120 verified')).toBeInTheDocument();
    expect(screen.getByText('no source answered')).toBeInTheDocument();
    expect(screen.getByText('Failed')).toBeInTheDocument();
    // the filter: one source at a time
    fireEvent.click(screen.getByRole('button', { name: 'Automations' }));
    expect(screen.queryByText('120 verified')).toBeNull();
    expect(screen.getByText('no source answered')).toBeInTheDocument();
  });

  it('says so when nothing is running', async () => {
    serve(() => payload({ active: [] }));
    const api = mount();
    act(() => api.open());
    expect(await screen.findByText('Nothing running')).toBeInTheDocument();
  });

  it('opens again after a refresh on the same job, and only ever reads', async () => {
    const hits = serve(() => payload());
    const api = mount();
    act(() => api.open());
    await screen.findByText('Index Batocera');
    expect(window.sessionStorage.getItem(OPEN_KEY)).toBe('running');
    expect(rememberedTab()).toBe('running');
    act(() => api.close());
    await waitFor(() => expect(window.sessionStorage.getItem(OPEN_KEY)).toBeNull());
    expect(hits.posts).toEqual([]);
    expect(hits.reads.length).toBeGreaterThan(0);
  });

  it('reads again at once when the server nudges', async () => {
    const hits = serve(() => payload());
    const api = mount();
    act(() => api.open());
    await screen.findByText('Index Batocera');
    const before = hits.reads.length;
    act(() => {
      window.dispatchEvent(new CustomEvent('ss:jobs-changed'));
    });
    await waitFor(() => expect(hits.reads.length).toBeGreaterThan(before));
  });

  it('Escape closes it', async () => {
    serve(() => payload());
    const api = mount();
    act(() => api.open());
    const dialog = await screen.findByRole('dialog', { name: 'Activity' });
    fireEvent.keyDown(dialog, { key: 'Escape' });
    await waitFor(() => expect(api.isOpen()).toBe(false));
  });
});

describe('the formatting', () => {
  it('says durations, progress and elapsed time plainly', () => {
    expect(formatDuration(45)).toBe('45s');
    expect(formatDuration(725)).toBe('12m 05s');
    expect(formatDuration(7380)).toBe('2h 03m');
    expect(fraction(job({}))).toBe(0.4);
    expect(fraction(job({ progress: null }))).toBeNull();
    expect(fraction(job({ progress: { done: 5, total: null, unit: 'items' } }))).toBeNull();
    expect(progressText(job({}))).toBe('40 of 100 files');
    expect(progressText(job({ progress: { done: 58, total: 100, unit: '%' } }))).toBe('58%');
    expect(progressText(job({ progress: { done: 1536, total: 4096, unit: 'bytes' } }))).toBe(
      '1.5 KB of 4.0 KB',
    );
    expect(progressText(job({ progress: { done: 1204, total: null, unit: 'items' } }))).toBe(
      '1,204 items done',
    );
    expect(elapsedNow(job({}), 1000, 6000)).toBe(605);
    expect(elapsedNow(job({ state: 'paused' }), 1000, 6000)).toBe(600);
  });
});
