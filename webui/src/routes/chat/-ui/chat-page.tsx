import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { useReactPageShell } from '@/platform/shell/route-controllers';

import type { ChatLinkPreview, ChatMediaApi } from '../-chat.api';
import type { JbxResult } from '../-chat.jukebox';
import type { ChatMessage } from '../-chat.types';

import { chatApi } from '../-chat.api';
import { bucketMembers } from '../-chat.devs';
import {
  applyEdits,
  CHAT_CHANNELS,
  channelUnread,
  editsLeft,
  fileMessageText,
  filterView,
  groupMessages,
  isSelf,
  msgKey,
  plainMode,
  shortKey,
  threadsFor,
  toggleInList,
  typingLine,
} from '../-chat.logic';
import {
  nowPlayingMeta,
  nowPlayingText,
  safeArt,
  wantedCard,
  wantedItems,
  type NowPlayingMeta,
  type WantedItem,
} from '../-chat.music';
import { chatProtocol } from '../-chat.protocol';
import { offerFiles, offerFrom, offerPayload, type ShareOffer } from '../-chat.share';
import {
  avatarsFrom,
  CHAN_MUTED_KEY,
  FACES_KEY,
  facesToKeep,
  HIDDEN_DMS_KEY,
  quietUnread,
  visibleConvos,
  withDm,
  type SocialTab,
} from '../-chat.side';
import { availableCommands, SHRUG } from '../-chat.slash';
import { problemShown, reconnecting } from '../-chat.store';
import { useArcade } from '../-use-arcade';
import { store, useChat, type UseChatOptions } from '../-use-chat';
import { useJukebox } from '../-use-jukebox';
import { useWatch } from '../-use-watch';
import {
  ArcadeHead,
  ArcadeSidebar,
  ArcadeView,
  ChessBoard,
  type ArcCtx,
  type BoardFor,
} from './chat-arcade';
import { BattleshipBoard } from './chat-arcade-battleship';
import { Connect4Board, GomokuBoard, OthelloBoard } from './chat-arcade-grids';
import { SlotMachine } from './chat-arcade-slots';
import { ChatShareBrowser } from './chat-browse';
import { ChatComposer, setDraft, type ChatComposerHandle } from './chat-composer';
import { JukeboxBar, JukeboxPanel, JukeboxSearch } from './chat-jukebox';
import { ChatMessages, DevBadge, type LineHandlers } from './chat-messages';
import styles from './chat-page.module.css';
import { PollCard } from './chat-poll';
import { ChatRoomBrowser } from './chat-rooms';
import { ChatSettings } from './chat-settings';
import { ChatShareSheet } from './chat-share';
import { ChatSocial } from './chat-social';
import { JukeboxAdd } from './chat-text';
import { OverlayPicker, uploadedMeta } from './chat-tools';
import { TriviaAsk, TriviaCard, useTrivia } from './chat-trivia';
import { ChatUserCard } from './chat-user-card';
import { ChatWanted } from './chat-wanted';
import { WatchCard, WatchPicker } from './chat-watch';

function toast(message: string, type: 'success' | 'error' | 'warning' | 'info' = 'success') {
  (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);
}

function initials(name: string): string {
  return (
    name
      .replace(/[^A-Za-z0-9]/g, '')
      .slice(0, 2)
      .toUpperCase() || '#'
  );
}

function unreadPms(
  convos: readonly { hasUnAcknowledgedMessages?: boolean; unAcknowledgedMessageCount?: number }[],
) {
  return convos.filter(
    (c) => c.hasUnAcknowledgedMessages || (c.unAcknowledgedMessageCount ?? 0) > 0,
  ).length;
}

/** the player's cover in the sidebar, when the track itself had none */
function sidebarArt(): string {
  const el = (document.getElementById('sidebar-album-art') ??
    document.getElementById('np-album-art')) as HTMLImageElement | null;
  const src = el?.src ?? '';
  if (!src || src.endsWith('/trans2.png') || src.endsWith('/default-artwork.png')) return '';
  return safeArt(src);
}

/** art (and length, album) found by name, once per track per page load */
const artFound = new Map<string, Partial<NowPlayingMeta>>();
async function probeArt(np: NowPlayingMeta, api: Pick<typeof chatApi, 'metaSearch'>) {
  const key = `${np.a.toLowerCase().trim()}|||${np.t.toLowerCase().trim()}`;
  let found = artFound.get(key);
  if (!found) {
    const q =
      `${np.a !== 'Unknown Artist' ? `${np.a} ` : ''}${np.t !== 'Unknown Track' ? np.t : ''}`.trim();
    if (!q) return;
    try {
      const best = wantedItems(await api.metaSearch(q, 'auto')).sort(
        (a, b) => Number(b.type === 'track') - Number(a.type === 'track'),
      )[0];
      found = best
        ? { img: safeArt(best.image_url), dur: best.duration_ms || 0, al: best.album }
        : {};
    } catch {
      found = {};
    }
    artFound.set(key, found);
  }
  if (found.img) np.img = found.img;
  if (!np.dur && found.dur) np.dur = found.dur;
  if (!np.al && found.al) np.al = found.al;
}

/** the boards the arcade can draw, by variant */
const ARC_BOARDS: Record<string, BoardFor> = {
  chess: ChessBoard,
  connect4: Connect4Board,
  othello: OthelloBoard,
  gomoku: GomokuBoard,
  battleship: BattleshipBoard,
};

function socialNav(): readonly [SocialTab, string, string][] {
  return [
    ['friends', '⭐', i18nT('chat.page.friendsTab', { defaultValue: 'Friends' })],
    ['blocked', '🚫', i18nT('chat.page.blocklistTab', { defaultValue: 'Blocklist' })],
    ['bookmarks', '📚', i18nT('chat.page.bookmarksTab', { defaultValue: 'Bookmarks' })],
  ];
}

/**
 * The routed page. Its root carries #chat-page: chat.js's section left
 * index.html with the handover, and style.css scopes its chat layout rules
 * (the phone layout among them) to that id. While it's up it handles its
 * room's bus itself, so chat.js's off-page handler stands down (setPageUp).
 * /chat?room= and ?pm= open that room or DM.
 */
export function ChatPage(props: {
  search?: string;
  initial?: { room?: string; pm?: string };
  onView?: (v: { room?: string; pm?: string }) => void;
}) {
  useReactPageShell('chat', props.search);
  useEffect(() => {
    const cj = (globalThis as { ChatPage?: { setPageUp?: (up: boolean) => void } }).ChatPage;
    cj?.setPageUp?.(true);
    return () => cj?.setPageUp?.(false);
  }, []);
  const { room, pm } = props.initial ?? {};
  const onView = props.onView;
  const options = useMemo(() => ({ initial: { room, pm }, onView }), [room, pm, onView]);
  return (
    <div id="chat-page" className={styles.root}>
      <ChatView options={options} />
    </div>
  );
}

