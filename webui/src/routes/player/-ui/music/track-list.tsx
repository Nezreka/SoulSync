/**
 * a list of songs: an album, a playlist, search results. each row plays on
 * click or enter, shows which one is playing (moving bars, still when
 * paused), and keeps two things on the row: the Heart (Liked Songs) and a
 * ⋯ that opens the More menu (play next, queue, playlist, download, info,
 * report), the same one right-click opens. several can be ticked (the box
 * beside a row, shift or ctrl and a click, Select in the menu) and played,
 * queued or put on a playlist together.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Fragment, memo, useCallback, useMemo, useRef, useState, type ReactNode } from 'react';

import { SelectionBar, SongTick } from '@/features/playlists/selection-bar';
import { useSongSelection, useStretch } from '@/features/playlists/use-song-selection';
import { currentPlace } from '@/platform/place';

import type { PlayItem } from '../../-engine/types';
import type { SongRef } from '../../-player.api';

import { clock } from '../../-engine/timeline';
import { songCount, songFromItem } from '../../-lib/playlists';
import { carrySongs, dragsHere } from '../../-lib/song-drag';
import { playlistEdits, playlistQuery, playlistsQuery } from '../../-player.api';
import { MoreButton, openContextMenu, type ContextMenuTarget } from '../context-menu';
import {
  CheckIcon,
  DownloadIcon,
  GripIcon,
  HeartIcon,
  PeopleIcon,
  PlayIcon,
  PlusIcon,
  TrashIcon,
} from '../icons';
import { PlayerLink } from '../kit';
import { longPress } from '../long-press';
import { notify } from '../notice';
import { getEngine, playItems, usePlayer } from '../playback/use-player';
import { usePluginSongActions } from '../plugins/song-actions';
import { RetryImg } from '../retry-img';
import { openAddToPlaylist } from './add-to-playlist';
import s from './music.module.css';

export interface TrackRow {
  key: string;
  title: string;
  /** a heading that stands above it */
  above?: ReactNode;
  /** the library track it plays (matches the player's item id); null: can't play */
  trackId: number | null;
  /** the number in front: a track number, a position */
  number?: number | string;
  artist?: string;
  artistHref?: string;
  album?: string;
  albumHref?: string;
  art?: string | null;
  /** seconds */
  duration?: number | null;
  explicit?: boolean;
  /** a small note on the right (a quality) */
  end?: ReactNode;
  /** why it can't play. '' for one that isn't yours and needs no word */
  why?: string;
  /** the friend it plays from, when it isn't here */
  from?: string;
  /** when not in the library, clicking the row requests it */
  onRequest?: () => void;
  /** optional inline action button for missing tracks */
  playable?: boolean;
  onMissingAction?: () => void;
  missingActionLabel?: string;
  missingActionDone?: boolean;
  missingActionBusy?: boolean;
  /** what the menu calls that action, when it isn't a request */
  requestLabel?: string;
  /** the song as playlists take it; null: can't be added */
  song?: SongRef | null;
  /** a song that isn't in the library and plays anyway: what the queue takes */
  missing?: PlayItem | null;
}

/** a row plays: it says so itself, or it has a library track */
const plays = (row: TrackRow) => row.playable ?? (row.trackId !== null || !!row.missing);

export function EqBars({ paused }: { paused?: boolean }) {
  return (
    <span className={s.eq} data-paused={paused ? 'true' : undefined} aria-hidden="true">
      <span />
      <span />
      <span />
    </span>
  );
}

function songKey(artist: string | undefined, title: string): string {
  return `${(artist ?? '').trim().toLowerCase()}|${title.trim().toLowerCase()}`;
}

/** ticking songs of a list to do something with them together */
export interface TrackSelection {
  picked: ReadonlySet<string>;
  /** songs are being ticked: a click on a row ticks it instead of playing it */
  picking: boolean;
  toggle: (key: string, range?: boolean) => void;
}

/** what a row asks of its list. one object for the life of the list, so only
 *  the rows that changed draw again: the player says where the song is up to
 *  several times a second, and a playlist runs to thousands */
interface RowActs {
  play: (index: number) => void;
  menu: (row: TrackRow, index: number, at: { clientX: number; clientY: number }) => void;
  target: (row: TrackRow, index: number) => Omit<ContextMenuTarget, 'x' | 'y'>;
  like: (row: TrackRow) => void;
  move: (from: number, to: number) => void;
  dragStart: (index: number, e: DragEvent) => void;
  /** is a row of this list being dragged */
  dragOver: (index: number) => boolean;
  dragEnd: () => void;
  drop: (index: number) => void;
}

