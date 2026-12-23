import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { VdlReviewPane, useVdlReview } from './vdl-review';

/** the recycle bin on the video Downloads page when it can't be read: it said
 *  so twice over, and "Loading…" under it for ever */

let ok = false;

function Page() {
  const review = useVdlReview();
  return (
    <>
      <button type="button" onClick={() => void review.loadReview()}>
        open
      </button>
      <VdlReviewPane review={review} onChanged={() => undefined} />
    </>
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('the recycle bin', () => {
  it('that cannot be read says it once, and Try again reads it', async () => {
    ok = false;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (asked: Request | string) =>
        (typeof asked === 'string' ? asked : asked.url).includes('recycle')
          ? new Response(JSON.stringify(ok ? { items: [] } : { error: 'no' }))
          : new Response(JSON.stringify({ success: true, items: [] })),
      ),
    );
    const { container } = render(<Page />);
    expect(screen.getByText('Loading…')).toBeInTheDocument();
    fireEvent.click(screen.getByText('open'));
    expect(await screen.findByRole('alert')).toHaveTextContent("The recycle bin couldn't be read.");
    expect(screen.queryByText('Loading…')).toBeNull();
    expect(container.textContent!.match(/recycle bin couldn/gi)).toHaveLength(1);
    ok = true;
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
    expect(screen.queryByText('Loading…')).toBeNull();
  });
});
