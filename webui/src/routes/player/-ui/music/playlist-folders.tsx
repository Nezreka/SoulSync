/**
 * playlist folders in the player: the card of one on the shelf, and the sheets
 * that make, rename and move them or put a playlist in one. the sheets open
 * from any playlist's ⋯, so their host sits in the shell.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, useSyncExternalStore } from 'react';

import {
  asTree,
  CARRIES,
  folderEdits,
  withInner,
  type PlaylistFolder,
} from '@/features/playlists/folders';

import { plural } from '../../-lib/format';
import { playlistCover } from '../../-lib/playlists';
import { playlistsQuery, type PlaylistSummary } from '../../-player.api';
import { MoreButton, openContextMenu, type ContextMenuTarget } from '../context-menu';
import { CheckIcon, FolderIcon, PlusIcon } from '../icons';
import { PlayerLink, styles as k } from '../kit';
import { longPress } from '../long-press';
import { notify } from '../notice';
import { ConfirmSheet, Sheet } from '../sheet';
import sh from '../sheet.module.css';
import { PlaylistCover } from './playlist-cover';
import s from './playlist-folders.module.css';

type Ask =
  | { kind: 'new'; parent: number | null; what?: Movable }
  | { kind: 'rename'; folder: PlaylistFolder }
  | { kind: 'delete'; folder: PlaylistFolder }
  | { kind: 'move'; what: Movable };
type Movable =
  | { type: 'playlist'; id: number; name: string; folder_id?: number | null }
  | { type: 'folder'; id: number; name: string; parent_id: number | null };

let asked: Ask | null = null;
const listeners = new Set<() => void>();
const set = (next: Ask | null) => {
  asked = next;
  listeners.forEach((l) => l());
};

export const newFolder = (parent: number | null = null) => set({ kind: 'new', parent });
export const putInFolder = (p: Pick<PlaylistSummary, 'id' | 'name' | 'folder_id'>) =>
  set({ kind: 'move', what: { type: 'playlist', ...p } });

export function useFolderEdits() {
  const queryClient = useQueryClient();
  const { queryKey } = playlistsQuery();
  /** do it, read the shelf again, and say when it didn't work */
  const run = async (work: () => Promise<unknown>, failed: string) => {
    try {
      await work();
      return true;
    } catch (e) {
      notify(e instanceof Error && e.message ? e.message : failed, 'error');
      return false;
    } finally {
      await queryClient.invalidateQueries({ queryKey });
    }
  };
  const put = (id: number, to: PlaylistFolder | null, name: string) =>
    run(() => folderEdits.put(id, to?.id ?? null), `Couldn't move ${name}.`).then((ok) => {
      if (ok) notify(to ? `${name} is in ${to.name}` : `${name} is out of its folder`);
      return ok;
    });
  return { run, put };
}

/** what drops a dragged playlist into a folder (null: onto the shelf) */
export function useFolderDrop(folder: PlaylistFolder | null) {
  const { put } = useFolderEdits();
  const [over, setOver] = useState(false);
  return {
    'data-over': over ? true : undefined,
    onDragOver: (e: React.DragEvent<HTMLElement>) => {
      if (!e.dataTransfer?.types.includes(CARRIES)) return;
      e.preventDefault();
      setOver(true);
    },
    onDragLeave: (e: React.DragEvent<HTMLElement>) =>
      e.currentTarget.contains(e.relatedTarget as Node | null) || setOver(false),
    onDrop: (e: React.DragEvent<HTMLElement>) => {
      const id = Number(e.dataTransfer?.getData(CARRIES));
      setOver(false);
      if (!id) return;
      e.preventDefault();
      void put(id, folder, e.dataTransfer.getData('text/plain') || 'It');
    },
  };
}

/** one picture for each of the first four playlists in it */
function FolderArt({ inside }: { inside: PlaylistSummary[] }) {
  const pictures = inside
    .map((p) => (p.liked ? null : (playlistCover(p).image ?? playlistCover(p).tiles[0] ?? null)))
    .filter((x): x is string => !!x);
  return (
    <span className={s.art}>
      {pictures.length ? (
        <PlaylistCover
          playlist={{ name: '', liked: false, image_url: null, cover_tiles: pictures }}
        />
      ) : null}
      <span className={pictures.length ? s.mark : s.empty}>
        <FolderIcon />
      </span>
    </span>
  );
}

export function folderActions(folder: PlaylistFolder): ContextMenuTarget['extraActions'] {
  return [
    { label: 'Rename', onSelect: () => set({ kind: 'rename', folder }) },
    {
      label: 'Move to a folder',
      onSelect: () => set({ kind: 'move', what: { type: 'folder', ...folder } }),
    },
    { label: 'Delete folder', onSelect: () => set({ kind: 'delete', folder }), danger: true },
  ];
}

