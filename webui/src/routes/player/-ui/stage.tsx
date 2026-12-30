/**
 * where a page is drawn. friends, profile pages and the playlist catalog are
 * in the player and on the manager's Social page (routes/social). they're the
 * same components, and this says where their links go.
 */

import { createContext, useContext } from 'react';

export interface Stage {
  /** the manager's Social page, not the player */
  manager: boolean;
  /** a player address, or the one of the same thing here */
  href: (player: string) => string;
  /** a playlist's page. ``own``: one of yours, not a mirrored one */
  playlist: (id: number, own: boolean) => string;
}

const PLAYER: Stage = {
  manager: false,
  href: (player) => player,
  playlist: (id) => `/player/music/playlist/${id}`,
};

export const StageContext = createContext<Stage>(PLAYER);

export const useStage = () => useContext(StageContext);
