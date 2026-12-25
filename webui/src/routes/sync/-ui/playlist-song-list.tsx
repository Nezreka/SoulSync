/**
 * a playlist's songs, on its page: play from here, drag to reorder, take one
 * out, and tick several to take out, move, copy, queue or play together.
 *
 * rows are drawn a stretch at a time and only the ones that changed draw
 * again, so ticking one song of three thousand costs one song.
 */

import { memo, useMemo, useRef, useState, type ReactNode } from 'react';

import { useTranslation } from '@/i18n';

import type { MirroredTrack } from '../-sync.mirrored';

import { mirroredRowDuration, placementChip, trackStatusChip } from '../-sync.mirrored';
import {
  AddToPlaylistButton,
  openAddToPlaylist,
} from '../../../features/playlists/add-to-playlist';
import { AnotherCopy } from '../../../features/playlists/another-copy';
import {
  editSongs,
  type BatchAction,
  type PickedSong,
} from '../../../features/playlists/batch-edit';
import { Face } from '../../../features/playlists/faces';
import { SelectionBar, SongTick } from '../../../features/playlists/selection-bar';
import {
  songIds,
  useSongSelection,
  useStretch,
} from '../../../features/playlists/use-song-selection';
import {
  addedLabel,
  movedOrder,
  type ProfileFace,
  type UserPlaylistTrack,
} from '../../../features/playlists/user-playlists';
import { useMyPermissions } from '../../../platform/shell/my-permissions';
import styles from './playlist-song-list.module.css';
import { RightSong } from './right-song';
import share from './share-sheet.module.css';

/** what a row can ask for. one object for the life of the list, so a row that
 *  didn't change isn't drawn again */
interface RowActions {
  play: (index: number) => void;
  remove: (index: number) => void;
  copy: (track: MirroredTrack) => void;
  /** pick the right song for it from the library */
  match: (track: MirroredTrack) => void;
  tick: (track: MirroredTrack, range: boolean) => void;
  dragStart: (index: number) => void;
  dragOver: (index: number) => void;
  drop: (index: number) => void;
  dragEnd: () => void;
}

/** a song as playlists take it */
function songOf(track: MirroredTrack): UserPlaylistTrack {
  return {
    track_name: track.track_name ?? '',
    artist_name: track.artist_name ?? '',
    album_name: track.album_name ?? '',
    duration_ms: track.duration_ms ?? 0,
    image_url: track.image_url ?? null,
  };
}

/** the library may have it, so there's a file to get another copy of */
const mayHaveFile = (track: MirroredTrack) =>
  !track.hidden && (!track.status || track.status === 'in_library' || track.status === 'unchecked');

/** a match is kept by the song's own id, and saved on its row */
const mayMatch = (track: MirroredTrack) =>
  !track.hidden && Boolean(track.id && track.source_track_id);

/** "Not downloaded", "Not on Jellyfin yet": what's wrong with the song, and
 *  where the playlist is yours, the way to put it right */
function StatusWord({
  st,
  label,
  title,
  onFix,
}: {
  st: string | null | undefined;
  label: string;
  title: string;
  onFix?: () => void;
}) {
  const { t } = useTranslation();
  if (!onFix) {
    return (
      <span className="mm-row-st" data-st={st} title={title}>
        {label}
      </span>
    );
  }
  return (
    <button
      type="button"
      className={`mm-row-st ${styles.fix}`}
      data-st={st}
      // a word in the line, not a phone-sized button: it made the row taller
      data-own-size
      title={`${title === label ? '' : `${title} `}${t('sync.playlist.fixHint', {
        defaultValue: 'Click to pick the right song from your library.',
      })}`}
      onClick={onFix}
    >
      {label}
    </button>
  );
}

