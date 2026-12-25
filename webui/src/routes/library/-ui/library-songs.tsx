import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { type KeyboardEvent, type MouseEvent, useMemo, useState } from 'react';

import { useNowPlaying } from '@/features/playback/use-now-playing';
import { AddToPlaylistButton, openAddToPlaylist } from '@/features/playlists/add-to-playlist';
import {
  likeSongs,
  unlikeSongs,
  type UserPlaylistTrack,
} from '@/features/playlists/user-playlists';
import { t as i18nT, useTranslation } from '@/i18n';

import type { LibrarySearch, LibrarySong } from '../-library-v2.songs';

import { formatQuality, qualityParts } from '../-bitrate';
import { libraryV2UiPreferencesQueryOptions } from '../-library-v2.api';
import {
  bulkDeleteSongsRequest,
  deleteLibraryTrackRequest,
  fetchMatchingSongIds,
  fetchSelectedSongs,
  librarySongsQueryOptions,
  matchParts,
  readSongsResponse,
  SELECTED_LIMIT,
  songMeta,
  songPlaylistTrack,
  songQueueTrack,
} from '../-library-v2.songs';
import { useLeftOut } from '../../../features/left-out/left-out';
import { ActionMenu } from '../../artist-detail/-ui/action-menu';
import { SmartDeleteDialog, TRACK_DELETE_COPY } from '../../artist-detail/-ui/smart-delete-dialog';
import { SongCopiesDialog } from './library-song-copies';
import styles from './library-songs.module.css';
import { duration, SongCover } from './song-bits';

/**
 * The library's songs (#1906). Click a song to play it and the list after it;
 * the cover plays it too. The heart likes it, the playlist button files it,
 * the ⋯ menu plays it next, queues it, opens its album or artist, compares
 * its copies, and (admins) deletes it. Tick songs to act on several at once.
 * A search's hit is marked in the title and artist.
 */

/** ``text`` with the search's hit marked. */
function Marked({ text, query }: { text: string; query: string }) {
  return (
    <>
      {matchParts(text, query).map((part, i) =>
        part.hit ? (
          <mark key={i} className={styles.hit}>
            {part.text}
          </mark>
        ) : (
          part.text
        ),
      )}
    </>
  );
}

/** Three bars that move while the song plays and rest when it's paused. */
function PlayingBars({ playing }: { playing: boolean }) {
  return (
    <span className={styles.bars} data-playing={playing || undefined} aria-hidden="true">
      <i />
      <i />
      <i />
    </span>
  );
}

function HeartIcon({ filled }: { filled: boolean }) {
  return (
    <svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true">
      <path
        d="M12 20.5s-7.5-4.6-9.5-9.2C1 7.8 3.2 4.5 6.6 4.5c2.1 0 3.6 1.2 5.4 3.2 1.8-2 3.3-3.2 5.4-3.2 3.4 0 5.6 3.3 4.1 6.8-2 4.6-9.5 9.2-9.5 9.2z"
        fill={filled ? 'currentColor' : 'none'}
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
    </svg>
  );
}

interface RowProps {
  song: LibrarySong;
  query: string;
  isAdmin: boolean;
  selected: boolean;
  selecting: boolean;
  liked: boolean;
  nowPlaying: { here: boolean; playing: boolean };
  onPlay: () => void;
  onToggleSelect: (event: { shiftKey: boolean }) => void;
  onLike: () => void;
  onCompare: () => void;
  onDelete: () => void;
}

