/**
 * one friend, and what you wrote to each other. it stays readable when the
 * friendship ends or messages are turned off, only writing stops then.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { HTTPError } from 'ky';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { refusalText } from '@/app/api-client';

import type { ChatMessage, Conversation as Talk } from './-messages.api';

import { BackIcon, MoreIcon, SendIcon } from '../-ui/icons';
import { Empty, PlayerLink, styles as k } from '../-ui/kit';
import { notify } from '../-ui/notice';
import { ConfirmSheet, Sheet } from '../-ui/sheet';
import {
  clearConversation,
  conversationKey,
  conversationQuery,
  newMessageId,
  olderMessages,
  readUpTo,
  sendAgain,
  sendMessage,
} from './-messages.api';
import m from './-messages.module.css';
import { Choices, useBlocking } from './-safety';
import { freshPresence, SocialAvatar, useNowTick } from './-social-ui';
import { socialOverviewQuery } from './-social.api';
import { dayName, linesOf, onlyEmoji, pieces, STATE_WORDS, timeOf, together } from './-talk';

/** what stood in the box when you looked at somebody else */
const drafts = new Map<string, string>();
const COUNT_FROM = 500;

function Text({ text }: { text: string }) {
  return (
    <>
      {pieces(text).map((p, i) =>
        p.href ? (
          <a key={i} href={p.href} target="_blank" rel="noopener noreferrer nofollow">
            {p.text}
          </a>
        ) : (
          p.text
        ),
      )}
    </>
  );
}

function Bubble({
  message,
  first,
  last,
  state,
  onAgain,
}: {
  message: ChatMessage;
  first: boolean;
  last: boolean;
  /** say how far it got: under your last one, and under every one that didn't go */
  state: boolean;
  onAgain: () => void;
}) {
  const big = message.kind === 'text' && onlyEmoji(message.text);
  const failed = message.state === 'failed';
  return (
    <li
      className={m.line}
      data-mine={message.mine || undefined}
      data-first={first || undefined}
      data-last={last || undefined}
    >
      <span className={m.said}>{message.mine ? 'You' : 'They'} wrote: </span>
      <div
        className={big ? m.emoji : m.bubble}
        data-waits={message.state === 'waiting' || undefined}
        data-failed={failed || undefined}
        title={timeOf(message.at)}
      >
        {message.kind === 'text' ? (
          <Text text={message.text} />
        ) : (
          <em>Something this SoulSync can't show yet. A newer version can.</em>
        )}
      </div>
      {last || state ? (
        <span className={m.under} data-failed={failed || undefined}>
          {state && message.state ? (
            <>
              {failed && message.why_not
                ? `${STATE_WORDS.failed}. ${message.why_not}`
                : STATE_WORDS[message.state]}
              {failed ? (
                <button type="button" className={m.again} onClick={onAgain} data-nav>
                  Try again
                </button>
              ) : (
                ' · '
              )}
            </>
          ) : null}
          {failed ? null : timeOf(message.at)}
        </span>
      ) : null}
    </li>
  );
}

function About({
  profileId,
  talk,
  messages,
  onClose,
  onClear,
}: {
  profileId: number;
  talk: Talk;
  /** what's on the screen, the oldest first */
  messages: ChatMessage[];
  onClose: () => void;
  onClear: () => void;
}) {
  const { display_name: name, handle } = talk.person;
  const { reachable } = useBlocking(profileId, handle);
  // the newest first: what somebody wants to report is rarely the first hello
  const words = messages.filter((x) => x.kind === 'text' && x.n < Number.MAX_SAFE_INTEGER);
  return (
    <Sheet title={name} subtitle="Only you two can read what you write here." onClose={onClose}>
      <div className={m.about}>
        {talk.safety_code ? (
          <section>
            <h3 className={m.aboutHead}>Your safety code with {name}</h3>
            <p className={m.code} translate="no">
              {talk.safety_code.split(' ').map((part, i) => (
                <span key={i}>{part}</span>
              ))}
            </p>
            <p className={m.small}>
              {name} sees the same digits in their SoulSync. If you compare them in person or on the
              phone and they match, nobody is in between.
            </p>
          </section>
        ) : null}
        <section>
          <h3 className={m.aboutHead}>Clear this conversation</h3>
          <p className={m.small}>
            It's deleted from your server only. {name} keeps their own copy, and nothing here can
            reach that one.
          </p>
          <button type="button" className={k.btn} onClick={onClear} data-nav>
            Clear my copy
          </button>
        </section>
        {reachable ? (
          <section>
            <h3 className={m.aboutHead}>Something isn&apos;t right</h3>
            <Choices
              profileId={profileId}
              handle={handle}
              about={
                words.length
                  ? { kind: 'messages', handle, messages: words.toReversed() }
                  : { kind: 'person', handle }
              }
            />
          </section>
        ) : null}
      </div>
    </Sheet>
  );
}

