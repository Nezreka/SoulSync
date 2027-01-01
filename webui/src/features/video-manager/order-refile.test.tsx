import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { OrderPlan } from './api';

import * as api from './api';
import { OrderRefile } from './manager-extras';

/** picking an order says what already sits under the pack's own numbers (#3036) */
const move = (file_id: number, from: string, to: string, sure = true) => ({
  file_id,
  filename: `hunter ${file_id}.mkv`,
  from,
  to,
  title: 'Story',
  sure,
});
const plan = (over: Partial<OrderPlan> = {}): OrderPlan => ({
  order: 'TVDB: DVD Order',
  files: 1,
  moves: [move(1, 'S04E01', 'S02E12'), move(2, 'S02E01', 'S01E14', false)],
  blocked: [],
  ...over,
});

beforeEach(() => {
  window.showToast = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('files that went in by their pack’s numbers', () => {
  it('ticks the known ones, leaves the rest to you, and moves the ticked', async () => {
    const ask = vi.spyOn(api, 'planByOrder').mockResolvedValue(plan());
    const apply = vi
      .spyOn(api, 'applyByOrder')
      .mockResolvedValue({ moved: 2, not_renamed: 0, batch: 'b9' });
    const onChanged = vi.fn();
    render(<OrderRefile showId={9} onChanged={onChanged} />);

    expect(await screen.findByLabelText('Move hunter 1.mkv')).toBeChecked();
    expect(screen.getByLabelText('Move hunter 2.mkv')).not.toBeChecked();
    expect(screen.getByText('S04E01 to S02E12 · Story')).toBeInTheDocument();
    expect(ask).toHaveBeenCalledWith(9, undefined);

    ask.mockResolvedValue(plan({ files: 2 }));
    fireEvent.click(screen.getByLabelText('Move hunter 2.mkv'));
    await waitFor(() => expect(ask).toHaveBeenLastCalledWith(9, [1, 2]));
    ask.mockResolvedValue(plan({ files: 0, moves: [] }));
    fireEvent.click(await screen.findByRole('button', { name: 'Move 2 files' }));

    await waitFor(() => expect(apply).toHaveBeenCalledWith(9, [1, 2]));
    expect(onChanged).toHaveBeenCalledWith({
      batch: 'b9',
      text: '2 files filed by TVDB: DVD Order',
    });
    await waitFor(() => expect(screen.queryByRole('button', { name: /Move/ })).toBeNull());
  });

  it('says why a file stays, and that no file has to move when none does (#3224)', async () => {
    vi.spyOn(api, 'planByOrder').mockResolvedValueOnce(
      plan({
        files: 0,
        blocked: [
          {
            file_id: 1,
            filename: '',
            from: '',
            to: '',
            why: 'S02E12 already has a file that stays',
          },
        ],
      }),
    );
    const { unmount } = render(<OrderRefile showId={9} onChanged={vi.fn()} />);
    expect(await screen.findByText(/S02E12 already has a file that stays/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Move' })).toBeDisabled();
    unmount();

    vi.spyOn(api, 'planByOrder').mockResolvedValue(plan({ files: 0, moves: [] }));
    render(<OrderRefile showId={9} onChanged={vi.fn()} />);
    expect(await screen.findByText(/No file here has to move/)).toHaveTextContent(
      'TVDB: DVD Order says',
    );
    expect(screen.queryByRole('button')).toBeNull();
  });
});
