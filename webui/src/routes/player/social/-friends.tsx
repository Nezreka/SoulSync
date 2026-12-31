/**
 * your friends: who asked, who they are, everybody in this house, and finding
 * somebody new. in the player (index.tsx) and on the manager's Social page.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState, type ReactNode } from 'react';

import { refusalText } from '@/app/api-client';
import { putOnClipboard } from '@/platform/copy-text';

import type { PendingCard, SocialOverview } from './-social.types';

import { useDebounced } from '../-lib/use-debounced';
import { Empty, PlayerLink, styles as k } from '../-ui/kit';
import { notify } from '../-ui/notice';
import { FriendCardView, SocialAvatar } from './-social-ui';
import { removeFriend, requestFriend, respondFriend, socialSearchQuery } from './-social.api';
import s from './-social.module.css';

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

export function FriendsTab({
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
    <div className={s.sides}>
      <div className={s.stack}>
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
        {data.friends.length ? (
          <section className={s.grid}>
            {data.friends.map((f) => (
              <FriendCardView key={f.profile_id} friend={f} write />
            ))}
          </section>
        ) : !data.configured ? (
          <Empty title="Friends on other servers need MetaSync">
            An admin can connect it in Settings, under Connections. Everybody in this house with a
            profile shows up here without it.
          </Empty>
        ) : !on ? (
          <Empty title="Make a profile to have friends here">
            You pick a name and what it shows. Then people on other SoulSync servers can find you,
            and you them.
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
      <div className={s.stack}>
        {on && data.profile ? (
          <section>
            <div className={s.sectionHead}>
              <h2 className={k.sectionTitle}>You</h2>
            </div>
            <FriendCardView
              friend={{
                ...data.profile,
                source: 'you',
                presence: null,
                taste_match: null,
                stats_snapshot: null,
              }}
            />
          </section>
        ) : null}
        {on && data.configured ? (
          <FindFriends profileId={profileId} myCode={data.profile?.friend_code ?? ''} run={run} />
        ) : null}
      </div>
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
                {card.you ? (
                  <span className={s.actions}>
                    <span className={s.note}>This is you</span>
                    <PlayerLink
                      href={`/player/social/${encodeURIComponent(card.handle)}`}
                      className={k.btn}
                      data-nav
                    >
                      See your page
                    </PlayerLink>
                  </span>
                ) : (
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
                )}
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
