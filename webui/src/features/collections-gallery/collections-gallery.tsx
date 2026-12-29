import clsx from 'clsx';
/**
 * Collection Studio > Collections: every collection SoulSync manages, in
 * groups, as posters or as a list (#2942). The studio around it is vanilla
 * (video-collection-editor.js), which mounts this through
 * window.mountCollectionsGallery and still owns the editor and the presets.
 */
import {
  type CSSProperties,
  type MouseEvent,
  memo,
  useCallback,
  useDeferredValue,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type Ref,
} from 'react';
import { createRoot } from 'react-dom/client';

import { CardSizeSlider, cardGridStyle, useCardSize } from '@/components/card-size';
import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { change, click } from '@/features/server-collections/server-list';
import { appURL } from '@/platform/url-base';

import s from './collections-gallery.module.css';
import {
  type Collection,
  GROUPS,
  type GroupKey,
  MANY,
  type Media,
  SORTS,
  type Shelf,
  type SortKey,
  type View,
  ago,
  find,
  groupNames,
  grouped,
  plural,
  sorted,
  upTo,
} from './gallery';

export interface Studio {
  edit: (id: number) => void;
  create: () => void;
  presets: () => void;
  toast: (text: string, bad?: boolean) => void;
}
export interface GalleryHandle {
  refresh: () => void;
  /** what is ticked, for the studio's own tools */
  selected: () => number[];
  /** escape: true when there was a selection to leave */
  leave: () => boolean;
}

const SIZE = { min: 96, max: 300, base: 160 };
const AT_ONCE = 180;
const KEY = 'vce:';

const pref = {
  read: (key: string) => {
    try {
      return localStorage.getItem(KEY + key);
    } catch {
      return null;
    }
  },
  write: (key: string, value: string) => {
    try {
      localStorage.setItem(KEY + key, value);
    } catch {
      /* private mode: it's chosen again next time */
    }
  },
};
function usePref<T extends string>(key: string, allowed: readonly T[]) {
  const [value, set] = useState<T | null>(() => {
    const kept = pref.read(key) as T | null;
    return kept !== null && allowed.includes(kept) ? kept : null;
  });
  return [
    value,
    useCallback(
      (next: T) => {
        pref.write(key, next);
        set(next);
      },
      [key],
    ),
  ] as const;
}

