/**
 * a friend's page (or anybody's you may see): what they've been playing, how
 * close that is to you, the artists you don't have yet, their playlists to
 * follow, and a playlist made from both of you.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useRouteContext } from '@tanstack/react-router';
import { useState } from 'react';

import { refusalText } from '@/app/api-client';

import type { SnapshotPeriod, SocialView, TasteBreakdown, TopArtist } from './-social.types';

import { libraryThumb, remoteImage } from '../-lib/images';
import { CardRail, Empty, PageTitle, PlayerLink, styles as k } from '../-ui/kit';
import { EntryRow } from '../-ui/music/catalog-search';
import { discoverHref } from '../-ui/music/discover-card';
import { NotPartOfProfile } from '../-ui/not-part';
import { notify } from '../-ui/notice';
import { useSections } from '../-ui/sections';
import { PresenceLine, SocialAvatar, TasteBadge } from './-social-ui';
import {
  createBlend,
  requestFriend,
  socialOverviewQuery,
  socialViewQuery,
  unfriend,
} from './-social.api';
import s from './-social.module.css';

export const Route = createFileRoute('/player/social/$handle')({
  component: FriendProfilePage,
});

const plays = (n: number) => `${n.toLocaleString()} ${n === 1 ? 'play' : 'plays'}`;

/** your page of an artist, or else the music around them */
const artistCard = (a: TopArtist) => ({
  key: a.name,
  title: a.name,
  subtitle: plays(a.play_count),
  art: libraryThumb(a.image_url) ?? remoteImage(a.image_url),
  href: a.artist_id
    ? `/player/music/artist/${a.artist_id}`
    : a.key
      ? discoverHref(a.key)
      : undefined,
  shape: 'square' as const,
});

function Breakdown({ breakdown }: { breakdown: TasteBreakdown | null }) {
  if (!breakdown) return null;
  const { period_30d: month, period_6m: half } = breakdown.per_period ?? {};
  const rows = [
    { label: 'Artists, last 30 days', value: month?.artist_overlap },
    { label: 'Genres, last 30 days', value: month?.genre_similarity },
    { label: 'Artists, last 6 months', value: half?.artist_overlap },
    { label: 'Genres, last 6 months', value: half?.genre_similarity },
  ];
  const both = breakdown.shared_artists ?? [];
  return (
    <section>
      <div className={s.sectionHead}>
        <h2 className={k.sectionTitle}>What you share</h2>
      </div>
      {rows.map(({ label, value = 0 }) => (
        <div key={label} className={s.breakRow}>
          <span className={s.note}>{label}</span>
          <span className={s.bar}>
            <span className={s.barFill} style={{ width: `${Math.min(100, value * 100)}%` }} />
          </span>
          <span className={s.liftValue}>{Math.round(value * 100)}%</span>
        </div>
      ))}
      {both.length ? <p className={s.note}>You both play {both.join(', ')}.</p> : null}
    </section>
  );
}

/** on your own page: who gets to see it, and whether it's out there yet */
function OwnNote({ own }: { own: NonNullable<SocialView['own']> }) {
  const who = {
    public: 'Anybody can find this page.',
    code_only: 'People with your friend code can see this page.',
    friends_only: 'Only your friends see this page.',
  }[own.visibility];
  return (
    <p className={s.note} role="status">
      This is how others see you. {who}
      {own.on_metasync
        ? ''
        : ' MetaSync didn’t answer just now, so this is what your server would send.'}
    </p>
  );
}

function Period({ title, period }: { title: string; period: SnapshotPeriod | undefined }) {
  if (!period?.top_artists?.length) return null;
  const facts = [
    period.play_count ? plays(period.play_count) : '',
    period.unique_artists ? `${period.unique_artists.toLocaleString()} artists` : '',
    period.minutes && period.minutes >= 60
      ? `${Math.round(period.minutes / 60).toLocaleString()} hours`
      : '',
    ...(period.top_genres ?? []).slice(0, 4).map((g) => g.name),
  ].filter(Boolean);
  return (
    <div>
      <CardRail title={title} round cards={period.top_artists.map(artistCard)} />
      <p className={s.note}>{facts.join(' · ')}</p>
    </div>
  );
}

function FriendButton({ profileId, handle }: { profileId: number; handle: string }) {
  const qc = useQueryClient();
  const overview = useQuery(socialOverviewQuery(profileId)).data;
  const [sure, setSure] = useState(false);
  const change = useMutation({
    mutationFn: (add: boolean) =>
      add ? requestFriend(profileId, { target_handle: handle }) : unfriend(profileId, handle),
    onSuccess: (_, add) => {
      setSure(false);
      notify(add ? `Asked @${handle}.` : `@${handle} is no longer a friend.`);
      void qc.invalidateQueries({ queryKey: ['player', 'social'] });
    },
    onError: async (e) =>
      notify(await refusalText(e, "That didn't work. Try again in a moment."), 'error'),
  });
  const is = (list: { handle: string }[] | undefined) => !!list?.some((x) => x.handle === handle);
  if (!overview?.profile?.enabled || !overview.configured || is(overview.household)) return null;
  if (is(overview.outgoing.map((x) => x.profile))) return <span className={s.tag}>Asked</span>;
  if (is(overview.incoming.map((x) => x.profile)))
    return (
      <PlayerLink href="/player/social" className={k.btn} data-nav>
        Wants to be friends
      </PlayerLink>
    );
  if (!is(overview.friends))
    return (
      <button
        type="button"
        className={k.btn}
        disabled={change.isPending}
        onClick={() => change.mutate(true)}
        data-nav
      >
        Add friend
      </button>
    );
  return (
    <button
      type="button"
      className={sure ? s.dangerBtn : k.btn}
      disabled={change.isPending}
      onClick={() => (sure ? change.mutate(false) : setSure(true))}
      onBlur={() => setSure(false)}
      data-nav
    >
      {sure ? 'Really remove?' : 'Remove friend'}
    </button>
  );
}

