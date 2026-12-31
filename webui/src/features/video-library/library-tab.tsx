/**
 * the "your library" tab on a movie or show page: what you own of the title,
 * what is wrong with it, and the fix for each thing it names.
 *
 * the first version of this tab was a status page. it said "2 copies", "split
 * across 5 folders" and "9 files below your target" and offered nothing for
 * any of them. now every problem it reports sits in one list with its fix
 * beside it, and the files carry what a file is judged by (picture, sound,
 * subtitles, where it came from) with the actions on the file itself.
 *
 * the page around it is vanilla (video-detail.js). it mounts this through
 * window.VideoLibraryTab, and this hands the acquisition flows it doesn't own
 * (manual search, season grabs, subtitle search, the manage panel) back to the
 * page through window.SoulSyncVideoDetail.
 */

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import { ActionMenu, type ActionMenuItem } from '@/routes/artist-detail/-ui/action-menu';

import type {
  LeavingInfo,
  LibraryEpisode,
  LibraryFile,
  LibrarySeason,
  MovieLibrary,
  ShowLibrary,
  TitleKind,
  TitleLibrary,
} from './types';

import { AiSubtitlesDialog } from './ai-subtitles-dialog';
import {
  type AcquisitionState,
  type ConsolidateState,
  fetchAcquisition,
  fetchConsolidateState,
  type Freshness,
  type FreshSource,
  freshenTitle,
  fetchTitleLibrary,
  releaseIdentity,
  renameFile,
  type WishEpisode,
  wishlistEpisodes,
  wishlistMovie,
} from './api';
import { Extras } from './extras';
import { FixMatchDialog } from './fix-match-dialog';
import {
  audioLabel,
  audioLanguagesLabel,
  codecLabel,
  dateLabel,
  driveLabel,
  formatBytes,
  languageName,
  rangeLabel,
  resolutionTone,
  runtimeLabel,
  subtitleLabels,
} from './format';
import { ConsolidateDialog, CopiesDialog } from './library-dialogs';
import {
  forgetCommand,
  invalidate,
  onCommand,
  onInvalidate,
  type PageCommand,
  showData,
} from './library-store';
import {
  announce,
  DeleteDialog,
  MoveTitleDialog,
  PadlockButton,
  RenameDialog,
  TitleHistoryDialog,
  UndoToast,
} from './manage-dialogs';
import { MarkersPanel } from './markers-editor';
import s from './video-library.module.css';

/** the page's own flows, which the tab borrows instead of re-implementing. */
export interface VideoDetailBridge {
  manualSearch?: (scope: 'movie' | 'season' | 'episode', season?: number, episode?: number) => void;
  grabSeason?: (season: number) => Promise<unknown> | undefined;
  wishlistSeason?: (season: number) => void;
  clearSeasonFailures?: (season: number) => void;
  subtitleSearch?: (kind: 'movie' | 'episode', id: number, title: string, label: string) => void;
  openManage?: () => void;
  /** the title itself changed (a fixed match): load the whole page again */
  reloadPage?: () => void;
  /** its facts changed (a file renamed, an undo, a refresh): redraw in place */
  refreshPage?: () => void;
  /* the episode list is React now and borrows these from the page, which
     owns the show's data and the grab engine */
  grabEpisode?: (episode: number) => void;
  wishEpisode?: (episode: number) => void;
  setWatched?: (kind: 'episode' | 'season', id: number, watched: boolean) => void;
  setSeasonMonitored?: (season: number, monitored: boolean) => Promise<unknown> | undefined;
}

/** where the page wants each part of the library island (video-detail.js) */
export interface PageSlots {
  /** the library line, in the hero */
  hero?: HTMLElement | null;
  /** where it lives, under the episode list */
  foot?: HTMLElement | null;
}

declare global {
  interface Window {
    SoulSyncVideoDetail?: VideoDetailBridge;
  }
}

export function bridge(): VideoDetailBridge {
  return window.SoulSyncVideoDetail ?? {};
}

/** redraw the page around the island, keeping the season, scroll and what is open */
export function refreshPage(): void {
  const b = bridge();
  (b.refreshPage ?? b.reloadPage)?.();
}

export function toast(message: string, type: 'success' | 'error' | 'info' | 'warning' = 'success') {
  window.showToast?.(message, type);
}

export async function confirm(options: {
  title: string;
  message: string;
  confirmText: string;
  destructive?: boolean;
}): Promise<boolean> {
  if (!window.showConfirmDialog) return false;
  return window.showConfirmDialog({ cancelText: 'Cancel', ...options });
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/* ── small pieces ─────────────────────────────────────────────────────────── */

export function ResBadge({ label, size = 'md' }: { label: string; size?: 'md' | 'lg' }) {
  return (
    <span className={s.res} data-tone={resolutionTone(label)} data-size={size}>
      {label || '—'}
    </span>
  );
}

export function Chip({
  tone = 'muted',
  children,
  title,
}: {
  tone?: 'ok' | 'warn' | 'info' | 'muted';
  children: ReactNode;
  title?: string;
}) {
  return (
    <span className={s.chip} data-tone={tone} title={title}>
      {children}
    </span>
  );
}

function MenuButton({ label, items }: { label: string; items: ActionMenuItem[] }) {
  if (!items.length) return null;
  return (
    <ActionMenu
      items={items}
      className={s.menu}
      trigger={(props) => (
        <button
          type="button"
          className={s.more}
          aria-label={label}
          title={label}
          ref={props.ref}
          onClick={props.onClick}
          aria-haspopup={props['aria-haspopup']}
          aria-expanded={props['aria-expanded']}
        >
          <span aria-hidden="true">⋯</span>
        </button>
      )}
    />
  );
}

export async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    toast('Path copied');
  } catch {
    toast("Couldn't copy — select the path instead", 'error');
  }
}

function folderOf(path: string | null | undefined): string {
  if (!path) return '';
  const p = path.replace(/\\/g, '/');
  const i = p.lastIndexOf('/');
  return i > 0 ? p.slice(0, i) : p;
}

function folderName(path: string | null | undefined): string {
  const parts = String(path || '')
    .split(/[\\/]+/)
    .filter(Boolean);
  return parts[parts.length - 1] || '';
}

/* ── what needs attention ─────────────────────────────────────────────────── */

export interface Issue {
  key: string;
  tone: 'warn' | 'info';
  title: string;
  detail?: string;
  action?: { label: string; onClick: () => void; busy?: boolean };
}

