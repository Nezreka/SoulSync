/** a bilingual song: the translation under its line, and a switch to hide it that this browser keeps */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import type { PlayerState } from '../../-engine/engine';

const lyrics = vi.hoisted(() => ({
  synced: '[00:10.00]君の名前\n[00:10.00]your name\n[00:12.50]また明日\n[00:12.50]see you tomorrow',
  enhanced: undefined as string | undefined,
  aiConfigured: false,
  translateMock: vi.fn(),
  offsetMock: vi.fn(),
  seekMock: vi.fn(),
}));
vi.mock('../../-player.api', async (orig) => ({
  ...(await orig<typeof import('../../-player.api')>()),
  lyricsQuery: (id: string) => ({
    queryKey: ['player', 'lyrics', id],
    queryFn: () =>
      Promise.resolve({
        success: true,
        synced: lyrics.synced,
        enhanced: lyrics.enhanced,
        source: 'lrclib',
      }),
  }),
  lyricsSourcesQuery: () => ({
    queryKey: ['player', 'lyrics', 'sources'],
    queryFn: () =>
      Promise.resolve({
        success: true,
        providers: [],
        order: [],
        enabled: {},
        prefer_word_synced: true,
        ai: {
          enabled: lyrics.aiConfigured,
          configured: lyrics.aiConfigured,
          model: 'llama3.2',
          target_language: 'en',
        },
      }),
  }),
  translateTrackLyrics: (...args: unknown[]) => lyrics.translateMock(...args),
  saveTrackLyricsOffset: (...args: unknown[]) => lyrics.offsetMock(...args),
}));
vi.mock('./use-player', () => ({
  getEngine: () => ({ seek: (...a: unknown[]) => lyrics.seekMock(...a) }),
}));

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
    lyrics.enhanced = undefined;
    lyrics.aiConfigured = false;
    mount();
    await waitFor(() => expect(lines()).toEqual(['one', 'two']));
    expect(screen.queryByRole('button', { name: /translation/ })).toBeNull();
  });
});

describe('karaoke, duet, romanise, AI translate, and offset editor (Wave 1)', () => {
  it('renders karaoke words, next-line preview, duet alignment, background vocals, and word seek', async () => {
    lyrics.synced = '[00:10.00]Hello world\n[00:13.00]Answer me';
    lyrics.enhanced =
      '[00:10.00]v1:<00:10.00>Hello <00:11.00>world <00:12.00> [bg:ooh]\n[00:13.00]v2:<00:13.00>Answer <00:13.60>me';
    lyrics.aiConfigured = false;
    lyrics.seekMock.mockClear();
    mount();

    const firstLine = await waitFor(() => {
      const el = document.querySelector<HTMLElement>('[data-line="0"]');
      expect(el).toBeTruthy();
      return el!;
    });
    expect(firstLine.getAttribute('data-state')).toBe('now');
    expect(document.querySelector('[data-line="1"]')?.getAttribute('data-state')).toBe('next');
    expect(document.querySelector('[data-line="1"]')?.getAttribute('data-agent')).toBe('v2');
    expect(firstLine.textContent).toContain('ooh');

    const words = firstLine.querySelectorAll('[data-word-state]');
    expect(words.length).toBe(2);
    fireEvent.click(words[1]);
    expect(lyrics.seekMock).toHaveBeenCalledWith(11);
  });

  it('supports Romanise, AI Translate, and live Sync offset save', async () => {
    lyrics.synced = '[00:10.00]사랑해\n[00:13.00]고마워';
    lyrics.enhanced = undefined;
    lyrics.aiConfigured = true;
    lyrics.translateMock.mockImplementation((_id: string, body: { mode: string }) =>
      Promise.resolve(
        body.mode === 'romanise'
          ? { success: true, lines: [{ index: 0, romanisation: 'saranghae' }] }
          : { success: true, lines: [{ index: 0, translation: 'I love you' }] },
      ),
    );
    lyrics.offsetMock.mockResolvedValue({
      success: true,
      synced: '[00:09.50]사랑해\n[00:12.50]고마워',
      offset_ms: 500,
    });

    mount();
    fireEvent.click(await screen.findByRole('button', { name: 'Romanise' }));
    expect(await screen.findByText('saranghae')).toBeTruthy();

    fireEvent.click(await screen.findByRole('button', { name: 'Translate' }));
    expect(await screen.findByText('I love you')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Sync' }));
    fireEvent.click(screen.getByRole('button', { name: '+0.5s' }));
    expect(screen.getAllByText('+0.5s').length).toBeGreaterThanOrEqual(2);
    fireEvent.click(screen.getByRole('button', { name: 'Save to file' }));
    await waitFor(() =>
      expect(lyrics.offsetMock).toHaveBeenCalledWith('9', {
        offset_ms: 500,
        synced: '[00:10.00]사랑해\n[00:13.00]고마워',
        enhanced: undefined,
      }),
    );
    expect(await screen.findByText('Timing saved to file and .lrc')).toBeTruthy();
  });
});
