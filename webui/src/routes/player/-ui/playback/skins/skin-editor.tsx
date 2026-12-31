/** what can be changed on any skin. the first change to one of ours makes a copy that's yours */

import type { ReactNode } from 'react';

import type { AmbientColors } from '@/lib/visualizer';

import type { Skin, SkinBack } from '../../../-skins/skin';

import { css, readColor, type Rgba } from '../../../-skins/color';
import { rename, skins } from '../../../-skins/store';
import s from './skins.module.css';

const BEHIND = [
  ['blur', 'Cover, blurred'],
  ['cover', 'Cover'],
  ['flat', 'One colour'],
  ['fade', 'Fade'],
  ['glow', 'Glow'],
] as const;
const SEEK = [
  ['wave', 'The song'],
  ['line', 'Line'],
  ['dots', 'Dots'],
  ['ticks', 'Ruler'],
] as const;
const LETTERS = [
  ['sans', 'Plain'],
  ['condensed', 'Narrow'],
  ['serif', 'Book'],
  ['mono', 'Typed'],
  ['hand', 'By hand'],
  ['script', 'Script'],
] as const;
const CORNERS = [
  ['0', 'Square'],
  ['8', 'Small'],
  ['22', 'Round'],
  ['44', 'Rounder'],
] as const;

/** what each stage is made of: the part's name in the file, ours for it, and how it comes */
const PARTS: Record<string, readonly (readonly [string, string, string])[]> = {
  polaroid: [
    ['paper', 'Paper', '#F7F3EA'],
    ['pen', 'Pen', '#2B2A33'],
  ],
  vinyl: [
    ['record', 'Record', '#0C0C0E'],
    ['plate', 'Deck', '#3A2616'],
    ['arm', 'Arm', '#D9D4CB'],
  ],
  cassette: [
    ['shell', 'Shell', '#1E2024'],
    ['label', 'Label', '#E9E4D6'],
    ['lines', 'Stripes', '#C24B2E'],
    ['pen', 'Pen', '#24242B'],
    ['window', 'Window', '#0B0C0E'],
    ['reel', 'Reels', '#F1EFEA'],
  ],
  reel: [
    ['plate', 'Machine', '#A9ADB3'],
    ['reel', 'Reels', '#E3E5E8'],
    ['tape', 'Tape', '#4A2C1C'],
    ['face', 'Meters', '#F4EBCF'],
    ['mark', 'Print', '#26221B'],
    ['needle', 'Needles', '#D6402B'],
  ],
  disc: [
    ['disc', 'Disc', '#D7DBE2'],
    ['shine', 'Shine', '#FFFFFF'],
  ],
  meters: [
    ['case', 'Case', '#2A1A10'],
    ['face', 'Faces', '#F6EBCB'],
    ['mark', 'Print', '#2B2116'],
    ['needle', 'Needles', '#B3261E'],
  ],
  tuner: [
    ['case', 'Case', '#24150C'],
    ['face', 'Dial', '#F2D9A0'],
    ['mark', 'Print', '#3A2413'],
    ['needle', 'Needle', '#D6402B'],
  ],
  desktop: [
    ['face', 'Window', '#C4C7CB'],
    ['title', 'Title bar', '#1B2A86'],
    ['title2', 'Title bar, right', '#1B2A86'],
    ['paper', 'Paper', '#FFFFFF'],
    ['ink', 'Words', '#0E0E12'],
    ['played', 'Song, played', '#1414C8'],
    ['ahead', 'Song, ahead', '#2CC9D2'],
    ['glass', 'Glass', '#040A05'],
    ['lamp', 'Lamps', '#22E83C'],
  ],
  globe: [
    ['base', 'Foot', '#4A2F1C'],
    ['snow', 'Snow', '#FFFFFF'],
  ],
};

const hex = (c: Rgba) =>
  `#${c
    .slice(0, 3)
    .map((v) => v.toString(16).padStart(2, '0'))
    .join('')}`;

function Line({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className={s.line} role="group" aria-label={label}>
      <span className={s.lineName}>{label}</span>
      <div className={s.lineBody}>{children}</div>
    </div>
  );
}

function Choice({
  label,
  options,
  picked,
  onPick,
}: {
  label: string;
  options: readonly (readonly [string, string])[];
  picked: string;
  onPick: (key: string) => void;
}) {
  return (
    <Line label={label}>
      {options.map(([key, name]) => (
        <button
          key={key}
          type="button"
          className={s.pill}
          aria-pressed={key === picked}
          onClick={() => onPick(key)}
          data-nav
        >
          {name}
        </button>
      ))}
    </Line>
  );
}

