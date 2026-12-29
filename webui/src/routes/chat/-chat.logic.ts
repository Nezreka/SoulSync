// the chat page's pure rules: message identity, the merge of each poll into
// what's on screen, edits, channels, threads, unread counts, mentions and
// the grouping the list draws. no DOM, no fetch: every rule here is the same
// one webui/static/chat.js uses, so the two pages agree while both exist.

import { dateLocale, t as i18nT } from '@/i18n';

import type { ChatChannelCategory, ChatMessage, ChatReaction, ChatThread } from './-chat.types';

import { cleanBadge } from './-chat.settings';

/** channels are tags inside the SoulSync room, not separate rooms */
export const CHAT_CHANNELS: readonly ChatChannelCategory[] = [
  {
    get cat() {
      return i18nT('chat.logic.catCommunity', { defaultValue: 'Community' });
    },
    items: [
      { slug: 'general', name: 'general' },
      { slug: 'off-topic', name: 'off-topic' },
    ],
  },
  {
    get cat() {
      return i18nT('chat.logic.catSupport', { defaultValue: 'Support' });
    },
    items: [
      { slug: 'help', name: 'help' },
      { slug: 'bugs', name: 'bugs' },
      { slug: 'ideas', name: 'ideas' },
    ],
  },
];
export const DEFAULT_CHANNEL = 'general';
/** an edit can be made twice; a third carrier shows as its own message */
export const EDIT_MAX = 2;
/** a pending send that never echoed back is given up on after this */
export const PENDING_TTL_MS = 45_000;
/** a group breaks after five quiet minutes */
export const GROUP_GAP_MS = 5 * 60 * 1000;
/** the room store is trimmed back to this once the reader is at the bottom */
export const STORE_TRIM = 300;

export function isSelf(m: ChatMessage): boolean {
  return m.self === true || m.direction === 'Out';
}

export function msgKey(m: ChatMessage): string {
  return `${m.username ?? ''}|${m.timestamp ?? ''}|${m.message ?? ''}`;
}

/** the key an edit or a thread names (capped, as the envelope caps it) */
export function shortKey(m: ChatMessage): string {
  return msgKey(m).slice(0, 160);
}

export function channelKnown(slug: string): boolean {
  return CHAT_CHANNELS.some((c) => c.items.some((i) => i.slug === slug));
}

/** untagged or unknown slugs read as #general: a message is never invisible everywhere */
export function msgChannel(m: ChatMessage): string {
  const c = typeof m.chan === 'string' ? m.chan : '';
  return channelKnown(c) ? c : DEFAULT_CHANNEL;
}

export function msgThread(m: ChatMessage): string | null {
  return typeof m.th === 'string' && m.th ? m.th : null;
}

function tsMs(ts: string | undefined): number {
  const n = Date.parse(String(ts ?? '').replace(' ', 'T'));
  return Number.isNaN(n) ? 0 : n;
}

/** pending sends sit after everything the server has confirmed */
export function sortMessages(list: readonly ChatMessage[]): ChatMessage[] {
  return list.slice().sort((a, b) => {
    const pa = a._pending || a._failed ? 1 : 0;
    const pb = b._pending || b._failed ? 1 : 0;
    if (pa !== pb) return pa - pb;
    return String(a.timestamp ?? '').localeCompare(String(b.timestamp ?? ''));
  });
}

export interface MergeResult {
  msgs: ChatMessage[];
  /** messages that weren't on screen before (confirmed echoes excluded) */
  added: ChatMessage[];
  changed: boolean;
}

/**
 * fold one poll (or a page of history) into the store. duplicates are
 * dropped by key; an echo of our own pending send replaces it in place;
 * reactions and late card metadata update the copy already shown. stale
 * pending sends turn into failed ones rather than vanishing.
 */
