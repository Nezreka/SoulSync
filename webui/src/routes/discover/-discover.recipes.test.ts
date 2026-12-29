import { HttpResponse, http } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

import type { Recipe, RecipeForm, RecipeMixCard } from './-discover.recipes';

import { whyLine } from './-discover.explanation';
import {
  deleteRecipe,
  fetchRecipes,
  followRecipe,
  formFromRecipe,
  keepRecipe,
  previewRecipe,
  RECIPE_FORM_DEFAULTS,
  RECIPE_SCHEDULES,
  recipeFormProblem,
  recipeFromForm,
  recipeMix,
  recipeVerb,
  refreshRecipe,
  saveRecipe,
  songsFrom,
  suggestedMixName,
} from './-discover.recipes';

const RECIPE: Recipe = {
  name: 'Prog',
  seeds: ['Tool', 'Soen'],
  genres: [],
  tags: ['progressive metal'],
  related_artists: ['Karnivool'],
  year_from: 2010,
  year_to: null,
  mix: { library: 0.6, discovery: 0.3, trending: 0.1 },
  length: 40,
  schedule: 'weekly',
};

afterEach(() => server.resetHandlers());

const form = (change: Partial<RecipeForm> = {}): RecipeForm => ({
  ...RECIPE_FORM_DEFAULTS,
  ...change,
});
const shares = (change: Partial<RecipeForm['shares']>) => ({
  ...RECIPE_FORM_DEFAULTS.shares,
  ...change,
});
const NONE = { library: 0, discovery: 0, trending: 0, newReleases: 0, recent: 0, charts: 0 };

describe('the form', () => {
  it('round-trips a recipe, with every artist it starts from in one list', () => {
    const read = formFromRecipe({ ...RECIPE, related_artists: ['Karnivool', 'tool'] });
    expect(read).toEqual({
      name: 'Prog',
      artists: ['Tool', 'Soen', 'Karnivool'],
      genres: [],
      sounds: [],
      tags: ['progressive metal'],
      excludeTags: [],
      yearFrom: '2010',
      yearTo: '',
      bpmFrom: '',
      bpmTo: '',
      deepCuts: false,
      length: 40,
      schedule: 'weekly',
      weekdays: [],
      hour: '',
      shares: { ...NONE, library: 60, discovery: 30, trending: 10 },
    });
    expect(recipeFromForm(read)).toEqual({
      ...RECIPE,
      seeds: ['Tool', 'Soen', 'Karnivool'],
      related_artists: [],
      mix: { library: 60, discovery: 30, trending: 10 },
      exclude_tags: [],
      deep_cuts: false,
      weekdays: [],
      hour: null,
      sounds_like: [],
      bpm_from: null,
      bpm_to: null,
    });
  });

  it('round-trips the newer fields, and a newer source only with a share', () => {
    const newer: Recipe = {
      ...RECIPE,
      mix: { library: 0.2, discovery: 0, trending: 0, new_releases: 0.8 },
      exclude_tags: ['christmas'],
      deep_cuts: true,
      weekdays: [4, 0],
      hour: 9,
      sounds_like: [11, 12],
      bpm_from: 90,
      bpm_to: 120,
    };
    // song 12 left the library since
    const read = formFromRecipe(newer, [{ id: 11, title: 'Lateralus', artist: 'Tool' }]);
    expect(read.shares).toEqual({ ...NONE, library: 20, newReleases: 80 });
    expect(recipeFromForm(read)).toMatchObject({
      mix: { library: 20, discovery: 0, trending: 0, new_releases: 80 },
      exclude_tags: ['christmas'],
      deep_cuts: true,
      weekdays: [0, 4],
      hour: 9,
      sounds_like: [11],
      bpm_from: 90,
      bpm_to: 120,
    });
    // a daily mix has no weekday, a manual one no hour, and a weekly one an
    // hour only on a set day
    expect(recipeFromForm({ ...read, schedule: 'daily' })).toMatchObject({ weekdays: [], hour: 9 });
    expect(recipeFromForm({ ...read, schedule: 'manual' }).hour).toBeNull();
    expect(recipeFromForm({ ...read, weekdays: [] }).hour).toBeNull();
  });

  it('reads a mix saved with one weekday, and one from before tags', () => {
    expect(formFromRecipe({ ...RECIPE, weekday: 4 }).weekdays).toEqual([4]);
    expect(formFromRecipe({ ...RECIPE, weekday: null }).weekdays).toEqual([]);
    const legacy = { ...RECIPE } as Partial<Recipe>;
    delete legacy.tags;
    delete legacy.related_artists;
    expect(formFromRecipe(legacy as Recipe)).toMatchObject({
      tags: [],
      artists: ['Tool', 'Soen'],
    });
  });

  it('says what it needs before it has any songs', () => {
    const start = 'Add an artist, a genre or a song to start from.';
    expect(recipeFormProblem(form())).toBe(start);
    // years alone say nothing about what to play
    expect(recipeFormProblem(form({ yearFrom: '1990' }))).toBe(start);
    for (const enough of [
      { artists: ['Tool'] },
      { genres: ['metal'] },
      { tags: ['metal'] },
      { sounds: [{ id: 1, title: 'x' }] },
      { bpmTo: '90' },
      { shares: shares({ charts: 10 }) },
      { shares: shares({ recent: 10 }) },
    ])
      expect(recipeFormProblem(form(enough))).toBe('');
    expect(recipeFormProblem(form({ genres: ['metal'], shares: NONE }))).toBe(
      'Turn up at least one source.',
    );
  });

  it('takes whole numbers only', () => {
    expect(
      recipeFromForm(form({ yearFrom: 'soon', yearTo: ' 1999 ', bpmFrom: '9.5' })),
    ).toMatchObject({ year_from: null, year_to: 1999, bpm_from: null });
    expect(RECIPE_SCHEDULES.map((s) => s.value)).toEqual(['daily', 'weekly', 'manual']);
  });

  it('names a mix nobody named', () => {
    expect(suggestedMixName(form())).toBe('');
    expect(suggestedMixName(form({ artists: ['Tool', 'Soen'], genres: ['metal'] }))).toBe(
      'Around Tool and Soen',
    );
    expect(suggestedMixName(form({ artists: ['A', 'B', 'C'] }))).toBe('Around A, B and more');
    expect(suggestedMixName(form({ sounds: [{ id: 1, title: 'Lateralus' }] }))).toBe(
      'Sounds like Lateralus',
    );
    expect(suggestedMixName(form({ genres: ['Jazz', 'Soul'] }))).toBe('Jazz and Soul');
    expect(suggestedMixName(form({ bpmFrom: '90', bpmTo: '120' }))).toBe('90 to 120 bpm');
    expect(recipeFromForm(form({ genres: ['Jazz'] })).name).toBe('Jazz');
    expect(recipeFromForm(form({ genres: ['Jazz'], name: ' Smoky ' })).name).toBe('Smoky');
  });

  it('says how many songs a source gives, whatever the sliders add up to', () => {
    const f = form({ shares: { ...NONE, library: 100, discovery: 100 }, length: 30 });
    expect([songsFrom(f, 'library'), songsFrom(f, 'discovery'), songsFrom(f, 'charts')]).toEqual([
      15, 15, 0,
    ]);
    expect(songsFrom(form({ shares: NONE }), 'library')).toBe(0);
  });
});

