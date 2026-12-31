/**
 * one playlist. yours: play it, shuffle it, and change everything (name,
 * description, the songs, their order, duplicate it, delete it). mirrored:
 * play it, or make it yours (an editable copy; the mirror keeps following
 * its source). songs you can't play stay in the list, dimmed, with why.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { HTTPError } from 'ky';
import { useMemo, useState } from 'react';

import { AnotherCopy } from '@/features/playlists/another-copy';
import { editSongs, type BatchAction } from '@/features/playlists/batch-edit';
import { FilesToo, filesText, useFilesPreview } from '@/features/playlists/files-too';
import { SelectionBar } from '@/features/playlists/selection-bar';
import { PinIcon } from '@/features/playlists/shelf-drag';
import { SourceProblemNote } from '@/features/playlists/source-problem';
import { songIds, useSongSelection } from '@/features/playlists/use-song-selection';
import {
  addedLabel,
  fetchFlowOrder,
  type FlowOrder,
  undoOrder,
} from '@/features/playlists/user-playlists';
import { currentPlace } from '@/platform/place';
import { useMyPermissions, usePermMode, usePermOn } from '@/platform/shell/my-permissions';

import type { PlaylistDetail, PlaylistSong } from '../-player.api';

import { runtime } from '../-lib/format';
import { albumArtwork, remoteImage } from '../-lib/images';
import { friendAlbumHref } from '../-lib/merged-friends';
import { usePlaysMissing } from '../-lib/missing-songs';
import {
  playlistItems,
  songCount,
  songFromRow,
  songPlays,
  sortSongs,
  sourceName,
  type SongSort,
} from '../-lib/playlists';
import { sharePageLink } from '../-lib/share';
import { SHARE_LINKS_PERMISSION } from '../-lib/share-links';
import { playlistEdits, playlistQuery } from '../-player.api';
import { DownloadButton } from '../-ui/download-button';
import {
  CopyIcon,
  LinkIcon,
  PencilIcon,
  PlusIcon,
  SearchIcon,
  ShuffleIcon,
  TrashIcon,
} from '../-ui/icons';
import { Empty, PlayButton, styles as k } from '../-ui/kit';
import { openAddToPlaylist } from '../-ui/music/add-to-playlist';
import { CoverSheet } from '../-ui/music/cover-sheet';
import c from '../-ui/music/cover-sheet.module.css';
import { getSong } from '../-ui/music/get-song';
import m from '../-ui/music/music.module.css';
import { PlaylistCover } from '../-ui/music/playlist-cover';
import { usePlaylistOrder } from '../-ui/music/playlist-order';
import { PlaylistSuggestions } from '../-ui/music/playlist-suggestions';
import { RadioButton } from '../-ui/music/sonic-adventure';
import { TrackList, type TrackRow } from '../-ui/music/track-list';
import { useKeepApart } from '../-ui/music/use-keep-apart';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { notify } from '../-ui/notice';
import { QueueIcon } from '../-ui/playback/icons';
import { getEngine, playItems, usePlayer } from '../-ui/playback/use-player';
import { PluginButton, PluginRows } from '../-ui/plugins/sections';
import { usePluginSongActions } from '../-ui/plugins/song-actions';
import { useSections } from '../-ui/sections';
import { openShareLink } from '../-ui/share-link';
import { ConfirmSheet, Sheet } from '../-ui/sheet';
import sh from '../-ui/sheet.module.css';

export const Route = createFileRoute('/player/music/playlist/$playlistId')({
  component: PlaylistPage,
});

type Dialog = 'edit' | 'cover' | 'delete' | 'copy' | null;

/** what the order by sound went by, in the main app's words */
function flowLine(flow: FlowOrder | undefined): string {
  if (!flow) return 'Couldn’t work out an order. Try again in a moment';
  if (flow.too_long) return 'This playlist is too long to order by sound';
  if (!flow.order.length) return 'SoulSync hasn’t listened to enough of these songs yet';
  return flow.analysed >= flow.total
    ? 'Each song leads into the next, by sound, key and tempo'
    : `Ordered by ${flow.analysed} of ${flow.total} songs, the rest aren’t in your library or haven’t been listened to yet`;
}

