/**
 * one animated reaction: google's noto animated emoji, drawn by lottie's
 * light player (svg only, loaded the first time one is on screen). the
 * plain emoji shows until the animation is ready, when lottie can't load,
 * and off screen; with reduced motion it stays still.
 *
 * play: 'loop' keeps going while on screen, 'once' plays through and rests
 * (again whenever `replay` changes), 'still' rests on its first frame and
 * plays while `active` is true (a hover, a focus).
 */

import { useEffect, useRef, useState, type CSSProperties } from 'react';

import { appURL } from '@/platform/url-base';

import { reaction } from './reactions';
import e from './social.module.css';

type Lottie = typeof import('lottie-web/build/player/lottie_light').default;
type Anim = ReturnType<Lottie['loadAnimation']>;

let lottie: Promise<Lottie> | null = null;
const loadLottie = () =>
  (lottie ??= import('lottie-web/build/player/lottie_light').then((m) => m.default));

const data = new Map<string, Promise<unknown>>();
/** each animation's json, fetched once and shared by every copy on screen */
function animationData(codepoint: string): Promise<unknown> {
  let got = data.get(codepoint);
  if (!got) {
    got = fetch(appURL(`/static/emoji/${codepoint}.json`)).then((r) => {
      if (!r.ok) throw new Error(`emoji ${codepoint}: ${r.status}`);
      return r.json();
    });
    got.catch(() => data.delete(codepoint));
    data.set(codepoint, got);
  }
  return got;
}

export function reducedMotion(): boolean {
  try {
    return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
  } catch {
    return false;
  }
}

/** on screen (or near it); never, where there's no IntersectionObserver */
function useOnScreen(el: React.RefObject<HTMLElement | null>): boolean {
  const [on, setOn] = useState(false);
  useEffect(() => {
    const node = el.current;
    if (!node || typeof IntersectionObserver === 'undefined') return;
    const io = new IntersectionObserver((entries) => setOn(entries.some((x) => x.isIntersecting)), {
      rootMargin: '120px',
    });
    io.observe(node);
    return () => io.disconnect();
  }, [el]);
  return on;
}

export function AnimatedEmoji({
  id,
  size = 32,
  play = 'loop',
  active,
  replay,
  delay = 0,
  label,
  className,
}: {
  /** a reaction id, or the emoji itself */
  id: string;
  /** css pixels */
  size?: number;
  play?: 'loop' | 'once' | 'still';
  /** 'still': play while true */
  active?: boolean;
  /** 'once': a new value plays it again */
  replay?: unknown;
  /** ms before it starts */
  delay?: number;
  /** read out; none: decorative */
  label?: string;
  className?: string;
}) {
  const r = reaction(id);
  const box = useRef<HTMLSpanElement>(null);
  const stage = useRef<HTMLSpanElement>(null);
  const anim = useRef<Anim | null>(null);
  const [ready, setReady] = useState(false);
  const onScreen = useOnScreen(box);
  const codepoint = r?.codepoint;

  // load the animation the first time it's on screen
  useEffect(() => {
    if (!codepoint || !onScreen || anim.current) return;
    let gone = false;
    void Promise.all([loadLottie(), animationData(codepoint)])
      .then(([player, json]) => {
        if (gone || !stage.current || anim.current) return;
        const a = player.loadAnimation({
          container: stage.current,
          renderer: 'svg',
          loop: false,
          autoplay: false,
          animationData: json,
          rendererSettings: { preserveAspectRatio: 'xMidYMid meet', progressiveLoad: true },
        });
        a.addEventListener('DOMLoaded', () => !gone && setReady(true));
        anim.current = a;
      })
      .catch(() => undefined);
    return () => {
      gone = true;
    };
  }, [codepoint, onScreen]);

  useEffect(
    () => () => {
      anim.current?.destroy();
      anim.current = null;
    },
    [],
  );

  // what it does, once it's ready
  useEffect(() => {
    const a = anim.current;
    if (!ready || !a) return;
    const still = reducedMotion();
    let timer: number | undefined;
    if (still || (play === 'still' && !active)) {
      a.loop = false;
      a.goToAndStop(0, true);
    } else if (play === 'once') {
      a.loop = false;
      a.goToAndStop(0, true);
      timer = window.setTimeout(() => a.goToAndPlay(0, true), delay);
    } else if (!onScreen) {
      a.pause();
    } else {
      a.loop = true;
      timer = window.setTimeout(() => a.play(), delay);
    }
    return () => window.clearTimeout(timer);
  }, [ready, play, active, replay, delay, onScreen]);

  const style = { '--emoji-size': `${size}px` } as CSSProperties;
  return (
    <span
      ref={box}
      className={className ? `${e.emoji} ${className}` : e.emoji}
      style={style}
      data-emoji={r?.id}
      data-ready={ready ? 'true' : undefined}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      <span className={e.emojiChar}>{r?.emoji ?? id}</span>
      <span ref={stage} className={e.emojiStage} />
    </span>
  );
}