export function mergeMessages(
  current: readonly ChatMessage[],
  incoming: readonly ChatMessage[] | null | undefined,
  selfName: string,
  now: number = Date.now(),
): MergeResult {
  const out = current.slice();
  const index = new Map<string, number>();
  out.forEach((m, i) => {
    if (!m._pending && !m._failed) index.set(msgKey(m), i);
  });
  const added: ChatMessage[] = [];
  let changed = false;

  for (const m of incoming ?? []) {
    if (!m || typeof m !== 'object') continue;
    const k = msgKey(m);
    const at = index.get(k);
    if (at !== undefined) {
      const existing = out[at]!;
      const next: ChatMessage = { ...existing, reactions: m.reactions ?? [] };
      let upgraded = false;
      for (const field of ['np', 'want', 'overlay', 'file', 'reply', 'chan', 'th', 'tn'] as const) {
        if (m[field] !== undefined && existing[field] === undefined) {
          (next as Record<string, unknown>)[field] = m[field];
          upgraded = true;
        }
      }
      if (upgraded || !sameReactions(existing.reactions, next.reactions)) {
        out[at] = next;
        changed = true;
      }
      continue;
    }
    const echo = out.findIndex(
      (p) =>
        p._pending &&
        p.message === m.message &&
        (p.username === m.username || isSelf(m) || (!!selfName && m.username === selfName)),
    );
    if (echo > -1) {
      out[echo] = m;
      index.set(k, echo);
      changed = true;
      continue;
    }
    index.set(k, out.length);
    out.push(m);
    added.push(m);
    changed = true;
  }

  // a send that never echoed: keep the words on screen, marked failed, so
  // nothing the person typed silently disappears
  for (let i = 0; i < out.length; i++) {
    const m = out[i]!;
    if (m._pending && now - tsMs(m.timestamp) >= PENDING_TTL_MS) {
      out[i] = {
        ...m,
        _pending: false,
        _failed: i18nT('chat.logic.notConfirmedRoom', {
          defaultValue: 'not confirmed by the room',
        }),
      };
      changed = true;
    }
  }

  return { msgs: added.length || changed ? sortMessages(out) : out, added, changed };
}

function sameReactions(a: ChatReaction[] | undefined, b: ChatReaction[] | undefined): boolean {
  const x = a ?? [];
  const y = b ?? [];
  if (x.length !== y.length) return false;
  return x.every((r, i) => {
    const o = y[i]!;
    return (
      r.e === o.e &&
      r.n === o.n &&
      (r.users ?? []).join('\u0000') === (o.users ?? []).join('\u0000')
    );
  });
}

export interface EditFold {
  list: ChatMessage[];
  /** original message key (160 cap) to its versions, newest last */
  edits: Map<string, string[]>;
}

/** apply edit carriers: only the author's, at most EDIT_MAX per message */
export function applyEdits(msgs: readonly ChatMessage[]): EditFold {
  const present = new Set<string>();
  for (const m of msgs) if (!m.ed) present.add(shortKey(m));
  const edits = new Map<string, string[]>();
  const list: ChatMessage[] = [];
  for (const m of msgs) {
    const target = typeof m.ed === 'string' && m.ed ? m.ed : null;
    if (!target) {
      list.push(m);
      continue;
    }
    const isAuthor = target.startsWith(`${m.username ?? ''}|`);
    let slot: string[] | undefined;
    if (isAuthor) {
      slot = edits.get(target);
      if (!slot) {
        slot = [];
        edits.set(target, slot);
      }
    }
    const applies = !!slot && slot.length < EDIT_MAX;
    if (applies) slot!.push(String(m.message ?? ''));
    if (!applies || !present.has(target)) list.push({ ...m, _editOrphan: true });
  }
  return { list, edits };
}

/** what a message shows: its latest edit, else its own text */
export function displayText(m: ChatMessage, edits: Map<string, string[]>): string {
  if (m._editOrphan) return String(m.message ?? '');
  const v = edits.get(shortKey(m));
  return v && v.length ? v[v.length - 1]! : String(m.message ?? '');
}

export function editsLeft(m: ChatMessage, edits: Map<string, string[]>): number {
  return EDIT_MAX - (edits.get(shortKey(m))?.length ?? 0);
}

