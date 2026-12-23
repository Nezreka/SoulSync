/** the songs an editor found, on its right side */

import { thumb } from '@/platform/artwork-thumb';

import s from './smart-editor.module.css';

export interface SongRow {
  key: string | number;
  title: string;
  line: string;
  image?: string | null;
  /** a word at the end of the row */
  note?: string;
}

/** ``old``: they answer the question before this one, until the new ones are in */
export function SongRows({ songs, old = false }: { songs: SongRow[]; old?: boolean }) {
  return (
    <ol className={old ? `${s.songs} ${s.old}` : s.songs}>
      {songs.map((t) => (
        <li key={t.key}>
          {t.image ? (
            <img src={thumb(t.image, 'card')} alt="" loading="lazy" />
          ) : (
            <span className={s.noArt} aria-hidden="true">
              ♪
            </span>
          )}
          <span className={s.songText}>
            <b>{t.title}</b>
            <i>{t.line}</i>
          </span>
          {t.note ? <em className={s.songNote}>{t.note}</em> : null}
        </li>
      ))}
    </ol>
  );
}
