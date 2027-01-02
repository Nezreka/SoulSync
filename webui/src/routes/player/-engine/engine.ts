/**
 * the player core: one engine for everything the player plays. it owns one
 * <audio> and one <video> element, the queue, and the state every control
 * draws from. UI never touches a media element; it reads state and sends
 * commands.
 *
 * what it does, in the order things happen:
 *   load      ask the server how to play the item (playable), pick up where
 *             the profile left off (the progress store), set the element
 *   play      keep the state current from the element's own events; save
 *             progress every 10 seconds, on pause and when the page hides
 *   end       mark it finished, then the next part (an audiobook's files),
 *             then the next in the queue
 *
 * everything outside the browser comes in through EngineDeps, so the
 * engine is tested with fakes and nothing here knows about react.
 */

import type { TrackAnalysis, TransitionPlan } from './automix';
import type { Blend } from './blend';
import type { BlendAsk } from './blend-browser';
import type { EndlessNow, EndlessSound } from './endless';
import type { FilmSound } from './filmsound';
import type { LevelPrefs, Loudness, VideoLoudness } from './loudness';
import type { Queue, SongSource } from './queue';
import type { Tracks, TrackPrefs } from './tracks';
import type { Chapter, ItemType, MediaKind, Part, PlayItem, RepeatMode } from './types';
import type { Cue } from './vtt';

import {
  computeTransitionPlan,
  decodeOpening,
  getAutoMixMode,
  scheduleWebAudioBridge,
} from './automix';
import {
  BLEND_AHEAD,
  BLEND_LONGEST,
  canSlipIn,
  placeInNext,
  planWith,
  shiftOf,
  SLIP,
  SLIP_AHEAD,
  SLIP_FROM,
  turnsAt,
} from './blend';
import { Bridge, type Beside } from './bridge';
import {
  getCachedTrackBlob,
  getCachedTrackLoudness,
  getCrossfadeSeconds,
  prefetchUpcomingTracks,
  shouldCrossfade,
  startEqualPowerCrossfade,
} from './crossfade';
import { listen, whereIs } from './endless';
import { evenLevelDb, filmSoundFrom, madeByServer } from './filmsound';
import {
  DEFAULT_LEVEL_PREFS,
  dbToLinear,
  inAlbumContext,
  songLevelDb,
  videoLevelDb,
} from './loudness';
import { comesInPieces } from './pieces';
import * as Q from './queue';
import {
  ASK_AUTOPLAY_TIMEOUT_MS,
  holdReleased,
  resumePoint,
  RESUME_MIN,
  showsChip,
} from './resume';
import { bookTime, creditsStart, locate, nextChapterStart, previousChapterStart } from './timeline';
import { startWith } from './tracks';
import { LONG_FORM, MEDIA_KIND } from './types';
import { parseVtt } from './vtt';

export type Status = 'idle' | 'loading' | 'playing' | 'paused' | 'buffering' | 'ended' | 'error';

export interface Verdict {
  verdict: 'yes' | 'maybe' | 'no';
  reasons?: string[];
  /** what was judged: '.mkv', 'hevc', 'ac3' */
  container?: string;
  video?: string;
  audio?: string;
}

/** what the server says about how to play an item (GET /api/player/playable/...) */
/** what the server converts for this browser (core/player/transcode.py) */
export interface TranscodeInfo {
  /** hevc for a screen that plays it (up to 4K, HDR kept), else h264 */
  video: 'copy' | 'h264' | 'hevc';
  audio: 'copy' | 'aac';
  reasons: string[];
  quality?: string;
  tonemap?: boolean;
  /** the converted picture keeps its HDR (10-bit HEVC) */
  hdr?: boolean;
  /** the picture's height as it comes out */
  height?: number | null;
  /** the encoder doing the video ('NVIDIA GPU', 'CPU'); null when the video is copied */
  encoder?: string | null;
}

/**
 * a song a browser can't play as it is (alac, aiff, wma): the server
 * converts it once into a file it can (core/player/song_convert.py)
 */
export interface ConvertedInfo {
  /** what the file is: 'ALAC', 'AIFF', 'WMA' */
  from: string;
  /** what the browser gets: 'FLAC', 'AAC' */
  to: string;
  /** converted already (a later play): it starts at once */
  ready: boolean;
}

/**
 * the badges the player shows with its controls (core/player/quality_badges.py):
 * what the file is and how it plays. a fact the server doesn't know is left out
 */
export interface QualityBadges {
  /** '4K', '1080p', '720p', 'SD' */
  resolution?: string;
  /** 'Dolby Vision', 'HDR10+', 'HDR10', 'HLG', 'HDR' */
  hdr?: string;
  audio?: { codec?: string; channels?: string; atmos?: boolean };
  delivery: 'direct' | 'converted';
  /** what the viewer gets of what changed: '1080p · SDR', 'AAC stereo' */
  converted_to?: string;
}

export type Quality = 'auto' | 'original' | '1080p' | '720p' | '480p';
/** auto: the server picks the copy and the quality for this screen and
 *  connection (core/player/auto_quality.py), the default */
export const QUALITIES: Quality[] = ['auto', 'original', '1080p', '720p', '480p'];
/** the converter's rungs, tallest first: auto steps down them after stalling */
export const RUNGS = ['1080p', '720p', '480p'] as const;

/** technical audio spec for a music track (/api/player/playable/track/<id>) */
export interface AudioInfo {
  format?: string | null;
  bitrate_kbps?: number | null;
  sample_rate?: number | null;
  bit_depth?: number | null;
  size_bytes?: number | null;
  quality_tier?: string | null;
  lossless?: boolean;
}

export interface Playable {
  url: string;
  /** set when the url is the converted stream: it starts at ?t= and can't seek by range */
  transcode?: TranscodeInfo | null;
  /** a 'maybe' file or remux-primary stream: the converted stream to switch to on error */
  fallback_url?: string;
  /** the transcode plan that fallback_url serves (marks a remux-primary answer too) */
  fallback_transcode?: TranscodeInfo | null;
  /** why a file that needs converting can't be (no ffmpeg) */
  transcode_unavailable?: string;
  /** a song converted for this browser: the url is its converted copy (a real file, it seeks) */
  converted?: ConvertedInfo | null;
  /** a song in a smaller size, because this browser asked for it (song-size.ts) */
  smaller?: { kbps: number; ready: boolean } | null;
  /** audio quality facts for the quality chip and stats for nerds */
  audio?: AudioInfo | null;
  /** a video's quality badges (resolution, hdr, sound, direct or converted) */
  quality?: QualityBadges | null;
  /** where the bytes come from: 'disk', the media server ('plex', 'jellyfin', 'navidrome'), or 'online' */
  via?: string;
  /** a 30 second clip of the song, not the song */
  clip?: boolean;
  /** the music service a song that isn't in the library plays from */
  service?: string;
  /** how long the server took to find the file (a sleeping drive shows here) */
  took_ms?: number;
  /** the file version playing, and its facts (for stats for nerds) */
  file_id?: number;
  file?: FileFacts;
  mime?: string;
  duration?: number | null;
  parts?: Part[];
  chapters?: Chapter[];
  verdict?: Verdict | null;
  /** the converter can shape a film's sound; the speakers the track that plays is for */
  film_sound?: { channels: number | null } | null;
  /** how loud it is, for volume levelling: a song's gains, or a video's measurement */
  loudness?: Loudness | VideoLoudness | null;
  /** auto quality: what the server picked and why */
  auto?: {
    file_id?: number;
    /** the item the picked copy belongs to (another library's copy has its own) */
    item_id?: string | number;
    height?: number;
    quality: string;
    converts: boolean;
    why: string;
  } | null;
  /** the answer to "convert this 4K file?" this play went with, and whether
   *  the server would convert it at all (false: the admin's never) */
  fourK?: { answer: 'convert' | 'original'; canConvert?: boolean };
}

export interface SavedPosition {
  position: number;
  finished: boolean;
}

export interface EngineDeps {
  createMedia: (kind: MediaKind) => HTMLMediaElement;
  playable: (item: PlayItem, quality: Quality, pick: TrackPick) => Promise<Playable>;
  /** this one is next: anything that takes a while to get starts now */
  prepare?: (item: PlayItem) => void;
  /** a song that isn't in the library couldn't be played, and the queue moved on.
   *  ``gone``: it was found, but its sound didn't play */
  passedOver?: (item: PlayItem, gone: boolean) => void;
  /** a video's audio and subtitle tracks */
  tracks: (item: PlayItem) => Promise<Tracks>;
  /** a text subtitle as WebVTT */
  subtitle: (item: PlayItem, id: string) => Promise<string>;
  /** save this profile's delay for one subtitle file on the server (the app reads it too) */
  saveSubtitleDelay?: (item: PlayItem, id: string, ms: number) => Promise<void>;
  /** remember an audio track or subtitle picked by hand, for the film or the whole show */
  saveTrackPick?: (
    item: PlayItem,
    pick: { audio?: number; subtitle?: string | null },
  ) => Promise<void>;
  progress: (item: PlayItem) => Promise<SavedPosition | null>;
  /**
   * where a converted stream with copied video really starts if asked for
   * ``t`` (a keyframe), and the ``t`` to request so it lands there
   */
  transcodeStart: (url: string, t: number) => Promise<{ start: number; seek: number }>;
  save: (item: PlayItem, position: number, duration: number | null, finished: boolean) => void;
  /** a movie or episode is into its credits: mark it watched (library + media server) */
  watched?: (item: PlayItem) => void;
  /**
   * something played to its end (not skipped): the "rate it?" question
   * hears of it (a song: to tell when its album was listened through)
   */
  ended?: (item: PlayItem, queue: readonly PlayItem[]) => void;
  /**
   * a song has really been listened to (ten seconds in): it goes into the
   * listening history. resolves to the play's id, or null when it wasn't
   * recorded (a private session, a failed request).
   */
  listened?: (item: PlayItem, duration: number | null) => Promise<number | null>;
  /** that play has counted (half the song or four minutes): it may be scrobbled */
  counted?: (playId: number) => void;
  store: { get: (key: string) => string | null; set: (key: string, value: string) => void };
  now: () => number;
  /** amplify an element past full volume (a web audio gain); absent: no boost */
  boost?: (el: HTMLMediaElement, gain: number) => void;
  /**
   * volume levelling through web audio (linear gain; ``instant`` at a song's
   * start, a glide otherwise). false: it can't be, the element's volume levels
   */
  level?: (el: HTMLMediaElement, linear: number, instant: boolean) => boolean;
  /** a film's even sound and clear voices on its element; false: it can't be yet */
  shape?: (el: HTMLMediaElement, sound: FilmSound, later?: () => void) => boolean;
  /** may films be evened out here without anybody asking? with an address: this one.
   *  left out: only for somebody who picked it */
  evensByItself?: (url?: string) => boolean;
  /** a crossfade's outgoing copy, levelled and equalized like the song on
   *  ``main``; returns its release, or null */
  levelDetached?: (
    el: HTMLMediaElement,
    linear: number,
    main: HTMLMediaElement,
  ) => (() => void) | null;
  /** the listener's equalizer on the element songs play on */
  equalize?: (el: HTMLMediaElement) => void;
  /** where another sound joins the song on ``main`` (its equalizer), or null */
  besides?: (main: HTMLMediaElement) => Beside | null;
  /** what's playing as sound, for visuals that follow it; absent or null: none */
  analyser?: (el: HTMLMediaElement) => AnalyserNode | null;
  /** the same, left and right apart */
  sides?: (el: HTMLMediaElement) => { left: AnalyserNode; right: AnalyserNode } | null;
  /** endless: a song made ready to go on by itself; null when it can't be
   *  (said by the one who couldn't), or when it isn't ``wanted`` any more */
  endless?: (ask: {
    item: PlayItem;
    el: HTMLMediaElement;
    landed: (at: number) => void;
    wanted: () => boolean;
  }) => Promise<EndlessSound | null>;
  /** running shared Web Audio context for sample-accurate gapless scheduling */
  audioContext?: () => AudioContext | null;
  /** dj mode: the sound between two songs, made by the server; null: there's none */
  blend?: (ask: BlendAsk & { el: HTMLMediaElement }) => Promise<Blend | null>;
  /** batch-fetch waveform, BPM, Camelot key, and Smart Fade cue points */
  trackAnalysisBatch?: (ids: readonly string[]) => Promise<Record<string, TrackAnalysis>>;
  /** reorder upcoming tracks for DJ flow (sonic embedding + Camelot + BPM) */
  flowOrder?: (trackIds: readonly string[], seedId: string) => Promise<string[] | null>;
  /** songs to go on with (track ids: the ones just played, newest first, and all in the queue) */
  moreLike?: (recent: readonly string[], inQueue: readonly string[]) => Promise<PlayItem[]>;
  /** the next songs of a shuffle the queue holds a part of */
  moreShuffled?: (source: SongSource) => Promise<{ items: PlayItem[]; source: SongSource }>;
  /** the lock screen / media keys (navigator.mediaSession), when there is one */
  mediaSession?: MediaSession | null;
  /** an iphone or ipad: called each time something starts to play */
  iosPlays?: () => void;
  setInterval: (fn: () => void, ms: number) => unknown;
  clearInterval: (handle: unknown) => void;
}

export type Sleep = { until: number } | { endOfItem: true } | null;