function Composer({
  handle,
  max,
  why,
  onSend,
}: {
  handle: string;
  max: number;
  /** nothing can be written, and why */
  why: string | null;
  onSend: (text: string) => Promise<string | null>;
}) {
  const [text, setText] = useState(() => drafts.get(handle) ?? '');
  const box = useRef<HTMLTextAreaElement>(null);
  // counted the way the server counts: an emoji is one, not two
  const length = Array.from(text.trim()).length;
  const over = length > max;
  useEffect(() => {
    if (text.trim()) drafts.set(handle, text);
    else drafts.delete(handle);
  }, [handle, text]);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);
  const send = async () => {
    if (!length || over || why) return;
    const said = text;
    setText('');
    box.current?.focus();
    const back = await onSend(said.trim());
    // it wasn't taken at all: what was written comes back, unless there's something new
    if (back !== null) setText((now) => now || back);
  };
  return (
    <form
      className={m.composer}
      onSubmit={(e) => {
        e.preventDefault();
        void send();
      }}
    >
      <textarea
        ref={box}
        className={m.write}
        rows={1}
        value={text}
        disabled={!!why}
        aria-label="Your message"
        placeholder={why ? '' : 'Write a message'}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          // a phone's enter is a new line, there's a button next to it
          const touch = window.matchMedia?.('(pointer: coarse)').matches;
          if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing || touch) return;
          e.preventDefault();
          void send();
        }}
      />
      {length > max - COUNT_FROM ? (
        <span className={m.count} data-over={over || undefined} role="status">
          {(max - length).toLocaleString()}
        </span>
      ) : null}
      <button
        type="submit"
        className={m.send}
        aria-label="Send"
        disabled={!length || over || !!why}
        data-nav
      >
        <SendIcon />
      </button>
    </form>
  );
}

