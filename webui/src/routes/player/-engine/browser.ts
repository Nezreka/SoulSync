/**
 * the engine's connections to the browser and the server: real media
 * elements, the playable and progress routes, localStorage and the
 * lock screen. everything the engine needs from outside is here, in one
 * place, so the engine itself stays testable.
 */

import { apiClient } from '@/app/api-client';
import { onOutput, speakers } from '@/platform/audio-output';
import { configureIOSAudioSession } from '@/platform/ios-audio';
import { sharePicture, visiting } from '@/platform/share-visit';
import { appURL } from '@/platform/url-base';

import type { FourKQuestion } from '../-ui/playback/fourk-ask';
import type { TrackAnalysis } from './automix';
import type { Beside } from './bridge';
import type { EndlessOut } from './endless';
import type { EngineDeps, Playable, Quality, SavedPosition, TrackPick } from './engine';
import type { FilmSound } from './filmsound';
import type { Loudness } from './loudness';
import type { Tracks } from './tracks';
import type { MediaKind, PlayItem } from './types';

import { findMissing, forgetMissing } from '../-lib/missing-songs';
import { placeOnTheWay } from '../-lib/places-saved';
import { isFollowedSong } from '../-lib/playlist-follows';
import { progressPayload } from '../-lib/progress';
import { moreLike } from '../-lib/radio';
import { moreShuffled } from '../-lib/shuffle';
import { notify } from '../-ui/notice';
import { askFourK } from '../-ui/playback/fourk-ask';
import { deviceCaps, measuredKbps, rememberedFourK } from './auto-caps';
import { fetchBlend } from './blend-browser';
import { getCachedTrack } from './crossfade';
import { endlessSound, FINDING, whyNot } from './endless-browser';
import {
  applyEqToChain,
  buildEqChain,
  getActiveEqProfile,
  subscribeEq,
  type EqAudioChain,
  eqHeard,
} from './eq';
import { AS_IT_IS, madeByServer, wireFilmSound } from './filmsound';
import { comesInPieces, inPieces, wantsPieces } from './pieces';
import { wantedKbps } from './song-size';

const STORE_PREFIX = 'ss-player:';
const PLAYABLE_TIMEOUT_MS = 90_000;

function createMedia(kind: MediaKind): HTMLMediaElement {
  const el = document.createElement(kind);
  if (el instanceof HTMLVideoElement) {
    el.playsInline = true;
    el.disablePictureInPicture = false;
  }
  onOutput(el, notify);
  return el;
}

/**
 * this screen, to the converter: a new conversion from it stops the one it
 * was watching before (hopping channels filled every slot, and the next one
 * came up black)
 */
const SCREEN = (() => {
  try {
    return crypto.randomUUID();
  } catch {
    return `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 10)}`;
  }
})();

/** this screen's id: the converter's owner, and its watching-now session */
export function screenId(): string {
  return SCREEN;
}

function tagScreen(url: string): string {
  if (!url.includes('/api/player/transcode/') && !comesInPieces(url)) return url;
  return `${url}${url.includes('?') ? '&' : '?'}ps=${SCREEN}`;
}

/** the address to play: for safari a converted video's list of pieces. those are
 *  behind the signed address only, which is the one a share link's visitor gets */
function address(url: string, signed?: string, sound: FilmSound = AS_IT_IS): string {
  const converted = /\/api\/player\/(token-)?transcode\//.test(url);
  if (!converted || !wantsPieces()) return tagScreen(appURL(url));
  // safari keeps the sound of a stream in pieces to itself: the converter shapes it
  const asked = new URLSearchParams();
  if (sound.even !== 'off') {
    asked.set('even', sound.even);
    asked.set('level', '1');
  }
  const pieces = inPieces(signed ?? url);
  if (sound.voices && !pieces.includes('voices=1')) asked.set('voices', '1');
  return tagScreen(
    appURL(asked.size ? `${pieces}${pieces.includes('?') ? '&' : '?'}${asked}` : pieces),
  );
}

function prepare(item: PlayItem) {
  if (item.missing) void findMissing(item).catch(() => undefined);
}

function passedOver(item: PlayItem, gone: boolean) {
  if (gone) forgetMissing(item);
  notify(
    isFollowedSong(item.id)
      ? `Skipped ${item.title}. The other server didn't play it`
      : `Skipped ${item.title}. It isn't in your library`,
  );
}

