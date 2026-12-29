import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { FriendServer, FriendShare } from './friend-servers.api';

import { FriendShareDialog, shareLine, musicLine } from './friend-share';

const ALEX = { id: 3, name: "Alex's place", state: 'linked', online: true } as FriendServer;
const SHARE: FriendShare = {
  libraries: [1],
  music: false,
  max_rating: 'any',
  max_kbps: 0,
  streams: 2,
  copies: 'off',
  copy_day: { movie: 3, episode: 20, track: 200 },
};

let share: FriendShare;
let theirs: [number, unknown];
let music: Record<string, unknown>;
let sent: Record<string, unknown>;

beforeEach(() => {
  share = { ...SHARE };
  theirs = [200, { success: true, copies: 'ask', kinds: ['movie'], auto: false }];
  sent = {};
  music = { on: false, songs: 0, checked_at: null, note: null };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = String(url).replace(/^.*\/api\/friend-servers/, '');
      if (init?.method === 'PUT') sent[path] = JSON.parse(init.body as string);
      const [status, body] = path.endsWith('/share')
        ? [
            200,
            {
              success: true,
              share,
              libraries: [{ id: 1, kind: 'movie', name: 'Movies' }],
              ages: ['any'],
            },
          ]
        : path.endsWith('/visitors')
          ? [200, { success: true, profiles: [], visitors: [], tell_names: true }]
          : path === '/copy-limits'
            ? [200, { success: true, total_kbps: 12_000, at_once: 3 }]
            : path === '/3/copies'
              ? theirs
              : path === '/3/music'
                ? [200, { success: true, ...music }]
                : [200, { success: true }];
      return new Response(JSON.stringify(body), { status: status as number });
    }),
  );
  Object.assign(window, { showToast: vi.fn() });
});

afterEach(() => vi.unstubAllGlobals());

const draw = () => render(<FriendShareDialog f={ALEX} onClose={() => {}} />);

describe('their music in our library', () => {
  it('is off until ticked, and saved only when changed', async () => {
    draw();
    const box = await screen.findByRole('checkbox', { name: /Show their music in our library/ });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(sent['/3/music']).toEqual({ on: true }));
  });

  it('says how far it is, and why there is nothing', async () => {
    music = { on: true, songs: 1204, checked_at: 1, note: null };
    draw();
    expect(await screen.findByText('1,204 songs on their list.')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(sent['/3/share']).toBeDefined());
    expect(sent['/3/music']).toBeUndefined();
    expect(musicLine('Alex', { on: true, songs: 0, checked_at: 1, note: 'old' })).toBe(
      'Alex needs to update SoulSync first.',
    );
    expect(musicLine('Alex', { on: true, songs: 0, checked_at: null, note: null })).toMatch(
      /Reading their songs/,
    );
  });
});

describe('copies in the sharing window', () => {
  it('is off until picked, and shows limits only then', async () => {
    draw();
    const off = await screen.findByRole('radio', { name: /Off/ });
    expect(off).toBeChecked();
    expect(screen.queryByLabelText('Movies a day')).toBeNull();
    fireEvent.click(screen.getByRole('radio', { name: /Ask me each time/ }));
    fireEvent.change(screen.getByLabelText('Movies a day'), { target: { value: '0' } });
    // a speed set some other way still shows as itself
    expect(screen.getByLabelText('Upload speed for copies')).toHaveDisplayValue('12 Mbps');
    fireEvent.change(screen.getByLabelText('Copies at once'), { target: { value: '1' } });
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(sent['/copy-limits']).toEqual({ total_kbps: 12_000, at_once: 1 }));
    expect(sent['/3/share']).toMatchObject({
      copies: 'ask',
      copy_day: { movie: 0, episode: 20, track: 200 },
    });
    expect(sent['/3/search']).toBeUndefined();
  });

  it('searches the friend for the wishlist only when ticked', async () => {
    draw();
    fireEvent.click(await screen.findByRole('checkbox', { name: /on the wishlist/ }));
    expect(screen.getByText(/Their admin says yes to each one first/)).toBeInTheDocument();
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(sent['/3/search']).toEqual({ auto: true }));
    expect(sent['/copy-limits']).toBeUndefined();
  });

  it('says so when they allow none, and when they are away', async () => {
    theirs = [200, { success: true, copies: 'off', kinds: [], auto: false }];
    const first = draw();
    expect(await screen.findByText(/doesn't let you keep copies/)).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: /on the wishlist/ })).toBeNull();
    first.unmount();
    theirs = [502, { success: false, message: 'away' }];
    draw();
    expect(await screen.findByText(/isn't answering right now/)).toBeInTheDocument();
    // the rest still saves
    await screen.findByRole('radio', { name: /Off/ });
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(sent['/3/share']).toBeDefined());
  });

  it('is in the one line about a friend', () => {
    const libs = [{ id: 1, kind: 'movie' as const, name: 'Movies' }];
    expect(shareLine(SHARE, libs)).toBe('Sharing Movies.');
    expect(shareLine({ ...SHARE, copies: 'ask' }, libs)).toBe(
      'Sharing Movies. They can ask for copies.',
    );
  });
});
