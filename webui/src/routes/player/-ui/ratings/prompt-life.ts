/**
 * how long a "rate it?" stays after something finished: 30 seconds, then it
 * fades away by itself. while someone's using it (the pointer on it, a
 * touch, the focus inside it on a keyboard or a remote) the clock holds, and
 * it picks up where it was when they move away, not from the start again.
 * the time left is kept per title, so the end screen moving from the credits
 * to the end doesn't give it a fresh 30 seconds either.
 */

import type { FocusEvent } from 'react';

import { useCallback, useEffect, useRef, useState } from 'react';

export const PROMPT_LIFE_MS = 30_000;
/** the fade at the end, before it's gone */
export const PROMPT_FADE_MS = 400;

const left = new Map<string, number>();

/** tests */
export function resetPromptLives() {
  left.clear();
}

export interface PromptLife {
  /** fading out: the last moment before onExpire */
  leaving: boolean;
  /** spread onto the prompt's outer element */
  handlers: {
    onPointerEnter: () => void;
    onPointerLeave: () => void;
    onFocus: () => void;
    onBlur: (e: FocusEvent<HTMLElement>) => void;
  };
}

/**
 * key: the title the prompt is about, null while it isn't showing.
 * onExpire: the time ran out (it counts as "not now" for that title)
 */
export function usePromptLife(key: string | null, onExpire: () => void): PromptLife {
  const expire = useRef(onExpire);
  useEffect(() => {
    expire.current = onExpire;
  });
  const holds = useRef(new Set<string>());
  const clock = useRef<{ run: () => void; halt: () => void } | null>(null);
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    setLeaving(false);
    if (!key) return;
    let timer: number | null = null;
    let fade: number | null = null;
    let since = 0;
    const run = () => {
      if (timer !== null || fade !== null || holds.current.size) return;
      since = Date.now();
      timer = window.setTimeout(
        () => {
          timer = null;
          left.set(key, 0);
          setLeaving(true);
          fade = window.setTimeout(() => expire.current(), PROMPT_FADE_MS);
        },
        left.get(key) ?? PROMPT_LIFE_MS,
      );
    };
    const halt = () => {
      if (timer === null) return;
      window.clearTimeout(timer);
      timer = null;
      const was = left.get(key) ?? PROMPT_LIFE_MS;
      left.set(key, Math.max(0, was - (Date.now() - since)));
    };
    clock.current = { run, halt };
    run();
    return () => {
      halt();
      if (fade !== null) window.clearTimeout(fade);
      clock.current = null;
    };
  }, [key]);

  const hold = useCallback((why: string) => {
    holds.current.add(why);
    clock.current?.halt();
  }, []);
  const release = useCallback((why: string) => {
    holds.current.delete(why);
    if (!holds.current.size) clock.current?.run();
  }, []);

  return {
    leaving,
    handlers: {
      // a touch is a pointer too: it holds while the finger's on it
      onPointerEnter: () => hold('pointer'),
      onPointerLeave: () => release('pointer'),
      onFocus: () => hold('focus'),
      onBlur: (e) => {
        // focus moving between its own stars and links isn't leaving
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) release('focus');
      },
    },
  };
}
