import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { dateLocale, t as i18nT, useTranslation } from '@/i18n';

import type { ChatLinkPreview } from '../-chat.api';
import type { ChatMessage } from '../-chat.types';

import { devTitle, isDev, isLeadDev } from '../-chat.devs';
import {
  displayText,
  editsLeft,
  fmtTime,
  isSelf,
  mentionsMe,
  msgKey,
  nameHue,
  shortKey,
  withPendingReactions,
  type ListItem,
} from '../-chat.logic';
import { hideKey } from '../-chat.protocol';
import { avatarAllowed } from '../-chat.settings';
import { handleCardClick, isFileMessage, messageCardHtml } from './chat-cards';
import { LinkPreviews } from './chat-link-preview';
import styles from './chat-page.module.css';
import { ChatText } from './chat-text';

/** a shared file draws as chat.js's card; anything else as text */
function Body({ m, text, selfName }: { m: ChatMessage; text: string; selfName: string }) {
  const card = messageCardHtml(m);
  if (card !== null) {
    // eslint-disable-next-line react/no-danger -- chat.js's escaped card builder
    return <div dangerouslySetInnerHTML={{ __html: card }} />;
  }
  return <ChatText text={text} rich={!!m.rich} selfName={selfName} />;
}

/** how close to the bottom still counts as "reading the newest" */
export const BOTTOM_SLACK_PX = 48;
/** how close to the top starts loading older messages */
export const TOP_LOAD_PX = 80;
export const QUICK_REACTS = ['❤️', '🔥', '😂'] as const;
export const MORE_REACTS = [
  '👍',
  '👎',
  '😮',
  '😢',
  '🎉',
  '👀',
  '💯',
  '🙏',
  '🤘',
  '🎵',
  '✅',
  '❓',
] as const;

export interface LineCaps {
  isRoom: boolean;
  canSend: boolean;
  selfName: string;
  /** threads can start here (the SoulSync room, not inside a thread) */
  canThread: boolean;
  /** we're a moderator (chat-protocol.js isModerator): pin and hide */
  isMod?: boolean;
  /** author|timestamp of messages a moderator hid for the room */
  hidden?: Readonly<Record<string, true>>;
  /** hidden messages this reader chose to see anyway */
  revealed?: ReadonlySet<string>;
  /** how link previews are fetched (tests pass a fake) */
  previewFetcher?: (url: string) => Promise<ChatLinkPreview | null>;
}

export interface LineHandlers {
  onReply: (m: ChatMessage, text: string) => void;
  onEdit: (m: ChatMessage, text: string) => void;
  onReact: (m: ChatMessage, emoji: string) => void;
  onThread: (m: ChatMessage) => void;
  onRetry: (m: ChatMessage) => void;
  onDiscard: (m: ChatMessage) => void;
  onUser: (name: string) => void;
  onJumpReply: (u: string, x: string) => void;
  onPin?: (m: ChatMessage, text: string) => void;
  onHide?: (m: ChatMessage) => void;
  onUnhide?: (m: ChatMessage) => void;
  onReveal?: (key: string) => void;
  /** "I have it" on someone's wanted card */
  onHaveWanted?: (user: string, title: string, artist: string) => void;
  /** the share button on someone's wanted card: offer it from our library */
  onShareWanted?: (card: import('../-chat.share').WantedCardInfo) => void;
}

/** chat.js's dev tag: a check and LEAD DEV or DEV, nothing for everyone else */
export function DevBadge({ name, mod }: { name: string; mod?: 'inline' | 'lg' }) {
  if (!isDev(name)) return null;
  return (
    <span
      className={`chat-dev-badge${mod ? ` chat-dev-badge--${mod}` : ''}`}
      title={devTitle(name)}
    >
      <span className="chat-dev-badge-check">✔</span>{' '}
      {isLeadDev(name)
        ? i18nT('chat.messages.devLead', { defaultValue: 'LEAD DEV' })
        : i18nT('chat.messages.dev', { defaultValue: 'DEV' })}
    </span>
  );
}

