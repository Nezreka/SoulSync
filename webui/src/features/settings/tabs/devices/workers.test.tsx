import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Worker, WorkerClaim, Workers } from './workers.api';

import { WorkersSection, workerLine } from './workers';

const KITCHEN: Worker = {
  id: 4,
  name: 'kitchen-pc',
  fingerprint: 'ab12cd34ef56',
  platform: 'windows',
  worker_version: '0.1.0',
  enabled: false,
  revoked: false,
  flagged: false,
  flagged_reason: null,
  flagged_until: null,
  jobs_completed: 12,
  jobs_failed: 1,
  last_seen_at: 1_800_000_000,
  created_at: 1_800_000_000,
};

const ASK: WorkerClaim = {
  claim_id: 'c1',
  code_hint: 'ABC-•••',
  fingerprint: 'ff00ff00ff00',
  hostname: 'wife-laptop',
  platform: 'macos',
  worker_version: '0.1.0',
  created_at: 1_800_000_000,
  expires_at: 1_800_000_600,
};

let list: Workers;
let claims: WorkerClaim[];
let calls: string[];
let answers: Record<string, [number, unknown]>;

beforeEach(() => {
  list = { enabled: true, workers: [] };
  claims = [];
  calls = [];
  answers = {};
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const key = `${init?.method ?? 'GET'} ${String(url).replace(/^.*\/api\/workers/, '')}`;
      calls.push(`${key}${typeof init?.body === 'string' ? ` ${init.body}` : ''}`);
      const fallback: [number, unknown] =
        key === 'GET /claims'
          ? [200, { success: true, claims }]
          : [200, { success: true, ...list }];
      const [status, body] = answers[key] ?? fallback;
      return new Response(JSON.stringify(body), { status });
    }),
  );
  Object.assign(window, { showToast: vi.fn(), showConfirmDialog: vi.fn(async () => true) });
});

afterEach(() => vi.unstubAllGlobals());

const draw = () => render(<WorkersSection opened={1} active />);

describe('workers', () => {
  it('says what a paired worker is doing, in one line', () => {
    expect(workerLine(KITCHEN, 1_800_000_000_000)).toContain('Switched off');
    expect(workerLine(KITCHEN, 1_800_000_000_000)).toContain('12 jobs done');
    expect(workerLine({ ...KITCHEN, enabled: true }, 1_800_000_000_000)).toContain('On.');
    expect(workerLine({ ...KITCHEN, revoked: true })).toContain('Revoked');
    expect(
      workerLine({
        ...KITCHEN,
        enabled: true,
        flagged: true,
        flagged_reason: "returning results that don't check out",
        flagged_until: 1_800_003_600,
      }),
    ).toContain("Held by the server: returning results that don't check out");
  });

  it('draws a paired worker, switched off, with its fingerprint grouped', async () => {
    list.workers = [KITCHEN];
    draw();
    expect(await screen.findByText(/kitchen-pc/)).toBeInTheDocument();
    expect(screen.getByText(/AB12-CD34-EF56/)).toBeInTheDocument();
    expect(screen.getByLabelText('Let kitchen-pc take jobs')).not.toBeChecked();
  });

  it('shows a pairing ask with its code hint and approves it', async () => {
    claims = [ASK];
    draw();
    expect(await screen.findByText(/wife-laptop/)).toBeInTheDocument();
    expect(screen.getByText(/Code ABC-•••/)).toBeInTheDocument();
    fireEvent.click(screen.getByText('Approve'));
    await waitFor(() =>
      expect(calls.some((c) => c.startsWith('POST /claims/c1/approve'))).toBe(true),
    );
  });

  it('switching a worker on patches just that worker', async () => {
    list.workers = [KITCHEN];
    draw();
    const sw = await screen.findByLabelText('Let kitchen-pc take jobs');
    fireEvent.click(sw);
    await waitFor(() => expect(calls.some((c) => c === 'PATCH /4 {"enabled":true}')).toBe(true));
  });

  it('says so when song analysis itself is off', async () => {
    list.analysis_on = false;
    draw();
    expect(await screen.findByText(/Song analysis is switched off/)).toBeInTheDocument();
  });

  it('one kind of work can be switched off by itself', async () => {
    list = { ...list, hear_enabled: true };
    draw();
    const hear = await screen.findByLabelText('Fingerprint songs for Hear');
    await waitFor(() => expect(hear).toBeChecked());
    fireEvent.click(hear);
    await waitFor(() => expect(calls).toContain('PATCH /settings {"hear_enabled":false}'));
  });

  it('the master switch patches the workers settings', async () => {
    draw();
    const sw = await screen.findByLabelText('Let workers take jobs');
    expect(sw).toBeChecked();
    fireEvent.click(sw);
    await waitFor(() =>
      expect(calls.some((c) => c === 'PATCH /settings {"enabled":false}')).toBe(true),
    );
  });
});
