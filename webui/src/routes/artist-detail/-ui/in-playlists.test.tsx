import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { holdingText, InPlaylists, type PlaylistsHolding } from './in-playlists';
import { SmartDeleteDialog, TRACK_DELETE_COPY } from './smart-delete-dialog';

const names = (...all: string[]): PlaylistsHolding => ({
  playlists: all.map((name, i) => ({ id: i + 1, name, songs: 1 })),
  total: all.length,
  others: 0,
});

const answers = (status: number, body: unknown) => {
  const asked: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit) => {
      asked.push([url, JSON.parse(String(init.body))]);
      return new Response(JSON.stringify(body), { status });
    }),
  );
  return asked;
};

afterEach(() => vi.unstubAllGlobals());

describe('what it says', () => {
  it('names a few and counts the rest', () => {
    expect(holdingText(names('Gym'), true)).toBe(
      "In 1 of your playlists: Gym. It stays listed there but won't play.",
    );
    expect(holdingText(names('Gym', 'Road trip', 'Kitchen'), false)).toBe(
      "In 3 of your playlists: Gym, Road trip and Kitchen. They stay listed there but won't play.",
    );
    expect(holdingText({ ...names('A', 'B', 'C', 'D'), total: 1204 }, false)).toContain(
      'In 1,204 of your playlists: A, B, C and 1,201 more.',
    );
  });

  it("counts other people's without naming them", () => {
    expect(holdingText({ ...names('Gym'), others: 2 }, true)).toContain(
      'In 1 of your playlists: Gym, and 2 playlists of other profiles too.',
    );
    expect(holdingText({ ...names(), others: 1 }, true)).toContain(
      'In 1 playlist of other profiles.',
    );
  });

  it('says at least when not every song was looked at', () => {
    expect(holdingText({ ...names('Gym'), partial: true }, false)).toContain('In at least 1 of');
  });
});

describe('in a delete dialog', () => {
  it('asks about what is going and says it above the choices', async () => {
    const asked = answers(200, names('Gym'));
    render(
      <SmartDeleteDialog
        copy={TRACK_DELETE_COPY}
        what={{ track_ids: [7] }}
        onChoose={() => {}}
        onClose={() => {}}
      />,
    );
    expect((await screen.findByRole('status')).textContent).toContain('Gym. It stays listed');
    expect(asked).toEqual([['/api/library/v2/playlists-holding', { track_ids: [7] }]]);
  });

  it('says nothing when no playlist has it, or nobody answers', async () => {
    for (const [status, body] of [
      [200, names()],
      [500, { error: 'no' }],
    ] as const) {
      const asked = answers(status, body);
      const { unmount } = render(<InPlaylists what={{ album_ids: [1] }} />);
      await waitFor(() => expect(asked).toHaveLength(1));
      await Promise.resolve();
      expect(screen.queryByRole('status')).toBeNull();
      unmount();
    }
  });
});
