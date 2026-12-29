/**
 * friends, on this server and on others (metasync): what they're playing,
 * requests, finding somebody, and your own profile. nothing is shared until
 * you make one and switch it on.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useRouteContext } from '@tanstack/react-router';
import { useRef, useState, type ReactNode } from 'react';

import { refusalText } from '@/app/api-client';
import { putOnClipboard } from '@/platform/copy-text';

import type {
  BaselinesTelemetry,
  OwnProfile,
  PendingCard,
  SocialOverview,
  SocialVisibility,
} from './-social.types';

import { useDebounced } from '../-lib/use-debounced';
import { Empty, PageTitle, PlayerLink, Tabs, styles as k } from '../-ui/kit';
import { NotPartOfProfile } from '../-ui/not-part';
import { notify } from '../-ui/notice';
import { useSections } from '../-ui/sections';
import { avatarDataUrlFromFile } from './-social-avatar';
import { FriendCardView, SocialAvatar } from './-social-ui';
import {
  deleteSocialProfile,
  removeFriend,
  requestFriend,
  respondFriend,
  rotateFriendCode,
  saveSocialProfile,
  socialOverviewQuery,
  socialSearchQuery,
} from './-social.api';
import s from './-social.module.css';

export const Route = createFileRoute('/player/social/')({
  // your own page links back to the form
  validateSearch: (raw: Record<string, unknown>): { tab?: 'profile' } =>
    raw.tab === 'profile' ? { tab: 'profile' } : {},
  component: SocialPage,
});

type Tab = 'friends' | 'profile';

function useSocialActions() {
  const qc = useQueryClient();
  return async (fn: () => Promise<unknown>, done?: string) => {
    try {
      await fn();
      if (done) notify(done);
      void qc.invalidateQueries({ queryKey: ['player', 'social'] });
    } catch (e) {
      notify(await refusalText(e, "That didn't work. Try again in a moment."), 'error');
    }
  };
}

type Run = ReturnType<typeof useSocialActions>;

function SocialPage() {
  const { shell } = useRouteContext({ from: '/player' });
  const profileId = shell.profile?.profileId ?? 0;
  const [tab, setTab] = useState<Tab>(Route.useSearch().tab ?? 'friends');
  const { friends: allowed } = useSections();
  const overview = useQuery({
    ...socialOverviewQuery(profileId),
    enabled: !!allowed && !!profileId,
  });
  if (!allowed) return <NotPartOfProfile what="Friends" />;
  return (
    <>
      <PageTitle>Friends</PageTitle>
      <Tabs
        value={tab}
        onChange={setTab}
        label="Social"
        options={[
          { value: 'friends', label: 'Friends' },
          { value: 'profile', label: 'Your profile' },
        ]}
      />
      {overview.isLoading ? (
        <div className={k.skeleton} style={{ height: '40vh', marginTop: '1.5rem' }} />
      ) : overview.isError ? (
        <Empty title="Couldn't load your friends">
          The server didn't answer. Try again in a moment.
        </Empty>
      ) : overview.data ? (
        tab === 'friends' ? (
          <FriendsTab
            profileId={profileId}
            data={overview.data}
            onProfile={() => setTab('profile')}
          />
        ) : (
          <ProfileTab
            profileId={profileId}
            profile={overview.data.profile}
            listening={overview.data.listening}
            telemetry={overview.data.baselines_telemetry}
          />
        )
      ) : null}
    </>
  );
}

// ── friends ────────────────────────────────────────────────────────────

function PendingRow({ card, children }: { card: PendingCard; children: ReactNode }) {
  return (
    <div className={s.row}>
      <SocialAvatar card={card.profile} size={38} />
      <span className={s.rowText}>
        <span className={s.name}>{card.profile.display_name || `@${card.profile.handle}`}</span>
        <span className={s.handle}>@{card.profile.handle}</span>
      </span>
      <span className={s.actions}>{children}</span>
    </div>
  );
}

function FriendsTab({
  profileId,
  data,
  onProfile,
}: {
  profileId: number;
  data: SocialOverview;
  onProfile: () => void;
}) {
  const run = useSocialActions();
  const on = !!data.profile?.enabled;
  return (
    <div className={s.stack} style={{ marginTop: '1.5rem' }}>
      {data.friends.length ? (
        <section className={s.grid}>
          {data.friends.map((f) => (
            <FriendCardView key={f.profile_id} friend={f} />
          ))}
        </section>
      ) : !data.configured ? (
        <Empty title="Friends on other servers need MetaSync">
          An admin can connect it in Settings, under Connections. Everybody in this house with a
          profile shows up here without it.
        </Empty>
      ) : !on ? (
        <Empty title="Make a profile to have friends here">
          You pick a name and what it shows. Then people on other SoulSync servers can find you, and
          you them.
        </Empty>
      ) : data.trouble ? (
        <Empty title="Your friends can't be shown right now">{`Reason: ${data.trouble}.`}</Empty>
      ) : (
        <Empty title="No friends yet">
          Search for somebody below, or swap friend codes. You see what they're playing when they
          share it.
        </Empty>
      )}
      {on ? null : (
        <div>
          <button type="button" className={k.btnPrimary} onClick={onProfile} data-nav>
            {data.profile ? 'Switch your profile on' : 'Make your profile'}
          </button>
        </div>
      )}

      {data.household.length ? (
        <section>
          <div className={s.sectionHead}>
            <h2 className={k.sectionTitle}>In this house</h2>
          </div>
          <div className={s.grid}>
            {data.household.map((f) => (
              <FriendCardView key={f.profile_id} friend={f} />
            ))}
          </div>
        </section>
      ) : null}

      {data.incoming.length ? (
        <section>
          <div className={s.sectionHead}>
            <h2 className={k.sectionTitle}>Friend requests</h2>
          </div>
          <div className={s.list}>
            {data.incoming.map((card) => (
              <PendingRow key={card.friendship_id} card={card}>
                <button
                  type="button"
                  className={k.btnPrimary}
                  onClick={() =>
                    void run(() => respondFriend(profileId, card.friendship_id, 'accept'))
                  }
                  data-nav
                >
                  Accept
                </button>
                <button
                  type="button"
                  className={k.btn}
                  onClick={() =>
                    void run(() => respondFriend(profileId, card.friendship_id, 'decline'))
                  }
                  data-nav
                >
                  Decline
                </button>
                <button
                  type="button"
                  className={k.btn}
                  onClick={() =>
                    void run(() => respondFriend(profileId, card.friendship_id, 'block'))
                  }
                  data-nav
                >
                  Block
                </button>
              </PendingRow>
            ))}
          </div>
        </section>
      ) : null}

      {data.outgoing.length ? (
        <section>
          <div className={s.sectionHead}>
            <h2 className={k.sectionTitle}>Sent requests</h2>
          </div>
          <div className={s.list}>
            {data.outgoing.map((card) => (
              <PendingRow key={card.friendship_id} card={card}>
                <button
                  type="button"
                  className={k.btn}
                  onClick={() => void run(() => removeFriend(profileId, card.friendship_id))}
                  data-nav
                >
                  Cancel
                </button>
              </PendingRow>
            ))}
          </div>
        </section>
      ) : null}

      {on && data.configured ? (
        <FindFriends profileId={profileId} myCode={data.profile?.friend_code ?? ''} run={run} />
      ) : null}

      {data.blocked?.length ? (
        <section>
          <div className={s.sectionHead}>
            <h2 className={k.sectionTitle}>Blocked</h2>
          </div>
          <div className={s.list}>
            {data.blocked.map((card) => (
              <PendingRow key={card.friendship_id} card={card}>
                <button
                  type="button"
                  className={k.btn}
                  onClick={() => void run(() => removeFriend(profileId, card.friendship_id))}
                  data-nav
                >
                  Unblock
                </button>
              </PendingRow>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}

function FindFriends({ profileId, myCode, run }: { profileId: number; myCode: string; run: Run }) {
  const [q, setQ] = useState('');
  const typed = useDebounced(q.trim(), 350);
  const [code, setCode] = useState('');
  const [copied, setCopied] = useState(false);
  const results = useQuery(socialSearchQuery(typed, profileId));
  const copy = async () => {
    if (!(await putOnClipboard(myCode))) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };
  return (
    <section>
      <div className={s.sectionHead}>
        <h2 className={k.sectionTitle}>Find friends</h2>
      </div>
      <div className={s.stack}>
        <div className={s.field}>
          <label className={s.fieldLabel} htmlFor="social-search">
            Search by name
          </label>
          <input
            id="social-search"
            className={k.fieldInput}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="A name or @handle"
            autoComplete="off"
          />
        </div>
        {typed.length >= 2 && results.data?.length ? (
          <div className={s.list}>
            {results.data.map((card) => (
              <div key={card.profile_id} className={s.row}>
                <SocialAvatar card={card} size={38} />
                <span className={s.rowText}>
                  <span className={s.name}>{card.display_name}</span>
                  <span className={s.handle}>@{card.handle}</span>
                  {card.bio ? <span className={s.bio}>{card.bio}</span> : null}
                </span>
                <button
                  type="button"
                  className={k.btnPrimary}
                  onClick={() =>
                    void run(
                      () => requestFriend(profileId, { target_handle: card.handle }),
                      `Asked @${card.handle}.`,
                    )
                  }
                  data-nav
                >
                  Send request
                </button>
              </div>
            ))}
          </div>
        ) : typed.length >= 2 && results.isError ? (
          <p className={s.note} role="alert">
            MetaSync didn't answer, so nobody can be searched for right now.
          </p>
        ) : typed.length >= 2 && !results.isLoading && results.data ? (
          <p className={s.note}>
            Nobody by that name. Not everybody can be searched for: ask them for their friend code.
          </p>
        ) : null}

        <form
          className={s.field}
          onSubmit={(e) => {
            e.preventDefault();
            if (code.trim())
              void run(() => requestFriend(profileId, { target_code: code.trim() }), 'Asked.');
          }}
        >
          <label className={s.fieldLabel} htmlFor="social-code">
            Add by friend code
          </label>
          <span className={k.fieldRow}>
            <input
              id="social-code"
              className={k.fieldInput}
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="SS-XXXX-XXXX"
              autoComplete="off"
            />
            <button type="submit" className={k.btn} disabled={!code.trim()} data-nav>
              Send request
            </button>
          </span>
        </form>

        {myCode ? (
          <div className={s.field}>
            <span className={s.fieldLabel}>Your friend code</span>
            <span className={s.codeBox}>
              <span className={s.code}>{myCode}</span>
              <button type="button" className={k.btn} onClick={() => void copy()} data-nav>
                {copied ? 'Copied' : 'Copy'}
              </button>
              <span className={s.fieldHelp}>
                Give it to somebody and they can ask to be your friend.
              </span>
            </span>
          </div>
        ) : (
          <p className={s.note}>Your friend code shows up here once MetaSync has your profile.</p>
        )}
      </div>
    </section>
  );
}

// ── your profile ───────────────────────────────────────────────────────

const AVATAR_COLORS = [
  '#e5484d',
  '#f76b15',
  '#ffc53d',
  '#46a758',
  '#12a594',
  '#0090ff',
  '#6e56cf',
  '#d6409f',
  '#8b8d98',
  '#5d6b7a',
];

function Toggle({
  label,
  help,
  on,
  onChange,
  disabled,
}: {
  label: string;
  help: ReactNode;
  on: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <div className={s.toggleRow}>
      <span className={s.toggleText}>
        <span className={s.fieldLabel}>{label}</span>
        <span className={s.fieldHelp}>{help}</span>
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label={label}
        className={s.switch}
        disabled={disabled}
        onClick={() => onChange(!on)}
        data-nav
      />
    </div>
  );
}

type Listening = SocialOverview['listening'];

function ProfileTab({
  profileId,
  profile,
  listening,
  telemetry,
}: {
  profileId: number;
  profile: OwnProfile | null;
  listening: Listening;
  telemetry: BaselinesTelemetry | null;
}) {
  // a deleted profile leaves an empty form
  const [round, setRound] = useState(0);
  return (
    <div className={s.stack} style={{ marginTop: '1.5rem' }}>
      <ProfileForm
        key={round}
        profileId={profileId}
        profile={profile}
        listening={listening}
        onDeleted={() => setRound((n) => n + 1)}
      />
      <TelemetryCard telemetry={telemetry} />
    </div>
  );
}

const TOP_PLAYS_HELP: Record<Listening, string> = {
  own: 'Your most played artists, albums and songs of the last 30 days and 6 months. It’s what a match is worked out from.',
  household:
    'Your most played artists, albums and songs of the last 30 days and 6 months. On this server they count in what profiles without a Last.fm or ListenBrainz of their own play too.',
  shared:
    'What you play is counted together with the rest of the house, so it isn’t sent as yours. Connect your own Last.fm or ListenBrainz in Settings to keep it apart.',
};

function ProfileForm({
  profileId,
  profile,
  listening,
  onDeleted,
}: {
  profileId: number;
  profile: OwnProfile | null;
  listening: Listening;
  onDeleted: () => void;
}) {
  const qc = useQueryClient();
  const [enabled, setEnabled] = useState(profile?.enabled ?? false);
  const [handle, setHandle] = useState(profile?.handle ?? '');
  const [displayName, setDisplayName] = useState(profile?.display_name ?? '');
  const [bio, setBio] = useState(profile?.bio ?? '');
  const [avatar, setAvatar] = useState(profile?.avatar_data_url ?? '');
  const [avatarColor, setAvatarColor] = useState(profile?.avatar_color ?? AVATAR_COLORS[5]);
  const [visibility, setVisibility] = useState<SocialVisibility>(
    profile?.visibility ?? 'code_only',
  );
  const [showNowPlaying, setShowNowPlaying] = useState(profile?.show_now_playing ?? false);
  const [showTopPlays, setShowTopPlays] = useState(profile?.show_top_plays ?? true);
  const [showPlaylists, setShowPlaylists] = useState(profile?.show_playlists ?? true);
  const friendCode = profile?.friend_code ?? '';
  const [feedback, setFeedback] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const save = useMutation({
    mutationFn: () =>
      saveSocialProfile({
        profile_id: profileId,
        enabled,
        handle: handle.trim().replace(/^@/, '').toLowerCase(),
        display_name: displayName.trim(),
        bio: bio.trim(),
        avatar_data_url: avatar,
        avatar_color: avatarColor,
        visibility,
        show_now_playing: showNowPlaying,
        show_top_plays: showTopPlays,
        show_playlists: showPlaylists,
      }),
    onSuccess: (r) => {
      setFeedback(
        r.sent
          ? { kind: 'ok', text: enabled ? 'Saved.' : 'Saved. Nothing is shared any more.' }
          : r.code === 'metasync_not_configured'
            ? {
                kind: 'ok',
                text: 'Saved for this house. MetaSync isn’t set up on this server, so nobody else sees it.',
              }
            : {
                kind: 'error',
                text: `Saved here, but not on MetaSync yet: ${r.message ?? 'it didn’t answer'}. SoulSync tries again once a day.`,
              },
      );
      void qc.invalidateQueries({ queryKey: ['player', 'social'] });
    },
    onError: async (e) =>
      setFeedback({
        kind: 'error',
        text: await refusalText(e, "Couldn't save your profile. Try again in a moment."),
      }),
  });

  const rotate = useMutation({
    mutationFn: () => rotateFriendCode(profileId),
    onSuccess: () => {
      setFeedback({ kind: 'ok', text: 'New friend code. The old one no longer finds you.' });
      void qc.invalidateQueries({ queryKey: ['player', 'social'] });
    },
    onError: async (e) =>
      setFeedback({ kind: 'error', text: await refusalText(e, "Couldn't change your code.") }),
  });

  const remove = useMutation({
    mutationFn: () => deleteSocialProfile(profileId),
    onSuccess: () => {
      notify('Your profile is deleted.');
      void qc.invalidateQueries({ queryKey: ['player', 'social'] }).then(onDeleted);
    },
    onError: async (e) =>
      setFeedback({ kind: 'error', text: await refusalText(e, "Couldn't delete your profile.") }),
  });

  const pickAvatar = async (file: File | undefined) => {
    if (!file) return;
    try {
      setAvatar(await avatarDataUrlFromFile(file));
      setFeedback(null);
    } catch (e) {
      setFeedback({ kind: 'error', text: e instanceof Error ? e.message : 'That picture failed.' });
    }
  };

  return (
    <form
      className={s.form}
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Toggle
        label="Show my profile"
        help="Off, nobody finds you and nothing is shared. Friends you have keep your name."
        on={enabled}
        onChange={setEnabled}
      />
      <div className={s.field}>
        <label className={s.fieldLabel} htmlFor="social-handle">
          @handle
        </label>
        <input
          id="social-handle"
          className={k.fieldInput}
          value={handle}
          onChange={(e) => setHandle(e.target.value)}
          placeholder="yourname"
          autoComplete="off"
        />
        <span className={s.fieldHelp}>
          3 to 24 lowercase letters or numbers. A dot, dash or underscore can go in between.
        </span>
      </div>
      <div className={s.field}>
        <label className={s.fieldLabel} htmlFor="social-name">
          Display name
        </label>
        <input
          id="social-name"
          className={k.fieldInput}
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
          maxLength={64}
        />
      </div>
      <div className={s.field}>
        <label className={s.fieldLabel} htmlFor="social-bio">
          Bio
        </label>
        <textarea
          id="social-bio"
          className={s.textarea}
          value={bio}
          onChange={(e) => setBio(e.target.value)}
          maxLength={280}
        />
      </div>

      <div className={s.field}>
        <span className={s.fieldLabel}>Picture</span>
        <span className={k.fieldRow}>
          <SocialAvatar
            card={{
              display_name: displayName || handle || '?',
              avatar_data_url: avatar,
              avatar_color: avatarColor,
            }}
            size={56}
          />
          <button type="button" className={k.btn} onClick={() => fileRef.current?.click()} data-nav>
            Choose a picture
          </button>
          {avatar ? (
            <button type="button" className={k.btn} onClick={() => setAvatar('')} data-nav>
              Remove picture
            </button>
          ) : null}
          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            hidden
            onChange={(e) => {
              void pickAvatar(e.target.files?.[0]);
              e.target.value = '';
            }}
          />
        </span>
        <span className={s.fieldHelp}>It’s cut to a square and made small.</span>
      </div>

      <div className={s.field}>
        <span className={s.fieldLabel}>Colour without a picture</span>
        <span className={s.swatches}>
          {AVATAR_COLORS.map((c) => (
            <button
              key={c}
              type="button"
              className={s.swatch}
              style={{ background: c }}
              aria-pressed={avatarColor === c}
              aria-label={`Avatar colour ${c}`}
              onClick={() => setAvatarColor(c)}
              data-nav
            />
          ))}
          <input
            type="color"
            value={/^#[0-9a-f]{6}$/i.test(avatarColor) ? avatarColor : '#0090ff'}
            onChange={(e) => setAvatarColor(e.target.value)}
            aria-label="Custom avatar colour"
          />
        </span>
      </div>

      <div className={s.field}>
        <label className={s.fieldLabel} htmlFor="social-visibility">
          Who can find this profile
        </label>
        <select
          id="social-visibility"
          className={s.select}
          value={visibility}
          onChange={(e) => setVisibility(e.target.value as SocialVisibility)}
        >
          <option value="public">Everybody: they can search for you and see your page</option>
          <option value="code_only">People with your friend code</option>
          <option value="friends_only">Only friends see your page</option>
        </select>
      </div>

      <Toggle
        label="Show what I'm playing"
        help="Live, as you play it here. A private session is never shown."
        on={showNowPlaying}
        onChange={setShowNowPlaying}
      />
      <Toggle
        label="Show what I play most"
        help={TOP_PLAYS_HELP[listening]}
        on={showTopPlays && listening !== 'shared'}
        disabled={listening === 'shared'}
        onChange={setShowTopPlays}
      />
      <Toggle
        label="Show my playlists"
        help="The ones you published to the catalog. Friends can follow them from your page."
        on={showPlaylists}
        onChange={setShowPlaylists}
      />

      {friendCode ? (
        <div className={s.field}>
          <span className={s.fieldLabel}>Your friend code</span>
          <span className={s.codeBox}>
            <span className={s.code}>{friendCode}</span>
            <button
              type="button"
              className={k.btn}
              onClick={() => rotate.mutate()}
              disabled={rotate.isPending}
              data-nav
            >
              New code
            </button>
          </span>
          <span className={s.fieldHelp}>
            A new code makes the old one useless. Your friends stay.
          </span>
        </div>
      ) : null}

      {feedback ? (
        <p
          className={s.feedback}
          data-kind={feedback.kind}
          role={feedback.kind === 'error' ? 'alert' : 'status'}
        >
          {feedback.text}
        </p>
      ) : null}

      <span className={k.fieldRow}>
        <button type="submit" className={k.btnPrimary} disabled={save.isPending} data-nav>
          {save.isPending ? 'Saving…' : 'Save profile'}
        </button>
        {profile?.enabled && profile.handle ? (
          <PlayerLink
            href={`/player/social/${encodeURIComponent(profile.handle)}`}
            className={k.btn}
            data-nav
          >
            See your page
          </PlayerLink>
        ) : null}
        {profile ? (
          confirmDelete ? (
            <>
              <button
                type="button"
                className={s.dangerBtn}
                onClick={() => remove.mutate()}
                disabled={remove.isPending}
                data-nav
              >
                Really delete it
              </button>
              <button
                type="button"
                className={k.btn}
                onClick={() => setConfirmDelete(false)}
                data-nav
              >
                Keep it
              </button>
            </>
          ) : (
            <button
              type="button"
              className={s.dangerBtn}
              onClick={() => setConfirmDelete(true)}
              data-nav
            >
              Delete profile
            </button>
          )
        ) : null}
      </span>
      {profile && confirmDelete ? (
        <span className={s.fieldHelp}>
          Your page and your friends are gone for good. Nobody else gets your @handle for 90 days.
        </span>
      ) : null}
    </form>
  );
}

/** you, next to everybody else: only shown once there's something to say */
function TelemetryCard({ telemetry }: { telemetry: BaselinesTelemetry | null }) {
  const lift = telemetry?.genre_lift ?? [];
  const rare = telemetry?.obscurity_percentile ?? null;
  if (!lift.length && rare === null) return null;
  return (
    <section>
      <div className={s.sectionHead}>
        <h2 className={k.sectionTitle}>You and everybody else</h2>
      </div>
      <div className={s.telemetryGrid}>
        {lift.length ? (
          <div className={s.card}>
            <span className={s.fieldLabel}>Genres you play more than most</span>
            <div>
              {lift.map((g) => (
                <div key={g.genre} className={s.liftRow}>
                  <span>{g.genre}</span>
                  <span className={s.liftValue}>{g.lift.toFixed(1)} times</span>
                </div>
              ))}
            </div>
          </div>
        ) : null}
        {rare !== null ? (
          <div className={s.card}>
            <span className={s.fieldLabel}>How far off the beaten track</span>
            <span className={s.bigStat}>{Math.round(rare)}%</span>
            <span className={s.note}>of artists are better known than the ones you play most.</span>
          </div>
        ) : null}
      </div>
    </section>
  );
}
