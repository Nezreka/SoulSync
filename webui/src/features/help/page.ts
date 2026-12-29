/**
 * Which page the sheet is about, and who is looking. The page id is the one
 * the sidebar uses: a music page by its route ('active-downloads',
 * 'settings'), a video page with its video- prefix ('video-library'), so
 * pages/*.ts can key help by the same ids the nav buttons carry.
 */

import { normalizeShellPath } from '@/platform/shell/route-manifest';

/** the ? button, and where the sheet covers the whole page */
export const BUTTON_ID = 'helper-float-btn';
export const PHONE_QUERY = '(max-width: 768px)';

const VIDEO_MEDIA = new Set(['video', 'tv', 'movie', 'movies', 'shows']);

/** the shared pages the games sidebar opens with ?media=games, as its own ids */
const GAMES_SHARED: Record<string, string> = {
  'active-downloads': 'games-downloads',
  automations: 'games-automations',
  settings: 'games-settings',
};

export function pageIdFrom(pathname: string, search = ''): string {
  let path = pathname;
  try {
    path = normalizeShellPath(pathname);
  } catch {
    /* no document in a worker: the raw path is fine */
  }
  const parts = path.replace(/^\/+/, '').split('/');
  const first = parts[0] || 'dashboard';
  const media = new URLSearchParams(search).get('media');
  // the games side: /games/<page> is games-<page>, and the shared pages it
  // opens with ?media=games are its own (they got the music articles)
  if (first === 'games') return `games-${parts[1] || 'dashboard'}`;
  if (media?.toLowerCase() === 'games' && GAMES_SHARED[first]) return GAMES_SHARED[first]!;
  if (media && VIDEO_MEDIA.has(media.toLowerCase()) && !first.startsWith('video-')) {
    return `video-${first}`;
  }
  return first;
}

export function currentPageId(): string {
  if (typeof window === 'undefined') return 'dashboard';
  // the video side keeps its page on <body> (video-side.js showPage)
  const videoPage = isVideoSide() ? document.body.getAttribute('data-video-page') : null;
  if (videoPage) return videoPage;
  return pageIdFrom(window.location.pathname, window.location.search);
}

/** the same rule the shell uses for the activity drawer (#2155) */
export function viewerIsAdmin(): boolean {
  const ctx = typeof window === 'undefined' ? null : window.getCurrentProfileContext?.();
  return !!ctx && (ctx.isAdmin === true || ctx.profileId === 1);
}

/** the side the sidebar shows: the games section is its own (data-side="games") */
export function appSide(): 'music' | 'video' | 'games' {
  const side = typeof document !== 'undefined' ? document.body?.getAttribute('data-side') : null;
  return side === 'video' || side === 'games' ? side : 'music';
}

export function isVideoSide(): boolean {
  return typeof document !== 'undefined' && document.body?.getAttribute('data-side') === 'video';
}
