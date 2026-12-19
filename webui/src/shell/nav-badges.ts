/**
 * The sidebar's count badges, music, video and games.
 *
 * Every writer (core.js, the video and games scripts, the discover inbox)
 * just sets a number. This tidies it wherever it came from: thousands get
 * grouped (18,467), and past five digits it shortens (120k) with the full
 * count on hover (#2822).
 *
 * Requests waiting on someone who can answer them turn that Requests badge
 * amber and put a row on the dashboard (#2821). The writers already fetch
 * those counts on their own clocks and on the profile-notify push, they just
 * report here, nothing new polls. Games asks are inside music's count (the
 * music Requests page answers them), so the total is music + video.
 */

export type RequestSide = 'music' | 'video' | 'games';

export interface RequestsAttention {
  music: number;
  video: number;
  total: number;
}

export const REQUESTS_ATTENTION_EVENT = 'soulsync:requests-attention';

const BADGE_SELECTOR = '.dl-nav-badge, .issues-nav-badge';
const ATTENTION_CLASS = 'dl-nav-badge--attention';
const REQUEST_BADGES: Record<RequestSide, string> = {
  music: '#requests-nav-badge',
  video: '[data-video-requests-badge]',
  games: '[data-games-badge="requests"]',
};
// past this a badge would crowd the label
const COMPACT_FROM = 100_000;

export function formatNavCount(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return '0';
  const whole = Math.floor(n);
  if (whole < COMPACT_FROM) return whole.toLocaleString();
  return `${Math.floor(whole / 1000).toLocaleString()}k`;
}

// what this file last wrote into each badge, so its own write isn't redone
const shown = new WeakMap<Element, string>();

export function tidyNavBadge(badge: Element): void {
  const raw = (badge.textContent ?? '').trim();
  if (shown.get(badge) === raw) return;
  // anything that isn't a plain count is the writer's own words, leave it
  if (!/^\d+$/.test(raw)) {
    shown.set(badge, raw);
    return;
  }
  const n = Number(raw);
  const text = formatNavCount(n);
  shown.set(badge, text);
  if (text !== raw) badge.textContent = text;
  if (n >= COMPACT_FROM) {
    badge.setAttribute('title', n.toLocaleString());
    badge.setAttribute('data-full-count', '');
  } else if (badge.hasAttribute('data-full-count')) {
    // only the title this file set; the downloads badge writes its own
    badge.removeAttribute('title');
    badge.removeAttribute('data-full-count');
  }
}

export function installNavBadges(root: ParentNode = document): () => void {
  const observer = new MutationObserver((records) => {
    for (const r of records) {
      const el = r.target instanceof Element ? r.target : r.target.parentElement;
      const badge = el?.closest(BADGE_SELECTOR);
      if (badge) tidyNavBadge(badge);
    }
  });
  root.querySelectorAll(BADGE_SELECTOR).forEach((b) => {
    tidyNavBadge(b);
    observer.observe(b, { childList: true, characterData: true, subtree: true });
  });
  return () => observer.disconnect();
}

const pending: Record<RequestSide, number> = { music: 0, video: 0, games: 0 };

export function requestsAttention(): RequestsAttention {
  return { music: pending.music, video: pending.video, total: pending.music + pending.video };
}

/** a side's requests waiting on this profile. 0 for anyone who can't
 *  answer them: their badge counts news on their own asks, not work */
export function reportRequestsPending(side: RequestSide, n: number): void {
  if (!(side in pending)) return;
  const count = Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
  pending[side] = count;
  document.querySelectorAll(REQUEST_BADGES[side]).forEach((b) => {
    b.classList.toggle(ATTENTION_CLASS, count > 0);
    b.closest('.nav-button')?.classList.toggle('nav-attention', count > 0);
  });
  window.dispatchEvent(
    new CustomEvent<RequestsAttention>(REQUESTS_ATTENTION_EVENT, { detail: requestsAttention() }),
  );
}
