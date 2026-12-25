/**
 * the photo viewer pages with the arrow keys while the player's spatial
 * navigation is on. focus stays on the tile that opened it, so spatial nav
 * used to move focus to the next tile and swallow the key: the viewer never
 * moved (the person page's photos and every title's gallery).
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: unknown }) => children,
  useRouter: () => ({ history: { back: () => undefined } }),
}));

import { ImageRow } from './detail';
import { useSpatialNav } from './use-spatial-nav';

const images = [1, 2, 3].map((n) => ({
  thumb: `https://image.tmdb.org/${n}.jpg`,
  full: `https://image.tmdb.org/${n}.jpg`,
}));

function Page() {
  const root = useRef<HTMLDivElement>(null);
  useSpatialNav(root);
  return (
    <div ref={root} data-player-root="">
      <ImageRow images={images} />
    </div>
  );
}

// jsdom has no layout: tiles in a row, 100px apart, so spatial nav has a
// next tile to move to (the case that ate the key)
afterEach(() => vi.restoreAllMocks());

describe('photo viewer keys', () => {
  it('right arrow pages the viewer, not the tiles behind it', () => {
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(
      function (this: Element) {
        const i = Array.from(document.querySelectorAll('button')).indexOf(
          this as HTMLButtonElement,
        );
        const x = 100 * Math.max(i, 0);
        return {
          left: x,
          top: 0,
          right: x + 80,
          bottom: 120,
          width: 80,
          height: 120,
          x,
          y: 0,
        } as DOMRect;
      },
    );
    render(<Page />);
    const first = screen.getByRole('button', { name: 'Image 1 of 3' });
    first.focus();
    fireEvent.click(first);
    expect(screen.getByText('1 / 3')).toBeTruthy();
    // alt+left and alt+right are back and forward
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'ArrowRight', altKey: true });
    expect(screen.getByText('1 / 3')).toBeTruthy();
    act(() => {
      fireEvent.keyDown(document.activeElement ?? document.body, { key: 'ArrowRight' });
    });
    expect(screen.getByText('2 / 3')).toBeTruthy();
    expect(document.activeElement).toBe(first);
  });
});
