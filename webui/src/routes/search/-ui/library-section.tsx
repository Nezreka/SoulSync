import { useState } from 'react';

import { AddToPlaylistButton } from '@/features/playlists/add-to-playlist';
import { useTranslation } from '@/i18n';

import type { LibraryAlbumHit, LibraryHits } from '../-search.library';
import type { LibrarySong } from '../../library/-library-v2.songs';

import { formatDuration, inLibraryArtistPath } from '../-search.helpers';
import {
  LIBRARY_ALBUMS_MAX,
  LIBRARY_SONGS_MAX,
  playLibraryAlbum,
  playLibrarySong,
} from '../-search.library';
import { songPlaylistTrack } from '../../library/-library-v2.songs';
import styles from './library-section.module.css';
import { PlayIcon } from './search-icons';
import page from './search.module.css';

/** rows of each kind in the All view; "Show all" opens the rest */
const PREVIEW = 4;

const albumPath = (id: string | number) => `/library?album=${encodeURIComponent(String(id))}`;
const artistPath = (id: string | number | null | undefined) =>
  id ? inLibraryArtistPath({ library_v2_id: Number(id) }) : undefined;

/**
 * "In your library": the albums and songs you own that match, ready to play.
 *
 * first on the page and short, so what can be found elsewhere stays in view.
 * `all` is its place in the All view; on its own pill it lists everything.
 */
export function LibrarySection({
  hits,
  all,
  query,
  onShowAll,
}: {
  hits: LibraryHits;
  all: boolean;
  query: string;
  onShowAll?: () => void;
}) {
  const { t } = useTranslation();
  const { albums, songs } = hits;
  const count = albums.length + songs.length;
  if (!count) return null;
  const more = all && (albums.length > PREVIEW || songs.length > PREVIEW);
  const find = (section: 'albums' | 'songs') =>
    `/library?section=${section}&q=${encodeURIComponent(query)}`;
  return (
    <section className={page.section} id="enh-library-section">
      <div className={page.sectionHead}>
        <h2 className={page.sectionTitle}>
          {t('search.library.title', { defaultValue: 'In your library' })}
          <span className={page.sectionCount}>{count}</span>
        </h2>
        {more && onShowAll ? (
          <button type="button" className={page.textLink} onClick={onShowAll}>
            {t('search.results.showAll', { defaultValue: 'Show all {{count}}', count })}
          </button>
        ) : null}
      </div>
      <div className={styles.columns} data-solo={!albums.length || !songs.length || undefined}>
        {albums.length ? (
          <div className={styles.column}>
            <ul
              className={`${page.list} ${styles.list}`}
              aria-label={t('search.library.albums', { defaultValue: 'Your albums' })}
            >
              {(all ? albums.slice(0, PREVIEW) : albums).map((album) => (
                <AlbumRow key={album.id} album={album} />
              ))}
            </ul>
            {!all && albums.length >= LIBRARY_ALBUMS_MAX ? (
              <a className={`${page.textLink} ${styles.rest}`} href={find('albums')}>
                {t('search.library.moreAlbums', { defaultValue: 'More albums in your library' })}
              </a>
            ) : null}
          </div>
        ) : null}
        {songs.length ? (
          <div className={styles.column}>
            <ul
              className={`${page.list} ${styles.list}`}
              aria-label={t('search.library.songs', { defaultValue: 'Your songs' })}
            >
              {(all ? songs.slice(0, PREVIEW) : songs).map((song) => (
                <SongRow key={song.id} song={song} />
              ))}
            </ul>
            {!all && songs.length >= LIBRARY_SONGS_MAX ? (
              <a className={`${page.textLink} ${styles.rest}`} href={find('songs')}>
                {t('search.library.moreSongs', { defaultValue: 'More songs in your library' })}
              </a>
            ) : null}
          </div>
        ) : null}
      </div>
    </section>
  );
}

function AlbumRow({ album }: { album: LibraryAlbumHit }) {
  const { t } = useTranslation();
  const artist = album.artist_name ?? '';
  const partly = album.track_count > album.tracks_present;
  const size = partly
    ? t('search.library.tracksOf', {
        defaultValue: '{{have}} of {{total}} tracks',
        have: album.tracks_present,
        total: album.track_count,
      })
    : t('search.helpers.trackCount', {
        defaultValue: '{{total}} tracks',
        total: album.tracks_present,
        count: album.tracks_present,
      });
  return (
    <li className={styles.row}>
      <PlayCover
        label={t('search.library.playNamed', { defaultValue: 'Play {{name}}', name: album.title })}
        image={album.image_url}
        spare={album.remote_image_url}
        onPlay={() => void playLibraryAlbum(album)}
      />
      <span className={styles.text}>
        <a className={`${page.trackTitle} ${styles.link}`} href={albumPath(album.id)}>
          {album.title}
        </a>
        <span className={page.trackSub}>
          <Linked name={artist} href={artistPath(album.artist_id)} />
          {album.year ? ` • ${album.year}` : ''}
        </span>
      </span>
      <span className={page.duration}>{size}</span>
    </li>
  );
}

function SongRow({ song }: { song: LibrarySong }) {
  const { t } = useTranslation();
  const label = t('search.library.playNamed', { defaultValue: 'Play {{name}}', name: song.title });
  return (
    <li className={styles.row}>
      <PlayCover label={label} image={song.album_thumb_url} onPlay={() => playLibrarySong(song)} />
      <span className={styles.text}>
        {/* the cover button is the keyboard's way in */}
        <button
          type="button"
          className={`${page.trackTitle} ${styles.link}`}
          tabIndex={-1}
          onClick={() => playLibrarySong(song)}
        >
          {song.title}
        </button>
        <span className={page.trackSub}>
          <Linked name={song.artist_name} href={artistPath(song.artist_id)} />
          {song.album_title ? ' • ' : ''}
          <Linked name={song.album_title} href={albumPath(song.album_id)} />
        </span>
      </span>
      <span className={page.duration}>{formatDuration(song.duration)}</span>
      <AddToPlaylistButton track={songPlaylistTrack(song)} className={page.rowDownload} />
    </li>
  );
}

function Linked({ name, href }: { name: string; href?: string }) {
  if (!name) return null;
  return href ? (
    <a className={styles.link} href={href}>
      {name}
    </a>
  ) : (
    <>{name}</>
  );
}

/** the cover is the play button. a cover not cached yet falls back to the source's */
function PlayCover({
  label,
  image,
  spare,
  onPlay,
}: {
  label: string;
  image?: string | null;
  spare?: string | null;
  onPlay: () => void;
}) {
  const urls = [image, spare].filter((url): url is string => Boolean(url));
  const [failed, setFailed] = useState(0);
  const url = urls[failed];
  return (
    <button type="button" className={styles.play} aria-label={label} title={label} onClick={onPlay}>
      {url ? (
        <img
          className={page.thumb}
          src={url}
          alt=""
          loading="lazy"
          onError={() => setFailed((n) => n + 1)}
        />
      ) : (
        <span className={page.thumb} aria-hidden="true" />
      )}
      <span className={styles.playIcon}>
        <PlayIcon />
      </span>
    </button>
  );
}
