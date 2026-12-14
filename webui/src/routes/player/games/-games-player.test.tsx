/**
 * Tests for Desktop /player Games pillar:
 * - USB / Bluetooth controller classification
 * - Live Chat + 1-Click Quick Chat + Emoji Reaction Bar
 */

import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { GameSessionChat } from '../-ui/game-session-chat';
import { classifyController } from '../-ui/use-game-controllers';

describe('USB & Bluetooth controller classification', () => {
  it('recognizes DualSense, Xbox Wireless, Switch Pro, and 8BitDo controllers', () => {
    expect(
      classifyController(
        'DualSense Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 0ce6)',
      ),
    ).toMatchObject({ name: 'DualSense Wireless', brand: 'playstation', transport: 'wireless' });

    expect(
      classifyController('Xbox Wireless Controller Bluetooth (Vendor: 045e Product: 0b13)'),
    ).toMatchObject({ name: 'Xbox Wireless Controller', brand: 'xbox', transport: 'bluetooth' });

    expect(
      classifyController('Pro Controller (STANDARD GAMEPAD Vendor: 057e Product: 2009)'),
    ).toMatchObject({ name: 'Switch Pro Controller', brand: 'nintendo', transport: 'wireless' });

    expect(classifyController('8BitDo Pro 2 USB Gamepad (Vendor: 2dc8)')).toMatchObject({
      name: '8BitDo Controller',
      brand: '8bitdo',
      transport: 'usb',
    });
  });
});

describe('GameSessionChat live chat, quick chat & reactions', () => {
  it('renders profile names and fires message, quick_action, and reaction callbacks', () => {
    const onSend = vi.fn();
    const profileNames = new Map<number, string>([
      [1, 'BoulderBadgeDad'],
      [2, 'Kiddo'],
    ]);

    render(
      <GameSessionChat
        messages={[
          {
            id: 1,
            session_id: 's1',
            profile_id: 1,
            kind: 'message',
            body: 'Watch this jump!',
            created_at: '2026-12-14T00:00:00Z',
          },
          {
            id: 2,
            session_id: 's1',
            profile_id: 2,
            kind: 'quick_action',
            body: 'Nice move!',
            created_at: '2026-12-14T00:00:05Z',
          },
        ]}
        quickActions={[
          { id: 'nice', label: 'Nice move!' },
          { id: 'pass_ctrl', label: 'Pass the controller!' },
        ]}
        profileNames={profileNames}
        onSend={onSend}
      />,
    );

    expect(screen.getByText('BoulderBadgeDad')).toBeInTheDocument();
    expect(screen.getByText('Watch this jump!')).toBeInTheDocument();
    expect(screen.getByText('Kiddo')).toBeInTheDocument();

    // 1-click quick chat
    fireEvent.click(screen.getByRole('button', { name: 'Pass the controller!' }));
    expect(onSend).toHaveBeenCalledWith('Pass the controller!', 'quick_action');

    // Emoji reaction
    fireEvent.click(screen.getByRole('button', { name: 'React with 🔥' }));
    expect(onSend).toHaveBeenCalledWith('🔥', 'reaction');

    // Text message submit
    const input = screen.getByLabelText('Chat message');
    fireEvent.change(input, { target: { value: 'Let me try next!' } });
    fireEvent.submit(input.closest('form')!);
    expect(onSend).toHaveBeenCalledWith('Let me try next!', 'message');
  });
});
