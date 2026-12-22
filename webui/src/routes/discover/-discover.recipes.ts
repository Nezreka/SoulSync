/**
 * Renewable mixes: recipes you keep.
 *
 * The server owns the rules (core/personalized/recipes.py): one song per
 * artist, a short source hands its share to the others, a reserve replaces
 * tracks that won't download, and the mix renews on its schedule. This file
 * is the form, the mix card and the calls.
 */

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import type { Explanation } from './-discover.explanation';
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
  weekday?: number | null;
  /** daily or weekly: the hour it renews at (the server's clock) */
  hour?: number | null;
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
}

type Result = { success?: boolean; error?: string };

export function fetchRecipes(): Promise<Result & { mixes?: RecipeMixCard[] }> {
  return readJson(apiClient.get('discover/recipes'));
}

export function saveRecipe(
  recipe: Recipe,
  recipeId?: number,
): Promise<Result & { mix?: RecipeMixCard }> {
  return readJson(
    recipeId == null
      ? apiClient.post('discover/recipes', { json: recipe, throwHttpErrors: false })
      : apiClient.put(`discover/recipes/${recipeId}`, { json: recipe, throwHttpErrors: false }),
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
  const m = /^(recipe-(?:refresh|keep|edit)):(\d+)$/.exec(onclick);
  return m ? [m[1], Number(m[2])] : null;
}

export function recipeMix(card: RecipeMixCard): DiscoverMix {
  const id = card.recipe_id;
  const actions: MixAction[] = [
    {
      label: i18nT('discover.recipes.actionDownload', { defaultValue: 'Download' }),
      closeFirst: true,
      onclick: 'download',
    },
    {
      label: i18nT('discover.recipes.actionNewTracks', { defaultValue: 'New tracks' }),
      onclick: `recipe-refresh:${id}`,
    },
    {
      label: i18nT('discover.recipes.actionKeep', { defaultValue: 'Keep this one' }),
      primary: true,
      onclick: `recipe-keep:${id}`,
    },
    {
      label: i18nT('discover.recipes.actionEdit', { defaultValue: 'Edit mix' }),
      closeFirst: true,
      onclick: `recipe-edit:${id}`,
    },
  ];
  const subtitle =
    explanationLine(card.explanation) ||
    i18nT('discover.recipes.yourMix', { defaultValue: 'Your mix' });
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
  get year_range() {
    return i18nT('discover.recipes.broadenedYears', { defaultValue: 'years' });
  },
  get tags() {
    return i18nT('discover.recipes.broadenedTags', { defaultValue: 'tags' });
  },
  get genres() {
    return i18nT('discover.recipes.broadenedGenres', { defaultValue: 'genres' });
  },
};

function broadenedNote(card: RecipeMixCard): string {
  const stages = (card.broadened ?? []).map((s) => BROADENED_LABEL[s] ?? s).filter(Boolean);
  return stages.length
    ? i18nT('discover.recipes.broadenedNote', {
        stages: stages.join(', '),
        defaultValue: ' (broadened: {{stages}})',
      })
    : '';
}

// ── the form ────────────────────────────────────────────────────────────────

export interface RecipeForm {
  name: string;
  seeds: string;
  genres: string;
  tags: string;
  relatedArtists: string;
  yearFrom: string;
  yearTo: string;
  library: number;
  discovery: number;
  trending: number;
  newReleases: number;
  recent: number;
  charts: number;
  length: number;
  schedule: RecipeSchedule;
  excludeTags: string;
  deepCuts: boolean;
  /** '' for no set day/hour */
  weekday: string;
  hour: string;
}

export const RECIPE_FORM_DEFAULTS: RecipeForm = {
  name: '',
  seeds: '',
  genres: '',
  tags: '',
  relatedArtists: '',
  yearFrom: '',
  yearTo: '',
  library: 60,
  discovery: 30,
  trending: 10,
  newReleases: 0,
  recent: 0,
  charts: 0,
  length: 40,
  schedule: 'weekly',
  excludeTags: '',
  deepCuts: false,
  weekday: '',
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

export function weekdayLabel(index: number): string {
  switch (index) {
    case 0:
      return i18nT('discover.recipes.weekdayMonday', { defaultValue: 'Monday' });
    case 1:
      return i18nT('discover.recipes.weekdayTuesday', { defaultValue: 'Tuesday' });
    case 2:
      return i18nT('discover.recipes.weekdayWednesday', { defaultValue: 'Wednesday' });
    case 3:
      return i18nT('discover.recipes.weekdayThursday', { defaultValue: 'Thursday' });
    case 4:
      return i18nT('discover.recipes.weekdayFriday', { defaultValue: 'Friday' });
    case 5:
      return i18nT('discover.recipes.weekdaySaturday', { defaultValue: 'Saturday' });
    case 6:
      return i18nT('discover.recipes.weekdaySunday', { defaultValue: 'Sunday' });
    default:
      return WEEKDAYS[index] ?? '';
  }
}

export const RECIPE_SCHEDULES: { value: RecipeSchedule; label: string }[] = [
  {
    value: 'daily',
    get label() {
      return i18nT('discover.recipes.scheduleDaily', { defaultValue: 'Every day' });
    },
  },
  {
    value: 'weekly',
    get label() {
      return i18nT('discover.recipes.scheduleWeekly', { defaultValue: 'Every week' });
    },
  },
  {
    value: 'manual',
    get label() {
      return i18nT('discover.recipes.scheduleManual', { defaultValue: 'Only when I ask' });
    },
  },
];

/** "Tool, Deftones ,, Soen" → ['Tool', 'Deftones', 'Soen']. */
export function parseNames(text: string): string[] {
  return text
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

function parseYear(text: string): number | null {
  const n = Number(text.trim());
  return text.trim() && Number.isInteger(n) ? n : null;
}

/** What's wrong with the form, or '' when it can be saved. */
export function recipeFormProblem(form: RecipeForm): string {
  if (!form.name.trim()) {
    return i18nT('discover.recipes.problemName', { defaultValue: 'Give the mix a name.' });
  }
  if (
    !parseNames(form.seeds).length &&
    !parseNames(form.genres).length &&
    !parseNames(form.tags).length &&
    !parseNames(form.relatedArtists).length &&
    form.recent <= 0 &&
    form.charts <= 0
  )
    return i18nT('discover.recipes.problemSeeds', {
      defaultValue:
        'Add at least one artist, genre, tag or related artist, or use recent listening or the charts.',
    });
  if (
    form.library + form.discovery + form.trending + form.newReleases + form.recent + form.charts <=
    0
  )
    return i18nT('discover.recipes.problemSource', {
      defaultValue: 'Turn up at least one source.',
    });
  return '';
}

export function recipeFromForm(form: RecipeForm): Recipe {
  return {
    name: form.name.trim(),
    seeds: parseNames(form.seeds),
    genres: parseNames(form.genres),
    tags: parseNames(form.tags),
    related_artists: parseNames(form.relatedArtists),
    year_from: parseYear(form.yearFrom),
    year_to: parseYear(form.yearTo),
    // the newer sources only when they have a share, as the server keeps them
    mix: {
      library: form.library,
      discovery: form.discovery,
      trending: form.trending,
      ...(form.newReleases > 0 ? { new_releases: form.newReleases } : {}),
      ...(form.recent > 0 ? { recent: form.recent } : {}),
      ...(form.charts > 0 ? { charts: form.charts } : {}),
    },
    length: form.length,
    schedule: form.schedule,
    exclude_tags: parseNames(form.excludeTags),
    deep_cuts: form.deepCuts,
    weekday: form.schedule === 'weekly' && form.weekday !== '' ? Number(form.weekday) : null,
    // a weekly hour only means something on a set day
    hour:
      form.hour !== '' &&
      (form.schedule === 'daily' || (form.schedule === 'weekly' && form.weekday !== ''))
        ? Number(form.hour)
        : null,
  };
}

export function formFromRecipe(recipe: Recipe): RecipeForm {
  const pct = (v: number) => Math.round((v ?? 0) * 100);
  return {
    name: recipe.name,
    seeds: (recipe.seeds ?? []).join(', '),
    genres: (recipe.genres ?? []).join(', '),
    tags: (recipe.tags ?? []).join(', '),
    relatedArtists: (recipe.related_artists ?? []).join(', '),
    yearFrom: recipe.year_from != null ? String(recipe.year_from) : '',
    yearTo: recipe.year_to != null ? String(recipe.year_to) : '',
    library: pct(recipe.mix.library),
    discovery: pct(recipe.mix.discovery),
    trending: pct(recipe.mix.trending),
    newReleases: pct(recipe.mix.new_releases ?? 0),
    recent: pct(recipe.mix.recent ?? 0),
    charts: pct(recipe.mix.charts ?? 0),
    length: recipe.length ?? 40,
    schedule: recipe.schedule ?? 'weekly',
    excludeTags: (recipe.exclude_tags ?? []).join(', '),
    deepCuts: !!recipe.deep_cuts,
    weekday: recipe.weekday != null ? String(recipe.weekday) : '',
    hour: recipe.hour != null ? String(recipe.hour) : '',
  };
}
