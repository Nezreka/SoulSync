// the chat page's state and every change to it, as one pure reducer (tested
// in -chat.store.test.ts). the hook in -use-chat.ts does the fetching and
// timing; nothing here touches the network or the DOM.

import { t as i18nT } from '@/i18n';

import type {
  ChatConversation,
  ChatMessage,
  ChatProtocolEvent,
  ChatRoomRef,
  ChatRoomResponse,
  ChatStatus,
  ChatView,
} from './-chat.types';

import {
  DEFAULT_CHANNEL,
  confirmedReactions,
  isSelf,
  mergeMessages,
  msgKey,
  roomUserNames,
  sortMessages,
  STORE_TRIM,
} from './-chat.logic';

/** three failed polls in a row, with something already on screen, is a problem worth saying */
export const FAIL_STREAK_LIMIT = 3;
/** a typing mark lasts this long (the sender re-announces every 20s) */
export const TYPING_TTL_MS = 25_000;

export interface ChatState {
  status: ChatStatus | null;
  statusError: string | null;
  home: string;
  rooms: ChatRoomRef[];
  canManage: boolean;
  view: ChatView | null;
  /** the open room's store: archive pages + live tail, merged */
  msgs: ChatMessage[];
  pmMsgs: ChatMessage[];
  users: string[];
  /** false: the room's auto-join is off and the page shows the join gate */
  joined: boolean | null;
  canSend: boolean;
  loaded: boolean;
  historyDone: boolean;
  loadingOlder: boolean;
  failStreak: number;
  /** the last poll failure, in the server's words */
  problem: string | null;
  channel: string;
  thread: { id: string; name: string } | null;
  replyTo: { u: string; x: string } | null;
  editing: { key: string; text: string } | null;
  chanSeen: Record<string, string>;
  /** "msgKey|emoji" reactions of ours the room hasn't echoed yet */
  pendingReactions: string[];
  convos: ChatConversation[];
  typing: Record<string, number>;
  /** the frozen "last read" time for the NEW line (set when a room opens) */
  newMarker: string | null;
  /** archive search: null when not searching */
  search: { q: string; results: ChatMessage[] | null; error?: string } | null;
  /** the open room's bus events (pins, hides, topic...), oldest first */
  protocol: ChatProtocolEvent[];
}

export const initialChatState: ChatState = {
  status: null,
  statusError: null,
  home: '',
  rooms: [],
  canManage: false,
  view: null,
  msgs: [],
  pmMsgs: [],
  users: [],
  joined: null,
  canSend: false,
  loaded: false,
  historyDone: false,
  loadingOlder: false,
  failStreak: 0,
  problem: null,
  channel: DEFAULT_CHANNEL,
  thread: null,
  replyTo: null,
  editing: null,
  chanSeen: {},
  pendingReactions: [],
  convos: [],
  typing: {},
  newMarker: null,
  search: null,
  protocol: [],
};

export type ChatAction =
  | { type: 'status'; status: ChatStatus }
  | { type: 'statusFailed'; error: string }
  | { type: 'rooms'; home: string; rooms: ChatRoomRef[]; canManage: boolean }
  | { type: 'openRoom'; room: string; newMarker: string | null; chanSeen: Record<string, string> }
  | { type: 'openPm'; user: string }
  | { type: 'roomLoaded'; room: string; body: ChatRoomResponse; now: number; atBottom: boolean }
  | { type: 'pushed'; room: string; messages: ChatMessage[]; now: number }
  | { type: 'pmLoaded'; user: string; messages: ChatMessage[]; canSend: boolean; now: number }
  | { type: 'pollFailed'; error: string }
  | { type: 'olderLoading' }
  | { type: 'olderLoaded'; room: string; messages: ChatMessage[]; done: boolean }
  | { type: 'olderFailed' }
  | { type: 'sendPending'; msg: ChatMessage }
  | { type: 'sendFailed'; cid: string; error: string }
  | { type: 'dropMessage'; cid: string }
  | { type: 'retrying'; cid: string; timestamp: string }
  | { type: 'channel'; slug: string }
  | { type: 'thread'; thread: { id: string; name: string } | null }
  | { type: 'reply'; to: { u: string; x: string } | null }
  | { type: 'edit'; editing: { key: string; text: string } | null }
  | { type: 'seen'; channel: string; ts: string }
  | { type: 'reactPending'; key: string }
  | { type: 'reactFailed'; key: string }
  | { type: 'convos'; convos: ChatConversation[] }
  | { type: 'typing'; user: string; at: number }
  | { type: 'typingExpire'; now: number }
  | { type: 'search'; q: string | null }
  | { type: 'searchResults'; q: string; results: ChatMessage[]; error?: string }
  | { type: 'protocol'; room: string; log: ChatProtocolEvent[] };

