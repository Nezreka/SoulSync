/** a bilingual song: the translation under its line, and a switch to hide it that this browser keeps */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import type { PlayerState } from '../../-engine/engine';

const lyrics = vi.hoisted(() => ({
  synced: '[00:10.00]君の名前\n[00:10.00]your name\n[00:12.50]また明日\n[00:12.50]see you tomorrow',
}));
vi.mock('../../-player.api', async (orig) => ({
  ...(await orig<typeof import('../../-player.api')>()),
  lyricsQuery: (id: string) => ({
    queryKey: ['player', 'lyrics', id],
    queryFn: () => Promise.resolve({ success: true, synced: lyrics.synced, source: 'lrclib' }),
  }),
}));
vi.mock('./use-player', () => ({ getEngine: () => ({ seek: vi.fn() }) }));

import { LyricsPanel } from './lyrics-panel';

const state = { item: { type: 'track', id: '9' }, position: 11 } as unknown as PlayerState;

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <LyricsPanel state={state} />
    </QueryClientProvider>,
  );
}

beforeAll(() => {
  // jsdom has no scrolling
  Element.prototype.scrollTo = vi.fn() as never;
});
afterEach(() => localStorage.clear());

const lines = () => [...document.querySelectorAll('[data-line]')].map((b) => b.textContent);

describe('bilingual lyrics', () => {
  it('shows the translation under its line, one line per moment', async () => {
    mount();
    await waitFor(() => expect(lines()).toEqual(['君の名前your name', 'また明日see you tomorrow']));
  });

  it('hides the translation on a click, and remembers it', async () => {
    mount();
    fireEvent.click(await screen.findByRole('button', { name: 'Hide translation' }));
    expect(lines()).toEqual(['君の名前', 'また明日']);
    expect(localStorage.getItem('soulsync.lyrics.hideTranslation')).toBe('1');
    expect(screen.getByRole('button', { name: 'Show translation' })).toBeTruthy();
  });

  it('a song with no translation offers no switch', async () => {
    lyrics.synced = '[00:10.00]one\n[00:12.00]two';
    mount();
    await waitFor(() => expect(lines()).toEqual(['one', 'two']));
    expect(screen.queryByRole('button', { name: /translation/ })).toBeNull();
  });
});
