/** the dials beside the equalizer: what its bands can't do */

import { useState } from 'react';

import { anyEffect, type EffectId, EFFECTS, type Effects, NO_EFFECTS } from '../../-engine/effects';
import { setEffects } from '../../-engine/eq';
import s from './eq-panel.module.css';
import { FROM, type Knob, SWEEP, useKnob } from './knob';

const HINT = 'Pull a dial up or down, or click it. They work with the bands off too.';
const BALANCE = 'Which side is louder. It stays in the middle when you let go near it.';

const point = (r: number, at: number) => {
  const a = ((FROM + SWEEP * at) * Math.PI) / 180;
  return `${(50 + r * Math.cos(a)).toFixed(2)} ${(50 + r * Math.sin(a)).toFixed(2)}`;
};
function arc(from: number, to: number) {
  const [a, b] = from < to ? [from, to] : [to, from];
  return `M ${point(44, a)} A 44 44 0 ${(b - a) * SWEEP > 180 ? 1 : 0} 1 ${point(44, b)}`;
}

function Dial(props: Knob & { shown: string; onSay: () => void }) {
  const { label, value, middle, shown, onSay } = props;
  const { held, props: turned } = useKnob<HTMLDivElement>(props);
  const from = middle ? 0.5 : 0;
  const on = Math.abs(value - from) > 0.004;
  return (
    <div
      {...turned}
      className={s.dial}
      data-on={on ? 'true' : undefined}
      data-held={held ? 'true' : undefined}
      onPointerEnter={onSay}
      onFocus={onSay}
    >
      <svg viewBox="0 0 100 100" aria-hidden="true">
        <path className={s.dialWay} d={arc(0, 1)} />
        {on ? <path className={s.dialAt} d={arc(from, value)} /> : null}
        <circle className={s.dialCap} cx="50" cy="50" r="33" />
        <path className={s.dialMark} d={`M ${point(24, value)} L ${point(31, value)}`} />
        <text className={s.dialText} x="50" y="51">
          {shown}
        </text>
      </svg>
      <span>{label}</span>
    </div>
  );
}

const sideOf = (b: number) => (b ? `${Math.abs(b)}% to the ${b < 0 ? 'left' : 'right'}` : 'Middle');

export function EffectDials({ set }: { set: Effects }) {
  const [last, setLast] = useState<EffectId | 'balance' | null>(null);
  const said = last === 'balance' ? BALANCE : (EFFECTS.find((e) => e.id === last)?.says ?? HINT);
  const { balance } = set;
  return (
    <div className={s.effects} role="group" aria-label="Effects">
      <div className={s.head}>
        <span className={s.title}>Effects</span>
        {anyEffect(set) ? (
          <button type="button" className={s.button} onClick={() => setEffects(NO_EFFECTS)}>
            All off
          </button>
        ) : null}
      </div>
      <div className={s.dials}>
        {EFFECTS.map(({ id, label }) => (
          <Dial
            key={id}
            label={label}
            value={set[id] / 100}
            shown={set[id] ? String(set[id]) : 'Off'}
            says={(v) => (v ? `${Math.round(v * 100)}` : 'Off')}
            onSay={() => setLast(id)}
            onClick={() => setEffects({ [id]: set[id] ? 0 : 50 })}
            onTurn={(v) => setEffects({ [id]: v * 100 })}
          />
        ))}
        <Dial
          label="Balance"
          middle
          value={(balance + 100) / 200}
          shown={balance ? `${balance < 0 ? 'L' : 'R'} ${Math.abs(balance)}` : 'Mid'}
          says={() => sideOf(balance)}
          onSay={() => setLast('balance')}
          onClick={() => setEffects({ balance: 0 })}
          onTurn={(v) => setEffects({ balance: v * 200 - 100 })}
        />
      </div>
      <p className={s.said}>{said}</p>
    </div>
  );
}
