/** the files Kometa ships itself (its defaults/ folder), so a review never asks
 *  for them. the list is Kometa 2.5.5's, by folder */
export const KOMETA_VERSION = '2.5.5';
const FILES: Record<string, string> = {
  award:
    'bafta berlinale cannes cesar choice emmy golden nfr oscars pca razzie sag separator_award spirit sundance tiff venice',
  both: 'actor aspect audio_language based collectionless content_rating_au content_rating_cs content_rating_de content_rating_mal content_rating_nz content_rating_uk genre resolution streaming studio subtitle_language universe year',
  chart:
    'anilist basic imdb letterboxd myanimelist other_chart separator_chart simkl tautulli tmdb tracearr',
  movie:
    'content_rating_us continent country decade director franchise producer region seasonal writer',
  overlays:
    'aspect audio_codec commonsense content_rating_au content_rating_de content_rating_nz content_rating_uk content_rating_us_movie content_rating_us_show direct_play episode_info language_count languages mediastinger network ratings resolution ribbon runtimes status streaming studio templates versions video_format',
  '.': 'playlist templates',
  show: 'content_rating_us continent country decade franchise network region',
};
const all = new Set(
  Object.entries(FILES).flatMap(([dir, names]) =>
    names.split(' ').map((name) => (dir === '.' ? name : dir + '/' + name)),
  ),
);

/** "streaming", "movie/seasonal", "charts/imdb.yml": is it one Kometa ships?
 *  a bare name is looked for in every folder, as Kometa does */
export function isBuiltin(ref: string, overlay = false) {
  const name = ref
    .replace(/\.ya?ml$/i, '')
    .replace(/^\/+/, '')
    .toLowerCase();
  if (all.has(name)) return true;
  if (name.includes('/')) return false;
  return [...all].some(
    (path) => path.endsWith('/' + name) && path.startsWith('overlays/') === overlay,
  );
}

/** what SoulSync's own Easy setup covers of it (core/video/collections/presets.py
 *  pack titles). only near twins are named: "similar", never "the same" */
const PACKS: [RegExp, string][] = [
  [/^genre$/, 'Genres'],
  [/^decade$/, 'Decades'],
  [/^franchise$/, 'Franchises'],
  [/^universe$/, 'Universes'],
  [/^studio$/, 'Studios'],
  [/^network$/, 'Networks'],
  [/^director$/, 'Directors'],
  [/^seasonal$/, 'Seasonal'],
  [/^based$/, 'Based On…'],
  [/^(?:basic|imdb|tmdb)$/, 'Charts'],
];
export function similarPack(ref: string, overlay: boolean) {
  if (overlay) return undefined;
  const name = ref
    .replace(/\.ya?ml$/i, '')
    .split('/')
    .at(-1)!
    .toLowerCase();
  return PACKS.find(([match]) => match.test(name))?.[1];
}
