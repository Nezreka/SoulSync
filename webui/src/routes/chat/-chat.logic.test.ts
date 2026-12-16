import { describe, expect, it } from 'vitest';

import type { ChatMessage } from './-chat.types';

import {
  applyEdits,
  buildRoomPayload,
  channelUnread,
  confirmedReactions,
  displayText,
  editsLeft,
  filterView,
  groupMessages,
  mentionMatches,
  mentionQuery,
  shortcodeQuery,
  mentionsMe,
  mergeMessages,
  msgChannel,
  msgKey,
  newestIn,
  PENDING_TTL_MS,
  plainMode,
  roomUserNames,
  sortMessages,
  splitText,
  threadsFor,
  typingLine,
  withPendingReactions,
} from './-chat.logic';

const m = (
  username: string,
  timestamp: string,
  message: string,
  extra: Partial<ChatMessage> = {},
): ChatMessage => ({
  username,
  timestamp,
  message,
  rich: true,
  ...extra,
});

describe('mergeMessages', () => {
  it('drops duplicates a poll repeats', () => {
    const a = m('amy', '2026-12-08T10:00:00', 'hi');
    const first = mergeMessages([], [a], 'me');
    expect(first.added).toHaveLength(1);
    const again = mergeMessages(first.msgs, [a, { ...a }], 'me');
    expect(again.added).toHaveLength(0);
    expect(again.changed).toBe(false);
    expect(again.msgs).toHaveLength(1);
  });

  it('puts out-of-order arrivals (a history page) in time order', () => {
    const late = m('amy', '2026-12-08T10:05:00', 'later');
    const early = m('bob', '2026-12-08T10:01:00', 'earlier');
    const r = mergeMessages([late], [early], 'me');
    expect(r.msgs.map((x) => x.message)).toEqual(['earlier', 'later']);
  });

  it('replaces our pending send with its echo instead of showing it twice', () => {
    const now = Date.parse('2026-12-08T10:00:10Z');
    const pending: ChatMessage = {
      username: 'me',
      timestamp: '2026-12-08T10:00:05Z',
      message: 'hello',
      self: true,
      _pending: true,
      _cid: 'c1',
    };
    const echo = m('me', '2026-12-08T10:00:06', 'hello');
    const r = mergeMessages([pending], [echo], 'me', now);
    expect(r.msgs).toHaveLength(1);
    expect(r.msgs[0]!._pending).toBeUndefined();
    expect(r.added).toHaveLength(0);
  });

  it("doesn't take someone else's identical words as our echo", () => {
    const now = Date.parse('2026-12-08T10:00:10Z');
    const pending: ChatMessage = {
      username: 'me',
      timestamp: '2026-12-08T10:00:05Z',
      message: 'lol',
      self: true,
      _pending: true,
    };
    const r = mergeMessages([pending], [m('amy', '2026-12-08T10:00:06', 'lol')], 'me', now);
    expect(r.msgs).toHaveLength(2);
    expect(r.msgs.some((x) => x._pending)).toBe(true);
  });

  it('keeps pending sends at the bottom whatever their clock says', () => {
    const pending: ChatMessage = {
      username: 'me',
      timestamp: '2026-12-08T09:00:00Z',
      message: 'p',
      self: true,
      _pending: true,
    };
    const r = mergeMessages(
      [pending],
      [m('amy', '2026-12-08T10:00:00', 'new')],
      'me',
      Date.parse('2026-12-08T09:00:01Z'),
    );
    expect(r.msgs.map((x) => x.message)).toEqual(['new', 'p']);
  });

  it('marks a send that never echoed as failed, never drops it', () => {
    const sentAt = Date.parse('2026-12-08T10:00:00Z');
    const pending: ChatMessage = {
      username: 'me',
      timestamp: new Date(sentAt).toISOString(),
      message: 'lost',
      self: true,
      _pending: true,
    };
    const r = mergeMessages([pending], [], 'me', sentAt + PENDING_TTL_MS + 1);
    expect(r.msgs).toHaveLength(1);
    expect(r.msgs[0]!._failed).toBeTruthy();
    expect(r.msgs[0]!._pending).toBe(false);
  });

  it('updates reactions on a message already shown', () => {
    const a = m('amy', '2026-12-08T10:00:00', 'hi');
    const r1 = mergeMessages([], [a], 'me');
    const r2 = mergeMessages(
      r1.msgs,
      [{ ...a, reactions: [{ e: '🔥', n: 1, users: ['bob'] }] }],
      'me',
    );
    expect(r2.changed).toBe(true);
    expect(r2.msgs[0]!.reactions).toEqual([{ e: '🔥', n: 1, users: ['bob'] }]);
    const r3 = mergeMessages(
      r2.msgs,
      [{ ...a, reactions: [{ e: '🔥', n: 1, users: ['bob'] }] }],
      'me',
    );
    expect(r3.changed).toBe(false);
  });

  it('ignores junk entries in a hostile payload', () => {
    const r = mergeMessages(
      [],
      [null as unknown as ChatMessage, m('amy', '2026-12-08T10:00:00', 'ok')],
      'me',
    );
    expect(r.msgs).toHaveLength(1);
  });
});

