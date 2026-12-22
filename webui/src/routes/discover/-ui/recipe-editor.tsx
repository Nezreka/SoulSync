import { useEffect, useId, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { RecipeForm, RecipeMixCard, RecipeStarter } from '../-discover.recipes';

import {
  deleteRecipe,
  fetchStarters,
  formFromRecipe,
  RECIPE_FORM_DEFAULTS,
  RECIPE_SCHEDULES,
  recipeFormProblem,
  recipeFromForm,
  saveRecipe,
  weekdayLabel,
  WEEKDAYS,
} from '../-discover.recipes';

/**
 * Build or edit a mix recipe: what it's made of, how much of each source,
 * how long, how often it renews. The server applies the rules (one song per
 * artist, shortfalls redistributed, a reserve for failed downloads).
 */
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
  const titleId = useId();
  const [form, setForm] = useState<RecipeForm>(() =>
    editing ? formFromRecipe(editing.recipe) : RECIPE_FORM_DEFAULTS,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);
  // one-tap starters, filled in from your own listening (a new mix only)
  const [starters, setStarters] = useState<RecipeStarter[]>([]);
  useEffect(() => {
    if (editing) return;
    let live = true;
    fetchStarters()
      .then((res) => {
        if (live && res.starters) setStarters(res.starters);
      })
      .catch(() => {
        /* no starters: the form still works */
      });
    return () => {
      live = false;
    };
  }, [editing]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  const set = <K extends keyof RecipeForm>(key: K, value: RecipeForm[K]) =>
    setForm((f) => ({ ...f, [key]: value }));

  const save = () => {
    const problem = recipeFormProblem(form);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError('');
    saveRecipe(recipeFromForm(form), editing?.recipe_id)
      .then((res) => {
        if (res.success === false)
          throw new Error(
            res.error ||
              t('discover.recipes.saveFailed', { defaultValue: "Couldn't save the mix." }),
          );
        onSaved(
          editing
            ? t('discover.recipes.updated', {
                name: form.name.trim(),
                defaultValue: 'Updated {{name}}',
              })
            : t('discover.recipes.built', {
                name: form.name.trim(),
                defaultValue: 'Built {{name}}',
              }),
        );
      })
      .catch((e: unknown) =>
        setError(
          e instanceof Error
            ? e.message
            : t('discover.recipes.saveFailed', { defaultValue: "Couldn't save the mix." }),
        ),
      )
      .finally(() => setBusy(false));
  };

  const remove = () => {
    if (!editing) return;
    if (!confirmDelete) {
      setConfirmDelete(true);
      return;
    }
    setBusy(true);
    deleteRecipe(editing.recipe_id)
      .then((res) => {
        if (res.success === false)
          throw new Error(
            res.error ||
              t('discover.recipes.deleteFailed', { defaultValue: "Couldn't delete the mix." }),
          );
        onSaved(
          t('discover.recipes.deleted', {
            name: editing.name,
            defaultValue: 'Deleted {{name}}',
          }),
        );
      })
      .catch((e: unknown) =>
        setError(
          e instanceof Error
            ? e.message
            : t('discover.recipes.deleteFailed', { defaultValue: "Couldn't delete the mix." }),
        ),
      )
      .finally(() => setBusy(false));
  };

  const share = (
    key: 'library' | 'discovery' | 'trending' | 'newReleases' | 'recent' | 'charts',
    label: string,
    hint: string,
  ) => (
    <label className="recipe-share">
      <span className="recipe-share-label">
        {label} <span className="recipe-share-value">{form[key]}%</span>
      </span>
      <input
        type="range"
        min={0}
        max={100}
        step={5}
        value={form[key]}
        aria-label={t('discover.recipes.shareAria', {
          label,
          defaultValue: '{{label}} share',
        })}
        onChange={(e) => set(key, Number(e.target.value))}
      />
      <span className="recipe-hint">{hint}</span>
    </label>
  );

  return (
    <div
      className="modal-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="recipe-modal" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <div className="recipe-modal-header">
          <h2 id={titleId}>
            {editing
              ? t('discover.recipes.editTitle', { defaultValue: 'Edit mix' })
              : t('discover.recipes.buildTitle', { defaultValue: 'Build a mix' })}
          </h2>
          <p>
            {t('discover.recipes.modalSubtitle', {
              defaultValue:
                'It renews on its own, one song per artist, and keeps spares for downloads that fail.',
            })}
          </p>
          <button
            type="button"
            className="watch-all-close"
            aria-label={t('discover.recipes.close', { defaultValue: 'Close' })}
            onClick={onClose}
          >
            &times;
          </button>
        </div>
        <div className="recipe-modal-body">
          {starters.length ? (
            <div
              className="recipe-starters"
              role="group"
              aria-label={t('discover.recipes.startFrom', { defaultValue: 'Start from' })}
            >
              {starters.map((st) => (
                <button
                  key={st.key}
                  type="button"
                  className="recipe-starter"
                  onClick={() => setForm(formFromRecipe(st.recipe))}
                >
                  <b>{st.recipe.name}</b>
                  <span>{st.line}</span>
                </button>
              ))}
            </div>
          ) : null}
          <label className="recipe-field">
            <span>{t('discover.recipes.nameLabel', { defaultValue: 'Name' })}</span>
            <input
              type="text"
              value={form.name}
              maxLength={80}
              placeholder={t('discover.recipes.namePlaceholder', {
                defaultValue: 'Late night prog',
              })}
              onChange={(e) => set('name', e.target.value)}
            />
          </label>
          <label className="recipe-field">
            <span>{t('discover.recipes.seedArtistsLabel', { defaultValue: 'Seed artists' })}</span>
            <input
              type="text"
              value={form.seeds}
              placeholder={t('discover.recipes.seedArtistsPlaceholder', {
                defaultValue: 'Tool, Deftones',
              })}
              onChange={(e) => set('seeds', e.target.value)}
            />
            <span className="recipe-hint">
              {t('discover.recipes.seedArtistsHint', {
                defaultValue: 'Comma-separated. The mix draws on them and artists like them.',
              })}
            </span>
          </label>
          <label className="recipe-field">
            <span>{t('discover.recipes.genresLabel', { defaultValue: 'Genres' })}</span>
            <input
              type="text"
              value={form.genres}
              placeholder={t('discover.recipes.genresPlaceholder', {
                defaultValue: 'progressive metal, shoegaze',
              })}
              onChange={(e) => set('genres', e.target.value)}
            />
          </label>
          <label className="recipe-field">
            <span>{t('discover.recipes.tagsLabel', { defaultValue: 'Tags' })}</span>
            <input
              type="text"
              value={form.tags}
              placeholder={t('discover.recipes.tagsPlaceholder', {
                defaultValue: 'progressive metal',
              })}
              onChange={(e) => set('tags', e.target.value)}
            />
            <span className="recipe-hint">
              {t('discover.recipes.tagsHint', {
                defaultValue: 'Comma-separated. Only tracks tagged this way make the mix.',
              })}
            </span>
          </label>
          <label className="recipe-field">
            <span>{t('discover.recipes.excludeLabel', { defaultValue: 'Never these' })}</span>
            <input
              type="text"
              value={form.excludeTags}
              placeholder={t('discover.recipes.excludePlaceholder', {
                defaultValue: 'christmas, metalcore',
              })}
              onChange={(e) => set('excludeTags', e.target.value)}
            />
            <span className="recipe-hint">
              {t('discover.recipes.excludeHint', {
                defaultValue:
                  'Comma-separated genres the mix never has. A genre takes its sub-genres too (metal takes black metal).',
              })}
            </span>
          </label>
          <label className="recipe-check">
            <input
              type="checkbox"
              checked={form.deepCuts}
              onChange={(e) => set('deepCuts', e.target.checked)}
            />
            <span>
              {t('discover.recipes.deepCutsLabel', { defaultValue: 'Deep cuts' })}{' '}
              <span className="recipe-hint">
                {t('discover.recipes.deepCutsHint', {
                  defaultValue: 'the songs an artist isn’t known for',
                })}
              </span>
            </span>
          </label>
          <label className="recipe-field">
            <span>
              {t('discover.recipes.relatedArtistsLabel', { defaultValue: 'Related artists' })}
            </span>
            <input
              type="text"
              value={form.relatedArtists}
              placeholder={t('discover.recipes.relatedArtistsPlaceholder', {
                defaultValue: 'Soen, Karnivool',
              })}
              onChange={(e) => set('relatedArtists', e.target.value)}
            />
            <span className="recipe-hint">
              {t('discover.recipes.relatedArtistsHint', {
                defaultValue:
                  'Comma-separated names or artist IDs — an ID you have resolves to its artist.',
              })}
            </span>
          </label>
          <div className="recipe-row">
            <label className="recipe-field">
              <span>{t('discover.recipes.fromYearLabel', { defaultValue: 'From year' })}</span>
              <input
                type="number"
                inputMode="numeric"
                value={form.yearFrom}
                placeholder={t('discover.recipes.anyPlaceholder', { defaultValue: 'Any' })}
                onChange={(e) => set('yearFrom', e.target.value)}
              />
            </label>
            <label className="recipe-field">
              <span>{t('discover.recipes.toYearLabel', { defaultValue: 'To year' })}</span>
              <input
                type="number"
                inputMode="numeric"
                value={form.yearTo}
                placeholder={t('discover.recipes.anyPlaceholder', { defaultValue: 'Any' })}
                onChange={(e) => set('yearTo', e.target.value)}
              />
            </label>
          </div>
          <fieldset className="recipe-shares">
            <legend>
              {t('discover.recipes.sharesLegend', { defaultValue: "What it's made of" })}
            </legend>
            {share(
              'library',
              t('discover.recipes.shareLibrary', { defaultValue: 'Your library' }),
              t('discover.recipes.shareLibraryHint', {
                defaultValue: 'Tracks you already have.',
              }),
            )}
            {share(
              'discovery',
              t('discover.recipes.shareDiscovery', { defaultValue: 'Discovery' }),
              t('discover.recipes.shareDiscoveryHint', {
                defaultValue: 'New tracks by artists like your seeds.',
              }),
            )}
            {share(
              'trending',
              t('discover.recipes.shareTrending', { defaultValue: 'Trending' }),
              t('discover.recipes.shareTrendingHint', {
                defaultValue: 'The most popular new tracks in the mix.',
              }),
            )}
            {share(
              'newReleases',
              t('discover.recipes.shareNewReleases', { defaultValue: 'New releases' }),
              t('discover.recipes.shareNewReleasesHint', {
                defaultValue: 'Out in the last 60 days.',
              }),
            )}
            {share(
              'recent',
              t('discover.recipes.shareRecentListening', { defaultValue: 'Recent listening' }),
              t('discover.recipes.shareRecentListeningHint', {
                defaultValue: 'Artists you’ve played lately, songs you haven’t.',
              }),
            )}
            {share(
              'charts',
              t('discover.recipes.shareCharts', { defaultValue: 'Charts' }),
              t('discover.recipes.shareChartsHint', {
                defaultValue: 'Your country’s most played today.',
              }),
            )}
            <span className="recipe-hint">
              {t('discover.recipes.shareShortHint', {
                defaultValue: 'A source that comes up short hands its share to the others.',
              })}
            </span>
          </fieldset>
          <div className="recipe-row">
            <label className="recipe-field">
              <span>{t('discover.recipes.lengthLabel', { defaultValue: 'Length' })}</span>
              <input
                type="number"
                min={10}
                max={100}
                value={form.length}
                onChange={(e) => set('length', Number(e.target.value) || 10)}
              />
            </label>
            <label className="recipe-field">
              <span>{t('discover.recipes.renewsLabel', { defaultValue: 'Renews' })}</span>
              <select
                value={form.schedule}
                onChange={(e) => set('schedule', e.target.value as RecipeForm['schedule'])}
              >
                {RECIPE_SCHEDULES.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {form.schedule !== 'manual' ? (
            <div className="recipe-row">
              {form.schedule === 'weekly' ? (
                <label className="recipe-field">
                  <span>{t('discover.recipes.onLabel', { defaultValue: 'On' })}</span>
                  <select value={form.weekday} onChange={(e) => set('weekday', e.target.value)}>
                    <option value="">
                      {t('discover.recipes.weekAfterLast', {
                        defaultValue: 'A week after the last',
                      })}
                    </option>
                    {WEEKDAYS.map((d, i) => (
                      <option key={d} value={String(i)}>
                        {weekdayLabel(i)}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
              {form.schedule === 'daily' || form.weekday !== '' ? (
                <label className="recipe-field">
                  <span>{t('discover.recipes.atLabel', { defaultValue: 'At' })}</span>
                  <select value={form.hour} onChange={(e) => set('hour', e.target.value)}>
                    <option value="">
                      {form.schedule === 'daily'
                        ? t('discover.recipes.whenDayTurns', { defaultValue: 'When the day turns' })
                        : t('discover.recipes.morningOption', { defaultValue: 'Morning (06:00)' })}
                    </option>
                    {Array.from({ length: 24 }, (_, h) => (
                      <option key={h} value={String(h)}>
                        {`${String(h).padStart(2, '0')}:00`}
                      </option>
                    ))}
                  </select>
                  <span className="recipe-hint">
                    {t('discover.recipes.serverClockHint', {
                      defaultValue: 'By the server’s clock.',
                    })}
                  </span>
                </label>
              ) : null}
            </div>
          ) : null}
          {error ? (
            <p className="recipe-error" role="alert">
              {error}
            </p>
          ) : null}
        </div>
        <div className="recipe-modal-footer">
          {editing ? (
            <button
              type="button"
              className={`watch-all-btn recipe-delete${confirmDelete ? ' armed' : ''}`}
              disabled={busy}
              onClick={remove}
              onBlur={() => setConfirmDelete(false)}
            >
              {confirmDelete
                ? t('discover.recipes.deleteConfirm', { defaultValue: 'Delete this mix?' })
                : t('discover.recipes.delete', { defaultValue: 'Delete' })}
            </button>
          ) : null}
          <button type="button" className="watch-all-btn watch-all-btn-cancel" onClick={onClose}>
            {t('discover.recipes.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button
            type="button"
            className="watch-all-btn watch-all-btn-primary"
            disabled={busy}
            onClick={save}
          >
            {busy
              ? t('discover.recipes.saving', { defaultValue: 'Saving…' })
              : editing
                ? t('discover.recipes.save', { defaultValue: 'Save' })
                : t('discover.recipes.buildIt', { defaultValue: 'Build it' })}
          </button>
        </div>
      </div>
    </div>
  );
}