async function playable(item: PlayItem, quality: Quality, pick: TrackPick): Promise<Playable> {
  if (item.missing) return findMissing(item);
  if (item.type === 'track') {
    const song = getCachedTrack(item.id);
    if (song) {
      // its loudness came with its bytes; a song that came without asks for it
      const loudness = song.loudness ?? (await trackLoudness(item.id).catch(() => null));
      return {
        url: song.url,
        duration: item.duration ?? null,
        via: 'cache',
        loudness,
        audio: song.audio,
        mime: song.blob.type,
        smaller: song.kbps ? { kbps: song.kbps, ready: true } : null,
      };
    }
  }
  if (item.type === 'podcast_episode') {
    if (!item.url) throw new Error('This episode has no audio address.');
    // podcast audio lives on the feed's host: the podcast side's checked proxy fetches it
    return {
      url: appURL(`/api/podcasts/audio-proxy?url=${encodeURIComponent(item.url)}`),
      duration: item.duration ?? null,
    };
  }
  // capabilities describe the screen, not the quality mode: send them on
  // every video play so manual quality picks get the same remux/codec
  // decisions as auto. speed, stall cap, and 4K consent stay auto-only.
  const video = item.type !== 'track' && item.type !== 'audiobook';
  const auto: Record<string, string | number> = {};
  const size = item.type === 'track' ? wantedKbps() : 0;
  if (size) auto.kbps = size;
  if (video) {
    const caps = deviceCaps();
    Object.assign(auto, caps);
    if (quality === 'auto') {
      const kbps = await measuredKbps();
      Object.assign(auto, kbps ? { kbps } : {}, pick.cap ? { cap: pick.cap } : {});
    }
  }
  // this item's own answer first (a reload mid-movie), then this device's
  const carried = quality === 'auto' && video ? pick.confirm4k : undefined;
  let answer: 'convert' | 'original' | null =
    quality === 'auto' && video ? (carried ?? rememberedFourK()) : null;
  if (answer) auto.confirm4k = answer;
  let canConvert: boolean | undefined;
  const ask = async (extra: Record<string, string | number>) => {
    // after a step-down: the copy that was playing (pin), not a fresh pick
    const pin = quality === 'auto' && video ? pick.pin : undefined;
    const res = await apiClient.get(
      `player/playable/${item.type}/${encodeURIComponent(pin ? pin.item : item.id)}`,
      {
        searchParams: {
          ...(pin ? { part: pin.part } : item.part ? { part: item.part } : {}),
          ...(quality !== 'original' ? { q: video ? quality : 'original' } : {}),
          ...(pick.audio ? { audio: pick.audio } : {}),
          ...(pick.burn !== null ? { burn: pick.burn } : {}),
          ...(pick.delay ? { delay: pick.delay } : {}),
          // a film in surround has a speaker for its voices, until a browser puts
          // it on two: the converter brings them up before that
          ...(video && pick.sound?.voices ? { voices: 'surround' } : {}),
          ...extra,
        },
        throwHttpErrors: false,
        // finding the file can mean a sleeping drive spinning up (half a minute is normal)
        timeout: PLAYABLE_TIMEOUT_MS,
      },
    );
    return [
      res,
      (await res.json().catch(() => ({}))) as Partial<Playable> & {
        success?: boolean;
        message?: string;
        needs_choice?: FourKQuestion;
        /** the same addresses, signed: what opens them is in the address */
        stream_url?: string;
        stream_fallback_url?: string;
      },
    ] as const;
  };
  let [res, body] = await ask(auto);
  if (body.needs_choice) {
    const q = body.needs_choice;
    canConvert = q.options.includes('convert');
    if (carried && q.options.includes('original')) {
      // a reload mid-movie never asks again: the server won't convert it
      // (the admin's never), so it carries on as it was
      answer = 'original';
    } else {
      // converting a 4K file: the person's word first
      answer = await askFourK(q);
      if (!answer) throw new Error('Not played: converting this 4K video was declined.');
    }
    [res, body] = await ask({ ...auto, confirm4k: answer });
  }
  if (!res.ok || !body.success || !body.url) {
    throw new Error(body.message || "This can't be played right now.");
  }
  return {
    ...body,
    url: address(body.url, body.stream_url, pick.sound),
    fallback_url: body.fallback_url
      ? address(body.fallback_url, body.stream_fallback_url, pick.sound)
      : undefined,
    ...(answer ? { fourK: { answer, ...(canConvert !== undefined ? { canConvert } : {}) } } : {}),
  } as Playable;
}

