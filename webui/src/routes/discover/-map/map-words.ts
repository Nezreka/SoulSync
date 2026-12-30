import type { TFunction } from 'i18next';

import type { MapView, Scene } from './scene';

import { onIsland } from './scene';

/** the names of the six views, as the cards on Discover call them */
export function viewName(t: TFunction, view: MapView): string {
  switch (view) {
    case 'genre':
      return t('discover.artistWeb.hubTasteMap', { defaultValue: 'Taste Map' });
    case 'near':
      return t('discover.artistWeb.hubCommunities', { defaultValue: 'Communities' });
    case 'new':
      return t('discover.artistWeb.hubDiscovery', { defaultValue: 'Discovery Web' });
    case 'watchlist':
      return t('discover.artistMap.hubWatchlist', { defaultValue: 'Watchlist' });
    case 'genres':
      return t('discover.artistMap.hubGenres', { defaultValue: 'Genres' });
    default:
      return t('discover.artistMap.hubExplorer', { defaultValue: 'Explorer' });
  }
}

export function viewAbout(t: TFunction, view: MapView): string {
  switch (view) {
    case 'genre':
      return t('discover.map.aboutGenre', {
        defaultValue: 'Your library by genre. Artists who sound alike stand close together.',
      });
    case 'near':
      return t('discover.map.aboutNear', {
        defaultValue: 'The scenes in your library, found by who sounds like whom.',
      });
    case 'new':
      return t('discover.map.aboutNew', {
        defaultValue: "Artists you don't have yet, standing by the ones of yours they sound like.",
      });
    case 'watchlist':
      return t('discover.map.aboutWatchlist', {
        defaultValue: 'The artists you watch, with others like them.',
      });
    case 'genres':
      return t('discover.map.aboutGenres', {
        defaultValue: 'Everybody who plays one genre, in your library or not.',
      });
    default:
      return t('discover.map.aboutExplore', {
        defaultValue: 'Start with one artist and follow who sounds like them.',
      });
  }
}

/**
 * what an island is called: its genre, or both when half of it plays another
 * one. one without a genre goes by who's known best there
 */
export function islandWords(t: TFunction, scene: Scene, g: number) {
  const island = scene.islands[g];
  const best = (island.top.length ? island.top : onIsland(scene, g, 3))
    .slice(0, 3)
    .map((i) => scene.dots[i]?.name)
    .filter(Boolean);
  const count = t('discover.map.artists', { count: island.n, defaultValue: '{{count}} artists' });
  if (g === scene.loose) {
    const more =
      scene.view === 'genres' && scene.name
        ? scene.islands.length === 1
          ? scene.name
          : t('discover.map.moreOf', { genre: scene.name, defaultValue: 'More {{genre}}' })
        : t('discover.map.loose', { defaultValue: 'On their own' });
    return { title: more, under: count, count };
  }
  if (island.genre === 'Other' || !island.genre) {
    return { title: best[0] ?? count, under: best.slice(1).join(', '), count };
  }
  const genre = [island.genre, island.also].filter(Boolean).join(' / ');
  return { title: genre, under: best.join(', '), count };
}