/** a colour that follows the cover, or one of your own */
function Colour({
  label,
  value,
  colors,
  shade = '',
  onPick,
}: {
  label: string;
  value: string;
  colors: AmbientColors;
  /** how dark or light the cover's colour is here, when it wasn't one before */
  shade?: string;
  onPick: (colour: string) => void;
}) {
  // a see-through part stays as see-through as it was
  const clear = /@[\d.]+$/.exec(value)?.[0] ?? '';
  const tail = value.startsWith('$') ? value.replace(/^\$[a-z]+/, '') : shade + clear;
  const now = readColor(value, colors);
  const follows = value.startsWith('$main') ? 1 : value.startsWith('$accent') ? 2 : 0;
  return (
    <div className={s.colour}>
      <label className={s.colourPick}>
        <input
          type="color"
          value={hex(now)}
          onChange={(e) => onPick(e.target.value.toUpperCase() + clear)}
          aria-label={`${label}: pick a colour`}
        />
        <span className={s.chip} style={{ background: css(now) }} />
        {label}
      </label>
      <button
        type="button"
        className={s.small}
        aria-pressed={follows === 1}
        title="The cover's main colour, whatever plays"
        onClick={() => onPick(`$main${tail}`)}
        data-nav
      >
        Cover
      </button>
      <button
        type="button"
        className={s.small}
        aria-pressed={follows === 2}
        title="The cover's second colour, whatever plays"
        onClick={() => onPick(`$accent${tail}`)}
        data-nav
      >
        Cover 2
      </button>
    </div>
  );
}

function backOf(now: SkinBack, kind: string): SkinBack {
  if ((kind === 'glow' || kind === 'fade') && now.colors.length < 2)
    return {
      ...now,
      kind,
      colors: kind === 'glow' ? [now.colors[0], '$main', '$accent'] : ['$main*0.45', now.colors[0]],
    };
  return { ...now, kind };
}

const WHERE: Record<string, readonly string[]> = {
  blur: ['Over it'],
  cover: ['Over it'],
  flat: ['Colour'],
  fade: ['Top', 'Middle', 'Lower', 'Bottom'],
  glow: ['Ground', 'Light', 'Second light', 'Third light'],
};

export function SkinEditor({
  on,
  own,
  colors,
}: {
  on: Skin;
  own: readonly Skin[];
  colors: AmbientColors;
}) {
  const mine = own.some((o) => o.id === on.id);
  const { back } = on;
  const names =
    back.kind === 'fade' && back.colors.length === 2 ? ['Top', 'Bottom'] : WHERE[back.kind];
  const part = (name: string, to: string) => skins.change({ parts: { ...on.parts, [name]: to } });
  const parts = PARTS[on.stage] ?? [];
  return (
    <div className={s.editor}>
      {mine ? (
        <Line label="Name">
          <input
            key={on.id}
            className={s.name}
            defaultValue={on.name}
            maxLength={40}
            aria-label="The skin's name"
            onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
            onBlur={(e) => {
              const text = e.target.value.trim();
              if (!text || text === on.name) return;
              const [next, named] = rename(own, on, text);
              skins.set(named, next);
            }}
          />
        </Line>
      ) : (
        <p className={s.note}>Your first change makes a copy of {on.name} that&apos;s yours.</p>
      )}
      <Choice
        label="Behind it"
        options={BEHIND}
        picked={back.kind}
        onPick={(kind) => skins.change({ back: backOf(back, kind) })}
      />
      <Line label="Background colours">
        {back.colors.map((c, i) => (
          <Colour
            // the place in the list is what it is
            key={i}
            label={names[i] ?? 'Colour'}
            value={c}
            colors={colors}
            shade="*0.45"
            onPick={(to) =>
              skins.change({
                back: { ...back, colors: back.colors.map((x, n) => (n === i ? to : x)) },
              })
            }
          />
        ))}
      </Line>
      <Line label="On top of it">
        <Colour
          label="Played part"
          value={on.accent}
          colors={colors}
          shade="+0.25"
          onPick={(accent) => skins.change({ accent })}
        />
        <Colour
          label="Letters and buttons"
          value={on.ink}
          colors={colors}
          shade="+0.8"
          onPick={(ink) => skins.change({ ink })}
        />
      </Line>
      {parts.length ? (
        <Line label="In the middle">
          {parts.map(([name, label, otherwise]) => (
            <Colour
              key={name}
              label={label}
              value={on.parts[name] ?? otherwise}
              colors={colors}
              onPick={(to) => part(name, to)}
            />
          ))}
        </Line>
      ) : null}
      <Choice
        label="Seek bar"
        options={SEEK}
        picked={on.seek}
        onPick={(seek) => skins.change({ seek })}
      />
      <Choice
        label="Letters"
        options={LETTERS}
        picked={on.font}
        onPick={(font) => skins.change({ font })}
      />
      {on.stage === 'cover' || on.stage === 'type' ? (
        <Choice
          label="Corners"
          options={CORNERS}
          picked={String(on.corner)}
          onPick={(c) => skins.change({ corner: Number(c) })}
        />
      ) : null}
      <Choice
        label="Film grain"
        options={[
          ['off', 'Off'],
          ['on', 'On'],
        ]}
        picked={back.grain ? 'on' : 'off'}
        onPick={(v) => skins.change({ back: { ...back, grain: v === 'on' } })}
      />
    </div>
  );
}
