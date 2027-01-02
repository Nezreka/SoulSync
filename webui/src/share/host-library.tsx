/**
 * the host's music, for a guest who may ask for songs: the artists by name,
 * someone's albums, an album's songs. the search above it finds one by name.
 */

import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';
import { remoteImage } from '@/routes/player/-lib/images';

import p from './party-room.module.css';
import s from './share-page.module.css';
import {
  browseAlbum,
  browseArtist,
  browseArtists,
  type FoundSong,
  type HostAlbum,
  type HostArtist,
} from './share.api';

type Place = { at: 'artists' } | { at: 'artist' | 'album'; id: number; name: string };

interface Seen {
  artists?: HostArtist[];
  more?: boolean;
  albums?: HostAlbum[];
  songs?: FoundSong[];
}

export function HostLibrary({ songs }: { songs: (found: FoundSong[]) => React.ReactNode }) {
  const { t } = useTranslation();
  // where they are, and how they got there
  const [path, setPath] = useState<Place[]>([{ at: 'artists' }]);
  const [page, setPage] = useState(1);
  const [seen, setSeen] = useState<Seen | null>(null);
  const [words, setWords] = useState<string | null>(null);
  const here = path[path.length - 1];
  const key = here.at === 'artists' ? `artists:${page}` : `${here.at}:${here.id}`;

  useEffect(() => {
    const stop = new AbortController();
    const ask = async (): Promise<Seen> => {
      if (here.at === 'album') return browseAlbum(here.id, stop.signal);
      if (here.at === 'artist') return browseArtist(here.id, stop.signal);
      return browseArtists(page, stop.signal);
    };
    setWords(null);
    ask()
      .then((got) =>
        setSeen((was) =>
          here.at === 'artists' && page > 1
            ? { ...got, artists: [...(was?.artists ?? []), ...(got.artists ?? [])] }
            : got,
        ),
      )
      .catch((e: Error) => {
        if (!stop.signal.aborted) setWords(e.message);
      });
    return () => stop.abort();
    // the key says where they are and how far down the list
  }, [key]);

  const go = (to: Place) => {
    setSeen(null);
    setPath((was) => [...was, to]);
  };
  const back = () => {
    setSeen(null);
    setPage(1);
    setPath((was) => was.slice(0, -1));
  };

  return (
    <div className={p.shelf}>
      {here.at === 'artists' ? (
        <h3 className={p.shelfHead}>
          {t('share.host.orBrowseArtists', { defaultValue: 'Or look through the artists' })}
        </h3>
      ) : (
        <div className={p.crumb}>
          <button type="button" className={p.add} onClick={back}>
            {t('share.host.back', { defaultValue: 'Back' })}
          </button>
          <h3 className={p.shelfHead}>{here.name}</h3>
        </div>
      )}
      {words ? (
        <p className={s.note} role="status">
          {words}
        </p>
      ) : null}
      {seen?.artists ? (
        <ul
          className={p.found}
          aria-label={t('share.host.artistsLabel', { defaultValue: 'Artists' })}
        >
          {seen.artists.map((a) => (
            <li key={a.id}>
              <Row
                name={a.name}
                art={a.artwork}
                onClick={() => go({ at: 'artist', id: a.id, name: a.name })}
              />
            </li>
          ))}
          {seen.more ? (
            <li>
              <button type="button" className={p.add} onClick={() => setPage((n) => n + 1)}>
                {t('share.host.moreArtists', { defaultValue: 'More artists' })}
              </button>
            </li>
          ) : null}
        </ul>
      ) : null}
      {seen?.albums ? (
        <ul
          className={p.found}
          aria-label={t('share.host.albumsBy', {
            defaultValue: 'Albums by {{name}}',
            name: here.at === 'artist' ? here.name : '',
          })}
        >
          {seen.albums.map((a) => (
            <li key={a.id}>
              <Row
                name={a.title}
                line={a.year ? String(a.year) : undefined}
                art={a.artwork}
                onClick={() => go({ at: 'album', id: a.id, name: a.title })}
              />
            </li>
          ))}
        </ul>
      ) : null}
      {seen?.songs ? (
        seen.songs.length ? (
          songs(seen.songs)
        ) : (
          <p className={s.note}>
            {t('share.host.nothingPlays', { defaultValue: 'Nothing on it can play here.' })}
          </p>
        )
      ) : null}
      {seen?.artists?.length === 0 ? (
        <p className={s.note}>
          {t('share.host.noMusic', { defaultValue: "There's no music here yet." })}
        </p>
      ) : null}
    </div>
  );
}

function Row({
  name,
  line,
  art,
  onClick,
}: {
  name: string;
  line?: string;
  art: string | null;
  onClick: () => void;
}) {
  const src = remoteImage(art);
  return (
    <button type="button" className={p.row} onClick={onClick}>
      {src ? <img src={src} alt="" loading="lazy" /> : <span className={p.blank} />}
      <span className={p.rowText}>
        <span className={p.rowName}>{name}</span>
        {line ? <span className={p.rowLine}>{line}</span> : null}
      </span>
    </button>
  );
}
