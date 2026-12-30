import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import { ArtistMapHub, ArtistWebHub } from './artist-map-hub';

/**
 * The hub is three cards and nothing else, so what matters is that the copy and
 * the class names survived the move — `style.css` still owns the look, and a
 * renamed class is an invisible regression until someone opens the page.
 */
const CSS_SHEET = readFileSync(resolve(process.cwd(), 'static/style.css'), 'utf8');

afterEach(cleanup);

describe('ArtistMapHub', () => {
  function setup() {
    const onOpen = vi.fn();
    const { container } = render(<ArtistMapHub onOpen={onOpen} />);
    return { onOpen, container };
  }

  it('keeps the heading and subtitle', () => {
    setup();
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('Artist Map');
    expect(screen.getByText('Explore the connections between your artists')).toBeInTheDocument();
  });

  it('keeps all three cards, in order, with their copy', () => {
    setup();
    const headings = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent);
    expect(headings).toEqual(['Watchlist', 'Genres', 'Explorer']);
    expect(
      screen.getByText('Your watched artists and their similar connections'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Artists clustered by genre across your library and cache'),
    ).toBeInTheDocument();
    expect(
      screen.getByText('Pick any artist and explore outward through their connections'),
    ).toBeInTheDocument();
  });

  it('keeps the class names style.css targets', () => {
    const { container } = setup();
    for (const cls of [
      'artmap-hub',
      'artmap-hub-bg',
      'artmap-hub-content',
      'artmap-hub-header',
      'artmap-hub-icon',
      'artmap-hub-title',
      'artmap-hub-subtitle',
      'artmap-hub-cards',
      'artmap-hub-card',
      'artmap-hub-card-icon',
      'artmap-hub-card-text',
      'artmap-hub-card-arrow',
    ]) {
      expect(container.querySelector(`.${cls}`), cls).not.toBeNull();
      // …and the stylesheet still targets the same one, so neither side
      // drifted alone. (This used to cross-check index.html's markup, which
      // the flip deleted — the CSS is the surviving drift partner.)
      expect(CSS_SHEET).toContain(`.${cls}`);
    }
  });

  it('opens the view on the card', () => {
    const { onOpen } = setup();
    for (const card of screen.getAllByRole('button')) fireEvent.click(card);
    expect(onOpen.mock.calls).toEqual([['watchlist'], ['genres'], ['explore']]);
  });

  it('makes the cards real buttons, which the vanilla divs were not', () => {
    // The vanilla used `<div onclick>`, so the cards were unreachable by keyboard
    // and invisible to a screen reader. Buttons cost nothing and fix both.
    setup();
    expect(screen.getAllByRole('button')).toHaveLength(3);
  });
});

describe('ArtistWebHub', () => {
  it('opens the view on the card, and fetches the map before anybody clicks', async () => {
    let asked = 0;
    server.use(
      http.get('*/api/graph/map', () => {
        asked++;
        return HttpResponse.json({ state: 'empty' });
      }),
    );
    let seen: (entries: { isIntersecting: boolean }[]) => void = () => {};
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(tell: typeof seen) {
          seen = tell;
        }
        observe() {}
        disconnect() {}
      },
    );
    const onOpen = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ArtistWebHub onOpen={onOpen} />
      </QueryClientProvider>,
    );
    seen([{ isIntersecting: false }]);
    expect(asked).toBe(0);
    seen([{ isIntersecting: true }]);
    await waitFor(() => expect(asked).toBe(1));
    for (const card of screen.getAllByRole('button')) fireEvent.click(card);
    expect(onOpen.mock.calls).toEqual([['genre'], ['near'], ['new']]);
    vi.unstubAllGlobals();
  });
});