export function Attention({ issues }: { issues: Issue[] }) {
  // a healthy title shows no section at all: the page is just the page
  if (!issues.length) return null;
  return (
    <section className={s.attention} aria-label="Needs attention">
      <h3 className={s.sectionTitle}>
        Needs attention <span className={s.count}>{issues.length}</span>
      </h3>
      <ul className={s.issues}>
        {issues.map((issue) => (
          <li key={issue.key} className={s.issue} data-tone={issue.tone} data-issue={issue.key}>
            <span className={s.issueDot} aria-hidden="true" />
            <div className={s.issueBody}>
              <div className={s.issueTitle}>{issue.title}</div>
              {issue.detail ? <div className={s.issueDetail}>{issue.detail}</div> : null}
            </div>
            {issue.action ? (
              <button
                type="button"
                className={s.btn}
                disabled={issue.action.busy}
                onClick={issue.action.onClick}
              >
                {issue.action.label}
              </button>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** "French or German": the languages a profile asks for, in words */
function listLanguages(codes: string[]): string {
  const names = codes.map(languageName);
  if (names.length <= 2) return names.join(' or ');
  return `${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}`;
}

/* ── one file ─────────────────────────────────────────────────────────────── */

export interface FileActions {
  canManage: boolean;
  recycle: boolean;
  onRename: (f: LibraryFile) => void;
  onDelete: (f: LibraryFile) => void;
  onSubtitles?: (f: LibraryFile) => void;
  /** make subtitles with ai on the server (whisper) */
  onAiSubtitles?: (f: LibraryFile) => void;
  /** search releases for this one title or episode */
  onUpgrade?: (f: LibraryFile) => void;
  /** a show's file can be handed to another episode */
  onReassign?: (f: LibraryFile) => void;
  /** one copy of a movie to another library or drive, the others stay (#2656) */
  onMoveCopy?: (f: LibraryFile) => void;
}

function fileMenu(f: LibraryFile, a: FileActions): ActionMenuItem[] {
  const items: ActionMenuItem[] = [];
  const reachable = f.reachable !== false;
  if (a.onUpgrade) {
    items.push({
      key: 'upgrade',
      label: f.below_cutoff ? 'Find an upgrade' : 'Manual search',
      onSelect: () => a.onUpgrade?.(f),
    });
  }
  if (a.onSubtitles) {
    items.push({ key: 'subs', label: 'Search subtitles', onSelect: () => a.onSubtitles?.(f) });
  }
  // the page's file controls are the admin's; a member makes them in the player
  if (a.onAiSubtitles && a.canManage) {
    items.push({
      key: 'ai-subs',
      label: 'Make subtitles with AI…',
      disabled: !reachable,
      title: !reachable ? "SoulSync can't reach this file" : undefined,
      onSelect: () => a.onAiSubtitles?.(f),
    });
  }
  if (a.canManage) {
    items.push({
      key: 'rename',
      label: 'Rename to template',
      disabled: !reachable || f.naming?.conforms === true || f.naming == null,
      title: !reachable
        ? "SoulSync can't reach this file"
        : f.naming?.conforms
          ? 'Already named by your template'
          : undefined,
      onSelect: () => a.onRename(f),
    });
  }
  if (a.canManage && a.onMoveCopy) {
    items.push({
      key: 'move-copy',
      label: 'Move this copy…',
      disabled: !reachable,
      title: !reachable ? "SoulSync can't reach this file" : undefined,
      onSelect: () => a.onMoveCopy?.(f),
    });
  }
  if (a.canManage && a.onReassign) {
    items.push({
      key: 'reassign',
      label: 'Move to another episode…',
      onSelect: () => a.onReassign?.(f),
    });
  }
  if (a.canManage && f.path) {
    items.push({ key: 'copy', label: 'Copy path', onSelect: () => void copyText(f.path ?? '') });
  }
  if (a.canManage) {
    items.push({
      key: 'delete',
      label: a.recycle ? 'Delete to recycle bin' : 'Delete file',
      danger: true,
      disabled: !reachable,
      title: reachable ? undefined : 'Only your media server can delete this file',
      onSelect: () => a.onDelete(f),
    });
  }
  return items;
}

/** what a whole season shares is said once above it, not on every episode. */
interface Quiet {
  unreachable?: boolean;
  below?: boolean;
}

/** one labelled fact on a file card: a small label, the value, a quiet second line */
function Fact({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className={s.spec}>
      <div className={s.specLabel}>{label}</div>
      <div className={s.specValue}>{value}</div>
      {sub ? (
        <div className={s.specSub} title={sub}>
          {sub}
        </div>
      ) : null}
    </div>
  );
}

/** the subtitle cell: how many there are and where, then which */
function subtitleFact(f: LibraryFile): { value: string; sub: string; all: string } {
  const labelled = subtitleLabels(f.subtitles, f.subtitle_languages);
  if (labelled == null) {
    return {
      value: 'Not known',
      sub: f.reachable === false ? 'SoulSync can’t see the folder' : 'Not read yet',
      all: '',
    };
  }
  if (!labelled.length) {
    return {
      value: 'None',
      // the folder was looked at but the file's own tracks were not read yet
      sub: f.subtitle_languages == null ? 'No subtitle files beside it' : 'No subtitles',
      all: '',
    };
  }
  const inFile = labelled.filter((label) => label.endsWith(' (in file)')).length;
  const where =
    inFile === labelled.length
      ? 'in the file'
      : inFile === 0
        ? 'beside the file'
        : `, ${inFile} in the file`;
  const value = where.startsWith(',')
    ? `${labelled.length}${where}`
    : `${labelled.length} ${where}`;
  // every track inside the file: said once in the value, not after each language
  const names =
    inFile === labelled.length
      ? labelled.map((label) => label.replace(/ \(in file\)$/, ''))
      : labelled;
  return {
    value,
    sub: names.slice(0, 3).join(', ') + (names.length > 3 ? ` and ${names.length - 3} more` : ''),
    all: names.join(', '),
  };
}

/** the last folders of a path, as a trail: "MOVIES / Heat (1995)" */
function folderTrail(path: string | null | undefined): string {
  const parts = folderOf(path).split('/').filter(Boolean);
  return parts.slice(-2).join(' / ');
}

/**
 * one file, as a card. the same on a movie and under an episode.
 *
 * it was a row: every fact on one line and a pile of chips under it, so
 * nothing had a place. now the resolution leads, four labelled facts sit in a
 * grid (picture, sound, subtitles, where), the file name carries its naming
 * status, and the foot says where the file came from. two copies sit side by
 * side so they can be compared; the best one is outlined.
 */
/** "Leaving Jan 3": the title is on the Leaving Soon list (#2503). watching
 *  or starting it keeps it */
export function LeavingFact({ leaving }: { leaving?: LeavingInfo | null }) {
  if (!leaving) return null;
  const day = new Date(leaving.leaves_at * 1000).toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
  });
  return (
    <span
      className={s.libFact}
      data-tone="warn"
      data-leaving=""
      title={`On the Leaving Soon list${leaving.rule ? ` (${leaving.rule})` : ''}. Watching or starting it keeps it.`}
    >
      Leaving {day}
    </span>
  );
}

function FileCard({
  f,
  actions,
  quiet = {},
  label,
  extra,
}: {
  f: LibraryFile;
  actions: FileActions;
  quiet?: Quiet;
  label: string;
  /** another copy of the same movie or episode is the best one */
  extra?: boolean;
}) {
  const named = f.quality && f.quality !== f.resolution_label ? f.quality : '';
  const codec = codecLabel(f.video_codec);
  const range = rangeLabel(f.dynamic_range);
  const audio = audioLabel(f);
  const languages = audioLanguagesLabel(f.audio_languages);
  const subs = subtitleFact(f);
  const drive = driveLabel(f.root);
  const trail = folderTrail(f.path);
  const source = f.source;
  const far = f.reachable === false && !quiet.unreachable;
  return (
    <article className={s.fileCard} data-file-id={f.id} data-best={f.best ? 'yes' : 'no'}>
      <header className={s.fileHead}>
        <span className={s.resTile} data-tone={resolutionTone(f.resolution_label)}>
          {f.resolution_label || '—'}
        </span>
        <div className={s.fileHeadText}>
          <div className={s.fileTitleRow}>
            <span className={s.fileTitle}>
              {named || [codec, f.resolution_label].filter(Boolean).join(' ') || 'File'}
            </span>
            {f.edition ? (
              <span className={s.extra} data-edition="">
                {f.edition}
              </span>
            ) : null}
            {f.best ? (
              <span className={s.best}>{f.library ? `Best in ${f.library}` : 'Best copy'}</span>
            ) : null}
            {extra && !f.best ? <span className={s.extra}>Extra copy</span> : null}
          </div>
          <div className={s.fileSub}>
            {[
              f.library ? `In ${f.library}` : '',
              formatBytes(f.size_bytes),
              runtimeLabel(f.runtime_seconds),
            ]
              .filter(Boolean)
              .join(' · ')}
          </div>
        </div>
        <MenuButton label={`${label} actions`} items={fileMenu(f, actions)} />
      </header>
      <div className={s.specs}>
        <Fact label="Picture" value={range || codec || 'Not known'} sub={range ? codec : ''} />
        <Fact
          label="Sound"
          value={audio || 'Not known'}
          sub={languages || (f.audio_languages == null ? 'Languages not read yet' : '')}
        />
        <Fact label="Subtitles" value={subs.value} sub={subs.sub} />
        {f.path ? <Fact label="Where" value={drive || 'Library'} sub={trail} /> : null}
      </div>
      <div className={s.fileFoot}>
        <div className={s.specLabel}>File</div>
        <div className={s.fileName} title={f.path || f.filename}>
          {f.filename}
        </div>
        {f.below_cutoff && !quiet.below ? (
          <div className={s.status} data-tone="warn">
            <span className={s.statusDot} aria-hidden="true" />
            Below your quality target
          </div>
        ) : null}
        {f.language_miss?.length ? (
          // the file has none of the languages your profile asks for (#2366)
          <div className={s.status} data-tone="warn" data-language-miss="">
            <span className={s.statusDot} aria-hidden="true" />
            <span>Not in {listLanguages(f.language_miss)}</span>
            {actions.onUpgrade ? (
              <button type="button" className={s.linkBtn} onClick={() => actions.onUpgrade?.(f)}>
                Find one in {languageName(f.language_miss[0] ?? '')}
              </button>
            ) : null}
          </div>
        ) : null}
        {f.naming ? (
          f.naming.conforms ? (
            <div className={s.status} data-tone="ok">
              <span className={s.statusDot} aria-hidden="true" />
              Named by your template
            </div>
          ) : (
            <div className={s.status} data-tone="warn">
              <span className={s.statusDot} aria-hidden="true" />
              <span>
                {f.naming.change === 'folder' ||
                f.naming.change === 'both' ||
                f.naming.change === 'case'
                  ? namingChangeText(f)
                  : `Your template names it ${f.naming.expected_name ?? 'differently'}`}
              </span>
              {actions.canManage ? (
                <button type="button" className={s.linkBtn} onClick={() => actions.onRename(f)}>
                  Rename
                </button>
              ) : null}
            </div>
          )
        ) : null}
        {far ? (
          <div
            className={s.status}
            data-tone="muted"
            title="The file is on a drive only your media server can see. Its facts come from the server."
          >
            <span className={s.statusDot} aria-hidden="true" />
            Only your media server can see this file
          </div>
        ) : null}
      </div>
      <footer className={s.fileSource} title={source?.release ?? undefined}>
        {source
          ? [
              `Downloaded${source.at ? ` ${dateLabel(source.at)}` : ''}`,
              source.indexer || source.via ? `from ${source.indexer || source.via}` : '',
            ]
              .filter(Boolean)
              .join(' ')
          : 'No download on record'}
      </footer>
    </article>
  );
}

/** a title's or an episode's files, side by side */
export function FileCards({
  files,
  actions,
  quiet,
  label,
}: {
  files: LibraryFile[];
  actions: FileActions;
  quiet?: Quiet;
  label: string;
}) {
  return (
    <div className={s.fileCards} data-count={Math.min(files.length, 2)}>
      {/* the best copy leads, whatever order the files were stored in */}
      {[...files]
        .sort((a, b) => Number(Boolean(b.best)) - Number(Boolean(a.best)))
        .map((f) => (
          <FileCard
            key={f.id}
            f={f}
            actions={actions}
            quiet={quiet}
            label={label}
            extra={files.length > 1}
          />
        ))}
    </div>
  );
}

/** what a rename to the template changes, in words: the part of the path
 * under the library folder that differs, so two equal file names never
 * leave you guessing (#2658). */
export function namingChangeText(f: LibraryFile): string | undefined {
  const n = f.naming;
  if (!n) return undefined;
  const cur = n.current_rel;
  const want = n.expected_rel;
  const dir = (p: string) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/') + 1) : './');
  if (cur && want) {
    if (n.change === 'folder')
      return `Moves from folder “${dir(cur)}” to “${dir(want)}”. The file name stays.`;
    if (n.change === 'case')
      return `Only the letter case or a character's spelling differs: “${cur}” becomes “${want}”.`;
    if (n.change === 'both') return `“${cur}” becomes “${want}”.`;
  }
  return n.expected_name ? `Would become “${n.expected_name}”.` : undefined;
}

/** the TMDB id the title carries has no page there any more (#2662) */
function goneIdIssue(
  kind: TitleKind,
  tmdbId: number,
  canManage: boolean,
  onFix: () => void,
): Issue {
  return {
    key: 'match-gone',
    tone: 'warn',
    title: `TMDB no longer has this ${kind === 'movie' ? 'movie' : 'show'}`,
    detail: `Its TMDB id ${tmdbId} has no page there now, so its details can’t refresh. Artwork and details stay as they are until you pick the right title.`,
    action: canManage ? { label: 'Fix match', onClick: onFix } : undefined,
  };
}

/* ── shared action handlers ───────────────────────────────────────────────── */

export function useFileActions(reload: () => void, kind: TitleKind, titleId: number) {
  const [deleting, setDeleting] = useState<LibraryFile | null>(null);
  const onRename = useCallback(
    async (f: LibraryFile) => {
      const want = f.naming?.expected_name;
      const ok = await confirm({
        title: 'Rename to your template?',
        message: want
          ? `${f.naming?.change && f.naming.change !== 'name' ? namingChangeText(f) : `“${f.filename}” becomes “${want}”.`} Subtitles and sidecars move with it, and nothing is overwritten.`
          : `“${f.filename}” is renamed to your naming template.`,
        confirmText: 'Rename',
      });
      if (!ok) return;
      try {
        const res = await renameFile(f.id);
        toast(res.message || 'Renamed');
        announce({ kind, id: titleId, text: 'Renamed 1 file' }, res.batch);
        reload();
      } catch (e) {
        toast((e as Error).message || 'Rename failed', 'error');
      }
    },
    [reload, kind, titleId],
  );
  const onDelete = useCallback((f: LibraryFile) => setDeleting(f), []);
  // the delete shows what goes and what is left before anything is removed
  const dialogs = deleting ? (
    <DeleteDialog
      kind={kind}
      titleId={titleId}
      fileIds={[deleting.id]}
      scope={deleting.filename}
      onClose={() => setDeleting(null)}
      onDone={(emptied) => {
        setDeleting(null);
        reload();
        if (emptied) refreshPage();
      }}
    />
  ) : null;
  return { onRename, onDelete, dialogs };
}

function useIdentity(kind: TitleKind, id: number, reload: () => void) {
  const [fixing, setFixing] = useState(false);
  const onRelease = useCallback(async () => {
    const ok = await confirm({
      title: 'Use the server’s match again?',
      message: 'The next scan takes your media server’s title and ids for this again.',
      confirmText: 'Use server match',
    });
    if (!ok) return;
    try {
      await releaseIdentity(kind, id);
      toast('Released — the next scan uses your server’s match');
      reload();
    } catch (e) {
      toast((e as Error).message || 'Couldn’t release the match', 'error');
    }
  }, [kind, id, reload]);
  return { fixing, setFixing, onRelease };
}

/* ── keeping the title current ────────────────────────────────────────────── */

function ago(seconds: number | null | undefined): string {
  if (seconds == null) return 'not yet';
  if (seconds < 90) return 'just now';
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 2 * 86400) return `${Math.max(1, Math.round(seconds / 3600))} h ago`;
  return `${Math.round(seconds / 86400)} days ago`;
}

const SOURCE_NAMES: Record<FreshSource, string> = {
  server: 'Files and watch state, from your media server',
  metadata: 'Details and episodes',
  ratings: 'Ratings',
};

/**
 * the page opens from what SoulSync already knows, then asks whichever source
 * has gone stale and redraws only if something moved. `refresh` is the same
 * asked by hand, for all three now.
 */
function useFreshness(kind: TitleKind, id: number, reload: () => void) {
  const [state, setState] = useState<Freshness | null>(null);
  const [busy, setBusy] = useState(true);
  const run = useCallback(
    async (force: boolean) => {
      setBusy(true);
      try {
        const res = await freshenTitle(kind, id, force);
        setState(res);
        if (res.moved_to && res.moved_to !== id) {
          // the server gave the title a new key: its page is that row's now
          document.dispatchEvent(
            new CustomEvent('soulsync:video-open-detail', {
              detail: { kind, id: res.moved_to, source: 'library' },
            }),
          );
          return;
        }
        if (res.changed) {
          reload();
          refreshPage();
        }
        if (force) {
          toast(res.changed ? 'Refreshed. This page shows what changed.' : 'Nothing has changed.');
        }
      } catch (e) {
        if (force) toast((e as Error).message || 'Couldn’t refresh', 'error');
      }
      setBusy(false);
    },
    [kind, id, reload],
  );
  useEffect(() => {
    void run(false);
    // once per title: a redraw of the same title is not another visit
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind, id]);
  return { state, busy, refresh: () => void run(true) };
}

function FreshLine({ fresh }: { fresh: ReturnType<typeof useFreshness> }) {
  const { state, busy } = fresh;
  const lines = (['server', 'metadata', 'ratings'] as FreshSource[]).map((source) => {
    const note = state?.notes?.[source];
    const age = state?.sources?.[source]?.age_seconds;
    return `${SOURCE_NAMES[source]}: ${note ? `not answered (${note})` : `checked ${ago(age)}`}`;
  });
  const label = busy
    ? 'Checking for changes…'
    : !state
      ? 'Not checked'
      : state.notes?.server
        ? 'Media server not reached'
        : state.notes?.metadata
          ? 'Details not refreshed'
          : 'Up to date';
  return (
    <span className={s.fresh} title={state ? lines.join('\n') : undefined}>
      <span className={s.freshDot} data-busy={busy || undefined} aria-hidden="true" />
      {label}
      {busy ? null : (
        <button type="button" className={s.linkBtn} onClick={fresh.refresh}>
          Refresh
        </button>
      )}
    </span>
  );
}

/** the media server no longer has the title: said, never acted on by a visit */
function goneIssue(what: 'movie' | 'show'): Issue {
  return {
    key: 'gone',
    tone: 'warn',
    title: `Your media server no longer has this ${what}`,
    detail:
      'Its files may have been moved or removed outside SoulSync. Nothing was changed here: Sync with server, in the More menu, takes it out of the library.',
  };
}

/** what the page's More menu asked for: history, a move, a rename of every file */
function usePageCommands(): [PageCommand | null, (next: PageCommand | null) => void] {
  const [open, setOpen] = useState<PageCommand | null>(null);
  useEffect(() => onCommand(setOpen), []);
  return [open, setOpen];
}

/** the title-wide dialogs, the same for a movie and a show */
function TitleDialogs({
  kind,
  id,
  fileIds,
  open,
  setOpen,
  reload,
}: {
  kind: TitleKind;
  id: number;
  fileIds: number[];
  open: PageCommand | null;
  setOpen: (next: PageCommand | null) => void;
  reload: () => void;
}) {
  const close = () => setOpen(null);
  const changed = () => {
    reload();
    refreshPage();
  };
  return (
    <>
      {open === 'history' ? (
        <TitleHistoryDialog kind={kind} id={id} onClose={close} onChanged={changed} />
      ) : null}
      {open === 'move' ? <MoveTitleDialog kind={kind} id={id} onClose={close} /> : null}
      {open === 'rename' && fileIds.length ? (
        <RenameDialog
          kind={kind}
          titleId={id}
          fileIds={fileIds}
          scope={kind === 'movie' ? 'Every file of this movie' : 'Every file of this show'}
          onClose={close}
          onDone={() => {
            close();
            reload();
          }}
        />
      ) : null}
      <UndoToast kind={kind} id={id} />
    </>
  );
}

/* ── movie ────────────────────────────────────────────────────────────────── */

function MovieView({
  data,
  reload,
  heroSlot,
}: {
  data: MovieLibrary;
  reload: () => void;
  heroSlot?: HTMLElement | null;
}) {
  const { onRename, onDelete, dialogs: fileDialogs } = useFileActions(reload, 'movie', data.id);
  const { fixing, setFixing, onRelease } = useIdentity('movie', data.id, reload);
  const [command, setCommand] = usePageCommands();
  const fresh = useFreshness('movie', data.id, reload);
  const [copies, setCopies] = useState(false);
  const [aiSubs, setAiSubs] = useState(false);
  const [movingCopy, setMovingCopy] = useState<LibraryFile | null>(null);
  const [busy, setBusy] = useState(false);
  const best = data.files.find((f) => f.best) ?? data.files[0];
  const q = data.quality;
  const b = bridge();
  const actions: FileActions = {
    canManage: data.can_manage,
    recycle: data.recycle,
    onRename,
    onDelete,
    onSubtitles: b.subtitleSearch
      ? () => b.subtitleSearch?.('movie', data.id, data.title, '')
      : undefined,
    onUpgrade: b.manualSearch ? () => b.manualSearch?.('movie') : undefined,
    onAiSubtitles: () => setAiSubs(true),
    onMoveCopy: data.files.length > 1 ? (f) => setMovingCopy(f) : undefined,
  };

  const upgrade = async () => {
    if (!data.identity.tmdb_id) return;
    setBusy(true);
    try {
      await wishlistMovie({
        tmdb_id: data.identity.tmdb_id,
        title: data.title,
        year: data.year,
        library_id: data.id,
      });
      toast('On the wishlist and searching. A better copy replaces this one when it lands.');
    } catch (e) {
      toast((e as Error).message || 'Couldn’t start the search', 'error');
    }
    setBusy(false);
  };

  // a grab that is running or stuck is this title's news too. it used to be a
  // second "Needs attention" block further down the page
  const [acq, setAcq] = useState<AcquisitionState | null>(null);
  useEffect(() => {
    let live = true;
    fetchAcquisition('movie', data.id)
      .then((state) => live && setAcq(state))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [data.id]);
  const stuck = acq?.counts?.failed ?? 0;
  const moving = (acq?.counts?.queued ?? 0) + (acq?.counts?.downloading ?? 0);

  const drifted = data.files.filter((f) => f.reachable && f.naming && !f.naming.conforms);
  const extra = data.extra_copies;
  const issues: Issue[] = [];
  if (fresh.state?.gone) issues.push(goneIssue('movie'));
  if (stuck) {
    issues.push({
      key: 'stuck',
      tone: 'warn',
      title: stuck === 1 ? 'A download for this movie is stuck' : `${stuck} downloads are stuck`,
      detail: 'The last tries failed. Search again to pick another release.',
      action: b.manualSearch
        ? { label: 'Manual search', onClick: () => b.manualSearch?.('movie') }
        : undefined,
    });
  } else if (moving) {
    issues.push({
      key: 'moving',
      tone: 'info',
      title: 'Downloading now',
      detail: 'A grab for this movie is on its way. It shows here when it lands.',
    });
  }
  if (data.identity.tmdb_id && data.identity.match_status === 'review') {
    issues.push(
      goneIdIssue('movie', data.identity.tmdb_id, data.can_manage, () => setFixing(true)),
    );
  }
  if (!data.identity.tmdb_id) {
    issues.push({
      key: 'match',
      tone: 'warn',
      title: 'SoulSync couldn’t tell which movie this is',
      detail: 'Artwork, cast and upgrades are guesswork until it is matched.',
      action: data.can_manage
        ? { label: 'Find the right title', onClick: () => setFixing(true) }
        : undefined,
    });
  }
  if (best && q.meets === false) {
    issues.push({
      key: 'quality',
      tone: 'warn',
      title: q.reasons?.find((r) => !r.ok)?.text ?? `Below your ${q.cutoff_label} target`,
      detail:
        'Looking for an upgrade puts it on the wishlist. A better copy replaces this file when one turns up.',
      action: data.identity.tmdb_id
        ? { label: 'Look for an upgrade', onClick: () => void upgrade(), busy }
        : undefined,
    });
  }
  if (extra && extra.files > 0) {
    issues.push({
      key: 'copies',
      tone: 'info',
      title: `${plural(extra.files, 'extra copy', 'extra copies')} of this movie`,
      detail: `${formatBytes(extra.size_bytes) || 'No space'} held by copies you don’t need${
        data.copies.spans_drives ? ', on different drives' : ''
      }.`,
      action: data.can_manage
        ? { label: 'Keep the best…', onClick: () => setCopies(true) }
        : undefined,
    });
  }
  if (drifted.length) {
    issues.push({
      key: 'naming',
      tone: 'info',
      title: `${plural(drifted.length, 'file')} not named by your template`,
      detail: drifted[0] ? namingChangeText(drifted[0]) : undefined,
      action: data.can_manage
        ? {
            label: drifted.length === 1 ? 'Rename' : 'Rename all',
            onClick: () =>
              drifted.length === 1 && drifted[0] ? onRename(drifted[0]) : setCommand('rename'),
          }
        : undefined,
    });
  }

  // the page's library line: what the summary card used to say, in one row.
  // on the page it sits in the hero (a slot the page hands over); in a test or
  // an older shell with no slot it leads the panel instead.
  const line = (
    <div className={s.libLine} data-card="have">
      {best ? (
        <>
          <ResBadge label={best.resolution_label} size="lg" />
          <span className={s.libFact}>
            {plural(data.files.length, 'copy', 'copies')} · {formatBytes(data.summary.size_bytes)}
            {data.copies.roots.length > 1 ? ` on ${data.copies.roots.length} drives` : ''}
          </span>
          {(data.libraries?.length ?? 0) > 1 ? (
            <span className={s.libFact} data-libraries="">
              In {(data.libraries ?? []).map((l) => l.name).join(' and ')}
            </span>
          ) : null}
          <span className={s.libFact} data-tone={q.meets === false ? 'warn' : 'ok'}>
            {q.meets === false
              ? (q.reasons?.find((r) => !r.ok)?.text ?? `Below your ${q.cutoff_label} target`)
              : `Meets your ${q.cutoff_label} target`}
          </span>
        </>
      ) : (
        <span className={s.libFact}>No files on record for this movie.</span>
      )}
      <LeavingFact leaving={data.leaving} />
      <span className={s.libDim}>{q.profile_name} profile</span>
      {data.summary.added_at ? (
        <span className={s.libDim}>Added {dateLabel(data.summary.added_at)}</span>
      ) : null}
      {!data.identity.tmdb_id ? (
        <Chip tone="warn">Not matched</Chip>
      ) : (
        <span className={s.libDim}>
          TMDB {data.identity.tmdb_id}
          {data.identity.imdb_id ? ` · IMDb ${data.identity.imdb_id}` : ''}
        </span>
      )}
      {data.identity.fixed ? <Chip tone="ok">Fixed by you</Chip> : null}
      {data.can_manage ? (
        <span className={s.libLinks}>
          <PadlockButton
            kind="movie"
            id={data.id}
            locked={Boolean(data.locked)}
            onChanged={reload}
          />
          {b.openManage ? (
            <button type="button" className={s.linkBtn} onClick={() => b.openManage?.()}>
              Quality and download settings
            </button>
          ) : null}
          <button type="button" className={s.linkBtn} onClick={() => setFixing(true)}>
            {data.identity.tmdb_id ? 'Fix match' : 'Find the right title'}
          </button>
          <button type="button" className={s.linkBtn} onClick={() => setCommand('history')}>
            File history
          </button>
          {data.identity.fixed ? (
            <button type="button" className={s.linkBtn} onClick={onRelease}>
              Use the server’s match again
            </button>
          ) : null}
          <FreshLine fresh={fresh} />
        </span>
      ) : null}
    </div>
  );

  return (
    <div className={s.tab} data-layout="page">
      {heroSlot ? createPortal(line, heroSlot) : line}

      <Attention issues={issues} />

      <section>
        <div className={s.sectionHead}>
          <h3 className={s.sectionTitle}>
            Files <span className={s.count}>{data.files.length}</span>
          </h3>
          <span className={s.headActions}>
            {data.can_manage && data.files.length ? (
              <button type="button" className={s.quietBtn} onClick={() => setCommand('move')}>
                Move to another drive or library…
              </button>
            ) : null}
            {b.manualSearch ? (
              <button
                type="button"
                className={q.meets === false ? s.btnPrimary : s.btn}
                onClick={() => b.manualSearch?.('movie')}
              >
                {q.meets === false ? 'Find an upgrade' : 'Manual search'}
              </button>
            ) : null}
          </span>
        </div>
        <FileCards files={data.files} actions={actions} label="File" />
        {movingCopy ? (
          <MoveTitleDialog
            kind="movie"
            id={data.id}
            fileIds={[movingCopy.id]}
            onClose={() => setMovingCopy(null)}
          />
        ) : null}
      </section>

      {data.files.length ? (
        <MarkersPanel kind="movie" itemId={data.id} canManage={data.can_manage} />
      ) : null}

      <Extras kind="movie" id={data.id} extras={data.extras} />

      {fileDialogs}
      <TitleDialogs
        kind="movie"
        id={data.id}
        fileIds={data.files.map((f) => f.id)}
        open={command}
        setOpen={setCommand}
        reload={reload}
      />

      {fixing ? (
        <FixMatchDialog
          kind="movie"
          id={data.id}
          title={data.title}
          year={data.year}
          onClose={() => setFixing(false)}
          onFixed={() => {
            setFixing(false);
            b.reloadPage?.();
            reload();
          }}
        />
      ) : null}
      {copies ? (
        <CopiesDialog
          kind="movie"
          id={data.id}
          recycle={data.recycle}
          onClose={() => setCopies(false)}
          onDone={() => {
            setCopies(false);
            reload();
          }}
        />
      ) : null}
      {aiSubs ? (
        <AiSubtitlesDialog
          kind="movie"
          id={data.id}
          title={data.title}
          onClose={() => setAiSubs(false)}
          onReady={reload}
        />
      ) : null}
    </div>
  );
}

/* ── show ─────────────────────────────────────────────────────────────────── */

function wishOf(showId: number, season: LibrarySeason, ep: LibraryEpisode): WishEpisode {
  return {
    season_number: season.season_number,
    episode_number: ep.episode_number,
    title: ep.title,
    air_date: ep.air_date,
    still_url: ep.has_still ? `/api/video/poster/episode/${ep.id}` : null,
    season_poster_url:
      season.has_poster && season.id != null
        ? `/api/video/poster/season/${season.id}`
        : `/api/video/poster/show/${showId}`,
  };
}

function ShowView({
  data,
  reload,
  page,
}: {
  data: ShowLibrary;
  reload: () => void;
  /** where the page wants each part; without one it all renders in place */
  page: PageSlots;
}) {
  const { fixing, setFixing, onRelease } = useIdentity('show', data.id, reload);
  const [copies, setCopies] = useState(false);
  const [consolidating, setConsolidating] = useState(false);
  const [job, setJob] = useState<ConsolidateState | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const sm = data.summary;
  // every aired episode, hunted or not: the unmonitored gaps are still gaps
  const aired = sm.owned + sm.missing + (sm.missing_unmonitored ?? 0);
  const q = data.quality;
  const tmdb = data.identity.tmdb_id;

  // a move started earlier (or from another tab) is still this show's news
  useEffect(() => {
    if (!data.can_manage || sm.folders.length < 2) return;
    let live = true;
    fetchConsolidateState(data.id)
      .then((state) => live && setJob(state.known && state.running ? state : null))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [data.id, data.can_manage, sm.folders.length]);

  const wish = useCallback(
    async (episodes: WishEpisode[], what: string) => {
      if (!tmdb || !episodes.length) return;
      try {
        await wishlistEpisodes({ tmdb_id: tmdb, title: data.title, library_id: data.id }, episodes);
        toast(`${plural(episodes.length, 'episode')} on the wishlist and searching. ${what}`);
      } catch (e) {
        toast((e as Error).message || 'Couldn’t start the search', 'error');
      }
    },
    [tmdb, data.title, data.id],
  );

  const below = useMemo(
    () =>
      data.seasons.flatMap((season) =>
        season.episodes
          .filter((ep) => ep.files.length && ep.files.every((f) => f.below_cutoff))
          .map((ep) => wishOf(data.id, season, ep)),
      ),
    [data],
  );
  // #2177: missing is what SoulSync hunts, like sonarr's: aired, no file and
  // monitored. a gap in a season you turned off is still said, quieter, and
  // Get missing never grabs it
  const { missing, unmonitored } = useMemo(() => {
    const want: WishEpisode[] = [];
    const off = { count: 0, inOffSeasons: true };
    for (const season of data.seasons) {
      // #2284: specials count when they are monitored (the Monitor Specials
      // setting, or the season's own switch), as the show's card counts
      // them. they were skipped here whatever the switch said, so the card
      // showed a gap this page never mentioned. unmonitored specials are the
      // normal case and are not a gap worth saying.
      const special = season.season_number === 0;
      for (const ep of season.episodes) {
        if (ep.has_file || !ep.aired) continue;
        if (ep.monitored) {
          want.push(wishOf(data.id, season, ep));
        } else if (special) {
          continue;
        } else {
          off.count += 1;
          if (season.monitored) off.inOffSeasons = false;
        }
      }
    }
    return { missing: want, unmonitored: off };
  }, [data]);

  const run = async (key: string, episodes: WishEpisode[], what: string) => {
    setBusy(key);
    await wish(episodes, what);
    setBusy(null);
  };

  // the episode list is a React root of its own: it reads the show from here
  useEffect(() => {
    showData.set(data);
  }, [data]);
  useEffect(
    () => () => {
      if (showData.get()?.id === data.id) showData.set(null);
    },
    [data.id],
  );
  const [command, setCommand] = usePageCommands();
  const fresh = useFreshness('show', data.id, reload);
  const allFiles = useMemo(
    () =>
      data.seasons.flatMap((season) => season.episodes.flatMap((ep) => ep.files.map((f) => f.id))),
    [data],
  );

  // grabs that are running or stuck (the page's old second block)
  const [acq, setAcq] = useState<AcquisitionState | null>(null);
  useEffect(() => {
    let live = true;
    fetchAcquisition('show', data.id)
      .then((state) => live && setAcq(state))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [data]);
  const stuck = acq?.counts?.failed ?? 0;
  const moving = (acq?.counts?.queued ?? 0) + (acq?.counts?.downloading ?? 0);

  const extra = data.extra_copies;
  const issues: Issue[] = [];
  if (fresh.state?.gone) issues.push(goneIssue('show'));
  if (stuck) {
    issues.push({
      key: 'stuck',
      tone: 'warn',
      title: `${plural(stuck, 'download')} stuck`,
      detail:
        'The last tries failed. A season’s menu has Clear failures, which searches every source again.',
    });
  }
  if (moving) {
    issues.push({
      key: 'moving',
      tone: 'info',
      title: `${plural(moving, 'episode')} downloading now`,
      detail: 'Each one shows its progress on its own row below.',
    });
  }
  if (tmdb && data.identity.match_status === 'review') {
    issues.push(goneIdIssue('show', tmdb, data.can_manage, () => setFixing(true)));
  }
  if (!tmdb) {
    issues.push({
      key: 'match',
      tone: 'warn',
      title: 'SoulSync couldn’t tell which show this is',
      detail: 'Artwork, episodes and upgrades are guesswork until it is matched.',
      action: data.can_manage
        ? { label: 'Find the right title', onClick: () => setFixing(true) }
        : undefined,
    });
  }
  if (missing.length) {
    issues.push({
      key: 'missing',
      tone: 'warn',
      title: `${plural(missing.length, 'aired episode')} missing`,
      detail: `Getting them puts each on the wishlist and searches now.${
        unmonitored.count
          ? unmonitored.inOffSeasons
            ? ` ${unmonitored.count} more in unmonitored seasons are left alone.`
            : ` ${unmonitored.count} more aren’t monitored, so they’re left alone.`
          : ''
      }`,
      action: tmdb
        ? {
            label: 'Get missing',
            busy: busy === 'missing',
            onClick: () => void run('missing', missing, 'Each one is grabbed as it turns up.'),
          }
        : undefined,
    });
  }
  if (q.below_cutoff) {
    issues.push({
      key: 'quality',
      tone: 'warn',
      title: `${plural(q.below_cutoff, 'file')} below your ${q.cutoff_label} target`,
      detail:
        'Looking for upgrades puts those episodes on the wishlist. A better copy replaces the file when one turns up.',
      action:
        tmdb && below.length
          ? {
              label: 'Look for upgrades',
              busy: busy === 'quality',
              onClick: () =>
                void run('quality', below, 'A better copy replaces the file when it lands.'),
            }
          : undefined,
    });
  }
  if (extra && extra.files > 0) {
    issues.push({
      key: 'copies',
      tone: 'info',
      title: `${plural(extra.titles, 'episode has', 'episodes have')} more than one copy`,
      detail: `${plural(extra.files, 'extra file')} holding ${formatBytes(extra.size_bytes) || 'no space'}.`,
      action: data.can_manage
        ? { label: 'Keep the best…', onClick: () => setCopies(true) }
        : undefined,
    });
  }
  if (sm.folders.length > 1) {
    issues.push({
      key: 'folders',
      tone: 'info',
      title: job?.running
        ? `Bringing it into one folder: ${job.done ?? 0} of ${job.total ?? 0} moved`
        : `Split across ${sm.folders.length} folders`,
      detail: job?.running
        ? job.current || undefined
        : `${sm.folders
            .slice(0, 3)
            .map((f) => `${f.files} in ${driveLabel(f.root) || f.name || 'a folder'}`)
            .join(', ')}${sm.folders.length > 3 ? ' and more' : ''}.`,
      action: data.can_manage
        ? {
            label: job?.running ? 'Show progress' : 'Bring together…',
            onClick: () => setConsolidating(true),
          }
        : undefined,
    });
  }

  const folders =
    data.can_manage && sm.folders.length ? (
      <section>
        <div className={s.sectionHead}>
          <h3 className={s.sectionTitle}>
            Where it lives <span className={s.count}>{sm.folders.length}</span>
          </h3>
          <button type="button" className={s.btn} onClick={() => setCommand('move')}>
            Move to another drive or library…
          </button>
        </div>
        <ul className={s.folders}>
          {sm.folders.map((fo) => (
            <li key={fo.path ?? ''} className={s.folder}>
              <span className={s.folderIcon} aria-hidden="true" />
              <div className={s.folderBody}>
                <div className={s.folderName}>
                  {driveLabel(fo.root) ? (
                    <span className={s.drive}>{driveLabel(fo.root)}</span>
                  ) : null}
                  {fo.name || folderName(fo.path)}
                  {fo.main && sm.folders.length > 1 ? <Chip tone="muted">Most files</Chip> : null}
                </div>
                <div className={s.path} title={fo.path ?? ''}>
                  {fo.path}
                </div>
              </div>
              <span className={s.folderCount}>
                {plural(fo.files, 'file')}
                {fo.size_bytes ? ` · ${formatBytes(fo.size_bytes)}` : ''}
              </span>
              {fo.path ? (
                <button
                  type="button"
                  className={s.quietBtn}
                  onClick={() => void copyText(fo.path ?? '')}
                >
                  Copy path
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      </section>
    ) : null;

  // the page's library line: what the summary card says, in one row, for the
  // hero. the episode list is the page's own, so the season list is not drawn.
  const line = (
    <div className={s.libLine} data-card="have">
      <span className={s.libCount}>
        <b>{sm.owned}</b> of {aired || sm.total} aired episodes
      </span>
      {unmonitored.count ? (
        <span className={s.libDim} data-part="unmonitored">
          {unmonitored.count}{' '}
          {unmonitored.inOffSeasons ? 'in unmonitored seasons' : 'not monitored'}
        </span>
      ) : null}
      <span className={s.libFact}>{formatBytes(sm.size_bytes) || 'no files'}</span>
      <LeavingFact leaving={data.leaving} />
      {sm.res_mix.length ? (
        <span className={s.libMix}>
          <span
            className={s.mixBar}
            role="img"
            aria-label={sm.res_mix.map((m) => `${m.count} ${m.label}`).join(', ')}
          >
            {sm.res_mix.map((m) => (
              <span
                key={m.label}
                className={s.mixSeg}
                data-tone={resolutionTone(m.label)}
                style={{ flexGrow: m.count }}
              />
            ))}
          </span>
          {sm.res_mix.map((m) => `${m.label} ${m.count}`).join(' · ')}
        </span>
      ) : null}
      <span className={s.libDim}>
        Target {q.cutoff_label} · {q.profile_name} profile
      </span>
      {!tmdb ? <Chip tone="warn">Not matched</Chip> : <span className={s.libDim}>TMDB {tmdb}</span>}
      {data.identity.fixed ? <Chip tone="ok">Fixed by you</Chip> : null}
      {data.can_manage ? (
        <span className={s.libLinks}>
          <PadlockButton
            kind="show"
            id={data.id}
            locked={Boolean(data.locked)}
            onChanged={reload}
          />
          {bridge().openManage ? (
            <button type="button" className={s.linkBtn} onClick={() => bridge().openManage?.()}>
              Quality and download settings
            </button>
          ) : null}
          <button type="button" className={s.linkBtn} onClick={() => setFixing(true)}>
            {tmdb ? 'Fix match' : 'Find the right title'}
          </button>
          <button type="button" className={s.linkBtn} onClick={() => setCommand('history')}>
            File history
          </button>
          {data.identity.fixed ? (
            <button type="button" className={s.linkBtn} onClick={onRelease}>
              Use the server’s match again
            </button>
          ) : null}
          <FreshLine fresh={fresh} />
        </span>
      ) : null}
    </div>
  );

  const dialogs = (
    <>
      {fixing ? (
        <FixMatchDialog
          kind="show"
          id={data.id}
          title={data.title}
          year={data.year}
          onClose={() => setFixing(false)}
          onFixed={() => {
            setFixing(false);
            bridge().reloadPage?.();
            reload();
          }}
        />
      ) : null}
      {copies ? (
        <CopiesDialog
          kind="show"
          id={data.id}
          recycle={data.recycle}
          onClose={() => setCopies(false)}
          onDone={() => {
            setCopies(false);
            reload();
          }}
        />
      ) : null}
      {consolidating ? (
        <ConsolidateDialog
          show={data}
          running={job}
          onClose={() => {
            setConsolidating(false);
            fetchConsolidateState(data.id)
              .then((state) => setJob(state.known && state.running ? state : null))
              .catch(() => {});
          }}
          onDone={() => {
            setConsolidating(false);
            setJob(null);
            reload();
          }}
        />
      ) : null}
    </>
  );

  return (
    <div className={s.tab} data-layout="page">
      {page.hero ? createPortal(line, page.hero) : line}
      <Attention issues={issues} />
      <Extras
        kind="show"
        id={data.id}
        extras={data.extras}
        specials={data.seasons
          .filter((se) => se.season_number === 0)
          .flatMap((se) => se.episodes)
          .filter((ep) => !ep.has_file)}
        onFiled={reload}
      />
      {page.foot ? createPortal(folders, page.foot) : folders}
      {dialogs}
      <TitleDialogs
        kind="show"
        id={data.id}
        fileIds={allFiles}
        open={command}
        setOpen={setCommand}
        reload={reload}
      />
    </div>
  );
}

/* ── the tab ──────────────────────────────────────────────────────────────── */

export function LibraryTab({
  kind,
  id,
  heroSlot,
  slots,
}: {
  kind: TitleKind;
  id: number;
  /** where the page wants the library line: an element in its hero */
  heroSlot?: HTMLElement | null;
  /** the one-page layout: where the page wants each part (a show needs all three) */
  slots?: PageSlots | null;
}) {
  const [data, setData] = useState<TitleLibrary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const seq = useRef(0);

  // a show's episodes come back with their files from the database; the
  // disk checks are asked per season by whichever episode is opened
  const load = useCallback(() => {
    const mine = ++seq.current;
    fetchTitleLibrary(kind, id, null)
      .then((res) => {
        if (mine !== seq.current) return;
        setData(res);
        setError(null);
      })
      .catch((e: Error) => {
        if (mine !== seq.current) return;
        setError(e.message || 'Couldn’t read this title’s files');
      });
  }, [kind, id]);

  useEffect(() => {
    setData(null);
    load();
    return forgetCommand;
  }, [load]);

  // a change made anywhere on the page (an episode's own cards are their own
  // React root) reaches every reader through the store
  const reload = useCallback(() => invalidate(kind, id), [kind, id]);
  useEffect(
    () =>
      onInvalidate((changedKind, changedId) => {
        if (changedKind === kind && changedId === id) load();
      }),
    [kind, id, load],
  );

  if (error && !data) {
    return (
      <div className={s.tab}>
        <p className={s.empty}>{error}</p>
      </div>
    );
  }
  if (!data) {
    return (
      <div className={s.tab} aria-busy="true">
        <div className={s.skeleton} />
        <div className={s.skeletonRow} />
        <div className={s.skeletonRow} />
      </div>
    );
  }
  if (data.kind === 'movie') {
    return <MovieView data={data} reload={reload} heroSlot={slots?.hero ?? heroSlot} />;
  }
  return <ShowView data={data} reload={reload} page={slots ?? {}} />;
}
