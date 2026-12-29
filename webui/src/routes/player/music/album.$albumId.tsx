import { useQuery } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';
import { useEffect, useState } from 'react';

import { outIn } from '@/lib/out-in';
import { usePermOn } from '@/platform/shell/my-permissions';

import type { RailCard } from '../-lib/rails';
import type { LibTrack } from '../-player.types';

import { runtime } from '../-lib/format';
import { albumArtwork, libraryThumb, remoteImage } from '../-lib/images';
import { usePlaysMissing } from '../-lib/missing-songs';
import { fileQuality, ownedReleases } from '../-lib/music';
import { albumSongs, isLibTrackOwned } from '../-lib/play-items';
import { sharePageLink } from '../-lib/share';
import { SHARE_LINKS_PERMISSION } from '../-lib/share-links';
import { albumMoreQuery, albumQuery, artistQuery, requestMusicTrack } from '../-player.api';
import { Comments } from '../-ui/comments';
import { CopyButton } from '../-ui/copy-button';
import { DownloadButton } from '../-ui/download-button';
import { DownloadIcon, LinkIcon, PlusIcon } from '../-ui/icons';
import { CardRail, Hero, PlayButton, PlayerLink, styles as s } from '../-ui/kit';
import { FromNetwork, LabelLink, MusicGenreLinks } from '../-ui/links';
import { openAddToPlaylist } from '../-ui/music/add-to-playlist';
import { LinerNotes, OutsideReviews } from '../-ui/music/credits';
import { EditionPicker } from '../-ui/music/edition-picker';
import { FavoriteButton } from '../-ui/music/favorites';
import m from '../-ui/music/music.module.css';
import { RadioButton } from '../-ui/music/sonic-adventure';
import { TrackList } from '../-ui/music/track-list';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { getEngine, playItems } from '../-ui/playback/use-player';
import { PluginButton, PluginRows } from '../-ui/plugins/sections';
import { RateButton } from '../-ui/ratings/rate-sheet';
import { ServerReviews } from '../-ui/ratings/reviews-section';
import { HeroRating } from '../-ui/ratings/title-rating';
import { useSections } from '../-ui/sections';
import { openShareLink } from '../-ui/share-link';

export const Route = createFileRoute('/player/music/album/$albumId')({
  validateSearch: (search: Record<string, unknown>): { track?: number } => {
    const n = Number(search.track);
    return Number.isInteger(n) && n > 0 ? { track: n } : {};
  },
  component: AlbumPage,
});

function trackArtists(track: LibTrack): string {
  return (track.artists ?? [])
    .map((a) => (typeof a === 'string' ? a : a.name))
    .filter(Boolean)
    .join(', ');
}

function qualityBadgeClass(label: string): string {
  const up = label.toUpperCase();
  if (
    up.includes('24') ||
    up.includes('HI-RES') ||
    up.includes('96') ||
    up.includes('192') ||
    up.includes('DSD')
  ) {
    return m.qualityHiRes;
  }
  if (up.includes('FLAC') || up.includes('ALAC') || up.includes('WAV') || up.includes('LOSSLESS')) {
    return m.qualityLossless;
  }
  return m.qualityBadge;
}

