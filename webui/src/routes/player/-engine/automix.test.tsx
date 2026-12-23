import { render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { EngineDeps, Playable, TrackPick } from './engine';
import type { MediaKind, PlayItem } from './types';

import { SeekBar } from '../-ui/playback/seek-bar';
import {
  bestBpmRatio,
  computeTransitionPlan,
  formatMixLabel,
  getAutoMixMode,
  isContinuousAlbumSegue,
  scheduleWebAudioBridge,
  type TrackAnalysis,
} from './automix';
import { setCrossfadeSeconds } from './crossfade';
import { PlayerEngine } from './engine';

const makeTrack = (id: string, extra: Partial<PlayItem> = {}): PlayItem => ({
  type: 'track',
  id,
  title: `Track ${id}`,
  duration: 210,
  ...extra,
});

const makeAnalysis = (id: number, overrides: Partial<TrackAnalysis> = {}): TrackAnalysis => ({
  track_id: id,
  duration_s: 210,
  bpm: 120,
  musical_key: 'A minor',
  camelot: '8A',
  peak_db: -1,
  leading_silence_s: 0.8,
  trailing_silence_s: 2.5,
  mix_in_s: 2.0,
  mix_out_s: 200.0,
  waveform: [0.2, 0.5, 0.8, 0.6, 0.9, 0.4, 0.3, 0.7],
  ...overrides,
});

describe('Wave 2 AutoMix rules', () => {
  it('caps DJ beat-matching at ±6% and supports half/double time', () => {
    const close = bestBpmRatio(124, 120);
    expect(close.matched).toBe(true);
    expect(close.ratio).toBeGreaterThanOrEqual(0.94);
    expect(close.ratio).toBeLessThanOrEqual(1.06);

    const halfTime = bestBpmRatio(140, 72);
    expect(halfTime.matched).toBe(true);
    expect(halfTime.ratio).toBeCloseTo(70 / 72, 3);

    const tooFar = bestBpmRatio(120, 95);
    expect(tooFar.matched).toBe(false);
    expect(tooFar.ratio).toBe(1);
  });

  it('defaults AutoMix to off and plays gapless when crossfade is 0 and no mode is saved', () => {
    localStorage.removeItem('ss-player:automix_mode');
    setCrossfadeSeconds(0);
    expect(getAutoMixMode()).toBe('off');

    const t1 = makeTrack('1', { parentId: 'alb-1', trackNumber: 1 });
    const t2 = makeTrack('2', { parentId: 'alb-2', trackNumber: 1 });
    const plan = computeTransitionPlan(t1, t2, makeAnalysis(1), makeAnalysis(2));
    expect(plan?.mode).toBe('off');
    expect(plan?.kind).toBe('gapless');
    expect(plan?.fadeSec).toBe(0);

    // Restoring crossfade > 0 allows default smart_fades again
    setCrossfadeSeconds(4);
    expect(getAutoMixMode()).toBe('smart_fades');
  });

  it('keeps consecutive album tracks gapless in both Smart Fades and DJ modes', () => {
    const a1 = makeTrack('1', { parentId: 'alb-1', discNumber: 1, trackNumber: 1 });
    const a2 = makeTrack('2', { parentId: 'alb-1', discNumber: 1, trackNumber: 2 });
    const other = makeTrack('3', { parentId: 'alb-2', discNumber: 1, trackNumber: 1 });

    expect(isContinuousAlbumSegue(a1, a2)).toBe(true);
    expect(isContinuousAlbumSegue(a1, other)).toBe(false);

    for (const mode of ['smart_fades', 'dj'] as const) {
      const plan = computeTransitionPlan(a1, a2, makeAnalysis(1), makeAnalysis(2), mode);
      expect(plan?.kind).toBe('gapless_album');
      expect(plan?.fadeSec).toBe(0);
    }
  });

  it('handles missing analysis on either side cleanly without NaN or crashes', () => {
    const t1 = makeTrack('1', { parentId: 'alb-1', trackNumber: 1, duration: 200 });
    const t2 = makeTrack('2', { parentId: 'alb-2', trackNumber: 1, duration: 180 });

    const nextMissing = computeTransitionPlan(t1, t2, makeAnalysis(1), null, 'dj');
    expect(nextMissing?.kind).toBe('dj_mix');
    expect(nextMissing?.tempoMatched).toBe(false);
    expect(nextMissing?.tempoRatio).toBe(1);

    const currMissing = computeTransitionPlan(t1, t2, null, makeAnalysis(2), 'smart_fades');
    expect(currMissing?.kind).toBe('smart_fade');
    expect(currMissing?.fadeSec).toBeGreaterThanOrEqual(1.5);
    expect(Number.isFinite(currMissing?.mixOutSec ?? NaN)).toBe(true);
  });

  it('computes Smart Fades and DJ 16-beat/8-beat phrase plans', () => {
    const t1 = makeTrack('1', { parentId: 'alb-1', trackNumber: 1 });
    const t2 = makeTrack('2', { parentId: 'alb-2', trackNumber: 1 });
    const a1 = makeAnalysis(1, { bpm: 120, camelot: '8A', mix_out_s: 200 });
    const a2 = makeAnalysis(2, { bpm: 124, camelot: '9A', mix_in_s: 2.5 });

    const sf = computeTransitionPlan(t1, t2, a1, a2, 'smart_fades');
    expect(sf?.kind).toBe('smart_fade');
    expect(sf?.mixInSec).toBe(2.5);
    expect(sf?.fadeSec).toBeGreaterThanOrEqual(4);

    const dj = computeTransitionPlan(t1, t2, a1, a2, 'dj');
    expect(dj?.kind).toBe('dj_mix');
    expect(dj?.tempoMatched).toBe(true);
    expect(dj?.phraseBeats).toBe(16);
    expect(formatMixLabel(dj)).toContain('DJ mix');

    const off = computeTransitionPlan(t1, t2, a1, a2, 'off');
    expect(off?.kind).toBe('gapless');
    expect(off?.fadeSec).toBe(0);
  });

  it('schedules sample-accurate Web Audio bridge with equal-power curve and DJ tempo ramp', () => {
    const startMock = vi.fn();
    const stopMock = vi.fn();
    const curveMock = vi.fn();
    const setValueAtTimeMock = vi.fn();
    const linearRampMock = vi.fn();
    const connectMock = vi.fn((dest: unknown) => dest);
    const disconnectMock = vi.fn();

    const fakeCtx = {
      currentTime: 10,
      destination: {},
      createBufferSource: () => ({
        buffer: null as AudioBuffer | null,
        playbackRate: {
          setValueAtTime: setValueAtTimeMock,
          linearRampToValueAtTime: linearRampMock,
        },
        connect: connectMock,
        disconnect: disconnectMock,
        start: startMock,
        stop: stopMock,
      }),
      createGain: () => ({
        gain: {
          setValueAtTime: setValueAtTimeMock,
          setValueCurveAtTime: curveMock,
        },
        connect: connectMock,
        disconnect: disconnectMock,
      }),
    } as unknown as AudioContext;

    const fakeBuffer = { duration: 180 } as AudioBuffer;
    const bridge = scheduleWebAudioBridge(fakeCtx, fakeBuffer, {
      delaySec: 1.5,
      offsetSec: 2.0,
      fadeSec: 4.0,
      tempoRatio: 1.03,
      targetGain: 0.9,
    });

    expect(startMock).toHaveBeenCalledWith(11.5, 2.0, undefined);
    expect(curveMock).toHaveBeenCalledTimes(1);
    expect(linearRampMock).toHaveBeenCalledWith(1, 15.5);
    bridge.cancel();
    expect(stopMock).toHaveBeenCalled();
  });

  it('renders waveform bars and AutoMix mix-out pin on large SeekBar', () => {
    const { container } = render(
      <SeekBar
        position={60}
        duration={210}
        size="large"
        waveform={[0.2, 0.6, 0.9, 0.5, 0.8, 0.3, 0.7, 0.4]}
        mixOutAt={195}
        mixFadeSec={8}
        mixLabel="DJ mix · 16 beats · 8A → 9A"
        onSeek={() => undefined}
      />,
    );
    expect(container.querySelector('svg')).not.toBeNull();
    const pin = container.querySelector('[data-mix-point="true"]');
    expect(pin).not.toBeNull();
    expect(pin?.getAttribute('title')).toContain('DJ mix');
  });

  /** an engine whose server orders a queue the way ``flowOrder`` says */
  function flowEngine(flowOrder: EngineDeps['flowOrder']) {
    class MiniMedia {
      currentTime = 0;
      duration = 200;
      paused = true;
      ended = false;
      volume = 1;
      muted = false;
      playbackRate = 1;
      preload = '';
      src = '';
      buffered = { length: 0, end: () => 0 };
      private handlers: Record<string, (() => void)[]> = {};
      getAttribute() {
        return null;
      }
      removeAttribute() {}
      load() {}
      addEventListener(name: string, fn: () => void) {
        (this.handlers[name] ??= []).push(fn);
      }
      async play() {
        this.paused = false;
        for (const fn of this.handlers.playing ?? []) fn();
      }
      pause() {
        this.paused = true;
      }
    }

    const store = new Map<string, string>();
    const deps: EngineDeps = {
      createMedia: (_k: MediaKind) => new MiniMedia() as unknown as HTMLMediaElement,
      playable: async (item: PlayItem, _q?: string, _p?: TrackPick): Promise<Playable> => ({
        url: `/s/track/${item.id}`,
        duration: 200,
      }),
      progress: async () => null,
      tracks: async () => ({ audio: [], subtitles: [] }),
      subtitle: async () => '',
      transcodeStart: async () => ({ start: 0, seek: 0 }),
      save: () => undefined,
      flowOrder,
      store: { get: (k) => store.get(k) ?? null, set: (k, v) => void store.set(k, v) },
      now: () => 1_000_000,
      mediaSession: null,
      setInterval: () => 1,
      clearInterval: () => undefined,
    };

    return new PlayerEngine(deps);
  }

  it('reorders upcoming queue via PlayerEngine.flowQueue while pinning the playing track', async () => {
    const flowOrder = vi.fn(async (ids: readonly string[], seedId: string) => {
      expect(seedId).toBe('10');
      expect(ids).toEqual(['10', '20', '30', '40']);
      return ['10', '40', '20', '30'];
    });
    const engine = flowEngine(flowOrder);
    const podcast: PlayItem = {
      type: 'podcast_episode',
      id: 'pod-1',
      title: 'Episode 1',
      duration: 600,
    };
    engine.playItems([makeTrack('10'), makeTrack('20'), podcast, makeTrack('30'), makeTrack('40')]);
    await new Promise((r) => setTimeout(r, 0));

    const ok = await engine.flowQueue();
    expect(ok).toBe(true);
    expect(flowOrder).toHaveBeenCalledTimes(1);
    // Current playing track stays pinned first, tracks are reordered, and non-track podcast is preserved
    expect(engine.getState().queue.items.map((q) => q.id)).toEqual([
      '10',
      '40',
      '20',
      '30',
      'pod-1',
    ]);
    expect(engine.getState().queue.index).toBe(0);
  });

  it('keeps every copy of a song queued twice, the playing one included', async () => {
    // the server names each song once
    const engine = flowEngine(async () => ['10', '30', '20']);
    const again = makeTrack('20');
    engine.playItems([makeTrack('10'), again, makeTrack('30'), again, makeTrack('10')]);
    await new Promise((r) => setTimeout(r, 0));

    expect(await engine.flowQueue()).toBe(true);
    expect(engine.getState().queue.items.map((q) => q.id)).toEqual(['10', '30', '20', '20', '10']);
  });

  describe('while the order is on its way', () => {
    async function waiting() {
      let land!: (ids: string[]) => void;
      const engine = flowEngine(() => new Promise((r) => (land = r)));
      engine.playItems(['10', '20', '30', '40'].map((id) => makeTrack(id)));
      await new Promise((r) => setTimeout(r, 0));
      const done = engine.flowQueue();
      const ids = () => engine.getState().queue.items.map((q) => q.id);
      return { engine, ids, answer: () => (land(['10', '40', '30', '20']), done) };
    }

    it('songs added stay, and a play next stays next', async () => {
      const { engine, ids, answer } = await waiting();
      engine.append([makeTrack('90')]);
      engine.playNext([makeTrack('91')]);
      expect(await answer()).toBe(true);
      expect(ids()).toEqual(['10', '91', '40', '30', '20', '90']);
    });

    it('a song taken out stays out, and the one playing by then stays where it is', async () => {
      const { engine, ids, answer } = await waiting();
      engine.remove(3);
      engine.jump(1);
      expect(await answer()).toBe(true);
      expect(ids()).toEqual(['10', '20', '30']);
      expect(engine.getState().queue.index).toBe(1);
    });

    it('another queue keeps its own order', async () => {
      const { engine, ids, answer } = await waiting();
      engine.playItems(['50', '20', '30', '40'].map((id) => makeTrack(id)));
      expect(await answer()).toBe(false);
      expect(ids()).toEqual(['50', '20', '30', '40']);
    });
  });
});
