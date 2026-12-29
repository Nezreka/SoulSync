/**
 * /player/social — MetaSync Social (§7.3): Friends & Live (household and
 * cross-server friends, live Now Playing, requests, Find Friends) and
 * My Profile (your @handle, avatar, visibility, and the Genre Lift &
 * Obscurity telemetry card). everything here is opt-in: nothing is shared
 * until the profile is enabled and saved.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useRouteContext } from '@tanstack/react-router';
import { useRef, useState, type ReactNode } from 'react';

import { refusalText } from '@/app/api-client';

import type {
  BaselinesTelemetry,
  FriendCard,
  OwnProfile,
  PendingCard,
  SocialOverview,
  SocialVisibility,
} from './-social.types';

import { Empty, PageTitle, Tabs, styles as k } from '../-ui/kit';
import { avatarDataUrlFromFile } from './-social-avatar';
import { FriendCardView, SocialAvatar } from './-social-ui';
import {
  cancelFriendRequest,
  deleteSocialProfile,
  requestFriend,
  respondFriend,
  rotateFriendCode,
  saveSocialProfile,
  socialOverviewQuery,
  socialSearchQuery,
} from './-social.api';
import s from './-social.module.css';

export const Route = createFileRoute('/player/social/')({
  component: SocialPage,
});

type Tab = 'friends' | 'profile';

function useSocialActions() {
  const qc = useQueryClient();
  const refresh = () => void qc.invalidateQueries({ queryKey: ['player', 'social'] });
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try {
      await fn();
      refresh();
    } catch (e) {
      setError(await refusalText(e, 'Something went wrong. Try again in a moment.'));
    }
  };
  return { run, error };
}

function SocialPage() {
  const { shell } = useRouteContext({ from: '/player' });
  const profileId = shell.profile?.profileId ?? 0;
  const [tab, setTab] = useState<Tab>('friends');
  const overview = useQuery(socialOverviewQuery(profileId));
  return (
    <>
      <PageTitle>Friends</PageTitle>
      <Tabs
        value={tab}
        onChange={setTab}
        label="Social"
        options={[
          { value: 'friends', label: 'Friends & Live' },
          { value: 'profile', label: 'My Profile' },
        ]}
      />
      {overview.isLoading ? (
        <div className={k.skeleton} style={{ height: '40vh', marginTop: '1.5rem' }} />
      ) : overview.isError ? (
        <Empty title="Couldn't load your friends">
          The social side of the server didn't answer. Try again in a moment.
        </Empty>
      ) : overview.data ? (
        tab === 'friends' ? (
          <FriendsTab profileId={profileId} data={overview.data} />
        ) : (
          <ProfileTab
            profileId={profileId}
            profile={overview.data.profile}
            telemetry={overview.data.baselines_telemetry}
          />
        )
      ) : null}
    </>
  );
}

// ── Friends & Live ─────────────────────────────────────────────────────

function PendingRow({ card, children }: { card: PendingCard; children: ReactNode }) {
  return (
    <div className={s.row}>
      <SocialAvatar card={card.profile} size={38} />
      <span className={s.rowText}>
        <span className={s.name}>{card.profile.display_name}</span>
        <span className={s.handle}>@{card.profile.handle}</span>
      </span>
      <span className={s.actions}>{children}</span>
    </div>
  );
}

function FriendsTab({ profileId, data }: { profileId: number; data: SocialOverview }) {
  const { run, error } = useSocialActions();
  return (
    <div className={s.stack} style={{ marginTop: '1.5rem' }}>
      {error ? (
        <p className={s.feedback} data-kind="error" role="alert">
          {error}
        </p>
      ) : null}

      <section>
        <div className={s.sectionHead}>
          <h2 className={k.sectionTitle}>Friends</h2>
        </div>
        {data.friends.length ? (
          <div className={s.grid}>
            {data.friends.map((f) => (
              <FriendCardView key={f.profile_id} friend={f} />
            ))}
          </div>
        ) : (
          <Empty title="No friends yet">
            Find friends below by their @handle or friend code. Friends on other SoulSync servers
            show up here with what they're playing, when they choose to share it.
          </Empty>
        )}
      </section>

      {data.household.length ? (
        <section>
          <div className={s.sectionHead}>
            <h2 className={k.sectionTitle}>In this house</h2>
          </div>
          <div className={s.grid}>
            {data.household.map((f: FriendCard) => (
              <div key={f.profile_id} className={s.card}>
                <FriendCardView friend={f} />
                <span className={s.tag}>Household — same server</span>
              </div>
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
                  onClick={() => void run(() => cancelFriendRequest(profileId, card.friendship_id))}
                  data-nav
                >
                  Cancel
                </button>
              </PendingRow>
            ))}
          </div>
        </section>
      ) : null}

      <FindFriends profileId={profileId} myCode={data.profile?.friend_code ?? ''} run={run} />
    </div>
  );
}

function FindFriends({
  profileId,
  myCode,
  run,
}: {
  profileId: number;
  myCode: string;
  run: (fn: () => Promise<unknown>) => Promise<void>;
}) {
  const [q, setQ] = useState('');
  const [code, setCode] = useState('');
  const [copied, setCopied] = useState(false);
  const results = useQuery(socialSearchQuery(q, profileId));
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(myCode);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };
  return (
    <section>
      <div className={s.sectionHead}>
        <h2 className={k.sectionTitle}>Find friends</h2>
      </div>
      <div className={s.stack}>
        <div className={s.field}>
          <label className={s.fieldLabel} htmlFor="social-search">
            Search by @handle
          </label>
          <input
            id="social-search"
            className={k.fieldInput}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="someone's @handle or name"
            autoComplete="off"
          />
        </div>
        {q.trim().length >= 2 && results.data?.length ? (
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
                    void run(() => requestFriend(profileId, { target_handle: card.handle }))
                  }
                  data-nav
                >
                  Send request
                </button>
              </div>
            ))}
          </div>
        ) : q.trim().length >= 2 && !results.isLoading && results.data ? (
          <p className={s.note}>Nobody public matches that yet. A friend code finds anyone.</p>
        ) : null}

        <form
          className={s.field}
          onSubmit={(e) => {
            e.preventDefault();
            if (code.trim()) void run(() => requestFriend(profileId, { target_code: code.trim() }));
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
                Anyone with this code can find you and send a request, whatever your visibility.
              </span>
            </span>
          </div>
        ) : (
          <p className={s.note}>
            Your friend code appears once your profile is enabled and saved, under My Profile.
          </p>
        )}
      </div>
    </section>
  );
}

// ── My Profile ─────────────────────────────────────────────────────────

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
}: {
  label: string;
  help: string;
  on: boolean;
  onChange: (next: boolean) => void;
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
        onClick={() => onChange(!on)}
        data-nav
      />
    </div>
  );
}

function ProfileTab({
  profileId,
  profile,
  telemetry,
}: {
  profileId: number;
  profile: OwnProfile | null;
  telemetry: BaselinesTelemetry | null;
}) {
  return (
    <div className={s.stack} style={{ marginTop: '1.5rem' }}>
      <ProfileForm
        key={profile ? `${profile.profile_id}:${profile.handle}` : 'new'}
        profileId={profileId}
        profile={profile}
      />
      <TelemetryCard telemetry={telemetry} profile={profile} />
    </div>
  );
}

function ProfileForm({ profileId, profile }: { profileId: number; profile: OwnProfile | null }) {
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
  const [friendCode, setFriendCode] = useState(profile?.friend_code ?? '');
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
    onSuccess: () => {
      setFeedback({ kind: 'ok', text: 'Saved. Your profile is as you left it here.' });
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
    onSuccess: (r) => {
      setFriendCode(r.friend_code);
      setFeedback({ kind: 'ok', text: 'New friend code. The old one no longer finds you.' });
      void qc.invalidateQueries({ queryKey: ['player', 'social'] });
    },
    onError: async (e) =>
      setFeedback({ kind: 'error', text: await refusalText(e, "Couldn't rotate your code.") }),
  });

  const remove = useMutation({
    mutationFn: () => deleteSocialProfile(profileId),
    onSuccess: () => {
      setFeedback({ kind: 'ok', text: 'Profile deleted.' });
      void qc.invalidateQueries({ queryKey: ['player', 'social'] });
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
        label="Social profile on"
        help="Off means no profile, no presence, nothing shared. You can turn it off any time."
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
        <span className={s.fieldHelp}>Lowercase letters, numbers, . _ - — 3 to 24 characters.</span>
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
        <span className={s.fieldLabel}>Avatar</span>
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
        <span className={s.fieldHelp}>
          Cropped to a square and shrunk to fit the 24 KB profile limit, as WebP.
        </span>
      </div>

      <div className={s.field}>
        <span className={s.fieldLabel}>Avatar colour (when there's no picture)</span>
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
          <option value="public">Public — anyone can find it by @handle</option>
          <option value="code_only">Friend code only — the code finds you, search doesn't</option>
          <option value="friends_only">
            Friends only — invisible until you're already friends
          </option>
        </select>
      </div>

      <Toggle
        label="Share Now Playing"
        help="Explicit opt-in: friends can see what you're playing, live. Off by default, and nothing is ever sent while it's off."
        on={showNowPlaying}
        onChange={setShowNowPlaying}
      />
      <Toggle
        label="Share top plays"
        help="Your 30-day and 6-month top artists, albums and songs — what Taste Match is made from."
        on={showTopPlays}
        onChange={setShowTopPlays}
      />
      <Toggle
        label="Share playlists"
        help="Your public playlists show on your profile for friends to follow or mirror."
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
              Rotate code
            </button>
          </span>
          <span className={s.fieldHelp}>
            Rotating gives you a new code and retires the old one. Friendships don't change.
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
          Deleting removes the profile, its presence and its friendships everywhere. Your @handle is
          held for you for 90 days.
        </span>
      ) : null}
    </form>
  );
}

function TelemetryCard({
  telemetry,
  profile,
}: {
  telemetry: BaselinesTelemetry | null;
  profile: OwnProfile | null;
}) {
  const lift = telemetry?.genre_lift ?? [];
  const percentile = telemetry?.obscurity?.percentile ?? telemetry?.obscurity_percentile;
  const score =
    telemetry?.obscurity?.score ??
    telemetry?.obscurity_score ??
    profile?.stats_snapshot?.obscurity_score;
  if (!lift.length && percentile === undefined && score === undefined) {
    return (
      <section>
        <div className={s.sectionHead}>
          <h2 className={k.sectionTitle}>Genre Lift & Obscurity</h2>
        </div>
        <Empty title="Nothing to compare yet">
          Once your top plays are built and the network baselines are in, this card shows the genres
          you lean into harder than everyone else, and how deep your taste runs.
        </Empty>
      </section>
    );
  }
  return (
    <section>
      <div className={s.sectionHead}>
        <h2 className={k.sectionTitle}>Genre Lift & Obscurity</h2>
        {telemetry?.week ? <span className={s.note}>Baselines: {telemetry.week}</span> : null}
      </div>
      <div className={s.telemetryGrid}>
        <div className={s.card}>
          <span className={s.fieldLabel}>Genres you lean into</span>
          {lift.length ? (
            <div>
              {lift.map((g) => (
                <div key={g.genre} className={s.liftRow}>
                  <span>{g.genre}</span>
                  <span className={s.liftValue}>
                    {g.lift.toFixed(1)}×
                    {g.plays ? <span className={s.playsLine}> · {g.plays} plays</span> : null}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <span className={s.note}>No genre clears 1.5× the baseline yet.</span>
          )}
        </div>
        <div className={s.card}>
          <span className={s.fieldLabel}>Obscurity</span>
          {percentile !== undefined ? (
            <>
              <span className={s.bigStat}>{Math.round(percentile)}th</span>
              <span className={s.note}>
                percentile — your top artists run deeper than that share of listeners.
              </span>
            </>
          ) : score !== undefined ? (
            <>
              <span className={s.bigStat}>{Math.round(score)}</span>
              <span className={s.note}>obscurity score out of 100, against the baselines.</span>
            </>
          ) : (
            <span className={s.note}>Not enough top plays to place you yet.</span>
          )}
          {telemetry?.obscurity?.label ? (
            <span className={s.tag}>{telemetry.obscurity.label}</span>
          ) : null}
        </div>
      </div>
    </section>
  );
}