export interface PlayerState {
  queue: Queue;
  item: PlayItem | null;
  kind: MediaKind | null;
  status: Status;
  error: string | null;
  /** seconds on the item's own clock (a book's, across its parts) */
  position: number;
  duration: number;
  buffered: number;
  volume: number;
  muted: boolean;
  rate: number;
  parts: Part[];
  chapters: Chapter[];
  verdict: Verdict | null;
  sleep: Sleep;
  /** joined a guide channel mid-way: nothing is saved as the item's own progress */
  live: boolean;
  /** what's happening before the picture or sound starts, and since when (describe.ts words it) */
  phase: Phase;
  phaseSince: number;
  /** where this item's bytes come from, once the server has said */
  source: SourceInfo | null;
  /** what's converted, while the server is converting it */
  transcode: TranscodeInfo | null;
  /** the picked video quality (original: as it is, converted only if it must be) */
  quality: Quality;
  /** this video's tracks (null until read, or for audio) */
  tracks: Tracks | null;
  /** the audio track playing (its number among the file's audio) */
  audioTrack: number;
  /** the subtitle showing ('s0', 'x1'), or null */
  subtitle: string | null;
  /** a text subtitle's cues, drawn by the player */
  cues: Cue[];
  /** reading a subtitle (an embedded one means the whole file, once) */
  subtitleLoading: boolean;
  /** audio sync for this item, in ms (later +, earlier -) */
  audioDelay: number;
  /** how films sound on this screen: loud scenes held down, voices brought up */
  filmSound: FilmSound;
  /** subtitle sync for this item, in ms (later +, earlier -) */
  subtitleDelay: number;
  /** the last movie or episode marked watched ("type:id"), so pages can refresh */
  watchedKey: string | null;
  /** episodes played on their own, one after another: is anyone still there? */
  stillWatching: boolean;
  /** a video plays on into the next (the profile's setting) */
  autoplayNext: boolean;
  /** it picked up where it was left ("Resumed at 42:10 · Start over"), for a few seconds */
  resumed: { at: number; key: string; since: number } | null;
  /** the profile asks resume or start over: waiting for the answer (``auto``: autoplay, it resumes by itself soon) */
  resumeAsk: { at: number; key: string; auto?: boolean } | null;
  /** volume levelling on what's playing: dB, and what it's from (null: not levelled) */
  level: LevelInfo | null;
  /** music analysis for the active track (waveform, BPM, Camelot, Smart Fade cues) */
  trackAnalysis: TrackAnalysis | null;
  /** computed AutoMix transition plan into the next queued track */
  transitionPlan: TransitionPlan | null;
  /** listening together: a room says what plays, and its queue is everyone's */
  room: boolean;
  /** repeat is on endless: how that goes for this song (cannot: it repeats) */
  endless: 'finding' | 'on' | 'cannot' | null;
}

/** what someone does here that a room answers for everyone in it (-lib/listening.ts) */
export type RoomAct =
  | { kind: 'play'; items: PlayItem[]; start: number }
  | { kind: 'add'; items: PlayItem[]; next: boolean }
  | { kind: 'jump' | 'remove'; item: PlayItem }
  | { kind: 'move'; item: PlayItem; before: PlayItem | null }
  | { kind: 'seek'; to: number }
  | { kind: 'pause' | 'resume' | 'next' | 'previous' | 'order' | 'stop' };

/** what levelling did to the item playing (stats for nerds, the settings page) */
export interface LevelInfo {
  db: number;
  basis: 'track' | 'album' | 'estimate' | 'video';
}

/** this many videos in a row with nobody touching anything, then ask before the next */
export const STILL_WATCHING_AFTER = 3;
/** the next song's opening is made ready this long before it's needed (s) */
const BRIDGE_READY = 12;
/** the sleep timer's last stretch, where the sound goes down to nothing */
const SLEEP_FADE_MS = 30_000;
/** a bridge plays no longer than this (s), whatever its element does */
const BRIDGE_AT_MOST = 20;
/** music is topped up with this many songs or fewer to go, from the last few played */
const KEEP_AHEAD = 2;
const KEEP_SEEDS = 5;
/** played songs an endless shuffle keeps in its queue, and how many songs lie
 * between a song and its next turn at the least */
const KEEP_PLAYED = 50;
const KEEP_APART = 20;

/** a movie or episode counts as watched this far through (into the credits, like plex) */
export const WATCHED_AT = 0.92;
/** seconds of a song heard before it is a play, and before the play counts */
const LISTENED_AFTER = 10;
const COUNTED_AFTER = 240;

/** the audio track, and a picture subtitle drawn in by the converter */
export interface TrackPick {
  audio: number;
  burn: number | null;
  /** audio sync: the sound moved this many ms (later +, earlier -) */
  delay?: number;
  /** how this screen wants films to sound: the converter helps where a browser can't */
  sound?: FilmSound;
  /** auto quality, after stalling: no taller than this rung */
  cap?: string;
  /** auto quality, after stalling: the copy that was playing, converted
   *  down rather than swapped for another (another copy can sit on a
   *  sleeping drive that takes half a minute to wake) */
  pin?: { item: string; part: string };
  /** this item's answer to the 4K question, carried into its reloads so a
   *  step-down or a track change never asks again mid-movie */
  confirm4k?: 'convert' | 'original';
}

/** how loud it can go: past 1, the sound is amplified (a gain node) */
export const MAX_VOLUME = 1.5;

export type Phase = 'locating' | 'opening' | 'resuming' | 'seeking' | 'buffering' | null;

export interface SourceInfo {
  via: string;
  /** a 30 second clip plays, not the song */
  clip?: boolean;
  service?: string;
  tookMs: number | null;
  /** the file version playing, and what stats for nerds shows about it */
  fileId?: number | null;
  file?: FileFacts | null;
  mime?: string | null;
  /** a song converted for this browser (alac to flac): what, and whether it was ready */
  converted?: ConvertedInfo | null;
  /** a song sent in a smaller size, and whether that was ready */
  smaller?: { kbps: number; ready: boolean } | null;
  /** audio quality metadata for music tracks */
  audio?: AudioInfo | null;
  /** a video's quality badges, as the server sent them */
  quality?: QualityBadges | null;
}

export interface FileFacts {
  height?: number | null;
  size_bytes?: number | null;
  dynamic_range?: string | null;
  runtime_seconds?: number | null;
}

export interface PlayOptions {
  /** start here (seconds on the item's clock) instead of where it was left */
  startAt?: number;
  /** a guide channel: no progress saved */
  live?: boolean;
  /** the same item again (a track, a quality): keep its tracks and picks */
  keepTracks?: boolean;
  /**
   * someone already chose: 'saved' resumes where it was left, 'start' plays
   * from the top (and holds the old place, see resume.ts). no ask either way
   */
  from?: 'saved' | 'start';
  /** the queue moved on by itself (autoplay): an ask doesn't wait forever */
  auto?: boolean;
  /** these are the first of many: where the queue gets the rest */
  source?: SongSource | null;
  /** opened where it starts, and waiting for play */
  paused?: boolean;
}

const SAVE_EVERY_MS = 10_000;
/** how long a seek past a converted stream's buffer waits for the next one */
const RESTART_SETTLE_MS = 350;
/** keyframes further apart than this are rare (seconds) */
const KEYFRAME_GAP = 15;

function itemKey(item: PlayItem) {
  return `${item.type}:${item.id}`;
}

function clampVolume(v: number) {
  return Math.min(MAX_VOLUME, Math.max(0, Number.isFinite(v) ? v : 1));
}

export class PlayerEngine {
  private state: PlayerState;
  private readonly listeners = new Set<() => void>();
  private readonly media: Partial<Record<MediaKind, HTMLMediaElement>> = {};
  private loadToken = 0;
  private partIndex = 0;
  /** the load whose src the elements hold: events from an older src are ignored */
  private armedToken = 0;
  /** bumped per part load, so of two quick seeks on a converted stream the last one wins */
  private partSeq = 0;
  private playable: Playable | null = null;
  private saveTimer: unknown = null;
  private lastSaved = -1;
  private pendingSeek: number | null = null;
  /** a converted stream starts where it was asked to: its own 0 is this far in */
  private streamOffset = 0;
  /** what the converter is asked for (another audio track, a subtitle drawn in) */
  private pick: TrackPick = { audio: 0, burn: null };
  /** auto quality: real stalls lately, and the rung it stepped down to */
  private stalls: number[] = [];
  private autoCap: { rung: string; until: number } | null = null;
  /** the copy a step-down keeps playing, for this item only */
  private autoPin: { for: string; item: string; part: string } | null = null;
  /** this item's answer to the 4K question */
  private fourK: { for: string; answer: 'convert' | 'original'; canConvert: boolean } | null = null;
  /** the item the tracks above were read for */
  private tracksFor: string | null = null;
  /** the copy they belong to: what the server picked can be another file of the
   *  title, or another library's item, with its own languages and subtitles */
  private copy: PlayItem | null = null;

  constructor(private readonly deps: EngineDeps) {
    this.state = {
      queue: Q.EMPTY_QUEUE,
      item: null,
      kind: null,
      status: 'idle',
      error: null,
      position: 0,
      duration: 0,
      buffered: 0,
      volume: clampVolume(Number(deps.store.get('volume') ?? 1)),
      muted: deps.store.get('muted') === '1',
      rate: 1,
      parts: [],
      chapters: [],
      verdict: null,
      sleep: null,
      live: false,
      phase: null,
      phaseSince: 0,
      source: null,
      transcode: null,
      quality: (QUALITIES as string[]).includes(deps.store.get('quality') ?? '')
        ? (deps.store.get('quality') as Quality)
        : 'auto',
      tracks: null,
      audioTrack: 0,
      subtitle: null,
      cues: [],
      subtitleLoading: false,
      audioDelay: 0,
      filmSound: filmSoundFrom(
        deps.store.get('even') ?? (deps.evensByItself ? 'on' : null),
        deps.store.get('voices'),
      ),
      subtitleDelay: 0,
      watchedKey: null,
      stillWatching: false,
      autoplayNext: true,
      level: null,
      trackAnalysis: null,
      transitionPlan: null,
      resumed: null,
      resumeAsk: null,
      room: false,
      endless: null,
    };
    this.evenPicked = deps.store.get('even') !== null;
    this.bindMediaSession();
  }

  // ── state ────────────────────────────────────────────────────────────

  getState = (): PlayerState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private set(patch: Partial<PlayerState>) {
    this.state = { ...this.state, ...patch };
    // stopped or ended, whatever the reason: the next song isn't on its way
    if (patch.status === 'paused' || patch.status === 'ended' || patch.status === 'error')
      this.dropBridge();
    for (const l of this.listeners) l();
  }

  /** the element for a kind, made the first time it's needed */
  element(kind: MediaKind): HTMLMediaElement {
    let el = this.media[kind];
    if (!el) {
      el = this.deps.createMedia(kind);
      el.preload = 'auto';
      this.bind(el, kind);
      this.media[kind] = el;
    }
    return el;
  }

  private active(): HTMLMediaElement | null {
    return this.state.kind ? this.element(this.state.kind) : null;
  }

  // ── queue commands ───────────────────────────────────────────────────

  /** told before another queue starts, a room takes over, or what's next is cleared (dj.ts) */
  onQueue: (() => void) | null = null;

  /** play these, from ``start`` (a whole album, a season, one movie) */
  playItems(items: PlayItem[], start = 0, options: PlayOptions = {}) {
    if (this.taken({ kind: 'play', items, start })) return;
    this.chosen();
    this.saveNow();
    this.onQueue?.();
    const queue = Q.play(this.state.queue, items, start);
    this.set({ queue: { ...queue, source: options.source ?? null } });
    void this.load(options);
  }

  playNext(items: PlayItem[]) {
    if (this.taken({ kind: 'add', items, next: true })) return;
    const empty = !this.state.item;
    const next = items.map((x) => ({ ...x, next: true }));
    this.set({ queue: Q.playNext(this.state.queue, next) });
    if (empty) void this.load();
  }

  /** the playing item stays; these replace what was queued after it */
  replaceUpcoming(items: PlayItem[]) {
    if (this.taken({ kind: 'add', items, next: false })) return;
    const empty = !this.state.item;
    this.set({ queue: Q.replaceUpcoming(this.state.queue, items) });
    if (empty) void this.load();
  }

  append(items: PlayItem[]) {
    if (this.taken({ kind: 'add', items, next: false })) return;
    const empty = !this.state.item;
    this.set({ queue: Q.append(this.state.queue, items) });
    if (empty) void this.load();
  }

  jump(index: number) {
    const item = this.state.queue.items[index];
    if (item && this.taken({ kind: 'jump', item })) return;
    this.saveNow();
    this.set({ queue: Q.goTo(this.state.queue, index) });
    void this.load({ live: this.state.live });
  }

  next() {
    if (this.taken({ kind: 'next' })) return;
    this.chosen();
    const to = Q.nextIndex(this.state.queue, false);
    if (to !== null) this.jump(to);
  }

  /** a few seconds in, previous restarts the item; at its start, it goes back */
  previous() {
    if (this.taken({ kind: 'previous' })) return;
    if (this.state.position > 3 && !this.isLongForm()) {
      this.seek(0);
      return;
    }
    const to = Q.previousIndex(this.state.queue);
    if (to === null) this.seek(0);
    else this.jump(to);
  }

  /** take a row out; what puts it back, or null when a room does it */
  remove(index: number): (() => void) | null {
    const was = this.state.queue;
    const item = was.items[index];
    if (!item || this.taken({ kind: 'remove', item })) return null;
    this.set({ queue: Q.remove(was, index) });
    return () => this.set({ queue: Q.putBack(this.state.queue, item, was) });
  }

