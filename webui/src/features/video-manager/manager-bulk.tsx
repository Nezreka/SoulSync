/**
 * the bar that acts on whatever is selected.
 *
 * the few things people do most sit on the bar; everything else is one menu
 * away. anything that moves or removes files shows what it will do first.
 */

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { SETTINGS_ENTRIES, landSetting } from '@/features/settings/search-entries';

import type { BulkAction, BulkStatus, Facets, Side, TitleKind, Undoable, ViewMode } from './types';

import {
  type CollectionRef,
  type DeletePreview,
  type RenameChange,
  type RenamePreview,
  fetchBulkStatus,
  fetchCollections,
  fetchDeletePreview,
  fetchFilesRenamePreview,
  fetchRenamePreview,
  startBulk,
} from './api';
import { formatSize, noun, plural } from './format';
import { MoveDialog } from './manager-extras';
import { kindOf } from './types';
import s from './video-manager.module.css';

function toast(message: string, type: 'success' | 'error' | 'info' | 'warning' = 'success') {
  window.showToast?.(message, type);
}

type Ask =
  | { kind: 'rename' }
  | { kind: 'delete' }
  | { kind: 'profile' }
  | { kind: 'genre'; remove: boolean }
  | { kind: 'rating' }
  | { kind: 'series' }
  | { kind: 'collection' }
  | { kind: 'move' }
  | null;

/** what a finished job says about itself */
export function describeDone(status: BulkStatus, side: Side): string {
  const titles = `${status.ok.toLocaleString()} ${noun(side, status.ok)}`;
  const failed =
    (status.failed ? `, ${status.failed.toLocaleString()} could not be done` : '') +
    (status.held ? `, ${plural(status.held, 'locked title', 'locked titles')} left alone` : '');
  switch (status.action) {
    case 'rename':
      return `${plural(status.changed ?? 0, 'file', 'files')} renamed${failed}`;
    case 'move':
      return `${plural(status.changed ?? 0, 'file', 'files')} moved${failed}`;
    case 'wish':
      return status.changed
        ? `${plural(status.changed, 'item', 'items')} added to your Wishlist${failed}`
        : `Nothing to add: the Wishlist already has them${failed}`;
    case 'subtitles':
      return status.changed
        ? `${plural(status.changed, 'subtitle', 'subtitles')} queued${failed}`
        : `No subtitles are missing${failed}`;
    case 'delete':
      return `${plural(status.changed ?? status.ok, 'title', 'titles')} deleted${failed}`;
    default:
      return `${status.label || 'Done'}: ${titles}${failed}`;
  }
}

function Menu({
  label,
  children,
  align = 'left',
}: {
  label: ReactNode;
  children: (close: () => void) => ReactNode;
  align?: 'left' | 'right';
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const key = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('mousedown', close);
      document.removeEventListener('keydown', key);
    };
  }, [open]);
  return (
    <div className={s.menuWrap} ref={ref}>
      <button
        type="button"
        className={s.barBtn}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {label}
        <svg viewBox="0 0 12 12" aria-hidden="true">
          <path
            d="M3 4.5l3 3 3-3"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.5}
            strokeLinecap="round"
          />
        </svg>
      </button>
      {open ? (
        <div className={s.menu} role="menu" data-align={align}>
          {children(() => setOpen(false))}
        </div>
      ) : null}
    </div>
  );
}

function Item({
  children,
  onSelect,
  danger,
}: {
  children: ReactNode;
  onSelect: () => void;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      className={s.menuItem}
      data-danger={danger || undefined}
      onClick={onSelect}
    >
      {children}
    </button>
  );
}

