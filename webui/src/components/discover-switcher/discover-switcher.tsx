/**
 * the row up top of discover, charts and news. one level
 * above discover's own section chips: these are pages, each with its own url,
 * so a deep link and the back button just work. the sidebar keeps Discover lit
 * on all three (shell-bridge.js setActivePageChrome).
 *
 * every page draws its own copy, so the white thumb starts where the last one
 * left it and slides over. a page this profile hid loses its pill (#1909),
 * unless it's the one on screen.
 */

import { type KeyboardEvent, useLayoutEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { useHiddenPages } from '@/platform/features';
import { appURL } from '@/platform/url-base';

import s from './discover-switcher.module.css';

export type DiscoverSwitcherPage = 'discover' | 'charts' | 'news';

export const DISCOVER_SWITCHER_PAGES: ReadonlyArray<{
  id: DiscoverSwitcherPage;
  path: string;
  label: string;
}> = [
  {
    id: 'discover',
    path: '/discover',
    get label() {
      return i18nT('nav.discover.title', { defaultValue: 'Discover' });
    },
  },
  {
    id: 'charts',
    path: '/charts',
    get label() {
      return i18nT('nav.charts.title', { defaultValue: 'Charts' });
    },
  },
  {
    id: 'news',
    path: '/news',
    get label() {
      return i18nT('nav.news.title', { defaultValue: 'News' });
    },
  },
];

type Thumb = { left: number; width: number };

/** where the thumb was on the page we just left, so the next one slides from there */
let lastThumb: Thumb | null = null;

/** for tests */
export function forgetLastThumb(): void {
  lastThumb = null;
}

type ShellGlobals = { isPageAllowed?: (page: string) => boolean };

export function DiscoverSwitcher({ current }: { current: DiscoverSwitcherPage }) {
  const { t } = useTranslation();
  const hidden = useHiddenPages();
  const allowed = (window as ShellGlobals).isPageAllowed;
  const pages = DISCOVER_SWITCHER_PAGES.filter(
    (p) =>
      p.id === current ||
      (!hidden.includes(p.id) && (typeof allowed !== 'function' || allowed(p.id))),
  );

  const track = useRef<HTMLDivElement>(null);
  const [thumb, setThumb] = useState<Thumb | null>(lastThumb);
  const [animate, setAnimate] = useState(false);

  useLayoutEffect(() => {
    const el = track.current?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!el) return;
    const measure = () => {
      const next = { left: el.offsetLeft, width: el.offsetWidth };
      lastThumb = next;
      setThumb((cur) => (cur && cur.left === next.left && cur.width === next.width ? cur : next));
    };
    // first paint sits where the last page left it, the next frame slides over
    const frame = requestAnimationFrame(() => {
      setAnimate(true);
      measure();
    });
    // the phone layout and late fonts change the width
    const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null;
    ro?.observe(el);
    return () => {
      cancelAnimationFrame(frame);
      ro?.disconnect();
    };
  }, [current, pages.length]);

  if (pages.length < 2) return null;

  // arrows move between the pills, the way a tab row works
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const links = Array.from(track.current?.querySelectorAll<HTMLAnchorElement>('a') ?? []);
    const at = links.indexOf(document.activeElement as HTMLAnchorElement);
    if (at < 0) return;
    let to = -1;
    if (e.key === 'ArrowRight') to = (at + 1) % links.length;
    else if (e.key === 'ArrowLeft') to = (at - 1 + links.length) % links.length;
    else if (e.key === 'Home') to = 0;
    else if (e.key === 'End') to = links.length - 1;
    if (to < 0) return;
    e.preventDefault();
    links[to]?.focus();
  };

  return (
    <nav
      className={s.bar}
      aria-label={t('nav.discover.pages', { defaultValue: 'Discover pages' })}
      data-discover-switcher=""
    >
      <div className={s.track} ref={track} onKeyDown={onKeyDown}>
        {thumb && (
          <span
            className={s.thumb}
            data-animate={animate ? '' : undefined}
            style={{ transform: `translateX(${thumb.left}px)`, width: thumb.width }}
            aria-hidden="true"
          />
        )}
        {pages.map((p) => {
          const on = p.id === current;
          return (
            <a
              key={p.id}
              className={s.pill}
              href={appURL(p.path)}
              aria-current={on ? 'page' : undefined}
              data-page-id={p.id}
              // no thumb yet (first paint ever): the active pill lights itself
              data-lit={on && !thumb ? '' : undefined}
            >
              {p.label}
            </a>
          );
        })}
      </div>
    </nav>
  );
}
