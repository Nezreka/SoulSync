/**
 * A link the server turns into a playlist by itself: a SoundCloud playlist, a
 * show on setlist.fm, a drive. No tab owns these, so the Add sheet looks at
 * them right where the link was pasted: the songs first, then Add.
 */

import { useEffect, useState } from 'react';

import { refusalText } from '@/app/api-client';
import { useTranslation } from '@/i18n';
import { makeFromLook, startLook, type LinkLook } from '@/routes/player/-lib/playlist-from-link';
import { useLook } from '@/routes/player/-lib/use-link-look';

import styles from './playlists.module.css';

export interface AddFromLinkProps {
  link: string;
  /** it's one of the mirrored playlists now */
  onMade: () => void;
}

export function AddFromLink({ link, onMade }: AddFromLinkProps) {
  const { t } = useTranslation();
  const [started, setStarted] = useState<LinkLook | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const { look, lost } = useLook(started);
  const noAnswer = t('sync.import.linkNoAnswer', {
    defaultValue: 'That link didn’t answer. Try again in a moment.',
  });

  useEffect(() => {
    let here = true;
    startLook(link).then(
      (first) => here && setStarted(first),
      async (e) => {
        const said = await refusalText(e, noAnswer);
        if (here) setError(said);
      },
    );
    return () => {
      here = false;
    };
    // the link is what's looked at; a change of language is no reason to ask again
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [link]);

  const add = async () => {
    if (!look || adding) return;
    setAdding(true);
    setError(null);
    try {
      await makeFromLook(look.id);
      onMade();
    } catch (e) {
      setError(
        await refusalText(
          e,
          t('sync.import.linkNotAdded', {
            defaultValue: 'Couldn’t add that playlist. Try again.',
          }),
        ),
      );
      setAdding(false);
    }
  };

  const wrong = error ?? (lost ? noAnswer : look?.state === 'failed' ? look.error : null);
  const found = look?.found;

  return (
    <div className={styles.foundLook}>
      {wrong ? (
        <p className={`${styles.hint} ${styles.hintBad}`} role="alert">
          {wrong}
        </p>
      ) : !found ? (
        <p className={styles.hint} role="status">
          {t('sync.import.readingSongs', { defaultValue: 'Reading its songs…' })}
        </p>
      ) : null}
      {found ? (
        <>
          <div>
            <div className={styles.tileName}>{found.name}</div>
            <div className={styles.tileDesc}>
              {t('sync.import.songsCount', {
                count: found.count,
                defaultValue: '{{count}} songs',
                hasCount: true,
              })}
            </div>
          </div>
          <ol
            className={styles.foundSongs}
            aria-label={t('sync.import.songsIn', {
              defaultValue: 'Songs in {{title}}',
              title: found.name,
            })}
          >
            {found.songs.map((song, i) => (
              <li key={`${i}-${song.title}`}>
                {song.title}
                {song.artist ? <span className={styles.tileDesc}>{song.artist}</span> : null}
              </li>
            ))}
          </ol>
          {found.count > found.songs.length ? (
            <p className={styles.hint}>
              {t('sync.import.andMore', {
                count: found.count - found.songs.length,
                defaultValue: 'and {{count}} more',
                hasCount: true,
              })}
            </p>
          ) : null}
          <div className={styles.foundActions}>
            <button
              type="button"
              className={styles.go}
              disabled={adding}
              onClick={() => void add()}
            >
              {t('sync.import.addThisPlaylist', { defaultValue: 'Add this playlist' })}
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}
