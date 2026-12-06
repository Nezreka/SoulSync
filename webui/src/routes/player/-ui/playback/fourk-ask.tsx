/**
 * "Convert this 4K file?": when auto quality would have to convert a 4K file
 * for this screen, the server asks first (core/player/auto_quality.py, the
 * admin's four_k rule). The player waits on this answer: convert, play the
 * original (when the device might manage it), or ask for a smaller copy in
 * another library. "Remember for this device" keeps the answer.
 */

import { useState, useSyncExternalStore } from 'react';

import { apiClient, refusalText } from '@/app/api-client';

import { rememberFourK } from '../../-engine/auto-caps';
import { Sheet } from '../sheet';
import s from '../sheet.module.css';

export interface FourKQuestion {
  reason: string;
  quality: string;
  height?: number;
  item_id?: number;
  options: ('convert' | 'original' | 'get_copy')[];
  copy?: { library_id: number; library: string } | null;
  never?: boolean;
  message: string;
}

export type FourKAnswer = 'convert' | 'original' | null;

let current: { q: FourKQuestion; done: (a: FourKAnswer) => void } | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

/** asks, and resolves with the answer (null: not now) */
export function askFourK(q: FourKQuestion): Promise<FourKAnswer> {
  return new Promise((resolve) => {
    current?.done(null);
    current = {
      q,
      done: (a) => {
        current = null;
        emit();
        resolve(a);
      },
    };
    emit();
  });
}

export function FourKAskHost() {
  const open = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => current,
    () => current,
  );
  const [remember, setRemember] = useState(false);
  const [copy, setCopy] = useState<'idle' | 'asking' | 'asked' | string>('idle');
  if (!open) return null;
  const { q, done } = open;
  const answer = (a: FourKAnswer) => {
    if (remember && a) rememberFourK(a);
    setCopy('idle');
    done(a);
  };
  const askCopy = async () => {
    if (!q.copy || !q.item_id) return;
    setCopy('asking');
    try {
      await apiClient
        .post('video/downloads/quality/copies', {
          json: { media_id: q.item_id, media_source: 'library', library_id: q.copy.library_id },
        })
        .json();
      setCopy('asked');
    } catch (e) {
      setCopy(await refusalText(e, 'Could not ask for it'));
    }
  };
  const has = (o: FourKQuestion['options'][number]) => q.options.includes(o);
  return (
    <Sheet
      title={q.never ? 'This server doesn’t convert 4K' : 'Convert this 4K video?'}
      onClose={() => answer(null)}
      footer={
        <>
          <button type="button" className={s.btn} onClick={() => answer(null)} data-nav>
            Not now
          </button>
          {has('original') ? (
            <button type="button" className={s.btn} onClick={() => answer('original')} data-nav>
              Play the original
            </button>
          ) : null}
          {has('convert') ? (
            <button
              type="button"
              className={s.btnPrimary}
              onClick={() => answer('convert')}
              data-nav
            >
              Convert to {q.quality}
            </button>
          ) : null}
        </>
      }
    >
      <p>{q.message}</p>
      {has('get_copy') && q.copy ? (
        <p>
          {copy === 'asked' ? (
            `Asked for a copy in ${q.copy.library}. Next time it plays without converting.`
          ) : (
            <button
              type="button"
              className={s.btn}
              disabled={copy === 'asking'}
              onClick={() => void askCopy()}
              data-nav
            >
              {copy === 'asking' ? 'Asking…' : `Get a copy in ${q.copy.library}`}
            </button>
          )}
          {copy !== 'idle' && copy !== 'asking' && copy !== 'asked' ? ` ${copy}` : null}
        </p>
      ) : null}
      {has('convert') || has('original') ? (
        <label>
          <input
            type="checkbox"
            checked={remember}
            onChange={(e) => setRemember(e.target.checked)}
          />{' '}
          Remember for this device
        </label>
      ) : null}
    </Sheet>
  );
}
