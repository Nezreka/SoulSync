/** Settings > This computer, inside the desktop app */

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { DesktopState } from '@/platform/desktop';

import { sectionsFor } from './catalog';
import { DesktopDiscordRow, DesktopSection } from './desktop';

const AWAY: DesktopState = {
  version: '3.7.6',
  platform: 'win32',
  current: 'abc',
  servers: [
    { id: 'abc', name: 'Home', home: 'http://10.0.0.5:8008', away: '' },
    { id: 'def', name: 'Other', home: 'http://10.0.0.6:8008', away: '' },
  ],
  here: { possible: true, size: 1, on: false, share: false, address: null, data: 'C:\\SoulSync' },
  closeToTray: true,
  openAtLogin: false,
  discord: { on: true, there: false },
  update: { state: 'none', version: '', share: 0, words: '' },
};
const HERE_STATE: DesktopState = {
  ...AWAY,
  current: 'here',
  here: { ...AWAY.here, on: true, share: true, address: 'http://10.0.0.9:8008' },
};

let state: DesktopState;
let changed: (next: DesktopState) => void;
const call = vi.fn(async (name: string) => (name === 'state' ? state : undefined));

beforeEach(() => {
  state = AWAY;
  call.mockClear();
  vi.stubGlobal('soulsyncDesktop', {
    platform: 'win32',
    call,
    onState: (hear: typeof changed) => ((changed = hear), () => undefined),
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('this computer', () => {
  it('is in the list only inside the app', () => {
    const ids = (app?: boolean) => sectionsFor(false, false, false, app).map((x) => x.id);
    expect(ids()).not.toContain('computer');
    expect(ids(true)).toContain('computer');
  });

  it('shows nothing in a browser', () => {
    vi.unstubAllGlobals();
    const { container } = render(<DesktopSection />);
    expect(container).toBeEmptyDOMElement();
  });

  it('saves the addresses of the server that is open', async () => {
    render(<DesktopSection />);
    const away = await screen.findByLabelText('Address away from home');
    expect(screen.getAllByLabelText('Address at home')).toHaveLength(1);
    const save = screen.getByRole('button', { name: 'Save' });
    expect(save).toBeDisabled();
    fireEvent.change(away, { target: { value: 'music.example.com' } });
    expect(save).toBeDisabled();
    fireEvent.change(away, { target: { value: 'https://music.example.com ' } });
    fireEvent.click(save);
    expect(call).toHaveBeenCalledWith('address', {
      id: 'abc',
      name: 'Home',
      home: 'http://10.0.0.5:8008',
      away: 'https://music.example.com',
    });
  });

  it('switches what the app does', async () => {
    render(<DesktopSection />);
    fireEvent.click(
      await screen.findByRole('switch', { name: 'Play on when the window is closed' }),
    );
    fireEvent.click(screen.getByRole('switch', { name: 'Start with this computer' }));
    fireEvent.click(screen.getByRole('button', { name: 'Change server' }));
    expect(call).toHaveBeenCalledWith('set', { closeToTray: false });
    expect(call).toHaveBeenCalledWith('set', { openAtLogin: true });
    expect(call).toHaveBeenCalledWith('choose', undefined);
  });

  it('says where a shared server on this computer is found', async () => {
    state = HERE_STATE;
    render(<DesktopSection />);
    expect(await screen.findByText('http://10.0.0.9:8008')).toBeInTheDocument();
    expect(screen.queryByLabelText('Address at home')).toBeNull();
    fireEvent.click(screen.getByRole('switch', { name: 'Open it to your other devices' }));
    expect(call).toHaveBeenCalledWith('set', { share: false });
    fireEvent.click(screen.getByRole('button', { name: 'Logs' }));
    expect(call).toHaveBeenCalledWith('folder', 'log');
  });

  it('follows an update from found to put in', async () => {
    render(<DesktopSection />);
    fireEvent.click(await screen.findByRole('button', { name: 'Look for updates' }));
    expect(call).toHaveBeenCalledWith('look', undefined);
    const update = (x: Partial<DesktopState['update']>) =>
      act(() => changed({ ...AWAY, update: { ...AWAY.update, version: '3.7.7', ...x } }));
    update({ state: 'there' });
    expect(screen.getByText('3.7.7 is out. This is 3.7.6.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Get it' }));
    expect(call).toHaveBeenCalledWith('update', undefined);
    update({ state: 'fetching', share: 0.42 });
    expect(screen.getByText('Fetching 3.7.7, 42%')).toBeInTheDocument();
    update({ state: 'failed', words: "The new version couldn't be fetched." });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(call.mock.calls.filter(([name]) => name === 'update')).toHaveLength(2);
    update({ state: 'ready' });
    fireEvent.click(screen.getByRole('button', { name: 'Start again' }));
    expect(call).toHaveBeenCalledWith('install', undefined);
  });

  it('tells discord by itself', () => {
    render(<DesktopDiscordRow state={{ ...AWAY, discord: { on: true, there: true } }} />);
    expect(screen.getByText('Connected to the Discord on this computer.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('switch', { name: 'Discord on this computer' }));
    expect(call).toHaveBeenCalledWith('set', { discord: false });
  });
});
