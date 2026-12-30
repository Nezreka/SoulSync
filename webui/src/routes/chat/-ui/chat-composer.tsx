import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';

import { useTranslation } from '@/i18n';

import type { ChatMediaApi, ChatUploaded } from '../-chat.api';

import { mentionMatches, mentionQuery, shortcodeQuery } from '../-chat.logic';
import { parseSlash, slashMatches, type SlashCommand } from '../-chat.slash';
import { Avatar } from './chat-messages';
import styles from './chat-page.module.css';
import { PollComposer } from './chat-poll';
import {
  AttachPanel,
  emojiData,
  emojiInsert,
  EmojiPicker,
  FormatToolbar,
  GifPicker,
  insertAt,
  UploadModal,
  wrapSelection,
} from './chat-tools';

export interface ChatComposerHandle {
  focus: () => void;
  /** put text in the box (edit) and the caret at its end */
  fill: (text: string) => void;
  /** open one of the tool panels, a GIF search or poll question already typed */
  openPanel: (panel: 'gif' | 'poll' | 'attach', seed?: string) => void;
}

export interface ChatComposerProps {
  canSend: boolean;
  /** why sending is off, in words, when it is */
  disabledReason: string;
  placeholder: string;
  /** what a send goes out as (plain text or SoulSync format), on hover */
  sendHint?: string;
  /** a room send goes out as plain text: no format bar (markdown is the
   *  envelope), and the box says who can read it, as chat.js's did */
  plain?: boolean;
  users: readonly string[];
  /** who wears which avatar, for the mention list */
  avatars?: Readonly<Record<string, number>>;
  selfName: string;
  replyTo: { u: string; x: string } | null;
  editing: { key: string; text: string } | null;
  typing: string;
  onSend: (text: string) => boolean;
  onTyping: (value: string) => void;
  onCancelReply: () => void;
  onCancelEdit: () => void;
  /** Up in an empty box: edit your last message (true when there was one) */
  onEditLast: () => boolean;
  /** a room (format bar, GIFs) rather than a DM */
  isRoom?: boolean;
  /** where a file goes, in words ("#general", "amy") */
  target?: string;
  onSendGif?: (url: string) => void;
  /** start a room poll (rooms only) */
  onStartPoll?: (ev: { k: 'poll.start'; [key: string]: unknown }) => void;
  /** a finished upload, to send as a file card with its caption */
  onShareFile?: (up: ChatUploaded, caption: string) => void;
  /** open the picker to share an Overlay Studio template (rooms, SoulSync format) */
  onShareOverlay?: () => void;
  /** share what's playing as a card (rooms, SoulSync format) */
  onNowPlaying?: () => void;
  /** post a Wanted card (rooms, SoulSync format) */
  onWanted?: () => void;
  /** the slash commands the page can run now */
  slash?: readonly SlashCommand[];
  /** run one: true when it was handled, a string to send instead, false when it isn't a command */
  onSlash?: (cmd: string, arg: string) => boolean | string;
  mediaApi?: ChatMediaApi;
}

/** one emoji suggestion: its look, then its :shortcode: */
function EmojiSuggestion({ name }: { name: string }) {
  const data = emojiData();
  const anim = data?.animated[name];
  return (
    <>
      {anim ? (
        <img
          className="chat-anim-preview"
          src={data!.staticUrl(name)}
          alt={anim.u}
          width={20}
          height={20}
        />
      ) : (
        <span aria-hidden="true">{data?.map[name] ?? '✨'}</span>
      )}{' '}
      :{name}:
    </>
  );
}

/** one command in the list: the command, what it takes, what it does */
function SlashSuggestion({ cmd }: { cmd: SlashCommand | undefined }) {
  if (!cmd) return null;
  return (
    <>
      <span className="chat-slash-cmd">
        {cmd.c}
        {cmd.a ? (
          <>
            {' '}
            <i>{cmd.a}</i>
          </>
        ) : null}
      </span>{' '}
      <span className="chat-slash-desc">{cmd.d}</span>
    </>
  );
}

/** a draft per view, so switching channels or DMs never loses half a message */
const drafts = new Map<string, string>();
/** put words in a view's draft before opening it (a ready-made reply) */
export function setDraft(key: string, text: string) {
  drafts.set(key, text);
}

