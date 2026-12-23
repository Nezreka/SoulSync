/**
 * build or change a mix: what it starts from on the left, the songs it would
 * give on the right, changing as you go. nothing is saved until you say so,
 * and what's saved is what was shown. the server makes the mix
 * (core/personalized/recipes.py); this only asks.
 */

import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useEffect, useId, useMemo, useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { playPlaylist } from '@/features/playlists/play-playlist';
import { findArtists, findSongs, useSettled } from '@/features/smart-playlists/finding';
import s from '@/features/smart-playlists/smart-editor.module.css';
import { fetchSmartOptions } from '@/features/smart-playlists/smart-playlists';
import { SongRows } from '@/features/smart-playlists/song-rows';
import { type Choice, TokenPicker } from '@/features/smart-playlists/token-picker';
import { t as i18nT, useTranslation } from '@/i18n';

import { whyLine } from '../-discover.explanation';
import {
  deleteRecipe,
  fetchStarters,
  formFromRecipe,
  previewRecipe,
  RECIPE_FORM_DEFAULTS,
  RECIPE_SCHEDULES,
  type RecipeForm,
  recipeFormProblem,
  recipeFromForm,
  type RecipeMixCard,
  type RecipePreview,
  saveRecipe,
  SHARES,
  songsFrom,
  spanText,
  suggestedMixName,
  WEEKDAYS,
  weekdayLabel,
} from '../-discover.recipes';
import { fetchPickerArtists } from '../-discover.starter';
import r from './recipe-editor.module.css';

const PREVIEW_AFTER_MS = 450;
const LENGTHS = [20, 30, 40, 50, 75, 100];

const chips = (names: string[]): Choice[] => names.map((n) => ({ value: n, label: n }));
const words = (picked: Choice[]) => picked.map((c) => c.label);
const newDraw = () => Math.random().toString(36).slice(2, 12);

/** yours first, then anybody else by that name: a mix can start from an
 *  artist you have nothing by */
async function anyArtist(term: string, signal: AbortSignal): Promise<Choice[]> {
  const [mine, theirs] = await Promise.all([
    findArtists(term, signal).catch(() => []),
    fetchPickerArtists({ query: term }).catch(() => ({ artists: [], genres: [] })),
  ]);
  const has = new Set(mine.map((c) => c.label.toLowerCase()));
  return [
    ...mine.map((c) => ({
      ...c,
      note: i18nT('discover.recipes.inYourLibrary', { defaultValue: 'in your library' }),
    })),
    ...theirs.artists.filter((a) => !has.has(a.name.toLowerCase())).map((a) => chips([a.name])[0]),
  ];
}

async function askForMix(question: string, signal: AbortSignal): Promise<RecipePreview> {
  const answer = await previewRecipe(
    JSON.parse(question) as Parameters<typeof previewRecipe>[0],
    signal,
  );
  if (!answer.mix)
    throw new Error(
      answer.error ||
        i18nT('discover.recipes.previewFailed', { defaultValue: "Couldn't make a mix of that." }),
    );
  return answer.mix;
}

/**
 * the songs for the latest question, asked one at a time: a mix takes the
 * server a second or two, and every step of a slider would start another
 */
function usePreview(question: string) {
  const [asked, setAsked] = useState('');
  const { data, error, isFetching, isPlaceholderData, refetch } = useQuery({
    queryKey: ['recipe-preview', asked],
    queryFn: ({ signal }) => askForMix(asked, signal),
    enabled: asked !== '',
    placeholderData: keepPreviousData,
    staleTime: Infinity,
    retry: false,
  });
  useEffect(() => {
    if (!isFetching) setAsked(question);
  }, [isFetching, question]);
  const old = asked !== question || isPlaceholderData || isFetching;
  return { data, old, error: old ? null : error, again: refetch };
}

/** what the filters had to give, in words */
function loosened(mix: RecipePreview, form: RecipeForm): string {
  const said: Record<string, string> = {
    year_range: i18nT('discover.recipes.widerYears', {
      years:
        spanText(form.yearFrom, form.yearTo) ||
        i18nT('discover.recipes.thoseYears', { defaultValue: 'those years' }),
      defaultValue: 'Nothing fits {{years}}, so the years are wider',
    }),
    tags: i18nT('discover.recipes.noTags', {
      defaultValue: 'no song has those tags, so they don’t count',
    }),
    genres: i18nT('discover.recipes.noGenres', {
      defaultValue: 'nothing in those genres, so they don’t count',
    }),
  };
  const text = mix.broadened
    .map((b) => said[b])
    .filter(Boolean)
    .join('; ');
  return text ? `${text.charAt(0).toUpperCase()}${text.slice(1)}.` : '';
}

