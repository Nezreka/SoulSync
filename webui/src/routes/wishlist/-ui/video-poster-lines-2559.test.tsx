import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { VideoMovieItem } from '../-video.types';

import { movieCardLines, movieCardMeta } from '../-video.helpers';
import { NebulaPoster } from './nebula-parts';

/**
 * #2559: a poster card's title and its hunt line were one cut-off line each,
 * so "2021 · 8 tries · today · asked..." never said who asked. now the hunt
 * and who it's for are their own lines and wrap.
 */

const movie: VideoMovieItem = {
  tmdb_id: 1,
  title: 'Valley of Hype: The Culture That Built Elizabeth Holmes',
  year: 2021,
  status: 'wanted',
  requests: [{ id: 1, requester: 'Maya', source: 'seerr' }],
} as VideoMovieItem;

describe('poster card lines', () => {
  it('splits the hunt from who it is for, and the old one line still joins them', () => {
    const lines = movieCardLines(movie);
    expect(lines.who).toBe('asked by Maya via Seerr');
    expect(lines.status.includes('asked')).toBe(false);
    expect(movieCardMeta(movie)).toBe(`${lines.status} · ${lines.who}`);
  });

  it('draws the who line on its own, with the full text on hover', () => {
    const lines = movieCardLines(movie);
    render(
      <NebulaPoster
        title={movie.title}
        image=""
        meta={lines.status}
        who={lines.who}
        stuck={false}
        expanded={false}
        onToggle={vi.fn()}
      />,
    );
    expect(screen.getByText('asked by Maya via Seerr')).toHaveAttribute(
      'title',
      'asked by Maya via Seerr',
    );
    expect(screen.getByText(movie.title)).toHaveAttribute('title', movie.title);
    expect(screen.getByRole('button')).toHaveAccessibleName(
      `${movie.title}, ${lines.status}, asked by Maya via Seerr`,
    );
  });

  it('no who line when nobody asked', () => {
    const { container } = render(
      <NebulaPoster
        title="Solo"
        image=""
        meta="2020 · wanted"
        stuck={false}
        expanded={false}
        onToggle={vi.fn()}
      />,
    );
    expect(container.querySelector('.wlp-poster-who')).toBeNull();
  });
});
