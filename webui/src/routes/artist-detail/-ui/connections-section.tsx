/**
 * Who is in the band, the bands someone is in, and the acts around them, from
 * MusicBrainz. Asked for after the page has drawn, and nothing at all when
 * there is nothing to say: most artists are one person with no band.
 */

import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import {
  type ArtistConnections,
  type BandMember,
  type ConnectedPerson,
  fetchConnections,
  personPath,
  rolesLabel,
  yearsLabel,
} from '../-artist-detail.connections';
import styles from './connections-section.module.css';

/** an orchestra has hundreds of members */
const FIRST = 12;

function memberLine(member: BandMember): string {
  return [rolesLabel(member.roles), yearsLabel(member.years, member.current)]
    .filter(Boolean)
    .join(' · ');
}

function People<T extends ConnectedPerson>({
  title,
  people,
  line,
}: {
  title: string;
  people: T[];
  line: (person: T) => string;
}) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  if (!people.length) return null;
  const shown = all ? people : people.slice(0, FIRST);
  return (
    <div className={styles.group}>
      <h4 className={styles.groupTitle}>{title}</h4>
      <ul className={styles.people}>
        {shown.map((person) => {
          const about = line(person);
          return (
            <li key={person.mbid}>
              <a className={styles.person} href={personPath(person)}>
                <span className={styles.name}>{person.name}</span>
                {about ? (
                  <span className={styles.about} title={about}>
                    {about}
                  </span>
                ) : null}
              </a>
            </li>
          );
        })}
      </ul>
      {people.length > shown.length ? (
        <button type="button" className={styles.more} onClick={() => setAll(true)}>
          {t('artist.connections.showAll', {
            defaultValue: 'Show all {{n}}',
            n: people.length,
          })}
        </button>
      ) : null}
    </div>
  );
}

export function ConnectionsSection({ artistName, mbid }: { artistName: string; mbid?: string }) {
  const { t } = useTranslation();
  const [found, setFound] = useState<ArtistConnections | null>(null);

  useEffect(() => {
    setFound(null);
    if (!artistName) return;
    const asking = new AbortController();
    fetchConnections(artistName, mbid ?? '', asking.signal)
      .then((answer) => {
        if (!asking.signal.aborted) setFound(answer);
      })
      .catch(() => undefined);
    return () => asking.abort();
  }, [artistName, mbid]);

  if (!found) return null;
  return (
    <section className="artist-concerts-section" data-artist-connections="">
      <h3 className="artist-concerts-title">
        {found.members.length
          ? t('artist.connections.membersAndRelated', {
              defaultValue: 'Members and related acts',
            })
          : t('artist.connections.bandsAndRelated', {
              defaultValue: 'Bands and related acts',
            })}
      </h3>
      <People
        title={t('artist.connections.members', { defaultValue: 'Members' })}
        people={found.members.filter((m) => m.current)}
        line={memberLine}
      />
      <People
        title={t('artist.connections.pastMembers', { defaultValue: 'Past members' })}
        people={found.members.filter((m) => !m.current)}
        line={memberLine}
      />
      <People
        title={t('artist.connections.memberOf', { defaultValue: 'Member of' })}
        people={found.member_of}
        line={memberLine}
      />
      <People
        title={t('artist.connections.related', { defaultValue: 'Related' })}
        people={found.related}
        line={(act) => rolesLabel([act.how])}
      />
    </section>
  );
}
