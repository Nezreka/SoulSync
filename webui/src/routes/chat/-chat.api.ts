import { HTTPError } from 'ky';

import { apiClient } from '@/app/api-client';
import { t as i18nT } from '@/i18n';
import { appURL } from '@/platform/url-base';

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

export interface ChatUserCard {
  info?: {
    description?: string;
    uploadSlots?: number;
    queueLength?: number;
    hasFreeUploadSlot?: boolean;
  };
  status?: { presence?: string; status?: string; isOnline?: boolean };
  history?: {
    downloads: number;
    success_rate?: number | null;
    total_bytes?: number;
    last_download?: string | null;
  } | null;
  note?: string;
  note_editable?: boolean;
}

export const chatApi = {
  status: () =>
    call<ChatStatus>(
      apiClient.get('chat/status'),
      i18nT('chat.api.unavailable', { defaultValue: 'Chat is unavailable right now.' }),
    ),
  rooms: () =>
    call<ChatRoomsResponse>(
      apiClient.get('chat/rooms'),
      i18nT('chat.api.roomsFailed', { defaultValue: 'Could not load rooms.' }),
    ),
  room: (room: string) =>
    call<ChatRoomResponse>(
      apiClient.get('chat/room', { searchParams: q({ room }), timeout: 15_000 }),
      i18nT('chat.api.unavailable', { defaultValue: 'Chat is unavailable right now.' }),
    ),
  history: (room: string, before: string, limit = 100) =>
    call<ChatHistoryResponse>(
      apiClient.get('chat/room/history', {
        searchParams: q({ room, before, limit: String(limit) }),
      }),
      i18nT('chat.api.historyFailed', { defaultValue: 'Could not load older messages.' }),
    ),
  search: (room: string, text: string) =>
    call<{ messages: ChatMessage[] }>(
      apiClient.get('chat/room/search', { searchParams: q({ room, q: text }) }),
      i18nT('chat.api.searchFailed', { defaultValue: 'Search failed.' }),
    ),
  send: (payload: RoomSendPayload) =>
    call<{ ok: boolean }>(
      apiClient.post('chat/room/message', { json: payload }),
      i18nT('chat.api.sendFailed', { defaultValue: 'Message not sent' }),
    ),
  react: (room: string, target: { user: string; text: string }, emoji: string) =>
    call<{ ok: boolean }>(
      apiClient.post('chat/room/react', {
        json: { target_user: target.user, target_text: target.text, e: emoji, room },
      }),
      i18nT('chat.api.reactionFailed', { defaultValue: 'Reaction not sent' }),
    ),
  protocol: (room: string, p: { k: string; [key: string]: unknown }) =>
    call<{ ok: boolean }>(
      apiClient.post('chat/room/protocol', { json: { room, p } }),
      i18nT('chat.api.protocolFailed', { defaultValue: 'not sent' }),
    ),
  conversations: () =>
    call<ChatConversationsResponse>(
      apiClient.get('chat/conversations'),
      i18nT('chat.api.conversationsFailed', { defaultValue: 'Could not load messages.' }),
    ),
  conversation: (user: string) =>
    call<ChatConversationResponse>(
      apiClient.get(`chat/conversations/${encodeURIComponent(user)}`),
      i18nT('chat.api.conversationFailed', { defaultValue: 'Conversation unavailable.' }),
    ),
  /** the user card: presence and info from slskd, our history with them, our private note */
  user: (name: string) =>
    call<ChatUserCard>(
      apiClient.get(`chat/user/${encodeURIComponent(name)}`),
      i18nT('chat.api.userInfoFailed', { defaultValue: 'No info available' }),
    ),
  saveNote: (name: string, note: string) =>
    call<{ ok: boolean }>(
      apiClient.post(`chat/user/${encodeURIComponent(name)}/note`, { json: { note } }),
      i18nT('chat.api.saveNoteFailed', { defaultValue: 'Could not save note' }),
    ),
  sendPm: (user: string, message: string) =>
    call<{ ok: boolean }>(
      apiClient.post(`chat/conversations/${encodeURIComponent(user)}`, { json: { message } }),
      i18nT('chat.api.sendFailed', { defaultValue: 'Message not sent' }),
    ),
  /** the files in our library that answer a wanted card (a direct share offer) */
  resolveShare: (body: { title: string; artist: string; album: string; type: string }) =>
    call<ResolvedShare>(
      apiClient.post('chat/wanted/resolve-share', { json: body, timeout: 30_000 }),
      i18nT('chat.api.resolveShareFailed', { defaultValue: 'Could not resolve library files' }),
    ),
  /** queue a download of files from someone's shares (an accepted offer) */
  downloadFrom: (user: string, files: { filename: string; size: number }[]) =>
    call<{ queued?: number }>(
      apiClient.post(`chat/user/${encodeURIComponent(user)}/download`, { json: { files } }),
      i18nT('chat.api.downloadFromFailed', { defaultValue: 'Could not queue shared download' }),
    ),
  /** every public Soulseek room, with what we've joined (the room browser) */
  roomsAvailable: () =>
    call<{
      rooms?: import('./-chat.side').AvailableRoom[];
      joined?: string[];
      can_manage?: boolean;
    }>(
      apiClient.get('chat/rooms/available', { timeout: 60_000 }),
      i18nT('chat.api.roomsAvailableFailed', { defaultValue: 'Room list unavailable' }),
    ),
  joinRoom: (room: string) =>
    call<{ ok?: boolean; room?: string }>(
      apiClient.post('chat/rooms/join', { json: { room } }),
      i18nT('chat.api.joinFailed', { defaultValue: 'Could not join' }),
    ),
  leaveRoom: (room: string) =>
    call<{ ok?: boolean }>(
      apiClient.post('chat/rooms/leave', { json: { room } }),
      i18nT('chat.api.leaveFailed', { defaultValue: 'Could not leave' }),
    ),
  /** a jukebox search or a pasted link: one result for a link, a few for words */
  jukeboxResolve: (q: string) =>
    call<{ results?: import('./-chat.jukebox').JbxResult[]; error?: string }>(
      apiClient.post('chat/jukebox/resolve', { json: { q }, timeout: 30_000 }),
      i18nT('chat.api.resolveNothingFound', {
        defaultValue: 'Nothing found, try a link or a different search.',
      }),
    ),
  /** auto-DJ: a search for something different that fits what the room just heard */
  jukeboxRadio: (title: string, avoid: string[]) =>
    call<{ query?: string | null; why?: string }>(
      apiClient.post('chat/jukebox/radio', { json: { title, avoid }, timeout: 30_000 }),
      i18nT('chat.api.radioNothing', { defaultValue: 'Auto-DJ found nothing' }),
    ),
  /** Watch Together: titles in OUR video library (it runs on what someone can press play on) */
  watchLibrary: (q: string) =>
    call<{ results?: import('./-chat.watch').LibraryResult[] }>(
      apiClient.get('video/watch/library', { searchParams: { q }, timeout: 20_000 }),
      i18nT('chat.api.watchLibrarySearchFailed', { defaultValue: 'Search failed, try again.' }),
    ),
  /** which of these our library has (403: a profile with no video side) */
  watchOwned: (items: Record<string, unknown>[]) =>
    call<{ owned?: Record<string, boolean>; art?: Record<string, string> }>(
      apiClient.post('video/watch/owned', { json: { items } }),
      i18nT('chat.api.ownershipFailed', { defaultValue: 'Could not check your library' }),
    ),
  /** will our copy play in this browser, and why not */
  watchPlayable: (params: URLSearchParams) =>
    call<import('./-chat.watch').PlayVerdict>(
      apiClient.get('video/watch/playable', { searchParams: params }),
      i18nT('chat.api.playableFailed', { defaultValue: 'Could not check that file' }),
    ),
  /** send a title we don't have to the video wishlist, and search now */
  watchGrab: (p: Record<string, unknown>) =>
    call<{ success?: boolean; error?: string }>(
      apiClient.post('video/watch/grab', { json: p }),
      i18nT('chat.api.grabFailed', { defaultValue: 'Grab failed. Is the video side set up?' }),
    ),
  /** the arcade's play-money bank on this machine */
  arcadeBank: () =>
    call<{ balance: number; allowance?: number }>(
      apiClient.get('chat/arcade/bank'),
      i18nT('chat.api.bankUnavailable', { defaultValue: 'The bank did not answer' }),
    ),
  arcadeBankDelta: (delta: number) =>
    call<{ balance: number }>(
      apiClient.post('chat/arcade/bank', { json: { delta } }),
      i18nT('chat.api.bankRefused', { defaultValue: 'The bank said no' }),
    ),
  /** metadata search for a Wanted card (the app's enhanced search; one source, or all) */
  metaSearch: (query: string, source: string) =>
    call<Record<string, unknown>>(
      apiClient.post('enhanced-search', {
        json: source && source !== 'auto' ? { query, source } : { query },
        timeout: 30_000,
      }),
      i18nT('chat.api.metaSearchFailed', { defaultValue: 'Search failed' }),
    ),
  /** the cog's settings (server-wide; saving is admin only) */
  settings: () =>
    call<import('./-chat.settings').ChatSettingsBody>(
      apiClient.get('chat/settings'),
      i18nT('chat.api.settingsLoadFailed', { defaultValue: 'Could not load chat settings' }),
    ),
  saveSettings: (body: Record<string, unknown>) =>
    call<{ ok?: boolean; room?: string; badge?: string }>(
      apiClient.post('chat/settings', { json: body }),
      i18nT('chat.api.settingsSaveFailed', { defaultValue: 'Settings not saved' }),
    ),
  /** someone's shared folders (the browse drawer) */
  shares: (user: string) =>
    call<{ directories?: { name: string; file_count: number }[] }>(
      apiClient.get(`chat/user/${encodeURIComponent(user)}/shares`, { timeout: 60_000 }),
      i18nT('chat.api.browseFailed', { defaultValue: 'Could not browse' }),
    ),
  /** the files in one of someone's shared folders */
  shareFolder: (user: string, dir: string) =>
    call<{ files?: { filename: string; size?: number }[] }>(
      apiClient.get(`chat/user/${encodeURIComponent(user)}/shares/files`, {
        searchParams: q({ dir }),
        timeout: 30_000,
      }),
      i18nT('chat.api.shareFolderFailed', { defaultValue: 'Could not list that folder' }),
    ),
};

