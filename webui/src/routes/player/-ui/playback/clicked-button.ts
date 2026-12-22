/**
 * the button that was clicked last, for as long as it keeps the focus.
 *
 * space belongs to a button someone tabbed to. a clicked one keeps the focus
 * too, so space pressed it again: next skipped another song instead of pausing.
 */

import { useCallback, useEffect, useRef } from 'react';

/** ctrl+f, cmd+s, alt+left: the browser's own, never a player shortcut */
export const isKeyCombo = (e: Pick<KeyboardEvent, 'ctrlKey' | 'metaKey' | 'altKey'>) =>
  e.ctrlKey || e.metaKey || e.altKey;

/** whether space on this element is a press of its button (it was tabbed to) */
export function useSpacePressesButton(): (target: EventTarget | null) => boolean {
  const clicked = useRef<Element | null>(null);
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      // detail 0 is a press from the keyboard
      if (e.detail > 0) clicked.current = (e.target as Element | null)?.closest('button') ?? null;
    };
    const onFocusOut = () => {
      // leaving the window keeps the focus where it was
      if (document.activeElement !== clicked.current) clicked.current = null;
    };
    document.addEventListener('click', onClick, true);
    document.addEventListener('focusout', onFocusOut, true);
    return () => {
      document.removeEventListener('click', onClick, true);
      document.removeEventListener('focusout', onFocusOut, true);
    };
  }, []);
  return useCallback((target) => {
    const button = (target as Element | null)?.closest?.('button');
    return !!button && button !== clicked.current;
  }, []);
}
