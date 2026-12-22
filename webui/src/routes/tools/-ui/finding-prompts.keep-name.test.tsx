// #2923: a merge of two artists asks which of the two names stays

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';

import { mergePair } from './finding-fix';
import { useFindingPrompts } from './finding-prompts';

const DETAILS = { artist_ids: [6, 84], names: ['彩糸乃七', 'Saishinonana'] };

function Harness() {
  const prompts = useFindingPrompts();
  const [result, setResult] = useState<string | null | undefined>(undefined);
  return (
    <div>
      <button onClick={() => void prompts.promptKeepName(mergePair(DETAILS)).then(setResult)}>
        open
      </button>
      <span data-testid="result">{String(result)}</span>
      {prompts.promptNode}
    </div>
  );
}

describe('keep name prompt', () => {
  it('sends the artist whose name stays', async () => {
    render(<Harness />);
    fireEvent.click(screen.getByText('open'));
    fireEvent.click(screen.getByText('彩糸乃七'));
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('keep:6'));
  });

  it('cancel merges nothing', async () => {
    render(<Harness />);
    fireEvent.click(screen.getByText('open'));
    fireEvent.click(screen.getByText('Cancel'));
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('null'));
  });

  it('a pair without both ids and names has nothing to choose', () => {
    expect(mergePair({ artist_ids: [6], names: ['a'] })).toEqual([]);
    expect(mergePair({ artist_ids: [6, 84], names: ['a', ''] })).toEqual([]);
    expect(mergePair(undefined)).toEqual([]);
  });
});