export interface ResolvedShare {
  found?: boolean;
  title?: string;
  artist?: string;
  type?: string;
  year?: string;
  image_url?: string;
  artist_image_url?: string;
  track_count?: number;
  total_size?: number;
  directory?: string;
  tracks?: { filename?: string; size?: number; bitrate?: number; title?: string }[];
}

export interface ChatUploaded {
  ok: true;
  url: string;
  name: string;
  size: number;
  mime: string;
}

/**
 * a file to filepost.dev through the server. XHR, not fetch: the bar needs
 * upload progress, which fetch can't report.
 */
export function uploadChatFile(
  file: File,
  onProgress: (pct: number) => void,
): Promise<ChatUploaded> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', appURL('/api/chat/files/upload'), true);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      let body: Partial<ChatUploaded> & { error?: string } = {};
      try {
        body = JSON.parse(xhr.responseText) as typeof body;
      } catch {
        reject(
          new ChatFailure(
            i18nT('chat.api.uploadNoAnswer', {
              defaultValue: "The server's answer couldn't be read",
            }),
            xhr.status,
          ),
        );
        return;
      }
      if (xhr.status >= 200 && xhr.status < 300 && body.ok && body.url) {
        resolve(body as ChatUploaded);
      } else {
        reject(
          new ChatFailure(
            body.error ||
              i18nT('chat.api.uploadFailed', {
                defaultValue: 'Upload failed ({{status}})',
                status: xhr.status,
              }),
            xhr.status,
          ),
        );
      }
    };
    xhr.onerror = () =>
      reject(
        new ChatFailure(
          i18nT('chat.api.uploadNetworkError', { defaultValue: 'Upload network error' }),
          0,
        ),
      );
    const fd = new FormData();
    fd.append('file', file, file.name);
    xhr.send(fd);
  });
}