function SongRow({
  song,
  query,
  isAdmin,
  selected,
  selecting,
  liked,
  nowPlaying,
  onPlay,
  onToggleSelect,
  onLike,
  onCompare,
  onDelete,
}: RowProps) {
  const { t } = useTranslation();
  const navigate = useNavigate({ from: '/library' });
  const artistId = Number(song.artist_id);
  const albumId = Number(song.album_id);
  const prefsQuery = useQuery(libraryV2UiPreferencesQueryOptions());
  const artistHeader = prefsQuery.data?.artist_page?.header ?? 'rich';
  const artistSearch = <T extends Record<string, unknown>>(previous: T) => ({
    ...previous,
    artist: artistId,
    album: undefined,
    releases: 'library' as const,
    releaseView: undefined,
    header: artistHeader,
  });
  const openArtist = () =>
    artistId
      ? void navigate({ search: (previous) => artistSearch(previous) })
      : void navigate({
          to: '/artist-detail/$source/$id',
          params: { source: 'library', id: String(song.artist_id) },
        });
  const quality = formatQuality(song, qualityParts(prefsQuery.data));
  const taste = useLeftOut({ kind: 'track', name: song.title, artist: song.artist_name });
  const playable = Boolean(song.file_path);

  // the row plays; while songs are ticked it ticks instead, the way a
  // selection works everywhere else. an unowned catalogue hit opens its album
  // so you can wishlist or search for it. its own buttons and links do their thing
  const activate = (event: { shiftKey: boolean }) => {
    if (selecting) {
      if (playable) onToggleSelect(event);
    } else if (playable) {
      onPlay();
    } else if (albumId) {
      void navigate({ search: (previous) => ({ ...previous, album: albumId }) });
    }
  };
  const fromControl = (target: EventTarget) =>
    (target as HTMLElement).closest('button, a, input, [role="button"], [role="menu"]') !== null;

  return (
    <li
      className={styles.row}
      data-song-id={song.id}
      data-selected={selected || undefined}
      data-playing={nowPlaying.here || undefined}
      data-unowned={!playable || undefined}
      tabIndex={0}
      aria-label={t('library.songs.rowAria', {
        title: song.title,
        artist: song.artist_name,
        defaultValue: '{{title}} by {{artist}}',
      })}
      onClick={(e: MouseEvent) => {
        if (!fromControl(e.target)) activate(e);
      }}
      onKeyDown={(e: KeyboardEvent) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === 'Enter') {
          e.preventDefault();
          activate(e);
        } else if (e.key === ' ' && playable) {
          e.preventDefault();
          onToggleSelect(e);
        }
      }}
    >
      {playable ? (
        <input
          type="checkbox"
          className={styles.check}
          checked={selected}
          aria-label={t('library.songs.selectAria', {
            title: song.title,
            defaultValue: 'Select {{title}}',
          })}
          onChange={() => undefined}
          onClick={(e) => {
            e.stopPropagation();
            onToggleSelect(e);
          }}
        />
      ) : null}
      <button
        type="button"
        className={styles.art}
        onClick={onPlay}
        disabled={!playable}
        aria-label={t('library.songs.playAria', {
          title: song.title,
          defaultValue: 'Play {{title}}',
        })}
        title={
          playable
            ? t('library.songs.play', { defaultValue: 'Play' })
            : t('library.songs.noFileToPlay', { defaultValue: 'No file to play' })
        }
      >
        <SongCover url={song.album_thumb_url} />
        {nowPlaying.here ? (
          <span className={styles.nowPlaying}>
            <PlayingBars playing={nowPlaying.playing} />
          </span>
        ) : (
          <span className={styles.playIcon} aria-hidden="true">
            ▶
          </span>
        )}
      </button>
      <div className={styles.text}>
        <div className={styles.title}>
          <span className={styles.titleText}>
            <Marked text={song.title} query={query} />
          </span>
          {song.copies > 1 ? (
            // a span, not a button: phones give every button a 38px touch
            // height, which made this tag a pill that squeezed the title
            <span
              role="button"
              tabIndex={0}
              className={styles.copies}
              title={t('library.songs.compareCopiesTitle', {
                defaultValue: 'Compare the copies of this song',
              })}
              onClick={onCompare}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  e.stopPropagation();
                  onCompare();
                }
              }}
            >
              {t('library.songs.copiesCount', {
                count: song.copies,
                defaultValue_one: '{{count}} copy',
                defaultValue_other: '{{count}} copies',
              })}
            </span>
          ) : null}
        </div>
        <div className={styles.meta}>
          {artistId ? (
            <Link
              className={styles.artist}
              from="/library"
              to="/library"
              search={(previous) => artistSearch(previous)}
            >
              <Marked text={song.artist_name} query={query} />
            </Link>
          ) : (
            <Marked text={song.artist_name} query={query} />
          )}
          <span className={styles.dot}>·</span>
          <Link
            className={styles.album}
            from="/library"
            to="/library"
            search={(previous) => ({ ...previous, album: albumId })}
          >
            {song.album_title || t('library.songs.unknownAlbum', { defaultValue: 'Unknown album' })}
          </Link>
          {songMeta(song) ? (
            <>
              <span className={styles.dot}>·</span>
              {songMeta(song)}
            </>
          ) : null}
        </div>
      </div>
      {quality.label ? (
        <span className={styles.quality} title={quality.title}>
          {quality.label}
        </span>
      ) : !playable ? (
        <span
          className={`${styles.status}${song.wishlisted ? ` ${styles.statusWishlisted}` : ''}`}
          title={
            song.wishlisted
              ? t('library.songs.wishlistedNote', {
                  defaultValue: 'On your wishlist, not downloaded yet',
                })
              : t('library.songs.catalogueNote', {
                  defaultValue: 'In your library catalogue, not downloaded yet',
                })
          }
        >
          {song.wishlisted
            ? t('library.songs.statusWishlisted', { defaultValue: 'Wishlisted' })
            : t('library.songs.statusNotDownloaded', { defaultValue: 'Not downloaded' })}
        </span>
      ) : (
        <span />
      )}
      <span className={styles.time}>{duration(song.duration)}</span>
      <div className={styles.actions}>
        <button
          type="button"
          className={styles.iconBtn}
          data-liked={liked || undefined}
          aria-pressed={liked}
          aria-label={
            liked
              ? t('library.songs.unlikeAria', {
                  title: song.title,
                  defaultValue: 'Unlike {{title}}',
                })
              : t('library.songs.likeAria', { title: song.title, defaultValue: 'Like {{title}}' })
          }
          title={
            liked
              ? t('library.songs.likeRemove', { defaultValue: 'Remove from Liked Songs' })
              : t('library.songs.likeSave', { defaultValue: 'Save to Liked Songs' })
          }
          onClick={onLike}
        >
          <HeartIcon filled={liked} />
        </button>
        <AddToPlaylistButton track={songPlaylistTrack(song)} className={styles.iconBtn} />
        <ActionMenu
          heading={<strong>{song.title}</strong>}
          items={[
            ...(playable
              ? [
                  {
                    key: 'next',
                    label: t('library.songs.playNext', { defaultValue: 'Play next' }),
                    onSelect: () => window.playNext?.(songQueueTrack(song)),
                  },
                  {
                    key: 'queue',
                    label: t('library.songs.addToQueue', { defaultValue: 'Add to queue' }),
                    onSelect: () => window.addToQueue?.(songQueueTrack(song)),
                  },
                ]
              : []),
            {
              key: 'album',
              label: t('library.songs.openAlbum', { defaultValue: 'Open album' }),
              onSelect: () =>
                void navigate({ search: (previous) => ({ ...previous, album: albumId }) }),
            },
            {
              key: 'artist',
              label: t('library.songs.openArtist', { defaultValue: 'Open artist' }),
              onSelect: openArtist,
            },
            ...(song.copies > 1
              ? [
                  {
                    key: 'copies',
                    label: t('library.songs.compareCopiesMenu', {
                      count: song.copies,
                      defaultValue: 'Compare {{count}} copies',
                    }),
                    onSelect: onCompare,
                  },
                ]
              : []),
            ...(taste.offered
              ? [{ key: 'left-out', label: taste.label, onSelect: () => void taste.toggle() }]
              : []),
            ...(isAdmin && playable
              ? [
                  {
                    key: 'delete',
                    label: t('library.songs.delete', { defaultValue: 'Delete…' }),
                    danger: true,
                    title: t('library.songs.deleteTitle', {
                      defaultValue:
                        'Remove it from the library, and its file from disk if you choose',
                    }),
                    onSelect: onDelete,
                  },
                ]
              : []),
          ]}
          trigger={(props) => (
            <button
              type="button"
              {...props}
              className={styles.iconBtn}
              aria-label={t('library.songs.moreAria', {
                title: song.title,
                defaultValue: 'More for {{title}}',
              })}
              title={t('library.songs.more', { defaultValue: 'More' })}
            >
              ⋯
            </button>
          )}
        />
      </div>
    </li>
  );
}

