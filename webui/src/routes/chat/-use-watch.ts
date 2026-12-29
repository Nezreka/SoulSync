/**
 * Watch Together on the React page (chat.js's watch party, same bus, same
 * rules). the ballot and party clock are chat-protocol.js's reduceWatch;
 * this hook adds what one SoulSync does: ask its own library what it has,
 * grab what it doesn't, and play its own copy steered to the room.
 *
 * playback is opt-in like the jukebox's tune in (pressing ▶ Play or Join is
 * the gesture), and one pair of ears: joining a showing tunes the jukebox out.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { t as i18nT } from '@/i18n';

import type { ChatApi } from './-chat.api';
import type { ChatProtocolEvent } from './-chat.types';

import { ChatFailure } from './-chat.api';
import { chatProtocol } from './-chat.protocol';
import {
  EMPTY_WATCH,
  driftFix,
  nominateEvent,
  ownedItems,
  ownedNeeded,
  playableQuery,
  watchPosition,
  type LibraryResult,
  type PlayVerdict,
  type WatchState,
} from './-chat.watch';
import { store } from './-use-chat';

export function useWatch(o: {
  room: string | null;
  inRoom: boolean;
  events: readonly ChatProtocolEvent[];
  selfName: string;
  canSend: boolean;
  isMod: boolean;
  api: Pick<ChatApi, 'protocol' | 'watchOwned' | 'watchPlayable' | 'watchGrab' | 'watchLibrary'>;
  toast: (m: string, t?: 'success' | 'error' | 'info') => void;
  /** a bus event went out: fetch the room so its echo shows now */
  onSent?: () => void;
  /** joining a showing: the jukebox goes quiet */
  onJoin: () => void;
}) {
  const { room, inRoom, events, selfName, canSend, isMod, api, toast, onJoin } = o;
  const onSentRef = useRef(o.onSent);
  onSentRef.current = o.onSent;
  const cp = chatProtocol();
  const st: WatchState = useMemo(
    () => (cp?.reduceWatch ? cp.reduceWatch([...events]) : EMPTY_WATCH),
    [cp, events],
  );

  const [owned, setOwned] = useState<Record<string, boolean>>({});
  const [art, setArt] = useState<Record<string, string>>({});
  const [denied, setDenied] = useState(false);
  const [grabbed, setGrabbed] = useState<Record<string, true>>({});
  const [joined, setJoined] = useState('');
  const [play, setPlay] = useState<PlayVerdict | null>(null);
  const [err, setErr] = useState('');
  const [ahead, setAhead] = useState<Record<string, PlayVerdict | null>>({});
  const [vol, setVolState] = useState(() => {
    const v = Number.parseInt(store.get('chat_watch_vol') ?? '100', 10);
    return v >= 0 && v <= 100 ? v : 100;
  });
  const video = useRef<HTMLVideoElement | null>(null);
  const fetching = useRef('');
  const retryAt = useRef(0);
  const autoStart = useRef('');
  const autoJoin = useRef('');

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

  // ── our library's answer for every title on the card ─────────────────
  const need = useMemo(() => ownedNeeded(st, owned), [st, owned]);
  const needSig = need
    .map((e) => e.key)
    .sort()
    .join(',');
  useEffect(() => {
    if (!inRoom || denied || !needSig || Date.now() < retryAt.current) return;
    if (fetching.current === needSig) return;
    fetching.current = needSig;
    api
      .watchOwned(ownedItems(need))
      .then((r) => {
        fetching.current = '';
        if (r.owned) setOwned((m) => ({ ...m, ...r.owned }));
        if (r.art) setArt((m) => ({ ...m, ...r.art }));
      })
      .catch((e: unknown) => {
        fetching.current = '';
        // a profile with no video side: no ownership at all, not an error
        if (e instanceof ChatFailure && e.status === 403) setDenied(true);
        else retryAt.current = Date.now() + 60_000;
      });
    // need is read through needSig: the same titles are one probe
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inRoom, denied, needSig, api]);

  // ── the showing we play ──────────────────────────────────────────────
  const teardown = useCallback(() => {
    setJoined('');
    setPlay(null);
    setErr('');
  }, []);

  const probe = useCallback(
    (key: string, params: URLSearchParams, early: boolean) => {
      if (early) setAhead((m) => (key in m ? m : { ...m, [key]: null }));
      api
        .watchPlayable(params)
        .then((v) => {
          if (early) setAhead((m) => ({ ...m, [key]: v ?? null }));
          else setPlay(v ?? null);
        })
        .catch(() => {
          // an assist only: the browser has the last word
          if (early)
            setAhead((m) => {
              const { [key]: _, ...rest } = m;
              return rest;
            });
        });
    },
    [api],
  );

  const join = useCallback(() => {
    const now = st.now;
    if (!now) return;
    onJoin();
    setJoined(now.key);
    setErr('');
    setPlay(null);
    probe(now.key, playableQuery(now), false);
  }, [st.now, onJoin, probe]);

  // the verdict before the click: finding out your copy has no sound after
  // joining is too late
  const nowKey = st.now?.key ?? '';
  useEffect(() => {
    if (!st.now || owned[nowKey] !== true || joined === nowKey || nowKey in ahead) return;
    probe(nowKey, playableQuery(st.now), true);
  }, [st.now, nowKey, owned, joined, ahead, probe]);

  // intents settle against the fold, never against a key guessed here
  useEffect(() => {
    if (autoStart.current) {
      const pending = st.noms.find((n) => n.key === autoStart.current);
      if (pending) {
        autoJoin.current = pending.key;
        autoStart.current = '';
        void send({ k: 'watch.start', o: pending.key });
      }
    }
    if (autoJoin.current && st.now?.key === autoJoin.current) {
      // only with a copy here: otherwise the Grab path stays as it is
      if (owned[st.now.key] === true && joined !== st.now.key) {
        autoJoin.current = '';
        join();
      } else if (owned[st.now.key] === false) {
        autoJoin.current = '';
      }
    }
  }, [st, owned, joined, join, send]);

  // a new showing, the end of one, or leaving the room: off the screen
  useEffect(() => {
    if (joined && (!inRoom || !st.now || st.now.key !== joined)) teardown();
  }, [joined, inRoom, st.now, teardown]);

  // steer our copy to the room every 5s; the room never hears about our player
  const nowRef = useRef(st.now);
  nowRef.current = st.now;
  useEffect(() => {
    if (!joined) return;
    const sync = () => {
      const v = video.current;
      const now = nowRef.current;
      if (!v || !now || now.key !== joined) return;
      const fix = driftFix({
        wantMs: watchPosition(now, Date.now()) ?? 0,
        paused: now.paused,
        videoPaused: v.paused,
        currentTime: v.currentTime,
        duration: v.duration,
      });
      if (fix.pause) v.pause();
      if (fix.play) void v.play()?.catch(() => undefined); // autoplay rules: the controls are there
      if (fix.seekTo !== null) {
        try {
          v.currentTime = fix.seekTo;
        } catch {
          /* not seekable yet */
        }
      }
    };
    const first = setTimeout(sync, 0);
    const t = setInterval(sync, 5000);
    return () => {
      clearTimeout(first);
      clearInterval(t);
    };
  }, [joined]);

  const grab = useCallback(
    async (key: string) => {
      const entry = [...st.noms, ...(st.now ? [st.now] : [])].find((e) => e.key === key);
      if (!entry || grabbed[key]) return;
      setGrabbed((g) => ({ ...g, [key]: true }));
      // the bus fields ride along so the grab lands even with TMDB down
      const p: Record<string, unknown> = {
        kd: entry.kd === 't' ? 't' : 'm',
        id: entry.id,
        ti: entry.ti || '',
      };
      if (entry.y) p.y = entry.y;
      if (entry.po) p.po = entry.po;
      if (entry.kd === 't') {
        p.s = entry.s;
        p.e = entry.e;
      }
      const drop = () =>
        setGrabbed((g) => {
          const { [key]: _, ...rest } = g;
          return rest;
        });
      try {
        const r = await api.watchGrab(p);
        if (!r.success) {
          throw new Error(
            r.error ||
              i18nT('chat.watch.grabFailed', {
                defaultValue: 'Grab failed. Is the video side set up?',
              }),
          );
        }
        // the room's wishlist toast: a plain interface notice, translated when shown
        toast(
          i18nT('chat.watch.grabbingToast', {
            defaultValue: "🎬 Grabbing: it's on the video wishlist and searching now",
          }),
          'success',
        );
      } catch (e) {
        drop();
        toast(
          e instanceof Error
            ? e.message
            : i18nT('chat.watch.grabFailed', {
                defaultValue: 'Grab failed. Is the video side set up?',
              }),
          'error',
        );
      }
    },
    [st, grabbed, api, toast],
  );

  return {
    st,
    shown: inRoom && (st.noms.length > 0 || !!st.now),
    owned,
    art,
    denied,
    grabbed,
    joined,
    play,
    err,
    ahead,
    vol,
    video,
    /** the starter or a moderator runs the showing */
    boss: canSend && !!st.now && (st.now.by === selfName || isMod),
    join,
    leave: teardown,
    grab,
    setErr,
    setVol: (v: number) => {
      if (!(v >= 0 && v <= 100)) return;
      setVolState(v);
      store.set('chat_watch_vol', String(v));
      if (video.current) video.current.volume = v / 100;
    },
    vote: (key: string) => void send({ k: 'watch.vote', o: key }),
    /** ▶ Play on a nomination IS the gesture: start it, and join when it's on */
    start: (key: string) => {
      autoJoin.current = key;
      void send({ k: 'watch.start', o: key });
    },
    unnominate: (key: string) => void send({ k: 'watch.unnom', o: key }),
    pause: () => void send({ k: 'watch.pause' }),
    resume: () => void send({ k: 'watch.resume' }),
    end: async () => {
      const now = st.now;
      if (!now) return;
      // a moderator ending someone else's showing gets a beat to reconsider
      if (now.by !== selfName && isMod) {
        const yes = await (window.showConfirmDialog?.({
          title: i18nT('chat.watch.endTitle', { defaultValue: 'End the party?' }),
          message: i18nT('chat.watch.endMessage', {
            defaultValue: "This ends {{by}}'s showing for the whole room.",
            by: now.by,
          }),
          confirmText: i18nT('chat.watch.endConfirm', { defaultValue: 'End it' }),
          destructive: true,
        }) ?? Promise.resolve(true));
        if (yes === false) return;
      }
      void send({ k: 'watch.end' });
    },
    /** nominate from the picker; now = start it the moment the fold has it */
    nominate: async (r: LibraryResult, ep?: { s: number; e: number }, now?: boolean) => {
      const n = nominateEvent(r, ep);
      if (now) autoStart.current = n.key;
      if (await send(n.p)) {
        toast(
          now
            ? i18nT('chat.watch.startingToast', { defaultValue: '🎬 Starting…' })
            : i18nT('chat.watch.nominatedToast', { defaultValue: '🎬 Nominated: the room votes' }),
          'success',
        );
      } else {
        autoStart.current = '';
        toast(
          i18nT('chat.watch.nominateFailed', { defaultValue: 'That could not be nominated' }),
          'error',
        );
      }
    },
    search: api.watchLibrary,
  };
}
