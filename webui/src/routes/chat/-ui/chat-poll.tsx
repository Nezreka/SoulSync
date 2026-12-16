import { useEffect, useState } from 'react';

import type { ChatPoll } from '../-chat.protocol';

import { store } from '../-use-chat';

// the room poll: one at a time, folded from the bus by chat-protocol.js
// (reducePoll), so every SoulSync reader sees the same count. starting one,
// voting and ending send bus events; the fold does the rest.

export const POLL_DURATIONS: readonly { value: number; label: string }[] = [
  { value: 0, label: 'No time limit' },
  { value: 60, label: '1 minute' },
  { value: 300, label: '5 minutes' },
  { value: 900, label: '15 minutes' },
  { value: 3600, label: '1 hour' },
  { value: 86400, label: '24 hours' },
];
export const POLL_MAX_OPTIONS = 8;

/** the bus event a poll starts with: blanks dropped, options renumbered o1..oN */
export function pollStartEvent(
  question: string,
  options: readonly string[],
  dur: number,
  showVoters: boolean,
): { k: 'poll.start'; [key: string]: unknown } | null {
  const q = question.trim();
  const opts = options
    .map((o) => o.trim())
    .filter(Boolean)
    .slice(0, POLL_MAX_OPTIONS);
  if (!q || opts.length < 2) return null;
  const ev: { k: 'poll.start'; [key: string]: unknown } = { k: 'poll.start', q };
  opts.forEach((o, i) => {
    ev[`o${i + 1}`] = o;
  });
  if (dur > 0) ev.dur = dur;
  if (showVoters) ev.sv = 1;
  return ev;
}

// a closed poll you dismissed stays dismissed: same key and identity as chat.js
function dismissKey(self: string, room: string): string {
  return `chat_poll_dismissed:${JSON.stringify([self, room])}`;
}
function identity(p: ChatPoll): string {
  return JSON.stringify([p.at, p.by, p.q, p.options]);
}
export function pollDismissed(p: ChatPoll, self: string, room: string): boolean {
  return store.get(dismissKey(self, room)) === identity(p);
}