/** one song's loudness (for a song played from the pre-cache) */
async function trackLoudness(id: string): Promise<Loudness | null> {
  if (!/^\d+$/.test(id)) return null;
  const body = await apiClient
    .get('player/loudness', { searchParams: { ids: id }, timeout: 5_000 })
    .json<{ tracks?: Record<string, Loudness | null> }>();
  return body.tracks?.[id] ?? null;
}

async function progress(item: PlayItem): Promise<SavedPosition | null> {
  const body = await apiClient
    .get('player/progress', { searchParams: { item_type: item.type, item_id: item.id } })
    .json<{ progress?: { position_seconds: number; finished: boolean } | null }>();
  const row = body.progress;
  return row ? { position: row.position_seconds, finished: row.finished } : null;
}

async function tracks(item: PlayItem): Promise<Tracks> {
  const body = await apiClient
    .get(`player/tracks/${item.type}/${encodeURIComponent(item.id)}`, {
      searchParams: item.part ? { part: item.part } : {},
      timeout: 90_000,
    })
    .json<Partial<Tracks>>();
  return {
    audio: body.audio ?? [],
    subtitles: body.subtitles ?? [],
    // the file's own chapters, each with its picture once the server made it
    chapters: (body.chapters ?? []).map((c) => ({
      ...c,
      thumb: c.thumb ? sharePicture(appURL(c.thumb)) : null,
    })),
    // the skip markers (intro, credits, recap) the server picked
    markers: body.markers ?? [],
    file_id: body.file_id ?? null,
    pick: body.pick ?? null,
  };
}

/** a track picked by hand: every device starts the rest of the show with it */
async function saveTrackPick(
  item: PlayItem,
  pick: { audio?: number; subtitle?: string | null },
): Promise<void> {
  await apiClient.put(`player/track-pick/${item.type}/${encodeURIComponent(item.id)}`, {
    searchParams: item.part ? { part: item.part } : {},
    json: pick,
  });
}

async function subtitle(item: PlayItem, id: string): Promise<string> {
  // an embedded subtitle is read out of the whole file the first time: give it time
  return await apiClient
    .get(`player/subtitle/${item.type}/${encodeURIComponent(item.id)}`, {
      searchParams: { sub: id, ...(item.part ? { part: item.part } : {}) },
      timeout: 600_000,
    })
    .text();
}

async function saveSubtitleDelay(item: PlayItem, id: string, ms: number): Promise<void> {
  await apiClient.put(`player/subtitle-delay/${item.type}/${encodeURIComponent(item.id)}`, {
    searchParams: { sub: id, ...(item.part ? { part: item.part } : {}) },
    json: { delay_ms: ms },
  });
}

/** where a converted stream (copied video) really starts if asked for ``t`` */
async function transcodeStart(url: string, t: number): Promise<{ start: number; seek: number }> {
  const [path, query] = url.split('?');
  // a probe that never answers would leave the player on "resuming" for good
  const res = await fetch(`${path}/start?${query ? `${query}&` : ''}t=${t}`, {
    credentials: 'same-origin',
    signal: AbortSignal.timeout(10_000),
  });
  if (!res.ok) throw new Error(`start probe ${res.status}`);
  const body = (await res.json()) as { start?: number; seek?: number };
  return { start: body.start ?? t, seek: body.seek ?? t };
}

/** into the credits: it counts as watched (fire and forget) */
function watched(item: PlayItem) {
  placeOnTheWay(
    fetch(appURL('/api/player/watched'), {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ item_type: item.type, item_id: item.id }),
      keepalive: true,
      credentials: 'same-origin',
    }),
  );
}

/** fire and forget, and still sent when the page is closing (keepalive) */
function save(item: PlayItem, position: number, duration: number | null, finished: boolean) {
  const meta = {
    title: item.title,
    subtitle: item.subtitle,
    artwork: item.artwork ?? undefined,
    backdrop: item.backdrop ?? undefined,
    href: item.href,
    parent_id: item.parentId,
    parent_title: item.parentTitle,
  };
  if (finished) {
    placeOnTheWay(
      fetch(appURL('/api/player/progress/finish'), {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ item_type: item.type, item_id: item.id, meta }),
        keepalive: true,
        credentials: 'same-origin',
      })
        // saved as finished: now "rate it?" can ask (the server checks it was)
        .then((res) => res.ok && announceFinished(item, [])),
    );
    return;
  }
  const payload = progressPayload(item.type, item.id, position, duration, meta);
  if (!payload) return;
  placeOnTheWay(
    fetch(appURL('/api/player/progress'), {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
      keepalive: true,
      credentials: 'same-origin',
    }),
  );
}

