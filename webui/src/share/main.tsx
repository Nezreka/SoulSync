/**
 * a one-time share link's page (/share/<token>, api/share_links.py): the
 * player for someone with no account, and nothing else of SoulSync.
 *
 * its own entry on purpose. it doesn't load the app, its routes or its pages,
 * so there is nothing here to click through to. it is a visitor from the first
 * line (platform/share-visit.ts), which keeps the player from asking for
 * anything the link doesn't cover; the server holds it to that in any case.
 */
import '@vitejs/plugin-react/preamble';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router';
import { createRoot } from 'react-dom/client';

import { startShareVisit } from '@/platform/share-visit';

import { SharePage } from './share-page';

startShareVisit({ key: '', pictures: '' });

const token = decodeURIComponent(window.location.pathname.split('/').filter(Boolean).pop() ?? '');

// parts of the player ask where they are; here they are always on this page
const router = createRouter({
  routeTree: createRootRoute({ component: () => <SharePage token={token} /> }),
  history: createMemoryHistory(),
});
const queries = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
});

createRoot(document.getElementById('share-root')!).render(
  <QueryClientProvider client={queries}>
    <RouterProvider router={router as never} />
  </QueryClientProvider>,
);