export const ChatComposer = forwardRef<
  ChatComposerHandle,
  ChatComposerProps & { draftKey: string }
>(function ChatComposer(p, ref) {
  const { t } = useTranslation();
  const input = useRef<HTMLTextAreaElement>(null);
  const [value, setValue] = useState(() => drafts.get(p.draftKey) ?? '');
  // one suggestion list: @names, or :shortcode: emoji (same keys, same look)
  const [pop, setPop] = useState<{
    kind: 'mention' | 'emoji' | 'slash';
    start: number;
    names: string[];
    at: number;
  } | null>(null);
  const [panel, setPanel] = useState<'emoji' | 'gif' | 'attach' | 'poll' | null>(null);

  // what /gif or /poll already typed, for the panel they open. a panel
  // reads it once as it opens, so it's spent straight after
  const [seed, setSeed] = useState('');
  // a fresh panel each time a command opens one, even if it's already open
  const [opened, setOpened] = useState(0);
  useEffect(() => {
    setSeed('');
  }, [panel, opened]);
  const [upload, setUpload] = useState<File | null>(null);

  /** change the text at the caret and put the caret where it belongs */
  const edit = (
    fn: (v: string, start: number, end: number) => { value: string; caret: number },
  ) => {
    const el = input.current;
    const start = el?.selectionStart ?? value.length;
    const end = el?.selectionEnd ?? start;
    const r = fn(value, start, end);
    setValue(r.value);
    requestAnimationFrame(() => {
      const box = input.current;
      if (!box) return;
      box.focus();
      box.setSelectionRange(r.caret, r.caret);
    });
  };
  const canShare = p.canSend && !!p.onShareFile;
  const pickFile = (f: File) => {
    setPanel(null);
    setUpload(f);
  };

  useImperativeHandle(ref, () => ({
    focus: () => input.current?.focus(),
    fill: (text: string) => {
      setValue(text);
      requestAnimationFrame(() => {
        const el = input.current;
        if (!el) return;
        el.focus();
        el.setSelectionRange(text.length, text.length);
      });
    },
    openPanel: (name, text = '') => {
      setSeed(text);
      setOpened((n) => n + 1);
      setPanel(name);
    },
  }));

  // each view keeps its own draft
  useEffect(() => {
    setValue(drafts.get(p.draftKey) ?? '');
    setPop(null);
  }, [p.draftKey]);
  useEffect(() => {
    if (value) drafts.set(p.draftKey, value);
    else drafts.delete(p.draftKey);
  }, [value, p.draftKey]);

  // grow with the text, up to the cap the stylesheet sets
  useEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [value]);

  const updatePop = (v: string, caret: number) => {
    const sl = p.slash ? slashMatches(v, p.slash) : [];
    if (sl.length) {
      setPop({ kind: 'slash', start: 0, names: sl.map((c) => c.c), at: 0 });
      return;
    }
    const mq = mentionQuery(v, caret);
    if (mq) {
      const names = mentionMatches(p.users, mq.query, p.selfName);
      setPop(names.length ? { kind: 'mention', start: mq.start, names, at: 0 } : null);
      return;
    }
    const sq = shortcodeQuery(v, caret);
    const data = sq ? emojiData() : null;
    if (sq && data) {
      const names = data.search(sq.query).slice(0, 8);
      setPop(names.length ? { kind: 'emoji', start: sq.start, names, at: 0 } : null);
      return;
    }
    setPop(null);
  };

  /** a command from the list: one that takes nothing runs, the rest wait for their words */
  const pickSlash = (cmd: string) => {
    setPop(null);
    const meta = p.slash?.find((c) => c.c === cmd);
    if (meta && !meta.a) {
      setValue('');
      p.onSlash?.(cmd.slice(1), '');
      return;
    }
    const text = `${cmd} `;
    setValue(text);
    requestAnimationFrame(() => {
      const el = input.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(text.length, text.length);
    });
  };

  const pick = (name: string) => {
    if (pop?.kind === 'slash') {
      pickSlash(name);
      return;
    }
    const el = input.current;
    if (!el || !pop) return;
    const caret = el.selectionStart ?? value.length;
    let insert = `@${name} `;
    if (pop.kind === 'emoji') {
      const data = emojiData();
      const text = data ? emojiInsert(data, name) : `:${name}: `;
      insert = text.endsWith(' ') ? text : `${text} `;
      data?.pushRecent(text);
    }
    const next = `${value.slice(0, pop.start)}${insert}${value.slice(caret)}`;
    const pos = pop.start + insert.length;
    setValue(next);
    setPop(null);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(pos, pos);
    });
  };

  const submit = () => {
    if (!p.canSend || !value.trim()) return;
    const sl = p.onSlash && !p.editing ? parseSlash(value) : null;
    if (sl) {
      const r = p.onSlash!(sl.cmd, sl.arg);
      if (r === true) {
        setValue('');
        setPop(null);
        return;
      }
      if (typeof r === 'string') {
        if (p.onSend(r)) {
          setValue('');
          setPop(null);
        }
        return;
      }
    }
    if (p.onSend(value)) {
      setValue('');
      setPop(null);
    }
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing) return;
    if (pop) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const d = e.key === 'ArrowDown' ? 1 : -1;
        setPop({ ...pop, at: (pop.at + d + pop.names.length) % pop.names.length });
        return;
      }
      if (e.key === 'Tab' || e.key === 'Enter') {
        e.preventDefault();
        pick(pop.names[pop.at]!);
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setPop(null);
        return;
      }
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      // inside an unclosed ``` fence Enter is a new line (chat.js's rule,
      // Discord's too): otherwise a code block can't be typed at all
      const fences = (e.currentTarget.value.match(/```/g) ?? []).length;
      if (fences % 2 === 1) return;
      e.preventDefault();
      submit();
      return;
    }
    if (e.key === 'Escape') {
      if (p.editing) {
        e.preventDefault();
        p.onCancelEdit();
        setValue('');
      } else if (p.replyTo) {
        e.preventDefault();
        p.onCancelReply();
      }
      return;
    }
    if (e.key === 'ArrowUp' && !value && !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey) {
      if (p.onEditLast()) e.preventDefault();
    }
  };

  return (
    <form
      className="chat-composer"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      // drop or paste a file anywhere on the composer to share it
      onDragOver={(e) => {
        if (canShare && e.dataTransfer?.types?.includes('Files')) e.preventDefault();
      }}
      onDrop={(e) => {
        const f = e.dataTransfer?.files?.[0];
        if (!canShare || !f) return;
        e.preventDefault();
        pickFile(f);
      }}
      onPaste={(e) => {
        const f = e.clipboardData?.files?.[0];
        if (!canShare || !f) return;
        e.preventDefault();
        pickFile(f);
      }}
    >
      {upload && p.onShareFile ? (
        <UploadModal
          file={upload}
          target={p.target ?? 'chat'}
          api={p.mediaApi}
          onClose={() => setUpload(null)}
          onDone={(up, caption) => {
            setUpload(null);
            p.onShareFile!(up, caption);
          }}
        />
      ) : null}
      {p.typing ? (
        <div className="chat-typing" aria-live="polite">
          <span className="chat-typing-dots">
            <i />
            <i />
            <i />
          </span>{' '}
          {p.typing}
        </div>
      ) : null}
      {p.replyTo ? (
        <div className="chat-reply-bar">
          <span className="chat-reply-bar-label">
            {t('chat.composer.replyingTo', { defaultValue: '↩ Replying to' })} <b>{p.replyTo.u}</b>{' '}
            <span className="chat-reply-bar-x">{p.replyTo.x}</span>
          </span>
          <button
            type="button"
            className="chat-reply-bar-close"
            aria-label={t('chat.composer.cancelReplyAria', { defaultValue: 'Cancel reply' })}
            onClick={p.onCancelReply}
          >
            ×
          </button>
        </div>
      ) : null}
      {p.editing ? (
        <div className="chat-reply-bar">
          <span className="chat-reply-bar-label">
            {t('chat.composer.editingHint', {
              defaultValue: '✏ Editing your message (Esc to cancel)',
            })}
          </span>
          <button
            type="button"
            className="chat-reply-bar-close"
            aria-label={t('chat.composer.cancelEditAria', { defaultValue: 'Cancel edit' })}
            onClick={() => {
              p.onCancelEdit();
              setValue('');
            }}
          >
            ×
          </button>
        </div>
      ) : null}
      <div className={`chat-composer-panel ${styles.composerWrap}`}>
        {pop ? (
          <div
            className={styles.mentionPop}
            role="listbox"
            aria-label={
              pop.kind === 'emoji'
                ? t('chat.composer.ariaEmoji', { defaultValue: 'Emoji' })
                : pop.kind === 'slash'
                  ? t('chat.composer.ariaCommands', { defaultValue: 'Commands' })
                  : t('chat.composer.ariaMention', { defaultValue: 'Mention someone' })
            }
          >
            {pop.names.map((n, i) => (
              <button
                key={n}
                type="button"
                role="option"
                aria-selected={i === pop.at}
                className={styles.mentionItem}
                onMouseDown={(e) => {
                  e.preventDefault();
                  pick(n);
                }}
              >
                {pop.kind === 'emoji' ? (
                  <EmojiSuggestion name={n} />
                ) : pop.kind === 'slash' ? (
                  <SlashSuggestion cmd={p.slash?.find((c) => c.c === n)} />
                ) : (
                  <>
                    <Avatar user={n} av={p.avatars?.[n]} className={styles.mentionFace} />
                    {`@${n}`}
                  </>
                )}
              </button>
            ))}
          </div>
        ) : null}
        {p.canSend && p.isRoom && !p.plain ? (
          <FormatToolbar onFormat={(pair) => edit((v, a, b) => wrapSelection(v, a, b, pair))} />
        ) : null}
        {panel === 'emoji' ? (
          <EmojiPicker
            onClose={() => setPanel(null)}
            onPick={(text) => edit((v, a, b) => insertAt(v, a, b, text))}
          />
        ) : null}
        {panel === 'gif' && p.onSendGif ? (
          <GifPicker
            key={opened}
            api={p.mediaApi}
            initial={seed}
            onSend={(url) => {
              setPanel(null);
              p.onSendGif!(url);
            }}
          />
        ) : null}
        {panel === 'poll' && p.onStartPoll ? (
          <PollComposer
            key={opened}
            initial={seed}
            onStart={(ev) => {
              setPanel(null);
              p.onStartPoll!(ev);
            }}
          />
        ) : null}
        {panel === 'attach' && p.onShareFile ? (
          <AttachPanel
            api={p.mediaApi}
            onPickFile={pickFile}
            onShared={(up) => {
              setPanel(null);
              p.onShareFile!(up, '');
            }}
            onShareOverlay={
              p.isRoom && !p.plain && p.onShareOverlay
                ? () => {
                    setPanel(null);
                    p.onShareOverlay!();
                  }
                : undefined
            }
          />
        ) : null}
        <div className="chat-composer-row">
          <textarea
            ref={input}
            className="chat-input chat-input--area chat-input--bare"
            maxLength={1000}
            rows={1}
            placeholder={
              !p.canSend
                ? p.disabledReason
                : p.isRoom && p.plain
                  ? t('chat.composer.plainPlaceholder', {
                      defaultValue: 'Plain message: everyone in the room can read this…',
                    })
                  : `${p.placeholder}…`
            }
            aria-label={p.placeholder}
            title={p.sendHint}
            disabled={!p.canSend}
            value={value}
            autoComplete="off"
            onChange={(e) => {
              setValue(e.target.value);
              updatePop(e.target.value, e.target.selectionStart ?? e.target.value.length);
              p.onTyping(e.target.value);
            }}
            onKeyDown={onKeyDown}
            onBlur={() => setTimeout(() => setPop(null), 120)}
          />
          {p.canSend && p.onNowPlaying ? (
            <button
              type="button"
              className="chat-tbtn chat-tbtn--side chat-tbtn--np"
              title={t('chat.composer.nowPlayingTitle', {
                defaultValue: "Share what you're playing (/np)",
              })}
              aria-label={t('chat.composer.nowPlayingAria', {
                defaultValue: "Share what you're playing",
              })}
              onClick={p.onNowPlaying}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M9 18V5l12-2v13" />
                <circle cx="6" cy="18" r="3" />
                <circle cx="18" cy="16" r="3" />
              </svg>
            </button>
          ) : null}
          {p.canSend && p.onWanted ? (
            <button
              type="button"
              className="chat-tbtn chat-tbtn--side chat-tbtn--want"
              title={t('chat.composer.wantedTitle', {
                defaultValue: 'In Search Of: post a Wanted card (/want)',
              })}
              aria-label={t('chat.composer.wantedAria', { defaultValue: 'Post a Wanted card' })}
              onClick={p.onWanted}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <circle cx="11" cy="11" r="8" />
                <line x1="21" y1="21" x2="16.65" y2="16.65" />
                <path d="M11 8v6M8 11h6" />
              </svg>
            </button>
          ) : null}
          {/* chat.js's row, in its order and with its line icons: emoji,
              attach, poll, GIF, then the round send button. plain text has no
              envelope, so the poll and GIF go with the format bar there */}
          {p.canSend ? (
            <button
              type="button"
              className="chat-tbtn chat-tbtn--side"
              title={t('chat.composer.emoji', { defaultValue: 'Emoji' })}
              aria-label={t('chat.composer.emoji', { defaultValue: 'Emoji' })}
              aria-expanded={panel === 'emoji'}
              onClick={() => setPanel(panel === 'emoji' ? null : 'emoji')}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="10" />
                <path d="M8 14s1.5 2 4 2 4-2 4-2" />
                <line x1="9" y1="9" x2="9.01" y2="9" />
                <line x1="15" y1="9" x2="15.01" y2="9" />
              </svg>
            </button>
          ) : null}
          {canShare ? (
            <button
              type="button"
              className="chat-tbtn chat-tbtn--side"
              title={t('chat.composer.attachTitle', {
                defaultValue: 'Share a file (filepost.dev)',
              })}
              aria-label={t('chat.composer.attachAria', { defaultValue: 'Share a file' })}
              aria-expanded={panel === 'attach'}
              onClick={() => setPanel(panel === 'attach' ? null : 'attach')}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
              </svg>
            </button>
          ) : null}
          {p.canSend && p.isRoom && !p.plain && p.onStartPoll ? (
            <button
              type="button"
              className="chat-tbtn chat-tbtn--side"
              title={t('chat.composer.poll', { defaultValue: 'Start a room poll' })}
              aria-label={t('chat.composer.poll', { defaultValue: 'Start a room poll' })}
              aria-expanded={panel === 'poll'}
              onClick={() => setPanel(panel === 'poll' ? null : 'poll')}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <line x1="6" y1="20" x2="6" y2="10" />
                <line x1="12" y1="20" x2="12" y2="4" />
                <line x1="18" y1="20" x2="18" y2="14" />
              </svg>
            </button>
          ) : null}
          {p.canSend && p.isRoom && !p.plain && p.onSendGif ? (
            <button
              type="button"
              className="chat-tbtn chat-tbtn--side chat-gif-btn"
              title={t('chat.composer.gif', { defaultValue: 'Send a GIF' })}
              aria-label={t('chat.composer.gif', { defaultValue: 'Send a GIF' })}
              aria-expanded={panel === 'gif'}
              onClick={() => setPanel(panel === 'gif' ? null : 'gif')}
            >
              GIF
            </button>
          ) : null}
          <button
            type="submit"
            className="chat-send-fab"
            title={
              p.editing
                ? t('common.action.save', { defaultValue: 'Save' })
                : t('chat.composer.send', { defaultValue: 'Send' })
            }
            aria-label={
              p.editing
                ? t('common.action.save', { defaultValue: 'Save' })
                : t('chat.composer.send', { defaultValue: 'Send' })
            }
            disabled={!p.canSend || !value.trim()}
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <line x1="22" y1="2" x2="11" y2="13" />
              <polygon points="22 2 15 22 11 13 2 9 22 2" />
            </svg>
          </button>
        </div>
        {/* shown only in plain mode: the default needs no explaining, the exception does */}
        {p.canSend && p.isRoom && p.plain ? (
          <div className="chat-modehint">
            <b>{t('chat.composer.plainTitle', { defaultValue: 'Plain text.' })}</b>{' '}
            {t('chat.composer.plainBody', {
              defaultValue:
                "You're showing all messages, so you're sending in plain text: every Soulseek client in the room can read it. No formatting, replies or attachments. Switch to",
            })}{' '}
            <b>{t('chat.composer.plainSwitch', { defaultValue: 'SoulSync only' })}</b>{' '}
            {t('chat.composer.plainTail', { defaultValue: 'for those.' })}
          </div>
        ) : null}
      </div>
    </form>
  );
});
