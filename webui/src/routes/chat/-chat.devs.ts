// who wears a dev tag in chat (chat.js's developer identification, moved here
// with its page code): one lead dev, the creator, plus contributors who
// earned a plain dev tag. slskd usernames, lowercase.

import { t as i18nT } from '@/i18n';

export const LEAD_DEV = 'boulderbadgedad';
export const CHAT_DEVS: readonly string[] = ['ezra9'];

export function isLeadDev(name: string | null | undefined): boolean {
  return !!name && String(name).toLowerCase() === LEAD_DEV;
}

/** any dev, lead included */
export function isDev(name: string | null | undefined): boolean {
  if (!name) return false;
  return isLeadDev(name) || CHAT_DEVS.includes(String(name).toLowerCase());
}

export function devTitle(name: string): string {
  return isLeadDev(name)
    ? i18nT('chat.devs.creatorTitle', { defaultValue: 'SoulSync Creator & Lead Developer' })
    : i18nT('chat.devs.developerTitle', { defaultValue: 'SoulSync Developer' });
}

export interface MemberBuckets {
  leads: string[];
  devs: string[];
  you: string[];
  fr: string[];
  apps: string[];
  rest: string[];
}

/**
 * the member list's groups, in chat.js's order: the lead dev, other devs,
 * you, friends, SoulSync clients, then everyone on another client. someone
 * who never spoke counts as SoulSync until they show otherwise
 */
export function bucketMembers(
  names: readonly string[],
  o: { self: string; friends: ReadonlySet<string>; vanilla: ReadonlySet<string> },
): MemberBuckets {
  const b: MemberBuckets = { leads: [], devs: [], you: [], fr: [], apps: [], rest: [] };
  for (const n of names) {
    if (isLeadDev(n)) b.leads.push(n);
    else if (isDev(n)) b.devs.push(n);
    else if (o.self && n === o.self) b.you.push(n);
    else if (o.friends.has(n)) b.fr.push(n);
    else if (!o.vanilla.has(n)) b.apps.push(n);
    else b.rest.push(n);
  }
  return b;
}
