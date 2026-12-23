import { beforeEach, describe, expect, it } from 'vitest';

import { loadDock, settle } from './dock-player';

/** the dock with this song playing, and what it asked for */
function player(track: Record<string, unknown>) {
  const dock = loadDock(() => ({ tracks: [] }));
  dock.run('(t) => { currentTrack = { is_library: true, ...t }; npRadioMode = true; }')(track);
  const asked = () => dock.fetch.mock.calls.map(([url]) => String(url));
  return { ...dock, asked };
}

beforeEach(() => localStorage.clear());

describe('radio uses catalogue identity through the shared player', () => {
  it('refills by native id even if the server has a different numeric id', async () => {
    const radio = player({ id: 999, lib2_track_id: 11 });
    await radio.run('npFetchRadioTracks()');
    expect(radio.asked()[0]).toContain('track_id=11&');
  });
  it('enables refills for a native file without a server mapping', async () => {
    const radio = player({ id: null, lib2_track_id: 11 });
    radio.run('npSetRadioMode(true, { toast: false, fetchIfNeeded: true })');
    await settle();
    expect(radio.asked()[0]).toContain('/api/library/radio?track_id=11&');
  });
  it('keeps catalogue ids out of the server-id slot on radio results', () => {
    const radio = player({});
    expect(
      radio.run('npMapRadioTrack')({
        id: 11,
        album_id: 12,
        artist_id: 13,
        file_path: '/music/t.flac',
      }),
    ).toMatchObject({ id: null, lib2_track_id: 11, lib2_album_id: 12, lib2_artist_id: 13 });
  });
});
