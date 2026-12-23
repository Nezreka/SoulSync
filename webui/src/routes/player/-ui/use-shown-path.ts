import { useRouterState } from '@tanstack/react-router';

/**
 * The path of the page on screen. The router's location is where it's going:
 * keyed by that, the page being left mounted a second time until the next one
 * had loaded, and what it does on arrival it did again. A game that was just
 * ended or parked was started once more, with nobody there.
 */
export const useShownPath = () =>
  useRouterState({
    select: (state) => state.matches.at(-1)?.pathname ?? state.location.pathname,
  });