  /** nothing after what plays; what brings it back. not in a room: its songs
   *  are everybody's */
  clearUpcoming(): (() => void) | null {
    if (this.room) return null;
    const was = this.state.queue;
    this.onQueue?.();
    this.set({ queue: Q.clearUpcoming(was) });
    return () => this.queueBack(was);
  }

  /** the queue's order as it was before a clear or a flow */
  queueBack(was: Queue) {
    this.set({ queue: Q.backTo(this.state.queue, was) });
    this.lastAnalysisKey = null;
    this.refreshTransitionPlan();
  }

  move(from: number, to: number) {
    const { items } = this.state.queue;
    const before = items[to > from ? to + 1 : to] ?? null;
    if (items[from] && this.taken({ kind: 'move', item: items[from], before })) return;
    this.set({ queue: Q.move(this.state.queue, from, to) });
  }

  setRepeat(repeat: RepeatMode) {
    if (this.taken({ kind: 'order' })) return;
    this.set({ queue: Q.setRepeat(this.state.queue, repeat) });
    const el = this.active();
    if (el) this.checkEndless(el);
  }

  cycleRepeat() {
    const next = Q.REPEAT_CYCLE[this.state.queue.repeat];
    const songs = this.state.item?.type === 'track' && !!this.deps.endless;
    this.setRepeat(next === 'endless' && !songs ? Q.REPEAT_CYCLE[next] : next);
  }

  // ── endless: a song goes on by jumping about in itself ───────────────

  private endless: { token: number; sound: EndlessSound | null } | null = null;

  /** the song's sound, while it comes from memory and not from the element */
  private get fromMemory(): EndlessSound | null {
    const sound = this.endless?.sound;
    return sound?.playing ? sound : null;
  }

  /** how the endless song is going; null while it isn't one. a paused one
   *  comes from the element, so it stands where that stands */
  endlessNow(): EndlessNow | null {
    const sound = this.endless?.sound;
    if (!sound) return null;
    return sound.playing ? sound.now() : { ...sound.now(), at: this.active()?.currentTime ?? 0 };
  }

  private wantsEndless() {
    const { queue, item, rate, sleep } = this.state;
    if (queue.repeat !== 'endless' || item?.type !== 'track') return false;
    // at another speed, or to stop at the song's end, the element plays it
    return rate === 1 && !(sleep && 'endOfItem' in sleep);
  }

  private checkEndless(el: HTMLMediaElement) {
    if (!this.deps.endless || !this.wantsEndless()) {
      this.handBack(el, true);
      this.closeEndless();
      return;
    }
    if (this.endless?.token !== this.loadToken) {
      this.closeEndless();
      this.findEndless(this.state.item!, el);
      return;
    }
    const { sound } = this.endless;
    if (!sound || sound.playing || el.paused) return;
    if (this.state.status !== 'playing' || this.state.phase !== null) return;
    this.tuneEndless(this.state.volume, this.state.muted, sound);
    sound.begin(el.currentTime);
  }

  private findEndless(item: PlayItem, el: HTMLMediaElement) {
    const mine: { token: number; sound: EndlessSound | null } = {
      token: this.loadToken,
      sound: null,
    };
    this.endless = mine;
    this.set({ endless: 'finding' });
    const wanted = () =>
      this.endless === mine && mine.token === this.loadToken && this.wantsEndless();
    const landed = (at: number) => {
      el.currentTime = at;
    };
    void this.deps.endless!({ item, el, landed, wanted })
      .catch(() => null)
      .then((sound) => {
        if (wanted()) {
          mine.sound = sound;
          this.set({ endless: sound ? 'on' : 'cannot' });
          return;
        }
        // asked for again later: looked for again
        if (this.endless === mine) this.closeEndless();
      });
  }

  /** the element is heard again, from where the song was */
  private handBack(el: HTMLMediaElement, soft = false) {
    const sound = this.fromMemory;
    if (!sound) return;
    const at = sound.end(soft);
    // it plays on beside the sound, a blink off at most; moving it would be a gap
    if (!soft || Math.abs(el.currentTime - at) > 0.15) el.currentTime = at;
  }

  private closeEndless() {
    this.endless?.sound?.end();
    this.endless = null;
    if (this.state.endless) this.set({ endless: null });
  }

  private tuneEndless(v: number, muted: boolean, sound = this.fromMemory) {
    const el = this.active();
    if (el) sound?.volume(muted ? 0 : this.elementVolume(el, v));
  }

  toggleShuffle() {
    if (this.taken({ kind: 'order' })) return;
    this.set({ queue: Q.setShuffle(this.state.queue, !this.state.queue.shuffle, this.deps.now()) });
  }

  // ── listening together: the room has the last word ───────────────────

  private room: ((act: RoomAct) => boolean) | null = null;
  private byRoom = false;

  private taken(act: RoomAct): boolean {
    return !this.byRoom && !!this.room && this.room(act);
  }

  /** the room's own hand on the player: nothing it does here is asked about */
  asRoom<T>(run: () => T): T {
    const was = this.byRoom;
    this.byRoom = true;
    try {
      return run();
    } finally {
      this.byRoom = was;
    }
  }

  /**
   * a room is joined: from now on ``take`` hears what's done here first, and
   * what it answers with true isn't done here. null: the player is yours
   * again, with the songs you may play
   */
  setRoom(take: ((act: RoomAct) => boolean) | null) {
    this.room = take;
    this.onQueue?.();
    this.nudge(1);
    const { queue } = this.state;
    if (take) {
      this.set({ room: true, queue: { ...queue, repeat: 'off', shuffle: false, source: null } });
      return;
    }
    const items = queue.items.filter((x) => !x.barred);
    const now = this.state.item;
    this.set({
      room: false,
      queue: { ...queue, items, index: Math.max(0, now ? items.indexOf(now) : 0) },
    });
    if (now?.barred || !items.length) this.stop({ save: false });
  }

  /** the room's queue as it is now, at ``index``. what plays goes on when it's
   *  the same song; it doesn't start anything */
  roomQueue(items: PlayItem[], index: number) {
    const now = this.state.item;
    const same = items[index];
    const kept = !!now && !!same && now.type === same.type && now.id === same.id;
    // one that plays and is the room's song is that song from here on
    const item = kept ? same : now;
    this.set({
      item,
      queue: { items, index, repeat: 'off', shuffle: false, unshuffled: null, source: null },
    });
    this.lastAnalysisKey = null;
  }

  /** the room's song at ``index``, from ``at``. one this profile may not hear
   *  is shown and stays quiet */
  roomSong(index: number, at: number, play = true) {
    this.nudge(1);
    this.saveNow();
    const queue = Q.goTo(this.state.queue, index);
    const item = Q.current(queue);
    if (!item?.barred) {
      this.set({ queue });
      void this.load({ startAt: at, paused: !play });
      return;
    }
    this.loadToken++;
    this.dropBridge();
    for (const el of Object.values(this.media)) el?.pause();
    this.playable = null;
    this.set({
      queue,
      item,
      kind: 'audio',
      status: 'ended',
      phase: null,
      error: null,
      position: 0,
      duration: item.duration ?? 0,
      source: null,
      trackAnalysis: null,
      transitionPlan: null,
    });
  }

  /** where it is this moment: the state's position moves a few times a second */
  place(): number {
    const el = this.active();
    return this.playable && el && this.state.parts.length < 2
      ? this.streamOffset + (this.pendingSeek ?? el.currentTime)
      : this.state.position;
  }

  /** a touch faster or slower, until it's where the room is. never saved */
  nudge(rate: number) {
    const el = this.active();
    if (el && this.state.kind === 'audio' && el.playbackRate !== rate * this.state.rate)
      el.playbackRate = rate * this.state.rate;
  }

  // ── transport commands ───────────────────────────────────────────────

  toggle() {
    if (this.state.status === 'playing' || this.state.status === 'buffering') this.pause();
    else this.resume();
  }

  pause() {
    if (this.taken({ kind: 'pause' })) return;
    const el = this.active();
    if (!el) return;
    el.pause();
    // the song before, still fading out, stops with it
    this.cancelCrossfade?.();
    this.cancelCrossfade = null;
    this.handBack(el);
  }

  resume() {
    if (this.taken({ kind: 'resume' })) return;
    const el = this.active();
    if (!el) return;
    if (this.state.status === 'ended') {
      this.seek(0);
    }
    void el.play().catch(() => this.set({ status: 'paused' }));
  }

  /** a stream made from the spot asked for on. one in pieces has the whole
   *  film in its list, and is gone through like a file */
  private madeAsItPlays(): boolean {
    return !!this.playable?.transcode && !comesInPieces(this.playable.url);
  }

  /** seconds on the item's clock; a book may move to another part */
  seek(to: number) {
    const el = this.active();
    if (!el || !this.state.item) return;
    // still loading: there's no source yet, and the element holds the last item's
    if (!this.playable || this.state.status === 'loading') return;
    if (this.taken({ kind: 'seek', to })) return;
    this.fromMemory?.end();
    this.dropBridge();
    const target = Math.max(0, Math.min(to, this.state.duration || to));
    const { index, offset } = locate(this.state.parts, target);
    if (this.madeAsItPlays()) {
      this.dropRestart();
      // a converted stream seeks inside what's arrived; past it, a new one starts there
      const inside = target >= this.streamOffset && target <= this.state.buffered;
      if (inside) el.currentTime = target - this.streamOffset;
      else {
        // past it: a new stream. held arrow keys send a burst of these, and each
        // one started a transcode on the server; only the settled one does now
        const play = !el.paused;
        this.awaited = true;
        this.asked = target;
        this.pendingRestart = setTimeout(() => {
          this.pendingRestart = null;
          void this.loadPart(0, target, play);
        }, RESTART_SETTLE_MS);
      }
    } else if (this.state.parts.length > 1 && index !== this.partIndex) {
      void this.loadPart(index, offset, !el.paused);
    } else {
      el.currentTime = offset;
    }
    this.set({ position: target });
    if (!el.paused) this.setPhase('seeking');
  }

  skip(delta: number) {
    const at = this.state.position;
    // a copied picture begins at the keyframe before the asked spot, up to ten
    // seconds early: counted from there, the next skip of ten went nowhere
    const { asked } = this;
    const from = asked !== null && asked > at && asked - at <= KEYFRAME_GAP ? asked : at;
    this.seek(from + delta);
  }

  /**
   * back to the top of what's playing: the same item, tracks, subtitle and
   * audio sync. the place it was at is held, so a start over you walk away
   * from doesn't wipe continue watching (resume.ts HOLD_COMMIT)
   */
  startOver() {
    const { item, live, status } = this.state;
    if (!item || live || !this.isLongForm(item) || status === 'error') return;
    this.chosen();
    this.saveNow();
    const key = itemKey(item);
    const at = Math.max(
      this.hold?.key === key ? this.hold.at : 0,
      this.state.resumed?.key === key ? this.state.resumed.at : 0,
      this.lastSaved,
      this.state.position,
    );
    if (at > RESUME_MIN) this.hold = { key, at };
    this.set({ resumed: null });
    // still opening: there's nothing to seek in yet, so open it again from the top
    if (!this.playable || status === 'loading') {
      void this.load({ startAt: 0, keepTracks: true });
      return;
    }
    this.seek(0);
  }

  /** the "Resumed at" chip went away on its own */
  dismissResumed() {
    if (this.state.resumed) this.set({ resumed: null });
  }

  /** the resume or start over sheet's answer */
  answerResume(choice: 'resume' | 'start') {
    this.answerPending(choice);
  }

  private pendingAnswer: ((choice: 'resume' | 'start') => void) | null = null;
  /** started over: where it was, held until holdReleased (resume.ts) */
  private hold: { key: string; at: number } | null = null;

  private answerPending(choice: 'resume' | 'start') {
    const answer = this.pendingAnswer;
    this.pendingAnswer = null;
    answer?.(choice);
  }

  /** the profile asks every time: wait for the sheet */
  private ask(key: string, at: number, auto: boolean): Promise<'resume' | 'start' | 'timeout'> {
    this.setPhase(null);
    this.set({ resumeAsk: auto ? { at, key, auto } : { at, key } });
    return new Promise((done) => {
      let timer: ReturnType<typeof setTimeout> | null = null;
      const finish = (choice: 'resume' | 'start' | 'timeout') => {
        if (timer) clearTimeout(timer);
        this.pendingAnswer = null;
        if (this.state.resumeAsk?.key === key) this.set({ resumeAsk: null });
        done(choice);
      };
      this.pendingAnswer = finish;
      // autoplay: nobody may be watching, so it doesn't stall the run
      if (auto) timer = setTimeout(() => finish('timeout'), ASK_AUTOPLAY_TIMEOUT_MS);
    });
  }

  nextChapter() {
    const to = nextChapterStart(this.state.chapters, this.state.position);
    if (to !== null) this.seek(to);
  }

  previousChapter() {
    this.seek(previousChapterStart(this.state.chapters, this.state.position));
  }

  setVolume(volume: number) {
    const v = clampVolume(volume);
    for (const el of Object.values(this.media)) if (el) this.applyVolume(el, v, false);
    this.tuneEndless(v, this.state.muted);
    this.bridge?.setVolume(this.besideVolume(v));
    this.deps.store.set('volume', String(v));
    this.set({ volume: v });
    // turning it up is turning it on
    if (v > 0 && this.state.muted) this.setMuted(false);
  }

  /** the playing element's analyser (made on first ask, from a click), or null */
  analyser(): AnalyserNode | null {
    const el = this.active();
    return el && this.deps.analyser ? this.deps.analyser(el) : null;
  }