const TrackRow = memo(function TrackRow({
  track,
  index,
  act,
  editable,
  canDrag,
  busy,
  dragging,
  over,
  picked,
  picking,
  dated,
  serverType,
  addedBy,
  showOrigin,
  replaceable,
  matchable,
}: {
  track: MirroredTrack;
  /** where it is in what's shown */
  index: number;
  act: RowActions;
  /** its songs are yours to change */
  editable: boolean;
  /** off while the list shows a sorted view: a drag there means nothing */
  canDrag: boolean;
  busy: boolean;
  dragging: boolean;
  over: boolean;
  picked: boolean;
  /** songs are being ticked: a click on the row ticks it too */
  picking: boolean;
  /** the list shows when each song was added */
  dated: boolean;
  /** the active media server, for "Not on Jellyfin yet" (#2235) */
  serverType?: string | null;
  /** who put it there, on a shared playlist. null: someone no longer here */
  addedBy?: ProfileFace | null;
  /** a curated mirror (#2506): tag the rows you put in or kept */
  showOrigin: boolean;
  /** its file can be swapped for another one */
  replaceable: boolean;
  /** the library song it plays as can be picked */
  matchable: boolean;
}) {
  const { t } = useTranslation();
  const cls = `mm-row${dragging ? ' mm-row--dragging' : ''}${over ? ' mm-row--over' : ''}${picked ? ' mm-row--picked' : ''}`;
  const chip = trackStatusChip(track.status);
  const placed = placementChip(track, serverType);
  const pickable = !track.hidden;
  const fix = matchable ? () => act.match(track) : undefined;
  const songName = track.track_name ?? t('sync.playlist.thisSong', { defaultValue: 'this song' });
  return (
    <div
      className={cls}
      // a shift-click would select the text between the two rows
      onMouseDown={(e) => e.shiftKey && e.preventDefault()}
      onClick={(e) => {
        if (!pickable || !(picking || e.shiftKey || e.ctrlKey || e.metaKey)) return;
        // its own buttons do their own thing
        if ((e.target as HTMLElement).closest('button, input, a')) return;
        act.tick(track, e.shiftKey);
      }}
      draggable={editable && canDrag && !busy ? true : undefined}
      onDragStart={
        canDrag
          ? (e) => {
              e.dataTransfer.effectAllowed = 'move';
              // firefox won't start a drag without data
              e.dataTransfer.setData('text/plain', String(index));
              act.dragStart(index);
            }
          : undefined
      }
      onDragOver={
        canDrag
          ? (e) => {
              e.preventDefault();
              act.dragOver(index);
            }
          : undefined
      }
      onDrop={
        canDrag
          ? (e) => {
              e.preventDefault();
              act.drop(index);
            }
          : undefined
      }
      onDragEnd={editable ? act.dragEnd : undefined}
    >
      {pickable ? (
        <SongTick
          title={track.track_name ?? t('sync.playlist.thisSong', { defaultValue: 'this song' })}
          picked={picked}
          className="mm-row-check"
          onTick={(range) => act.tick(track, range)}
        />
      ) : null}
      <span className="mm-row-pos">
        <span className="mm-row-num">{track.position}</span>
        <button
          type="button"
          className="mm-row-play"
          aria-label={t('sync.playlist.playFromSong', {
            defaultValue: 'Play from {{song}}',
            song: track.track_name ?? t('sync.playlist.thisSong', { defaultValue: 'this song' }),
          })}
          title={t('sync.playlist.playFromHere', { defaultValue: 'Play from here' })}
          onClick={(e) => {
            e.stopPropagation();
            act.play(index);
          }}
        >
          <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
            <path d="M8 5.5v13l11-6.5z" fill="currentColor" />
          </svg>
        </button>
      </span>
      {track.image_url ? (
        <img
          className="mm-row-art"
          src={track.image_url}
          loading="lazy"
          // 1102: on a broken image the vanilla swaps the <img> for the empty
          // tile in place. Its `this.onerror=null` guard has no React
          // equivalent and needs none — dropping the src is what stops a
          // second error from firing.
          onError={(event) => {
            const img = event.currentTarget;
            img.classList.add('mm-art-empty');
            img.removeAttribute('src');
          }}
        />
      ) : (
        <span className="mm-row-art mm-art-empty" />
      )}
      <div className={`mm-row-main ${styles.main}`}>
        <span className="mm-row-title">{track.track_name}</span>
        <span className="mm-row-artist">
          {addedBy !== undefined ? (
            <span className={share.addedBy}>
              <Face
                face={addedBy ?? { id: 0, name: '?' }}
                size={16}
                title={
                  addedBy?.name
                    ? t('sync.playlist.addedBy', {
                        defaultValue: 'Added by {{name}}',
                        name: addedBy.name,
                      })
                    : t('sync.playlist.addedBySomeoneLeft', {
                        defaultValue: 'Added by someone who left',
                      })
                }
              />
            </span>
          ) : null}
          <span className="mm-row-artist-name">
            {track.hidden
              ? t('sync.playlist.explicitHidden', {
                  defaultValue: 'Explicit, hidden for this profile',
                })
              : track.artist_name}
          </span>
          {showOrigin && (track.origin === 'manual' || track.origin === 'kept') ? (
            <span
              className="mm-row-st"
              data-st={track.origin}
              title={
                track.origin === 'manual'
                  ? t('sync.playlist.originManualTitle', {
                      defaultValue: 'You put this in: it stays through every refresh',
                    })
                  : t('sync.playlist.originKeptTitle', {
                      defaultValue: 'The source dropped it, kept until you remove it',
                    })
              }
            >
              {track.origin === 'manual'
                ? t('sync.playlist.originManual', { defaultValue: 'Yours' })
                : t('sync.playlist.originKept', { defaultValue: 'Kept' })}
            </span>
          ) : null}
          {chip ? <StatusWord st={track.status} label={chip} title={chip} onFix={fix} /> : null}
          {placed ? (
            <StatusWord
              st={track.server_placement}
              label={placed.label}
              title={placed.title}
              onFix={fix}
            />
          ) : null}
        </span>
        {replaceable || fix ? (
          <span className={styles.tools}>
            {fix ? (
              <button
                type="button"
                className={styles.tool}
                title={t('sync.playlist.wrongSong', {
                  defaultValue: 'Wrong song? Pick the right one',
                })}
                aria-label={t('sync.playlist.pickRightSongFor', {
                  defaultValue: 'Pick the right song for {{song}}',
                  song: songName,
                })}
                onClick={fix}
              >
                <svg
                  viewBox="0 0 24 24"
                  width="14"
                  height="14"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <circle cx="10.5" cy="10.5" r="6.5" />
                  <path d="m20 20-4.9-4.9M8 10.6l1.8 1.8 3.2-3.6" />
                </svg>
              </button>
            ) : null}
            {replaceable ? (
              <button
                type="button"
                className={styles.tool}
                title={t('sync.playlist.getAnotherCopy', { defaultValue: 'Get another copy' })}
                aria-label={t('sync.playlist.getAnotherCopyOf', {
                  defaultValue: 'Get another copy of {{song}}',
                  song: songName,
                })}
                onClick={() => act.copy(track)}
              >
                <svg
                  viewBox="0 0 24 24"
                  width="14"
                  height="14"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M4 9h13l-3.5-3.5M20 15H7l3.5 3.5" />
                </svg>
              </button>
            ) : null}
          </span>
        ) : null}
      </div>
      <span className="mm-row-album">{track.album_name || ''}</span>
      {dated ? <span className="mm-row-added">{addedLabel(track.added_at)}</span> : null}
      <span className="mm-row-dur">{mirroredRowDuration(track.duration_ms)}</span>
      {/* copy it onto one of your playlists, from any mirror or your own */}
      {track.hidden ? (
        <span />
      ) : (
        <AddToPlaylistButton track={songOf(track)} className="mm-row-add" size={15} />
      )}
      {editable ? (
        <button
          type="button"
          className="mm-row-remove"
          disabled={busy}
          title={t('sync.playlist.removeFromThisPlaylist', {
            defaultValue: 'Remove from this playlist',
          })}
          aria-label={t('sync.playlist.removeSongFromPlaylist', {
            defaultValue: 'Remove {{song}} from this playlist',
            song: track.track_name ?? t('sync.playlist.trackWord', { defaultValue: 'track' }),
          })}
          onClick={() => act.remove(index)}
        >
          &times;
        </button>
      ) : null}
    </div>
  );
});

