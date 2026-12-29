import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, Link } from '@tanstack/react-router';
import { useState } from 'react';

import { useLeftOut } from '@/features/left-out/left-out';
import { outIn } from '@/lib/out-in';
import { currentPlace } from '@/platform/place';

import type { RailCard } from '../-lib/rails';
import type { LibRelease } from '../-player.types';

import { plainText } from '../-lib/format';
import { albumArtwork, libraryThumb, remoteImage } from '../-lib/images';
import { atFriendsQuery, friendAlbumCard, useMergedFriends } from '../-lib/merged-friends';
import { albumName, isHere, pageReleases } from '../-lib/music';
import { artistItems } from '../-lib/play-items';
import { playlistHoldsCard } from '../-lib/playlists';
import { artistPageQuery, artistPlaylistsQuery, artistQueue, topTracksQuery } from '../-player.api';
import { TasteIcon } from '../-ui/icons';
import { Art, CardRail, Empty, Hero, PlayButton, styles as s } from '../-ui/kit';
import { FromNetwork, LabelLink, MusicGenreLinks } from '../-ui/links';
import { ComingSoon } from '../-ui/music/coming';
import { OutsideReviews } from '../-ui/music/credits';
import { FavoriteButton } from '../-ui/music/favorites';
import m from '../-ui/music/music.module.css';
import { RadioButton } from '../-ui/music/sonic-adventure';
import { TrackList } from '../-ui/music/track-list';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { fetchAlbumQueue } from '../-ui/playback/album-queue';
import { playShuffle } from '../-ui/playback/play-shuffle';
import { getEngine, playItems } from '../-ui/playback/use-player';
import { PluginButton, PluginRows } from '../-ui/plugins/sections';
import { useSections } from '../-ui/sections';

/** everything of theirs on disk, in order or shuffled. nothing on disk: their newest
 *  release that isn't (``listed``) */
async function playArtist(
  client: QueryClient,
  artistId: number,
  listed: LibRelease | undefined,
  shuffle: boolean,
) {
  const { rows, more } = await artistQueue(artistId);
  // more than these: a shuffle plays all of them. a friend's server has no such draw
  if (shuffle && more && !currentPlace() && (await playShuffle({ artist: String(artistId) })))
    return;
  const items = artistItems(rows);
  if (!items.length && listed)
    items.push(...(await fetchAlbumQueue(client, Number(listed.id))).items);
  if (!items.length) return;
  playItems(items, shuffle ? Math.floor(Math.random() * items.length) : 0);
  if (shuffle) getEngine().toggleShuffle();
}

export const Route = createFileRoute('/player/music/artist/$artistId')({
  component: ArtistPage,
});

function releaseCards(releases: LibRelease[]): RailCard[] {
  return releases.map((r) => ({
    key: `rel${r.id}`,
    title: albumName(r.title),
    subtitle:
      [r.year ? String(r.year) : '', r.album_type ?? ''].filter(Boolean).join(' · ') || undefined,
    art: libraryThumb(r.image_url) ?? remoteImage(r.remote_image_url),
    href: `/player/music/album/${r.id}`,
    play: { kind: 'album' as const, id: Number(r.id) },
    shape: 'square',
    muted: isHere(r) ? undefined : 'Not in your library',
  }));
}

/** their most played songs you can play: five, and five more on asking */
function Popular({ artistId, artistName }: { artistId: number; artistName: string }) {
  const top = useQuery({ ...topTracksQuery(artistId), enabled: !currentPlace() });
  const [more, setMore] = useState(false);
  const tracks = top.data ?? [];
  if (!tracks.length) return null;
  const queue = tracks.map((t) => ({
    type: 'track' as const,
    id: String(t.track_id),
    title: t.title,
    subtitle: t.artist,
    artwork: albumArtwork(t.album_id),
    href: `/player/music/album/${t.album_id}`,
    duration: t.duration_ms ? t.duration_ms / 1000 : null,
    parentId: String(t.album_id),
    parentTitle: t.album,
  }));
  const shown = more ? tracks : tracks.slice(0, 5);
  return (
    <section className={s.rail} aria-label="Popular">
      <div className={s.railHead}>
        <h2 className={s.sectionTitle}>Popular</h2>
        {tracks.length > 5 ? (
          <button type="button" className={s.railMore} onClick={() => setMore((v) => !v)} data-nav>
            {more ? 'Show fewer' : 'Show more'}
          </button>
        ) : null}
      </div>
      <div className={m.albumTrackCard}>
        <TrackList
          label={`Popular songs by ${artistName}`}
          showArt
          showAlbum
          onPlay={(i) => playItems(queue, i)}
          rows={shown.map((t, i) => ({
            key: String(t.track_id),
            title: t.title,
            number: i + 1,
            trackId: t.track_id,
            artist: t.artist !== artistName ? t.artist : undefined,
            album: t.album,
            albumHref: `/player/music/album/${t.album_id}`,
            art: albumArtwork(t.album_id),
            duration: t.duration_ms ? t.duration_ms / 1000 : null,
            explicit: t.explicit,
            end: t.plays ? `${t.plays.toLocaleString()} ${t.plays === 1 ? 'play' : 'plays'}` : null,
            song: {
              title: t.title,
              artist: t.artist,
              album: t.album,
              duration_ms: t.duration_ms,
              lib2_track_id: t.track_id,
            },
          }))}
        />
      </div>
    </section>
  );
}

