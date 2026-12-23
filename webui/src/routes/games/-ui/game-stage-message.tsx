/**
 * What the game screen says while there's no picture: starting, or why it
 * can't play here and what fixes it. The server's own words come through
 * (a core that failed to load says which and how), never a black screen
 * with the reason in small print.
 */

import type { GameHostUnavailable } from '../-games.api';
import type { WebRtcStreamState } from './use-games-webrtc';

const TITLES: Record<GameHostUnavailable, string> = {
  no_host: "This server can't run games yet",
  no_core: "This system's emulator isn't downloaded",
  needs_3d: 'This game needs 3D rendering',
  host_failed: "The game couldn't start",
};

const LINKS: Record<Exclude<GameHostUnavailable, 'host_failed'>, string> = {
  no_host: 'Install the game host',
  no_core: 'Open Games settings',
  needs_3d: 'Check for a game host update',
};

export function gameStageTitle(
  state: WebRtcStreamState,
  unavailable: GameHostUnavailable | null,
): string {
  if (state === 'connecting') return 'Starting the game…';
  if (state === 'reconnecting') return 'Reconnecting…';
  if (unavailable) return TITLES[unavailable];
  if (state === 'error') return "The stream isn't connected";
  return "The game isn't streaming";
}

export function GameStageMessage({
  state,
  unavailable,
  message,
  controller,
  settingsHref,
}: {
  state: WebRtcStreamState;
  unavailable: GameHostUnavailable | null;
  message: string | null;
  /** the controller line: which pad is ready, or the keyboard keys */
  controller: string;
  /** where the games settings are, for a missing core */
  settingsHref: string;
}) {
  return (
    <>
      <strong role={state === 'connecting' || state === 'reconnecting' ? 'status' : 'alert'}>
        {gameStageTitle(state, unavailable)}
      </strong>
      {state !== 'connecting' && message ? <span>{message}</span> : null}
      {unavailable && unavailable !== 'host_failed' ? (
        <a href={settingsHref} data-nav>
          {LINKS[unavailable]}
        </a>
      ) : null}
      {state === 'connecting' || !unavailable ? <span>{controller}</span> : null}
    </>
  );
}
