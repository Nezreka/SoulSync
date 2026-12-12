/**
 * Leaving Soon (#2503): the card and its rule editor.
 *
 * what's pinned:
 * - the card reads the server's state: off, the rules, what leaves when,
 *   what left (with undo only where undo exists)
 * - switching it on asks first; Keep and Undo post to the row
 * - Preview is the dry run and says nothing changed
 * - the rule editor builds a condition from the server's field list and
 *   saves the rule it shows
 */

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { LeavingRow, LeavingSoonState } from '../-video-tools.api';

import { blankRule, canUndo, historyText, LeavingSoonCard, RuleDialog } from './leaving-soon';

const NOW = 1_900_000_000;

function row(over: Partial<LeavingRow>): LeavingRow {
  return {
    id: 1,
    rule_id: 1,
    kind: 'movie',
    item_id: 10,
    tmdb_id: 100,
    title: 'Alpha',
    year: 2001,
    scheduled_at: NOW,
    leaves_at: NOW + 14 * 86400,
    action: 'recycle',
    status: 'pending',
    reason: null,
    done_at: null,
    ...over,
  };
}

const FIELDS = {
  movie: [
    {
      field: 'last_watched',
      label: 'Last watched',
      type: 'days',
      ops: ['not_in_last_days', 'never'],
    },
    { field: 'size_gb', label: 'Size (GB)', type: 'number', ops: ['gte', 'lte'] },
  ],
  show: [{ field: 'last_watched', label: 'Last watched', type: 'days', ops: ['never'] }],
};

function state(over: Partial<LeavingSoonState> = {}): LeavingSoonState {
  return {
    enabled: false,
    rules: [
      {
        id: 1,
        name: 'Never watched',
        kind: 'movie',
        definition: { match: 'all', rules: [{ field: 'last_watched', op: 'never' }] },
        grace_days: 14,
        action: 'recycle',
        enabled: true,
      },
    ],
    pending: [row({})],
    history: [
      row({ id: 2, title: 'Bravo', status: 'done', done_at: NOW }),
      row({ id: 3, title: 'Charlie', status: 'done', action: 'unwish', done_at: NOW }),
      row({ id: 4, title: 'Delta', status: 'rescued', reason: 'watched on Jan 2' }),
    ],
    fields: FIELDS,
    ...over,
  };
}

const fetchMock = vi.fn();
let confirm: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  confirm = vi.fn().mockResolvedValue(true);
  window.showConfirmDialog = confirm as unknown as typeof window.showConfirmDialog;
  window.showToast = vi.fn() as unknown as typeof window.showToast;
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function answer(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
}

describe('helpers', () => {
  it('says what became of a title', () => {
    expect(historyText(row({ status: 'done', done_at: NOW }))).toMatch(
      /^went to the recycle bin on /,
    );
    expect(historyText(row({ status: 'done', action: 'unmonitor' }))).toBe(
      'stopped being followed',
    );
    expect(historyText(row({ status: 'rescued', reason: 'requested by Sam' }))).toBe(
      'stays: requested by Sam',
    );
    expect(historyText(row({ status: 'failed', reason: 'the recycle bin is off' }))).toBe(
      "didn't leave: the recycle bin is off",
    );
    expect(historyText(row({ status: 'undone' }))).toBe('put back, and marked Keep');
  });

  it('offers undo where something can come back', () => {
    expect(canUndo(row({ status: 'done' }))).toBe(true);
    expect(canUndo(row({ status: 'done', action: 'unwish' }))).toBe(false);
    expect(canUndo(row({ status: 'failed', result: { trash_entries: ['/bin/a'] } }))).toBe(true);
    expect(canUndo(row({ status: 'failed', result: null }))).toBe(false);
    expect(canUndo(row({ status: 'rescued' }))).toBe(false);
  });

  it('starts a new rule off', () => {
    expect(blankRule().enabled).toBe(false);
    expect(blankRule('show').kind).toBe('show');
  });
});

