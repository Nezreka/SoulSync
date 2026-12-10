import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { VideoMovieItem } from '../-video.types';
import type { VideoWishlistActions } from '../-video.use-actions';

import { canSearch, forOwner } from '../-video.use-actions';
import { NebulaPoster } from './nebula-parts';
import { VideoMovieSheet } from './video-sheets';

/**
 * #2560: everyone's view searched nothing, so an admin had to go to Requests
 * or switch profiles. now Search now and Pick a release work there, for the
 * person who wants it, and sit on each poster too.
 */

function fakeActions(over: Partial<VideoWishlistActions> = {}): VideoWishlistActions {
  return {
    readOnly: false,
    searchOthers: false,
    isBusy: () => false,
    searchNow: vi.fn(async () => {}),
    retry: vi.fn(async () => {}),
    youtubeNow: vi.fn(),
    bulk: vi.fn(),
    remove: vi.fn(),
    removeYoutubeVideos: vi.fn(),
    removeChannel: vi.fn(),
    clearAll: vi.fn(),
    pickMovie: vi.fn(),
    pickEpisodes: vi.fn(),
    refresh: vi.fn(),
    ...over,
  } as unknown as VideoWishlistActions;
}

const movie: VideoMovieItem = {
  tmdb_id: 9,
  title: 'Black Clover',
  year: 2023,
  status: 'wanted',
  wanted_by: [4, 6],
  wanted_by_names: ['Maya', 'Sam'],
} as VideoMovieItem;

describe("everyone's view searches for the person who wants it", () => {
  it('searches for the first, then for the one picked, and never offers remove', () => {
    const own = fakeActions();
    const actions = { ...own, readOnly: true, searchOthers: true };
    render(<VideoMovieSheet movie={movie} actions={actions} onClose={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Search now' }));
    expect(own.searchNow).toHaveBeenLastCalledWith({ scope: 'movie', tmdb_id: 9, for_profile: 4 });
    fireEvent.change(screen.getByLabelText('Whose wish to search'), { target: { value: '6' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search now' }));
    expect(own.searchNow).toHaveBeenLastCalledWith({ scope: 'movie', tmdb_id: 9, for_profile: 6 });
    fireEvent.click(screen.getByRole('button', { name: 'Pick a release' }));
    expect(own.pickMovie).toHaveBeenCalledWith(movie);
    expect(screen.queryByRole('button', { name: /Remove .* from the wishlist/ })).toBeNull();
  });

  it('your own view searches your own wish, no picker', () => {
    const own = fakeActions();
    render(
      <VideoMovieSheet
        movie={{ ...movie, wanted_by: undefined }}
        actions={own}
        onClose={vi.fn()}
      />,
    );
    expect(screen.queryByLabelText('Whose wish to search')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Search now' }));
    expect(own.searchNow).toHaveBeenLastCalledWith({ scope: 'movie', tmdb_id: 9 });
  });

  it('a look-only view without search rights shows no search', () => {
    expect(canSearch(fakeActions({ readOnly: true }))).toBe(false);
    expect(canSearch(fakeActions({ readOnly: true, searchOthers: true }))).toBe(true);
    const plain = fakeActions();
    expect(forOwner(plain, 4)).toBe(plain);
  });
});

describe('poster quick buttons', () => {
  it('sit beside the card button, never inside it', () => {
    const onToggle = vi.fn();
    const search = vi.fn();
    render(
      <NebulaPoster
        title="Black Clover"
        image=""
        meta="2023 · wanted"
        stuck={false}
        expanded={false}
        onToggle={onToggle}
        quick={
          <button type="button" onClick={search}>
            Search now
          </button>
        }
      />,
    );
    const quick = screen.getByRole('button', { name: 'Search now' });
    expect(quick.closest('.wlp-poster')).toBeNull();
    fireEvent.click(quick);
    expect(search).toHaveBeenCalled();
    expect(onToggle).not.toHaveBeenCalled();
  });
});
