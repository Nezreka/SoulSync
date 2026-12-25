import clsx from 'clsx';
/**
 * Collection Studio > On server: every collection on the media server, to
 * adopt or delete. Filters and sorting (#2912), ranges and keyboard selection
 * (#2913). The studio around it is vanilla (video-collection-editor.js), which
 * mounts this through window.mountServerCollections.
 */
import {
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  memo,
  useCallback,
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { createRoot } from 'react-dom/client';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { MovePanel } from '@/features/collection-move/move-panel';
import { appURL } from '@/platform/url-base';

import s from './server-collections.module.css';
import {
  type Filters,
  NO_FILTERS,
  type ServerCollection,
  type Sort,
  type Source,
  activeFilters,
  canFollow,
  change,
  click,
  sourceOf,
  visibleRows,
  whatKinds,
} from './server-list';

const SOURCE_WORD: Record<Source, string> = {
  soulsync: 'SoulSync',
  kometa: 'Kometa',
  unmanaged: 'Unmanaged',
};
const SORTS: [string, string][] = [
  ['name', 'Title A to Z'],
  ['name-', 'Title Z to A'],
  ['count-', 'Most items'],
  ['count', 'Fewest items'],
  ['type', 'Type'],
  ['source', 'Managed by'],
];
const SIZES: [string, string, number | null, number | null][] = [
  ['', 'Any', null, null],
  ['empty', 'Empty', 0, 0],
  ['one', 'One', 1, 1],
  ['many', '2 or more', 2, null],
];
const PREVIEW = 8;

async function call(path: string, body?: unknown) {
  const r = await fetch(appURL('/api/video/collections/server' + path), {
    ...(body === undefined
      ? {}
      : {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        }),
  });
  const data = (await r.json().catch(() => null)) as Record<string, unknown> | null;
  if (!r.ok || !data || data.ok === false)
    throw new Error(String(data?.error || 'The server answered HTTP ' + r.status));
  return data;
}

function Choice<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: readonly (readonly [T, string])[];
  onChange: (v: T) => void;
}) {
  return (
    <div className={s.choice} role="group" aria-label={label}>
      <span className={s.choiceLabel}>{label}</span>
      <div className={s.segments}>
        {options.map(([v, text]) => (
          <button key={v} type="button" aria-pressed={v === value} onClick={() => onChange(v)}>
            {text}
          </button>
        ))}
      </div>
    </div>
  );
}

interface RowProps {
  c: ServerCollection;
  on: boolean;
  onPick: (id: string, shift: boolean) => void;
  onBadge: (f: Partial<Filters>) => void;
}

/** one collection. memoised: a click redraws the rows it changes, not hundreds */
const Row = memo(function Row({ c, on, onPick, onBadge }: RowProps) {
  const badge = (text: string, title: string, f: Partial<Filters>, tone?: string) => (
    <button
      type="button"
      className={clsx(s.badge, tone)}
      title={title}
      // a filter shortcut: the row under it isn't clicked
      onClick={(e) => {
        e.stopPropagation();
        onBadge(f);
      }}
    >
      {text}
    </button>
  );
  const source = sourceOf(c);
  return (
    <li
      className={clsx(s.row, on && s.rowOn)}
      // shift-click selects a range of rows, not the words in them
      onMouseDown={(e: MouseEvent) => e.shiftKey && e.preventDefault()}
      onClick={(e: MouseEvent) => onPick(c.server_id, e.shiftKey)}
    >
      <input
        type="checkbox"
        checked={on}
        data-row={c.server_id}
        aria-label={`${c.name || 'Unnamed'}, ${c.count || 0} items`}
        onClick={(e) => {
          e.stopPropagation();
          onPick(c.server_id, e.shiftKey);
        }}
        onChange={() => {}}
      />
      <span className={s.name} title={c.name}>
        {c.name || '(unnamed)'}
      </span>
      <span className={s.badges}>
        {c.media_type
          ? badge(c.media_type === 'show' ? 'Shows' : 'Movies', 'Show only these', {
              media: c.media_type,
            })
          : null}
        {c.smart
          ? badge('Smart', 'A filter on the server, not a fixed list. Show only these', {
              kind: 'smart',
            })
          : null}
        {source === 'kometa'
          ? badge(
              'Kometa',
              'Carries a Kometa or PMM label. Show only these',
              { source },
              s.badgeKometa,
            )
          : null}
        {source === 'soulsync'
          ? badge(
              c.follows === false ? 'SoulSync · fixed' : 'SoulSync',
              c.follows === false
                ? 'Adopted, and it holds what it held that day. “Keep up to date” can find it something to follow'
                : `Managed by “${c.definition_name || c.name}”. Show only these`,
              { source },
              s.badgeSoulsync,
            )
          : null}
      </span>
      <span className={s.section}>{c.section}</span>
      <span className={s.count}>{c.count || 0}</span>
    </li>
  );
});

