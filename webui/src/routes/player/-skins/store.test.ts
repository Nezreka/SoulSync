import { beforeEach, describe, expect, it } from 'vitest';

import { offered } from './shared';
import { DEFAULT_SKIN, findSkin } from './shelf';
import { skin } from './skin';
import { add, change, readOwn, rename, same, skins } from './store';

const mine = skin({ id: 'mine', name: 'Mine', stage: 'vinyl' });

beforeEach(() => {
  localStorage.clear();
  skins.reload();
});

describe('your own skins', () => {
  it('stay in this browser', () => {
    skins.take(mine);
    skins.reload();
    expect(skins.get().on).toEqual(mine);
    expect(skins.get().own).toEqual([mine]);
  });

  it('lose a broken one, not all of them', () => {
    const text = JSON.stringify([mine, { id: 'x' }, 5, { ...mine }, { ...mine, id: 'two' }]);
    expect(readOwn(text).map((s) => s.id)).toEqual(['mine', 'two']);
    expect(readOwn('{')).toEqual([]);
    expect(readOwn(null)).toEqual([]);
  });

  it('get a new id when theirs is taken', () => {
    const [own, got] = add([mine], { ...mine });
    expect(got.id).toBe('mine-2');
    expect(own.map((s) => s.id)).toEqual(['mine-2', 'mine']);
    expect(add([], skin({ id: 'turntable', name: 'Turntable' }))[1].id).toBe('turntable-2');
  });

  it('come from ours at the first change, and only then', () => {
    const [own, first] = change([], findSkin('turntable'), { seek: 'dots' });
    expect(first).toMatchObject({ id: 'my-turntable', name: 'My Turntable', by: 'You' });
    expect(findSkin('turntable').seek).not.toBe('dots');
    const [again, second] = change(own, first, { font: 'mono' });
    expect(again).toHaveLength(1);
    expect(second).toMatchObject({ id: 'my-turntable', seek: 'dots', font: 'mono' });
  });

  it('go, and the usual one is on again', () => {
    skins.take(mine);
    skins.remove('mine');
    expect(skins.get()).toEqual({ on: DEFAULT_SKIN, own: [] });
  });

  it('take a name of their own, and an id nobody has', () => {
    const [own, named] = rename([mine], mine, '  Late   night ');
    expect(named).toMatchObject({ id: 'late-night', name: 'Late night' });
    expect(own).toEqual([named]);
    expect(rename([mine], mine, 'Mine', ['mine'])[1].id).toBe('mine-2');
    expect(rename([mine], mine, 'Mine')[1]).toEqual(mine);
  });
});

describe('what people share', () => {
  const theirs = { id: 'mine', skin: { ...mine, seek: 'dots', by: 'Mia' }, yours: false };

  it('is offered under an id of its own', () => {
    expect(offered([mine], [theirs]).map((s) => [s.id, s.skin.id])).toEqual([['mine', 'mine-2']]);
  });

  it('is not offered when you have that look already', () => {
    expect(same(mine, { ...mine, id: 'else', by: 'Mia' })).toBe(true);
    expect(offered([{ ...theirs.skin, id: 'other', by: 'You' }], [theirs])).toEqual([]);
    // yours from another browser is, until it's here
    const own = { ...theirs, yours: true };
    expect(offered([], [own])).toHaveLength(1);
    expect(offered([mine], [own])).toEqual([]);
  });
});
