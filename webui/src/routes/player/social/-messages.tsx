/**
 * messages with your friends: who, and beside it what you wrote to each other.
 * on a small screen it's one or the other. in the player and on the manager's
 * Social page, with an address for every conversation.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';

import { refusalText } from '@/app/api-client';

import type { Conversations, Person } from './-messages.api';

import { GearIcon, PencilIcon } from '../-ui/icons';
import { Empty, PlayerLink, scrollParent, styles as k } from '../-ui/kit';
import { notify } from '../-ui/notice';
import { ConfirmSheet, Sheet } from '../-ui/sheet';
import { Conversation } from './-conversation';
import { conversationsQuery, saveMessageSettings } from './-messages.api';
import m from './-messages.module.css';
import { SocialAvatar } from './-social-ui';
import s from './-social.module.css';
import { whenOf } from './-talk';

const talkOf = (handle: string) => `/player/social/messages/${encodeURIComponent(handle)}`;

/** as high as the room that's left, so the box to write in is always on the screen */
function useRoom() {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const page = scrollParent(el);
    const fit = () => {
      const top = el.getBoundingClientRect().top - (page?.getBoundingClientRect().top ?? 0);
      const above = top + (page?.scrollTop ?? window.scrollY);
      const high = page?.clientHeight ?? window.innerHeight;
      // what the page keeps free under itself: the bar of what's playing, a phone's tabs
      let below = 0;
      for (let up = el.parentElement; up; up = up.parentElement) {
        below += Number.parseFloat(getComputedStyle(up).paddingBottom) || 0;
        if (up === page) break;
      }
      el.style.setProperty('--room', `${Math.floor(high - above - below)}px`);
    };
    fit();
    window.addEventListener('resize', fit);
    const watch = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(fit);
    if (page) watch?.observe(page);
    if (el.parentElement) watch?.observe(el.parentElement);
    return () => {
      window.removeEventListener('resize', fit);
      watch?.disconnect();
    };
  }, []);
  return ref;
}

function useSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: saveMessageSettings,
    onSuccess: (now) => {
      qc.setQueryData<Conversations>(
        conversationsQuery().queryKey,
        (old) => old && { ...old, ...now },
      );
      void qc.invalidateQueries({ queryKey: ['player', 'social'] });
    },
    onError: async (e) =>
      notify(await refusalText(e, "That didn't work. Try again in a moment."), 'error'),
  });
}

function Switch({
  label,
  help,
  on,
  busy,
  onChange,
}: {
  label: string;
  help: string;
  on: boolean;
  busy: boolean;
  onChange: (on: boolean) => void;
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
        className={s.switch}
        aria-checked={on}
        aria-label={label}
        disabled={busy}
        onClick={() => onChange(!on)}
        data-nav
      />
    </div>
  );
}

function SettingsSheet({ data, onClose }: { data: Conversations; onClose: () => void }) {
  const save = useSettings();
  const [asking, setAsking] = useState(false);
  const on = data.state !== 'off';
  return (
    <Sheet title="Messages" onClose={onClose} calm>
      <Switch
        label="Let friends write to you"
        help="Off, nobody can write to you and you can't write. What's here stays readable."
        on={on}
        busy={save.isPending}
        onChange={(next) => save.mutate({ on: next })}
      />
      <Switch
        label="Say when you've read something"
        help="Off, a friend only sees that it arrived."
        on={data.read_receipts}
        busy={save.isPending}
        onChange={(next) => save.mutate({ read_receipts: next })}
      />
      {on ? (
        <div className={s.toggleRow}>
          <span className={s.toggleText}>
            <span className={s.fieldLabel}>Make a new key</span>
            <span className={s.fieldHelp}>
              For when somebody may have got at your server. Your friends see that your safety code
              changed.
            </span>
          </span>
          <button
            type="button"
            className={k.btn}
            disabled={save.isPending}
            onClick={() => setAsking(true)}
            data-nav
          >
            New key
          </button>
        </div>
      ) : null}
      {asking ? (
        <ConfirmSheet
          title="Make a new key?"
          confirm="New key"
          busy={save.isPending}
          onConfirm={() =>
            save.mutate(
              { new_key: true },
              {
                onSuccess: () => notify('You have a new key.'),
                onSettled: () => setAsking(false),
              },
            )
          }
          onClose={() => setAsking(false)}
        >
          Everything you wrote and got stays. The safety code changes with every friend.
        </ConfirmSheet>
      ) : null}
    </Sheet>
  );
}

function NewMessage({ friends, onClose }: { friends: Person[]; onClose: () => void }) {
  return (
    <Sheet title="Write to a friend" onClose={onClose} calm>
      <ul className={m.people}>
        {friends.map((f) => (
          <li key={f.profile_id}>
            <PlayerLink href={talkOf(f.handle)} className={m.person} onClick={onClose} data-nav>
              <SocialAvatar card={f} size={40} />
              <span className={m.who}>
                <span className={m.name}>{f.display_name}</span>
                <span className={m.last}>{f.why_not ?? `@${f.handle}`}</span>
              </span>
            </PlayerLink>
          </li>
        ))}
      </ul>
    </Sheet>
  );
}

