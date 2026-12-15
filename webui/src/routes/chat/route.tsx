import { createFileRoute } from '@tanstack/react-router';

import { LegacyRouteController } from '@/platform/shell/route-controllers';
import { guardPageAccess } from '@/platform/shell/route-guard';
import { getShellRouteByPageId } from '@/platform/shell/route-manifest';

import { ChatPage } from './-ui/chat-page';

/**
 * Chat. Every part of chat.js's page is ported (scrap/CHAT_REACT_PORT.md),
 * but the manifest still says legacy, so /chat keeps opening chat.js's page.
 * The handover is one step, not one word: chat.js's #chat-page section has
 * to leave index.html so the React root can take that id (about 100 rules in
 * style.css are scoped to it, the phone layout among them), and chat.js has
 * to start cleanly without its page markup (it keeps its app-wide parts:
 * mention toasts, unread badges, messageUser, renderRich). Then 'react'.
 */
function isReactOwned(): boolean {
  return getShellRouteByPageId('chat')?.kind === 'react';
}

export const Route = createFileRoute('/chat')({
  beforeLoad: ({ context }) => {
    // while chat.js owns the page, /chat behaves exactly as the catch-all
    // route did (no React-side guard: chat.js gates itself)
    if (isReactOwned()) guardPageAccess(context.shell.bridge, 'chat');
  },
  component: ChatRouteComponent,
});

function ChatRouteComponent() {
  if (!isReactOwned()) return <LegacyRouteController pathname="/chat" />;
  return <ChatPage />;
}
