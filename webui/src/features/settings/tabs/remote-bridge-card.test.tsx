import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import RemoteBridgeCard from './remote-bridge-card';
import * as api from './remote-bridge.api';

vi.mock('./remote-bridge.api');

const bridge = {
  installed: true,
  path: null,
  fingerprint: 'a',
  installed_fingerprint: 'a',
  outdated: false,
  can_install: true,
  platform: 'windows',
  caps: { webrtc: true, moonlight: true, chiaki: true },
  download_url: '',
  devices_can_play: false,
};

describe('play on tv and phone apps', () => {
  beforeEach(() => {
    vi.mocked(api.fetchRemoteBridgeStatus).mockResolvedValue(bridge);
    vi.mocked(api.fetchRemoteHosts).mockResolvedValue({ hosts: [] });
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });
  const theSwitch = () =>
    screen.getByRole<HTMLInputElement>('switch', { name: /TV and phone apps/ });

  it('is off as the server says, and saves the moment it is turned on', async () => {
    vi.mocked(api.setRemotePlayDevices).mockResolvedValue({});
    render(<RemoteBridgeCard />);
    await waitFor(() => expect(theSwitch().disabled).toBe(false));
    expect(theSwitch().checked).toBe(false);
    fireEvent.click(theSwitch());
    expect(api.setRemotePlayDevices).toHaveBeenCalledWith(true);
    expect(theSwitch().checked).toBe(true);
  });

  it('goes back and says so when the save fails', async () => {
    vi.mocked(api.setRemotePlayDevices).mockRejectedValue(new Error('No disk space'));
    render(<RemoteBridgeCard />);
    await waitFor(() => expect(theSwitch().disabled).toBe(false));
    fireEvent.click(theSwitch());
    expect((await screen.findByRole('alert')).textContent).toBe('No disk space');
    expect(theSwitch().checked).toBe(false);
  });
});
