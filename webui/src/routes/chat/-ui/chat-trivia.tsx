/**
 * room trivia (chat.js's, same classes). the stream is an unforgeable
 * buzzer: everyone sees the same guesses in the same order, so "first right
 * answer" needs no judge. the asker shares only the hash of the normalised
 * answer; every client checks every guess against it (chat-protocol.js
 * reduceTrivia). a pot moves between the winner's and the asker's own
 * play-money banks, booked once by each, never twice.
 */
import { useEffect, useMemo, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { ChatProtocolEvent } from '../-chat.types';

import { store } from '../-use-chat';

export interface Trivia {
  id: string;
  q: string;
  by: string;
  at: string | number;
  pot: number;
  guesses: { u: string; a: string; ok: boolean }[];
  closed: boolean;
  winner?: string;
  winAnswer?: string;
  answer?: string;
  verified?: boolean;
}

type Cp = {
  reduceTrivia?: (e: ChatProtocolEvent[], hash: ((s: string) => string) | null) => Trivia | null;
  normalizeTriviaAnswer?: (s: string) => string;
};
type Hash = { sha256: (s: string) => string };

const ANS_KEY = 'chatTrivAns';
const SETTLED_KEY = 'chatTrivSettled';

/** our own asked answers, kept for End & reveal (the 20 newest) */
function answerStore(id: string, ans?: string): string {
  try {
    const map = JSON.parse(store.get(ANS_KEY) ?? '{}') as Record<string, string>;
    if (ans !== undefined) {
      map[id] = ans;
      const keys = Object.keys(map);
      while (keys.length > 20) delete map[keys.shift()!];
      store.set(ANS_KEY, JSON.stringify(map));
    }
    return map[id] ?? '';
  } catch {
    return '';
  }
}

export function useTrivia(o: {
  events: readonly ChatProtocolEvent[];
  selfName: string;
  bankDelta: (d: number) => Promise<unknown>;
}) {
  const { events, selfName, bankDelta } = o;
  const cp = (globalThis as { ChatProtocol?: Cp }).ChatProtocol;
  const hash = (globalThis as { ChatHash?: Hash }).ChatHash;
  const t = useMemo(
    () => (cp?.reduceTrivia ? cp.reduceTrivia([...events], hash ? hash.sha256 : null) : null),
    [cp, hash, events],
  );

  // settled wherever we're looking: a pot won while in a DM still books
  useEffect(() => {
    if (!t?.winner || !t.pot || !selfName) return;
    if (selfName !== t.winner && selfName !== t.by) return;
    let done: Record<string, 1>;
    try {
      done = JSON.parse(store.get(SETTLED_KEY) ?? '{}') as Record<string, 1>;
    } catch {
      return;
    }
    if (done[t.id]) return;
    done[t.id] = 1;
    const ks = Object.keys(done);
    while (ks.length > 100) delete done[ks.shift()!];
    store.set(SETTLED_KEY, JSON.stringify(done));
    void bankDelta(selfName === t.winner ? t.pot : -t.pot).catch(() => undefined);
  }, [t, selfName, bankDelta]);
  return t;
}

export function TriviaCard({
  t,
  self,
  canSend,
  isMod,
  send,
}: {
  t: Trivia;
  self: string;
  canSend: boolean;
  isMod: boolean;
  send: (p: Record<string, unknown>) => void;
}) {
  const { t: tr } = useTranslation();
  const [guess, setGuess] = useState('');
  const [dismissedAt, setDismissedAt] = useState<string | number | null>(null);
  if (t.closed && dismissedAt === t.at) return null;
  const mine = t.by === self;
  const answer = () => {
    const a = guess.trim();
    if (!a || t.closed) return;
    setGuess('');
    send({ k: 'trv.guess', id: t.id, a: a.slice(0, 120) });
  };
  return (
    <div
      className="chat-pollcard chat-trivcard"
      aria-label={tr('chat.trivia.aria', { defaultValue: 'Trivia' })}
    >
      <div className="chat-poll-head">
        🎓 <b>{t.q}</b>
        <span className="chat-jbx-meta">
          {t.pot ? tr('chat.trivia.potTag', { defaultValue: '🪙{{pot}} pot · ', pot: t.pot }) : ''}
          {tr('chat.trivia.askedBy', { defaultValue: 'asked by {{name}}', name: t.by })}
        </span>
        {!t.closed && canSend && (mine || isMod) ? (
          <button
            type="button"
            className="chat-fmt-btn"
            onClick={() => send({ k: 'trv.end', id: t.id, ans: answerStore(t.id) })}
          >
            {tr('chat.trivia.endReveal', { defaultValue: 'End & reveal' })}
          </button>
        ) : null}
        {t.closed ? (
          <button
            type="button"
            className="chat-pin-del"
            title={tr('chat.trivia.dismiss', { defaultValue: 'Dismiss' })}
            aria-label={tr('chat.trivia.dismiss', { defaultValue: 'Dismiss' })}
            onClick={() => setDismissedAt(t.at)}
          >
            ×
          </button>
        ) : null}
      </div>
      {t.guesses.length ? (
        <div className="chat-triv-tail">
          {t.guesses.slice(-4).map((g, i) => (
            <span key={i} className={`chat-triv-guess${g.ok ? ' chat-triv-guess--win' : ''}`}>
              {g.u}: {g.a}
              {g.ok ? ' ✓' : ' ✗'}
            </span>
          ))}
        </div>
      ) : null}
      {t.winner ? (
        <div className="chat-triv-winline">
          🏆 <b>{t.winner}</b>{' '}
          {t.pot
            ? tr('chat.trivia.takesPot', { defaultValue: 'takes the 🪙{{pot}} pot', pot: t.pot })
            : tr('chat.trivia.takesIt', { defaultValue: 'takes it' })}
          : “{t.winAnswer}”
        </div>
      ) : t.closed ? (
        <div className="chat-triv-winline">
          {tr('chat.trivia.nobodyGotIt', { defaultValue: 'Nobody got it' })}
          {t.answer ? (
            <>
              {tr('chat.trivia.answerWas', {
                defaultValue: ': the answer was “{{answer}}”',
                answer: t.answer,
              })}
              {t.verified ? null : (
                <span className="chat-jbx-meta">
                  {' '}
                  {tr('chat.trivia.unverified', { defaultValue: '(unverified)' })}
                </span>
              )}
            </>
          ) : null}
          .
        </div>
      ) : canSend && !mine ? (
        <form
          className="chat-triv-row"
          onSubmit={(e) => {
            e.preventDefault();
            answer();
          }}
        >
          <input
            className="chat-input chat-triv-in"
            type="text"
            maxLength={120}
            placeholder={tr('chat.trivia.answerPlaceholder', { defaultValue: 'Your answer…' })}
            aria-label={tr('chat.trivia.answerAria', { defaultValue: 'Your answer' })}
            autoComplete="off"
            value={guess}
            onChange={(e) => setGuess(e.target.value)}
          />
          <button type="submit" className="chat-send-btn">
            {tr('chat.trivia.answerButton', { defaultValue: 'Answer' })}
          </button>
        </form>
      ) : (
        <div className="chat-jbx-meta">
          {mine
            ? tr('chat.trivia.yourQuestion', {
                defaultValue: "Your question: you can't win your own pot.",
              })
            : tr('chat.trivia.watchingOnly', {
                defaultValue: 'Watching only: sending is admin-only here.',
              })}
        </div>
      )}
    </div>
  );
}

/** ask the room: the answer stays here; only its fingerprint goes out */
export function TriviaAsk({
  onClose,
  send,
  toast,
}: {
  onClose: () => void;
  send: (p: Record<string, unknown>) => void;
  toast: (m: string, t?: 'error') => void;
}) {
  const { t } = useTranslation();
  const [q, setQ] = useState('');
  const [a, setA] = useState('');
  const [pot, setPot] = useState('');
  const ask = () => {
    const H = (globalThis as { ChatHash?: Hash }).ChatHash;
    const cp = (globalThis as { ChatProtocol?: Cp }).ChatProtocol;
    if (!H || !cp?.normalizeTriviaAnswer) return;
    if (!q.trim() || !a.trim()) {
      toast(
        t('chat.trivia.askRequired', {
          defaultValue: 'A question and its answer are both required',
        }),
        'error',
      );
      return;
    }
    let id = '';
    for (let i = 0; i < 10; i++)
      id += 'abcdefghijklmnopqrstuvwxyz0123456789'[Math.floor(Math.random() * 36)];
    answerStore(id, a.trim()); // for End & reveal later
    send({
      k: 'trv.ask',
      id,
      q: q.trim().slice(0, 200),
      h: H.sha256(cp.normalizeTriviaAnswer(a.trim())),
      pot: Math.max(0, Math.min(500, Number.parseInt(pot, 10) || 0)),
    });
    onClose();
  };
  return (
    <div
      className="chat-settings-overlay"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="chat-settings-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('chat.trivia.askRoom', { defaultValue: 'Ask the room' })}
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <h3 className="chat-settings-title">
          {t('chat.trivia.askTitle', { defaultValue: '🎓 Ask the room' })}
        </h3>
        <label className="chat-settings-label">
          {t('chat.trivia.questionLabel', { defaultValue: 'Question' })}
          <input
            className="chat-input"
            type="text"
            maxLength={200}
            placeholder={t('chat.trivia.questionPlaceholder', {
              defaultValue: 'Which album did Aphex Twin release in 1992?',
            })}
            autoComplete="off"
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </label>
        <label className="chat-settings-label">
          {t('chat.trivia.answerLabel', { defaultValue: 'Answer' })}{' '}
          <span className="chat-settings-hint">
            {t('chat.trivia.answerHint', {
              defaultValue:
                "kept secret: only its fingerprint is shared; spelling and caps don't matter",
            })}
          </span>
          <input
            className="chat-input"
            type="text"
            maxLength={120}
            placeholder="Selected Ambient Works 85-92"
            autoComplete="off"
            value={a}
            onChange={(e) => setA(e.target.value)}
          />
        </label>
        <label className="chat-settings-label">
          {t('chat.trivia.potLabel', { defaultValue: 'Pot' })}{' '}
          <span className="chat-settings-hint">
            {t('chat.trivia.potHint', {
              defaultValue: '🪙 from your bank to the winner (0–500, optional)',
            })}
          </span>
          <input
            className="chat-input"
            type="number"
            min={0}
            max={500}
            placeholder="0"
            autoComplete="off"
            value={pot}
            onChange={(e) => setPot(e.target.value)}
          />
        </label>
        <div className="chat-settings-actions">
          <button type="button" className="modal-button modal-button--secondary" onClick={onClose}>
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button type="button" className="modal-button modal-button--primary" onClick={ask}>
            {t('chat.trivia.askRoom', { defaultValue: 'Ask the room' })}
          </button>
        </div>
      </div>
    </div>
  );
}
