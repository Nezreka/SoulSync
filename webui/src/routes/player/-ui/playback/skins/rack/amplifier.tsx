/** the amplifier: two needles, the effects as knobs, and the volume */

import { useMemo } from 'react';

import type { EffectId } from '../../../../-engine/effects';

import { MAX_VOLUME } from '../../../../-engine/engine';
import { setEffects, useEqState } from '../../../../-engine/eq';
import { css } from '../../../../-skins/color';
import { vuHand, vuPlate } from '../../../../-skins/pen';
import { Keep } from '../../../../-skins/scene';
import { getEngine } from '../../use-player';
import { Plate, RackKey, RackKnob, useRack } from './parts';
import s from './rack.module.css';
import { useSharp } from './sharp';

/** left and right, as they're heard */
function Meters() {
  const { look, motor } = useRack();
  const keep = useMemo(() => new Keep(), []);
  const ref = useSharp((g, w, h) => {
    const gap = Math.max(6, w * 0.022);
    const box = { y: 0, w: (w - gap) / 2, h };
    const [left, right] = [
      { ...box, x: 0 },
      { ...box, x: box.w + gap },
    ];
    keep.scale = g.getTransform().a;
    g.clearRect(0, 0, w, h);
    const key = [look.face, look.mark, look.needle].map((c) => css(c)).join();
    keep.layer(g, 'plates', key, w, h, (own) => {
      vuPlate(own, left, look, 'LEFT');
      vuPlate(own, right, look, 'RIGHT');
    });
    vuHand(g, left, look, motor.clock.left.at);
    vuHand(g, right, look, motor.clock.right.at);
  });
  return (
    <div className={s.meters} aria-hidden="true">
      <canvas ref={ref} />
    </div>
  );
}

const KNOBS: readonly [EffectId, string][] = [
  ['bass', 'Bass'],
  ['punch', 'Punch'],
  ['air', 'Air'],
  ['width', 'Width'],
  ['room', 'Room'],
];
const sideOf = (b: number) => (b ? `${b < 0 ? 'L' : 'R'} ${Math.abs(b)}` : 'Middle');

export function Amplifier({
  elsewhere,
  menu,
  onSpeakers,
  onMenu,
}: {
  /** it plays on something else than this browser */
  elsewhere: boolean;
  /** the menu is open */
  menu: boolean;
  /** null: there's nothing to pick */
  onSpeakers: (() => void) | null;
  onMenu: () => void;
}) {
  const { p } = useRack();
  const { volume, muted } = p.state;
  const engine = getEngine();
  const { profiles, device } = useEqState();
  const { effects } = profiles[device];
  const loud = muted ? 0 : volume;
  const percent = `${Math.round(loud * 100)}%`;
  return (
    <Plate name="Amplifier" className={s.amp}>
      <Meters />
      <div className={s.knobs}>
        {KNOBS.map(([id, label]) => (
          <RackKnob
            key={id}
            label={label}
            value={effects[id] / 100}
            says={(v) => (v < 0.005 ? 'Off' : `${Math.round(v * 100)}`)}
            onTurn={(v) => setEffects({ [id]: v * 100 })}
          />
        ))}
        <RackKnob
          label="Balance"
          middle
          value={(effects.balance + 100) / 200}
          says={(v) => sideOf(Math.round(v * 200 - 100))}
          onTurn={(v) => setEffects({ balance: v * 200 - 100 })}
        />
      </div>
      <div className={s.loud}>
        <RackKnob
          label="Volume"
          big
          value={loud / MAX_VOLUME}
          full={1 / MAX_VOLUME}
          says={() => percent}
          onTurn={(v) => {
            if (muted) engine.setMuted(false);
            engine.setVolume(Math.round(v * MAX_VOLUME * 100) / 100);
          }}
        />
      </div>
      <div className={s.low}>
        <RackKey
          label="Back to the bar (keeps playing)"
          title="Put it away (keeps playing)"
          lamp
          onClick={p.onClose}
        >
          POWER
        </RackKey>
        {onSpeakers ? (
          <RackKey
            label="Speakers"
            title="Play on something else"
            lamp={elsewhere}
            wide={1.2}
            onClick={onSpeakers}
          >
            SPEAKERS
          </RackKey>
        ) : null}
        <RackKey label="Skins" title="Skins (s)" onClick={p.onSkins}>
          SKINS
        </RackKey>
        <RackKey label="Menu" pressed={menu} onClick={onMenu}>
          MENU
        </RackKey>
      </div>
    </Plate>
  );
}
