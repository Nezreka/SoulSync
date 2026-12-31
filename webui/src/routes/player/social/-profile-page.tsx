/**
 * a profile page: a friend's, somebody's you may see, or your own as others
 * see it. what they've been playing, how close that is to you, the artists you
 * don't have yet, their playlists to follow, and a playlist made from both of
 * you. it is dressed by the template its owner picked (-looks.ts).
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type ReactNode } from 'react';

import { refusalText } from '@/app/api-client';
import { putOnClipboard } from '@/platform/copy-text';

import type { SnapshotPeriod, SocialView, TopAlbum } from './-social.types';

import { TasteIcon } from '../-ui/icons';
import { Empty, PageTitle, PlayerLink, Tabs, styles as k } from '../-ui/kit';
import { CatalogCards } from '../-ui/music/catalog-cards';
import { NotPartOfProfile } from '../-ui/not-part';
import { notify } from '../-ui/notice';
import { useSections } from '../-ui/sections';
import { dressOf, LOOKS, templateOf } from './-looks';
import {
  Banner,
  Genres,
  listed,
  monthName,
  NowPlaying,
  Panel,
  Rotation,
  Taste,
  TopAlbums,
  TopArtists,
  TopSongs,
  useFollow,
} from './-profile-parts';
import p from './-profile.module.css';
import { PersonMore } from './-safety';
import { freshPresence, SocialAvatar, useCanWrite } from './-social-ui';
import {
  createBlend,
  requestFriend,
  socialOverviewQuery,
  socialViewQuery,
  unfriend,
} from './-social.api';
import s from './-social.module.css';
import { YouAndEverybody } from './-you-and-everybody';

function MessageButton({ profileId, handle }: { profileId: number; handle: string }) {
  const friend = useQuery(socialOverviewQuery(profileId)).data?.friends.find(
    (f) => f.handle === handle,
  );
  if (!useCanWrite(friend)) return null;
  return (
    <PlayerLink
      href={`/player/social/messages/${encodeURIComponent(handle)}`}
      className={`${k.btn} ${p.quiet}`}
      data-nav
    >
      Message
    </PlayerLink>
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
  const quiet = `${k.btn} ${p.quiet}`;
  if (is(overview.blocked?.map((x) => x.profile))) return <span className={p.asked}>Blocked</span>;
  if (is(overview.outgoing.map((x) => x.profile))) return <span className={p.asked}>Asked</span>;
  if (is(overview.incoming.map((x) => x.profile)))
    return (
      <PlayerLink href="/player/social" className={quiet} data-nav>
        Wants to be friends
      </PlayerLink>
    );
  if (!is(overview.friends))
    return (
      <button
        type="button"
        className={quiet}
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
      className={quiet}
      data-sure={sure}
      disabled={change.isPending}
      onClick={() => (sure ? change.mutate(false) : setSure(true))}
      onBlur={() => setSure(false)}
      data-nav
    >
      {sure ? 'Really remove?' : 'Remove friend'}
    </button>
  );
}

const WHO_SEES = {
  public: 'Anybody can find this page.',
  code_only: 'People with your friend code can see this page.',
  friends_only: 'Only your friends see this page.',
};

/** on your own page, where a visitor sees how close you are: who gets to see it, and your code */
function YoursPanel({
  own,
  since,
  profileId,
}: {
  own: NonNullable<SocialView['own']>;
  since: string | null;
  profileId: number;
}) {
  const code = useQuery(socialOverviewQuery(profileId)).data?.profile?.friend_code;
  const [copied, setCopied] = useState(false);
  return (
    <Panel title="Who sees this" place={p.yours}>
      <p className={p.text} role="status">
        This is how others see you. {WHO_SEES[own.visibility]}
        {own.on_metasync
          ? own.look_waits
            ? ' MetaSync doesn’t have the look you picked yet, so other servers show the default one.'
            : ''
          : ' MetaSync didn’t answer just now, so this is what your server would send.'}
      </p>
      {since ? <p className={p.text}>On MetaSync since {since}.</p> : null}
      {code ? (
        <div className={p.code}>
          <span className={p.codeText}>{code}</span>
          <button
            type="button"
            className={k.btn}
            onClick={() => void putOnClipboard(code).then((ok) => ok && setCopied(true))}
            data-nav
          >
            {copied ? 'Copied' : 'Copy'}
          </button>
        </div>
      ) : null}
    </Panel>
  );
}

