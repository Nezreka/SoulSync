/**
 * reactions while you watch. a react button (and r) opens the tray; your
 * reaction bursts up big from the bar with a little spray of copies.
 * other people's float up the right edge, small and see-through, with
 * their name, as playback passes the moment they reacted (not on a jump,
 * three at most at once). the seek bar carries the heat (see seek-bar.tsx)
 * and Send pauses and sends this moment to someone.
 *
 * none of it in a watch party (it has its own live reactions), on a guide
 * channel or for the guest; whose reactions show is the viewer's choice.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';

import type { PlayerState } from '../../-engine/engine';
import type { PlayItem } from '../../-engine/types';
import type { Moments, ShareItem } from '../../-player.types';

import { momentsQuery, reactAt } from '../../-player.api';
import { ReactIcon, SendIcon } from '../icons';
import { notifyError } from '../notice';
import { useActiveWatchPartyId } from '../playback/party-reactions';
import { getEngine } from '../playback/use-player';
import { AnimatedEmoji, reducedMotion } from './animated-emoji';
import { ReactionTray } from './reaction-tray';
import { shareArtwork, useSocial } from './reactions';
import { openSendSheet } from './send-store';
import e from './social.module.css';

/** what gets reactions while it plays */
export const VIDEO_SOCIAL: ReadonlySet<string> = new Set(['movie', 'episode', 'youtube']);

/** the most floating up at once */
const MAX_FLOATING = 3;
const FLOAT_MS = 4200;
const BURST_MS = 1700;
/** a step bigger than this between two updates is a jump, not playback */
const JUMP = 2.5;

/** a playing item as a share */
export function shareItemOf(item: PlayItem): ShareItem {
  return {
    item_type: item.type,
    item_id: item.id,
    title: item.title,
    subtitle: item.subtitle ?? null,
    artwork: shareArtwork(item.backdrop ?? item.artwork),
    parent_id: item.parentId ?? null,
  };
}

/** is the social layer on for what's playing; its moments when it is */
export function useMomentsFor(
  item: PlayItem | null,
  state: Pick<PlayerState, 'live' | 'duration'>,
): { on: boolean; moments: Moments | null } {
  const social = useSocial();
  const party = useActiveWatchPartyId();
  const on =
    !!social && !!item && VIDEO_SOCIAL.has(item.type) && !item.embed && !state.live && !party;
  const duration = state.duration > 0 ? state.duration : 0;
  const q = useQuery({
    ...momentsQuery(item?.type ?? '', item?.id ?? '', duration),
    enabled: on && duration > 0,
    refetchInterval: 90_000,
    retry: false,
  });
  return { on, moments: on && q.data && q.data.see !== 'off' ? q.data : null };
}

// ── bursts: your own reaction, from wherever you made it ───────────────

interface Burst {
  uid: number;
  id: string;
  x: number;
  y: number;
}
let bursts: Burst[] = [];
let nextUid = 1;
const burstListeners = new Set<() => void>();
const emitBursts = () => burstListeners.forEach((l) => l());

export function burst(id: string, from: { x: number; y: number }) {
  const b = { uid: nextUid++, id, x: from.x, y: from.y };
  bursts = [...bursts.slice(-3), b];
  emitBursts();
  window.setTimeout(() => {
    bursts = bursts.filter((x) => x !== b);
    emitBursts();
  }, BURST_MS);
}

function useBursts(): Burst[] {
  return useSyncExternalStore(
    (l) => {
      burstListeners.add(l);
      return () => burstListeners.delete(l);
    },
    () => bursts,
    () => bursts,
  );
}

/** the spray around a burst: a few small copies flung outward */
const SPRAY = [
  { dx: -78, dy: -96, r: -24 },
  { dx: 70, dy: -112, r: 18 },
  { dx: -40, dy: -150, r: -8 },
  { dx: 46, dy: -60, r: 30 },
  { dx: -96, dy: -40, r: -34 },
  { dx: 104, dy: -34, r: 26 },
];

function BurstView({ b }: { b: Burst }) {
  const still = reducedMotion();
  return (
    <span className={e.burst} style={{ left: b.x, top: b.y }} aria-hidden="true">
      <AnimatedEmoji id={b.id} size={104} play="once" className={e.burstMain} />
      {still
        ? null
        : SPRAY.map((s, i) => (
            <span
              key={i}
              className={e.burstBit}
              style={
                {
                  '--dx': `${s.dx}px`,
                  '--dy': `${s.dy}px`,
                  '--rot': `${s.r}deg`,
                  animationDelay: `${60 + i * 25}ms`,
                } as React.CSSProperties
              }
            >
              <AnimatedEmoji id={b.id} size={30} play="once" delay={i * 40} />
            </span>
          ))}
    </span>
  );
}

// ── others' reactions, floating up as playback passes them ─────────────

interface Floating {
  uid: number;
  emoji: string;
  name: string;
  lane: number;
}

