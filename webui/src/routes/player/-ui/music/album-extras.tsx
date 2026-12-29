/**
 * Album Extras: MusicBrainz Liner Notes (credits + samples/remixes),
 * CritiqueBrainz community reviews, and MusicBrainz Picard handoff.
 */

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { usePermOn } from '@/platform/shell/my-permissions';

import styles from './album-extras.module.css';

interface CreditPerson {
  mbid: string;
  name: string;
  roles: string[];
  track_count: number;
}

interface LinerNotesResponse {
  release_mbid: string;
  credits: { group: string; people: CreditPerson[] }[];
  relations: {
    samples: { recording_mbid: string; title: string; artist: string; track: string }[];
    sampled_by: { recording_mbid: string; title: string; artist: string; track: string }[];
    remixes: { recording_mbid: string; title: string; artist: string; track: string }[];
  };
}

interface CritiqueReview {
  id: string;
  rating: number | null;
  author: string;
  excerpt: string;
  url: string;
}

interface CritiqueResponse {
  reviews: CritiqueReview[];
  total: number;
  write_url: string | null;
}

interface PicardResponse {
  opened: boolean;
  count: number;
  fallback_links: { kind: string; id: string; label: string; url: string }[];
  error?: string | null;
}

export function AlbumExtras({
  albumId,
  releaseMbid,
  releaseGroupMbid,
}: {
  albumId: number;
  releaseMbid?: string | null;
  releaseGroupMbid?: string | null;
}) {
  const isAdmin = usePermOn('admin');
  const [picardResult, setPicardResult] = useState<PicardResponse | null>(null);
  const [picardBusy, setPicardBusy] = useState(false);

  const liner = useQuery<LinerNotesResponse>({
    queryKey: [
      'player',
      'music',
      'liner-notes',
      albumId,
      releaseMbid ?? '',
      releaseGroupMbid ?? '',
    ],
    queryFn: async () => {
      const qs = new URLSearchParams();
      if (releaseMbid) qs.set('release_mbid', releaseMbid);
      if (releaseGroupMbid) qs.set('release_group_mbid', releaseGroupMbid);
      const res = await fetch(`/api/player/music/albums/${albumId}/liner-notes?${qs.toString()}`, {
        credentials: 'same-origin',
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as LinerNotesResponse;
    },
    enabled: Number.isFinite(albumId) && albumId > 0,
    staleTime: 1000 * 60 * 30,
  });

  const cbMbid = releaseGroupMbid || '';
  const critique = useQuery<CritiqueResponse>({
    queryKey: ['player', 'music', 'critiquebrainz', cbMbid],
    queryFn: async () => {
      const qs = new URLSearchParams({ mbid: cbMbid, type: 'release_group', limit: '5' });
      const res = await fetch(`/api/player/music/critiquebrainz?${qs.toString()}`, {
        credentials: 'same-origin',
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return (await res.json()) as CritiqueResponse;
    },
    enabled: Boolean(cbMbid),
    staleTime: 1000 * 60 * 30,
  });

  const sendToPicard = async () => {
    if (picardBusy) return;
    setPicardBusy(true);
    try {
      const res = await fetch('/api/player/music/picard/open', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          release_mbid: releaseMbid || liner.data?.release_mbid || '',
          release_group_mbid: releaseGroupMbid || '',
        }),
      });
      if (res.ok) setPicardResult((await res.json()) as PicardResponse);
    } finally {
      setPicardBusy(false);
    }
  };

  const credits = liner.data?.credits ?? [];
  const rels = liner.data?.relations;
  const hasRelations =
    (rels?.samples.length ?? 0) + (rels?.sampled_by.length ?? 0) + (rels?.remixes.length ?? 0) > 0;
  const reviews = critique.data?.reviews ?? [];
  const hasAnyMbid = Boolean(releaseMbid || releaseGroupMbid || liner.data?.release_mbid);

  if (!credits.length && !hasRelations && !reviews.length && !(isAdmin && hasAnyMbid)) {
    return null;
  }

  return (
    <div className={styles.extras}>
      {credits.length > 0 || hasRelations ? (
        <section className={styles.panel} aria-label="Liner notes">
          <div className={styles.panelHead}>
            <h2 className={styles.panelTitle}>Liner notes</h2>
            {isAdmin && hasAnyMbid ? (
              <div className={styles.actionRow}>
                <button
                  type="button"
                  className={styles.actionBtn}
                  onClick={() => void sendToPicard()}
                  disabled={picardBusy}
                >
                  {picardBusy ? 'Sending…' : 'Open in Picard'}
                </button>
              </div>
            ) : null}
          </div>
          {credits.length > 0 ? (
            <div className={styles.creditGrid}>
              {credits.map((group) => (
                <div key={group.group} className={styles.creditGroup}>
                  <span className={styles.creditLabel}>{group.group}</span>
                  <div className={styles.creditList}>
                    {group.people.slice(0, 12).map((p) => (
                      <a
                        key={`${group.group}-${p.mbid}`}
                        className={styles.chip}
                        href={`https://musicbrainz.org/artist/${p.mbid}`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {p.name}
                      </a>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          ) : null}
          {hasRelations && rels ? (
            <div className={styles.creditGrid}>
              {rels.samples.length > 0 ? (
                <div className={styles.creditGroup}>
                  <span className={styles.creditLabel}>Samples</span>
                  <div className={styles.creditList}>
                    {rels.samples.map((item) => (
                      <span key={`s-${item.recording_mbid}`} className={styles.chip}>
                        {item.title}
                        {item.artist ? ` · ${item.artist}` : ''}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}
              {rels.sampled_by.length > 0 ? (
                <div className={styles.creditGroup}>
                  <span className={styles.creditLabel}>Sampled by</span>
                  <div className={styles.creditList}>
                    {rels.sampled_by.map((item) => (
                      <span key={`sb-${item.recording_mbid}`} className={styles.chip}>
                        {item.title}
                        {item.artist ? ` · ${item.artist}` : ''}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}
              {rels.remixes.length > 0 ? (
                <div className={styles.creditGroup}>
                  <span className={styles.creditLabel}>Remixes</span>
                  <div className={styles.creditList}>
                    {rels.remixes.map((item) => (
                      <span key={`rm-${item.recording_mbid}`} className={styles.chip}>
                        {item.title}
                        {item.artist ? ` · ${item.artist}` : ''}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}
          {picardResult ? (
            <div className={styles.actionRow}>
              <span className={styles.statusNote}>
                {picardResult.opened
                  ? 'Sent to MusicBrainz Picard.'
                  : 'Picard not reachable locally — open via MusicBrainz Tagger:'}
              </span>
              {!picardResult.opened
                ? picardResult.fallback_links.map((link) => (
                    <a
                      key={link.url}
                      className={styles.chip}
                      href={link.url}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {link.label}
                    </a>
                  ))
                : null}
            </div>
          ) : null}
        </section>
      ) : null}

      {reviews.length > 0 ? (
        <section className={styles.panel} aria-label="CritiqueBrainz community reviews">
          <div className={styles.panelHead}>
            <h2 className={styles.panelTitle}>CritiqueBrainz reviews</h2>
            {critique.data?.write_url ? (
              <a
                className={styles.chip}
                href={critique.data.write_url}
                target="_blank"
                rel="noreferrer"
              >
                Write a review
              </a>
            ) : null}
          </div>
          <div className={styles.reviewList}>
            {reviews.map((rev) => (
              <article key={rev.id} className={styles.reviewItem}>
                <span className={styles.reviewMeta}>
                  {rev.rating != null ? `${rev.rating}/5 · ` : ''}
                  {rev.author} ·{' '}
                  <a href={rev.url} target="_blank" rel="noreferrer">
                    Read full review
                  </a>
                </span>
                <p className={styles.reviewExcerpt}>{rev.excerpt}</p>
              </article>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