describe('applyEdits', () => {
  const orig = m('amy', '2026-12-08T10:00:00', 'teh typo');
  const key = msgKey(orig).slice(0, 160);

  it("shows the author's latest edit and keeps the original's identity", () => {
    const e1 = m('amy', '2026-12-08T10:01:00', 'the typo', { ed: key });
    const fold = applyEdits([orig, e1]);
    expect(fold.list).toEqual([orig]);
    expect(displayText(orig, fold.edits)).toBe('the typo');
    expect(editsLeft(orig, fold.edits)).toBe(1);
  });

  it("refuses someone else's edit (shown as its own message)", () => {
    const forged = m('bob', '2026-12-08T10:01:00', 'hacked', { ed: key });
    const fold = applyEdits([orig, forged]);
    expect(displayText(orig, fold.edits)).toBe('teh typo');
    expect(fold.list).toHaveLength(2);
    expect(fold.list[1]!._editOrphan).toBe(true);
  });

  it('caps edits at two; a third carrier shows as itself', () => {
    const e = (n: number) => m('amy', `2026-12-08T10:0${n}:00`, `v${n}`, { ed: key });
    const fold = applyEdits([orig, e(1), e(2), e(3)]);
    expect(displayText(orig, fold.edits)).toBe('v2');
    expect(fold.list.filter((x) => x._editOrphan).map((x) => x.message)).toEqual(['v3']);
  });

  it('shows an edit whose original has scrolled away', () => {
    const fold = applyEdits([m('amy', '2026-12-08T10:01:00', 'fix', { ed: 'amy|old|x' })]);
    expect(fold.list).toHaveLength(1);
    expect(fold.list[0]!._editOrphan).toBe(true);
  });
});

describe('channels, threads and unread', () => {
  it('folds untagged and unknown channels into #general', () => {
    expect(msgChannel(m('a', 't', 'x'))).toBe('general');
    expect(msgChannel(m('a', 't', 'x', { chan: 'nope' }))).toBe('general');
    expect(msgChannel(m('a', 't', 'x', { chan: 'help' }))).toBe('help');
  });

  const msgs = [
    m('amy', '2026-12-08T10:00:00', 'g1'),
    m('bob', '2026-12-08T10:01:00', 'h1', { chan: 'help' }),
    m('bob', '2026-12-08T10:02:00', 'h2', { chan: 'help' }),
    m('me', '2026-12-08T10:03:00', 'mine', { chan: 'help' }),
    m('amy', '2026-12-08T10:04:00', 'reply', { th: 'amy|2026-12-08T10:00:00|g1', tn: 'g1 thread' }),
  ];

  it('counts unread per channel, never ours or the open one', () => {
    expect(channelUnread(msgs, {}, 'general', 'me')).toEqual({ help: 2 });
    expect(channelUnread(msgs, { help: '2026-12-08T10:01:00' }, 'general', 'me')).toEqual({
      help: 1,
    });
    expect(channelUnread(msgs, {}, 'help', 'me')).toEqual({ general: 2 });
  });

  it('finds the newest message in a channel for the read marker', () => {
    expect(newestIn(msgs, 'help')).toBe('2026-12-08T10:03:00');
  });

  it('shows the channel without thread replies, and a thread with its parent', () => {
    const base = { channelled: true, ssOnly: false, blocked: [], ignored: [], isRoom: true };
    const chan = filterView(msgs, { ...base, channel: 'general', thread: null }).shown;
    expect(chan.map((x) => x.message)).toEqual(['g1']);
    const thread = filterView(msgs, {
      ...base,
      channel: 'general',
      thread: 'amy|2026-12-08T10:00:00|g1',
    }).shown;
    expect(thread.map((x) => x.message)).toEqual(['g1', 'reply']);
  });

  it('lists threads newest first with their carried name', () => {
    expect(threadsFor(msgs, 'general')).toEqual([
      {
        id: 'amy|2026-12-08T10:00:00|g1',
        name: 'g1 thread',
        count: 1,
        last: '2026-12-08T10:04:00',
      },
    ]);
  });

  it('other rooms are shown flat (no channel fold)', () => {
    const r = filterView(msgs, {
      channelled: false,
      channel: 'general',
      thread: null,
      ssOnly: false,
      blocked: [],
      ignored: [],
      isRoom: true,
    });
    expect(r.shown).toHaveLength(msgs.length);
  });
});

