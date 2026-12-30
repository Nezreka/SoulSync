/**
 * Library > Folders, Video (settings-bic phase 4): where downloads arrive
 * (with the video minimum free disk space beside the download folder, DESIGN
 * 3.3), the Movies, TV, Anime and YouTube libraries, the optional 4K ones,
 * More libraries (#2029), your library's folders (the drive map), the extra
 * folders, and the Docker volume lines. The folders are the
 * video downloads config (video-downloads.ts), saved whole on each change as
 * before; More libraries and the drive map have their own endpoints.
 *
 * A typed path saves when it is left, as it did (useCommit); the Docker lines
 * and the hero follow it while it is typed.
 *
 * More libraries: a library's fields are its own until its Save. Saving,
 * making default or removing one reloads the list, and only that library's
 * card is drawn again: what is typed into another card stays (the old list
 * drew every card again and dropped it, settings-bic AUDIT 32).
 */

import {
  type ReactNode,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import { nav } from '../nav';
import {
  Btn,
  Card,
  FieldLine,
  Note,
  NumberField,
  PathField,
  Pre,
  Row,
  SectionLabel,
  StatusWords,
  Switch,
  Tag,
} from '../ui';
import s from '../ui/settings.module.css';
import { useCommit } from './commit';
import {
  FolderRows,
  checkAttrs,
  folderChecks,
  refreshChecks,
  shell,
  toast,
  useBusyGate,
} from './library-card';
import { videoDownloads, useVideoDownloads, type DownloadsConfig } from './video-downloads';
import {
  ANIME_EG,
  EPISODE_EG,
  MOVIE_EG,
  renderTemplate,
  useVideoOrganization,
  videoOrganization,
  withResolutionLabel,
} from './video-organization';
import { useVideoServer, videoServer } from './video-server';

const str = (v: unknown) => (typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '');

/** settings.js LIBRARY_SUMMARIES['library-video-folders'] */
export function videoFoldersSummary(c: DownloadsConfig | null): string {
  if (!c) return '';
  const set = ['movies_path', 'tv_path', 'youtube_path'].filter((k) => str(c[k]).trim()).length;
  const extra = [
    ...((c.movies_additional_paths as string[] | undefined) || []),
    ...((c.tv_additional_paths as string[] | undefined) || []),
  ].filter((p) => String(p).trim()).length;
  const primary = set
    ? i18nT('settings.library.videoFolders.summary.primarySet', {
        count: set,
        defaultValue: '{{count}} of 3 libraries set',
      })
    : i18nT('settings.library.videoFolders.summary.noPrimary', {
        defaultValue: 'no primary libraries set',
      });
  return extra
    ? i18nT('settings.library.videoFolders.summary.withAdditional', {
        count: extra,
        extra,
        primary,
        defaultValue: '{{primary}} · {{extra}} additional',
      })
    : set
      ? primary
      : i18nT('settings.library.videoFolders.summary.none', {
          defaultValue: 'no libraries set yet',
        });
}

/** a folder behind its lock, typed into the config and saved when left */
function VideoPath({
  id,
  field,
  placeholder,
  label,
  role,
  aria,
  openRef,
}: {
  id: string;
  field: string;
  placeholder: string;
  label: string;
  role?: 'input' | 'existing';
  aria?: string;
  openRef?: { current: (() => void) | null };
}) {
  const { config } = useVideoDownloads();
  const [locked, setLocked] = useState(true);
  const commit = useCommit<HTMLInputElement>(() => void videoDownloads.save());
  if (openRef)
    openRef.current = () => {
      setLocked(false);
      setTimeout(() => document.getElementById(id)?.focus(), 0);
    };
  return (
    <PathField
      id={id}
      value={str(config?.[field])}
      onChange={(value) => videoDownloads.edit({ [field]: value })}
      placeholder={placeholder}
      locked={locked}
      onLock={(next) => {
        setLocked(next);
        if (!next) setTimeout(() => document.getElementById(id)?.focus(), 0);
      }}
      onCheck={(answer) => folderChecks.set(id, answer)}
      inputProps={{ ...checkAttrs('video', label, role), 'aria-label': aria, ref: commit }}
    />
  );
}

/** the extra folders of one kind: rows of their own, saved when left */
function ExtraPaths({ kind }: { kind: 'movies' | 'tv' | 'home' }) {
  const { t } = useTranslation();
  const { config, loads } = useVideoDownloads();
  const key = kind === 'home' ? 'home_paths' : `${kind}_additional_paths`;
  const rows = (config?.[key] as string[] | undefined) || [];
  const commitAll = useCommit<HTMLDivElement>(() => void videoDownloads.save());
  return (
    <FolderRows
      id={`video-${kind}-additional-paths`}
      listAttrs={{ 'data-video-extra-kind': kind, 'data-loaded': loads ? 'true' : undefined }}
      listRef={commitAll}
      rows={rows}
      onRows={(next) => videoDownloads.edit({ [key]: next })}
      // removing saves at once, as before
      onRemove={(next) => void videoDownloads.change({ [key]: next })}
      onAdd={(next) => {
        if (loads) videoDownloads.edit({ [key]: next });
      }}
      placeholder={
        kind === 'movies' ? '/media/movies2' : kind === 'tv' ? '/media/tv2' : '/media/family-videos'
      }
      itemLabel={
        kind === 'movies'
          ? t('settings.library.videoFolders.folders.extraMovieItem', {
              defaultValue: 'Additional movie library path',
            })
          : kind === 'tv'
            ? t('settings.library.videoFolders.folders.extraTvItem', {
                defaultValue: 'Additional TV library path',
              })
            : t('settings.library.videoFolders.folders.homeVideosFolder', {
                defaultValue: 'Home videos folder',
              })
      }
      check={checkAttrs(
        'video',
        kind === 'movies'
          ? t('settings.library.videoFolders.folders.movieFolderCheck', {
              defaultValue: 'Movie folder',
            })
          : kind === 'tv'
            ? t('settings.library.videoFolders.folders.tvFolderCheck', {
                defaultValue: 'TV folder',
              })
            : t('settings.library.videoFolders.folders.homeVideosFolder', {
                defaultValue: 'Home videos folder',
              }),
        'existing',
      )}
      addAttrs={{ 'data-video-add-path': kind }}
    />
  );
}

// ── stream folders (#2565) ──

const STREAM_URL = '/api/video/stream-folders';

interface StreamReport {
  paths?: string[];
  counts?: Record<string, number>;
  problems?: Array<{ path: string; state: string; error?: string | null; title?: string | null }>;
}

/** what the last read found, in words */
export function streamSummary(counts: Record<string, number> | undefined): string {
  const c = counts || {};
  const ok = c.ok || 0;
  const bad = Object.entries(c)
    .filter(([k]) => k !== 'ok')
    .reduce((n, [, v]) => n + (v || 0), 0);
  if (!ok && !bad)
    return i18nT('settings.library.videoFolders.stream.nothing', {
      defaultValue: 'Nothing found yet.',
    });
  const parts = [
    i18nT('settings.library.videoFolders.stream.titlesPlay', {
      count: ok,
      defaultValue_one: '{{count}} title plays from a stream',
      defaultValue_other: '{{count}} titles play from a stream',
    }),
  ];
  if (bad)
    parts.push(
      i18nT('settings.library.videoFolders.stream.cantPlay', {
        count: bad,
        defaultValue: "{{count}} can't play yet",
      }),
    );
  return `${parts.join(', ')}.`;
}

/** .strm files and links to a streaming mount, read never written */
function StreamFolders() {
  const { t } = useTranslation();
  // loaded with the rest of the page, the first time it's shown
  const { loads } = useVideoDownloads();
  const [rows, setRows] = useState<string[]>([]);
  const [report, setReport] = useState<StreamReport | null>(null);
  const [busy, setBusy] = useState(false);
  const rowsRef = useRef<string[]>([]);
  rowsRef.current = rows;

  useEffect(() => {
    if (!loads) return;
    let live = true;
    void (async () => {
      try {
        const r = await fetch(STREAM_URL, { headers: { Accept: 'application/json' } });
        const d = r.ok ? ((await r.json()) as StreamReport) : null;
        if (!live || !d) return;
        setRows(d.paths || []);
        setReport(d);
      } catch {
        // the card stays empty, the rest of the page works
      }
    })();
    return () => {
      live = false;
    };
  }, [loads]);

  async function save(next: string[]) {
    setBusy(true);
    try {
      const r = await fetch(STREAM_URL, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ paths: next }),
      });
      const d = (await r.json()) as StreamReport & { error?: string };
      if (!r.ok)
        throw new Error(
          d.error ||
            t('settings.library.videoFolders.error.saveStreamFolders', {
              defaultValue: 'Could not save the stream folders',
            }),
        );
      setRows(d.paths || []);
      setReport(d);
    } catch (err) {
      shell().showToast?.(err instanceof Error ? err.message : String(err), 'error');
    } finally {
      setBusy(false);
    }
  }

  async function rescan() {
    setBusy(true);
    try {
      const r = await fetch(`${STREAM_URL}/scan`, { method: 'POST' });
      const d = (await r.json()) as StreamReport & { error?: string };
      if (!r.ok)
        throw new Error(
          d.error ||
            t('settings.library.videoFolders.error.scanFailed', {
              defaultValue: 'The scan failed',
            }),
        );
      setReport(d);
    } catch (err) {
      shell().showToast?.(err instanceof Error ? err.message : String(err), 'error');
    } finally {
      setBusy(false);
    }
  }

  const commitAll = useCommit<HTMLDivElement>(() => void save(rowsRef.current));
  const problems = report?.problems || [];
  return (
    <>
      <FolderRows
        id="video-stream-paths"
        listAttrs={{ 'data-video-stream-paths': '' }}
        listRef={commitAll}
        rows={rows}
        onRows={setRows}
        onRemove={(next) => void save(next)}
        onAdd={setRows}
        placeholder="/mnt/streams"
        itemLabel={t('settings.library.videoFolders.stream.folderLabel', {
          defaultValue: 'Stream folder',
        })}
        check={checkAttrs(
          'video',
          t('settings.library.videoFolders.stream.folderLabel', { defaultValue: 'Stream folder' }),
          'existing',
        )}
        addAttrs={{ 'data-video-add-path': 'stream' }}
      />
      <div className={s.cardPad}>
        <p className={s.cardFoot} data-stream-summary="">
          {streamSummary(report?.counts)}
        </p>
        {problems.length ? (
          <ul
            className={s.cardFoot}
            aria-label={t('settings.library.videoFolders.stream.badAria', {
              defaultValue: "Streams that can't play",
            })}
          >
            {problems.slice(0, 20).map((p) => (
              <li key={p.path} title={p.path}>
                {p.title || p.path.split(/[\\/]/).pop()}: {p.error || p.state}
              </li>
            ))}
          </ul>
        ) : null}
        <button
          type="button"
          className="test-button"
          disabled={busy || !rows.length}
          onClick={() => void rescan()}
        >
          {busy
            ? t('settings.library.videoFolders.stream.reading', { defaultValue: 'Reading…' })
            : t('settings.library.videoFolders.stream.readAgain', {
                defaultValue: 'Read them again',
              })}
        </button>
      </div>
    </>
  );
}

