/**
 * your playlists in the sidebar, in the order of your shelf, folders and all.
 * songs and albums are dropped on one to add them. only where there's a
 * sidebar: on a phone it's a tab bar.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useRouterState } from '@tanstack/react-router';
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';

import { folderOf, type PlaylistFolder } from '@/features/playlists/folders';
import { asArranged, leads } from '@/features/playlists/own-order';

import { songCount, songFromItem } from '../-lib/playlists';
import { carriedIn, carries, carryAlbum, type Carried } from '../-lib/song-drag';
import { playlistEdits, playlistsQuery, type PlaylistSummary, type SongRef } from '../-player.api';
import { ChevronIcon } from './icons';
import { PlaylistCover } from './music/playlist-cover';
import { notify } from './notice';
import { fetchAlbumQueue } from './playback/album-queue';
import s from './side-playlists.module.css';

/** what hides them, in the same list as the pages */
export const SIDE_PLAYLISTS = '/player/music/your-playlists';
const OPEN = 'soulsync:player-side-folders';
/** more than this is a page, not a sidebar */
const MOST = 100;

const openFolders = (): number[] => {
  try {
    const kept: unknown = JSON.parse(localStorage.getItem(OPEN) ?? '[]');
    return Array.isArray(kept) ? kept.filter((x) => typeof x === 'number') : [];
  } catch {
    return [];
  }
};

/** the list can wait for the page */
function useSoon() {
  const [soon, setSoon] = useState(false);
  useEffect(() => {
    const id = window.setTimeout(() => setSoon(true), 600);
    return () => window.clearTimeout(id);
  }, []);
  return soon;
}

function useWide() {
  const [wide, setWide] = useState(() => !window.matchMedia?.('(max-width: 768px)').matches);
  useEffect(() => {
    const query = window.matchMedia?.('(max-width: 768px)');
    if (!query) return;
    const turned = () => setWide(!query.matches);
    query.addEventListener('change', turned);
    return () => query.removeEventListener('change', turned);
  }, []);
  return wide;
}

