import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ChatSocial } from './chat-social';

function open(tab: 'friends' | 'blocked' | 'bookmarks' = 'friends') {
  const props = {
    tab,
    online: ['Amy'],
    avatars: { amy: 5 },
    onClose: vi.fn(),
    onChanged: vi.fn(),
    onUser: vi.fn(),
    onBrowse: vi.fn(),
    onMessage: vi.fn(),
  };
  render(<ChatSocial {...props} />);
  return props;
}

describe('Friends, Blocklist and Bookmarks', () => {
  beforeEach(() => {
    localStorage.clear();
    localStorage.setItem('chat_friends', JSON.stringify(['amy', 'bob']));
    localStorage.setItem('chat_blocked', JSON.stringify(['troll']));
  });

  it('lists friends with who is here, and counts every list', () => {
    open();
    expect(screen.getByRole('tab', { name: /Friends\s*2/ })).toBeTruthy();
    expect(screen.getByRole('tab', { name: /Blocked\s*1/ })).toBeTruthy();
    expect(screen.getByText('⭐ Friend • Online in room')).toBeTruthy();
    expect(screen.getByText('⭐ Friend • Soulseek user')).toBeTruthy();
    expect(screen.getByText('2 friends')).toBeTruthy();
  });

  it('adds by name to the open list, saved where chat.js keeps it', () => {
    const p = open('bookmarks');
    fireEvent.change(screen.getByRole('textbox', { name: /bookmark/ }), {
      target: { value: ' zed ' },
    });
    fireEvent.click(screen.getByRole('button', { name: '+ Add' }));
    expect(JSON.parse(localStorage.getItem('chat_peer_bookmarks') ?? '[]')).toEqual(['zed']);
    expect(p.onChanged).toHaveBeenCalled();
    expect(screen.getByText('zed')).toBeTruthy();
  });

  it('unblocks from the Blocked tab', () => {
    const p = open('blocked');
    expect(screen.queryByRole('button', { name: '💬 Message' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Unblock troll' }));
    expect(localStorage.getItem('chat_blocked')).toBe('[]');
    expect(p.onChanged).toHaveBeenCalled();
    expect(screen.getByText('No blocked users')).toBeTruthy();
  });

  it('a row browses, messages, or opens the card', () => {
    const p = open();
    const row = screen
      .getByRole('button', { name: 'bob' })
      .closest('.chat-social-row') as HTMLElement;
    fireEvent.click(within(row).getByRole('button', { name: '📁 Browse' }));
    expect(p.onBrowse).toHaveBeenCalledWith('bob');
    fireEvent.click(within(row).getByRole('button', { name: '💬 Message' }));
    expect(p.onMessage).toHaveBeenCalledWith('bob');
    fireEvent.click(screen.getByRole('button', { name: 'bob' }));
    expect(p.onUser).toHaveBeenCalledWith('bob');
  });

  it('filters, and says so when nothing matches', () => {
    open();
    fireEvent.change(screen.getByRole('textbox', { name: 'Filter list' }), {
      target: { value: 'zzz' },
    });
    expect(screen.getByText('No matches found')).toBeTruthy();
  });
});
