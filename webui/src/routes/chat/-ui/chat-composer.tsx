import {
  forwardRef,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';

import { mentionMatches, mentionQuery } from '../-chat.logic';
import styles from './chat-page.module.css';

export interface ChatComposerHandle {
  focus: () => void;
  /** put text in the box (edit) and the caret at its end */
  fill: (text: string) => void;
}

export interface ChatComposerProps {
  canSend: boolean;
  /** why sending is off, in words, when it is */
  disabledReason: string;
  placeholder: string;
  /** what a send goes out as (plain text or SoulSync format), on hover */
  sendHint?: string;
  users: readonly string[];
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
}

/** a draft per view, so switching channels or DMs never loses half a message */
const drafts = new Map<string, string>();

export const ChatComposer = forwardRef<
  ChatComposerHandle,
  ChatComposerProps & { draftKey: string }
>(function ChatComposer(p, ref) {
  const input = useRef<HTMLTextAreaElement>(null);
  const [value, setValue] = useState(() => drafts.get(p.draftKey) ?? '');
  const [pop, setPop] = useState<{ start: number; names: string[]; at: number } | null>(null);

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
    const mq = mentionQuery(v, caret);
    if (!mq) {
      setPop(null);
      return;
    }
    const names = mentionMatches(p.users, mq.query, p.selfName);
    setPop(names.length ? { start: mq.start, names, at: 0 } : null);
  };

  const pick = (name: string) => {
    const el = input.current;
    if (!el || !pop) return;
    const caret = el.selectionStart ?? value.length;
    const next = `${value.slice(0, pop.start)}@${name} ${value.slice(caret)}`;
    const pos = pop.start + name.length + 2;
    setValue(next);
    setPop(null);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(pos, pos);
    });
  };

  const submit = () => {
    if (!p.canSend || !value.trim()) return;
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
    >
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
            ↩ Replying to <b>{p.replyTo.u}</b>{' '}
            <span className="chat-reply-bar-x">{p.replyTo.x}</span>
          </span>
          <button
            type="button"
            className="chat-reply-bar-close"
            aria-label="Cancel reply"
            onClick={p.onCancelReply}
          >
            ×
          </button>
        </div>
      ) : null}
      {p.editing ? (
        <div className="chat-reply-bar">
          <span className="chat-reply-bar-label">✏ Editing your message (Esc to cancel)</span>
          <button
            type="button"
            className="chat-reply-bar-close"
            aria-label="Cancel edit"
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
          <div className={styles.mentionPop} role="listbox" aria-label="Mention someone">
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
                @{n}
              </button>
            ))}
          </div>
        ) : null}
        <div className="chat-composer-row">
          <textarea
            ref={input}
            className="chat-input chat-input--area chat-input--bare"
            maxLength={1000}
            rows={1}
            placeholder={p.canSend ? `${p.placeholder}…` : p.disabledReason}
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
          <button type="submit" className="chat-send-btn" disabled={!p.canSend || !value.trim()}>
            {p.editing ? 'Save' : 'Send'}
          </button>
        </div>
      </div>
    </form>
  );
});