  /** left and right as they're heard, and how far the element is turned down. null: no way to know */
  levels(): { left: AnalyserNode; right: AnalyserNode; volume: number } | null {
    const el = this.active();
    const sides = el && this.deps.sides?.(el);
    return sides ? { ...sides, volume: el.muted ? 1 : el.volume } : null;
  }

  /**
   * an element at ``v``: up to full on the element, past it through the
   * boost, and the item's levelling on its own gain (a glide unless
   * ``instant``). without web audio, levelling turns the element down.
   */
  private applyVolume(el: HTMLMediaElement, v: number, instant = true) {
    let lin = this.levelFor(el);
    let viaGraph = false;
    if (el === this.media.audio) this.deps.equalize?.(el);
    // a level made for even sound is only right together with it
    if (el === this.media.video && !this.shapeFilm(el) && this.state.filmSound.even !== 'off')
      lin = 1;
    if (this.deps.level && (lin !== 1 || this.levelled.has(el))) {
      viaGraph = this.deps.level(el, lin, instant);
      if (viaGraph) this.levelled.add(el);
    }
    this.elementLevel.set(el, viaGraph ? 1 : Math.min(1, lin));
    el.volume = this.elementVolume(el, v);
    if (v > 1 || this.boosted.has(el)) {
      this.deps.boost?.(el, Math.max(1, v));
      this.boosted.add(el);
    }
  }

  /** even sound and clear voices on a film, without what the converter already did */
  private shapeFilm(el: HTMLMediaElement): boolean {
    const want = this.state.filmSound;
    const made = madeByServer(this.playable?.url);
    return (
      this.deps.shape?.(
        el,
        {
          even: made.even === 'off' ? want.even : 'off',
          voices: want.voices && !made.voices,
        },
        () => {
          if (this.active() === el) this.applyVolume(el, this.state.volume);
        },
      ) ?? true
    );
  }

  private evenPicked = false;

  /** nobody picked even sound here: then it's on by itself, where this browser
   *  does it well. asked again for every film and channel */
  settleEven(url?: string) {
    if (this.evenPicked || !this.deps.evensByItself) return;
    const even = this.deps.evensByItself(url) ? 'on' : 'off';
    if (even !== this.state.filmSound.even)
      this.set({ filmSound: { ...this.state.filmSound, even } });
  }

  /** how films sound on this screen, kept for it. heard at once; where the
   *  converter has a part in it, it goes on at the same spot */
  setFilmSound(next: Partial<FilmSound>) {
    const was = this.state.filmSound;
    const sound = { ...was, ...next };
    if (next.even) {
      this.evenPicked = true;
      this.deps.store.set('even', next.even);
    }
    if (next.voices !== undefined) this.deps.store.set('voices', next.voices ? '1' : '0');
    if (sound.even === was.even && sound.voices === was.voices) return;
    this.set({ filmSound: sound });
    const { item, kind, status, position, live } = this.state;
    const url = this.playable?.url;
    if (!item || kind !== 'video' || !url || status === 'ended' || status === 'error') return;
    const surround = (this.playable?.film_sound?.channels ?? 2) > 2;
    const converter = comesInPieces(url) || madeByServer(url).even !== 'off';
    if (converter || (surround && sound.voices !== was.voices)) {
      const paused = status === 'paused' ? { paused: true } : {};
      void this.load({ startAt: position, live, keepTracks: true, ...paused });
    } else this.updateLevel(false);
  }

  /** the element's own volume for ``v``: levelling's share rides on it without web audio */
  private elementVolume(el: HTMLMediaElement, v = this.state.volume) {
    return Math.min(1, v) * (this.elementLevel.get(el) ?? 1) * this.drowsy;
  }

  /** the sleep timer's share of the volume: 1, until its last half minute */
  private drowsy = 1;

  /** the last half minute before the sleep timer ends gets quieter and quieter.
   *  the volume somebody set stays as it is */
  private fadeToSleep() {
    const { sleep, volume, muted } = this.state;
    const left = sleep && 'until' in sleep ? sleep.until - this.deps.now() : Infinity;
    const share = Math.min(1, Math.max(0, left / SLEEP_FADE_MS));
    // squared: it sounds like it goes down evenly
    if (share ** 2 === this.drowsy) return;
    this.drowsy = share ** 2;
    const el = this.active();
    // a crossfade sets the volume itself, up to what it is by now
    if (el && !this.cancelCrossfade) el.volume = this.elementVolume(el);
    this.tuneEndless(volume, muted);
    this.bridge?.setVolume(this.besideVolume());
  }

  /** the volume of the bridge, which plays beside the element */
  private besideVolume(v = this.state.volume, muted = this.state.muted) {
    return muted ? 0 : Math.min(1, v) * this.drowsy;
  }

  private levelFor(el: HTMLMediaElement) {
    return this.state.kind && this.media[this.state.kind] === el ? this.levelLinear : 1;
  }

  /** the level the song after this one will play at (linear): the gapless
   *  bridge starts it before it's loaded */
  private levelAhead(item: PlayItem, index: number): number {
    if (this.levelPrefs.mode === 'off') return 1;
    const album = inAlbumContext(Q.goTo(this.state.queue, index));
    return dbToLinear(songLevelDb(getCachedTrackLoudness(item.id), this.levelPrefs, album));
  }

  private readonly boosted = new Set<HTMLMediaElement>();
  private readonly levelled = new Set<HTMLMediaElement>();
  private readonly elementLevel = new Map<HTMLMediaElement, number>();

  // ── volume levelling ─────────────────────────────────────────────────

  private levelPrefs: LevelPrefs = DEFAULT_LEVEL_PREFS;
  private levelLinear = 1;
  /** whether the item playing is part of its album, decided once when it loads */
  private albumContext = false;

  /** the profile's levelling settings; what's playing glides to its new level */
  configureLevelling(next: Partial<LevelPrefs>) {
    const prefs = { ...this.levelPrefs, ...next };
    if (JSON.stringify(prefs) === JSON.stringify(this.levelPrefs)) return;
    this.levelPrefs = prefs;
    this.updateLevel(false);
  }

  getLevelPrefs(): LevelPrefs {
    return this.levelPrefs;
  }

  /** work out the playing item's level and put it on its element */
  private updateLevel(instant: boolean) {
    const info = this.computeLevel();
    this.levelLinear = info ? dbToLinear(info.db) : 1;
    if (JSON.stringify(info) !== JSON.stringify(this.state.level)) this.set({ level: info });
    const el = this.state.kind ? this.media[this.state.kind] : undefined;
    if (el) this.applyVolume(el, this.state.volume, instant);
  }

  private computeLevel(): LevelInfo | null {
    const item = this.state.item;
    const loud = this.playable?.loudness ?? null;
    if (!item) return null;
    const prefs = this.levelPrefs;
    if (item.type === 'track') {
      if (prefs.mode === 'off') return null;
      const song = loud as Loudness | null;
      const db = songLevelDb(song, prefs, this.albumContext);
      const albumWanted = prefs.mode === 'album' || (prefs.mode === 'smart' && this.albumContext);
      const hasAlbum = typeof song?.album_gain === 'number';
      const hasTrack = typeof song?.track_gain === 'number';
      const basis: LevelInfo['basis'] =
        !hasAlbum && !hasTrack
          ? 'estimate'
          : (albumWanted && hasAlbum) || (!hasTrack && hasAlbum)
            ? 'album'
            : 'track';
      return { db, basis };
    }
    if (MEDIA_KIND[item.type] === 'video') {
      const film = loud as VideoLoudness | null;
      let db = 0;
      // evened out, it goes where those rules expect it, unless the converter did that
      if (this.state.filmSound.even !== 'off') {
        if (madeByServer(this.playable?.url).even === 'off')
          db = evenLevelDb(film, this.state.audioTrack);
      } else if (item.type !== 'commercial') db = videoLevelDb(film, prefs, this.state.audioTrack);
      return db === 0 ? null : { db, basis: 'video' };
    }
    return null;
  }

  /** audio sync for this video: kept for it, applied at the same spot (through the converter) */
  setAudioDelay(ms: number) {
    const item = this.state.item;
    if (!item || this.state.kind !== 'video') return;
    const delay = Math.max(-10_000, Math.min(10_000, Math.round(ms)));
    if (delay === (this.pick.delay ?? 0)) return;
    // per file: another copy of this title, or another title, keeps its own
    this.deps.store.set(audioDelayKey(item, this.state.source?.fileId ?? null), String(delay));
    this.pick = { ...this.pick, delay };
    this.set({ audioDelay: delay });
    void this.load({ startAt: this.state.position, live: this.state.live, keepTracks: true });
  }

  setMuted(muted: boolean) {
    for (const el of Object.values(this.media)) if (el) el.muted = muted;
    this.tuneEndless(this.state.volume, muted);
    this.bridge?.setVolume(this.besideVolume(this.state.volume, muted));
    this.deps.store.set('muted', muted ? '1' : '0');
    this.set({ muted });
  }

  /** speed, remembered per kind of item (books at 1.5x, films at 1x) */
  setRate(rate: number) {
    const r = Math.min(3, Math.max(0.5, rate));
    const el = this.active();
    if (el) el.playbackRate = r;
    if (this.state.item) this.deps.store.set(`rate:${this.state.item.type}`, String(r));
    this.set({ rate: r });
  }

  private prefs(): TrackPrefs {
    return { audio: this.deps.store.get('audioLang'), subtitle: this.deps.store.get('subLang') };
  }

  /** a pick by hand: with the profile, for the show; in this browser when there's none */
  private rememberPick(
    pick: { audio?: number; subtitle?: string | null },
    key: 'audioLang' | 'subLang',
    language: string | null | undefined,
  ) {
    const item = this.copy ?? this.state.item;
    if (this.deps.saveTrackPick && item) {
      // an older pick of this browser's no longer speaks for every film
      this.deps.store.set(key, '');
      void this.deps.saveTrackPick(item, pick).catch(() => {
        if (language) this.deps.store.set(key, language);
      });
    } else if (language) {
      this.deps.store.set(key, language);
    }
  }

  /** another audio track: through the converter (a browser plays the first only), same spot */
  setAudioTrack(index: number) {
    const track = this.state.tracks?.audio.find((t) => t.index === index);
    if (!track || index === this.state.audioTrack) return;
    this.rememberPick({ audio: index }, 'audioLang', track.language);
    this.pick = { ...this.pick, audio: index };
    this.set({ audioTrack: index });
    void this.load({ startAt: this.state.position, live: this.state.live, keepTracks: true });
  }

  /** a subtitle, or none: text is drawn by the player, pictures by the converter */
  setSubtitle(id: string | null) {
    const subs = this.state.tracks?.subtitles ?? [];
    const pick = id ? subs.find((s) => s.id === id) : null;
    if (id && !pick) return;
    this.rememberPick(
      { subtitle: pick?.id ?? null },
      'subLang',
      pick ? (pick.language ?? 'off') : 'off',
    );
    const burn = pick?.kind === 'image' && !pick.external ? Number(pick.id.slice(1)) : null;
    const reload = burn !== this.pick.burn;
    this.pick = { ...this.pick, burn };
    this.set({ subtitle: pick?.id ?? null, cues: [] });
    const saved = this.delayFor(pick?.id ?? null);
    if (saved !== null) this.set({ subtitleDelay: saved });
    if (reload)
      void this.load({ startAt: this.state.position, live: this.state.live, keepTracks: true });
    if (pick?.kind === 'text') void this.loadCues(pick.id);
  }

  private async loadCues(id: string) {
    const item = this.state.item;
    if (!item) return;
    const copy = this.copy ?? item;
    const current = () => this.state.item === item && (this.copy ?? item) === copy;
    this.set({ subtitleLoading: true });
    try {
      const cues = parseVtt(await this.deps.subtitle(copy, id));
      if (current() && this.state.subtitle === id) this.set({ cues });
    } catch {
      if (current() && this.state.subtitle === id) this.set({ subtitle: null, cues: [] });
    } finally {
      if (current()) this.set({ subtitleLoading: false });
    }
  }

  /**
   * subtitle sync: the player draws them, so it's only a shift of its own
   * clock. saved on the server per subtitle file and profile (the app and
   * every browser get it), with the title's browser copy as a fallback
   */
  setSubtitleDelay(ms: number) {
    const item = this.state.item;
    if (!item) return;
    const delay = Math.max(-30_000, Math.min(30_000, Math.round(ms)));
    this.deps.store.set(`subdelay:${item.type}:${item.id}`, String(delay));
    this.set({ subtitleDelay: delay });
    const sub = this.state.subtitle;
    const track = this.state.tracks?.subtitles.find((t) => t.id === sub);
    if (track) track.delay_ms = delay;
    if (sub && this.deps.saveSubtitleDelay) {
      if (this.delaySave) clearTimeout(this.delaySave);
      const save = this.deps.saveSubtitleDelay;
      const copy = this.copy ?? item;
      // a run of nudges is one save
      this.delaySave = setTimeout(() => {
        this.delaySave = null;
        void save(copy, sub, delay).catch(() => undefined);
      }, 600);
    }
  }

  private delaySave: ReturnType<typeof setTimeout> | null = null;
  /** a converted stream's restart waiting for a burst of seeks to settle */
  private pendingRestart: ReturnType<typeof setTimeout> | null = null;
  /**
   * the restart is on its way and the old stream plays until it's there. its time
   * isn't the film's any more: it took the place back, and a second skip was lost
   */
  private awaited = false;
  /** the spot the converted stream was last asked for */
  private asked: number | null = null;

