/**
 * under an album: who made it, what its songs sample and who sampled them, all
 * from musicbrainz, and what people wrote about it on critiquebrainz. every
 * person opens the page of everything they worked on. nothing shows until
 * there is something to show.
 */

import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';

import { useMyPermissions } from '@/platform/shell/my-permissions';

import { PlayerLink, styles as s } from '../kit';
import {
  albumNotesQuery,
  GROUP_WORDS,
  outsideReviewsQuery,
  type CreditedPerson,
  type RelatedSong,
  type Relation,
} from './credits-api';
import c from './credits.module.css';
import { openInPicard } from './picard-sheet';

const SHOWN = 8;
const RELATIONS: { key: Relation; label: string }[] = [
  { key: 'samples', label: 'Samples' },
  { key: 'sampled_by', label: 'Sampled by' },
  { key: 'remixes', label: 'Remixes' },
  { key: 'remix_of', label: 'A remix of' },
];

/** "guitar, piano · 3 songs": what they did, and on how much of the album */
export function creditWords(person: CreditedPerson, albumSongs: number): string {
  const some = person.tracks.length > 0 && person.tracks.length < albumSongs;
  const on = !some
    ? ''
    : person.tracks.length === 1
      ? person.tracks[0]
      : `${person.tracks.length} songs`;
  return [person.roles.join(', '), on].filter(Boolean).join(' · ');
}

function People({ people, albumSongs }: { people: CreditedPerson[]; albumSongs: number }) {
  const [all, setAll] = useState(false);
  const shown = all ? people : people.slice(0, SHOWN);
  return (
    <ul className={c.people}>
      {shown.map((p) => (
        <li key={p.mbid}>
          <Link
            to="/player/music/credit/$mbid"
            params={{ mbid: p.mbid }}
            className={c.person}
            title={p.tracks.length > 1 ? p.tracks.join('\n') : undefined}
            data-nav
          >
            <span className={c.name}>{p.name}</span>
            <span className={c.role}>{creditWords(p, albumSongs)}</span>
          </Link>
        </li>
      ))}
      {people.length > SHOWN ? (
        <li>
          <button type="button" className={c.more} onClick={() => setAll(!all)} data-nav>
            {all ? 'Fewer' : `${people.length - SHOWN} more`}
          </button>
        </li>
      ) : null}
    </ul>
  );
}

function Related({ songs }: { songs: RelatedSong[] }) {
  return (
    <ul className={c.people}>
      {songs.map((song) => {
        const body = (
          <>
            <span className={c.name}>
              {song.title}
              {song.artist ? ` · ${song.artist}` : ''}
            </span>
            <span className={c.role}>{song.track}</span>
          </>
        );
        return (
          <li key={song.recording_mbid}>
            {song.album_id ? (
              <PlayerLink
                href={`/player/music/album/${song.album_id}?track=${song.track_id}`}
                className={c.person}
                data-nav
              >
                {body}
              </PlayerLink>
            ) : (
              <span className={c.person}>{body}</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export function LinerNotes({
  albumId,
  title,
  songCount,
}: {
  albumId: number;
  title: string;
  songCount: number;
}) {
  const notes = useQuery(albumNotesQuery(albumId));
  const { isAdmin } = useMyPermissions();
  const credits = notes.data?.credits ?? [];
  const related = RELATIONS.filter((r) => notes.data?.relations[r.key]?.length);
  if (!notes.data || (!credits.length && !related.length)) return null;
  return (
    <section className={s.rail} aria-label="Credits">
      <div className={s.railHead}>
        <h2 className={s.sectionTitle}>Credits</h2>
        {isAdmin ? (
          <button
            type="button"
            className={c.headButton}
            onClick={() => openInPicard({ title, album_id: albumId })}
            data-nav
          >
            Open in Picard
          </button>
        ) : null}
      </div>
      <dl className={c.groups}>
        {credits.map((g) => (
          <div key={g.group} className={c.group}>
            <dt>{GROUP_WORDS[g.group] ?? g.group}</dt>
            <dd>
              <People people={g.people} albumSongs={songCount} />
            </dd>
          </div>
        ))}
        {related.map((r) => (
          <div key={r.key} className={c.group}>
            <dt>{r.label}</dt>
            <dd>
              <Related songs={notes.data.relations[r.key]} />
            </dd>
          </div>
        ))}
      </dl>
      <p className={c.from}>From MusicBrainz</p>
    </section>
  );
}

/** critiquebrainz's reviews of an album or an artist, and the way to write one */
export function OutsideReviews({ kind, id }: { kind: 'album' | 'artist'; id: number }) {
  const found = useQuery(outsideReviewsQuery(kind, id));
  const data = found.data;
  if (!data?.reviews.length) return null;
  return (
    <section className={s.rail} aria-label="Reviews on CritiqueBrainz">
      <div className={s.railHead}>
        <h2 className={s.sectionTitle}>
          Reviews on CritiqueBrainz
          {data.rating != null ? (
            <span className={c.average}>{data.rating.toFixed(1)}/5</span>
          ) : null}
        </h2>
        {data.write_url ? (
          <a href={data.write_url} className={s.railMore} target="_blank" rel="noreferrer" data-nav>
            Write one
          </a>
        ) : null}
      </div>
      <div className={c.reviews}>
        {data.reviews.map((r) => (
          <article key={r.id} className={c.review}>
            <p className={c.words}>{r.text}</p>
            <p className={c.by}>
              {r.rating != null ? <span>{r.rating}/5</span> : null}
              <span>{r.source ? `${r.author}, ${r.source}` : r.author}</span>
              <a href={r.url} target="_blank" rel="noreferrer" data-nav>
                Read it all
              </a>
              {r.licence ? (
                <a href={r.licence_url ?? r.url} target="_blank" rel="noreferrer">
                  {r.licence}
                </a>
              ) : null}
            </p>
          </article>
        ))}
      </div>
    </section>
  );
}
