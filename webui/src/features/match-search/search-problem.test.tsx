import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { ADULT, clearPerms, stubPerms } from '@/test/perms';

import { SearchProblem, SearchProblemText, searchFailure } from './search-problem';

afterEach(() => clearPerms());

describe('a source that was never really asked (#3185)', () => {
  it.each([
    ['not_set_up', true],
    ['refused', true],
    ['busy', false],
    ['unreachable', false],
  ] as const)('%s: the way to the settings is there: %s', (why, link) => {
    stubPerms(ADULT, { isAdmin: true });
    render(<SearchProblemText problem={new SearchProblem('Discogs said no.', 'discogs', why)} />);
    expect(screen.getByText(/Discogs said no\./)).toBeInTheDocument();
    const found = screen.queryByRole('link', { name: 'Open its settings' });
    expect(found !== null).toBe(link);
    if (found)
      expect(found).toHaveAttribute('href', '/settings?tab=connections&view=services&open=discogs');
  });

  it('somebody who cannot open the settings gets the sentence only', () => {
    stubPerms(ADULT);
    render(<SearchProblemText problem={new SearchProblem('No key.', 'discogs', 'not_set_up')} />);
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('an answer without a reason stays a plain error', () => {
    const plain = searchFailure({ success: false, error: 'broken' }, 'discogs', 'Search failed');
    expect(plain).not.toBeInstanceOf(SearchProblem);
    expect(plain.message).toBe('broken');
    expect(searchFailure({ success: false }, 'discogs', 'Search failed').message).toBe(
      'Search failed',
    );
  });
});
