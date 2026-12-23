/** the note on a playlist whose service won't hand it over any more */

import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { SourceProblemNote } from './source-problem';

const GONE = {
  kind: 'hidden',
  text: 'Deleted or private on Tidal',
  detail: 'Your songs stay.',
};
const OUT = { kind: 'signed_out', text: 'Sign in to Tidal again', detail: 'Your songs stay.' };

afterEach(() => {
  delete window.getCurrentProfileContext;
  delete (window as { openMyAccountsModal?: unknown }).openMyAccountsModal;
  delete (window as { navigateToPage?: unknown }).navigateToPage;
});

describe('the note', () => {
  it("isn't there for a playlist that reads fine", () => {
    const { container } = render(<SourceProblemNote problem={null} onRefresh={vi.fn()} />);
    expect(container.innerHTML).toBe('');
  });

  it('says what happened, and Refresh looks again', () => {
    const onRefresh = vi.fn();
    render(<SourceProblemNote problem={GONE} onRefresh={onRefresh} />);
    expect(screen.getByRole('note')).toHaveTextContent(
      'Deleted or private on TidalYour songs stay.',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('has no button where there is nothing to press', () => {
    render(
      <>
        <SourceProblemNote problem={GONE} />
        <SourceProblemNote problem={OUT} />
      </>,
    );
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('a signed out account goes to where this person signs in', () => {
    const accounts = vi.fn();
    const go = vi.fn();
    window.openMyAccountsModal = accounts;
    window.navigateToPage = go as typeof window.navigateToPage;
    const onRefresh = vi.fn();
    render(<SourceProblemNote problem={OUT} onRefresh={onRefresh} />);
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect([accounts.mock.calls.length, go.mock.calls.length]).toEqual([1, 0]);
    window.getCurrentProfileContext = () => ({ profileId: 1, isAdmin: true }) as never;
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(accounts).toHaveBeenCalledTimes(1);
    expect(go).toHaveBeenCalledWith('settings');
    expect(onRefresh).not.toHaveBeenCalled();
  });
});
