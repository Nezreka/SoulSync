/**
 * Best-in-class Live Chat + 1-Click Quick Chat + Emoji Reaction Bar
 * shared by Desktop /player Play and Watch Live stages.
 */

import { useEffect, useRef, useState } from 'react';

import type { GamesChatMessage } from '@/routes/games/-games.types';

import st from './games-stage.module.css';
import { styles as k } from './kit';

export const QUICK_EMOJIS = ['🔥', '👏', '😂', '😮', '🎮', '💀'] as const;

const DEFAULT_QUICK_CHAT = [
  { id: 'nice', label: 'Nice move!' },
  { id: 'clutch', label: 'Clutch!' },
  { id: 'watch_out', label: 'Watch out!' },
  { id: 'pass_ctrl', label: 'Pass the controller!' },
  { id: 'can_help', label: 'I can help' },
  { id: 'coop', label: 'Co-op?' },
  { id: 'save_it', label: 'Save it!' },
  { id: 'gg', label: 'GG!' },
];

export function GameSessionChat({
  messages,
  quickActions,
  profileNames,
  sending,
  onSend,
  placeholder = 'Send a message…',
}: {
  messages: GamesChatMessage[];
  quickActions?: Array<{ id: string; label: string }>;
  profileNames?: Map<number, string>;
  sending?: boolean;
  onSend: (body: string, kind: 'message' | 'quick_action' | 'reaction') => void;
  placeholder?: string;
}) {
  const [text, setText] = useState('');
  const feedRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = feedRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length]);

  const pills = quickActions && quickActions.length > 0 ? quickActions : DEFAULT_QUICK_CHAT;

  const submit = () => {
    const clean = text.trim();
    if (!clean || sending) return;
    onSend(clean, 'message');
    setText('');
  };

  return (
    <section className={`${st.drawerCard} ${st.drawerCardGrow}`} aria-label="Live session chat">
      <div className={st.drawerTitle}>
        <span>Live chat &amp; quick chat</span>
        <span>{messages.length}</span>
      </div>

      <div className={st.chatFeed} ref={feedRef}>
        {messages.length === 0 ? (
          <div className={st.chatEmpty}>
            Tap a quick chat or emoji below to cheer on the player.
          </div>
        ) : (
          messages.map((m) => {
            const who = profileNames?.get(m.profile_id) ?? `Player ${m.profile_id}`;
            return (
              <div key={m.id} className={st.chatItem} data-kind={m.kind}>
                <span className={st.chatAuthor}>{who}</span>
                <span>{m.body}</span>
              </div>
            );
          })
        )}
      </div>

      <div className={st.emojiStrip} role="group" aria-label="Emoji reactions">
        {QUICK_EMOJIS.map((em) => (
          <button
            key={em}
            type="button"
            className={st.emojiBtn}
            disabled={sending}
            aria-label={`React with ${em}`}
            onClick={() => onSend(em, 'reaction')}
          >
            {em}
          </button>
        ))}
      </div>

      <div className={st.quickChatRow} role="group" aria-label="Quick chat">
        {pills.map((q) => (
          <button
            key={q.id}
            type="button"
            className={st.quickPill}
            disabled={sending}
            onClick={() => onSend(q.label, 'quick_action')}
          >
            {q.label}
          </button>
        ))}
      </div>

      <form
        className={st.chatForm}
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <input
          type="text"
          className={st.chatInput}
          placeholder={placeholder}
          aria-label="Chat message"
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        <button type="submit" className={k.btnPrimary} disabled={sending || !text.trim()}>
          Send
        </button>
      </form>
    </section>
  );
}