export interface ViewFilter {
  /** the SoulSync room: channels and threads apply */
  channelled: boolean;
  channel: string;
  thread: string | null;
  ssOnly: boolean;
  blocked: readonly string[];
  ignored: readonly string[];
  isRoom: boolean;
}

export interface ViewResult {
  shown: ChatMessage[];
  /** plain messages hidden by "SoulSync only" */
  hiddenExt: number;
  /** messages from blocked or ignored people */
  muted: number;
}

export function filterView(msgs: readonly ChatMessage[], f: ViewFilter): ViewResult {
  let hiddenExt = 0;
  let muted = 0;
  // a block matches any case (chat.js isBlocked); a mute is exact (isIgnored)
  const blocked = new Set(f.blocked.map((b) => String(b).toLowerCase()));
  const ignored = new Set(f.ignored);
  const shown = msgs.filter((m) => {
    const u = String(m.username ?? m.user ?? '');
    const self = isSelf(m);
    if (!self && (blocked.has(u.toLowerCase()) || (f.isRoom && ignored.has(u)))) {
      muted++;
      return false;
    }
    if (!f.isRoom) return true;
    if (f.ssOnly && !m.rich && !self) {
      hiddenExt++;
      return false;
    }
    if (!f.channelled) return true;
    if (msgChannel(m) !== f.channel) return false;
    if (f.thread) return msgThread(m) === f.thread || msgKey(m) === f.thread;
    return !msgThread(m);
  });
  return { shown, hiddenExt, muted };
}

/** unread per channel: messages after our marker there, not ours, not the open one */
export function channelUnread(
  msgs: readonly ChatMessage[],
  seen: Readonly<Record<string, string>>,
  active: string,
  selfName: string,
): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const m of msgs) {
    if (!m || m.username === selfName || m._pending || m._failed) continue;
    const c = msgChannel(m);
    if (c === active) continue;
    const ts = String(m.timestamp ?? '');
    if (seen[c] && ts <= seen[c]) continue;
    counts[c] = (counts[c] ?? 0) + 1;
  }
  return counts;
}

/** the newest timestamp in a channel (what "read up to here" stores) */
export function newestIn(msgs: readonly ChatMessage[], channel: string): string {
  let newest = '';
  for (const m of msgs) {
    if (m._pending || m._failed || msgChannel(m) !== channel) continue;
    const ts = String(m.timestamp ?? '');
    if (ts > newest) newest = ts;
  }
  return newest;
}

export function threadsFor(msgs: readonly ChatMessage[], channel: string): ChatThread[] {
  const byId = new Map<string, ChatThread>();
  for (const m of msgs) {
    const th = msgThread(m);
    if (!th || msgChannel(m) !== channel) continue;
    let t = byId.get(th);
    if (!t) {
      t = { id: th, name: '', count: 0, last: '' };
      byId.set(th, t);
    }
    t.count++;
    const ts = String(m.timestamp ?? '');
    if (ts > t.last) t.last = ts;
    if (!t.name && typeof m.tn === 'string' && m.tn) t.name = m.tn;
  }
  const out = [...byId.values()].map((t) => {
    if (t.name) return t;
    const parent = msgs.find((m) => msgKey(m) === t.id);
    return { ...t, name: parent ? String(parent.message ?? '').slice(0, 60) : 'Thread' };
  });
  return out.sort((a, b) => b.last.localeCompare(a.last));
}

const MENTION_SRC = '@([A-Za-z0-9_.-]{2,32})\\b';

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

export function mentionsMe(text: string, selfName: string): boolean {
  if (!selfName) return false;
  return new RegExp(`@${escapeRe(selfName)}(?![A-Za-z0-9_.-])`, 'i').test(String(text ?? ''));
}

export type TextPart =
  | { kind: 'text'; text: string }
  | { kind: 'mention'; name: string; self: boolean }
  | { kind: 'link'; href: string; text: string };

