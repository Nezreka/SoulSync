import { useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import type {
  PreviewResult,
  RenderFx,
  SampleAnalysis,
  SamplePeaks,
  StashEntry,
  StemName,
  StudioTrack,
} from '../-sample-studio.types';

import {
  previewAudioUrl,
  requestPreview,
  stemAudioUrl,
  studioPeaksQueryOptions,
  studioStreamUrl,
  trimSilence,
} from '../-sample-studio.api';
import {
  barBeatAt,
  barStartTime,
  beatInterval,
  clamp,
  formatKeyBpm,
  formatTime,
  fxFromStashEntry,
  gridDensity,
  PEAK_TIERS,
  peakTierFor,
  peaksForPixels,
  showOnsetTicks,
} from '../-sample-studio.helpers';
import { DEFAULT_FX } from '../-sample-studio.types';
import { ChopTray } from './chop-tray';
import { FxPanel } from './fx-panel';
import {
  ChevronIcon,
  LoopIcon,
  MetronomeIcon,
  PauseIcon,
  PlayIcon,
  SaveIcon,
  ScissorsIcon,
  SlidersIcon,
  ZoomInIcon,
  ZoomOutIcon,
} from './icons';
import { PitchTempoPanel } from './pitch-tempo-panel';
import styles from './sample-studio-page.module.css';
import { SaveDialog } from './save-dialog';

interface WaveformEditorProps {
  track: StudioTrack;
  analysis: SampleAnalysis | undefined;
  analysisPending: boolean;
  analysisError: string | null;
  onRetryAnalysis: () => void;
  peaks: SamplePeaks | undefined;
  /** Which stem to edit/chop from — null means the full mix. */
  stemSource: StemName | null;
  onSavedStashEntry: (entry: StashEntry) => void;
  /** A stash entry to re-open: restores its full recipe into the editor. */
  restore: { entry: StashEntry; nonce: number } | null;
}

const WAVE_HEIGHT = 220;
const MINIMAP_HEIGHT = 44;
const AMBER = '#f5b942';

/** Local playback bounds: the <audio> element may be the full track, a processed
 *  preview, or a one-shot slice audition. `offset` maps preview-local seconds
 *  back onto track time for the waveform playhead. */
interface PlaybackBounds {
  start: number;
  end: number;
  offset: number;
  seekMax: number;
}

export function WaveformEditor({
  track,
  analysis,
  analysisPending,
  analysisError,
  onRetryAnalysis,
  peaks,
  stemSource,
  onSavedStashEntry,
  restore,
}: WaveformEditorProps) {
  const { t } = useTranslation();
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const minimapRef = useRef<HTMLCanvasElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const rafRef = useRef(0);
  const metroCtxRef = useRef<AudioContext | null>(null);
  const lastBeatRef = useRef(-1);
  const dragHandleRef = useRef<'in' | 'out' | null>(null);
  const previewTimerRef = useRef<number | null>(null);
  /** Set while a stash-restore is applying: the in/out retire effect below
   *  must not undo the restore's own mode/region switch. */
  const restoringRef = useRef(false);

  /** The unprocessed source: the selected stem, or the full mix. */
  const originalAudioUrl = useCallback(() => {
    return stemSource ? stemAudioUrl(track.id, stemSource) : studioStreamUrl(track.file_path ?? '');
  }, [track.id, track.file_path, stemSource]);

  const duration = peaks?.duration_s ?? analysis?.duration_s ?? track.duration ?? 0;
  const bpm = analysis?.bpm ?? track.bpm ?? null;

  const [view, setView] = useState({ start: 0, end: 0 });
  const [inPoint, setInPoint] = useState(0);
  const [outPoint, setOutPoint] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [loopOn, setLoopOn] = useState(true);
  const [metroOn, setMetroOn] = useState(false);
  const [playhead, setPlayhead] = useState(0);

  // Phase 3: pitch/tempo audition + slice audition + save flow.
  const [pitchSt, setPitchSt] = useState(0);
  const [targetBpm, setTargetBpm] = useState<number | null>(null);
  // Delay is beat-synced: it needs the target BPM or the analyzed one.
  const bpmKnown = targetBpm != null || bpm != null;
  const [mode, setMode] = useState<'original' | 'preview'>('original');
  const [preview, setPreview] = useState<PreviewResult | null>(null);
  const [previewRendering, setPreviewRendering] = useState(false);
  const [previewErr, setPreviewErr] = useState<string | null>(null);
  // Render-funnel FX (normalize/reverse/fade/space/delay) — flows identically
  // to preview and save.
  const [fx, setFx] = useState<RenderFx>(DEFAULT_FX);
  const [slicePreview, setSlicePreview] = useState<{
    id: string;
    duration: number;
    start: number;
  } | null>(null);
  const [saveOpen, setSaveOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [trimming, setTrimming] = useState(false);
  // Progressive disclosure: the common path (play, loop, save) stays up
  // front; edit tools and pitch/tempo tuck behind toggles.
  const [toolsOpen, setToolsOpen] = useState(false);
  const [fxOpen, setFxOpen] = useState(false);
  const [fxPanelOpen, setFxPanelOpen] = useState(false);

  // Refs mirror state for the rAF draw loop (avoids stale closures).
  const viewRef = useRef(view);
  const inRef = useRef(inPoint);
  const outRef = useRef(outPoint);
  const loopRef = useRef(loopOn);
  const metroRef = useRef(metroOn);
  const playingRef = useRef(playing);
  const modeRef = useRef(mode);
  const previewRef = useRef(preview);
  const sliceRef = useRef(slicePreview);
  const pitchRef = useRef(pitchSt);
  const targetBpmRef = useRef(targetBpm);
  const stemRef = useRef(stemSource);
  const fxRef = useRef(fx);
  viewRef.current = view;
  inRef.current = inPoint;
  outRef.current = outPoint;
  loopRef.current = loopOn;
  metroRef.current = metroOn;
  playingRef.current = playing;
  modeRef.current = mode;
  previewRef.current = preview;
  sliceRef.current = slicePreview;
  pitchRef.current = pitchSt;
  targetBpmRef.current = targetBpm;
  stemRef.current = stemSource;
  fxRef.current = fx;

  /** Current local bounds for the <audio> element, given mode/slice state. */
  const playbackBounds = useCallback((): PlaybackBounds => {
    const slice = sliceRef.current;
    if (slice)
      return { start: 0, end: slice.duration, offset: slice.start, seekMax: slice.duration };
    const pv = previewRef.current;
    if (modeRef.current === 'preview' && pv) {
      return { start: 0, end: pv.duration_s, offset: inRef.current, seekMax: pv.duration_s };
    }
    return { start: inRef.current, end: outRef.current, offset: 0, seekMax: duration };
  }, [duration]);

  // Reset when the track changes.
  useEffect(() => {
    const d = peaks?.duration_s ?? analysis?.duration_s ?? track.duration ?? 0;
    setView({ start: 0, end: d });
    setInPoint(0);
    setOutPoint(d);
    setPlayhead(0);
    setPlaying(false);
    setPitchSt(0);
    setTargetBpm(null);
    setMode('original');
    setPreview(null);
    setPreviewErr(null);
    setPreviewRendering(false);
    setSlicePreview(null);
    setSaveOpen(false);
    setFx(DEFAULT_FX);
    setTrimming(false);
    if (previewTimerRef.current) window.clearTimeout(previewTimerRef.current);
    lastBeatRef.current = -1;
    const audio = audioRef.current;
    if (audio && track.file_path) {
      audio.src = originalAudioUrl();
      audio.load();
    }
  }, [
    track.id,
    track.file_path,
    stemSource,
    peaks?.duration_s,
    analysis?.duration_s,
    track.duration,
  ]);

  /** Re-open a stash entry: restore its full recipe (region, pitch, tempo,
   *  FX) into the editor. Runs after the track-change reset above. */
  const restoreNonce = restore?.nonce ?? 0;
  useEffect(() => {
    if (restoreNonce === 0 || !restore) return;
    const entry = restore.entry;
    const nextFx = fxFromStashEntry(entry);
    restoringRef.current = true;
    // Refs first so the debounced preview renders the restored recipe.
    inRef.current = entry.start_s;
    outRef.current = entry.end_s;
    pitchRef.current = entry.pitch_st;
    targetBpmRef.current = entry.target_bpm;
    fxRef.current = nextFx;
    setInPoint(entry.start_s);
    setOutPoint(Math.max(entry.end_s, entry.start_s + 0.05));
    setPitchSt(entry.pitch_st);
    setTargetBpm(entry.target_bpm);
    setFx(nextFx);
    setPreview(null);
    setSlicePreview(null);
    sliceRef.current = null;
    setMode('preview');
    setPreviewErr(null);
    if (previewTimerRef.current) window.clearTimeout(previewTimerRef.current);
    previewTimerRef.current = window.setTimeout(() => void renderPreviewNow(), 600);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [restoreNonce]);

  // Delay is beat-synced: without a known BPM the backend 409s, so a stale
  // delay recipe can't survive the tempo going unknown. The panel explains
  // why the toggle is disabled.
  useEffect(() => {
    if (!bpmKnown && fxRef.current.delay != null) {
      const next = { ...fxRef.current, delay: null };
      fxRef.current = next;
      setFx(next);
      setSlicePreview(null);
      sliceRef.current = null;
      setMode('preview');
      if (previewTimerRef.current) window.clearTimeout(previewTimerRef.current);
      previewTimerRef.current = window.setTimeout(() => void renderPreviewNow(), 600);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bpmKnown]);

  /** Point the <audio> element at the right source for the current mode. */
  const applyAudioSrc = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || !track.file_path) return;
    const slice = sliceRef.current;
    const pv = previewRef.current;
    const next =
      slice != null
        ? previewAudioUrl(slice.id)
        : modeRef.current === 'preview' && pv != null
          ? previewAudioUrl(pv.preview_id)
          : originalAudioUrl();
    if (audio.getAttribute('src') !== next) {
      const wasPlaying = playingRef.current;
      audio.pause();
      audio.src = next;
      audio.load();
      if (wasPlaying) void audio.play().catch(() => setPlaying(false));
    }
  }, [originalAudioUrl]);

  useEffect(() => {
    applyAudioSrc();
  }, [track.id, mode, preview, slicePreview, stemSource, applyAudioSrc]);

  /** Render (or re-render) the processed preview of the in/out region. */
  const renderPreviewNow = useCallback(async () => {
    const start = inRef.current;
    const end = outRef.current;
    if (!(end > start) || !track.file_path) return;
    setPreviewRendering(true);
    setPreviewErr(null);
    try {
      const pv = await requestPreview(track.id, {
        start,
        end,
        pitchSt: pitchRef.current,
        targetBpm: targetBpmRef.current,
        stem: stemRef.current,
        fx: fxRef.current,
      });
      setPreview(pv);
    } catch (e) {
      setPreviewErr(
        e instanceof Error
          ? e.message
          : t('sampleStudio.editor.previewFailed', { defaultValue: 'Preview failed' }),
      );
      // Fall back to the original so transport never goes silent.
      setMode('original');
    } finally {
      setPreviewRendering(false);
    }
  }, [track.id, track.file_path, t]);

  // A preview is a render of the old region — moving in/out retires it.
  // Skipped once when a stash restore moves the handles itself.
  useEffect(() => {
    if (restoringRef.current) {
      restoringRef.current = false;
      return;
    }
    setPreview(null);
    setPreviewErr(null);
    setSlicePreview(null);
    sliceRef.current = null;
    if (modeRef.current === 'preview') setMode('original');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inPoint, outPoint]);

  /** FX change: hop to processed mode and debounce the re-render. */
  const onFxChange = (next: RenderFx) => {
    setFx(next);
    fxRef.current = next;
    setSlicePreview(null);
    sliceRef.current = null;
    setMode('preview');
    setPreviewErr(null);
    if (previewTimerRef.current) window.clearTimeout(previewTimerRef.current);
    previewTimerRef.current = window.setTimeout(() => void renderPreviewNow(), 600);
  };

  /** Pitch/tempo change: hop to processed mode and debounce the re-render. */
  const onFxParamsChange = (nextPitch: number, nextBpm: number | null) => {
    setPitchSt(nextPitch);
    setTargetBpm(nextBpm);
    pitchRef.current = nextPitch;
    targetBpmRef.current = nextBpm;
    setSlicePreview(null);
    sliceRef.current = null;
    setMode('preview');
    setPreviewErr(null);
    if (previewTimerRef.current) window.clearTimeout(previewTimerRef.current);
    previewTimerRef.current = window.setTimeout(() => void renderPreviewNow(), 600);
  };

  const switchMode = (next: 'original' | 'preview') => {
    setSlicePreview(null);
    sliceRef.current = null;
    if (previewTimerRef.current) window.clearTimeout(previewTimerRef.current);
    setMode(next);
    if (next === 'preview' && !previewRef.current) void renderPreviewNow();
  };

  /** One-shot audition of a chop-tray slice, with the current pitch/tempo/FX. */
  const auditionSlice = (start: number, end: number) => {
    if (!(end > start) || !track.file_path) return;
    audioRef.current?.pause();
    setPlaying(false);
    void (async () => {
      try {
        const pv = await requestPreview(track.id, {
          start,
          end,
          pitchSt: pitchRef.current,
          targetBpm: targetBpmRef.current,
          stem: stemSource,
          fx: fxRef.current,
        });
        setSlicePreview({ id: pv.preview_id, duration: pv.duration_s, start });
        // The src-sync effect swaps the <audio> source on re-render; start it after.
        window.setTimeout(() => {
          const a = audioRef.current;
          if (a && sliceRef.current?.id === pv.preview_id) {
            a.currentTime = 0;
            void a.play().then(
              () => setPlaying(true),
              () => setPlaying(false),
            );
          }
        }, 60);
      } catch (e) {
        setPreviewErr(
          e instanceof Error
            ? e.message
            : t('sampleStudio.editor.sliceAuditionFailed', {
                defaultValue: 'Slice audition failed',
              }),
        );
      }
    })();
  };

  const mergeSlices = (start: number, end: number) => {
    setInPoint(start);
    setOutPoint(end);
    // The in/out effect retires the preview and slice.
  };

  /** Tighten the in/out region to its sounding audio (server-side trim). */
  const trimSelection = () => {
    const start = inRef.current;
    const end = outRef.current;
    if (!(end > start) || !track.file_path || trimming) return;
    setTrimming(true);
    setPreviewErr(null);
    void (async () => {
      try {
        const bounds = await trimSilence(track.id, start, end, stemRef.current);
        setInPoint(bounds.start_s);
        setOutPoint(Math.max(bounds.end_s, bounds.start_s + 0.05));
        // The in/out effect retires the preview and slice.
      } catch (e) {
        setPreviewErr(
          e instanceof Error
            ? e.message
            : t('sampleStudio.editor.trimFailed', { defaultValue: 'Trim failed' }),
        );
      } finally {
        setTrimming(false);
      }
    })();
  };

  /** A suggested chop becomes the loop region (the guided happy path). */
  const useSuggestion = useCallback((start: number, end: number) => {
    setInPoint(start);
    setOutPoint(Math.max(end, start + 0.05));
    if (audioRef.current) {
      audioRef.current.currentTime = start;
      setPlayhead(start);
    }
  }, []);

  const click = useCallback((accent: boolean) => {
    try {
      let ctx = metroCtxRef.current;
      if (!ctx) {
        ctx = new AudioContext();
        metroCtxRef.current = ctx;
      }
      if (ctx.state === 'suspended') void ctx.resume();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.frequency.value = accent ? 1568 : 1046; // G6 / C6
      gain.gain.setValueAtTime(accent ? 0.25 : 0.15, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.06);
      osc.connect(gain).connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.07);
    } catch {
      // Metronome is best-effort; never break transport.
    }
  }, []);

  // the canvas's css width: a resize or a browser zoom redraws both canvases
  // (they kept their old bitmap, cut off, until something else redrew them)
  const [canvasW, setCanvasW] = useState(0);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => setCanvasW(canvas.clientWidth));
    ro.observe(canvas);
    return () => ro.disconnect();
  }, []);
  // finer peaks once the zoomed window has fewer buckets than pixels: a few
  // fixed tiers, each fetched and cached once, never per zoom step
  const tier = peakTierFor(duration, view.end - view.start, canvasW || 1000);
  const fineQuery = useQuery(
    studioPeaksQueryOptions(tier > PEAK_TIERS[0] ? track.id : null, tier, stemSource),
  );
  // while a tier loads, the finest one already here for this track and stem
  // (not the base 1500): zooming out and back in never blurs
  const fineRef = useRef<{ key: string; data: SamplePeaks } | null>(null);
  const fineKey = `${track.id}|${stemSource ?? ''}`;
  if (fineQuery.data && tier > PEAK_TIERS[0]) {
    const was = fineRef.current;
    if (!was || was.key !== fineKey || fineQuery.data.buckets >= was.data.buckets)
      fineRef.current = { key: fineKey, data: fineQuery.data };
  }
  const cachedFine = fineRef.current?.key === fineKey ? fineRef.current.data : undefined;
  const drawPeaks = tier > PEAK_TIERS[0] ? (fineQuery.data ?? cachedFine ?? peaks) : peaks;

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    const pk = drawPeaks;
    if (!canvas || !pk) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth;
    const h = WAVE_HEIGHT;
    // whole pixels: a fractional backing size never matches and reset the
    // canvas on every frame (browser zoom gives fractional ratios)
    const bw = Math.round(w * dpr);
    const bh = Math.round(h * dpr);
    if (canvas.width !== bw || canvas.height !== bh) {
      canvas.width = bw;
      canvas.height = bh;
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const v = viewRef.current;
    const span = Math.max(0.001, v.end - v.start);
    const pxPerSec = w / span;
    const t2x = (t: number) => ((t - v.start) / span) * w;

    // Waveform: one column per pixel of the visible window, so a deep zoom
    // stretches the buckets across the whole width instead of stopping short
    const { min, max } = peaksForPixels(
      pk.min,
      pk.max,
      pk.duration_s,
      v.start,
      v.end,
      w,
      pk.bucket_s,
    );
    ctx.fillStyle = '#a8a49a';
    const mid = h / 2;
    for (let x = 0; x < min.length; x++) {
      const y1 = mid - max[x] * (h * 0.46);
      const y2 = mid - min[x] * (h * 0.46);
      ctx.fillRect(x, y1, 1, Math.max(1, y2 - y1));
    }

    // Beat grid. Density follows zoom (gridDensity) so a whole track reads
    // as a calm bar grid, not stripes; beats appear as you zoom in.
    const interval = beatInterval(bpm);
    if (interval) {
      const grid = gridDensity(interval * pxPerSec);
      const firstBeat = Math.ceil(v.start / interval);
      const lastBeat = Math.floor(v.end / interval);
      const barStep = 4 * grid.barEvery;
      ctx.textBaseline = 'top';
      ctx.font = '10px system-ui';
      for (let b = firstBeat; b <= lastBeat; b++) {
        const isBar = b % barStep === 0;
        if (!isBar && !(grid.beats && b % 4 !== 0)) continue;
        const x = Math.round(t2x(b * interval)) + 0.5;
        ctx.strokeStyle = isBar ? 'rgba(245,185,66,0.22)' : 'rgba(255,255,255,0.06)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x, isBar && grid.labels ? 16 : 0);
        ctx.lineTo(x, h);
        ctx.stroke();
        if (isBar && grid.labels) {
          ctx.fillStyle = 'rgba(245,185,66,0.7)';
          ctx.fillText(String(b / 4 + 1), x + 3, 3);
        }
      }
    }

    // Transient ticks along the bottom edge, only once they're far enough
    // apart to tell one from the next.
    if (analysis && analysis.onsets.length > 0) {
      const visible = analysis.onsets.filter((t) => t >= v.start && t <= v.end);
      if (showOnsetTicks(visible.length, w)) {
        ctx.fillStyle = 'rgba(245,185,66,0.55)';
        for (const t of visible) ctx.fillRect(Math.round(t2x(t)), h - 5, 1, 5);
      }
    }

    // Dim outside the in/out region.
    const ix = t2x(inRef.current);
    const ox = t2x(outRef.current);
    ctx.fillStyle = 'rgba(0,0,0,0.55)';
    if (ix > 0) ctx.fillRect(0, 0, Math.min(w, ix), h);
    if (ox < w) ctx.fillRect(Math.max(0, ox), 0, w - Math.max(0, ox), h);

    // Playhead — the <audio> element may hold a preview or slice, so map
    // its local time back onto track time with the bounds offset.
    const audio = audioRef.current;
    const pb = playbackBounds();
    const now = audio ? audio.currentTime + pb.offset : 0;
    if (now >= v.start && now <= v.end) {
      const x = t2x(now);
      ctx.strokeStyle = AMBER;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }
  }, [drawPeaks, bpm, analysis]);

  // Redraw on state changes (and size: canvasW).
  useEffect(() => {
    draw();
  }, [draw, view, inPoint, outPoint, playhead, canvasW]);

  // rAF loop while playing: playhead, loop wrap, edge-follow, metronome.
  useEffect(() => {
    if (!playing) {
      cancelAnimationFrame(rafRef.current);
      return;
    }
    const tick = () => {
      const audio = audioRef.current;
      if (!audio) return;
      const pb = playbackBounds();
      const local = audio.currentTime;
      const now = local + pb.offset;
      // Loop wrap within the current bounds (in/out region, preview, or slice).
      if (loopRef.current && local >= pb.end && pb.end > pb.start) {
        audio.currentTime = pb.start;
      }
      // Edge-follow: keep the playhead on screen while zoomed.
      const v = viewRef.current;
      if (now > v.end - 0.15 * (v.end - v.start) || now < v.start) {
        const span = v.end - v.start;
        const full = duration || span;
        const start = clamp(now - span * 0.2, 0, Math.max(0, full - span));
        const nv = { start, end: start + span };
        viewRef.current = nv;
        setView(nv);
      }
      // Metronome clicks on beat crossings (original audio only — a processed
      // preview no longer lines up with the source grid).
      if (metroRef.current && modeRef.current === 'original' && !sliceRef.current) {
        const interval = beatInterval(bpm);
        if (interval) {
          const beatIdx = Math.floor(now / interval);
          if (beatIdx !== lastBeatRef.current) {
            lastBeatRef.current = beatIdx;
            click(beatIdx % 4 === 0);
          }
        }
      }
      setPlayhead(now);
      draw();
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafRef.current);
  }, [playing, draw, bpm, duration, click]);

  // Minimap.
  useEffect(() => {
    const canvas = minimapRef.current;
    if (!canvas || !peaks || !duration) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth;
    const h = MINIMAP_HEIGHT;
    const bw = Math.round(w * dpr);
    const bh = Math.round(h * dpr);
    if (canvas.width !== bw || canvas.height !== bh) {
      canvas.width = bw;
      canvas.height = bh;
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const { min, max } = peaksForPixels(
      peaks.min,
      peaks.max,
      peaks.duration_s,
      0,
      peaks.duration_s,
      w,
      peaks.bucket_s,
    );
    ctx.fillStyle = '#6e6b63';
    const mid = h / 2;
    for (let x = 0; x < min.length; x++) {
      const y1 = mid - max[x] * (h * 0.46);
      const y2 = mid - min[x] * (h * 0.46);
      ctx.fillRect(x, y1, 1, Math.max(1, y2 - y1));
    }
    // Viewport rect.
    const vx = (view.start / duration) * w;
    const vw = ((view.end - view.start) / duration) * w;
    ctx.strokeStyle = AMBER;
    ctx.lineWidth = 1.5;
    ctx.strokeRect(vx, 1, Math.max(2, vw), h - 2);
  }, [peaks, duration, view, canvasW]);

  const togglePlay = useCallback(() => {
    const audio = audioRef.current;
    if (!audio || !track.file_path) return;
    if (playingRef.current) {
      audio.pause();
      setPlaying(false);
    } else {
      const pb = playbackBounds();
      // If the playhead sits outside the current bounds, start at their start.
      if (audio.currentTime < pb.start || audio.currentTime >= pb.end) {
        audio.currentTime = pb.start;
      }
      void audio.play().then(
        () => setPlaying(true),
        () => setPlaying(false),
      );
    }
  }, [track.file_path, playbackBounds]);

  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    const onEnded = () => setPlaying(false);
    const onPause = () => setPlaying(false);
    audio.addEventListener('ended', onEnded);
    audio.addEventListener('pause', onPause);
    return () => {
      audio.removeEventListener('ended', onEnded);
      audio.removeEventListener('pause', onPause);
    };
  }, [track.id]);

  const seekTo = useCallback(
    (clientX: number) => {
      const wrap = wrapRef.current;
      const audio = audioRef.current;
      if (!wrap || !audio || !duration) return;
      // Clicking the waveform ends a slice audition: clear it and point the
      // <audio> element back at the mode's source *before* seeking, or the
      // seek lands on the outgoing slice and is lost on the src swap.
      if (sliceRef.current) {
        sliceRef.current = null;
        setSlicePreview(null);
        applyAudioSrc();
      }
      const rect = wrap.getBoundingClientRect();
      const frac = clamp((clientX - rect.left) / rect.width, 0, 1);
      const v = viewRef.current;
      const pb = playbackBounds();
      audio.currentTime = clamp(v.start + frac * (v.end - v.start) - pb.offset, 0, pb.seekMax);
      setPlayhead(audio.currentTime + pb.offset);
      draw();
    },
    [duration, draw, playbackBounds, applyAudioSrc],
  );

  const zoom = useCallback(
    (factor: number) => {
      const v = viewRef.current;
      const span = v.end - v.start;
      const center = clamp(playhead, v.start, v.end);
      const anchor = span > 0 ? center : (v.start + v.end) / 2;
      const newSpan = clamp(span * factor, 1, duration || span);
      const start = clamp(anchor - newSpan / 2, 0, Math.max(0, (duration || newSpan) - newSpan));
      const nv = { start, end: start + newSpan };
      viewRef.current = nv;
      setView(nv);
    },
    [playhead, duration],
  );

  const setLoopBars = useCallback(
    (bars: number) => {
      const interval = beatInterval(bpm);
      if (!interval || !duration) return;
      const at = barBeatAt(playhead, bpm);
      const startBar = at ? at.bar : 1;
      const start = barStartTime(startBar, bpm) ?? 0;
      const end = clamp(start + bars * 4 * interval, 0, duration);
      setInPoint(start);
      setOutPoint(Math.max(end, start + interval));
      if (audioRef.current) {
        audioRef.current.currentTime = start;
        setPlayhead(start);
      }
    },
    [bpm, duration, playhead],
  );

  const onKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === ' ') {
        e.preventDefault();
        togglePlay();
      } else if (e.key === 'i' || e.key === 'I') {
        const t = audioRef.current?.currentTime ?? 0;
        setInPoint(Math.min(t, outRef.current - 0.05));
      } else if (e.key === 'o' || e.key === 'O') {
        const t = audioRef.current?.currentTime ?? 0;
        setOutPoint(Math.max(t, inRef.current + 0.05));
      } else if (e.key === '+' || e.key === '=') {
        zoom(0.5);
      } else if (e.key === '-' || e.key === '_') {
        zoom(2);
      } else if (e.key === '?') {
        setShortcutsOpen(true);
      }
    },
    [togglePlay, zoom],
  );

  // Handle dragging (pointer capture on the handle divs).
  const onHandlePointerDown = (which: 'in' | 'out') => (e: React.PointerEvent) => {
    e.stopPropagation();
    dragHandleRef.current = which;
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
  };
  const onHandlePointerMove = (e: React.PointerEvent) => {
    const which = dragHandleRef.current;
    const wrap = wrapRef.current;
    if (!which || !wrap || !duration) return;
    const rect = wrap.getBoundingClientRect();
    const frac = clamp((e.clientX - rect.left) / rect.width, 0, 1);
    const v = viewRef.current;
    const t = clamp(v.start + frac * (v.end - v.start), 0, duration);
    if (which === 'in') setInPoint(Math.min(t, outRef.current - 0.05));
    else setOutPoint(Math.max(t, inRef.current + 0.05));
  };
  const onHandlePointerUp = () => {
    dragHandleRef.current = null;
  };

  const onMinimapClick = (e: React.MouseEvent) => {
    const el = minimapRef.current;
    if (!el || !duration) return;
    const rect = el.getBoundingClientRect();
    const frac = clamp((e.clientX - rect.left) / rect.width, 0, 1);
    const span = viewRef.current.end - viewRef.current.start;
    const start = clamp(frac * duration - span / 2, 0, Math.max(0, duration - span));
    const nv = { start, end: start + span };
    viewRef.current = nv;
    setView(nv);
  };

  const viewSpan = view.end - view.start;
  const inPct = viewSpan > 0 ? ((inPoint - view.start) / viewSpan) * 100 : 0;
  const outPct = viewSpan > 0 ? ((outPoint - view.start) / viewSpan) * 100 : 0;
  const bb = barBeatAt(playhead, bpm);
  const analysisReady = !!analysis && analysis.status === 'done';
  const keyBpm = formatKeyBpm(analysis?.key, bpm);

  // Contextual one-liner: a first-time user always knows the next step.
  const guideText = analysisError
    ? t('sampleStudio.editor.guide.analysisFailed', {
        defaultValue: 'Analysis failed, but you can still chop by ear — mark a region and save it.',
      })
    : analysisPending && !peaks
      ? t('sampleStudio.editor.guide.analyzing', {
          defaultValue: 'Analyzing your track — the waveform lands first, tempo and chops follow.',
        })
      : analysisPending
        ? t('sampleStudio.editor.guide.waveformReady', {
            defaultValue: 'Waveform’s ready — finding the tempo and chop points…',
          })
        : !(outPoint > inPoint)
          ? t('sampleStudio.editor.guide.markRegion', {
              defaultValue:
                'Mark your chop: drag the amber handles, or press I and O while playing.',
            })
          : t('sampleStudio.editor.guide.auditionHint', {
              defaultValue:
                'Audition a suggested chop below — sweeten it in the FX section — or press Save chop to stash this region.',
            });
  const fxActive = Math.abs(pitchSt) > 0.01 || targetBpm != null || mode === 'preview';
  const renderFxActive =
    fx.normalize ||
    fx.reverse ||
    fx.fadeMs !== DEFAULT_FX.fadeMs ||
    fx.space != null ||
    fx.delay != null;

  return (
    <div className={styles.column}>
      <div className={styles.columnHeader}>
        <span>{t('sampleStudio.page.editorTitle', { defaultValue: 'Editor' })}</span>
        {keyBpm ? (
          <span className={styles.resultCount}>
            {keyBpm}
            {bb
              ? t('sampleStudio.editor.barBeat', {
                  defaultValue: ' · bar {{bar}} beat {{beat}}',
                  bar: bb.bar,
                  beat: bb.beat,
                })
              : ''}
          </span>
        ) : analysisPending ? (
          <span className={styles.listening}>
            {t('sampleStudio.editor.listening', { defaultValue: 'Listening…' })}
          </span>
        ) : (
          <span className={styles.resultCount}>
            {t('sampleStudio.editor.tempoUnknown', { defaultValue: 'tempo unknown' })}
          </span>
        )}
      </div>
      <div className={styles.editorBody} tabIndex={0} onKeyDown={onKeyDown}>
        <div className={styles.trackHeader}>
          <h2 className={styles.trackHeaderTitle}>
            {track.title || t('common.state.untitled', { defaultValue: 'Untitled' })}
          </h2>
          <p className={styles.trackHeaderSub}>
            <span>{[track.artist_name, track.album_title].filter(Boolean).join(' · ')}</span>
            {duration > 0 && <span>{formatTime(duration)}</span>}
          </p>
        </div>

        <div className={styles.guideBar} role="status">
          {guideText}
        </div>

        <div className={styles.transportBar}>
          <button
            type="button"
            className={styles.transportBtn}
            onClick={togglePlay}
            disabled={!track.file_path}
          >
            {playing ? <PauseIcon size={14} /> : <PlayIcon size={14} />}
            {playing
              ? t('sampleStudio.editor.pause', { defaultValue: 'Pause' })
              : t('sampleStudio.editor.play', { defaultValue: 'Play' })}
          </button>
          <button
            type="button"
            className={styles.transportBtn}
            data-on={loopOn}
            onClick={() => setLoopOn((v) => !v)}
            title={t('sampleStudio.editor.loopTitle', { defaultValue: 'Loop the in/out region' })}
          >
            <LoopIcon size={14} />
            {t('sampleStudio.editor.loop', { defaultValue: 'Loop' })}
          </button>
          <span className={styles.timeReadout}>
            {formatTime(playhead)} / {formatTime(duration)}
          </span>
          <button
            type="button"
            className={styles.transportBtn}
            onClick={() => setToolsOpen((v) => !v)}
            aria-expanded={toolsOpen}
            title={t('sampleStudio.editor.toolsTitle', {
              defaultValue: 'Edit tools: click track, bar loops, zoom',
            })}
          >
            <SlidersIcon size={14} />
            {t('sampleStudio.editor.tools', { defaultValue: 'Tools' })}
            <ChevronIcon open={toolsOpen} />
          </button>
          <button
            type="button"
            className={`${styles.transportBtn} ${styles.primaryBtn}`}
            data-on={true}
            onClick={() => setSaveOpen(true)}
            disabled={!track.file_path || !(outPoint > inPoint)}
            title={t('sampleStudio.editor.saveChopTitle', {
              defaultValue: 'Save the in/out region as a stash chop',
            })}
          >
            <SaveIcon size={14} />
            {t('sampleStudio.common.saveChop', { defaultValue: 'Save chop' })}
          </button>
        </div>

        {toolsOpen && (
          <div className={styles.transportBar} data-kind="secondary">
            <button
              type="button"
              className={styles.transportBtn}
              data-on={metroOn}
              onClick={() => setMetroOn((v) => !v)}
              disabled={!bpm || mode !== 'original' || slicePreview != null}
              title={t('sampleStudio.editor.metroTitle', {
                defaultValue: 'Metronome click (browser only, original audio)',
              })}
            >
              <MetronomeIcon size={14} />
              {t('sampleStudio.editor.metroClick', { defaultValue: 'Click' })}
            </button>
            <span className={styles.loopPresets}>
              <span className={styles.presetLabel}>
                {t('sampleStudio.editor.loopPresets', { defaultValue: 'Loop:' })}
              </span>
              {[1, 2, 4].map((n) => (
                <button
                  key={n}
                  type="button"
                  className={styles.transportBtn}
                  onClick={() => setLoopBars(n)}
                  disabled={!bpm}
                  title={t('sampleStudio.editor.loopBarsTitle', {
                    count: n,
                    defaultValue_one: 'Set loop to {{count}} bar from the playhead',
                    defaultValue_other: 'Set loop to {{count}} bars from the playhead',
                  })}
                >
                  {t('sampleStudio.editor.loopBars', {
                    count: n,
                    defaultValue_one: '{{count}} bar',
                    defaultValue_other: '{{count}} bars',
                  })}
                </button>
              ))}
            </span>
            <button
              type="button"
              className={styles.transportBtn}
              onClick={() => zoom(0.5)}
              title={t('sampleStudio.editor.zoomInTitle', { defaultValue: 'Zoom in (+)' })}
              aria-label={t('sampleStudio.editor.zoomIn', { defaultValue: 'Zoom in' })}
            >
              <ZoomInIcon size={14} />
            </button>
            <button
              type="button"
              className={styles.transportBtn}
              onClick={() => zoom(2)}
              title={t('sampleStudio.editor.zoomOutTitle', { defaultValue: 'Zoom out (−)' })}
              aria-label={t('sampleStudio.editor.zoomOut', { defaultValue: 'Zoom out' })}
            >
              <ZoomOutIcon size={14} />
            </button>
            <button
              type="button"
              className={styles.transportBtn}
              onClick={trimSelection}
              disabled={trimming || !(outPoint > inPoint) || !track.file_path}
              title={t('sampleStudio.editor.trimTitle', {
                defaultValue:
                  'Tighten the in/out points to the sounding audio (cuts leading/trailing silence)',
              })}
            >
              <ScissorsIcon size={14} />
              {trimming
                ? t('sampleStudio.editor.trimming', { defaultValue: 'Trimming…' })
                : t('sampleStudio.editor.trim', { defaultValue: 'Trim silence' })}
            </button>
            <button
              type="button"
              className={styles.transportBtn}
              onClick={() => setShortcutsOpen(true)}
              title={t('sampleStudio.editor.shortcutsTitle', {
                defaultValue: 'Keyboard shortcuts (?)',
              })}
              aria-label={t('sampleStudio.editor.shortcutsAria', {
                defaultValue: 'Show keyboard shortcuts',
              })}
            >
              ?
            </button>
          </div>
        )}

        {analysisError ? (
          <div className={styles.statusLine} data-tone="error" role="alert">
            <span>
              {t('sampleStudio.editor.analyzeFailed', {
                defaultValue: "Couldn't analyze this track — {{error}}. You can still chop by ear.",
                error: analysisError,
              })}
            </span>
            <button type="button" className={styles.retryButton} onClick={onRetryAnalysis}>
              {t('sampleStudio.common.tryAgain', { defaultValue: 'Try again' })}
            </button>
          </div>
        ) : (
          analysisPending && (
            <div className={styles.statusLine} data-tone="warn">
              {peaks
                ? t('sampleStudio.editor.analyzePendingPeaks', {
                    defaultValue: 'Waveform’s up — finding the tempo and chop points…',
                  })
                : t('sampleStudio.editor.analyzePending', {
                    defaultValue: 'Analyzing track — the waveform appears first…',
                  })}
            </div>
          )
        )}

        <div
          ref={wrapRef}
          className={styles.waveWrap}
          onClick={(e) => {
            if (dragHandleRef.current) return;
            seekTo(e.clientX);
          }}
        >
          <canvas ref={canvasRef} className={styles.waveCanvas} />
          {duration > 0 && (
            <>
              <div
                className={styles.inHandle}
                style={{ left: `calc(${inPct}% - 5px)` }}
                onPointerDown={onHandlePointerDown('in')}
                onPointerMove={onHandlePointerMove}
                onPointerUp={onHandlePointerUp}
                title={t('sampleStudio.editor.inPointTitle', {
                  defaultValue: 'In-point {{time}} (I)',
                  time: formatTime(inPoint),
                })}
              />
              <div
                className={styles.outHandle}
                style={{ left: `calc(${outPct}% - 5px)` }}
                onPointerDown={onHandlePointerDown('out')}
                onPointerMove={onHandlePointerMove}
                onPointerUp={onHandlePointerUp}
                title={t('sampleStudio.editor.outPointTitle', {
                  defaultValue: 'Out-point {{time}} (O)',
                  time: formatTime(outPoint),
                })}
              />
            </>
          )}
        </div>

        {duration > 0 && viewSpan < duration - 0.01 && (
          <div
            className={styles.minimapWrap}
            onClick={onMinimapClick}
            title={t('sampleStudio.editor.minimapTitle', {
              defaultValue: 'Click to move the zoomed view',
            })}
          >
            <canvas ref={minimapRef} className={styles.minimapCanvas} />
          </div>
        )}

        <div className={styles.statusLine}>
          {t('sampleStudio.editor.statusLine', {
            defaultValue:
              'In {{inTime}} · Out {{outTime}} · Selection {{selection}} · Space play/pause · I/O set in/out · +/− zoom',
            inTime: formatTime(inPoint),
            outTime: formatTime(outPoint),
            selection: formatTime(Math.max(0, outPoint - inPoint)),
          })}
        </div>
        {slicePreview != null && (
          <div className={styles.statusLine}>
            {t('sampleStudio.editor.auditioningSlice', {
              defaultValue:
                'Auditioning slice {{from}} → {{to}} — click the waveform or press play to return to the loop',
              from: formatTime(slicePreview.start),
              to: formatTime(slicePreview.start + slicePreview.duration),
            })}
          </div>
        )}
        {previewErr && (
          <div className={styles.statusLine} data-tone="warn">
            {previewErr}
          </div>
        )}

        <div className={styles.section}>
          <button
            type="button"
            className={styles.sectionToggle}
            onClick={() => setFxOpen((v) => !v)}
            aria-expanded={fxOpen}
          >
            <span>
              {t('sampleStudio.editor.pitchTempoSection', { defaultValue: 'Pitch & tempo' })}
            </span>
            {fxActive && (
              <span className={styles.fxBadge}>
                {t('sampleStudio.editor.activeBadge', { defaultValue: 'active' })}
              </span>
            )}
            <span className={styles.chev}>
              <ChevronIcon open={fxOpen} />
            </span>
          </button>
          {fxOpen && (
            <PitchTempoPanel
              sourceBpm={bpm}
              pitchSt={pitchSt}
              targetBpm={targetBpm}
              onParamsChange={onFxParamsChange}
              rendering={previewRendering}
              previewEngine={preview?.engine ?? null}
              mode={mode}
              onModeChange={switchMode}
              disabled={!track.file_path || !duration}
            />
          )}
        </div>

        <div className={styles.section}>
          <button
            type="button"
            className={styles.sectionToggle}
            onClick={() => setFxPanelOpen((v) => !v)}
            aria-expanded={fxPanelOpen}
          >
            <span>FX</span>
            {renderFxActive && (
              <span className={styles.fxBadge}>
                {t('sampleStudio.editor.activeBadge', { defaultValue: 'active' })}
              </span>
            )}
            <span className={styles.chev}>
              <ChevronIcon open={fxPanelOpen} />
            </span>
          </button>
          {fxPanelOpen && (
            <FxPanel
              fx={fx}
              onChange={onFxChange}
              bpmKnown={bpmKnown}
              disabled={!track.file_path || !duration}
            />
          )}
        </div>

        <ChopTray
          onsets={analysis?.onsets ?? []}
          inPoint={inPoint}
          outPoint={outPoint}
          bpm={bpm}
          durationS={duration}
          peaks={peaks}
          analysisReady={analysisReady}
          onAuditionSlice={auditionSlice}
          onMergeSlices={mergeSlices}
          onUseSuggestion={useSuggestion}
        />

        <audio ref={audioRef} preload="auto" />
      </div>

      <SaveDialog
        open={saveOpen}
        onClose={() => setSaveOpen(false)}
        track={track}
        start={inPoint}
        end={outPoint}
        pitchSt={pitchSt}
        targetBpm={targetBpm}
        stem={stemSource}
        fx={fx}
        onSaved={onSavedStashEntry}
      />

      {shortcutsOpen && (
        <div
          className={styles.shortcutOverlay}
          onClick={() => setShortcutsOpen(false)}
          role="dialog"
          aria-modal="true"
          aria-label={t('sampleStudio.editor.shortcutsHeading', {
            defaultValue: 'Keyboard shortcuts',
          })}
        >
          <div className={styles.shortcutCard} onClick={(e) => e.stopPropagation()}>
            <h3>
              {t('sampleStudio.editor.shortcutsHeading', { defaultValue: 'Keyboard shortcuts' })}
            </h3>
            <dl>
              <div>
                <dt>
                  <kbd>{t('sampleStudio.editor.keySpace', { defaultValue: 'Space' })}</kbd>
                </dt>
                <dd>
                  {t('sampleStudio.editor.shortcutPlayPause', { defaultValue: 'Play / pause' })}
                </dd>
              </div>
              <div>
                <dt>
                  <kbd>I</kbd>
                </dt>
                <dd>
                  {t('sampleStudio.editor.shortcutSetIn', {
                    defaultValue: 'Set in-point at playhead',
                  })}
                </dd>
              </div>
              <div>
                <dt>
                  <kbd>O</kbd>
                </dt>
                <dd>
                  {t('sampleStudio.editor.shortcutSetOut', {
                    defaultValue: 'Set out-point at playhead',
                  })}
                </dd>
              </div>
              <div>
                <dt>
                  <kbd>+</kbd>
                </dt>
                <dd>
                  {t('sampleStudio.editor.shortcutZoomIn', {
                    defaultValue: 'Zoom in on the playhead',
                  })}
                </dd>
              </div>
              <div>
                <dt>
                  <kbd>−</kbd>
                </dt>
                <dd>{t('sampleStudio.editor.zoomOut', { defaultValue: 'Zoom out' })}</dd>
              </div>
              <div>
                <dt>
                  <kbd>?</kbd>
                </dt>
                <dd>
                  {t('sampleStudio.editor.shortcutThisPanel', { defaultValue: 'This panel' })}
                </dd>
              </div>
            </dl>
            <p className={styles.shortcutHint}>
              {t('sampleStudio.editor.shortcutHint', {
                defaultValue:
                  'Click the waveform to seek. Drag the amber handles to set the chop region.',
              })}
            </p>
            <button
              type="button"
              className={styles.shortcutClose}
              onClick={() => setShortcutsOpen(false)}
            >
              {t('common.action.close', { defaultValue: 'Close' })}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