describe('filters', () => {
  const list = [
    m('amy', '1', 'a'),
    m('troll', '2', 'b'),
    m('vanilla', '3', 'c', { rich: false }),
    m('me', '4', 'd', { rich: false, self: true }),
  ];
  const base = { channelled: false, channel: 'general', thread: null, isRoom: true };

  it('hides blocked and ignored people but never our own lines', () => {
    const r = filterView(list, { ...base, ssOnly: false, blocked: ['troll', 'me'], ignored: [] });
    expect(r.shown.map((x) => x.message)).toEqual(['a', 'c', 'd']);
    expect(r.muted).toBe(1);
  });

  it('a block matches any case, a mute only the exact name (as chat.js)', () => {
    const r = filterView(list, { ...base, ssOnly: false, blocked: ['TROLL'], ignored: ['AMY'] });
    expect(r.shown.map((x) => x.message)).toEqual(['a', 'c', 'd']);
  });

  it('SoulSync only hides plain messages from other clients, and counts them', () => {
    const r = filterView(list, { ...base, ssOnly: true, blocked: [], ignored: [] });
    expect(r.shown.map((x) => x.message)).toEqual(['a', 'b', 'd']);
    expect(r.hiddenExt).toBe(1);
  });

  it('ignore is a room rule; in a DM only block applies', () => {
    const r = filterView(list, {
      ...base,
      isRoom: false,
      ssOnly: true,
      blocked: [],
      ignored: ['amy'],
    });
    expect(r.shown).toHaveLength(4);
  });
});

describe('mentions and text', () => {
  it('matches @name whole, case-insensitive', () => {
    expect(mentionsMe('hey @Boulder!', 'boulder')).toBe(true);
    expect(mentionsMe('hey @boulderX', 'boulder')).toBe(false);
    expect(mentionsMe('email boulder@x.com', 'boulder')).toBe(false);
    expect(mentionsMe('@b.o', 'b.o')).toBe(true);
    expect(mentionsMe('anything', '')).toBe(false);
  });

  it('splits text into words, mentions and links without html', () => {
    const parts = splitText('<b>hi</b> @me see https://x.io/a?b=1.', 'me');
    expect(parts).toEqual([
      { kind: 'text', text: '<b>hi</b> ' },
      { kind: 'mention', name: 'me', self: true },
      { kind: 'text', text: ' see ' },
      { kind: 'link', href: 'https://x.io/a?b=1', text: 'https://x.io/a?b=1' },
      { kind: 'text', text: '.' },
    ]);
  });

  it('does not link javascript: or other schemes', () => {
    expect(splitText('javascript:alert(1)', '').every((p) => p.kind === 'text')).toBe(true);
  });

  it('finds the :shortcode being typed, only at a word start', () => {
    expect(shortcodeQuery('so :fi', 6)).toEqual({ query: 'fi', start: 3 });
    expect(shortcodeQuery(':party', 6)).toEqual({ query: 'party', start: 0 });
    // a time or a url isn't a shortcode
    expect(shortcodeQuery('at 10:30', 8)).toBeNull();
    expect(shortcodeQuery('https://x', 9)).toBeNull();
    expect(shortcodeQuery('so :', 4)).toBeNull();
  });

  it('finds the @name being typed at the caret', () => {
    expect(mentionQuery('hi @bo', 6)).toEqual({ query: 'bo', start: 3 });
    expect(mentionQuery('a@bo', 4)).toBeNull();
    expect(mentionQuery('@', 1)).toEqual({ query: '', start: 0 });
  });

  it('suggests prefix matches first, never ourselves', () => {
    expect(mentionMatches(['Bob', 'abby', 'me', 'bobby'], 'b', 'me')).toEqual([
      'Bob',
      'bobby',
      'abby',
    ]);
  });

  it('dedupes the room user list case-insensitively', () => {
    expect(roomUserNames([{ username: 'Amy' }, 'amy', { username: '' }, 'bob', 42])).toEqual([
      'Amy',
      'bob',
    ]);
  });
});

