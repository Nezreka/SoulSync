import { describe, expect, it } from 'vitest';

import type { PlayItem } from './types';

import {
  append,
  backTo,
  current,
  EMPTY_QUEUE,
  goTo,
  move,
  nextIndex,
  play,
  playNext,
  previousIndex,
  putBack,
  remove,
  replaceUpcoming,
  setRepeat,
  setShuffle,
  upcoming,
} from './queue';

const t = (id: string): PlayItem => ({ type: 'track', id, title: id });
const ids = (items: PlayItem[]) => items.map((x) => x.id);

describe('queue', () => {
  it('plays from a start and moves along', () => {
    const q = play(EMPTY_QUEUE, [t('a'), t('b'), t('c')], 1);
    expect(current(q)?.id).toBe('b');
    expect(nextIndex(q, true)).toBe(2);
    expect(previousIndex(q)).toBe(0);
    expect(nextIndex({ ...q, index: 2 }, true)).toBeNull();
    expect(previousIndex({ ...q, index: 0 })).toBeNull();
  });

  it('repeats', () => {
    const q = setRepeat(play(EMPTY_QUEUE, [t('a'), t('b')], 1), 'all');
    expect(nextIndex(q, true)).toBe(0);
    expect(previousIndex({ ...q, index: 0 })).toBe(1);
    const one = setRepeat(q, 'one');
    expect(nextIndex(one, true)).toBe(1); // ended by itself: again
    expect(nextIndex(one, false)).toBe(0); // next pressed: on (wraps under repeat)
  });

  it('adds next and last, removes and moves, keeping what plays', () => {
    let q = play(EMPTY_QUEUE, [t('a'), t('b'), t('c')], 0);
    q = playNext(q, [t('x')]);
    expect(ids(q.items)).toEqual(['a', 'x', 'b', 'c']);
    q = append(q, [t('z')]);
    expect(ids(q.items)).toEqual(['a', 'x', 'b', 'c', 'z']);
    q = { ...q, index: 2 };
    q = remove(q, 0);
    expect(current(q)?.id).toBe('b');
    expect(remove(q, q.index)).toBe(q); // the playing one stays
    q = move(q, 3, 0);
    expect(ids(q.items)).toEqual(['z', 'x', 'b', 'c']);
    expect(current(q)?.id).toBe('b');
    expect(ids(upcoming(q).map((u) => u.item))).toEqual(['c']);
  });

  it('shuffles what is to come and puts it back', () => {
    const items = 'abcdefgh'.split('').map(t);
    const q = play(EMPTY_QUEUE, items, 2);
    const s = setShuffle(q, true, 7);
    expect(current(s)?.id).toBe('c');
    expect(s.index).toBe(0);
    expect(ids(s.items).sort()).toEqual(ids(items).sort());
    expect(ids(s.items)).not.toEqual(ids(items));
    expect(ids(setShuffle(s, true, 7).items)).toEqual(ids(s.items)); // already on: unchanged
    const back = setShuffle({ ...s, index: 3 }, false);
    expect(ids(back.items)).toEqual(ids(items));
    expect(current(back)?.id).toBe(s.items[3].id);
  });

  it('an empty queue is quiet', () => {
    expect(current(EMPTY_QUEUE)).toBeNull();
    expect(nextIndex(EMPTY_QUEUE, true)).toBeNull();
    expect(play(EMPTY_QUEUE, []).items).toEqual([]);
  });

  it('a radio keeps the song playing and replaces what came after it', () => {
    const q = setShuffle(play(EMPTY_QUEUE, [t('a'), t('b'), t('c'), t('d')], 1), true, 7);
    const r = replaceUpcoming(q, [t('x'), t('y')]);
    expect(current(r)?.id).toBe(current(q)?.id);
    expect(ids(r.items.slice(r.index + 1))).toEqual(['x', 'y']);
    expect(r.items.length).toBe(r.index + 3);
    expect(r.shuffle).toBe(false);
    expect(r.unshuffled).toBeNull();
    // nothing playing: the radio is the queue
    expect(ids(replaceUpcoming(EMPTY_QUEUE, [t('x')]).items)).toEqual(['x']);
  });

  it('an undone remove goes back in its place, in the shuffled order and the own one', () => {
    const q = { ...play(EMPTY_QUEUE, ['a', 'b', 'c', 'd'].map(t)), shuffle: true };
    const was = { ...q, unshuffled: [q.items[2], q.items[0], q.items[1], q.items[3]] };
    const less = remove(was, 2);
    const back = putBack(less, was.items[2], was);
    expect(back.items.map((x) => x.id)).toEqual(['a', 'b', 'c', 'd']);
    expect(back.unshuffled?.map((x) => x.id)).toEqual(['c', 'a', 'b', 'd']);
    // its place has been played since: right after what plays
    expect(putBack(goTo(less, 2), was.items[2], was).items.map((x) => x.id)).toEqual([
      'a',
      'b',
      'd',
      'c',
    ]);
    // another queue altogether: it stays out of it
    const other = play(EMPTY_QUEUE, [t('x')]);
    expect(putBack(other, was.items[2], was)).toBe(other);
    expect(backTo(other, was)).toBe(other);
  });

  it('songs you add go before the ones the player found, and what it finds goes after', () => {
    const found = (id: string) => ({ ...t(id), similar: true });
    const q = play(EMPTY_QUEUE, [t('a'), t('b'), found('x'), found('y')]);
    expect(ids(append(q, [t('c')]).items)).toEqual(['a', 'b', 'c', 'x', 'y']);
    expect(ids(append(q, [found('z')]).items)).toEqual(['a', 'b', 'x', 'y', 'z']);
    // a found one is playing: right after it
    expect(ids(append(goTo(q, 2), [t('c')]).items)).toEqual(['a', 'b', 'x', 'c', 'y']);
  });

  it('a found song put before one of yours is yours now', () => {
    const q = play(EMPTY_QUEUE, [t('a'), t('b'), { ...t('x'), similar: true }]);
    const up = move(q, 2, 1);
    expect(up.items.map((x) => [x.id, !!x.similar])).toEqual([
      ['a', false],
      ['x', false],
      ['b', false],
    ]);
    expect(move(q, 1, 2).items[1].similar).toBe(true);
  });

  it('knows the playing one when the same song object is queued twice', () => {
    const a = t('a');
    const q = goTo(play(EMPTY_QUEUE, [a, t('b'), a, t('c')]), 2);
    expect(move(q, 3, 1).index).toBe(3);
    expect(move(q, 0, 3).index).toBe(1);
  });
});