const store = {
  get(key: string) {
    try {
      return localStorage.getItem(STORE_PREFIX + key);
    } catch {
      return null;
    }
  },
  set(key: string, value: string) {
    try {
      localStorage.setItem(STORE_PREFIX + key, value);
    } catch {
      /* private window: settings last the visit */
    }
  },
};

/**
 * the elements' web audio. one context for the page (a browser allows only
 * a few), and per element: source -> dry -> level (volume levelling) -> gain
 * (volume past full) -> speakers, with an analyser on the side (what the
 * music visuals read). made once per element, the first time something
 * needs it: an element can be wired to only one.
 */
interface Graph {
  ctx: AudioContext;
  /** the element's own sound: off while endless plays the song from memory */
  dry: GainNode;
  /** what comes out of it, for endless to join in on the sample */
  tap?: AnalyserNode;
  level: GainNode;
  /** the element's share of what's heard: off while a bridge plays its song */
  own: GainNode;
  eq: EqAudioChain;
  gain: GainNode;
  analyser: AnalyserNode;
  /** a film's even sound and clear voices, between its level and the equalizer */
  film?: { sound: string; off: () => void };
  /** left and right on their own, made when a skin with meters asks */
  sides?: { left: AnalyserNode; right: AnalyserNode };
}
const graphs = new WeakMap<HTMLMediaElement, Graph>();
const activeGraphs = new Set<Graph>();
/** the elements songs play on, wired or not: the equalizer may come on later */
const heard = new Set<HTMLMediaElement>();
let eqSubscribed = false;
let sharedCtx: AudioContext | null = null;

function ensureEqSubscription() {
  if (eqSubscribed) return;
  eqSubscribed = true;
  subscribeEq(() => {
    const profile = getActiveEqProfile();
    if (eqHeard(profile)) for (const el of heard) graph(el);
    for (const g of activeGraphs) {
      try {
        applyEqToChain(g.eq, g.ctx, profile, false);
      } catch {
        /* context closed */
      }
    }
  });
}

/** levelling ramps: a change while playing glides over this time constant (s) */
const LEVEL_RAMP = 0.12;

function context(): AudioContext | null {
  if (sharedCtx) return sharedCtx;
  if (typeof AudioContext === 'undefined') return null;
  try {
    sharedCtx = new AudioContext();
    return sharedCtx;
  } catch {
    return null;
  }
}

/**
 * may an element be wired now? once wired its sound goes only through the
 * context, and a context the browser won't start plays nothing. so not
 * before the page has had a click (autoplay rules), unless it's running.
 */
function mayWire(ctx: AudioContext): boolean {
  if (ctx.state === 'running') return true;
  const ua = (navigator as Navigator & { userActivation?: { hasBeenActive: boolean } })
    .userActivation;
  return ua ? ua.hasBeenActive : true;
}

function graph(el: HTMLMediaElement): Graph | null {
  const have = graphs.get(el);
  if (have) {
    if (have.ctx.state === 'suspended') void have.ctx.resume();
    return have;
  }
  const ctx = context();
  if (!ctx || !mayWire(ctx)) return null;
  try {
    const dry = ctx.createGain();
    const level = ctx.createGain();
    const own = ctx.createGain();
    const eq = buildEqChain(ctx);
    applyEqToChain(eq, ctx, getActiveEqProfile(), true);
    const gain = ctx.createGain();
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 2048;
    analyser.smoothingTimeConstant = 0.6;
    ctx.createMediaElementSource(el).connect(dry).connect(level).connect(own).connect(eq.input);
    eq.output.connect(gain).connect(speakers(ctx));
    gain.connect(analyser);
    const made = { ctx, dry, level, own, eq, gain, analyser };
    graphs.set(el, made);
    activeGraphs.add(made);
    ensureEqSubscription();
    if (ctx.state === 'suspended') void ctx.resume();
    // a context the browser held back plays nothing: start it on the next play
    el.addEventListener('play', () => {
      if (ctx.state === 'suspended') void ctx.resume();
    });
    return made;
  } catch {
    return null; // no web audio: no boost, no visuals that follow the music
  }
}

