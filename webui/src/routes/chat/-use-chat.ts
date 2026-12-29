import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';

import { t as i18nT } from '@/i18n';

import type { ChatMessage, ChatProtocolEvent } from './-chat.types';

import { ChatFailure, chatApi, type ChatApi } from './-chat.api';
import {
  buildRoomPayload,
  DEFAULT_CHANNEL,
  msgKey,
  newestIn,
  plainMode,
  type ChatCardMeta,
  type ChatFileMeta,
} from './-chat.logic';
import { mergeProtocol } from './-chat.protocol';
import { avatarId as savedAvatarId, cleanBadge } from './-chat.settings';
import { addressedTo, offerFiles, type ShareOfferPayload } from './-chat.share';
import { chatReducer, initialChatState, reactionKey } from './-chat.store';

/** the vanilla page's cadence: 4s, and only while the page is on screen */
export const POLL_MS = 4000;
/** our own "typing" is announced at most this often */
export const TYPING_SEND_GAP_MS = 20_000;

// the same browser storage chat.js reads, so a reader moving between the two
// pages keeps their read markers, filter and blocks
function toast(message: string, type = 'info') {
  (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);
}

/** chat.js's ping (the mention sound, off unless the user turned it on) */
function playPing() {
  (globalThis as { ChatPage?: { ping?: () => void } }).ChatPage?.ping?.();
}

export const store = {
  get(key: string): string | null {
    try {
      return globalThis.localStorage?.getItem(key) ?? null;
    } catch {
      return null;
    }
  },
  set(key: string, value: string) {
    try {
      globalThis.localStorage?.setItem(key, value);
    } catch {
      /* private mode */
    }
  },
  list(key: string): string[] {
    try {
      const v = JSON.parse(store.get(key) ?? '[]') as unknown;
      return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
    } catch {
      return [];
    }
  },
};

function loadChanSeen(room: string): Record<string, string> {
  try {
    const map = JSON.parse(store.get(`chat_chan_seen_${room}`) ?? '{}') as Record<string, unknown>;
    const clean: Record<string, string> = {};
    for (const [k, v] of Object.entries(map ?? {})) {
      if (typeof v === 'string' && v) clean[k.slice(0, 48)] = v.slice(0, 40);
    }
    return clean;
  } catch {
    return {};
  }
}

function pageVisible(): boolean {
  return typeof document === 'undefined' || document.visibilityState !== 'hidden';
}