function EditPlaylist({ playlist, onClose }: { playlist: PlaylistDetail; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [name, setName] = useState(playlist.name);
  const [about, setAbout] = useState(playlist.description ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      if (name.trim() && name.trim() !== playlist.name)
        await playlistEdits.rename(playlist.id, name.trim());
      if (about.trim() !== (playlist.description ?? ''))
        await playlistEdits.describe(playlist.id, about.trim());
      await queryClient.invalidateQueries({ queryKey: ['player', 'playlist', playlist.id] });
      await queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] });
      onClose();
    } catch {
      setError("Couldn't save that. Try again.");
      setBusy(false);
    }
  };
  return (
    <Sheet
      title="Edit playlist"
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
            {busy ? 'Saving…' : 'Save'}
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
        {!playlist.liked ? (
          <label className={sh.field}>
            Name
            <input
              className={sh.input}
              value={name}
              maxLength={120}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
        ) : null}
        <label className={sh.field}>
          Description
          <textarea
            className={sh.input}
            value={about}
            maxLength={500}
            placeholder="What it's for, when to play it"
            onChange={(e) => setAbout(e.target.value)}
          />
        </label>
        {error ? <p className={sh.error}>{error}</p> : null}
      </form>
    </Sheet>
  );
}

function DeletePlaylist({
  playlist,
  onClose,
  onFailed,
}: {
  playlist: PlaylistDetail;
  onClose: () => void;
  onFailed: (text: string) => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { isAdmin } = useMyPermissions();
  const [busy, setBusy] = useState(false);
  const [files, setFiles] = useState(false);
  const preview = useFilesPreview([playlist.id], isAdmin && currentPlace() === null);
  const remove = async () => {
    setBusy(true);
    try {
      const done = await playlistEdits.remove(playlist.id, files ? (preview?.token ?? null) : null);
      await queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] });
      if (done.files) {
        notify(
          `Deleted ${playlist.name}. ${filesText(done.files)}`,
          done.files.failed ? 'error' : 'info',
        );
      }
      void navigate({ to: '/player/music/playlists' });
    } catch (e) {
      // the files changed since they were counted: nothing was deleted
      const stale = e instanceof HTTPError && e.response.status === 409;
      onFailed(stale ? e.message : "Couldn't delete it. Try again.");
    }
  };
  return (
    <ConfirmSheet
      title={`Delete ${playlist.name}?`}
      confirm={files ? 'Delete with files' : 'Delete'}
      danger
      busy={busy}
      onClose={onClose}
      onConfirm={() => void remove()}
    >
      The playlist goes for good, here and in SoulSync.
      {files ? null : ' The songs stay in your library.'}
      <FilesToo preview={preview} on={files} onChange={setFiles} disabled={busy} />
    </ConfirmSheet>
  );
}

