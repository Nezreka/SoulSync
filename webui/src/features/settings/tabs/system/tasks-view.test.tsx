import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import {
  span,
  stateWords,
  taskLine,
  TasksView,
  type TaskRow,
  type TasksPayload,
} from './tasks-view';

afterEach(() => {
  Reflect.deleteProperty(window, 'showConfirmDialog');
  Reflect.deleteProperty(window, 'showToast');
});

const NOW = 1_800_000_000;

function task(over: Partial<TaskRow>): TaskRow {
  return {
    id: 'enrichment:deezer',
    label: 'Deezer',
    side: 'music',
    group: 'Enrichment',
    state: 'idle',
    detail: 'nothing to do',
    started_at: null,
    last_run: null,
    normal_seconds: null,
    stuck: false,
    stuck_why: '',
    waiting_on: null,
    controls: [],
    memory_bytes: null,
    ...over,
  };
}

const PAUSED_MB = {
  service: 'musicbrainz',
  label: 'MusicBrainz',
  state: 'paused' as const,
  paused: true,
  paused_until: NOW + 600,
  seconds_left: 600,
  reason: 'could not connect',
  failures_in_a_row: 0,
};

function serve(payload: TasksPayload, posts: string[] = []) {
  server.use(
    http.get('*/api/system/tasks', () =>
      HttpResponse.json({ success: true, now: NOW, ...payload }),
    ),
    http.post('*/api/*', ({ request }) => {
      posts.push(new URL(request.url).pathname);
      return HttpResponse.json({ success: true });
    }),
  );
  return posts;
}

describe('the words', () => {
  it('spans read plainly', () => {
    expect(span(40)).toBe('40 s');
    expect(span(180)).toBe('3 min');
    expect(span(2 * 3600 + 300)).toBe('2 h 5 min');
  });

  it('stuck beats everything, waiting is not paused by hand', () => {
    expect(stateWords(task({ state: 'running', stuck: true })).words).toBe('Stuck');
    expect(stateWords(task({ state: 'paused', waiting_on: PAUSED_MB })).words).toBe('Waiting');
    expect(stateWords(task({ state: 'paused' })).words).toBe('Paused');
    expect(stateWords(task({ state: 'failed' })).tone).toBe('bad');
  });

  it('a running task says for how long against its usual', () => {
    const line = taskLine(
      task({ state: 'running', detail: 'Dead files', running_for: 4000, normal_seconds: 600 }),
      NOW,
    );
    expect(line).toBe('Dead files · for 1 h 6 min, usually 10 min');
    expect(taskLine(task({ last_run: NOW - 120 }), NOW)).toBe(
      'nothing to do · last finished 2 min ago',
    );
  });
});

describe('the Tasks pill', () => {
  it('lists the workers by group with their controls, and pauses one', async () => {
    const posts = serve({
      tasks: [
        task({
          controls: [{ label: 'Pause', method: 'POST', url: '/api/enrichment/deezer/pause' }],
        }),
        task({
          id: 'repair',
          label: 'Library maintenance',
          group: 'Maintenance',
          state: 'running',
          detail: 'Dead files',
          running_for: 60,
        }),
      ],
      services: [{ ...PAUSED_MB, state: 'ok', paused: false, paused_until: null, reason: '' }],
    });
    render(<TasksView shown />);
    const row = (await screen.findByText('Deezer')).closest('[data-task]') as HTMLElement;
    expect(within(row).getByText('Idle')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Maintenance' })).toBeInTheDocument();
    expect(screen.getByText(/every outside service answering/)).toBeInTheDocument();
    fireEvent.click(within(row).getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(posts).toEqual(['/api/enrichment/deezer/pause']));
  });

  it('music and video are told apart only while both run (#2973)', async () => {
    serve({ tasks: [task({})], services: [] });
    render(<TasksView shown />);
    await screen.findByText('Deezer');
    expect(screen.getByRole('radiogroup', { name: 'Show' })).toBeInTheDocument();
    cleanup();
    window.SOULSYNC_SIDES_OFF = ['video'];
    render(<TasksView shown />);
    await screen.findByText('Deezer');
    expect(screen.queryByRole('radiogroup', { name: 'Show' })).toBeNull();
    delete window.SOULSYNC_SIDES_OFF;
  });

  it('a paused service says until when and resumes', async () => {
    const posts = serve({ tasks: [], services: [PAUSED_MB] });
    render(<TasksView shown />);
    const row = (await screen.findByText('MusicBrainz')).closest('[data-service]') as HTMLElement;
    expect(within(row).getByText(/Paused until .* \(could not connect\)/)).toBeInTheDocument();
    expect(screen.getByText(/1 service paused/)).toBeInTheDocument();
    fireEvent.click(within(row).getByRole('button', { name: 'Resume' }));
    await waitFor(() => expect(posts).toEqual(['/api/rate-monitor/outages/musicbrainz/resume']));
  });

  it('a stuck run is marked and Stop asks first', async () => {
    const confirm = vi.fn(async () => false);
    window.showConfirmDialog = confirm as never;
    const posts = serve({
      tasks: [
        task({
          id: 'repair',
          label: 'Library maintenance',
          group: 'Maintenance',
          state: 'running',
          stuck: true,
          stuck_why: 'this run has gone far longer than the last one',
          controls: [{ label: 'Stop', method: 'POST', url: '/api/repair/jobs/x/stop' }],
        }),
      ],
      services: [],
    });
    render(<TasksView shown />);
    const row = (await screen.findByText('Library maintenance')).closest(
      '[data-task]',
    ) as HTMLElement;
    expect(within(row).getByText('Stuck')).toBeInTheDocument();
    expect(screen.getByText(/1 needs a look/)).toBeInTheDocument();
    fireEvent.click(within(row).getByRole('button', { name: 'Stop' }));
    await waitFor(() => expect(confirm).toHaveBeenCalled());
    expect(posts).toEqual([]);
  });

  it('filters to one side', async () => {
    serve({
      tasks: [
        task({}),
        task({
          id: 'video-repair',
          label: 'Video maintenance',
          side: 'video',
          group: 'Maintenance',
        }),
      ],
      services: [],
    });
    render(<TasksView shown />);
    await screen.findByText('Video maintenance');
    fireEvent.click(screen.getByRole('radio', { name: 'Music' }));
    expect(screen.queryByText('Video maintenance')).toBeNull();
    expect(screen.getByText('Deezer')).toBeInTheDocument();
  });

  it('a member is told it is the admins', async () => {
    server.use(
      http.get('*/api/system/tasks', () => HttpResponse.json({ success: false }, { status: 403 })),
    );
    render(<TasksView shown />);
    expect(
      await screen.findByText('Only an admin can see the background tasks.'),
    ).toBeInTheDocument();
  });

  it('asks nothing while the pill is not shown', async () => {
    let asked = 0;
    server.use(
      http.get('*/api/system/tasks', () => {
        asked += 1;
        return HttpResponse.json({ success: true, tasks: [], services: [] });
      }),
    );
    render(<TasksView shown={false} />);
    await new Promise((r) => setTimeout(r, 50));
    expect(asked).toBe(0);
  });
});
