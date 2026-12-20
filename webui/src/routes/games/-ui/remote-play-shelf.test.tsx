import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import * as remoteApi from '@/features/settings/tabs/remote-bridge.api';
import { createTestQueryClient } from '@/test/query-client';

import { RemotePlayShelf } from './remote-play-shelf';

const mockNavigate = vi.fn();
let mockIsAdmin = true;

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => mockNavigate,
}));

vi.mock('@/platform/shell/my-permissions', () => ({
  useMyPermissions: () => ({ isAdmin: mockIsAdmin }),
}));

const PS5_HOST: remoteApi.RemoteGameHost = {
  id: 'ps5-1',
  kind: 'chiaki',
  name: 'PS5-672',
  host: '192.168.86.22',
  port: 9295,
  mac_address: '112233445566',
  paired: true,
  metadata: { host_type: 'PS5' },
};

const PC_HOST: remoteApi.RemoteGameHost = {
  id: 'pc-1',
  kind: 'moonlight',
  name: 'Gaming PC',
  host: '192.168.86.50',
  port: 47989,
  mac_address: 'AABBCCDDEEFF',
  paired: true,
  metadata: {},
};

const UNPAIRED_HOST: remoteApi.RemoteGameHost = {
  ...PS5_HOST,
  id: 'ps5-unpaired',
  name: 'Unpaired PS5',
  paired: false,
};

const READY_BRIDGE: remoteApi.RemoteBridgeStatus = {
  installed: true,
  path: '/bin/soulsync-remote-bridge',
  fingerprint: 'abc123',
  installed_fingerprint: 'abc123',
  outdated: false,
  can_install: true,
  platform: 'windows-x86_64',
  caps: { webrtc: true, moonlight: true, chiaki: true, hevc: true },
  download_url: 'https://example.test/bridge.zip',
};

function renderShelf(variant: 'dashboard' | 'player' = 'dashboard') {
  const qc = createTestQueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <RemotePlayShelf variant={variant} />
    </QueryClientProvider>,
  );
}

