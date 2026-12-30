/** the cards of a profile page. their colours come from the template around them (-looks.ts) */

import { useEffect, useRef, useState, type ReactNode } from 'react';

import type {
  ArtistWay,
  SharedArtist,
  SnapshotPeriod,
  SocialPresence,
  SocialView,
  TasteBreakdown,
  TopAlbum,
  TopSong,
} from './-social.types';

import { albumArtwork, libraryThumb, remoteImage } from '../-lib/images';
import { usePlaysMissing } from '../-lib/missing-songs';
import { playlistItems, songFromRow, songPlays } from '../-lib/playlists';
import { PlayIcon } from '../-ui/icons';
import { Art, Card, PlayerLink, styles as k } from '../-ui/kit';
import { discoverHref } from '../-ui/music/discover-card';
import { TrackList, type TrackRow } from '../-ui/music/track-list';
import { playItems } from '../-ui/playback/use-player';
import p from './-profile.module.css';
import { freshPresence, useNowTick } from './-social-ui';

export const plays = (n: number) => `${n.toLocaleString()} ${n === 1 ? 'play' : 'plays'}`;

/** your page of an artist, or else the music around them */
export const artistHref = (a: ArtistWay) =>
  a.artist_id ? `/player/music/artist/${a.artist_id}` : a.key ? discoverHref(a.key) : undefined;

export const artistArt = (a: ArtistWay) => libraryThumb(a.image_url) ?? remoteImage(a.image_url);