function Preview({
  form,
  recipeId,
  draw,
  onOthers,
}: {
  form: RecipeForm;
  recipeId?: number;
  draw?: string;
  onOthers: () => void;
}) {
  const { t } = useTranslation();
  const problem = recipeFormProblem(form);
  const asking = useMemo(() => {
    if (problem) return '';
    // the name and when it renews change no song
    const recipe = {
      ...recipeFromForm(form),
      name: 'Mix',
      schedule: 'manual' as const,
      weekdays: [],
      hour: null,
    };
    return JSON.stringify({ recipe, recipe_id: recipeId, seed: draw });
  }, [draw, form, problem, recipeId]);
  const { data, error, old, again } = usePreview(useSettled(asking, PREVIEW_AFTER_MS));

  if (problem)
    return (
      <div className={s.nothing}>
        <strong>
          {t('discover.recipes.previewEmptyTitle', { defaultValue: 'Your songs show up here' })}
        </strong>
        <span>{problem}</span>
      </div>
    );
  if (error)
    return (
      <div className={s.nothing} role="alert">
        <strong>{error.message}</strong>
        <button type="button" className={r.others} onClick={() => void again()}>
          {t('discover.recipes.tryAgain', { defaultValue: 'Try again' })}
        </button>
      </div>
    );
  if (!data)
    return (
      <div className={s.nothing}>
        {t('discover.recipes.puttingTogether', { defaultValue: 'Putting it together…' })}
      </div>
    );

  const { tracks } = data;
  const mine = tracks.filter((song) => song.owned).length;
  const note = loosened(data, form);
  return (
    <>
      <div className={s.previewHead} aria-busy={old}>
        <div>
          <strong>
            {t('discover.recipes.songCount', {
              count: tracks.length,
              defaultValue: '{{count}} songs',
              defaultValue_one: '{{count}} song',
            })}
          </strong>
          <span>
            {!tracks.length
              ? ''
              : mine === tracks.length
                ? t('discover.recipes.allYours', { defaultValue: 'all yours' })
                : mine
                  ? t('discover.recipes.someYours', {
                      mine,
                      fresh: tracks.length - mine,
                      defaultValue: '{{mine}} yours, {{fresh}} new to you',
                    })
                  : t('discover.recipes.allNew', { defaultValue: 'all new to you' })}
          </span>
        </div>
        <div className={r.headButtons}>
          <button type="button" className={r.others} disabled={!tracks.length} onClick={onOthers}>
            {t('discover.recipes.showOthers', { defaultValue: 'Show others' })}
          </button>
          <button
            type="button"
            className={s.play}
            disabled={!mine || old}
            title={
              mine
                ? undefined
                : t('discover.recipes.noneYet', { defaultValue: 'You have none of these yet' })
            }
            onClick={() =>
              void playPlaylist(
                tracks.map((song) => ({
                  track_name: song.name,
                  artist_name: song.artists[0]?.name,
                  album_name: song.album?.name,
                  image_url: song.album?.images?.[0]?.url,
                  library_track_id: song.library_track_id,
                })),
                form.name || suggestedMixName(form),
              )
            }
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M8 5.5v13l11-6.5z" />
            </svg>
            {t('discover.recipes.play', { defaultValue: 'Play' })}
          </button>
        </div>
      </div>
      {note ? <p className={r.note}>{note}</p> : null}
      {tracks.length ? (
        <SongRows
          old={old}
          songs={tracks.map((song) => {
            const who = song.artists.map((a) => a.name).join(', ');
            const why = whyLine(song.why);
            return {
              key: `${who}|${song.name}`,
              title: song.name,
              line: why ? `${who} · ${why}` : who,
              image: song.album?.images?.[0]?.url,
              note: song.owned ? undefined : t('discover.recipes.newSong', { defaultValue: 'New' }),
            };
          })}
        />
      ) : (
        <div className={s.nothing}>
          <strong>{t('discover.recipes.nothingFits', { defaultValue: 'Nothing fits yet' })}</strong>
          <span>
            {t('discover.recipes.nothingFitsHint', {
              defaultValue: 'Add another artist or genre, or loosen what narrows it down.',
            })}
          </span>
        </div>
      )}
      {tracks.length && tracks.length < form.length ? (
        <p className={r.note}>
          {t('discover.recipes.allThereIs', {
            artists: tracks.length,
            defaultValue:
              "That's all there is: one song per artist, and {{artists}} artists fit. Add an artist or a genre for more.",
          })}
        </p>
      ) : null}
    </>
  );
}

