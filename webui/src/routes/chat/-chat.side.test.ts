import { describe, expect, it } from 'vitest';

import { avatarsFrom, quietUnread, roomsMatching, visibleConvos, withDm } from './-chat.side';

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