const URL_RE = /\bhttps?:\/\/[^\s<>"']+[^\s<>"'.,;:!?)\]]/g;

/** split a message into text, @mentions and links (rendered as React nodes, never html) */
export function splitText(text: string, selfName: string): TextPart[] {
  const parts: TextPart[] = [];
  const self = selfName.toLowerCase();
  const src = String(text ?? '');
  const re = new RegExp(`${URL_RE.source}|${MENTION_SRC}`, 'g');
  let last = 0;
  for (let m = re.exec(src); m; m = re.exec(src)) {
    if (m.index > last) parts.push({ kind: 'text', text: src.slice(last, m.index) });
    if (m[1] !== undefined) {
      parts.push({ kind: 'mention', name: m[1], self: !!self && m[1].toLowerCase() === self });
    } else {
      parts.push({ kind: 'link', href: m[0], text: m[0] });
    }
    last = m.index + m[0].length;
  }
  if (last < src.length) parts.push({ kind: 'text', text: src.slice(last) });
  return parts;
}

/** the name being typed after an @ at the caret, or null */
export function mentionQuery(
  value: string,
  caret: number,
): { query: string; start: number } | null {
  const before = value.slice(0, caret);
  const m = /(^|\s)@([A-Za-z0-9_.-]{0,32})$/.exec(before);
  if (!m) return null;
  return { query: m[2]!, start: caret - m[2]!.length - 1 };
}

/** the :shortcode being typed at the caret (chat.js: a word that starts with a colon), or null */
export function shortcodeQuery(
  value: string,
  caret: number,
): { query: string; start: number } | null {
  const before = value.slice(0, caret);
  const m = /(^|\s):([a-z0-9_+-]{1,25})$/i.exec(before);
  if (!m) return null;
  return { query: m[2]!, start: caret - m[2]!.length - 1 };
}

export function mentionMatches(
  users: readonly string[],
  query: string,
  selfName: string,
  limit = 8,
): string[] {
  const q = query.toLowerCase();
  const self = selfName.toLowerCase();
  const starts: string[] = [];
  const contains: string[] = [];
  for (const u of users) {
    const l = u.toLowerCase();
    if (!u || l === self) continue;
    if (l.startsWith(q)) starts.push(u);
    else if (q && l.includes(q)) contains.push(u);
  }
  return [...starts, ...contains].slice(0, limit);
}

/** dedupe the room's user list case-insensitively (slskd can list a user twice) */
export function roomUserNames(users: readonly unknown[] | null | undefined): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const u of users ?? []) {
    const name =
      typeof u === 'string'
        ? u
        : u && typeof u === 'object' && 'username' in u
          ? String((u as { username?: unknown }).username ?? '')
          : '';
    const k = name.toLowerCase();
    if (!name || seen.has(k)) continue;
    seen.add(k);
    out.push(name);
  }
  return out;
}

/** our own reaction shows at once and stays until the room echoes it */
export function withPendingReactions(
  m: ChatMessage,
  pending: ReadonlySet<string>,
  me: string,
): ChatReaction[] {
  const base = (m.reactions ?? []).map((r) => ({ ...r, users: [...(r.users ?? [])] }));
  if (!me) return base;
  const k = msgKey(m);
  for (const pk of pending) {
    const sep = pk.lastIndexOf('|');
    if (pk.slice(0, sep) !== k) continue;
    const emoji = pk.slice(sep + 1);
    const chip = base.find((r) => r.e === emoji);
    if (!chip) base.push({ e: emoji, n: 1, users: [me] });
    else if (!chip.users!.includes(me)) {
      chip.users!.push(me);
      chip.n = (chip.n ?? 0) + 1;
    }
  }
  return base;
}

/** pending reaction keys the room has now confirmed */
export function confirmedReactions(
  msgs: readonly ChatMessage[],
  pending: ReadonlySet<string>,
  me: string,
): string[] {
  if (!me || !pending.size) return [];
  const byKey = new Map(msgs.map((m) => [msgKey(m), m] as const));
  const done: string[] = [];
  for (const pk of pending) {
    const sep = pk.lastIndexOf('|');
    const m = byKey.get(pk.slice(0, sep));
    const emoji = pk.slice(sep + 1);
    if (m?.reactions?.some((r) => r.e === emoji && (r.users ?? []).includes(me))) done.push(pk);
  }
  return done;
}