/** "a, b and c" */
export function listed(names: string[]): string {
  if (names.length < 2) return names.join('');
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

export function Panel({
  title,
  note,
  place,
  children,
}: {
  title: string;
  /** on the right of the heading */
  note?: ReactNode;
  /** where it comes on a narrow page */
  place?: string;
  children: ReactNode;
}) {
  return (
    <section className={`${p.panel} ${place ?? ''}`} aria-label={title}>
      <div className={p.panelHead}>
        <h2>{title}</h2>
        {note ? <span className={p.panelNote}>{note}</span> : null}
      </div>
      {children}
    </section>
  );
}

function Line({ part }: { part: number }) {
  return (
    <span className={p.line}>
      <span
        className={p.lineFill}
        style={{ width: `${Math.min(100, Math.max(0, part * 100))}%` }}
      />
    </span>
  );
}

/** the first few, and a button for the rest */
function Some<T>({
  of,
  first,
  children,
}: {
  of: T[];
  first: number;
  children: (shown: T[]) => ReactNode;
}) {
  const [all, setAll] = useState(false);
  return (
    <>
      {children(all ? of : of.slice(0, first))}
      {of.length > first ? (
        <button
          type="button"
          className={p.more}
          aria-expanded={all}
          onClick={() => setAll(!all)}
          data-nav
        >
          {all ? 'Show less' : `Show all ${of.length}`}
        </button>
      ) : null}
    </>
  );
}

// ── now playing ────────────────────────────────────────────────────────

const clock = (ms: number) => {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
};

const since = (p: SocialPresence) =>
  typeof p.updated_at === 'number'
    ? p.updated_at < 1e12
      ? p.updated_at * 1000
      : p.updated_at
    : Date.parse(p.updated_at);

/** what they're playing this minute. nothing at all once that's old */
export function NowPlaying({
  presence,
  name,
}: {
  presence: SocialPresence | null | undefined;
  /** null: it's you */
  name: string | null;
}) {
  const now = useNowTick(1000);
  const missing = usePlaysMissing();
  const fresh = freshPresence(presence);
  if (!fresh) return null;
  const length = fresh.duration_ms ?? 0;
  const at = Math.min(
    length,
    (fresh.position_ms ?? 0) + (fresh.paused ? 0 : Math.max(0, now - since(fresh))),
  );
  const song = fresh.song;
  const queue = song
    ? playlistItems({ id: 0, name: 'Now playing', songs: [song] }, '', missing)
    : [];
  return (
    <Panel
      title={fresh.paused ? 'Paused' : 'Now playing'}
      note={name ? undefined : 'as others see it'}
      place={p.now}
    >
      <div className={p.nowArt}>
        <Art
          src={song ? (albumArtwork(song.album_id) ?? remoteImage(song.image_url)) : null}
          alt={fresh.album_name || fresh.track_title}
          eager
        />
      </div>
      <p className={p.nowTitle}>{fresh.track_title}</p>
      <span className={p.nowSub}>
        {[fresh.artist_name, fresh.album_name].filter(Boolean).join(' · ')}
      </span>
      {length > 0 ? (
        <>
          <div className={p.nowLine}>
            <Line part={at / length} />
          </div>
          <div className={p.nowTimes}>
            <span>{clock(at)}</span>
            <span>{clock(length)}</span>
          </div>
        </>
      ) : null}
      {name && queue.length ? (
        <button type="button" className={k.btn} onClick={() => playItems(queue)} data-nav>
          <PlayIcon />
          Play it too
        </button>
      ) : null}
    </Panel>
  );
}

// ── you and them ───────────────────────────────────────────────────────

const ROUND = 2 * Math.PI * 45;

function Ring({ match }: { match: number }) {
  const part = Math.min(1, Math.max(0, match / 100));
  return (
    <div className={p.ring} role="img" aria-label={`${Math.round(match)}% match`}>
      <svg viewBox="0 0 100 100" aria-hidden="true">
        <circle className={p.ringTrack} cx="50" cy="50" r="45" />
        {part > 0 ? (
          <circle
            className={p.ringFill}
            cx="50"
            cy="50"
            r="45"
            strokeDasharray={ROUND}
            strokeDashoffset={ROUND * (1 - part)}
          />
        ) : null}
      </svg>
      <span className={p.ringText} aria-hidden="true">
        {Math.round(match)}%
      </span>
    </div>
  );
}

function SharedRow({ artist, name }: { artist: SharedArtist; name: string }) {
  const href = artistHref(artist);
  const inside = (
    <>
      <span className={p.bothFace}>
        <Art src={artistArt(artist)} alt="" />
      </span>
      <span className={p.bothName}>{artist.name}</span>
      <span className={p.bothCounts} title={`You ${plays(artist.mine)}, ${name} ${artist.theirs}`}>
        {artist.mine.toLocaleString()} / {artist.theirs.toLocaleString()}
      </span>
    </>
  );
  return (
    <li>
      {href ? (
        <PlayerLink href={href} className={p.bothRow} data-nav>
          {inside}
        </PlayerLink>
      ) : (
        <span className={p.bothRow}>{inside}</span>
      )}
    </li>
  );
}

export function Taste({
  match,
  breakdown,
  shared,
  genres,
  name,
}: {
  match: number | null;
  breakdown: TasteBreakdown | null;
  shared: SharedArtist[];
  genres: string[];
  name: string;
}) {
  if (match === null && !breakdown) return null;
  const { period_30d: month, period_6m: half } = breakdown?.per_period ?? {};
  const rows = [
    { label: 'Artists, last 30 days', value: month?.artist_overlap },
    { label: 'Genres, last 30 days', value: month?.genre_similarity },
    { label: 'Artists, last 6 months', value: half?.artist_overlap },
    { label: 'Genres, last 6 months', value: half?.genre_similarity },
  ];
  return (
    <Panel title="Taste compatibility" place={p.taste}>
      {match === null ? null : <Ring match={match} />}
      {breakdown ? (
        <div className={p.shares}>
          {rows.map(({ label, value = 0 }) => (
            <div key={label} className={p.share}>
              <span className={p.shareName}>{label}</span>
              <span className={p.shareValue}>{Math.round(value * 100)}%</span>
              <Line part={value} />
            </div>
          ))}
        </div>
      ) : null}
      {genres.length ? (
        <>
          <h3 className={p.subHead}>Genres you share</h3>
          <div className={p.chips}>
            {genres.map((g) => (
              <span key={g} className={p.chip}>
                {g}
              </span>
            ))}
          </div>
        </>
      ) : null}
      {shared.length ? (
        <>
          <h3 className={p.subHead}>
            {`You both play ${shared.length === 1 ? 'one artist' : `${shared.length} artists`}`}
            <span className={p.legend}>you / {name}</span>
          </h3>
          <Some of={shared} first={12}>
            {(shown) => (
              <ul className={p.both}>
                {shown.map((a) => (
                  <SharedRow key={a.name} artist={a} name={name} />
                ))}
              </ul>
            )}
          </Some>
        </>
      ) : breakdown ? (
        <p className={p.text}>No artist in common yet.</p>
      ) : null}
    </Panel>
  );
}

// ── what they play ─────────────────────────────────────────────────────

export function TopArtists({ period, title }: { period: SnapshotPeriod; title: string }) {
  const artists = period.top_artists ?? [];
  if (!artists.length) return null;
  return (
    <Panel title={title} place={p.artists}>
      <Some of={artists} first={12}>
        {(shown) => (
          <div className={p.faces}>
            {shown.map((a) => (
              <Card
                key={a.name}
                round
                card={{
                  key: a.name,
                  title: a.name,
                  subtitle: plays(a.play_count),
                  art: artistArt(a),
                  href: artistHref(a),
                  shape: 'square',
                }}
              />
            ))}
          </div>
        )}
      </Some>
    </Panel>
  );
}

export function TopSongs({
  songs,
  title,
  back,
}: {
  songs: TopSong[];
  title: string;
  back: string;
}) {
  const missing = usePlaysMissing();
  if (!songs.length) return null;
  const list = { id: 0, name: title };
  const queue = playlistItems({ ...list, songs }, back, missing);
  const rows: TrackRow[] = songs.map((x, i) => ({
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
    end: <span className={p.count}>{plays(x.play_count)}</span>,
    why:
      x.unplayable === 'explicit'
        ? 'Explicit, hidden for this profile'
        : x.unplayable
          ? 'Not in your library'
          : undefined,
    song: songFromRow(x),
    missing: x.track_id === null ? playlistItems({ ...list, songs: [x] }, back, missing)[0] : null,
  }));
  return (
    <Panel
      title={title}
      place={p.songs}
      note={
        queue.length > 1 ? (
          <button type="button" className={k.btn} onClick={() => playItems(queue)} data-nav>
            <PlayIcon />
            Play
          </button>
        ) : undefined
      }
    >
      <Some of={rows} first={8}>
        {(shown) => (
          <TrackList
            rows={shown}
            label={title}
            showArt
            onPlay={(index) => {
              if (songPlays(songs[index], missing))
                playItems(queue, songs.slice(0, index).filter((x) => songPlays(x, missing)).length);
            }}
          />
        )}
      </Some>
    </Panel>
  );
}

export function TopAlbums({ albums, title }: { albums: TopAlbum[]; title: string }) {
  if (!albums.length) return null;
  return (
    <Panel title={title} place={p.albums}>
      <Some of={albums} first={8}>
        {(shown) => (
          <div className={p.albumGrid}>
            {shown.map((a) => (
              <Card
                key={`${a.title}:${a.artist}`}
                card={{
                  key: `${a.title}:${a.artist}`,
                  title: a.title,
                  subtitle: `${a.artist} · ${plays(a.play_count)}`,
                  art: albumArtwork(a.album_id) ?? remoteImage(a.image_url),
                  href: a.album_id ? `/player/music/album/${a.album_id}` : undefined,
                  shape: 'square',
                  ...(a.album_id ? { play: { kind: 'album' as const, id: a.album_id } } : {}),
                }}
              />
            ))}
          </div>
        )}
      </Some>
    </Panel>
  );
}

export function Rotation({ artists }: { artists: SocialView['in_their_rotation'] }) {
  if (!artists.length) return null;
  return (
    <Panel title="They play these, you don't have them" place={p.rotation}>
      <Some of={artists} first={12}>
        {(shown) => (
          <div className={p.faces}>
            {shown.map((a) => (
              <Card
                key={a.name}
                round
                card={{
                  key: a.name,
                  title: a.name,
                  subtitle: a.genres?.length ? a.genres.slice(0, 2).join(', ') : undefined,
                  art: artistArt(a),
                  href: artistHref({ ...a, artist_id: null }),
                  shape: 'square',
                }}
              />
            ))}
          </div>
        )}
      </Some>
    </Panel>
  );
}

export function Genres({ period, title }: { period: SnapshotPeriod; title: string }) {
  const genres = (period.top_genres ?? []).slice(0, 8);
  if (!genres.length) return null;
  const most = Math.max(...genres.map((g) => g.share), 0.0001);
  return (
    <Panel title={title} place={p.genres}>
      <div className={p.shares}>
        {genres.map((g) => (
          <div key={g.name} className={p.share}>
            <span className={p.shareName}>{g.name}</span>
            <span className={p.shareValue}>{Math.round(g.share * 100)}%</span>
            <Line part={g.share / most} />
          </div>
        ))}
      </div>
    </Panel>
  );
}

/** "December 2026" from "2026-12" */
export function monthName(raw: string | null | undefined): string | null {
  const at = /^(\d{4})-(\d{2})$/.exec(raw ?? '');
  if (!at) return null;
  return new Date(Number(at[1]), Number(at[2]) - 1, 1).toLocaleDateString('en', {
    month: 'long',
    year: 'numeric',
  });
}

/**
 * a side column stays in view while the middle goes on: from its top when it
 * fits the screen, else with its end at the bottom of it
 */
export function useFollow() {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    const screen = el?.closest('main');
    if (!el || !screen || typeof ResizeObserver === 'undefined') return;
    const place = () => {
      const head = parseFloat(getComputedStyle(el).fontSize) * 6;
      const top = Math.min(head, screen.clientHeight - el.offsetHeight - 24);
      el.style.setProperty('--follow-top', `${Math.round(top)}px`);
    };
    const watch = new ResizeObserver(place);
    watch.observe(el);
    watch.observe(screen);
    return () => watch.disconnect();
  }, []);
  return ref;
}

/** the banner: there at once as a shade, the picture when it has come */
export function Banner({ src }: { src: string }) {
  const [loaded, setLoaded] = useState(false);
  useEffect(() => setLoaded(false), [src]);
  return (
    <span className={p.banner} aria-hidden="true">
      <img
        src={src}
        alt=""
        decoding="async"
        data-loaded={loaded}
        ref={(img) => {
          // already in the browser's memory: load won't fire again
          if (img?.complete && img.naturalWidth) setLoaded(true);
        }}
        onLoad={() => setLoaded(true)}
      />
    </span>
  );
}
