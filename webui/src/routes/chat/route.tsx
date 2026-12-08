import { createFileRoute } from '@tanstack/react-router';

import { LegacyRouteController } from '@/platform/shell/route-controllers';
import { guardPageAccess } from '@/platform/shell/route-guard';
import { getShellRouteByPageId } from '@/platform/shell/route-manifest';

import { ChatPage } from './-ui/chat-page';

/**
 * Chat. The React page is built and tested but not live yet: the manifest
 * still says legacy, so /chat keeps opening chat.js's page. The jukebox,
 * arcade, watch together, polls, pins, file and card shares, uploads, GIFs,
 * user cards and the settings cog are still only on chat.js (see
 * scrap/CHAT_REACT_PORT.md); the manifest flips to 'react' once they're
 * here too, following the library route's handover pattern.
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
