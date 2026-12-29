/**
 * the room jukebox on the React page (chat.js's jukebox, same bus, same
 * rules). the queue is chat-protocol.js's fold; this hook adds what one
 * browser does with it: tune in (a YouTube player, the user gesture browsers
 * need for sound), keep the player on the room's track at the live position,
 * and, as the room's elected DJ, move the queue on and feed auto-DJ.
 *
 * the player follows the ROOM, not the panel: reading a DM keeps the music.
 * the player is the app's (-chat.jukebox-player.ts), so leaving the page keeps
 * it playing; leaving the room or tuning out stops it.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { t as i18nT } from '@/i18n';

import type { ChatApi } from './-chat.api';
import type { ChatProtocolEvent } from './-chat.types';

import {
  EMPTY_JBX,
  elapsedOf,
  fallbackQuery,
  noteNow,
  radioAvoid,
  skipNeeded,
  subEvent,
  watchdogStep,
  type JbxResult,
  type JbxState,
  type JbxTrack,
  type NowSeen,
} from './-chat.jukebox';
import {
  attachSlot,
  onPlayerChange,
  playerAlive,
  playerDuration,
  playerLive,
  playerState,
  playingNow,
  setAudioOnly,
  setPageEnded,
  setVolume,
  syncPlayer,
  startPlayer,
  stopPlayer,
  tunedRoom,
} from './-chat.jukebox-player';
import { chatProtocol } from './-chat.protocol';
import { store } from './-use-chat';

const YT_ENDED = 0;

export interface JukeboxView {
  st: JbxState;
  /** what to show as playing (the room's track, or ours while it still plays) */
  now: JbxTrack | null;
  elapsed: number | null;
  duration: number | null;
  ended: boolean;
  nextId: string | null;
  tuned: number;
  needed: number;
}

