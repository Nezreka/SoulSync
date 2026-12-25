/**
 * make or change a smart playlist: rules on the left, the songs they find on
 * the right, changing as you go. nothing is saved until you say so.
 */

import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { useMemo, useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { playPlaylist } from '@/features/playlists/play-playlist';
import { useTranslation } from '@/i18n';

import { findArtists, findSongs, useSettled } from './finding';
import s from './smart-editor.module.css';
import {
  askable,
  changeOp,
  createSmart,
  DAY_UNITS,
  type DayUnit,
  emptySpec,
  fetchSmart,
  fetchSmartOptions,
  freshRule,
  howLong,
  isEmptySpec,
  isGroup,
  newSeed,
  opLabel,
  previewSmart,
  type RuleValue,
  type SavedSmartPlaylist,
  type SmartField,
  type SmartGroup,
  type SmartOptions,
  type SmartRule,
  type SmartSpec,
  smartUnitLabel,
  splitDays,
  STARTERS,
  suggestedName,
  updateSmart,
} from './smart-playlists';
import { SongRows } from './song-rows';
import { type Choice, TokenPicker } from './token-picker';

const PREVIEW_AFTER_MS = 300;
const KEYS = Array.from({ length: 24 }, (_, i) => `${Math.floor(i / 2) + 1}${i % 2 ? 'B' : 'A'}`);

const counted = (n?: number) => (n === undefined ? undefined : n.toLocaleString());

function NumberBox({
  label,
  value,
  onChange,
  step,
  wide,
}: {
  label: string;
  value: RuleValue;
  onChange: (n: number | '') => void;
  step?: number;
  wide?: boolean;
}) {
  return (
    <input
      type="number"
      className={wide ? `${s.number} ${s.wide}` : s.number}
      aria-label={label}
      inputMode="decimal"
      min={0}
      step={step ?? 'any'}
      value={value === null || typeof value === 'object' || typeof value === 'boolean' ? '' : value}
      onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))}
    />
  );
}

