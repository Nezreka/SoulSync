import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import RemoteAccessDialog from './remote-access-dialog';
import * as api from './remote-bridge.api';

vi.mock('./remote-bridge.api');

const person = (id: number, name: string, over = {}) => ({
  id,
  name,
  is_admin: false,
  allowed: false,
  account_id: '',
  ...over,
});
const access: api.HostAccess = {
  accounts: [
    { id: '', name: 'Main account' },
    { id: 'k', name: 'Kid' },
  ],
  profiles: [person(1, 'Dad', { is_admin: true, allowed: true }), person(7, 'Ada')],
};
const ps4 = { id: 'h', kind: 'chiaki' as const, name: 'PS4-581', metadata: { host_type: 'PS4' } };

beforeEach(() => {
  vi.mocked(api.fetchHostAccess).mockResolvedValue(access);
  vi.mocked(api.saveHostAccess).mockImplementation(async (_h, body) => ({
    ...access,
    profiles: access.profiles.map((p) => {
      const on = body.players?.find((x) => x.profile_id === p.id);
      return { ...p, allowed: p.is_admin || Boolean(on), account_id: on?.account_id ?? '' };
    }),
  }));
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('shares it with a flick of a switch, and as their own account', async () => {
  render(<RemoteAccessDialog host={ps4} onClose={() => {}} />);
  fireEvent.click(await screen.findByRole('switch', { name: 'Ada can play' }));
  expect(api.saveHostAccess).toHaveBeenLastCalledWith('h', {
    players: [{ profile_id: 7, account_id: '' }],
  });
  fireEvent.change(await screen.findByLabelText('Ada plays as'), { target: { value: 'k' } });
  expect(api.saveHostAccess).toHaveBeenLastCalledWith('h', {
    players: [{ profile_id: 7, account_id: 'k' }],
  });
  // an admin can't be turned off, and isn't sent unless they play as someone else
  expect(screen.queryByRole('switch', { name: 'Dad can play' })).toBeNull();
});

it('puts the switch back and says why when it wasn’t saved', async () => {
  vi.mocked(api.saveHostAccess).mockRejectedValueOnce(new Error('Database is busy'));
  render(<RemoteAccessDialog host={ps4} onClose={() => {}} />);
  const ada = await screen.findByRole<HTMLInputElement>('switch', { name: 'Ada can play' });
  fireEvent.click(ada);
  expect((await screen.findByRole('alert')).textContent).toBe('Database is busy');
  expect(ada.checked).toBe(false);
});

it('pairs another account from the same place, digits only and all eight of them', async () => {
  vi.mocked(api.pairRemoteHost).mockResolvedValue({} as never);
  render(<RemoteAccessDialog host={ps4} onClose={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Add another account' }));
  expect(screen.getByText(/Remote Play Connection Settings, Add Device/)).toBeTruthy();
  const form = screen.getByLabelText('PSN account ID').closest('form')!;
  const pair = within(form).getByRole<HTMLButtonElement>('button', { name: 'Pair' });
  fireEvent.change(screen.getByLabelText('Whose account'), { target: { value: 'Ada' } });
  fireEvent.change(screen.getByLabelText('PSN account ID'), { target: { value: '42' } });
  fireEvent.change(screen.getByLabelText('The 8 digits'), { target: { value: '1234 56' } });
  expect(pair.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText('The 8 digits'), { target: { value: '1234 5678' } });
  fireEvent.click(pair);
  await waitFor(() =>
    expect(api.pairRemoteHost).toHaveBeenCalledWith('h', {
      pin: '12345678',
      psn_account_id: '42',
      account_name: 'Ada',
      another: true,
    }),
  );
  await waitFor(() => expect(api.fetchHostAccess).toHaveBeenCalledTimes(2));
});

it('a PC has no accounts, and says what sharing one means', async () => {
  vi.mocked(api.fetchHostAccess).mockResolvedValue({ ...access, accounts: [access.accounts[0]] });
  render(
    <RemoteAccessDialog
      host={{ id: 'p', kind: 'moonlight', name: 'PC', metadata: {} }}
      onClose={() => {}}
    />,
  );
  expect(await screen.findByText(/has the whole PC/)).toBeTruthy();
  expect(screen.queryByText('PSN accounts')).toBeNull();
});