  /** a newer seek, another item or stop: the restart that was on its way isn't wanted */
  private dropRestart() {
    if (this.pendingRestart) clearTimeout(this.pendingRestart);
    this.pendingRestart = null;
    if (this.awaited) this.partSeq++;
    this.awaited = false;
    this.asked = null;
  }

  /** the delay saved for this subtitle file, when the server has one */
  private delayFor(id: string | null): number | null {
    const t = id ? this.state.tracks?.subtitles.find((x) => x.id === id) : null;
    return t && typeof t.delay_ms === 'number' ? t.delay_ms : null;
  }

  /**
   * read the tracks again (a subtitle was just downloaded beside the file).
   * ``language``: switch to the newest subtitle file in it
   */
  async refreshTracks(language?: string) {
    const item = this.state.item;
    if (!item || this.state.kind !== 'video') return;
    const copy = this.copy ?? item;
    const tracks = await this.deps.tracks(copy).catch(() => null);
    if (!tracks || this.state.item !== item || (this.copy ?? item) !== copy) return;
    this.set({ tracks });
    if (language) {
      const fresh = tracks.subtitles.filter((t) => t.external && t.language === language).at(-1);
      if (fresh) this.setSubtitle(fresh.id);
    }
  }

  /** these are the tracks of what plays, and what to start with among them */
  private takeTracks(tracks: Tracks, copy: PlayItem) {
    this.copy = copy;
    const { audio, subtitle } = startWith(tracks, this.prefs(), !this.deps.saveTrackPick);
    const sub = tracks.subtitles.find((t) => t.id === subtitle);
    this.pick = {
      ...this.pick,
      audio,
      burn: sub?.kind === 'image' && !sub.external ? Number(sub.id.slice(1)) : null,
    };
    this.set({ tracks, audioTrack: audio, subtitle, cues: [] });
    const saved = this.delayFor(subtitle);
    if (saved !== null) this.set({ subtitleDelay: saved });
    if (sub?.kind === 'text') void this.loadCues(sub.id);
  }

  /** the pick, with auto's stall cap while it lasts (10 minutes) */
  private capped(): TrackPick {
    const { filmSound: sound } = this.state;
    if (sound.even === 'off' && !sound.voices) return this.cappedPick();
    return { ...this.cappedPick(), sound };
  }

  private cappedPick(): TrackPick {
    if (this.state.quality !== 'auto') return this.pick;
    const said =
      this.fourK && this.fourK.for === this.state.item?.id ? this.fourK.answer : undefined;
    const pick = said ? { ...this.pick, confirm4k: said } : this.pick;
    const cap =
      this.autoCap && this.autoCap.until > this.deps.now() ? this.autoCap.rung : undefined;
    if (!cap) return pick;
    const pin =
      this.autoPin && this.autoPin.for === this.state.item?.id
        ? { item: this.autoPin.item, part: this.autoPin.part }
        : undefined;
    return pin ? { ...pick, cap, pin } : { ...pick, cap };
  }

  /** auto quality: a second real stall within a minute steps one rung down
   *  and carries on at the same spot. the cap lasts ten minutes, so the
   *  next video starts there too */
  private stalled() {
    if (this.state.quality !== 'auto' || this.state.kind !== 'video' || !this.state.item) return;
    const now = this.deps.now();
    this.stalls = [...this.stalls.filter((t) => now - t < 60_000), now];
    if (this.stalls.length < 2) return;
    const item = this.state.item;
    const said = this.fourK && this.fourK.for === item.id ? this.fourK : null;
    // a 4K file played as it is, and the server won't convert it (the
    // admin's never): stepping down would only reload the same file
    if (said?.answer === 'original' && !said.canConvert) return;
    const auto = this.playable?.auto;
    const height = auto?.height ?? 1080;
    // the rung playing now; a file taller than every rung (4K played as it
    // is) is above them all, so its first step is the top rung
    const playingRung =
      this.autoCap && this.autoCap.until > now
        ? this.autoCap.rung
        : auto && auto.quality !== 'original'
          ? auto.quality
          : height > 1080 + 40
            ? null
            : (RUNGS.find((r) => parseInt(r, 10) <= height + 40) ?? '1080p');
    const at = playingRung ? RUNGS.indexOf(playingRung as (typeof RUNGS)[number]) : -1;
    const lower = RUNGS[Math.min(RUNGS.length - 1, at + 1)];
    if (lower === playingRung) return;
    this.stalls = [];
    this.autoCap = { rung: lower, until: now + 600_000 };
    // "play the original" isn't working: converting at the cap is what's left
    if (said?.answer === 'original') this.fourK = { ...said, answer: 'convert' };
    // keep the copy that was playing: it converts down on the fly
    // (a movie's or episode's part is its file id)
    const playingFile = auto?.file_id ?? this.playable?.file_id;
    const kind = this.state.item.type;
    this.autoPin =
      playingFile != null && (kind === 'movie' || kind === 'episode')
        ? {
            for: this.state.item.id,
            item: String(auto?.item_id ?? this.state.item.id),
            part: String(playingFile),
          }
        : null;
    void this.load({ startAt: this.state.position, live: this.state.live, keepTracks: true });
  }

  /** the video quality: kept on this device, applied now at the same spot */
  setQuality(quality: Quality) {
    if (quality === this.state.quality) return;
    this.deps.store.set('quality', quality);
    this.set({ quality });
    if (this.state.kind === 'video' && this.state.item)
      void this.load({ startAt: this.state.position, live: this.state.live, keepTracks: true });
  }

  /** stop after ``minutes``, or at the end of this item (null: off) */
  setSleep(minutes: number | 'end' | null) {
    this.set({
      sleep:
        minutes === null
          ? null
          : minutes === 'end'
            ? { endOfItem: true }
            : { until: this.deps.now() + minutes * 60_000 },
    });
    this.fadeToSleep();
  }

  /** everything off: save where it was, empty the queue */
  stop(options: { save?: boolean } = {}) {
    this.taken({ kind: 'stop' });
    if (options.save !== false) this.saveNow();
    this.loadToken++;
    this.dropRestart();
    this.closeEndless();
    this.cancelCrossfade?.();
    this.cancelCrossfade = null;
    this.dropBridge();
    for (const el of Object.values(this.media)) {
      if (!el) continue;
      el.pause();
      el.removeAttribute('src');
      el.load();
    }
    this.stopSaving();
    this.playable = null;
    this.set({
      queue: Q.EMPTY_QUEUE,
      item: null,
      kind: null,
      status: 'idle',
      stillWatching: false,
      error: null,
      position: 0,
      duration: 0,
      buffered: 0,
      parts: [],
      chapters: [],
      verdict: null,
      sleep: null,
      live: false,
      phase: null,
      phaseSince: 0,
      source: null,
      transcode: null,
      tracks: null,
      audioTrack: 0,
      subtitle: null,
      cues: [],
      subtitleLoading: false,
      resumed: null,
      trackAnalysis: null,
      transitionPlan: null,
    });
    this.hold = null;
    this.answerPending('resume');
  }

  private setPhase(phase: Phase) {
    if (phase !== this.state.phase) this.set({ phase, phaseSince: this.deps.now() });
  }

  // ── loading ──────────────────────────────────────────────────────────

  private isLongForm(item = this.state.item) {
    return !!item && LONG_FORM.has(item.type);
  }

  private rateFor(type: ItemType): number {
    const saved = Number(this.deps.store.get(`rate:${type}`));
    return Number.isFinite(saved) && saved >= 0.5 && saved <= 3 ? saved : 1;
  }

  private async load(options: PlayOptions = {}) {
    const item = Q.current(this.state.queue);
    const token = ++this.loadToken;
    this.dropRestart();
    this.closeEndless();
    if (!item) {
      this.stop();
      return;
    }
    const kind = MEDIA_KIND[item.type];
    // a bridge is only for the song it leads into, coming on by itself
    if (options.auto && this.bridge?.id === item.id) this.bridge.lead();
    else this.dropBridge();
    // the item that was playing keeps where it got to
    if (!options.keepTracks) this.saveNow();
    this.stopSaving();
    // everything stops while the next one loads: one thing plays at a time,
    // and the old file must not keep playing (and ending, and saving) under
    // the new item's name. a crossfade's tail plays on its own clone
    for (const el of Object.values(this.media)) el?.pause();
    this.playable = null;
    this.lastSaved = -1;
    // a sheet still asking about the last item: that load is over
    this.answerPending('resume');
    // the same item again keeps its start over (and its chip); anything else starts clean
    if (!options.keepTracks) this.hold = null;
    this.set({
      ...(options.keepTracks ? {} : { resumed: null }),
      resumeAsk: null,
      item,
      kind,
      status: 'loading',
      error: null,
      position: options.startAt ?? 0,
      // the same item again (a track or quality change): its length is still its length
      duration: item.duration ?? (options.keepTracks ? this.state.duration : 0),
      buffered: 0,
      parts: [],
      chapters: [],
      verdict: null,
      live: !!options.live,
      source: null,
      transcode: null,
      ...(options.keepTracks
        ? {}
        : { tracks: null, audioTrack: 0, subtitle: null, cues: [], subtitleLoading: false }),
      rate: this.isLongForm(item) ? this.rateFor(item.type) : 1,
      // a new play of the same title can count as watched again
      ...(options.keepTracks ? {} : { watchedKey: null }),
    });
    // a new play is a new listen (the same song again counts again)
    if (!options.keepTracks)
      this.listen = { run: this.listen.run + 1, logged: false, counted: false, id: null };
    this.setPhase('locating');
    const key = `${item.type}:${item.id}:${item.part ?? ''}`;
    if (!options.keepTracks || this.tracksFor !== key) {
      // the copy asked for is known now; the default copy only once the server answers (below)
      const saved = Number(this.deps.store.get(audioDelayKey(item, null))) || 0;
      this.pick = { audio: 0, burn: null, delay: kind === 'video' ? saved : 0 };
      this.tracksFor = null;
      this.copy = null;
      this.set({
        audioDelay: this.pick.delay ?? 0,
        subtitleDelay: Number(this.deps.store.get(`subdelay:${item.type}:${item.id}`)) || 0,
      });
    }
    // a video's tracks first: the saved language picks which audio to ask for
    if (kind === 'video' && this.tracksFor !== key) {
      const tracks = await this.deps.tracks(item).catch(() => null);
      if (token !== this.loadToken) return;
      this.tracksFor = key;
      if (tracks) this.takeTracks(tracks, item);
    }
    if (kind === 'video') this.settleEven();
    let playable: Playable;
    let saved: SavedPosition | null = null;
    try {
      [playable, saved] = await Promise.all([
        this.deps.playable(item, this.state.quality, this.capped()),
        options.startAt !== undefined || options.live || !this.isLongForm(item)
          ? Promise.resolve(null)
          : this.deps.progress(item).catch(() => null),
      ]);
    } catch (error) {
      if (token !== this.loadToken) return;
      if (this.canPass(item) && this.passOver(item, false)) return;
      const timedOut = error instanceof Error && error.name === 'TimeoutError';
      this.set({
        status: 'error',
        phase: null,
        error: timedOut
          ? "The drive this is on didn't answer in time. Try again in a moment, it may still be waking up."
          : error instanceof Error
            ? error.message
            : String(error),
      });
      return;
    }
    if (token !== this.loadToken) return;
    // the server picked the copy: its own languages and subtitles, and its own
    // audio sync. ask again when that changes what was asked for
    if (kind === 'video' && playable.file_id != null && !item.part) {
      const asked = this.pick;
      const copy: PlayItem = {
        ...item,
        id: String(playable.auto?.item_id ?? item.id),
        part: String(playable.file_id),
      };
      const read = this.state.tracks?.file_id;
      if (read != null && read !== playable.file_id) {
        const tracks = await this.deps.tracks(copy).catch(() => null);
        if (token !== this.loadToken) return;
        if (tracks) this.takeTracks(tracks, copy);
      }
      const own = Number(this.deps.store.get(audioDelayKey(item, playable.file_id))) || 0;
      if (own !== (this.pick.delay ?? 0)) {
        this.pick = { ...this.pick, delay: own };
        this.set({ audioDelay: own });
      }
      if (
        own !== (asked.delay ?? 0) ||
        this.pick.audio !== asked.audio ||
        this.pick.burn !== asked.burn
      ) {
        try {
          playable = await this.deps.playable(item, this.state.quality, {
            ...this.capped(),
            pin: { item: copy.id, part: String(playable.file_id) },
            ...(playable.fourK ? { confirm4k: playable.fourK.answer } : {}),
          });
        } catch (error) {
          if (token !== this.loadToken) return;
          this.set({
            status: 'error',
            phase: null,
            error: error instanceof Error ? error.message : String(error),
          });
          return;
        }
        if (token !== this.loadToken) return;
      }
    }
    if (playable.verdict?.verdict === 'no' && !playable.transcode) {
      // can't play as it is, and the server can't convert it: say so, never a silent picture
      this.set({
        status: 'error',
        phase: null,
        verdict: playable.verdict,
        error:
          playable.transcode_unavailable ??
          "This file's format can't play in a browser. Pick another version.",
      });
      return;
    }
    const itemAt = itemKey(item);
    const point = saved ? resumePoint(saved.position, saved.finished) : null;
    let start = options.startAt ?? 0;
    let chip = false;
    if (options.startAt === undefined && point !== null) {
      let choice: 'resume' | 'start' = options.from === 'start' ? 'start' : 'resume';
      if (!options.from && this.prefsAuto.askResume) {
        const answer = await this.ask(itemAt, point, !!options.auto);
        if (token !== this.loadToken) return;
        // nobody answered the autoplay ask: it resumed, so the chip offers the start
        chip = answer === 'timeout';
        choice = answer === 'start' ? 'start' : 'resume';
      } else chip = choice === 'resume';
      if (choice === 'start') this.hold = { key: itemAt, at: point };
      else start = point;
    }
    this.playable = playable;
    if (kind === 'video') this.settleEven(playable.url);
    // the 4K answer this play went with, kept for this item's reloads
    if (playable.fourK) {
      const was = this.fourK && this.fourK.for === item.id ? this.fourK : null;
      this.fourK = {
        for: item.id,
        answer: playable.fourK.answer,
        canConvert: playable.fourK.canConvert ?? was?.canConvert ?? true,
      };
    } else if (this.fourK && this.fourK.for !== item.id) this.fourK = null;
    // levelling: album or track decided now, for the whole song (a queue
    // edit mid-song never makes it jump); put on before a sound plays
    this.albumContext = item.type === 'track' && inAlbumContext(this.state.queue);
    {
      const info = this.computeLevel();
      this.levelLinear = info ? dbToLinear(info.db) : 1;
      this.set({ level: info });
    }
    const parts = playable.parts?.length
      ? playable.parts
      : [{ index: 0, start: 0, duration: playable.duration ?? 0 }];
    const duration =
      playable.duration ?? item.duration ?? (options.keepTracks ? this.state.duration : 0);
    this.set({
      ...(chip && showsChip(start)
        ? { resumed: { at: start, key: itemAt, since: this.deps.now() } }
        : {}),
      parts: playable.parts ?? [],
      // a book's chapters come with it; a video's are read off the file with its tracks
      chapters: playable.chapters?.length
        ? playable.chapters
        : kind === 'video'
          ? (this.state.tracks?.chapters ?? [])
          : [],
      verdict: playable.verdict ?? null,
      duration,
      position: start,
      source: {
        via: playable.via ?? 'disk',
        clip: playable.clip,
        service: playable.service,
        tookMs: playable.took_ms ?? null,
        fileId: playable.file_id ?? null,
        file: playable.file ?? null,
        mime: playable.mime ?? null,
        converted: playable.converted ?? null,
        smaller: playable.smaller ?? null,
        audio: playable.audio ?? null,
        quality: playable.quality ?? null,
      },
      transcode: playable.transcode ?? null,
    });
    this.setPhase(start > 0 ? 'resuming' : 'opening');
    const at = locate(parts, start);
    await this.loadPart(at.index, at.offset, !options.paused, token);
    if (options.paused && token === this.loadToken) this.set({ status: 'paused', phase: null });
    this.setMediaSessionMetadata(item);
  }