describe('why a song is there', () => {
  it('in a few words, and nothing where there is nothing to say', () => {
    expect(whyLine({ kind: 'similar', to: 'Tool' })).toBe('like Tool');
    expect(whyLine({ kind: 'further', to: 'Tool' })).toBe('around Tool');
    expect(whyLine({ kind: 'charts' })).toBe('in the charts');
    expect(whyLine({ kind: 'library' })).toBe('');
    expect(whyLine(undefined)).toBe('');
  });
});

describe('the mix card', () => {
  const card: RecipeMixCard = {
    key: 'recipe_7',
    recipe_id: 7,
    name: 'Prog',
    recipe: RECIPE,
    explanation: { kind: 'listened', seeds: [{ name: 'Tool' }, { name: 'Soen' }] },
    tracks: [{ name: 'x' }],
  };

  it('is a mix with its own actions and a why for a subtitle', () => {
    const mix = recipeMix(card);
    expect(mix.title).toBe('Prog');
    expect(mix.subtitle).toBe('Because you listen to Tool & Soen');
    expect(mix.actions?.map((a) => a.onclick)).toEqual([
      'download',
      'recipe-refresh:7',
      'recipe-follow:7',
      'recipe-try:7',
      'recipe-keep:7',
      'recipe-edit:7',
    ]);
    // one that's a playlist already opens it
    expect(recipeMix({ ...card, playlist_id: 31 }).actions?.map((a) => a.onclick)).toEqual([
      'download',
      'recipe-refresh:7',
      'recipe-open:31',
      'recipe-unfollow:7',
      'recipe-keep:7',
      'recipe-edit:7',
    ]);
  });

  it('says where most of it came from', () => {
    const mix = recipeMix({
      ...card,
      explanation: {
        kind: 'listened',
        seeds: [{ name: 'Tool' }],
        source_mix: { library: 0.8, discovery: 0.2, trending: 0 },
      },
    });
    expect(mix.subtitle).toBe('Because you listen to Tool · More from your library');
  });

  it('notes a broadened mix in the subtitle', () => {
    const mix = recipeMix({ ...card, broadened: ['year_range'] });
    expect(mix.subtitle).toBe('Because you listen to Tool & Soen (broadened: years)');
    expect(recipeMix({ ...card, broadened: [] }).subtitle).toBe(
      'Because you listen to Tool & Soen',
    );
  });

  it('reads its verbs back and nothing else', () => {
    expect(recipeVerb('recipe-keep:7')).toEqual(['recipe-keep', 7]);
    expect(recipeVerb('recipe-edit:12')).toEqual(['recipe-edit', 12]);
    expect(recipeVerb('recipe-open:31')).toEqual(['recipe-open', 31]);
    expect(recipeVerb('recipe-follow:7')).toEqual(['recipe-follow', 7]);
    expect(recipeVerb('recipe-try:7')).toEqual(['recipe-try', 7]);
    expect(recipeVerb('recipe-unfollow:7')).toEqual(['recipe-unfollow', 7]);
    expect(recipeVerb('recipe-drop:7')).toBeNull();
    expect(recipeVerb('sync')).toBeNull();
  });
});