function People({ data, handle }: { data: Conversations; handle?: string }) {
  const [settings, setSettings] = useState(false);
  const [writing, setWriting] = useState(false);
  const canWrite = data.state === 'on' || data.state === 'waits';
  return (
    <aside className={m.side} aria-label="Conversations">
      <header className={m.sideHead}>
        <h2 className={k.sectionTitle}>Messages</h2>
        <span className={m.sideButtons}>
          {canWrite && data.friends.length ? (
            <button
              type="button"
              className={m.round}
              aria-label="Write to a friend"
              onClick={() => setWriting(true)}
              data-nav
            >
              <PencilIcon />
            </button>
          ) : null}
          <button
            type="button"
            className={m.round}
            aria-label="Message settings"
            onClick={() => setSettings(true)}
            data-nav
          >
            <GearIcon />
          </button>
        </span>
      </header>
      {data.words ? (
        <p className={m.sideNote} role="status">
          {data.words}
        </p>
      ) : null}
      {data.conversations.length ? (
        <ul className={m.people}>
          {data.conversations.map((c) => (
            <li key={c.profile_id}>
              <PlayerLink
                href={talkOf(c.handle)}
                className={m.person}
                aria-current={c.handle === handle ? 'page' : undefined}
                data-unread={c.unread > 0 || undefined}
                data-nav
              >
                <SocialAvatar card={c} size={44} />
                <span className={m.who}>
                  <span className={m.name}>{c.display_name}</span>
                  <span className={m.last}>
                    {c.last.mine ? 'You: ' : ''}
                    {c.last.kind === 'text' ? c.last.text : 'Something new'}
                  </span>
                </span>
                <span className={m.end}>
                  <span className={m.when}>{whenOf(c.last.at)}</span>
                  {c.unread ? (
                    <span className={m.unread} aria-label={`${c.unread} unread`}>
                      {c.unread > 99 ? '99+' : c.unread}
                    </span>
                  ) : null}
                </span>
              </PlayerLink>
            </li>
          ))}
        </ul>
      ) : data.friends.length ? (
        <>
          <p className={m.sideNote}>Nothing written yet. Pick a friend to start.</p>
          <ul className={m.people}>
            {data.friends.map((f) => (
              <li key={f.profile_id}>
                <PlayerLink
                  href={talkOf(f.handle)}
                  className={m.person}
                  aria-current={f.handle === handle ? 'page' : undefined}
                  data-nav
                >
                  <SocialAvatar card={f} size={44} />
                  <span className={m.who}>
                    <span className={m.name}>{f.display_name}</span>
                    <span className={m.last}>{f.why_not ?? `@${f.handle}`}</span>
                  </span>
                </PlayerLink>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className={m.sideNote}>You can write to the friends you have on other servers.</p>
      )}
      {settings ? <SettingsSheet data={data} onClose={() => setSettings(false)} /> : null}
      {writing ? <NewMessage friends={data.friends} onClose={() => setWriting(false)} /> : null}
    </aside>
  );
}

export function Messages({
  profileId,
  handle,
  onProfile,
}: {
  profileId: number;
  /** whose conversation is open */
  handle?: string;
  onProfile: () => void;
}) {
  const room = useRoom();
  const query = useQuery(conversationsQuery());
  const save = useSettings();
  const data = query.data;
  const unread = data?.unread;
  useEffect(() => {
    // the manager's menus have the same number (shell/social-badge.ts)
    if (unread !== undefined)
      window.dispatchEvent(new CustomEvent('ss:social-unread', { detail: unread }));
  }, [unread]);

  const nothing = !data?.conversations.length;
  return (
    <div ref={room} className={m.room} data-open={handle ? 'talk' : 'people'}>
      {!data ? (
        query.isLoading ? (
          <div className={`${k.skeleton} ${m.waiting}`} />
        ) : (
          <Empty title="Couldn't load your messages">
            The server didn't answer. Try again in a moment.
          </Empty>
        )
      ) : data.state === 'no_profile' ? (
        <Empty title="Make a profile to write to friends">
          <p>{data.words}</p>
          <button type="button" className={`${k.btnPrimary} ${m.act}`} onClick={onProfile} data-nav>
            Your profile
          </button>
        </Empty>
      ) : nothing && !handle && data.state === 'off' ? (
        <Empty title="Write to your friends">
          <p>
            Only you two can read it: every message is sealed on your server and opened on theirs.
            Nobody in between can look inside, MetaSync neither.
          </p>
          <button
            type="button"
            className={`${k.btnPrimary} ${m.act}`}
            disabled={save.isPending}
            onClick={() => save.mutate({ on: true })}
            data-nav
          >
            {save.isPending ? 'Turning on…' : 'Turn on messages'}
          </button>
        </Empty>
      ) : nothing && !handle && (data.state === 'no_metasync' || data.state === 'no_library') ? (
        <Empty title="Messages don't work on this server yet">{data.words}</Empty>
      ) : (
        <>
          <People data={data} handle={handle} />
          <div className={m.pane}>
            {handle ? (
              <Conversation key={handle} profileId={profileId} handle={handle} />
            ) : (
              <p className={m.pick}>Pick a conversation</p>
            )}
          </div>
        </>
      )}
    </div>
  );
}
