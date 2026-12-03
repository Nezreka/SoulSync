/**
 * Problems: the log's warnings and errors grouped, newest first; Open and
 * Reviewed; Mark reviewed and back; a problem's lines and a request's or
 * job's; the Health finding and article that explain it; Copy prompt and
 * stopping its links. A member can't get here.
 */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import type { Problem } from './api';
import type { ViewProps } from './view-props';

import { ProblemsView } from './problems';
import { useHelpStore } from './store';

const min = (m: number) => new Date(Date.now() - m * 60_000).toISOString();

const DISK: Problem = {
  fp: 'aaaaaaaaaaaa',
  level: 'ERROR',
  logger: 'soulsync.downloads',
  src: 'server',
  count: 14,
  first: min(60 * 5),
  last: min(3),
  msg: "Couldn't move the file: [Errno 28] No space left on device",
  err: 'Traceback (most recent call last):\nOSError: [Errno 28]',
  req: null,
  job: 'dl-123',
  state: 'open',
  reviewed_at: null,
  hint: {
    id: 'disk-full',
    why: 'A drive ran out of space.',
    doc: 'gs-folders',
    health: { id: 'disk.music', title: 'Music drive is full', severity: 'error' },
  },
};
const PAGE: Problem = {
  ...DISK,
  fp: 'bbbbbbbbbbbb',
  level: 'ERROR',
  logger: 'soulsync.browser',
  src: 'browser',
  count: 1,
  first: min(10),
  last: min(10),
  msg: 'Page error on /library: TypeError: x is undefined',
  profile: 'Kid',
  state: 'back',
  hint: { id: 'browser', why: "A page hit an error in someone's browser.", doc: 'ts-debug' },
};
const OLD: Problem = {
  ...DISK,
  fp: 'cccccccccccc',
  level: 'WARNING',
  count: 2,
  msg: 'Slow request: GET /api/x',
  state: 'reviewed',
  reviewed_at: min(30),
  hint: null,
};

function serve(problems: Problem[] = [DISK, PAGE, OLD]) {
  const calls: string[] = [];
  server.use(
    http.get('*/api/help/problems', () =>
      HttpResponse.json({
        problems,
        open: problems.filter((p) => p.state !== 'reviewed').length,
        reviewed: problems.filter((p) => p.state === 'reviewed').length,
        total: problems.length,
        structured: true,
      }),
    ),
    http.post('*/api/help/problems/:fp/review', ({ params }) => {
      calls.push(`review ${params.fp}`);
      return HttpResponse.json({ success: true, fp: params.fp, reviewed_at: min(0) });
    }),
    http.delete('*/api/help/problems/:fp/review', ({ params }) => {
      calls.push(`unreview ${params.fp}`);
      return HttpResponse.json({ success: true, fp: params.fp, reviewed_at: null });
    }),
    http.get('*/api/help/events', ({ request }) => {
      const q = new URL(request.url).searchParams;
      calls.push(`lines ${q.toString()}`);
      if (q.get('req'))
        return HttpResponse.json({
          lines: [{ ts: min(4), level: 'INFO', logger: 'x', msg: 'what led up to it', req: 'r1' }],
          count: 1,
        });
      return HttpResponse.json({
        lines: [
          {
            ts: min(3),
            level: 'ERROR',
            logger: 'soulsync.downloads',
            msg: DISK.msg,
            req: 'r1',
            job: 'dl-123',
            err: 'OSError: [Errno 28]',
          },
        ],
        count: 1,
      });
    }),
    http.post('*/api/help/triage', () => {
      calls.push('prompt');
      return HttpResponse.json({
        text: 'Help me work out ... help_token=hl_x',
        expires_at: '2026-12-02T11:00:00Z',
        open: 2,
      });
    }),
    http.delete('*/api/help/triage', () => {
      calls.push('revoke');
      return HttpResponse.json({ success: true });
    }),
  );
  return calls;
}

const props = (over: Partial<ViewProps> = {}): ViewProps => ({
  entry: { view: 'problems' },
  query: '',
  isAdmin: true,
  page: 'dashboard',
  ...over,
});

const card = (re: RegExp) => screen.getByRole('article', { name: re });

