// the route files read this one, and every page has those: nothing here may
// import the page itself, or it's in the first load
export const SOCIAL_TABS = [
  'friends',
  'messages',
  'catalog',
  'following',
  'links',
  'profile',
] as const;
export type SocialTab = (typeof SOCIAL_TABS)[number];
export type SocialMedia = 'video' | 'games';

/** which menu it was opened from. music's address says nothing */
export const socialMedia = (raw: unknown): SocialMedia | undefined =>
  raw === 'video' || raw === 'games' ? raw : undefined;

/** a reload or a link onto the games menu's page: the menu is games' too, the
 *  way /settings?media=games does it. video-side.js does this for video */
export function onItsSide(media: SocialMedia | undefined) {
  if (media !== 'games') return;
  document.body.setAttribute('data-side', 'games');
  const w = window as Window & { _syncGamesNav?: (path?: string) => void };
  w._syncGamesNav?.('/social?media=games');
}