// ── more libraries (#2029) ──

const LIBS_URL = '/api/video/libraries/folders';
/** [value, label] with the label read in the current language when shown */
function optionPair(value: string, label: () => string): [string, string] {
  const pair: [string, string] = [value, ''];
  Object.defineProperty(pair, 1, { get: label, enumerable: true });
  return pair;
}

const LIB_KIND: Record<string, string> = {
  get movie() {
    return i18nT('settings.library.videoFolders.folders.kindMovies', { defaultValue: 'Movies' });
  },
  get show() {
    return i18nT('settings.library.videoFolders.folders.kindTv', { defaultValue: 'TV' });
  },
};
const LIB_SOURCES: Array<[string, string]> = [
  ['soulseek', 'Soulseek'],
  ['usenet', 'Usenet'],
  optionPair('torrent', () =>
    i18nT('settings.library.videoFolders.more.sourceTorrent', { defaultValue: 'Torrent' }),
  ),
  ['extto', 'EXT.to'],
  optionPair('friend', () =>
    i18nT('settings.library.videoFolders.more.sourceFriendServers', {
      defaultValue: 'Friend servers',
    }),
  ),
];

interface Library {
  id?: number | string;
  kind?: string;
  name?: string;
  builtin?: string;
  enabled?: boolean;
  usable?: boolean;
  is_default?: boolean;
  path?: string;
  rules?: { genres?: string[]; keywords?: string[] };
  quality_profile_id?: number;
  options?: {
    sources?: string[];
    indexer_ids?: number[];
    torrent_category?: string;
    usenet_category?: string;
    auto_search?: boolean;
    upgrades?: boolean;
    chapter_thumbs?: boolean;
    markers?: boolean;
    markers_recaps?: boolean;
    markers_write?: boolean;
    /** #2466: its own templates; one left out uses Settings > Naming's */
    naming?: {
      movie_template?: string;
      episode_template?: string;
      anime_episode_template?: string;
    };
  };
}
interface Indexer {
  id: number;
  name: string;
  protocol: string;
}

/** the Prowlarr indexers, asked for the first time a library's box opens.
 *  one lookup for every card: a card drawn again while the answer was on its
 *  way missed it, and said Loading… for good */
interface IndexerLookup {
  state: 'idle' | 'loading' | 'done' | 'failed';
  list: Indexer[];
}
const NOT_ASKED: IndexerLookup = { state: 'idle', list: [] };
let lookup = NOT_ASKED;
const indexerListeners = new Set<() => void>();
function setLookup(next: IndexerLookup) {
  lookup = next;
  for (const l of indexerListeners) l();
}
function subscribeIndexers(listener: () => void) {
  indexerListeners.add(listener);
  return () => {
    indexerListeners.delete(listener);
  };
}
/** for tests: ask Prowlarr again */
export function resetLibraryIndexers() {
  setLookup(NOT_ASKED);
}
function loadIndexers() {
  // one that failed is asked again the next time a box opens
  if (lookup.state === 'loading' || lookup.state === 'done') return;
  setLookup({ state: 'loading', list: [] });
  fetch('/api/prowlarr/indexers', { headers: { Accept: 'application/json' } })
    .then((r) => {
      if (!r.ok) throw new Error(`indexers: ${r.status}`);
      return r.json();
    })
    .then(
      (
        d: {
          success?: boolean;
          indexers?: Array<{ id: number; name?: string; protocol?: string }>;
        } | null,
      ) => {
        setLookup({
          state: 'done',
          list: ((d && d.success && d.indexers) || []).map((i) => ({
            id: Number(i.id),
            name:
              i.name ||
              i18nT('settings.library.videoFolders.lookup.indexerFallback', {
                id: i.id,
                defaultValue: 'Indexer {{id}}',
              }),
            protocol: i.protocol || '',
          })),
        });
      },
    )
    .catch(() => setLookup({ state: 'failed', list: [] }));
}

const terms = (list?: string[]) => (list || []).join(', ');
const splitTerms = (v: string) =>
  v
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean);

/** a field of a library card: the parts' look, its own class for the hooks */
function LibInput({
  className,
  ...rest
}: { className: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <span className={`${s.field} ${s.fieldFull}`}>
      <input type="text" {...rest} className={`${s.input} ${className}`} />
    </span>
  );
}

function LibSelect({
  className,
  children,
  ...rest
}: { className: string; children: ReactNode } & React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <span className={`${s.field} ${s.fieldSelect}`}>
      <select {...rest} className={`${s.select} ${className}`}>
        {children}
      </select>
    </span>
  );
}

