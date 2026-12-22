/**
 * make a channel (or change one). pick exactly what goes on it (shows, only
 * some seasons if you like; films; YouTube channels) and how often each airs,
 * or let rules add everything that matches, with what to keep off. say how
 * it airs: everything taking turns, shuffled or in order, a show's episodes
 * back to back, films only in the evening. the preview is the server's own
 * schedule for it, so what you see is what the guide will air. or one show,
 * start to finish. an admin can make it for everyone; anyone can make their own.
 */

import { useQueries, useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

import type { VideoCatalog } from '../-player.types';

import {
  EMPTY_SPEC,
  specPool,
  type ChannelAir,
  type ChannelPick,
  type ChannelSpec,
  type PeopleTitles,
  type SavedChannel,
} from '../-lib/channels';
import { youtubeThumb } from '../-lib/images';
import { posterUrl } from '../-lib/rails';
import {
  findPeople,
  guideEdits,
  personTitlesQuery,
  showDetailQuery,
  type ChannelPreview,
  type GuidePerson,
} from '../-player.api';
import f from './guide-form.module.css';
import { Sheet } from './sheet';
import sh from './sheet.module.css';

const DECADES = [1950, 1960, 1970, 1980, 1990, 2000, 2010, 2020];
const NEW_DAYS: [number | null, string][] = [
  [null, 'Anytime'],
  [7, 'This week'],
  [30, 'This month'],
  [90, 'Last 3 months'],
  [365, 'This year'],
];
const SCORES: [number | null, string][] = [
  [null, 'Any'],
  [6, '6+'],
  [7, '7+'],
  [8, '8+'],
];
const OFTEN: { value: 1 | 2 | 3; label: string }[] = [
  { value: 1, label: 'Less' },
  { value: 2, label: 'Normal' },
  { value: 3, label: 'More' },
];
const TYPE_LABEL: Record<ChannelPick['type'], string> = {
  show: 'Show',
  movie: 'Film',
  youtube: 'YouTube',
};

/** a fresh channel of picks: everything takes turns, films any time */
const PICKS_AIR: ChannelAir = { rotate: true, blocks: 1, daypart: false };
/** how a channel made before picks aired: the guide's shared options */
const OLD_AIR: ChannelAir = { rotate: true, blocks: 1, daypart: true };

interface Starter {
  id: string;
  label: string;
  hint: string;
  make: (genres: readonly string[]) => Partial<ChannelSpec> | 'show';
}

const has = (genres: readonly string[], name: string) =>
  genres.find((g) => g.toLowerCase() === name.toLowerCase());

export const STARTERS: Starter[] = [
  {
    id: 'picks',
    label: 'Pick my own',
    hint: 'shows, films and YouTube, any mix',
    make: () => ({ kinds: [], air: PICKS_AIR }),
  },
  {
    id: 'cartoons',
    label: 'Saturday morning cartoons',
    hint: 'animated shows fine for kids, two at a time',
    make: (g) => ({
      name: 'Saturday morning',
      kinds: ['tv'],
      genres: [has(g, 'Animation') ?? 'Animation'],
      kids: true,
      air: { rotate: true, blocks: 2, daypart: false },
    }),
  },
  {
    id: 'movies',
    label: 'Movie night',
    hint: 'well-rated films around the clock',
    make: () => ({
      name: 'Movie night',
      kinds: ['movies'],
      min_score: 7,
      air: { rotate: true, blocks: 1, daypart: false },
    }),
  },
  {
    id: 'comfort',
    label: 'Comfort TV',
    hint: 'comedies, two episodes at a time',
    make: (g) => ({
      name: 'Comfort TV',
      kinds: ['tv'],
      genres: [has(g, 'Comedy') ?? 'Comedy'],
      air: { rotate: true, blocks: 2, daypart: false },
    }),
  },
  {
    id: 'new',
    label: 'Just added',
    hint: 'whatever came in this month',
    make: () => ({
      name: 'Just added',
      kinds: ['movies', 'tv'],
      added_days: 30,
      air: { rotate: true, blocks: 1, daypart: true },
    }),
  },
  {
    id: 'show',
    label: 'One show, start to finish',
    hint: 'every episode, in order',
    make: () => 'show',
  },
];

function Chips<T extends string | number>({
  options,
  picked,
  onToggle,
  label,
}: {
  options: readonly { value: T; label: string }[];
  picked: readonly T[];
  onToggle: (value: T) => void;
  label: string;
}) {
  return (
    <div className={f.chips} role="group" aria-label={label}>
      {options.map((o) => (
        <button
          key={String(o.value)}
          type="button"
          className={f.chip}
          aria-pressed={picked.includes(o.value)}
          onClick={() => onToggle(o.value)}
          data-nav
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className={f.field}>
      <div className={f.fieldHead}>
        <span className={f.fieldLabel}>{label}</span>
        {hint ? <span className={f.fieldHint}>{hint}</span> : null}
      </div>
      {children}
    </div>
  );
}

function toggle<T>(list: readonly T[], v: T): T[] {
  return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
}

/** lower case, accents off: what a search compares */
function fold(text: string): string {
  return text
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase();
}

/** something in the library a channel can pick */
export interface Pickable {
  type: ChannelPick['type'];
  id: number | string;
  title: string;
  /** a year, a network, a video count */
  detail: string;
  art: string | null;
}

export function pickables(catalog: VideoCatalog): Pickable[] {
  const out: Pickable[] = [];
  for (const s of catalog.shows)
    out.push({
      type: 'show',
      id: s.id,
      title: s.title,
      detail: [s.year, s.network, `${s.episode_count} episodes`].filter(Boolean).join(' · '),
      art: s.has_poster ? posterUrl('show', s.id) : null,
    });
  for (const m of catalog.movies)
    out.push({
      type: 'movie',
      id: m.id,
      title: m.title,
      detail: [m.year, m.studio].filter(Boolean).join(' · '),
      art: m.has_poster ? posterUrl('movie', m.id) : null,
    });
  const channels = new Map<string, Pickable & { n: number }>();
  for (const y of catalog.youtube) {
    if (!y.channel_id) continue;
    const hit = channels.get(y.channel_id);
    if (hit) hit.n += 1;
    else
      channels.set(y.channel_id, {
        type: 'youtube',
        id: y.channel_id,
        title: y.channel_title || 'YouTube channel',
        detail: '',
        art: youtubeThumb(y.thumbnail_url, 'card', y.id),
        n: 1,
      });
  }
  for (const { n, ...c } of channels.values())
    out.push({ ...c, detail: `${n} video${n === 1 ? '' : 's'}` });
  return out;
}

const sameThing = (
  a: { type: string; id: number | string },
  b: { type: string; id: number | string },
) => a.type === b.type && String(a.id) === String(b.id);

/** what a search finds: titles starting with it first, then containing it */
export function searchPickables(
  all: readonly Pickable[],
  query: string,
  taken: readonly { type: string; id: number | string }[],
  limit = 12,
): Pickable[] {
  const needle = fold(query.trim());
  if (!needle) return [];
  const starts: Pickable[] = [];
  const inside: Pickable[] = [];
  for (const p of all) {
    if (taken.some((t) => sameThing(t, p))) continue;
    const hay = fold(p.title);
    if (hay.startsWith(needle)) starts.push(p);
    else if (hay.includes(needle)) inside.push(p);
    if (starts.length >= limit) break;
  }
  return [...starts, ...inside].slice(0, limit);
}

/** find a show, film or YouTube channel; enter adds the first */
function LibrarySearch({
  all,
  taken,
  placeholder,
  onPick,
}: {
  all: readonly Pickable[];
  taken: readonly { type: string; id: number | string }[];
  placeholder: string;
  onPick: (p: Pickable) => void;
}) {
  const [q, setQ] = useState('');
  const hits = useMemo(() => searchPickables(all, q, taken), [q, all, taken]);
  const pick = (p: Pickable) => {
    onPick(p);
    setQ('');
  };
  return (
    <div className={f.people}>
      <input
        className={sh.input}
        value={q}
        placeholder={placeholder}
        aria-label={placeholder}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && hits[0]) {
            e.preventDefault();
            pick(hits[0]);
          }
        }}
        data-nav
      />
      {hits.length ? (
        <div className={f.found} role="listbox" aria-label="In your library">
          {hits.map((p) => (
            <button
              key={`${p.type}:${p.id}`}
              type="button"
              role="option"
              aria-selected={false}
              className={f.hit}
              onClick={() => pick(p)}
              data-nav
            >
              <span className={f.hitArt} data-type={p.type}>
                {p.art ? <img src={p.art} alt="" loading="lazy" /> : null}
              </span>
              <span className={f.hitText}>
                <span className={f.hitTitle}>{p.title}</span>
                <span className={f.fieldHint}>
                  {TYPE_LABEL[p.type]}
                  {p.detail ? ` · ${p.detail}` : ''}
                </span>
              </span>
              <span className={f.hitAdd} aria-hidden="true">
                Add
              </span>
            </button>
          ))}
        </div>
      ) : q.trim() ? (
        <p className={f.fieldHint}>Nothing in your library called that.</p>
      ) : null}
    </div>
  );
}

/** a show's seasons, from its detail (the catalog only samples episodes) */
function SeasonChips({
  showId,
  picked,
  onChange,
}: {
  showId: number;
  picked: readonly number[];
  onChange: (seasons: number[]) => void;
}) {
  const detail = useQuery(showDetailQuery(showId));
  const seasons = (detail.data?.seasons ?? [])
    .filter((s) => s.episodes.some((e) => e.owned !== false))
    .map((s) => s.season_number)
    .sort((a, b) => (a || 999) - (b || 999));
  if (detail.isLoading) return <span className={f.fieldHint}>Reading its seasons…</span>;
  if (seasons.length < 2) return <span className={f.fieldHint}>It has one season.</span>;
  return (
    <div className={f.chips} role="group" aria-label="Seasons">
      <button
        type="button"
        className={f.chip}
        aria-pressed={!picked.length}
        onClick={() => onChange([])}
        data-nav
      >
        All seasons
      </button>
      {seasons.map((n) => (
        <button
          key={n}
          type="button"
          className={f.chip}
          aria-pressed={picked.includes(n)}
          onClick={() => {
            const next = toggle(picked, n);
            onChange(next.length === seasons.length ? [] : next);
          }}
          data-nav
        >
          {n === 0 ? 'Specials' : `S${n}`}
        </button>
      ))}
    </div>
  );
}

function PickRow({
  pick,
  about,
  index,
  count,
  inOrder,
  onChange,
  onRemove,
  onMove,
}: {
  pick: ChannelPick;
  about: Pickable | undefined;
  index: number;
  count: number;
  inOrder: boolean;
  onChange: (next: ChannelPick) => void;
  onRemove: () => void;
  onMove: (by: -1 | 1) => void;
}) {
  const [seasonsOpen, setSeasonsOpen] = useState(false);
  const title =
    about?.title ?? (pick.type === 'youtube' ? 'A YouTube channel' : 'Gone from the library');
  const seasons = pick.seasons ?? [];
  return (
    <li className={f.pick}>
      <span className={f.hitArt} data-type={pick.type}>
        {about?.art ? <img src={about.art} alt="" loading="lazy" /> : null}
      </span>
      <div className={f.pickMain}>
        <div className={f.hitTitle}>{title}</div>
        <div className={f.fieldHint}>
          {TYPE_LABEL[pick.type]}
          {pick.type === 'show'
            ? seasons.length
              ? ` · ${seasons.map((n) => (n === 0 ? 'specials' : `season ${n}`)).join(', ')}`
              : ' · every season'
            : about?.detail
              ? ` · ${about.detail}`
              : ''}
        </div>
        {pick.type === 'show' ? (
          seasonsOpen ? (
            <SeasonChips
              showId={Number(pick.id)}
              picked={seasons}
              onChange={(next) => onChange({ ...pick, seasons: next.length ? next : undefined })}
            />
          ) : (
            <button type="button" className={f.link} onClick={() => setSeasonsOpen(true)} data-nav>
              Choose seasons
            </button>
          )
        ) : null}
      </div>
      <div className={f.pickTools}>
        <div className={f.segment} role="group" aria-label={`How often ${title} airs`}>
          {OFTEN.map((o) => (
            <button
              key={o.value}
              type="button"
              aria-pressed={(pick.weight ?? 2) === o.value}
              onClick={() => onChange({ ...pick, weight: o.value })}
              data-nav
            >
              {o.label}
            </button>
          ))}
        </div>
        {inOrder ? (
          <>
            <button
              type="button"
              className={f.tool}
              disabled={index === 0}
              onClick={() => onMove(-1)}
              aria-label={`Move ${title} up`}
              data-nav
            >
              ↑
            </button>
            <button
              type="button"
              className={f.tool}
              disabled={index === count - 1}
              onClick={() => onMove(1)}
              aria-label={`Move ${title} down`}
              data-nav
            >
              ↓
            </button>
          </>
        ) : null}
        <button
          type="button"
          className={f.tool}
          onClick={onRemove}
          aria-label={`Take ${title} off`}
          data-nav
        >
          ×
        </button>
      </div>
    </li>
  );
}

interface PreviewState {
  data: ChannelPreview | null;
  loading: boolean;
  failed: boolean;
}

/** the server's schedule for the channel as it stands, asked for as you go */
function usePreview(spec: ChannelSpec, ready: boolean, channelId?: string | null): PreviewState {
  const [state, setState] = useState<PreviewState>({ data: null, loading: false, failed: false });
  const key = JSON.stringify(spec);
  const aborter = useRef<AbortController | null>(null);
  useEffect(() => {
    if (!ready) {
      setState({ data: null, loading: false, failed: false });
      return;
    }
    setState((s) => ({ ...s, loading: true }));
    const t = window.setTimeout(() => {
      aborter.current?.abort();
      const ac = new AbortController();
      aborter.current = ac;
      guideEdits
        .preview(JSON.parse(key) as ChannelSpec, channelId, ac.signal)
        .then((data) => {
          if (!ac.signal.aborted) setState({ data, loading: false, failed: false });
        })
        .catch(() => {
          if (!ac.signal.aborted) setState((s) => ({ ...s, loading: false, failed: true }));
        });
    }, 450);
    return () => window.clearTimeout(t);
  }, [key, ready, channelId]);
  useEffect(() => () => aborter.current?.abort(), []);
  return state;
}

function clock(ms: number): string {
  return new Date(ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

function PreviewPanel({ state, ready }: { state: PreviewState; ready: boolean }) {
  const data = state.data;
  const base = data ? Number(data.base_s) : 0;
  const rows = (data?.programs ?? []).filter((r) => r[2] !== 'commercial').slice(0, 9);
  return (
    <aside className={f.preview} aria-label="What it would air" aria-busy={state.loading}>
      <div className={f.groupLabel}>Coming up</div>
      {!ready ? (
        <p className={f.fieldHint}>Add something and the next few hours show here.</p>
      ) : state.failed && !data ? (
        <p className={f.fieldHint}>Couldn’t work out the schedule just now.</p>
      ) : !data ? (
        <p className={f.fieldHint}>Working it out…</p>
      ) : !data.count ? (
        <p className={f.fieldHint}>Nothing would air yet: add something, or loosen the rules.</p>
      ) : (
        <>
          <p className={f.previewStats}>
            {data.count.toLocaleString()} to air · {data.hours.toLocaleString()} hours before it
            repeats
          </p>
          <ol className={f.previewList} data-stale={state.loading ? 'true' : undefined}>
            {rows.map((r) => (
              <li key={`${r[0]}-${r[3]}`} className={f.previewRow}>
                <span className={f.previewTime}>{clock((base + r[0]) * 1000)}</span>
                <span className={f.previewArt} data-type={r[2] === 'episode' ? 'show' : r[2]}>
                  {r[7] ? <img src={r[7]} alt="" loading="lazy" /> : null}
                </span>
                <span className={f.hitText}>
                  <span className={f.hitTitle}>{r[5]}</span>
                  {r[6] ? <span className={f.fieldHint}>{r[6]}</span> : null}
                </span>
              </li>
            ))}
          </ol>
        </>
      )}
    </aside>
  );
}

export function ChannelForm({
  catalog,
  editing,
  canServer,
  onSaved,
  onCancel,
}: {
  catalog: VideoCatalog;
  /** a channel being changed; absent: a new one */
  editing?: SavedChannel | null;
  /** an admin: may make it for everyone */
  canServer: boolean;
  onSaved: () => void;
  onCancel: () => void;
}) {
  const [spec, setSpec] = useState<ChannelSpec>(() => {
    const base = { ...EMPTY_SPEC, ...editing?.spec };
    if (!editing) return { ...base, kinds: [], air: PICKS_AIR };
    const old = !editing.spec.picks?.length && !editing.spec.air;
    return { ...base, air: editing.spec.air ?? (old ? OLD_AIR : PICKS_AIR) };
  });
  const [scope, setScope] = useState<'mine' | 'server'>(editing?.scope ?? 'mine');
  const [mode, setMode] = useState<'library' | 'show'>(editing?.spec.show ? 'show' : 'library');
  const [started, setStarted] = useState(!!editing);
  const [rulesOpen, setRulesOpen] = useState(!!editing?.spec.kinds.length);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (next: Partial<ChannelSpec>) => setSpec((s) => ({ ...s, ...next }));
  const setAir = (next: Partial<ChannelAir>) =>
    setSpec((s) => ({ ...s, air: { ...(s.air ?? PICKS_AIR), ...next } }));
  const picks = spec.picks ?? [];
  const exclude = spec.exclude ?? [];
  const air = spec.air ?? PICKS_AIR;
  const rulesOn = spec.kinds.length > 0;

  const options = useMemo(() => {
    const count = (xs: (string | null | undefined)[]) => {
      const m = new Map<string, number>();
      for (const x of xs) if (x) m.set(x, (m.get(x) ?? 0) + 1);
      return [...m.entries()].sort((a, b) => b[1] - a[1]).map(([k]) => k);
    };
    return {
      genres: count([...catalog.movies, ...catalog.shows].flatMap((t) => t.genres)).slice(0, 24),
      studios: count(catalog.movies.map((m) => m.studio)).slice(0, 18),
      networks: count(catalog.shows.map((x) => x.network)).slice(0, 18),
      youtubeChannels: count(catalog.youtube.map((y) => y.channel_title)).slice(0, 24),
      collections: count(catalog.movies.map((m) => m.collection ?? null)).filter(Boolean),
      shows: [...catalog.shows].sort((a, b) => a.title.localeCompare(b.title)),
    };
  }, [catalog]);
  const all = useMemo(() => pickables(catalog), [catalog]);
  const aboutOf = (p: { type: string; id: number | string }) => all.find((x) => sameThing(x, p));

  // someone's work: their films and shows, fetched as they're picked
  const titles = useQueries({ queries: spec.people.map((p) => personTitlesQuery(p.id)) });
  const titlesKey = titles.map((q) => q.dataUpdatedAt).join(',');
  const people = useMemo<PeopleTitles | null>(() => {
    if (!spec.people.length) return null;
    if (titles.some((q) => !q.data)) return null;
    return {
      movies: new Set(titles.flatMap((q) => q.data!.movies)),
      shows: new Set(titles.flatMap((q) => q.data!.shows)),
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [titlesKey, spec.people.length]);
  const [who, setWho] = useState('');
  const [found, setFound] = useState<GuidePerson[]>([]);
  useEffect(() => {
    const q = who.trim();
    if (q.length < 2) {
      setFound([]);
      return;
    }
    const t = window.setTimeout(() => {
      findPeople(q)
        .then(setFound)
        .catch(() => setFound([]));
    }, 250);
    return () => window.clearTimeout(t);
  }, [who]);

  // what the rules alone match, counted as you choose (episodes: the catalog's sample)
  const now = useMemo(() => Date.now(), []);
  const ruleCount = useMemo(() => {
    if (mode === 'show' || !rulesOn) return null;
    const pool = specPool({ ...spec, show: null, picks: [] }, catalog, now, people);
    const shows = new Set(pool.filter((p) => p.kind === 'episode').map((p) => p.href)).size;
    return {
      movies: pool.filter((p) => p.kind === 'movie').length,
      shows,
      youtube: pool.filter((p) => p.kind === 'youtube').length,
    };
  }, [spec, catalog, mode, now, people, rulesOn]);

  const cleanSpec = (): ChannelSpec =>
    mode === 'show'
      ? { ...EMPTY_SPEC, name: spec.name, show: spec.show, kinds: [], order: spec.order }
      : {
          ...spec,
          show: null,
          picks: picks.length ? picks : undefined,
          exclude: rulesOn && exclude.length ? exclude : undefined,
          air,
        };
  const ready = mode === 'show' ? !!spec.show : picks.length > 0 || rulesOn;
  const preview = usePreview(
    { ...cleanSpec(), name: spec.name.trim() || 'Preview' },
    started && ready,
    editing?.id,
  );

  const save = async (asCopy = false) => {
    const clean = cleanSpec();
    if (!clean.name.trim()) return setError('Give it a name.');
    if (mode === 'show' && !clean.show) return setError('Pick a show.');
    if (mode === 'library' && !ready)
      return setError('Add a show, film or YouTube channel, or turn on a rule.');
    setBusy(true);
    setError(null);
    try {
      if (editing && !asCopy) await guideEdits.edit(editing.id, clean);
      else
        await guideEdits.add(
          editing ? editing.scope : scope,
          asCopy ? { ...clean, name: `${clean.name} (copy)`.slice(0, 40) } : clean,
        );
      onSaved();
    } catch {
      setError("Couldn't save that channel. Try again.");
      setBusy(false);
    }
  };

  const startWith = (s: Starter) => {
    const made = s.make(options.genres);
    if (made === 'show') {
      setMode('show');
      set({ order: 'in_order' });
    } else {
      setMode('library');
      setSpec((cur) => ({ ...cur, ...made, name: cur.name || made.name || '' }));
      setRulesOpen(!!made.kinds?.length);
    }
    setStarted(true);
  };

  const addPick = (p: Pickable) =>
    set({
      picks: [...picks, { type: p.type, id: p.id, weight: 2 }],
      name: spec.name || p.title,
    });
  const updatePick = (i: number, next: ChannelPick) =>
    set({ picks: picks.map((p, k) => (k === i ? next : p)) });
  const movePick = (i: number, by: -1 | 1) => {
    const next = [...picks];
    const [p] = next.splice(i, 1);
    next.splice(i + by, 0, p);
    set({ picks: next });
  };

  const nothing = started && mode === 'library' && !ready;
  const emptyPreview = !!preview.data && preview.data.count === 0;
  const order = spec.order === 'in_order' ? 'in_order' : air.rotate === false ? 'shuffle' : 'turns';
  return (
    <Sheet
      large
      title={editing ? `Change ${editing.spec.name}` : 'Make a channel'}
      subtitle="It airs around the clock in the guide, made from your library."
      onClose={onCancel}
      footer={
        <>
          <span className={f.count} role="status">
            {!started
              ? 'Pick a starting point'
              : mode === 'show'
                ? spec.show
                  ? 'Every episode, in order, around the clock'
                  : 'Pick a show'
                : nothing
                  ? 'Add something to put on it'
                  : preview.data
                    ? preview.data.blurb || `${preview.data.count} to air`
                    : ''}
          </span>
          <button type="button" className={sh.btn} onClick={onCancel} data-nav>
            Cancel
          </button>
          {editing ? (
            <button
              type="button"
              className={sh.btn}
              disabled={busy || !ready}
              onClick={() => void save(true)}
              data-nav
            >
              Save a copy
            </button>
          ) : null}
          <button
            type="button"
            className={sh.btnPrimary}
            disabled={busy || !started || !ready || emptyPreview}
            onClick={() => void save()}
            data-nav
          >
            {busy ? 'Saving…' : editing ? 'Save' : 'Make it'}
          </button>
        </>
      }
    >
      {!started ? (
        <div className={f.starters} role="group" aria-label="Start with">
          {STARTERS.map((s) => (
            <button
              key={s.id}
              type="button"
              className={f.starter}
              onClick={() => startWith(s)}
              data-nav
            >
              <span className={f.starterLabel}>{s.label}</span>
              <span className={f.fieldHint}>{s.hint}</span>
            </button>
          ))}
        </div>
      ) : (
        <div className={f.editor}>
          <div className={f.form}>
            <label className={sh.field}>
              Name
              <input
                className={sh.input}
                value={spec.name}
                maxLength={40}
                placeholder="Saturday matinee"
                onChange={(e) => set({ name: e.target.value })}
                data-nav
              />
            </label>

            {mode === 'show' ? (
              <>
                <Field label="The show">
                  <select
                    className={sh.input}
                    value={spec.show ?? ''}
                    onChange={(e) => {
                      const id = Number(e.target.value) || null;
                      const title = options.shows.find((x) => x.id === id)?.title;
                      set({ show: id, name: spec.name || (title ? `${title} marathon` : '') });
                    }}
                    aria-label="The show"
                    data-nav
                  >
                    <option value="">Pick a show…</option>
                    {options.shows.map((x) => (
                      <option key={x.id} value={x.id}>
                        {x.title}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Order">
                  <Chips
                    label="Order"
                    options={[
                      { value: 'in_order', label: 'In order' },
                      { value: 'shuffle', label: 'Shuffled' },
                    ]}
                    picked={[spec.order]}
                    onToggle={(v) => set({ order: v as ChannelSpec['order'] })}
                  />
                </Field>
                <button
                  type="button"
                  className={f.link}
                  onClick={() => setMode('library')}
                  data-nav
                >
                  Make a mixed channel instead
                </button>
              </>
            ) : (
              <>
                <Field label="What’s on it" hint="shows, films and YouTube channels, any mix">
                  <LibrarySearch
                    all={all}
                    taken={picks}
                    placeholder="Add a show, film or YouTube channel"
                    onPick={addPick}
                  />
                  {picks.length ? (
                    <ul className={f.picks}>
                      {picks.map((p, i) => (
                        <PickRow
                          key={`${p.type}:${p.id}`}
                          pick={p}
                          about={aboutOf(p)}
                          index={i}
                          count={picks.length}
                          inOrder={spec.order === 'in_order'}
                          onChange={(next) => updatePick(i, next)}
                          onRemove={() => set({ picks: picks.filter((_, k) => k !== i) })}
                          onMove={(by) => movePick(i, by)}
                        />
                      ))}
                    </ul>
                  ) : null}
                </Field>

                <div className={f.rules}>
                  <button
                    type="button"
                    className={f.rulesHead}
                    aria-expanded={rulesOpen}
                    onClick={() => setRulesOpen(!rulesOpen)}
                    data-nav
                  >
                    <span className={f.fieldLabel}>Also add everything that matches</span>
                    <span className={f.fieldHint}>
                      {rulesOn
                        ? ruleCount
                          ? [
                              ruleCount.movies ? `${ruleCount.movies} films` : '',
                              ruleCount.shows ? `${ruleCount.shows} shows` : '',
                              ruleCount.youtube ? `${ruleCount.youtube} videos` : '',
                            ]
                              .filter(Boolean)
                              .join(', ') || 'nothing matches yet'
                          : 'on'
                        : 'genres, decades, networks, people…'}
                    </span>
                    <span aria-hidden="true">{rulesOpen ? '▴' : '▾'}</span>
                  </button>
                  {rulesOpen ? (
                    <div className={f.form}>
                      <Field label="From" hint="none: just your picks">
                        <Chips
                          label="From"
                          options={[
                            { value: 'movies', label: 'Movies' },
                            { value: 'tv', label: 'TV' },
                            { value: 'youtube', label: 'YouTube' },
                          ]}
                          picked={spec.kinds}
                          onToggle={(v) =>
                            set({ kinds: toggle(spec.kinds, v as 'movies' | 'tv' | 'youtube') })
                          }
                        />
                      </Field>
                      {rulesOn ? (
                        <>
                          {spec.kinds.includes('youtube') && options.youtubeChannels.length ? (
                            <Field
                              label="YouTube channels"
                              hint="videos from any of these (or leave blank for all)"
                            >
                              <Chips
                                label="YouTube channels"
                                options={options.youtubeChannels.map((x) => ({
                                  value: x,
                                  label: x,
                                }))}
                                picked={spec.youtube_channels ?? []}
                                onToggle={(v) =>
                                  set({ youtube_channels: toggle(spec.youtube_channels ?? [], v) })
                                }
                              />
                            </Field>
                          ) : null}
                          <Field label="People" hint="their films and shows: an actor, a director">
                            {spec.people.length ? (
                              <div className={f.chips}>
                                {spec.people.map((p) => (
                                  <button
                                    key={p.id}
                                    type="button"
                                    className={f.chip}
                                    aria-pressed
                                    title="Take them off"
                                    onClick={() =>
                                      set({ people: spec.people.filter((x) => x.id !== p.id) })
                                    }
                                    data-nav
                                  >
                                    {p.name} ×
                                  </button>
                                ))}
                              </div>
                            ) : null}
                            {spec.people.length < 5 ? (
                              <div className={f.people}>
                                <input
                                  className={sh.input}
                                  value={who}
                                  placeholder="Find someone in your library"
                                  onChange={(e) => setWho(e.target.value)}
                                  aria-label="Find someone"
                                  data-nav
                                />
                                {found.length ? (
                                  <div className={f.found} role="listbox" aria-label="People">
                                    {found.map((p) => (
                                      <button
                                        key={p.id}
                                        type="button"
                                        role="option"
                                        aria-selected={false}
                                        className={f.foundRow}
                                        onClick={() => {
                                          if (!spec.people.some((x) => x.id === p.id))
                                            set({
                                              people: [...spec.people, { id: p.id, name: p.name }],
                                              name: spec.name || p.name,
                                            });
                                          setWho('');
                                          setFound([]);
                                        }}
                                        data-nav
                                      >
                                        <span>{p.name}</span>
                                        <span className={f.fieldHint}>
                                          {p.job ? `${p.job} · ` : ''}
                                          {p.titles} in your library
                                        </span>
                                      </button>
                                    ))}
                                  </div>
                                ) : null}
                              </div>
                            ) : null}
                          </Field>
                          <Field label="Genres" hint="any of these">
                            <Chips
                              label="Genres"
                              options={options.genres.map((g) => ({ value: g, label: g }))}
                              picked={spec.genres}
                              onToggle={(v) => set({ genres: toggle(spec.genres, v) })}
                            />
                          </Field>
                          <Field label="Decades" hint="any of these">
                            <Chips
                              label="Decades"
                              options={DECADES.map((d) => ({ value: d, label: `${d}s` }))}
                              picked={spec.decades}
                              onToggle={(v) => set({ decades: toggle(spec.decades, v) })}
                            />
                          </Field>
                          {spec.kinds.includes('movies') && options.studios.length ? (
                            <Field label="Studios" hint="movies from any of these">
                              <Chips
                                label="Studios"
                                options={options.studios.map((x) => ({ value: x, label: x }))}
                                picked={spec.studios}
                                onToggle={(v) => set({ studios: toggle(spec.studios, v) })}
                              />
                            </Field>
                          ) : null}
                          {spec.kinds.includes('tv') && options.networks.length ? (
                            <Field label="Networks" hint="shows from any of these">
                              <Chips
                                label="Networks"
                                options={options.networks.map((x) => ({ value: x, label: x }))}
                                picked={spec.networks}
                                onToggle={(v) => set({ networks: toggle(spec.networks, v) })}
                              />
                            </Field>
                          ) : null}
                          {spec.kinds.includes('movies') && options.collections.length ? (
                            <Field label="A film series">
                              <select
                                className={sh.input}
                                value={spec.collection ?? ''}
                                onChange={(e) => set({ collection: e.target.value || null })}
                                aria-label="A film series"
                                data-nav
                              >
                                <option value="">Any</option>
                                {options.collections.map((c) => (
                                  <option key={c} value={c}>
                                    {c}
                                  </option>
                                ))}
                              </select>
                            </Field>
                          ) : null}
                          <div className={f.row}>
                            <Field label="Lowest score">
                              <Chips
                                label="Lowest score"
                                options={SCORES.map(([v, l]) => ({ value: String(v), label: l }))}
                                picked={[String(spec.min_score)]}
                                onToggle={(v) =>
                                  set({ min_score: v === 'null' ? null : Number(v) })
                                }
                              />
                            </Field>
                            <Field label="Added">
                              <Chips
                                label="Added"
                                options={NEW_DAYS.map(([v, l]) => ({ value: String(v), label: l }))}
                                picked={[String(spec.added_days)]}
                                onToggle={(v) =>
                                  set({ added_days: v === 'null' ? null : Number(v) })
                                }
                              />
                            </Field>
                          </div>
                          <Field label="Kids">
                            <Chips
                              label="Kids"
                              options={[{ value: 'kids', label: 'Only what’s fine for kids' }]}
                              picked={spec.kids ? ['kids'] : []}
                              onToggle={() => set({ kids: !spec.kids })}
                            />
                          </Field>
                          <Field label="Keep off" hint="whatever the rules match">
                            <LibrarySearch
                              all={all}
                              taken={exclude}
                              placeholder="Keep a show, film or YouTube channel off"
                              onPick={(p) =>
                                set({ exclude: [...exclude, { type: p.type, id: p.id }] })
                              }
                            />
                            {exclude.length ? (
                              <div className={f.chips}>
                                {exclude.map((x) => (
                                  <button
                                    key={`${x.type}:${x.id}`}
                                    type="button"
                                    className={f.chip}
                                    aria-pressed
                                    title="Let it back on"
                                    onClick={() =>
                                      set({ exclude: exclude.filter((e) => !sameThing(e, x)) })
                                    }
                                    data-nav
                                  >
                                    {aboutOf(x)?.title ?? 'Something'} ×
                                  </button>
                                ))}
                              </div>
                            ) : null}
                          </Field>
                        </>
                      ) : null}
                    </div>
                  ) : null}
                </div>

                <Field label="How it airs">
                  <Chips
                    label="Order"
                    options={[
                      { value: 'turns', label: 'Everything takes turns' },
                      { value: 'shuffle', label: 'Shuffled' },
                      { value: 'in_order', label: 'In order' },
                    ]}
                    picked={[order]}
                    onToggle={(v) => {
                      if (v === 'in_order') set({ order: 'in_order' });
                      else
                        setSpec((s) => ({
                          ...s,
                          order: 'shuffle',
                          air: { ...(s.air ?? PICKS_AIR), rotate: v === 'turns' },
                        }));
                    }}
                  />
                </Field>
                <div className={f.row}>
                  <Field label="Episodes back to back">
                    <Chips
                      label="Episodes back to back"
                      options={[1, 2, 3, 4].map((n) => ({
                        value: n,
                        label: n === 1 ? 'One' : `${n}`,
                      }))}
                      picked={[air.blocks ?? 1]}
                      onToggle={(v) => setAir({ blocks: v })}
                    />
                  </Field>
                  <Field label="Films">
                    <Chips
                      label="Films"
                      options={[
                        { value: 'any', label: 'Any time' },
                        { value: 'evening', label: 'Evenings only' },
                      ]}
                      picked={[air.daypart ? 'evening' : 'any']}
                      onToggle={(v) => setAir({ daypart: v === 'evening' })}
                    />
                  </Field>
                </div>
              </>
            )}

            {canServer && !editing ? (
              <Field label="Who gets it">
                <Chips
                  label="Who gets it"
                  options={[
                    { value: 'mine', label: 'Just me' },
                    { value: 'server', label: 'Everyone on this server' },
                  ]}
                  picked={[scope]}
                  onToggle={(v) => setScope(v as 'mine' | 'server')}
                />
              </Field>
            ) : null}
            {error ? <p className={sh.error}>{error}</p> : null}
          </div>
          <PreviewPanel state={preview} ready={ready} />
        </div>
      )}
    </Sheet>
  );
}