describe('reactions', () => {
  const a = m('amy', 't', 'hi', { reactions: [{ e: '🔥', n: 1, users: ['bob'] }] });
  const k = `${msgKey(a)}|🔥`;

  it('shows our pending reaction at once without touching the stored copy', () => {
    const r = withPendingReactions(a, new Set([k, `${msgKey(a)}|❤️`]), 'me');
    expect(r).toEqual([
      { e: '🔥', n: 2, users: ['bob', 'me'] },
      { e: '❤️', n: 1, users: ['me'] },
    ]);
    expect(a.reactions![0]!.n).toBe(1);
  });

  it('clears a pending reaction once the room has it', () => {
    const echoed = { ...a, reactions: [{ e: '🔥', n: 2, users: ['bob', 'me'] }] };
    expect(confirmedReactions([echoed], new Set([k]), 'me')).toEqual([k]);
    expect(confirmedReactions([a], new Set([k]), 'me')).toEqual([]);
  });
});

describe('groupMessages', () => {
  it('groups runs within five minutes, breaks on gap, person and day', () => {
    const items = groupMessages(
      [
        m('amy', '2026-12-07T23:58:00', '1'),
        m('amy', '2026-12-07T23:59:00', '2'),
        m('amy', '2026-12-08T00:00:30', '3'),
        m('amy', '2026-12-08T00:10:00', '4'),
        m('bob', '2026-12-08T00:10:30', '5'),
      ],
      { isRoom: true, selfName: 'me', newMarker: null },
    );
    expect(
      items.map((i) => (i.kind === 'group' ? i.msgs.map((x) => x.message).join('') : i.kind)),
    ).toEqual(['day', '12', 'day', '3', '4', '5']);
  });

  it('draws the NEW line at the marker, only with something above it', () => {
    const list = [m('amy', '2026-12-08T10:00:00', 'old'), m('amy', '2026-12-08T10:01:00', 'new')];
    const items = groupMessages(list, {
      isRoom: true,
      selfName: 'me',
      newMarker: '2026-12-08T10:00:00',
    });
    expect(items.map((i) => i.kind)).toEqual(['day', 'group', 'new', 'group']);
    const allNew = groupMessages(list, {
      isRoom: true,
      selfName: 'me',
      newMarker: '2026-12-08T09:00:00',
    });
    expect(allNew.map((i) => i.kind)).not.toContain('new');
  });

  it('marks plain room lines as another client, and our DM lines with our name', () => {
    const room = groupMessages([m('v', '2026-12-08T10:00:00', 'x', { rich: false })], {
      isRoom: true,
      selfName: 'me',
      newMarker: null,
    });
    expect(room[1]).toMatchObject({ ext: true, user: 'v' });
    const dm = groupMessages([m('partner', '2026-12-08T10:00:00', 'x', { direction: 'Out' })], {
      isRoom: false,
      selfName: 'me',
      newMarker: null,
    });
    expect(dm[1]).toMatchObject({ self: true, user: 'me', ext: false });
  });

  // from chat.js's render harness (tests/js/chat_render_harness.mjs), which
  // checked its renderGroups: the badge rules now hold for the page that draws
  const badged = (badge: string) =>
    groupMessages([m('a', '2026-07-19T10:00:00', 'hi', { badge })], {
      isRoom: true,
      selfName: 'me',
      newMarker: null,
    })[1] as { badge: string };

  it('a flair badge shows, a staff word or profanity never does (defense in depth)', () => {
    expect(badged('crate digger').badge).toBe('crate digger');
    expect(badged('device').badge).toBe('device');
    expect(badged('scunthorpe').badge).toBe('scunthorpe');
    for (const b of ['admin', 'LEAD DEV!', 'SoulSync Admin', 'shit', 'f.u.c.k', '"><img src=x>'])
      expect(badged(b).badge, b).toBe('');
  });

  it('a badge change splits the group, the same badge keeps it folded', () => {
    const run = (b1: string, b2: string) =>
      groupMessages(
        [
          m('a', '2026-07-19T10:00:00', 'one', { badge: b1 }),
          m('a', '2026-07-19T10:01:00', 'two', { badge: b2 }),
        ],
        { isRoom: true, selfName: 'me', newMarker: null },
      ).filter((i) => i.kind === 'group').length;
    expect(run('crate digger', 'night owl')).toBe(2);
    expect(run('crate digger', 'crate digger')).toBe(1);
  });
});