function PlaylistPage() {
  const shelf = usePlaylistOrder();
  const sections = useSections();
  const id = Number(Route.useParams().playlistId);
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const detail = useQuery({
    ...playlistQuery(id),
    enabled: sections.music && Number.isFinite(id),
    retry: false,
  });
  const [find, setFind] = useState('');
  const [dialog, setDialog] = useState<Dialog>(null);
  const [copying, setCopying] = useState<PlaylistSong | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  // an edit shows at once; the server's answer replaces it
  const [order, setOrder] = useState<number[] | null>(null);
  const [sort, setSort] = useState<SongSort>('order');
  // something playing: the songs can go next or at the end of its queue
  const playing = !!usePlayer('now-playing').item;
  const plays = usePlaysMissing();
  const mayGet = usePermMode('music') !== 'none' && currentPlace() === null;
  const canShareLinks = usePermOn(SHARE_LINKS_PERMISSION);

  const p = detail.data;
  const { asked, keep } = useKeepApart(p);
  const songs = useMemo(() => {
    if (!p) return [];
    if (!order || order.length !== p.songs.length) return p.songs;
    return order.map((i) => p.songs[i]);
  }, [p, order]);
  const ids = useMemo(() => songIds(p?.songs ?? [], (x) => x.key), [p]);
  // under the playlist's own key: an edit asks for it again
  const flow = useQuery({
    queryKey: ['player', 'playlist', id, 'flow'],
    queryFn: () => fetchFlowOrder(id),
    enabled: sort === 'sound' && !!p,
    retry: false,
  });
  const flowed = flow.data?.order.length ? flow.data.order : null;
  const sorted = useMemo(() => sortSongs(songs, sort, flowed), [songs, sort, flowed]);
  const { isAdmin } = useMyPermissions();
  const needle = find.trim().toLowerCase();
  const shown = useMemo(
    () =>
      sorted.filter(
        (x) =>
          !needle ||
          x.title.toLowerCase().includes(needle) ||
          x.artist.toLowerCase().includes(needle) ||
          x.album.toLowerCase().includes(needle),
      ),
    [sorted, needle],
  );
  const rows = useMemo(
    () =>
      shown.map((x, i): TrackRow => {
        const [missing = null] =
          p && x.track_id === null ? playlistItems({ ...p, songs: [x] }, undefined, plays) : [];
        return {
          key: ids.get(x) ?? `p${x.position}`,
          title: x.title,
          // its place in the playlist, also while a move is being saved
          number: sort === 'order' && !needle ? i + 1 : x.position,
          trackId: x.track_id,
          artist: x.artist,
          artistHref: x.artist_id ? `/player/music/artist/${x.artist_id}` : undefined,
          album: x.album,
          albumHref: x.album_id
            ? `/player/music/album/${x.album_id}`
            : x.friend
              ? friendAlbumHref(x.friend.id, x.friend.album_id)
              : undefined,
          art: albumArtwork(x.album_id) ?? remoteImage(x.image_url),
          duration: x.duration_ms ? x.duration_ms / 1000 : null,
          end: addedLabel(x.added_at) || undefined,
          why:
            x.unplayable === 'explicit'
              ? 'Explicit, hidden for this profile'
              : x.apart
                ? 'Kept out of your library'
                : undefined,
          from: x.friend?.name,
          song: songFromRow(x),
          missing,
          ...(x.apart && mayGet
            ? {
                onMissingAction: () => void keep([x.apart!], x.title),
                missingActionLabel: asked.has(x.apart) ? 'Adding…' : 'Add to library',
                missingActionBusy: asked.has(x.apart),
                requestLabel: 'Add to library',
              }
            : missing && mayGet
              ? { onRequest: () => void getSong(missing) }
              : {}),
        };
      }),
    [shown, ids, sort, needle, p, plays, mayGet, asked, keep],
  );
  const selection = useSongSelection(
    useMemo(() => rows.map((r) => r.key), [rows]),
    useMemo(() => [...ids.values()], [ids]),
  );
  // What you see is what plays, including the current sort.
  const queue = useMemo(
    () => (p ? playlistItems({ ...p, songs: sorted }, undefined, plays) : []),
    [p, sorted, plays],
  );
  const fromPlugins = usePluginSongActions();
  const picked = useMemo(
    () => sorted.filter((x) => selection.picked.has(ids.get(x) ?? '')),
    [sorted, ids, selection.picked],
  );

  const hidden = useMemo(
    () => p?.songs.filter((x) => x.unplayable === 'explicit').length ?? 0,
    [p],
  );
  if (!sections.music) return <NotPartOfProfile what="Music" single />;
  if (detail.isLoading)
    return <div className={k.skeleton} style={{ height: '50vh', marginTop: '2rem' }} />;
  if (!p) return <NotFound what="Playlist" />;

  const yours = p.kind === 'yours';
  // shared with you (core/playlists/collab.py): an editor changes the songs,
  // a viewer plays it, only the owner renames, downloads or deletes it
  const role = p.role ?? 'owner';
  const owned = yours && role === 'owner';
  // on a friend's server nothing here is yours to change or keep
  const visiting = currentPlace() !== null;
  const canEdit = yours && role !== 'viewer' && !visiting;
  const apart = p.songs.flatMap((x) => (x.apart ? [x.apart] : []));
  const missing = p.songs.length - p.playable_count - hidden - apart.length;
  const from = sourceName(p.source);
  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ['player', 'playlist', id] });
    await queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] });
    setOrder(null);
  };

  const playAt = (target: PlaylistSong) => {
    if (!songPlays(target, plays)) return;
    // counted, not looked up by track: a song can be in here twice
    const before = sorted.slice(0, sorted.indexOf(target));
    playItems(queue, before.filter((x) => songPlays(x, plays)).length);
  };

  const edit = async (
    action: BatchAction,
    picked: readonly PlaylistSong[],
    to?: { id: number; name: string },
  ) => {
    setNote(null);
    setBusy(true);
    try {
      const done = await editSongs({
        playlistId: p.id,
        action,
        songs: picked.map((x) => ({ position: x.position, key: x.key ?? '' })),
        title: picked.length === 1 ? picked[0].title : undefined,
        to,
        say: (text, kind, act) => notify(text, kind === 'error' ? 'error' : 'info', act),
        changed: async () => {
          await Promise.all([
            // both of them: this one, and the one the songs went to
            queryClient.invalidateQueries({ queryKey: ['player', 'playlist'] }),
            queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] }),
            queryClient.invalidateQueries({ queryKey: ['player', 'playlist-membership'] }),
          ]);
          setOrder(null);
        },
      });
      if (done) selection.clear();
    } finally {
      setBusy(false);
    }
  };

  const move = async (from: number, to: number) => {
    // songs is already in this order. Copy its indices, including repeated tracks.
    const next = order && order.length === p.songs.length ? [...order] : p.songs.map((_, i) => i);
    const [picked] = next.splice(from, 1);
    next.splice(to, 0, picked);
    setOrder(next);
    try {
      // every position, 1-based, in the new order
      await playlistEdits.reorder(
        p.id,
        next.map((i) => p.songs[i].position),
      );
      await refresh();
    } catch {
      setOrder(null);
      setNote('The playlist changed somewhere else. It has been reloaded.');
      await refresh();
    }
  };

  const keepOrder = async () => {
    const next = sorted.map((x) => x.position);
    const save = async (positions: number[]) => {
      try {
        await playlistEdits.reorder(p.id, positions);
      } catch {
        setNote('The playlist changed somewhere else. It has been reloaded.');
      }
      await refresh();
    };
    setBusy(true);
    await save(next);
    setSort('order');
    setBusy(false);
    notify("Kept as the playlist's order", 'info', {
      label: 'Undo',
      run: () => void save(undoOrder(next)),
    });
  };

  const pickedItems = playlistItems({ ...p, songs: picked }, undefined, plays);
  const send = (verb: 'Copy' | 'Move') => ({
    label: `${verb} to…`,
    title: `${verb} to another playlist`,
    run: () =>
      openAddToPlaylist(picked.map(songFromRow), {
        verb,
        not: p.id,
        run: (to) => void edit(verb === 'Copy' ? 'copy' : 'move', picked, to),
      }),
  });

  return (
    <>
      <header className={m.plHero}>
        <div className={m.plBackdrop} aria-hidden="true">
          <PlaylistCover playlist={p} size="hero" />
        </div>
        {(owned || !yours) && !p.liked && !visiting ? (
          <button
            type="button"
            className={c.change}
            aria-label={`Change the cover of ${p.name}`}
            onClick={() => setDialog('cover')}
            data-nav
          >
            <PlaylistCover playlist={p} size="hero" />
            <span className={c.changeHint} aria-hidden="true">
              <PencilIcon />
              Change cover
            </span>
          </button>
        ) : (
          <PlaylistCover playlist={p} size="hero" />
        )}
        <div className={m.plText}>
          <span className={m.plKicker}>
            {owned
              ? 'Your playlist'
              : yours
                ? `Shared by ${p.shared_by ?? 'someone'}`
                : p.smart
                  ? 'Smart playlist'
                  : from
                    ? `Mirrored from ${from}`
                    : 'Mirrored playlist'}
          </span>
          <h1 className={m.plTitle}>{p.name}</h1>
          {p.description ? <p className={m.plAbout}>{p.description}</p> : null}
          {visiting ? null : <SourceProblemNote problem={p.source_problem} />}
          <div className={m.plMeta}>
            <span>{songCount(p.songs.length)}</span>
            {p.duration_ms ? <span>{runtime(p.duration_ms / 1000)}</span> : null}
            {missing ? <span>{missing.toLocaleString()} not in your library</span> : null}
            {p.kept_apart || apart.length ? (
              <span title="What this playlist downloads stays out of your library until you add it or like it. A song that leaves the playlist is deleted a day later.">
                {apart.length
                  ? `${apart.length.toLocaleString()} kept out of your library`
                  : 'Kept out of your library'}
              </span>
            ) : null}
            {hidden ? (
              <span title="This profile hides explicit music. An admin can change that in its permissions.">
                {hidden.toLocaleString()} explicit, hidden for this profile
              </span>
            ) : null}
            {!yours && p.owner ? <span>by {p.owner}</span> : null}
          </div>
          <div className={m.plActions}>
            <PlayButton
              onPlay={queue.length ? () => playItems(queue) : undefined}
              why={
                p.songs.length
                  ? 'None of these songs are in your library.'
                  : 'This playlist is empty.'
              }
            />
            <button
              type="button"
              className={k.btn}
              disabled={!queue.length}
              onClick={() => {
                playItems(queue, Math.floor(Math.random() * queue.length));
                getEngine().toggleShuffle();
              }}
              data-nav
            >
              <ShuffleIcon />
              Shuffle
            </button>
            {p.playable_count ? (
              <RadioButton from={{ kind: 'playlist', id: String(p.id) }} title={p.name} />
            ) : null}
            <PluginButton kind="playlist" id={p.id} title={p.name} />
            <button
              type="button"
              className={k.btn}
              onClick={() => {
                void sharePageLink({ title: p.name }).then((out) => {
                  if (out === 'copied') notify('Playlist link copied');
                });
              }}
              data-nav
            >
              Share
            </button>
            {canShareLinks && !visiting && (owned || !yours) ? (
              <button
                type="button"
                className={k.btn}
                onClick={() =>
                  openShareLink({
                    kind: 'playlist',
                    id: String(p.id),
                    title: p.name,
                    subtitle: songCount(p.songs.length),
                    artwork: p.image_url ?? null,
                  })
                }
                data-nav
              >
                <LinkIcon />
                Share a link
              </button>
            ) : null}
            {queue.length && playing ? (
              <>
                <button
                  type="button"
                  className={k.btn}
                  onClick={() => {
                    getEngine().playNext(queue);
                    notify(`${songCount(queue.length)} up next`);
                  }}
                  title="Play these songs after the one playing"
                  data-nav
                >
                  <QueueIcon />
                  Play next
                </button>
                <button
                  type="button"
                  className={k.btn}
                  onClick={() => {
                    getEngine().append(queue);
                    notify(`${songCount(queue.length)} added to the queue`);
                  }}
                  title="Add these songs to the end of the queue"
                  data-nav
                >
                  <QueueIcon />
                  Add to queue
                </button>
              </>
            ) : null}
            {p.songs.length && (owned || !yours) ? (
              <DownloadButton
                type="playlist"
                id={`${yours ? 'user' : 'mirror'}:${p.id}`}
                title={p.name}
                why={
                  p.playable_count
                    ? undefined
                    : hidden === p.songs.length
                      ? 'Every song here is explicit, hidden for this profile.'
                      : 'None of these songs are in your library yet, so there is nothing to download.'
                }
              />
            ) : null}
            {apart.length && mayGet ? (
              <button
                type="button"
                className={k.btn}
                disabled={apart.every((n) => asked.has(n))}
                onClick={() => void keep(apart)}
                title="Bring the songs this playlist keeps apart into your library"
                data-nav
              >
                <PlusIcon />
                Add all to library
              </button>
            ) : null}
            {p.playable_count ? (
              <button
                type="button"
                className={k.btn}
                onClick={() =>
                  openAddToPlaylist(p.songs.filter((x) => x.track_id !== null).map(songFromRow))
                }
                title="Add these songs to another playlist"
                data-nav
              >
                <PlusIcon />
                Add to playlist
              </button>
            ) : null}
            {!p.liked && !visiting ? (
              <button
                type="button"
                className={m.plIconBtn}
                aria-label={p.pinned ? 'Unpin' : 'Pin to the top'}
                title={p.pinned ? 'Unpin' : 'Pin to the top of your playlists'}
                onClick={() => void shelf.pin(p)}
                data-nav
              >
                <PinIcon on={Boolean(p.pinned)} />
              </button>
            ) : null}
            {yours ? (
              <>
                <button
                  type="button"
                  className={m.plIconBtn}
                  hidden={!owned}
                  aria-label="Edit"
                  title="Edit"
                  onClick={() => setDialog('edit')}
                  data-nav
                >
                  <PencilIcon />
                </button>
                <button
                  type="button"
                  className={m.plIconBtn}
                  aria-label="Duplicate"
                  title="Duplicate"
                  disabled={busy}
                  onClick={() => {
                    setBusy(true);
                    void playlistEdits
                      .duplicate(p.id)
                      .then(async ({ id: copy }) => {
                        await queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] });
                        void navigate({
                          to: '/player/music/playlist/$playlistId',
                          params: { playlistId: String(copy) },
                        });
                      })
                      .catch(() => setNote("Couldn't duplicate it. Try again."))
                      .finally(() => setBusy(false));
                  }}
                  data-nav
                >
                  <CopyIcon />
                </button>
                {!p.liked && owned ? (
                  <button
                    type="button"
                    className={m.plIconBtn}
                    aria-label="Delete"
                    title="Delete"
                    onClick={() => setDialog('delete')}
                    data-nav
                  >
                    <TrashIcon />
                  </button>
                ) : null}
              </>
            ) : (
              <button type="button" className={k.btn} onClick={() => setDialog('copy')} data-nav>
                <CopyIcon />
                Make it yours
              </button>
            )}
          </div>
        </div>
      </header>

      {note ? (
        <p className={m.plNote} role="status">
          {note}
        </p>
      ) : null}

      {p.songs.length > 1 ? (
        <div className={`${m.plTools} ${m.plListTools}`}>
          {p.songs.length > 12 ? (
            <label className={m.plFind}>
              <SearchIcon />
              <input
                type="search"
                placeholder="Find in this playlist"
                value={find}
                onChange={(e) => setFind(e.target.value)}
                aria-label="Find in this playlist"
              />
            </label>
          ) : null}
          <label className={m.plSort}>
            <span>Sort</span>
            <select
              value={sort}
              aria-label="Sort"
              onChange={(e) => setSort(e.target.value as SongSort)}
              data-nav
            >
              <option value="order">Playlist order</option>
              {p.songs.some((x) => x.added_at) ? <option value="added">Date added</option> : null}
              <option value="title">Title</option>
              <option value="artist">Artist</option>
              <option value="album">Album</option>
              <option value="length">Length</option>
              {visiting ? null : <option value="sound">By sound</option>}
            </select>
          </label>
          {canEdit && sort !== 'order' && !needle && (sort !== 'sound' || flowed) ? (
            <button
              type="button"
              className={k.btn}
              disabled={busy}
              title="Make this the playlist's own order"
              onClick={() => void keepOrder()}
              data-nav
            >
              Keep this order
            </button>
          ) : null}
          <button
            type="button"
            className={k.btn}
            aria-pressed={selection.picking}
            title="Tick several songs to play, copy or change together"
            onClick={selection.picking ? selection.clear : selection.start}
            data-nav
          >
            Select
          </button>
        </div>
      ) : null}

      {sort === 'sound' ? (
        <p className={m.plFlow} role="status">
          {flow.isLoading ? 'Working out an order…' : flowLine(flow.data)}
        </p>
      ) : null}

      {p.songs.length ? (
        rows.length ? (
          <TrackList
            rows={rows}
            label={`Songs in ${p.name}`}
            showArt
            showAlbum
            selection={selection}
            onPlay={(i) => playAt(shown[i])}
            onRemove={canEdit ? (i) => void edit('remove', [shown[i]]) : undefined}
            // the file is the library's: an admin's to replace, and never a friend's
            onAnotherCopy={isAdmin && !visiting ? (i) => setCopying(shown[i]) : undefined}
            // dragging a filtered or sorted list would be guessing: only the whole list moves
            onMove={canEdit && !needle && sort === 'order' ? (a, b) => void move(a, b) : undefined}
          />
        ) : (
          <Empty title="Nothing matches">Try another word.</Empty>
        )
      ) : (
        <Empty title="No songs yet">
          {yours
            ? 'Add songs from any album, the queue or what’s playing: look for the + on a song.'
            : 'Its source has no songs right now.'}
        </Empty>
      )}

      {canEdit && !needle ? <PlaylistSuggestions playlistId={p.id} /> : null}
      {needle ? null : <PluginRows place="playlist" id={p.id} />}

      {selection.picking ? (
        <div className={m.plSelecting}>
          <SelectionBar
            count={picked.length}
            allPicked={selection.allPicked}
            busy={busy}
            onToggleAll={selection.toggleAll}
            onClear={selection.clear}
            actions={[
              {
                label: 'Play',
                disabled: !pickedItems.length,
                run: () => {
                  playItems(pickedItems);
                  selection.clear();
                },
              },
              {
                label: 'Add to queue',
                disabled: !pickedItems.length,
                run: () => {
                  getEngine().append(pickedItems);
                  notify(`${songCount(pickedItems.length)} added to the queue`);
                  selection.clear();
                },
              },
              ...(visiting ? [] : [send('Copy')]),
              ...(canEdit
                ? [
                    send('Move'),
                    { label: 'To the top', run: () => void edit('top', picked) },
                    { label: 'To the end', run: () => void edit('bottom', picked) },
                    { label: 'Remove', danger: true, run: () => void edit('remove', picked) },
                  ]
                : []),
              ...fromPlugins(
                picked.flatMap((x) => x.track_id ?? []),
                selection.clear,
              ),
            ]}
          />
        </div>
      ) : null}

      {copying ? (
        <AnotherCopy
          song={{
            trackId: copying.track_id,
            title: copying.title,
            artist: copying.artist,
            album: copying.album,
          }}
          say={(text) => notify(text)}
          onDone={() =>
            void queryClient.invalidateQueries({ queryKey: ['player', 'playlist', p.id] })
          }
          onClose={() => setCopying(null)}
        />
      ) : null}
      {dialog === 'edit' ? <EditPlaylist playlist={p} onClose={() => setDialog(null)} /> : null}
      {dialog === 'cover' ? (
        <CoverSheet
          playlist={p}
          onClose={() => setDialog(null)}
          onChanged={() => {
            void refresh();
            notify('Cover changed');
          }}
        />
      ) : null}
      {dialog === 'delete' ? (
        <DeletePlaylist
          playlist={p}
          onClose={() => setDialog(null)}
          onFailed={(text) => {
            setNote(text);
            setDialog(null);
          }}
        />
      ) : null}
      {dialog === 'copy' ? (
        <ConfirmSheet
          title="Make it yours?"
          confirm="Make a copy"
          busy={busy}
          onClose={() => setDialog(null)}
          onConfirm={() => {
            setBusy(true);
            void playlistEdits
              .copyMirror(p.id)
              .then(async ({ id: copy }) => {
                await queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] });
                setDialog(null);
                void navigate({
                  to: '/player/music/playlist/$playlistId',
                  params: { playlistId: String(copy) },
                });
              })
              .catch(() => {
                setNote("Couldn't copy it. Try again.");
                setDialog(null);
              })
              .finally(() => setBusy(false));
          }}
        >
          A copy goes into your playlists for you to change. This one keeps following{' '}
          {from ?? 'its source'}.
        </ConfirmSheet>
      ) : null}
    </>
  );
}