  /** point the element at one part (the whole item, for most things) */
  private async loadPart(index: number, offset: number, autoplay: boolean, token = this.loadToken) {
    const item = this.state.item;
    const playable = this.playable;
    if (!item || !playable || !this.state.kind) return;
    const el = this.element(this.state.kind);
    this.partIndex = index;
    const multi = (playable.parts?.length ?? 0) > 1;
    const seq = ++this.partSeq;
    this.applyVolume(el, this.state.volume);
    el.muted = this.state.muted;
    if (playable.transcode && this.madeAsItPlays()) {
      // the converted stream is made from ``offset`` on: its 0 is that far in.
      // copied video can only start at a keyframe: ask where, start exactly there
      let start = offset;
      let seek = offset;
      if (offset > 0 && playable.transcode.video === 'copy') {
        try {
          ({ start, seek } = await this.deps.transcodeStart(playable.url, offset));
        } catch {
          /* unanswered: start where asked; the clock may be off by a keyframe */
        }
        if (token !== this.loadToken || seq !== this.partSeq) return;
      }
      this.armedToken = token;
      this.streamOffset = start;
      this.awaited = false;
      this.pendingSeek = null;
      el.src = withParam(playable.url, 't', seek > 0 ? seek.toFixed(2) : null);
    } else {
      this.armedToken = token;
      this.streamOffset = 0;
      const src = multi ? withPart(playable.url, index) : playable.url;
      // one that failed is asked for again, also at the same address
      if (el.getAttribute('src') !== src || el.error) {
        el.src = src;
        this.pendingSeek = offset > 0 ? offset : null;
      } else {
        el.currentTime = offset;
      }
    }
    el.playbackRate = this.state.rate;
    if (!autoplay) return;
    try {
      await el.play();
    } catch {
      // the browser wants a click first (autoplay rules): it waits, paused
      if (token === this.loadToken) this.set({ status: 'paused' });
    }
  }

  // ── the element's own events ─────────────────────────────────────────

  private bind(el: HTMLMediaElement, kind: MediaKind) {
    // this element's kind is playing, and its src is the current load's
    const mine = () => this.state.kind === kind && this.armedToken === this.loadToken;
    el.addEventListener('loadedmetadata', () => {
      if (!mine()) return;
      if (this.pendingSeek !== null) {
        el.currentTime = this.pendingSeek;
        this.pendingSeek = null;
      }
      el.playbackRate = this.state.rate;
      // the file's own length beats a listed runtime (a cut without ads runs short);
      // a converted stream's element only knows what's arrived, so not that
      const real = Number.isFinite(el.duration) && el.duration > 0;
      const direct = !this.playable?.transcode && this.state.parts.length <= 1;
      if (real && (!this.state.duration || direct)) this.set({ duration: el.duration });
    });
    el.addEventListener('timeupdate', () => {
      if (!mine() || this.awaited) return;
      const sound = this.fromMemory;
      const position =
        this.streamOffset +
        bookTime(this.state.parts, this.partIndex, sound ? sound.at() : el.currentTime);
      this.set({ position });
      this.checkWatched(position);
      this.checkListened(sound ? sound.heard() : el.currentTime);
      this.checkSleep();
      this.checkEndless(el);
      this.checkCrossfadeAndPrefetch(el, position);
      this.updatePositionState();
    });
    el.addEventListener('progress', () => {
      if (!mine() || !el.buffered.length) return;
      this.set({
        buffered:
          this.streamOffset +
          bookTime(this.state.parts, this.partIndex, el.buffered.end(el.buffered.length - 1)),
      });
    });
    el.addEventListener('playing', () => {
      if (!mine()) return;
      if (this.deps.iosPlays) {
        this.deps.iosPlays();
        this.bindMediaSession(kind === 'audio' && !this.isLongForm());
      }
      this.passedInARow = 0;
      this.set({ status: 'playing' });
      // a film that began before the page had a click wasn't shaped yet
      if (kind === 'video') this.applyVolume(el, this.state.volume);
      void this.keepGoing();
      void this.crossBridge(el);
      this.setPhase(null);
      this.startSaving();
    });
    el.addEventListener('waiting', () => {
      // the element catching up with the sound isn't a stall anyone hears
      if (!mine() || this.fromMemory || this.bridge) return;
      this.set({ status: 'buffering' });
      if (
        this.state.phase !== 'seeking' &&
        this.state.phase !== 'resuming' &&
        this.state.phase !== 'opening'
      ) {
        this.setPhase('buffering');
        this.stalled();
      }
    });
    el.addEventListener('seeked', () => {
      if (mine() && this.state.phase === 'seeking' && !el.paused) this.setPhase(null);
    });
    el.addEventListener('pause', () => {
      if (!mine() || el.ended) return;
      this.handBack(el);
      this.set({ status: 'paused' });
      this.setPhase(null);
      this.saveNow();
      this.stopSaving();
    });
    el.addEventListener('ended', () => mine() && this.onEnded());
    el.addEventListener('error', () => {
      if (!mine() || !this.state.item) return;
      // a 'maybe' file or remux-primary stream this browser couldn't play after all:
      // swap to the full-convert fallback at the same spot
      const p = this.playable;
      if (p?.fallback_url && (!p.transcode || p.fallback_transcode)) {
        this.playable = {
          ...p,
          url: p.fallback_url,
          fallback_url: undefined,
          fallback_transcode: undefined,
          transcode: p.fallback_transcode ?? {
            video: 'h264',
            audio: 'aac',
            reasons: ["this browser couldn't play it as it is"],
          },
        };
        this.set({ transcode: this.playable.transcode ?? null });
        // who evens it out, and so its level, can be the converter now
        if (kind === 'video') this.settleEven(p.fallback_url);
        this.updateLevel(true);
        this.setPhase('opening');
        void this.loadPart(0, this.state.position, true);
        return;
      }
      if (this.canPass(this.state.item) && this.passOver(this.state.item, true)) return;
      // a piece that didn't come (the server restarted, the phone lost its
      // connection, the address ran out): on from here, once for each spot
      if (p && comesInPieces(p.url) && this.cutShort()) return;
      this.set({
        status: 'error',
        phase: null,
        error: p?.converted
          ? "This song couldn't be converted for this browser. Try again, or check the server's log."
          : "This couldn't be played. The file may be gone or unreadable.",
      });
    });
  }

  private passedInARow = 0;

  /** what may be left out without a word of error: a song that isn't in the
   *  library, and an advert on a channel (one that's gone stopped the channel) */
  private canPass(item: PlayItem): boolean {
    return item.missing === true || (this.state.live && item.type === 'commercial');
  }

  /**
   * one that couldn't be had: on to the next one.
   * false at the end of the queue, and once every song in it was passed over
   */
  private passOver(item: PlayItem, gone: boolean): boolean {
    const to = Q.nextIndex(this.state.queue, false);
    if (item.missing) this.deps.passedOver?.(item, gone);
    if (to === null || ++this.passedInARow >= this.state.queue.items.length) return false;
    this.set({ queue: Q.goTo(this.state.queue, to) });
    void this.load({ live: this.state.live, auto: true });
    return true;
  }

  /** once per play: into the credits of a movie or episode, it's watched (guide/live only marks movies) */
  /**
   * a song played here is a play: it goes into the listening history ten
   * seconds in, and counts for scrobbling at half its length or four
   * minutes, the same two marks the old web player used. /player sent
   * neither, so nothing heard here reached stats, Last.fm, ListenBrainz or
   * the recommendations built from what you play.
   *
   * by the element's own clock, not the position: a song joined mid-way on a
   * music channel is listened to from where it was joined.
   */
  private checkListened(heard: number) {
    const item = this.state.item;
    if (!item || item.type !== 'track' || !this.deps.listened) return;
    // a clip isn't a listen to the song
    if (!Number.isFinite(heard) || this.playable?.clip) return;
    const listen = this.listen;
    if (!listen.logged && heard >= LISTENED_AFTER) {
      listen.logged = true; // first, so a slow request can't fire twice
      const run = listen.run;
      this.deps
        .listened(item, this.state.duration ?? item.duration ?? null)
        .then((id) => {
          // a late answer for a song already skipped must not claim this one
          if (this.listen.run === run) this.listen.id = id;
        })
        .catch(() => {});
    }
    if (listen.id !== null && !listen.counted) {
      const duration = this.state.duration ?? item.duration ?? 0;
      const mark = duration > 0 ? Math.min(duration / 2, COUNTED_AFTER) : COUNTED_AFTER;
      if (heard >= mark) {
        listen.counted = true;
        this.deps.counted?.(listen.id);
      }
    }
  }

  private checkWatched(position: number) {
    const item = this.state.item;
    const duration = this.state.duration;
    // a youtube video too: its card and the app go by the same mark
    if (!item || (item.type !== 'movie' && item.type !== 'episode' && item.type !== 'youtube'))
      return;
    if (this.state.live && item.type !== 'movie') return;
    if (!duration) return;
    // the credits starting counts as watched, when a marker says where they start
    const credits = creditsStart(this.state.tracks?.markers);
    const mark =
      credits !== null && credits > duration * 0.5
        ? Math.min(credits, duration * WATCHED_AT)
        : duration * WATCHED_AT;
    if (position < mark) return;
    const key = `${item.type}:${item.id}`;
    if (this.state.watchedKey === key) return;
    this.set({ watchedKey: key });
    this.deps.watched?.(item);
  }

  /** someone moved, clicked or pressed a key: they're still there */
  activity() {
    this.autoRun = 0;
  }

  /** a person picked what plays next: the count starts over, any question is answered */
  private chosen() {
    this.autoRun = 0;
    // a person picked something: an old song still fading out stops
    this.cancelCrossfade?.();
    this.cancelCrossfade = null;
    this.dropBridge();
    if (this.state.stillWatching) this.set({ stillWatching: false });
  }

  private autoRun = 0;
  /** where a cut-short converted stream was picked up last (one try per spot) */
  private cutResume: { id: string; at: number } | null = null;

  /**
   * a converted stream that ended well before the video does: the server
   * freed a paused screen's slot for another viewer (#2575), or the
   * connection dropped. pick it up at the same spot instead of calling the
   * video watched and moving on. once per spot, so a file shorter than its
   * listed length still ends
   */
  private cutShort(): boolean {
    const item = this.state.item;
    if (!item || !this.playable?.transcode || this.state.live || this.state.kind !== 'video') {
      return false;
    }
    const { position, duration } = this.state;
    if (!(duration > 0) || position >= duration - 30) return false;
    const last = this.cutResume;
    if (last && last.id === item.id && Math.abs(last.at - position) < 5) return false;
    this.cutResume = { id: item.id, at: position };
    void this.load({ startAt: position, keepTracks: true });
    return true;
  }
  /** this play of a song, for the listening history (checkListened) */
  private listen: { run: number; logged: boolean; counted: boolean; id: number | null } = {
    run: 0,
    logged: false,
    counted: false,
    id: null,
  };

