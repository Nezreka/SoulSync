import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { SavedChannel } from '../-lib/channels';

import { EMPTY_SPEC } from '../-lib/channels';
import { YourChannels } from './your-channels';

const saved = (id: string, name: string, scope: 'mine' | 'server'): SavedChannel => ({
  id,
  scope,
  spec: { ...EMPTY_SPEC, name },
});
const made = [saved('1', 'Saturday Cartoons', 'mine'), saved('2', 'House Movies', 'server')];
const show = (canEditServer: boolean, list = made) => {
  const calls = { onEdit: vi.fn(), onRemove: vi.fn(), onMake: vi.fn(), onClose: vi.fn() };
  render(
    <YourChannels
      made={list}
      channels={[{ id: 'made-2', name: 'House Movies', kind: 'server', blurb: 'Films', pool: [] }]}
      canEditServer={canEditServer}
      {...calls}
    />,
  );
  return calls;
};

describe('your channels', () => {
  it('opens one to change and offers to delete it, even with nothing to air', () => {
    const calls = show(true);
    expect(screen.getByText('Nothing to air right now')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Edit Saturday Cartoons' }));
    expect(calls.onEdit).toHaveBeenCalledWith(made[0]);
    fireEvent.click(screen.getByRole('button', { name: 'Delete House Movies' }));
    expect(calls.onRemove).toHaveBeenCalledWith(made[1]);
  });

  it("leaves out everyone's channels for someone who can't change them", () => {
    show(false);
    expect(screen.getByText('Saturday Cartoons')).toBeTruthy();
    expect(screen.queryByText('House Movies')).toBeNull();
  });

  it('with none made, the way to make one', () => {
    const calls = show(true, []);
    fireEvent.click(screen.getByRole('button', { name: 'Make a channel' }));
    expect(calls.onMake).toHaveBeenCalled();
  });
});
