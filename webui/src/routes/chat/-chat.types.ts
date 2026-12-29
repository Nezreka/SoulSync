// the shapes /api/chat/* hands the page (api/chat.py). every field is
// remote data from other Soulseek users: render it as text, never as html.

export interface ChatReaction {
  e: string;
  n: number;
  users?: string[];
}

export interface ChatReplyRef {
  u: string;
  x?: string;
}

export interface ChatMessage {
  username?: string;
  user?: string;
  timestamp?: string;
  message?: string;
  /** sent in the SoulSync envelope (absent: another Soulseek client) */
  rich?: boolean;
  self?: boolean;
  direction?: string;
  /** virtual channel slug (absent or unknown: #general) */
  chan?: string;
  /** thread: parent message key, and the name carried with it */
  th?: string;
  tn?: string;
  reply?: ChatReplyRef;
  reactions?: ChatReaction[];
  /** an edit carrier: the key of the sender's own message it replaces */
  ed?: string;
  badge?: string;
  av?: number;
  /** a shared file's card: name, size, mime, caption (url is the text) */
  file?: { n?: string; s?: number; m?: string; url?: string; textLead?: string };
  np?: unknown;
  want?: unknown;
  overlay?: unknown;
  /** client only: our own message on its way (shown at once) */
  _pending?: boolean;
  /** client only: the send failed; the text stays so it can be sent again */
  _failed?: string;
  /** client only: a stable id for a pending message */
  _cid?: string;
  /** client only: an edit carrier whose target isn't loaded, or past the cap */
  _editOrphan?: boolean;
}

export interface ChatStatus {
  connected?: boolean;
  configured: boolean;
  room: string;
  can_send: boolean;
  is_admin: boolean;
  username: string;
  /** our own preset avatar (0 = none) and flair, as saved on the server */
  avatar?: number;
  badge?: string;
  error?: string;
  code?: string;
}

export interface ChatRoomRef {
  name: string;
  home?: boolean;
}

export interface ChatRoomsResponse {
  home?: string;
  rooms: ChatRoomRef[];
  can_manage?: boolean;
}

export interface ChatProtocolEvent {
  username: string;
  timestamp?: string;
  p: { k: string; [key: string]: unknown };
}

export interface ChatRoomResponse {
  room: string;
  joined: boolean;
  messages: ChatMessage[];
  users: unknown[];
  can_send: boolean;
  protocol?: ChatProtocolEvent[];
}

export interface ChatHistoryResponse {
  messages: ChatMessage[];
  done: boolean;
}

export interface ChatConversation {
  username: string;
  hasUnAcknowledgedMessages?: boolean;
  unAcknowledgedMessageCount?: number;
  lastMessage?: ChatMessage | null;
  [key: string]: unknown;
}

export interface ChatConversationsResponse {
  conversations: ChatConversation[];
  can_send?: boolean;
}

export interface ChatConversationResponse {
  username: string;
  messages: ChatMessage[];
  can_send: boolean;
}

export interface ChatChannel {
  slug: string;
  name: string;
}

export interface ChatChannelCategory {
  cat: string;
  items: ChatChannel[];
}

export interface ChatThread {
  id: string;
  name: string;
  count: number;
  last: string;
}

export type ChatView = { kind: 'room'; room: string } | { kind: 'pm'; user: string };
