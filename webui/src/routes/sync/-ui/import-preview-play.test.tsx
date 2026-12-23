/** hearing a playlist's songs before it's brought in */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ImportPreviewSheet, previewTrack } from './import-preview-sheet';

const stream = vi.hoisted(() => vi.fn());
vi.mock('../../search/-search.actions', () => ({ streamSearchTrack: stream }));

const songs = [
  previewTrack({ track_name: 'Nightcall', artist_name: 'Kavinsky', duration_ms: 258000 }),
  previewTrack({ name: 'Roads', artists: [{ name: 'Portishead' }], album: { name: 'Dummy' } }),
  previewTrack({ name: 'Interlude' }),
  previewTrack({ artist_name: 'Somebody' }),
];
let owned = 0;
const playTrackList = vi.fn();
const togglePlayback = vi.fn();
const audio = document.createElement('audio');
audio.id = 'audio-player';

const nowPlaying = (track: unknown) =>
  act(() => void window.dispatchEvent(new CustomEvent('ss:now-playing', { detail: track })));

beforeEach(() => {
  owned = 0;
  for (const fn of [stream, playTrackList, togglePlayback]) fn.mockReset();
  document.body.append(audio);
  vi.stubGlobal(
    'fetch',
    async () =>
      new Response(
        JSON.stringify({
          success: true,
          matched: owned,
          queue_tracks: [{ title: 'Nightcall', lib2_track_id: owned ? 7 : null }],
        }),
      ),
  );
  Object.assign(window, { playTrackList, togglePlayback });
});
afterEach(() => {
  audio.remove();
  vi.unstubAllGlobals();
  for (const name of ['playTrackList', 'togglePlayback'] as const) delete window[name];
});

async function open() {
  render(
    <ImportPreviewSheet
      name="Road Trip"
      meta="4 tracks"
      load={async () => songs}
      onImport={vi.fn()}
      onClose={vi.fn()}
    />,
  );
  await screen.findByText('Nightcall');
}
const play = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name });

describe('playing a song in the import preview', () => {
  it('looks a song up like a search result when you do not have it', async () => {
    let found = () => {};
    stream.mockImplementation(() => new Promise<void>((r) => (found = r)));
    await open();
    fireEvent.click(play('Play Roads'));
    await waitFor(() =>
      expect(stream).toHaveBeenCalledWith({
        name: 'Roads',
        artist: 'Portishead',
        album: 'Dummy',
        duration_ms: 0,
      }),
    );
    // one search at a time, and the row says it's looking
    expect(play('Play Roads').getAttribute('aria-busy')).toBe('true');
    expect(play('Play Nightcall').disabled).toBe(true);
    await act(async () => found());
    expect(play('Play Nightcall').disabled).toBe(false);
    expect(playTrackList).not.toHaveBeenCalled();
  });

  it('plays your own file when you have it', async () => {
    owned = 1;
    playTrackList.mockResolvedValue({ status: 'played' });
    await open();
    fireEvent.click(play('Play Nightcall'));
    await waitFor(() =>
      expect(playTrackList).toHaveBeenCalledWith(
        [{ title: 'Nightcall', lib2_track_id: 7 }],
        'Nightcall',
      ),
    );
    await waitFor(() => expect(play('Play Nightcall').disabled).toBe(false));
    expect(stream).not.toHaveBeenCalled();
  });

  it('looks it up after all when your own file will not play', async () => {
    owned = 1;
    playTrackList.mockResolvedValue({ status: 'error' });
    await open();
    fireEvent.click(play('Play Nightcall'));
    await waitFor(() => expect(stream).toHaveBeenCalledTimes(1));
  });

  it('pauses and goes on from the row, until something else plays', async () => {
    stream.mockImplementation(async () => {
      window.dispatchEvent(new CustomEvent('ss:now-playing', { detail: { title: 'Roads' } }));
    });
    await open();
    fireEvent.click(play('Play Roads'));
    await waitFor(() => expect(play('Play Roads').closest('li')?.dataset.on).toBe('true'));
    act(() => void audio.dispatchEvent(new Event('play')));
    fireEvent.click(play('Pause Roads'));
    expect(togglePlayback).toHaveBeenCalledTimes(1);
    act(() => void audio.dispatchEvent(new Event('pause')));
    expect(play('Play Roads')).toBeTruthy();
    expect(stream).toHaveBeenCalledTimes(1);
    nowPlaying({ title: 'Another' });
    expect(play('Play Roads').closest('li')?.dataset.on).toBeUndefined();
  });

  it('a song with no artist or no name cannot be looked up', async () => {
    await open();
    expect(screen.queryByRole('button', { name: 'Play Interlude' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Play Untitled' })).toBeNull();
    expect(screen.getByText('3')).toBeTruthy();
  });
});