/** the page body, without the shell hookup (tests render this with a fake api) */
export function ChatView(props: {
  options?: UseChatOptions;
  mediaApi?: ChatMediaApi;
  previewFetcher?: (url: string) => Promise<ChatLinkPreview | null>;
}) {
  const {
    state,
    actions,
    selfName,
    isRoom,
    room,
    channelled,
    ssOnly,
    incomingShare,
    acceptShare,
    dismissShare,
    onFresh,
  } = useChat(props.options);
  const { t } = useTranslation();
  // a direct share we're about to offer (from someone's wanted card)
  const [offer, setOffer] = useState<ShareOffer | null>(null);
  const [shareBusy, setShareBusy] = useState(false);
  const shareApi = props.options?.api ?? chatApi;
  // the jukebox follows the room the bus is for, also while a DM is open
  const busRoom = useRef('');
  if (room) busRoom.current = room;
  const jb = useJukebox({
    room: busRoom.current || null,
    inRoom: isRoom,
    events: state.protocol,
    users: state.users,
    selfName,
    canSend: state.canSend,
    api: shareApi,
    toast,
    onTuneIn: () => leaveParty.current(),
    onSent: () => void actions.refresh(),
  });
  const watch = useWatch({
    room: busRoom.current || null,
    inRoom: isRoom,
    events: state.protocol,
    selfName,
    canSend: state.canSend,
    isMod: !!chatProtocol()?.isModerator(selfName),
    api: shareApi,
    toast,
    onJoin: jb.tuneOut,
    onSent: () => void actions.refresh(),
  });
  const leaveParty = useRef<() => void>(() => undefined);
  leaveParty.current = watch.leave;
  const [watchPicker, setWatchPicker] = useState(false);
  const [joining, setJoining] = useState(false);
  // chat.js's "Share an overlay": your Overlay Studio templates, as cards
  const [overlayPicker, setOverlayPicker] = useState(false);
  const closeOverlayPicker = useCallback(() => setOverlayPicker(false), []);
  const [triviaAsk, setTriviaAsk] = useState(false);
  const trivia = useTrivia({
    events: state.protocol,
    selfName,
    bankDelta: shareApi.arcadeBankDelta,
  });
  const arc = useArcade({
    room: busRoom.current || null,
    available: channelled,
    events: state.protocol,
    selfName,
    canSend: state.canSend,
    isMod: !!chatProtocol()?.isModerator(selfName),
    api: shareApi,
    toast,
    onSent: () => void actions.refresh(),
    onFresh,
  });
  // the arcade is a view of the SoulSync room, never of a DM or another room
  const arcOn = !!arc.view && channelled && arc.ready;
  const arcCtx: ArcCtx = {
    arc,
    self: selfName,
    canSend: state.canSend,
    isMod: !!chatProtocol()?.isModerator(selfName),
    room: room || state.home,
    events: state.protocol,
    toast,
    onTrivia: () => setTriviaAsk(true),
  };
  const { close: arcClose } = arc;
  useEffect(() => {
    if (!channelled) arcClose();
  }, [channelled, arcClose]);
  // a 🎵 chip on a YouTube link: its real title (one oEmbed lookup), then the queue
  const { pick: jbPick, resolve: jbResolve } = jb;
  const jukeboxAdd = useCallback(
    (id: string) => {
      void jbResolve(`https://youtu.be/${id}`).then(
        (r) => jbPick(r.results?.find((x) => x.id === id) ?? { id, title: 'YouTube Video' }),
        () => jbPick({ id, title: 'YouTube Video' }),
      );
    },
    [jbPick, jbResolve],
  );
  const composer = useRef<ChatComposerHandle>(null);
  const [userFilter, setUserFilter] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchText, setSearchText] = useState('');
  const [closedCats, setClosedCats] = useState<Record<string, boolean>>({});
  const [cardUser, setCardUser] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [roomsOpen, setRoomsOpen] = useState(false);
  // the jukebox picker a search opened
  const [jbxPicker, setJbxPicker] = useState<{ results: JbxResult[]; q: string } | null>(null);
  // Friends / Blocklist / Bookmarks, on the tab it opened at
  const [social, setSocial] = useState<SocialTab | null>(null);
  // this browser's quiet channels and closed DMs (chat.js keeps the same keys)
  const [mutedChans, setMutedChans] = useState(() => store.list(CHAN_MUTED_KEY));
  const [hiddenDms, setHiddenDms] = useState(() => store.list(HIDDEN_DMS_KEY));
  const saveHidden = useCallback((next: string[]) => {
    store.set(HIDDEN_DMS_KEY, JSON.stringify(next));
    setHiddenDms(next);
  }, []);
  // the Wanted drawer, with what /want already asked for
  const [wanted, setWanted] = useState<{ q: string } | null>(null);
  const closeSettings = useCallback(() => setSettingsOpen(false), []);
  // whose shares are open in the browse drawer
  const [browseUser, setBrowseUser] = useState<string | null>(null);
  // friends, blocks and mutes live in this browser; a change re-reads them
  const [listsVersion, setListsVersion] = useState(0);

  const list = isRoom ? state.msgs : state.pmMsgs;
  const blocked = useMemo(() => store.list('chat_blocked'), [listsVersion]);
  const ignored = useMemo(() => store.list('chat_ignored'), [listsVersion]);
  const friends = useMemo(() => new Set(store.list('chat_friends')), [listsVersion]);
  const socialCounts = useMemo(
    () => ({
      friends: store.list('chat_friends').length,
      blocked: store.list('chat_blocked').length,
      bookmarks: store.list('chat_peer_bookmarks').length,
    }),
    [listsVersion],
  );
  // everybody's face, for the lines, the member list and the social lists
  const [pickedFace, setPickedFace] = useState<number | null>(null);
  const myFace = pickedFace ?? state.status?.avatar;
  const avatars = useMemo(() => {
    let cached: Record<string, unknown> = {};
    try {
      cached = JSON.parse(store.get(FACES_KEY) ?? '{}') as Record<string, unknown>;
    } catch {
      /* a bad cache is no faces, not a broken page */
    }
    return avatarsFrom(
      [...state.msgs, ...state.pmMsgs],
      cached && typeof cached === 'object' ? cached : {},
      { events: state.protocol, self: selfName, mine: myFace },
    );
  }, [state.msgs, state.pmMsgs, state.protocol, selfName, myFace]);
  useEffect(() => {
    const keep = facesToKeep(avatars);
    if (keep !== store.get(FACES_KEY)) store.set(FACES_KEY, keep);
  }, [avatars]);

  const fold = useMemo(() => applyEdits(list), [list]);
  const view = useMemo(
    () =>
      filterView(fold.list, {
        channelled,
        channel: state.channel,
        thread: state.thread?.id ?? null,
        ssOnly,
        blocked,
        ignored,
        isRoom,
      }),
    [fold, channelled, state.channel, state.thread, ssOnly, blocked, ignored, isRoom],
  );
  const shownSource = state.search?.results ?? view.shown;
  const items = useMemo(
    () =>
      groupMessages(shownSource, {
        isRoom,
        selfName,
        newMarker: isRoom && !state.search ? state.newMarker : null,
      }),
    [shownSource, isRoom, selfName, state.newMarker, state.search],
  );
  const unread = useMemo(
    () =>
      channelled
        ? quietUnread(
            channelUnread(state.msgs, state.chanSeen, state.channel, selfName),
            mutedChans,
          )
        : {},
    [channelled, state.msgs, state.chanSeen, state.channel, selfName, mutedChans],
  );
  const threads = useMemo(
    () => (channelled ? threadsFor(state.msgs, state.channel) : []),
    [channelled, state.msgs, state.channel],
  );
  const pendingReactions = useMemo(() => new Set(state.pendingReactions), [state.pendingReactions]);

  // presence: SoulSync until they speak plain (chat-protocol.js classifyUser)
  const vanillaUsers = useMemo(() => {
    const cls = new Map<string, boolean>();
    for (const m of state.msgs) {
      const u = String(m.username ?? '');
      if (!u) continue;
      if (m.rich) cls.set(u, true);
      else if (!cls.get(u)) cls.set(u, false);
    }
    return new Set([...cls].filter(([, rich]) => !rich).map(([u]) => u));
  }, [state.msgs]);

  const viewKey = state.view
    ? `${state.view.kind}:${state.view.kind === 'room' ? `${state.view.room}#${state.channel}/${state.thread?.id ?? ''}` : state.view.user}${state.search ? `?${state.search.q}` : ''}`
    : '';

  const lastEditable = useCallback((): ChatMessage | null => {
    if (!isRoom) return null;
    for (let i = view.shown.length - 1; i >= 0; i--) {
      const m = view.shown[i]!;
      if (m._pending || m._failed) continue;
      if (
        (isSelf(m) || m.username === selfName) &&
        m.rich &&
        !m.ed &&
        !m._editOrphan &&
        !(m.file && m.file.n)
      ) {
        return editsLeft(m, fold.edits) > 0 ? m : null;
      }
    }
    return null;
  }, [isRoom, view.shown, selfName, fold.edits]);

  const handlers: LineHandlers = useMemo(
    () => ({
      onReply: (m, text) => {
        actions.reply({ u: String(m.username ?? ''), x: text.slice(0, 100) });
        composer.current?.focus();
      },
      onEdit: (m, text) => {
        actions.edit({ key: shortKey(m), text });
        composer.current?.fill(text);
      },
      onReact: (m, e) => void actions.react(m, e),
      onThread: (m) =>
        actions.openThread({ id: msgKey(m), name: String(m.message ?? '').slice(0, 60) }),
      onRetry: (m) => actions.retry(m),
      onDiscard: (m) => actions.discard(m),
      onUser: (name) => setCardUser(name),
      onPin: (m, text) => {
        void actions
          .sendProtocol({
            k: 'pin.add',
            u: String(m.username ?? ''),
            ts: String(m.timestamp ?? ''),
            x: text.slice(0, 140),
          })
          .then((ok) =>
            toast(
              ok
                ? t('chat.page.pinnedToast', { defaultValue: '📌 Pinned for the room' })
                : t('chat.page.pinnedFail', { defaultValue: 'Not pinned' }),
              ok ? 'success' : 'error',
            ),
          );
      },
      onHide: (m) => {
        void actions
          .sendProtocol({
            k: 'mod.hide',
            u: String(m.username ?? ''),
            ts: String(m.timestamp ?? ''),
          })
          .then((ok) =>
            toast(
              ok
                ? t('chat.page.hiddenToast', { defaultValue: '🚫 Hidden for the room' })
                : t('chat.page.hiddenFail', { defaultValue: 'Not hidden' }),
              ok ? 'success' : 'error',
            ),
          );
      },
      onUnhide: (m) =>
        void actions.sendProtocol({
          k: 'mod.unhide',
          u: String(m.username ?? ''),
          ts: String(m.timestamp ?? ''),
        }),
      onReveal: (key) => setRevealed((r) => new Set(r).add(key)),
      onHaveWanted: (user, title, artist) => {
        if (!user || user === 'you' || user === selfName) {
          toast(t('chat.page.ownWantedCard', { defaultValue: 'This is your own wanted card!' }));
          return;
        }
        // the DM opens with the reply ready to send, as on chat.js
        setDraft(
          `pm:${user}`,
          `Hey @${user}! I saw your request for "${title}" by ${artist}, I have this in my library! Feel free to browse my shares or let me know if you want me to send it over.`,
        );
        actions.openPm(user);
        toast(
          t('chat.page.dmReadyToast', {
            defaultValue: 'Switched to a DM with @{{user}}, message ready to send',
            user,
          }),
        );
      },
      onShareWanted: (card) => {
        // chat.js _onShareWanted's checks, in its order
        if (!card.requester || card.requester === 'you' || card.requester === selfName) {
          toast(t('chat.page.ownWantedCard', { defaultValue: 'This is your own wanted card!' }));
          return;
        }
        if (!isRoom) {
          toast(
            t('chat.page.shareNeedsRoom', {
              defaultValue: '⚡ Direct sharing is only available in SoulSync rooms.',
            }),
            'warning',
          );
          return;
        }
        if (!state.canSend) {
          toast(
            t('chat.page.sendingDisabled', {
              defaultValue: 'Sending is disabled for this profile',
            }),
            'warning',
          );
          return;
        }
        toast(
          t('chat.page.lookingUpFiles', {
            defaultValue: 'Looking up matching files in your library…',
          }),
        );
        shareApi
          .resolveShare({
            title: card.title,
            artist: card.artist,
            album: card.album,
            type: card.type,
          })
          .then((d) => {
            const o = offerFrom(card, d);
            if (!o)
              toast(
                t('chat.page.noMatchingFiles', {
                  defaultValue: 'No matching files found in your library for "{{title}}"',
                  title: card.title || 'release',
                }),
                'warning',
              );
            else setOffer(o);
          })
          .catch((e: unknown) =>
            toast(
              e instanceof Error
                ? e.message
                : t('chat.page.resolveFilesFailed', {
                    defaultValue: 'Could not resolve library files',
                  }),
              'error',
            ),
          );
      },
      onJumpReply: (u, x) => {
        const el = [...document.querySelectorAll<HTMLElement>('.chat-scroll .chat-line')].find(
          (n) => {
            const k = n.dataset.key ?? '';
            return k.startsWith(`${u}|`) && (!x || n.textContent?.includes(x.slice(0, 40)));
          },
        );
        if (!el) return;
        el.scrollIntoView({ block: 'center', behavior: 'smooth' });
        el.classList.remove('chat-line--highlighted');
        void el.offsetWidth; // restart the flash on a second click
        el.classList.add('chat-line--highlighted');
        setTimeout(() => el.classList.remove('chat-line--highlighted'), 1800);
      },
    }),
    [actions, selfName, isRoom, state.canSend, shareApi],
  );

  // the bus folds, with chat-protocol.js's own reducers (moderator events only)
  const cp = chatProtocol();
  const isMod = !!cp && !!selfName && cp.isModerator(selfName);
  const hidden = useMemo(
    () => (cp && isRoom ? cp.reduceHidden(state.protocol) : {}),
    [cp, isRoom, state.protocol],
  );
  const pins = useMemo(
    () => (cp && isRoom ? cp.reducePins(state.protocol) : []),
    [cp, isRoom, state.protocol],
  );
  const topic = useMemo(
    () => (cp && isRoom ? cp.reduceTopic(state.protocol) : null),
    [cp, isRoom, state.protocol],
  );
  const poll = useMemo(
    () => (cp?.reducePoll && isRoom ? cp.reducePoll(state.protocol) : null),
    [cp, isRoom, state.protocol],
  );
  // who's tuned in to the room jukebox: folded once per change, never per member
  const tunedNames = useMemo(
    () => new Set(Object.keys(cp?.reduceTuned?.([...state.protocol]) ?? {})),
    [cp, state.protocol],
  );
  const [revealed, setRevealed] = useState<ReadonlySet<string>>(() => new Set());
  const [pinsOpen, setPinsOpen] = useState(false);
  const [topicDraft, setTopicDraft] = useState<string | null>(null);

  const caps = useMemo(
    () => ({
      isRoom,
      canSend: state.canSend,
      selfName,
      canThread: channelled && !state.thread,
      isMod,
      hidden,
      revealed,
      previewFetcher: props.previewFetcher,
    }),
    [
      isRoom,
      state.canSend,
      selfName,
      channelled,
      state.thread,
      isMod,
      hidden,
      revealed,
      props.previewFetcher,
    ],
  );

  // what a send goes out as, said where you type (the head button flips it)
  const plain = plainMode({
    isRoom,
    ssOnly,
    channelled,
    channel: state.channel,
    thread: state.thread?.id ?? null,
  });
  // cards ride the envelope: a room, sending allowed, not plain text
  const cardsOk = isRoom && state.canSend && !plain;
  const cardsOnly = (what: string) => {
    toast(
      t('chat.page.cardsOnlyWarning', {
        defaultValue: '{{what}} can only be posted in SoulSync rooms.',
        what,
      }),
      'warning',
    );
  };

  const shareNowPlaying = async () => {
    if (!cardsOk) {
      cardsOnly(t('chat.page.nowPlayingCards', { defaultValue: '🎵 Now Playing cards' }));
      return;
    }
    const w = window as unknown as {
      __ssCurrentTrack?: Record<string, unknown>;
      getCurrentTrack?: () => unknown;
    };
    const cur = (w.__ssCurrentTrack ?? w.getCurrentTrack?.() ?? null) as Record<
      string,
      unknown
    > | null;
    const audio = document.getElementById('audio-player') as HTMLAudioElement | null;
    const np = nowPlayingMeta(cur, audio?.duration);
    if (!np) {
      toast(
        t('chat.page.nothingPlayingStart', {
          defaultValue: '🎵 Nothing is playing in SoulSync. Start a track first!',
        }),
        'info',
      );
      return;
    }
    if (!np.img) np.img = sidebarArt();
    if (!np.img) await probeArt(np, shareApi);
    if (actions.sendCard(nowPlayingText(np), { np: { ...np } })) {
      toast(
        t('chat.page.nowPlayingShared', { defaultValue: '🎵 Shared Now Playing to chat!' }),
        'success',
      );
    } else {
      cardsOnly(t('chat.page.nowPlayingCards', { defaultValue: '🎵 Now Playing cards' }));
    }
  };

  const postWanted = (item: WantedItem): boolean => {
    const card = wantedCard(item);
    if (!actions.sendCard(card.text, { want: card.want })) {
      cardsOnly(t('chat.page.wantedCards', { defaultValue: '🔍 Wanted cards' }));
      return false;
    }
    toast(
      t('chat.page.wantedPosted', { defaultValue: '⭐ Posted Wanted card to chat!' }),
      'success',
    );
    return true;
  };

  const openWanted = (query = '') => {
    if (!cardsOk) {
      cardsOnly(t('chat.page.wantedCards', { defaultValue: '🔍 Wanted cards' }));
      return;
    }
    setWanted({ q: query });
  };

  // the slash commands this view can run right now
  const slashNames = new Set<string>();
  if (state.canSend) {
    if (isRoom) {
      slashNames.add('browse').add('topic').add('shrug');
      slashNames.add('friends').add('blocklist').add('bookmarks');
      slashNames.add('play').add('skip').add('tune');
      // the board only folds a moderator's pin: anyone else's would do nothing
      if (isMod) slashNames.add('pin');
      if (cardsOk) slashNames.add('np').add('want').add('iso').add('poll').add('gif');
    }
    slashNames.add('upload');
  }
  const slash = availableCommands(slashNames);

  const runSlash = (cmd: string, arg: string): boolean | string => {
    if (!slashNames.has(cmd)) return false;
    switch (cmd) {
      case 'np':
        void shareNowPlaying();
        return true;
      case 'want':
      case 'iso':
        openWanted(arg);
        return true;
      case 'browse':
        if (arg) setBrowseUser(arg.replace(/^@/, ''));
        else
          toast(t('chat.page.browseSayWho', { defaultValue: 'Say whose: /browse <user>' }), 'info');
        return true;
      case 'upload':
        composer.current?.openPanel('attach');
        return true;
      case 'play':
        if (!arg) {
          jb.setOpen(true);
          toast(
            t('chat.page.playSayWhat', { defaultValue: 'Say what: /play <song or link>' }),
            'info',
          );
          return true;
        }
        void jb.resolve(arg).then(
          (r) => {
            const first = (r.results ?? []).find((x) => x?.id);
            if (first) void jb.pick(first);
            else
              toast(
                r.error || t('chat.page.nothingFound', { defaultValue: 'Nothing found for that' }),
                'error',
              );
          },
          (e: unknown) =>
            toast(
              e instanceof Error
                ? e.message
                : t('chat.page.nothingFound', { defaultValue: 'Nothing found for that' }),
              'error',
            ),
        );
        return true;
      case 'skip':
        if (jb.view.now) jb.skip(jb.view.now.id);
        else toast(t('chat.page.nothingPlaying', { defaultValue: 'Nothing is playing' }), 'info');
        return true;
      case 'tune':
        jb.tuneToggle();
        return true;
      case 'friends':
        setSocial('friends');
        return true;
      case 'blocklist':
        setSocial('blocked');
        return true;
      case 'bookmarks':
        setSocial('bookmarks');
        return true;
      case 'shrug':
        return `${arg ? `${arg} ` : ''}${SHRUG}`;
      case 'topic':
        void actions
          .sendProtocol({ k: 'topic.set', t: arg })
          .then((ok) =>
            toast(
              !ok
                ? t('chat.page.topicNotSet', { defaultValue: 'The topic was not set' })
                : arg
                  ? t('chat.page.topicSet', { defaultValue: 'Topic set' })
                  : t('chat.page.topicCleared', { defaultValue: 'Topic cleared' }),
              ok ? 'success' : 'error',
            ),
          );
        return true;
      case 'poll':
        composer.current?.openPanel('poll', arg);
        return true;
      case 'gif':
        composer.current?.openPanel('gif', arg);
        return true;
      case 'pin': {
        // the newest line in what you're looking at (this channel or thread)
        const last = [...view.shown].reverse().find((m) => m.username && !m._pending && !m._failed);
        if (!last) {
          toast(t('chat.page.nothingToPin', { defaultValue: 'Nothing to pin yet' }), 'info');
          return true;
        }
        handlers.onPin?.(
          last,
          fold.edits.get(shortKey(last))?.at(-1) ?? String(last.message ?? ''),
        );
        return true;
      }
      default:
        return false;
    }
  };

  const placeholder = !state.view
    ? t('chat.page.placeholderMessage', { defaultValue: 'Message' })
    : state.view.kind === 'pm'
      ? t('chat.page.placeholderPm', {
          defaultValue: 'Message {{user}}',
          user: state.view.user,
        })
      : state.thread
        ? t('chat.page.placeholderReply', {
            defaultValue: 'Reply in {{name}}',
            name: state.thread.name || t('chat.page.thread', { defaultValue: 'thread' }),
          })
        : t('chat.page.placeholderChannel', {
            defaultValue: 'Message #{{channel}}',
            channel: channelled ? state.channel : room,
          });
  const disabledReason = state.problem
    ? state.problem
    : t('chat.page.readOnlyReason', {
        defaultValue: 'Read-only, chat sending is admin-only on this server',
      });

  const rooms = state.rooms.length
    ? state.rooms
    : [{ name: state.home || state.status?.room || 'SoulSync', home: true }];
  const pmCount = unreadPms(state.convos);
  const pmUser = state.view?.kind === 'pm' ? state.view.user : null;
  const convos = useMemo(
    () => visibleConvos(state.convos, hiddenDms, pmUser),
    [state.convos, hiddenDms, pmUser],
  );
  // something new in a closed DM, or opening one, brings it back for good
  useEffect(() => {
    let next = hiddenDms;
    for (const u of convos.reopen) next = withDm(next, u, false);
    if (pmUser) next = withDm(next, pmUser, false);
    if (next.length !== hiddenDms.length) saveHidden(next);
  }, [convos.reopen, pmUser, hiddenDms, saveHidden]);

  /** close a DM in this browser; if it's the open one, back to the room */
  const closeDm = (user: string) => {
    saveHidden(withDm(hiddenDms, user, true));
    if (pmUser === user) actions.openRoom(room || state.home);
    toast(t('chat.page.conversationClosed', { defaultValue: 'Conversation closed' }), 'info');
  };

  const leave = async (name: string) => {
    const yes = await (window.showConfirmDialog?.({
      title: t('chat.page.leaveRoomTitle', { defaultValue: 'Leave Room' }),
      message: t('chat.page.leaveRoomMessage', {
        defaultValue: 'Leave # {{name}}? You can rejoin any time from Browse rooms.',
        name,
      }),
      confirmText: t('chat.page.leaveButton', { defaultValue: 'Leave' }),
      destructive: false,
    }) ??
      Promise.resolve(
        window.confirm(t('chat.page.leaveConfirm', { defaultValue: 'Leave # {{name}}?', name })),
      ));
    if (!yes) return;
    try {
      await actions.leaveRoom(name);
      toast(t('chat.page.leftRoom', { defaultValue: 'Left # {{name}}', name }), 'success');
    } catch (e) {
      toast(
        e instanceof Error
          ? e.message
          : t('chat.page.leaveFailed', { defaultValue: 'Could not leave' }),
        'error',
      );
    }
  };
  const usersShown = useMemo(() => {
    const f = userFilter.toLowerCase();
    const names = [...state.users]
      .sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()))
      .filter((n) => !f || n.toLowerCase().includes(f));
    const b = bucketMembers(names, { self: selfName, friends, vanilla: vanillaUsers });
    return { ...b, none: !names.length };
  }, [state.users, userFilter, selfName, friends, vanillaUsers]);

  if (state.statusError && !state.status) {
    return (
      <div className={`page-shell chat-page-container ${styles.page}`}>
        <div className={styles.problem} role="alert">
          <b>{t('chat.page.unavailableTitle', { defaultValue: "Chat isn't available" })}</b>
          <span>{state.statusError}</span>
        </div>
      </div>
    );
  }
  if (state.status && !state.status.configured) {
    return (
      <div className={`page-shell chat-page-container ${styles.page}`}>
        <div className={styles.problem}>
          <b>{t('chat.page.needsSoulseekTitle', { defaultValue: 'Chat needs Soulseek' })}</b>
          <span>
            {t('chat.page.needsSoulseekBody', {
              defaultValue:
                'Set up slskd in Settings to chat in Soulseek rooms and send private messages.',
            })}
          </span>
        </div>
      </div>
    );
  }

  const userRow = (n: string, extra = '') => (
    <button
      key={n}
      type="button"
      className={`chat-user${extra}${friends.has(n) ? ' chat-user--friend' : ''}`}
      title={
        tunedNames.has(n)
          ? t('chat.page.userTunedTitle', {
              defaultValue: '{{name}}: listening to the room jukebox',
              name: n,
            })
          : n
      }
      onClick={() => setCardUser(n)}
    >
      {/* chat.js's member row: a face (its preset avatar, else initials)
          with the presence dot, then the name */}
      <span className="chat-user-av" aria-hidden="true">
        {avatars[n] ? (
          <span className="chat-av chat-av--fill chat-av--img">
            <img src={`/static/avatar/${avatars[n]}.png`} alt="" loading="lazy" />
          </span>
        ) : (
          <span className="chat-av chat-av--fill">{initials(n)}</span>
        )}
        <span className={`chat-user-dot${tunedNames.has(n) ? ' chat-user-dot--tuned' : ''}`} />
      </span>
      <span className="chat-user-main">
        <span className="chat-user-name">
          {n}
          <DevBadge name={n} mod="inline" />
          {friends.has(n) ? (
            <span
              className="chat-user-friend-star"
              title={t('chat.page.friend', { defaultValue: 'Friend' })}
            >
              ⭐
            </span>
          ) : null}
        </span>
        {/* the shared jukebox is what the room is doing together */}
        {tunedNames.has(n) ? (
          <span className="chat-user-act chat-user-tuned">
            {t('chat.page.listeningJukebox', { defaultValue: '♫ Listening to the jukebox' })}
          </span>
        ) : null}
      </span>
    </button>
  );

  return (
    <div className={`page-shell chat-page-container ${styles.page}`}>
      {offer ? (
        <ChatShareSheet
          data={{
            side: 'offer',
            who: offer.to,
            title: offer.title,
            artist: offer.artist,
            year: offer.year,
            type: offer.type,
            image: offer.image,
            artistImage: offer.artistImage,
            trackCount: offer.trackCount,
            totalSize: offer.totalSize,
            format: offer.format,
            tracks: offer.tracks,
          }}
          busy={shareBusy}
          onClose={() => setOffer(null)}
          onConfirm={() => {
            setShareBusy(true);
            void actions
              .sendProtocol({ k: 'want.share', ...offerPayload(offer) })
              .then((ok) => {
                toast(
                  ok
                    ? t('chat.page.shareOfferSent', {
                        defaultValue: '⚡ Sent share offer for "{{title}}" to @{{user}}!',
                        title: offer.title,
                        user: offer.to,
                      })
                    : t('chat.page.shareOfferFailed', {
                        defaultValue: 'Could not send share offer',
                      }),
                  ok ? 'success' : 'error',
                );
                if (ok) setOffer(null);
              })
              .finally(() => setShareBusy(false));
          }}
        />
      ) : null}
      {incomingShare ? (
        <ChatShareSheet
          data={{
            side: 'incoming',
            who: incomingShare.from,
            title: String(incomingShare.p.t || 'release'),
            artist: String(incomingShare.p.a || ''),
            year: String(incomingShare.p.y || ''),
            type: String(incomingShare.p.ty || 'album'),
            image: String(incomingShare.p.img || ''),
            artistImage: String(incomingShare.p.ar_img || ''),
            trackCount: Number(incomingShare.p.cnt) || offerFiles(incomingShare.p).files.length,
            totalSize: Number(incomingShare.p.sz) || 0,
            format: String(incomingShare.p.fmt || 'AUDIO'),
            tracks: offerFiles(incomingShare.p).files,
          }}
          busy={shareBusy}
          onClose={dismissShare}
          onConfirm={() => {
            setShareBusy(true);
            void acceptShare(incomingShare.from, incomingShare.p)
              .then((ok) => ok && dismissShare())
              .finally(() => setShareBusy(false));
          }}
        />
      ) : null}
      {cardUser ? (
        <ChatUserCard
          name={cardUser}
          avatar={avatars[cardUser]}
          selfName={selfName}
          api={props.options?.api}
          onClose={() => setCardUser(null)}
          onMessage={(n) => {
            setCardUser(null);
            actions.openPm(n);
          }}
          onListsChanged={() => setListsVersion((v) => v + 1)}
          onBrowse={(n) => {
            setCardUser(null);
            setBrowseUser(n);
          }}
          onChallenge={
            state.canSend && arc.ready && channelled
              ? (n, v) => {
                  setCardUser(null);
                  void arc.newGame('w', v, false, n);
                  toast(
                    t('chat.page.challengeSent', {
                      defaultValue: 'Challenge sent: {{name}} is the only one who can join',
                      name: n,
                    }),
                    'success',
                  );
                }
              : undefined
          }
        />
      ) : null}
      {social ? (
        <ChatSocial
          tab={social}
          online={state.users}
          avatars={avatars}
          onClose={() => setSocial(null)}
          onChanged={() => setListsVersion((v) => v + 1)}
          onUser={(n) => {
            setSocial(null);
            setCardUser(n);
          }}
          onBrowse={(n) => {
            setSocial(null);
            setBrowseUser(n);
          }}
          onMessage={(n) => {
            setSocial(null);
            actions.openPm(n);
          }}
        />
      ) : null}
      {roomsOpen ? (
        <ChatRoomBrowser
          api={props.options?.api}
          canManage={state.canManage}
          onJoin={actions.joinRoom}
          onClose={() => setRoomsOpen(false)}
        />
      ) : null}
      {wanted ? (
        <ChatWanted
          initial={wanted.q}
          api={props.options?.api}
          onClose={() => setWanted(null)}
          onPost={postWanted}
        />
      ) : null}
      {settingsOpen ? (
        <ChatSettings
          selfName={selfName}
          api={props.options?.api}
          onClose={closeSettings}
          onSaved={(home) => void actions.afterSettings(home)}
          onAvatar={(id) => {
            setPickedFace(id);
            void actions.sendProtocol(id ? { k: 'hello', av: id } : { k: 'hello' });
          }}
          onNowPlayingOff={() => void actions.sendProtocol({ k: 'np.set' })}
        />
      ) : null}
      {browseUser ? (
        <ChatShareBrowser
          user={browseUser}
          api={props.options?.api}
          onClose={() => setBrowseUser(null)}
          onMessage={(n) => {
            setBrowseUser(null);
            actions.openPm(n);
          }}
          onListsChanged={() => setListsVersion((v) => v + 1)}
        />
      ) : null}
      {/* the page head chat.js's markup had: title on the left, and the
          jukebox bar beside it whenever a room is on screen */}
      <div className="tools-page-header chat-page-head">
        <div className="tools-page-header-left">
          <h2 className="tools-page-title">
            <svg
              width="22"
              height="22"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
            </svg>
            {t('chat.page.titleChat', { defaultValue: 'Chat' })}
          </h2>
          <p className="tools-page-subtitle">
            {t('chat.page.subtitleChat', { defaultValue: 'Soulseek rooms & private messages' })}
          </p>
        </div>
        {isRoom ? (
          <JukeboxBar
            jb={jb}
            canSend={state.canSend}
            onPicker={(results, q) => setJbxPicker({ results, q })}
          />
        ) : null}
      </div>
      {triviaAsk ? (
        <TriviaAsk
          onClose={() => setTriviaAsk(false)}
          send={(p) => {
            // the card lives in the room: asking from the arcade goes back to it
            arc.close();
            void actions.sendProtocol(p as { k: string });
          }}
          toast={toast}
        />
      ) : null}
      {watchPicker ? <WatchPicker w={watch} onClose={() => setWatchPicker(false)} /> : null}
      {overlayPicker ? (
        <OverlayPicker
          api={props.mediaApi}
          onClose={closeOverlayPicker}
          onPick={(name, definition) => {
            setOverlayPicker(false);
            void actions
              .sendOverlay(name, definition)
              .then((why) =>
                toast(
                  why ?? t('chat.page.sharedItem', { defaultValue: 'Shared "{{name}}"', name }),
                  why ? 'error' : 'success',
                ),
              );
          }}
        />
      ) : null}
      {jbxPicker ? (
        <JukeboxSearch jb={jb} initial={jbxPicker} onClose={() => setJbxPicker(null)} />
      ) : null}
      <div className="chat-shell">
        <nav
          className="chat-guilds"
          aria-label={t('chat.page.roomsAria', { defaultValue: 'Rooms' })}
        >
          {rooms.map((r) => {
            const on = state.view?.kind === 'room' && state.view.room === r.name;
            return (
              <span className="chat-guild-wrap" key={r.name}>
                <button
                  type="button"
                  className={`chat-guild${on ? ' chat-guild--on' : ''}`}
                  title={r.name}
                  aria-label={r.name}
                  aria-current={on ? 'page' : undefined}
                  onClick={() => actions.openRoom(r.name)}
                >
                  {r.home ? (
                    <img
                      className="chat-guild-logo"
                      src="/static/trans2.png"
                      alt=""
                      aria-hidden="true"
                    />
                  ) : (
                    initials(r.name)
                  )}
                </button>
                {!r.home && state.canManage ? (
                  <button
                    type="button"
                    className="chat-guild-leave"
                    title={t('chat.page.leaveRoomAria', {
                      defaultValue: 'Leave {{name}}',
                      name: r.name,
                    })}
                    aria-label={t('chat.page.leaveRoomAria', {
                      defaultValue: 'Leave {{name}}',
                      name: r.name,
                    })}
                    onClick={() => void leave(r.name)}
                  >
                    ×
                  </button>
                ) : null}
              </span>
            );
          })}
          <div className="chat-guild-sep" />
          <button
            type="button"
            className={`chat-guild${state.view?.kind === 'pm' ? ' chat-guild--on' : ''}`}
            title={t('chat.page.directMessages', { defaultValue: 'Direct messages' })}
            aria-label={
              pmCount
                ? t('chat.page.dmUnread', {
                    defaultValue: 'Direct messages, {{count}} unread',
                    defaultValue_one: 'Direct messages, {{count}} unread',
                    count: pmCount,
                  })
                : t('chat.page.directMessages', { defaultValue: 'Direct messages' })
            }
            onClick={() => {
              const first = convos.list[0];
              if (first) actions.openPm(first.username);
              else
                toast(
                  t('chat.page.dmEmptyToast', {
                    defaultValue: 'No conversations yet. Message someone from their card.',
                  }),
                  'info',
                );
            }}
          >
            ✉
            {pmCount ? (
              <span className="chat-guild-badge">{pmCount > 99 ? '99+' : pmCount}</span>
            ) : null}
          </button>
          {state.canManage ? (
            <button
              type="button"
              className="chat-guild chat-guild--add"
              title={t('chat.page.browseRoomsTitle', { defaultValue: 'Browse Soulseek rooms' })}
              aria-label={t('chat.page.browseRoomsTitle', {
                defaultValue: 'Browse Soulseek rooms',
              })}
              onClick={() => setRoomsOpen(true)}
            >
              +
            </button>
          ) : null}
        </nav>

        <aside className="chat-side">
          <div className="chat-side-head">
            <span className="chat-side-head-name">
              {state.view?.kind === 'pm'
                ? t('chat.page.directMessagesTitle', { defaultValue: 'Direct Messages' })
                : room || state.home || 'SoulSync'}
            </span>
          </div>
          <div className="chat-side-scroll">
            {channelled ? (
              <div className="chat-side-list chat-chanlist">
                {CHAT_CHANNELS.map((group) => {
                  const closed = !!closedCats[group.cat];
                  return (
                    <div key={group.cat} className={styles.chanGroup}>
                      <button
                        type="button"
                        className={`chat-cat${closed ? ' chat-cat--closed' : ''}`}
                        aria-expanded={!closed}
                        onClick={() => setClosedCats((c) => ({ ...c, [group.cat]: !closed }))}
                      >
                        <span className="chat-cat-caret">⌄</span>
                        {group.cat}
                      </button>
                      {closed
                        ? null
                        : group.items.map((ch) => {
                            // while the arcade is open, it is what's selected
                            const on = !arcOn && state.channel === ch.slug;
                            const n = unread[ch.slug] ?? 0;
                            const quiet = mutedChans.includes(ch.slug);
                            return (
                              <div key={ch.slug} className={styles.chanRow}>
                                <button
                                  type="button"
                                  className={`chat-chan ${styles.chanBtn}${on ? ' chat-chan--on' : ''}${n ? ' chat-chan--unread' : ''}${quiet ? ' chat-chan--muted' : ''}`}
                                  aria-current={on && !state.thread ? 'page' : undefined}
                                  onClick={() => {
                                    // a channel leaves the arcade
                                    arc.close();
                                    actions.setChannel(ch.slug);
                                  }}
                                >
                                  <span className="chat-chan-hash">#</span>
                                  <span className="chat-chan-name">{ch.name}</span>
                                  {n ? (
                                    <span
                                      className="chat-chan-unread"
                                      aria-label={t('chat.page.unreadBadge', {
                                        defaultValue: '{{count}} unread',
                                        defaultValue_one: '{{count}} unread',
                                        count: n,
                                      })}
                                    >
                                      {n > 99 ? '99+' : n}
                                    </span>
                                  ) : null}
                                </button>
                                <button
                                  type="button"
                                  className={`chat-chan-mute ${styles.chanMute}${quiet ? ` ${styles.chanMuteOn}` : ''}`}
                                  aria-pressed={quiet}
                                  aria-label={
                                    quiet
                                      ? t('chat.page.unmuteChannel', {
                                          defaultValue: 'Unmute #{{channel}}',
                                          channel: ch.slug,
                                        })
                                      : t('chat.page.muteChannel', {
                                          defaultValue: 'Mute #{{channel}}',
                                          channel: ch.slug,
                                        })
                                  }
                                  title={
                                    quiet
                                      ? t('chat.page.unmuteChannel', {
                                          defaultValue: 'Unmute #{{channel}}',
                                          channel: ch.slug,
                                        })
                                      : t('chat.page.muteChannelTitle', {
                                          defaultValue:
                                            'Mute #{{channel}}: no unread badge, mentions still ping',
                                          channel: ch.slug,
                                        })
                                  }
                                  onClick={() => {
                                    const next = toggleInList(mutedChans, ch.slug, false).list;
                                    store.set(CHAN_MUTED_KEY, JSON.stringify(next));
                                    setMutedChans(next);
                                  }}
                                >
                                  {quiet ? '🔕' : '🔔'}
                                </button>
                                {on
                                  ? threads.map((t) => {
                                      const tOn = state.thread?.id === t.id;
                                      return (
                                        <button
                                          key={t.id}
                                          type="button"
                                          className={`chat-thread${tOn ? ' chat-thread--on' : ''}`}
                                          title={t.name}
                                          onClick={() => {
                                            arc.close();
                                            actions.openThread({ id: t.id, name: t.name });
                                          }}
                                        >
                                          <span className="chat-thread-branch" />
                                          <span className="chat-thread-name">{t.name}</span>
                                        </button>
                                      );
                                    })
                                  : null}
                              </div>
                            );
                          })}
                    </div>
                  );
                })}
                <ArcadeSidebar
                  c={arcCtx}
                  closed={!!closedCats.Games}
                  onToggle={() => setClosedCats((c) => ({ ...c, Games: !c.Games }))}
                />
              </div>
            ) : null}
            <div className={`chat-social-nav-group ${styles.socialNav}`}>
              {socialNav().map(([tab, icon, label]) => {
                const n = socialCounts[tab];
                return (
                  <button
                    key={tab}
                    type="button"
                    className={`chat-social-nav-btn ${styles.socialNavBtn}`}
                    title={t('chat.page.openSection', {
                      defaultValue: 'Open {{name}}',
                      name: label,
                    })}
                    onClick={() => setSocial(tab)}
                  >
                    <span className="chat-social-nav-icon">{icon}</span>
                    <span className="chat-social-nav-text">{label}</span>
                    {n ? <span className="chat-social-nav-badge">{n}</span> : null}
                  </button>
                );
              })}
            </div>
            <div className="chat-side-label-row">
              <div className="chat-side-label">
                {t('chat.page.directMessagesTitle', { defaultValue: 'Direct Messages' })}
              </div>
            </div>
            <div className="chat-side-list">
              {convos.list.length ? (
                convos.list.map((c) => {
                  const on = state.view?.kind === 'pm' && state.view.user === c.username;
                  const dot =
                    c.hasUnAcknowledgedMessages || (c.unAcknowledgedMessageCount ?? 0) > 0;
                  return (
                    <div
                      key={c.username}
                      className={`chat-side-convo${on ? ' chat-side-item--on' : ''}`}
                    >
                      <button
                        type="button"
                        className={`chat-side-item${on ? ' chat-side-item--on' : ''}`}
                        onClick={() => actions.openPm(c.username)}
                      >
                        {c.username}
                        {dot ? (
                          <span
                            className="chat-side-dot"
                            aria-label={t('chat.page.unreadDot', { defaultValue: 'unread' })}
                          />
                        ) : null}
                      </button>
                      <button
                        type="button"
                        className="chat-side-convo-close"
                        title={t('chat.page.closeConversation', {
                          defaultValue: 'Close conversation',
                        })}
                        aria-label={t('chat.page.closeConversationWith', {
                          defaultValue: 'Close conversation with {{name}}',
                          name: c.username,
                        })}
                        onClick={() => closeDm(c.username)}
                      >
                        ×
                      </button>
                    </div>
                  );
                })
              ) : (
                <div className="chat-side-none">
                  {t('chat.page.noConversations', { defaultValue: 'No conversations' })}
                </div>
              )}
            </div>
          </div>
          {/* the account strip at the foot of the sidebar (chat.js's user panel) */}
          <div className="chat-userpanel">
            <div
              className={`chat-userpanel-av${avatars[selfName] ? ' chat-userpanel-av--img' : ''}`}
            >
              {avatars[selfName] ? (
                <img src={`/static/avatar/${avatars[selfName]}.png`} alt="" loading="lazy" />
              ) : (
                initials(selfName || t('chat.page.you', { defaultValue: 'You' }))
              )}
            </div>
            <div className="chat-userpanel-main">
              <div className="chat-userpanel-name">
                {selfName || t('chat.page.you', { defaultValue: 'You' })}
              </div>
              <div className="chat-userpanel-sub">
                {state.canSend
                  ? t('chat.page.online', { defaultValue: 'Online' })
                  : t('chat.page.readOnly', { defaultValue: 'Read-only' })}
              </div>
            </div>
            {state.status?.is_admin ? (
              <button
                type="button"
                className="chat-userpanel-btn"
                title={t('chat.page.chatSettings', { defaultValue: 'Chat settings' })}
                aria-label={t('chat.page.chatSettings', { defaultValue: 'Chat settings' })}
                onClick={() => setSettingsOpen(true)}
              >
                ⚙
              </button>
            ) : null}
            <button
              type="button"
              className="chat-userpanel-btn"
              title={t('chat.page.socialListsTitle', {
                defaultValue: 'Social & Lists (Friends, Blocklist, Bookmarks)',
              })}
              aria-label={t('chat.page.socialListsAria', { defaultValue: 'Social & Lists' })}
              onClick={() => setSocial('friends')}
            >
              👥
            </button>
          </div>
        </aside>

        <main className="chat-main">
          <div className="chat-head">
            {arcOn ? (
              <ArcadeHead c={arcCtx} />
            ) : (
              <>
                {state.view?.kind === 'pm' ? (
                  <>
                    <span className="chat-head-title">
                      {state.view.user}
                      <DevBadge name={state.view.user} />
                      {friends.has(state.view.user) ? (
                        <span
                          className="chat-friend-badge"
                          title={t('chat.page.friend', { defaultValue: 'Friend' })}
                        >
                          {t('chat.page.friendBadge', { defaultValue: '⭐ Friend' })}
                        </span>
                      ) : null}
                    </span>
                    <span className="chat-head-sub">
                      {t('chat.page.privateMessage', { defaultValue: 'private message' })}
                    </span>
                    <div className={`chat-head-actions ${styles.headActions}`}>
                      <button
                        type="button"
                        className="chat-filter-btn"
                        title={t('chat.page.browseTheirFiles', {
                          defaultValue: 'Browse their files',
                        })}
                        onClick={() => state.view?.kind === 'pm' && setBrowseUser(state.view.user)}
                      >
                        {t('chat.page.browseFiles', { defaultValue: '📁 Browse Files' })}
                      </button>
                      <button
                        type="button"
                        className="chat-head-close-pm"
                        title={t('chat.page.closeThisConversation', {
                          defaultValue: 'Close this conversation',
                        })}
                        onClick={() => state.view?.kind === 'pm' && closeDm(state.view.user)}
                      >
                        {t('chat.page.closeChat', { defaultValue: '✕ Close Chat' })}
                      </button>
                    </div>
                  </>
                ) : state.thread && channelled ? (
                  <>
                    <button
                      type="button"
                      className="chat-thread-back"
                      title={t('chat.page.backToChannel', {
                        defaultValue: 'Back to #{{channel}}',
                        channel: state.channel,
                      })}
                      aria-label={t('chat.page.backToChannel', {
                        defaultValue: 'Back to #{{channel}}',
                        channel: state.channel,
                      })}
                      onClick={() => actions.openThread(null)}
                    >
                      ←
                    </button>
                    <span className="chat-head-title">
                      🧵{' '}
                      {state.thread.name ||
                        t('chat.page.threadFallback', { defaultValue: 'Thread' })}
                    </span>
                  </>
                ) : (
                  <>
                    <span className="chat-head-title">#{channelled ? state.channel : room}</span>
                    {topicDraft !== null ? (
                      <input
                        className="chat-head-search-in"
                        aria-label={t('chat.page.roomTopicAria', { defaultValue: 'Room topic' })}
                        placeholder={t('chat.page.roomTopicPlaceholder', {
                          defaultValue: 'Set the room topic (SoulSync clients see it)',
                        })}
                        maxLength={160}
                        autoFocus
                        value={topicDraft}
                        onChange={(e) => setTopicDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            void actions.sendProtocol({ k: 'topic.set', t: topicDraft.trim() });
                            setTopicDraft(null);
                          }
                          if (e.key === 'Escape') setTopicDraft(null);
                        }}
                        onBlur={() => setTopicDraft(null)}
                      />
                    ) : (
                      <span
                        className={`chat-head-sub${topic ? ' chat-head-sub--topic' : ''}`}
                        title={
                          topic
                            ? t('chat.page.topicSetBy', {
                                defaultValue: 'topic set by {{name}}',
                                name: topic.by,
                              })
                            : undefined
                        }
                      >
                        {topic
                          ? topic.t
                          : !state.home || room === state.home
                            ? t('chat.page.homeRoomTopic', {
                                defaultValue: 'the SoulSync community room on Soulseek',
                              })
                            : t('chat.page.publicRoom', { defaultValue: 'a public Soulseek room' })}
                        {state.canSend ? (
                          <>
                            {' '}
                            <button
                              type="button"
                              className="chat-topic-edit"
                              title={t('chat.page.setTopicTitle', {
                                defaultValue: 'Set the room topic (SoulSync clients only)',
                              })}
                              aria-label={t('chat.page.setTopicAria', {
                                defaultValue: 'Set the room topic',
                              })}
                              onClick={() => setTopicDraft(topic?.t ?? '')}
                            >
                              ✎
                            </button>
                          </>
                        ) : null}
                      </span>
                    )}
                  </>
                )}
                {isRoom ? (
                  <span className={`chat-head-search${searchOpen ? ' chat-head-search--on' : ''}`}>
                    <button
                      type="button"
                      className="chat-filter-btn"
                      title={t('chat.page.searchHistoryTitle', {
                        defaultValue: "Search this room's history",
                      })}
                      aria-label={t('chat.page.searchHistoryTitle', {
                        defaultValue: "Search this room's history",
                      })}
                      aria-expanded={searchOpen}
                      onClick={() => {
                        if (searchOpen) {
                          setSearchText('');
                          void actions.runSearch('');
                        }
                        setSearchOpen((v) => !v);
                      }}
                    >
                      🔍
                    </button>
                    {searchOpen ? (
                      <input
                        className="chat-head-search-in"
                        type="search"
                        placeholder={t('chat.page.searchHistoryPlaceholder', {
                          defaultValue: 'Search history…',
                        })}
                        aria-label={t('chat.page.searchHistoryAria', {
                          defaultValue: 'Search history',
                        })}
                        autoFocus
                        value={searchText}
                        onChange={(e) => setSearchText(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') void actions.runSearch(searchText);
                          if (e.key === 'Escape') {
                            setSearchText('');
                            setSearchOpen(false);
                            void actions.runSearch('');
                          }
                        }}
                      />
                    ) : null}
                  </span>
                ) : null}
                {isRoom ? (
                  <button
                    type="button"
                    className={`chat-filter-btn${pinsOpen ? ' chat-filter-btn--on' : ''}`}
                    title={t('chat.page.pinnedMessages', { defaultValue: 'Pinned messages' })}
                    aria-label={
                      pins.length
                        ? t('chat.page.pinnedMessagesCount', {
                            defaultValue: 'Pinned messages, {{count}}',
                            count: pins.length,
                          })
                        : t('chat.page.pinnedMessages', { defaultValue: 'Pinned messages' })
                    }
                    aria-expanded={pinsOpen}
                    onClick={() => setPinsOpen((v) => !v)}
                  >
                    📌{pins.length ? ` ${pins.length}` : ''}
                  </button>
                ) : null}
                {isRoom ? (
                  <button
                    type="button"
                    className={`chat-filter-btn${jb.open ? ' chat-filter-btn--on' : ''}`}
                    title={t('chat.page.roomJukeboxTitle', {
                      defaultValue: 'Room jukebox: listen together, vote on what plays next',
                    })}
                    aria-expanded={jb.open}
                    onClick={jb.toggle}
                  >
                    {t('chat.page.jukeboxButton', { defaultValue: '♫ Jukebox' })}
                  </button>
                ) : null}
                {isRoom && state.canSend ? (
                  <button
                    type="button"
                    className="chat-filter-btn"
                    title={t('chat.page.watchTogetherTitle', {
                      defaultValue:
                        'Watch Together: nominate something, the room votes, owners watch together',
                    })}
                    onClick={() => setWatchPicker(true)}
                  >
                    {t('chat.page.watchTogether', { defaultValue: '🎬 Watch Together' })}
                  </button>
                ) : null}
                {isRoom ? (
                  <button
                    type="button"
                    className={`chat-filter-btn${ssOnly ? ' chat-filter-btn--on' : ''}`}
                    aria-pressed={ssOnly}
                    title={
                      ssOnly
                        ? t('chat.page.ssOnlyTitle', {
                            defaultValue:
                              'SoulSync only: hiding other Soulseek clients, and sending in SoulSync format',
                          })
                        : t('chat.page.allMessagesTitle', {
                            defaultValue:
                              'All messages: showing every Soulseek client, and sending in plain text they can read',
                          })
                    }
                    onClick={() => actions.setSsOnly(!ssOnly)}
                  >
                    {ssOnly
                      ? t('chat.page.ssOnlyButton', { defaultValue: 'SoulSync only' })
                      : t('chat.page.allMessagesButton', { defaultValue: 'All messages' })}
                  </button>
                ) : null}
              </>
            )}
            {/* chat.js kept the cog in the room's head (the arcade's too): the
                side head and the account strip are hidden on a phone, and
                this is the one that stays */}
            {state.status?.is_admin && (isRoom || arcOn) ? (
              <button
                type="button"
                className="chat-cog-btn"
                title={t('chat.page.chatSettings', { defaultValue: 'Chat settings' })}
                aria-label={t('chat.page.chatSettings', { defaultValue: 'Chat settings' })}
                onClick={() => setSettingsOpen(true)}
              >
                ⚙
              </button>
            ) : null}
          </div>
          {arcOn ? (
            <ArcadeView
              c={arcCtx}
              boards={ARC_BOARDS}
              slots={<SlotMachine c={arcCtx} api={shareApi} />}
            />
          ) : (
            <>
              {poll && isRoom && !state.search ? (
                <PollCard
                  poll={poll}
                  self={selfName}
                  room={room}
                  canSend={state.canSend}
                  isMod={isMod}
                  onVote={(o) => void actions.sendProtocol({ k: 'poll.vote', o })}
                  onEnd={() => void actions.sendProtocol({ k: 'poll.end' })}
                />
              ) : null}
              {trivia && isRoom && !state.search ? (
                <TriviaCard
                  t={trivia}
                  self={selfName}
                  canSend={state.canSend}
                  isMod={isMod}
                  send={(p) => void actions.sendProtocol(p as { k: string })}
                />
              ) : null}
              {pinsOpen && isRoom ? (
                <div
                  className="chat-pinbar"
                  role="region"
                  aria-label={t('chat.page.pinnedMessages', { defaultValue: 'Pinned messages' })}
                >
                  <div className="chat-pins-title">
                    {t('chat.page.pinnedHeading', { defaultValue: '📌 Pinned messages' })}
                  </div>
                  {pins.length ? (
                    pins
                      .slice()
                      .reverse()
                      .map((pin) => (
                        <div key={pin.key} className="chat-pin-row">
                          <span className="chat-pin-text">
                            <b>{pin.u}</b> {pin.x}
                          </span>
                          <span className="chat-pin-by">
                            {t('chat.page.pinnedBy', {
                              defaultValue: 'pinned by {{name}}',
                              name: pin.by,
                            })}
                          </span>
                          {state.canSend && isMod ? (
                            <button
                              type="button"
                              className="chat-pin-del"
                              title={t('chat.page.unpinTitle', { defaultValue: 'Unpin' })}
                              aria-label={t('chat.page.unpinAria', {
                                defaultValue: "Unpin {{name}}'s message",
                                name: pin.u,
                              })}
                              onClick={() =>
                                void actions.sendProtocol({ k: 'pin.del', u: pin.u, ts: pin.ts })
                              }
                            >
                              ×
                            </button>
                          ) : null}
                        </div>
                      ))
                  ) : (
                    <div className="chat-side-none">
                      {isMod
                        ? t('chat.page.nothingPinnedMod', {
                            defaultValue: 'Nothing pinned yet, hover a message and hit 📌',
                          })
                        : t('chat.page.nothingPinned', { defaultValue: 'Nothing pinned yet' })}
                    </div>
                  )}
                </div>
              ) : null}
              {state.search ? (
                <div className={styles.searchBar} role="status">
                  {state.search.results === null
                    ? t('chat.page.searchingFor', {
                        defaultValue: 'Searching for “{{query}}”…',
                        query: state.search.q,
                      })
                    : state.search.error
                      ? state.search.error
                      : t('chat.page.searchResults', {
                          defaultValue: '{{count}} results for “{{query}}”',
                          defaultValue_one: '{{count}} result for “{{query}}”',
                          count: state.search.results.length,
                          query: state.search.q,
                        })}
                  <button
                    type="button"
                    className="chat-filter-btn"
                    onClick={() => {
                      setSearchText('');
                      setSearchOpen(false);
                      void actions.runSearch('');
                    }}
                  >
                    {t('chat.page.backToRoom', { defaultValue: 'Back to the room' })}
                  </button>
                </div>
              ) : null}
              {reconnecting(state) ? (
                <div className={styles.reconnect} role="status">
                  {t('chat.page.reconnecting', { defaultValue: 'Reconnecting…' })}
                </div>
              ) : null}
              {problemShown(state) ? (
                <div className={styles.problem} role="alert">
                  <b>
                    {t('chat.page.unavailableNow', {
                      defaultValue: 'Chat is unavailable right now',
                    })}
                  </b>
                  <span>{state.problem}</span>
                  <button
                    type="button"
                    className="chat-filter-btn"
                    onClick={() => void actions.refresh()}
                  >
                    {t('chat.page.tryAgain', { defaultValue: 'Try again' })}
                  </button>
                </div>
              ) : state.joined === false ? (
                <div className={styles.problem}>
                  <b>
                    {t('chat.page.notInRoom', { defaultValue: "You're not in {{room}}", room })}
                  </b>
                  <span>
                    {t('chat.page.autoJoinOff', {
                      defaultValue: 'Auto-join is off for this room.',
                    })}
                  </span>
                  {/* chat.js's gate: Join turns auto-join back on, and the next poll joins */}
                  <button
                    type="button"
                    className="chat-join-btn"
                    disabled={joining}
                    onClick={() => {
                      setJoining(true);
                      void shareApi
                        .saveSettings({ auto_join: true })
                        .then(() => actions.refresh())
                        .catch(() =>
                          toast(
                            t('chat.page.joinFailed', { defaultValue: 'Could not join the room' }),
                            'error',
                          ),
                        )
                        .finally(() => setJoining(false));
                    }}
                  >
                    {t('chat.page.joinRoom', { defaultValue: 'Join room' })}
                  </button>
                </div>
              ) : (
                <JukeboxAdd.Provider value={jukeboxAdd}>
                  <ChatMessages
                    items={items}
                    avatars={avatars}
                    edits={fold.edits}
                    pendingReactions={pendingReactions}
                    caps={caps}
                    handlers={handlers}
                    viewKey={viewKey}
                    loadingOlder={state.loadingOlder}
                    historyDone={state.historyDone || !!state.search || !isRoom}
                    hiddenExt={state.search ? 0 : view.hiddenExt}
                    muted={state.search ? 0 : view.muted}
                    onShowAll={() => actions.setSsOnly(false)}
                    onLoadOlder={() => {
                      if (!state.search) void actions.loadOlder();
                    }}
                    onAtBottom={actions.setAtBottom}
                    empty={
                      !state.loaded
                        ? t('chat.page.loading', { defaultValue: 'Loading…' })
                        : state.search
                          ? t('chat.page.nothingMatches', { defaultValue: 'Nothing matches that.' })
                          : t('chat.page.noMessagesYet', {
                              defaultValue: 'No messages yet, say hi 👋',
                            })
                    }
                  />
                </JukeboxAdd.Provider>
              )}
              <ChatComposer
                ref={composer}
                draftKey={viewKey.split('?')[0]!}
                canSend={state.canSend && !state.search && state.joined !== false}
                disabledReason={disabledReason}
                placeholder={placeholder}
                isRoom={isRoom}
                target={
                  state.view?.kind === 'pm'
                    ? state.view.user
                    : `#${channelled ? state.channel : room}`
                }
                mediaApi={props.mediaApi}
                onSendGif={(url) => void actions.sendShared(url)}
                onStartPoll={(ev) => {
                  void actions
                    .sendProtocol(ev)
                    .then((ok) =>
                      toast(
                        ok
                          ? t('chat.page.pollStarted', { defaultValue: '📊 Poll started' })
                          : t('chat.page.pollFailed', { defaultValue: 'The poll could not start' }),
                        ok ? 'success' : 'error',
                      ),
                    );
                }}
                onNowPlaying={cardsOk ? () => void shareNowPlaying() : undefined}
                onWanted={cardsOk ? () => openWanted() : undefined}
                onShareOverlay={cardsOk ? () => setOverlayPicker(true) : undefined}
                slash={slash}
                onSlash={runSlash}
                onShareFile={(up, caption) => {
                  const text = fileMessageText(up.url, caption);
                  // a DM gets the link as plain text (PMs never carry the envelope)
                  actions.sendShared(text, isRoom ? uploadedMeta(up, caption) : null);
                }}
                plain={isRoom && plain}
                sendHint={
                  !isRoom
                    ? undefined
                    : plain
                      ? t('chat.page.sendPlainHint', {
                          defaultValue: 'Sends as plain text, so every Soulseek client can read it',
                        })
                      : t('chat.page.sendSoulSyncHint', {
                          defaultValue: 'Sends in SoulSync format',
                        })
                }
                users={state.users}
                avatars={avatars}
                selfName={selfName}
                replyTo={state.replyTo}
                editing={state.editing}
                typing={isRoom ? typingLine(Object.keys(state.typing)) : ''}
                onSend={actions.send}
                onTyping={actions.noteTyping}
                onCancelReply={() => actions.reply(null)}
                onCancelEdit={() => actions.edit(null)}
                onEditLast={() => {
                  const m = lastEditable();
                  if (!m) return false;
                  handlers.onEdit(
                    m,
                    fold.edits.get(shortKey(m))?.at(-1) ?? String(m.message ?? ''),
                  );
                  return true;
                }}
              />
            </>
          )}
        </main>

        {isRoom || jb.tunedIn ? (
          <div className="chat-rail" hidden={!isRoom}>
            <JukeboxPanel
              jb={jb}
              canSend={state.canSend}
              selfName={selfName}
              shown={jb.open && isRoom}
            />
            <WatchCard
              w={watch}
              canSend={state.canSend}
              selfName={selfName}
              isMod={!!chatProtocol()?.isModerator(selfName)}
              onNominate={() => setWatchPicker(true)}
            />
            {state.users.length ? (
              <aside
                className="chat-users"
                aria-label={t('chat.page.peopleInRoom', { defaultValue: 'People in the room' })}
              >
                <input
                  className="chat-user-search"
                  type="search"
                  placeholder={t('chat.page.findUserPlaceholder', {
                    defaultValue: 'Find a user…',
                  })}
                  aria-label={t('chat.page.findUserAria', { defaultValue: 'Find a user' })}
                  value={userFilter}
                  onChange={(e) => setUserFilter(e.target.value)}
                />
                <div>
                  {usersShown.leads.length ? (
                    <>
                      <div className="chat-users-label chat-users-label--sub">
                        {t('chat.page.groupLeads', {
                          defaultValue: '👑 Lead Developer · {{count}}',
                          count: usersShown.leads.length,
                        })}
                      </div>
                      {usersShown.leads.map((n) => userRow(n, ' chat-user--dev'))}
                    </>
                  ) : null}
                  {usersShown.devs.length ? (
                    <>
                      <div className="chat-users-label chat-users-label--sub">
                        {t('chat.page.groupDevs', {
                          defaultValue: '🛠️ Developer · {{count}}',
                          count: usersShown.devs.length,
                        })}
                      </div>
                      {usersShown.devs.map((n) => userRow(n, ' chat-user--dev'))}
                    </>
                  ) : null}
                  {usersShown.you.length ? (
                    <>
                      <div className="chat-users-label chat-users-label--sub">
                        {t('chat.page.you', { defaultValue: 'You' })}
                      </div>
                      {usersShown.you.map((n) => userRow(n, ' chat-user--self'))}
                    </>
                  ) : null}
                  {usersShown.fr.length ? (
                    <>
                      <div className="chat-users-label chat-users-label--sub">
                        {t('chat.page.groupFriends', {
                          defaultValue: '⭐ Friends · {{count}}',
                          count: usersShown.fr.length,
                        })}
                      </div>
                      {usersShown.fr.map((n) => userRow(n))}
                    </>
                  ) : null}
                  {usersShown.apps.length ? (
                    <>
                      <div className="chat-users-label chat-users-label--sub">
                        {t('chat.page.groupApps', {
                          defaultValue: 'SoulSync · {{count}}',
                          count: usersShown.apps.length,
                        })}
                      </div>
                      {usersShown.apps.map((n) => userRow(n))}
                    </>
                  ) : null}
                  {usersShown.rest.length ? (
                    <>
                      <div className="chat-users-label chat-users-label--sub">
                        {t('chat.page.groupOthers', {
                          defaultValue: 'Other clients · {{count}}',
                          count: usersShown.rest.length,
                        })}
                      </div>
                      {usersShown.rest.map((n) => userRow(n))}
                    </>
                  ) : null}
                  {usersShown.none ? (
                    <div className="chat-side-none">
                      {t('chat.page.noUsersMatch', { defaultValue: 'No users match' })}
                    </div>
                  ) : null}
                </div>
              </aside>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
