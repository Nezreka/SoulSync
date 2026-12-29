/**
 * the music has its controls on whichever side you are: the manager's in the
 * player's bar, the player's in a mini player in the manager.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  path: '/dashboard',
  last: 'player' as string | null,
  opened: vi.fn(),
  state: {} as Record<string, unknown>,
  engine: { toggle: vi.fn(), next: vi.fn(), previous: vi.fn(), skip: vi.fn(), stop: vi.fn() },
}));
await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/en/common.json')).default;
  Object.assign(window, { __I18N__: { language: 'en', languages: ['en'], resources: words } });
});
vi.mock('@tanstack/react-router', () => ({
  useRouter: () => ({ history: { go: vi.fn() } }),
  useRouterState: ({ select }: { select: (s: unknown) => unknown }) =>
    select({ location: { pathname: h.path, href: h.path } }),
}));
vi.mock('@/features/playback/one-at-a-time', () => ({ useLastSide: () => h.last }));
vi.mock('./presence', () => ({ usePlayerSync: () => undefined }));
vi.mock('./use-player', () => ({
  getEngine: () => h.engine,
  usePlayer: () => h.state,
  useVideoOpen: () => [false, h.opened],
}));

import { useLibraryMusic } from '@/features/playback/library-music';

import { LibraryBar } from './library-bar';
import { PlayerMiniHost } from './player-mini-host';

const song = { type: 'track', id: '7', title: 'Golden Hour', subtitle: 'Moloko' };
const plays = (item: object, more = {}) => ({
  item,
  kind: 'audio',
  status: 'playing',
  position: 30,
  duration: 120,
  queue: { items: [item], index: 0 },
  ...more,
});
const navigate = vi.fn(async () => true);

beforeEach(() => {
  Object.assign(h, { path: '/dashboard', last: 'player', state: plays(song) });
  window.SoulSyncWebRouter = { navigateToHref: navigate } as never;
});
afterEach(() => vi.clearAllMocks());

describe('the player’s music in the manager', () => {
  const button = (name: string) => screen.getByRole('button', { name });

  it('has its controls, and the way back to now playing', async () => {
    render(<PlayerMiniHost />);
    await screen.findByRole('region');
    expect(document.body.dataset.playerMusic).toBe('');
    fireEvent.click(button('Pause'));
    fireEvent.click(button('Previous'));
    fireEvent.click(button('Next'));
    fireEvent.click(button('Close player'));
    for (const fn of ['toggle', 'previous', 'next', 'stop'] as const)
      expect(h.engine[fn]).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByText('Golden Hour'));
    expect(h.opened).toHaveBeenCalledWith(true);
    expect(navigate).toHaveBeenCalledWith('/player');
  });

  it('skips in a book instead of leaving it', async () => {
    h.state = plays({ type: 'audiobook', id: 'B1', title: 'Dune' });
    render(<PlayerMiniHost />);
    await screen.findByRole('region');
    fireEvent.click(button('Rewind 15 seconds'));
    fireEvent.click(button('Forward 30 seconds'));
    expect(h.engine.skip.mock.calls).toEqual([[-15], [30]]);
  });

  it('is only there for the player’s own music, outside the player', async () => {
    h.last = 'manager';
    const view = render(<PlayerMiniHost />);
    const none = () => expect(screen.queryByRole('region')).toBeNull();
    none();
    h.last = 'player';
    h.path = '/player/music';
    view.rerender(<PlayerMiniHost />);
    none();
    h.path = '/playlists';
    view.rerender(<PlayerMiniHost />);
    expect(await screen.findByRole('region')).toBeInTheDocument();
    h.state = plays({ type: 'movie', id: '1', title: 'Jumanji' }, { kind: 'video' });
    view.rerender(<PlayerMiniHost />);
    none();
    expect(document.body.dataset.playerMusic).toBeUndefined();
  });
});

describe('the manager’s music in the player', () => {
  function Bar() {
    const music = useLibraryMusic();
    return music ? <LibraryBar music={music} /> : <p>nothing</p>;
  }
  const track = (t: object | null) =>
    act(() => {
      (window as { __ssCurrentTrack?: unknown }).__ssCurrentTrack = t;
      window.dispatchEvent(new CustomEvent('ss:now-playing', { detail: t }));
    });

  it('shows the song and drives the manager’s player', () => {
    document.body.innerHTML =
      '<audio id="audio-player"></audio><button id="mini-prev-btn" disabled></button><button id="mini-next-btn"></button><input type="range" id="volume-slider" min="0" max="100" value="70">';
    window.togglePlayback = vi.fn();
    window.playNextInQueue = vi.fn();
    window.openNowPlayingModal = vi.fn();
    window.handleStop = vi.fn(async () => undefined);
    render(<Bar />);
    expect(screen.getByText('nothing')).toBeInTheDocument();
    track({ title: 'Paper Boats', artist: 'Moloko', image_url: null });
    expect(screen.getByText('Paper Boats')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    fireEvent.click(screen.getByRole('button', { name: 'Open now playing' }));
    fireEvent.click(screen.getByRole('button', { name: 'Stop and close' }));
    for (const fn of [
      'togglePlayback',
      'playNextInQueue',
      'openNowPlayingModal',
      'handleStop',
    ] as const)
      expect(window[fn]).toHaveBeenCalledOnce();
    // through the mini player's own slider, which remembers it
    const heard = vi.fn();
    const slider = document.getElementById('volume-slider') as HTMLInputElement;
    slider.addEventListener('input', () => heard(slider.value));
    fireEvent.change(screen.getByRole('slider', { name: 'Volume' }), { target: { value: '40' } });
    expect(heard).toHaveBeenCalledWith('40');
    track(null);
    expect(screen.getByText('nothing')).toBeInTheDocument();
  });
});