export function nameHue(name: string): number {
  let h = 0;
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
  return h % 360;
}

export function fmtTime(ts: string | undefined, now: Date = new Date()): string {
  if (!ts) return '';
  const d = new Date(String(ts).replace(' ', 'T'));
  if (Number.isNaN(d.getTime())) return '';
  const hm = d.toLocaleTimeString(dateLocale(), { hour: '2-digit', minute: '2-digit' });
  return d.toDateString() === now.toDateString()
    ? hm
    : `${d.toLocaleDateString(dateLocale(), { month: 'short', day: 'numeric' })} ${hm}`;
}

export function dayLabel(ts: string | undefined): string {
  const d = new Date(String(ts ?? '').replace(' ', 'T'));
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(dateLocale(), {
    month: 'long',
    day: 'numeric',
    year: 'numeric',
  });
}

export interface MessageGroup {
  kind: 'group';
  key: string;
  user: string;
  self: boolean;
  /** sent from another Soulseek client (plain text in a room) */
  ext: boolean;
  badge: string;
  msgs: ChatMessage[];
}

export type ListItem =
  | { kind: 'day'; key: string; label: string }
  | { kind: 'new'; key: string }
  | MessageGroup;

/**
 * the list as it's drawn: day dividers, the NEW line at the frozen marker,
 * and runs by the same person within five minutes. our own PM lines wear
 * our name (slskd stamps the partner's name on both directions).
 */
export function groupMessages(
  msgs: readonly ChatMessage[],
  opts: { isRoom: boolean; selfName: string; newMarker: string | null },
): ListItem[] {
  const items: ListItem[] = [];
  let group: MessageGroup | null = null;
  let groupT = 0;
  let lastDay = '';
  let newPlaced = !opts.newMarker;
  let seenAny = false;
  for (const m of msgs) {
    const self = isSelf(m);
    let user = String(m.username ?? m.user ?? '?');
    if (self && !opts.isRoom) user = opts.selfName || 'you';
    const ext = opts.isRoom && !m.rich && !self;
    const ts = String(m.timestamp ?? '');
    const day = m._pending || m._failed ? '' : dayLabel(ts);
    if (day && day !== lastDay) {
      items.push({ kind: 'day', key: `day:${day}`, label: day });
      lastDay = day;
      group = null;
    }
    if (!newPlaced && ts > opts.newMarker! && !m._pending && !m._failed) {
      newPlaced = true;
      if (seenAny) {
        items.push({ kind: 'new', key: 'new' });
        group = null;
      }
    }
    seenAny = true;
    const t = tsMs(ts);
    // the server re-checks a badge on receive (core/chat_codec.py badge_of);
    // dropping staff words and profanity again here is defense in depth, as
    // chat.js's renderGroups did
    const badge = typeof m.badge === 'string' ? cleanBadge(m.badge) : '';
    if (
      group &&
      group.user === user &&
      group.ext === ext &&
      group.self === self &&
      group.badge === badge &&
      t - groupT < GROUP_GAP_MS
    ) {
      group.msgs.push(m);
      groupT = Math.max(groupT, t);
      continue;
    }
    group = { kind: 'group', key: `g:${m._cid ?? msgKey(m)}`, user, self, ext, badge, msgs: [m] };
    groupT = t;
    items.push(group);
  }
  return items;
}

/** what a send carries, by the vanilla page's rules (plain in #general unless SoulSync only) */
export function plainMode(opts: {
  isRoom: boolean;
  ssOnly: boolean;
  channelled: boolean;
  channel: string;
  thread: string | null;
}): boolean {
  if (!opts.isRoom || opts.ssOnly) return false;
  if (opts.channelled && (opts.thread || opts.channel !== DEFAULT_CHANNEL)) return false;
  return true;
}

