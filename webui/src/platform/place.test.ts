import { afterEach, describe, expect, it } from 'vitest';

import { currentPlace, placePath, setPlace } from './place';

const ALEX = { id: 3, name: "Alex's place" };

afterEach(() => setPlace(null));

describe('visiting a friend’s server', () => {
  it('sends the player’s titles and streams to the friend', () => {
    expect(placePath('/api/player/video-catalog', ALEX, true)).toBe(
      '/api/friends/3/api/player/video-catalog',
    );
    expect(placePath('/api/video/poster/movie/7', ALEX, true)).toBe(
      '/api/friends/3/api/video/poster/movie/7',
    );
    expect(placePath('/api/player/progress?item_type=movie', ALEX, true)).toBe(
      '/api/friends/3/api/player/progress?item_type=movie',
    );
  });

  it('keeps your own settings, notifications and home here', () => {
    for (const path of [
      '/api/player/settings',
      '/api/player/notifications?unread=1',
      '/api/player/home-layout',
      '/api/profiles/me',
      '/static/trans2.png',
    ])
      expect(placePath(path, ALEX, true)).toBe(path);
  });

  it('never tells this server the friend’s ids are playing here', () => {
    for (const path of ['/api/player/presence', '/api/player/queue', '/api/player/parties'])
      expect(placePath(path, ALEX, true)).toBe(`/api/friends/3${path}`);
  });

  it('sends whatever names a song by its number there, and counts your own play here', () => {
    for (const path of [
      '/api/library/v2/songs?page=1',
      '/api/library/v2/artwork/album/7?size=thumb',
      '/api/library/log-play',
      '/api/analysis/tracks?ids=4',
      '/api/user-playlists/liked',
    ])
      expect(placePath(path, ALEX, true)).toBe(`/api/friends/3${path}`);
    expect(placePath('/api/library/log-play/eligible', ALEX, true)).toBe(
      '/api/library/log-play/eligible',
    );
  });

  it('is only the player, and only while visiting', () => {
    expect(placePath('/api/player/video-catalog', ALEX, false)).toBe('/api/player/video-catalog');
    expect(placePath('/api/player/video-catalog', null, true)).toBe('/api/player/video-catalog');
  });

  it('lasts as long as the tab', () => {
    setPlace(ALEX);
    expect(currentPlace()).toEqual(ALEX);
    sessionStorage.setItem('soulsync.place', 'junk');
    expect(currentPlace()).toBeNull();
  });
});
