/**
 * /player/social/$handle — a friend's (or a public) profile: their 30-day
 * and 6-month top artists and albums from the stats_snapshot, the % Taste
 * Match and what it's made of, "In their rotation" (their top artists that
 * aren't in your library or history), their public playlists, and a
 * Create Blend button.
 */

import { useMutation, useQuery } from '@tanstack/react-query';
import { createFileRoute, useRouteContext } from '@tanstack/react-router';
import { useState } from 'react';

import { refusalText } from '@/app/api-client';

import type { SnapshotPeriod, TasteBreakdown } from './-social.types';

import { Empty, PageTitle, PlayerLink, styles as k } from '../-ui/kit';
import { PresenceLine, SocialAvatar, TasteBadge } from './-social-ui';
import { createBlend, socialViewQuery } from './-social.api';
import s from './-social.module.css';

export const Route = createFileRoute('/player/social/$handle')({
  component: FriendProfilePage,
});

function asScore(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? (v <= 1 ? v * 100 : v) : null;
}

function Breakdown({
  breakdown,
  match,
}: {
  breakdown: TasteBreakdown | null;
  match: number | null;
}) {
  if (!breakdown && match === null) return null;
  const rows: { label: string; value: number }[] = [];
  const push = (label: string, v: unknown) => {
    const score = asScore(v);
    if (score !== null) rows.push({ label, value: score });
  };
  if (breakdown) {
    push('Artists', breakdown.artists);
    push('Genres', breakdown.genres);
    push('Songs', breakdown.tracks);
    push('Last 30 days', breakdown.period_30d);
    push('Last 6 months', breakdown.period_6m);
    for (const [key, v] of Object.entries(breakdown)) {
      if (
        ![
          'artists',
          'genres',
          'tracks',
          'period_30d',
          'period_6m',
          'shared_artists',
          'shared_genres',
        ].includes(key)
      ) {
        push(key.replace(/_/g, ' '), v);
      }
    }
  }
  const sharedArtists = breakdown?.shared_artists ?? [];
  const sharedGenres = breakdown?.shared_genres ?? [];
  return (
    <section>
      <div className={s.sectionHead}>
        <h2 className={k.sectionTitle}>Taste Match</h2>
        <TasteBadge match={match} />
      </div>
      {rows.map((row) => (
        <div key={row.label} className={s.breakRow}>
          <span className={s.note} style={{ textTransform: 'capitalize' }}>
            {row.label}
          </span>
          <span className={s.bar}>
            <span
              className={s.barFill}
              style={{ width: `${Math.min(100, Math.max(0, row.value))}%` }}
            />
          </span>
          <span className={s.liftValue}>{Math.round(row.value)}%</span>
        </div>
      ))}
      {sharedArtists.length ? (
        <p className={s.note}>You both play: {sharedArtists.join(', ')}</p>
      ) : null}
      {sharedGenres.length ? (
        <p className={s.note}>Shared ground: {sharedGenres.join(', ')}</p>
      ) : null}
    </section>
  );
}

function PeriodBlock({ title, period }: { title: string; period: SnapshotPeriod | undefined }) {
  if (!period) return null;
  const artists = period.top_artists ?? [];
  const genres = period.top_genres ?? [];
  if (!artists.length && !genres.length && !period.play_count) return null;
  return (
    <div className={s.card}>
      <span className={s.fieldLabel}>{title}</span>
      {period.play_count ? (
        <span className={s.note}>
          {period.play_count} plays
          {period.unique_artists ? ` · ${period.unique_artists} artists` : ''}
          {period.minutes ? ` · ${Math.round(period.minutes / 60)}h listened` : ''}
        </span>
      ) : null}
      {artists.map((a) => (
        <div key={a.name} className={s.liftRow}>
          <span>{a.name}</span>
          <span className={s.playsLine}>{a.play_count} plays</span>
        </div>
      ))}
      {genres.length ? (
        <span className={s.note}>
          {genres
            .slice(0, 5)
            .map((g) => g.name)
            .join(' · ')}
        </span>
      ) : null}
    </div>
  );
}