const Row = memo(function Row({
  row,
  index,
  act,
  playing,
  paused,
  liked,
  showArt,
  showAlbum,
  movable,
  carried,
  removable,
  dragging,
  over,
  onTick,
  picked,
  picking,
}: {
  row: TrackRow;
  index: number;
  act: RowActs;
  playing: boolean;
  paused: boolean;
  liked: boolean;
  showArt: boolean;
  showAlbum: boolean;
  movable: boolean;
  /** it can be dragged to a playlist */
  carried: boolean;
  removable: boolean;
  dragging: boolean;
  over: 'before' | 'after' | undefined;
  onTick?: TrackSelection['toggle'];
  picked: boolean;
  picking: boolean;
}) {
  const playable = plays(row);
  const requestable = !playable && !!(row.onRequest || row.onMissingAction);
  const interactive = playable || requestable;
  // its page offers to get it, whether it plays meanwhile or not
  const asks = !!row.onMissingAction && (!playable || !!row.missing);
  const activate = () => {
    if (playable) act.play(index);
    else if (row.onMissingAction) row.onMissingAction();
    else if (row.onRequest) row.onRequest();
  };
  const press = useMemo(() => longPress((e) => act.menu(row, index, e)), [act, row, index]);
  return (
    <div
      role="listitem"
      className={s.track}
      data-track-id={row.trackId ?? undefined}
      data-playing={playing ? 'true' : undefined}
      data-off={playable ? undefined : 'true'}
      data-drag={dragging ? 'true' : undefined}
      data-over={over}
      data-picked={picked ? 'true' : undefined}
      title={
        playable
          ? undefined
          : requestable
            ? `Click to request "${row.title}"`
            : (row.why ?? 'Not in your library')
      }
      draggable={movable || (carried && !!row.song)}
      onDragStart={(e) => {
        // a name in it is a link, and goes its own way
        if ((e.target as Element).closest('a')) return;
        act.dragStart(index, e.nativeEvent);
      }}
      onDragOver={(e) => {
        if (act.dragOver(index)) e.preventDefault();
      }}
      onDragEnd={act.dragEnd}
      onDrop={(e) => {
        e.preventDefault();
        act.drop(index);
      }}
      onContextMenu={(e) => {
        e.preventDefault();
        act.menu(row, index, e);
      }}
      {...press}
    >
      {onTick ? (
        <SongTick
          title={row.title}
          picked={picked}
          className={s.trackCheck}
          onTick={(range) => onTick(row.key, range)}
        />
      ) : null}
      <div
        className={s.trackHit}
        role="button"
        tabIndex={interactive || picking ? 0 : -1}
        aria-pressed={picking ? picked : undefined}
        aria-label={
          picking
            ? `Select ${row.title}`
            : playable
              ? `Play ${row.title}`
              : requestable
                ? `Request ${row.title}`
                : `${row.title}, ${row.why ?? 'not in your library'}`
        }
        aria-disabled={!interactive && !picking}
        // a shift-click would select the text between the two rows
        onMouseDown={(e) => onTick && e.shiftKey && e.preventDefault()}
        onClick={(e) => {
          if (onTick && (picking || e.shiftKey || e.ctrlKey || e.metaKey))
            onTick(row.key, e.shiftKey);
          else activate();
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            if (picking) onTick?.(row.key);
            else activate();
          } else if (movable && e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
            e.preventDefault();
            e.stopPropagation();
            act.move(index, index + (e.key === 'ArrowUp' ? -1 : 1));
          }
        }}
        data-nav={interactive || picking ? true : undefined}
      >
        <span className={s.trackNum}>
          {playing ? (
            <EqBars paused={paused} />
          ) : (
            <>
              <span className={s.trackNumText}>{row.number ?? index + 1}</span>
              {playable ? (
                <span className={s.trackNumPlay}>
                  <PlayIcon />
                </span>
              ) : requestable ? (
                <span className={s.trackNumPlay}>
                  <DownloadIcon />
                </span>
              ) : null}
            </>
          )}
        </span>
        {showArt ? (
          <span className={s.trackArt}>
            {row.art ? <RetryImg src={row.art} alt="" loading="lazy" decoding="async" /> : null}
          </span>
        ) : null}
        <span className={s.trackMain}>
          <span className={s.trackTitle}>
            <span className={s.trackTitleText}>{row.title}</span>
            {row.explicit ? (
              <span className={s.explicit} title="Explicit" aria-label="Explicit">
                E
              </span>
            ) : null}
            {!playable ? <span className={s.missingTag}>Missing</span> : null}
          </span>
          {row.artist || row.missing ? (
            <span className={s.trackSub}>
              {row.from ? (
                <span className={s.trackFrom} title={`At ${row.from}`}>
                  <PeopleIcon />
                </span>
              ) : null}
              {row.artist && row.artistHref ? (
                <PlayerLink href={row.artistHref} onClick={(e) => e.stopPropagation()} data-nav>
                  {row.artist}
                </PlayerLink>
              ) : (
                row.artist
              )}
              {(!playable || row.missing) && row.why !== '' ? (
                <span className={s.trackWhy}>
                  {row.artist ? ' · ' : ''}
                  {row.why ?? (row.from ? `At ${row.from}` : 'Not in your library')}
                </span>
              ) : null}
            </span>
          ) : null}
        </span>
        {showAlbum ? (
          <span className={s.trackAlbum}>
            {row.album && row.albumHref ? (
              <PlayerLink href={row.albumHref} onClick={(e) => e.stopPropagation()} data-nav>
                {row.album}
              </PlayerLink>
            ) : (
              row.album
            )}
          </span>
        ) : null}
      </div>
      <span className={s.trackActions} style={liked || asks ? { opacity: 1 } : undefined}>
        {playable && row.song ? (
          <button
            type="button"
            className={s.trackBtn}
            aria-pressed={liked}
            aria-label={liked ? `Remove ${row.title} from Liked Songs` : `Like ${row.title}`}
            title={liked ? 'In Liked Songs' : 'Add to Liked Songs'}
            style={liked ? { color: 'var(--accent-light, #f43f5e)' } : undefined}
            onClick={(e) => {
              e.stopPropagation();
              act.like(row);
            }}
            data-nav
          >
            <HeartIcon filled={liked} />
          </button>
        ) : null}
        {playable || removable ? (
          <MoreButton label={row.title} target={() => act.target(row, index)} />
        ) : null}
        {asks ? (
          <button
            type="button"
            className={`${s.trackBtn} ${s.trackAsk}`}
            data-done={row.missingActionDone ? 'true' : undefined}
            aria-label={row.missingActionLabel ?? 'Request'}
            title={row.missingActionLabel ?? 'Request'}
            disabled={row.missingActionBusy || row.missingActionDone}
            onClick={(e) => {
              e.stopPropagation();
              row.onMissingAction?.();
            }}
            data-nav
          >
            {/* a phone has room for the sign alone */}
            <span className={s.trackAskSign} aria-hidden="true">
              {row.missingActionDone ? <CheckIcon /> : <PlusIcon />}
            </span>
            <span className={s.trackAskWords}>{row.missingActionLabel ?? 'Request'}</span>
          </button>
        ) : null}
        {movable ? (
          <span className={s.trackGrip} title="Drag to move (or alt + up/down)" aria-hidden="true">
            <GripIcon />
          </span>
        ) : null}
      </span>
      <span className={s.trackEnd}>
        {row.end ? <span className={s.trackNote}>{row.end}</span> : null}
        <span>{row.duration ? clock(row.duration) : ''}</span>
      </span>
    </div>
  );
});

