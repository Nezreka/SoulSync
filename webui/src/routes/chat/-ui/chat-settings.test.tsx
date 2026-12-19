import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ChatSettings } from './chat-settings';

function fakeApi() {
  return {
    settings: vi.fn(async () => ({
      room: 'SoulSync',
      auto_join: true,
      giphy_key_set: true,
      history_retention_days: 30,
      avatar: 7,
      badge: 'vinyl nerd',
    })),
    saveSettings: vi.fn(async (b: Record<string, unknown>) => ({
      ok: true,
      room: b.room as string,
      badge: b.badge as string,
    })),
  };
}

describe('the chat settings cog', () => {
  beforeEach(() => localStorage.clear());

  it('opens on Profile with the account copy, and an avatar saves on pick and is announced', async () => {
    const api = fakeApi();
    const onAvatar = vi.fn();
    render(
      <ChatSettings
        selfName="zed"
        api={api}
        onClose={vi.fn()}
        onSaved={vi.fn()}
        onAvatar={onAvatar}
        onNowPlayingOff={vi.fn()}
      />,
    );
    expect(await screen.findByDisplayValue('vinyl nerd')).toBeTruthy();
    expect(localStorage.getItem('chat_avatar')).toBe('7');
    // the reserved avatar isn't offered to someone else
    expect(screen.queryByTitle('Avatar 100')).toBeNull();
    fireEvent.click(screen.getByTitle('Avatar 12'));
    expect(api.saveSettings).toHaveBeenCalledWith({ avatar: 12 });
    expect(onAvatar).toHaveBeenCalledWith(12);
    expect(localStorage.getItem('chat_avatar')).toBe('12');
  });

  it('says why a badge will not show', async () => {
    render(
      <ChatSettings
        selfName="zed"
        api={fakeApi()}
        onClose={vi.fn()}
        onSaved={vi.fn()}
        onAvatar={vi.fn()}
        onNowPlayingOff={vi.fn()}
      />,
    );
    const input = await screen.findByDisplayValue('vinyl nerd');
    fireEvent.change(input, { target: { value: 'lead dev' } });
    expect(screen.getByText(/aren't allowed/)).toBeTruthy();
  });

  it('saves the room tab, keeps the untouched key, and retracts now playing when turned off', async () => {
    localStorage.setItem('chat_np', '1');
    const api = fakeApi();
    const onSaved = vi.fn();
    const onClose = vi.fn();
    const npOff = vi.fn();
    render(
      <ChatSettings
        selfName="zed"
        api={api}
        onClose={onClose}
        onSaved={onSaved}
        onAvatar={vi.fn()}
        onNowPlayingOff={npOff}
      />,
    );
    await screen.findByDisplayValue('vinyl nerd');
    fireEvent.click(screen.getByRole('tab', { name: 'Room' }));
    fireEvent.change(screen.getByDisplayValue('SoulSync'), { target: { value: 'SoulSync2' } });
    fireEvent.click(screen.getByRole('tab', { name: 'Notifications' }));
    fireEvent.click(screen.getByLabelText(/Share what I'm playing/));
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith('SoulSync2'));
    const body = api.saveSettings.mock.calls[0]![0];
    expect(body).toMatchObject({ room: 'SoulSync2', auto_join: true, history_retention_days: 30 });
    expect(body).not.toHaveProperty('giphy_key');
    expect(npOff).toHaveBeenCalled();
    expect(localStorage.getItem('chat_np')).toBe('0');
    expect(onClose).toHaveBeenCalled();
  });

  it('a refused save stays open', async () => {
    const api = fakeApi();
    api.saveSettings.mockRejectedValueOnce(new Error('Admin access required'));
    const onClose = vi.fn();
    render(
      <ChatSettings
        selfName="zed"
        api={api}
        onClose={onClose}
        onSaved={vi.fn()}
        onAvatar={vi.fn()}
        onNowPlayingOff={vi.fn()}
      />,
    );
    await screen.findByDisplayValue('vinyl nerd');
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(api.saveSettings).toHaveBeenCalled());
    expect(onClose).not.toHaveBeenCalled();
  });
});
