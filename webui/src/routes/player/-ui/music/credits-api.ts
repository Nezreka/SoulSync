/** who made a record, what people wrote about it, and picard (api/music_extras.py) */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

const HOUR = 60 * 60 * 1000;

export type CreditGroup = 'produced' | 'written' | 'mixed' | 'engineered' | 'remixed' | 'performed';

/** as a booklet words them */
export const GROUP_WORDS: Record<CreditGroup, string> = {
  produced: 'Produced by',
  written: 'Written by',
  mixed: 'Mixed & mastered by',
  engineered: 'Engineered by',
  remixed: 'Remixed by',
  performed: 'Performed by',
};

/** and on the page of the person who did it */
export const DID_WORDS: Record<CreditGroup, string> = {
  produced: 'Produced',
  written: 'Wrote',
  mixed: 'Mixed & mastered',
  engineered: 'Engineered',
  remixed: 'Remixed',
  performed: 'Played on',
};

export interface CreditedPerson {
  mbid: string;
  name: string;
  roles: string[];
  /** the songs they're credited on; none: the whole album */
  tracks: string[];
}

export interface RelatedSong {
  recording_mbid: string;
  title: string;
  artist: string;
  /** the song of this album it goes with */
  track: string;
  /** where it is in your library */
  track_id?: number;
  album_id?: number;
}

export type Relation = 'samples' | 'sampled_by' | 'remixes' | 'remix_of';

export interface AlbumNotes {
  release_mbid: string;
  release_group_mbid: string;
  credits: { group: CreditGroup; people: CreditedPerson[] }[];
  relations: Record<Relation, RelatedSong[]>;
  /** musicbrainz didn't answer */
  failed?: boolean;
}

export const albumNotesQuery = (albumId: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'liner-notes', albumId],
    queryFn: () =>
      readJson<AlbumNotes>(apiClient.get(`player/music/albums/${albumId}/liner-notes`)),
    // a failed lookup isn't an answer: the next visit asks again
    staleTime: (query) => (query.state.data?.failed ? 0 : HOUR),
  });

export interface PersonSong {
  track_id: number;
  title: string;
  artist: string;
  album: string;
  album_id: number;
  artwork: string;
  duration_ms: number;
  roles: string[];
}

export interface PersonCredits {
  mbid: string;
  name: string;
  about: string;
  country: string;
  /** their own artist page, when they're in your library */
  artist_id: number | null;
  groups: {
    group: CreditGroup;
    total: number;
    songs: PersonSong[];
    albums: { album_id: number; title: string; artist: string; roles: string[] }[];
    more: { kind: string; mbid: string; title: string; artist: string; roles: string[] }[];
  }[];
}

export const personCreditsQuery = (mbid: string) =>
  queryOptions({
    queryKey: ['player', 'music', 'credits', mbid],
    queryFn: () =>
      readJson<PersonCredits>(apiClient.get(`player/music/credits/${encodeURIComponent(mbid)}`)),
    staleTime: HOUR,
    retry: false,
  });

export interface OutsideReview {
  id: string;
  rating: number | null;
  text: string;
  url: string;
  author: string;
  source: string | null;
  licence: string | null;
  licence_url: string | null;
}

export interface OutsideReviewsAnswer {
  reviews: OutsideReview[];
  total: number;
  rating: number | null;
  ratings: number;
  /** null: musicbrainz doesn't know this one, so there's nothing to review */
  write_url: string | null;
  failed?: boolean;
}

export const outsideReviewsQuery = (kind: 'album' | 'artist', id: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'critiquebrainz', kind, id],
    queryFn: () =>
      readJson<OutsideReviewsAnswer>(
        apiClient.get('player/music/critiquebrainz', { searchParams: { [kind]: id } }),
      ),
    staleTime: (query) => (query.state.data?.failed ? 0 : HOUR),
  });

export interface PicardAnswer {
  opened: boolean;
  port: number;
  links: string[];
  error?: string;
}

export const sendToPicard = (what: { album_id?: number; track_ids?: number[]; port?: number }) =>
  readJson<PicardAnswer>(apiClient.post('player/music/picard/open', { json: what }));
