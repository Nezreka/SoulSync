/** what an old window is made of: its keys, tabs, frames and menus */

import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';

import type { OldLook } from '../../../../-skins/desktop/look';
import type { Motor } from '../../../../-skins/desktop/motor';

import { type IconName, oldIcon } from '../../../../-skins/desktop/icons';
import s from './desktop.module.css';

export interface Old {
  look: OldLook;
  /** one dot of the old screen in css pixels */
  dot: number;
  motor: Motor;
}
const OldContext = createContext<Old | null>(null);
export const OldProvider = OldContext.Provider;
export function useOld(): Old {
  const old = useContext(OldContext);
  if (!old) throw new Error('no desktop here');
  return old;
}

/** ``n`` dots, for a style */
export const dots = (n: number) => `calc(var(--d) * ${n})`;

export function OldImage({ name, faint }: { name: IconName; faint?: boolean }) {
  const icon = oldIcon(name);
  return (
    <svg
      className={s.image}
      viewBox={`0 0 ${icon.w} ${icon.h}`}
      style={{ width: dots(icon.w), height: dots(icon.h) }}
      data-faint={faint ? 'true' : undefined}
      aria-hidden="true"
    >
      {icon.paths.map((p) => (
        <path key={p.fill} d={p.d} fill={icon.plain ? 'currentColor' : p.fill} />
      ))}
    </svg>
  );
}

/** a key goes in while it's held, and stays in when it's on */
export function OldKey({
  label,
  title,
  className,
  on,
  disabled,
  onClick,
  children,
}: {
  label: string;
  title?: string;
  className?: string;
  on?: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className={className ? `${s.key} ${className}` : s.key}
      aria-label={label}
      title={title ?? label}
      aria-pressed={on}
      disabled={disabled}
      onClick={onClick}
      data-nav
    >
      <span className={s.keyTop}>{children}</span>
    </button>
  );
}

const CORNER = {
  close:
    'M0 0h2v1h-2zM7 0h2v1h-2zM1 1h2v1h-2zM6 1h2v1h-2zM2 2h2v1h-2zM5 2h2v1h-2zM3 3h3v1h-3zM3 4h3v1h-3zM2 5h2v1h-2zM5 5h2v1h-2zM1 6h2v1h-2zM6 6h2v1h-2zM0 7h2v1h-2zM7 7h2v1h-2z',
  full: 'M0 0h9v2h-9zM0 2h1v7h-1zM8 2h1v7h-1zM1 8h7v1h-7z',
  less: 'M2 0h7v2h-7zM2 2h1v1h-1zM8 2h1v4h-1zM6 5h2v1h-2zM0 3h7v2h-7zM0 5h1v4h-1zM6 5h1v4h-1zM1 8h5v1h-5z',
  down: 'M0 7h7v2h-7z',
} as const;

/** a little key of a title bar */
export function CornerKey({
  what,
  label,
  onClick,
}: {
  what: keyof typeof CORNER;
  label: string;
  onClick: () => void;
}) {
  return (
    <OldKey label={label} className={s.corner} onClick={onClick}>
      <svg className={s.cornerMark} viewBox="0 0 9 9" aria-hidden="true">
        <path d={CORNER[what]} fill="currentColor" />
      </svg>
    </OldKey>
  );
}

export function Tick() {
  return (
    <svg className={s.tick} viewBox="0 0 9 7" aria-hidden="true">
      <path
        d="M0 2h1v3h-1zM1 3h1v3h-1zM2 4h1v3h-1zM3 3h1v3h-1zM4 2h1v3h-1zM5 1h1v3h-1zM6 0h1v3h-1z"
        fill="currentColor"
      />
    </svg>
  );
}

const RING =
  '....ssss....|..sskkkkss..|.skkppppkkl.|.skppppppnl.|skpppxxpppnl|skppxxxxppnl|skppxxxxppnl|skpppxxpppnl|.skppppppnl.|.snnppppnnl.|..llnnnnll..|....llll....';
const ring = Object.entries({
  s: 'shade',
  k: 'dark',
  l: 'light',
  n: 'near',
  p: 'paper',
  x: 'paper-ink',
}).map(([letter, colour]) => ({
  letter,
  colour,
  d: RING.split('|')
    .flatMap((row, y) =>
      Array.from(row.matchAll(new RegExp(`${letter}+`, 'g')), (run) => {
        const n = run[0].length;
        return `M${run.index} ${y}h${n}v1h-${n}z`;
      }),
    )
    .join(''),
}));

/** one of several: a round one */
export function OldRadio({
  label,
  on,
  onPick,
}: {
  label: string;
  on: boolean;
  onPick: () => void;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={on}
      className={s.switch}
      onClick={onPick}
      data-nav
    >
      <svg className={s.ring} viewBox="0 0 12 12" aria-hidden="true">
        {ring.map((r) => (
          <path
            key={r.letter}
            d={r.d}
            fill={`rgb(var(--o-${r.letter === 'x' && !on ? 'paper' : r.colour}))`}
          />
        ))}
      </svg>
      {label}
    </button>
  );
}