function LibraryRow({
  lib,
  profiles,
  reload,
  cancelNew,
}: {
  lib: Library;
  profiles: Array<{ id: number; name: string }>;
  /** reload the list; `drawAgain` is this card, whose fields show what the server has */
  reload: (drawAgain?: string) => void;
  cancelNew: () => void;
}) {
  const { t } = useTranslation();
  const row = useRef<HTMLDivElement>(null);
  const isNew = !lib.id;
  const builtin = lib.builtin;
  const rules = lib.rules || {};
  const options = lib.options || {};
  const [open, setOpen] = useState(isNew);
  const bodyId = useId();
  const [order, setOrder] = useState<string[]>(options.sources || []);
  // the folder is the one field drawn by the parts' PathField (its check
  // line): it keeps what is typed here, as the others keep theirs
  const [path, setPath] = useState(lib.path || '');
  const [kind, setKind] = useState(lib.kind || 'movie');
  const indexers = useSyncExternalStore(subscribeIndexers, () => lookup);
  const idxIds = options.indexer_ids || [];

  // the anime libraries: by the show's type, never a rule, never the default
  const anime = builtin === 'anime' || builtin === 'anime4k';
  const state =
    (builtin === '4k' || builtin === 'anime4k') && !lib.enabled
      ? t('settings.library.videoFolders.more.stateOff', {
          defaultValue: 'Off: switch it on above',
        })
      : !lib.usable
        ? lib.enabled
          ? t('settings.library.videoFolders.more.stateNoFolder', { defaultValue: 'No folder yet' })
          : t('settings.library.videoFolders.more.stateSwitchedOff', {
              defaultValue: 'Switched off',
            })
        : lib.is_default
          ? lib.kind === 'movie'
            ? t('settings.library.videoFolders.more.defaultForMovies', {
                defaultValue: 'Default for new movies',
              })
            : t('settings.library.videoFolders.more.defaultForShows', {
                defaultValue: 'Default for new shows',
              })
          : '';

  /** settings.js libraryBody: what the card says now */
  function body() {
    const r = row.current!;
    const val = (sel: string) => (r.querySelector<HTMLInputElement>(sel)?.value || '').trim();
    const out: Record<string, unknown> = {
      name: val('.video-library-name'),
      rules: {
        genres: splitTerms(val('.video-library-genres')),
        keywords: splitTerms(val('.video-library-keywords')),
      },
      quality_profile_id: parseInt(val('.video-library-profile'), 10) || 0,
      sources: order,
      torrent_category: val('.video-library-tcat'),
      usenet_category: val('.video-library-ucat'),
    };
    const auto = r.querySelector<HTMLInputElement>('.video-library-auto');
    const upg = r.querySelector<HTMLInputElement>('.video-library-upgrades');
    const chap = r.querySelector<HTMLInputElement>('.video-library-chapters');
    if (auto) out.auto_search = auto.checked;
    if (upg) out.upgrades = upg.checked;
    if (chap) out.chapter_thumbs = chap.checked;
    const mk = r.querySelector<HTMLInputElement>('.video-library-markers');
    const mkRecaps = r.querySelector<HTMLInputElement>('.video-library-markers-recaps');
    const mkWrite = r.querySelector<HTMLInputElement>('.video-library-markers-write');
    if (mk) out.markers = mk.checked;
    if (mkRecaps) out.markers_recaps = mkRecaps.checked;
    if (mkWrite) out.markers_write = mkWrite.checked;
    // the indexers: what's ticked once the list loaded, else what it had
    out.indexer_ids = r.querySelector('.video-library-idx')
      ? [...r.querySelectorAll<HTMLInputElement>('.video-library-idx:checked')].map((c) =>
          Number(c.value),
        )
      : idxIds;
    if (!builtin) {
      out.path = val('.video-library-path');
      const on = r.querySelector<HTMLInputElement>('.video-library-enabled');
      out.enabled = on ? on.checked : true;
    }
    const pick = r.querySelector<HTMLSelectElement>('.video-library-kind-pick');
    if (pick) out.kind = pick.value;
    out.naming = {
      movie_template: val('.video-library-naming-movie'),
      episode_template: val('.video-library-naming-episode'),
      anime_episode_template: val('.video-library-naming-anime'),
    };
    return out;
  }

  async function request(url: string, method: string, payload: unknown, done: string) {
    try {
      const r = await fetch(url, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: payload ? JSON.stringify(payload) : undefined,
      });
      const j = (await r.json()) as { success?: boolean; error?: string };
      if (!r.ok || j.success === false) {
        toast(
          j?.error ||
            t('settings.library.videoFolders.error.saveLibrary', {
              defaultValue: 'Could not save the library',
            }),
          'error',
        );
        return;
      }
      toast(done, 'success');
      reload(str(lib.id));
      window.dispatchEvent(new CustomEvent('ss:video-libraries-changed'));
    } catch {
      toast(
        t('settings.library.videoFolders.error.saveLibrary', {
          defaultValue: 'Could not save the library',
        }),
        'error',
      );
    }
  }

  async function act(action: string) {
    if (action === 'save') {
      const payload = body();
      if (lib.id)
        return request(
          `${LIBS_URL}/${lib.id}`,
          'PUT',
          payload,
          t('settings.library.videoFolders.toast.librarySaved', { defaultValue: 'Library saved' }),
        );
      return request(
        LIBS_URL,
        'POST',
        payload,
        t('settings.library.videoFolders.toast.libraryAdded', { defaultValue: 'Library added' }),
      );
    }
    if (action === 'default')
      return request(
        `${LIBS_URL}/${lib.id}/default`,
        'POST',
        null,
        t('settings.library.videoFolders.toast.defaultChanged', {
          defaultValue: 'Default library changed',
        }),
      );
    if (!lib.id) return cancelNew();
    const name =
      row.current?.querySelector<HTMLInputElement>('.video-library-name')?.value ||
      t('settings.library.videoFolders.more.thisLibrary', { defaultValue: 'this library' });
    const go = () =>
      void request(
        `${LIBS_URL}/${lib.id}`,
        'DELETE',
        null,
        t('settings.library.videoFolders.toast.libraryRemoved', {
          defaultValue: 'Library removed',
        }),
      );
    const confirm = shell().showConfirmDialog;
    // without the shell the folder and files stay anyway, so it just goes
    if (!confirm) return go();
    const ok = await confirm({
      title: t('settings.library.videoFolders.confirm.removeTitle', {
        name,
        defaultValue: 'Remove {{name}}?',
      }),
      message: t('settings.library.videoFolders.confirm.removeMessage', {
        name,
        defaultValue:
          'Titles picked for {{name}} go back to the rules and the default. Its folder and files stay where they are.',
      }),
      confirmText: t('settings.library.videoFolders.more.remove', { defaultValue: 'Remove' }),
      cancelText: t('settings.library.videoFolders.confirm.keepIt', { defaultValue: 'Keep it' }),
      destructive: true,
    });
    if (ok) go();
  }

  const libName =
    lib.name || t('settings.library.videoFolders.more.newLibraryName', { defaultValue: 'New' });
  const ariaName =
    lib.name ||
    t('settings.library.videoFolders.more.theNewLibrary', { defaultValue: 'the new library' });
  const picked = idxIds.length
    ? t('settings.library.videoFolders.lookup.pickedCount', {
        count: idxIds.length,
        defaultValue: '{{count}} picked',
      })
    : t('settings.library.videoFolders.lookup.everyOne', { defaultValue: 'every one' });
  return (
    <div
      className="video-library-row"
      data-library-id={str(lib.id)}
      data-kind={lib.kind || 'movie'}
      data-builtin={builtin || undefined}
      ref={row}
    >
      <div className={`video-library-head ${s.libHead}`}>
        <LibInput
          className="video-library-name"
          defaultValue={lib.name || ''}
          placeholder={t('settings.library.videoFolders.more.namePlaceholder', {
            defaultValue: 'Library name, like Stand-Up',
          })}
          aria-label={t('settings.library.videoFolders.more.nameLabel', {
            defaultValue: 'Library name',
          })}
          maxLength={80}
        />
        {isNew ? (
          <LibSelect
            className="video-library-kind-pick"
            aria-label={t('settings.library.videoFolders.more.kindAria', {
              defaultValue: 'What the library holds',
            })}
            defaultValue="movie"
            onChange={(event) => setKind(event.target.value)}
          >
            <option value="movie">
              {t('settings.library.videoFolders.folders.kindMovies', { defaultValue: 'Movies' })}
            </option>
            <option value="show">
              {t('settings.library.videoFolders.folders.kindTv', { defaultValue: 'TV' })}
            </option>
          </LibSelect>
        ) : (
          <Tag>
            <span className="video-library-kind">{LIB_KIND[lib.kind || ''] || lib.kind}</span>
          </Tag>
        )}
        {state ? (
          <StatusWords tone={lib.is_default && lib.usable ? 'ok' : lib.usable ? 'idle' : 'warn'}>
            <span
              className={
                lib.is_default && lib.usable
                  ? 'video-library-state is-default'
                  : 'video-library-state'
              }
            >
              {state}
            </span>
          </StatusWords>
        ) : null}
        <Btn
          kind="ghost"
          small
          icon={open ? 'up' : 'down'}
          aria-expanded={open}
          aria-controls={bodyId}
          aria-label={
            open
              ? t('settings.library.videoFolders.more.ariaClose', {
                  name: ariaName,
                  defaultValue: 'Close {{name}}',
                })
              : t('settings.library.videoFolders.more.ariaOpen', {
                  name: ariaName,
                  defaultValue: 'Open {{name}}',
                })
          }
          onClick={() => setOpen((o) => !o)}
        >
          {open
            ? t('settings.library.videoFolders.more.close', { defaultValue: 'Close' })
            : t('settings.library.videoFolders.more.edit', { defaultValue: 'Edit' })}
        </Btn>
      </div>
      {builtin ? (
        <div className="video-library-known">
          {lib.path ||
            t('settings.library.videoFolders.more.noFolderSet', {
              defaultValue: 'No folder set',
            })}{' '}
          <span>
            {t('settings.library.videoFolders.more.folderInLibraries', {
              defaultValue: '(its folder is set in Libraries)',
            })}
          </span>
        </div>
      ) : null}
      <div className={s.libBody} id={bodyId} hidden={!open}>
        {!isNew ? (
          <div className={s.dlLibCrossLink}>
            <span>
              {t('settings.library.videoFolders.more.crossLinkLead', {
                defaultValue:
                  'Download clients, save paths, and effective download summary are managed in',
              })}{' '}
              <strong>
                {t('settings.library.videoFolders.more.crossLinkBold', {
                  defaultValue: 'Downloads → Library Downloads',
                })}
              </strong>{' '}
              {t('settings.library.videoFolders.more.crossLinkTail', {
                defaultValue: '(same underlying settings).',
              })}
            </span>
            <Btn small kind="ghost" onClick={() => nav.go('downloads', 'libraries')}>
              {t('settings.library.videoFolders.more.openLibraryDownloads', {
                defaultValue: 'Open Library Downloads',
              })}
            </Btn>
          </div>
        ) : null}
        {builtin ? null : (
          <label className={s.libField}>
            <span>
              {t('settings.library.videoFolders.more.folderLabel', { defaultValue: 'Folder' })}
            </span>
            <PathField
              value={path}
              onChange={setPath}
              placeholder="/media/stand-up"
              inputClass="video-library-path"
              inputProps={{
                'aria-label': t('settings.library.videoFolders.more.folderAria', {
                  defaultValue: 'Library folder',
                }),
                ...checkAttrs(
                  'video',
                  t('settings.library.videoFolders.more.libraryCheck', {
                    name: libName,
                    defaultValue: '{{name}} library',
                  }),
                ),
              }}
            />
          </label>
        )}
        <div className={s.libGrid}>
          {anime ? null : (
            <>
              <label className={s.libField}>
                <span>
                  {t('settings.library.videoFolders.more.genresLabel', {
                    defaultValue: 'Genres that send a title here',
                  })}
                </span>
                <LibInput
                  className="video-library-genres"
                  list="video-library-genre-list"
                  defaultValue={terms(rules.genres)}
                  placeholder={t('settings.library.videoFolders.more.genresPlaceholder', {
                    defaultValue: 'Genres, like Documentary, Family',
                  })}
                  aria-label={t('settings.library.videoFolders.more.genresLabel', {
                    defaultValue: 'Genres that send a title here',
                  })}
                />
              </label>
              <label className={s.libField}>
                <span>
                  {t('settings.library.videoFolders.more.keywordsLabel', {
                    defaultValue: 'Keywords that send a title here',
                  })}
                </span>
                <LibInput
                  className="video-library-keywords"
                  defaultValue={terms(rules.keywords)}
                  placeholder={t('settings.library.videoFolders.more.keywordsPlaceholder', {
                    defaultValue: 'Keywords, like stand-up',
                  })}
                  aria-label={t('settings.library.videoFolders.more.keywordsLabel', {
                    defaultValue: 'Keywords that send a title here',
                  })}
                />
              </label>
            </>
          )}
          <label className={s.libField}>
            <span>
              {t('settings.library.videoFolders.more.qualityProfile', {
                defaultValue: 'Quality profile',
              })}
            </span>
            <LibSelect
              className="video-library-profile"
              aria-label={t('settings.library.videoFolders.more.qualityProfileAria', {
                defaultValue: 'Quality profile for titles in this library',
              })}
              defaultValue={String(lib.quality_profile_id || 0)}
            >
              <option value="0">
                {lib.kind === 'show'
                  ? t('settings.library.videoFolders.more.defaultForShows', {
                      defaultValue: 'Default for new shows',
                    })
                  : t('settings.library.videoFolders.more.defaultForMovies', {
                      defaultValue: 'Default for new movies',
                    })}
              </option>
              {profiles
                .filter((p) => p.id)
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
            </LibSelect>
          </label>
          <div
            className={s.libField}
            role="group"
            aria-label={t('settings.library.videoFolders.more.sourcesAria', {
              defaultValue: 'Download from, in order',
            })}
          >
            <span>
              {t('settings.library.videoFolders.more.sourcesLabel', {
                defaultValue: 'Download from, in the order picked',
              })}
            </span>
            <div className={s.libSources}>
              {LIB_SOURCES.map(([key, name]) => {
                const at = order.indexOf(key);
                return (
                  <button
                    key={key}
                    type="button"
                    className={
                      at >= 0
                        ? `video-library-src is-on ${s.chip} ${s.chipOn}`
                        : `video-library-src ${s.chip}`
                    }
                    data-library-src={key}
                    aria-pressed={at >= 0 ? 'true' : 'false'}
                    onClick={() =>
                      setOrder(at >= 0 ? order.filter((k) => k !== key) : [...order, key])
                    }
                  >
                    {at >= 0 ? `${at + 1} ` : ''}
                    {name}
                  </button>
                );
              })}
              <span className="video-library-hint">
                {order.length
                  ? ''
                  : t('settings.library.videoFolders.more.globalOrder', {
                      defaultValue: 'the global order',
                    })}
              </span>
            </div>
          </div>
          <label className={s.libField}>
            <span>
              {t('settings.library.videoFolders.more.torrentCategoryLabel', {
                defaultValue: 'Torrent client category or label',
              })}
            </span>
            <LibInput
              className="video-library-tcat"
              defaultValue={options.torrent_category || ''}
              placeholder={t('settings.library.videoFolders.more.torrentCategoryPlaceholder', {
                defaultValue: 'Torrent category / label',
              })}
              aria-label={t('settings.library.videoFolders.more.torrentCategoryLabel', {
                defaultValue: 'Torrent client category or label',
              })}
              maxLength={64}
            />
          </label>
          <label className={s.libField}>
            <span>
              {t('settings.library.videoFolders.more.usenetCategoryLabel', {
                defaultValue: 'Usenet client category',
              })}
            </span>
            <LibInput
              className="video-library-ucat"
              defaultValue={options.usenet_category || ''}
              placeholder={t('settings.library.videoFolders.more.usenetCategoryPlaceholder', {
                defaultValue: 'Usenet category',
              })}
              aria-label={t('settings.library.videoFolders.more.usenetCategoryLabel', {
                defaultValue: 'Usenet client category',
              })}
              maxLength={64}
            />
          </label>
        </div>
        <details
          className={`video-library-indexers ${s.libIndexers}`}
          data-library-idx-ids={idxIds.join(',')}
          onToggle={(event) => {
            if ((event.currentTarget as HTMLDetailsElement).open) loadIndexers();
          }}
        >
          <summary>
            {t('settings.library.videoFolders.lookup.indexersSummary', {
              picked,
              defaultValue: 'Indexers: {{picked}}',
            })}
          </summary>
          <div className="video-library-idx-list">
            {indexers.state === 'idle' || indexers.state === 'loading' ? (
              <em className="video-library-hint">
                {t('settings.library.videoFolders.lookup.loading', { defaultValue: 'Loading…' })}
              </em>
            ) : indexers.state === 'failed' ? (
              <em className="video-library-hint">
                {t('settings.library.videoFolders.lookup.failed', {
                  defaultValue: "Couldn't load the indexers. Close and open this to try again.",
                })}
              </em>
            ) : !indexers.list.length ? (
              <em className="video-library-hint">
                {t('settings.library.videoFolders.lookup.none', {
                  defaultValue: 'No Prowlarr indexers (Downloads, Sources, Indexers).',
                })}
              </em>
            ) : (
              indexers.list.map((i) => (
                <label key={i.id} className={s.libCheck}>
                  <input
                    type="checkbox"
                    className="video-library-idx"
                    value={i.id}
                    defaultChecked={idxIds.includes(i.id)}
                  />{' '}
                  {i.name}
                  {i.protocol ? (
                    <>
                      {' '}
                      <span className="video-library-hint">{i.protocol}</span>
                    </>
                  ) : null}
                </label>
              ))
            )}
          </div>
        </details>
        <div className={s.libChecks}>
          <label className={s.libCheck}>
            <Switch
              aria-label={t('settings.library.videoFolders.more.autoSearchLabel', {
                defaultValue: 'Search automatically',
              })}
              className="video-library-auto"
              defaultChecked={options.auto_search !== false}
            />
            <span>
              {t('settings.library.videoFolders.more.autoSearchLabel', {
                defaultValue: 'Search automatically',
              })}
              <small>
                {t('settings.library.videoFolders.more.autoSearchHint', {
                  defaultValue:
                    'The wishlist and RSS sync hunt its titles; off, only when you search',
                })}
              </small>
            </span>
          </label>
          <label className={s.libCheck}>
            <Switch
              aria-label={t('settings.library.videoFolders.more.upgradeLabel', {
                defaultValue: 'Upgrade what you have',
              })}
              className="video-library-upgrades"
              defaultChecked={options.upgrades !== false}
            />
            <span>
              {t('settings.library.videoFolders.more.upgradeLabel', {
                defaultValue: 'Upgrade what you have',
              })}
              <small>
                {t('settings.library.videoFolders.more.upgradeHint', {
                  defaultValue: "Titles you have keep upgrading toward their profile's cutoff",
                })}
              </small>
            </span>
          </label>
          <label className={s.libCheck}>
            <Switch
              aria-label={t('settings.library.videoFolders.more.chapterPicturesLabel', {
                defaultValue: 'Chapter pictures',
              })}
              className="video-library-chapters"
              defaultChecked={options.chapter_thumbs !== false}
            />
            <span>
              {t('settings.library.videoFolders.more.chapterPicturesLabel', {
                defaultValue: 'Chapter pictures',
              })}
              <small>
                {t('settings.library.videoFolders.more.chapterPicturesHint', {
                  defaultValue:
                    'A picture for every chapter, made in the background while nobody is watching',
                })}
              </small>
            </span>
          </label>
          <label className={s.libCheck}>
            <Switch
              aria-label={t('settings.library.videoFolders.more.markersLabel', {
                defaultValue: 'Find intros and credits',
              })}
              className="video-library-markers"
              defaultChecked={options.markers !== false}
            />
            <span>
              {t('settings.library.videoFolders.more.markersLabel', {
                defaultValue: 'Find intros and credits',
              })}
              <small>
                {t('settings.library.videoFolders.more.markersHint', {
                  defaultValue:
                    'For the skip buttons. Runs in the background when nobody is watching',
                })}
              </small>
            </span>
          </label>
          <label className={s.libCheck}>
            <Switch
              aria-label={t('settings.library.videoFolders.more.recapsLabel', {
                defaultValue: 'Find recaps too',
              })}
              className="video-library-markers-recaps"
              defaultChecked={options.markers_recaps === true}
            />
            <span>
              {t('settings.library.videoFolders.more.recapsLabel', {
                defaultValue: 'Find recaps too',
              })}
              <small>
                {t('settings.library.videoFolders.more.recapsHint', {
                  defaultValue: 'Listens to each previous episode in full once, so it takes longer',
                })}
              </small>
            </span>
          </label>
          <label className={s.libCheck}>
            <Switch
              aria-label={t('settings.library.videoFolders.more.markersWriteLabel', {
                defaultValue: 'Save skip markers beside the videos',
              })}
              className="video-library-markers-write"
              defaultChecked={options.markers_write ?? Boolean(isNew)}
            />
            <span>
              {t('settings.library.videoFolders.more.markersWriteLabel', {
                defaultValue: 'Save skip markers beside the videos',
              })}
              <small>
                {t('settings.library.videoFolders.more.markersWriteHint', {
                  defaultValue:
                    'A small .edl file next to each one, so Kodi skips them too. The videos are never changed',
                })}
              </small>
            </span>
          </label>
          {builtin ? null : (
            <label className={s.libCheck}>
              <Switch
                aria-label={t('settings.library.videoFolders.more.enabledLabel', {
                  defaultValue: 'Switched on',
                })}
                className="video-library-enabled"
                defaultChecked={lib.enabled !== false}
              />
              <span>
                {t('settings.library.videoFolders.more.enabledLabel', {
                  defaultValue: 'Switched on',
                })}
              </span>
            </label>
          )}
        </div>
        <LibraryNaming
          id={`video-library-${lib.id || 'new'}-naming`}
          kind={kind}
          naming={options.naming || {}}
        />
        <div className={`video-library-actions ${s.libActions}`}>
          <Btn kind="primary" small data-library-action="save" onClick={() => void act('save')}>
            {isNew
              ? t('settings.library.videoFolders.more.add', { defaultValue: 'Add' })
              : t('common.action.save', { defaultValue: 'Save' })}
          </Btn>
          {!isNew && lib.usable && !lib.is_default && !anime ? (
            <Btn small data-library-action="default" onClick={() => void act('default')}>
              {t('settings.library.videoFolders.more.makeDefault', {
                defaultValue: 'Make default',
              })}
            </Btn>
          ) : null}
          {isNew || !builtin ? (
            <Btn
              kind={isNew ? 'ghost' : 'danger'}
              small
              data-library-action="remove"
              onClick={() => void act('remove')}
            >
              {isNew
                ? t('common.action.cancel', { defaultValue: 'Cancel' })
                : t('settings.library.videoFolders.more.remove', { defaultValue: 'Remove' })}
            </Btn>
          ) : null}
        </div>
      </div>
    </div>
  );
}

