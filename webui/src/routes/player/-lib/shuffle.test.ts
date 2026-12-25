import { beforeEach, describe, expect, it, vi } from 'vitest';

const asked: Record<string, unknown>[] = [];
const answers: { songs: { id: number; title: string }[]; seed: string; next: string | null }[] = [];
vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (url: string, { searchParams }: { searchParams: Record<string, unknown> }) => {
      asked.push({ url, ...searchParams });
      return { json: async () => answers.shift() };
    },
  },
}));

const { moreShuffled, startShuffle } = await import('./shuffle');

const URL = 'library/v2/songs/shuffle';
const song = (id: number) => ({ id, title: `Song ${id}` });

beforeEach(() => {
  asked.length = 0;
  answers.length = 0;
});

describe('a shuffle in batches', () => {
  it('starts with a hundred, and goes on with fifty from where that ended', async () => {
    answers.push({ songs: [song(3)], seed: 'abc', next: '5.17' });
    const first = await startShuffle({ artist: '7' });
    expect(first.items.map((x) => x.id)).toEqual(['3']);
    expect(first.source).toEqual({ view: { artist: '7' }, seed: 'abc', after: '5.17' });
    answers.push({ songs: [song(4)], seed: 'abc', next: null });
    const more = await moreShuffled(first.source);
    expect(more.source.after).toBeNull();
    // the round is over: the next one has a seed of its own
    answers.push({ songs: [song(5)], seed: 'def', next: '5.2' });
    await moreShuffled(more.source);
    expect(asked).toEqual([
      { url: URL, artist: '7', count: 100, after: '0' },
      { url: URL, artist: '7', count: 50, after: '5.17', seed: 'abc' },
      { url: URL, artist: '7', count: 50, after: '0' },
    ]);
  });

  it('a round that ended on its last song goes straight into the next', async () => {
    answers.push({ songs: [], seed: 'abc', next: null });
    answers.push({ songs: [song(9)], seed: 'def', next: '5.1' });
    const more = await moreShuffled({ view: {}, seed: 'abc', after: '5.31' });
    expect(more.items.map((x) => x.id)).toEqual(['9']);
    expect(more.source).toEqual({ view: {}, seed: 'def', after: '5.1' });
  });
});