type Span = 'month' | 'half';
const SPANS: { value: Span; label: string }[] = [
  { value: 'month', label: 'Last 30 days' },
  { value: 'half', label: 'Last 6 months' },
];

/** "1 h 35 min" of a day */
function aDay(minutes: number | undefined, days: number): string | undefined {
  const m = Math.round((minutes ?? 0) / days);
  if (m < 1) return undefined;
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

const hours = (period: SnapshotPeriod | undefined) => Math.round((period?.minutes ?? 0) / 60);

function Glance({
  period,
  album,
  span,
  days,
  since,
}: {
  period: SnapshotPeriod;
  /** over the six months: there is no list for one */
  album: TopAlbum | undefined;
  span: string;
  days: number;
  since: string | null;
}) {
  const facts = [
    { label: 'Most played artist', value: period.top_artists?.[0]?.name },
    {
      label: 'Most played song',
      value: period.top_tracks?.[0]
        ? `${period.top_tracks[0].title} · ${period.top_tracks[0].artist}`
        : undefined,
    },
    { label: 'Most played album', value: album ? `${album.title} · ${album.artist}` : undefined },
    { label: 'Listening a day', value: aDay(period.minutes, days) },
    { label: 'On MetaSync since', value: since },
  ].filter((f) => f.value);
  if (!facts.length) return null;
  return (
    <Panel title="At a glance" note={span} place={p.glance}>
      <dl className={p.facts}>
        {facts.map((f) => (
          <div key={f.label} className={p.fact}>
            <dt>{f.label}</dt>
            <dd>{f.value}</dd>
          </div>
        ))}
      </dl>
    </Panel>
  );
}

function Follow({ className, children }: { className: string; children: ReactNode }) {
  return (
    <div className={`${p.column} ${className}`} ref={useFollow()}>
      {children}
    </div>
  );
}

export function ProfilePage({ profileId, handle }: { profileId: number; handle: string }) {
  const qc = useQueryClient();
  const { friends: allowed } = useSections();
  const view = useQuery({
    ...socialViewQuery(handle, profileId),
    enabled: !!allowed && !!profileId && !!handle,
  });
  const [wanted, setSpan] = useState<Span>('month');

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
  const look = LOOKS[templateOf(profile.template_id)];
  const name = profile.display_name || `@${profile.handle}`;
  const shared = view.data.shared ?? [];
  const since = monthName(view.data.since);
  const live = freshPresence(profile.presence);
  const made = blend.data;

  // somebody new, or away for a month, only has the longer one
  const has = (x: SnapshotPeriod | undefined) => !!x?.top_artists?.length;
  const spans = SPANS.filter(({ value }) =>
    has(value === 'month' ? snapshot?.period_30d : snapshot?.period_6m),
  );
  const span = spans.some((x) => x.value === wanted) ? wanted : (spans[0]?.value ?? 'month');
  const period = (span === 'month' ? snapshot?.period_30d : snapshot?.period_6m) ?? {};
  const spanName = SPANS.find((x) => x.value === span)?.label ?? '';
  const whose = own ? 'you' : 'they';

  const numbers = [
    { n: period.play_count, one: 'play', more: 'plays' },
    { n: hours(period), one: 'hour', more: 'hours' },
    { n: period.unique_artists, one: 'artist', more: 'artists' },
    { n: playlists.length, one: 'playlist', more: 'playlists' },
  ].filter((x) => x.n);

  const theirs = own ? (
    <YoursPanel own={own} since={snapshot ? null : since} profileId={profileId} />
  ) : (
    <Taste
      match={taste_match}
      breakdown={taste_breakdown}
      shared={shared}
      genres={view.data.shared_genres ?? []}
      name={name}
    />
  );
  // a stranger with nothing to compare leaves the side column empty
  const side = !!own || !!live || taste_match !== null || !!taste_breakdown;

  return (
    <div className={p.page} data-dressed data-template={look.id} style={dressOf(profile)}>
      <header className={p.hero}>
        <Banner src={look.banner} />
        <div className={p.heroBody}>
          <span className={p.face}>
            <SocialAvatar card={profile} />
          </span>
          <div className={p.who}>
            <h1 className={p.name}>{name}</h1>
            <span className={p.handleLine}>
              <span>@{profile.handle}</span>
              {live ? (
                <span className={p.live}>
                  {live.paused ? 'Paused: ' : 'Listening to '}
                  {live.track_title}
                </span>
              ) : null}
            </span>
            {profile.bio ? <p className={p.bio}>{profile.bio}</p> : null}
            {numbers.length ? (
              <ul className={p.numbers} aria-label={spanName}>
                {numbers.map((x) => (
                  <li key={x.more}>
                    <b>{(x.n ?? 0).toLocaleString()}</b>
                    {x.n === 1 ? x.one : x.more}
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
          <div className={p.side}>
            {!own && taste_match !== null ? (
              <span className={p.match}>
                <TasteIcon />
                {Math.round(taste_match)}% match
              </span>
            ) : null}
            {!own && shared.length ? (
              <p className={p.bothLine}>
                You both play {listed(shared.slice(0, 3).map((a) => a.name))}.
              </p>
            ) : null}
            <span className={p.actions}>
              {own ? (
                <PlayerLink
                  href="/player/social?tab=profile"
                  className={`${k.btnPrimary} ${p.cta}`}
                  data-nav
                >
                  Edit profile
                </PlayerLink>
              ) : null}
              {snapshot && !own ? (
                <button
                  type="button"
                  className={`${k.btnPrimary} ${p.cta}`}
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
                  className={`${k.btn} ${p.quiet}`}
                  data-nav
                >
                  Open the blend
                </PlayerLink>
              ) : null}
              {own ? null : <MessageButton profileId={profileId} handle={profile.handle} />}
              {own ? null : <FriendButton profileId={profileId} handle={profile.handle} />}
              {own ? null : (
                <PersonMore
                  profileId={profileId}
                  handle={profile.handle}
                  className={`${k.btn} ${p.quiet} ${p.more}`}
                />
              )}
            </span>
          </div>
        </div>
      </header>
      <div className={p.edge} aria-hidden="true" />

      <div className={p.wrap}>
        {made ? (
          <p className={s.feedback} data-kind="ok" role="status">
            {`${made.name}: ${made.track_count} songs, ${made.owned_count} of them in your library. It's with your playlists.`}
          </p>
        ) : null}
        {spans.length > 1 ? (
          <div className={p.bar}>
            <Tabs value={span} options={spans} onChange={setSpan} label="How far back" />
          </div>
        ) : null}

        <div className={p.body} data-side={side} data-more={!!snapshot}>
          <Follow className={p.sideCol}>
            <NowPlaying presence={profile.presence} name={own ? null : name} />
            {theirs}
            {own ? <YouAndEverybody profileId={profileId} /> : null}
          </Follow>

          <div className={`${p.column} ${p.main}`}>
            {snapshot ? (
              <>
                <TopArtists
                  key={`artists-${span}`}
                  period={period}
                  title={`Artists ${whose} play most`}
                />
                <TopSongs
                  key={`songs-${span}`}
                  songs={period.top_tracks ?? []}
                  title={`Songs ${whose} play most`}
                  back={`/player/social/${encodeURIComponent(profile.handle)}`}
                />
                <TopAlbums
                  albums={snapshot.top_albums ?? []}
                  title={own ? 'Albums you play most' : 'Albums they play most'}
                />
              </>
            ) : (
              <Panel
                title={
                  own
                    ? own.show_top_plays
                      ? 'No plays to show yet'
                      : 'Your plays are hidden'
                    : 'They keep their plays to themselves'
                }
                place={p.artists}
              >
                <p className={p.text}>
                  {own
                    ? own.show_top_plays
                      ? 'What you play most shows up here after you’ve listened for a while.'
                      : 'Turn on “Show what I play most” in your profile to show them.'
                    : 'With both of you sharing what you play, this page shows how close your tastes are.'}
                </p>
              </Panel>
            )}
            <Rotation artists={in_their_rotation} />
            {playlists.length ? (
              <Panel title={own ? 'Your playlists' : 'Their playlists'} place={p.playlists}>
                <CatalogCards entries={playlists} />
              </Panel>
            ) : null}
          </div>

          <Follow className={p.moreCol}>
            {snapshot ? (
              <>
                <Glance
                  period={period}
                  album={span === 'half' ? snapshot.top_albums?.[0] : undefined}
                  span={spanName}
                  days={span === 'month' ? 30 : 182}
                  since={since}
                />
                <Genres period={period} title={own ? 'Your genres' : 'Their genres'} />
              </>
            ) : null}
          </Follow>
        </div>
      </div>
    </div>
  );
}