/** Delete one song, or several, through the artist page's dialog. */
async function deleteSongs(songs: LibrarySong[], choice: string): Promise<void> {
  const mode = choice === 'delete_file' ? 'delete_file' : 'db_only';
  let failed = 0;
  let last: Awaited<ReturnType<typeof deleteLibraryTrackRequest>> | null = null;
  for (const song of songs) {
    try {
      last = await deleteLibraryTrackRequest(song, mode);
      if (last.extra) window.showToast?.(last.extra, 'warning');
    } catch {
      failed += 1;
    }
  }
  if (songs.length === 1 && last) {
    window.showToast?.(last.message, last.tone);
  } else if (songs.length > 1) {
    const done = songs.length - failed;
    window.showToast?.(
      failed
        ? i18nT('library.songs.deletedSome', {
            done,
            total: songs.length,
            failed,
            defaultValue: "Deleted {{done}} of {{total}} songs; {{failed}} couldn't be",
          })
        : mode === 'delete_file'
          ? i18nT('library.songs.deletedFiles', {
              count: done,
              defaultValue_one: 'Deleted {{count}} song, files too',
              defaultValue_other: 'Deleted {{count}} songs, files too',
            })
          : i18nT('library.songs.deletedCount', {
              count: done,
              defaultValue_one: 'Deleted {{count}} song',
              defaultValue_other: 'Deleted {{count}} songs',
            }),
      failed ? 'warning' : 'success',
    );
  }
  if (songs.length === 1 && !last) {
    window.showToast?.(
      i18nT('library.songs.deleteOneFailed', {
        title: songs[0].title,
        defaultValue: "Couldn't delete {{title}}",
      }),
      'error',
    );
  }
}

