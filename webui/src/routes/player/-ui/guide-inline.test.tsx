import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import type { Channel } from '../-lib/channels';
import type { GuideProgram } from '../-lib/schedule';

import { GuideInline } from './guide-inline';

const HOUR = 3_600_000;
const NOW = Date.UTC(2026, 11, 30, 20, 20);
const channel: Channel = {
  id: 'live:ch1',
  name: 'Harbour TV',
  kind: 'live',
  blurb: '',
  pool: [],
  number: 134,
  liveChannelId: 'ch1',
};
const airing = (n: number, start: number, extra: Partial<GuideProgram> = {}): GuideProgram => ({
  key: `live:ch1:${n}`,
  title: `The Night Boat ${n}`,
  subtitle: `S2 E${n} · Fog`,
  seconds: 3600,
  href: '/player/guide',
  kind: 'movie',
  start,
  end: start + HOUR,
  live: {
    description: 'A ferry leaves the harbour and nobody can say who is steering.',
    episode: `S2 E${n}`,
    categories: ['Drama'],
    live: false,
    isNew: true,
    repeat: false,
    premiere: false,
    rating: 'TV-14',
  },
  ...extra,
});
const programs = [
  airing(1, NOW - 20 * 60_000),
  airing(2, NOW + 40 * 60_000),
  airing(3, NOW + 100 * 60_000),
];

let recordings: object[] = [];
let asked: Record<string, unknown>[] = [];
let answer: object = {};
const tuned = vi.fn();

function open(picked: GuideProgram, props: Partial<Parameters<typeof GuideInline>[0]> = {}) {
  const all = {
    picked: { channel, program: picked },
    programs,
    now: NOW,
    favorite: false,
    onFavorite: vi.fn(),
    onPick: vi.fn(),
    onClose: vi.fn(),
    ...props,
  };
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <GuideInline {...all} />
    </QueryClientProvider>,
  );
  return all;
}

beforeEach(() => {
  recordings = [];
  asked = [];
  answer = { success: true, recording: { status: 'scheduled' } };
  document.addEventListener('soulsync:live-watch', tuned);
  server.use(
    http.get('*/api/player/presence', () => HttpResponse.json({ sessions: [], sharing: false })),
    http.get('*/api/player/guide/reminders', () =>
      HttpResponse.json({ success: true, reminders: [] }),
    ),
    http.get('*/api/live/dvr/recordings', () => HttpResponse.json({ success: true, recordings })),
    http.post('*/api/live/dvr/recordings', async ({ request }) => {
      asked.push((await request.json()) as Record<string, unknown>);
      recordings = [{ channel_id: 'ch1', start_ts: asked[0].start_ts, status: 'scheduled' }];
      return HttpResponse.json(answer);
    }),
  );
});
afterEach(() => {
  cleanup();
  document.removeEventListener('soulsync:live-watch', tuned);
  tuned.mockReset();
});

describe('a program opened in the guide (#3190)', () => {
  it('tells what the feed says and plays only when asked', () => {
    open(programs[0]);
    const panel = screen.getByRole('region', { name: 'The Night Boat 1, on Harbour TV' });
    for (const text of ['134', 'Harbour TV', 'On now', '40m left', 'S2 E1 · Fog', 'TV-14', 'Drama'])
      expect(panel).toHaveTextContent(text);
    expect(panel).toHaveTextContent('nobody can say who is steering');
    expect(tuned).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Watch now' }));
    expect(tuned).toHaveBeenCalledTimes(1);
  });

  it('leaves out what the feed has no word on, and offers a later one a reminder', () => {
    open(airing(4, NOW + 3 * HOUR, { subtitle: undefined, art: null, live: undefined }));
    const panel = screen.getByRole('region');
    expect(panel).not.toHaveTextContent('left');
    expect(panel).not.toHaveTextContent(/undefined|null|·\s*·/);
    expect(screen.queryByRole('button', { name: 'Watch now' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Remind me' })).toBeTruthy();
    expect(screen.queryByRole('heading', { name: 'Up next' })).toBeNull();
  });

  it('sets a recording once and says so', async () => {
    open(programs[1]);
    fireEvent.click(screen.getByRole('button', { name: 'Record' }));
    const set = await screen.findByRole('button', { name: 'Set to record' });
    expect(set).toBeDisabled();
    expect(asked).toEqual([
      expect.objectContaining({
        channel_id: 'ch1',
        title: 'The Night Boat 2',
        start_ts: programs[1].start / 1000,
        end_ts: programs[1].end / 1000,
      }),
    ]);
  });

  it('says when every tuner is taken', async () => {
    answer = { success: true, recording: { status: 'conflict' } };
    open(programs[1]);
    fireEvent.click(screen.getByRole('button', { name: 'Record' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Every tuner is taken');
  });

  it('shows the next program when that one is picked, and closes on Escape', async () => {
    const { onPick, onClose } = open(programs[0]);
    fireEvent.click(screen.getByRole('button', { name: /The Night Boat 2/ }));
    expect(onPick).toHaveBeenCalledWith({ channel, program: programs[1] });
    // not while a player lies over the guide: that one closes first. the
    // manager's folded dialogs, always on the page, don't count
    const over = document.createElement('div');
    over.innerHTML = '<div data-player-root><div role="dialog"></div></div>';
    const folded = document.createElement('div');
    folded.setAttribute('role', 'dialog');
    document.body.append(over, folded);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onClose).not.toHaveBeenCalled();
    over.remove();
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
    folded.remove();
  });

  it('hands focus to Watch now when it was opened with a key', async () => {
    open(programs[0], { takeFocus: true });
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Watch now' })),
    );
  });
});
