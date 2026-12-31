/** the tray that comes out from under the deck: what's next, the words, or the menu */

import { type CSSProperties, type ReactNode, useEffect, useRef } from 'react';

import { visiting } from '@/platform/share-visit';

import type { Choice } from '../choices';

import { upcoming } from '../../../../-engine/queue';
import { sheetStyle } from '../../../../-skins/rack/look';
import { ListenTogetherButton } from '../../../social/listen-together';
import { LyricsPanel } from '../../lyrics-panel';
import { QueueActions, QueueList } from '../../queue-list';
import sk from '../skins.module.css';
import { RackKey, useRack } from './parts';
import s from './rack.module.css';

export type TrayPage = { kind: 'queue' | 'lyrics' } | { kind: 'menu'; path: readonly string[] };

export const SPEAKERS = 'speakers';

/** the menu ``path`` leads to, and its name */
export function menuAt(
  all: readonly Choice[],
  path: readonly string[],
): { title: string; lines: readonly Choice[] } {
  let at = { title: 'Menu', lines: all };
  for (const key of path) {
    if (key === SPEAKERS) {
      const [other, here] = ['on', 'out'].map((k) => all.find((c) => c.key === k)?.more ?? []);
      const second = here.map((c, i) => ({
        ...c,
        key: `out ${c.key}`,
        line: !i && !!other.length,
      }));
      at = { title: 'Speakers', lines: [...other, ...second] };
      continue;
    }
    const next = at.lines.find((c) => c.key === key);
    if (!next?.more) break;
    at = { title: next.label, lines: next.more };
  }
  return at;
}

function Menu({
  lines,
  onInto,
  onDone,
}: {
  lines: readonly Choice[];
  onInto: (key: string) => void;
  onDone: () => void;
}) {
  return (
    <ul className={s.menu}>
      {lines.map((c, i) => (
        <li key={c.key} data-line={c.line && i ? 'true' : undefined}>
          <button
            type="button"
            title={c.title}
            aria-pressed={c.on}
            aria-haspopup={c.more ? 'menu' : undefined}
            disabled={c.disabled}
            onClick={() => {
              if (c.more) onInto(c.key);
              else {
                c.onPick?.();
                if (!c.keepOpen) onDone();
              }
            }}
            data-nav
          >
            <i className={s.lamp} data-on={c.on ? 'true' : undefined} aria-hidden="true" />
            <span>{c.label}</span>
            {c.detail ? <em>{c.detail}</em> : null}
            {c.more ? <b aria-hidden="true">›</b> : null}
          </button>
        </li>
      ))}
    </ul>
  );
}

export function Tray({
  page,
  choices,
  onPage,
}: {
  page: TrayPage;
  choices: readonly Choice[];
  onPage: (page: TrayPage | null) => void;
}) {
  const { p, look } = useRack();
  const { state } = p;
  const box = useRef<HTMLElement>(null);
  // a remote or a keyboard goes on in here, and back to where it was after
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    box.current?.focus({ preventScroll: true });
    return () => {
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  }, []);
  const close = () => onPage(null);
  let title = 'Up next';
  let body: ReactNode;
  if (page.kind === 'menu') {
    const at = menuAt(choices, page.path);
    title = at.title;
    body = (
      <Menu
        lines={at.lines}
        onInto={(key) => onPage({ kind: 'menu', path: [...page.path, key] })}
        onDone={close}
      />
    );
  } else if (page.kind === 'lyrics') {
    title = 'Lyrics';
    body = <LyricsPanel state={state} />;
  } else {
    body = (
      <>
        {visiting() ? null : (
          <div className={s.queueTop}>
            <QueueActions state={state} />
            <ListenTogetherButton />
          </div>
        )}
        {upcoming(state.queue).length ? (
          <QueueList state={state} times />
        ) : (
          <p className={s.none}>Nothing comes after this one</p>
        )}
      </>
    );
  }
  const back = page.kind === 'menu' && page.path.length > 0;
  return (
    <section
      ref={box}
      className={`${s.plate} ${s.tray}`}
      role="dialog"
      aria-label={title}
      tabIndex={-1}
    >
      <header className={s.trayTop}>
        {back ? (
          <RackKey
            label="Back"
            onClick={() => onPage({ kind: 'menu', path: page.path.slice(0, -1) })}
          >
            BACK
          </RackKey>
        ) : null}
        <h2 className={s.print}>{title}</h2>
        <RackKey label={`Close ${title}`} onClick={close}>
          CLOSE
        </RackKey>
      </header>
      <div
        className={`${s.well} ${sk.skinned} ${s.sheet}`}
        style={sheetStyle(look) as CSSProperties}
        data-kind={page.kind}
      >
        {body}
      </div>
    </section>
  );
}