async function call(path: string, method = 'GET', body?: unknown) {
  const r = await fetch(appURL('/api/video/collections' + path), {
    method,
    ...(body === undefined
      ? {}
      : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
  const data = (await r.json().catch(() => null)) as Record<string, unknown> | null;
  if (!r.ok || !data || data.ok === false)
    throw new Error(String(data?.error || 'The server answered HTTP ' + r.status));
  return data;
}
const why = (e: unknown) => (e instanceof Error ? e.message : 'Could not reach the server');

const Icon = ({ d }: { d: string }) => (
  <svg viewBox="0 0 24 24" width="15" height="15" fill="none" strokeWidth="2" aria-hidden="true">
    <path d={d} strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);
const SYNC = 'M21 12a9 9 0 1 1-2.6-6.4M21 3v6h-6';
const PAUSE = 'M9 5v14M15 5v14';
const PLAY = 'M7 4.5v15l12-7.5z';
const TRASH = 'M3 6h18M8 6V4h8v2M19 6l-1 15H6L5 6';
const DOWN = 'M6 9l6 6 6-6';
const TICK = 'M20 6L9 17l-5-5';
const POSTERS = 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z';
const LIST = 'M4 6h16M4 12h16M4 18h16';

type Act = 'sync' | 'toggle' | 'delete';
interface ItemProps {
  c: Collection;
  on: boolean;
  selecting: boolean;
  busy: boolean;
  onOpen: (id: number) => void;
  onPick: (id: number, shift: boolean) => void;
  onAct: (act: Act, c: Collection) => void;
}

const items = (c: Collection) => (c.member_count == null ? null : plural(c.member_count, 'item'));

/** what's out of the ordinary about one, most pressing first */
function notes(c: Collection): [string, string?][] {
  const out: [string, string?][] = [];
  if (!c.enabled) out.push(['Paused', s.warn]);
  if (c.in_season === false) out.push(['Off season', s.warn]);
  if (c.in_season === true) out.push(['In season', s.good]);
  if (c.pinned) out.push(['Pinned']);
  if (c.wishlist_missing) out.push([c.media_type === 'show' ? 'Watchlists' : 'Wishlists']);
  return out;
}

function Actions({ c, busy, onAct }: Pick<ItemProps, 'c' | 'busy' | 'onAct'>) {
  const button = (act: Act, label: string, icon: string) => (
    <button
      type="button"
      title={label}
      aria-label={`${label}: ${c.name}`}
      disabled={busy}
      onClick={(e) => {
        e.stopPropagation();
        onAct(act, c);
      }}
    >
      <Icon d={icon} />
    </button>
  );
  return (
    <span className={s.acts}>
      {button('sync', 'Sync now', SYNC)}
      {c.enabled
        ? button('toggle', 'Pause the daily sync', PAUSE)
        : button('toggle', 'Sync daily again', PLAY)}
      {button('delete', 'Delete', TRASH)}
    </span>
  );
}

function Tick({ c, on, onPick }: Pick<ItemProps, 'c' | 'on' | 'onPick'>) {
  return (
    <label className={s.tick} title="Select" onClick={(e) => e.stopPropagation()}>
      <input
        type="checkbox"
        checked={on}
        aria-label={`Select ${c.name}`}
        onClick={(e) => onPick(c.id, e.shiftKey)}
        onChange={() => {}}
      />
      <Icon d={TICK} />
    </label>
  );
}

/** the first letters stand in for a poster it doesn't have, or that can't be
 *  loaded right now (the media server is away): not the broken picture */
function Art({ c }: { c: Collection }) {
  const [failed, setFailed] = useState<string | null>(null);
  const poster = c.display_poster;
  return poster && poster !== failed ? (
    <img
      src={appURL(poster)}
      alt=""
      loading="lazy"
      decoding="async"
      onError={() => setFailed(poster)}
    />
  ) : (
    <span className={s.mono} aria-hidden="true">
      {c.name.slice(0, 2)}
    </span>
  );
}

/** a click anywhere opens it; with something ticked it ticks this one too */
const press = ({ c, selecting, onOpen, onPick }: ItemProps) => ({
  onMouseDown: (e: MouseEvent) => e.shiftKey && e.preventDefault(),
  onClick: (e: MouseEvent) => (selecting ? onPick(c.id, e.shiftKey) : onOpen(c.id)),
});

// memoised, both: a tick redraws the ones it changes, not hundreds
const Card = memo(function Card(p: ItemProps) {
  const { c, on, busy } = p;
  const said = notes(c);
  const synced = ago(c.synced_at);
  return (
    <li className={clsx(s.card, on && s.on, !c.enabled && s.paused)} {...press(p)}>
      <div className={s.poster}>
        <Art c={c} />
        <Tick c={c} on={on} onPick={p.onPick} />
        {said.length ? (
          <span className={s.notes}>
            {said.slice(0, 2).map(([text, tone]) => (
              <i key={text} className={tone}>
                {text}
              </i>
            ))}
          </span>
        ) : null}
        <Actions c={c} busy={busy} onAct={p.onAct} />
      </div>
      <button type="button" className={s.name} title={c.name}>
        {c.name}
      </button>
      <small title={synced ? `Synced ${synced}` : undefined}>
        {busy ? 'Syncing…' : synced ? items(c) : 'Never synced'}
      </small>
    </li>
  );
});

const Row = memo(function Row(p: ItemProps) {
  const { c, on, busy } = p;
  return (
    <li className={clsx(s.row, on && s.on, !c.enabled && s.paused)} {...press(p)}>
      <Tick c={c} on={on} onPick={p.onPick} />
      <span className={s.thumb}>
        <Art c={c} />
      </span>
      <button type="button" className={s.name} title={c.name}>
        {c.name}
      </button>
      <span className={s.notes}>
        {notes(c).map(([text, tone]) => (
          <i key={text} className={tone}>
            {text}
          </i>
        ))}
      </span>
      <span className={s.dim}>{c.shelf_title}</span>
      <span className={s.dim}>
        {c.server_section || (c.media_type === 'show' ? 'Shows' : 'Movies')}
      </span>
      <span className={s.number}>{items(c) ?? '–'}</span>
      <span className={s.dim}>{busy ? 'Syncing…' : (ago(c.synced_at) ?? 'Never')}</span>
      <Actions c={c} busy={busy} onAct={p.onAct} />
    </li>
  );
});

/** into which group, by name: one that's there, or a new one */
function MoveDialog({
  count,
  names,
  onClose,
  onMove,
}: {
  count: number;
  names: string[];
  onClose: () => void;
  onMove: (to: string) => void;
}) {
  const [name, setName] = useState('');
  const field = useRef<HTMLInputElement>(null);
  const clean = name.trim();
  const fits = names.filter((n) => n.toLocaleLowerCase().includes(clean.toLocaleLowerCase()));
  return (
    <DialogFrame open onOpenChange={(o) => !o && onClose()} initialFocus={field}>
      <DialogHeader title={`Move ${plural(count, 'collection')} to a group`} />
      <DialogBody>
        <form
          id="collections-move"
          className={s.move}
          onSubmit={(e) => {
            e.preventDefault();
            if (clean) onMove(clean);
          }}
        >
          <input
            ref={field}
            type="text"
            maxLength={60}
            value={name}
            placeholder="Find a group or type a new name"
            aria-label="Group name"
            onChange={(e) => setName(e.target.value)}
          />
          <div className={s.names}>
            {fits.map((n) => (
              <button key={n} type="button" onClick={() => onMove(n)}>
                {n}
              </button>
            ))}
            {fits.length ? null : <p>Nothing called that yet. It will be a new group.</p>}
          </div>
        </form>
      </DialogBody>
      <DialogFooter>
        <button type="button" className={s.btn} onClick={() => onMove('')}>
          Sort automatically
        </button>
        <button type="submit" form="collections-move" className={s.primary} disabled={!clean}>
          Move
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}

interface OnServer {
  server_id: string;
  name: string;
  section: string | null;
  count: number;
  is_heading: number;
}

/** which of the server's collections are headings: read from how they look,
 *  and corrected here */
function HeadingsDialog({
  onClose,
  toast,
}: {
  onClose: (changed: boolean) => void;
  toast: Studio['toast'];
}) {
  const [rows, setRows] = useState<OnServer[] | null>(null);
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const changed = useRef(false);
  const load = useCallback(
    () => call('/order').then((d) => setRows((d.collections as OnServer[]) ?? [])),
    [],
  );
  useEffect(() => {
    load().catch((e) => {
      setRows([]);
      toast(why(e), true);
    });
  }, [load, toast]);
  const asked = q.trim().toLocaleLowerCase();
  // the headings, or whatever is searched for
  const shown = (rows ?? []).filter((r) =>
    asked ? r.name.toLocaleLowerCase().includes(asked) : r.is_heading,
  );
  const run = async (what: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await what();
      changed.current = true;
      await load();
    } catch (e) {
      toast(why(e), true);
    }
    setBusy(false);
  };
  return (
    <DialogFrame open onOpenChange={(o) => !o && onClose(changed.current)}>
      <DialogHeader title="Server headings" />
      <DialogBody>
        <div className={s.move}>
          <p>
            Empty collections that split up your server&apos;s list are read as headings. Everything
            after one is grouped under it.
          </p>
          <input
            type="search"
            value={q}
            placeholder="Find a collection to use as a heading"
            aria-label="Find a server collection"
            onChange={(e) => setQ(e.target.value)}
          />
          <ul className={s.headings}>
            {shown.slice(0, 200).map((r) => (
              <li key={r.server_id}>
                <label>
                  <input
                    type="checkbox"
                    checked={Boolean(r.is_heading)}
                    disabled={busy}
                    onChange={(e) =>
                      void run(() =>
                        call('/headings', 'PUT', {
                          server_id: r.server_id,
                          heading: e.target.checked,
                        }),
                      )
                    }
                  />
                  <span>{r.name}</span>
                  <small>{[r.section, plural(r.count, 'item')].filter(Boolean).join(' · ')}</small>
                </label>
              </li>
            ))}
          </ul>
          {rows && !shown.length ? (
            <p>{asked ? 'Nothing on the server is called that.' : 'No headings found.'}</p>
          ) : null}
        </div>
      </DialogBody>
      <DialogFooter>
        <button
          type="button"
          className={s.btn}
          disabled={busy}
          onClick={() => void run(() => call('/order/refresh', 'POST', {}))}
        >
          {busy ? 'Reading…' : 'Read the server again'}
        </button>
        <button type="button" className={s.primary} onClick={() => onClose(changed.current)}>
          Done
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}

function Empty({ studio }: { studio: Studio }) {
  return (
    <div className="vce-hero">
      <div className="vce-hero-fan" aria-hidden="true">
        <i />
        <i />
        <i />
      </div>
      <h2>Group your library into collections</h2>
      <p>
        Build Plex or Jellyfin collections from rules or film series. The presets are made from what
        you own, so they&apos;re the quickest way to start.
      </p>
      <button type="button" className="vce-btn vce-btn--primary" onClick={studio.presets}>
        Browse presets
      </button>
      <button type="button" className="vce-btn" onClick={studio.create}>
        Start from scratch
      </button>
    </div>
  );
}

export function CollectionsGallery({ studio, ref }: { studio: Studio; ref?: Ref<GalleryHandle> }) {
  const { toast } = studio;
  const [all, setAll] = useState<Collection[] | null>(null);
  const [shelves, setShelves] = useState<Shelf[]>([]);
  const [failure, setFailure] = useState('');
  const [q, setQ] = useState('');
  const [media, setMedia] = useState<Media>('all');
  const [sort, setSort] = usePref<SortKey>(
    'sort',
    SORTS.map(([k]) => k),
  );
  const [groupPref, setGroup] = usePref<GroupKey>(
    'group',
    GROUPS.map(([k]) => k),
  );
  const [view, setView] = usePref<View>('view', ['posters', 'list']);
  const [size, setSize] = useCardSize(KEY + 'poster', SIZE);
  const [closed, setClosed] = useState<ReadonlySet<string>>(
    () => new Set((pref.read('closed') || '').split('\n').filter(Boolean)),
  );
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState<ReadonlySet<number>>(new Set());
  const [working, setWorking] = useState(false);
  const [dialog, setDialog] = useState<'move' | 'headings' | null>(null);
  const [max, setMax] = useState(AT_ONCE);
  const anchor = useRef<string | null>(null);
  const more = useRef<HTMLDivElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const asked = useRef(false);

  const load = useCallback(async () => {
    try {
      const d = await call('');
      const rows = (d.collections as Collection[]) ?? [];
      setAll(rows);
      setShelves((d.shelves as Shelf[]) ?? []);
      setFailure('');
      const there = new Set(rows.map((c) => String(c.id)));
      setPicked((p) => new Set([...p].filter((id) => there.has(id))));
    } catch (e) {
      setFailure(why(e));
    }
  }, []);
  useEffect(() => void load(), [load]);

  const by = groupPref ?? ((all?.length ?? 0) > MANY ? 'shelf' : 'none');
  const order = sort ?? 'smart';
  const words = useDeferredValue(q);
  const groups = useMemo(
    () => grouped(sorted(find(all ?? [], media, words), order), by, shelves),
    [all, media, words, order, by, shelves],
  );
  // a search opens what it finds
  const shut = useMemo(
    () =>
      words.trim()
        ? new Set<string>()
        : new Set([...closed].filter((k) => k.startsWith(by)).map((k) => k.slice(by.length + 1))),
    [closed, by, words],
  );
  const drawn = useMemo(() => upTo(groups, shut, max), [groups, shut, max]);
  const total = groups.reduce((n, g) => n + g.rows.length, 0);
  const left = drawn.some((g) => !shut.has(g.key) && g.shown.length < g.rows.length);
  const shown = useMemo(
    () => groups.filter((g) => !shut.has(g.key)).flatMap((g) => g.rows.map((c) => String(c.id))),
    [groups, shut],
  );
  const selecting = picked.size > 0;

  // the next part when the end comes near
  useEffect(() => {
    const end = more.current;
    if (!left || !end || typeof IntersectionObserver === 'undefined') return;
    const watch = new IntersectionObserver(
      (seen) => seen.some((e) => e.isIntersecting) && setMax((n) => n + AT_ONCE),
      { rootMargin: '900px' },
    );
    watch.observe(end);
    return () => watch.disconnect();
  }, [left, max]);

  // the server's order was never read: read it the first time it's wanted
  const wantsOrder = by === 'heading' || order === 'server';
  useEffect(() => {
    if (!wantsOrder || asked.current || !all?.length) return;
    if (all.some((c) => c.server_place != null)) return;
    asked.current = true;
    call('/order/refresh', 'POST', {})
      .then(load)
      .catch((e) => toast(why(e), true));
  }, [wantsOrder, all, load, toast]);

  useImperativeHandle(
    ref,
    () => ({
      refresh: () => void load(),
      selected: () => [...picked].map(Number),
      leave: () => {
        if (!picked.size) return false;
        setPicked(new Set());
        return true;
      },
    }),
    [load, picked],
  );

  const live = useRef({ shown, all });
  useEffect(() => {
    live.current = { shown, all };
  }, [shown, all]);
  const onPick = useCallback((id: number, shift: boolean) => {
    // read now: by the time the update runs, this one is the anchor
    const from = anchor.current;
    setPicked((p) => click(p, live.current.shown, String(id), from, shift));
    anchor.current = String(id);
  }, []);
  const patch = useCallback((ids: ReadonlySet<number>, fields: Partial<Collection>) => {
    setAll((rows) => rows && rows.map((c) => (ids.has(c.id) ? { ...c, ...fields } : c)));
  }, []);

  const onAct = useCallback(
    async (act: Act, c: Collection) => {
      if (act === 'delete') {
        const yes = await window.showConfirmDialog?.({
          title: `Delete "${c.name}"?`,
          message:
            'Removes it from SoulSync. The collection on your server stays. Use On server to remove it there.',
          confirmText: 'Delete',
          cancelText: 'Cancel',
          destructive: true,
        });
        if (!yes) return;
      }
      setBusy((b) => new Set(b).add(c.id));
      try {
        if (act === 'toggle') {
          await call(`/${c.id}`, 'PUT', { enabled: !c.enabled });
          patch(new Set([c.id]), { enabled: !c.enabled });
        } else if (act === 'delete') {
          await call(`/${c.id}`, 'DELETE');
          setAll((rows) => rows && rows.filter((r) => r.id !== c.id));
          toast('Deleted');
        } else {
          const d = await call(`/${c.id}/sync`, 'POST');
          const missing = Array.isArray(d.missing) ? d.missing.length : 0;
          toast(
            d.skipped === 'out_of_season'
              ? 'Out of season, so it isn’t on the server right now'
              : [
                  d.added || d.removed
                    ? 'Synced' +
                      (d.added ? ` +${d.added}` : '') +
                      (d.removed ? ` −${d.removed}` : '')
                    : 'Synced, nothing to change',
                  d.total != null && plural(Number(d.total), 'item'),
                  missing > 0 && `${missing} on the list not in your library`,
                  d.wishlisted && `${d.wishlisted} wishlisted`,
                ]
                  .filter(Boolean)
                  .join(' · '),
          );
          await load();
        }
      } catch (e) {
        toast(why(e), true);
      }
      setBusy((b) => {
        const next = new Set(b);
        next.delete(c.id);
        return next;
      });
    },
    [load, patch, toast],
  );

  const ids = [...picked].map(Number);
  const bulk = async (what: () => Promise<unknown>, said: string) => {
    setWorking(true);
    try {
      await what();
      toast(said);
      setPicked(new Set());
    } catch (e) {
      toast(why(e), true);
    }
    await load();
    setWorking(false);
  };
  const removeAll = async () => {
    const hidden = ids.length - shown.filter((id) => picked.has(id)).length;
    const yes = await window.showConfirmDialog?.({
      title: `Delete ${plural(ids.length, 'collection')}?`,
      message:
        (hidden
          ? `${hidden} of them ${hidden === 1 ? "isn't" : "aren't"} on screen right now. `
          : '') +
        'Removes them from SoulSync. The collections on your server stay. Use On server to remove them there.',
      confirmText: 'Delete',
      cancelText: 'Cancel',
      destructive: true,
    });
    if (yes)
      await bulk(
        async () => {
          for (const id of ids) await call(`/${id}`, 'DELETE');
        },
        `Deleted ${plural(ids.length, 'collection')}`,
      );
  };

  if (failure && !all)
    return (
      <div className={s.nothing} role="alert">
        <p>{failure}</p>
        <button type="button" className={s.btn} onClick={() => void load()}>
          Try again
        </button>
      </div>
    );
  if (!all) return <div className="vce-loading">Loading…</div>;
  if (!all.length) return <Empty studio={studio} />;

  const kinds = { all: all.length, movie: 0, show: 0 };
  for (const c of all) kinds[c.media_type]++;
  const synced = all.filter((c) => c.synced_at);
  const last = ago(
    synced
      .map((c) => c.synced_at as string)
      .sort()
      .at(-1),
  );
  const Item = view === 'list' ? Row : Card;
  const fold = (keys: string[], shutThem: boolean) =>
    setClosed((was) => {
      const next = change(
        was,
        keys.map((k) => `${by}:${k}`),
        shutThem,
      );
      pref.write('closed', [...next].join('\n'));
      return next;
    });
  const jump = (key: string) => {
    fold([key], false);
    // drawn as far as there first, then gone to
    setMax(Infinity);
    requestAnimationFrame(() =>
      requestAnimationFrame(() =>
        root.current
          ?.querySelector(`[data-group="${CSS.escape(key)}"]`)
          ?.scrollIntoView({ block: 'start' }),
      ),
    );
  };

  return (
    <div className={s.root} ref={root}>
      <p className={s.sum}>
        {[
          plural(all.length, 'collection'),
          `${synced.length.toLocaleString()} synced`,
          `${synced.reduce((n, c) => n + (c.member_count ?? 0), 0).toLocaleString()} items grouped`,
          last && `last sync ${last}`,
        ]
          .filter(Boolean)
          .join(' · ')}
      </p>
      <div className={s.bar}>
        <div className={s.segments} role="group" aria-label="Movies or shows">
          {(
            [
              ['all', 'All'],
              ['movie', 'Movies'],
              ['show', 'Shows'],
            ] as const
          ).map(([k, text]) => (
            <button key={k} type="button" aria-pressed={media === k} onClick={() => setMedia(k)}>
              {text} <small>{kinds[k]}</small>
            </button>
          ))}
        </div>
        <input
          type="search"
          value={q}
          placeholder="Search collections"
          aria-label="Search collections"
          onChange={(e) => setQ(e.target.value)}
        />
        <label className={s.pick}>
          <span>Sort</span>
          <select
            aria-label="Sort"
            value={order}
            onChange={(e) => setSort(e.target.value as SortKey)}
          >
            {SORTS.map(([k, text]) => (
              <option key={k} value={k}>
                {text}
              </option>
            ))}
          </select>
        </label>
        <label className={s.pick}>
          <span>Group by</span>
          <select
            aria-label="Group by"
            value={by}
            onChange={(e) => setGroup(e.target.value as GroupKey)}
          >
            {GROUPS.map(([k, text]) => (
              <option key={k} value={k}>
                {text}
              </option>
            ))}
          </select>
        </label>
        {by === 'heading' ? (
          <button type="button" className={s.btn} onClick={() => setDialog('headings')}>
            Choose headings
          </button>
        ) : null}
        <span className={s.end}>
          {view === 'list' ? null : (
            <CardSizeSlider label="Poster size" size={size} range={SIZE} onChange={setSize} />
          )}
          <span className={s.segments} role="group" aria-label="View">
            {(
              [
                ['posters', 'Posters', POSTERS],
                ['list', 'List', LIST],
              ] as const
            ).map(([k, text, icon]) => (
              <button
                key={k}
                type="button"
                title={text}
                aria-label={text}
                aria-pressed={(view ?? 'posters') === k}
                onClick={() => setView(k)}
              >
                <Icon d={icon} />
              </button>
            ))}
          </span>
        </span>
      </div>
      {by !== 'none' && groups.length > 1 ? (
        <nav className={s.jump} aria-label="Groups">
          {groups.map((g) => (
            <button key={g.key} type="button" onClick={() => jump(g.key)}>
              {g.title} <small>{g.rows.length}</small>
            </button>
          ))}
          <button
            type="button"
            className={s.quiet}
            onClick={() =>
              fold(
                groups.map((g) => g.key),
                !shut.size,
              )
            }
          >
            {shut.size ? 'Open all' : 'Close all'}
          </button>
        </nav>
      ) : null}
      {total ? null : (
        <div className={s.nothing}>
          <p>No collection matches that.</p>
          <button
            type="button"
            className={s.btn}
            onClick={() => {
              setQ('');
              setMedia('all');
            }}
          >
            Show them all
          </button>
        </div>
      )}
      {drawn.map((g) => {
        const open = !shut.has(g.key);
        const inIt = g.rows.map((c) => String(c.id));
        const every = inIt.every((id) => picked.has(id));
        return (
          <section key={g.key} data-group={g.key} aria-label={g.title || 'Collections'}>
            {by === 'none' ? null : (
              <h3 className={s.head}>
                <button type="button" aria-expanded={open} onClick={() => fold([g.key], open)}>
                  <Icon d={DOWN} />
                  {g.title}
                  <small>{g.rows.length}</small>
                </button>
                {open ? (
                  <button
                    type="button"
                    className={s.quiet}
                    onClick={() => setPicked((p) => change(p, inIt, !every))}
                  >
                    {every ? 'Select none' : 'Select all'}
                  </button>
                ) : null}
              </h3>
            )}
            {g.shown.length ? (
              <ul
                className={clsx(view === 'list' ? s.list : s.grid, selecting && s.selecting)}
                style={view === 'list' ? undefined : (cardGridStyle(size) as CSSProperties)}
              >
                {g.shown.map((c) => (
                  <Item
                    key={c.id}
                    c={c}
                    on={picked.has(String(c.id))}
                    selecting={selecting}
                    busy={busy.has(c.id)}
                    onOpen={studio.edit}
                    onPick={onPick}
                    onAct={onAct}
                  />
                ))}
              </ul>
            ) : null}
          </section>
        );
      })}
      {left ? <div ref={more} className={s.more} /> : null}
      {selecting ? (
        <div className={s.foot} role="region" aria-label="Selected collections">
          <strong>{plural(ids.length, 'collection')} selected</strong>
          <button
            type="button"
            className={s.quiet}
            onClick={() => setPicked((p) => change(p, shown, true))}
          >
            All {shown.length}
          </button>
          <button type="button" className={s.quiet} onClick={() => setPicked(new Set())}>
            None
          </button>
          <span className={s.space} />
          <button
            type="button"
            className={s.btn}
            disabled={working}
            onClick={() => setDialog('move')}
          >
            Move to a group
          </button>
          <button
            type="button"
            className={s.btn}
            disabled={working}
            onClick={() =>
              void bulk(
                () => call('/bulk', 'POST', { ids, enabled: true }),
                `${plural(ids.length, 'collection')} in the daily sync`,
              )
            }
          >
            Turn on
          </button>
          <button
            type="button"
            className={s.btn}
            disabled={working}
            onClick={() =>
              void bulk(
                () => call('/bulk', 'POST', { ids, enabled: false }),
                `${plural(ids.length, 'collection')} paused`,
              )
            }
          >
            Pause
          </button>
          <button
            type="button"
            className={clsx(s.btn, s.danger)}
            disabled={working}
            onClick={() => void removeAll()}
          >
            Delete
          </button>
        </div>
      ) : null}
      {dialog === 'move' ? (
        <MoveDialog
          count={ids.length}
          names={groupNames(all, shelves)}
          onClose={() => setDialog(null)}
          onMove={(to) => {
            setDialog(null);
            if (groupPref !== 'shelf' && by !== 'shelf') setGroup('shelf');
            void bulk(
              () => call('/bulk', 'POST', { ids, shelf: to }),
              to ? `Moved to ${to}` : 'Sorted automatically again',
            );
          }}
        />
      ) : null}
      {dialog === 'headings' ? (
        <HeadingsDialog
          toast={toast}
          onClose={(changed) => {
            setDialog(null);
            if (changed) void load();
          }}
        />
      ) : null}
    </div>
  );
}

/** the vanilla studio's way in */
export function mount(host: HTMLElement, studio: Studio): GalleryHandle & { unmount: () => void } {
  const root = createRoot(host);
  let handle: GalleryHandle | null = null;
  root.render(
    <CollectionsGallery
      studio={studio}
      ref={(h) => {
        handle = h;
      }}
    />,
  );
  return {
    refresh: () => handle?.refresh(),
    selected: () => handle?.selected() ?? [],
    leave: () => handle?.leave() ?? false,
    unmount: () => root.unmount(),
  };
}
