/**
 * Who played on, wrote, produced and engineered this album, from MusicBrainz.
 * Asked for after the album has drawn, and nothing at all when MusicBrainz
 * has no credits for it.
 */

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import {
  type ConnectedPerson,
  personPath,
  rolesLabel,
} from '../../artist-detail/-artist-detail.connections';
import styles from './album-credits.module.css';

interface CreditedPerson extends ConnectedPerson {
  roles: string[];
  /** the tracks they are on as printed, null for the whole album */
  tracks: string[] | null;
}

interface CreditGroup {
  group: string;
  people: CreditedPerson[];
}

const GROUP_TITLES: Record<string, string> = {
  performers: 'Performers',
  writers: 'Writing',
  production: 'Production',
  engineering: 'Engineering',
  artwork: 'Artwork',
};
const FIRST = 8;
const NAMED_TRACKS = 5;

async function fetchCredits(albumId: number, signal: AbortSignal): Promise<CreditGroup[]> {
  const response = await fetch(`/api/library/v2/albums/${albumId}/credits`, { signal });
  const body = response.ok
    ? ((await response.json()) as { success?: boolean; groups?: CreditGroup[] })
    : null;
  if (!body?.success) throw new Error('no credits today');
  return body.groups ?? [];
}

/** "Track 3", "Tracks 1, 2, 5", "9 tracks" */
export function tracksLabel(tracks: string[] | null): string {
  if (!tracks?.length) return '';
  if (tracks.length > NAMED_TRACKS) return `${tracks.length} tracks`;
  return `${tracks.length === 1 ? 'Track' : 'Tracks'} ${tracks.join(', ')}`;
}

function Group({ group, people }: CreditGroup) {
  const [all, setAll] = useState(false);
  const shown = all ? people : people.slice(0, FIRST);
  return (
    <div className={styles.group}>
      <h3 className={styles.groupTitle}>{GROUP_TITLES[group] ?? rolesLabel([group])}</h3>
      <ul className={styles.people}>
        {shown.map((person) => {
          const tracks = tracksLabel(person.tracks);
          return (
            <li key={person.mbid} className={styles.person}>
              <a className={styles.name} href={personPath(person)}>
                {person.name}
              </a>
              <span className={styles.about}>
                {rolesLabel(person.roles)}
                {tracks ? <span title={person.tracks?.join(', ')}> · {tracks}</span> : null}
              </span>
            </li>
          );
        })}
      </ul>
      {people.length > shown.length ? (
        <button type="button" className={styles.more} onClick={() => setAll(true)}>
          Show all {people.length}
        </button>
      ) : null}
    </div>
  );
}

export function AlbumCredits({ albumId }: { albumId: number }) {
  const { data: groups = [] } = useQuery({
    queryKey: ['library-v2', 'album-credits', albumId],
    queryFn: ({ signal }) => fetchCredits(albumId, signal),
    staleTime: 60 * 60 * 1000,
    retry: false,
  });
  if (!groups.length) return null;
  return (
    <section className={styles.credits} aria-labelledby={`album-credits-${albumId}`}>
      <h2 className={styles.title} id={`album-credits-${albumId}`}>
        Credits
      </h2>
      <div className={styles.groups}>
        {groups.map((entry) => (
          <Group key={entry.group} {...entry} />
        ))}
      </div>
    </section>
  );
}