export function Avatar({
  user,
  av,
  className = '',
}: {
  user: string;
  av?: number;
  className?: string;
}) {
  // a reserved face (the creator's) only on its owner: a forged one is initials
  if (av && av > 0 && avatarAllowed(av, user)) {
    return (
      <span className={`chat-avatar chat-avatar--img ${className}`.trim()} aria-hidden="true">
        <img src={`/static/avatar/${av}.png`} alt="" loading="lazy" />
      </span>
    );
  }
  return (
    <span
      className={`chat-avatar ${className}`.trim()}
      style={{ background: `hsl(${nameHue(user)},52%,40%)` }}
      aria-hidden="true"
    >
      {(user || '?').charAt(0).toUpperCase()}
    </span>
  );
}

const Line = memo(function Line({
  m,
  edits,
  pending,
  caps,
  h,
}: {
  m: ChatMessage;
  edits: Map<string, string[]>;
  pending: ReadonlySet<string>;
  caps: LineCaps;
  h: LineHandlers;
}) {
  const { t } = useTranslation();
  const [picker, setPicker] = useState(false);
  const self = isSelf(m) || (!!caps.selfName && m.username === caps.selfName);
  const text = displayText(m, edits);
  const versions = m._editOrphan ? null : edits.get(shortKey(m));
  const mentioned = !self && caps.isRoom && mentionsMe(text, caps.selfName);
  const reactions = withPendingReactions(m, pending, caps.selfName);
  const live = !m._pending && !m._failed;
  const canAct = caps.isRoom && caps.canSend && live;
  const canEdit =
    canAct &&
    self &&
    !!m.rich &&
    !m.ed &&
    !m._editOrphan &&
    !(m.file && m.file.n) &&
    editsLeft(m, edits) > 0;

  // a moderator hid this for the room: a stub, click to view anyway
  const hk = hideKey(m.username, m.timestamp);
  if (caps.isRoom && caps.hidden?.[hk] && !caps.revealed?.has(hk)) {
    return (
      <div
        className="chat-line chat-line--hidden"
        role="button"
        tabIndex={0}
        title={t('chat.messages.hiddenRevealTitle', { defaultValue: 'Click to view anyway' })}
        data-key={msgKey(m)}
        onClick={(e) => {
          if (!(e.target as HTMLElement).closest('button')) h.onReveal?.(hk);
        }}
        onKeyDown={(e) => e.key === 'Enter' && h.onReveal?.(hk)}
      >
        🚫{' '}
        <span>
          {t('chat.messages.hiddenFrom', { defaultValue: 'Message from' })} <b>{m.username}</b>{' '}
          {t('chat.messages.hiddenByMod', { defaultValue: 'hidden by a moderator' })}
        </span>
        {caps.isMod && caps.canSend ? (
          <>
            {' '}
            <button type="button" className="chat-line-reply" onClick={() => h.onUnhide?.(m)}>
              {t('chat.messages.unhide', { defaultValue: 'unhide' })}
            </button>
          </>
        ) : null}
      </div>
    );
  }

  return (
    <div
      className={`chat-line${mentioned ? ' chat-line--me' : ''}${m._pending ? ` ${styles.pending}` : ''}${m._failed ? ` ${styles.failed}` : ''}`}
      title={
        m.timestamp
          ? new Date(String(m.timestamp).replace(' ', 'T')).toLocaleString(dateLocale())
          : undefined
      }
      data-key={m._cid ?? msgKey(m)}
    >
      {m.reply?.u ? (
        // a block like chat.js's (its stylesheet expects a div), still a
        // keyboard-reachable button
        <div
          role="button"
          tabIndex={0}
          className="chat-reply-ref"
          title={t('chat.messages.jumpToMessage', { defaultValue: 'Jump to the message' })}
          onClick={() => h.onJumpReply(m.reply!.u, m.reply!.x ?? '')}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              h.onJumpReply(m.reply!.u, m.reply!.x ?? '');
            }
          }}
        >
          ↩ <b>{m.reply.u}</b> <span>{m.reply.x ?? ''}</span>
        </div>
      ) : null}
      {m._editOrphan ? (
        <span
          className="chat-line-editnote"
          title={t('chat.messages.editOrphanTitle', {
            defaultValue: "An edit of an earlier message that isn't loaded here",
          })}
        >
          ✏{' '}
        </span>
      ) : null}
      <Body m={m} text={text} selfName={caps.selfName} />
      {live && !isFileMessage(m) && !m.np && !m.want && !m.overlay ? (
        <LinkPreviews text={text} fetcher={caps.previewFetcher} />
      ) : null}
      {versions && versions.length ? (
        <span
          className="chat-line-edited"
          title={[String(m.message ?? ''), ...versions.slice(0, -1)]
            .map((v, i) =>
              i === 0
                ? t('chat.messages.original', { defaultValue: 'original: {{text}}', text: v })
                : t('chat.messages.editN', { defaultValue: 'edit {{n}}: {{text}}', n: i, text: v }),
            )
            .join('\n')}
        >
          {t('chat.messages.edited', { defaultValue: '(edited)' })}
        </span>
      ) : null}
      {m._pending ? (
        <span className={styles.lineState}>
          {t('chat.messages.sending', { defaultValue: 'sending…' })}
        </span>
      ) : null}
      {m._failed ? (
        <span className={`${styles.lineState} ${styles.lineStateFailed}`} role="alert">
          {t('chat.messages.notSent', { defaultValue: 'not sent ({{error}})', error: m._failed })}{' '}
          <button type="button" className="chat-line-reply" onClick={() => h.onRetry(m)}>
            {t('chat.messages.retry', { defaultValue: 'send again' })}
          </button>
          <button type="button" className="chat-line-reply" onClick={() => h.onDiscard(m)}>
            {t('chat.messages.discard', { defaultValue: 'discard' })}
          </button>
        </span>
      ) : null}
      {live ? (
        <span className="chat-line-acts chat-msg-hover-bar">
          {canEdit ? (
            <button
              type="button"
              className="chat-line-reply"
              title={
                editsLeft(m, edits) === 1
                  ? t('chat.messages.editOneLeft', { defaultValue: 'Edit (1 edit left)' })
                  : t('chat.messages.edit', { defaultValue: 'Edit' })
              }
              aria-label={t('chat.messages.edit', { defaultValue: 'Edit' })}
              onClick={() => h.onEdit(m, text)}
            >
              ✏
            </button>
          ) : null}
          {canAct && !self
            ? QUICK_REACTS.map((e) => (
                <button
                  key={e}
                  type="button"
                  className="chat-line-reply chat-quick-react-btn"
                  title={t('chat.messages.reactWith', {
                    defaultValue: 'React with {{emoji}}',
                    emoji: e,
                  })}
                  aria-label={t('chat.messages.reactWith', {
                    defaultValue: 'React with {{emoji}}',
                    emoji: e,
                  })}
                  onClick={() => h.onReact(m, e)}
                >
                  {e}
                </button>
              ))
            : null}
          {canAct && !self ? (
            <button
              type="button"
              className="chat-line-reply"
              title={t('chat.messages.addReaction', { defaultValue: 'Add reaction' })}
              aria-label={t('chat.messages.addReaction', { defaultValue: 'Add reaction' })}
              aria-expanded={picker}
              onClick={() => setPicker((v) => !v)}
            >
              🙂+
            </button>
          ) : null}
          {canAct && !self ? (
            <button
              type="button"
              className="chat-line-reply"
              title={t('chat.messages.reply', { defaultValue: 'Reply' })}
              aria-label={t('chat.messages.reply', { defaultValue: 'Reply' })}
              onClick={() => h.onReply(m, text)}
            >
              ↩
            </button>
          ) : null}
          <button
            type="button"
            className="chat-line-reply"
            title={t('chat.messages.copy', { defaultValue: 'Copy text' })}
            aria-label={t('chat.messages.copy', { defaultValue: 'Copy text' })}
            onClick={() => void navigator.clipboard?.writeText(text).catch(() => undefined)}
          >
            ⧉
          </button>
          {canAct && caps.canThread ? (
            <button
              type="button"
              className="chat-line-reply"
              title={t('chat.messages.threadTitle', {
                defaultValue: 'Start a thread on this message',
              })}
              aria-label={t('chat.messages.threadAria', { defaultValue: 'Start a thread' })}
              onClick={() => h.onThread(m)}
            >
              🧵
            </button>
          ) : null}
          {canAct && caps.isMod ? (
            <>
              <button
                type="button"
                className="chat-line-reply"
                title={t('chat.messages.pin', { defaultValue: 'Pin to the room board' })}
                aria-label={t('chat.messages.pin', { defaultValue: 'Pin to the room board' })}
                onClick={() => h.onPin?.(m, text)}
              >
                📌
              </button>
              <button
                type="button"
                className="chat-line-reply"
                title={t('chat.messages.hideTitle', {
                  defaultValue: 'Hide for everyone (moderator)',
                })}
                aria-label={t('chat.messages.hideAria', { defaultValue: 'Hide for everyone' })}
                onClick={() => h.onHide?.(m)}
              >
                🚫
              </button>
            </>
          ) : null}
        </span>
      ) : null}
      {picker ? (
        <div
          className={`chat-react-pick ${styles.reactPick}`}
          role="menu"
          aria-label={t('chat.messages.pickReaction', { defaultValue: 'Pick a reaction' })}
        >
          {[...QUICK_REACTS, ...MORE_REACTS].map((e) => (
            <button
              key={e}
              type="button"
              role="menuitem"
              className="chat-line-reply"
              onClick={() => {
                setPicker(false);
                h.onReact(m, e);
              }}
            >
              {e}
            </button>
          ))}
        </div>
      ) : null}
      {reactions.length ? (
        <div className="chat-react-row">
          {reactions.map((r) => {
            const mine = !!caps.selfName && (r.users ?? []).includes(caps.selfName);
            return (
              <button
                key={r.e}
                type="button"
                className={`chat-react-chip${mine ? ` ${styles.chipMine}` : ''}`}
                title={(r.users ?? []).join(', ')}
                disabled={!canAct || mine || self}
                onClick={() => h.onReact(m, r.e)}
              >
                {r.e}
                {r.n > 1 ? (
                  <>
                    {' '}
                    <b>{r.n}</b>
                  </>
                ) : null}
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
});

export interface ChatMessagesProps {
  items: ListItem[];
  edits: Map<string, string[]>;
  pendingReactions: ReadonlySet<string>;
  caps: LineCaps;
  handlers: LineHandlers;
  /** faces worn elsewhere (the room, chat.js's cache): a DM line carries no
   *  avatar of its own, and chat.js drew these from the same map */
  avatars?: Readonly<Record<string, number>>;
  /** a stable id for the open view: switching views jumps to the bottom */
  viewKey: string;
  loadingOlder: boolean;
  historyDone: boolean;
  hiddenExt: number;
  muted: number;
  onShowAll?: () => void;
  onLoadOlder: () => void;
  onAtBottom: (atBottom: boolean) => void;
  empty: string;
}

function lastKey(items: ListItem[]): string {
  for (let i = items.length - 1; i >= 0; i--) {
    const it = items[i]!;
    if (it.kind === 'group') {
      const m = it.msgs[it.msgs.length - 1]!;
      return m._cid ?? msgKey(m);
    }
  }
  return '';
}

function firstKey(items: ListItem[]): string {
  for (const it of items) if (it.kind === 'group') return it.msgs[0]!._cid ?? msgKey(it.msgs[0]!);
  return '';
}

function countLines(items: ListItem[]): number {
  let n = 0;
  for (const it of items) if (it.kind === 'group') n += it.msgs.length;
  return n;
}

/**
 * the message column. it stays put while you read: new messages only move
 * the view when you're already at the bottom (else a pill counts them), and
 * older pages load in above without shifting what you're looking at.
 */
export function ChatMessages(p: ChatMessagesProps) {
  const { t } = useTranslation();
  const host = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const prev = useRef({ view: '', last: '', first: '', lines: 0, height: 0, top: 0 });
  const [newCount, setNewCount] = useState(0);
  const [lightbox, setLightbox] = useState<{ url: string; title: string } | null>(null);

  const toBottom = useCallback(
    (smooth = false) => {
      const el = host.current;
      if (!el) return;
      el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
      atBottom.current = true;
      setNewCount(0);
      p.onAtBottom(true);
      // eslint-disable-next-line react-hooks/exhaustive-deps
    },
    [p.onAtBottom],
  );

  useLayoutEffect(() => {
    const el = host.current;
    if (!el) return;
    const was = prev.current;
    const last = lastKey(p.items);
    const first = firstKey(p.items);
    const lines = countLines(p.items);
    if (was.view !== p.viewKey) {
      el.scrollTop = el.scrollHeight;
      atBottom.current = true;
      setNewCount(0);
    } else if (first !== was.first && last === was.last && was.height) {
      // older messages came in above: keep the reader's line where it was
      el.scrollTop = el.scrollHeight - was.height + el.scrollTop;
    } else if (atBottom.current) {
      el.scrollTop = el.scrollHeight;
    } else if (last !== was.last && lines > was.lines) {
      setNewCount((n) => n + (lines - was.lines));
    }
    prev.current = {
      view: p.viewKey,
      last,
      first,
      lines,
      height: el.scrollHeight,
      top: el.scrollTop,
    };
  }, [p.items, p.viewKey]);

  // images and embeds grow after paint: stay pinned if we were at the bottom
  useEffect(() => {
    const el = host.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const inner = el.firstElementChild;
    if (!inner) return;
    const ro = new ResizeObserver(() => {
      if (atBottom.current) el.scrollTop = el.scrollHeight;
      prev.current.height = el.scrollHeight;
    });
    ro.observe(inner);
    // the column itself shrinks too (a composer growing to two lines, the
    // phone keyboard): stay pinned through that as well
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const lastTop = useRef(0);
  const onScroll = () => {
    const el = host.current;
    if (!el) return;
    const near = el.scrollHeight - el.scrollTop - el.clientHeight < BOTTOM_SLACK_PX;
    // only the reader scrolling UP leaves the bottom. content growing under a
    // pinned view (images, embeds, off-screen groups getting their real
    // height) fires scroll events too, and must never unpin it
    const movedUp = el.scrollTop < lastTop.current - 1;
    lastTop.current = el.scrollTop;
    const bottom = near || (atBottom.current && !movedUp);
    if (bottom && !near) el.scrollTop = el.scrollHeight;
    if (bottom !== atBottom.current) {
      atBottom.current = bottom;
      p.onAtBottom(bottom);
    }
    if (bottom && newCount) setNewCount(0);
    if (el.scrollTop < TOP_LOAD_PX && !p.loadingOlder && !p.historyDone) {
      prev.current.height = el.scrollHeight;
      p.onLoadOlder();
    }
  };

  const hasLines = p.items.some((i) => i.kind === 'group');

  return (
    <>
      <div
        ref={host}
        className="chat-scroll"
        onScroll={onScroll}
        onClick={(e) => {
          if (
            handleCardClick(
              e.target,
              (url, title) => setLightbox({ url, title }),
              undefined,
              p.handlers.onHaveWanted,
              p.handlers.onShareWanted,
            )
          ) {
            return;
          }
          // an @mention in the text opens that person's card
          const who = (e.target as HTMLElement).closest?.('[data-chat-user]');
          const name = who?.getAttribute('data-chat-user');
          if (name) {
            p.handlers.onUser(name);
            return;
          }
          // spoilers in the shared renderer's html reveal on click, as on chat.js
          const t = (e.target as HTMLElement).closest?.('[data-chat-spoiler]');
          if (t) t.classList.add('chat-spoiler--shown');
        }}
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        aria-label={t('chat.messages.aria', { defaultValue: 'Messages' })}
        tabIndex={0}
      >
        <div className={styles.scrollInner}>
          {p.loadingOlder ? (
            <div className={styles.historyNote}>
              {t('chat.messages.loadingOlder', { defaultValue: 'Loading older messages…' })}
            </div>
          ) : null}
          {hasLines && p.historyDone ? (
            <div className={styles.historyNote}>
              {t('chat.messages.historyStart', {
                defaultValue: 'The start of what this server kept',
              })}
            </div>
          ) : null}
          {!hasLines ? <div className="chat-empty">{p.empty}</div> : null}
          {p.items.map((it) => {
            if (it.kind === 'day') {
              return (
                <div key={it.key} className="chat-day-sep">
                  <span>{it.label}</span>
                </div>
              );
            }
            if (it.kind === 'new') {
              return (
                <div key={it.key} className="chat-new-sep">
                  <span>{t('chat.messages.newDivider', { defaultValue: 'NEW' })}</span>
                </div>
              );
            }
            return (
              <div
                key={it.key}
                className={`chat-group ${styles.group}${it.self ? ' chat-group--self' : ''}${it.ext ? ' chat-group--ext' : ''}`}
              >
                <Avatar user={it.user} av={it.msgs[0]!.av ?? p.avatars?.[it.user]} />
                <div className="chat-group-body">
                  <div className="chat-group-head">
                    <button
                      className="chat-msg-user"
                      type="button"
                      style={{ color: `hsl(${nameHue(it.user)},65%,68%)` }}
                      title={t('chat.messages.userCardTitle', {
                        defaultValue: "{{name}}'s card",
                        name: it.user,
                      })}
                      onClick={() => p.handlers.onUser(it.user)}
                    >
                      {it.user}
                    </button>
                    <DevBadge name={it.user} />
                    {it.badge ? <span className="chat-user-badge">{it.badge}</span> : null}
                    {it.ext ? (
                      <span
                        className="chat-peer-badge chat-ext-tag"
                        title={t('chat.messages.peerExtTitle', {
                          defaultValue: 'Sent from another Soulseek client, not SoulSync',
                        })}
                      >
                        {t('chat.messages.viaSoulseek', { defaultValue: 'via Soulseek' })}
                      </span>
                    ) : (
                      // chat.js marks a SoulSync sender with the app's logo
                      <span
                        className="chat-peer-badge chat-peer-badge--soulsync-logo"
                        title={t('chat.messages.peerSoulsyncTitle', {
                          defaultValue: 'Sent from SoulSync',
                        })}
                      >
                        <img src="/static/favicon.png" alt="SoulSync" />
                      </span>
                    )}
                    <span className="chat-msg-time">{fmtTime(it.msgs[0]!.timestamp)}</span>
                  </div>
                  {it.msgs.map((m) => (
                    <Line
                      key={m._cid ?? msgKey(m)}
                      m={m}
                      edits={p.edits}
                      pending={p.pendingReactions}
                      caps={p.caps}
                      h={p.handlers}
                    />
                  ))}
                </div>
              </div>
            );
          })}
          {p.hiddenExt ? (
            <button type="button" className="chat-hidden-note" onClick={p.onShowAll}>
              {t('chat.messages.extHidden', {
                count: p.hiddenExt,
                defaultValue_one: '{{count}} message from other Soulseek clients hidden, show',
                defaultValue_other: '{{count}} messages from other Soulseek clients hidden, show',
              })}
            </button>
          ) : null}
          {p.muted ? (
            <div className="chat-hidden-note">
              {t('chat.messages.mutedHidden', {
                count: p.muted,
                defaultValue_one: '{{count}} message from muted users hidden',
                defaultValue_other: '{{count}} messages from muted users hidden',
              })}
            </div>
          ) : null}
        </div>
      </div>
      {lightbox ? (
        <div
          className="chat-lightbox-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label={lightbox.title}
          onClick={(e) => e.target === e.currentTarget && setLightbox(null)}
          onKeyDown={(e) => e.key === 'Escape' && setLightbox(null)}
        >
          <div className="chat-lightbox-content">
            <button
              type="button"
              className="chat-lightbox-close"
              aria-label={t('common.action.close', { defaultValue: 'Close' })}
              autoFocus
              onClick={() => setLightbox(null)}
            >
              ×
            </button>
            <img className="chat-lightbox-img" src={lightbox.url} alt={lightbox.title} />
            <div className="chat-lightbox-caption">{lightbox.title}</div>
          </div>
        </div>
      ) : null}
      {newCount > 0 ? (
        <button className="chat-jump-pill" type="button" onClick={() => toBottom(true)}>
          {t('chat.messages.newPill', {
            count: newCount,
            defaultValue_one: 'New messages ↓',
            defaultValue_other: '{{count}} new messages ↓',
          })}
        </button>
      ) : null}
    </>
  );
}