export function SidePlaylists({ collapsed }: { collapsed: boolean }) {
  const wide = useWide();
  const soon = useSoon();
  const lists = useQuery({ ...playlistsQuery(), enabled: wide && soon }).data;
  const [open, setOpen] = useState(openFolders);
  const queryClient = useQueryClient();
  const pathname = useRouterState({ select: (r) => r.location.pathname });

  // they're under all the pages, often below the edge: a drag brings them up,
  // and what was there comes back after it
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let was: number | null = null;
    const side = () => box.current?.closest('nav');
    const begin = (e: DragEvent) => {
      carryAlbum(e);
      const nav = side();
      if (!e.dataTransfer || !carries(e.dataTransfer) || !nav || !box.current) return;
      was = nav.scrollTop;
      // the drag has to have begun before anything moves
      window.setTimeout(() =>
        box.current?.scrollIntoView?.({ block: 'start', behavior: 'smooth' }),
      );
    };
    const end = () => {
      if (was !== null) side()?.scrollTo?.({ top: was, behavior: 'smooth' });
      was = null;
    };
    document.addEventListener('dragstart', begin);
    document.addEventListener('dragend', end);
    return () => {
      document.removeEventListener('dragstart', begin);
      document.removeEventListener('dragend', end);
    };
  }, []);

  if (!wide || !lists?.yours.length) return null;
  const { yours, folders } = lists;
  const shown = asArranged(yours).slice(0, MOST);

  const take = async (list: PlaylistSummary, what: Carried) => {
    let songs: SongRef[];
    try {
      songs =
        'songs' in what
          ? what.songs
          : (await fetchAlbumQueue(queryClient, Number(what.album))).items.flatMap(
              (x) => songFromItem(x) ?? [],
            );
      if (!songs.length) {
        notify('There are no songs of yours on it', 'error');
        return;
      }
      const { added } = await playlistEdits.add(list.id, songs);
      if (!added) {
        notify(`Already in ${list.name}`);
        return;
      }
      await again(list.id);
      notify(
        `${added === 1 && songs.length === 1 ? songs[0].title : songCount(added)} added to ${list.name}`,
        'info',
        // some of them were in it before, and those would go too
        added === songs.length ? { label: 'Undo', run: () => void undo(list, songs) } : null,
      );
    } catch {
      notify(`Couldn't add to ${list.name}`, 'error');
    }
  };
  const undo = async (list: PlaylistSummary, songs: SongRef[]) => {
    try {
      await playlistEdits.removeSongs(list.id, songs);
      await again(list.id);
    } catch {
      notify(`Couldn't take that back out of ${list.name}`, 'error');
    }
  };
  const again = (id: number) =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] }),
      queryClient.invalidateQueries({ queryKey: ['player', 'playlist', id] }),
      queryClient.invalidateQueries({ queryKey: ['player', 'playlist-membership'] }),
    ]);

  const row = (list: PlaylistSummary, depth: number) => (
    <SideList
      key={list.id}
      list={list}
      depth={collapsed ? 0 : depth}
      collapsed={collapsed}
      here={pathname === `/player/music/playlist/${list.id}`}
      onTake={(what) => void take(list, what)}
    />
  );
  // liked and pinned ones lead, as on the shelf
  const first = (p: PlaylistSummary) => leads(p) || !!p.pinned;
  const listsIn = (folder: PlaylistFolder | null, depth: number, leading: boolean) =>
    shown
      .filter((p) => (folderOf(p, folders)?.id ?? null) === (folder?.id ?? null))
      .filter((p) => first(p) === leading)
      .map((p) => row(p, depth));
  const inside = (folder: PlaylistFolder | null, depth: number): ReactNode[] => [
    ...listsIn(folder, depth, true),
    ...folders
      .filter((f) => f.parent_id === (folder?.id ?? null))
      .map((f) => {
        const within = inside(f, depth + 1);
        if (!within.length) return null;
        const isOpen = collapsed || open.includes(f.id);
        return (
          <div key={`f${f.id}`} role="group" aria-label={f.name}>
            {collapsed ? null : (
              <button
                type="button"
                className={s.folder}
                style={{ '--depth': depth } as CSSProperties}
                aria-expanded={isOpen}
                onClick={() => {
                  const next = isOpen ? open.filter((x) => x !== f.id) : [...open, f.id];
                  setOpen(next);
                  localStorage.setItem(OPEN, JSON.stringify(next));
                }}
                data-nav
              >
                <span className={s.turn}>
                  <ChevronIcon />
                </span>
                <span className={s.name}>{f.name}</span>
              </button>
            )}
            {isOpen ? within : null}
          </div>
        );
      })
      .filter(Boolean),
    ...listsIn(folder, depth, false),
  ];

  return (
    <div
      ref={box}
      className={s.lists}
      role="group"
      aria-label="Your playlists"
      data-collapsed={collapsed}
    >
      {collapsed ? null : <div className={s.label}>Your playlists</div>}
      {inside(null, 0)}
      {yours.length > MOST && !collapsed ? (
        <Link to="/player/music/playlists" className={s.all} data-nav>
          All {yours.length}
        </Link>
      ) : null}
    </div>
  );
}

function SideList({
  list,
  depth,
  collapsed,
  here,
  onTake,
}: {
  list: PlaylistSummary;
  depth: number;
  collapsed: boolean;
  here: boolean;
  onTake: (what: Carried) => void;
}) {
  const [over, setOver] = useState(false);
  const takes = list.role !== 'viewer';
  return (
    <Link
      to="/player/music/playlist/$playlistId"
      params={{ playlistId: String(list.id) }}
      className={s.list}
      style={{ '--depth': depth } as CSSProperties}
      data-here={here ? 'true' : undefined}
      data-over={over ? 'true' : undefined}
      aria-current={here ? 'page' : undefined}
      aria-label={collapsed ? list.name : undefined}
      title={collapsed ? list.name : undefined}
      onDragOver={(e) => {
        if (!takes || !carries(e.dataTransfer)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = 'copy';
        setOver(true);
      }}
      onDragLeave={(e) => {
        // its own children count as still over it
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false);
      }}
      onDrop={(e) => {
        setOver(false);
        if (!takes || !carries(e.dataTransfer)) return;
        e.preventDefault();
        const what = carriedIn(e.dataTransfer);
        if (what) onTake(what);
      }}
      data-nav
    >
      <span className={s.cover}>
        <PlaylistCover playlist={list} size="thumb" />
      </span>
      <span className={s.name}>{list.name}</span>
    </Link>
  );
}
