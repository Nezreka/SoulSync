import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const opened = vi.hoisted(() => vi.fn());
vi.mock('../../routes/artist-detail/-ui/redownload-modal', () => ({
  RedownloadModal: (props: Record<string, unknown>) => {
    opened(props);
    return <div>the redownload</div>;
  },
}));

import { AnotherCopy, type CopyOf } from './another-copy';

const asked: unknown[] = [];
let rows: unknown[] = [];
const say = vi.fn();
const onClose = vi.fn();

const open = (song: Partial<CopyOf> = {}) =>
  render(
    <AnotherCopy
      song={{ title: 'Xtal', artist: 'Aphex Twin', album: 'SAW', ...song }}
      say={say}
      onDone={vi.fn()}
      onClose={onClose}
    />,
  );

beforeEach(() => {
  vi.clearAllMocks();
  asked.length = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit) => {
      asked.push([url, JSON.parse(String(init.body)).tracks]);
      return new Response(JSON.stringify({ success: true, queue_tracks: rows, matched: 1 }));
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

describe('getting another copy', () => {
  it.each([
    [/^Find one for me/, 'auto'],
    [/^Choose the file/, 'pick'],
  ])('%s', async (button, another) => {
    open({ trackId: 12 });
    fireEvent.click(screen.getByRole('button', { name: button }));
    await screen.findByText('the redownload');
    expect(opened.mock.calls[0][0]).toMatchObject({
      track: { id: 12, title: 'Xtal' },
      album: { title: 'SAW' },
      artistName: 'Aphex Twin',
      another,
    });
    // it knew which song it was
    expect(asked).toEqual([]);
  });

  it('looks the song up by the playlist row when it has no id for it', async () => {
    rows = [{ lib2_track_id: 40 }];
    open({ row: { track_name: 'Xtal', artist_name: 'Aphex Twin', library_track_id: 9 } });
    fireEvent.click(screen.getByRole('button', { name: /^Choose the file/ }));
    await waitFor(() => expect(opened).toHaveBeenCalled());
    expect(opened.mock.calls[0][0].track.id).toBe(40);
    expect(asked).toEqual([
      ['/api/discover/resolve-playable', [expect.objectContaining({ title: 'Xtal' })]],
    ]);
  });

  it("says so when the library doesn't have it", async () => {
    rows = [{ title: 'Xtal' }];
    open();
    fireEvent.click(screen.getByRole('button', { name: /^Find one for me/ }));
    await waitFor(() => expect(say).toHaveBeenCalledWith("Couldn't find “Xtal” in your library."));
    expect(onClose).toHaveBeenCalled();
    expect(opened).not.toHaveBeenCalled();
  });
});