/**
 * #2466: the library's own naming templates. Empty uses the one in Settings >
 * Naming (shown as the placeholder); the example under each is what a file
 * in this library is named, by the same rule the server uses: an anime show
 * takes the library's anime template, else Settings' anime one, else the
 * library's episode template.
 */
export function LibraryNaming({
  id,
  kind,
  naming,
}: {
  /** the fields' id prefix, unique per library card */
  id: string;
  kind: string;
  naming: { movie_template?: string; episode_template?: string; anime_episode_template?: string };
}) {
  const { t } = useTranslation();
  const { form, loads } = useVideoOrganization();
  const [movie, setMovie] = useState(naming.movie_template || '');
  const [episode, setEpisode] = useState(naming.episode_template || '');
  const [anime, setAnime] = useState(naming.anime_episode_template || '');
  const colons = String(form.colon_replacement || 'delete');
  const global = (key: string) => String(form[key] || '');
  const show = (tmpl: string, eg: Record<string, string>) =>
    loads && tmpl ? renderTemplate(tmpl, withResolutionLabel(eg, form), colons) + '.mkv' : '';
  const own = Boolean(kind === 'movie' ? movie : episode || anime);
  const field = (
    cls: string,
    label: string,
    value: string,
    set: (v: string) => void,
    placeholder: string,
    example: string,
  ) => (
    <label className={s.libField}>
      <span>{label}</span>
      <LibInput
        id={`${id}-${cls.replace('video-library-naming-', '')}`}
        className={cls}
        value={value}
        onChange={(event) => set(event.target.value)}
        placeholder={t('settings.library.videoFolders.more.namingPlaceholder', {
          defaultValue: 'Uses the template in Settings, Naming',
        })}
        title={
          placeholder
            ? t('settings.library.videoFolders.more.namingTitle', {
                template: placeholder,
                defaultValue: 'In Settings, Naming: {{template}}',
              })
            : undefined
        }
        aria-label={label}
        maxLength={500}
        spellCheck={false}
      />
      {example ? (
        <small className={`video-library-naming-eg ${s.libNamingEg}`}>{example}</small>
      ) : null}
    </label>
  );
  return (
    <details className={`video-library-naming ${s.libIndexers}`} open={own || undefined}>
      <summary>
        {own
          ? t('settings.library.videoFolders.more.namingOwn', { defaultValue: 'Naming: its own' })
          : t('settings.library.videoFolders.more.namingGlobal', {
              defaultValue: 'Naming: the templates in Settings > Naming',
            })}
      </summary>
      <div className={s.libGrid}>
        {kind === 'movie'
          ? field(
              'video-library-naming-movie',
              t('settings.library.videoFolders.more.movieTemplate', {
                defaultValue: 'Movie template',
              }),
              movie,
              setMovie,
              global('movie_template'),
              show(movie || global('movie_template'), MOVIE_EG),
            )
          : [
              field(
                'video-library-naming-episode',
                t('settings.library.videoFolders.more.episodeTemplate', {
                  defaultValue: 'Episode template',
                }),
                episode,
                setEpisode,
                global('episode_template'),
                show(episode || global('episode_template'), EPISODE_EG),
              ),
              field(
                'video-library-naming-anime',
                t('settings.library.videoFolders.more.animeEpisodeTemplate', {
                  defaultValue: 'Anime episode template',
                }),
                anime,
                setAnime,
                global('anime_episode_template') || episode || global('episode_template'),
                show(
                  anime ||
                    global('anime_episode_template') ||
                    episode ||
                    global('episode_template'),
                  ANIME_EG,
                ),
              ),
            ].map((el, i) => <span key={i}>{el}</span>)}
      </div>
    </details>
  );
}

