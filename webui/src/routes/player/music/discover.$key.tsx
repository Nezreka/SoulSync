/**
 * one of soulsync's own playlists: flow, a daily mix, fresh tape, hidden
 * gems… play it. the songs it found for you that you don't have yet are found
 * online as they come up, and one button puts them on the wishlist: soulsync
 * gets them, and then they're yours.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';
import { useState } from 'react';

import { useLeftOut } from '@/features/left-out/left-out';

import { runtime } from '../-lib/format';
import { albumArtwork, libraryThumb, remoteImage } from '../-lib/images';
import { usePlaysMissing } from '../-lib/missing-songs';
import { playlistItems, songCount, songFromRow, songPlays } from '../-lib/playlists';
import { discoverPlaylistQuery, getDiscoverSongs } from '../-player.api';
import { DownloadButton } from '../-ui/download-button';
import { DownloadIcon, PlusIcon, ShuffleIcon, TasteIcon } from '../-ui/icons';
import { CardRail, PlayButton, styles as k } from '../-ui/kit';
import { openAddToPlaylist } from '../-ui/music/add-to-playlist';
import { discoverHref } from '../-ui/music/discover-card';
import m from '../-ui/music/music.module.css';
import { PlaylistCover } from '../-ui/music/playlist-cover';
import { TrackList, type TrackRow } from '../-ui/music/track-list';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { getEngine, playItems } from '../-ui/playback/use-player';
import { useSections } from '../-ui/sections';

export const Route = createFileRoute('/player/music/discover/$key')({
  component: DiscoverPlaylistPage,
});

const KICKER: Record<string, string> = {
  made: 'Made for you',
  fresh: 'New for you',
  picks: 'Picked for you',
  explore: 'Explore',
  listenbrainz: 'From ListenBrainz',
};

function DiscoverPlaylistPage() {
  const { key } = Route.useParams();
  const sections = useSections();
  const queryClient = useQueryClient();
  const detail = useQuery({ ...discoverPlaylistQuery(key), enabled: sections.music });
  const [note, setNote] = useState<string | null>(null);
  const [getting, setGetting] = useState(false);
  const plays = usePlaysMissing();
  const taste = useLeftOut(detail.data ? { kind: 'mix', name: detail.data.name, key } : null);

  if (!sections.music) return <NotPartOfProfile what="Music" single />;
  if (detail.isLoading)
    return <div className={k.skeleton} style={{ height: '50vh', marginTop: '2rem' }} />;
  const p = detail.data;
  if (!p) return <NotFound what="Playlist" />;

  const back = `/player/music/discover/${key}`;
  const mix = { id: 0, name: p.name, mixKey: key };
  const queue = playlistItems({ ...mix, songs: p.songs }, back, plays);
  const owned = p.songs.some((x) => x.track_id !== null);
  const hidden = p.songs.filter((x) => x.unplayable === 'explicit').length;
  const missing = p.songs.filter((x) => x.unplayable === 'missing');
  const toGet = missing.filter((x) => !x.wanted);
  const total = p.songs.reduce((n, x) => n + (x.duration_ms || 0), 0);

  const getThem = async () => {
    setGetting(true);
    setNote(null);
    try {
      const r = await getDiscoverSongs(key);
      setNote(
        r.added
          ? `${songCount(r.added)} on your wishlist. They play here once SoulSync has them.`
          : 'They were already on your wishlist.',
      );
      await queryClient.invalidateQueries({ queryKey: ['player', 'discover-playlist', key] });
    } catch {
      setNote("Couldn't add them to your wishlist. Try again.");
    } finally {
      setGetting(false);
    }
  };

  const rows: TrackRow[] = p.songs.map((x, i) => ({
    key: `${x.position}:${x.title}`,
    title: x.title,
    number: i + 1,
    trackId: x.track_id,
    artist: x.artist,
    artistHref: x.artist_id ? `/player/music/artist/${x.artist_id}` : undefined,
    album: x.album,
    albumHref: x.album_id ? `/player/music/album/${x.album_id}` : undefined,
    art: albumArtwork(x.album_id) ?? remoteImage(x.image_url),
    duration: x.duration_ms ? x.duration_ms / 1000 : null,
    why:
      x.unplayable === 'explicit'
        ? 'Explicit, hidden for this profile'
        : x.wanted
          ? 'On your wishlist'
          : 'Not in your library yet',
    song: songFromRow(x),
    missing: x.track_id === null ? playlistItems({ ...mix, songs: [x] }, back, plays)[0] : null,
  }));

  return (
    <>
      <header className={m.plHero}>
        <div className={m.plBackdrop} aria-hidden="true">
          <PlaylistCover
            playlist={{ name: p.name, image_url: null, cover_tiles: p.cover_tiles, liked: false }}
            size="hero"
          />
        </div>
        <PlaylistCover
          playlist={{ name: p.name, image_url: null, cover_tiles: p.cover_tiles, liked: false }}
          size="hero"
        />
        <div className={m.plText}>
          <span className={m.plKicker}>{KICKER[p.section] ?? 'SoulSync'}</span>
          <h1 className={m.plTitle}>{p.name}</h1>
          {p.blurb ? <p className={m.plAbout}>{p.blurb}</p> : null}
          <div className={m.plMeta}>
            <span>{songCount(p.songs.length)}</span>
            {total ? <span>{runtime(total / 1000)}</span> : null}
            {missing.length ? <span>{missing.length.toLocaleString()} to get</span> : null}
            {hidden ? (
              <span>{hidden.toLocaleString()} explicit, hidden for this profile</span>
            ) : null}
          </div>
          <div className={m.plActions}>
            <PlayButton
              onPlay={queue.length ? () => playItems(queue) : undefined}
              why={
                p.songs.length
                  ? 'None of these are in your library yet. Get them and they play here.'
                  : 'Nothing in this one yet.'
              }
            />
            <button
              type="button"
              className={k.btn}
              disabled={queue.length < 2}
              onClick={() => {
                playItems(queue, Math.floor(Math.random() * queue.length));
                getEngine().toggleShuffle();
              }}
              data-nav
            >
              <ShuffleIcon />
              Shuffle
            </button>
            {p.songs.length ? (
              <DownloadButton
                type="playlist"
                id={`discover:${key}`}
                title={p.name}
                why={
                  owned
                    ? undefined
                    : 'None of these are in your library yet. Get them and they download here.'
                }
              />
            ) : null}
            {toGet.length ? (
              <button
                type="button"
                className={k.btn}
                disabled={getting}
                onClick={() => void getThem()}
                title="Puts them on your wishlist: SoulSync downloads them, then they play here"
                data-nav
              >
                <DownloadIcon />
                {getting
                  ? 'Adding…'
                  : toGet.length === missing.length
                    ? `Get the ${songCount(toGet.length)}`
                    : `Get the other ${songCount(toGet.length)}`}
              </button>
            ) : null}
            {owned ? (
              <button
                type="button"
                className={k.btn}
                onClick={() =>
                  openAddToPlaylist(p.songs.filter((x) => x.track_id !== null).map(songFromRow))
                }
                title="Add these songs to one of your playlists"
                data-nav
              >
                <PlusIcon />
                Add to playlist
              </button>
            ) : null}
            {taste.offered ? (
              <button
                type="button"
                className={k.btn}
                disabled={taste.busy}
                title="What you play from it still counts in your history, stats and scrobbles"
                onClick={() => void taste.toggle()}
                data-nav
              >
                <TasteIcon />
                {taste.label}
              </button>
            ) : null}
          </div>
          {note ? (
            <p className={m.plNote} role="status">
              {note}
            </p>
          ) : null}
        </div>
      </header>

      {p.artists?.length ? (
        <CardRail
          title="Who’s on it"
          round
          cards={p.artists.map((a) => ({
            key: a.name,
            title: a.name,
            subtitle: a.artist_id === null ? 'Not in your library' : undefined,
            art: libraryThumb(a.image_url) ?? remoteImage(a.image_url),
            // one you don't have opens the music around them
            href:
              a.artist_id !== null
                ? `/player/music/artist/${a.artist_id}`
                : a.key && a.key !== key
                  ? discoverHref(a.key)
                  : undefined,
            shape: 'square',
          }))}
        />
      ) : null}

      <TrackList
        rows={rows}
        label={`Songs in ${p.name}`}
        showArt
        showAlbum
        onPlay={(index) => {
          if (songPlays(p.songs[index], plays))
            playItems(queue, p.songs.slice(0, index).filter((x) => songPlays(x, plays)).length);
        }}
      />
    </>
  );
}