export interface RoomSendPayload {
  message: string;
  room: string;
  plain?: true;
  chan?: string;
  thread?: string;
  thread_name?: string;
  reply?: { u: string; x: string };
  edit?: string;
  avatar?: number;
  badge?: string;
  /** a shared file: the card's facts (the url is the message text) */
  file?: ChatFileMeta;
  /** a Now Playing card (core/chat_codec.py np_of) */
  np?: Record<string, unknown>;
  /** a Wanted card (core/chat_codec.py want_of) */
  want?: Record<string, unknown>;
  /** an Overlay Studio template: its name and definition (chat.js _sendOverlayShare) */
  overlay?: { n: string; d: unknown };
}

/** a card riding the envelope: one of these, never two */
export interface ChatCardMeta {
  np?: Record<string, unknown>;
  want?: Record<string, unknown>;
  overlay?: { n: string; d: unknown };
}

/** what a file card carries on the envelope (api/chat.py file_of) */
export interface ChatFileMeta {
  n: string;
  s: number;
  m: string;
  textLead?: string;
}

/** the text a file message sends: the caption, then the link on its own line */
export function fileMessageText(url: string, caption: string): string {
  const lead = caption.trim();
  return lead ? `${lead}\n${url}` : url;
}

export function buildRoomPayload(opts: {
  text: string;
  room: string;
  plain: boolean;
  channelled: boolean;
  channel: string;
  thread: { id: string; name: string } | null;
  replyTo: { u: string; x: string } | null;
  editKey: string | null;
  avatar: number;
  badge: string;
  file?: ChatFileMeta | null;
  card?: ChatCardMeta | null;
}): RoomSendPayload {
  const p: RoomSendPayload = { message: opts.text, room: opts.room };
  if (opts.plain) {
    p.plain = true;
    return p;
  }
  if (opts.avatar) p.avatar = opts.avatar;
  if (opts.badge) p.badge = opts.badge;
  if (opts.channelled) {
    p.chan = opts.channel || DEFAULT_CHANNEL;
    if (opts.thread) {
      p.thread = opts.thread.id;
      p.thread_name = opts.thread.name;
    }
  }
  if (opts.replyTo) p.reply = opts.replyTo;
  if (opts.editKey) p.edit = opts.editKey;
  if (opts.file) p.file = opts.file;
  if (opts.card?.np) p.np = opts.card.np;
  if (opts.card?.want) p.want = opts.card.want;
  if (opts.card?.overlay) p.overlay = opts.card.overlay;
  return p;
}

/** typing line: "a is", "a and b are", "3 people are" */
export function typingLine(names: readonly string[]): string {
  const n = [...names].sort();
  if (!n.length) return '';
  if (n.length === 1) {
    return i18nT('chat.logic.typingOne', { defaultValue: '{{name}} is typing…', name: n[0] });
  }
  if (n.length === 2) {
    return i18nT('chat.logic.typingTwo', {
      defaultValue: '{{name}} and {{other}} are typing…',
      name: n[0],
      other: n[1],
    });
  }
  return i18nT('chat.logic.typingMany', {
    count: n.length,
    defaultValue_one: '{{count}} person is typing…',
    defaultValue_other: '{{count}} people are typing…',
  });
}

/** the local people lists chat.js keeps in this browser */
export const PEOPLE_LISTS = {
  friends: 'chat_friends',
  blocked: 'chat_blocked',
  ignored: 'chat_ignored',
  bookmarks: 'chat_peer_bookmarks',
} as const;
export type PeopleList = keyof typeof PEOPLE_LISTS;

/** add or remove a name. friends, blocks and bookmarks match any case, as chat.js does; mute (ignored) is exact */
export function toggleInList(
  list: readonly string[],
  name: string,
  anyCase: boolean,
): { list: string[]; on: boolean } {
  const lower = name.toLowerCase();
  const at = list.findIndex((n) => (anyCase ? String(n).toLowerCase() === lower : n === name));
  if (at > -1) return { list: list.filter((_, i) => i !== at), on: false };
  return { list: [...list, name], on: true };
}

export function inList(list: readonly string[], name: string, anyCase: boolean): boolean {
  const lower = name.toLowerCase();
  return list.some((n) => (anyCase ? String(n).toLowerCase() === lower : n === name));
}
