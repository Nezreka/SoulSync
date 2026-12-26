/**
 * The anime permission set in Settings > People: once there is an anime
 * library the catalogue sends an Anime category whose rows mirror TV's
 * (core.permissions), and every screen here reads them the way it reads
 * TV's: the follow rating, TV's rating words, the anime quality list, the
 * summary, the people table's Anime column, and anime alone opening the
 * video side. With no anime library none of it shows.
 */

import { render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { PeopleData } from './data';
import type {
  Catalogue as EditorCatalogue,
  CatalogueRow as EditorRow,
  PermMap as EditorPerms,
  ProfilePermissions,
  QualityOptions as EditorQuality,
  Template as EditorTemplate,
} from './editor/types';
import type { Catalogue, CatalogueRow, PermMap, Person, QualityOptions } from './types';

import { FIXTURE } from './__fixtures__/people-msw';
import FIX from './editor/__fixtures__/permissions.json';
import { pagesFor } from './editor/look';
import {
  buildModel,
  initialDraft,
  modeHelp,
  qualityOptionsFor,
  ratingWord,
  resolve,
} from './editor/model';
import { buildSummary } from './editor/summary';
import { animeLive, personCells, qualityFor, rowById, valueText } from './model';
import { PeopleHome } from './people-home';
import { featureUsable } from './sidebar-look';

vi.mock('./editor/index.ts', () => ({ openPersonEditor: vi.fn(() => true) }));

/** the anime rows the server adds: TV's, renamed (core.permissions) */
function withAnime<C extends { categories: Array<{ id: string }>; rows: Array<{ id: string }> }>(
  cat: C,
): C {
  const rows = cat.rows.flatMap((r) => {
    const row = r as unknown as Record<string, unknown> & { id: string; category: string };
    const shared = (row.also_in as string[] | undefined)?.includes('tv')
      ? [{ ...row, also_in: [...(row.also_in as string[]), 'anime'] }]
      : [row];
    if (row.category !== 'tv') return shared;
    const id = `anime.${row.id.split('.')[1]}`;
    const twin = {
      ...row,
      id,
      category: 'anime',
      needs: ((row.needs as string[]) ?? []).map((n) => n.replace('tv.', 'anime.')),
      set_row: typeof row.set_row === 'string' ? row.set_row.replace('tv.', 'anime.') : null,
      media: row.media ? 'anime' : null,
    };
    return [...shared, twin];
  });
  const at = cat.categories.findIndex((c) => c.id === 'tv') + 1;
  const categories = [
    ...cat.categories.slice(0, at),
    { id: 'anime', label: 'Anime', help: 'Anime shows, held apart from TV.' },
    ...cat.categories.slice(at),
  ];
  return { ...cat, categories, rows } as unknown as C;
}

/* ── the person editor's pure half ─────────────────────────────────────── */

const editorCatalogue = withAnime(FIX.catalogue as unknown as EditorCatalogue);

/** maya, with the anime rows the server would send after the once-copy */
function maya(eff: EditorPerms = {}, policy: EditorPerms = {}): ProfilePermissions {
  const base = FIX.maya as unknown as ProfilePermissions;
  const effective: EditorPerms = { ...base.effective };
  for (const [k, v] of Object.entries(base.effective))
    if (k.startsWith('tv.')) effective[`anime.${k.slice(3)}`] = v;
  Object.assign(effective, eff);
  const rows = base.rows.flatMap((r) =>
    r.id.startsWith('tv.')
      ? [r, { ...r, id: `anime.${r.id.slice(3)}`, value: effective[`anime.${r.id.slice(3)}`] }]
      : [r],
  );
  for (const r of rows) {
    if (r.id in policy) r.ceiling = policy[r.id];
    if (r.id in eff) r.template_value = eff[r.id];
  }
  return { ...base, effective, rows, mode: 'legacy', template: null, overrides: {} };
}

const editorModel = (saved: ProfilePermissions, quality?: Partial<EditorQuality>) =>
  buildModel(editorCatalogue, FIX.templates.templates as unknown as EditorTemplate[], saved, {
    ...(FIX.quality as unknown as EditorQuality),
    ...quality,
  });

const editorRow = (id: string) => editorCatalogue.rows.find((r) => r.id === id) as EditorRow;

describe('the editor reads the anime rows like TV', () => {
  it('resolves an anime rating that follows movies, under its own ceiling', () => {
    const saved = maya(
      { 'movies.max_rating': 'R', 'anime.max_rating': 'follow' },
      { 'anime.max_rating': 'PG-13' },
    );
    const { effective } = resolve(editorModel(saved), initialDraft(saved));
    expect(effective['anime.max_rating']).toBe('PG-13');
  });

  it('says the anime rating in TV words', () => {
    expect(ratingWord(editorRow('anime.max_rating'), 'PG-13')).toBe('TV-14');
  });

  it('offers anime the anime quality list, else the show list', () => {
    const own = [{ id: 9, name: 'Anime 1080p' }];
    expect(qualityOptionsFor(editorModel(maya(), { anime: own }), 'anime')).toEqual(own);
    expect(qualityOptionsFor(editorModel(maya()), 'anime')).toEqual(
      (FIX.quality as unknown as EditorQuality).tv,
    );
  });

  it('describes anime requests the way it describes TV requests', () => {
    const row = editorRow('anime.get');
    expect(modeHelp(row, 'ask')).toContain('A season or a whole series is one request.');
    expect(modeHelp(row, 'none')).toContain('they watch what');
  });

  it('puts anime in the summary: its own line, the sentence and the limits', () => {
    const saved = maya({
      'movies.access': true,
      'tv.access': true,
      'anime.access': true,
      'movies.get': 'ask',
      'tv.get': 'ask',
      'anime.get': 'ask',
      'anime.request_limit': { n: 3, days: 7 },
    });
    const m = editorModel(saved);
    const s = buildSummary(m, resolve(m, initialDraft(saved)).effective, false);
    expect(s.lines.map((l) => l.title)).toContain('Anime');
    const sentence = s.sentence.map((b) => b.text).join('');
    expect(sentence).toContain('movies, shows and anime');
    expect(sentence).toContain('3 anime asks a week');
  });

  it('opens the video side with anime alone, and only while the anime rows count', () => {
    const only = { 'music.access': false, 'movies.access': false, 'tv.access': false };
    const eff = { ...only, 'anime.access': true } as EditorPerms;
    expect(pagesFor(editorModel(maya()), eff).sides).toBe('video');
    const plain = buildModel(
      FIX.catalogue as unknown as EditorCatalogue,
      FIX.templates.templates as unknown as EditorTemplate[],
      FIX.maya as unknown as ProfilePermissions,
      FIX.quality as unknown as EditorQuality,
    );
    expect(pagesFor(plain, eff).sides).toBe('music');
  });
});

/* ── policy, templates and the people table ────────────────────────────── */

const plainCatalogue = FIXTURE.catalogue as unknown as Catalogue;
const animeCatalogue = withAnime(plainCatalogue);
const rows = rowById(animeCatalogue);
const quality = FIXTURE.quality as unknown as QualityOptions;

describe('policy and templates read the anime rows like TV', () => {
  it('knows when the anime rows count', () => {
    expect(animeLive(animeCatalogue)).toBe(true);
    expect(animeLive(plainCatalogue)).toBe(false);
  });

  it('uses TV words and the anime quality list for anime rows', () => {
    expect(valueText(rows['anime.max_rating'] as CatalogueRow, 'G', quality)).toBe('TV-Y7');
    const own = [{ id: 9, name: 'Anime 1080p' }];
    expect(qualityFor(rows['anime.quality'] as CatalogueRow, { ...quality, anime: own })).toEqual(
      own,
    );
  });

  it("counts anime alone as the video side in a template's Sidebar & look", () => {
    const video = { id: 'video', label: 'Video' };
    const perms = { 'movies.access': false, 'tv.access': false, 'anime.access': true };
    expect(featureUsable(video, perms, animeCatalogue)).toBe(true);
    expect(featureUsable(video, perms, plainCatalogue)).toBe(false);
  });
});

const member: PermMap = {
  'music.access': true,
  'music.get': 'download',
  'movies.access': true,
  'movies.get': 'download',
  'movies.max_rating': 'PG-13',
  'tv.access': true,
  'tv.get': 'download',
  'tv.max_rating': 'follow',
  'anime.access': true,
  'anime.get': 'ask',
  'anime.max_rating': 'follow',
  'anime.request_limit': { n: 2, days: 7 },
  'books.access': false,
};

describe("the people table's Anime column", () => {
  it('gives anime its own cell and its own limit, only with an anime library', () => {
    const cells = personCells(member, quality, { anime: { used: 1, limit: 2 } }, true);
    expect(cells.anime?.text).toBe('Asks first');
    expect(cells.anime?.sub).toContain('TV-14');
    expect(cells.requests.text).toBe('1 of 2 used');
    expect(cells.requests.sub).toBe('anime asks a week');
    const none = personCells(member, quality, null, false);
    expect(none.anime).toBeUndefined();
    expect(none.requests.text).toBe('No limit');
  });

  const person = { id: 2, name: 'Maya', is_admin: false } as Person;
  const data = (catalogue: Catalogue): PeopleData => ({
    catalogue,
    quality,
    policy: {},
    templates: [],
    signupTemplateId: null,
    people: [
      {
        person,
        failed: false,
        perms: {
          profile: { id: 2, name: 'Maya', is_admin: false },
          mode: 'template',
          template: { id: 1, name: 'Teen', slug: 'teen' },
          overrides: {},
          effective: member,
          changed_categories: [],
          capped: [],
          needs_look: [],
          summary: { sentence: '', lines: [], never: [] },
        },
      },
    ],
    waiting: null,
    openInvites: null,
  });

  it('draws the column only while there is an anime library', () => {
    const { unmount } = render(<PeopleHome data={data(animeCatalogue)} meId={1} />);
    const table = screen.getByRole('table', { name: 'People' });
    expect(within(table).getByRole('columnheader', { name: 'Anime' })).toBeInTheDocument();
    const row = within(table)
      .getAllByRole('row')
      .find((r) => within(r).queryByText('Maya', { selector: 'div' }))!;
    expect(within(row).getAllByRole('cell')).toHaveLength(8);
    unmount();
    render(<PeopleHome data={data(plainCatalogue)} meId={1} />);
    expect(screen.queryByRole('columnheader', { name: 'Anime' })).toBeNull();
  });
});