function VideoLibraries({ loads }: { loads: number }) {
  const { t } = useTranslation();
  const [list, setList] = useState<Library[] | null>(null);
  const [genres, setGenres] = useState<string[]>([]);
  const [profiles, setProfiles] = useState<Array<{ id: number; name: string }>>([]);
  const [adding, setAdding] = useState(false);
  // the cards drawn again after a load: only the one that was acted on
  // (and a new one, which comes back with an id)
  const [drawn, setDrawn] = useState<Record<string, number>>({});
  const [added, setAdded] = useState(0);
  // a fresh load (the settings loaded again, Retry) draws every card again,
  // with the list it brought: in the same render, so no card is drawn twice
  const [generation, setGeneration] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);

  async function load(drawAgain?: string) {
    const get = (url: string) =>
      fetch(url, { headers: { Accept: 'application/json' } })
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null);
    const [libs, qp] = (await Promise.all([
      get(LIBS_URL),
      get('/api/video/downloads/quality/profiles'),
    ])) as [
      { libraries?: Library[]; genres?: string[] } | null,
      { profiles?: Array<{ id: number; name: string }> } | null,
    ];
    setProfiles((qp && qp.profiles) || []);
    if (libs && libs.libraries) {
      setList(libs.libraries);
      setGenres(libs.genres || []);
      if (drawAgain === undefined) setGeneration((n) => n + 1);
      else if (drawAgain === '') {
        // the new card was saved: it comes back with an id
        setAdding(false);
        setAdded((n) => n + 1);
      } else if (drawAgain) setDrawn((d) => ({ ...d, [drawAgain]: (d[drawAgain] ?? 0) + 1 }));
      refreshChecks('video');
    }
  }

  useEffect(() => {
    if (loads) void load();
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps

  // a library saved from another page (Quality's New anime use): only its
  // card is drawn again, so what is typed into another card stays
  useEffect(() => {
    const saved = (e: Event) => {
      const id = (e as CustomEvent<{ id?: number }>).detail?.id;
      if (id) void load(str(id));
    };
    document.addEventListener('soulsync:video-library-saved', saved);
    return () => document.removeEventListener('soulsync:video-library-saved', saved);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!adding) return;
    listRef.current
      ?.querySelector<HTMLInputElement>(
        '.video-library-row[data-library-id=""] .video-library-name',
      )
      ?.focus();
    refreshChecks('video');
  }, [adding]);

  return (
    <>
      <div id="video-libraries-list" className={`video-libraries ${s.libList}`} ref={listRef}>
        {(list || []).map((lib) => (
          <LibraryRow
            key={`${lib.id}-${generation}-${drawn[str(lib.id)] ?? 0}`}
            lib={lib}
            profiles={profiles}
            reload={(drawAgain) => void load(drawAgain)}
            cancelNew={() => setAdding(false)}
          />
        ))}
        {adding ? (
          <LibraryRow
            key={`new-${added}`}
            lib={{ kind: 'movie', enabled: true }}
            profiles={profiles}
            reload={(drawAgain) => void load(drawAgain)}
            cancelNew={() => setAdding(false)}
          />
        ) : null}
      </div>
      <datalist id="video-library-genre-list">
        {genres.map((g) => (
          <option key={g} value={g} />
        ))}
      </datalist>
      <div>
        <Btn small icon="plus" id="video-library-add" onClick={() => setAdding(true)}>
          {t('settings.library.videoFolders.more.addLibrary', { defaultValue: 'Add library' })}
        </Btn>
      </div>
    </>
  );
}

// ── your library's folders (the drive map) ──

const DRIVES_URL = '/api/video/libraries/drives';
const KIND_LABEL: Record<string, string> = {
  get movie() {
    return i18nT('settings.library.videoFolders.folders.kindMovies', { defaultValue: 'Movies' });
  },
  get episode() {
    return i18nT('settings.library.videoFolders.folders.kindTv', { defaultValue: 'TV' });
  },
};

interface Drive {
  server: string;
  kind?: string;
  library?: string;
  files?: number;
  auto?: boolean;
  local?: string;
  role?: string;
  /** where it likely is, by the pattern the saved folders follow, checked
   *  against the library's own files; offered, never saved by itself */
  suggest?: { local: string; message?: string };
}
type DriveStatus = { text: string; tone: 'ok' | 'bad' | 'idle' | 'busy' };

/** settings.js drivePrefix: one folder of a drive reached, where its
 *  neighbours are (never past the drive itself) */
export function drivePrefix(server: string, local: string) {
  const parts = String(server).split('/').filter(Boolean);
  const l = String(local).split(/[\\/]/);
  let n = 0;
  const keep = parts.length > 2 ? 2 : 1;
  while (
    n < parts.length - keep &&
    n < l.length - 1 &&
    parts[parts.length - 1 - n].toLowerCase() === String(l[l.length - 1 - n]).toLowerCase()
  )
    n++;
  if (!n) return null;
  const sep = local.includes('\\') ? '\\' : '/';
  return {
    server: `/${parts.slice(0, parts.length - n).join('/')}`,
    local: l.slice(0, l.length - n).join(sep),
    sep,
  };
}

/** drive checks two at a time. each one reads 40 files off the drive and can
 *  take seconds on a nas; fired all at once they held every connection the
 *  browser keeps to the server, and anything else clicked meanwhile (add a
 *  device) waited behind them */
const CHECKS_AT_ONCE = 2;
let checksRunning = 0;
const checkQueue: Array<() => void> = [];
export async function queuedCheck<T>(run: () => Promise<T>): Promise<T> {
  if (checksRunning >= CHECKS_AT_ONCE)
    await new Promise<void>((resolve) => checkQueue.push(resolve));
  checksRunning++;
  try {
    return await run();
  } finally {
    checksRunning--;
    checkQueue.shift()?.();
  }
}

