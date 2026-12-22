import { HttpResponse, http } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

import type { Recipe, RecipeMixCard } from './-discover.recipes';

import {
  deleteRecipe,
  fetchRecipes,
  formFromRecipe,
  keepRecipe,
  parseNames,
  RECIPE_FORM_DEFAULTS,
  RECIPE_SCHEDULES,
  recipeFormProblem,
  recipeFromForm,
  recipeMix,
  recipeVerb,
  refreshRecipe,
  saveRecipe,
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

describe('the form', () => {
  it('round-trips a recipe', () => {
    const form = formFromRecipe(RECIPE);
    expect(form).toEqual({
      name: 'Prog',
      seeds: 'Tool, Soen',
      genres: '',
      tags: 'progressive metal',
      relatedArtists: 'Karnivool',
      yearFrom: '2010',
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
    });
    expect(recipeFromForm(form)).toEqual({
      ...RECIPE,
      mix: { library: 60, discovery: 30, trending: 10 },
      exclude_tags: [],
      deep_cuts: false,
      weekday: null,
      hour: null,
    });
  });

  it('round-trips the newer fields, and a newer source only with a share', () => {
    const r = {
      ...RECIPE,
      mix: { library: 0.2, discovery: 0, trending: 0, new_releases: 0.8 },
      exclude_tags: ['christmas'],
      deep_cuts: true,
      weekday: 4,
      hour: 9,
    };
    const form = formFromRecipe(r);
    expect([
      form.newReleases,
      form.recent,
      form.excludeTags,
      form.deepCuts,
      form.weekday,
      form.hour,
    ]).toEqual([80, 0, 'christmas', true, '4', '9']);
    const back = recipeFromForm(form);
    expect(back.mix).toEqual({ library: 20, discovery: 0, trending: 0, new_releases: 80 });
    expect([back.exclude_tags, back.deep_cuts, back.weekday, back.hour]).toEqual([
      ['christmas'],
      true,
      4,
      9,
    ]);
    // a daily recipe has no weekday, a manual one no hour
    expect(recipeFromForm({ ...form, schedule: 'daily' }).weekday).toBeNull();
    expect(recipeFromForm({ ...form, schedule: 'manual' }).hour).toBeNull();
  });

  it('reads a legacy recipe that predates tags', () => {
    const legacy = { ...RECIPE } as Partial<Recipe>;
    delete legacy.tags;
    delete legacy.related_artists;
    const form = formFromRecipe(legacy as Recipe);
    expect(form.tags).toBe('');
    expect(form.relatedArtists).toBe('');
  });

  it('says what stops it being saved', () => {
    expect(recipeFormProblem(RECIPE_FORM_DEFAULTS)).toBe('Give the mix a name.');
    expect(recipeFormProblem({ ...RECIPE_FORM_DEFAULTS, name: 'x' })).toBe(
      'Add at least one artist, genre, tag or related artist, or use recent listening or the charts.',
    );
    // recent listening or the charts are a recipe on their own
    expect(recipeFormProblem({ ...RECIPE_FORM_DEFAULTS, name: 'x', charts: 100 })).toBe('');
    expect(recipeFormProblem({ ...RECIPE_FORM_DEFAULTS, name: 'x', tags: 'metal' })).toBe('');
    expect(recipeFormProblem({ ...RECIPE_FORM_DEFAULTS, name: 'x', relatedArtists: 'Soen' })).toBe(
      '',
    );
    expect(
      recipeFormProblem({
        ...RECIPE_FORM_DEFAULTS,
        name: 'x',
        genres: 'metal',
        library: 0,
        discovery: 0,
        trending: 0,
      }),
    ).toBe('Turn up at least one source.');
    expect(recipeFormProblem({ ...RECIPE_FORM_DEFAULTS, name: 'x', genres: 'metal' })).toBe('');
  });

  it('reads comma lists and plain years', () => {
    expect(parseNames(' Tool,, Soen ,')).toEqual(['Tool', 'Soen']);
    expect(
      recipeFromForm({ ...RECIPE_FORM_DEFAULTS, yearFrom: 'soon', yearTo: '1999' }).year_from,
    ).toBeNull();
    expect(RECIPE_SCHEDULES.map((s) => s.value)).toEqual(['daily', 'weekly', 'manual']);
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
});