export function PollCard({
  poll,
  self,
  room,
  canSend,
  isMod,
  onVote,
  onEnd,
}: {
  poll: ChatPoll;
  self: string;
  room: string;
  canSend: boolean;
  isMod: boolean;
  onVote: (o: string) => void;
  onEnd: () => void;
}) {
  const [, tick] = useState(0);
  const [dismissed, setDismissed] = useState(() => poll.closed && pollDismissed(poll, self, room));
  // a timed poll counts down (and closes itself in the fold when time's up)
  useEffect(() => {
    if (!poll.endsAt || poll.closed) return;
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [poll.endsAt, poll.closed]);
  useEffect(() => {
    setDismissed(poll.closed && pollDismissed(poll, self, room));
  }, [poll, self, room]);
  if (dismissed) return null;
  const closed = poll.closed || (!!poll.endsAt && Date.now() >= poll.endsAt);
  const total = poll.tally.total;
  let mine: string | null = null;
  for (const [idx, names] of Object.entries(poll.tally.voters ?? {})) {
    if (self && names.includes(self)) mine = idx;
  }
  const remain =
    poll.endsAt && !closed ? Math.max(0, Math.ceil((poll.endsAt - Date.now()) / 1000)) : 0;
  const canEnd = !closed && !!self && (poll.by === self || isMod);
  return (
    <div className="chat-pollcard" role="region" aria-label={`Poll: ${poll.q}`}>
      <div className="chat-poll-head">
        📊 <b>{poll.q}</b>
        <span className="chat-jbx-meta">
          {closed ? 'final, ' : ''}
          {total} vote{total === 1 ? '' : 's'} · by {poll.by}
          {remain ? (
            <>
              {' · '}
              <span className="chat-poll-countdown" title="Time remaining">
                ⏱ {Math.floor(remain / 60)}:{String(remain % 60).padStart(2, '0')}
              </span>
            </>
          ) : null}
          {poll.sv ? ' · voters visible' : ''}
        </span>
        {canEnd && canSend ? (
          <button type="button" className="chat-fmt-btn" onClick={onEnd}>
            End poll
          </button>
        ) : null}
        {closed ? (
          <button
            type="button"
            className="chat-pin-del"
            title="Dismiss"
            aria-label="Dismiss the poll"
            onClick={() => {
              store.set(dismissKey(self, room), identity(poll));
              setDismissed(true);
            }}
          >
            ×
          </button>
        ) : null}
      </div>
      {poll.options.map((opt, i) => {
        const idx = String(i + 1);
        const n = poll.tally.counts[idx] ?? 0;
        const pct = total ? Math.round((n * 100) / total) : 0;
        const winner = closed && poll.tally.winner === idx;
        const isMine = mine === idx;
        const voters = (poll.sv && poll.tally.voters?.[idx]) || [];
        return (
          <div
            key={idx}
            className={`chat-poll-opt${winner ? ' chat-poll-opt--win' : ''}${isMine ? ' chat-poll-opt--mine' : ''}`}
          >
            {closed || !canSend ? (
              <span className="chat-poll-label">
                {isMine ? <span className="chat-poll-check">✓ </span> : null}
                {opt}
              </span>
            ) : (
              <button
                type="button"
                className="chat-poll-vote"
                aria-pressed={isMine}
                onClick={() => onVote(idx)}
              >
                {isMine ? <span className="chat-poll-check">✓ </span> : null}
                {opt}
              </button>
            )}
            <span className="chat-poll-n">
              {n}
              {total ? ` · ${pct}%` : ''}
            </span>
            <span className="chat-poll-bar" style={{ width: `${pct}%` }} />
            {voters.length ? (
              <span className="chat-poll-voters" title={voters.join(', ')}>
                {voters.slice(0, 3).join(', ')}
                {voters.length > 3 ? ` +${voters.length - 3}` : ''}
              </span>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

/** the composer's poll pop: a question, 2 to 8 options, a time limit, show voters */
export function PollComposer({
  onStart,
  initial = '',
}: {
  onStart: (ev: NonNullable<ReturnType<typeof pollStartEvent>>) => void;
  /** a question already asked (/poll <question>): the options get the focus */
  initial?: string;
}) {
  const [q, setQ] = useState(() => initial.slice(0, 160));
  const [opts, setOpts] = useState<string[]>(['', '', '', '']);
  const [dur, setDur] = useState(0);
  const [sv, setSv] = useState(false);
  const [error, setError] = useState('');
  return (
    <div className="chat-gif-pop chat-poll-pop" role="dialog" aria-label="Start a room poll">
      <input
        className="chat-input"
        type="text"
        maxLength={200}
        placeholder="Ask the room something…"
        aria-label="Poll question"
        autoComplete="off"
        autoFocus={!initial}
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      <div className="chat-poll-options">
        {opts.map((o, i) => (
          <input
            key={i}
            className="chat-input"
            type="text"
            maxLength={80}
            placeholder={i < 2 ? `Option ${i + 1}` : `Option ${i + 1} (optional)`}
            aria-label={`Option ${i + 1}`}
            autoComplete="off"
            autoFocus={!!initial && i === 0}
            value={o}
            onChange={(e) => setOpts((all) => all.map((v, j) => (j === i ? e.target.value : v)))}
          />
        ))}
      </div>
      <div className="chat-poll-ctrl-row">
        {opts.length < POLL_MAX_OPTIONS ? (
          <button
            type="button"
            className="chat-fmt-btn chat-poll-add-opt"
            onClick={() => setOpts((all) => [...all, ''])}
          >
            + Add option
          </button>
        ) : null}
        <select
          className="chat-input chat-poll-dur"
          title="Poll duration"
          aria-label="Poll duration"
          value={dur}
          onChange={(e) => setDur(Number(e.target.value))}
        >
          {POLL_DURATIONS.map((d) => (
            <option key={d.value} value={d.value}>
              {d.label}
            </option>
          ))}
        </select>
      </div>
      <label className="chat-poll-check-lbl">
        <input type="checkbox" checked={sv} onChange={(e) => setSv(e.target.checked)} />
        <span>Show who voted</span>
      </label>
      {error ? (
        <div className="chat-attach-status" role="alert">
          {error}
        </div>
      ) : null}
      <div className="chat-settings-actions">
        <button
          type="button"
          className="chat-send-btn"
          onClick={() => {
            const ev = pollStartEvent(q, opts, dur, sv);
            if (!ev) {
              setError('A poll needs a question and at least 2 options');
              return;
            }
            onStart(ev);
          }}
        >
          Start poll
        </button>
      </div>
    </div>
  );
}