function DriveMap({ loads }: { loads: number }) {
  const { t } = useTranslation();
  const [drives, setDrives] = useState<Drive[] | null>(null);
  const [local, setLocal] = useState<Record<string, string>>({});
  const [status, setStatus] = useState<Record<string, DriveStatus>>({});
  const timers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  const localNow = useRef(local);
  localNow.current = local;
  // found on their own (they read "Already reached") but not in the saved map
  const unsaved = (drives ?? []).filter((d) => d.auto && d.local).length;

  function render(folders: Drive[]) {
    // a drive's folders side by side, so filling one fills its neighbours
    const sorted = [...folders].sort((a, b) => String(a.server).localeCompare(String(b.server)));
    setDrives(sorted);
    const values: Record<string, string> = {};
    for (const d of sorted) if (!d.auto) values[d.server] = d.local || '';
    setLocal(values);
    localNow.current = values;
    setStatus({});
    for (const d of sorted) if (!d.auto) void check(d.server, sorted);
  }

  async function check(server: string, all: Drive[] = drives || []) {
    const value = (localNow.current[server] || '').trim();
    if (!value) {
      setStatus((st) => ({
        ...st,
        [server]: {
          text: t('settings.library.videoFolders.drives.notReachedYet', {
            defaultValue: 'Not reached yet: works the way it does today',
          }),
          tone: 'idle',
        },
      }));
      return;
    }
    setStatus((st) => ({
      ...st,
      [server]: {
        text: t('settings.library.videoFolders.drives.checking', { defaultValue: 'Checking…' }),
        tone: 'busy',
      },
    }));
    try {
      const res = await queuedCheck(async () => {
        if ((localNow.current[server] || '').trim() !== value) return null; // typed on while queued
        const r = await fetch(`${DRIVES_URL}/check`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ server, local: value }),
        });
        return (await r.json()) as { ok?: boolean; message?: string };
      });
      if (!res) return;
      if ((localNow.current[server] || '').trim() !== value) return; // typed on meanwhile
      setStatus((st) => ({
        ...st,
        [server]: {
          text:
            res.message ||
            (res.ok
              ? t('settings.library.videoFolders.drives.reached', { defaultValue: 'Reached' })
              : t('settings.library.videoFolders.drives.notReached', {
                  defaultValue: 'Not reached',
                })),
          tone: res.ok ? 'ok' : 'bad',
        },
      }));
      if (res.ok) fillSiblings(server, value, all);
    } catch {
      setStatus((st) => ({
        ...st,
        [server]: {
          text: t('settings.library.videoFolders.drives.checkFailed', {
            defaultValue: 'The check failed',
          }),
          tone: 'bad',
        },
      }));
    }
  }

  /** one folder of a drive checked out: its neighbours are filled in and
   *  checked too, never over what was typed */
  function fillSiblings(server: string, value: string, all: Drive[]) {
    const pre = drivePrefix(server, value);
    if (!pre) return;
    for (const other of all) {
      if (other.auto || other.server === server || (localNow.current[other.server] || '').trim())
        continue;
      if (!other.server.startsWith(`${pre.server}/`)) continue;
      const filled =
        pre.local +
        pre.sep +
        other.server
          .slice(pre.server.length + 1)
          .split('/')
          .join(pre.sep);
      localNow.current = { ...localNow.current, [other.server]: filled };
      setLocal(localNow.current);
      void check(other.server, all);
    }
  }

  useEffect(() => {
    if (!loads) return;
    fetch(DRIVES_URL, { headers: { Accept: 'application/json' } })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { folders?: Drive[] } | null) => {
        if (d) render(d.folders || []);
      })
      .catch(() => {});
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Use this: the suggestion goes in its box and the folders are saved */
  function takeSuggestion(d: Drive) {
    if (!d.suggest) return;
    localNow.current = { ...localNow.current, [d.server]: d.suggest.local };
    setLocal(localNow.current);
    void save();
  }

  async function save() {
    if (!drives) return;
    const map = drives.map((d) => ({
      server: d.server,
      kind: d.kind || null,
      local: d.auto ? d.local || '' : (localNow.current[d.server] || '').trim(),
    }));
    try {
      const r = await fetch(DRIVES_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ map }),
      });
      const j = (await r.json()) as { error?: string; map?: unknown[]; folders?: Drive[] };
      if (!r.ok) {
        toast(
          j.error ||
            t('settings.library.videoFolders.error.saveFolders', {
              defaultValue: 'Could not save the folders',
            }),
          'error',
        );
        return;
      }
      toast(
        t('settings.library.videoFolders.toast.foldersSaved', {
          count: (j.map || []).length,
          defaultValue: 'Folders saved: {{count}} reached',
        }),
        'success',
      );
      render(j.folders || []);
    } catch {
      toast(
        t('settings.library.videoFolders.error.saveFolders', {
          defaultValue: 'Could not save the folders',
        }),
        'error',
      );
    }
  }

  return (
    <>
      <div id="video-drive-map" className={s.driveMap}>
        {drives === null ? null : !drives.length ? (
          <p className={s.listEmpty}>
            {t('settings.library.videoFolders.drives.empty', {
              defaultValue: 'No library folders yet: pick your libraries and scan first.',
            })}
          </p>
        ) : (
          drives.map((d) => {
            const meta = [
              d.library,
              KIND_LABEL[d.kind || ''] ||
                t('settings.library.videoFolders.drives.driveLabel', { defaultValue: 'Drive' }),
              d.files
                ? t('settings.library.videoFolders.drives.files', {
                    count: Number(d.files),
                    formatted: Number(d.files).toLocaleString(),
                    defaultValue: '{{formatted}} files',
                  })
                : t('settings.library.videoFolders.drives.noFiles', { defaultValue: 'no files' }),
            ]
              .filter(Boolean)
              .join(' · ');
            const head = (
              <div className={s.driveServer}>
                <code title={d.server}>{d.server}</code>
                <span>{meta}</span>
              </div>
            );
            if (d.auto) {
              const role =
                d.role ||
                t('settings.library.videoFolders.drives.alreadyReached', {
                  defaultValue: 'Already reached',
                });
              return (
                <div
                  key={d.server}
                  className={s.driveRow}
                  data-server={d.server}
                  data-kind={d.kind || ''}
                  data-local={d.local}
                  data-auto=""
                >
                  {head}
                  <div className={s.driveLocal}>
                    <div className={s.driveKnown}>{d.local}</div>
                    <StatusWords tone="idle">
                      {t('settings.library.videoFolders.drives.autoUnsaved', {
                        role,
                        defaultValue:
                          "{{role}} · not saved yet, so its files aren't sorted into libraries until you Save folders",
                      })}
                    </StatusWords>
                  </div>
                </div>
              );
            }
            // the example is the drive's own path on a share
            const parts = String(d.server).split('/').filter(Boolean);
            const example = `\\\\nas\\${(parts.length > 1 ? parts.slice(1) : parts).join('\\')}`;
            const st = status[d.server];
            return (
              <div
                key={d.server}
                className={s.driveRow}
                data-server={d.server}
                data-kind={d.kind || ''}
              >
                {head}
                <div className={s.driveLocal}>
                  <span className={`${s.field} ${s.fieldFull}`}>
                    <input
                      type="text"
                      className={`${s.input} ${s.inputMono} video-drive-local`}
                      value={local[d.server] || ''}
                      placeholder={t('settings.library.videoFolders.drives.localPlaceholder', {
                        example,
                        defaultValue: 'Where SoulSync reaches it, like {{example}}',
                      })}
                      aria-label={t('settings.library.videoFolders.drives.localAria', {
                        server: d.server,
                        defaultValue: 'Where SoulSync reaches {{server}}',
                      })}
                      onChange={(event) => {
                        const v = event.target.value;
                        localNow.current = { ...localNow.current, [d.server]: v };
                        setLocal(localNow.current);
                        clearTimeout(timers.current[d.server]);
                        timers.current[d.server] = setTimeout(() => void check(d.server), 600);
                      }}
                    />
                  </span>
                  <div className={s.check} data-tone={st?.tone} aria-live="polite">
                    {st?.text || ''}
                  </div>
                  {d.suggest && !(local[d.server] || '').trim() ? (
                    <div className={s.check} data-tone="idle" data-drive-suggest={d.suggest.local}>
                      {t('settings.library.videoFolders.drives.suggestLead', {
                        defaultValue: 'Looks like it is at',
                      })}{' '}
                      <code>{d.suggest.local}</code>
                      {d.suggest.message
                        ? t('settings.library.videoFolders.drives.suggestMessage', {
                            message: d.suggest.message,
                            defaultValue: ' ({{message}})',
                          })
                        : ''}
                      .{' '}
                      <Btn small onClick={() => takeSuggestion(d)}>
                        {t('settings.library.videoFolders.drives.useThis', {
                          defaultValue: 'Use this',
                        })}
                      </Btn>
                    </div>
                  ) : null}
                </div>
              </div>
            );
          })
        )}
      </div>
      <FieldLine wrap>
        <Btn small id="video-drive-map-save" onClick={() => void save()}>
          {t('settings.library.videoFolders.drives.saveFolders', { defaultValue: 'Save folders' })}
        </Btn>
        {unsaved ? (
          <span className={s.check} data-tone="idle" data-drive-unsaved={unsaved}>
            {t('settings.library.videoFolders.drives.unsaved', {
              count: unsaved,
              defaultValue_one: '1 folder SoulSync found on its own isn’t saved yet.',
              defaultValue_other: '{{count}} folders SoulSync found on its own aren’t saved yet.',
            })}
          </span>
        ) : null}
      </FieldLine>
    </>
  );
}

// ── the Docker lines ──

/** settings.js renderVideoCompose: every video folder set on the panel as
 *  the compose volume line it needs */
export function composeLines(paths: string[]) {
  const seen = new Set<string>();
  const lines = paths
    .map((p) => p.trim().replace(/[\\/]+$/, ''))
    .filter((p) => p && !seen.has(p) && (seen.add(p), true))
    .map(
      (p) =>
        `      - /path/on/your/machine/${p.split(/[\\/]/).filter(Boolean).pop() || 'folder'}:${p}`,
    );
  return lines.length
    ? `    volumes:\n${lines.join('\n')}`
    : i18nT('settings.library.videoFolders.compose.empty', {
        defaultValue: 'Set a folder above to see its line.',
      });
}

function Compose({ panel }: { panel: { current: HTMLElement | null } }) {
  const { t } = useTranslation();
  // redrawn with each change to the folders, so the lines read them
  useVideoDownloads();
  const [docker, setDocker] = useState(false);
  // empty until the first load, as the page had it
  const [lines, setLines] = useState('');
  useEffect(() => {
    void shell()
      .SoulSyncFolderCheck?.environment?.()
      .then((env) => setDocker(!!env?.docker));
  }, []);
  // the lines read the folders as they are on the panel, typed or not
  useLayoutEffect(() => {
    const el = panel.current;
    if (!el) return;
    const read = () =>
      setLines(
        composeLines(
          [...el.querySelectorAll<HTMLInputElement>('[data-folder-check="video"]')]
            .filter((input) => !input.closest('[data-folder-optional][hidden]'))
            .map((input) => input.value),
        ),
      );
    if (videoDownloads.get().loads) read();
    el.addEventListener('input', read);
    return () => el.removeEventListener('input', read);
  });
  return (
    <div data-video-compose="" hidden={!docker}>
      <SectionLabel
        title={t('settings.library.videoFolders.compose.title', { defaultValue: 'Docker volumes' })}
        hint={t('settings.library.videoFolders.compose.hint', {
          defaultValue: 'The compose lines for the folders set here',
        })}
        action={
          <Btn
            small
            icon="copy"
            id="video-compose-copy"
            onClick={() => {
              if (!navigator.clipboard)
                return toast(
                  t('settings.library.videoFolders.toast.selectLines', {
                    defaultValue: 'Select the lines and copy them',
                  }),
                  'info',
                );
              navigator.clipboard
                .writeText(lines)
                .then(() =>
                  toast(
                    t('settings.library.videoFolders.toast.composeCopied', {
                      defaultValue: 'Compose lines copied',
                    }),
                    'success',
                  ),
                )
                .catch(() =>
                  toast(
                    t('settings.library.videoFolders.toast.selectLines', {
                      defaultValue: 'Select the lines and copy them',
                    }),
                    'info',
                  ),
                );
            }}
          >
            {t('settings.library.videoFolders.compose.copy', { defaultValue: 'Copy lines' })}
          </Btn>
        }
      />
      <Card>
        <div className={s.cardPad}>
          <Pre id="video-compose-lines">{lines}</Pre>
        </div>
        <p className={s.cardFoot}>
          {t('settings.library.videoFolders.compose.note', {
            defaultValue:
              'In Docker every folder above is a path inside the container. Each needs a line in your compose file mapping a real folder to it, read-write so renames, upgrades and the recycle bin work. Swap the left side for the folder on your machine, then recreate the container.',
          })}
        </p>
      </Card>
    </div>
  );
}

// ── the import folder (#2129) ──

/** its own endpoint: the Import page reads and flips the same settings */
export const IMPORT_FOLDER_URL = '/api/video/import/folder/settings';

/** loadImportFolder / saveImportFolder: loaded with each load of the
 *  downloads config, saved (both fields, read off the page) when one changes */
