/**
 * Playlist folders on the manager's lists. They're the player's own
 * (core/playlists/folders.py): a folder made here is there too, and the other
 * way round.
 */

import {
  useCallback,
  useEffect,
  useState,
  type Dispatch,
  type DragEvent,
  type SetStateAction,
} from 'react';

import { useModalA11y } from '@/components/dialog/use-modal-a11y';
import {
  asTree,
  CARRIES,
  fetchFolders,
  folderEdits,
  folderOf,
  pathTo,
  withInner,
  type Filed,
  type PlaylistFolder,
} from '@/features/playlists/folders';
import { useTranslation } from '@/i18n';

import styles from './playlists.module.css';
import f from './shelf-folders.module.css';

type Row = Filed & { id: number };

const said = (err: unknown, or: string) =>
  window.showToast?.(err instanceof Error && err.message ? err.message : or, 'error');

export function useShelfFolders<T extends Row>(setRows: Dispatch<SetStateAction<T[] | null>>) {
  const { t } = useTranslation();
  const [folders, setFolders] = useState<readonly PlaylistFolder[]>([]);
  const [open, setOpen] = useState<number | null>(null);
  const load = useCallback(async () => {
    // no answer: the list works without folders
    const now = await fetchFolders().catch(() => null);
    if (now) setFolders(now);
  }, []);
  useEffect(() => void load(), [load]);

  const failed = t('sync.folders.failed', { defaultValue: "That didn't work. Try again." });
  const run = useCallback(
    async (work: () => Promise<unknown>) => {
      try {
        await work();
        return true;
      } catch (err) {
        said(err, failed);
        return false;
      } finally {
        await load();
      }
    },
    [load, failed],
  );
  /** playlists into a folder, or out of any (null) */
  const put = useCallback(
    async (ids: readonly number[], to: number | null) => {
      const moved = new Set<number>();
      const ok = await run(async () => {
        for (const id of ids) {
          await folderEdits.put(id, to);
          moved.add(id);
        }
      });
      setRows((rows) => rows && rows.map((r) => (moved.has(r.id) ? { ...r, folder_id: to } : r)));
      return ok;
    },
    [run, setRows],
  );

  const at = folders.find((x) => x.id === open) ?? null;
  return {
    folders,
    /** the folder that's open; null: the shelf itself */
    at,
    open: setOpen,
    put,
    run,
    /** the folder goes, what's in it moves up one */
    remove: async (folder: PlaylistFolder) => {
      if (!(await run(() => folderEdits.remove(folder.id)))) return;
      const up = folder.parent_id;
      setRows(
        (rows) =>
          rows && rows.map((r) => (r.folder_id === folder.id ? { ...r, folder_id: up } : r)),
      );
      setOpen(up);
    },
    /** the rows that stand in the open folder */
    here: <R extends Filed>(rows: readonly R[]) =>
      rows.filter((r) => (folderOf(r, folders)?.id ?? null) === (at?.id ?? null)),
  };
}
export type ShelfFolders = Pick<
  ReturnType<typeof useShelfFolders>,
  'folders' | 'at' | 'open' | 'put' | 'run' | 'remove'
>;

/** the places in `all` that `part` has, filled in `part`'s new order */
export function placedAmong(all: readonly number[], part: readonly number[]): number[] {
  const mine = new Set(part);
  const next = part.values();
  return all.map((id) => (mine.has(id) ? next.next().value! : id));
}

function useDrop(shelf: ShelfFolders, to: number | null) {
  const [over, setOver] = useState(false);
  return {
    'data-over': over ? true : undefined,
    onDragOver: (e: DragEvent<HTMLElement>) => {
      if (!e.dataTransfer?.types.includes(CARRIES)) return;
      e.preventDefault();
      setOver(true);
    },
    onDragLeave: (e: DragEvent<HTMLElement>) =>
      e.currentTarget.contains(e.relatedTarget as Node | null) || setOver(false),
    onDrop: (e: DragEvent<HTMLElement>) => {
      const id = Number(e.dataTransfer?.getData(CARRIES));
      setOver(false);
      if (!id) return;
      e.preventDefault();
      void shelf.put([id], to);
    },
  };
}

function FolderMark() {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M10 5H4a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-8z" />
    </svg>
  );
}

