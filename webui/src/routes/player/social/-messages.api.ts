/**
 * messages with friends (api/social_messages.py). everything here is asked of
 * your own server: it seals and opens them, the page only ever sees the text.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

import type { PublicCard } from './-social.types';

import { withRules } from '../-lib/rules';

/** how messages stand for you. only `on` and `waits` can write */
export type MessagesState = 'on' | 'waits' | 'off' | 'no_profile' | 'no_metasync' | 'no_library';

/** on its way out. `gone`: nobody picked it up in 30 days */
export type OutState = 'waiting' | 'sent' | 'delivered' | 'read' | 'failed' | 'gone';

export interface ChatMessage {
  id: string;
  /** its place in the conversation */
  n: number;
  mine: boolean;
  /** `other`: something a newer SoulSync sent */
  kind: 'text' | 'other';
  text: string;
  /** seconds */
  at: number;
  state: OutState | null;
  why_not: string | null;
  unread?: boolean;
}

export interface Person extends Pick<
  PublicCard,
  'profile_id' | 'handle' | 'display_name' | 'avatar_data_url' | 'avatar_color'
> {
  can: 'yes' | 'off' | 'not_friends';
  why_not: string | null;
}

export interface Standing {
  state: MessagesState;
  words: string | null;
  read_receipts: boolean;
  text_max: number;
}

export interface Conversations extends Standing {
  unread: number;
  conversations: (Person & { unread: number; last: ChatMessage })[];
  friends: Person[];
}

export interface Conversation extends Standing {
  person: Person;
  messages: ChatMessage[];
  more: boolean;
  /** the same digits on both sides, as long as nobody swapped a key */
  safety_code: string;
  key_changed_at: number | null;
}

const KEY = ['player', 'social', 'messages'] as const;

export const conversationsQuery = () =>
  queryOptions({
    queryKey: [...KEY, 'all'],
    queryFn: () => readJson<Conversations>(apiClient.get('social/messages')),
    staleTime: 2_000,
    refetchInterval: 10_000,
  });

export const conversationKey = (handle: string) => [...KEY, 'with', handle];

/** the server asks MetaSync, this only asks the server */
export const conversationQuery = (handle: string) =>
  queryOptions({
    queryKey: conversationKey(handle),
    queryFn: () =>
      readJson<Conversation>(apiClient.get(`social/messages/with/${encodeURIComponent(handle)}`)),
    staleTime: 1_000,
    refetchInterval: 4_000,
    enabled: handle.length > 0,
    retry: false,
  });

export const olderMessages = (handle: string, before: number) =>
  readJson<Conversation>(
    apiClient.get(`social/messages/with/${encodeURIComponent(handle)}`, {
      searchParams: { before },
    }),
  );

/** the number at Friends. somebody without messages is asked once and left alone */
export const unreadQuery = () =>
  queryOptions({
    queryKey: [...KEY, 'unread'],
    queryFn: () =>
      readJson<{ on: boolean; unread: number }>(apiClient.get('social/messages/unread')),
    staleTime: 10_000,
    refetchInterval: (q) => (q.state.data?.on ? 30_000 : false),
    retry: false,
  });

export const sendMessage = (handle: string, text: string, id: string) =>
  withRules(() =>
    readJson<{ message: ChatMessage }>(
      apiClient.post('social/messages/send', { json: { handle, text, id }, timeout: 30_000 }),
    ),
  );

export const sendAgain = (id: string) =>
  readJson<{ message: ChatMessage }>(
    apiClient.post('social/messages/again', { json: { id }, timeout: 30_000 }),
  );

export const readUpTo = (handle: string, n: number) =>
  readJson<{ ok: boolean }>(apiClient.post('social/messages/read', { json: { handle, n } }));

export const clearConversation = (handle: string) =>
  readJson<{ cleared: number }>(apiClient.post('social/messages/clear', { json: { handle } }));

export const saveMessageSettings = (
  body: Partial<{ on: boolean; read_receipts: boolean; new_key: boolean }>,
) =>
  readJson<Standing>(apiClient.post('social/messages/settings', { json: body, timeout: 60_000 }));

/** a message's name. `randomUUID` isn't there on a plain http address */
export function newMessageId(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const hex = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');
  return hex.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, '$1-$2-$3-$4-$5');
}
