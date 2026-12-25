/** ticking songs, and drawing a long list a stretch at a time */

import { act, renderHook, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { songIds, useSongSelection, useStretch } from './use-song-selection';

const LIST = ['a', 'b', 'c', 'd', 'e'];

describe('ticking songs', () => {
  const mount = (shown = LIST, all = shown) =>
    renderHook((p: { shown: string[]; all: string[] }) => useSongSelection(p.shown, p.all), {
      initialProps: { shown, all },
    });

  it('shift takes everything from the last one ticked, either way', () => {
    const { result } = mount();
    act(() => result.current.toggle('d'));
    act(() => result.current.toggle('b', true));
    expect([...result.current.picked].sort()).toEqual(['b', 'c', 'd']);
    // and a plain click takes one back out
    act(() => result.current.toggle('c'));
    expect([...result.current.picked].sort()).toEqual(['b', 'd']);
  });

  it('shift with nothing ticked yet is a plain click', () => {
    const { result } = mount();
    act(() => result.current.toggle('c', true));
    expect([...result.current.picked]).toEqual(['c']);
  });

  it('select all is about what the list shows, and leaves the rest alone', () => {
    const { result, rerender } = mount();
    act(() => result.current.toggle('a'));
    rerender({ shown: ['c', 'd'], all: LIST });
    expect(result.current.allPicked).toBe(false);
    act(() => result.current.toggleAll());
    expect([...result.current.picked].sort()).toEqual(['a', 'c', 'd']);
    expect(result.current.allPicked).toBe(true);
    act(() => result.current.toggleAll());
    expect([...result.current.picked]).toEqual(['a']);
  });

  it('lets go of a song that left the playlist', () => {
    const { result, rerender } = mount();
    act(() => result.current.toggle('a'));
    act(() => result.current.toggle('b'));
    rerender({ shown: ['b', 'c'], all: ['b', 'c'] });
    expect([...result.current.picked]).toEqual(['b']);
  });

  it('Select starts it with nothing ticked, Done ends it', () => {
    const { result } = mount();
    expect(result.current.picking).toBe(false);
    act(() => result.current.start());
    expect(result.current.picking).toBe(true);
    act(() => result.current.toggle('a'));
    act(() => result.current.clear());
    expect(result.current.picking).toBe(false);
    expect(result.current.picked.size).toBe(0);
  });
});

describe("a row's name", () => {
  it('tells two copies apart, and falls back to the position', () => {
    const songs = [
      { position: 1, key: 'x' },
      { position: 2, key: null },
      { position: 3, key: 'x' },
    ];
    expect([...songIds(songs, (s) => s.key).values()]).toEqual(['x', 'p2', 'x#1']);
  });
});

describe('a long list', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('draws a stretch, and the next one as its end comes near', () => {
    let near: (seen: { isIntersecting: boolean }[]) => void = () => undefined;
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(cb: typeof near) {
          near = cb;
        }
        observe() {}
        disconnect() {}
      },
    );
    function List({ total }: { total: number }) {
      const { count, more, end } = useStretch(total, 100);
      return (
        <>
          <b>{count}</b>
          {more ? <div ref={end} data-testid="end" /> : null}
        </>
      );
    }
    const { container, queryByTestId } = render(<List total={250} />);
    const drawn = () => container.querySelector('b')?.textContent;
    expect(drawn()).toBe('100');
    act(() => near([{ isIntersecting: false }]));
    expect(drawn()).toBe('100');
    act(() => near([{ isIntersecting: true }]));
    expect(drawn()).toBe('200');
    act(() => near([{ isIntersecting: true }]));
    expect(drawn()).toBe('250');
    expect(queryByTestId('end')).toBeNull();
  });
});
