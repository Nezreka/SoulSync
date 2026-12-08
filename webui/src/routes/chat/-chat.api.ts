import { HTTPError } from 'ky';

import { apiClient } from '@/app/api-client';

import type { RoomSendPayload } from './-chat.logic';
import type {
  ChatConversationResponse,
  ChatConversationsResponse,
  ChatHistoryResponse,
  ChatMessage,
  ChatRoomResponse,
  ChatRoomsResponse,
  ChatStatus,
} from './-chat.types';

// api/chat.py. a failure answers {error, code?}; every caller here turns it
// into a ChatFailure so the page can say what went wrong in the server's
// own words (slskd down, not in that room, admin-only sending...).

export class ChatFailure extends Error {
  status: number;
  code: string | undefined;
  constructor(message: string, status: number, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function call<T>(p: Promise<Response>, fallback: string): Promise<T> {
  try {
    const res = await p;
    return (await res.json()) as T;
  } catch (e) {
    if (e instanceof HTTPError) {
      let body: { error?: unknown; code?: unknown } = {};
      try {
        body = (await e.response.clone().json()) as typeof body;
      } catch {
        /* not json */
      }
      throw new ChatFailure(
        typeof body.error === 'string' && body.error ? body.error : fallback,
        e.response.status,
        typeof body.code === 'string' ? body.code : undefined,
      );
    }
    throw new ChatFailure(fallback, 0);
  }
}

const q = (o: Record<string, string>) => new URLSearchParams(o);

export const chatApi = {
  status: () => call<ChatStatus>(apiClient.get('chat/status'), 'Chat is unavailable right now.'),
  rooms: () => call<ChatRoomsResponse>(apiClient.get('chat/rooms'), 'Could not load rooms.'),
  room: (room: string) =>
    call<ChatRoomResponse>(
      apiClient.get('chat/room', { searchParams: q({ room }), timeout: 15_000 }),
      'Chat is unavailable right now.',
    ),
  history: (room: string, before: string, limit = 100) =>
    call<ChatHistoryResponse>(
      apiClient.get('chat/room/history', {
        searchParams: q({ room, before, limit: String(limit) }),
      }),
      'Could not load older messages.',
    ),
  search: (room: string, text: string) =>
    call<{ messages: ChatMessage[] }>(
      apiClient.get('chat/room/search', { searchParams: q({ room, q: text }) }),
      'Search failed.',
    ),
  send: (payload: RoomSendPayload) =>
    call<{ ok: boolean }>(
      apiClient.post('chat/room/message', { json: payload }),
      'Message not sent',
    ),
  react: (room: string, target: { user: string; text: string }, emoji: string) =>
    call<{ ok: boolean }>(
      apiClient.post('chat/room/react', {
        json: { target_user: target.user, target_text: target.text, e: emoji, room },
      }),
      'Reaction not sent',
    ),
  protocol: (room: string, p: { k: string; [key: string]: unknown }) =>
    call<{ ok: boolean }>(apiClient.post('chat/room/protocol', { json: { room, p } }), 'not sent'),
  conversations: () =>
    call<ChatConversationsResponse>(
      apiClient.get('chat/conversations'),
      'Could not load messages.',
    ),
  conversation: (user: string) =>
    call<ChatConversationResponse>(
      apiClient.get(`chat/conversations/${encodeURIComponent(user)}`),
      'Conversation unavailable.',
    ),
  sendPm: (user: string, message: string) =>
    call<{ ok: boolean }>(
      apiClient.post(`chat/conversations/${encodeURIComponent(user)}`, { json: { message } }),
      'Message not sent',
    ),
};

export type ChatApi = typeof chatApi;
