/**
 * the detail page's Ratings & reviews: every review tmdb has as a card, the
 * older single `review` when that's all an older server sends, nothing at all
 * without one, and a click opens the whole review under the row.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: unknown }) => children,
}));

import { Reviews } from './detail';

const long = 'A revolutionary movie on all fronts. '.repeat(20).trim();

describe('Reviews', () => {
  it('shows each review with its score out of five, and opens one in full', () => {
    render(
      <Reviews
        extras={{
          reviews: [
            { author: 'mdediego', content: long, rating: 9, created: '2026-11-29' },
            { author: 'Daniel', content: 'Forever one of the best.', rating: null },
          ],
        }}
      />,
    );
    expect(screen.getByText('Ratings & reviews')).toBeTruthy();
    expect(screen.getByText('★ 4.5')).toBeTruthy();
    expect(screen.getByText('Daniel')).toBeTruthy();
    expect(screen.queryByText('Close')).toBeNull();
    fireEvent.click(screen.getAllByRole('button')[0]);
    expect(screen.getByText('Close')).toBeTruthy();
    fireEvent.click(screen.getByText('Close'));
    expect(screen.queryByText('Close')).toBeNull();
  });

  it('falls back to the single review an older server sends', () => {
    render(<Reviews extras={{ review: { author: 'Roger', content: 'A masterpiece.' } }} />);
    expect(screen.getByText('Roger')).toBeTruthy();
  });

  it('draws nothing without reviews', () => {
    const { container } = render(<Reviews extras={{}} />);
    expect(container.innerHTML).toBe('');
  });
});
