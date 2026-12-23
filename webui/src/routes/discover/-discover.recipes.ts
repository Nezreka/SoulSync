/**
 * Renewable mixes: recipes you keep.
 *
 * The server owns the rules (core/personalized/recipes.py): one song per
 * artist, a short source hands its share to the others, a reserve replaces
 * tracks that won't download, and the mix renews on its schedule. This file
 * is the form, the mix card and the calls.
 */

import { apiClient, readJson } from '@/app/api-client';

import type { Explanation, SongWhy } from './-discover.explanation';
import type { DiscoverMix, MixAction } from './-discover.mixes';

import { explanationLine, sourceMixLine } from './-discover.explanation';

export type RecipeSchedule = 'daily' | 'weekly' | 'manual';

export interface Recipe {
  name: string;
  seeds: string[];
  genres: string[];
  tags: string[];
  related_artists: string[];
  year_from: number | null;
  year_to: number | null;
  mix: {
    library: number;
    discovery: number;
    trending: number;
    new_releases?: number;
    recent?: number;
    charts?: number;
  };
  length: number;
  schedule: RecipeSchedule;
  /** never these genres (whole words: metal takes black metal) */
  exclude_tags?: string[];
  /** the songs an artist isn't known for */
  deep_cuts?: boolean;
  /** weekly: 0 monday .. 6 sunday */
  weekdays?: number[];
  /** how it was saved before there could be several */
  weekday?: number | null;
  /** daily or weekly: the hour it renews at (the server's clock) */
  hour?: number | null;
  /** library songs it should sound like */
  sounds_like?: number[];
  /** beats a minute */
  bpm_from?: number | null;
  bpm_to?: number | null;
}

export interface RecipeSong {
  name: string;
  artists: { name: string }[];
  album?: { name?: string; images?: { url: string }[] };
  duration_ms?: number;
  owned?: boolean;
  library_track_id?: number;
  why?: SongWhy;
}

export interface RecipePreview {
  tracks: RecipeSong[];
  counts: Record<string, number>;
  broadened: string[];
}

/** a one-tap recipe filled in from the profile's own listening */
export interface RecipeStarter {
  key: string;
  line: string;
  recipe: Recipe;
}

export function fetchStarters(): Promise<Result & { starters?: RecipeStarter[] }> {
  return readJson(apiClient.get('discover/recipes/starters'));
}

export interface RecipeMixCard {
  key: string;
  recipe_id: number;
  name: string;
  recipe: Recipe;
  explanation?: Explanation;
  tracks: unknown[];
  counts?: Record<string, number>;
  replaced?: number;
  broadened?: string[];
  generated_at?: string | null;
  /** just saved and still being built; its songs are what it had until now */
  building?: boolean;
  /** the playlist that renews with it */
  playlist_id?: number | null;
  /** the songs it should sound like, by name */
  sounds?: { id: number; title: string; artist: string }[];
}

type Result = { success?: boolean; error?: string };

export function fetchRecipes(): Promise<Result & { mixes?: RecipeMixCard[] }> {
  return readJson(apiClient.get('discover/recipes'));
}

export function saveRecipe(
  recipe: Recipe,
  recipeId?: number,
  /** the draw its preview was made with: what's saved is what was shown */
  seed?: string,
): Promise<Result & { mix?: RecipeMixCard }> {
  const json = seed ? { ...recipe, seed } : recipe;
  return readJson(
    recipeId == null
      ? apiClient.post('discover/recipes', { json, throwHttpErrors: false })
      : apiClient.put(`discover/recipes/${recipeId}`, { json, throwHttpErrors: false }),
  );
}

/** the songs a recipe would give. nothing is saved */
export function previewRecipe(
  asked: { recipe: Recipe; recipe_id?: number; seed?: string },
  signal?: AbortSignal,
): Promise<Result & { mix?: RecipePreview }> {
  const { recipe, ...rest } = asked;
  return readJson(
    apiClient.post('discover/recipes/preview', {
      json: { ...recipe, ...rest },
      throwHttpErrors: false,
      // the first one on a big library reads a lot
      timeout: 60_000,
      signal,
    }),
  );
}

/** keep the mix as one playlist that renews with it, or stop that */
export function followRecipe(
  recipeId: number,
  follow: boolean,
): Promise<Result & { playlist_id?: number }> {
  const url = `discover/recipes/${recipeId}/playlist`;
  return readJson(
    follow
      ? apiClient.post(url, { throwHttpErrors: false })
      : apiClient.delete(url, { throwHttpErrors: false }),
  );
}

export function deleteRecipe(recipeId: number): Promise<Result> {
  return readJson(apiClient.delete(`discover/recipes/${recipeId}`, { throwHttpErrors: false }));
}

export function refreshRecipe(recipeId: number): Promise<Result & { mix?: RecipeMixCard }> {
  return readJson(apiClient.post(`discover/recipes/${recipeId}/refresh`));
}

