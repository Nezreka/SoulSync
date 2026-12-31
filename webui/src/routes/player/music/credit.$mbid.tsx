/**
 * one person behind the records: everything they produced, wrote, mixed or
 * played on. the songs you have come first and play, the rest is listed so
 * you can see what there is.
 */

import { useQuery } from '@tanstack/react-query';
import { createFileRoute, Link } from '@tanstack/react-router';

import type { LibSong } from '../-player.types';
import type { TrackRow } from '../-ui/music/track-list';

import { plural } from '../-lib/format';
import { albumArtwork } from '../-lib/images';
import { songItems } from '../-lib/play-items';
import { CardRail, Empty, PageTitle, PlayButton, styles as s } from '../-ui/kit';
import {
  DID_WORDS,
  personCreditsQuery,
  type PersonCredits,
  type PersonSong,
} from '../-ui/music/credits-api';
import c from '../-ui/music/credits.module.css';
import { TrackList } from '../-ui/music/track-list';
import { NotPartOfProfile } from '../-ui/not-part';
import { getEngine, playItems } from '../-ui/playback/use-player';
import { useSections } from '../-ui/sections';

export const Route = createFileRoute('/player/music/credit/$mbid')({
  component: CreditPage,
});

/** as the rest of the music pages take a song */
const asSong = (x: PersonSong): LibSong => ({
  id: x.track_id,
  title: x.title,
  artist_name: x.artist,
  album_id: x.album_id,
  album_title: x.album,
  duration: x.duration_ms,
});

const asRow = (x: PersonSong, i: number): TrackRow => ({
  key: String(x.track_id),
  title: x.title,
  trackId: x.track_id,
  number: i + 1,
  artist: x.artist,
  album: x.album,
  albumHref: `/player/music/album/${x.album_id}`,
  art: albumArtwork(x.album_id),
  duration: x.duration_ms / 1000,
  end: <span className={c.did}>{x.roles.join(', ')}</span>,
  song: {
    title: x.title,
    artist: x.artist,
    album: x.album,
    duration_ms: x.duration_ms,
    lib2_track_id: x.track_id,
  },
});

function Group({ group: g }: { group: PersonCredits['groups'][number] }) {
  const words = DID_WORDS[g.group] ?? g.group;
  const more = g.total - g.songs.length - g.albums.length;
  return (
    <section className={s.rail} aria-label={words}>
      <div className={s.railHead}>
        <h2 className={s.sectionTitle}>{words}</h2>
      </div>
      {g.songs.length ? (
        <TrackList
          label={words}
          showArt
          showAlbum
          rows={g.songs.map(asRow)}
          onPlay={(i) => playItems(songItems(g.songs.map(asSong)), i)}
        />
      ) : null}
      <CardRail
        title="Albums"
        cards={g.albums.map((a) => ({
          key: `al${a.album_id}`,
          title: a.title,
          subtitle: a.artist || undefined,
          art: albumArtwork(a.album_id),
          href: `/player/music/album/${a.album_id}`,
          play: { kind: 'album' as const, id: a.album_id },
          shape: 'square' as const,
        }))}
      />
      {g.more.length ? (
        <details className={c.restBox} open={!g.songs.length && !g.albums.length}>
          <summary data-nav>
            Not in your library (
            {more > g.more.length ? `${g.more.length} of ${more}` : g.more.length})
          </summary>
          <ul className={c.rest}>
            {g.more.map((x) => (
              <li key={x.mbid}>
                {x.title}
                {x.artist ? <small> · {x.artist}</small> : null}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}

function CreditPage() {
  const { mbid } = Route.useParams();
  const sections = useSections();
  const who = useQuery({ ...personCreditsQuery(mbid), enabled: sections.music });
  if (!sections.music) return <NotPartOfProfile what="Music" single />;
  if (who.isError)
    return (
      <Empty title="MusicBrainz didn't answer">
        <button type="button" className={s.btn} onClick={() => void who.refetch()} data-nav>
          Try again
        </button>
      </Empty>
    );
  if (!who.data)
    return (
      <p className={c.from} role="status">
        Looking up what they worked on…
      </p>
    );
  // one song in two groups (wrote it, produced it) plays once
  const songs = [
    ...new Map(who.data.groups.flatMap((g) => g.songs).map((x) => [x.track_id, x])).values(),
  ].map(asSong);
  return (
    <>
      <PageTitle>{who.data.name}</PageTitle>
      <p className={c.about}>
        {who.data.about ? <span>{who.data.about}</span> : null}
        <span>
          {songs.length
            ? `${plural(songs.length, 'song')} in your library`
            : 'None of it is in your library'}
        </span>
        {who.data.artist_id ? (
          <Link
            to="/player/music/artist/$artistId"
            params={{ artistId: String(who.data.artist_id) }}
            data-nav
          >
            Their own music
          </Link>
        ) : null}
      </p>
      {songs.length ? (
        <div className={c.play}>
          <PlayButton onPlay={() => playItems(songItems(songs))} />
          <PlayButton
            label="Shuffle"
            primary={false}
            onPlay={() => {
              playItems(songItems(songs), Math.floor(Math.random() * songs.length));
              getEngine().toggleShuffle();
            }}
          />
        </div>
      ) : null}
      {who.data.groups.length ? (
        who.data.groups.map((g) => <Group key={g.group} group={g} />)
      ) : (
        <Empty title="No credits listed">MusicBrainz has nothing under this name yet.</Empty>
      )}
      <p className={c.from}>From MusicBrainz</p>
    </>
  );
}