function boost(el: HTMLMediaElement, gain: number) {
  if (gain <= 1 && !graphs.has(el)) return;
  const g = graph(el);
  if (g) g.gain.gain.value = gain;
}

/** set a gain: at once (nothing is playing through it yet), or a glide */
function setGain(node: GainNode, ctx: AudioContext, value: number, instant: boolean) {
  const p = node.gain;
  const now = ctx.currentTime;
  p.cancelScheduledValues(now);
  if (instant || ctx.state !== 'running') {
    p.setValueAtTime(value, now);
  } else {
    p.setValueAtTime(p.value, now);
    p.setTargetAtTime(value, now, LEVEL_RAMP);
  }
}

/**
 * volume levelling on an element, through web audio. false when it can't
 * be (no web audio yet): the engine levels with the element's own volume
 * then, which can turn down but never up.
 */
function level(el: HTMLMediaElement, linear: number, instant: boolean): boolean {
  if (linear === 1 && !graphs.has(el)) return false;
  const g = graph(el);
  if (!g) return false;
  setGain(g.level, g.ctx, linear, instant);
  return true;
}

/** wired, a sound from another address falls silent: the browser hides it from the page */
function fromElsewhere(url: string): boolean {
  try {
    return new URL(url, location.href).origin !== location.origin;
  } catch {
    return false;
  }
}

/**
 * may films be evened out here without anybody asking? not with surround
 * speakers, a browser's rules only know two. and safari only gets it from the
 * converter: what it does to a wired film (airplay, a locked phone) is its own
 */
function evensByItself(url?: string): boolean {
  if ((context()?.destination.maxChannelCount ?? 2) > 2) return false;
  if (url === undefined) return true;
  return wantsPieces() ? madeByServer(url).even !== 'off' : !fromElsewhere(url);
}

/** a film's even sound and clear voices on its element. false: the page can't make
 *  sound yet. ``later`` is called once it can */
export function shape(el: HTMLMediaElement, sound: FilmSound, later?: () => void): boolean {
  const src = el.currentSrc || el.src;
  // safari's own player keeps a stream in pieces to itself: wired, it would fall silent
  if (/\.m3u8/.test(src) || fromElsewhere(src)) return true;
  const key = JSON.stringify(sound);
  const asked = sound.even !== 'off' || sound.voices;
  if (!asked && !graphs.get(el)?.film) return true;
  const ctx = graphs.has(el) ? null : context();
  if (ctx && ctx.state !== 'running') {
    // a film wired to sound that hasn't started is a silent film: that comes first
    if (mayWire(ctx)) void ctx.resume().then(later, () => undefined);
    return false;
  }
  const g = graph(el);
  if (!g) return false;
  if (g.film?.sound === key) return true;
  try {
    g.film?.off();
    g.film = undefined;
    if (asked) g.film = { sound: key, off: wireFilmSound(g.ctx, g.level, g.own, sound) };
    // the new way starts from silence, and comes in over a blink instead of a click
    const now = g.ctx.currentTime;
    g.own.gain.cancelScheduledValues(now);
    g.own.gain.setValueAtTime(0, now);
    g.own.gain.linearRampToValueAtTime(1, now + 0.06);
  } catch {
    return false;
  }
  return true;
}

/**
 * the equalizer on the element songs play on. it was only there when
 * something else had wired the element (levelling, a boost, a visual): with
 * those off, turning it on changed nothing
 */
function equalize(el: HTMLMediaElement) {
  heard.add(el);
  ensureEqSubscription();
  if (eqHeard()) graph(el);
}

/** where a sound joins the song on ``main``, so it goes through its equalizer
 *  and boost, and the visuals see it; null: the song isn't wired */
function besides(main: HTMLMediaElement): Beside | null {
  const g = graphs.get(main);
  if (!g || g.ctx.state !== 'running') return null;
  latest(g); // it listens from now on
  return { into: g.eq.input, own: g.own.gain, hear: () => latest(g) };
}

/** what the element plays right now: its latest samples, before anything shapes them */
function latest(g: Graph): Float32Array {
  if (!g.tap) {
    g.tap = g.ctx.createAnalyser();
    g.tap.fftSize = 4096;
    g.dry.connect(g.tap);
  }
  const heard = new Float32Array(g.tap.fftSize);
  g.tap.getFloatTimeDomainData(heard);
  return heard;
}