  /** the profile's playback settings (player settings): a video plays on into the next, and when to ask */
  private prefsAuto = {
    autoplayNext: true,
    stillWatchingAfter: STILL_WATCHING_AFTER,
    askResume: false,
    /** music goes on with songs like it when the queue runs out */
    keepMusicGoing: false,
  };

  configure(next: {
    autoplayNext?: boolean;
    stillWatchingAfter?: number;
    askResume?: boolean;
    keepMusicGoing?: boolean;
  }) {
    this.prefsAuto = { ...this.prefsAuto, ...next };
    this.set({ autoplayNext: this.prefsAuto.autoplayNext });
    void this.keepGoing();
  }

  /** the song the queue was last topped up from: one try each */
  private toppedUpFrom: PlayItem | null = null;

  /**
   * a song or two from the end of the music: more like the last few played
   * goes on the end, so it never stops. a radio always does, anything else
   * when the profile wants it. not on repeat, and not past a queue that ends
   * in something that isn't music
   */
  private async keepGoing(): Promise<void> {
    if (this.room) return;
    const q = this.state.queue;
    const now = Q.current(q);
    if (!now || now !== this.state.item || now.type !== 'track') return;
    if (this.toppedUpFrom === now) return;
    const ahead = q.items.slice(q.index + 1);
    if (ahead.length > KEEP_AHEAD) return;
    if (q.source && this.deps.moreShuffled) {
      this.toppedUpFrom = now;
      return this.shuffleOn(q.source);
    }
    if (!this.deps.moreLike || (!this.prefsAuto.keepMusicGoing && !now.radio)) return;
    if (q.repeat !== 'off' || ahead.some((x) => x.type !== 'track')) return;
    this.toppedUpFrom = now;
    const tracks = q.items.filter((x) => x.type === 'track').map((x) => x.id);
    const played = q.items.slice(0, q.index + 1).filter((x) => x.type === 'track' && !x.missing);
    let more: PlayItem[];
    try {
      more = await this.deps.moreLike(
        played
          .slice(-KEEP_SEEDS)
          .map((x) => x.id)
          .reverse(),
        tracks,
      );
    } catch {
      return;
    }
    // the queue is someone else's by now, or was put on repeat meanwhile
    const cur = this.state.queue;
    if (!cur.items.includes(now) || cur.repeat !== 'off') return;
    const there = new Set(cur.items.map((x) => x.id));
    const fresh = more
      .filter((x) => !there.has(x.id))
      .map((x) => ({
        ...x,
        ...(now.radio ? { radio: true } : { similar: true }),
        // from a playlist whose plays don't count, these don't either
        ...(now.playlistId ? { playlistId: now.playlistId } : {}),
        ...(now.mixKey ? { mixKey: now.mixKey } : {}),
      }));
    if (fresh.length) this.addToEnd(cur, fresh);
  }

  /** a shuffle over more than the queue holds: its next songs. it has no end,
   *  so repeat doesn't stop it, and what played long ago leaves the queue */
  private async shuffleOn(source: SongSource): Promise<void> {
    let more: { items: PlayItem[]; source: SongSource };
    try {
      more = await this.deps.moreShuffled!(source);
    } catch {
      this.toppedUpFrom = null; // the next song asks again, and so does this one
      return;
    }
    // another queue took over, or a radio did
    const cur = this.state.queue;
    if (cur.source !== source) return;
    // another round doesn't start with what just played
    const justNow = new Set(cur.items.slice(-KEEP_APART).map((x) => x.id));
    const items = [
      ...more.items.filter((x) => !justNow.has(x.id)),
      ...more.items.filter((x) => justNow.has(x.id)),
    ];
    this.addToEnd(
      { ...Q.trimPlayed(cur, KEEP_PLAYED), source: items.length ? more.source : null },
      items,
    );
  }

  /** the DJ's own change to what's next. nobody made it, so there's nothing to undo */
  djSongs(change: (q: Queue) => Queue) {
    if (this.room) return;
    this.set({ queue: change(this.state.queue) });
    this.onIfItRanOut();
  }

  private addToEnd(cur: Q.Queue, fresh: PlayItem[]) {
    this.set({ queue: Q.append(cur, fresh) });
    this.onIfItRanOut();
  }

  /** the queue ended while more was on its way: on with the first of it */
  private onIfItRanOut() {
    if (this.state.status === 'ended' && Q.current(this.state.queue) === this.state.item) {
      const to = Q.nextIndex(this.state.queue, true);
      if (to !== null) {
        this.set({ queue: Q.goTo(this.state.queue, to) });
        void this.load({ live: this.state.live, auto: true });
      }
    }
  }

  /** the answer to "are you still watching?": yes, play the next one */
  keepWatching() {
    const to = Q.nextIndex(this.state.queue, true);
    this.chosen();
    if (to === null) return;
    this.set({ queue: Q.goTo(this.state.queue, to) });
    void this.load({ live: this.state.live });
  }

  /**
   * the credits' up-next ran out: on to the next one as if this had ended,
   * with the same autoplay and "still watching?" rules
   */
  finishAtCredits() {
    if (this.state.kind !== 'video' || this.state.status === 'ended') return;
    this.checkWatched(this.state.duration);
    this.onEnded();
  }

  private onEnded() {
    const parts = this.state.parts;
    if (parts.length > 1 && this.partIndex + 1 < parts.length) {
      void this.loadPart(this.partIndex + 1, 0, true);
      return;
    }
    if (this.cutShort()) return;
    this.save(true);
    this.stopSaving();
    this.tellEnded();
    if (this.state.sleep && 'endOfItem' in this.state.sleep) {
      this.set({ status: 'ended', sleep: null });
      return;
    }
    const to = Q.nextIndex(this.state.queue, true);
    // the room's next song isn't for this profile: quiet, until the one after
    if (to === null || this.state.queue.items[to].barred) {
      this.set({ status: 'ended' });
      return;
    }
    // Live guide channels always advance continuously like a 24/7 broadcast —
    // never pause for autoplayNext:false or "are you still watching?".
    if (this.state.kind === 'video' && !this.state.live) {
      // autoplay off: stop here, the end screen offers the next one
      if (!this.prefsAuto.autoplayNext) {
        this.set({ status: 'ended' });
        return;
      }
      // a run of videos nobody has touched: ask before the next one
      const ask = this.prefsAuto.stillWatchingAfter;
      if (ask > 0 && this.autoRun >= ask) {
        this.set({ status: 'ended', stillWatching: true });
        return;
      }
      this.autoRun++;
    }
    this.set({ queue: Q.goTo(this.state.queue, to) });
    void this.load({ live: this.state.live, auto: true });
  }

  private crossfadeInFlightKey: string | null = null;
  private cancelCrossfade: (() => void) | null = null;
  private gaplessScheduledKey: string | null = null;
  /** the next song, started on the audio clock before its element is up */
  private bridge: Bridge | null = null;

  private dropBridge() {
    this.gaplessScheduledKey = null;
    const { bridge } = this;
    if (!bridge) return;
    bridge.drop();
    this.bridge = null;
  }

  /** the next song set to start on the audio clock, on the sample this one ends */
  private async layBridge(
    el: HTMLMediaElement,
    ctx: AudioContext,
    blob: Blob,
    next: PlayItem,
    index: number,
    key: string,
  ) {
    const song = await decodeOpening(ctx, next.id, blob);
    // the element's clock is a millisecond or two behind now and then: a few looks
    const ahead: number[] = [];
    while (song && ahead.length < 5 && this.gaplessScheduledKey === key) {
      ahead.push(el.currentTime - ctx.currentTime);
      await new Promise((ok) => setTimeout(ok, 6));
    }
    if (!song || this.gaplessScheduledKey !== key) return;
    const known = Number.isFinite(el.duration) && el.duration > 0;
    const end = known ? el.duration : this.state.duration;
    const left = end - (ctx.currentTime + ahead.sort((a, b) => a - b)[2]);
    if (left <= 0.02 || left > 2) return;
    const beside = this.deps.besides?.(el);
    if (!beside) return; // the song isn't on the audio clock: nothing to join
    const level = this.levelAhead(next, index);
    const sound = scheduleWebAudioBridge(ctx, song, {
      delaySec: left,
      offsetSec: 0,
      fadeSec: 0,
      targetGain: this.besideVolume() * level,
      bridgeDurationSec: BRIDGE_AT_MOST,
      into: beside.into,
    });
    this.bridge?.drop();
    this.bridge = new Bridge(next.id, ctx, sound, song, beside, level);
  }

  /** dj mode: what goes between this song and the next, once it's here */
  private blend: { key: string; ready: Blend | null } | null = null;

  /** asked for in good time: the server needs a moment to make it */
  private askBlend(
    el: HTMLMediaElement,
    item: PlayItem,
    next: PlayItem,
    index: number,
    left: number,
  ) {
    if (this.bridge?.blends) return; // it's playing: nothing about it changes now
    // its loudness comes with its bytes, which are fetched ahead: without it
    // the next song would change its level when its element takes over
    const known = this.levelPrefs.mode === 'off' || getCachedTrackLoudness(next.id) !== null;
    if (left > BLEND_AHEAD || (!known && left > BLEND_AHEAD / 2)) return;
    const [fromDb, toDb] = [this.levelLinear, this.levelAhead(next, index)].map(
      (level) => Math.round(200 * Math.log10(Math.max(level, 0.001))) / 10,
    );
    const key = `${item.id}>${next.id}:${fromDb}:${toDb}`;
    if (this.blend?.key === key) return;
    const mine: { key: string; ready: Blend | null } = { key, ready: null };
    this.blend = mine;
    const wanted = () => this.blend === mine && this.state.item?.id === item.id;
    void this.deps.blend!({ el, from: item.id, to: next.id, fromDb, toDb, wanted })
      .catch(() => null)
      .then((found) => {
        if (!found || !wanted()) return;
        mine.ready = found;
        this.refreshTransitionPlan();
      });
  }

  /** the blend into ``next``, when that's what will play */
  private blendInto(item: PlayItem | null, next: PlayItem | null): Blend | null {
    if (!item || !next || this.room || getAutoMixMode() !== 'dj') return null;
    return this.blend?.key.startsWith(`${item.id}>${next.id}:`) ? this.blend.ready : null;
  }

  /** true: the blend has it from here, or will */
  private playBlend(el: HTMLMediaElement, position: number, next: PlayItem, to: number): boolean {
    const blend = this.blendInto(this.state.item, next);
    if (!blend) return false;
    const { info, sound } = blend;
    if (this.bridge?.blends && this.bridge.id === next.id) {
      if (position < turnsAt(info)) return true;
      // the next song is the one heard from here on: its element comes up
      // without a sound, and takes over when it's alone
      const startAt = placeInNext(info, this.bridge.at());
      this.save(true);
      this.stopSaving();
      this.tellEnded();
      this.set({ queue: Q.goTo(this.state.queue, to) });
      void this.load({ live: this.state.live, auto: true, startAt });
      return true;
    }
    if (position < info.out_s + SLIP_FROM) return true;
    // past that (a seek, a pause in the middle of it) the songs just fade
    const ctx = this.deps.audioContext?.();
    const beside = canSlipIn(info, position) ? this.deps.besides?.(el) : null;
    if (!ctx || !beside) return false;
    // an element's clock is some milliseconds off what comes out of it: listen
    const near = el.currentTime - info.out_s;
    const { heard, at: then } = listen(() => ctx.currentTime, beside.hear);
    const found = whereIs(heard, sound, near);
    // a quiet moment, or a stutter: there's time for another look
    if (found === null && canSlipIn(info, position + 0.4)) return true;
    const at = found ?? near;
    // looking took a moment, and the song went on
    const startAt = Math.max(then, ctx.currentTime) + SLIP_AHEAD;
    const laid = scheduleWebAudioBridge(ctx, sound, {
      delaySec: 0,
      startAt,
      offsetSec: at + startAt - then,
      fadeSec: 0,
      slipSec: SLIP,
      targetGain: this.besideVolume(),
      into: beside.into,
    });
    this.dropBridge();
    this.bridge = new Bridge(next.id, ctx, laid, sound, beside, 1, {
      alone: info.own_s,
      shift: shiftOf(info),
    });
    this.bridge.slipIn(SLIP);
    return true;
  }

  /** the element is up, without a sound: it goes on where the bridge is */
  private async crossBridge(el: HTMLMediaElement) {
    const bridge = this.bridge;
    if (bridge?.leading && (await bridge.handTo(el)) && this.bridge === bridge) this.bridge = null;
  }
  private lastPrefetchKey: string | null = null;
  private prepared: PlayItem | null = null;
  private readonly analysisCache = new Map<string, TrackAnalysis | null>();
  private lastAnalysisKey: string | null = null;

  /** Recompute the current track's AutoMix transition plan (e.g. after switching AutoMix mode). */
  refreshTransitionPlan() {
    const item = this.state.item;
    if (!item || item.type !== 'track') {
      if (this.state.trackAnalysis || this.state.transitionPlan) {
        this.set({ trackAnalysis: null, transitionPlan: null });
      }
      return;
    }
    const to = Q.nextIndex(this.state.queue, true);
    const nextItem = to !== null ? this.state.queue.items[to] : null;
    const currA = this.analysisCache.get(item.id) ?? null;
    const nextA = nextItem ? (this.analysisCache.get(nextItem.id) ?? null) : null;
    const plan = computeTransitionPlan(
      item,
      nextItem,
      currA,
      nextA,
      getAutoMixMode(),
      this.fadeAtMost(),
      this.state.duration,
    );
    const blend = plan && plan.fadeSec > 0 ? this.blendInto(item, nextItem) : null;
    this.set({
      trackAnalysis: currA,
      transitionPlan: this.room ? null : plan && blend ? planWith(plan, blend.info) : plan,
    });
  }