describe('RemotePlayShelf', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockNavigate.mockReset();
    mockIsAdmin = true;
  });

  it('hides tiles and makes zero API calls for non-admin profiles', () => {
    mockIsAdmin = false;
    const hostsSpy = vi.spyOn(remoteApi, 'fetchRemoteHosts');
    const bridgeSpy = vi.spyOn(remoteApi, 'fetchRemoteBridgeStatus');

    const { container } = renderShelf();

    expect(container.firstChild).toBeNull();
    expect(hostsSpy).not.toHaveBeenCalled();
    expect(bridgeSpy).not.toHaveBeenCalled();
  });

  it('shows paired PS5 and Moonlight PC tiles (excluding unpaired), wakes & launches into player', async () => {
    vi.spyOn(remoteApi, 'fetchRemoteHosts').mockResolvedValue({
      hosts: [PS5_HOST, PC_HOST, UNPAIRED_HOST],
    });
    vi.spyOn(remoteApi, 'fetchRemoteBridgeStatus').mockResolvedValue(READY_BRIDGE);
    const startSpy = vi.spyOn(remoteApi, 'startRemoteSession').mockResolvedValue({
      session: {
        session_id: 'remote-ps5-sess',
        host_id: 'ps5-1',
        kind: 'chiaki',
        host_name: 'PS5-672',
        app_id: null,
        app_title: 'PS5 Remote Play',
        host_profile_id: 1,
        width: 1920,
        height: 1080,
        fps: 60,
        bitrate_kbps: 15000,
        native_bridge: true,
        can_request_control: false,
        can_join_coop: false,
        created_at: '2026-12-20T12:00:00Z',
      },
    });

    renderShelf();

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Play PS5-672' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Play Gaming PC' })).toBeInTheDocument();
    });
    expect(screen.queryByText('Unpaired PS5')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Play PS5-672' }));

    await waitFor(() => {
      expect(startSpy).toHaveBeenCalledWith('ps5-1', {
        app_id: undefined,
        app_title: undefined,
        wake: true,
        prefer_hevc: expect.any(Boolean),
      });
      expect(mockNavigate).toHaveBeenCalledWith({
        to: '/games/play/$sessionId',
        params: { sessionId: 'remote-ps5-sess' },
      });
    });
  });

  it('loads Moonlight PC apps on demand and launches the selected app', async () => {
    vi.spyOn(remoteApi, 'fetchRemoteHosts').mockResolvedValue({ hosts: [PC_HOST] });
    vi.spyOn(remoteApi, 'fetchRemoteBridgeStatus').mockResolvedValue(READY_BRIDGE);
    const appsSpy = vi.spyOn(remoteApi, 'fetchRemoteHostApps').mockResolvedValue({
      apps: [
        { id: '101', title: 'Steam Big Picture' },
        { id: '102', title: 'Desktop' },
      ],
    });
    const startSpy = vi.spyOn(remoteApi, 'startRemoteSession').mockResolvedValue({
      session: {
        session_id: 'remote-pc-sess',
        host_id: 'pc-1',
        kind: 'moonlight',
        host_name: 'Gaming PC',
        app_id: '101',
        app_title: 'Steam Big Picture',
        host_profile_id: 1,
        width: 1920,
        height: 1080,
        fps: 60,
        bitrate_kbps: 15000,
        native_bridge: true,
        can_request_control: false,
        can_join_coop: false,
        created_at: '2026-12-20T12:00:00Z',
      },
    });

    renderShelf('player');

    const appsBtn = await screen.findByRole('button', { name: 'Apps' });
    fireEvent.click(appsBtn);

    const steamChip = await screen.findByRole('button', { name: 'Steam Big Picture' });
    expect(appsSpy).toHaveBeenCalledWith('pc-1');

    fireEvent.click(steamChip);

    await waitFor(() => {
      expect(startSpy).toHaveBeenCalledWith('pc-1', {
        app_id: '101',
        app_title: 'Steam Big Picture',
        wake: true,
        prefer_hevc: expect.any(Boolean),
      });
      // the player's tiles play on the player's own game page
      expect(mockNavigate).toHaveBeenCalledWith({
        to: '/player/games/play/$gameId',
        params: { gameId: 'remote' },
        search: { session: 'remote-pc-sess' },
      });
    });
  });

  const SESSION = (over: Record<string, unknown> = {}) => ({
    session: {
      session_id: 'remote-ps5-sess',
      host_id: 'ps5-1',
      kind: 'chiaki' as const,
      host_name: 'PS5-672',
      app_id: null,
      app_title: 'PS5 Remote Play',
      host_profile_id: 1,
      width: 1920,
      height: 1080,
      fps: 60,
      bitrate_kbps: 15000,
      native_bridge: true,
      can_request_control: false,
      can_join_coop: false,
      created_at: '2026-12-20T12:00:00Z',
      ...over,
    },
  });

  it('in the player it opens on the player game page, like any game', async () => {
    vi.spyOn(remoteApi, 'fetchRemoteHosts').mockResolvedValue({ hosts: [PS5_HOST] });
    vi.spyOn(remoteApi, 'fetchRemoteBridgeStatus').mockResolvedValue(READY_BRIDGE);
    vi.spyOn(remoteApi, 'startRemoteSession').mockResolvedValue(SESSION());
    renderShelf('player');
    fireEvent.click(await screen.findByRole('button', { name: 'Play PS5-672' }));
    await waitFor(() =>
      expect(mockNavigate).toHaveBeenCalledWith({
        to: '/player/games/play/$gameId',
        params: { gameId: 'remote' },
        search: { session: 'remote-ps5-sess' },
      }),
    );
  });

  it('asks for the PS5 passcode once when the console wants it, then plays', async () => {
    vi.spyOn(remoteApi, 'fetchRemoteHosts').mockResolvedValue({ hosts: [PS5_HOST] });
    vi.spyOn(remoteApi, 'fetchRemoteBridgeStatus').mockResolvedValue(READY_BRIDGE);
    const startSpy = vi
      .spyOn(remoteApi, 'startRemoteSession')
      .mockResolvedValueOnce(
        SESSION({ native_bridge: false, quit_reason_code: 'login_pin_required' }),
      )
      .mockResolvedValueOnce(
        SESSION({ native_bridge: false, quit_reason_code: 'login_pin_incorrect' }),
      )
      .mockResolvedValueOnce(SESSION());
    renderShelf();
    fireEvent.click(await screen.findByRole('button', { name: 'Play PS5-672' }));
    const box = await screen.findByLabelText('PS5 passcode');
    expect(mockNavigate).not.toHaveBeenCalled();
    fireEvent.change(box, { target: { value: '12a34' } });
    expect((box as HTMLInputElement).value).toBe('1234');
    fireEvent.submit(box.closest('form')!);
    const again = await screen.findByLabelText('That passcode was wrong. Try again');
    fireEvent.change(again, { target: { value: '4321' } });
    fireEvent.submit(again.closest('form')!);
    await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
    expect(startSpy.mock.calls.map((c) => c[1]?.login_pin)).toEqual([undefined, '1234', '4321']);
  });

  it('every button in the player can be reached with a remote or a gamepad', async () => {
    vi.spyOn(remoteApi, 'fetchRemoteHosts').mockResolvedValue({ hosts: [PS5_HOST, PC_HOST] });
    vi.spyOn(remoteApi, 'fetchRemoteBridgeStatus').mockResolvedValue(READY_BRIDGE);
    const { container } = renderShelf('player');
    await screen.findByText('PS5-672');
    const buttons = [...container.querySelectorAll('button')];
    expect(buttons.length).toBeGreaterThan(3);
    expect(buttons.filter((b) => !b.hasAttribute('data-nav'))).toEqual([]);
  });

  it('shows Wake instead of Play when the bridge does not yet report chiaki capability', async () => {
    vi.spyOn(remoteApi, 'fetchRemoteHosts').mockResolvedValue({ hosts: [PS5_HOST] });
    vi.spyOn(remoteApi, 'fetchRemoteBridgeStatus').mockResolvedValue({
      ...READY_BRIDGE,
      caps: { webrtc: true, moonlight: true, chiaki: false, hevc: true },
    });
    const wakeSpy = vi.spyOn(remoteApi, 'wakeRemoteHost').mockResolvedValue({
      ok: true,
      method: 'ps5_udp_9302',
    });

    renderShelf();

    const wakeBtn = await screen.findByRole('button', { name: 'Wake' });
    fireEvent.click(wakeBtn);

    await waitFor(() => {
      expect(wakeSpy).toHaveBeenCalledWith('ps5-1');
    });
  });

  it('surfaces console rejection errors (e.g. 0x80108b10 in use) in an alert banner', async () => {
    vi.spyOn(remoteApi, 'fetchRemoteHosts').mockResolvedValue({ hosts: [PS5_HOST] });
    vi.spyOn(remoteApi, 'fetchRemoteBridgeStatus').mockResolvedValue(READY_BRIDGE);
    vi.spyOn(remoteApi, 'startRemoteSession').mockRejectedValue(
      new Error('Remote Play on Console is already in use [0x80108b10]'),
    );

    renderShelf();

    const playBtn = await screen.findByRole('button', { name: 'Play PS5-672' });
    fireEvent.click(playBtn);

    expect(await screen.findByRole('alert')).toHaveTextContent('0x80108b10');
  });
});
