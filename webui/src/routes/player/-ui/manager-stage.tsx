/**
 * the player's own components on a manager page: its sizes and surfaces with
 * the manager's accent and theme, and links that stay in the manager where it
 * has that page (stage.tsx). what opens over the page goes straight under
 * <body>, above the manager's own windows.
 */

import type { ReactNode } from 'react';

import { createPortal } from 'react-dom';

import c from './manager-stage.module.css';
import { NoticeHost } from './notice';
import { RulesHost } from './rules-host';
import { StageContext, type Stage } from './stage';

/** ``media``: the side the page was opened from, kept by its own links */
export function managerStage(media?: 'video' | 'games'): Stage {
  return {
    manager: true,
    href: (player) => {
      const [path, query] = player.split('?');
      if (path === '/player/social' || path.startsWith('/player/social/')) {
        const kept = [query, media && `media=${media}`].filter(Boolean).join('&');
        return path.slice('/player'.length) + (kept ? `?${kept}` : '');
      }
      const artist = /^\/player\/music\/artist\/(\d+)$/.exec(path)?.[1];
      return artist ? `/artist-detail/library/${artist}` : player;
    },
    playlist: (id, own) => `/sync?${own ? 'mine' : 'playlist'}=${id}`,
  };
}

export function ManagerStage({
  stage,
  hosts,
  children,
}: {
  stage: Stage;
  /** what may open over the page */
  hosts: ReactNode;
  children?: ReactNode;
}) {
  return (
    <StageContext.Provider value={stage}>
      {children ? (
        <div className={c.root} data-player-root>
          {children}
        </div>
      ) : null}
      {createPortal(
        <div className={`${c.root} ${c.layer}`} data-player-root data-player-layer>
          {hosts}
          <NoticeHost />
          <RulesHost />
        </div>,
        document.body,
      )}
    </StageContext.Provider>
  );
}
