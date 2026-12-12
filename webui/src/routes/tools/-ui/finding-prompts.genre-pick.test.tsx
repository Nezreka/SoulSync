/**
 * #2552: a genre enrichment finding with only ambiguous genres used to fail
 * on Apply with nothing to do. now it asks which genre it is.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';

import { genrePickChoices } from './finding-fix';
import { useFindingPrompts } from './finding-prompts';

const CHOICES = [{ raw: 'Rap/Hip Hop', candidates: ['Hip Hop', 'Trip Hop'] }];

function Harness() {
  const prompts = useFindingPrompts();
  const [result, setResult] = useState<string | null | undefined>(undefined);
  return (
    <div>
      <button onClick={() => void prompts.promptGenrePick('Kendrick', CHOICES).then(setResult)}>
        open
      </button>
      <span data-testid="result">{String(result)}</span>
      {prompts.promptNode}
    </div>
  );
}

describe('genre pick prompt', () => {
  it('resolves the genre picked', async () => {
    render(<Harness />);
    fireEvent.click(screen.getByText('open'));
    expect(screen.getByText('Pick a genre for Kendrick')).toBeTruthy();
    fireEvent.click(screen.getByText('Hip Hop'));
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('genre:Hip Hop'));
  });

  it('keep as is resolves keep', async () => {
    render(<Harness />);
    fireEvent.click(screen.getByText('open'));
    fireEvent.click(screen.getByText('Keep as is'));
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('keep'));
  });

  it('cancel resolves null', async () => {
    render(<Harness />);
    fireEvent.click(screen.getByText('open'));
    fireEvent.click(document.querySelector('#_genre-pick-cancel')!);
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('null'));
  });
});

describe('genrePickChoices', () => {
  it('reads raw_genre or raw, drops empties and repeats', () => {
    expect(
      genrePickChoices([
        { raw_genre: 'Rap/Hip Hop', candidates: ['Hip Hop', ''] },
        { raw: 'rap/hip hop', candidates: ['Trip Hop'] },
        { raw_genre: 'Alt', candidates: [] },
        null,
      ]),
    ).toEqual([{ raw: 'Rap/Hip Hop', candidates: ['Hip Hop'] }]);
    expect(genrePickChoices(undefined)).toEqual([]);
  });
});