describe('send format', () => {
  it('sends plain text in #general unless SoulSync only', () => {
    const base = { isRoom: true, channelled: true, channel: 'general', thread: null };
    expect(plainMode({ ...base, ssOnly: false })).toBe(true);
    expect(plainMode({ ...base, ssOnly: true })).toBe(false);
    expect(plainMode({ ...base, ssOnly: false, channel: 'help' })).toBe(false);
    expect(plainMode({ ...base, ssOnly: false, thread: 'x' })).toBe(false);
    expect(plainMode({ ...base, isRoom: false, ssOnly: false })).toBe(false);
  });

  it('plain carries nothing the envelope would', () => {
    const p = buildRoomPayload({
      text: 'hi',
      room: 'SoulSync',
      plain: true,
      channelled: true,
      channel: 'general',
      thread: null,
      replyTo: { u: 'a', x: 'b' },
      editKey: 'k',
      avatar: 3,
      badge: 'dj',
    });
    expect(p).toEqual({ message: 'hi', room: 'SoulSync', plain: true });
  });

  it('the envelope carries channel, thread, reply, edit, avatar and badge', () => {
    const p = buildRoomPayload({
      text: 'hi',
      room: 'SoulSync',
      plain: false,
      channelled: true,
      channel: 'help',
      thread: { id: 't', name: 'T' },
      replyTo: { u: 'a', x: 'b' },
      editKey: 'k',
      avatar: 3,
      badge: 'dj',
    });
    expect(p).toEqual({
      message: 'hi',
      room: 'SoulSync',
      chan: 'help',
      thread: 't',
      thread_name: 'T',
      reply: { u: 'a', x: 'b' },
      edit: 'k',
      avatar: 3,
      badge: 'dj',
    });
  });

  it('other rooms carry no channel tag', () => {
    const p = buildRoomPayload({
      text: 'hi',
      room: 'other',
      plain: false,
      channelled: false,
      channel: 'help',
      thread: null,
      replyTo: null,
      editKey: null,
      avatar: 0,
      badge: '',
    });
    expect(p).toEqual({ message: 'hi', room: 'other' });
  });
});

describe('small helpers', () => {
  it('typing line wording', () => {
    expect(typingLine([])).toBe('');
    expect(typingLine(['b'])).toBe('b is typing…');
    expect(typingLine(['b', 'a'])).toBe('a and b are typing…');
    expect(typingLine(['a', 'b', 'c'])).toBe('3 people are typing…');
  });

  it('sort keeps failed sends after confirmed ones', () => {
    const s = sortMessages([
      { username: 'me', timestamp: '0', message: 'f', _failed: 'x' },
      m('a', '2', 'b'),
      m('a', '1', 'a'),
    ]);
    expect(s.map((x) => x.message)).toEqual(['a', 'b', 'f']);
  });
});