/**
 * a crossfade's outgoing copy, levelled like the song it continues and
 * through the same equalizer (without it the tail jumped louder: a boosted
 * band turns the rest down first). wired for the fade only: the returned
 * function lets it go
 */
function levelDetached(
  el: HTMLMediaElement,
  linear: number,
  main: HTMLMediaElement,
): (() => void) | null {
  const into = besides(main)?.into;
  // turning down needs no web audio: the element's own volume does it
  if (linear <= 1 && !into) return null;
  const ctx = into ? (into.context as AudioContext) : context();
  if (!ctx || ctx.state !== 'running') return null;
  try {
    const source = ctx.createMediaElementSource(el);
    const gain = ctx.createGain();
    gain.gain.value = linear;
    source.connect(gain).connect(into ?? speakers(ctx));
    return () => {
      try {
        source.disconnect();
        gain.disconnect();
      } catch {
        /* already gone */
      }
    };
  } catch {
    return null;
  }
}

function analyser(el: HTMLMediaElement): AnalyserNode | null {
  return graph(el)?.analyser ?? null;
}

/** left and right as they leave for the speakers, for meters with a needle a side */
function sides(el: HTMLMediaElement): { left: AnalyserNode; right: AnalyserNode } | null {
  const g = graph(el);
  if (!g) return null;
  if (g.sides) return g.sides;
  try {
    // a mono song has one channel: on two, or the right needle never moves
    const both = g.ctx.createGain();
    both.channelCount = 2;
    both.channelCountMode = 'explicit';
    both.channelInterpretation = 'speakers';
    const split = g.ctx.createChannelSplitter(2);
    const one = (channel: number) => {
      const node = g.ctx.createAnalyser();
      node.fftSize = 2048;
      split.connect(node, channel);
      return node;
    };
    g.gain.connect(both).connect(split);
    g.sides = { left: one(0), right: one(1) };
    return g.sides;
  } catch {
    return null;
  }
}

/** where endless plays: in place of the element's own sound, before levelling and eq */
function endlessOut(el: HTMLMediaElement): EndlessOut | null {
  const g = graph(el);
  if (!g) return null;
  latest(g);
  return { ctx: g.ctx, into: g.level, dry: g.dry.gain, hear: () => latest(g) };
}

const endless: EngineDeps['endless'] = async ({ el, ...ask }) => {
  try {
    const made = await endlessSound({
      ...ask,
      out: endlessOut(el),
      finding: () => notify(FINDING),
    });
    if (typeof made !== 'string') return made;
    if (made) notify(whyNot(made));
  } catch {
    if (ask.wanted()) notify(whyNot('failed'), 'error');
  }
  return null;
};

/** a song heard here goes into the listening history, as a play from the old
 *  web player does: the same endpoint, so one pile, one set of rules */
async function listened(item: PlayItem, duration: number | null): Promise<number | null> {
  const numeric = /^\d+$/.test(item.id);
  const out = await apiClient
    .post('library/log-play', {
      json: {
        track: {
          id: item.missing ? null : item.id,
          lib2_track_id: numeric ? Number(item.id) : null,
          title: item.title,
          artist: item.subtitle ?? '',
          album: item.parentTitle ?? '',
        },
        duration_ms: duration ? Math.round(duration * 1000) : 0,
        ...(item.playlistId
          ? { context: { type: 'playlist', id: item.playlistId } }
          : item.mixKey
            ? { context: { type: 'mix', id: item.mixKey } }
            : {}),
      },
    })
    .json<{ play_id?: number | null }>();
  return typeof out.play_id === 'number' ? out.play_id : null;
}

function counted(playId: number) {
  void apiClient.post('library/log-play/eligible', { json: { play_id: playId } }).catch(() => {});
}

/** the "rate it?" question (-ui/ratings/rate-prompt.tsx) listens for this */
export const FINISHED_EVENT = 'soulsync-player-finished';

function announceFinished(item: PlayItem, queue: readonly PlayItem[]) {
  window.dispatchEvent(new CustomEvent(FINISHED_EVENT, { detail: { item, queue } }));
}

/** a song played to its end: its album may just have been listened through */
function ended(item: PlayItem, queue: readonly PlayItem[]) {
  if (item.type === 'track') announceFinished(item, queue);
}

