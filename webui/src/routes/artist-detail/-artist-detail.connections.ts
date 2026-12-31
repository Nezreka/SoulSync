import { t as i18nT } from '@/i18n';

import { artistDetailPath, inLibraryArtistPath } from '../search/-search.helpers';

/** Someone MusicBrainz names on an artist's or an album's page. */
export interface ConnectedPerson {
  mbid: string;
  name: string;
  /** their artist in this library, when it has them */
  library_id: number | null;
}

export interface BandMember extends ConnectedPerson {
  roles: string[];
  years: Array<{ from: string | null; to: string | null }>;
  /** still in the band, as far as MusicBrainz knows */
  current: boolean;
}

export interface RelatedAct extends ConnectedPerson {
  how: string;
}

export interface ArtistConnections {
  members: BandMember[];
  member_of: BandMember[];
  related: RelatedAct[];
}

/** GET /api/artist/<id>/connections; null when there's nothing to show, or no
 *  answer today */
export async function fetchConnections(
  artistName: string,
  mbid: string,
  signal: AbortSignal,
): Promise<ArtistConnections | null> {
  const params = new URLSearchParams({ name: artistName });
  if (mbid) params.set('mbid', mbid);
  const response = await fetch(
    `/api/artist/${encodeURIComponent(artistName)}/connections?${params}`,
    { signal },
  );
  const body = response.ok
    ? ((await response.json()) as Partial<ArtistConnections> & { success?: boolean })
    : null;
  if (!body?.success) return null;
  const { members = [], member_of = [], related = [] } = body;
  return members.length || member_of.length || related.length
    ? { members, member_of, related }
    : null;
}

/** Their page: the artist you have, else the one MusicBrainz knows. */
export function personPath(person: ConnectedPerson): string {
  return person.library_id
    ? inLibraryArtistPath({ library_v2_id: person.library_id })
    : artistDetailPath(person.mbid, 'musicbrainz', person.name);
}

/** "1990 to 1994, since 2006". An unknown start is "until 1994". */
export function yearsLabel(years: BandMember['years'], current: boolean): string {
  return years
    .map(({ from, to }, index) => {
      if (from && to) {
        return from === to
          ? from
          : i18nT('artist.connections.yearsRange', {
              defaultValue: '{{from}} to {{to}}',
              from,
              to,
            });
      }
      if (to) return i18nT('artist.connections.yearsUntil', { defaultValue: 'until {{to}}', to });
      // no end known: only the last stint of someone still there is open
      return current && index === years.length - 1
        ? i18nT('artist.connections.yearsSince', { defaultValue: 'since {{from}}', from })
        : i18nT('artist.connections.yearsFrom', { defaultValue: 'from {{from}}', from });
    })
    .join(', ');
}

/** "Guitar, vocals": what they do, the first word with a capital */
export function rolesLabel(roles: string[]): string {
  const text = roles.join(', ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}