export function BulkBar({
  side,
  view,
  ids,
  facets,
  videoLibrary = '',
  libraryName = '',
  onClear,
  onDone,
}: {
  side: Side;
  view: ViewMode;
  ids: number[];
  facets: Facets | null;
  /** the library filter the page has on: a rename keeps to its files (#2660) */
  videoLibrary?: string;
  /** its name, said beside the count so what a bulk action touches is plain (#2655) */
  libraryName?: string;
  onClear: () => void;
  /** a run that moved files hands back what Undo would reverse */
  onDone: (undoable?: Undoable) => void;
}) {
  const kind: TitleKind = kindOf(side);
  const [ask, setAsk] = useState<Ask>(null);
  const [job, setJob] = useState<BulkStatus | null>(null);
  const timer = useRef<number | null>(null);
  const files = view === 'files';

  useEffect(
    () => () => {
      if (timer.current) window.clearTimeout(timer.current);
    },
    [],
  );

  const follow = useCallback(() => {
    const tick = async () => {
      try {
        const status = await fetchBulkStatus();
        setJob(status);
        if (status.running) {
          timer.current = window.setTimeout(() => void tick(), 600);
          return;
        }
        setJob(null);
        const said = describeDone(status, side);
        if (status.error) toast(status.error, 'error');
        else toast(said, status.failed ? 'warning' : 'success');
        if (status.action === 'wish')
          document.dispatchEvent(new CustomEvent('soulsync:video-wishlist-changed'));
        onDone(status.batch && status.changed ? { batch: status.batch, text: said } : undefined);
      } catch {
        setJob(null);
        onDone();
      }
    };
    void tick();
  }, [onDone, side]);

  const run = useCallback(
    async (action: BulkAction, params: Record<string, unknown> = {}) => {
      setAsk(null);
      try {
        const res = await startBulk(kind, ids, action, params);
        if (action === 'collection_add') {
          toast(`${plural(res.added ?? 0, 'title', 'titles')} added to the collection`);
          onDone();
          return;
        }
        setJob({ running: true, done: 0, total: ids.length, ok: 0, failed: 0, label: res.label });
        follow();
      } catch (e) {
        toast(e instanceof Error ? e.message : 'That could not be started', 'error');
      }
    },
    [follow, ids, kind, onDone],
  );

  /** the files view acts on files themselves; a rename names the files it
   *  keeps from the preview */
  const runFiles = async (action: 'rename' | 'delete', fileIds: number[] = ids) => {
    setAsk(null);
    if (action === 'delete') {
      const yes = await window.showConfirmDialog?.({
        title: `Delete ${plural(ids.length, 'file', 'files')}`,
        message:
          'The files go to the recycle folder when one is set up, otherwise they are deleted. The titles stay in your library.',
        confirmText: 'Delete',
        destructive: true,
      });
      if (!yes) return;
    }
    try {
      const response = await fetch('/api/video/files/bulk', {
        method: 'POST',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, file_ids: fileIds, kind }),
      });
      const data = (await response.json()) as {
        success?: boolean;
        done?: number;
        unchanged?: number;
        failed?: number;
        error?: string;
        batch?: string | null;
      };
      if (!response.ok || !data.success) throw new Error(data.error || 'That did not work');
      const verb = action === 'rename' ? 'renamed' : 'deleted';
      const said =
        `${plural(data.done ?? 0, 'file', 'files')} ${verb}` +
        (data.unchanged ? `, ${data.unchanged} already right` : '') +
        (data.failed ? `, ${data.failed} could not be done` : '');
      toast(said, data.failed ? 'warning' : 'success');
      onDone(data.batch ? { batch: data.batch, text: said } : undefined);
    } catch (e) {
      toast(e instanceof Error ? e.message : 'That did not work', 'error');
    }
  };

  const running = Boolean(job?.running);
  const pct = job && job.total ? Math.round((100 * job.done) / job.total) : 0;

  return (
    <>
      <div className={s.bar} role="region" aria-label="Selection">
        {running ? (
          <div className={s.barJob}>
            <span className={s.barLabel}>{job?.label || 'Working'}</span>
            <span className={s.barTrack} aria-hidden="true">
              <span style={{ width: `${pct}%` }} />
            </span>
            <span className={s.barCount}>
              {job?.done ?? 0} / {job?.total ?? ids.length}
            </span>
          </div>
        ) : (
          <>
            <span className={s.barCount}>
              <b>{ids.length.toLocaleString()}</b> selected
              {libraryName ? ` in ${libraryName}` : ''}
            </span>
            <div className={s.barActions}>
              {files ? (
                <>
                  <button
                    type="button"
                    className={s.barBtn}
                    onClick={() => setAsk({ kind: 'rename' })}
                  >
                    Rename to template
                  </button>
                  <button
                    type="button"
                    className={s.barBtn}
                    data-danger=""
                    onClick={() => void runFiles('delete')}
                  >
                    Delete files
                  </button>
                </>
              ) : (
                <>
                  <Menu label="Monitor">
                    {(close) => (
                      <>
                        <Item onSelect={() => (close(), void run('monitored', { value: true }))}>
                          Monitor
                        </Item>
                        <Item onSelect={() => (close(), void run('monitored', { value: false }))}>
                          Stop monitoring
                        </Item>
                      </>
                    )}
                  </Menu>
                  <button
                    type="button"
                    className={s.barBtn}
                    onClick={() => void run('wish', { mode: 'missing' })}
                  >
                    Get missing
                  </button>
                  <button
                    type="button"
                    className={s.barBtn}
                    onClick={() => void run('wish', { mode: 'upgrade' })}
                  >
                    Look for upgrades
                  </button>
                  <button
                    type="button"
                    className={s.barBtn}
                    onClick={() => setAsk({ kind: 'rename' })}
                  >
                    Rename
                  </button>
                  <Menu label="More" align="right">
                    {(close) => (
                      <>
                        <p className={s.menuHead}>Acquisition</p>
                        <Item onSelect={() => (close(), setAsk({ kind: 'profile' }))}>
                          Quality profile
                        </Item>
                        <Item onSelect={() => (close(), void run('subtitles'))}>
                          Fetch missing subtitles
                        </Item>
                        {kind === 'show' ? (
                          <Item onSelect={() => (close(), setAsk({ kind: 'series' }))}>
                            Series type
                          </Item>
                        ) : null}
                        <p className={s.menuHead}>Details</p>
                        <Item onSelect={() => (close(), setAsk({ kind: 'genre', remove: false }))}>
                          Add a genre
                        </Item>
                        <Item onSelect={() => (close(), setAsk({ kind: 'genre', remove: true }))}>
                          Remove a genre
                        </Item>
                        <Item onSelect={() => (close(), setAsk({ kind: 'rating' }))}>
                          Content rating
                        </Item>
                        <Item onSelect={() => (close(), setAsk({ kind: 'collection' }))}>
                          Add to a collection
                        </Item>
                        <Item onSelect={() => (close(), void run('refresh_art'))}>
                          Refresh artwork
                        </Item>
                        <Item onSelect={() => (close(), void run('rematch'))}>Identify again</Item>
                        <p className={s.menuHead}>Files</p>
                        <Item onSelect={() => (close(), setAsk({ kind: 'move' }))}>
                          Move to another drive or library
                        </Item>
                        <p className={s.menuHead}>Padlock</p>
                        <Item onSelect={() => (close(), void run('lock', { value: true }))}>
                          Lock
                        </Item>
                        <Item onSelect={() => (close(), void run('lock', { value: false }))}>
                          Unlock
                        </Item>
                        <p className={s.menuHead}>Watched</p>
                        <Item onSelect={() => (close(), void run('watched', { value: true }))}>
                          Mark watched
                        </Item>
                        <Item onSelect={() => (close(), void run('watched', { value: false }))}>
                          Mark unwatched
                        </Item>
                        <p className={s.menuHead}>Remove</p>
                        <Item danger onSelect={() => (close(), setAsk({ kind: 'delete' }))}>
                          Delete from library
                        </Item>
                      </>
                    )}
                  </Menu>
                </>
              )}
            </div>
            <button
              type="button"
              className={s.barClose}
              aria-label="Clear the selection"
              title="Clear"
              onClick={onClear}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth={2}
                aria-hidden="true"
              >
                <path d="M6 6l12 12M18 6L6 18" strokeLinecap="round" />
              </svg>
            </button>
          </>
        )}
      </div>

      {ask?.kind === 'rename' ? (
        <RenameDialog
          kind={kind}
          ids={ids}
          files={files}
          videoLibrary={videoLibrary}
          onClose={() => setAsk(null)}
          onRunTitles={() =>
            void run('rename', videoLibrary ? { video_library: Number(videoLibrary) } : {})
          }
          onRunFiles={(fileIds) => void runFiles('rename', fileIds)}
        />
      ) : null}
      {ask?.kind === 'delete' ? (
        <DeleteDialog
          kind={kind}
          side={side}
          ids={ids}
          onClose={() => setAsk(null)}
          onRun={() => void run('delete', { confirm: ids.length })}
        />
      ) : null}
      {ask?.kind === 'profile' ? (
        <ChoiceDialog
          title="Quality profile"
          note={`For ${ids.length.toLocaleString()} ${noun(side, ids.length)}. What they already have stays; searches and upgrades follow the new profile.`}
          options={[
            { value: '', label: 'Default' },
            ...(facets?.quality_profiles ?? []).map((p) => ({
              value: String(p.id),
              label: p.name,
            })),
          ]}
          confirm="Set profile"
          onClose={() => setAsk(null)}
          onRun={(value) =>
            void run('quality_profile', { profile_id: value ? Number(value) : null })
          }
        />
      ) : null}
      {ask?.kind === 'series' ? (
        <ChoiceDialog
          title="Series type"
          note="How releases of these shows are named, which decides how they are searched for."
          options={[
            { value: 'standard', label: 'Standard (S01E02)' },
            { value: 'daily', label: 'Daily (by air date)' },
            { value: 'anime', label: 'Anime (absolute numbers)' },
          ]}
          confirm="Set type"
          onClose={() => setAsk(null)}
          onRun={(value) => void run('series_type', { value })}
        />
      ) : null}
      {ask?.kind === 'genre' ? (
        <TextDialog
          title={ask.remove ? 'Remove a genre' : 'Add a genre'}
          note={`${ask.remove ? 'From' : 'To'} ${ids.length.toLocaleString()} ${noun(side, ids.length)}. The genre is locked on each, so a scan does not undo it.`}
          placeholder="Genre"
          suggestions={(facets?.genres ?? []).map((g) => g.value)}
          confirm={ask.remove ? 'Remove' : 'Add'}
          onClose={() => setAsk(null)}
          onRun={(genre) => void run(ask.remove ? 'genre_remove' : 'genre_add', { genre })}
        />
      ) : null}
      {ask?.kind === 'rating' ? (
        <TextDialog
          title="Content rating"
          note={`For ${ids.length.toLocaleString()} ${noun(side, ids.length)}.`}
          placeholder={kind === 'show' ? 'TV-14' : 'PG-13'}
          suggestions={
            kind === 'show'
              ? ['TV-Y', 'TV-Y7', 'TV-G', 'TV-PG', 'TV-14', 'TV-MA']
              : ['G', 'PG', 'PG-13', 'R', 'NC-17']
          }
          confirm="Set rating"
          onClose={() => setAsk(null)}
          onRun={(value) => void run('content_rating', { value })}
        />
      ) : null}
      {ask?.kind === 'move' ? (
        <MoveDialog
          kind={kind}
          side={side}
          ids={ids}
          onClose={() => setAsk(null)}
          onRun={(target) =>
            void run('move', {
              library_id: target.libraryId,
              folder: target.folder,
              adopt_profile: Boolean(target.adoptProfile),
            })
          }
        />
      ) : null}
      {ask?.kind === 'collection' ? (
        <CollectionDialog
          kind={kind}
          onClose={() => setAsk(null)}
          onRun={(id) => void run('collection_add', { collection_id: id })}
        />
      ) : null}
    </>
  );
}