/** dj mode: the sound between two songs. it plays beside the element, which has
 *  to be wired for that */
const blend: EngineDeps['blend'] = async ({ el, ...ask }) => {
  const g = graph(el);
  if (!g || !/^\d+$/.test(ask.from) || !/^\d+$/.test(ask.to)) return null;
  latest(g); // it listens from now on: what it hears says where to slip in
  return fetchBlend(g.ctx, ask);
};

/** batch-fetch waveform, BPM, Camelot key, and Smart Fade cues for upcoming tracks */
async function trackAnalysisBatch(ids: readonly string[]): Promise<Record<string, TrackAnalysis>> {
  const clean = ids.filter((id) => /^\d+$/.test(id)).slice(0, 50);
  if (!clean.length) return {};
  const body = await apiClient
    .get('analysis/tracks', { searchParams: { ids: clean.join(',') }, timeout: 8_000 })
    .json<{ tracks?: Record<string, TrackAnalysis> }>();
  return body.tracks ?? {};
}

/** reorder a music queue for smooth DJ flow (sonic embedding + Camelot + BPM) */
async function flowOrder(trackIds: readonly string[], seedId: string): Promise<string[] | null> {
  const nums = trackIds.filter((id) => /^\d+$/.test(id)).map((id) => Number(id));
  if (nums.length < 3) return null;
  const body = await apiClient
    .post('analysis/automix/flow', {
      json: { track_ids: nums, seed_track_id: /^\d+$/.test(seedId) ? Number(seedId) : nums[0] },
      timeout: 12_000,
    })
    .json<{ success?: boolean; track_ids?: number[] }>();
  if (!body.success || !Array.isArray(body.track_ids)) return null;
  return body.track_ids.map((n) => String(n));
}

function audioContext(): AudioContext | null {
  return sharedCtx && sharedCtx.state === 'running' ? sharedCtx : null;
}

// ── a shared link's visitor: nothing they do is kept on the server ─────

const VISIT_AT = 'soulsync.share.at';

/** where each title was left, for as long as this tab is open */
export function visitPositions(): Record<string, SavedPosition> {
  try {
    return JSON.parse(sessionStorage.getItem(VISIT_AT) ?? '{}') as Record<string, SavedPosition>;
  } catch {
    return {};
  }
}

function saveVisit(item: PlayItem, position: number, _duration: number | null, finished: boolean) {
  if (!finished && position < 5) return;
  try {
    const all = { ...visitPositions(), [`${item.type}:${item.id}`]: { position, finished } };
    sessionStorage.setItem(VISIT_AT, JSON.stringify(all));
  } catch {
    /* private window: it starts from the top next time */
  }
}

function visitorDeps(deps: EngineDeps): EngineDeps {
  return {
    ...deps,
    progress: async (item) => visitPositions()[`${item.type}:${item.id}`] ?? null,
    save: saveVisit,
    watched: undefined,
    ended: undefined,
    listened: undefined,
    counted: undefined,
    saveSubtitleDelay: undefined,
    saveTrackPick: undefined,
    trackAnalysisBatch: undefined,
    blend: undefined,
    flowOrder: undefined,
  };
}

export function browserDeps(): EngineDeps {
  const deps = everyoneDeps();
  return visiting() ? visitorDeps(deps) : deps;
}

function everyoneDeps(): EngineDeps {
  const ios = configureIOSAudioSession(navigator);
  return {
    iosPlays: ios ? () => void configureIOSAudioSession(navigator) : undefined,
    createMedia,
    playable,
    prepare,
    passedOver,
    endless,
    progress,
    transcodeStart,
    boost,
    level,
    shape,
    evensByItself,
    levelDetached,
    equalize,
    besides,
    analyser,
    sides,
    audioContext,
    blend,
    trackAnalysisBatch,
    flowOrder,
    moreLike,
    moreShuffled,
    tracks,
    subtitle,
    saveSubtitleDelay,
    saveTrackPick,
    save,
    ended,
    watched,
    listened,
    counted,
    store,
    now: () => Date.now(),
    mediaSession:
      typeof navigator !== 'undefined' && 'mediaSession' in navigator
        ? navigator.mediaSession
        : null,
    setInterval: (fn, ms) => window.setInterval(fn, ms),
    clearInterval: (h) => window.clearInterval(h as number),
  };
}
