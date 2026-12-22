import { useEffect, useId, useState } from 'react';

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
        if (res.success === false) throw new Error(res.error || "Couldn't save the mix.");
        const name = form.name.trim();
        if (res.mix?.building) onSaved(`Saved ${name}. It's still building`);
        else onSaved(editing ? `Updated ${name}` : `Built ${name}`);
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Couldn't save the mix."))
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
        if (res.success === false) throw new Error(res.error || "Couldn't delete the mix.");
        onSaved(`Deleted ${editing.name}`);
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Couldn't delete the mix."))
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
        aria-label={`${label} share`}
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
          <h2 id={titleId}>{editing ? 'Edit mix' : 'Build a mix'}</h2>
          <p>
            It renews on its own, one song per artist, and keeps spares for downloads that fail.
          </p>
          <button type="button" className="watch-all-close" aria-label="Close" onClick={onClose}>
            &times;
          </button>
        </div>
        <div className="recipe-modal-body">
          {starters.length ? (
            <div className="recipe-starters" role="group" aria-label="Start from">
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
            <span>Name</span>
            <input
              type="text"
              value={form.name}
              maxLength={80}
              placeholder="Late night prog"
              onChange={(e) => set('name', e.target.value)}
            />
          </label>
          <label className="recipe-field">
            <span>Seed artists</span>
            <input
              type="text"
              value={form.seeds}
              placeholder="Tool, Deftones"
              onChange={(e) => set('seeds', e.target.value)}
            />
            <span className="recipe-hint">
              Comma-separated. The mix draws on them and artists like them.
            </span>
          </label>
          <label className="recipe-field">
            <span>Genres</span>
            <input
              type="text"
              value={form.genres}
              placeholder="progressive metal, shoegaze"
              onChange={(e) => set('genres', e.target.value)}
            />
          </label>
          <label className="recipe-field">
            <span>Tags</span>
            <input
              type="text"
              value={form.tags}
              placeholder="progressive metal"
              onChange={(e) => set('tags', e.target.value)}
            />
            <span className="recipe-hint">
              Comma-separated. Only tracks tagged this way make the mix.
            </span>
          </label>
          <label className="recipe-field">
            <span>Never these</span>
            <input
              type="text"
              value={form.excludeTags}
              placeholder="christmas, metalcore"
              onChange={(e) => set('excludeTags', e.target.value)}
            />
            <span className="recipe-hint">
              Comma-separated genres the mix never has. A genre takes its sub-genres too (metal
              takes black metal).
            </span>
          </label>
          <label className="recipe-check">
            <input
              type="checkbox"
              checked={form.deepCuts}
              onChange={(e) => set('deepCuts', e.target.checked)}
            />
            <span>
              Deep cuts <span className="recipe-hint">the songs an artist isn’t known for</span>
            </span>
          </label>
          <label className="recipe-field">
            <span>Related artists</span>
            <input
              type="text"
              value={form.relatedArtists}
              placeholder="Soen, Karnivool"
              onChange={(e) => set('relatedArtists', e.target.value)}
            />
            <span className="recipe-hint">
              Comma-separated names or artist IDs — an ID you have resolves to its artist.
            </span>
          </label>
          <div className="recipe-row">
            <label className="recipe-field">
              <span>From year</span>
              <input
                type="number"
                inputMode="numeric"
                value={form.yearFrom}
                placeholder="Any"
                onChange={(e) => set('yearFrom', e.target.value)}
              />
            </label>
            <label className="recipe-field">
              <span>To year</span>
              <input
                type="number"
                inputMode="numeric"
                value={form.yearTo}
                placeholder="Any"
                onChange={(e) => set('yearTo', e.target.value)}
              />
            </label>
          </div>
          <fieldset className="recipe-shares">
            <legend>What it's made of</legend>
            {share('library', 'Your library', 'Tracks you already have.')}
            {share('discovery', 'Discovery', 'New tracks by artists like your seeds.')}
            {share('trending', 'Trending', 'The most popular new tracks in the mix.')}
            {share('newReleases', 'New releases', 'Out in the last 60 days.')}
            {share(
              'recent',
              'Recent listening',
              'Artists you’ve played lately, songs you haven’t.',
            )}
            {share('charts', 'Charts', 'Your country’s most played today.')}
            <span className="recipe-hint">
              A source that comes up short hands its share to the others.
            </span>
          </fieldset>
          <div className="recipe-row">
            <label className="recipe-field">
              <span>Length</span>
              <input
                type="number"
                min={10}
                max={100}
                value={form.length}
                onChange={(e) => set('length', Number(e.target.value) || 10)}
              />
            </label>
            <label className="recipe-field">
              <span>Renews</span>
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
                  <span>On</span>
                  <select value={form.weekday} onChange={(e) => set('weekday', e.target.value)}>
                    <option value="">A week after the last</option>
                    {WEEKDAYS.map((d, i) => (
                      <option key={d} value={String(i)}>
                        {d}
                      </option>
                    ))}
                  </select>
                </label>
              ) : null}
              {form.schedule === 'daily' || form.weekday !== '' ? (
                <label className="recipe-field">
                  <span>At</span>
                  <select value={form.hour} onChange={(e) => set('hour', e.target.value)}>
                    <option value="">
                      {form.schedule === 'daily' ? 'When the day turns' : 'Morning (06:00)'}
                    </option>
                    {Array.from({ length: 24 }, (_, h) => (
                      <option key={h} value={String(h)}>
                        {`${String(h).padStart(2, '0')}:00`}
                      </option>
                    ))}
                  </select>
                  <span className="recipe-hint">By the server’s clock.</span>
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
              {confirmDelete ? 'Delete this mix?' : 'Delete'}
            </button>
          ) : null}
          <button type="button" className="watch-all-btn watch-all-btn-cancel" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="watch-all-btn watch-all-btn-primary"
            disabled={busy}
            onClick={save}
          >
            {busy ? 'Saving…' : editing ? 'Save' : 'Build it'}
          </button>
        </div>
      </div>
    </div>
  );
}
