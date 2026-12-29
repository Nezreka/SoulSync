/** Settings > You > Playback: Discord status */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { DiscordStatus } from '../../-player.api';

const api = vi.hoisted(() => ({
  status: {} as Record<string, unknown>,
  calls: [] as Record<string, unknown>[],
}));

vi.mock('../../-player.api', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  discordStatusQuery: () => ({
    queryKey: ['discord-test'],
    queryFn: async () => ({ ...api.status }),
  }),
  saveDiscordStatus: vi.fn(async (changes: Record<string, unknown>) => {
    api.calls.push(changes);
    Object.assign(api.status, changes);
    if (typeof changes.application_id === 'string') api.status.ready = true;
    return { ...api.status };
  }),
}));

import { DiscordCard } from './discord';

const member: DiscordStatus = { on: false, ready: true, helper_connected: false };
const admin: DiscordStatus = {
  ...member,
  here: false,
  here_found: true,
  here_problem: '',
  application_id: '',
  built_in: false,
};

function mount(status: DiscordStatus) {
  api.status = { ...status };
  api.calls = [];
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <DiscordCard />
    </QueryClientProvider>,
  );
}
afterEach(cleanup);

describe('discord status', () => {
  it('turns on, then offers the file for the computer discord is on', async () => {
    mount(member);
    fireEvent.click(await screen.findByRole('switch', { name: 'Discord status' }));
    const file = await screen.findByRole('link', { name: 'Download the file' });
    expect(api.calls).toEqual([{ on: true }]);
    const url = new URL(file.getAttribute('href')!, window.location.origin);
    expect(url.pathname).toBe('/api/player/discord/helper.py');
    expect(url.searchParams.get('server')).toBe(window.location.origin);
    expect(screen.getByRole('status').textContent).toBe('Not connected yet.');
    // the server's own discord and the ID are the admin's
    expect(screen.queryByRole('switch', { name: /own computer/ })).toBeNull();
    expect(screen.queryByLabelText('Discord application ID')).toBeNull();
  });

  it("on the server's own discord there's nothing to download", async () => {
    mount({ ...admin, on: true, application_id: '1'.repeat(18) });
    fireEvent.click(await screen.findByRole('switch', { name: /own computer/ }));
    await waitFor(() => expect(screen.queryByText('Download the file')).toBeNull());
    expect(api.calls).toEqual([{ here: true }]);
  });

  it('says what discord said', async () => {
    mount({
      ...admin,
      on: true,
      here: true,
      here_found: false,
      here_problem: "Discord isn't running on this computer",
    });
    expect((await screen.findByRole('status')).textContent).toBe(
      "Discord isn't running on this computer. It keeps trying.",
    );
  });

  it('needs an application ID: an admin puts it in, a member sees nothing', async () => {
    mount({ ...admin, ready: false });
    const box = await screen.findByLabelText('Discord application ID');
    const toggle = screen.getByRole<HTMLButtonElement>('switch', { name: 'Discord status' });
    expect(toggle.disabled).toBe(true);
    const save = screen.getByRole<HTMLButtonElement>('button', { name: 'Save' });
    fireEvent.change(box, { target: { value: 'my app' } });
    expect(save.disabled).toBe(true);
    fireEvent.change(box, { target: { value: ' 123456789012345678 ' } });
    fireEvent.click(save);
    await waitFor(() => expect(toggle.disabled).toBe(false));
    expect(api.calls).toEqual([{ application_id: '123456789012345678' }]);

    cleanup();
    mount({ ...member, ready: false });
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByText('Discord status')).toBeNull();
  });

  it('a new file only after asking', async () => {
    const ask = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    window.showConfirmDialog = ask;
    mount({ ...member, on: true, helper_connected: true });
    expect((await screen.findByRole('status')).textContent).toBe('Connected.');
    fireEvent.click(screen.getByRole('button', { name: 'New file' }));
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    expect(api.calls).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'New file' }));
    await waitFor(() => expect(api.calls).toEqual([{ new_link: true }]));
  });

  it('needs no file inside the desktop app', async () => {
    const call = vi.fn(async (name: string) =>
      name === 'state' ? { discord: { on: true, there: true } } : undefined,
    );
    vi.stubGlobal('soulsyncDesktop', { call, onState: () => () => undefined });
    try {
      mount(member);
      fireEvent.click(await screen.findByRole('switch', { name: 'Discord status' }));
      expect(await screen.findByRole('switch', { name: 'Discord on this computer' })).toBeChecked();
      expect(screen.queryByRole('link', { name: 'Download the file' })).toBeNull();
      expect(call).toHaveBeenCalledWith('discord');
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