describe('the card', () => {
  it('shows the rules, what leaves and what left', async () => {
    fetchMock.mockImplementation(() => answer(state()));
    render(<LeavingSoonCard />);
    expect(await screen.findByText('Never watched')).toBeTruthy();
    expect(screen.getByText(/Leaving Soon is off/)).toBeTruthy();
    const leaving = document.querySelector('[data-leaving="1"]');
    expect(leaving?.textContent).toContain('Alpha');
    // undo only where it exists: a cleared wishlist can't be put back
    expect(document.querySelector('[data-history="2"] button')?.textContent).toBe('Undo');
    expect(document.querySelector('[data-history="3"] button')).toBeNull();
    expect(document.querySelector('[data-history="4"]')?.textContent).toContain(
      'stays: watched on Jan 2',
    );
    // Run now waits for it to be switched on
    expect((screen.getByRole('button', { name: 'Run now' }) as HTMLButtonElement).disabled).toBe(
      true,
    );
  });

  it('asks before switching on, then posts it', async () => {
    fetchMock.mockImplementation(() => answer(state()));
    render(<LeavingSoonCard />);
    const box = (await screen.findByLabelText(/Leaving Soon is off/)) as HTMLInputElement;
    await waitFor(() => expect(box.disabled).toBe(false));
    fireEvent.click(box);
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/video/repair/leaving-soon/enabled',
        expect.objectContaining({ method: 'POST', body: JSON.stringify({ on: true }) }),
      ),
    );
    expect(confirm).toHaveBeenCalledOnce();
  });

  it('keeps a title and undoes one that left', async () => {
    fetchMock.mockImplementation((url: string) =>
      url.endsWith('/undo') ? answer({ success: true, message: 'Put back.' }) : answer(state()),
    );
    render(<LeavingSoonCard />);
    fireEvent.click(await screen.findByRole('button', { name: 'Keep' }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/video/repair/leaving-soon/1/keep',
        expect.anything(),
      ),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/video/repair/leaving-soon/2/undo',
        expect.anything(),
      ),
    );
  });

  it('previews as a dry run', async () => {
    fetchMock.mockImplementation((url: string) =>
      url.endsWith('/preview')
        ? answer({
            new: [
              {
                rule: 'Never watched',
                kind: 'movie',
                item_id: 5,
                title: 'Echo',
                year: 1999,
                action: 'recycle',
                leaves_at: NOW,
              },
            ],
            pending: [],
            due: [],
          })
        : answer(state()),
    );
    render(<LeavingSoonCard />);
    fireEvent.click(await screen.findByRole('button', { name: 'Preview' }));
    expect(await screen.findByText(/A dry run: nothing changed/)).toBeTruthy();
    expect(screen.getByText(/Echo \(1999\)/)).toBeTruthy();
  });
});

describe('the rule editor', () => {
  it('builds a condition from the field list and saves what it shows', async () => {
    fetchMock.mockImplementation(() => answer({ rule: { id: 9 } }));
    const done = vi.fn();
    render(
      <RuleDialog rule={{ ...blankRule(), name: 'Big ones' }} fields={FIELDS} onClose={done} />,
    );
    const [field] = screen.getAllByLabelText('Field') as HTMLSelectElement[];
    fireEvent.change(field, { target: { value: 'size_gb' } });
    fireEvent.change(screen.getByLabelText('Value'), { target: { value: '40' } });
    fireEvent.change(screen.getByLabelText('Grace period', { exact: false }), {
      target: { value: '30' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(done).toHaveBeenCalledWith(true));
    const body = JSON.parse(String(fetchMock.mock.calls[0][1].body));
    expect(body).toMatchObject({
      name: 'Big ones',
      grace_days: 30,
      enabled: false,
      definition: { match: 'all', rules: [{ field: 'size_gb', op: 'gte', value: 40 }] },
    });
  });

  it('shows the server saying why a rule is refused', async () => {
    fetchMock.mockImplementation(() => answer({ error: 'Give the rule a name.' }));
    const done = vi.fn();
    render(<RuleDialog rule={blankRule()} fields={FIELDS} onClose={done} />);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByText('Give the rule a name.')).toBeTruthy();
    expect(done).not.toHaveBeenCalled();
  });
});
