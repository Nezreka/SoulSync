/**
 * "Back to SoulSync" goes back on the same page: a new page load stopped the
 * music. to where the player was opened, or the start page.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ path: '/dashboard', go: vi.fn() }));
vi.mock('@tanstack/react-router', () => ({
  useRouter: () => ({ history: { go: h.go } }),
  useRouterState: ({ select }: { select: (s: unknown) => unknown }) =>
    select({ location: { pathname: h.path, href: h.path } }),
}));

import { ManagerLink, useWayBack } from './manager-link';

const home = vi.fn();
const video = vi.fn();

function Page() {
  useWayBack();
  return <ManagerLink>Back to SoulSync</ManagerLink>;
}

let page: ReturnType<typeof render>;
const show = () => (page ? page.rerender(<Page />) : (page = render(<Page />)));
function open(path: string, at: number) {
  h.path = path;
  window.history.replaceState({ __TSR_index: at }, '');
  show();
}
const click = (more = {}) => fireEvent.click(screen.getByText('Back to SoulSync'), more);

beforeEach(() => {
  page = undefined as never;
  window.getProfileHomePage = () => 'discover';
  window.openProfileHomePage = home;
  window.SoulSyncVideo = { openPage: video };
});

afterEach(() => {
  vi.clearAllMocks();
  delete document.body.dataset.side;
  delete window.SoulSyncVideo;
});

it('goes back to the page the player was opened from, however deep in it', () => {
  open('/watchlist', 3);
  open('/player', 4);
  open('/player/movies', 5);
  open('/player/movies/7', 6);
  expect(click()).toBe(false);
  expect(h.go).toHaveBeenCalledWith(-3);
  expect(home).not.toHaveBeenCalled();
});

it('goes to the start page when the player came first', () => {
  open('/player/podcasts', 0);
  click();
  expect(home).toHaveBeenCalledWith('discover');
  expect(h.go).not.toHaveBeenCalled();
});

it('does not trust a way in through the browser’s back button', () => {
  open('/player', 0);
  open('/dashboard', 1);
  open('/player', 0);
  open('/player/tv', 1);
  click();
  expect(h.go).not.toHaveBeenCalled();
  expect(home).toHaveBeenCalledOnce();
});

it('lands on the side you were on last', () => {
  open('/player', 0);
  document.body.dataset.side = 'video';
  click();
  expect(video).toHaveBeenCalledWith('video-dashboard');
  document.body.dataset.side = 'games';
  click();
  expect(home).toHaveBeenCalledWith('games');
});

it('leaves a new tab to the browser', () => {
  open('/player', 0);
  const link = screen.getByText('Back to SoulSync');
  expect(link).toHaveAttribute('href', '/');
  link.addEventListener('click', (e) => e.preventDefault());
  click({ ctrlKey: true });
  expect(home).not.toHaveBeenCalled();
});