  /** dj mode counts in beats; the crossfade setting is for the other fades */
  private fadeAtMost(): number {
    return getAutoMixMode() === 'dj' ? BLEND_LONGEST : getCrossfadeSeconds() || 12;
  }

  /** Reorder upcoming music tracks in the queue so they flow like a DJ set. */
  async flowQueue(): Promise<boolean> {
    if (!this.deps.flowOrder || this.room) return false;
    const asked = this.state.queue;
    const current = Q.current(asked);
    if (!current || current.type !== 'track') return false;
    const askedAhead = asked.items.slice(asked.index + 1);
    const aheadTracks = askedAhead.filter((it) => it.type === 'track');
    if (aheadTracks.length < 2) return false;

    const orderedIds = await this.deps.flowOrder(
      [current.id, ...aheadTracks.map((it) => it.id)],
      current.id,
    );
    if (!orderedIds || orderedIds.length < 2) return false;

    // the queue as it is now: songs came, went and played while the answer was
    // on its way. another queue altogether keeps its own order
    const q = this.state.queue;
    const inAsked = new Set(askedAhead);
    const rest = q.items.slice(q.index + 1);
    // a "play next" from meanwhile still plays next
    const firstAsked = rest.findIndex((it) => inAsked.has(it));
    if (firstAsked < 0) return false;
    const asksFirst = rest.slice(0, firstAsked);
    const ahead = rest.slice(firstAsked);

    // by place in the queue, not by id: a song queued twice is two rows. the
    // order names it once; the other copy goes after, with what wasn't placed
    const placesOf = new Map<string, number[]>();
    ahead.forEach((it, place) => {
      if (it.type === 'track') placesOf.set(it.id, [...(placesOf.get(it.id) ?? []), place]);
    });
    const reordered: PlayItem[] = [];
    const placed = new Set<number>();
    for (const id of orderedIds) {
      const place = id === current.id ? undefined : placesOf.get(id)?.shift();
      if (place === undefined) continue;
      reordered.push(ahead[place]);
      placed.add(place);
    }
    ahead.forEach((it, place) => {
      if (!placed.has(place)) reordered.push(it);
    });

    const nextItems = [...q.items.slice(0, q.index + 1), ...asksFirst, ...reordered];
    this.set({
      queue: {
        ...q,
        items: nextItems,
      },
    });
    this.lastAnalysisKey = null;
    this.refreshTransitionPlan();
    return true;
  }

  private ensureAnalysisForWindow() {
    if (!this.deps.trackAnalysisBatch) return;
    const item = this.state.item;
    if (!item || item.type !== 'track') return;
    const to = Q.nextIndex(this.state.queue, true);
    const nextItem = to !== null ? this.state.queue.items[to] : null;
    const key = `${item.id}:${nextItem?.id ?? ''}:${getAutoMixMode()}`;
    if (this.lastAnalysisKey === key) return;
    this.lastAnalysisKey = key;

    const wantIds = [item.id, ...(nextItem?.type === 'track' ? [nextItem.id] : [])].filter(
      (id) => !this.analysisCache.has(id),
    );
    if (!wantIds.length) {
      this.refreshTransitionPlan();
      return;
    }
    void this.deps
      .trackAnalysisBatch(wantIds)
      .then((res) => {
        for (const id of wantIds) this.analysisCache.set(id, res[id] ?? null);
        if (this.analysisCache.size > 120) {
          const oldest = this.analysisCache.keys().next().value;
          if (oldest !== undefined) this.analysisCache.delete(oldest);
        }
        this.refreshTransitionPlan();
      })
      .catch(() => {
        this.refreshTransitionPlan();
      });
  }

  /** this look at the clock kept the blend going */
  private blending = false;

  private checkCrossfadeAndPrefetch(el: HTMLMediaElement, position: number) {
    this.blending = false;
    this.goOver(el, position);
    // on repeat now, to stop after this song, or something else next: the song
    // goes on by itself
    if (!this.blending && this.bridge?.blends && this.bridge.id !== this.state.item?.id)
      this.dropBridge();
  }

  private goOver(el: HTMLMediaElement, position: number) {
    const item = this.state.item;
    if (!item || item.type !== 'track' || this.state.status !== 'playing') return;
    // sleep at the end of this one: it ends, nothing fades into the next
    const sleepAtEnd = !!this.state.sleep && 'endOfItem' in this.state.sleep;
    const qKey = `${this.state.queue.index}:${item.id}:${this.state.queue.items.length}`;
    if (this.lastPrefetchKey !== qKey) {
      this.lastPrefetchKey = qKey;
      prefetchUpcomingTracks(this.state.queue.items, this.state.queue.index);
    }
    this.ensureAnalysisForWindow();

    const to = Q.nextIndex(this.state.queue, true);
    const nextItem = to === null ? null : this.state.queue.items[to];
    if (nextItem && nextItem !== this.prepared) {
      this.prepared = nextItem;
      this.deps.prepare?.(nextItem);
    }
    const dur = this.state.duration || (Number.isFinite(el.duration) ? el.duration : 0);
    // endless never gets to the end, and doesn't fade into itself
    if (sleepAtEnd || dur <= 2 || this.fromMemory) return;
    if (to === null || !nextItem || nextItem.type !== 'track' || nextItem.barred) return;

    const mode = getAutoMixMode();
    const cfSec = getCrossfadeSeconds();
    const currA = this.analysisCache.get(item.id) ?? null;
    const nextA = this.analysisCache.get(nextItem.id) ?? null;
    const plan =
      this.state.transitionPlan ??
      computeTransitionPlan(item, nextItem, currA, nextA, mode, this.fadeAtMost(), dur);
    const remaining = dur - position;

    // Sample-accurate Web Audio gapless bridge when fading is off or on an album segue.
    // in a room too: a fade starts the next song before its turn
    if (!plan || plan.fadeSec <= 0 || this.room) {
      const gapKey = `${this.state.queue.index}:${item.id}->${nextItem.id}`;
      if (remaining > 1.2 && remaining <= BRIDGE_READY) {
        const ctx = this.deps.audioContext?.();
        const blob = getCachedTrackBlob(nextItem.id);
        if (ctx && blob) void decodeOpening(ctx, nextItem.id, blob);
      }
      if (remaining > 0.08 && remaining <= 1.2 && this.gaplessScheduledKey !== gapKey) {
        const ctx = this.deps.audioContext?.();
        const blob = getCachedTrackBlob(nextItem.id);
        if (ctx && blob) {
          this.gaplessScheduledKey = gapKey;
          void this.layBridge(el, ctx, blob, nextItem, to, gapKey);
        }
      }
      return;
    }

    if (mode === 'dj' && this.deps.blend && nextItem.id !== item.id) {
      this.askBlend(el, item, nextItem, to, remaining);
      this.blending = this.playBlend(el, position, nextItem, to);
      if (this.blending) return;
    }

    // Legacy crossfade=0 gate only applies when mode is off (handled above); Smart Fades / DJ
    // use analysis cue points (mixOutSec) and still honor smart album gapless (plan.fadeSec === 0).
    if (mode !== 'smart_fades' && mode !== 'dj' && !shouldCrossfade(item, nextItem, cfSec)) return;

    const triggerAt = plan.mixOutSec > 0 ? plan.mixOutSec : Math.max(0, dur - plan.fadeSec);
    if (position < triggerAt || remaining <= 0.35) return;

    const fadeKey = `${this.state.queue.index}:${item.id}`;
    if (this.crossfadeInFlightKey === fadeKey) return;

    this.crossfadeInFlightKey = fadeKey;
    this.cancelCrossfade?.();
    this.dropBridge();
    const vol = this.besideVolume();
    this.cancelCrossfade = startEqualPowerCrossfade(el, Math.min(plan.fadeSec, remaining), vol, {
      outVolume: () => this.besideVolume(),
      done: () => (this.cancelCrossfade = null),
      // the tail keeps the level its song played at; the next song comes in at its own
      outLevel: this.levelLinear,
      levelOut: this.deps.levelDetached,
      inVolume: () => (this.state.muted ? 0 : this.elementVolume(el)),
      tempoRatio: plan.tempoMatched ? plan.tempoRatio : 1,
    });
    this.save(true);
    this.stopSaving();
    this.tellEnded();
    this.set({ queue: Q.goTo(this.state.queue, to) });
    void this.load({
      live: this.state.live,
      startAt: plan.mixInSec > 0 ? plan.mixInSec : undefined,
    });
  }

  private checkSleep() {
    const sleep = this.state.sleep;
    if (sleep && 'until' in sleep && this.deps.now() >= sleep.until) {
      this.set({ sleep: null });
      // only here: the room plays on
      this.asRoom(() => this.pause());
    }
    this.fadeToSleep();
  }

  // ── progress ─────────────────────────────────────────────────────────

  private startSaving() {
    if (this.saveTimer !== null || !this.isLongForm() || this.state.live) return;
    this.saveTimer = this.deps.setInterval(() => this.save(false), SAVE_EVERY_MS);
  }

  private stopSaving() {
    if (this.saveTimer === null) return;
    this.deps.clearInterval(this.saveTimer);
    this.saveTimer = null;
  }

  /** save now (pause, page hidden, another item): the caller doesn't wait */
  saveNow() {
    this.save(false);
  }

  /** played to its end: whoever listens (the "rate it?" question) hears it */
  private tellEnded() {
    const item = this.state.item;
    if (!item || this.state.live) return;
    try {
      this.deps.ended?.(item, this.state.queue.items);
    } catch {
      /* a listener's trouble never stops the next song */
    }
  }

  private save(finished: boolean) {
    const { item, position, duration, live } = this.state;
    if (!item || live || !this.isLongForm(item)) return;
    // nothing new since the last save
    if (!finished && Math.abs(position - this.lastSaved) < 1) return;
    // the very start is only news when it moved back there (a restart)
    if (!finished && position < 1 && this.lastSaved < 1) return;
    // started over: the old place stays until you're back there or two minutes in
    if (this.hold && !finished) {
      if (this.hold.key === itemKey(item) && !holdReleased(position, this.hold.at)) return;
      this.hold = null;
    }
    this.lastSaved = position;
    this.deps.save(item, position, duration || null, finished);
  }

  // ── the lock screen and media keys ───────────────────────────────────

  /** the manager's mini player had the keys (features/playback/one-at-a-time.ts) */
  claimKeys() {
    const { item, kind } = this.state;
    this.bindMediaSession(!!this.deps.iosPlays && kind === 'audio' && !this.isLongForm());
    if (item) this.setMediaSessionMetadata(item);
  }

  private bindMediaSession(iosSong = false) {
    const ms = this.deps.mediaSession;
    if (!ms) return;
    const on = (action: MediaSessionAction, fn: MediaSessionActionHandler | null) => {
      try {
        ms.setActionHandler(action, fn);
      } catch {
        /* this browser doesn't have that action */
      }
    };
    on('play', () => this.resume());
    on('pause', () => this.pause());
    on('previoustrack', () => this.previous());
    on('nexttrack', () => this.next());
    // an iphone's lock screen has room for one pair: with these set there's no
    // previous and next. a song wants those, a podcast or a book these
    on('seekbackward', iosSong ? null : (d) => this.skip(-(d.seekOffset ?? 10)));
    on('seekforward', iosSong ? null : (d) => this.skip(d.seekOffset ?? 30));
    on('seekto', (d) => d.seekTime !== undefined && this.seek(d.seekTime));
    on('stop', () => this.stop());
  }

  private setMediaSessionMetadata(item: PlayItem) {
    const ms = this.deps.mediaSession;
    if (!ms || typeof MediaMetadata === 'undefined') return;
    const art = item.artwork ?? item.backdrop;
    ms.metadata = new MediaMetadata({
      title: item.title,
      artist: item.subtitle ?? '',
      album: item.parentTitle ?? '',
      artwork: art ? [{ src: art, sizes: '512x512' }] : [],
    });
  }

  private updatePositionState() {
    const ms = this.deps.mediaSession;
    const { duration, position, rate } = this.state;
    if (!ms?.setPositionState || !duration || position > duration) return;
    try {
      ms.setPositionState({ duration, position, playbackRate: rate });
    } catch {
      /* a stale duration: the next update fixes it */
    }
  }
}

function withParam(url: string, key: string, value: string | null) {
  const u = url.replace(new RegExp(`([?&])${key}=[^&]*`), '').replace(/[?&]$/, '');
  return value === null ? u : `${u}${u.includes('?') ? '&' : '?'}${key}=${value}`;
}

function withPart(url: string, index: number) {
  const u = url.replace(/([?&])part=[^&]*/, '').replace(/[?&]$/, '');
  return `${u}${u.includes('?') ? '&' : '?'}part=${index}`;
}

/** where a video's audio sync is kept: per file (two copies of a movie can
 *  need different sync, and another title never inherits it) */
export function audioDelayKey(item: PlayItem, fileId: number | null): string {
  const file = fileId ?? (item.part ? Number(item.part) : null);
  return file != null && Number.isFinite(file)
    ? `delay:file:${file}`
    : `delay:${item.type}:${item.id}:default`;
}
