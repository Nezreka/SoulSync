import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { setPlace } from '@/platform/place';
import { createTestQueryClient } from '@/test/query-client';

const rights = vi.hoisted(() => ({ isAdmin: true }));
vi.mock('@/platform/shell/my-permissions', async (load) => ({
  ...(await load<object>()),
  useMyPermissions: () => rights,
}));

import { CopyButton, stateOf } from './copy-button';

let about: [number, unknown];
let answer: unknown;
let going: unknown[];
let posts: unknown[];

beforeEach(() => {
  rights.isAdmin = true;
  about = [200, { success: true, copies: 'ask', kinds: ['movie', 'episode'] }];
  answer = { success: true, asked: 1, started: 0, refused: 0, have: 0 };
  going = [];
  posts = [];
  setPlace({ id: 3, name: "Alex's place" });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        posts.push(JSON.parse(init.body as string));
        return new Response(JSON.stringify(answer), { status: 200 });
      }
      if (String(url).includes('/api/friend-copies/in'))
        return new Response(JSON.stringify({ success: true, waiting: [], going }));
      return new Response(JSON.stringify(about[1]), { status: about[0] });
    }),
  );
  Object.assign(window, { showToast: vi.fn(), showConfirmDialog: vi.fn(async () => true) });
});
afterEach(() => {
  setPlace(null);
  vi.unstubAllGlobals();
});

const draw = (more: Partial<Parameters<typeof CopyButton>[0]> = {}) =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <CopyButton kind="movie" id="7" title="Up" {...more} />
    </QueryClientProvider>,
  );
const settled = () => new Promise((r) => setTimeout(r, 30));

describe('Copy to our server', () => {
  it('asks once and says it is waiting', async () => {
    draw();
    fireEvent.click(await screen.findByRole('button', { name: 'Copy to our server: Up' }));
    expect(await screen.findByRole('button', { name: 'Asked: Up' })).toBeDisabled();
    expect(posts).toEqual([{ kind: 'movie', id: '7' }]);
    expect(window.showToast).toHaveBeenCalledWith(
      "Asked Alex's place for Up. It starts when they say yes.",
      'success',
    );
  });

  it('knows a copy already on its way', async () => {
    going = [{ friend_id: 3, kind: 'movie', item_id: 7, state: 'running' }];
    draw();
    expect(await screen.findByRole('button', { name: 'Copying: Up' })).toBeDisabled();
    expect(stateOf(going as never, 4, 'movie', '7')).toBeNull();
  });

  it('checks before a whole show, not before a season', async () => {
    const ask = window.showConfirmDialog as unknown as ReturnType<typeof vi.fn>;
    ask.mockResolvedValueOnce(false);
    const show = draw({ kind: 'show' });
    fireEvent.click(await screen.findByRole('button'));
    await waitFor(() => expect(ask).toHaveBeenCalled());
    await settled();
    expect(posts).toEqual([]);
    show.unmount();
    ask.mockClear();
    draw({ kind: 'show', season: 2 });
    fireEvent.click(await screen.findByRole('button'));
    await waitFor(() => expect(posts).toEqual([{ kind: 'show', id: '7', season: 2 }]));
    expect(ask).not.toHaveBeenCalled();
  });

  it.each([
    ['at home', () => setPlace(null)],
    ['for a member', () => (rights.isAdmin = false)],
    ['when they allow none', () => (about = [200, { success: true, copies: 'off', kinds: [] }])],
    ['when they are away', () => (about = [502, { success: false }])],
    ['for a kind they keep', () => (about = [200, { copies: 'auto', kinds: ['track'] }])],
  ])('is not there %s', async (_when, set) => {
    set();
    const { container } = draw();
    await settled();
    expect(container).toBeEmptyDOMElement();
  });
});