beforeEach(() => {
  useHelpStore.setState(useHelpStore.getInitialState(), true);
  useHelpStore.setState({ isAdmin: true, open: true });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('the list', () => {
  it('open problems with how often, when, where, and why', async () => {
    serve();
    render(<ProblemsView {...props()} />);
    expect(await screen.findByText('2 open problems')).toBeInTheDocument();
    expect(screen.getByText(/1 came back after you reviewed it/)).toBeInTheDocument();
    const disk = card(/No space left on device/);
    expect(within(disk).getByText('14 times')).toBeInTheDocument();
    expect(within(disk).getByText('first 5 hours ago')).toBeInTheDocument();
    expect(within(disk).getByText('last 3 minutes ago')).toBeInTheDocument();
    expect(within(disk).getByText('soulsync.downloads')).toBeInTheDocument();
    expect(within(disk).getByText('A drive ran out of space.')).toBeInTheDocument();
    const page = card(/TypeError/);
    expect(within(page).getByText('Back after review')).toBeInTheDocument();
    expect(within(page).getByText('in the browser')).toBeInTheDocument();
    expect(within(page).getByText('Kid')).toBeInTheDocument();
    expect(within(page).getByText('Once')).toBeInTheDocument();
    // reviewed ones wait in their own tab
    expect(screen.queryByRole('article', { name: /Slow request/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Reviewed/ }));
    expect(card(/Slow request/)).toBeInTheDocument();
    expect(screen.queryByRole('article', { name: /No space/ })).toBeNull();
  });

  it('says so when the log is clean, and when nothing is written yet', async () => {
    serve([]);
    const { unmount } = render(<ProblemsView {...props()} />);
    expect(await screen.findByText('No warnings or errors in the log.')).toBeInTheDocument();
    unmount();
    server.use(
      http.get('*/api/help/problems', () =>
        HttpResponse.json({ problems: [], open: 0, reviewed: 0, total: 0, structured: false }),
      ),
    );
    render(<ProblemsView {...props()} />);
    expect(await screen.findByText(/SoulSync writes app.jsonl/)).toBeInTheDocument();
  });

  it('a member gets nothing and asks nothing', () => {
    const calls = serve();
    const { container } = render(<ProblemsView {...props({ isAdmin: false })} />);
    expect(container).toBeEmptyDOMElement();
    expect(calls).toEqual([]);
  });
});

describe('acting on one', () => {
  it('Mark reviewed moves it to Reviewed, and back', async () => {
    const calls = serve();
    render(<ProblemsView {...props()} />);
    await screen.findByText('2 open problems');
    fireEvent.click(within(card(/No space/)).getByRole('button', { name: 'Mark reviewed' }));
    await waitFor(() => expect(screen.getByText('1 open problem')).toBeInTheDocument());
    expect(calls).toContain('review aaaaaaaaaaaa');
    expect(screen.getByRole('status')).toHaveTextContent('comes back if it happens again');
    fireEvent.click(screen.getByRole('button', { name: /Reviewed/ }));
    fireEvent.click(within(card(/No space/)).getByRole('button', { name: 'Move back to Open' }));
    await waitFor(() => expect(calls).toContain('unreview aaaaaaaaaaaa'));
  });

  it('Show lines reads its lines; a request chip shows what that request wrote', async () => {
    const calls = serve();
    render(<ProblemsView {...props()} />);
    await screen.findByText('2 open problems');
    const disk = card(/No space/);
    fireEvent.click(within(disk).getByRole('button', { name: 'Show lines' }));
    expect(await within(disk).findByText('OSError: [Errno 28]')).toBeInTheDocument();
    expect(calls).toContain('lines fp=aaaaaaaaaaaa&limit=100');
    fireEvent.click(within(disk).getByRole('button', { name: 'Everything request r1 wrote' }));
    expect(await within(disk).findByText('what led up to it')).toBeInTheDocument();
    expect(calls).toContain('lines req=r1&limit=100');
    fireEvent.click(within(disk).getByRole('button', { name: 'Back to this problem' }));
    await waitFor(() =>
      expect(calls.filter((c) => c === 'lines fp=aaaaaaaaaaaa&limit=100')).toHaveLength(2),
    );
  });

  it('the Health finding and the article that explain it', async () => {
    serve();
    render(<ProblemsView {...props()} />);
    await screen.findByText('2 open problems');
    fireEvent.click(within(card(/No space/)).getByRole('button', { name: 'Music drive is full' }));
    expect(useHelpStore.getState().stack.at(-1)).toEqual({
      view: 'health',
      params: { finding: 'disk.music' },
    });
    fireEvent.click(within(card(/TypeError/)).getByRole('button', { name: 'Learn more' }));
    expect(useHelpStore.getState().stack.at(-1)).toEqual({
      view: 'article',
      params: { id: 'ts-debug' },
    });
  });
});

describe('Copy prompt', () => {
  it('copies the prompt, says how long the links last, and can stop them', async () => {
    const calls = serve();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
    render(<ProblemsView {...props()} />);
    await screen.findByText('2 open problems');
    fireEvent.click(screen.getByRole('button', { name: 'Copy prompt' }));
    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith('Help me work out ... help_token=hl_x'),
    );
    expect(screen.getByText(/Copied. Its links are read only and work until/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Stop the links now' }));
    await waitFor(() => expect(calls).toContain('revoke'));
    expect(screen.getByRole('status')).toHaveTextContent('The prompt links stopped working.');
  });

  it('a blocked clipboard still says the links were made', async () => {
    serve();
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: vi.fn().mockRejectedValue(new Error('denied')) },
    });
    render(<ProblemsView {...props()} />);
    await screen.findByText('2 open problems');
    fireEvent.click(screen.getByRole('button', { name: 'Copy prompt' }));
    expect(await screen.findByText(/the clipboard was blocked/)).toBeInTheDocument();
  });
});