export interface LibrarySongListProps {
  songs: LibrarySong[];
  isAdmin: boolean;
  /** after a delete: refetch whatever list this is */
  onChanged: () => void;
  /** the search, to mark its hit */
  query?: string;
  /** where a play says it's from ("Songs", "Songs matching love") */
  context?: string;
  /** a newer list is loading: keep this one, dimmed */
  stale?: boolean;
  /** full filter state so selection persists across pages and can select all matching (#2339) */
  search?: LibrarySearch;
  /** total matching songs across all pages */
  totalCount?: number;
}

/** The rows, their selection bar, and the dialogs they share. */
export function LibrarySongList({
  songs,
  isAdmin,
  onChanged,
  query = '',
  context = i18nT('library.songs.songsHeading', { defaultValue: 'Songs' }),
  stale = false,
  search,
  totalCount,
}: LibrarySongListProps) {
  const { t } = useTranslation();
  const nowPlaying = useNowPlaying();
  const [selected, setSelected] = useState<ReadonlySet<string>>(() => new Set());
  const [knownById, setKnownById] = useState<ReadonlyMap<string, LibrarySong>>(() => new Map());
  // #2548: the anchor is a song id, found in the list at click time. an index
  // goes stale when the scroll window drops or adds a page above it
  const [anchor, setAnchor] = useState<string | null>(null);
  const [likes, setLikes] = useState<ReadonlyMap<string, boolean>>(() => new Map());
  const [deleting, setDeleting] = useState<{
    ids: string[];
    label?: string;
    single?: LibrarySong;
  } | null>(null);
  const [comparing, setComparing] = useState<LibrarySong | null>(null);
  const [selectingAll, setSelectingAll] = useState(false);

  // persist selection across page changes when filter state is given (#2339);
  // only reset when the search/filters themselves change
  const filterKey = search
    ? `${search.q}|${search.letter}|${search.dupes ? '1' : '0'}|${search.quality}`
    : songs.map((s) => s.id).join('|');
  const [selectionFor, setSelectionFor] = useState(filterKey);
  if (selectionFor !== filterKey) {
    setSelectionFor(filterKey);
    setSelected(new Set());
    setKnownById(new Map());
    setAnchor(null);
  }

  // remember loaded songs across pages so toolbar actions work on cross-page picks
  const pageById = useMemo(() => {
    const m = new Map<string, LibrarySong>(knownById);
    for (const s of songs) m.set(String(s.id), s);
    return m;
  }, [knownById, songs]);

  const picked = useMemo(() => {
    const out: LibrarySong[] = [];
    selected.forEach((id) => {
      const s = pageById.get(id);
      if (s) out.push(s);
    });
    return out;
  }, [pageById, selected]);
  const isLiked = (song: LibrarySong) => likes.get(String(song.id)) ?? Boolean(song.liked);
  // "select all matching" ticks songs the list never loaded
  const rowsMissing = picked.length < selected.size;
  const allLiked = Array.from(selected).every(
    (id) => likes.get(id) ?? Boolean(pageById.get(id)?.liked),
  );
  const [gathering, setGathering] = useState(false);

  /** do something with every ticked song, the ones the list never loaded too */
  const withPicked = async (act: (songs: LibrarySong[]) => unknown) => {
    if (!search || !rowsMissing) {
      act(picked);
      return;
    }
    setGathering(true);
    try {
      const found = await fetchSelectedSongs(search, selected);
      const have = new Set(found.map((s) => String(s.id)));
      const all = [...found, ...picked.filter((s) => !have.has(String(s.id)))];
      if (selected.size > SELECTED_LIMIT) {
        window.showToast?.(
          t('library.songs.selectedTooMany', {
            selected: selected.size.toLocaleString(),
            limit: SELECTED_LIMIT.toLocaleString(),
            defaultValue: '{{selected}} songs selected, using the first {{limit}}',
          }),
          'info',
        );
      }
      act(all.slice(0, SELECTED_LIMIT));
    } catch (error) {
      window.showToast?.(
        t('library.songs.selectedLoadFailed', {
          message:
            error instanceof Error
              ? error.message
              : t('library.songs.unknownError', { defaultValue: 'unknown error' }),
          defaultValue: "Couldn't load the selected songs: {{message}}",
        }),
        'error',
      );
    } finally {
      setGathering(false);
    }
  };

  const toggle = (index: number, shiftKey: boolean) => {
    setKnownById((prev) => {
      const next = new Map(prev);
      for (const s of songs) next.set(String(s.id), s);
      return next;
    });
    setSelected((prev) => {
      const next = new Set(prev);
      const id = String(songs[index].id);
      const at = anchor === null ? -1 : songs.findIndex((s) => String(s.id) === anchor);
      if (shiftKey && at >= 0) {
        const [from, to] = at < index ? [at, index] : [index, at];
        // a range never takes an unowned search hit: no file, nothing to delete
        for (let i = from; i <= to; i += 1) {
          if (songs[i].file_path) next.add(String(songs[i].id));
        }
      } else if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
    setAnchor(String(songs[index].id));
  };

  const owned = songs.filter((s) => s.file_path);
  const allOnPageSelected = owned.length > 0 && owned.every((s) => selected.has(String(s.id)));

  const togglePage = () => {
    setKnownById((prev) => {
      const next = new Map(prev);
      for (const s of songs) next.set(String(s.id), s);
      return next;
    });
    setSelected((prev) => {
      const next = new Set(prev);
      if (allOnPageSelected) {
        for (const s of owned) next.delete(String(s.id));
      } else {
        for (const s of owned) next.add(String(s.id));
      }
      return next;
    });
  };

  const selectAllMatching = async () => {
    if (!search || selectingAll) return;
    setSelectingAll(true);
    try {
      const res = await fetchMatchingSongIds(search);
      setSelected(new Set(res.ids.map(String)));
      if (res.capped) {
        window.showToast?.(
          t('library.songs.selectedFirstMatching', {
            formatted: res.ids.length.toLocaleString(),
            defaultValue: 'Selected first {{formatted}} matching songs',
          }),
          'info',
        );
      }
    } catch (error) {
      window.showToast?.(
        t('library.songs.selectAllFailed', {
          message:
            error instanceof Error
              ? error.message
              : t('library.songs.unknownError', { defaultValue: 'unknown error' }),
          defaultValue: "Couldn't select all matching songs: {{message}}",
        }),
        'error',
      );
    } finally {
      setSelectingAll(false);
    }
  };

  const playFrom = (index: number) => {
    const queue = songs
      .slice(index)
      .filter((s) => s.file_path)
      .map(songQueueTrack);
    if (queue.length) void window.playTrackList?.(queue, context);
  };

  const setLiked = async (targets: LibrarySong[], like: boolean) => {
    const tracks = targets
      .map(songPlaylistTrack)
      .filter((track): track is UserPlaylistTrack => track !== null);
    if (!tracks.length) return;
    setLikes((prev) => {
      const next = new Map(prev);
      for (const s of targets) next.set(String(s.id), like);
      return next;
    });
    try {
      if (like) await likeSongs(tracks);
      else await unlikeSongs(tracks);
      if (targets.length > 1) {
        window.showToast?.(
          like
            ? t('library.songs.likedCount', {
                count: targets.length,
                defaultValue_one: 'Liked {{count}} song',
                defaultValue_other: 'Liked {{count}} songs',
              })
            : t('library.songs.removedFromLiked', {
                count: targets.length,
                defaultValue_one: 'Removed {{count}} from Liked Songs',
                defaultValue_other: 'Removed {{count}} from Liked Songs',
              }),
          'success',
        );
      }
    } catch (error) {
      // put the hearts back the way they were
      setLikes((prev) => {
        const next = new Map(prev);
        for (const s of targets) next.set(String(s.id), !like);
        return next;
      });
      window.showToast?.(
        t('library.songs.likedUpdateFailed', {
          message:
            error instanceof Error
              ? error.message
              : t('library.songs.unknownError', { defaultValue: 'unknown error' }),
          defaultValue: "Couldn't update Liked Songs: {{message}}",
        }),
        'error',
      );
    }
  };

  const remove = async (choice: string) => {
    const target = deleting;
    setDeleting(null);
    if (!target?.ids.length) return;
    if (target.single) {
      await deleteSongs([target.single], choice);
    } else {
      const ids = target.ids.map((s) => Number.parseInt(s, 10)).filter((n) => Number.isFinite(n));
      // the dialog's own choice. it was read as another name and the files stayed
      const deleteFiles = choice === TRACK_DELETE_COPY.deleteChoice;
      try {
        const res = await bulkDeleteSongsRequest(ids, { deleteFiles });
        const n = res.deleted_count ?? ids.length;
        const extras: string[] = [];
        if (res.albums_removed)
          extras.push(
            t('library.songs.emptyAlbums', {
              count: res.albums_removed,
              defaultValue_one: '{{count}} empty album',
              defaultValue_other: '{{count}} empty albums',
            }),
          );
        if (res.artists_removed)
          extras.push(
            t('library.songs.emptyArtists', {
              count: res.artists_removed,
              defaultValue_one: '{{count}} artist',
              defaultValue_other: '{{count}} artists',
            }),
          );
        const suffix = extras.length
          ? t('library.songs.cleanedUpSuffix', {
              extras: extras.join(', '),
              defaultValue: ' (cleaned up {{extras}})',
            })
          : '';
        window.showToast?.(
          `${
            deleteFiles
              ? t('library.songs.deletedFiles', {
                  count: n,
                  defaultValue_one: 'Deleted {{count}} song, files too',
                  defaultValue_other: 'Deleted {{count}} songs, files too',
                })
              : t('library.songs.deletedCount', {
                  count: n,
                  defaultValue_one: 'Deleted {{count}} song',
                  defaultValue_other: 'Deleted {{count}} songs',
                })
          }${suffix}`,
          res.files_failed ? 'warning' : 'success',
        );
      } catch (error) {
        window.showToast?.(
          t('library.songs.deleteSongsFailed', {
            message:
              error instanceof Error
                ? error.message
                : t('library.songs.unknownError', { defaultValue: 'unknown error' }),
            defaultValue: "Couldn't delete songs: {{message}}",
          }),
          'error',
        );
      }
    }
    setSelected(new Set());
    onChanged();
  };

  const clear = () => setSelected(new Set());
  const playable = (list: LibrarySong[]) => list.filter((s) => s.file_path);
  const nothingToPlay = gathering || (!rowsMissing && !playable(picked).length);

  return (
    <>
      <ul
        className={styles.list}
        id="library-songs-list"
        data-stale={stale || undefined}
        data-selecting={selected.size > 0 || undefined}
        aria-busy={stale || undefined}
      >
        {songs.map((song, index) => (
          <SongRow
            key={song.id}
            song={song}
            query={query}
            isAdmin={isAdmin}
            selected={selected.has(String(song.id))}
            selecting={selected.size > 0}
            liked={isLiked(song)}
            nowPlaying={{
              here: nowPlaying.id !== null && nowPlaying.id === String(song.id),
              playing: nowPlaying.playing,
            }}
            onPlay={() => playFrom(index)}
            onToggleSelect={(e) => toggle(index, e.shiftKey)}
            onLike={() => void setLiked([song], !isLiked(song))}
            onCompare={() => setComparing(song)}
            onDelete={() => setDeleting({ ids: [String(song.id)], single: song })}
          />
        ))}
      </ul>

      {selected.size > 0 ? (
        <div
          className={styles.selectionBar}
          role="toolbar"
          aria-label={t('library.songs.selectionAria', { defaultValue: 'Selected songs' })}
        >
          <span className={styles.selectionCount}>
            {gathering
              ? t('library.songs.loadingSongs', { defaultValue: 'Loading songs…' })
              : t('library.songs.selectedCount', {
                  formatted: selected.size.toLocaleString(),
                  defaultValue: '{{formatted}} selected',
                })}
          </span>
          <button type="button" className={styles.barBtn} onClick={togglePage}>
            {allOnPageSelected
              ? t('library.songs.deselectShown', { defaultValue: 'Deselect shown' })
              : t('library.songs.selectShown', { defaultValue: 'Select shown' })}
          </button>
          {search && totalCount && selected.size < totalCount ? (
            <button
              type="button"
              className={styles.barBtn}
              disabled={selectingAll}
              onClick={() => void selectAllMatching()}
            >
              {selectingAll
                ? t('library.songs.selecting', { defaultValue: 'Selecting…' })
                : t('library.songs.selectAllMatching', {
                    formatted: totalCount.toLocaleString(),
                    defaultValue: 'Select all {{formatted}} matching',
                  })}
            </button>
          ) : null}
          <button
            type="button"
            className={styles.barBtn}
            disabled={nothingToPlay}
            onClick={() =>
              void withPicked((list) =>
                window.playTrackList?.(playable(list).map(songQueueTrack), context),
              )
            }
          >
            {t('library.songs.playSelected', { defaultValue: '▶ Play' })}
          </button>
          <button
            type="button"
            className={styles.barBtn}
            disabled={nothingToPlay}
            onClick={() =>
              void withPicked((list) =>
                window.addTracksToQueue?.(playable(list).map(songQueueTrack)),
              )
            }
          >
            {t('library.songs.addToQueue', { defaultValue: 'Add to queue' })}
          </button>
          <button
            type="button"
            className={styles.barBtn}
            disabled={gathering}
            onClick={(e) => {
              const button = e.currentTarget;
              void withPicked((list) =>
                openAddToPlaylist(
                  list
                    .map(songPlaylistTrack)
                    .filter((track): track is UserPlaylistTrack => track !== null),
                  button,
                ),
              );
            }}
          >
            {t('library.songs.addToPlaylist', { defaultValue: 'Add to playlist' })}
          </button>
          <button
            type="button"
            className={styles.barBtn}
            disabled={gathering}
            onClick={() => void withPicked((list) => setLiked(list, !allLiked))}
          >
            {allLiked
              ? t('library.songs.unlike', { defaultValue: 'Unlike' })
              : t('library.songs.like', { defaultValue: '♥ Like' })}
          </button>
          {isAdmin ? (
            <button
              type="button"
              className={`${styles.barBtn} ${styles.barDanger}`}
              onClick={() =>
                setDeleting(
                  selected.size === 1 && picked.length === 1
                    ? { ids: [String(picked[0].id)], single: picked[0] }
                    : { ids: Array.from(selected) },
                )
              }
            >
              {t('library.songs.delete', { defaultValue: 'Delete…' })}
            </button>
          ) : null}
          <button type="button" className={styles.barClear} onClick={clear}>
            {t('library.songs.clear', { defaultValue: 'Clear' })}
          </button>
        </div>
      ) : null}

      {deleting ? (
        <SmartDeleteDialog
          copy={
            deleting.single
              ? {
                  ...TRACK_DELETE_COPY,
                  title: t('library.songs.deleteSongTitle', {
                    title: deleting.single.title,
                    defaultValue: 'Delete {{title}}',
                  }),
                }
              : {
                  ...TRACK_DELETE_COPY,
                  title: t('library.songs.deleteSongsTitle', {
                    count: deleting.ids.length,
                    formatted: deleting.ids.length.toLocaleString(),
                    defaultValue_one: 'Delete {{formatted}} song',
                    defaultValue_other: 'Delete {{formatted}} songs',
                  }),
                  noun: t('library.songs.deleteSongsNoun', {
                    count: deleting.ids.length,
                    formatted: deleting.ids.length.toLocaleString(),
                    defaultValue_one: '{{formatted}} song',
                    defaultValue_other: '{{formatted}} songs',
                  }),
                  keepDesc: t('library.songs.deleteKeepDesc', {
                    defaultValue: 'Remove their database entries only. Files stay on disk.',
                  }),
                  deleteTitle: t('library.songs.deleteFilesTitle', {
                    defaultValue: 'Delete Files Too',
                  }),
                  deleteDesc: t('library.songs.deleteFilesDesc', {
                    defaultValue:
                      'Delete their audio files, clean up leftover artwork/lyrics, empty folders, and empty albums or artists.',
                  }),
                }
          }
          what={
            // one row with several files loses only the file it shows
            (deleting.single?.file_ids?.length ?? 0) > 1
              ? undefined
              : { track_ids: deleting.ids.map(Number).filter(Number.isInteger) }
          }
          onChoose={(choice) => void remove(choice)}
          onClose={() => setDeleting(null)}
        />
      ) : null}

      {comparing ? (
        <SongCopiesDialog
          song={comparing}
          isAdmin={isAdmin}
          onClose={() => setComparing(null)}
          onChanged={onChanged}
        />
      ) : null}
    </>
  );
}

/** Placeholder rows while the first page loads. */
export function LibrarySongSkeleton({ rows = 8 }: { rows?: number }) {
  return (
    <ul className={styles.list} aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => (
        <li key={i} className={`${styles.row} ${styles.skeleton}`}>
          <span />
          <span className={styles.skelArt} />
          <span className={styles.skelText}>
            <i />
            <i />
          </span>
        </li>
      ))}
    </ul>
  );
}

