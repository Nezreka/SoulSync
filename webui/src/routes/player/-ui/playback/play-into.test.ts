/** a card's own play, with its songs handed on instead of played (a listening party for them) */

import { afterEach, describe, expect, it, vi } from 'vitest';

import type { PlayItem } from '../../-engine/types';

import { getEngine, playInto, playItems } from './use-player';

const track = (id: string): PlayItem => ({ type: 'track', id, title: id });

afterEach(() => vi.useRealTimers());

describe('playInto', () => {
  it('takes the songs, and only those of that one play', () => {
    const played = vi.spyOn(getEngine(), 'playItems').mockImplementation(() => undefined);
    const took = vi.fn();
    playInto(took, () => playItems([track('7'), track('8')], 1));
    expect(took).toHaveBeenCalledWith([track('7'), track('8')], 1);
    expect(played).not.toHaveBeenCalled();
    playItems([track('9')]);
    expect(took).toHaveBeenCalledTimes(1);
    expect(played).toHaveBeenCalledTimes(1);
  });

  it("isn't waiting for a play much later, and leaves a film alone", () => {
    vi.useFakeTimers();
    const played = vi.spyOn(getEngine(), 'playItems').mockImplementation(() => undefined);
    played.mockClear();
    const took = vi.fn();
    playInto(took, () => undefined);
    vi.advanceTimersByTime(60_000);
    playItems([track('9')]);
    playInto(took, () => playItems([{ type: 'audiobook', id: '1', title: 'x' }]));
    expect(took).not.toHaveBeenCalled();
    expect(played).toHaveBeenCalledTimes(2);
  });
});
