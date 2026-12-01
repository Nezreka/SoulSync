/**
 * the reaction tray: a glass capsule of the quick six and a "+" that opens
 * the other twelve. each one plays as the tray opens, one after another,
 * and lifts under the pointer or focus. arrows move along it, 1 to 6 pick
 * the quick ones, escape closes it.
 *
 * ReactionPicker is the tray hung off a button (a comment's add reaction).
 */

import { useEffect, useRef, useState, type ReactNode } from 'react';

import { AnimatedEmoji } from './animated-emoji';
import { QUICK, REACTIONS } from './reactions';
import e from './social.module.css';

function TrayButton({
  id,
  label,
  index,
  on,
  opened,
  size,
  onPick,
}: {
  id: string;
  label: string;
  index: number;
  on: boolean;
  opened: number;
  size: number;
  onPick: (id: string) => void;
}) {
  const [hover, setHover] = useState(0);
  return (
    <button
      type="button"
      role="menuitemradio"
      aria-checked={on}
      aria-label={label}
      title={label}
      className={e.trayBtn}
      data-on={on ? 'true' : undefined}
      style={{ animationDelay: `${index * 32}ms` }}
      onPointerEnter={() => setHover((n) => n + 1)}
      onFocus={() => setHover((n) => n + 1)}
      onClick={() => onPick(id)}
      data-nav
    >
      <AnimatedEmoji
        id={id}
        size={size}
        play="once"
        replay={`${opened}:${hover}`}
        delay={index * 45}
      />
    </button>
  );
}

export function ReactionTray({
  onPick,
  selected,
  onClose,
  label = 'React',
  size = 34,
  autoFocus,
  className,
  placement,
}: {
  onPick: (id: string) => void;
  /** reactions shown as chosen (yours) */
  selected?: readonly string[] | string | null;
  onClose?: () => void;
  label?: string;
  size?: number;
  autoFocus?: boolean;
  className?: string;
  /** hung off a button: which side of it */
  placement?: 'above' | 'below';
}) {
  const [more, setMore] = useState(false);
  const [opened] = useState(() => Date.now());
  const root = useRef<HTMLDivElement>(null);
  const chosen = new Set(
    Array.isArray(selected) ? selected : typeof selected === 'string' ? [selected] : [],
  );
  const quick = REACTIONS.filter((r) => QUICK.includes(r.id));
  const rest = REACTIONS.filter((r) => !QUICK.includes(r.id));
  // anything chosen among the twelve keeps them open
  const restOpen = more || rest.some((r) => chosen.has(r.id));

  useEffect(() => {
    if (autoFocus)
      root.current?.querySelector<HTMLElement>('button')?.focus({ preventScroll: true });
  }, [autoFocus]);

  const onKey = (ev: React.KeyboardEvent<HTMLDivElement>) => {
    const buttons = [...(root.current?.querySelectorAll<HTMLElement>('button') ?? [])];
    const at = buttons.indexOf(document.activeElement as HTMLElement);
    const step: Record<string, number> = {
      ArrowRight: 1,
      ArrowDown: 1,
      ArrowLeft: -1,
      ArrowUp: -1,
    };
    if (ev.key === 'Escape' && onClose) {
      ev.preventDefault();
      ev.stopPropagation();
      onClose();
    } else if (step[ev.key] !== undefined && buttons.length) {
      ev.preventDefault();
      ev.stopPropagation();
      const next = at < 0 ? 0 : (at + step[ev.key] + buttons.length) % buttons.length;
      buttons[next].focus();
    } else if (/^[1-6]$/.test(ev.key)) {
      ev.preventDefault();
      ev.stopPropagation();
      onPick(QUICK[Number(ev.key) - 1]);
    }
  };

  return (
    <div
      ref={root}
      className={className ? `${e.tray} ${className}` : e.tray}
      role="menu"
      aria-label={label}
      data-more={restOpen ? 'true' : undefined}
      data-placement={placement}
      onKeyDown={onKey}
    >
      <div className={e.trayRow}>
        {quick.map((r, i) => (
          <TrayButton
            key={r.id}
            id={r.id}
            label={r.label}
            index={i}
            on={chosen.has(r.id)}
            opened={opened}
            size={size}
            onPick={onPick}
          />
        ))}
        {restOpen ? null : (
          <button
            type="button"
            role="menuitem"
            className={e.trayMore}
            aria-label="More reactions"
            title="More reactions"
            onClick={() => setMore(true)}
            data-nav
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
        )}
      </div>
      {restOpen ? (
        <div className={e.trayRest}>
          {rest.map((r, i) => (
            <TrayButton
              key={r.id}
              id={r.id}
              label={r.label}
              index={i}
              on={chosen.has(r.id)}
              opened={opened}
              size={Math.round(size * 0.86)}
              onPick={onPick}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** a button that opens the tray beside it; a click outside closes it */
export function ReactionPicker({
  onPick,
  selected,
  label,
  button,
  buttonClass,
  closeOnPick = true,
  placement = 'above',
}: {
  onPick: (id: string) => void;
  selected?: readonly string[] | string | null;
  label: string;
  button: ReactNode;
  buttonClass?: string;
  closeOnPick?: boolean;
  placement?: 'above' | 'below';
}) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLSpanElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (ev: MouseEvent) => {
      if (!wrap.current?.contains(ev.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', away);
    return () => document.removeEventListener('mousedown', away);
  }, [open]);
  const close = () => {
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  };
  return (
    <span className={e.picker} ref={wrap}>
      <button
        ref={trigger}
        type="button"
        className={buttonClass}
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        data-nav
      >
        {button}
      </button>
      {open ? (
        <ReactionTray
          className={e.pickerTray}
          label={label}
          selected={selected}
          autoFocus
          size={30}
          onClose={close}
          onPick={(id) => {
            onPick(id);
            if (closeOnPick) close();
          }}
          placement={placement}
        />
      ) : null}
    </span>
  );
}