export function FolderCard({
  folder,
  folders,
  playlists,
}: {
  folder: PlaylistFolder;
  folders: readonly PlaylistFolder[];
  /** every playlist there is: the card finds its own */
  playlists: readonly PlaylistSummary[];
}) {
  const drop = useFolderDrop(folder);
  const ids = withInner(folders, folder.id);
  const inside = playlists.filter((p) => p.folder_id != null && ids.has(p.folder_id));
  const href = `/player/music/playlists?folder=${folder.id}`;
  const sub = inside.length ? plural(inside.length, 'playlist') : 'Empty';
  const target = (): Omit<ContextMenuTarget, 'x' | 'y'> => ({
    kind: 'other',
    kindLabel: 'Folder',
    title: folder.name,
    subtitle: sub,
    href,
    extraActions: folderActions(folder),
  });
  const openMenu = (at: { clientX: number; clientY: number }) =>
    openContextMenu({ ...target(), x: at.clientX, y: at.clientY });
  return (
    <div
      {...longPress(openMenu)}
      {...drop}
      className={`${k.cardWrap} ${s.folder}`}
      data-shape="square"
      onContextMenu={(e) => {
        e.preventDefault();
        openMenu(e);
      }}
    >
      <PlayerLink href={href} className={k.card} data-nav>
        <div className={k.art}>
          <FolderArt inside={inside} />
        </div>
        <div className={k.cardText}>
          <div className={k.cardTitle} title={folder.name}>
            {folder.name}
          </div>
          <div className={k.cardSub}>{sub}</div>
        </div>
      </PlayerLink>
      <MoreButton className={k.cardMenuBtn} label={folder.name} target={target} />
    </div>
  );
}

function NameSheet({
  title,
  was = '',
  action,
  onSave,
  onClose,
}: {
  title: string;
  was?: string;
  action: string;
  onSave: (name: string) => Promise<boolean>;
  onClose: () => void;
}) {
  const [name, setName] = useState(was);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    if (!name.trim() || busy) return;
    setBusy(true);
    if (await onSave(name.trim())) onClose();
    else setBusy(false);
  };
  return (
    <Sheet
      title={title}
      onClose={onClose}
      footer={
        <>
          <button type="button" className={sh.btn} onClick={onClose} data-nav>
            Cancel
          </button>
          <button
            type="button"
            className={sh.btnPrimary}
            disabled={!name.trim() || busy}
            onClick={() => void save()}
            data-nav
          >
            {action}
          </button>
        </>
      }
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <label className={sh.field}>
          Name
          <input
            className={sh.input}
            value={name}
            maxLength={80}
            placeholder="Road trips"
            onChange={(e) => setName(e.target.value)}
          />
        </label>
      </form>
    </Sheet>
  );
}

function MoveSheet({ what, onClose }: { what: Movable; onClose: () => void }) {
  const lists = useQuery(playlistsQuery());
  const { run, put } = useFolderEdits();
  const folders = lists.data?.folders ?? [];
  const now = what.type === 'playlist' ? (what.folder_id ?? null) : what.parent_id;
  // a folder can't go into itself or anything in it
  const not = what.type === 'folder' ? withInner(folders, what.id) : new Set<number>();
  const go = async (to: PlaylistFolder | null) => {
    onClose();
    if ((to?.id ?? null) === now) return;
    if (what.type === 'playlist') await put(what.id, to, what.name);
    else
      await run(
        () => folderEdits.change(what.id, { parent_id: to?.id ?? null }),
        `Couldn't move ${what.name}.`,
      );
  };
  const row = (to: PlaylistFolder | null, label: string, depth = 0) => (
    <button
      key={to?.id ?? 0}
      type="button"
      className={s.row}
      style={{ paddingLeft: `calc(var(--u) * ${0.8 + depth * 1.4})` }}
      aria-pressed={(to?.id ?? null) === now}
      onClick={() => void go(to)}
      data-nav
    >
      <FolderIcon />
      <span>{label}</span>
      {(to?.id ?? null) === now ? <CheckIcon /> : null}
    </button>
  );
  return (
    <Sheet title="Move to a folder" subtitle={what.name} onClose={onClose}>
      <div className={s.rows}>
        {row(null, 'No folder')}
        {asTree(folders)
          .filter((x) => !not.has(x.folder.id))
          .map((x) => row(x.folder, x.folder.name, x.depth))}
        <button
          type="button"
          className={s.row}
          onClick={() => set({ kind: 'new', parent: null, what })}
          data-nav
        >
          <PlusIcon />
          <span>New folder</span>
        </button>
      </div>
    </Sheet>
  );
}

export function FolderHost() {
  const ask = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => asked,
    () => null,
  );
  const { run, put } = useFolderEdits();
  const close = () => set(null);
  if (!ask) return null;
  if (ask.kind === 'move') return <MoveSheet what={ask.what} onClose={close} />;
  if (ask.kind === 'delete')
    return (
      <ConfirmSheet
        title={`Delete ${ask.folder.name}?`}
        confirm="Delete folder"
        danger
        onConfirm={() => {
          close();
          void run(() => folderEdits.remove(ask.folder.id), "Couldn't delete that folder.");
        }}
        onClose={close}
      >
        Your playlists stay. What's in it moves up to where the folder was.
      </ConfirmSheet>
    );
  if (ask.kind === 'rename')
    return (
      <NameSheet
        title="Rename folder"
        was={ask.folder.name}
        action="Save"
        onSave={(name) =>
          run(() => folderEdits.change(ask.folder.id, { name }), "Couldn't rename that folder.")
        }
        onClose={close}
      />
    );
  const { what, parent } = ask;
  return (
    <NameSheet
      title="New folder"
      action="Make it"
      onSave={async (name) => {
        let made: PlaylistFolder | null = null;
        const ok = await run(async () => {
          made = await folderEdits.create(name, parent);
          if (what?.type === 'folder') await folderEdits.change(what.id, { parent_id: made.id });
        }, "Couldn't make that folder.");
        if (ok && made && what?.type === 'playlist') await put(what.id, made, what.name);
        return ok;
      }}
      onClose={close}
    />
  );
}