export function useJukebox(o: {
  /** the room the bus is for (the last room, also while a DM is open) */
  room: string | null;
  /** looking at that room right now (the DJ only works from the room) */
  inRoom: boolean;
  events: readonly ChatProtocolEvent[];
  users: readonly string[];
  selfName: string;
  canSend: boolean;
  api: Pick<ChatApi, 'protocol' | 'room' | 'jukeboxResolve' | 'jukeboxRadio'>;
  toast: (m: string, t?: 'success' | 'error' | 'info') => void;
  /** a bus event went out: fetch the room so its echo shows now */
  onSent?: () => void;
  /** tuning in: one pair of ears, so a watch party we're in stops */
  onTuneIn?: () => void;
}) {
  const { room, inRoom, events, users, selfName, canSend, api, toast } = o;
  const onSentRef = useRef(o.onSent);
  onSentRef.current = o.onSent;
  const onTuneInRef = useRef(o.onTuneIn);
  onTuneInRef.current = o.onTuneIn;
  const cp = chatProtocol();
  const [open, setOpen] = useState(false);
  const [histOpen, setHistOpen] = useState(false);
  const [videoHidden, setVideoHidden] = useState(() => store.get('chat_jbx_audio') === '1');
  const [vol, setVolState] = useState(() => {
    const v = Number.parseInt(store.get('chat_jbx_vol') ?? '100', 10);
    return v >= 0 && v <= 100 ? v : 100;
  });
  const [, setTick] = useState(0);

  // the player is the app's, not this page's (-chat.jukebox-player.ts): it
  // keeps playing when you leave the page, and this panel borrows its screen
  const [, setPlayerTick] = useState(0);
  useEffect(() => onPlayerChange(() => setPlayerTick((n) => n + 1)), []);
  const tunedIn = !!room && tunedRoom() === room;
  // back on the page while tuned in: the panel (the player and Tune out) shows
  const shownTuned = useRef(false);
  useEffect(() => {
    if (tunedIn && !shownTuned.current) setOpen(true);
    shownTuned.current = tunedIn;
  }, [tunedIn]);
  const seen = useRef<NowSeen | null>(null);
  const lastAdvanceAt = useRef(0);
  const starvedAt = useRef(0);
  const lastAutoAt = useRef(0);

  const st: JbxState = useMemo(
    () => (cp?.reduceJukebox ? cp.reduceJukebox([...events]) : EMPTY_JBX),
    [cp, events],
  );
  const tuned = useMemo(
    () => (cp?.reduceTuned ? Object.keys(cp.reduceTuned([...events])).length : 0),
    [cp, events],
  );
  const needed = skipNeeded(tuned);

  /** the room's DJ: the first name among clients that speak the bus (us included) */
  const isDj = useCallback((): boolean => {
    if (!cp?.electCoordinator || !canSend || !selfName) return false;
    const speakers = new Set(events.map((e) => e.username));
    const pool = users.filter((n) => speakers.has(n));
    if (!pool.includes(selfName)) pool.push(selfName);
    return cp.electCoordinator(pool) === selfName;
  }, [cp, canSend, selfName, events, users]);

  const send = useCallback(
    async (p: Record<string, unknown>): Promise<boolean> => {
      if (!room || !canSend) return false;
      try {
        await api.protocol(room, p as { k: string });
        // the echo folds in at once, not at the next poll
        onSentRef.current?.();
        return true;
      } catch {
        return false;
      }
    },
    [api, room, canSend],
  );

  const effDuration = useCallback((now: JbxTrack | null): number | null => {
    if (!now) return null;
    if (now.d) return now.d;
    // a pasted link has no length on the bus: a live player knows it
    return playerDuration(now.id);
  }, []);

  // ── the player ───────────────────────────────────────────────────────
  const deps = useMemo(
    () => ({
      protocol: (r: string, p: { k: string; [key: string]: unknown }) => api.protocol(r, p),
      room: (r: string) => api.room(r),
      self: selfName,
    }),
    [api, selfName],
  );

  const tuneOut = useCallback(() => {
    stopPlayer();
  }, []);

  /** point the player at the room's track, at the live position */
  const sync = useCallback((now: JbxTrack | null) => {
    if (tunedRoom()) syncPlayer(now);
  }, []);

  // the latest values for callbacks the player keeps
  const volRef = useRef(vol);
  volRef.current = vol;
  const isDjRef = useRef(isDj);
  isDjRef.current = isDj;
  const stRef = useRef(st);
  stRef.current = st;
  // the player's "ended" fires long after this render: it calls the latest
  const advanceRef = useRef<() => Promise<void>>(async () => undefined);

  // ── what's showing ───────────────────────────────────────────────────
  seen.current = noteNow(seen.current, st.now, Date.now());
  let now = st.now;
  let elapsed = elapsedOf(now, seen.current, Date.now());
  let duration = effDuration(now);
  let ended = !!(now && duration && elapsed !== null && elapsed > duration + 5);
  // the bus's track can scroll out of the log, or a wrong length can say
  // "ended" over a song that's still going: our own playing player wins
  const ours = tunedIn ? playingNow() : null;
  if ((!now || ended) && ours && playerLive()) {
    now = ours;
    elapsed = elapsedOf(now, seen.current, Date.now());
    duration = effDuration(now);
    ended = false;
  }
  const nowRef = useRef<JbxTrack | null>(null);
  nowRef.current = now && !ended ? now : null;
  const playable = now && !ended ? now : null;
  const playableId = playable?.id ?? null;

  useEffect(() => {
    if (tunedIn && playableId) sync(nowRef.current);
  }, [tunedIn, playableId, sync]);

  // ── DJ duties ────────────────────────────────────────────────────────
  const advance = useCallback(async () => {
    if (!cp?.nextTrack || !canSend) return;
    // outlast a slow slskd round trip: one move per 15s
    if (Date.now() - lastAdvanceAt.current < 15_000) return;
    const next = cp.nextTrack(stRef.current);
    if (!next) return;
    lastAdvanceAt.current = Date.now();
    const p: Record<string, unknown> = {
      k: 'jbx.now',
      id: next.id,
      ti: next.ti,
      at: Math.floor(Date.now() / 1000),
    };
    if (next.d) p.d = next.d;
    await send(p);
  }, [cp, canSend, send]);
  advanceRef.current = advance;

  const autoQueue = useCallback(async () => {
    const s = stRef.current;
    if (Date.now() - lastAutoAt.current < 25_000) return;
    const seed = s.now ?? s.history[0];
    if (!seed?.ti) return;
    lastAutoAt.current = Date.now();
    const avoid = radioAvoid(s);
    const queueFrom = async (q: string, why: string) => {
      if (!q) return;
      try {
        const r = await api.jukeboxResolve(q);
        const pick = (r.results ?? []).find((x) => x?.id && !avoid.ids.has(x.id));
        if (pick) await send(subEvent(pick, { why }));
      } catch {
        /* a paste-only server: auto-DJ idles */
      }
    };
    try {
      const r = await api.jukeboxRadio(seed.ti, avoid.text);
      if (r.query) await queueFrom(r.query, r.why ?? '');
      else await queueFrom(fallbackQuery(seed.ti), '');
    } catch {
      await queueFrom(fallbackQuery(seed.ti), '');
    }
  }, [api, send]);

  const watchdog = useCallback(() => {
    if (!inRoom || document.visibilityState === 'hidden') return;
    const s = stRef.current;
    seen.current = noteNow(seen.current, s.now, Date.now());
    const playerEnded = tunedRoom() === room && playerAlive() && playerState() === YT_ENDED;
    const step = watchdogStep({
      st: s,
      elapsed: elapsedOf(s.now, seen.current, Date.now()),
      effDuration: effDuration(s.now),
      playerEnded,
      needed,
      isDj: isDj(),
      hasListeners: tunedRoom() === room || tuned > 0,
      starvedAt: starvedAt.current,
      nowMs: Date.now(),
    });
    starvedAt.current = step.starvedAt;
    if (step.autoQueue) void autoQueue();
    if (step.advance) void advance();
  }, [inRoom, room, effDuration, needed, isDj, tuned, autoQueue, advance]);

  // the watchdog runs whenever we're in the room, panel open or not (the DJ
  // must move the room even with it closed); the panel's clock ticks too
  useEffect(() => {
    if (!inRoom) return;
    const t = setInterval(() => {
      watchdog();
      setTick((n) => n + 1);
    }, 5000);
    return () => clearInterval(t);
  }, [inRoom, watchdog]);

  // a new room tunes out (and says so to the old room). leaving the page
  // does not: the player is the app's and keeps playing, as chat.js's did
  useEffect(() => {
    const t = tunedRoom();
    if (t && room && t !== room) tuneOut();
    seen.current = null;
    starvedAt.current = 0;
  }, [room, tuneOut]);

  // audio only collapses the app's player (it never stops it)
  useEffect(() => setAudioOnly(videoHidden), [videoHidden]);

  // while the page shows the room it moves the queue when our track ends (it
  // knows the DJ). on a DM its bus log isn't kept up, so there, as off the
  // page, the player does it from the room's own answer
  useEffect(() => {
    if (!inRoom) return;
    setPageEnded(() => {
      if (isDjRef.current()) void advanceRef.current();
    });
    return () => setPageEnded(null);
  }, [inRoom]);

  // ── what the panel does ──────────────────────────────────────────────
  const tuneIn = useCallback(() => {
    if (!room || !canSend || !stRef.current.now) return;
    onTuneInRef.current?.();
    setVolume(volRef.current);
    void startPlayer(room, deps, nowRef.current).then((ok) => {
      // youtube.com didn't answer: say so rather than sit silent
      if (!ok) {
        toast(
          i18nT('chat.jukebox.youtubeFailed', {
            defaultValue: "YouTube didn't load, so the jukebox can't play here",
          }),
          'error',
        );
      }
    });
  }, [room, canSend, deps, toast]);

  const pick = useCallback(
    async (r: JbxResult | null | undefined) => {
      if (!r?.id) return;
      if (await send(subEvent(r))) {
        setOpen(true);
        toast(
          i18nT('chat.jukebox.added', { defaultValue: '♫ Added to the room queue' }),
          'success',
        );
      } else {
        toast(
          i18nT('chat.jukebox.queueFailed', { defaultValue: 'That could not be queued' }),
          'error',
        );
      }
    },
    [send, toast],
  );

  const setVol = useCallback((v: number) => {
    if (!(v >= 0 && v <= 100)) return;
    setVolState(v);
    store.set('chat_jbx_vol', String(v));
    setVolume(v);
  }, []);

  const view: JukeboxView = {
    st,
    now: playable,
    elapsed,
    duration,
    ended,
    nextId: st.queue.length > 1 && cp?.nextTrack ? (cp.nextTrack(st)?.id ?? null) : null,
    tuned,
    needed,
  };

  return {
    view,
    open,
    tunedIn,
    histOpen,
    videoHidden,
    vol,
    /** the panel's slot: the app's player is laid over it while it's shown */
    host: attachSlot,
    toggle: () =>
      setOpen((v) => {
        // closing the panel tunes out, as chat.js does
        if (v && tunedRoom() === room) tuneOut();
        return !v;
      }),
    setOpen,
    tuneIn,
    tuneOut,
    pick,
    setVol,
    toggleHistory: () => setHistOpen((v) => !v),
    toggleVideo: () =>
      setVideoHidden((v) => {
        store.set('chat_jbx_audio', v ? '0' : '1');
        return !v;
      }),
    vote: (id: string) => void send({ k: 'jbx.vote', o: id }),
    skip: (id: string) => void send({ k: 'jbx.skip', o: id }),
    unsub: (id: string) => void send({ k: 'jbx.unsub', id }),
    toggleRadio: () => {
      const on = stRef.current.radio;
      void send({ k: 'jbx.radio', on: on ? 0 : 1 });
      toast(
        on
          ? i18nT('chat.jukebox.radioOff', { defaultValue: '📻 Auto-DJ off' })
          : i18nT('chat.jukebox.radioOn', {
              defaultValue: '📻 Auto-DJ on: the queue keeps itself fed',
            }),
        'info',
      );
    },
    /** /tune: in when something plays, out when we're in */
    tuneToggle: () => {
      if (tunedRoom() === room) tuneOut();
      else if (stRef.current.now) {
        setOpen(true);
        tuneIn();
      } else
        toast(i18nT('chat.jukebox.nothingPlaying', { defaultValue: 'Nothing is playing' }), 'info');
    },
    resolve: api.jukeboxResolve,
  };
}