describe('a mix still being built', () => {
  it('offers only the edit: there is nothing to play, renew or keep yet', () => {
    const mix = recipeMix({
      key: 'recipe_4',
      recipe_id: 4,
      name: 'Prog',
      recipe: RECIPE,
      tracks: [],
      building: true,
    });
    expect(mix.subtitle).toBe('Building this mix now');
    expect(mix.actions?.map((a) => a.onclick)).toEqual(['recipe-edit:4']);
  });
});

describe('the calls', () => {
  it('lists, saves, refreshes, keeps and deletes', async () => {
    const seen: string[] = [];
    server.use(
      http.get('*/api/discover/recipes', () => HttpResponse.json({ success: true, mixes: [] })),
      http.post('*/api/discover/recipes', () => {
        seen.push('create');
        return HttpResponse.json({ success: true });
      }),
      http.put('*/api/discover/recipes/:id', ({ params }) => {
        seen.push(`update ${String(params.id)}`);
        return HttpResponse.json({ success: false, error: 'no such recipe' }, { status: 404 });
      }),
      http.post('*/api/discover/recipes/:id/refresh', () => {
        seen.push('refresh');
        return HttpResponse.json({ success: true });
      }),
      http.post('*/api/discover/recipes/:id/keep', () => {
        seen.push('keep');
        return HttpResponse.json({ success: true, playlist_id: 5 });
      }),
      http.delete('*/api/discover/recipes/:id', () => {
        seen.push('delete');
        return HttpResponse.json({ success: true });
      }),
    );
    expect((await fetchRecipes()).mixes).toEqual([]);
    await saveRecipe(RECIPE);
    // a 404 comes back as an answer, not a throw, so the form can say it
    expect((await saveRecipe(RECIPE, 3)).error).toBe('no such recipe');
    await refreshRecipe(3);
    expect((await keepRecipe(3)).playlist_id).toBe(5);
    await deleteRecipe(3);
    expect(seen).toEqual(['create', 'update 3', 'refresh', 'keep', 'delete']);
  });

  it('previews without saving, saves with the same draw, and follows', async () => {
    const seen: unknown[] = [];
    const note = async (request: Request) => {
      const text = await request.text();
      seen.push([request.method, new URL(request.url).pathname, text ? JSON.parse(text) : null]);
      return HttpResponse.json({ success: true });
    };
    server.use(
      http.post('*/api/discover/recipes/preview', ({ request }) => note(request)),
      http.put('*/api/discover/recipes/3', ({ request }) => note(request)),
      http.post('*/api/discover/recipes/3/playlist', ({ request }) => note(request)),
      http.delete('*/api/discover/recipes/3/playlist', ({ request }) => note(request)),
    );
    await previewRecipe({ recipe: RECIPE, recipe_id: 3, seed: 'abc' });
    await saveRecipe(RECIPE, 3, 'abc');
    await followRecipe(3, true);
    await followRecipe(3, false);
    expect(seen).toEqual([
      ['POST', '/api/discover/recipes/preview', { ...RECIPE, recipe_id: 3, seed: 'abc' }],
      ['PUT', '/api/discover/recipes/3', { ...RECIPE, seed: 'abc' }],
      ['POST', '/api/discover/recipes/3/playlist', null],
      ['DELETE', '/api/discover/recipes/3/playlist', null],
    ]);
  });
});
