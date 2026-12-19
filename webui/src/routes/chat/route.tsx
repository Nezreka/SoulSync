import { createFileRoute } from '@tanstack/react-router';
import { useCallback } from 'react';

import { guardPageAccess } from '@/platform/shell/route-guard';

import { ChatPage } from './-ui/chat-page';

/**
 * Chat (scrap/CHAT_REACT_PORT.md). React owns /chat: chat.js's #chat-page
 * section left index.html with the handover and the page root carries the id
 * now (style.css scopes about 100 rules to it, the phone layout among them).
 * chat.js stays loaded for its app-wide parts: nav badges, PM and mention
 * toasts, message-this-user, and the renderers and builders the page calls.
 *
 * One page for the whole app: the video sidebar hands /video-chat to
 * /chat?media=video (video-side.js gotoUnifiedChat), which keeps the shell on
 * the video side and asks video-chat's permission.
 */

export interface ChatSearch {
  media?: 'video';
  /** open this room (a link, a toast) */
  room?: string;
  /** open a DM with this user */
  pm?: string;
}

/** a Soulseek room or user name off the url: plain text, bounded */
const name = (v: unknown): string | undefined => {
  const s = typeof v === 'string' ? v.trim().slice(0, 120) : '';
  return s || undefined;
};

export const Route = createFileRoute('/chat')({
  validateSearch: (search: Record<string, unknown>): ChatSearch => {
    const out: ChatSearch = search.media === 'video' ? { media: 'video' } : {};
    const room = name(search.room);
    const pm = name(search.pm);
    if (pm) out.pm = pm;
    else if (room) out.room = room;
    return out;
  },
  beforeLoad: ({ context, search }) => {
    guardPageAccess(
      context.shell.bridge,
      'chat',
      search.media === 'video' ? '?media=video' : undefined,
    );
  },
  component: ChatRouteComponent,
});

function ChatRouteComponent() {
  const { media, room, pm } = Route.useSearch();
  const navigate = Route.useNavigate();
  // the url follows the view: replaced, never a history entry per click
  const onView = useCallback(
    (v: { room?: string; pm?: string }) => {
      void navigate({
        search: (prev) => ({ ...(prev.media ? { media: prev.media } : {}), ...v }),
        replace: true,
      });
    },
    [navigate],
  );
  return (
    <ChatPage
      search={media === 'video' ? '?media=video' : undefined}
      initial={{ room, pm }}
      onView={onView}
    />
  );
}