function avatarId(): number {
  const n = Number.parseInt(store.get('chat_avatar') ?? '', 10);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

let cidSeq = 0;
function newCid(): string {
  cidSeq += 1;
  return `c${Date.now().toString(36)}${cidSeq}`;
}

/** where chat.js asked the page to open (message-this-user, a toast's Open), taken once */
export function takePendingOpen(): { room?: string; pm?: string } | null {
  const g = globalThis as { __ssChatOpen?: { room?: unknown; pm?: unknown } };
  const t = g.__ssChatOpen;
  delete g.__ssChatOpen;
  if (!t || typeof t !== 'object') return null;
  if (typeof t.pm === 'string' && t.pm) return { pm: t.pm };
  if (typeof t.room === 'string' && t.room) return { room: t.room };
  return null;
}

type ChatJs = {
  setRoom?: (room: string | null, canSend: boolean, viewing: boolean) => void;
  markRoomSeen?: () => void;
  takePendingShare?: () => {
    room?: string;
    from: string;
    p: Partial<ShareOfferPayload>;
    /** when chat.js kept it (ms) */
    at?: number;
  } | null;
};
const chatJs = () => (globalThis as { ChatPage?: ChatJs }).ChatPage;

/** rooms we've said hello in this session (chat.js state.beaconed) */
const beaconed = new Set<string>();
/** for tests: forget the hellos */
export function resetBeacons(): void {
  beaconed.clear();
}

/** chat.js's PENDING_SHARE_TTL: an offer left this long has gone stale */
const PENDING_SHARE_TTL = 30 * 60 * 1000;

export interface UseChatOptions {
  api?: ChatApi;
  /** the room or DM to open first (?room= / ?pm=), else the home room */
  initial?: { room?: string; pm?: string };
  /** the view changed: the route keeps ?room= / ?pm= in step with it */
  onView?: (v: { room?: string; pm?: string }) => void;
  /** for tests: a fixed poll cadence (0 = no timer) */
  pollMs?: number;
}

export function useChat(opts: UseChatOptions = {}) {
  const api = opts.api ?? chatApi;
  const pollMs = opts.pollMs ?? POLL_MS;
  const [state, dispatch] = useReducer(chatReducer, initialChatState);
  const stateRef = useRef(state);
  stateRef.current = state;
  const atBottomRef = useRef(true);
  const lastTypingSent = useRef(0);
  // the open room's bus log, kept here so two quick arrivals can't race
  const protoRef = useRef<{ room: string; log: ChatProtocolEvent[] }>({ room: '', log: [] });
  // a room's first protocol load is history: offers in it were made before
  // we looked, so only events after it open the incoming-share sheet
  const shareArmed = useRef(false);
  /** a direct share offered to us, waiting for accept or decline */
  const [incomingShare, setIncomingShare] = useState<{
    from: string;
    p: Partial<ShareOfferPayload>;
  } | null>(null);
  const acceptShareRef = useRef<
    ((from: string, p: Partial<ShareOfferPayload>) => Promise<boolean>) | null
  >(null);
  const typingArmedAt = useRef(0);
  const ssOnlyRef = useRef(store.get('chat_ss_only') === '1');

  const selfName = state.status?.username ?? '';
  const view = state.view;
  const viewKey = view ? `${view.kind}:${view.kind === 'room' ? view.room : view.user}` : '';
  const isRoom = view?.kind === 'room';
  const room = view?.kind === 'room' ? view.room : '';
  const channelled = isRoom && (!state.home || room === state.home);

  const openRoom = useCallback((name: string) => {
    if (!name) return;
    typingArmedAt.current = Date.now() + 1500; // archive replays aren't live typing
    protoRef.current = { room: name, log: [] };
    shareArmed.current = false;
    dispatch({
      type: 'openRoom',
      room: name,
      newMarker: store.get(`chat_seen_${name}`),
      chanSeen: loadChanSeen(name),
    });
  }, []);

  const openPm = useCallback((user: string) => {
    if (user) dispatch({ type: 'openPm', user });
  }, []);

  // tell chat.js the room this page last had open, whether we can send there
  // and whether it's the view now (not a DM): now-playing presence follows a
  // room you were in and stops in a DM, mention toasts stay quiet only for the
  // room on screen, and the room's bus keeps being answered after you leave.
  // a room view also clears the room's share of the nav badge
  const busRoom = useRef('');
  const busCanSend = useRef(false);
  useEffect(() => {
    if (!view) return;
    if (room) {
      busRoom.current = room;
      busCanSend.current = state.canSend;
    }
    chatJs()?.setRoom?.(busRoom.current || null, busCanSend.current, !!room);
    if (room) chatJs()?.markRoomSeen?.();
  }, [view, room, state.canSend]);

  // a share offered to us while the page was away (chat.js kept it): shown
  // once we're in its room. chat.js keeps one also while the page shows a DM
  // (it has the room's bus then), so every room view looks again. one held
  // for another room gives way to a newer one, and goes stale like chat.js's
  const pendingShare = useRef<ReturnType<NonNullable<ChatJs['takePendingShare']>>>(null);
  useEffect(() => {
    if (!room) return;
    const held = pendingShare.current;
    const taken = chatJs()?.takePendingShare?.() ?? null;
    pendingShare.current = null;
    const ps = !held || (taken && (taken.at ?? 0) >= (held.at ?? 0)) ? taken : held;
    if (!ps || Date.now() - (ps.at ?? Date.now()) > PENDING_SHARE_TTL) return;
    if (!ps.room || ps.room === room) setIncomingShare({ from: ps.from, p: ps.p });
    else pendingShare.current = ps;
  }, [room]);

  // "message this user", a toast's Open (chat.js openChat): the target waits
  // on window.__ssChatOpen. Boot takes it, so it wins over the home room;
  // once booted, ss:chat-open opens it in place
  const booted = useRef(false);
  const openTarget = useCallback(
    (t: { room?: string; pm?: string } | null | undefined) => {
      if (t?.pm) openPm(t.pm);
      else if (t?.room) openRoom(t.room);
    },
    [openPm, openRoom],
  );
  useEffect(() => {
    const onOpen = () => {
      if (booted.current) openTarget(takePendingOpen());
    };
    window.addEventListener('ss:chat-open', onOpen);
    return () => window.removeEventListener('ss:chat-open', onOpen);
  }, [openTarget]);

  // the url follows the view (a reload or a shared link lands on it again);
  // the effect below sees it's already on screen and opens nothing
  const pmUser = view?.kind === 'pm' ? view.user : '';
  const onViewRef = useRef(opts.onView);
  onViewRef.current = opts.onView;
  useEffect(() => {
    if (pmUser) onViewRef.current?.({ pm: pmUser });
    else if (room) onViewRef.current?.({ room });
  }, [pmUser, room]);

  // /chat?room= and ?pm= (a link, a toast) open that room or DM, also when
  // the page is already up: unless it's already what's on screen
  const wantPm = opts.initial?.pm ?? '';
  const wantRoom = opts.initial?.room ?? '';
  useEffect(() => {
    if (!booted.current) return;
    const v = stateRef.current.view;
    if (wantPm && !(v?.kind === 'pm' && v.user === wantPm)) openPm(wantPm);
    else if (!wantPm && wantRoom && !(v?.kind === 'room' && v.room === wantRoom))
      openRoom(wantRoom);
  }, [wantPm, wantRoom, openPm, openRoom]);

  // boot: who we are, which rooms, then the first view
  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const status = await api.status();
        if (!alive) return;
        // renderRich marks an @mention of us from chat.js's own idea of who we
        // are, which its page used to set; tell it before the first paint
        (
          globalThis as { ChatPage?: { setSelfName?: (n: string) => void } }
        ).ChatPage?.setSelfName?.(status.username ?? '');
        // the server's copy of our face and flair wins. every line we send
        // carries both, and only opening the settings used to fetch them
        if (status.avatar !== undefined)
          store.set('chat_avatar', String(savedAvatarId(status.avatar)));
        if (status.badge !== undefined) store.set('chat_badge', cleanBadge(status.badge));
        dispatch({ type: 'status', status });
        try {
          const rooms = await api.rooms();
          if (alive) {
            dispatch({
              type: 'rooms',
              home: rooms.home ?? status.room,
              rooms: rooms.rooms ?? [],
              canManage: !!rooms.can_manage,
            });
          }
        } catch {
          /* the rail falls back to the home room */
        }
        if (!alive) return;
        const pend = takePendingOpen();
        const pm = pend ? pend.pm : opts.initial?.pm;
        if (pm) openPm(pm);
        else openRoom((pend ? pend.room : opts.initial?.room) || status.room);
        booted.current = true;
      } catch (e) {
        if (alive)
          dispatch({
            type: 'statusFailed',
            error:
              e instanceof Error
                ? e.message
                : i18nT('chat.api.unavailable', { defaultValue: 'Chat is unavailable right now.' }),
          });
      }
    })();
    return () => {
      alive = false;
    };
    // boot once; later navigation goes through openRoom/openPm
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api]);

  // pages that act on bus events as they arrive (the arcade answers syncs
  // and shots), each told once per new batch
  const freshSubs = useRef(
    new Set<(room: string, fresh: ChatProtocolEvent[], live: boolean) => void>(),
  );
  const onFresh = useCallback(
    (fn: (room: string, fresh: ChatProtocolEvent[], live: boolean) => void) => {
      freshSubs.current.add(fn);
      return () => {
        freshSubs.current.delete(fn);
      };
    },
    [],
  );

  const ingestProtocol = useCallback(
    (roomName: string, events: ChatProtocolEvent[] | undefined, pushed = false) => {
      if (protoRef.current.room !== roomName) return;
      const { log, fresh } = mergeProtocol(protoRef.current.log, events);
      if (!fresh.length) return;
      protoRef.current = { room: roomName, log };
      dispatch({ type: 'protocol', room: roomName, log });
      // chat.js's card builders read the log (a wanted card's "offered by" badge)
      (
        globalThis as { ChatPage?: { setProtocolLog?: (l: unknown[]) => void } }
      ).ChatPage?.setProtocolLog?.(log);
      // a socket push is news, always. a fetch is the room's archive until its
      // first load is in (refresh arms it), so its history never pops up
      const live = pushed || shareArmed.current;
      for (const fn of freshSubs.current) {
        try {
          fn(roomName, fresh, live);
        } catch {
          /* one listener's mistake is not the room's */
        }
      }
      const self = stateRef.current.status?.username ?? '';
      for (const ev of fresh) {
        if (ev.p.k === 'typ' && Date.now() > typingArmedAt.current) {
          dispatch({ type: 'typing', user: String(ev.username ?? ''), at: Date.now() });
        }
        const from = String(ev.username ?? '');
        if (!live || !from || from === self) continue;
        const p = ev.p as Partial<ShareOfferPayload> & { k: string };
        if (p.k === 'want.share' && addressedTo(p, self)) {
          playPing();
          if (store.get('chat_autoshare') === '1') {
            toast(
              i18nT('chat.logic.autoAcceptShare', {
                defaultValue: '⚡ Auto-accepting share for "{{item}}" from @{{from}}…',
                item: p.t || i18nT('chat.logic.release', { defaultValue: 'release' }),
                from,
              }),
              'info',
            );
            void acceptShareRef.current?.(from, p);
          } else {
            setIncomingShare({ from, p });
          }
        } else if (p.k === 'want.accept' && addressedTo(p, self)) {
          toast(
            i18nT('chat.logic.shareAccepted', {
              defaultValue: '🎉 @{{from}} accepted your share of "{{item}}"!',
              from,
              item: p.t || i18nT('chat.logic.wantedRelease', { defaultValue: 'wanted release' }),
            }),
            'success',
          );
        }
      }
    },
    [],
  );

  /**
   * say hello once per room per session (chat.js _sendJoinBeacon): it carries
   * our avatar, so the room has a face for us before we've said anything, and
   * marks us SoulSync in their member lists. never in plain text, where it
   * would be a line of noise for vanilla clients, and not without an avatar
   */
  const sendJoinBeacon = useCallback(
    (roomName: string) => {
      const s = stateRef.current;
      const av = avatarId();
      if (!av || beaconed.has(roomName)) return;
      const plain = plainMode({
        isRoom: true,
        ssOnly: ssOnlyRef.current,
        channelled,
        channel: s.channel,
        thread: s.thread?.id ?? null,
      });
      if (plain) return;
      beaconed.add(roomName);
      api.protocol(roomName, { k: 'hello', av }).catch(() => beaconed.delete(roomName));
    },
    [api, channelled],
  );

  const refresh = useCallback(async () => {
    const s = stateRef.current;
    const v = s.view;
    if (!v || !pageVisible()) return;
    const convos = api
      .conversations()
      .then((r) => dispatch({ type: 'convos', convos: r.conversations ?? [] }))
      .catch(() => undefined);
    try {
      if (v.kind === 'room') {
        const body = await api.room(v.room);
        dispatch({
          type: 'roomLoaded',
          room: v.room,
          body,
          now: Date.now(),
          atBottom: atBottomRef.current,
        });
        ingestProtocol(v.room, body.protocol);
        // anything after the room's first load is live (an offer made now)
        shareArmed.current = true;
        if (body.joined !== false && body.can_send) sendJoinBeacon(v.room);
      } else {
        const body = await api.conversation(v.user);
        dispatch({
          type: 'pmLoaded',
          user: v.user,
          messages: body.messages ?? [],
          canSend: !!body.can_send,
          now: Date.now(),
        });
      }
    } catch (e) {
      dispatch({
        type: 'pollFailed',
        error:
          e instanceof Error
            ? e.message
            : i18nT('chat.api.unavailable', { defaultValue: 'Chat is unavailable right now.' }),
      });
    }
    await convos;
  }, [api, ingestProtocol, sendJoinBeacon]);

  // poll the open view: at once on open, then every 4s while visible
  useEffect(() => {
    if (!viewKey) return;
    void refresh();
    if (!pollMs) return;
    let timer: ReturnType<typeof setInterval> | null = setInterval(() => void refresh(), pollMs);
    const onVis = () => {
      if (document.visibilityState === 'hidden') {
        if (timer) clearInterval(timer);
        timer = null;
      } else if (!timer) {
        void refresh();
        timer = setInterval(() => void refresh(), pollMs);
      }
    };
    document.addEventListener('visibilitychange', onVis);
    return () => {
      if (timer) clearInterval(timer);
      document.removeEventListener('visibilitychange', onVis);
    };
  }, [viewKey, pollMs, refresh]);

  // live pushes from the socket (core.js re-dispatches them as ss:chat-*)
  useEffect(() => {
    const onMsgs = (e: Event) => {
      const d = (e as CustomEvent<{ room?: string; messages?: ChatMessage[] }>).detail;
      const v = stateRef.current.view;
      if (!d || v?.kind !== 'room' || (d.room && d.room !== v.room)) return;
      if (d.messages?.length)
        dispatch({ type: 'pushed', room: v.room, messages: d.messages, now: Date.now() });
      else void refresh();
    };
    const onProto = (e: Event) => {
      const d = (e as CustomEvent<{ room?: string; events?: ChatProtocolEvent[] }>).detail;
      const v = stateRef.current.view;
      if (d && v?.kind === 'room' && d.room === v.room) ingestProtocol(v.room, d.events, true);
    };
    const onUnread = () => void refresh();
    window.addEventListener('ss:chat-room-message', onMsgs);
    window.addEventListener('ss:chat-room-protocol', onProto);
    window.addEventListener('ss:chat-unread', onUnread);
    return () => {
      window.removeEventListener('ss:chat-room-message', onMsgs);
      window.removeEventListener('ss:chat-room-protocol', onProto);
      window.removeEventListener('ss:chat-unread', onUnread);
    };
  }, [ingestProtocol, refresh]);

  // typing marks fade on their own
  useEffect(() => {
    if (!Object.keys(state.typing).length) return;
    const t = setTimeout(() => dispatch({ type: 'typingExpire', now: Date.now() }), 5000);
    return () => clearTimeout(t);
  }, [state.typing]);

  // reading at the bottom moves the read markers forward (room + channel)
  const markRead = useCallback(() => {
    const s = stateRef.current;
    if (s.view?.kind !== 'room' || !pageVisible() || !s.msgs.length) return;
    const confirmed = s.msgs.filter((m) => !m._pending && !m._failed);
    const newest = confirmed.length ? String(confirmed[confirmed.length - 1]!.timestamp ?? '') : '';
    if (newest) store.set(`chat_seen_${s.view.room}`, newest);
    const ch = newestIn(s.msgs, s.channel);
    if (ch && (s.chanSeen[s.channel] ?? '') < ch) {
      dispatch({ type: 'seen', channel: s.channel, ts: ch });
      store.set(
        `chat_chan_seen_${s.view.room}`,
        JSON.stringify({ ...s.chanSeen, [s.channel]: ch }),
      );
    }
  }, []);

  const setAtBottom = useCallback(
    (v: boolean) => {
      atBottomRef.current = v;
      if (v) markRead();
    },
    [markRead],
  );

  useEffect(() => {
    if (atBottomRef.current) markRead();
  }, [state.msgs, state.channel, markRead]);

  const loadOlder = useCallback(async () => {
    const s = stateRef.current;
    if (s.view?.kind !== 'room' || s.loadingOlder || s.historyDone || !s.msgs.length) return;
    const oldest = s.msgs.find((m) => !m._pending && !m._failed);
    if (!oldest) return;
    const r = s.view.room;
    dispatch({ type: 'olderLoading' });
    try {
      const page = await api.history(r, String(oldest.timestamp ?? ''));
      dispatch({ type: 'olderLoaded', room: r, messages: page.messages ?? [], done: !!page.done });
    } catch {
      dispatch({ type: 'olderFailed' });
    }
  }, [api]);

  const deliver = useCallback(
    async (cid: string, text: string, payload: () => Promise<unknown>) => {
      try {
        await payload();
        void refresh();
      } catch (e) {
        dispatch({
          type: 'sendFailed',
          cid,
          error:
            e instanceof ChatFailure
              ? e.message
              : i18nT('chat.api.sendFailed', { defaultValue: 'Message not sent' }),
        });
        void text;
      }
    },
    [refresh],
  );

  /** send what's in the composer: shown at once, confirmed by the next poll */
  /**
   * one send path for everything: the composer (with its reply or edit), a
   * GIF, or a shared file (which carries its card facts, and never a reply).
   */
  const sendWith = useCallback(
    (
      raw: string,
      opts: { composer: boolean; file?: ChatFileMeta | null; card?: ChatCardMeta | null },
    ): boolean => {
      const s0 = stateRef.current;
      const s = opts.composer ? s0 : { ...s0, replyTo: null, editing: null };
      const text = raw.trim();
      const v = s.view;
      if (!text || !v || !s.canSend) return false;
      lastTypingSent.current = 0;
      const cid = newCid();
      const me = s.status?.username || 'you';
      const now = new Date().toISOString();
      if (v.kind === 'pm') {
        dispatch({
          type: 'sendPending',
          msg: {
            username: me,
            message: text,
            timestamp: now,
            self: true,
            direction: 'Out',
            _pending: true,
            _cid: cid,
          },
        });
        void deliver(cid, text, () => api.sendPm(v.user, text));
        return true;
      }
      const chan = channelled ? s.channel : DEFAULT_CHANNEL;
      // an edit only means something to SoulSync clients, so it always rides
      // the envelope (chat.js stripped the edit key in plain mode and posted
      // the new words as a second message)
      const plain =
        !s.editing &&
        plainMode({
          isRoom: true,
          ssOnly: ssOnlyRef.current,
          channelled,
          channel: chan,
          thread: s.thread?.id ?? null,
        });
      const payload = buildRoomPayload({
        text,
        room: v.room,
        plain,
        channelled,
        channel: chan,
        thread: s.thread,
        replyTo: s.replyTo,
        editKey: s.editing?.key ?? null,
        avatar: avatarId(),
        badge: (store.get('chat_badge') ?? '').trim().slice(0, 24),
        file: opts.file ?? null,
        card: opts.card ?? null,
      });
      // an edit changes a line already shown (the poll folds it in); anything
      // else shows straight away as ours, pending
      if (!s.editing) {
        dispatch({
          type: 'sendPending',
          msg: {
            username: me,
            message: text,
            timestamp: now,
            self: true,
            rich: !plain,
            chan: channelled ? chan : undefined,
            th: s.thread?.id,
            reply: plain ? undefined : (s.replyTo ?? undefined),
            file: plain ? undefined : (opts.file ?? undefined),
            np: plain ? undefined : opts.card?.np,
            want: plain ? undefined : opts.card?.want,
            _pending: true,
            _cid: cid,
          },
        });
      }
      if (opts.composer) {
        dispatch({ type: 'reply', to: null });
        dispatch({ type: 'edit', editing: null });
      }
      atBottomRef.current = true;
      void deliver(cid, text, () => api.send(payload));
      return true;
    },
    [api, channelled, deliver],
  );

  const send = useCallback((raw: string) => sendWith(raw, { composer: true }), [sendWith]);
  /** a GIF or a shared file: never carries the composer's reply or edit */
  const sendShared = useCallback(
    (text: string, file?: ChatFileMeta | null) => sendWith(text, { composer: false, file }),
    [sendWith],
  );

  /**
   * a Now Playing or Wanted card into the open room. a card needs the
   * SoulSync envelope: false (and nothing sent) in a DM or plain mode
   */
  const sendCard = useCallback(
    (text: string, card: ChatCardMeta): boolean => {
      const s = stateRef.current;
      if (s.view?.kind !== 'room' || !s.canSend) return false;
      const plain = plainMode({
        isRoom: true,
        ssOnly: ssOnlyRef.current,
        channelled,
        channel: s.channel,
        thread: s.thread?.id ?? null,
      });
      if (plain) return false;
      return sendWith(text, { composer: false, card });
    },
    [channelled, sendWith],
  );

  /**
   * an Overlay Studio template into the open room, as a card anyone can adopt
   * (chat.js _sendOverlayShare). rooms only and never plain text: the card is
   * envelope-only, so a PM or a plain send would arrive as nothing at all.
   * null when it went, else why not (the server names the half that didn't fit)
   */
  const sendOverlay = useCallback(
    async (name: string, definition: unknown): Promise<string | null> => {
      const s = stateRef.current;
      const v = s.view;
      if (v?.kind !== 'room' || !s.canSend)
        return i18nT('chat.logic.overlayRoomOnly', {
          defaultValue: 'Overlay templates can only be shared in a room',
        });
      const chan = channelled ? s.channel : DEFAULT_CHANNEL;
      const plain = plainMode({
        isRoom: true,
        ssOnly: ssOnlyRef.current,
        channelled,
        channel: chan,
        thread: s.thread?.id ?? null,
      });
      if (plain)
        return i18nT('chat.logic.overlayFormatOnly', {
          defaultValue: 'Overlay templates can only be shared in SoulSync format',
        });
      const payload = buildRoomPayload({
        text: '',
        room: v.room,
        plain: false,
        channelled,
        channel: chan,
        thread: s.thread,
        replyTo: null,
        editKey: null,
        avatar: avatarId(),
        badge: (store.get('chat_badge') ?? '').trim().slice(0, 24),
        card: { overlay: { n: name, d: definition } },
      });
      try {
        await api.send(payload);
      } catch (e) {
        return e instanceof Error && e.message
          ? e.message
          : i18nT('chat.logic.overlayShareFailed', {
              defaultValue: 'Could not share that template',
            });
      }
      atBottomRef.current = true;
      void refresh();
      return null;
    },
    [api, channelled, refresh],
  );

  const retry = useCallback(
    (m: ChatMessage) => {
      if (!m._cid) return;
      dispatch({ type: 'dropMessage', cid: m._cid });
      if (m.file?.url || m.file?.n) {
        sendShared(String(m.message ?? ''), m.file as ChatFileMeta);
      } else {
        send(String(m.message ?? ''));
      }
    },
    [send, sendShared],
  );

  const discard = useCallback((m: ChatMessage) => {
    if (m._cid) dispatch({ type: 'dropMessage', cid: m._cid });
  }, []);

  const react = useCallback(
    async (m: ChatMessage, emoji: string) => {
      const s = stateRef.current;
      if (s.view?.kind !== 'room' || !emoji) return;
      const key = reactionKey(m, emoji);
      dispatch({ type: 'reactPending', key });
      try {
        await api.react(
          s.view.room,
          { user: String(m.username ?? ''), text: String(m.message ?? '') },
          emoji,
        );
        void refresh();
      } catch {
        dispatch({ type: 'reactFailed', key });
      }
    },
    [api, refresh],
  );

  /** "typing…" for the room, at most every 20s, never for commands or plain mode */
  const noteTyping = useCallback(
    (value: string) => {
      const s = stateRef.current;
      if (s.view?.kind !== 'room' || !s.canSend || !value.trim() || value.startsWith('/')) return;
      const plain = plainMode({
        isRoom: true,
        ssOnly: ssOnlyRef.current,
        channelled,
        channel: s.channel,
        thread: s.thread?.id ?? null,
      });
      if (plain || Date.now() - lastTypingSent.current < TYPING_SEND_GAP_MS) return;
      lastTypingSent.current = Date.now();
      void api.protocol(s.view.room, { k: 'typ' }).catch(() => undefined);
    },
    [api, channelled],
  );

  /** a bus event into the open room (pin, hide, topic...); its echo folds it in */
  const sendProtocol = useCallback(
    async (p: { k: string; [key: string]: unknown }): Promise<boolean> => {
      const s = stateRef.current;
      if (s.view?.kind !== 'room' || !s.canSend) return false;
      try {
        await api.protocol(s.view.room, p);
        void refresh();
        return true;
      } catch {
        return false;
      }
    },
    [api, refresh],
  );

  /**
   * accept a direct share (chat.js _acceptIncomingShare): download the files
   * the offer names from the sharer's shares, or, when it names only part
   * of them, the whole folder it points at; then tell the sharer
   */
  const acceptShare = useCallback(
    async (from: string, p: Partial<ShareOfferPayload>): Promise<boolean> => {
      let { files, complete } = offerFiles(p);
      if (!complete && p.dir) {
        try {
          const folder = await api.shareFolder(from, p.dir);
          const all = (folder.files ?? []).map((f) => ({
            filename: f.filename,
            size: Number(f.size) || 0,
          }));
          if (all.length) files = all;
        } catch {
          /* the offer's own list is still worth downloading */
        }
      }
      if (!files.length) {
        toast(
          i18nT('chat.logic.shareNoFiles', { defaultValue: 'That share offer named no files' }),
          'error',
        );
        return false;
      }
      try {
        const res = await api.downloadFrom(from, files);
        const n = res.queued || files.length;
        toast(
          i18nT('chat.logic.queuedTracks', {
            count: n,
            from,
            defaultValue_one: '📥 Queued {{count}} track from @{{from}}, check Downloads!',
            defaultValue_other: '📥 Queued {{count}} tracks from @{{from}}, check Downloads!',
          }),
          'success',
        );
        void sendProtocol({
          k: 'want.accept',
          to: from,
          t: (p.t || '').slice(0, 120),
          a: (p.a || '').slice(0, 120),
        });
        return true;
      } catch (e) {
        toast(
          e instanceof Error
            ? e.message
            : i18nT('chat.api.downloadFromFailed', {
                defaultValue: 'Could not queue shared download',
              }),
          'error',
        );
        return false;
      }
    },
    [api, sendProtocol],
  );
  acceptShareRef.current = acceptShare;

  const runSearch = useCallback(
    async (text: string) => {
      const s = stateRef.current;
      const q = text.trim();
      if (s.view?.kind !== 'room') return;
      if (!q) {
        dispatch({ type: 'search', q: null });
        return;
      }
      dispatch({ type: 'search', q });
      try {
        const r = await api.search(s.view.room, q);
        dispatch({ type: 'searchResults', q, results: r.messages ?? [] });
      } catch (e) {
        dispatch({
          type: 'searchResults',
          q,
          results: [],
          error:
            e instanceof Error
              ? e.message
              : i18nT('chat.api.searchFailed', { defaultValue: 'Search failed.' }),
        });
      }
    },
    [api],
  );

  /**
   * after a settings save (chat.js saveSettings): reload the rooms, and
   * when the home room was renamed while it was the open room, follow it
   */
  /** the rail again (after a join, a leave, a rename); it keeps what it had on a miss */
  const reloadRooms = useCallback(
    async (home?: string) => {
      try {
        const rooms = await api.rooms();
        dispatch({
          type: 'rooms',
          home: rooms.home ?? home ?? stateRef.current.home,
          rooms: rooms.rooms ?? [],
          canManage: !!rooms.can_manage,
        });
      } catch {
        /* the rail keeps what it had */
      }
    },
    [api],
  );

  const afterSettings = useCallback(
    async (newHome: string | undefined) => {
      const s = stateRef.current;
      const wasHome = s.view?.kind === 'room' && s.view.room === s.home;
      await reloadRooms(newHome);
      if (wasHome && newHome && newHome !== s.home) openRoom(newHome);
      else void refresh();
    },
    [openRoom, refresh, reloadRooms],
  );

  /** join a public room (admin) and open it */
  const joinRoom = useCallback(
    async (name: string) => {
      await api.joinRoom(name);
      await reloadRooms();
      openRoom(name);
    },
    [api, openRoom, reloadRooms],
  );

  /** leave an extra room (admin); if it was open, go home */
  const leaveRoom = useCallback(
    async (name: string) => {
      await api.leaveRoom(name);
      await reloadRooms();
      const s = stateRef.current;
      if (s.view?.kind === 'room' && s.view.room === name) openRoom(s.home);
    },
    [api, openRoom, reloadRooms],
  );

  const [ssOnly, setSsOnlyState] = useReducer((_: boolean, v: boolean) => v, ssOnlyRef.current);
  const setSsOnly = useCallback((v: boolean) => {
    ssOnlyRef.current = v;
    store.set('chat_ss_only', v ? '1' : '0');
    setSsOnlyState(v);
  }, []);

  const actions = useMemo(
    () => ({
      openRoom,
      openPm,
      refresh,
      loadOlder,
      send,
      sendShared,
      sendCard,
      sendOverlay,
      sendProtocol,
      retry,
      discard,
      react,
      noteTyping,
      runSearch,
      setAtBottom,
      setSsOnly,
      afterSettings,
      joinRoom,
      leaveRoom,
      setChannel: (slug: string) => dispatch({ type: 'channel', slug }),
      openThread: (t: { id: string; name: string } | null) =>
        dispatch({ type: 'thread', thread: t }),
      reply: (to: { u: string; x: string } | null) => dispatch({ type: 'reply', to }),
      edit: (e: { key: string; text: string } | null) => dispatch({ type: 'edit', editing: e }),
    }),
    [
      openRoom,
      openPm,
      refresh,
      loadOlder,
      send,
      sendShared,
      sendCard,
      sendOverlay,
      sendProtocol,
      retry,
      discard,
      react,
      noteTyping,
      runSearch,
      setAtBottom,
      setSsOnly,
      afterSettings,
      joinRoom,
      leaveRoom,
    ],
  );

  return {
    state,
    actions,
    selfName,
    isRoom,
    room,
    channelled,
    ssOnly,
    incomingShare,
    acceptShare,
    dismissShare: () => setIncomingShare(null),
    onFresh,
  };
}

export { msgKey };