export function keepRecipe(recipeId: number): Promise<Result & { playlist_id?: number }> {
  return readJson(apiClient.post(`discover/recipes/${recipeId}/keep`, { throwHttpErrors: false }));
}

// ── the mix card ────────────────────────────────────────────────────────────

/** `recipe-keep:12` → ['recipe-keep', 12]; anything else → null. */
export function recipeVerb(onclick: string): [string, number] | null {
  const m = /^(recipe-(?:refresh|keep|edit|follow|unfollow|open)):(\d+)$/.exec(onclick);
  return m ? [m[1], Number(m[2])] : null;
}

export function recipeMix(card: RecipeMixCard): DiscoverMix {
  const id = card.recipe_id;
  const edit: MixAction = { label: 'Edit mix', closeFirst: true, onclick: `recipe-edit:${id}` };
  if (card.building) {
    const line = 'Building this mix now';
    return {
      key: card.key,
      title: card.name,
      subtitle: line,
      blurb: line,
      tracks: card.tracks,
      actions: [edit],
    };
  }
  const actions: MixAction[] = [
    { label: 'Download', closeFirst: true, onclick: 'download' },
    { label: 'New tracks', onclick: `recipe-refresh:${id}` },
    ...(card.playlist_id
      ? [
          {
            label: 'Open its playlist',
            closeFirst: true,
            onclick: `recipe-open:${card.playlist_id}`,
          },
          { label: 'Stop renewing the playlist', onclick: `recipe-unfollow:${id}` },
        ]
      : [{ label: 'Keep as a playlist', primary: true, onclick: `recipe-follow:${id}` }]),
    { label: 'Save just these songs', onclick: `recipe-keep:${id}` },
    edit,
  ];
  const subtitle = explanationLine(card.explanation) || 'Your mix';
  const mixLine = sourceMixLine(card.explanation);
  return {
    key: card.key,
    title: card.name,
    subtitle: subtitle + (mixLine ? ` · ${mixLine}` : '') + broadenedNote(card),
    tracks: card.tracks,
    actions,
  };
}

/** `['year_range']` → ' (broadened: years)'; nothing broadened → ''. */
const BROADENED_LABEL: Record<string, string> = {
  year_range: 'years',
  tags: 'tags',
  genres: 'genres',
};

function broadenedNote(card: RecipeMixCard): string {
  const stages = (card.broadened ?? []).map((s) => BROADENED_LABEL[s] ?? s).filter(Boolean);
  return stages.length ? ` (broadened: ${stages.join(', ')})` : '';
}

// ── the form ────────────────────────────────────────────────────────────────

export const SHARES = [
  { key: 'library', source: 'library', label: 'Your library', hint: 'Songs you have.' },
  {
    key: 'discovery',
    source: 'discovery',
    label: 'Discovery',
    hint: 'Songs you don’t have, by artists like yours.',
  },
  {
    key: 'trending',
    source: 'trending',
    label: 'Trending',
    hint: 'The most popular of what was found for you.',
  },
  {
    key: 'newReleases',
    source: 'new_releases',
    label: 'New releases',
    hint: 'Out in the last 60 days.',
  },
  {
    key: 'recent',
    source: 'recent',
    label: 'Recent listening',
    hint: 'Artists you’ve played lately, songs you haven’t.',
  },
  { key: 'charts', source: 'charts', label: 'Charts', hint: 'Your country’s most played today.' },
] as const;

export type ShareKey = (typeof SHARES)[number]['key'];

export interface RecipeForm {
  name: string;
  artists: string[];
  genres: string[];
  sounds: { id: number; title: string; artist?: string }[];
  tags: string[];
  excludeTags: string[];
  yearFrom: string;
  yearTo: string;
  bpmFrom: string;
  bpmTo: string;
  deepCuts: boolean;
  shares: Record<ShareKey, number>;
  length: number;
  schedule: RecipeSchedule;
  /** 0 monday .. 6 sunday; none for a week after the last one */
  weekdays: number[];
  /** '' for no set hour */
  hour: string;
}

export const RECIPE_FORM_DEFAULTS: RecipeForm = {
  name: '',
  artists: [],
  genres: [],
  sounds: [],
  tags: [],
  excludeTags: [],
  yearFrom: '',
  yearTo: '',
  bpmFrom: '',
  bpmTo: '',
  deepCuts: false,
  shares: { library: 60, discovery: 30, trending: 10, newReleases: 0, recent: 0, charts: 0 },
  length: 40,
  schedule: 'weekly',
  weekdays: [],
  hour: '',
};

export const WEEKDAYS = [
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday',
];

export const RECIPE_SCHEDULES: { value: RecipeSchedule; label: string }[] = [
  { value: 'daily', label: 'Every day' },
  { value: 'weekly', label: 'Every week' },
  { value: 'manual', label: 'Only when I ask' },
];