export const chatMediaApi = {
  gifs: (text: string) =>
    call<{ gifs: { url: string; preview: string }[] }>(
      apiClient.get('chat/gifs', { searchParams: q({ q: text }) }),
      i18nT('chat.api.gifSearchFailed', { defaultValue: 'GIF search unavailable' }),
    ),
  upload: uploadChatFile,
  /** your tracks with a file on disk, to share one */
  librarySearch: (text: string) =>
    call<{ tracks: { id: number | string; title: string; artist?: string; size?: number }[] }>(
      apiClient.get('chat/files/library-search', { searchParams: q({ q: text }) }),
      i18nT('chat.api.librarySearchFailed', { defaultValue: 'Library search failed' }),
    ),
  /** a library track to filepost.dev (the server reads the file) */
  uploadTrack: (trackId: number | string) =>
    call<ChatUploaded>(
      apiClient.post('chat/files/upload', { json: { track_id: trackId } }),
      i18nT('chat.api.mediaUploadFailed', { defaultValue: 'Upload failed' }),
    ),
  /** your Overlay Studio templates, to share one into the room */
  overlayTemplates: () =>
    call<{
      templates?: { id: number | string; name?: string; layer_count?: number; kind?: string }[];
    }>(
      apiClient.get('video/overlays/templates'),
      i18nT('chat.api.overlayTemplatesFailed', { defaultValue: 'Could not load your templates' }),
    ),
  /** one template with its definition (the list row is only a summary) */
  overlayTemplate: (id: number | string) =>
    call<{ name?: string; definition?: { layers?: unknown[] } }>(
      apiClient.get(`video/overlays/templates/${encodeURIComponent(String(id))}`),
      i18nT('chat.api.overlayTemplateFailed', { defaultValue: 'Could not read that template' }),
    ),
  /** save a shared file into the library's staging folder */
  importFile: (url: string, name: string, mime: string) =>
    call<{ ok: boolean; auto_import?: boolean }>(
      apiClient.post('chat/files/import', { json: { url, name, mime } }),
      i18nT('chat.api.importFailed', { defaultValue: 'Could not save that file' }),
    ),
};

export interface ChatLinkPreview {
  url: string;
  title?: string;
  description?: string;
  image?: string;
  site_name?: string;
  domain?: string;
  theme_color?: string;
  frameable?: boolean;
}

/** a link's title, blurb and picture, fetched by the server (it guards private addresses) */
export async function fetchLinkPreview(url: string): Promise<ChatLinkPreview | null> {
  try {
    const body = await call<{ ok?: boolean; preview?: ChatLinkPreview } & ChatLinkPreview>(
      apiClient.get('chat/link-preview', { searchParams: q({ url }) }),
      i18nT('chat.api.previewFailed', { defaultValue: 'Preview unavailable' }),
    );
    if (body.ok === false) return null;
    const p = body.preview ?? body;
    return p && p.url && (p.title || p.description) ? p : null;
  } catch {
    return null;
  }
}

export type ChatApi = typeof chatApi;
export type ChatMediaApi = typeof chatMediaApi;