export interface PlaylistSongListProps {
  playlistId: number;
  /** the whole playlist, in its own order */
  tracks: readonly MirroredTrack[];
  /** what's shown of it, sorted and filtered. hold it still between renders */
  shown: readonly MirroredTrack[];
  editable: boolean;
  /** the playlist's own order, all of it: a drag means something */
  draggable: boolean;
  busy: boolean;
  setBusy: (busy: boolean) => void;
  onPlayFrom: (index: number) => void;
  onPlaySongs: (tracks: MirroredTrack[], mode: 'play' | 'queue') => void;
  onRemoveTrack?: (position: number) => void;
  onReorder?: (order: number[]) => unknown;
  /** the playlist is yours to sync: its songs can be matched by hand */
  manage?: boolean;
  /** put it on the server again, now */
  onSync?: () => void;
  /** the playlist changed: fetch it again */
  onRefresh: () => void;
  serverType?: string | null;
  showOrigin?: boolean;
  addedBy?: (track: MirroredTrack) => ProfileFace | null;
  /** what an empty one says */
  empty: string;
  /** the line above the list while nothing is ticked. ``select`` starts ticking */
  toolbar?: (select: () => void) => ReactNode;
}

export function PlaylistSongList({
  playlistId,
  tracks,
  shown,
  editable,
  draggable,
  busy,
  setBusy,
  onPlayFrom,
  onPlaySongs,
  onRemoveTrack,
  onReorder,
  manage = false,
  onSync,
  onRefresh,
  serverType,
  showOrigin = false,
  addedBy,
  empty,
  toolbar,
}: PlaylistSongListProps) {
  const { t } = useTranslation();
  // replacing a library file is the admin's, as on the artist page
  const { isAdmin } = useMyPermissions();
  const [copying, setCopying] = useState<MirroredTrack | null>(null);
  const [matching, setMatching] = useState<MirroredTrack | null>(null);
  const [dragFrom, setDragFrom] = useState<number | null>(null);
  const [dragOver, setDragOver] = useState<number | null>(null);
  const [data, setData] = useState(tracks);
  if (data !== tracks) {
    // a drag over the old list is a drag to nowhere in the new one
    setData(tracks);
    setDragFrom(null);
    setDragOver(null);
  }

  const ids = useMemo(() => songIds(tracks, (track) => track.source_track_id), [tracks]);
  const rowId = (track: MirroredTrack) => ids.get(track) ?? `p${track.position ?? ''}`;
  const selection = useSongSelection(
    useMemo(
      () => shown.filter((track) => !track.hidden).map((track) => ids.get(track) ?? ''),
      [shown, ids],
    ),
    useMemo(
      () => tracks.filter((track) => !track.hidden).map((track) => ids.get(track) ?? ''),
      [tracks, ids],
    ),
  );
  const { count, more, end } = useStretch(shown.length);
  const dated = useMemo(() => tracks.some((track) => track.added_at), [tracks]);
  // in the playlist's order, whatever order the page shows them in
  const picked = tracks.filter((track) => selection.picked.has(rowId(track)));

  const edit = async (
    action: BatchAction,
    songs: readonly MirroredTrack[],
    to?: { id: number; name: string },
  ) => {
    setBusy(true);
    try {
      const result = await editSongs({
        playlistId,
        action,
        songs: songs.map(
          (track): PickedSong => ({
            position: track.position ?? 0,
            key: track.source_track_id ?? '',
          }),
        ),
        title: songs.length === 1 ? songs[0].track_name : undefined,
        to,
        say: (text, kind, action) =>
          window.showToast?.(text, kind, null, action ? { action } : undefined),
        changed: onRefresh,
      });
      if (result) selection.clear();
    } finally {
      setBusy(false);
    }
  };

  const now = useRef<RowActions>(null as never);
  now.current = {
    play: onPlayFrom,
    copy: setCopying,
    match: setMatching,
    remove: (index) => {
      const track = shown[index];
      if (track.source_track_id) void edit('remove', [track]);
      else {
        // a row from before songs had ids of their own
        setBusy(true);
        onRemoveTrack?.(track.position ?? index + 1);
      }
    },
    tick: (track, range) => selection.toggle(rowId(track), range),
    dragStart: setDragFrom,
    dragOver: setDragOver,
    drop: (index) => {
      const from = dragFrom;
      setDragFrom(null);
      setDragOver(null);
      if (from === null || from === index) return;
      setBusy(true);
      void onReorder?.(movedOrder(tracks.length, from, index));
    },
    dragEnd: () => {
      setDragFrom(null);
      setDragOver(null);
    },
  };
  const [act] = useState<RowActions>(() => ({
    play: (i) => now.current.play(i),
    remove: (i) => now.current.remove(i),
    copy: (track) => now.current.copy(track),
    match: (track) => now.current.match(track),
    tick: (track, range) => now.current.tick(track, range),
    dragStart: (i) => now.current.dragStart(i),
    dragOver: (i) => now.current.dragOver(i),
    drop: (i) => now.current.drop(i),
    dragEnd: () => now.current.dragEnd(),
  }));

  const play = (mode: 'play' | 'queue') => {
    onPlaySongs(picked, mode);
    selection.clear();
  };
  const send = (verb: 'Copy' | 'Move') => ({
    label:
      verb === 'Copy'
        ? t('sync.playlist.copyTo', { defaultValue: 'Copy to…' })
        : t('sync.playlist.moveTo', { defaultValue: 'Move to…' }),
    title:
      verb === 'Copy'
        ? t('sync.playlist.copyToAnotherPlaylist', {
            defaultValue: 'Copy to another playlist',
          })
        : t('sync.playlist.moveToAnotherPlaylist', {
            defaultValue: 'Move to another playlist',
          }),
    run: (button: HTMLElement) =>
      openAddToPlaylist(picked.map(songOf), button, {
        verb,
        not: playlistId,
        run: (to) => void edit(verb === 'Copy' ? 'copy' : 'move', picked, to),
      }),
  });

  return (
    <>
      {selection.picking ? (
        <div className="mm-selectbar">
          <SelectionBar
            count={picked.length}
            allPicked={selection.allPicked}
            busy={busy}
            onToggleAll={selection.toggleAll}
            onClear={selection.clear}
            actions={[
              { label: t('sync.playlist.play', { defaultValue: 'Play' }), run: () => play('play') },
              {
                label: t('sync.playlist.addToQueue', { defaultValue: 'Add to queue' }),
                run: () => play('queue'),
              },
              send('Copy'),
              ...(manage && picked.length === 1 && mayMatch(picked[0])
                ? [
                    {
                      label: t('sync.playlist.pickRightSong', {
                        defaultValue: 'Pick the right song',
                      }),
                      run: () => setMatching(picked[0]),
                    },
                  ]
                : []),
              ...(isAdmin && picked.length === 1 && mayHaveFile(picked[0])
                ? [
                    {
                      label: t('sync.playlist.getAnotherCopy', {
                        defaultValue: 'Get another copy',
                      }),
                      run: () => setCopying(picked[0]),
                    },
                  ]
                : []),
              ...(editable
                ? [
                    send('Move'),
                    {
                      label: t('sync.playlist.toTheTop', { defaultValue: 'To the top' }),
                      run: () => void edit('top', picked),
                    },
                    {
                      label: t('sync.playlist.toTheEnd', { defaultValue: 'To the end' }),
                      run: () => void edit('bottom', picked),
                    },
                    {
                      label: t('sync.playlist.remove', { defaultValue: 'Remove' }),
                      danger: true,
                      run: () => void edit('remove', picked),
                    },
                  ]
                : []),
            ]}
          />
        </div>
      ) : (
        toolbar?.(selection.start)
      )}
      <div
        className={`mm-list${editable ? ' mm-list--editable' : ''}${dated ? ' mm-list--dated' : ''}`}
        data-picking={selection.picking || undefined}
      >
        <div className="mm-list-head">
          <span>#</span>
          <span />
          <span>{t('sync.playlist.colTitle', { defaultValue: 'Title' })}</span>
          <span className="mm-col-album">
            {t('sync.playlist.colAlbum', { defaultValue: 'Album' })}
          </span>
          {dated ? (
            <span className="mm-row-added">
              {t('sync.playlist.colAdded', { defaultValue: 'Added' })}
            </span>
          ) : null}
          <span className="mm-col-dur">{t('sync.playlist.colTime', { defaultValue: 'Time' })}</span>
          <span />
          {editable ? <span /> : null}
        </div>
        {tracks.length > 0 ? (
          shown
            .slice(0, count)
            .map((track, index) => (
              <TrackRow
                key={rowId(track)}
                track={track}
                index={index}
                act={act}
                editable={editable}
                canDrag={draggable}
                busy={busy}
                dragging={dragFrom === index}
                over={dragOver === index && dragFrom !== null && dragFrom !== index}
                picked={selection.picked.has(rowId(track))}
                picking={selection.picking}
                dated={dated}
                serverType={serverType}
                showOrigin={showOrigin}
                replaceable={isAdmin && mayHaveFile(track)}
                matchable={manage && mayMatch(track)}
                addedBy={addedBy?.(track)}
              />
            ))
        ) : (
          <div className="mm-empty">{empty}</div>
        )}
        {more ? <div ref={end} className="mm-list-more" aria-hidden="true" /> : null}
      </div>
      {matching ? (
        <RightSong
          playlistId={playlistId}
          track={matching}
          onSync={onSync}
          onSaved={() => {
            selection.clear();
            onRefresh();
          }}
          onClose={() => setMatching(null)}
        />
      ) : null}
      {copying ? (
        <AnotherCopy
          song={{
            title: copying.track_name ?? '',
            artist: copying.artist_name ?? '',
            album: copying.album_name,
            row: copying,
          }}
          onDone={onRefresh}
          onClose={() => setCopying(null)}
        />
      ) : null}
    </>
  );
}