interface Confirm {
  title: string;
  rows: ServerCollection[];
  note: ReactNode;
  action: string;
  danger?: boolean;
  run: () => void;
}

function ConfirmDialog({
  ask,
  hidden,
  onClose,
}: {
  ask: Confirm;
  hidden: number;
  onClose: () => void;
}) {
  const cancel = useRef<HTMLButtonElement>(null);
  return (
    <DialogFrame open onOpenChange={(o) => !o && onClose()} initialFocus={cancel}>
      <DialogHeader title={ask.title} />
      <DialogBody>
        <div className={s.confirm}>
          <p>{ask.note}</p>
          {hidden > 0 ? (
            <p className={s.warn} role="alert">
              {hidden} of these {hidden === 1 ? 'is' : 'are'} hidden by your filters.
            </p>
          ) : null}
          <ul>
            {ask.rows.slice(0, PREVIEW).map((c) => (
              <li key={c.server_id}>
                <span>{c.name || '(unnamed)'}</span>
                <small>
                  {[c.section, `${c.count || 0} item${c.count === 1 ? '' : 's'}`]
                    .filter(Boolean)
                    .join(' · ')}
                </small>
              </li>
            ))}
          </ul>
          {ask.rows.length > PREVIEW ? (
            <details>
              <summary>and {ask.rows.length - PREVIEW} more</summary>
              <ul className={s.confirmMore}>
                {ask.rows.slice(PREVIEW).map((c) => (
                  <li key={c.server_id}>{c.name || '(unnamed)'}</li>
                ))}
              </ul>
            </details>
          ) : null}
        </div>
      </DialogBody>
      <DialogFooter>
        <button ref={cancel} type="button" className={s.btn} onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className={clsx(s.btn, ask.danger ? s.btnDanger : s.btnPrimary)}
          onClick={() => {
            onClose();
            ask.run();
          }}
        >
          {ask.action}
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}

/** what they hold tells what they are: a franchise, a genre, a studio. with
 *  that to follow, they get what's new by themselves (#2966) */
function FollowDialog({
  rows,
  onChanged,
  onClose,
}: {
  rows: ServerCollection[];
  onChanged: () => void;
  onClose: () => void;
}) {
  const items = useMemo(
    () =>
      rows
        .filter(canFollow)
        .map(({ server_id, name, section }) => ({ server_id, name: name || 'Unnamed', section })),
    [rows],
  );
  return (
    <DialogFrame open onOpenChange={(o) => !o && onClose()} id="collection-follow">
      <DialogHeader title="Keep collections up to date" />
      <DialogBody>
        <div className={s.confirm}>
          <p>
            SoulSync looks at what each one holds. If that’s a franchise, genre, studio, network,
            director or decade, it can follow that from now on, and new titles get in by themselves.
            They stay the same collections in Plex, with their posters, names and order.
          </p>
        </div>
        <MovePanel
          items={items}
          go={(what) => `Keep ${what} up to date`}
          past="kept up to date from now on"
          atOnce
          onChanged={onChanged}
        />
      </DialogBody>
      <DialogFooter>
        <button type="button" className={s.btn} onClick={onClose}>
          Done
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}

interface Left {
  server_id: string;
  name: string;
  reason: string;
  failed?: boolean;
}
interface Job {
  kind: 'adopt' | 'delete';
  name?: string | null;
  adopted?: number;
  skipped?: number;
  left?: Left[];
  finished_at?: number | null;
  running?: boolean;
  phase?: string;
  done?: number;
  total?: number;
  failed?: number;
  deleted?: number;
  error?: string | null;
}
const JOB = {
  adopt: { path: '/adopt/status', doing: 'Adopting', stopped: 'Adopting stopped' },
  delete: { path: '/delete/status', doing: 'Deleting', stopped: 'Deleting stopped' },
} as const;
const counts = (parts: [number | undefined, string][]) =>
  parts.filter(([k]) => k).map(([k, word]) => `${k} ${word}`);

/** the last adoption this browser has been told about: one that ended while
 *  nobody was looking is still reported, once */
const SEEN = 'vce-adopt-seen';
const seen = {
  read: () => {
    try {
      return Number(localStorage.getItem(SEEN)) || 0;
    } catch {
      return 0;
    }
  },
  write: (at: number) => {
    try {
      localStorage.setItem(SEEN, String(at));
    } catch {
      /* private mode: it is told again next time */
    }
  },
};

/** how an adoption went, and what it left alone and why */
function Report({ job, onClose }: { job: Job; onClose: () => void }) {
  const left = job.left ?? [];
  const failed = left.filter((x) => x.failed);
  const rest = left.filter((x) => !x.failed);
  const group = (title: string, rows: Left[]) =>
    rows.length ? (
      <details open={rows.length <= PREVIEW}>
        <summary>
          {title} ({rows.length})
        </summary>
        <ul>
          {rows.map((x) => (
            <li key={x.server_id}>
              <span>{x.name}</span>
              <small>{x.reason}</small>
            </li>
          ))}
        </ul>
      </details>
    ) : null;
  return (
    <section className={s.report} aria-label="Last adoption">
      <div className={s.reportHead}>
        <strong>
          {counts([
            [job.adopted || 0, 'adopted'],
            [job.skipped, 'left alone'],
            [job.failed, 'failed'],
          ]).join(' · ') || 'Nothing adopted'}
        </strong>
        <button type="button" className={s.link} onClick={onClose}>
          Close
        </button>
      </div>
      {group('Failed', failed)}
      {group('Left alone', rest)}
    </section>
  );
}

export function ServerCollections({ toast }: { toast: (text: string, bad?: boolean) => void }) {
  const [all, setAll] = useState<ServerCollection[] | null>(null);
  /** only Plex's collections can be changed in place */
  const [plex, setPlex] = useState(false);
  const [following, setFollowing] = useState<ReadonlySet<string> | null>(null);
  const [failure, setFailure] = useState('');
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [sort, setSort] = useState('name');
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [ask, setAsk] = useState<Confirm | null>(null);
  const [busy, setBusy] = useState(false);
  /** a phone keeps the filters folded: they'd fill the screen before the list */
  const [open, setOpen] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [report, setReport] = useState<Job | null>(null);
  const anchor = useRef<string | null>(null);
  const list = useRef<HTMLUListElement>(null);

  const load = useCallback(async () => {
    try {
      const d = await call('');
      const rows = (d.collections as ServerCollection[]) ?? [];
      setAll(rows);
      setPlex(d.server === 'plex');
      setFailure('');
      // what's gone from the server can't stay selected
      const there = new Set(rows.map((c) => c.server_id));
      setPicked((p) => new Set([...p].filter((id) => there.has(id))));
    } catch (e) {
      setFailure(e instanceof Error ? e.message : 'Could not reach the server');
    }
  }, []);
  useEffect(() => {
    void load();
    // a run started before (or in another tab) is picked up where it is, and
    // an adoption that ended meanwhile is reported once
    for (const kind of ['delete', 'adopt'] as const)
      call(JOB[kind].path)
        .then((raw) => {
          const j = { ...raw, kind } as Job;
          if (j.running) setJob(j);
          else if (kind === 'adopt' && j.phase === 'done' && (j.finished_at || 0) > seen.read())
            setReport(j);
        })
        .catch(() => {});
  }, [load]);

  const running = Boolean(job?.running || job?.phase === 'starting');
  const kind = job?.kind ?? 'delete';
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      call(JOB[kind].path)
        .then((raw) => {
          const j = { ...raw, kind } as Job;
          setJob(j);
          if (j.running || j.phase === 'starting') return;
          setJob(null);
          if (j.phase === 'error') toast(j.error || JOB[kind].stopped, true);
          else if (kind === 'adopt') {
            setReport(j);
            toast(
              counts([
                [j.adopted || 0, 'adopted'],
                [j.skipped, 'left alone'],
                [j.failed, 'failed'],
              ]).join(' · ') || 'Nothing adopted',
              Boolean(j.failed),
            );
          } else
            toast(
              `${j.deleted || 0} deleted` + (j.failed ? ` · ${j.failed} failed` : ''),
              Boolean(j.failed),
            );
          void load();
        })
        .catch(() => {});
    }, 1200);
    return () => clearInterval(timer);
  }, [running, kind, load, toast]);

  const q = useDeferredValue(filters.q);
  const shown = useMemo(() => {
    const key = sort.replace('-', '') as Sort['key'];
    return visibleRows(all ?? [], { ...filters, q }, { key, desc: sort.endsWith('-') });
  }, [all, filters, q, sort]);
  const shownIds = useMemo(() => shown.map((c) => c.server_id), [shown]);
  const shownRef = useRef(shownIds);
  shownRef.current = shownIds;

  const pick = useCallback((id: string, shift: boolean) => {
    // read before the update runs: the anchor moves with the click
    const from = anchor.current;
    anchor.current = id;
    setPicked((p) => click(p, shownRef.current, id, from, shift));
  }, []);
  const set = useCallback((f: Partial<Filters>) => setFilters((old) => ({ ...old, ...f })), []);

  if (failure && !all)
    return (
      <div className={s.empty} role="alert">
        <p>{failure}</p>
        <button type="button" className={s.btn} onClick={() => void load()}>
          Try again
        </button>
      </div>
    );
  if (!all) return <div className={s.empty}>Reading the server…</div>;
  if (!all.length) return <div className={s.empty}>No collections on the server.</div>;

  const filtering = activeFilters(filters);
  const selected = all.filter((c) => picked.has(c.server_id));
  const shownSet = new Set(shownIds);
  const hidden = selected.filter((c) => !shownSet.has(c.server_id));
  const allShownPicked = shown.length > 0 && shownIds.every((id) => picked.has(id));
  const has = (f: (c: ServerCollection) => boolean) => all.some(f);
  const sections = [...new Set(all.map((c) => c.section).filter(Boolean) as string[])].sort();
  const size =
    SIZES.find(([, , min, max]) => min === filters.min && max === filters.max)?.[0] ?? 'custom';
  const adoptable = selected.filter((c) => !c.managed);
  const followable = plex ? selected.filter(canFollow) : [];
  const n = selected.length;
  const word = (k: number) => `${k} collection${k === 1 ? '' : 's'}`;
  const number = (v: string) => (v === '' ? null : Math.max(0, Math.floor(Number(v)) || 0));

  function keys(e: KeyboardEvent<HTMLUListElement>) {
    const boxes = [...(list.current?.querySelectorAll<HTMLInputElement>('[data-row]') ?? [])];
    const at = boxes.indexOf(e.target as HTMLInputElement);
    if (at < 0) return;
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: boxes.length - 1 }[e.key];
    if (to !== undefined) {
      e.preventDefault();
      const next = boxes[Math.max(0, Math.min(boxes.length - 1, to))];
      next.focus();
      // shift and an arrow carry the selection along, as in a file list
      if (e.shiftKey && next !== e.target) {
        setPicked((p) => change(p, [boxes[at].dataset.row!, next.dataset.row!], true));
        anchor.current = next.dataset.row!;
      }
    } else if (e.key.toLowerCase() === 'a' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      setPicked((p) => change(p, shownIds, true));
    }
  }

  async function adopt() {
    setBusy(true);
    try {
      const d = await call('/adopt', {
        items: adoptable.map((c) => ({ server_id: c.server_id, name: c.name })),
      });
      setReport(null);
      setPicked(new Set());
      setJob({ kind: 'adopt', running: true, total: Number(d.total) || adoptable.length, done: 0 });
    } catch (e) {
      const text = e instanceof Error ? e.message : 'Adopt failed';
      // someone else's run, or this one clicked twice: follow it
      if (/already being/i.test(text)) setJob({ kind: 'adopt', running: true });
      else toast(text, true);
    } finally {
      setBusy(false);
    }
  }
  async function remove() {
    setBusy(true);
    try {
      await call('/delete', { ids: selected.map((c) => c.server_id) });
      setJob({ kind: 'delete', running: true, total: n, done: 0 });
    } catch (e) {
      const text = e instanceof Error ? e.message : 'Delete failed';
      if (/already running/i.test(text)) setJob({ kind: 'delete', running: true });
      else toast(text, true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={s.root}>
      <div className={s.bar}>
        <input
          type="search"
          className={s.search}
          placeholder="Search titles"
          aria-label="Search titles"
          value={filters.q}
          onChange={(e) => set({ q: e.target.value })}
        />
        <button
          type="button"
          className={clsx(s.link, s.fold)}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          Filters{filtering ? ` (${filtering})` : ''}
        </button>
        <label className={s.sort}>
          <span>Sort</span>
          <select value={sort} onChange={(e) => setSort(e.target.value)}>
            {SORTS.map(([v, text]) => (
              <option key={v} value={v}>
                {text}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className={clsx(s.filters, open && s.filtersOpen)}>
        {has((c) => c.media_type !== null && c.media_type !== undefined) ? (
          <Choice
            label="Library"
            value={filters.media}
            onChange={(media) => set({ media })}
            options={[
              ['', 'All'],
              ['movie', 'Movies'],
              ['show', 'TV shows'],
            ]}
          />
        ) : null}
        {has((c) => Boolean(c.smart)) || filters.kind ? (
          <Choice
            label="Type"
            value={filters.kind}
            onChange={(kind) => set({ kind })}
            options={[
              ['', 'All'],
              ['smart', 'Smart'],
              ['regular', 'Regular'],
            ]}
          />
        ) : null}
        <Choice
          label="Managed by"
          value={filters.source}
          onChange={(source) => set({ source })}
          options={[
            ['', 'All'],
            ['kometa', 'Kometa'],
            ['soulsync', 'SoulSync'],
            ['unmanaged', 'Neither'],
          ]}
        />
        <Choice
          label="Items"
          value={size}
          onChange={(v) => {
            const [, , min, max] = SIZES.find(([k]) => k === v) ?? SIZES[0];
            set({ min, max });
          }}
          options={SIZES.map(([v, text]) => [v, text] as const)}
        />
        <div className={s.choice} role="group" aria-label="Item count range">
          <input
            type="number"
            min={0}
            className={s.number}
            aria-label="At least"
            placeholder="Min"
            value={filters.min ?? ''}
            onChange={(e) => set({ min: number(e.target.value) })}
          />
          <span className={s.choiceLabel}>to</span>
          <input
            type="number"
            min={0}
            className={s.number}
            aria-label="At most"
            placeholder="Max"
            value={filters.max ?? ''}
            onChange={(e) => set({ max: number(e.target.value) })}
          />
        </div>
        {sections.length > 1 ? (
          <label className={s.sort}>
            <span>Section</span>
            <select value={filters.section} onChange={(e) => set({ section: e.target.value })}>
              <option value="">All</option>
              {sections.map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
        ) : null}
      </div>
      <div className={s.head}>
        <label className={s.all}>
          <input
            type="checkbox"
            checked={allShownPicked}
            ref={(el) => {
              if (el) el.indeterminate = !allShownPicked && shownIds.some((id) => picked.has(id));
            }}
            disabled={!shown.length}
            onChange={(e) => setPicked((p) => change(p, shownIds, e.target.checked))}
          />
          <span>Select all {filtering ? 'shown' : ''}</span>
        </label>
        <span className={s.total} role="status">
          {filtering ? `${shown.length} of ${all.length} collections` : word(all.length)}
        </span>
        {filtering ? (
          <button type="button" className={s.link} onClick={() => setFilters(NO_FILTERS)}>
            Clear filters
          </button>
        ) : null}
        <span className={s.quick}>
          <span>{filtering ? 'Of those shown, select' : 'Select'}</span>
          <button
            type="button"
            className={s.link}
            onClick={() =>
              setPicked((p) =>
                change(
                  p,
                  shown.filter((c) => !c.managed).map((c) => c.server_id),
                  true,
                ),
              )
            }
          >
            Not SoulSync’s
          </button>
          {has((c) => Boolean(c.kometa)) ? (
            <button
              type="button"
              className={s.link}
              onClick={() =>
                setPicked((p) =>
                  change(
                    p,
                    shown.filter((c) => c.kometa).map((c) => c.server_id),
                    true,
                  ),
                )
              }
            >
              Kometa’s
            </button>
          ) : null}
        </span>
      </div>
      {report ? (
        <Report
          job={report}
          onClose={() => {
            seen.write(report.finished_at || 0);
            setReport(null);
          }}
        />
      ) : null}
      {shown.length ? (
        <ul className={s.list} ref={list} onKeyDown={keys} aria-label="Collections on the server">
          {shown.map((c) => (
            <Row key={c.server_id} c={c} on={picked.has(c.server_id)} onPick={pick} onBadge={set} />
          ))}
        </ul>
      ) : (
        <div className={s.empty}>
          <p>Nothing matches these filters.</p>
          <button type="button" className={s.btn} onClick={() => setFilters(NO_FILTERS)}>
            Clear filters
          </button>
        </div>
      )}
      <div className={s.foot}>
        {running ? (
          <>
            <progress
              className={s.progress}
              aria-label={JOB[kind].doing}
              max={job?.total || 1}
              value={job?.done || 0}
            />
            <span role="status">
              {JOB[kind].doing}… {job?.done || 0} of {job?.total || 0}
              {job?.total ? ` (${Math.floor((100 * (job.done || 0)) / job.total)}%)` : ''}
              {counts([
                [job?.skipped, 'left alone'],
                [job?.failed, 'failed'],
              ]).map((x) => ` · ${x}`)}
            </span>
            <span className={s.now} title={job?.name || undefined}>
              {job?.name || 'You can leave this page, it keeps going.'}
            </span>
          </>
        ) : (
          <>
            <span className={s.selected} role="status">
              {n ? `${n} selected` : 'Nothing selected'}
              {hidden.length ? ` · ${hidden.length} hidden by filters` : ''}
            </span>
            {hidden.length ? (
              <button
                type="button"
                className={s.link}
                onClick={() =>
                  setPicked((p) =>
                    change(
                      p,
                      hidden.map((c) => c.server_id),
                      false,
                    ),
                  )
                }
              >
                Deselect hidden
              </button>
            ) : null}
            {n ? (
              <button type="button" className={s.link} onClick={() => setPicked(new Set())}>
                Clear selection
              </button>
            ) : (
              <span className={s.hint}>Shift-click selects a range</span>
            )}
            <span className={s.spacer} />
            {plex ? (
              <button
                type="button"
                className={s.btn}
                disabled={!followable.length || busy}
                title="Find the franchise, genre or studio each one is, so new titles get in by themselves"
                onClick={() => setFollowing(new Set(followable.map((c) => c.server_id)))}
              >
                Keep{followable.length ? ` ${followable.length}` : ''} up to date
              </button>
            ) : null}
            <button
              type="button"
              className={s.btn}
              disabled={!adoptable.length || busy}
              title="SoulSync manages them from here on. Their members and artwork stay"
              onClick={() =>
                setAsk({
                  title: `Adopt ${word(adoptable.length)}?`,
                  rows: adoptable,
                  action: 'Adopt',
                  note:
                    'SoulSync takes over managing them. Members and artwork stay exactly as they are, and they join the daily sync.' +
                    (adoptable.length < n
                      ? ` ${n - adoptable.length} already SoulSync’s will be left alone.`
                      : ''),
                  run: () => void adopt(),
                })
              }
            >
              Adopt{adoptable.length ? ` ${adoptable.length}` : ''}
            </button>
            <button
              type="button"
              className={clsx(s.btn, s.btnDanger)}
              disabled={!n || busy}
              onClick={() => {
                const managed = n - adoptable.length;
                setAsk({
                  title: `Delete ${word(n)} from the server?`,
                  rows: selected,
                  action: `Delete ${n}`,
                  danger: true,
                  note:
                    `This removes ${whatKinds(selected)}. The movies and shows in them are never touched.` +
                    (managed
                      ? ` ${managed} managed by SoulSync will come back on the next sync unless you pause or delete ${managed === 1 ? 'its' : 'their'} definition.`
                      : ''),
                  run: () => void remove(),
                });
              }}
            >
              Delete{n ? ` ${n}` : ''}
            </button>
          </>
        )}
      </div>
      {following ? (
        <FollowDialog
          rows={all.filter((c) => following.has(c.server_id))}
          onChanged={() => void load()}
          onClose={() => setFollowing(null)}
        />
      ) : null}
      {ask ? (
        <ConfirmDialog
          ask={ask}
          hidden={ask.rows.filter((c) => !shownSet.has(c.server_id)).length}
          onClose={() => setAsk(null)}
        />
      ) : null}
    </div>
  );
}

/** the vanilla studio's way in. answers the function that takes it down again */
export function mount(host: HTMLElement, toast: (text: string, bad?: boolean) => void) {
  const root = createRoot(host);
  root.render(<ServerCollections toast={toast} />);
  return () => root.unmount();
}
