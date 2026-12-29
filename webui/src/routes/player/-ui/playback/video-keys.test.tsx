/**
 * the full screen video's shortcuts, and "b" to mark a moment: plain keys only.
 * ctrl+f looks for a word on the page, it isn't full screen. and the page under
 * it hears when you leave.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const engine = vi.hoisted(() => ({
  toggle: vi.fn(),
  skip: vi.fn(),
  setVolume: vi.fn(),
  setMuted: vi.fn(),
  saveNow: vi.fn(),
  next: vi.fn(),
  activity: () => undefined,
  element: () => document.createElement('video'),
  getState: () => ({ volume: 1, muted: false, chapters: [], position: 0, tracks: null }),
}));
const now = vi.hoisted(() => ({ open: true, stopped: false }));
const item = { type: 'movie', id: '1', title: 'Heat' };
const state = {
  kind: 'video',
  status: 'playing',
  item,
  chapters: [],
  position: 0,
  duration: 200,
  parts: [],
  tracks: null,
  queue: { items: [item], index: 0, repeat: 'off', shuffle: false },
};
vi.mock('./use-player', () => ({
  getEngine: () => engine,
  usePlayer: () => (now.stopped ? { ...state, item: null, kind: null } : state),
  useVideoOpen: () => [now.open, (to: boolean) => (now.open = to)],
}));
const nothing = vi.hoisted(() => () => null);
vi.mock('./use-loading', () => ({ useLoading: nothing }));
vi.mock('../trailer', () => ({ inPlayer: (node: React.ReactNode) => node }));
vi.mock('../report-issue', () => ({ ReportIssueButton: nothing }));
vi.mock('../social/moments', () => ({
  MomentsLayer: nothing,
  ReactButton: nothing,
  SendMomentButton: nothing,
  useMomentsFor: () => ({}),
}));
vi.mock('./controls', () => ({
  AudioMenu: nothing,
  PictureMenu: nothing,
  QualityMenu: nothing,
  SleepMenu: nothing,
  SpeedMenu: nothing,
  SubtitleMenu: nothing,
  VolumeControl: nothing,
}));
vi.mock('./chapters-panel', () => ({ ChaptersPanel: nothing }));
vi.mock('./end-screen', () => ({ EndScreen: nothing }));
vi.mock('./episodes-panel', () => ({ EpisodesPanel: nothing }));
vi.mock('./find-subtitles', () => ({ FindSubtitles: nothing }));
vi.mock('./party-reactions', () => ({
  handleWatchPartyPlayerToggle: () => false,
  PartyReactionsOverlay: nothing,
  setActiveWatchPartyId: () => undefined,
}));
vi.mock('./quality-badges', () => ({ QualityBadgeRow: nothing }));
vi.mock('./resume', () => ({ ResumeChip: nothing, StartOverButton: nothing }));
vi.mock('./seek-bar', () => ({ SeekBar: nothing }));
vi.mock('./skip-button', () => ({ SkipButton: nothing }));
vi.mock('./stats', () => ({ StatsOverlay: nothing }));
vi.mock('./subtitles', () => ({ SubtitleOverlay: nothing }));
vi.mock('./tuner', () => ({ ChannelButtons: nothing }));

const { MarkButton } = await import('./marks');
const { VideoPlayer } = await import('./video-player');

const page = (node: React.ReactNode) =>
  render(<QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider>);

afterEach(() => vi.clearAllMocks());

describe('video shortcuts', () => {
  it.each([{ ctrlKey: true }, { metaKey: true }, { altKey: true }])(
    'leaves %o combinations to the browser',
    (held) => {
      page(<VideoPlayer />);
      for (const key of ['f', 'j', 'k', 'l', 'n', 'c', 'ArrowLeft']) {
        // true: nobody took it
        expect(fireEvent.keyDown(document.body, { key, ...held })).toBe(true);
      }
      expect(engine.toggle).not.toHaveBeenCalled();
      expect(engine.skip).not.toHaveBeenCalled();
      expect(engine.next).not.toHaveBeenCalled();
      expect(fireEvent.keyDown(document.body, { key: 'k' })).toBe(false);
      expect(engine.toggle).toHaveBeenCalledTimes(1);
    },
  );
});

describe('the page under the video', () => {
  const SHOW = ['player', 'show', 1];
  const settle = () => act(async () => void (await new Promise((r) => setTimeout(r, 0))));

  it('asks again when it gets small, and when it stops from there', async () => {
    const client = new QueryClient();
    const old = () => client.getQueryState(SHOW)?.isInvalidated;
    client.setQueryData(SHOW, 'as it was');
    const ui = () => (
      <QueryClientProvider client={client}>
        <VideoPlayer />
      </QueryClientProvider>
    );
    const { rerender } = render(ui());
    await settle();
    expect(old()).toBe(false);

    fireEvent.keyDown(document.body, { key: 'Escape' });
    // where you are goes to the server first
    expect(engine.saveNow).toHaveBeenCalled();
    expect(now.open).toBe(false);
    rerender(ui());
    await settle();
    expect(old()).toBe(true);

    client.setQueryData(SHOW, 'read again');
    now.stopped = true;
    rerender(ui());
    await settle();
    expect(old()).toBe(true);
    Object.assign(now, { open: true, stopped: false });
  });
});

describe('marking a moment', () => {
  it('b opens it, ctrl+b and cmd+b do not', () => {
    const { container } = page(<MarkButton item={{ ...item, type: 'movie' }} />);
    const open = () => container.querySelector('textarea, input') !== null;
    fireEvent.keyDown(document.body, { key: 'b', ctrlKey: true });
    fireEvent.keyDown(document.body, { key: 'b', metaKey: true });
    expect(open()).toBe(false);
    fireEvent.keyDown(document.body, { key: 'b' });
    expect(open()).toBe(true);
  });
});