export function TrackList({
  rows: given,
  onPlay,
  showArt,
  showAlbum,
  label = 'Songs',
  onRemove,
  onAnotherCopy,
  onMove,
  selection,
}: {
  rows: TrackRow[];
  onPlay: (index: number) => void;
  showArt?: boolean;
  showAlbum?: boolean;
  label?: string;
  /** one of your playlists: take a row out */
  onRemove?: (index: number) => void;
  /** swap a row's file for another one */
  onAnotherCopy?: (index: number) => void;
  /** one of your playlists: move a row from one place to another */
  onMove?: (from: number, to: number) => void;
  /** a page with a bar of its own for the ticked songs. without one the list
   *  has it */
  selection?: TrackSelection;
}) {
  // a friend's songs have no heart and join no playlist of yours
  const visiting = currentPlace() !== null;
  const rows = useMemo(
    () => (visiting ? given.map((r) => ({ ...r, song: null })) : given),
    [given, visiting],
  );
  const { count, more, end } = useStretch(rows.length);
  const own = useSongSelection(useMemo(() => rows.map((r) => r.key), [rows]));
  const ticks = selection ?? own;
  const player = usePlayer('now-playing');
  const fromPlugins = usePluginSongActions();
  const queryClient = useQueryClient();
  const playingId = player.item?.type === 'track' ? player.item.id : null;
  const hasActivePlayback = !!player.item;
  const paused = player.status === 'paused';
  const [carried] = useState(dragsHere);
  const [drag, setDrag] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);
  const [optimisticLiked, setOptimisticLiked] = useState<Record<string, boolean>>({});

  // Single lightweight lookup of the profile's Liked Songs playlist for O(1) per-row Heart state
  const lists = useQuery({ ...playlistsQuery(), retry: false, enabled: !visiting });
  const likedPlaylist = lists.data?.yours.find((p) => p.liked) ?? null;
  const likedDetail = useQuery({
    ...playlistQuery(likedPlaylist?.id ?? 0),
    enabled: !!likedPlaylist?.id,
    retry: false,
  });

  const likedSets = useMemo(() => {
    const byId = new Set<number>();
    const byName = new Set<string>();
    for (const song of likedDetail.data?.songs ?? []) {
      if (song.track_id != null) byId.add(Number(song.track_id));
      byName.add(songKey(song.artist, song.title));
    }
    return { byId, byName };
  }, [likedDetail.data]);

  const isRowLiked = useCallback(
    (row: TrackRow): boolean => {
      if (row.key in optimisticLiked) return optimisticLiked[row.key];
      if (row.trackId !== null && likedSets.byId.has(row.trackId)) return true;
      const artist = row.song?.artist ?? row.artist;
      return likedSets.byName.has(songKey(artist, row.title));
    },
    [optimisticLiked, likedSets],
  );

  // looked up once, not for every row each time the song moves on a second
  const liked = useMemo(
    () => new Set(rows.filter((r) => r.song && isRowLiked(r)).map((r) => r.key)),
    [rows, isRowLiked],
  );

  const toggleLike = async (row: TrackRow) => {
    if (!row.song) return;
    const next = !isRowLiked(row);
    setOptimisticLiked((prev) => ({ ...prev, [row.key]: next }));
    try {
      if (next) await playlistEdits.like([row.song]);
      else await playlistEdits.unlike([row.song]);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] }),
        queryClient.invalidateQueries({ queryKey: ['player', 'playlist-membership'] }),
        likedPlaylist
          ? queryClient.invalidateQueries({ queryKey: ['player', 'playlist', likedPlaylist.id] })
          : null,
      ]);
    } catch {
      setOptimisticLiked((prev) => ({ ...prev, [row.key]: !next }));
    }
  };

  const rowItem = (row: TrackRow): PlayItem =>
    row.missing ?? {
      type: 'track',
      id: String(row.trackId),
      title: row.title,
      subtitle: row.song?.artist ?? row.artist ?? '',
      artwork: row.art ?? null,
      href: row.albumHref,
      duration: row.duration ?? null,
      parentTitle: row.song?.album ?? row.album,
    };

  /** a row's More menu: the same one right-click and the ⋯ open */
  const rowTarget = (row: TrackRow, index: number): Omit<ContextMenuTarget, 'x' | 'y'> => {
    const playable = plays(row);
    const id = playable && row.trackId !== null ? String(row.trackId) : null;
    const queues = id !== null || !!row.missing;
    const artist = row.artist ?? row.song?.artist ?? null;
    return {
      kind: 'track',
      owned: playable && !row.missing,
      id,
      title: row.title,
      subtitle: artist,
      artwork: row.art ?? null,
      href: row.albumHref ?? row.artistHref ?? null,
      onPlay: playable ? () => onPlay(index) : undefined,
      onPlayNext:
        queues && hasActivePlayback ? () => getEngine().playNext([rowItem(row)]) : undefined,
      onQueue: queues ? () => getEngine().append([rowItem(row)]) : undefined,
      liked: playable ? isRowLiked(row) : false,
      onToggleLike: playable && row.song ? () => void toggleLike(row) : undefined,
      song: playable ? (row.song ?? null) : null,
      downloadType: id ? 'track' : null,
      downloadId: id,
      report: id
        ? { entityType: 'track', entityId: id, title: row.title, subtitle: artist ?? undefined }
        : null,
      onRequest: !playable || row.missing ? (row.onMissingAction ?? row.onRequest) : undefined,
      requestLabel: row.requestLabel,
      extraActions: [
        { label: 'Select', icon: <CheckIcon />, onSelect: () => ticks.toggle(row.key) },
        ...(onAnotherCopy && id
          ? [{ label: 'Get another copy', onSelect: () => onAnotherCopy(index) }]
          : []),
        ...(onRemove
          ? [
              {
                label: 'Remove from playlist',
                icon: <TrashIcon />,
                onSelect: () => onRemove(index),
                danger: true,
              },
            ]
          : []),
      ],
    };
  };

  const now = useRef<RowActs>(null as never);
  now.current = {
    play: onPlay,
    menu: (row, index, at) =>
      openContextMenu({ ...rowTarget(row, index), x: at.clientX, y: at.clientY }),
    target: rowTarget,
    like: (row) => void toggleLike(row),
    move: (from, to) => {
      if (to >= 0 && to < rows.length) onMove?.(from, to);
    },
    dragStart: (index, e) => {
      const together = ticks.picked.has(rows[index].key)
        ? rows.filter((r) => ticks.picked.has(r.key))
        : [rows[index]];
      carrySongs(
        e,
        together.flatMap((r) => r.song ?? []),
        !!onMove,
      );
      if (onMove) setDrag(index);
    },
    dragOver: (index) => {
      if (drag === null) return false;
      setOver(index);
      return true;
    },
    dragEnd: () => {
      setDrag(null);
      setOver(null);
    },
    drop: (index) => {
      if (drag !== null && drag !== index) onMove?.(drag, index);
      setDrag(null);
      setOver(null);
    },
  };
  const [act] = useState<RowActs>(() => ({
    play: (i) => now.current.play(i),
    menu: (row, i, at) => now.current.menu(row, i, at),
    target: (row, i) => now.current.target(row, i),
    like: (row) => now.current.like(row),
    move: (a, b) => now.current.move(a, b),
    dragStart: (i, e) => now.current.dragStart(i, e),
    dragOver: (i) => now.current.dragOver(i),
    dragEnd: () => now.current.dragEnd(),
    drop: (i) => now.current.drop(i),
  }));

  const ticked = own.picking && !selection ? rows.filter((r) => own.picked.has(r.key)) : [];
  const items = ticked.filter(plays).map(rowItem);
  const songs = ticked.flatMap((r) => (plays(r) ? (r.song ?? songFromItem(rowItem(r)) ?? []) : []));

  const list = (
    <div
      className={s.tracks}
      data-art={showArt ? 'true' : undefined}
      data-album={showAlbum ? 'true' : undefined}
      data-end={rows.some((r) => r.end) ? 'true' : undefined}
      data-picking={ticks.picking ? 'true' : undefined}
      role="list"
      aria-label={label}
    >
      {rows.slice(0, count).map((row, index) => {
        const id = row.missing?.id ?? (row.trackId === null ? null : String(row.trackId));
        const playing = plays(row) && id !== null && id === playingId;
        const line = (
          <Row
            key={row.key}
            row={row}
            index={index}
            act={act}
            playing={playing}
            paused={playing && paused}
            liked={liked.has(row.key)}
            showArt={!!showArt}
            showAlbum={!!showAlbum}
            movable={!!onMove}
            carried={carried}
            removable={!!onRemove}
            dragging={drag === index}
            over={
              over === index && drag !== null && drag !== index
                ? drag < index
                  ? 'after'
                  : 'before'
                : undefined
            }
            onTick={ticks.toggle}
            picked={ticks.picked.has(row.key)}
            picking={ticks.picking}
          />
        );
        if (!row.above) return line;
        return (
          <Fragment key={row.key}>
            <div role="listitem">{row.above}</div>
            {line}
          </Fragment>
        );
      })}
      {more ? <div ref={end} className={s.trackMore} aria-hidden="true" /> : null}
    </div>
  );
  if (selection || !own.picking) return list;
  return (
    <>
      {list}
      <div className={s.plSelecting}>
        <SelectionBar
          count={ticked.length}
          allPicked={own.allPicked}
          onToggleAll={own.toggleAll}
          onClear={own.clear}
          actions={[
            {
              label: 'Play',
              disabled: !items.length,
              run: () => {
                playItems(items);
                own.clear();
              },
            },
            ...(hasActivePlayback
              ? [
                  {
                    label: 'Play next',
                    disabled: !items.length,
                    run: () => {
                      getEngine().playNext(items);
                      notify(`${songCount(items.length)} up next`);
                      own.clear();
                    },
                  },
                ]
              : []),
            {
              label: 'Add to queue',
              disabled: !items.length,
              run: () => {
                getEngine().append(items);
                notify(`${songCount(items.length)} added to the queue`);
                own.clear();
              },
            },
            ...(visiting
              ? []
              : [
                  {
                    label: 'Add to playlist',
                    disabled: !songs.length,
                    run: () => {
                      openAddToPlaylist(songs);
                      own.clear();
                    },
                  },
                ]),
            ...fromPlugins(
              ticked.flatMap((r) => r.trackId ?? []),
              own.clear,
            ),
          ]}
        />
      </div>
    </>
  );
}
