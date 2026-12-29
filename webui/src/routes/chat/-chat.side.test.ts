import { describe, expect, it } from 'vitest';

import {
  avatarsFrom,
  facesToKeep,
  quietUnread,
  roomsMatching,
  visibleConvos,
  withDm,
} from './-chat.side';

describe('sidebar choices', () => {
  it('a muted channel loses its badge, the rest keep theirs', () => {
    expect(quietUnread({ help: 2, bugs: 1 }, ['help'])).toEqual({ bugs: 1 });
  });

  it('closed DMs stay out unless open or with something new, which reopens them', () => {
    const convos = [
      { username: 'amy' },
      { username: 'Bob', hasUnAcknowledgedMessages: true },
      { username: 'cat' },
      { username: '' },
    ];
    const r = visibleConvos(convos, ['AMY', 'bob', 'cat'], 'cat');
    expect(r.list.map((c) => c.username)).toEqual(['Bob', 'cat']);
    expect(r.reopen).toEqual(['Bob']);
  });

  it('closing and reopening match any case', () => {
    expect(withDm(['Amy'], 'amy', true)).toEqual(['amy']);
    expect(withDm(['Amy', 'bob'], 'AMY', false)).toEqual(['bob']);
  });

  it('the room browser lists public rooms that match, 200 at most', () => {
    const rooms = [
      { name: 'Indie', users: 40 },
      { name: 'secret', users: 3, private: true },
      { name: 'indie-rock', users: 9 },
      ...Array.from({ length: 300 }, (_, i) => ({ name: `r${i}`, users: 1 })),
    ];
    expect(roomsMatching(rooms, 'INDIE').map((r) => r.name)).toEqual(['Indie', 'indie-rock']);
    expect(roomsMatching(rooms, '')).toHaveLength(200);
    expect(roomsMatching(rooms, 'secret')).toEqual([]);
  });

  it("faces come from chat.js's cache, then the room's own lines", () => {
    expect(
      avatarsFrom([{ username: 'amy', av: 12 }, { username: 'bob' }, { username: 'cat', av: 0 }], {
        amy: 3,
        dan: '7',
        eve: 'x',
      }),
    ).toEqual({ amy: 12, dan: 7 });
  });

  it('a hello shows a face before a word is said, and one without a face takes it off', () => {
    const at = (username: string, timestamp: string, av?: number) => ({
      username,
      timestamp,
      p: av ? { k: 'hello', av } : { k: 'hello' },
    });
    const msgs = [
      { username: 'amy', av: 12, timestamp: '2026-12-08T10:00:00' },
      { username: 'bob', av: 4, timestamp: '2026-12-08T10:09:00' },
    ];
    const events = [
      at('amy', '2026-12-08T10:05:00', 30), // changed since that line
      at('bob', '2026-12-08T10:05:00', 5), // and an older one
      at('cat', '2026-12-08T10:05:00', 7),
      at('dan', '2026-12-08T10:05:00'),
      { username: 'eve', timestamp: '2026-12-08T10:05:00', p: { k: 'np.set' } },
      at('fay', '2026-12-08T10:05:00', 999),
    ];
    expect(avatarsFrom(msgs, { dan: 9, eve: 8 }, { events })).toEqual({
      amy: 30,
      bob: 4,
      cat: 7,
      eve: 8,
    });
  });

  it('our own face is the saved one, whatever our old lines say', () => {
    const msgs = [{ username: 'me', av: 12 }];
    expect(avatarsFrom([], {}, { self: 'me', mine: 40 })).toEqual({ me: 40 });
    expect(avatarsFrom(msgs, {}, { self: 'me', mine: 40 })).toEqual({ me: 40 });
    expect(avatarsFrom(msgs, { me: 3 }, { self: 'me', mine: 0 })).toEqual({});
    // an older server doesn't say: then our lines do
    expect(avatarsFrom(msgs, {}, { self: 'me' })).toEqual({ me: 12 });
  });

  it('keeps the newest faces, not every one there ever was', () => {
    const many = Object.fromEntries(Array.from({ length: 2005 }, (_, i) => [`u${i}`, 1]));
    const kept = Object.keys(JSON.parse(facesToKeep(many)) as object);
    expect(kept).toHaveLength(2000);
    expect(kept.at(-1)).toBe('u2004');
  });

  it("the creator's reserved face is drawn only on its owner, never a forged claim", () => {
    expect(
      avatarsFrom(
        [
          { username: 'mallory', av: 100 },
          { username: 'BoulderBadgeDad', av: 100 },
        ],
        { eve: 100 },
      ),
    ).toEqual({ BoulderBadgeDad: 100 });
  });
});
