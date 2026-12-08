import { describe, expect, it } from 'vitest';

import type { ChatMessage, ChatRoomResponse } from './-chat.types';

import { msgKey, STORE_TRIM } from './-chat.logic';
import {
  chatReducer,
  initialChatState,
  problemShown,
  reconnecting,
  TYPING_TTL_MS,
  type ChatState,
} from './-chat.store';

const status = {
  configured: true,
  room: 'SoulSync',
  can_send: true,
  is_admin: true,
  username: 'me',
  connected: true,
};
const m = (u: string, ts: string, text: string, extra: Partial<ChatMessage> = {}): ChatMessage => ({
  username: u,
  timestamp: ts,
  message: text,
  rich: true,
  ...extra,
});
const body = (
  messages: ChatMessage[],
  extra: Partial<ChatRoomResponse> = {},
): ChatRoomResponse => ({
  room: 'SoulSync',
  joined: true,
  messages,
  users: [{ username: 'amy' }],
  can_send: true,
  ...extra,
});

function open(): ChatState {
  let s = chatReducer(initialChatState, { type: 'status', status });
  s = chatReducer(s, { type: 'openRoom', room: 'SoulSync', newMarker: null, chanSeen: {} });
  return s;
}

describe('chatReducer', () => {
  it('loads a room and ignores a late answer for a room already left', () => {
    let s = open();
    s = chatReducer(s, { type: 'openRoom', room: 'Other', newMarker: null, chanSeen: {} });
    const stale = chatReducer(s, {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body([m('amy', '1', 'x')]),
      now: 0,
      atBottom: true,
    });
    expect(stale).toBe(s);
    const fresh = chatReducer(s, {
      type: 'roomLoaded',
      room: 'Other',
      body: body([m('amy', '1', 'x')], { room: 'Other' }),
      now: 0,
      atBottom: true,
    });
    expect(fresh.msgs).toHaveLength(1);
    expect(fresh.users).toEqual(['amy']);
    expect(fresh.loaded).toBe(true);
  });

  it('shows the join gate when auto-join is off', () => {
    const s = chatReducer(open(), {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body([], { joined: false }),
      now: 0,
      atBottom: true,
    });
    expect(s.joined).toBe(false);
    expect(s.loaded).toBe(true);
  });

  it('rides out a hiccup with a pill, then says so after three misses', () => {
    let s = chatReducer(open(), {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body([m('amy', '1', 'x')]),
      now: 0,
      atBottom: true,
    });
    s = chatReducer(s, { type: 'pollFailed', error: 'slskd down' });
    expect(reconnecting(s)).toBe(true);
    expect(problemShown(s)).toBe(false);
    s = chatReducer(s, { type: 'pollFailed', error: 'slskd down' });
    s = chatReducer(s, { type: 'pollFailed', error: 'slskd down' });
    expect(problemShown(s)).toBe(true);
    expect(s.canSend).toBe(false);
    s = chatReducer(s, {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body([]),
      now: 0,
      atBottom: true,
    });
    expect(problemShown(s)).toBe(false);
    expect(reconnecting(s)).toBe(false);
    expect(s.msgs).toHaveLength(1);
  });

  it('a first poll that fails shows the problem at once (nothing to keep on screen)', () => {
    const s = chatReducer(open(), { type: 'pollFailed', error: 'nope' });
    expect(problemShown(s)).toBe(true);
  });

  it('a failed send stays on screen, can be retried, or dropped', () => {
    let s = open();
    const pending: ChatMessage = {
      username: 'me',
      timestamp: 't',
      message: 'hi',
      self: true,
      _pending: true,
      _cid: 'c1',
    };
    s = chatReducer(s, { type: 'sendPending', msg: pending });
    s = chatReducer(s, { type: 'sendFailed', cid: 'c1', error: 'slskd rejected the message' });
    expect(s.msgs[0]).toMatchObject({ _failed: 'slskd rejected the message', _pending: false });
    s = chatReducer(s, { type: 'retrying', cid: 'c1', timestamp: 't2' });
    expect(s.msgs[0]).toMatchObject({ _pending: true, _failed: undefined, timestamp: 't2' });
    s = chatReducer(s, { type: 'dropMessage', cid: 'c1' });
    expect(s.msgs).toHaveLength(0);
  });

  it('trims deep scrollback only when the reader is at the bottom', () => {
    const many = Array.from({ length: STORE_TRIM + 20 }, (_, i) =>
      m('amy', String(i).padStart(4, '0'), `m${i}`),
    );
    const up = chatReducer(open(), {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body(many),
      now: 0,
      atBottom: false,
    });
    expect(up.msgs).toHaveLength(STORE_TRIM + 20);
    const down = chatReducer(open(), {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body(many),
      now: 0,
      atBottom: true,
    });
    expect(down.msgs).toHaveLength(STORE_TRIM);
    expect(down.historyDone).toBe(false);
  });

  it('older pages merge in order and stop when the archive is done', () => {
    let s = chatReducer(open(), {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body([m('amy', '5', 'new')]),
      now: 0,
      atBottom: true,
    });
    s = chatReducer(s, { type: 'olderLoading' });
    s = chatReducer(s, {
      type: 'olderLoaded',
      room: 'SoulSync',
      messages: [m('bob', '1', 'old')],
      done: true,
    });
    expect(s.msgs.map((x) => x.message)).toEqual(['old', 'new']);
    expect(s.historyDone).toBe(true);
    expect(s.loadingOlder).toBe(false);
  });

  it('a pending reaction clears once the room echoes it', () => {
    const target = m('amy', '1', 'x');
    let s = chatReducer(open(), {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body([target]),
      now: 0,
      atBottom: true,
    });
    const key = `${msgKey(target)}|🔥`;
    s = chatReducer(s, { type: 'reactPending', key });
    s = chatReducer(s, {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body([target]),
      now: 0,
      atBottom: true,
    });
    expect(s.pendingReactions).toEqual([key]);
    s = chatReducer(s, {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body([{ ...target, reactions: [{ e: '🔥', n: 1, users: ['me'] }] }]),
      now: 0,
      atBottom: true,
    });
    expect(s.pendingReactions).toEqual([]);
  });

  it('switching channel drops a half-written reply or edit', () => {
    let s = chatReducer(open(), { type: 'reply', to: { u: 'amy', x: 'hi' } });
    s = chatReducer(s, { type: 'channel', slug: 'help' });
    expect(s.replyTo).toBeNull();
    expect(s.channel).toBe('help');
  });

  it('reply and edit replace each other', () => {
    let s = chatReducer(open(), { type: 'reply', to: { u: 'amy', x: 'hi' } });
    s = chatReducer(s, { type: 'edit', editing: { key: 'k', text: 't' } });
    expect(s.replyTo).toBeNull();
    s = chatReducer(s, { type: 'reply', to: { u: 'bob', x: 'yo' } });
    expect(s.editing).toBeNull();
  });

  it('read markers only move forward', () => {
    let s = chatReducer(open(), { type: 'seen', channel: 'help', ts: '5' });
    s = chatReducer(s, { type: 'seen', channel: 'help', ts: '3' });
    expect(s.chanSeen.help).toBe('5');
  });

  it('typing: never ourselves, cleared when they speak, expired after the ttl', () => {
    let s = chatReducer(open(), {
      type: 'roomLoaded',
      room: 'SoulSync',
      body: body([]),
      now: 0,
      atBottom: true,
    });
    s = chatReducer(s, { type: 'typing', user: 'me', at: 1 });
    expect(s.typing).toEqual({});
    s = chatReducer(s, { type: 'typing', user: 'amy', at: 1000 });
    s = chatReducer(s, { type: 'typing', user: 'bob', at: 1000 });
    s = chatReducer(s, {
      type: 'pushed',
      room: 'SoulSync',
      messages: [m('amy', '9', 'done')],
      now: 0,
    });
    expect(Object.keys(s.typing)).toEqual(['bob']);
    s = chatReducer(s, { type: 'typingExpire', now: 1000 + TYPING_TTL_MS + 1 });
    expect(s.typing).toEqual({});
  });

  it('a DM keeps our unconfirmed sends until slskd lists them', () => {
    let s = chatReducer(open(), { type: 'openPm', user: 'amy' });
    const now = Date.parse('2026-12-08T10:00:10Z');
    s = chatReducer(s, {
      type: 'sendPending',
      msg: {
        username: 'me',
        timestamp: '2026-12-08T10:00:05Z',
        message: 'yo',
        self: true,
        direction: 'Out',
        _pending: true,
        _cid: 'c',
      },
    });
    s = chatReducer(s, {
      type: 'pmLoaded',
      user: 'amy',
      messages: [m('amy', '2026-12-08T09:00:00', 'hey')],
      canSend: true,
      now,
    });
    expect(s.pmMsgs.map((x) => x.message)).toEqual(['hey', 'yo']);
    s = chatReducer(s, {
      type: 'pmLoaded',
      user: 'amy',
      messages: [
        m('amy', '2026-12-08T09:00:00', 'hey'),
        m('amy', '2026-12-08T10:00:06', 'yo', { direction: 'Out' }),
      ],
      canSend: true,
      now,
    });
    expect(s.pmMsgs.filter((x) => x.message === 'yo')).toHaveLength(1);
    expect(s.pmMsgs.some((x) => x._pending)).toBe(false);
  });

  it("a room's bus events never land in another room, and a new room starts clean", () => {
    let s = open();
    const log = [{ username: 'amy', timestamp: '1', p: { k: 'topic.set', t: 'hi' } }];
    s = chatReducer(s, { type: 'protocol', room: 'Elsewhere', log });
    expect(s.protocol).toEqual([]);
    s = chatReducer(s, { type: 'protocol', room: 'SoulSync', log });
    expect(s.protocol).toEqual(log);
    s = chatReducer(s, { type: 'openRoom', room: 'Other', newMarker: null, chanSeen: {} });
    expect(s.protocol).toEqual([]);
  });

  it('search results for an older query are ignored', () => {
    let s = chatReducer(open(), { type: 'search', q: 'a' });
    s = chatReducer(s, { type: 'search', q: 'ab' });
    const stale = chatReducer(s, { type: 'searchResults', q: 'a', results: [] });
    expect(stale.search?.results).toBeNull();
    s = chatReducer(s, { type: 'searchResults', q: 'ab', results: [m('amy', '1', 'ab')] });
    expect(s.search?.results).toHaveLength(1);
  });
});