function ImportFolder() {
  const { t } = useTranslation();
  const { loads } = useVideoDownloads();
  const [path, setPath] = useState('');
  const [auto, setAuto] = useState(false);
  // torrents added to the client by hand, in soulsync's categories (#2570)
  const [adopt, setAdopt] = useState(false);
  const [adoptLeft, setAdoptLeft] = useState<{ name: string; why: string }[]>([]);
  const [locked, setLocked] = useState(true);
  const pathEl = useRef<HTMLInputElement | null>(null);
  const autoEl = useRef<HTMLInputElement | null>(null);
  const adoptEl = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!loads) return;
    let live = true;
    void (async () => {
      try {
        const r = await fetch(IMPORT_FOLDER_URL, { headers: { Accept: 'application/json' } });
        const d = r.ok
          ? ((await r.json()) as {
              path?: string;
              auto?: boolean;
              adopt?: boolean;
              adopt_left?: { name: string; why: string }[];
            } | null)
          : null;
        if (!live || !d) return;
        setPath(d.path || '');
        setAuto(!!d.auto);
        setAdopt(!!d.adopt);
        setAdoptLeft(d.adopt_left || []);
        shell().SoulSyncFolderCheck?.refresh('video');
      } catch {
        // as before: a failed load leaves the fields as they are
      }
    })();
    return () => {
      live = false;
    };
  }, [loads]);

  async function save() {
    try {
      const r = await fetch(IMPORT_FOLDER_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({
          path: pathEl.current ? pathEl.current.value : '',
          auto: !!autoEl.current?.checked,
          adopt: !!adoptEl.current?.checked,
        }),
      });
      if (!r.ok) throw new Error('save');
      toast(
        t('settings.library.videoFolders.toast.importSaved', {
          defaultValue: 'Import folder saved',
        }),
        'success',
      );
    } catch {
      toast(
        t('settings.library.videoFolders.error.importSaveFailed', {
          defaultValue: 'Couldn’t save the import folder',
        }),
        'error',
      );
    }
  }
  const commitPath = useCommit<HTMLInputElement>(() => void save());
  const commitAuto = useCommit<HTMLInputElement>(() => void save());
  const commitAdopt = useCommit<HTMLInputElement>(() => void save());

  return (
    <>
      <Row
        wide
        label={t('settings.library.videoFolders.import.folderLabel', {
          defaultValue: 'Import folder',
        })}
        htmlFor="video-import-folder-path"
        help={t('settings.library.videoFolders.import.folderHelp', {
          defaultValue:
            'Optional. Movie or episode files dropped here show on the Import page with the title SoulSync found.',
        })}
        more={t('settings.library.videoFolders.import.folderMore', {
          defaultValue:
            "They're filed into your libraries with your naming template, exactly like a download. Keep it apart from the download folder.",
        })}
      >
        <PathField
          id="video-import-folder-path"
          value={path}
          onChange={setPath}
          placeholder="/media/import"
          locked={locked}
          onLock={(next) => {
            setLocked(next);
            if (!next) setTimeout(() => pathEl.current?.focus(), 0);
          }}
          onCheck={(answer) => folderChecks.set('video-import-folder-path', answer)}
          inputProps={{
            ...checkAttrs(
              'video',
              t('settings.library.videoFolders.import.folderLabel', {
                defaultValue: 'Import folder',
              }),
              'input',
            ),
            ref: (el: HTMLInputElement | null) => {
              pathEl.current = el;
              commitPath(el);
            },
          }}
        />
      </Row>
      <Row
        sub
        label={t('settings.library.videoFolders.import.autoLabel', {
          defaultValue: 'Import sure matches automatically',
        })}
        htmlFor="video-import-folder-auto"
        help={t('settings.library.videoFolders.import.autoHelp', {
          defaultValue: 'A sure match is imported on its own once it has finished copying.',
        })}
      >
        <Switch
          id="video-import-folder-auto"
          ref={(el: HTMLInputElement | null) => {
            autoEl.current = el;
            commitAuto(el);
          }}
          checked={auto}
          onChange={(event) => setAuto(event.target.checked)}
        />
      </Row>
      <Row
        label={t('settings.library.videoFolders.import.adoptLabel', {
          defaultValue: 'Pick up torrents added to the client by hand',
        })}
        htmlFor="video-adopt-client"
        help={t('settings.library.videoFolders.import.adoptHelp', {
          defaultValue:
            "A torrent you add yourself in SoulSync's video category (or a library's own) shows on Downloads and is imported like one SoulSync grabbed. Only a sure match is taken, and it keeps seeding.",
        })}
      >
        <Switch
          id="video-adopt-client"
          ref={(el: HTMLInputElement | null) => {
            adoptEl.current = el;
            commitAdopt(el);
          }}
          checked={adopt}
          onChange={(event) => setAdopt(event.target.checked)}
        />
      </Row>
      {adopt && adoptLeft.length ? (
        <Note>
          {t('settings.library.videoFolders.import.leftForYou', {
            defaultValue: 'Left for you to import by hand:',
          })}{' '}
          {adoptLeft
            .slice(0, 5)
            .map((x) => `${x.name} (${x.why})`)
            .join(', ')}
          {adoptLeft.length > 5
            ? t('settings.library.videoFolders.import.andMore', {
                count: adoptLeft.length - 5,
                defaultValue: ' and {{count}} more',
              })
            : ''}
        </Note>
      ) : null}
    </>
  );
}

/** the video minimum free disk space: a key of the video organization, saved when left */
function VideoMinFree() {
  const { t } = useTranslation();
  const { form } = useVideoOrganization();
  const commit = useCommit<HTMLInputElement>(() => void videoOrganization.save());
  return (
    <Row
      field
      label={t('settings.library.videoFolders.folders.minFreeLabel', {
        defaultValue: 'Minimum free disk space',
      })}
      htmlFor="vo-min-free"
      help={t('settings.library.videoFolders.folders.minFreeHelp', {
        defaultValue:
          'New grabs are refused, and the wishlist pauses, when the target drive has less free space than this. 0 turns it off.',
      })}
    >
      <NumberField
        id="vo-min-free"
        min="0"
        step="1"
        placeholder="0"
        unit={t('settings.library.videoFolders.folders.minFreeUnit', { defaultValue: 'GB' })}
        ref={commit}
        value={String(form.min_free_disk_gb ?? '')}
        onChange={(event) => videoOrganization.edit({ min_free_disk_gb: event.target.value })}
      />
    </Row>
  );
}

function Retry({ status, onRetry }: { status: string; onRetry: () => void }) {
  const { t } = useTranslation();
  if (status !== 'loading' && status !== 'failed') return null;
  return (
    <p className={s.loadNote} role="status">
      {status === 'loading' ? (
        t('settings.library.videoFolders.folders.loadingNote', {
          defaultValue: 'Loading saved video settings...',
        })
      ) : (
        <>
          {t('settings.library.videoFolders.folders.loadFailed', {
            defaultValue: 'Could not load saved video settings.',
          })}{' '}
          <button type="button" className="stg-library-retry" onClick={onRetry}>
            {t('common.action.retry', { defaultValue: 'Retry' })}
          </button>
        </>
      )}
    </p>
  );
}

