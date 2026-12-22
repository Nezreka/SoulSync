import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { finishRemovals, removeWithUndo, UNDO_MS, useRemoved } from './undo';

type Opts = {
  history?: boolean;
  duration?: number;
  action: { label: string; run: () => void };
  onClose: () => void;
};
const toast = vi.fn();
const opts = () => toast.mock.calls[0][3] as Opts;

function List() {
  const gone = useRemoved('test');
  return <p>{['a', 'b'].filter((id) => !gone.has(id)).join(' ')}</p>;
}

const remove = (commit: () => Promise<unknown>) =>
  act(() => removeWithUndo({ scope: 'test', ids: ['a'], message: 'Removed a', commit }));

beforeEach(() => {
  toast.mockReset();
  toast.mockReturnValue(true);
  window.showToast = toast;
  render(<List />);
});
afterEach(async () => {
  await act(async () => finishRemovals());
  cleanup();
  Reflect.deleteProperty(window, 'showToast');
});

describe('removeWithUndo', () => {
  it('the row goes at once, the request when the toast closes', async () => {
    const commit = vi.fn(async () => undefined);
    remove(commit);
    expect(screen.getByText('b')).toBeTruthy();
    expect(commit).not.toHaveBeenCalled();
    expect(opts()).toMatchObject({ history: false, duration: UNDO_MS, action: { label: 'Undo' } });
    await act(async () => opts().onClose());
    expect(commit).toHaveBeenCalledTimes(1);
  });

  it('Undo puts it back and nothing is ever sent', async () => {
    const commit = vi.fn(async () => undefined);
    remove(commit);
    // the button runs, then its toast closes
    await act(async () => {
      opts().action.run();
      opts().onClose();
      window.dispatchEvent(new Event('pagehide'));
    });
    expect(screen.getByText('a b')).toBeTruthy();
    expect(commit).not.toHaveBeenCalled();
  });

  it('leaving the page finishes it, once', async () => {
    const commit = vi.fn(async () => undefined);
    remove(commit);
    await act(async () => {
      window.dispatchEvent(new Event('pagehide'));
      opts().onClose();
    });
    expect(commit).toHaveBeenCalledTimes(1);
  });

  it('a removal that fails says so and brings the row back', async () => {
    remove(() => Promise.reject(new Error('down')));
    await act(async () => opts().onClose());
    expect(toast).toHaveBeenLastCalledWith('Could not remove: down', 'error');
    expect(screen.getByText('a b')).toBeTruthy();
  });

  it('is sent right away when no toast could be shown', () => {
    toast.mockReturnValue(false);
    const commit = vi.fn(async () => undefined);
    remove(commit);
    expect(commit).toHaveBeenCalledTimes(1);
  });
});