function Range({
  label,
  from,
  to,
  onChange,
}: {
  label: string;
  from: string;
  to: string;
  onChange: (from: string, to: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <>
      <input
        type="number"
        inputMode="numeric"
        className={`${s.number} ${s.wide}`}
        aria-label={t('discover.recipes.rangeFrom', { label, defaultValue: '{{label}} from' })}
        placeholder={t('discover.recipes.anyPlaceholder', { defaultValue: 'Any' })}
        value={from}
        onChange={(e) => onChange(e.target.value, to)}
      />
      <span className={s.quiet}>{t('discover.recipes.rangeBetween', { defaultValue: 'to' })}</span>
      <input
        type="number"
        inputMode="numeric"
        className={`${s.number} ${s.wide}`}
        aria-label={t('discover.recipes.rangeTo', { label, defaultValue: '{{label}} to' })}
        placeholder={t('discover.recipes.anyPlaceholder', { defaultValue: 'Any' })}
        value={to}
        onChange={(e) => onChange(from, e.target.value)}
      />
    </>
  );
}

export function RecipeEditor({
  editing,
  onClose,
  onSaved,
}: {
  /** The recipe being edited; absent for a new one. */
  editing?: RecipeMixCard | null;
  onClose: () => void;
  /** Saved or deleted: the caller refreshes the mixes. */
  onSaved: (message: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <DialogFrame
      open
      onOpenChange={(open) => !open && onClose()}
      aria-label={
        editing
          ? t('discover.recipes.editTitle', { defaultValue: 'Edit mix' })
          : t('discover.recipes.buildTitle', { defaultValue: 'Build a mix' })
      }
      id="mix-editor"
      viewportClassName={s.back}
      className={s.dialog}
    >
      <Form editing={editing ?? null} onClose={onClose} onSaved={onSaved} />
    </DialogFrame>
  );
}

function Form({
  editing,
  onClose,
  onSaved,
}: {
  editing: RecipeMixCard | null;
  onClose: () => void;
  onSaved: (message: string) => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [form, setForm] = useState<RecipeForm>(() =>
    editing ? formFromRecipe(editing.recipe, editing.sounds) : RECIPE_FORM_DEFAULTS,
  );
  // a mix you're changing keeps its songs until you ask for others
  const [draw, setDraw] = useState<string | undefined>(() => (editing ? undefined : newDraw()));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [sure, setSure] = useState(false);
  const starters = useQuery({
    queryKey: ['recipe-starters'],
    queryFn: fetchStarters,
    enabled: !editing,
    staleTime: 60_000,
    retry: false,
  });
  const library = useQuery({
    queryKey: ['smart-options'],
    queryFn: fetchSmartOptions,
    staleTime: 60_000,
    retry: false,
  });
  const genres = useMemo<Choice[]>(
    () =>
      (library.data?.genres ?? []).map((g) => ({
        value: g.name,
        label: g.name,
        note: g.songs?.toLocaleString(),
      })),
    [library.data],
  );
  const set = (change: Partial<RecipeForm>) => setForm((was) => ({ ...was, ...change }));
  const suggested = suggestedMixName(form);
  const problem = recipeFormProblem(form);
  const timed = form.bpmFrom !== '' || form.bpmTo !== '';
  const { songs, with_bpm: heard } = library.data ?? {};

  const run = (what: Promise<{ success?: boolean; error?: string }>, failed: string) => {
    setBusy(true);
    setError('');
    return what
      .then((res) => {
        if (res.success === false) throw new Error(res.error || failed);
        return res;
      })
      .catch((e: unknown) => {
        setError(e instanceof Error ? e.message : failed);
        return null;
      })
      .finally(() => setBusy(false));
  };

  const save = async () => {
    if (problem) {
      setError(problem);
      return;
    }
    const recipe = recipeFromForm(form);
    const res = (await run(
      saveRecipe(recipe, editing?.recipe_id, draw),
      t('discover.recipes.saveFailed', { defaultValue: "Couldn't save the mix." }),
    )) as { mix?: RecipeMixCard } | null;
    if (!res) return;
    if (res.mix?.building)
      onSaved(
        t('discover.recipes.stillBuilding', {
          name: recipe.name,
          defaultValue: "Saved {{name}}. It's still building",
        }),
      );
    else
      onSaved(
        editing
          ? t('discover.recipes.updated', { name: recipe.name, defaultValue: 'Updated {{name}}' })
          : t('discover.recipes.built', { name: recipe.name, defaultValue: 'Built {{name}}' }),
      );
  };

  const remove = async () => {
    if (!editing) return;
    if (!sure) {
      setSure(true);
      return;
    }
    if (
      await run(
        deleteRecipe(editing.recipe_id),
        t('discover.recipes.deleteFailed', { defaultValue: "Couldn't delete the mix." }),
      )
    )
      onSaved(
        t('discover.recipes.deleted', { name: editing.name, defaultValue: 'Deleted {{name}}' }),
      );
  };

  const names = (
    key: 'artists' | 'genres' | 'tags' | 'excludeTags',
    label: string,
    placeholder: string,
    hint: string,
    more: Partial<Parameters<typeof TokenPicker>[0]> = {},
  ) => (
    <div className={r.field}>
      <span>{label}</span>
      <TokenPicker
        label={label}
        placeholder={placeholder}
        picked={chips(form[key])}
        freeText
        onChange={(picked) => set({ [key]: words(picked) })}
        {...more}
      />
      {hint}
    </div>
  );

  return (
    <form
      className={s.form}
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <header className={s.head}>
        <input
          className={s.name}
          aria-label={t('discover.recipes.nameLabel', { defaultValue: 'Name' })}
          maxLength={80}
          placeholder={
            suggested || t('discover.recipes.nameYourMix', { defaultValue: 'Name your mix' })
          }
          value={form.name}
          onChange={(e) => set({ name: e.target.value })}
        />
        <button
          type="button"
          className={s.close}
          aria-label={t('discover.recipes.close', { defaultValue: 'Close' })}
          onClick={onClose}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </header>
      <div className={s.sides}>
        <div className={s.left}>
          {starters.data?.starters?.length ? (
            <div
              className={s.starters}
              role="group"
              aria-label={t('discover.recipes.startFromIdea', {
                defaultValue: 'Start from an idea',
              })}
            >
              {starters.data.starters.map((st) => (
                <button
                  key={st.key}
                  type="button"
                  onClick={() => setForm(formFromRecipe(st.recipe))}
                >
                  <b>{st.recipe.name}</b>
                  <span>{st.line}</span>
                </button>
              ))}
            </div>
          ) : null}

          <section>
            <h3>{t('discover.recipes.startsFrom', { defaultValue: 'Starts from' })}</h3>
            <div className={r.pair}>
              {names(
                'artists',
                t('discover.recipes.artistsLabel', { defaultValue: 'Artists' }),
                t('discover.recipes.artistsPlaceholder', {
                  defaultValue: 'Type an artist, in your library or not',
                }),
                t('discover.recipes.artistsHint', { defaultValue: 'Them, and artists like them.' }),
                { search: anyArtist, max: 20 },
              )}
              {names(
                'genres',
                t('discover.recipes.genresLabel', { defaultValue: 'Genres' }),
                t('discover.recipes.genresPlaceholder', { defaultValue: 'Rock, metal, jazz…' }),
                '',
                { choices: genres, max: 10 },
              )}
              <div className={r.field}>
                <span>
                  {t('discover.recipes.soundsLabel', {
                    defaultValue: 'Songs it should sound like',
                  })}
                </span>
                <TokenPicker
                  label={t('discover.recipes.soundsLabel', {
                    defaultValue: 'Songs it should sound like',
                  })}
                  placeholder={t('discover.recipes.soundsPlaceholder', {
                    defaultValue: 'Up to five songs of yours',
                  })}
                  max={5}
                  picked={form.sounds.map((x) => ({ value: x.id, label: x.title, note: x.artist }))}
                  search={findSongs}
                  onChange={(picked) =>
                    set({
                      sounds: picked.map((c) => ({
                        id: Number(c.value),
                        title: c.label,
                        artist: c.note,
                      })),
                    })
                  }
                />
              </div>
            </div>
          </section>

          <section>
            <h3>
              {t('discover.recipes.sharesLegend', { defaultValue: 'Where the songs come from' })}
            </h3>
            <div className={r.shares}>
              {SHARES.map(({ key, label, hint }) => {
                const n = songsFrom(form, key);
                return (
                  <label key={key} className={form.shares[key] ? r.share : `${r.share} ${r.off}`}>
                    {label}
                    <output htmlFor={`${id}-${key}`}>
                      {form.shares[key]
                        ? t('discover.recipes.songCount', {
                            count: n,
                            defaultValue: '{{count}} songs',
                            defaultValue_one: '{{count}} song',
                          })
                        : t('discover.recipes.noSongs', { defaultValue: 'none' })}
                    </output>
                    <i>{hint}</i>
                    <input
                      id={`${id}-${key}`}
                      type="range"
                      min={0}
                      max={100}
                      step={5}
                      value={form.shares[key]}
                      aria-label={t('discover.recipes.shareAria', {
                        label,
                        defaultValue: '{{label}} share',
                      })}
                      onChange={(e) =>
                        set({ shares: { ...form.shares, [key]: Number(e.target.value) } })
                      }
                    />
                  </label>
                );
              })}
            </div>
            <p className={s.quiet}>
              {t('discover.recipes.shareShortHint', {
                defaultValue: 'One that comes up short hands its share to the others.',
              })}
            </p>
          </section>

          <section>
            <h3>{t('discover.recipes.narrowDown', { defaultValue: 'Narrow it down' })}</h3>
            <div className={r.pair}>
              <div className={r.field}>
                <span>{t('discover.recipes.years', { defaultValue: 'Years' })}</span>
                <div className={r.line}>
                  <Range
                    label={t('discover.recipes.years', { defaultValue: 'Years' })}
                    from={form.yearFrom}
                    to={form.yearTo}
                    onChange={(yearFrom, yearTo) => set({ yearFrom, yearTo })}
                  />
                </div>
                {library.data?.decades?.length ? (
                  <div
                    className={s.decades}
                    role="group"
                    aria-label={t('discover.recipes.decades', { defaultValue: 'Decades' })}
                  >
                    {library.data.decades
                      .filter((d) => d.year >= 1950)
                      .map((d) => {
                        const on =
                          form.yearFrom === String(d.year) && form.yearTo === String(d.year + 9);
                        return (
                          <button
                            key={d.year}
                            type="button"
                            aria-pressed={on}
                            onClick={() =>
                              set(
                                on
                                  ? { yearFrom: '', yearTo: '' }
                                  : { yearFrom: String(d.year), yearTo: String(d.year + 9) },
                              )
                            }
                          >
                            {d.year < 2000 ? `${d.year % 100}s` : `${d.year}s`}
                          </button>
                        );
                      })}
                  </div>
                ) : null}
              </div>
              <div className={r.field}>
                <span>{t('discover.recipes.tempo', { defaultValue: 'Tempo' })}</span>
                <div className={r.line}>
                  <Range
                    label={t('discover.recipes.tempo', { defaultValue: 'Tempo' })}
                    from={form.bpmFrom}
                    to={form.bpmTo}
                    onChange={(bpmFrom, bpmTo) => set({ bpmFrom, bpmTo })}
                  />
                  <span className={s.quiet}>
                    {t('discover.recipes.bpmUnit', { defaultValue: 'beats a minute' })}
                  </span>
                </div>
                {timed
                  ? heard != null && songs && heard < songs * 0.9
                    ? t('discover.recipes.tempoNoteHeard', {
                        heard: heard.toLocaleString(),
                        songs: songs.toLocaleString(),
                        defaultValue:
                          'Only songs of yours: SoulSync has to hear a song to know how fast it is, and it has heard {{heard}} of {{songs}} so far.',
                      })
                    : t('discover.recipes.tempoNote', {
                        defaultValue:
                          'Only songs of yours: SoulSync has to hear a song to know how fast it is.',
                      })
                  : null}
              </div>
              {names(
                'tags',
                t('discover.recipes.tagsLabel', { defaultValue: 'Only with these tags' }),
                t('discover.recipes.anyPlaceholder', { defaultValue: 'Any' }),
                t('discover.recipes.tagsHint', {
                  defaultValue: 'A song needs one of them, whoever it’s by.',
                }),
                { choices: genres, max: 10 },
              )}
              {names(
                'excludeTags',
                t('discover.recipes.excludeLabel', { defaultValue: 'Never these' }),
                t('discover.recipes.excludePlaceholder', { defaultValue: 'Christmas, metalcore…' }),
                t('discover.recipes.excludeHint', {
                  defaultValue: 'A genre takes its own kinds along: metal takes black metal.',
                }),
                { choices: genres, max: 10 },
              )}
            </div>
          </section>

          <label className={s.toggle}>
            <input
              type="checkbox"
              checked={form.deepCuts}
              onChange={(e) => set({ deepCuts: e.target.checked })}
            />
            <span>
              <b>{t('discover.recipes.deepCutsLabel', { defaultValue: 'Deep cuts' })}</b>
              <i>
                {t('discover.recipes.deepCutsHint', {
                  defaultValue: 'The songs an artist isn’t known for.',
                })}
              </i>
            </span>
          </label>

          <section className={s.shape}>
            <label className={s.pick}>
              <span>{t('discover.recipes.songsLabel', { defaultValue: 'Songs' })}</span>
              <select
                className={s.select}
                value={form.length}
                onChange={(e) => set({ length: Number(e.target.value) })}
              >
                {[...new Set([...LENGTHS, form.length])]
                  .sort((a, b) => a - b)
                  .map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
              </select>
            </label>
            <label className={s.pick}>
              <span>{t('discover.recipes.renewsLabel', { defaultValue: 'A new one' })}</span>
              <select
                className={s.select}
                value={form.schedule}
                onChange={(e) => set({ schedule: e.target.value as RecipeForm['schedule'] })}
              >
                {RECIPE_SCHEDULES.map((x) => (
                  <option key={x.value} value={x.value}>
                    {x.label}
                  </option>
                ))}
              </select>
            </label>
            {form.schedule === 'weekly' ? (
              <div className={s.pick}>
                <span>{t('discover.recipes.onLabel', { defaultValue: 'On' })}</span>
                <div
                  className={r.days}
                  role="group"
                  aria-label={t('discover.recipes.renewDays', { defaultValue: 'Days it renews' })}
                >
                  {WEEKDAYS.map((day, n) => (
                    <button
                      key={day}
                      type="button"
                      aria-label={weekdayLabel(n)}
                      aria-pressed={form.weekdays.includes(n)}
                      onClick={() =>
                        set({
                          weekdays: form.weekdays.includes(n)
                            ? form.weekdays.filter((d) => d !== n)
                            : [...form.weekdays, n],
                        })
                      }
                    >
                      {weekdayLabel(n).slice(0, 3)}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}
            {form.schedule === 'daily' || (form.schedule === 'weekly' && form.weekdays.length) ? (
              <label
                className={s.pick}
                title={t('discover.recipes.serverClockHint', {
                  defaultValue: 'By the server’s clock.',
                })}
              >
                <span>{t('discover.recipes.atLabel', { defaultValue: 'At' })}</span>
                <select
                  className={s.select}
                  value={form.hour}
                  onChange={(e) => set({ hour: e.target.value })}
                >
                  <option value="">
                    {form.schedule === 'daily'
                      ? t('discover.recipes.midnight', { defaultValue: 'midnight' })
                      : '06:00'}
                  </option>
                  {Array.from({ length: 24 }, (_, h) => (
                    <option key={h} value={String(h)}>
                      {`${String(h).padStart(2, '0')}:00`}
                    </option>
                  )).filter(
                    (_o, h) => h !== (form.schedule === 'daily' ? 0 : 6) || form.hour === String(h),
                  )}
                </select>
              </label>
            ) : null}
          </section>
        </div>
        <aside
          className={s.right}
          aria-label={t('discover.recipes.previewAria', {
            defaultValue: 'The songs it would give',
          })}
        >
          <Preview
            form={form}
            recipeId={editing?.recipe_id}
            draw={draw}
            onOthers={() => setDraw(newDraw())}
          />
        </aside>
      </div>
      <footer className={s.foot}>
        {editing ? (
          <button
            type="button"
            className={sure ? `${r.remove} ${r.armed}` : r.remove}
            disabled={busy}
            onClick={() => void remove()}
            onBlur={() => setSure(false)}
          >
            {sure
              ? t('discover.recipes.deleteConfirm', { defaultValue: 'Delete this mix?' })
              : t('discover.recipes.delete', { defaultValue: 'Delete' })}
          </button>
        ) : null}
        <span className={s.problem} role={error ? 'alert' : undefined}>
          {error}
        </span>
        <button type="button" className={s.cancel} onClick={onClose}>
          {t('discover.recipes.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button type="submit" className={s.save} disabled={busy || (!editing && !!problem)}>
          {busy
            ? t('discover.recipes.saving', { defaultValue: 'Saving…' })
            : editing
              ? t('discover.recipes.save', { defaultValue: 'Save' })
              : t('discover.recipes.buildIt', { defaultValue: 'Build it' })}
        </button>
      </footer>
    </form>
  );
}