/** what a rule is held against: chips, numbers, days, a date or a yes */
function ValueBox({
  field,
  rule,
  options,
  onChange,
}: {
  field: SmartField;
  rule: SmartRule;
  options: SmartOptions;
  onChange: (value: RuleValue) => void;
}) {
  const { t } = useTranslation();
  const { value, op } = rule;
  const list = Array.isArray(value) ? value : [];
  const choices = useMemo<Choice[] | undefined>(() => {
    if (field.kind === 'genre')
      return (options.genres ?? []).map((g) => ({
        value: g.name,
        label: g.name,
        note: counted(g.songs),
      }));
    if (field.id === 'format')
      return (options.formats ?? []).map((f) => ({
        value: f.name,
        label: f.name.toUpperCase(),
        note: counted(f.songs),
      }));
    if (field.id === 'key') return KEYS.map((k) => ({ value: k, label: k }));
    if (field.kind === 'playlist')
      return options.playlists.map((p) => ({ value: p.id, label: p.name }));
    return undefined;
  }, [field, options]);

  if (op === 'never') return null;
  if (field.kind === 'flag')
    return (
      <select
        className={s.select}
        aria-label={t('sync.smart.flagAria', {
          field: field.label,
          defaultValue: '{{field}}: yes or no',
        })}
        value={value ? 'yes' : 'no'}
        onChange={(e) => onChange(e.target.value === 'yes')}
      >
        <option value="yes">{t('sync.smart.yes', { defaultValue: 'yes' })}</option>
        <option value="no">{t('sync.smart.no', { defaultValue: 'no' })}</option>
      </select>
    );
  if (op === 'after' || op === 'before')
    return (
      <input
        type="date"
        className={s.date}
        aria-label={t('sync.smart.dateAria', {
          field: field.label,
          op: opLabel(field, op),
          defaultValue: '{{field}} {{op}}',
        })}
        value={typeof value === 'string' ? value : ''}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  if (op === 'within' || op === 'not_within') return <Days value={value} onChange={onChange} />;
  if (field.kind === 'number') {
    const step = field.id === 'rating' ? 0.5 : field.id === 'length' ? undefined : 1;
    const box = (at: number) => (
      <NumberBox
        label={
          at
            ? t('sync.smart.rangeTo', { field: field.label, defaultValue: '{{field}} to' })
            : t('sync.smart.rangeFrom', { field: field.label, defaultValue: '{{field}} from' })
        }
        step={step}
        wide={field.id === 'year'}
        value={list[at] ?? ''}
        onChange={(n) => onChange(at ? [list[0] ?? '', n] : [n, list[1] ?? ''])}
      />
    );
    return (
      <>
        {op === 'between' ? (
          <>
            {box(0)}
            <span className={s.quiet}>{t('sync.smart.and', { defaultValue: 'and' })}</span>
            {box(1)}
          </>
        ) : (
          <NumberBox
            label={field.label}
            step={step}
            wide={field.id === 'year'}
            value={value}
            onChange={onChange}
          />
        )}
        {field.unit ? <span className={s.quiet}>{smartUnitLabel(field.unit)}</span> : null}
        {field.id === 'year' && op === 'between' && options.decades?.length ? (
          <div
            className={s.decades}
            role="group"
            aria-label={t('sync.smart.decades', { defaultValue: 'Decades' })}
          >
            {options.decades
              .filter((d) => d.year >= 1920)
              .map((d) => (
                <button
                  key={d.year}
                  type="button"
                  aria-pressed={list[0] === d.year && list[1] === d.year + 9}
                  title={
                    d.songs === undefined
                      ? undefined
                      : t('sync.smart.decadeSongs', {
                          count: d.songs,
                          formatted: counted(d.songs),
                          defaultValue: '{{formatted}} songs',
                        })
                  }
                  onClick={() => onChange([d.year, d.year + 9])}
                >
                  {d.year < 2000
                    ? t('sync.smart.decadeShort', {
                        decade: d.year % 100,
                        defaultValue: '{{decade}}s',
                      })
                    : t('sync.smart.decadeLong', {
                        year: d.year,
                        defaultValue: '{{year}}s',
                      })}
                </button>
              ))}
          </div>
        ) : null}
      </>
    );
  }
  const picked = list.map(
    (v) =>
      choices?.find((c) => String(c.value).toLowerCase() === String(v).toLowerCase()) ?? {
        value: v as string | number,
        label:
          field.kind === 'playlist'
            ? t('sync.smart.playlistGone', { defaultValue: 'A playlist that is gone' })
            : String(v),
      },
  );
  return (
    <TokenPicker
      label={field.label}
      placeholder={
        field.kind === 'genre'
          ? t('sync.smart.phGenres', { defaultValue: 'Rock, metal, jazz…' })
          : field.kind === 'names'
            ? t('sync.smart.phArtist', { defaultValue: 'Type an artist' })
            : field.kind === 'playlist'
              ? t('sync.smart.phPlaylists', { defaultValue: 'Pick playlists' })
              : field.kind === 'text'
                ? t('sync.smart.phWord', { defaultValue: 'Type a word, then enter' })
                : t('sync.smart.phPickOne', { defaultValue: 'Pick one or more' })
      }
      picked={picked}
      choices={choices}
      search={field.kind === 'names' ? findArtists : undefined}
      freeText={field.kind === 'text' || field.kind === 'genre' || field.kind === 'names'}
      onChange={(next) => onChange(next.map((c) => c.value))}
    />
  );
}

function Days({ value, onChange }: { value: RuleValue; onChange: (v: RuleValue) => void }) {
  const { t } = useTranslation();
  const days = typeof value === 'number' ? value : 0;
  const [unit, setUnit] = useState<DayUnit>(() => splitDays(days || 30).unit);
  const count = days ? Math.round((days / DAY_UNITS[unit]) * 10) / 10 : '';
  const unitLabels: Record<DayUnit, string> = {
    days: t('sync.smart.unitDays', { defaultValue: 'days' }),
    weeks: t('sync.smart.unitWeeks', { defaultValue: 'weeks' }),
    months: t('sync.smart.unitMonths', { defaultValue: 'months' }),
    years: t('sync.smart.unitYears', { defaultValue: 'years' }),
  };
  return (
    <>
      <NumberBox
        label={t('sync.smart.howMany', { defaultValue: 'How many' })}
        step={1}
        value={count}
        onChange={(n) => onChange(n === '' ? '' : Math.max(1, Math.round(n * DAY_UNITS[unit])))}
      />
      <select
        className={s.select}
        aria-label={t('sync.smart.dayUnitsAria', {
          defaultValue: 'Days, weeks, months or years',
        })}
        value={unit}
        onChange={(e) => {
          const next = e.target.value as DayUnit;
          onChange(Math.max(1, Math.round(Number(count) || 1)) * DAY_UNITS[next]);
          setUnit(next);
        }}
      >
        {(Object.keys(DAY_UNITS) as DayUnit[]).map((u) => (
          <option key={u} value={u}>
            {unitLabels[u]}
          </option>
        ))}
      </select>
    </>
  );
}

function RuleRow({
  rule,
  options,
  onChange,
  onRemove,
}: {
  rule: SmartRule;
  options: SmartOptions;
  onChange: (rule: SmartRule) => void;
  onRemove: () => void;
}) {
  const { t } = useTranslation();
  const field = options.fields.find((f) => f.id === rule.field);
  if (!field) return null;
  return (
    <div className={s.rule}>
      <select
        className={s.select}
        aria-label={t('sync.smart.whatToAsk', { defaultValue: 'What to ask about' })}
        value={rule.field}
        onChange={(e) => {
          const next = options.fields.find((f) => f.id === e.target.value);
          if (next) onChange(freshRule(next));
        }}
      >
        {options.fields.map((f) => (
          <option key={f.id} value={f.id}>
            {f.label}
          </option>
        ))}
      </select>
      {field.ops.length > 1 ? (
        <select
          className={s.select}
          aria-label={t('sync.smart.howToAsk', {
            field: field.label,
            defaultValue: 'How to ask about {{field}}',
          })}
          value={rule.op}
          onChange={(e) => onChange(changeOp(rule, e.target.value))}
        >
          {field.ops.map((op) => (
            <option key={op} value={op}>
              {opLabel(field, op)}
            </option>
          ))}
        </select>
      ) : null}
      <ValueBox
        // another field or another shape of answer is another box
        key={`${rule.field}:${rule.op === 'within' || rule.op === 'not_within' ? 'days' : ''}`}
        field={field}
        rule={rule}
        options={options}
        onChange={(value) => onChange({ ...rule, value })}
      />
      <button
        type="button"
        className={s.drop}
        aria-label={t('sync.smart.removeRule', {
          field: field.label,
          defaultValue: 'Remove the {{field}} rule',
        })}
        onClick={onRemove}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M7 7l10 10M17 7L7 17" />
        </svg>
      </button>
    </div>
  );
}

function MatchPick({
  match,
  onChange,
  lead,
}: {
  match: 'all' | 'any';
  onChange: (m: 'all' | 'any') => void;
  lead: string;
}) {
  const { t } = useTranslation();
  return (
    <p className={s.match}>
      {lead}{' '}
      <select
        className={s.select}
        aria-label={t('sync.smart.matchAria', { defaultValue: 'All of the rules, or any' })}
        value={match}
        onChange={(e) => onChange(e.target.value === 'any' ? 'any' : 'all')}
      >
        <option value="all">{t('sync.smart.matchAll', { defaultValue: 'all of these' })}</option>
        <option value="any">{t('sync.smart.matchAny', { defaultValue: 'any of these' })}</option>
      </select>
    </p>
  );
}

/** a list of rules, and the buttons that add to it */
function Rules({
  rules,
  options,
  onChange,
  inside = false,
}: {
  rules: (SmartRule | SmartGroup)[];
  options: SmartOptions;
  onChange: (rules: (SmartRule | SmartGroup)[]) => void;
  inside?: boolean;
}) {
  const { t } = useTranslation();
  const put = (i: number, r: SmartRule | SmartGroup) =>
    onChange(rules.map((x, n) => (n === i ? r : x)));
  const drop = (i: number) => onChange(rules.filter((_x, n) => n !== i));
  // the next field nobody asked about yet, in the order people reach for them
  const next = () => {
    const used = new Set(rules.map((r) => (isGroup(r) ? '' : r.field)));
    const order = ['genre', 'year', 'last_played', 'artist', 'plays', 'added', 'rating'];
    const id = order.find((f) => !used.has(f)) ?? 'title';
    return options.fields.find((f) => f.id === id) ?? options.fields[0];
  };
  return (
    <div className={s.rules}>
      {rules.map((r, i) =>
        isGroup(r) ? (
          // eslint-disable-next-line react/no-array-index-key -- a rule is its place in the list
          <div key={i} className={s.group}>
            <div className={s.groupHead}>
              <MatchPick
                lead={t('sync.smart.leadFits', { defaultValue: 'Fits' })}
                match={r.match}
                onChange={(match) => put(i, { ...r, match })}
              />
              <button
                type="button"
                className={s.drop}
                aria-label={t('sync.smart.removeGroup', { defaultValue: 'Remove this group' })}
                onClick={() => drop(i)}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M7 7l10 10M17 7L7 17" />
                </svg>
              </button>
            </div>
            <Rules
              inside
              rules={r.rules}
              options={options}
              onChange={(inner) => put(i, { ...r, rules: inner as SmartRule[] })}
            />
          </div>
        ) : (
          <RuleRow
            // eslint-disable-next-line react/no-array-index-key -- a rule is its place in the list
            key={i}
            rule={r}
            options={options}
            onChange={(x) => put(i, x)}
            onRemove={() => drop(i)}
          />
        ),
      )}
      <div className={s.adders}>
        <button
          type="button"
          className={s.add}
          onClick={() => onChange([...rules, freshRule(next())])}
        >
          <span aria-hidden="true">+</span>{' '}
          {t('sync.smart.addRule', { defaultValue: 'Add a rule' })}
        </button>
        {inside ? null : (
          <button
            type="button"
            className={s.add}
            title={t('sync.smart.groupHint', {
              defaultValue: 'Rules that belong together, like rock or metal',
            })}
            onClick={() =>
              onChange([...rules, { match: 'any', rules: [freshRule(next()), freshRule(next())] }])
            }
          >
            <span aria-hidden="true">+</span>{' '}
            {t('sync.smart.addGroup', { defaultValue: 'Add a group' })}
          </button>
        )}
      </div>
    </div>
  );
}

function Preview({ spec, name }: { spec: SmartSpec; name: string }) {
  const { t } = useTranslation();
  const asked = useMemo(() => JSON.stringify(askable(spec)), [spec]);
  const settled = useSettled(asked, PREVIEW_AFTER_MS);
  const empty = useMemo(() => isEmptySpec(JSON.parse(settled) as SmartSpec), [settled]);
  const { data, error, isFetching, isPlaceholderData } = useQuery({
    queryKey: ['smart-preview', settled],
    queryFn: ({ signal }) => previewSmart(JSON.parse(settled) as SmartSpec, signal),
    enabled: !empty,
    placeholderData: keepPreviousData,
    retry: false,
    staleTime: 30_000,
    refetchInterval: (q) => (q.state.data?.waiting === undefined ? false : 4000),
  });
  if (empty)
    return (
      <div className={s.nothing}>
        <strong>{t('sync.smart.emptyTitle', { defaultValue: 'Your songs show up here' })}</strong>
        <span>
          {t('sync.smart.emptyHint', {
            defaultValue: 'Add a rule, or start from one of the ideas.',
          })}
        </span>
      </div>
    );
  if (error)
    return (
      <div className={s.nothing} role="alert">
        <strong>{error.message}</strong>
      </div>
    );
  if (!data)
    return <div className={s.nothing}>{t('sync.smart.looking', { defaultValue: 'Looking…' })}</div>;
  if (data.waiting !== undefined)
    return (
      <div className={s.nothing}>
        <strong>
          {t('sync.smart.readingFirst', {
            defaultValue: 'Reading your library for the first time',
          })}
        </strong>
        <progress
          max={1}
          value={data.waiting}
          aria-label={t('sync.smart.progressAria', { defaultValue: 'How far it is' })}
        />
        <span>
          {t('sync.smart.readingFirstHint', {
            defaultValue:
              "This happens once. You can save now, and it fills itself when it's done.",
          })}
        </span>
      </div>
    );
  const kept = Math.min(spec.limit, data.total ?? spec.limit);
  return (
    <>
      <div className={s.previewHead} aria-busy={isFetching}>
        <div>
          <strong>
            {data.total === null
              ? data.tracks.length
                ? t('sync.smart.plentyFit', { defaultValue: 'Plenty of songs fit' })
                : t('sync.smart.noSongsFit', { defaultValue: 'No songs fit' })
              : t('sync.smart.songsFit', {
                  count: data.total,
                  formatted: data.total.toLocaleString(),
                  defaultValue_one: '{{formatted}} song fits',
                  defaultValue_other: '{{formatted}} songs fit',
                })}
          </strong>
          <span>
            {data.total === null || !data.total
              ? ''
              : data.total > spec.limit
                ? t('sync.smart.upToGoIn', {
                    formatted: kept.toLocaleString(),
                    defaultValue: 'up to {{formatted}} go in',
                  })
                : howLong(data.total_ms)}
          </span>
        </div>
        <button
          type="button"
          className={s.play}
          disabled={!data.tracks.length || isPlaceholderData}
          onClick={() =>
            void playPlaylist(
              data.tracks.map((track) => ({
                ...track,
                library_track_id: track.lib2_track_id,
              })),
              name || t('sync.smart.previewFallback', { defaultValue: 'the preview' }),
            )
          }
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M8 5.5v13l11-6.5z" />
          </svg>
          {t('sync.smart.playThese', { defaultValue: 'Play these' })}
        </button>
      </div>
      {data.tracks.length ? (
        <SongRows
          old={isPlaceholderData}
          songs={data.tracks.map((track) => ({
            key: track.lib2_track_id,
            title: track.track_name,
            line: `${track.artist_name}${track.album_name ? ` · ${track.album_name}` : ''}`,
            image: track.image_url,
          }))}
        />
      ) : (
        <div className={s.nothing}>
          <strong>{t('sync.smart.nothingFits', { defaultValue: 'Nothing fits yet' })}</strong>
          <span>
            {t('sync.smart.nothingFitsHint', {
              defaultValue: 'Loosen a rule, or save it: songs come in as soon as one does.',
            })}
          </span>
        </div>
      )}
      {data.tracks.length >= 60 && kept > 60 ? (
        <p className={s.quiet}>
          {t('sync.smart.firstShown', { defaultValue: 'The first 60 are shown.' })}
        </p>
      ) : null}
    </>
  );
}

export interface SmartEditorProps {
  /** the playlist being changed; a new one without it */
  editing?: number;
  onClose: () => void;
  onSaved: (message: string, playlistId: number) => void;
}

export function SmartEditor({ editing, onClose, onSaved }: SmartEditorProps) {
  const { t } = useTranslation();
  const options = useQuery({
    queryKey: ['smart-options'],
    queryFn: fetchSmartOptions,
    staleTime: 60_000,
    refetchInterval: (q) => (q.state.data && !q.state.data.ready ? 4000 : false),
  });
  const saved = useQuery({
    queryKey: ['smart-playlist', editing],
    queryFn: () => fetchSmart(editing as number),
    enabled: editing !== undefined,
    // what you're changing shouldn't change under you
    staleTime: Infinity,
    gcTime: 0,
  });
  const failed = options.error ?? saved.error;
  return (
    <DialogFrame
      open
      onOpenChange={(open) => !open && onClose()}
      aria-label={
        editing === undefined
          ? t('sync.smart.dialogNew', { defaultValue: 'New smart playlist' })
          : t('sync.smart.dialogEdit', { defaultValue: 'Change a smart playlist' })
      }
      id="mix-editor"
      viewportClassName={s.back}
      className={s.dialog}
    >
      {options.data && (editing === undefined || saved.data) ? (
        <Form options={options.data} saved={saved.data} onClose={onClose} onSaved={onSaved} />
      ) : (
        <div className={s.nothing} role={failed ? 'alert' : undefined}>
          {failed ? (
            <strong>{failed.message}</strong>
          ) : (
            t('sync.smart.opening', { defaultValue: 'Opening…' })
          )}
        </div>
      )}
    </DialogFrame>
  );
}

function Form({
  options,
  saved,
  onClose,
  onSaved,
}: {
  options: SmartOptions;
  saved?: SavedSmartPlaylist;
  onClose: () => void;
  onSaved: SmartEditorProps['onSaved'];
}) {
  const { t } = useTranslation();
  const [name, setName] = useState(saved?.name ?? '');
  const [spec, setSpec] = useState<SmartSpec>(() =>
    // only the songs it can show: one that left the library shouldn't stay in unseen
    saved
      ? { ...saved.rules, sounds_like: saved.sounds_like.map((x) => x.id) }
      : emptySpec(options.limits.default),
  );
  const [live, setLive] = useState(saved?.live ?? true);
  const [seeds, setSeeds] = useState<Choice[]>(
    () => saved?.sounds_like.map((x) => ({ value: x.id, label: x.title, note: x.artist })) ?? [],
  );
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(saved?.problem ?? '');
  const queryClient = useQueryClient();
  const set = (change: Partial<SmartSpec>) => setSpec((was) => ({ ...was, ...change }));
  const asking = askable(spec);
  const suggested = isEmptySpec(asking) ? '' : suggestedName(asking, options);

  const save = async () => {
    setBusy(true);
    setProblem('');
    try {
      const called = name.trim() || suggested;
      const answer = saved
        ? await updateSmart(saved.id, { name: called, rules: asking, live })
        : await createSmart(called, asking, live);
      if (answer.problem) {
        setProblem(answer.problem);
        return;
      }
      // the rules under its title are the old ones until they're asked for again
      void queryClient.invalidateQueries({ queryKey: ['smart-playlist', answer.playlist_id] });
      onSaved(
        answer.waiting === undefined
          ? t('sync.smart.savedToast', {
              count: answer.count,
              formatted: answer.count.toLocaleString(),
              name: called,
              defaultValue_one: '{{name}}: {{formatted}} song',
              defaultValue_other: '{{name}}: {{formatted}} songs',
            })
          : t('sync.smart.savedWaiting', {
              name: called,
              defaultValue: '{{name}} fills itself when your library has been read',
            }),
        answer.playlist_id,
      );
    } catch (e) {
      setProblem(
        e instanceof Error
          ? e.message
          : t('sync.smart.tryAgainError', { defaultValue: "That didn't work. Try again" }),
      );
    } finally {
      setBusy(false);
    }
  };

  const small = (
    key: 'per_artist' | 'per_album' | 'limit',
    label: string,
    choices: (number | null)[],
    none = '',
  ) => (
    <label className={s.pick}>
      <span>{label}</span>
      <select
        className={s.select}
        value={spec[key] ?? ''}
        onChange={(e) => set({ [key]: e.target.value === '' ? null : Number(e.target.value) })}
      >
        {[...new Set([...choices, spec[key]])]
          .sort((a, b) => (a ?? 0) - (b ?? 0))
          .map((n) => (
            <option key={n ?? 'none'} value={n ?? ''}>
              {n ?? none}
            </option>
          ))}
      </select>
    </label>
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
          aria-label={t('sync.smart.nameAria', { defaultValue: 'Name' })}
          maxLength={200}
          placeholder={
            suggested ||
            t('sync.smart.namePlaceholder', { defaultValue: 'Name your smart playlist' })
          }
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <button
          type="button"
          className={s.close}
          aria-label={t('sync.smart.close', { defaultValue: 'Close' })}
          onClick={onClose}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </header>
      <div className={s.sides}>
        <div className={s.left}>
          {saved ? null : (
            <div
              className={s.starters}
              role="group"
              aria-label={t('sync.smart.startersAria', { defaultValue: 'Start from an idea' })}
            >
              {STARTERS.map((st) => (
                <button
                  key={st.name}
                  type="button"
                  onClick={() => {
                    setSpec({ ...emptySpec(options.limits.default), ...st.spec });
                    setSeeds([]);
                    setName(st.name);
                  }}
                >
                  <b>{st.name}</b>
                  <span>{st.line}</span>
                </button>
              ))}
            </div>
          )}
          <section>
            <MatchPick
              lead={t('sync.smart.leadSongsFit', { defaultValue: 'Songs that fit' })}
              match={spec.match}
              onChange={(match) => set({ match })}
            />
            <Rules rules={spec.rules} options={options} onChange={(rules) => set({ rules })} />
            {options.with_bpm !== undefined &&
            options.with_bpm !== null &&
            options.songs &&
            options.with_bpm < options.songs * 0.9 &&
            JSON.stringify(spec.rules).match(/"field":"(bpm|key)"/) ? (
              <p className={s.quiet}>
                {t('sync.smart.bpmProgress', {
                  heard: options.with_bpm.toLocaleString(),
                  total: options.songs.toLocaleString(),
                  defaultValue:
                    'SoulSync has listened to {{heard}} of your {{total}} songs so far. The rest join in as it gets to them.',
                })}
              </p>
            ) : null}
          </section>
          <section>
            <h3>{t('sync.smart.soundsLikeHeading', { defaultValue: 'Sounds like' })}</h3>
            <TokenPicker
              label={t('sync.smart.soundsLikeLabel', {
                defaultValue: 'Songs it should sound like',
              })}
              placeholder={t('sync.smart.soundsLikePlaceholder', {
                defaultValue: 'Pick up to five songs (optional)',
              })}
              max={options.limits.seeds}
              picked={seeds}
              search={findSongs}
              onChange={(next) => {
                setSeeds(next);
                set({ sounds_like: next.map((c) => Number(c.value)) });
              }}
            />
          </section>
          <section className={s.shape}>
            {small('limit', t('sync.smart.limitLabel', { defaultValue: 'Songs' }), [
              25,
              50,
              100,
              200,
              500,
              options.limits.songs,
            ])}
            <label className={s.pick}>
              <span>
                {seeds.length
                  ? t('sync.smart.order', { defaultValue: 'Order' })
                  : t('sync.smart.pickedBy', { defaultValue: 'Picked by' })}
              </span>
              <select
                className={s.select}
                value={spec.sort}
                disabled={seeds.length > 0}
                onChange={(e) => set({ sort: e.target.value, reverse: false })}
              >
                {seeds.length ? (
                  <option value={spec.sort}>
                    {t('sync.smart.closestFirst', { defaultValue: 'Closest first' })}
                  </option>
                ) : (
                  options.sorts.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.label}
                    </option>
                  ))
                )}
              </select>
            </label>
            {small(
              'per_artist',
              t('sync.smart.perArtist', { defaultValue: 'Per artist' }),
              [null, 1, 2, 3, 5, 10],
              t('sync.smart.noLimit', { defaultValue: 'No limit' }),
            )}
            {small(
              'per_album',
              t('sync.smart.perAlbum', { defaultValue: 'Per album' }),
              [null, 1, 2, 3, 5],
              t('sync.smart.noLimit', { defaultValue: 'No limit' }),
            )}
            {seeds.length ? null : spec.sort === 'random' ? (
              <button type="button" className={s.add} onClick={() => set({ seed: newSeed() })}>
                {t('sync.smart.shuffleAgain', { defaultValue: 'Shuffle again' })}
              </button>
            ) : (
              <button
                type="button"
                className={s.add}
                aria-pressed={spec.reverse}
                onClick={() => set({ reverse: !spec.reverse })}
              >
                {spec.reverse
                  ? t('sync.smart.turnedAround', { defaultValue: 'Turned around' })
                  : t('sync.smart.turnAround', { defaultValue: 'Turn around' })}
              </button>
            )}
          </section>
          <label className={s.toggle}>
            <input
              type="checkbox"
              checked={spec.flow}
              onChange={(e) => set({ flow: e.target.checked })}
            />
            <span>
              <b>
                {t('sync.smart.flowTitle', { defaultValue: 'Put them in an order that flows' })}
              </b>
              <i>
                {t('sync.smart.flowHint', {
                  defaultValue: "By sound, key and tempo, once they're picked",
                })}
              </i>
            </span>
          </label>
          <label className={s.toggle}>
            <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} />
            <span>
              <b>{t('sync.smart.liveTitle', { defaultValue: 'Keep it up to date' })}</b>
              <i>
                {t('sync.smart.liveHint', {
                  defaultValue:
                    'Songs that stop fitting leave, new ones come in. Off, it stays as it is',
                })}
              </i>
            </span>
          </label>
        </div>
        <div className={s.right}>
          <Preview spec={spec} name={name.trim() || suggested} />
        </div>
      </div>
      <footer className={s.foot}>
        <span className={s.problem} role="alert">
          {problem}
        </span>
        <button type="button" className={s.cancel} onClick={onClose}>
          {t('sync.smart.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button type="submit" className={s.save} disabled={busy || isEmptySpec(asking)}>
          {busy
            ? t('sync.smart.saving', { defaultValue: 'Saving…' })
            : saved
              ? t('sync.smart.save', { defaultValue: 'Save' })
              : t('sync.smart.makeIt', { defaultValue: 'Make it' })}
        </button>
      </footer>
    </form>
  );
}