const STRIP_SIZE = 5;

/** The strip's query. The page asks the same one (react-query shares it) to
 *  know whether a search that found no artists did find songs. */
export function songsStripQueryOptions(profileId: number, search: LibrarySearch) {
  return librarySongsQueryOptions(
    profileId,
    { ...search, letter: 'all', page: 1, sort: '', dupes: false, quality: '' },
    STRIP_SIZE,
  );
}

/**
 * The top song matches above an artist or album search, so typing a song's
 * name in the library search finds it whichever view you're in.
 */
export function LibrarySongsStrip({
  profileId,
  search,
  isAdmin,
  onSeeAll,
}: {
  profileId: number;
  search: LibrarySearch;
  isAdmin: boolean;
  onSeeAll: () => void;
}) {
  const { t } = useTranslation();
  const q = search.q.trim();
  const query = useQuery({
    ...songsStripQueryOptions(profileId, search),
    enabled: q.length >= 2,
  });
  if (q.length < 2) return null;
  let songs: LibrarySong[] = [];
  let total = 0;
  let capped = false;
  try {
    const read = readSongsResponse(query.data);
    songs = read.songs;
    total = read.pagination.totalCount;
    capped = read.capped;
  } catch {
    return null;
  }
  if (!songs.length) return null;
  return (
    <section
      className={styles.strip}
      aria-label={t('library.songs.stripAria', { defaultValue: 'Songs that match' })}
    >
      <header className={styles.stripHead}>
        <h3>{t('library.songs.songsHeading', { defaultValue: 'Songs' })}</h3>
        {total > songs.length || capped ? (
          <button type="button" className={styles.seeAll} onClick={onSeeAll}>
            {t('library.songs.seeAllSongs', {
              formatted: capped ? `${total.toLocaleString()}+` : total.toLocaleString(),
              defaultValue: 'See all {{formatted}} songs →',
            })}
          </button>
        ) : null}
      </header>
      <LibrarySongList
        songs={songs}
        isAdmin={isAdmin}
        query={q}
        context={t('library.songs.contextSongsMatching', {
          q,
          defaultValue: 'Songs matching "{{q}}"',
        })}
        stale={query.isPlaceholderData}
        onChanged={() => void query.refetch()}
      />
    </section>
  );
}
