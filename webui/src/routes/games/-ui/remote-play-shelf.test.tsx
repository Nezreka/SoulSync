import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import * as remoteApi from '@/features/settings/tabs/remote-bridge.api';
import { createTestQueryClient } from '@/test/query-client';

import { RemotePlayShelf, startingLine } from './remote-play-shelf';

const mockNavigate = vi.fn();
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => mockNavigate,
}));

const PS5: remoteApi.PlayHost = {
  id: 'ps5-1',
  kind: 'chiaki',
  name: 'PS5-672',
  model: 'PS5',
  can_play: true,
};
const PC: remoteApi.PlayHost = {
  id: 'pc-1',
  kind: 'moonlight',
  name: 'Gaming PC',
  model: 'PC',
  can_play: true,
};
const on = { state: 'awake', running: '' } as const;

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

/** what the server answers this person with */
function serve(
  hosts: remoteApi.PlayHost[],
  { manage = true, states = {} as Record<string, remoteApi.HostState> } = {},
) {
  vi.spyOn(remoteApi, 'fetchPlayHosts').mockResolvedValue({
    hosts,
    can_manage: manage,
    hevc: true,
  });
  vi.spyOn(remoteApi, 'fetchHostStates').mockResolvedValue({ states });
  vi.spyOn(remoteApi, 'fetchHostStarting').mockResolvedValue({ stage: '', for_s: 0 });
  vi.spyOn(remoteApi, 'fetchRemoteHostApps').mockResolvedValue({
    apps: [
      { id: '101', title: 'Steam Big Picture' },
      { id: '102', title: 'Desktop' },
    ],
  });
}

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
  });

  it('is nothing at all for someone nothing is shared with', async () => {
    serve([], { manage: false });
    const { container } = renderShelf();
    await waitFor(() => expect(remoteApi.fetchPlayHosts).toHaveBeenCalled());
    expect(container.firstChild).toBeNull();
    expect(remoteApi.fetchHostStates).not.toHaveBeenCalled();
  });

  it('says what each is doing', async () => {
    serve([PS5, { ...PS5, id: 'ps4', name: 'Kids PS4', model: 'PS4', account: 'Kid' }, PC], {
      states: {
        'ps5-1': { state: 'standby', running: '' },
        ps4: { state: 'awake', running: 'Astro' },
      },
    });
    renderShelf();
    expect(await screen.findByText('Rest mode · wakes when you play')).toBeInTheDocument();
    expect(screen.getByText('On · Astro')).toBeInTheDocument();
    expect(screen.getByText('as Kid')).toBeInTheDocument();
    // a PC that isn't known to be on isn't asked for its games
    expect(remoteApi.fetchRemoteHostApps).not.toHaveBeenCalled();
  });

  it('shows a PC’s own games and plays the one picked', async () => {
    serve([PC], { states: { 'pc-1': on } });
    const startSpy = vi.spyOn(remoteApi, 'startRemoteSession').mockResolvedValue(SESSION());
    renderShelf('player');
    fireEvent.click(await screen.findByRole('button', { name: 'Games · 2' }));
    const games = screen.getByRole('group', { name: 'Games on Gaming PC' });
    fireEvent.click(within(games).getByRole('button', { name: 'Desktop' }));
    await waitFor(() =>
      expect(startSpy).toHaveBeenCalledWith('pc-1', {
        fps: expect.any(Number), // what this screen shows
        app_id: '102',
        app_title: 'Desktop',
        wake: true,
        prefer_hevc: expect.any(Boolean),
      }),
    );
  });

  it('someone else on it: an admin takes over or stops it, nobody else does', async () => {
    const busy = {
      ...PS5,
      playing: {
        by: 'Kid',
        me: false,
        title: '',
        since: new Date().toISOString(),
        session_id: 's9',
      },
    };
    serve([busy]);
    const startSpy = vi.spyOn(remoteApi, 'startRemoteSession').mockResolvedValue(SESSION());
    const endSpy = vi.spyOn(remoteApi, 'endRemoteSession').mockResolvedValue({});
    const { unmount } = renderShelf();
    expect(await screen.findByText('Kid is playing · just started')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(endSpy).toHaveBeenCalledWith('s9');
    fireEvent.click(screen.getByRole('button', { name: 'Take over PS5-672' }));
    await waitFor(() =>
      expect(startSpy).toHaveBeenCalledWith('ps5-1', expect.objectContaining({ take_over: true })),
    );
    unmount();

    serve([{ ...busy, playing: { ...busy.playing, session_id: undefined } }], { manage: false });
    renderShelf();
    expect(await screen.findByRole('button', { name: 'In use' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Who can play/ })).toBeNull();
  });

  it('in the player it opens on the player game page, like any game', async () => {
    serve([PS5]);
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
    serve([PS5]);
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

  it('says what a start is waiting for', async () => {
    serve([PS5]);
    const now = vi
      .spyOn(remoteApi, 'fetchHostStarting')
      .mockResolvedValue({ stage: 'letting_go', for_s: 1 });
    vi.spyOn(remoteApi, 'startRemoteSession').mockReturnValue(new Promise(() => {}));
    renderShelf();
    const play = await screen.findByRole('button', { name: 'Play PS5-672' });
    expect(now).not.toHaveBeenCalled(); // nothing's starting
    fireEvent.click(play);
    expect(await screen.findByText(/still closing the last stream/)).toBeInTheDocument();
    expect(now).toHaveBeenCalledWith('ps5-1');

    expect(startingLine(PS5)).toBe('Connecting…');
    expect(startingLine(PS5, { stage: 'waking', for_s: 1 })).toContain('30 seconds');
    expect(startingLine(PC, { stage: 'waking', for_s: 1 })).toContain('a minute');
    // a PC's encoder test is only mentioned when it takes one
    expect(startingLine(PC, { stage: 'loading', for_s: 6 })).toContain('busy');
    expect(startingLine(PC, { stage: 'opening', for_s: 1.1 })).toBe('Connecting…');
    expect(startingLine(PC, { stage: 'opening', for_s: 4 })).toContain('graphics card');
  });

  it('every button in the player can be reached with a remote or a gamepad', async () => {
    serve([PS5, PC], { states: { 'pc-1': on } });
    const { container } = renderShelf('player');
    await screen.findByText('PS5-672');
    const buttons = [...container.querySelectorAll('button')];
    await screen.findByRole('button', { name: 'Games · 2' });
    expect(buttons.length).toBeGreaterThan(3);
    expect(buttons.filter((b) => !b.hasAttribute('data-nav'))).toEqual([]);
  });

  it('offers no play the bridge can’t do, and says what to do about it', async () => {
    serve([{ ...PS5, can_play: false }]);
    renderShelf();
    expect(await screen.findByText('Needs a bridge update in Settings')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Play PS5-672' })).toBeDisabled();
  });

  it('surfaces console rejection errors (e.g. 0x80108b10 in use) in an alert banner', async () => {
    serve([PS5]);
    vi.spyOn(remoteApi, 'startRemoteSession').mockRejectedValue(
      new Error('Remote Play on Console is already in use [0x80108b10]'),
    );

    renderShelf();

    const playBtn = await screen.findByRole('button', { name: 'Play PS5-672' });
    fireEvent.click(playBtn);

    expect(await screen.findByRole('alert')).toHaveTextContent('0x80108b10');
  });
});
