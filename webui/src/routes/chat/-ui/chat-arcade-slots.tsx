/**
 * the slot machine (chat.js's, same classes). debit first, then settle the
 * win: a spin cut off halfway costs the stake rather than quietly paying.
 * the reels tumble for a beat so it reads as a pull; the result was
 * already decided.
 */
import { useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import { SLOT_PAYS, SLOT_STAKES, slotPayout, slotSpin } from '../-chat.slots';
import { type ArcCtx } from './chat-arcade';

export function SlotMachine({
  c,
  api,
}: {
  c: ArcCtx;
  api: { arcadeBankDelta: (d: number) => Promise<{ balance: number; allowance?: number }> };
}) {
  const { t } = useTranslation();
  const { arc } = c;
  const [reels, setReels] = useState<string[]>(['🍒', '🍋', '🔔']);
  const [stake, setStake] = useState(25);
  const [spinning, setSpinning] = useState(false);
  const [last, setLast] = useState<{ win: number } | null>(null);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearInterval(timer.current);
    },
    [],
  );
  if (!arc.bank) arc.loadBank();
  const bank = arc.bank as { balance: number; allowance?: number } | null;

  const pull = async () => {
    if (spinning) return;
    if (!bank || bank.balance < stake) {
      c.toast(t('chat.arcade.slotNotEnough', { defaultValue: 'Not enough in the bank' }), 'error');
      return;
    }
    setSpinning(true);
    setLast(null);
    let after: { balance: number };
    try {
      after = await api.arcadeBankDelta(-stake);
    } catch (e) {
      setSpinning(false);
      c.toast(
        e instanceof Error
          ? e.message
          : t('chat.arcade.slotBankError', { defaultValue: 'The bank said no' }),
        'error',
      );
      return;
    }
    arc.setBank(after);
    const result = slotSpin();
    const win = slotPayout(result, stake);
    let ticks = 0;
    timer.current = setInterval(() => {
      setReels(slotSpin());
      if (++ticks < 8) return;
      if (timer.current) clearInterval(timer.current);
      timer.current = null;
      setReels(result);
      setSpinning(false);
      setLast({ win });
      if (win > 0)
        void api.arcadeBankDelta(win).then(
          (b) => arc.setBank(b),
          () => undefined,
        );
    }, 90);
  };

  return (
    <div className="chat-slot-wrap">
      <div className={`chat-slot-cab${spinning ? ' chat-slot-cab--spin' : ''}`}>
        <div
          className="chat-slot-reels"
          aria-label={t('chat.arcade.slotReelsAria', {
            defaultValue: 'Reels: {{reels}}',
            reels: reels.join(' '),
          })}
        >
          {reels.map((r, i) => (
            <div className="chat-slot-reel" key={i}>
              {r}
            </div>
          ))}
        </div>
        <div
          className={`chat-slot-verdict${last && last.win > 0 ? ' chat-slot-verdict--win' : ''}`}
          role="status"
        >
          {spinning
            ? '…'
            : last
              ? last.win > 0
                ? `+${last.win.toLocaleString()}`
                : t('chat.arcade.slotNoLuck', { defaultValue: 'no luck' })
              : t('chat.arcade.slotPullToPlay', { defaultValue: 'pull to play' })}
        </div>
      </div>
      <div className="chat-slot-bank">
        <span className="chat-slot-balance">{bank ? bank.balance.toLocaleString() : '…'}</span>
        <span className="chat-slot-banklabel">
          {t('chat.arcade.slotBankNote', {
            defaultValue:
              'in the bank · back up to {{amount}} at midnight if you drop below · winnings are yours',
            amount: (bank?.allowance ?? 10000).toLocaleString(),
          })}
        </span>
      </div>
      <div className="chat-slot-stakes">
        {SLOT_STAKES.map((v) => (
          <button
            key={v}
            type="button"
            className={`chat-arc-btn${v === stake ? ' chat-arc-btn--go' : ''}`}
            aria-pressed={v === stake}
            onClick={() => setStake(v)}
          >
            {v}
          </button>
        ))}
        <button
          type="button"
          className="chat-arc-btn chat-arc-btn--go chat-slot-pull"
          disabled={spinning}
          onClick={() => void pull()}
        >
          {t('chat.arcade.slotPull', { defaultValue: 'Pull' })}
        </button>
      </div>
      <div className="chat-slot-pays">
        {Object.entries(SLOT_PAYS).map(([sym, p]) => (
          <div className="chat-slot-payrow" key={sym}>
            <span>{sym + sym + sym}</span>
            <b>{p.three}×</b>
            <span className="chat-slot-paytwo">{sym + sym}</span>
            <b>{p.two}×</b>
          </div>
        ))}
      </div>
      <div className="chat-arc-note">
        {t('chat.arcade.slotNote', {
          defaultValue:
            'Play money, kept on this machine only. It is not worth anything and cannot be staked against another player: nobody else can see it, so nobody else could trust it.',
        })}
      </div>
    </div>
  );
}
