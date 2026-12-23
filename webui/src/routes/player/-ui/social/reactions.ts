/**
 * the 18 reactions, the same set the server keeps (core/player/social.py),
 * so a reaction draws at once without waiting on /api/player/social. the
 * server takes the id or the emoji itself; it hands back ids.
 */

import { useQuery } from '@tanstack/react-query';

import { visiting } from '@/platform/share-visit';

import type { SocialHome, SocialReaction } from '../../-player.types';

import { socialQuery } from '../../-player.api';

export const REACTIONS: readonly SocialReaction[] = [
  { id: 'joy', codepoint: '1f602', emoji: '\u{1F602}', label: 'Funny' },
  { id: 'heart', codepoint: '2764_fe0f', emoji: '❤️', label: 'Love it' },
  { id: 'fire', codepoint: '1f525', emoji: '\u{1F525}', label: 'Fire' },
  { id: 'scream', codepoint: '1f631', emoji: '\u{1F631}', label: 'Scary' },
  { id: 'sob', codepoint: '1f62d', emoji: '\u{1F62D}', label: 'Sad' },
  { id: 'mindblown', codepoint: '1f92f', emoji: '\u{1F92F}', label: 'Mind blown' },
  { id: 'clap', codepoint: '1f44f', emoji: '\u{1F44F}', label: 'Applause' },
  { id: 'hearteyes', codepoint: '1f60d', emoji: '\u{1F60D}', label: 'Gorgeous' },
  { id: 'skull', codepoint: '1f480', emoji: '\u{1F480}', label: 'Dead' },
  { id: 'wow', codepoint: '1f62e', emoji: '\u{1F62E}', label: 'Whoa' },
  { id: 'hundred', codepoint: '1f4af', emoji: '\u{1F4AF}', label: 'Perfect' },
  { id: 'popcorn', codepoint: '1f37f', emoji: '\u{1F37F}', label: 'Popcorn' },
  { id: 'thinking', codepoint: '1f914', emoji: '\u{1F914}', label: 'Hmm' },
  { id: 'starstruck', codepoint: '1f929', emoji: '\u{1F929}', label: 'Amazing' },
  { id: 'party', codepoint: '1f973', emoji: '\u{1F973}', label: 'Celebrate' },
  { id: 'yawn', codepoint: '1f971', emoji: '\u{1F971}', label: 'Boring' },
  { id: 'heartbreak', codepoint: '1f494', emoji: '\u{1F494}', label: 'Heartbreak' },
  { id: 'sparkles', codepoint: '2728', emoji: '✨', label: 'Magic' },
];

export const QUICK: readonly string[] = REACTIONS.slice(0, 6).map((r) => r.id);

export const ATTRIBUTION = 'Animated emoji: Noto Animated Emoji by Google, CC BY 4.0';

const BY_ID = new Map(REACTIONS.map((r) => [r.id, r]));
const strip = (v: string) => v.replace(/️/g, '');
const BY_CHAR = new Map(REACTIONS.map((r) => [strip(r.emoji), r]));

/** a reaction by id or by the emoji itself; null for anything else */
export function reaction(v: string | null | undefined): SocialReaction | null {
  if (!v) return null;
  return BY_ID.get(v) ?? BY_CHAR.get(strip(v)) ?? null;
}

/** the kinds a title can be sent, reacted to and commented on as */
export const SHAREABLE = new Set([
  'movie',
  'show',
  'episode',
  'track',
  'album',
  'audiobook',
  'youtube',
  'podcast_episode',
]);

/** this profile's social side: null until known, and for the guest */
export function useSocial(): SocialHome | null {
  const q = useQuery({ ...socialQuery(), retry: false, enabled: !visiting() });
  return q.data?.enabled ? q.data : null;
}

/**
 * artwork the server will keep with a share: a path on this server or an
 * https picture. a full url back to this same server becomes its path
 */
export function shareArtwork(src: string | null | undefined): string | null {
  if (!src) return null;
  if (src.startsWith('/') && !src.startsWith('//')) return src;
  try {
    const url = new URL(src, window.location.href);
    if (url.origin === window.location.origin) return url.pathname + url.search;
    if (url.protocol === 'https:') return url.href;
  } catch {
    return null;
  }
  return null;
}

/** "1:02:05" or "4:07" */
export function moment(seconds: number): string {
  const t = Math.max(0, Math.floor(seconds));
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const sec = String(t % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}

export function ago(epoch: number): string {
  const s = Math.max(0, Date.now() / 1000 - epoch);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)}d ago`;
  return new Date(epoch * 1000).toLocaleDateString();
}