function FolderTile({
  folder,
  count,
  shelf,
}: {
  folder: PlaylistFolder;
  count: number;
  shelf: ShelfFolders;
}) {
  const { t } = useTranslation();
  const drop = useDrop(shelf, folder.id);
  return (
    <button type="button" className={f.tile} {...drop} onClick={() => shelf.open(folder.id)}>
      <FolderMark />
      <span className={f.tileName}>{folder.name}</span>
      <span className={f.tileCount}>
        {t('sync.folders.count', {
          count,
          defaultValue_one: '{{count}} playlist',
          defaultValue_other: '{{count}} playlists',
        })}
      </span>
    </button>
  );
}

function Crumb({ to, label, shelf }: { to: number | null; label: string; shelf: ShelfFolders }) {
  const drop = useDrop(shelf, to);
  return (
    <button type="button" className={f.crumb} {...drop} onClick={() => shelf.open(to)}>
      {label}
    </button>
  );
}

/** the folders where you are, the way back out, and what to do with this one */
export function FolderBar({
  shelf,
  rows,
  onRename,
  onMove,
}: {
  shelf: ShelfFolders;
  /** every playlist of this list: a tile counts its own */
  rows: readonly Filed[];
  onRename: (folder: PlaylistFolder) => void;
  onMove: (folder: PlaylistFolder) => void;
}) {
  const { t } = useTranslation();
  const { folders, at } = shelf;
  if (!folders.length) return null;
  const inside = folders.filter((x) => x.parent_id === (at?.id ?? null));
  const remove = async (folder: PlaylistFolder) => {
    const ok = await window.showConfirmDialog?.({
      title: t('sync.folders.deleteTitle', { defaultValue: 'Delete folder' }),
      message: t('sync.folders.deleteMessage', {
        name: folder.name,
        defaultValue: 'Delete the folder "{{name}}"? Its playlists stay, one level up.',
      }),
    });
    if (ok) await shelf.remove(folder);
  };
  return (
    <div className={f.bar}>
      {at ? (
        <nav
          className={f.path}
          aria-label={t('sync.folders.path', { defaultValue: 'Where you are' })}
        >
          <Crumb
            to={null}
            shelf={shelf}
            label={t('sync.folders.all', { defaultValue: 'All playlists' })}
          />
          {pathTo(folders, at.id).map((x) => (
            <span key={x.id} className={f.step}>
              <span aria-hidden="true">›</span>
              {x.id === at.id ? (
                <b aria-current="page">{x.name}</b>
              ) : (
                <Crumb to={x.id} label={x.name} shelf={shelf} />
              )}
            </span>
          ))}
          <span className={f.edits}>
            <button type="button" className={styles.txt} onClick={() => onRename(at)}>
              {t('sync.folders.rename', { defaultValue: 'Rename' })}
            </button>
            <button type="button" className={styles.txt} onClick={() => onMove(at)}>
              {t('sync.folders.move', { defaultValue: 'Move' })}
            </button>
            <button type="button" className={styles.txt} onClick={() => void remove(at)}>
              {t('sync.folders.delete', { defaultValue: 'Delete folder' })}
            </button>
          </span>
        </nav>
      ) : null}
      {inside.length ? (
        <div className={f.tiles}>
          {inside.map((folder) => {
            const ids = withInner(folders, folder.id);
            return (
              <FolderTile
                key={folder.id}
                folder={folder}
                shelf={shelf}
                count={rows.filter((r) => r.folder_id != null && ids.has(r.folder_id)).length}
              />
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

export type FolderAsk =
  | { kind: 'new' }
  | { kind: 'rename'; folder: PlaylistFolder }
  | { kind: 'move-folder'; folder: PlaylistFolder }
  | { kind: 'put'; ids: readonly number[]; name: string; now: number | null | undefined };

/** a name to type, or a folder to pick */
export function FolderSheet({
  ask,
  shelf,
  onClose,
  onDone,
}: {
  ask: FolderAsk;
  shelf: ShelfFolders;
  onClose: () => void;
  /** playlists were moved */
  onDone?: () => void;
}) {
  const { t } = useTranslation();
  const ref = useModalA11y<HTMLDivElement>(onClose);
  const picking = ask.kind === 'put' || ask.kind === 'move-folder';
  const [naming, setNaming] = useState(!picking || shelf.folders.length === 0);
  const [name, setName] = useState(ask.kind === 'rename' ? ask.folder.name : '');
  const [busy, setBusy] = useState(false);
  const not = ask.kind === 'move-folder' ? withInner(shelf.folders, ask.folder.id) : new Set();
  const now = ask.kind === 'move-folder' ? ask.folder.parent_id : ask.kind === 'put' ? ask.now : 0;

  const go = async (to: number | null) => {
    setBusy(true);
    const ok =
      ask.kind === 'put'
        ? await shelf.put(ask.ids, to)
        : ask.kind === 'move-folder'
          ? await shelf.run(() => folderEdits.change(ask.folder.id, { parent_id: to }))
          : true;
    setBusy(false);
    if (!ok) return;
    if (ask.kind === 'put') onDone?.();
    onClose();
  };
  const save = async () => {
    const clean = name.trim();
    if (!clean || busy) return;
    setBusy(true);
    let made: PlaylistFolder | null = null;
    const ok = await shelf.run(async () => {
      if (ask.kind === 'rename') await folderEdits.change(ask.folder.id, { name: clean });
      else
        made = await folderEdits.create(clean, ask.kind === 'new' ? (shelf.at?.id ?? null) : null);
    });
    setBusy(false);
    if (!ok) return;
    if (picking && made) await go((made as PlaylistFolder).id);
    else onClose();
  };

  const title =
    ask.kind === 'rename'
      ? t('sync.folders.renameTitle', { defaultValue: 'Rename folder' })
      : ask.kind === 'new'
        ? t('sync.folders.newTitle', { defaultValue: 'New folder' })
        : t('sync.folders.moveTitle', {
            name: ask.kind === 'put' ? ask.name : ask.folder.name,
            defaultValue: 'Move {{name}} to',
          });
  const place = (to: number | null, label: string, depth = 0) => (
    <button
      key={to ?? 'none'}
      type="button"
      className={f.pick}
      style={{ paddingLeft: 12 + depth * 18 }}
      disabled={busy}
      aria-current={to === now ? 'true' : undefined}
      onClick={() => (to === now ? onClose() : void go(to))}
    >
      {to === null ? null : <FolderMark />}
      <span className={f.pickName}>{label}</span>
      {to === now ? <span aria-hidden="true">✓</span> : null}
    </button>
  );

  return (
    <>
      <button
        type="button"
        className={styles.scrim}
        aria-label={t('sync.mirrored.cancel', { defaultValue: 'Cancel' })}
        tabIndex={-1}
        onClick={onClose}
      />
      <div
        ref={ref}
        className={`${styles.sheet} ${styles.sheetNarrow}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <div className={styles.sheetHead}>
          <h2 className={styles.sheetTitle}>{title}</h2>
        </div>
        {picking && shelf.folders.length ? (
          <div className={f.picks}>
            {place(null, t('sync.folders.none', { defaultValue: 'No folder' }))}
            {asTree(shelf.folders)
              .filter(({ folder }) => !not.has(folder.id))
              .map(({ folder, depth }) => place(folder.id, folder.name, depth))}
          </div>
        ) : null}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          {naming ? (
            <input
              className={`${styles.field} ${styles.fieldWide}`}
              autoFocus
              maxLength={80}
              value={name}
              placeholder={t('sync.folders.namePlaceholder', { defaultValue: 'Name the folder' })}
              aria-label={t('sync.folders.nameAria', { defaultValue: 'Folder name' })}
              onChange={(e) => setName(e.target.value)}
            />
          ) : null}
          <div className={styles.foot}>
            {naming ? (
              <span />
            ) : (
              <button type="button" className={styles.txt} onClick={() => setNaming(true)}>
                {t('sync.folders.newBtn', { defaultValue: '+ New folder' })}
              </button>
            )}
            <span className={styles.footRight}>
              <button type="button" className={styles.txt} onClick={onClose}>
                {t('sync.mirrored.cancel', { defaultValue: 'Cancel' })}
              </button>
              {naming ? (
                <button type="submit" className={styles.go} disabled={!name.trim() || busy}>
                  {ask.kind === 'rename'
                    ? t('sync.folders.save', { defaultValue: 'Save' })
                    : t('sync.folders.create', { defaultValue: 'Create' })}
                </button>
              ) : null}
            </span>
          </div>
        </form>
      </div>
    </>
  );
}