export function Conversation({ profileId, handle }: { profileId: number; handle: string }) {
  const qc = useQueryClient();
  const query = useQuery(conversationQuery(handle));
  const talk = query.data;
  const friend = useQuery(socialOverviewQuery(profileId)).data?.friends.find(
    (f) => f.handle === handle,
  );
  useNowTick(30_000);
  const live = freshPresence(friend?.presence);

  const [older, setOlder] = useState<ChatMessage[]>([]);
  const [more, setMore] = useState<boolean | null>(null);
  const [sending, setSending] = useState<ChatMessage[]>([]);
  const [about, setAbout] = useState(false);
  const [clearing, setClearing] = useState(false);
  // what's on the screen stays there when the newest page moves on
  const seen = useRef<ChatMessage[]>([]);
  const messages = useMemo(() => {
    const kept = together(older, seen.current, talk?.messages ?? []);
    seen.current = kept;
    return together(
      kept,
      sending.filter((x) => !kept.some((y) => y.id === x.id)),
    );
  }, [older, talk, sending]);

  // the last one nobody answered for: the same words go again under the same
  // name, so it never arrives twice
  const unsure = useRef<{ text: string; id: string } | null>(null);
  const newFrom = useRef<number | null | undefined>(undefined);
  if (talk && newFrom.current === undefined)
    newFrom.current = talk.messages.find((x) => x.unread)?.n ?? null;

  // ── where it's scrolled to ─────────────────────────────────────────
  const scroller = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const grown = useRef(0);
  const newest = messages.at(-1)?.id;
  const oldest = messages[0]?.id;
  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && atEnd.current) el.scrollTop = el.scrollHeight;
  }, [newest, messages.length]);
  useLayoutEffect(() => {
    // older ones came in above: what you were reading stays where it is
    const el = scroller.current;
    if (el && grown.current) el.scrollTop += el.scrollHeight - grown.current;
    grown.current = 0;
  }, [oldest]);

  // ── read, once it's really in front of somebody ────────────────────
  const unread = messages.findLast((x) => x.unread)?.n ?? 0;
  const [visible, setVisible] = useState(() => document.visibilityState === 'visible');
  useEffect(() => {
    const look = () => setVisible(document.visibilityState === 'visible');
    document.addEventListener('visibilitychange', look);
    return () => document.removeEventListener('visibilitychange', look);
  }, []);
  useEffect(() => {
    if (!unread || !visible) return;
    readUpTo(handle, unread).then(
      () => void qc.invalidateQueries({ queryKey: ['player', 'social', 'messages'] }),
      () => {}, // asked again with the next look
    );
  }, [handle, unread, visible, qc]);

  if (query.isLoading) return <div className={`${k.skeleton} ${m.waiting}`} />;
  if (!talk)
    return (
      <Empty title="This conversation can't be opened">
        <p>{`@${handle} isn't one of your friends, or your server didn't answer.`}</p>
        <PlayerLink href="/player/social?tab=messages" className={`${k.btn} ${m.act}`} data-nav>
          All messages
        </PlayerLink>
      </Empty>
    );

  const { person } = talk;
  const canWrite = talk.state === 'on' || talk.state === 'waits';
  const why = canWrite ? person.why_not : (talk.words ?? 'Messages are off for you.');

  const put = (message: ChatMessage) =>
    qc.setQueryData<Talk>(conversationKey(handle), (old) =>
      old ? { ...old, messages: together(old.messages, [message]) } : old,
    );
  const send = async (text: string): Promise<string | null> => {
    const id = unsure.current?.text === text ? unsure.current.id : newMessageId();
    unsure.current = null;
    atEnd.current = true;
    setSending((all) => [
      ...all,
      {
        id,
        n: Number.MAX_SAFE_INTEGER,
        mine: true,
        kind: 'text',
        text,
        at: Date.now() / 1000,
        state: 'waiting',
        why_not: null,
      },
    ]);
    try {
      put((await sendMessage(handle, text, id)).message);
      return null;
    } catch (e) {
      const answered = e instanceof HTTPError;
      const words = await refusalText(e, "It couldn't be sent. Try again in a moment.");
      const now = await query.refetch();
      // no answer isn't a no: it may have got there
      if (now.data?.messages.some((x) => x.id === id)) return null;
      if (!answered) unsure.current = { text, id };
      notify(words, 'error');
      return text;
    } finally {
      setSending((all) => all.filter((x) => x.id !== id));
      void qc.invalidateQueries({ queryKey: ['player', 'social', 'messages', 'all'] });
    }
  };
  const again = async (id: string) => {
    try {
      put((await sendAgain(id)).message);
    } catch (e) {
      notify(await refusalText(e, "It couldn't be sent. Try again in a moment."), 'error');
    }
  };
  const load = async () => {
    const first = messages[0]?.n;
    if (!first) return;
    try {
      const page = await olderMessages(handle, first);
      grown.current = scroller.current?.scrollHeight ?? 0;
      atEnd.current = false;
      setOlder((had) => together(page.messages, had));
      setMore(page.more);
    } catch {
      notify("The earlier ones couldn't be loaded. Try again in a moment.", 'error');
    }
  };
  const clear = async () => {
    try {
      await clearConversation(handle);
      seen.current = [];
      setOlder([]);
      setMore(false);
      qc.setQueryData<Talk>(conversationKey(handle), (old) => old && { ...old, messages: [] });
      void qc.invalidateQueries({ queryKey: ['player', 'social', 'messages'] });
      setClearing(false);
      setAbout(false);
    } catch (e) {
      notify(await refusalText(e, "It couldn't be cleared. Try again in a moment."), 'error');
    }
  };

  const lastMine = messages.findLast((x) => x.mine)?.id;
  const showsMore = more ?? talk.more;
  return (
    <section className={m.talk} aria-label={`Messages with ${person.display_name}`}>
      <header className={m.head}>
        <PlayerLink
          href="/player/social?tab=messages"
          className={`${m.round} ${m.back}`}
          aria-label="All messages"
          data-nav
        >
          <BackIcon />
        </PlayerLink>
        <PlayerLink
          href={`/player/social/${encodeURIComponent(person.handle)}`}
          className={m.whoLink}
          data-nav
        >
          <SocialAvatar card={person} size={42} />
          <span className={m.who}>
            <span className={m.name}>{person.display_name}</span>
            <span className={m.now} data-live={!!live || undefined}>
              {live
                ? `${live.paused ? 'Paused' : 'Listening to'} ${live.track_title}${
                    live.artist_name ? ` · ${live.artist_name}` : ''
                  }`
                : `@${person.handle}`}
            </span>
          </span>
        </PlayerLink>
        <button
          type="button"
          className={m.round}
          aria-label="About this conversation"
          onClick={() => setAbout(true)}
          data-nav
        >
          <MoreIcon />
        </button>
      </header>
      <div
        className={m.scroller}
        ref={scroller}
        onScroll={(e) => {
          const el = e.currentTarget;
          atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}
        tabIndex={0}
        role="log"
        aria-label="Messages"
      >
        {showsMore ? (
          <button
            type="button"
            className={`${k.btn} ${m.more}`}
            onClick={() => void load()}
            data-nav
          >
            Earlier messages
          </button>
        ) : null}
        {messages.length ? (
          <ol className={m.lines}>
            {linesOf(messages, newFrom.current, talk.key_changed_at).map((line) =>
              line.kind === 'message' ? (
                <Bubble
                  key={line.key}
                  message={line.message}
                  first={line.first}
                  last={line.last}
                  state={
                    line.message.id === lastMine ||
                    line.message.state === 'failed' ||
                    line.message.state === 'gone'
                  }
                  onAgain={() => void again(line.message.id)}
                />
              ) : (
                <li key={line.key} className={m.mark} data-kind={line.kind}>
                  {line.kind === 'day'
                    ? dayName(line.at)
                    : line.kind === 'new'
                      ? 'New'
                      : `${person.display_name}'s safety code changed ${dayName(line.at).toLowerCase()}. They made a new one, or moved to a new server.`}
                </li>
              ),
            )}
          </ol>
        ) : (
          <div className={m.start}>
            <SocialAvatar card={person} size={72} />
            <p className={m.startName}>{person.display_name}</p>
            <p className={m.small}>
              Only you two can read what you write here. It's sealed before it leaves your server.
            </p>
          </div>
        )}
      </div>
      {why || talk.state === 'waits' ? (
        <p className={m.banner} role="status">
          {why ?? talk.words}
        </p>
      ) : null}
      <Composer key={handle} handle={handle} max={talk.text_max} why={why} onSend={send} />
      {about ? (
        <About
          profileId={profileId}
          talk={talk}
          messages={messages}
          onClose={() => setAbout(false)}
          onClear={() => setClearing(true)}
        />
      ) : null}
      {clearing ? (
        <ConfirmSheet
          title="Clear this conversation?"
          confirm="Clear my copy"
          danger
          onConfirm={() => void clear()}
          onClose={() => setClearing(false)}
        >
          {`It's gone from your server for good. ${person.display_name} still has their copy.`}
        </ConfirmSheet>
      ) : null}
    </section>
  );
}