function useFloating(moments: Moments | null, state: PlayerState): Floating[] {
  const [floating, setFloating] = useState<Floating[]>([]);
  const prev = useRef<number | null>(null);
  const live = useRef<Floating[]>([]);
  live.current = floating;
  const timers = useRef<number[]>([]);
  useEffect(() => () => timers.current.forEach((t) => window.clearTimeout(t)), []);

  useEffect(() => {
    const was = prev.current;
    const now = state.position;
    prev.current = now;
    if (was === null || !moments || state.status !== 'playing') return;
    const step = now - was;
    if (step <= 0 || step > JUMP) return;
    const due = moments.reactions.filter((r) => !r.mine && r.at > was && r.at <= now);
    if (!due.length) return;
    const room = MAX_FLOATING - live.current.length;
    if (room <= 0) return;
    const used = new Set(live.current.map((f) => f.lane));
    const add: Floating[] = [];
    for (const r of due.slice(0, room)) {
      let lane = 0;
      while (used.has(lane)) lane++;
      used.add(lane);
      add.push({ uid: nextUid++, emoji: r.emoji, name: r.name || 'Someone', lane });
    }
    setFloating((f) => [...f, ...add]);
    for (const f of add) {
      timers.current.push(
        window.setTimeout(
          () => setFloating((list) => list.filter((x) => x.uid !== f.uid)),
          FLOAT_MS,
        ),
      );
    }
  }, [state.position, state.status, moments]);

  return floating;
}

/** over the picture: the floating reactions and your bursts */
export function MomentsLayer({ state, moments }: { state: PlayerState; moments: Moments | null }) {
  const floating = useFloating(moments, state);
  const mine = useBursts();
  if (!floating.length && !mine.length) return null;
  return (
    <div className={e.layer} aria-hidden="true">
      <div className={e.floatLane}>
        {floating.map((f) => (
          <span
            key={f.uid}
            className={e.float}
            style={{ '--lane': String(f.lane) } as React.CSSProperties}
          >
            <AnimatedEmoji id={f.emoji} size={46} play="loop" />
            <span className={e.floatName}>{f.name}</span>
          </span>
        ))}
      </div>
      {mine.map((b) => (
        <BurstView key={b.uid} b={b} />
      ))}
    </div>
  );
}

// ── the buttons ────────────────────────────────────────────────────────

/** keeps the tray open a moment after a pick, so a few in a row is easy */
const TRAY_LINGER_MS = 2600;

export function ReactButton({ item, className }: { item: PlayItem; className: string }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const linger = useRef<number | undefined>(undefined);

  const close = useCallback((focus = true) => {
    window.clearTimeout(linger.current);
    setOpen(false);
    if (focus) button.current?.focus({ preventScroll: true });
  }, []);

  // r opens the tray, anywhere in the player that isn't a field
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key !== 'r' || ev.metaKey || ev.ctrlKey || ev.altKey) return;
      const t = ev.target as HTMLElement | null;
      if (t?.closest('input, textarea, select, [contenteditable="true"]')) return;
      if (document.querySelector('[aria-modal="true"]')) return;
      ev.preventDefault();
      setOpen((v) => !v);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, []);

  useEffect(() => {
    if (!open) return;
    const away = (ev: MouseEvent) => {
      if (!wrap.current?.contains(ev.target as Node)) close(false);
    };
    document.addEventListener('mousedown', away);
    return () => document.removeEventListener('mousedown', away);
  }, [open, close]);
  useEffect(() => () => window.clearTimeout(linger.current), []);

  const pick = (id: string) => {
    const at = getEngine().getState().position;
    const duration = getEngine().getState().duration;
    const box = button.current?.getBoundingClientRect();
    burst(
      id,
      box
        ? { x: box.left + box.width / 2, y: box.top }
        : { x: innerWidth / 2, y: innerHeight * 0.8 },
    );
    // yours shows on the heat line at once; the server's answer replaces it
    const key = momentsQuery(item.type, item.id, duration).queryKey;
    queryClient.setQueryData<Moments>(key, (old) =>
      old
        ? {
            ...old,
            reactions: [
              ...old.reactions,
              { id: -Date.now(), at, emoji: id, profile_id: 0, name: 'You', mine: true },
            ],
          }
        : old,
    );
    reactAt(item.type, item.id, at, id)
      .then(() => queryClient.invalidateQueries({ queryKey: key }))
      .catch(notifyError("That reaction didn't save"));
    window.clearTimeout(linger.current);
    linger.current = window.setTimeout(() => close(false), TRAY_LINGER_MS);
  };

  return (
    <div className={e.reactWrap} ref={wrap}>
      <button
        ref={button}
        type="button"
        className={className}
        aria-label="React"
        title="React (r)"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => (open ? close() : setOpen(true))}
        data-nav
      >
        <ReactIcon />
      </button>
      {open ? (
        <ReactionTray
          className={e.playerTray}
          label="React to this moment"
          autoFocus
          size={40}
          onClose={() => close()}
          onPick={pick}
        />
      ) : null}
    </div>
  );
}

/** pauses, and sends this moment to someone */
export function SendMomentButton({ item, className }: { item: PlayItem; className: string }) {
  return (
    <button
      type="button"
      className={className}
      aria-label="Send this moment"
      title="Send this moment to someone"
      onClick={() => {
        const engine = getEngine();
        const at = engine.getState().position;
        engine.pause();
        // a sheet can't show over a full screen element that isn't its parent
        if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
        openSendSheet({ item: shareItemOf(item), at: at > 1 ? at : null });
      }}
      data-nav
    >
      <SendIcon />
    </button>
  );
}
