/**
 * the chat settings cog (chat.js openSettings / saveSettings / the
 * avatar picker): the flair badge rules (mirroring core/chat_codec.py
 * badge_of, which re-checks on send), which avatars an account may
 * pick, and what a save sends: a key field only when one was typed,
 * so an untouched blank never clears a configured key.
 */
import { t as i18nT } from '@/i18n';

/** 1-99 cartoons, 100 reserved, 101-244 games (api/chat.py AVATAR_COUNT) */
export const AVATAR_COUNT = 244;
/** an avatar only its account may wear */
export const RESERVED_AVATARS: Readonly<Record<number, string>> = { 100: 'boulderbadgedad' };

export function avatarId(raw: unknown): number {
  const n = Number.parseInt(String(raw ?? ''), 10);
  return n >= 1 && n <= AVATAR_COUNT ? n : 0;
}

export function avatarAllowed(id: number, username: string): boolean {
  const owner = RESERVED_AVATARS[avatarId(id)];
  return !owner || username.trim().toLowerCase() === owner;
}

const RESERVED = [
  'admin',
  'administrator',
  'mod',
  'moderator',
  'dev',
  'developer',
  'lead dev',
  'leaddev',
  'soulsync',
  'system',
  'owner',
  'staff',
  'support',
  'official',
];
const PROFANE = [
  'fuck',
  'fucker',
  'fucking',
  'motherfucker',
  'shit',
  'shite',
  'bullshit',
  'dipshit',
  'horseshit',
  'bitch',
  'cunt',
  'dick',
  'dickhead',
  'cock',
  'pussy',
  'whore',
  'slut',
  'bastard',
  'asshole',
  'arsehole',
  'twat',
  'wanker',
  'prick',
  'faggot',
  'nigger',
  'nigga',
  'chink',
  'spic',
  'kike',
  'retard',
];

/** punctuation stripped first: "LEAD DEV!", "f.u.c.k", "(admin)" match; "device" doesn't */
function blockedHit(badge: string, blocked: readonly string[]): boolean {
  const norm = badge
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
  if (!norm) return false;
  const compact = norm.replace(/ /g, '');
  if (blocked.some((b) => b.replace(/ /g, '') === compact)) return true;
  return norm.split(' ').some((w) => blocked.includes(w));
}

/** a badge as the room would show it, or '' when it isn't allowed */
export function cleanBadge(raw: string): string {
  const b = String(raw ?? '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 24);
  if (!b || /[<>&"']/.test(b)) return '';
  if (blockedHit(b, RESERVED) || blockedHit(b, PROFANE)) return '';
  return b;
}

/** why a typed badge won't show, or null when it will */
export function badgeProblem(raw: string): string | null {
  const b = String(raw ?? '').trim();
  if (!b) return null;
  if (/[<>&"']/.test(b)) {
    return i18nT('chat.settings.badgePlain', { defaultValue: 'Plain text only' });
  }
  if (cleanBadge(b)) return null;
  return i18nT('chat.settings.badgeNotAllowed', {
    defaultValue: 'Staff words like "admin" or "dev", and profanity, aren\'t allowed',
  });
}

export interface ChatSettingsBody {
  room?: string;
  auto_join?: boolean;
  member_send?: boolean;
  auto_prove?: boolean;
  giphy_key_set?: boolean;
  filepost_key_set?: boolean;
  filepost_expiry?: string;
  history_retention_days?: number;
  avatar?: number;
  badge?: string;
}

export interface ChatSettingsForm {
  room: string;
  autoJoin: boolean;
  memberSend: boolean;
  autoProve: boolean;
  giphyKey: string;
  filepostKey: string;
  filepostExpiry: string;
  retention: string;
  badge: string;
}

export function formFrom(b: ChatSettingsBody): ChatSettingsForm {
  return {
    room: b.room ?? '',
    autoJoin: !!b.auto_join,
    memberSend: !!b.member_send,
    autoProve: !!b.auto_prove,
    giphyKey: '',
    filepostKey: '',
    filepostExpiry: b.filepost_expiry ?? '',
    retention: String(typeof b.history_retention_days === 'number' ? b.history_retention_days : 30),
    badge: cleanBadge(b.badge ?? ''),
  };
}

/** what a save posts (chat.js saveSettings): keys only when typed, retention clamped */
export function saveBody(f: ChatSettingsForm): Record<string, unknown> {
  const out: Record<string, unknown> = {
    room: f.room.trim(),
    auto_join: f.autoJoin,
    member_send: f.memberSend,
    auto_prove: f.autoProve,
    filepost_expiry: f.filepostExpiry,
    badge: cleanBadge(f.badge),
  };
  if (f.giphyKey.trim()) out.giphy_key = f.giphyKey.trim();
  if (f.filepostKey.trim()) out.filepost_key = f.filepostKey.trim();
  const days = Number.parseInt(f.retention, 10);
  out.history_retention_days = Number.isNaN(days) ? 30 : Math.max(0, Math.min(3650, days));
  return out;
}
