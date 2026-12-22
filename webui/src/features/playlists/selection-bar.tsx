/** the bar over a list of songs while some are ticked: how many, all of them,
 *  what to do with them, and done. */

import s from './selection-bar.module.css';

export interface SelectionAction {
  label: string;
  title?: string;
  danger?: boolean;
  disabled?: boolean;
  /** the button, for a menu that opens from it */
  run: (button: HTMLElement) => void;
}

export function SelectionBar({
  count,
  allPicked,
  busy = false,
  actions,
  onToggleAll,
  onClear,
}: {
  count: number;
  allPicked: boolean;
  busy?: boolean;
  actions: readonly SelectionAction[];
  onToggleAll: () => void;
  onClear: () => void;
}) {
  return (
    <div className={s.bar} role="toolbar" aria-label="Selected songs">
      <span className={s.count} role="status">
        {count ? `${count.toLocaleString()} selected` : 'Pick songs'}
      </span>
      <button type="button" className={s.quiet} onClick={onToggleAll} data-nav>
        {allPicked ? 'Select none' : 'Select all'}
      </button>
      <span className={s.actions}>
        {actions.map((a) => (
          <button
            key={a.label}
            type="button"
            className={s.action}
            data-danger={a.danger || undefined}
            title={a.title}
            disabled={busy || !count || a.disabled}
            onClick={(e) => a.run(e.currentTarget)}
            data-nav
          >
            {a.label}
          </button>
        ))}
      </span>
      <button type="button" className={s.quiet} onClick={onClear} data-nav>
        Done
      </button>
    </div>
  );
}

/** the box on a row. ``className`` is the list's: where it goes and its size */
export function SongTick({
  title,
  picked,
  className,
  onTick,
}: {
  title: string;
  picked: boolean;
  className: string;
  onTick: (range: boolean) => void;
}) {
  return (
    <input
      type="checkbox"
      className={`${s.tick} ${className}`}
      checked={picked}
      aria-label={`Select ${title}`}
      // the click says whether shift was down, a change doesn't
      onChange={() => undefined}
      onClick={(e) => onTick(e.shiftKey)}
    />
  );
}