function FriendProfilePage() {
  const { shell } = useRouteContext({ from: '/player' });
  const profileId = shell.profile?.profileId ?? 0;
  const { handle } = Route.useParams();
  const view = useQuery(socialViewQuery(handle, profileId));
  const [blendNote, setBlendNote] = useState<string | null>(null);

  const blend = useMutation({
    mutationFn: () => createBlend(profileId, handle),
    onSuccess: (r) =>
      setBlendNote(
        `Made “${r.name}” — ${r.track_count} songs, ${r.owned_count} already in your library, ${r.missing_count} to find.`,
      ),
    onError: async (e) =>
      setBlendNote(await refusalText(e, "Couldn't make the blend. Try again in a moment.")),
  });

  if (view.isLoading)
    return <div className={k.skeleton} style={{ height: '50vh', marginTop: '2rem' }} />;
  if (view.isError || !view.data)
    return (
      <>
        <PageTitle>@{handle}</PageTitle>
        <Empty title="That profile isn't visible">
          They may have it set to friends only or by friend code, or it doesn't exist. If you're
          friends, their server may just be unreachable right now.
        </Empty>
      </>
    );

  const { profile, taste_match, taste_breakdown, in_their_rotation, playlists } = view.data;
  const snapshot = profile.stats_snapshot;
  const albums = snapshot?.top_albums ?? [];
  const blendResult = blend.data;

  return (
    <div className={s.stack}>
      <div className={s.headerCard}>
        <SocialAvatar card={profile} size={72} />
        <span className={s.who}>
          <span className={s.name} style={{ fontSize: '1.25rem' }}>
            {profile.display_name}
          </span>
          <span className={s.handle}>@{profile.handle}</span>
          {profile.bio ? <span className={s.bio}>{profile.bio}</span> : null}
          <PresenceLine presence={profile.presence} />
        </span>
        <TasteBadge match={taste_match ?? profile.taste_match} />
        <span className={s.actions}>
          <button
            type="button"
            className={k.btnPrimary}
            onClick={() => blend.mutate()}
            disabled={blend.isPending}
            data-nav
          >
            {blend.isPending ? 'Blending…' : 'Create Blend'}
          </button>
          {blendResult?.playlist_id ? (
            <PlayerLink
              href={`/player/music/playlist/${blendResult.playlist_id}`}
              className={k.btn}
              data-nav
            >
              Open the blend
            </PlayerLink>
          ) : null}
        </span>
      </div>
      {blendNote ? (
        <p className={s.feedback} data-kind={blend.isError ? 'error' : 'ok'} role="status">
          {blendNote}
        </p>
      ) : null}

      <Breakdown breakdown={taste_breakdown} match={taste_match ?? profile.taste_match} />

      {in_their_rotation.length ? (
        <section>
          <div className={s.sectionHead}>
            <h2 className={k.sectionTitle}>In their rotation</h2>
            <span className={s.note}>In their top plays, not in your library or history</span>
          </div>
          <div className={s.rail}>
            {in_their_rotation.map((item, i) => (
              <div key={`${item.name ?? item.title ?? 'item'}:${i}`} className={s.railCard}>
                <div className={s.name}>{item.name ?? item.title}</div>
                {item.artist ? <div className={s.handle}>{item.artist}</div> : null}
                {item.play_count ? (
                  <div className={s.playsLine}>{item.play_count} plays</div>
                ) : null}
                {item.genres?.length ? (
                  <div className={s.playsLine}>{item.genres.join(' · ')}</div>
                ) : null}
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {snapshot ? (
        <section>
          <div className={s.sectionHead}>
            <h2 className={k.sectionTitle}>Top plays</h2>
            {snapshot.computed_at ? (
              <span className={s.note}>
                As of {new Date(snapshot.computed_at).toLocaleDateString()}
              </span>
            ) : null}
          </div>
          <div className={s.twoCol}>
            <PeriodBlock title="Last 30 days" period={snapshot.period_30d} />
            <PeriodBlock title="Last 6 months" period={snapshot.period_6m} />
          </div>
          {albums.length ? (
            <>
              <div className={s.sectionHead} style={{ marginTop: '1.2rem' }}>
                <h3 className={k.sectionTitle}>Top albums</h3>
              </div>
              <div className={s.grid}>
                {albums.map((a) => (
                  <div key={`${a.title}:${a.artist}`} className={s.card}>
                    <span className={s.name}>{a.title}</span>
                    <span className={s.handle}>{a.artist}</span>
                    <span className={s.playsLine}>{a.play_count} plays</span>
                  </div>
                ))}
              </div>
            </>
          ) : null}
        </section>
      ) : (
        <Empty title="No top plays shared">
          They aren't sharing their top plays, or there's nothing in them yet.
        </Empty>
      )}

      {playlists.length ? (
        <section>
          <div className={s.sectionHead}>
            <h2 className={k.sectionTitle}>Their playlists</h2>
          </div>
          <div className={s.list}>
            {playlists.map((pl) => (
              <div key={pl.entry_key} className={s.row}>
                <span className={s.rowText}>
                  <span className={s.name}>{pl.name}</span>
                  {pl.track_count ? <span className={s.handle}>{pl.track_count} songs</span> : null}
                </span>
                {/* following a catalog playlist runs on its share link
                    (playlist-follows.ts), which this view doesn't carry —
                    only the entry key. until the view carries a link, the
                    button is honest about it instead of guessing one. */}
                <button
                  type="button"
                  className={k.btn}
                  aria-disabled="true"
                  title="Follow this playlist from Discover's catalog search, where its share link lives"
                  data-nav
                >
                  Follow / Mirror
                </button>
              </div>
            ))}
          </div>
          <p className={s.note}>
            Following runs on a playlist's share link, which lives in Discover's catalog search —
            this page only carries its catalog key, so the follow starts there.
          </p>
        </section>
      ) : null}
    </div>
  );
}