/* ── the dialogs ──────────────────────────────────────────────────────────── */

function Frame({
  title,
  children,
  footer,
  onClose,
}: {
  title: string;
  children: ReactNode;
  footer: ReactNode;
  onClose: () => void;
}) {
  return (
    <DialogFrame open onOpenChange={(open) => !open && onClose()} className={s.dialog}>
      <DialogHeader title={title} closeLabel="Close" compact />
      <DialogBody>
        <div className={s.dialogBody}>{children}</div>
      </DialogBody>
      <DialogFooter>{footer}</DialogFooter>
    </DialogFrame>
  );
}

const CHANGE_WORDS: Record<NonNullable<RenameChange['change']>, string> = {
  none: '',
  folder: 'Folder',
  name: 'File name',
  both: 'Folder and file name',
  case: 'Letter case',
};

function openLibraryTemplates() {
  const entry = SETTINGS_ENTRIES.find((e) => e.label === 'Video library folders');
  if (entry) void landSetting(entry, 'video');
}

/** what a rename does before anything moves: the paths under the library
 *  folder side by side, what part of each changes, and which to leave (#2660) */
function RenameDialog({
  kind,
  ids,
  files,
  videoLibrary,
  onClose,
  onRunTitles,
  onRunFiles,
}: {
  kind: TitleKind;
  ids: number[];
  /** ids are files (the files view), not titles */
  files: boolean;
  videoLibrary: string;
  onClose: () => void;
  onRunTitles: () => void;
  onRunFiles: (fileIds: number[]) => void;
}) {
  const [plan, setPlan] = useState<RenamePreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [left, setLeft] = useState<Set<number>>(() => new Set());
  useEffect(() => {
    let live = true;
    (files
      ? fetchFilesRenamePreview(ids, videoLibrary)
      : fetchRenamePreview(kind, ids, videoLibrary)
    )
      .then((p) => live && setPlan(p))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind]);
  const changes = plan?.changes ?? [];
  // every change is listed: each can be left out. a longer list renames all
  const complete = Boolean(plan) && !plan?.more;
  const chosen = changes.filter((c) => !c.collision && !left.has(c.file_id));
  const collisions = changes.filter((c) => c.collision).length;
  const count = complete ? chosen.length : (plan?.to_rename ?? 0) - collisions;
  const go = () => {
    if (complete && (files || left.size || collisions)) onRunFiles(chosen.map((c) => c.file_id));
    else if (files) onRunFiles(ids);
    else onRunTitles();
  };
  const toggle = (id: number, keep: boolean) =>
    setLeft((prev) => {
      const next = new Set(prev);
      if (keep) next.delete(id);
      else next.add(id);
      return next;
    });
  return (
    <Frame
      title={plan?.library ? `Rename files in ${plan.library.name}` : 'Rename to your template'}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="pgf-btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="pgf-btn pgf-btn--main"
            disabled={!plan || count <= 0}
            onClick={go}
          >
            {plan && count > 0 ? `Rename ${plural(count, 'file', 'files')}` : 'Rename'}
          </button>
        </>
      }
    >
      {error ? <p className={s.dialogNote}>{error}</p> : null}
      {!plan && !error ? <p className={s.dialogNote}>Reading the files…</p> : null}
      {plan?.library ? (
        <p className={s.dialogNote}>
          Only files in <b>{plan.library.name}</b>, named by{' '}
          {plan.library.inherited ? 'the template in Settings > Naming' : 'its own template'}:{' '}
          <code className={s.renameTemplate}>{plan.library.template}</code>{' '}
          <button type="button" className={s.linkBtn} onClick={openLibraryTemplates}>
            Edit
          </button>
        </p>
      ) : null}
      {plan ? (
        <>
          <p className={s.dialogNote}>
            {plan.to_rename ? (
              <>
                <b>{plural(plan.to_rename, 'file', 'files')}</b> of {plan.files.toLocaleString()}{' '}
                will be renamed and moved to where your naming template puts them. Subtitles and
                sidecars go with them, and a move on the same drive keeps hardlinks.
              </>
            ) : (
              <>Every file is already named by your template.</>
            )}
            {plan.already_named ? (
              <> {plural(plan.already_named, 'is', 'are')} already right and stay as they are.</>
            ) : null}
            {plan.unreachable ? (
              <>
                {' '}
                {plural(plan.unreachable, 'file', 'files')} could not be reached from here and will
                be skipped.
              </>
            ) : null}
            {plan.other_library ? (
              <>
                {' '}
                {plural(plan.other_library, 'copy', 'copies')} in other libraries{' '}
                {plan.other_library === 1 ? 'is' : 'are'} left alone.
              </>
            ) : null}
          </p>
          {collisions ? (
            <p className={s.dialogWarn}>
              {plural(collisions, 'file', 'files')} would land where another file already is. Those
              are skipped, never overwritten.
            </p>
          ) : null}
          {changes.length ? (
            <ul className={s.changes}>
              {changes.map((change) => (
                <li key={change.file_id} className={s.renameRow}>
                  {complete && !change.collision ? (
                    <label className={s.check}>
                      <input
                        type="checkbox"
                        checked={!left.has(change.file_id)}
                        aria-label={`Rename ${change.current_rel ?? change.current}`}
                        onChange={(e) => toggle(change.file_id, e.target.checked)}
                      />
                      <span />
                    </label>
                  ) : null}
                  <span className={s.renamePaths}>
                    {change.change && change.change !== 'none' ? (
                      <span className={s.renameWhat}>
                        {change.collision
                          ? 'Skipped: a file is already there'
                          : CHANGE_WORDS[change.change]}
                      </span>
                    ) : null}
                    <span className={s.changeFrom}>{change.current_rel ?? change.current}</span>
                    <span className={s.changeTo}>{change.expected_rel ?? change.expected}</span>
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
          {plan.more ? (
            <p className={s.dialogNote}>
              And {plan.more.toLocaleString()} more. All of them are renamed.
            </p>
          ) : null}
        </>
      ) : null}
    </Frame>
  );
}

function DeleteDialog({
  kind,
  side,
  ids,
  onClose,
  onRun,
}: {
  kind: TitleKind;
  side: Side;
  ids: number[];
  onClose: () => void;
  onRun: () => void;
}) {
  const [plan, setPlan] = useState<DeletePreview | null>(null);
  const [typed, setTyped] = useState('');
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    fetchDeletePreview(kind, ids)
      .then((p) => live && setPlan(p))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind]);
  const count = String(ids.length);
  return (
    <Frame
      title={`Delete ${ids.length.toLocaleString()} ${noun(side, ids.length)}`}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="pgf-btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className={`pgf-btn ${s.dangerBtn}`}
            disabled={!plan || typed.trim() !== count}
            onClick={onRun}
          >
            Delete
          </button>
        </>
      }
    >
      {error ? <p className={s.dialogNote}>{error}</p> : null}
      {!plan && !error ? <p className={s.dialogNote}>Working out what goes…</p> : null}
      {plan ? (
        <>
          <p className={s.dialogNote}>
            This removes <b>{plural(plan.titles, 'title', 'titles')}</b> from your library with{' '}
            <b>{plural(plan.files, 'file', 'files')}</b>
            {plan.size_bytes ? <> ({formatSize(plan.size_bytes)})</> : null}. Files go to the
            recycle folder when one is set up. Searches for them stop, and they are not downloaded
            again.
          </p>
          {plan.sample.length ? (
            <p className={s.dialogNote}>
              {plan.sample.join(', ')}
              {plan.titles > plan.sample.length
                ? `, and ${plan.titles - plan.sample.length} more`
                : ''}
            </p>
          ) : null}
          {plan.blocked.length ? (
            <p className={s.dialogWarn}>
              {plural(plan.blocked.length, 'title', 'titles')} cannot be deleted right now and will
              be left:{' '}
              {plan.blocked
                .slice(0, 3)
                .map((b) => `${b.title} (${b.reason})`)
                .join('; ')}
            </p>
          ) : null}
          <label className={s.field}>
            <span className={s.fieldLabel}>Type {count} to confirm</span>
            <input
              className={s.input}
              inputMode="numeric"
              autoFocus
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
            />
          </label>
        </>
      ) : null}
    </Frame>
  );
}

function ChoiceDialog({
  title,
  note,
  options,
  confirm,
  onClose,
  onRun,
}: {
  title: string;
  note: string;
  options: { value: string; label: string }[];
  confirm: string;
  onClose: () => void;
  onRun: (value: string) => void;
}) {
  const [value, setValue] = useState(options[0]?.value ?? '');
  return (
    <Frame
      title={title}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="pgf-btn" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="pgf-btn pgf-btn--main" onClick={() => onRun(value)}>
            {confirm}
          </button>
        </>
      }
    >
      <p className={s.dialogNote}>{note}</p>
      <div className={s.options} role="radiogroup" aria-label={title}>
        {options.map((option) => (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={value === option.value}
            className={s.option}
            onClick={() => setValue(option.value)}
          >
            {option.label}
          </button>
        ))}
      </div>
    </Frame>
  );
}

