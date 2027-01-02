/** a link the server makes a playlist of, looked at right in the Add sheet (#3207) */

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { AddPlaylistSheet } from './add-playlist-sheet';

const SET = 'https://soundcloud.com/some-dj/sets/night-bus';
const API = '*/api/player/music/playlists/from-link';
const LOOK = { id: 'k1', kind: 'soundcloud', step: '', error: null };
const FOUND = {
  ...LOOK,
  state: 'ready',
  found: {
    name: 'Night Bus',
    count: 42,
    about: 'By Some DJ on SoundCloud.',
    refreshes: true,
    duration_ms: 1,
    songs: [
      { title: 'Going Home', artist: 'The Locals', why: null },
      { title: 'Flip', artist: 'Some DJ', why: null },
    ],
  },
};

let asked: unknown[];
let made: number;
let answer: object;

beforeEach(() => {
  asked = [];
  made = 0;
  answer = FOUND;
  server.use(
    http.post(API, async ({ request }) => {
      asked.push(await request.json());
      return HttpResponse.json({ ...LOOK, state: 'working' }, { status: 202 });
    }),
    http.get(`${API}/k1`, () => HttpResponse.json(answer)),
    http.post(`${API}/k1/make`, () => {
      made += 1;
      return HttpResponse.json({ playlist_id: 12, name: 'Night Bus' }, { status: 201 });
    }),
  );
});

function sheet(start?: string) {
  const on = { route: vi.fn(), made: vi.fn(), close: vi.fn() };
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <AddPlaylistSheet onRoute={on.route} onMade={on.made} onClose={on.close} start={start} />
    </QueryClientProvider>,
  );
  return on;
}

const paste = (url: string) =>
  fireEvent.change(screen.getByLabelText('Paste a link or search by name'), {
    target: { value: url },
  });
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

describe('a soundcloud playlist', () => {
  it('shows its songs and is added without leaving the sheet', async () => {
    const on = sheet();
    paste(`  ${SET}  `);
    expect(screen.getByText('SoundCloud recognised')).toBeInTheDocument();
    expect(asked).toEqual([]);
    press('Add');
    expect(screen.getByRole('status').textContent).toContain('Reading');
    expect(await screen.findByText('Going Home', {}, { timeout: 4000 })).toBeInTheDocument();
    expect(asked).toEqual([{ url: SET }]);
    expect(screen.getByText('42 songs')).toBeInTheDocument();
    expect(screen.getByText('and 40 more')).toBeInTheDocument();
    expect(made).toBe(0);
    press('Add this playlist');
    await waitFor(() => expect(on.close).toHaveBeenCalled());
    expect(made).toBe(1);
    expect(on.made).toHaveBeenCalledOnce();
    expect(on.route).not.toHaveBeenCalled();
  });

  it('says why it cannot be read, and another link starts over', async () => {
    answer = { ...LOOK, state: 'failed', error: 'SoundCloud doesn’t have that playlist.' };
    const on = sheet();
    paste(SET);
    press('Add');
    expect((await screen.findByRole('alert', {}, { timeout: 4000 })).textContent).toContain(
      'doesn’t have',
    );
    expect(screen.queryByRole('button', { name: 'Add this playlist' })).toBeNull();
    paste('https://open.spotify.com/playlist/abc');
    expect(screen.queryByRole('alert')).toBeNull();
    press('Add');
    expect(on.route).toHaveBeenCalledWith(
      'spotify-public',
      'https://open.spotify.com/playlist/abc',
    );
  });

  it('shows the server’s own words when it refuses the link', async () => {
    server.use(
      http.post(API, () => HttpResponse.json({ error: 'That one needs a key.' }, { status: 400 })),
    );
    sheet();
    paste(SET);
    press('Add');
    expect((await screen.findByRole('alert')).textContent).toBe('That one needs a key.');
  });

  it('that came along from setup is looked at right away', async () => {
    sheet(SET);
    expect(await screen.findByText('Going Home', {}, { timeout: 4000 })).toBeInTheDocument();
    expect(asked).toEqual([{ url: SET }]);
  });
});