/** yes or no: a square one. without ``onPick`` it only says so */
export function OldCheck({
  label,
  on,
  disabled,
  onPick,
}: {
  label: string;
  on: boolean;
  disabled?: boolean;
  onPick?: () => void;
}) {
  const inside = (
    <>
      <span className={s.checkBox}>{on ? <Tick /> : null}</span>
      {label}
    </>
  );
  if (!onPick)
    return (
      <span className={s.switch} role="img" aria-label={`${label}: ${on ? 'yes' : 'no'}`}>
        {inside}
      </span>
    );
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={on}
      className={s.switch}
      disabled={disabled}
      onClick={onPick}
      data-nav
    >
      {inside}
    </button>
  );
}

/** a frame with its name in the top edge */
export function OldGroup({ name, children }: { name: string; children: ReactNode }) {
  return (
    <fieldset className={s.group}>
      <legend>{name}</legend>
      {children}
    </fieldset>
  );
}

export function Lamp({ on }: { on: boolean }) {
  return <span className={s.lamp} data-on={on ? 'true' : undefined} aria-hidden="true" />;
}

/** a line of a menu */
export interface OldChoice {
  key: string;
  label: string;
  /** on the right: what it's set to */
  detail?: string;
  /** a word more, under the pointer */
  title?: string;
  on?: boolean;
  disabled?: boolean;
  /** it stays open after this one: a switch you may want to see change */
  keepOpen?: boolean;
  /** a line pressed in above it */
  line?: boolean;
  /** opens a menu of its own beside it */
  more?: OldChoice[];
  onPick?: () => void;
}

const rowsOf = (el: HTMLElement | null) =>
  [...(el?.children ?? [])]
    .map((row) => row.querySelector<HTMLElement>(':scope > button'))
    .filter((b): b is HTMLElement => !!b && !(b as HTMLButtonElement).disabled);

/**
 * a menu, with menus beside its lines. the arrow keys go through it as they
 * always did: down and up, right into one, left out of it again.
 */
export function OldMenu({
  label,
  choices,
  nested,
  onDone,
  onBeside,
}: {
  label: string;
  choices: OldChoice[];
  /** it's beside a line of another one */
  nested?: boolean;
  /** everything shuts. ``back``: only this one, by its key */
  onDone: (back?: boolean) => void;
  /** left and right at the edge: the menu next to it */
  onBeside?: (by: 1 | -1) => void;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const [side, setSide] = useState<'right' | 'left' | 'under'>('right');

  useEffect(() => {
    if (nested) rowsOf(root.current)[0]?.focus();
    else root.current?.focus();
  }, [nested]);

  // beside its line, wherever there's room for it
  useLayoutEffect(() => {
    const el = root.current;
    if (!nested || !el) return;
    const row = el.parentElement!.getBoundingClientRect();
    const wide = el.getBoundingClientRect().width;
    if (row.right + wide <= window.innerWidth) setSide('right');
    else setSide(row.left - wide >= 0 ? 'left' : 'under');
  }, [nested]);

  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const rows = rowsOf(root.current);
    const at = rows.indexOf(document.activeElement as HTMLElement);
    const go = (to: number) => rows[(to + rows.length) % rows.length]?.focus();
    const line = at < 0 ? null : choices.find((c) => c.key === rows[at].dataset.key);
    const act: Record<string, () => void> = {
      ArrowDown: () => go(at + 1),
      ArrowUp: () => go(at < 0 ? -1 : at - 1),
      Home: () => go(0),
      End: () => go(-1),
      ArrowRight: () => (line?.more ? setOpen(line.key) : onBeside?.(1)),
      ArrowLeft: () => (nested ? onDone(true) : onBeside?.(-1)),
      Escape: () => onDone(true),
    };
    if (!act[e.key]) return;
    e.preventDefault();
    e.stopPropagation();
    act[e.key]();
  };

  return (
    <div
      ref={root}
      className={s.menu}
      role="menu"
      aria-label={label}
      tabIndex={-1}
      data-side={nested ? side : undefined}
      onKeyDown={onKeyDown}
    >
      {choices.map((c) => (
        <div
          key={c.key}
          role="none"
          className={s.menuRow}
          data-line={c.line ? 'true' : undefined}
          // a menu beside a line comes by itself under a mouse. a finger taps
          onPointerEnter={(e) => e.pointerType === 'mouse' && setOpen(c.more ? c.key : null)}
        >
          <button
            type="button"
            role={c.on === undefined ? 'menuitem' : 'menuitemcheckbox'}
            aria-checked={c.on}
            aria-haspopup={c.more ? 'menu' : undefined}
            aria-expanded={c.more ? open === c.key : undefined}
            title={c.title}
            disabled={c.disabled}
            data-key={c.key}
            data-nav
            onClick={() => {
              if (c.more) return setOpen(c.key);
              if (!c.keepOpen) onDone();
              c.onPick?.();
            }}
          >
            <span className={s.menuTick}>{c.on ? <Tick /> : null}</span>
            <span className={s.menuName}>{c.label}</span>
            {c.detail ? <span className={s.menuDetail}>{c.detail}</span> : null}
            {c.more ? <span className={s.menuMore} aria-hidden="true" /> : null}
          </button>
          {c.more && open === c.key ? (
            <OldMenu
              label={c.label}
              choices={c.more}
              nested
              onDone={(back) => {
                if (!back) return onDone();
                setOpen(null);
                rowsOf(root.current)
                  .find((b) => b.dataset.key === c.key)
                  ?.focus();
              }}
              onBeside={onBeside}
            />
          ) : null}
        </div>
      ))}
    </div>
  );
}