function FriendProfilePage() {
  const { shell } = useRouteContext({ from: '/player' });
  const profileId = shell.profile?.profileId ?? 0;
  const { handle } = Route.useParams();
  const qc = useQueryClient();
  const { friends: allowed } = useSections();
  const view = useQuery({
    ...socialViewQuery(handle, profileId),
    enabled: !!allowed && !!profileId && !!handle,
  });

  const blend = useMutation({
    mutationFn: () => createBlend(profileId, handle),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['player', 'playlists'] }),
    onError: async (e) =>
      notify(await refusalText(e, "Couldn't make the blend. Try again in a moment."), 'error'),
  });

  if (!allowed) return <NotPartOfProfile what="Friends" />;
  if (view.isLoading)
    return <div className={k.skeleton} style={{ height: '50vh', marginTop: '2rem' }} />;
  if (view.isError || !view.data)
    return (
      <>
        <PageTitle>@{handle}</PageTitle>
        <Empty title="That profile isn't visible">
          They may only show it to friends, or it doesn't exist. If you are friends, MetaSync may
          not be reachable right now.
        </Empty>
      </>
    );

  const { profile, taste_match, taste_breakdown, in_their_rotation, playlists, own } = view.data;
  const snapshot = profile.stats_snapshot;
  const albums = snapshot?.top_albums ?? [];
  const made = blend.data;

  return (
    <div className={s.stack}>
      <div className={s.headerCard}>
        <SocialAvatar card={profile} size={72} />
        <span className={s.who}>
          <h1 className={s.bigName}>{profile.display_name || `@${profile.handle}`}</h1>
          <span className={s.handle}>@{profile.handle}</span>
          {profile.bio ? <span className={s.bio}>{profile.bio}</span> : null}
          <PresenceLine presence={profile.presence} />
        </span>
        <span className={s.actions}>
          {own ? (
            <PlayerLink href="/player/social?tab=profile" className={k.btn} data-nav>
              Edit your profile
            </PlayerLink>
          ) : (
            <TasteBadge match={taste_match} />
          )}
          {snapshot && !own ? (
            <button
              type="button"
              className={k.btnPrimary}
              onClick={() => blend.mutate()}
              disabled={blend.isPending}
              data-nav
            >
              {blend.isPending ? 'Blending…' : made ? 'Blend again' : 'Make a blend'}
            </button>
          ) : null}
          {made ? (
            <PlayerLink
              href={`/player/music/playlist/${made.playlist_id}`}
              className={k.btn}
              data-nav
            >
              Open the blend
            </PlayerLink>
          ) : null}
          {own ? null : <FriendButton profileId={profileId} handle={profile.handle} />}
        </span>
      </div>
      {own ? <OwnNote own={own} /> : null}
      {made ? (
        <p className={s.feedback} data-kind="ok" role="status">
          {`${made.name}: ${made.track_count} songs, ${made.owned_count} of them in your library. It's with your playlists.`}
        </p>
      ) : null}

      <Breakdown breakdown={taste_breakdown} />

      <CardRail
        title="They play these, you don't have them"
        round
        cards={in_their_rotation.map((a) => ({
          ...artistCard({ ...a, artist_id: null, play_count: a.play_count ?? 0 }),
          subtitle: a.genres?.length ? a.genres.slice(0, 2).join(', ') : undefined,
        }))}
      />

      {snapshot ? (
        <section className={s.stack}>
          <Period title="Last 30 days" period={snapshot.period_30d} />
          <Period title="Last 6 months" period={snapshot.period_6m} />
          {albums.length ? (
            <div>
              <div className={s.sectionHead}>
                <h2 className={k.sectionTitle}>
                  {own ? 'Albums you play most' : 'Albums they play most'}
                </h2>
              </div>
              <div className={s.grid}>
                {albums.map((a) => (
                  <div key={`${a.title}:${a.artist}`} className={s.card}>
                    <span className={s.name}>{a.title}</span>
                    <span className={s.handle}>
                      {a.artist} · {plays(a.play_count)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </section>
      ) : own ? (
        <Empty title={own.show_top_plays ? 'No plays to show yet' : 'Your plays are hidden'}>
          {own.show_top_plays
            ? 'What you play most shows up here after you’ve listened for a while.'
            : 'Turn on “Show what I play most” in your profile to show them.'}
        </Empty>
      ) : (
        <Empty title="They keep their plays to themselves">
          With both of you sharing what you play, this page shows how close your tastes are.
        </Empty>
      )}

      {playlists.length ? (
        <section>
          <div className={s.sectionHead}>
            <h2 className={k.sectionTitle}>{own ? 'Your playlists' : 'Their playlists'}</h2>
          </div>
          <div className={s.list}>
            {playlists.map((entry) => (
              <EntryRow key={entry.share_url} entry={entry} />
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