function AlbumPage() {
  const sections = useSections();
  const id = Number(Route.useParams().albumId);
  const { track: highlightTrack } = Route.useSearch();
  const album = useQuery({ ...albumQuery(id), enabled: sections.music && Number.isFinite(id) });

  useEffect(() => {
    if (!highlightTrack || !album.data) return;
    const t = window.setTimeout(() => {
      const el = document.querySelector(`[data-track-id="${highlightTrack}"]`);
      el?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, 140);
    return () => window.clearTimeout(t);
  }, [highlightTrack, album.data]);
  const primaryArtistId = album.data?.primary_artist?.id;
  const artistDetail = useQuery({
    ...artistQuery(primaryArtistId ?? 0),
    enabled: sections.music && !!primaryArtistId && primaryArtistId > 0,
  });
  const albumMore = useQuery({
    ...albumMoreQuery(id),
    enabled: sections.music && !sections.visiting && Number.isFinite(id),
  });
  const [shareNote, setShareNote] = useState<string | null>(null);
  const canShareLinks = usePermOn(SHARE_LINKS_PERMISSION);
  const [reqState, setReqState] = useState<
    Record<string, 'sending' | 'wishlist' | 'requested' | 'owned' | 'error'>
  >({});
  const [requestingAll, setRequestingAll] = useState(false);
  const playsMissing = usePlaysMissing();

  if (!sections.music) return <NotPartOfProfile what="Music" single />;
  if (album.isLoading)
    return <div className={s.skeleton} style={{ height: '50vh', marginTop: '2rem' }} />;
  const a = album.data;
  if (!a) return <NotFound what="Album" />;

  const owned = a.tracks.filter(isLibTrackOwned);
  const missing = a.tracks
    .map((track, index) => ({ track, index, key: String(track.id ?? `missing-${index}`) }))
    .filter(({ track }) => !isLibTrackOwned(track));
  const totalMs = owned.reduce((sum, t) => sum + (t.duration ?? 0), 0);
  const discs = new Set(a.tracks.map((t) => t.disc_number ?? 1)).size;
  const qualities = [
    ...new Set(owned.map((t) => fileQuality(t.file)).filter((q): q is string => !!q)),
  ];
  const albumArtist = a.primary_artist?.name;
  const songs = albumSongs(a, playsMissing);
  const queue = songs.map((x) => x.item);

  const moreByArtist: RailCard[] = ownedReleases([
    ...(artistDetail.data?.albums ?? []),
    ...(artistDetail.data?.eps ?? []),
  ])
    .filter((r) => Number(r.id) !== a.id)
    .slice(0, 16)
    .map((r) => ({
      key: `more-al-${r.id}`,
      title: r.title,
      subtitle: r.year ? String(r.year) : undefined,
      art: libraryThumb(r.image_url) ?? remoteImage(r.remote_image_url),
      href: `/player/music/album/${r.id}`,
      play: { kind: 'album' as const, id: Number(r.id) },
      shape: 'square',
    }));

  const playTrack = (track: LibTrack | undefined) => {
    const at = songs.findIndex((x) => x.track === track);
    if (at >= 0) playItems(queue, at);
  };

  const requestOne = async (rowKey: string, track: LibTrack, index: number) => {
    const cur = reqState[rowKey];
    if (cur === 'sending' || cur === 'wishlist' || cur === 'requested' || cur === 'owned') return;
    setReqState((prev) => ({ ...prev, [rowKey]: 'sending' }));
    const res = await requestMusicTrack({
      title: track.title,
      artist: trackArtists(track) || albumArtist || 'Unknown Artist',
      album: a.title,
      album_id: a.id,
      artist_id: a.primary_artist?.id ?? null,
      track_id: track.id ?? null,
      track_number: track.track_number ?? index + 1,
      disc_number: track.disc_number ?? 1,
      duration_ms: track.duration ?? null,
      year: a.year ?? null,
      image_url: a.image_url ?? null,
    });
    setReqState((prev) => ({ ...prev, [rowKey]: res.state }));
  };

  const requestAllMissing = async () => {
    if (requestingAll || !missing.length) return;
    setRequestingAll(true);
    try {
      for (const item of missing) {
        await requestOne(item.key, item.track, item.index);
      }
    } finally {
      setRequestingAll(false);
    }
  };

  const unrequestedMissing = missing.filter(({ key }) => {
    const st = reqState[key];
    return !st || st === 'error';
  });

  return (
    <>
      <Hero
        backdrop={a.image_url}
        poster={a.image_url}
        posterShape="square"
        kicker={a.album_type ? a.album_type : 'Album'}
        title={a.title}
        meta={
          <>
            {a.primary_artist ? (
              <PlayerLink
                href={`/player/music/artist/${a.primary_artist.id}`}
                className={s.railMore}
                data-nav
              >
                {albumArtist}
              </PlayerLink>
            ) : null}
            {a.year ? <span>{a.year}</span> : null}
            {outIn(a.release_date) ? <span>{outIn(a.release_date)}</span> : null}
            <span>
              {owned.length === a.tracks.length
                ? `${a.tracks.length} tracks`
                : `${owned.length} of ${a.tracks.length} tracks`}
            </span>
            {totalMs ? <span>{runtime(totalMs / 1000)}</span> : null}
            <MusicGenreLinks genres={(a.genres ?? []).slice(0, 3)} />
            {a.label ? <LabelLink label={a.label} /> : null}
            <FromNetwork {...a.from_network} />
          </>
        }
        badges={
          <>
            {qualities.length ? (
              <div className={s.badges}>
                {qualities.slice(0, 3).map((q) => (
                  <span key={q} className={qualityBadgeClass(q)}>
                    {q}
                  </span>
                ))}
              </div>
            ) : null}
            <HeroRating
              kind="album"
              id={String(id)}
              meta={{ title: a.title, subtitle: a.primary_artist?.name ?? null }}
            />
          </>
        }
        actions={
          <>
            <PlayButton
              onPlay={queue.length ? () => playItems(queue) : undefined}
              why="None of this album's tracks are on disk."
            />
            <PlayButton
              label="Shuffle"
              primary={false}
              onPlay={
                queue.length
                  ? () => {
                      playItems(queue, Math.floor(Math.random() * queue.length));
                      getEngine().toggleShuffle();
                    }
                  : undefined
              }
              why="None of this album's tracks are on disk."
            />
            {owned.length && !sections.visiting ? (
              <RadioButton from={{ kind: 'album', id: String(a.id) }} title={a.title} />
            ) : null}
            <FavoriteButton kind="album" id={id} title={a.title} />
            <RateButton
              kind="album"
              id={String(id)}
              meta={{ title: a.title, subtitle: a.primary_artist?.name ?? null }}
            />
            <PluginButton kind="album" id={a.id} title={a.title} />
            {owned.length ? (
              <CopyButton key={a.id} kind="album" id={String(a.id)} title={a.title} />
            ) : null}
            {owned.length ? (
              <DownloadButton type="album" id={String(a.id)} title={a.title} />
            ) : null}
            <button
              type="button"
              className={s.btn}
              onClick={() => {
                void sharePageLink({
                  title: albumArtist ? `${a.title} · ${albumArtist}` : a.title,
                }).then((out) => {
                  if (out === 'copied') {
                    setShareNote('Link copied');
                    window.setTimeout(() => setShareNote(null), 2000);
                  }
                });
              }}
              data-nav
            >
              {shareNote ?? 'Share'}
            </button>
            {canShareLinks && owned.length && !sections.visiting ? (
              <button
                type="button"
                className={s.btn}
                onClick={() =>
                  openShareLink({
                    kind: 'album',
                    id: String(a.id),
                    title: a.title,
                    subtitle: albumArtist,
                    artwork: albumArtwork(a.id),
                  })
                }
                data-nav
              >
                <LinkIcon />
                One-time link
              </button>
            ) : null}
            {owned.length && !sections.visiting ? (
              <button
                type="button"
                className={s.btn}
                onClick={() =>
                  openAddToPlaylist(
                    a.tracks.filter(isLibTrackOwned).map((t) => ({
                      title: t.title,
                      artist: trackArtists(t) || albumArtist || '',
                      album: a.title,
                      duration_ms: t.duration ?? null,
                      lib2_track_id: Number(t.id),
                    })),
                  )
                }
                data-nav
              >
                <PlusIcon />
                Add to playlist
              </button>
            ) : null}
            {unrequestedMissing.length ? (
              <button
                type="button"
                className={s.btn}
                disabled={requestingAll}
                onClick={() => void requestAllMissing()}
                title="Request missing tracks so SoulSync can grab them for your library"
                data-nav
              >
                <DownloadIcon />
                {requestingAll ? 'Requesting…' : `Request ${unrequestedMissing.length} missing`}
              </button>
            ) : null}
          </>
        }
      />

      <EditionPicker albumId={id} editions={albumMore.data?.editions ?? []} />

      <div className={m.albumTrackCard}>
        <TrackList
          label="Tracks"
          rows={a.tracks.map((track, index) => {
            const artists = trackArtists(track);
            const playable = isLibTrackOwned(track);
            const missing = playable ? null : (songs.find((x) => x.track === track)?.item ?? null);
            const rowKey = String(track.id ?? `missing-${index}`);
            const st = reqState[rowKey];
            const missingLabel =
              st === 'sending'
                ? 'Requesting…'
                : st === 'wishlist'
                  ? 'On wishlist'
                  : st === 'requested'
                    ? 'Requested'
                    : st === 'owned'
                      ? 'In library'
                      : st === 'error'
                        ? 'Try again'
                        : 'Request';
            const trackQ = playable ? fileQuality(track.file) : null;
            return {
              key: rowKey,
              // a song the tracklist hasn't named yet reads as its place
              title: track.title?.trim() || `Track ${track.track_number ?? index + 1}`,
              trackId: playable ? Number(track.id) : null,
              number:
                discs > 1
                  ? `${track.disc_number ?? 1}.${track.track_number ?? index + 1}`
                  : (track.track_number ?? index + 1),
              artist: artists && artists !== albumArtist ? artists : undefined,
              duration: track.duration ? track.duration / 1000 : null,
              explicit: track.explicit,
              playable: playable || !!missing,
              missing,
              why: playable ? undefined : 'Not in your library',
              end: playable ? trackQ : undefined,
              // a song without its name yet can't be asked for by name
              onMissingAction:
                playable || !track.title?.trim()
                  ? undefined
                  : () => void requestOne(rowKey, track, index),
              missingActionLabel: playable
                ? undefined
                : track.title?.trim()
                  ? missingLabel
                  : 'Finding its name…',
              missingActionDone: st === 'wishlist' || st === 'requested' || st === 'owned',
              missingActionBusy: st === 'sending',
              song: playable
                ? {
                    title: track.title,
                    artist: artists || albumArtist || '',
                    album: a.title,
                    duration_ms: track.duration ?? null,
                    lib2_track_id: Number(track.id),
                  }
                : undefined,
            };
          })}
          onPlay={(i) => playTrack(a.tracks[i])}
        />
      </div>

      {/* Album Technical & Release Footer */}
      <div className={m.albumFooter}>
        {a.release_date ? (
          <span>Released {a.release_date}</span>
        ) : a.year ? (
          <span>{a.year}</span>
        ) : null}
        <span>
          {a.tracks.length} {a.tracks.length === 1 ? 'track' : 'tracks'}
          {totalMs ? ` · ${runtime(totalMs / 1000)}` : ''}
        </span>
        {discs > 1 ? <span>{discs} discs</span> : null}
        {a.label ? <span>℗ {a.label}</span> : null}
        {qualities.length ? <span>{qualities.join(' · ')}</span> : null}
      </div>

      {moreByArtist.length > 0 && albumArtist ? (
        <CardRail
          title={`More by ${albumArtist}`}
          cards={moreByArtist}
          more={
            primaryArtistId
              ? { to: `/player/music/artist/${primaryArtistId}`, label: 'View artist' }
              : undefined
          }
        />
      ) : null}

      {(albumMore.data?.featured_on.length ?? 0) > 0 ? (
        <CardRail
          title="Featured on your playlists"
          cards={(albumMore.data?.featured_on ?? []).map((pl) => ({
            key: `feat-pl-${pl.id}`,
            title: pl.name,
            subtitle: `${pl.matched_tracks} ${pl.matched_tracks === 1 ? 'track' : 'tracks'}`,
            art: libraryThumb(pl.image_url) ?? remoteImage(pl.image_url),
            href: `/player/music/playlist/${pl.id}`,
            shape: 'square' as const,
          }))}
        />
      ) : null}

      {(albumMore.data?.similar_albums.length ?? 0) > 0 ? (
        <CardRail
          title="You might also like"
          cards={(albumMore.data?.similar_albums ?? []).map((sim) => ({
            key: `sim-al-${sim.id}`,
            title: sim.title,
            subtitle: [sim.artist_name, sim.year].filter(Boolean).join(' · ') || undefined,
            art: libraryThumb(sim.image_url) ?? remoteImage(sim.remote_image_url),
            href: `/player/music/album/${sim.id}`,
            play: { kind: 'album' as const, id: Number(sim.id) },
            shape: 'square' as const,
          }))}
        />
      ) : null}

      <PluginRows place="album" id={a.id} />

      <LinerNotes albumId={id} title={a.title} songCount={a.tracks.length} />
      <OutsideReviews kind="album" id={id} />

      <ServerReviews
        kind="album"
        id={String(id)}
        title={a.title}
        meta={{ title: a.title, subtitle: a.primary_artist?.name ?? null }}
      />
      <Comments itemType="album" itemId={String(id)} title={a.title} />
    </>
  );
}