/** what friends have by them that you don't, when their music is in your lists */
function AtFriends({ artistId }: { artistId: number }) {
  const friends = useMergedFriends();
  const { data } = useQuery({ ...atFriendsQuery(artistId), enabled: friends.length > 0 });
  const albums = friends.length ? (data?.albums ?? []) : [];
  return albums.length ? (
    <CardRail
      title={friends.length === 1 ? `At ${friends[0].name}` : 'At your friends'}
      cards={albums.map((x) => ({
        ...friendAlbumCard({ ...x, artist_name: null }),
        ...(friends.length === 1 ? { from: undefined } : {}),
      }))}
    />
  ) : null;
}

function OnYourPlaylists({ artistId }: { artistId: number }) {
  // on a friend's server the playlists would be theirs
  const { data } = useQuery({ ...artistPlaylistsQuery(artistId), enabled: !currentPlace() });
  return data?.length ? (
    <CardRail title="On your playlists" cards={data.map(playlistHoldsCard)} />
  ) : null;
}

type DiscFilter = 'all' | 'albums' | 'eps' | 'singles' | 'appears';

function ArtistPage() {
  const sections = useSections();
  const id = Number(Route.useParams().artistId);
  const queryClient = useQueryClient();
  const artist = useQuery({
    ...artistPageQuery(id),
    enabled: sections.music && Number.isFinite(id),
  });
  const [discFilter, setDiscFilter] = useState<DiscFilter>('all');
  const [bioOpen, setBioOpen] = useState(false);

  if (!sections.music) return <NotPartOfProfile what="Music" single />;
  if (artist.isLoading)
    return <div className={s.skeleton} style={{ height: '50vh', marginTop: '2rem' }} />;
  const a = artist.data;
  if (!a) return <NotFound what="Artist" />;

  // what isn't out has its own place on the page, with its day
  const out = (list: LibRelease[]) => list.filter((r) => isHere(r) || !outIn(r.release_date));
  const albums = out(pageReleases(a.albums, a.listing));
  const eps = out(pageReleases(a.eps, a.listing));
  const singles = out(pageReleases(a.singles, a.listing));
  const appears = pageReleases(a.appears_on, a.listing);
  const every = [...albums, ...eps, ...singles];
  const allOwned = every.filter(isHere);
  const looking = a.listing?.status === 'pending';
  const newestOf = (list: LibRelease[]) =>
    list.slice().sort((x, y) => (y.year ?? 0) - (x.year ?? 0))[0] as LibRelease | undefined;
  const latest = newestOf(allOwned);
  const newest = newestOf(every);
  const ownAlbums = albums.filter(isHere).length;
  const ownShort = [...eps, ...singles].filter(isHere).length;
  const about = plainText(a.about?.bio) || plainText(a.summary);
  const tags = [
    ...(a.about?.tags ?? []),
    ...(a.style ? [a.style] : []),
    ...(a.mood ? [a.mood] : []),
  ].filter((t, i, arr) => t && arr.indexOf(t) === i);
  const image = a.image_url ?? a.remote_image_url;
  const scene = image ?? every.map((r) => r.image_url ?? r.remote_image_url).find(Boolean);

  const discAll: { id: DiscFilter; label: string; count: number }[] = [
    { id: 'all', label: 'All releases', count: every.length + appears.length },
    { id: 'albums', label: 'Albums', count: albums.length },
    { id: 'eps', label: 'EPs', count: eps.length },
    { id: 'singles', label: 'Singles', count: singles.length },
    { id: 'appears', label: 'Appears on', count: appears.length },
  ];
  const discCounts = discAll.filter((x) => x.id === 'all' || x.count > 0);

  return (
    <>
      <Hero
        backdrop={scene}
        poster={image}
        posterShape="square"
        posterRound
        kicker="Artist"
        title={a.name}
        meta={
          <>
            {ownAlbums ? (
              <span>
                {ownAlbums} album{ownAlbums === 1 ? '' : 's'}
              </span>
            ) : null}
            {ownShort ? (
              <span>
                {ownShort} single{ownShort === 1 ? '' : 's'} &amp; EPs
              </span>
            ) : null}
            <MusicGenreLinks genres={(a.genres ?? []).slice(0, 4)} />
            <FromNetwork {...a.from_network} />
            {a.label ? <LabelLink label={a.label} /> : null}
          </>
        }
        actions={
          <>
            <PlayButton onPlay={() => void playArtist(queryClient, a.id, newest, false)} />
            <PlayButton
              label="Shuffle"
              primary={false}
              onPlay={() => void playArtist(queryClient, a.id, newest, true)}
            />
            {allOwned.length + appears.length && !sections.visiting ? (
              <RadioButton from={{ kind: 'artist', id: String(a.id) }} title={a.name} />
            ) : null}
            <FavoriteButton kind="artist" id={a.id} title={a.name} />
            <ArtistTaste name={a.name} />
            <PluginButton kind="artist" id={a.id} title={a.name} />
          </>
        }
      />

      {/* Latest Release Spotlight (Apple Music / Plexamp signature) */}
      {latest ? (
        <div className={m.latestCard}>
          <Link
            to="/player/music/album/$albumId"
            params={{ albumId: String(latest.id) }}
            className={m.latestArt}
          >
            <Art
              src={libraryThumb(latest.image_url) ?? remoteImage(latest.remote_image_url)}
              alt={latest.title}
            />
          </Link>
          <div className={m.latestBody}>
            <span className={m.latestKicker}>Latest Release</span>
            <Link
              to="/player/music/album/$albumId"
              params={{ albumId: String(latest.id) }}
              className={m.latestTitle}
              data-nav
            >
              {latest.title}
            </Link>
            <span className={m.latestSub}>
              {[
                latest.year ? String(latest.year) : null,
                latest.album_type ?? 'Album',
                latest.track_count ? `${latest.track_count} tracks` : null,
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
            <div className={m.latestActions}>
              <Link
                to="/player/music/album/$albumId"
                params={{ albumId: String(latest.id) }}
                className={s.epActionPrimary}
                style={{ textDecoration: 'none' }}
                data-nav
              >
                Open release
              </Link>
            </div>
          </div>
        </div>
      ) : null}

      {sections.visiting ? null : <ComingSoon releases={a.coming ?? []} />}

      <Popular artistId={a.id} artistName={a.name} />

      {/* Filterable Discography */}
      {discCounts.length > 2 ? (
        <div className={m.discFilterRow}>
          {discCounts.map((f) => (
            <button
              key={f.id}
              type="button"
              className={s.filterPill}
              aria-pressed={discFilter === f.id}
              onClick={() => setDiscFilter(f.id)}
              data-nav
            >
              {f.label} ({f.count})
            </button>
          ))}
        </div>
      ) : null}

      {discFilter === 'all' || discFilter === 'albums' ? (
        <CardRail title="Albums" cards={releaseCards(albums)} />
      ) : null}
      {discFilter === 'all' || discFilter === 'eps' ? (
        <CardRail title="EPs" cards={releaseCards(eps)} />
      ) : null}
      {discFilter === 'all' || discFilter === 'singles' ? (
        <CardRail title="Singles" cards={releaseCards(singles)} />
      ) : null}
      {discFilter === 'all' || discFilter === 'appears' ? (
        <CardRail title="Appears on" cards={releaseCards(appears)} />
      ) : null}

      {discFilter === 'all' ? <AtFriends artistId={a.id} /> : null}
      {discFilter === 'all' ? <OnYourPlaylists artistId={a.id} /> : null}
      <PluginRows place="artist" id={a.id} />

      {looking ? (
        <p className={m.plNote} role="status">
          Looking up everything {a.name} has released…
        </p>
      ) : null}

      {!every.length && !appears.length && !looking ? (
        <div className={s.rail}>
          <Empty title="Nothing by this artist on disk yet">
            Releases show up here once at least one of their tracks is in your library.
          </Empty>
        </div>
      ) : null}

      {/* Editorial About Artist Card */}
      {about || tags.length > 0 ? (
        <section className={m.bioCard} aria-label={`About ${a.name}`}>
          <h2 className={s.sectionTitle}>About {a.name}</h2>
          {about ? (
            <>
              <p
                className={m.bioText}
                style={
                  bioOpen || about.length <= 360
                    ? undefined
                    : {
                        display: '-webkit-box',
                        WebkitLineClamp: 4,
                        WebkitBoxOrient: 'vertical',
                        overflow: 'hidden',
                      }
                }
              >
                {about}
              </p>
              {about.length > 360 ? (
                <button
                  type="button"
                  className={s.railMore}
                  style={{ alignSelf: 'flex-start' }}
                  onClick={() => setBioOpen((v) => !v)}
                  data-nav
                >
                  {bioOpen ? 'Show less' : 'Read full bio'}
                </button>
              ) : null}
            </>
          ) : null}
          {tags.length > 0 ? (
            <div className={m.tagRow}>
              {tags.slice(0, 14).map((tag) => (
                <span key={tag} className={m.tagPill}>
                  {tag}
                </span>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}
      <OutsideReviews kind="artist" id={id} />
    </>
  );
}

/** whether what you play by them shapes your recommendations */
function ArtistTaste({ name }: { name: string }) {
  const taste = useLeftOut(currentPlace() ? null : { kind: 'artist', name });
  if (!taste.offered) return null;
  return (
    <button
      type="button"
      className={s.btn}
      disabled={taste.busy}
      title="What you play by them still counts in your history, stats and scrobbles"
      onClick={() => void taste.toggle()}
      data-nav
    >
      <TasteIcon />
      {taste.label}
    </button>
  );
}