function isRoomView(s: ChatState, room?: string): boolean {
  return s.view?.kind === 'room' && (room === undefined || s.view.room === room);
}

function clearTypersWhoSpoke(typing: Record<string, number>, msgs: readonly ChatMessage[]) {
  let next = typing;
  for (const m of msgs) {
    const u = m.username;
    if (u && next[u] !== undefined) {
      if (next === typing) next = { ...typing };
      delete next[u];
    }
  }
  return next;
}

function selfOf(s: ChatState): string {
  return s.status?.username ?? '';
}

export function chatReducer(s: ChatState, a: ChatAction): ChatState {
  switch (a.type) {
    case 'status':
      return { ...s, status: a.status, statusError: null, home: s.home || a.status.room };
    case 'statusFailed':
      return { ...s, statusError: a.error };
    case 'rooms':
      return { ...s, home: a.home || s.home, rooms: a.rooms, canManage: a.canManage };
    case 'openRoom':
      if (isRoomView(s, a.room)) return { ...s, search: null };
      return {
        ...s,
        view: { kind: 'room', room: a.room },
        msgs: [],
        users: [],
        joined: null,
        loaded: false,
        historyDone: false,
        loadingOlder: false,
        failStreak: 0,
        problem: null,
        channel: DEFAULT_CHANNEL,
        thread: null,
        replyTo: null,
        editing: null,
        chanSeen: a.chanSeen,
        pendingReactions: [],
        typing: {},
        newMarker: a.newMarker,
        search: null,
        protocol: [],
      };
    case 'openPm':
      if (s.view?.kind === 'pm' && s.view.user === a.user) return s;
      return {
        ...s,
        view: { kind: 'pm', user: a.user },
        pmMsgs: [],
        loaded: false,
        failStreak: 0,
        problem: null,
        replyTo: null,
        editing: null,
        newMarker: null,
        search: null,
      };
    case 'roomLoaded': {
      if (!isRoomView(s, a.room)) return s; // a late answer for a room we left
      if (a.body.joined === false) {
        return {
          ...s,
          joined: false,
          canSend: !!a.body.can_send,
          loaded: true,
          failStreak: 0,
          problem: null,
        };
      }
      const merged = mergeMessages(s.msgs, a.body.messages, selfOf(s), a.now);
      let msgs = merged.msgs;
      let historyDone = s.historyDone;
      // deep scrollback is let go once the reader is back at the bottom
      if (a.atBottom && msgs.length > STORE_TRIM) {
        msgs = msgs.slice(-STORE_TRIM);
        historyDone = false;
      }
      const done = new Set(confirmedReactions(msgs, new Set(s.pendingReactions), selfOf(s)));
      return {
        ...s,
        msgs,
        historyDone,
        users: roomUserNames(a.body.users),
        joined: true,
        canSend: !!a.body.can_send,
        loaded: true,
        failStreak: 0,
        problem: null,
        pendingReactions: done.size
          ? s.pendingReactions.filter((k) => !done.has(k))
          : s.pendingReactions,
        typing: clearTypersWhoSpoke(s.typing, merged.added),
      };
    }
    case 'pushed': {
      if (!isRoomView(s, a.room) || !s.loaded) return s;
      const merged = mergeMessages(s.msgs, a.messages, selfOf(s), a.now);
      if (!merged.changed) return s;
      return { ...s, msgs: merged.msgs, typing: clearTypersWhoSpoke(s.typing, merged.added) };
    }
    case 'pmLoaded': {
      if (s.view?.kind !== 'pm' || s.view.user !== a.user) return s;
      // our unconfirmed sends ride along until slskd lists them
      const keep = s.pmMsgs.filter(
        (p) =>
          (p._pending || p._failed) &&
          !a.messages.some(
            (im) => (isSelf(im) || im.username === selfOf(s)) && im.message === p.message,
          ),
      );
      const expired = keep.map((p) =>
        p._pending && a.now - (Date.parse(p.timestamp ?? '') || 0) >= 45_000
          ? {
              ...p,
              _pending: false,
              _failed: i18nT('chat.logic.notConfirmedSoulseek', {
                defaultValue: 'not confirmed by Soulseek',
              }),
            }
          : p,
      );
      return {
        ...s,
        pmMsgs: sortMessages([...a.messages, ...expired]),
        canSend: a.canSend,
        loaded: true,
        failStreak: 0,
        problem: null,
      };
    }
    case 'pollFailed':
      return {
        ...s,
        failStreak: s.failStreak + 1,
        problem: a.error,
        canSend: false,
        loaded: s.loaded,
      };
    case 'olderLoading':
      return { ...s, loadingOlder: true };
    case 'olderLoaded': {
      if (!isRoomView(s, a.room)) return { ...s, loadingOlder: false };
      const merged = mergeMessages(s.msgs, a.messages, selfOf(s));
      return {
        ...s,
        msgs: merged.msgs,
        loadingOlder: false,
        historyDone: a.done || !a.messages.length,
      };
    }
    case 'olderFailed':
      return { ...s, loadingOlder: false };
    case 'sendPending':
      if (s.view?.kind === 'pm') return { ...s, pmMsgs: [...s.pmMsgs, a.msg] };
      return { ...s, msgs: [...s.msgs, a.msg] };
    case 'sendFailed': {
      const mark = (list: ChatMessage[]) =>
        list.map((m) => (m._cid === a.cid ? { ...m, _pending: false, _failed: a.error } : m));
      return { ...s, msgs: mark(s.msgs), pmMsgs: mark(s.pmMsgs) };
    }
    case 'retrying': {
      const mark = (list: ChatMessage[]) =>
        list.map((m) =>
          m._cid === a.cid
            ? { ...m, _pending: true, _failed: undefined, timestamp: a.timestamp }
            : m,
        );
      return { ...s, msgs: mark(s.msgs), pmMsgs: mark(s.pmMsgs) };
    }
    case 'dropMessage':
      return {
        ...s,
        msgs: s.msgs.filter((m) => m._cid !== a.cid),
        pmMsgs: s.pmMsgs.filter((m) => m._cid !== a.cid),
      };
    case 'channel':
      if (s.channel === a.slug && !s.thread) return s;
      return { ...s, channel: a.slug, thread: null, replyTo: null, editing: null };
    case 'thread':
      return { ...s, thread: a.thread, replyTo: null, editing: null };
    case 'reply':
      return { ...s, replyTo: a.to, editing: a.to ? null : s.editing };
    case 'edit':
      return { ...s, editing: a.editing, replyTo: a.editing ? null : s.replyTo };
    case 'seen':
      if (!a.ts || (s.chanSeen[a.channel] ?? '') >= a.ts) return s;
      return { ...s, chanSeen: { ...s.chanSeen, [a.channel]: a.ts } };
    case 'reactPending':
      return s.pendingReactions.includes(a.key)
        ? s
        : { ...s, pendingReactions: [...s.pendingReactions, a.key] };
    case 'reactFailed':
      return { ...s, pendingReactions: s.pendingReactions.filter((k) => k !== a.key) };
    case 'convos':
      return { ...s, convos: a.convos };
    case 'typing':
      if (!a.user || a.user === selfOf(s)) return s;
      return { ...s, typing: { ...s.typing, [a.user]: a.at } };
    case 'typingExpire': {
      const cut = a.now - TYPING_TTL_MS;
      const live = Object.entries(s.typing).filter(([, at]) => at >= cut);
      return live.length === Object.keys(s.typing).length
        ? s
        : { ...s, typing: Object.fromEntries(live) };
    }
    case 'search':
      return { ...s, search: a.q === null ? null : { q: a.q, results: null } };
    case 'protocol':
      // events for a room we've left never reach this room's folds
      if (!isRoomView(s, a.room)) return s;
      return { ...s, protocol: a.log };
    case 'searchResults':
      if (!s.search || s.search.q !== a.q) return s;
      return { ...s, search: { q: a.q, results: a.results, error: a.error } };
    default:
      return s;
  }
}

/** a problem banner replaces the room only when nothing is on screen, or it kept failing */
export function problemShown(s: ChatState): boolean {
  if (!s.problem) return false;
  return !s.loaded || s.failStreak >= FAIL_STREAK_LIMIT;
}

/** a small "reconnecting" pill while a loaded view rides out a hiccup */
export function reconnecting(s: ChatState): boolean {
  return !!s.problem && s.loaded && s.failStreak < FAIL_STREAK_LIMIT;
}

export function reactionKey(m: ChatMessage, emoji: string): string {
  return `${msgKey(m)}|${emoji}`;
}
