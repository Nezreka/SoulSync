/**
 * What a game's page has to say, on its picture too: in fullscreen nothing
 * around the picture is on screen, so "State saved." was said to nobody.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

const AT_LEAST_MS = 4500;
const PER_LETTER_MS = 90;

export function useStageWords(): [words: string | null, say: (message: string) => void] {
  const [words, setWords] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const say = useCallback((message: string) => {
    window.clearTimeout(timer.current);
    setWords(message);
    // long enough to read it with a game going on under it
    const time = Math.max(AT_LEAST_MS, message.length * PER_LETTER_MS);
    timer.current = window.setTimeout(() => setWords(null), time);
  }, []);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  return [words, say];
}
