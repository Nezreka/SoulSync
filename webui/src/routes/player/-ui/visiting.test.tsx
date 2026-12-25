import { render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { setPlace } from '@/platform/place';

import { homeOnly } from './home-only';
import { navFor, type SectionAccess } from './sections';

const ACCESS: SectionAccess = {
  music: true,
  movies: true,
  tv: true,
  video: true,
  podcasts: false,
  audiobooks: false,
  games: false,
  isAdmin: false,
  visiting: true,
};

afterEach(() => setPlace(null));

describe('the player at a friend’s place', () => {
  it('has only the pages they share', () => {
    const at = (a: Partial<SectionAccess>) => navFor({ ...ACCESS, ...a }).map((e) => e.to);
    expect(at({})).toEqual(['/player', '/player/movies', '/player/tv', '/player/music']);
    expect(at({ music: false })).not.toContain('/player/music');
    expect(at({ visiting: false })).toContain('/player/music/playlists');
  });

  it('has no buttons that rate or keep a title', () => {
    const Rate = homeOnly(() => <button type="button">Rate</button>);
    expect(render(<Rate />).queryByText('Rate')).toBeTruthy();
    setPlace({ id: 3, name: 'Alex' });
    expect(render(<Rate />).container.textContent).toBe('');
  });
});
