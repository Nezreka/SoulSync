import { createFileRoute } from '@tanstack/react-router';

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
}

export const Route = createFileRoute('/chat')({
  validateSearch: (search: Record<string, unknown>): ChatSearch =>
    search.media === 'video' ? { media: 'video' } : {},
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
  const { media } = Route.useSearch();
  return <ChatPage search={media === 'video' ? '?media=video' : undefined} />;
}