export function VideoFolders({ docker }: { docker: boolean | null }) {
  const { t } = useTranslation();
  const { config, status, loads } = useVideoDownloads();
  // an object ref, not a callback: a fresh callback each render is detached
  // and attached again after the Docker lines' effect runs, which saw null
  const panel = useRef<HTMLDivElement | null>(null);
  const busy = status === 'loading' || status === 'failed';
  useBusyGate(panel, busy);
  const open4k = {
    movies: useRef<(() => void) | null>(null),
    tv: useRef<(() => void) | null>(null),
    anime: useRef<(() => void) | null>(null),
  };

  // after each load the folder checks look again
  useEffect(() => {
    if (loads) refreshChecks('video');
  }, [loads]);
  // the extra folders' hint follows the setup: a media server or Standalone
  const { active } = useVideoServer();
  useEffect(() => {
    if (loads) videoServer.ensureServer();
  }, [loads]);

  // Anime 4K is the anime folder's sibling: no anime folder, no Anime 4K
  const animeSet = !!str(config?.anime_path).trim();
  const fourK = (kind: 'movies' | 'tv' | 'anime') =>
    !!config?.[`${kind}_4k_enabled`] && (kind !== 'anime' || animeSet);
  function toggle4k(kind: 'movies' | 'tv' | 'anime', on: boolean) {
    void videoDownloads.change({ [`${kind}_4k_enabled`]: on });
    refreshChecks('video');
    // nothing to protect yet: open the lock so the folder can be typed
    if (on && !str(config?.[`${kind}_4k_path`]).trim()) open4k[kind].current?.();
  }

  // a library folder left empty once the settings loaded: said on its row
  const unset = (field: string) => status === 'loaded' && !str(config?.[field]).trim();
  const lib = (id: string, field: string, placeholder: string, label: string) => (
    <VideoPath id={id} field={field} placeholder={placeholder} label={label} />
  );

  return (
    <div
      id="folders-video-panel"
      ref={panel}
      aria-busy={status === 'idle' ? undefined : busy ? 'true' : 'false'}
    >
      <Retry status={status} onRetry={() => void videoDownloads.load()} />
      <SectionLabel
        title={t('settings.library.videoFolders.folders.arriveTitle', {
          defaultValue: 'Where downloads arrive',
        })}
        hint={t('settings.library.videoFolders.folders.arriveHint', {
          defaultValue: 'Files land here first, then are renamed and moved into a library below',
        })}
      />
      <div className={s.guides}>
        <p className={s.guide} data-paths-guide="docker" hidden={docker === false}>
          <strong>
            {t('settings.library.videoFolders.folders.dockerDetected', {
              defaultValue: 'Docker / Unraid detected:',
            })}
          </strong>{' '}
          {t('settings.library.videoFolders.folders.dockerGuide', {
            defaultValue:
              'these start on the container paths your compose file maps. Leave them and map your real folders in the container config. Unlock one only if you mapped it somewhere else.',
          })}
        </p>
        <p className={s.guide} data-paths-guide="native" hidden={docker === true}>
          <strong>
            {t('settings.library.videoFolders.folders.nativeDetected', {
              defaultValue: 'Bare metal / Proxmox LXC / systemd:',
            })}
          </strong>{' '}
          {t('settings.library.videoFolders.folders.nativeGuide', {
            defaultValue:
              'there is no container, so unlock each folder and point it at your real one.',
          })}
        </p>
      </div>
      <Card>
        <Row
          wide
          label={t('settings.library.videoFolders.folders.downloadLabel', {
            defaultValue: 'Download folder, shared with Music',
          })}
          htmlFor="video-download-path"
          help={t('settings.library.videoFolders.folders.downloadHelp', {
            defaultValue:
              'Point this at the same folder as your slskd, torrent and usenet clients.',
          })}
          more={t('settings.library.videoFolders.folders.downloadMore', {
            defaultValue:
              "It is the same setting as the Music side's download folder, so it is locked here too: change it and Music changes with it. Each folder gets a live check under it: whether SoulSync can write there and how much room is left.",
          })}
        >
          <VideoPath
            id="video-download-path"
            field="download_path"
            placeholder="./downloads"
            role="input"
            label={t('settings.library.videoFolders.folders.downloadPathLabel', {
              defaultValue: 'Download folder',
            })}
          />
        </Row>
        <VideoMinFree />
        <ImportFolder />
      </Card>

      <SectionLabel
        title={t('settings.library.videoFolders.folders.librariesTitle', {
          defaultValue: 'Libraries',
        })}
        hint={t('settings.library.videoFolders.folders.librariesHint', {
          defaultValue:
            'Where finished downloads are filed. Point Plex, Jellyfin or Emby at the same folders',
        })}
      />
      <Card>
        <Row
          wide
          label={t('settings.library.videoFolders.folders.kindMovies', { defaultValue: 'Movies' })}
          htmlFor="video-movies-path"
          warn={
            unset('movies_path')
              ? t('settings.library.videoFolders.folders.warnNoMovies', {
                  defaultValue: 'No movies folder is set yet.',
                })
              : undefined
          }
        >
          {lib(
            'video-movies-path',
            'movies_path',
            '/media/movies',
            t('settings.library.videoFolders.folders.moviesLibrary', {
              defaultValue: 'Movies library',
            }),
          )}
        </Row>
        <Row
          wide
          label={t('settings.library.videoFolders.folders.tvShows', { defaultValue: 'TV shows' })}
          htmlFor="video-tv-path"
          warn={
            unset('tv_path')
              ? t('settings.library.videoFolders.folders.warnNoTv', {
                  defaultValue: 'No TV folder is set yet.',
                })
              : undefined
          }
        >
          {lib(
            'video-tv-path',
            'tv_path',
            '/media/tv',
            t('settings.library.videoFolders.folders.tvLibrary', {
              defaultValue: 'TV library',
            }),
          )}
        </Row>
        <Row
          wide
          label={t('settings.library.videoFolders.folders.anime', { defaultValue: 'Anime' })}
          htmlFor="video-anime-path"
          help={t('settings.library.videoFolders.folders.animeHelp', {
            defaultValue:
              'Optional. New anime episodes go here instead of the TV folder. Empty keeps anime with TV.',
          })}
          more={t('settings.library.videoFolders.folders.animeMore', {
            defaultValue:
              "Shows in a TV library ticked Anime (Connections), shows set to Anime by hand, and shows not in your library yet that TMDB suggests are anime (an admin can change that on the show's page or when approving).",
          })}
        >
          {lib(
            'video-anime-path',
            'anime_path',
            '/media/anime',
            t('settings.library.videoFolders.folders.animeLibrary', {
              defaultValue: 'Anime library',
            }),
          )}
        </Row>
        <Row wide label="YouTube" htmlFor="video-youtube-path">
          {lib(
            'video-youtube-path',
            'youtube_path',
            '/media/youtube',
            t('settings.library.videoFolders.folders.youtubeLibrary', {
              defaultValue: 'YouTube library',
            }),
          )}
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.page.headings.fourKLibraries', { defaultValue: '4K libraries' })}
        hint={t('settings.library.videoFolders.folders.fourKHint', {
          defaultValue:
            'Optional. 4K copies in their own folders, like a separate Movies 4K library in Plex',
        })}
      />
      <Card>
        {(
          [
            [
              'movies',
              t('settings.library.videoFolders.folders.fourKMovies', {
                defaultValue: 'Separate 4K movies folder',
              }),
              '/media/movies-4k',
              t('settings.library.videoFolders.folders.fourKMoviesAria', {
                defaultValue: '4K movies folder',
              }),
              t('settings.library.videoFolders.folders.fourKMoviesLabel', {
                defaultValue: 'Movies 4K library',
              }),
            ],
            [
              'tv',
              t('settings.library.videoFolders.folders.fourKTv', {
                defaultValue: 'Separate 4K TV folder',
              }),
              '/media/tv-4k',
              t('settings.library.videoFolders.folders.fourKTvAria', {
                defaultValue: '4K TV folder',
              }),
              t('settings.library.videoFolders.folders.fourKTvLabel', {
                defaultValue: 'TV 4K library',
              }),
            ],
            [
              'anime',
              t('settings.library.videoFolders.folders.fourKAnime', {
                defaultValue: 'Separate 4K anime folder',
              }),
              '/media/anime-4k',
              t('settings.library.videoFolders.folders.fourKAnimeAria', {
                defaultValue: '4K anime folder',
              }),
              t('settings.library.videoFolders.folders.fourKAnimeLabel', {
                defaultValue: 'Anime 4K library',
              }),
            ],
          ] as const
        ).map(([kind, words, placeholder, aria, label]) => (
          <div key={kind}>
            <Row
              label={words}
              htmlFor={`video-${kind}-4k-enabled`}
              help={
                kind === 'movies'
                  ? t('settings.library.videoFolders.folders.fourKMoviesHelp', {
                      defaultValue:
                        'A title files here when its quality profile saves to the 4K library (Quality). Titles you have stay where they are.',
                    })
                  : kind === 'tv'
                    ? t('settings.library.videoFolders.folders.fourKTvHelp', {
                        defaultValue:
                          'Anime keeps its own folders when the anime folder is set: Anime 4K below.',
                      })
                    : t('settings.library.videoFolders.folders.fourKAnimeHelp', {
                        defaultValue:
                          'An anime show files here when its quality profile saves to the 4K library.',
                      })
              }
              warn={
                kind === 'anime' && unset('anime_path')
                  ? t('settings.library.videoFolders.folders.fourKAnimeWarn', {
                      defaultValue: 'Set the anime folder above first.',
                    })
                  : undefined
              }
            >
              <Switch
                id={`video-${kind}-4k-enabled`}
                data-video-4k-toggle={kind}
                checked={fourK(kind)}
                disabled={kind === 'anime' && !animeSet}
                onChange={(event) => toggle4k(kind, event.target.checked)}
              />
            </Row>
            <div
              className={s.fourKPath}
              data-folder-optional=""
              data-video-4k-row={kind}
              hidden={!fourK(kind)}
            >
              <VideoPath
                id={`video-${kind}-4k-path`}
                field={`${kind}_4k_path`}
                placeholder={placeholder}
                aria={aria}
                label={label}
                openRef={open4k[kind]}
              />
            </div>
          </div>
        ))}
      </Card>

      <SectionLabel
        title={t('settings.library.videoFolders.folders.moreLibrariesTitle', {
          defaultValue: 'More libraries',
        })}
        hint={t('settings.library.videoFolders.folders.moreLibrariesHint', {
          defaultValue:
            'Your own movie and TV libraries, each with its own folder (Stand-Up, Documentaries, Kids)',
        })}
      />
      <Card>
        <div className={s.cardPad}>
          <VideoLibraries loads={loads} />
        </div>
        <p className={s.cardFoot}>
          {t('settings.library.videoFolders.folders.moreLibrariesNote', {
            defaultValue:
              'Where a new title goes: the library you pick when you get it, else Anime for an anime show (Anime 4K if its quality says so), else the 4K one if its quality says so, else the first library whose genres or keywords match, else the default. Titles you already have stay where they are. Each library saves with its own Save.',
          })}
        </p>
      </Card>

      <SectionLabel
        title={t('settings.page.headings.videoLibraryFolders', {
          defaultValue: "Your library's folders",
        })}
        hint={t('settings.library.videoFolders.folders.driveMapHint', {
          defaultValue:
            'Every folder your Plex or Jellyfin libraries read, and where SoulSync reaches it',
        })}
      />
      <Card>
        <div className={s.cardPad}>
          <DriveMap loads={loads} />
        </div>
        <p className={s.cardFoot}>
          {t('settings.library.videoFolders.folders.driveMapNote', {
            defaultValue:
              'Ticked folders are already reached. For the rest, type where SoulSync finds that folder and it manages every file in it. Leave one blank to keep things as they are.',
          })}
        </p>
      </Card>

      <SectionLabel
        title={t('settings.page.headings.extraFolders', { defaultValue: 'Extra folders' })}
        hint={
          active === 'soulsync'
            ? t('settings.library.videoFolders.folders.extraHintSoulsync', {
                defaultValue:
                  'More movie and TV folders for SoulSync to scan, like a second drive. New downloads never go here.',
              })
            : t('settings.library.videoFolders.folders.extraHintServer', {
                defaultValue:
                  "Folders SoulSync should also manage that the libraries it scans from your server don't include. New downloads never go here.",
              })
        }
      />
      <Card>
        <Row
          stack
          label={t('settings.library.videoFolders.folders.movieFolders', {
            defaultValue: 'Movie folders',
          })}
        >
          <ExtraPaths kind="movies" />
        </Row>
        <Row
          stack
          label={t('settings.library.videoFolders.folders.tvFolders', {
            defaultValue: 'TV folders',
          })}
        >
          <ExtraPaths kind="tv" />
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.library.videoFolders.folders.streamTitle', {
          defaultValue: 'Stream folders',
        })}
        hint={t('settings.library.videoFolders.folders.streamHint', {
          defaultValue:
            "Folders of .strm files and links to a streaming mount, beside your library. A title with one shows Stream, and plays from it when its file can't be reached. SoulSync only reads these folders.",
        })}
      />
      <Card>
        <Row
          stack
          label={t('settings.library.videoFolders.folders.foldersLabel', {
            defaultValue: 'Folders',
          })}
        >
          <StreamFolders />
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.library.videoFolders.folders.homeTitle', {
          defaultValue: 'Home videos folders',
        })}
        hint={t('settings.library.videoFolders.folders.homeHint', {
          defaultValue:
            "Clips from your phone or camera, for the player's Home videos. Never looked up or renamed; each folder becomes an album. Read straight off the disk, with or without a media server.",
        })}
      />
      <Card>
        <Row
          stack
          label={t('settings.library.videoFolders.folders.foldersLabel', {
            defaultValue: 'Folders',
          })}
        >
          <ExtraPaths kind="home" />
        </Row>
      </Card>

      <Compose panel={panel} />
    </div>
  );
}

/** the old panel's name, for the tests that render the folders on their own */
export function VideoFoldersPanel({
  hidden,
  docker,
}: {
  hidden: boolean;
  docker: boolean | null;
  settingsLoaded?: boolean;
}) {
  return (
    <div data-ui="" hidden={hidden}>
      <VideoFolders docker={docker} />
    </div>
  );
}