function TextDialog({
  title,
  note,
  placeholder,
  suggestions,
  confirm,
  onClose,
  onRun,
}: {
  title: string;
  note: string;
  placeholder: string;
  suggestions: string[];
  confirm: string;
  onClose: () => void;
  onRun: (value: string) => void;
}) {
  const [value, setValue] = useState('');
  const clean = value.trim();
  return (
    <Frame
      title={title}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="pgf-btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="pgf-btn pgf-btn--main"
            disabled={!clean}
            onClick={() => onRun(clean)}
          >
            {confirm}
          </button>
        </>
      }
    >
      <p className={s.dialogNote}>{note}</p>
      <input
        className={s.input}
        autoFocus
        placeholder={placeholder}
        aria-label={title}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && clean && onRun(clean)}
      />
      {suggestions.length ? (
        <div className={s.suggest}>
          {suggestions.slice(0, 14).map((item) => (
            <button key={item} type="button" className={s.chip} onClick={() => setValue(item)}>
              {item}
            </button>
          ))}
        </div>
      ) : null}
    </Frame>
  );
}

function CollectionDialog({
  kind,
  onClose,
  onRun,
}: {
  kind: TitleKind;
  onClose: () => void;
  onRun: (id: number) => void;
}) {
  const [list, setList] = useState<CollectionRef[] | null>(null);
  const [value, setValue] = useState<number | null>(null);
  useEffect(() => {
    let live = true;
    fetchCollections(kind)
      .then((c) => {
        if (!live) return;
        setList(c);
        setValue(c[0]?.id ?? null);
      })
      .catch(() => live && setList([]));
    return () => {
      live = false;
    };
  }, [kind]);
  return (
    <Frame
      title="Add to a collection"
      onClose={onClose}
      footer={
        <>
          <button type="button" className="pgf-btn" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="pgf-btn pgf-btn--main"
            disabled={value == null}
            onClick={() => value != null && onRun(value)}
          >
            Add
          </button>
        </>
      }
    >
      {list === null ? <p className={s.dialogNote}>Loading your collections…</p> : null}
      {list && !list.length ? (
        <p className={s.dialogNote}>
          You have no {kind} collections yet. Make one in Collection Studio first.
        </p>
      ) : null}
      {list && list.length ? (
        <div className={s.options} role="radiogroup" aria-label="Collection">
          {list.map((c) => (
            <button
              key={c.id}
              type="button"
              role="radio"
              aria-checked={value === c.id}
              className={s.option}
              onClick={() => setValue(c.id)}
            >
              {c.name}
            </button>
          ))}
        </div>
      ) : null}
    </Frame>
  );
}
