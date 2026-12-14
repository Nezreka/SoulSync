import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { LiveListingsNote } from './live-listings-note';

// #2727: the channels came before their listings and the grid sat blank
describe('the TV listings note', () => {
  it('says the listings are on their way while there are none yet', () => {
    render(<LiveListingsNote hasListings={false} fetching failed={false} onRetry={() => {}} />);
    expect(screen.getByRole('status')).toHaveTextContent('Getting the TV listings…');
  });

  it('stays out of the way while the next window loads over the last', () => {
    const { container } = render(
      <LiveListingsNote hasListings fetching failed={false} onRetry={() => {}} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('offers to try again when they did not load', () => {
    const retry = vi.fn();
    render(<LiveListingsNote hasListings={false} fetching={false} failed onRetry={retry} />);
    expect(screen.getByRole('status')).toHaveTextContent("The TV listings didn't load.");
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(retry).toHaveBeenCalledOnce();
  });
});