function whole(text: string): number | null {
  const n = Number(text.trim());
  return text.trim() && Number.isInteger(n) ? n : null;
}

const hasTempo = (form: RecipeForm) => whole(form.bpmFrom) !== null || whole(form.bpmTo) !== null;

/** what stops the mix having any songs, or '' */
export function recipeFormProblem(form: RecipeForm): string {
  if (
    !form.artists.length &&
    !form.genres.length &&
    !form.sounds.length &&
    !form.tags.length &&
    !hasTempo(form) &&
    form.shares.recent <= 0 &&
    form.shares.charts <= 0
  )
    return 'Add an artist, a genre or a song to start from.';
  if (SHARES.every((s) => form.shares[s.key] <= 0)) return 'Turn up at least one source.';
  return '';
}

/** a name for a mix nobody named */
export function suggestedMixName(form: RecipeForm): string {
  const some = (names: string[]) =>
    names.length > 2 ? `${names[0]}, ${names[1]} and more` : names.join(' and ');
  if (form.artists.length) return `Around ${some(form.artists)}`;
  if (form.sounds.length) return `Sounds like ${form.sounds[0].title}`;
  if (form.genres.length) return some(form.genres);
  if (form.tags.length) return some(form.tags);
  if (form.shares.recent > 0) return 'Recent favourites';
  if (form.shares.charts > 0) return 'Top songs';
  if (hasTempo(form)) return `${[form.bpmFrom, form.bpmTo].filter(Boolean).join(' to ')} bpm`;
  return '';
}

/** how many songs of the mix a source is to give */
export function songsFrom(form: RecipeForm, key: ShareKey): number {
  const total = SHARES.reduce((n, s) => n + form.shares[s.key], 0);
  return total ? Math.round((form.shares[key] / total) * form.length) : 0;
}

export function recipeFromForm(form: RecipeForm): Recipe {
  const { shares } = form;
  const weekdays = form.schedule === 'weekly' ? [...form.weekdays].sort((a, b) => a - b) : [];
  return {
    name: form.name.trim() || suggestedMixName(form),
    seeds: form.artists,
    genres: form.genres,
    tags: form.tags,
    // the artists it starts from are one list now
    related_artists: [],
    year_from: whole(form.yearFrom),
    year_to: whole(form.yearTo),
    // the newer sources only when they have a share, as the server keeps them
    mix: {
      library: shares.library,
      discovery: shares.discovery,
      trending: shares.trending,
      ...(shares.newReleases > 0 ? { new_releases: shares.newReleases } : {}),
      ...(shares.recent > 0 ? { recent: shares.recent } : {}),
      ...(shares.charts > 0 ? { charts: shares.charts } : {}),
    },
    length: form.length,
    schedule: form.schedule,
    exclude_tags: form.excludeTags,
    deep_cuts: form.deepCuts,
    weekdays,
    // a weekly hour only means something on a set day
    hour:
      form.hour !== '' && (form.schedule === 'daily' || weekdays.length) ? Number(form.hour) : null,
    sounds_like: form.sounds.map((s) => s.id),
    bpm_from: whole(form.bpmFrom),
    bpm_to: whole(form.bpmTo),
  };
}

export function formFromRecipe(recipe: Recipe, sounds: RecipeForm['sounds'] = []): RecipeForm {
  const pct = (v?: number) => Math.round((v ?? 0) * 100);
  const text = (n?: number | null) => (n == null ? '' : String(n));
  const artists: string[] = [];
  for (const name of [...(recipe.seeds ?? []), ...(recipe.related_artists ?? [])])
    if (!artists.some((a) => a.toLowerCase() === name.toLowerCase())) artists.push(name);
  return {
    name: recipe.name,
    artists,
    genres: recipe.genres ?? [],
    // only the ones still in the library: one that left shouldn't stay in unseen
    sounds,
    tags: recipe.tags ?? [],
    excludeTags: recipe.exclude_tags ?? [],
    yearFrom: text(recipe.year_from),
    yearTo: text(recipe.year_to),
    bpmFrom: text(recipe.bpm_from),
    bpmTo: text(recipe.bpm_to),
    deepCuts: !!recipe.deep_cuts,
    shares: {
      library: pct(recipe.mix.library),
      discovery: pct(recipe.mix.discovery),
      trending: pct(recipe.mix.trending),
      newReleases: pct(recipe.mix.new_releases),
      recent: pct(recipe.mix.recent),
      charts: pct(recipe.mix.charts),
    },
    length: recipe.length ?? 40,
    schedule: recipe.schedule ?? 'weekly',
    weekdays: recipe.weekdays ?? (recipe.weekday == null ? [] : [recipe.weekday]),
    hour: text(recipe.hour),
  };
}
