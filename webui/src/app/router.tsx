import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { createRouter, type RouterHistory } from '@tanstack/react-router';
import { RouterProvider } from '@tanstack/react-router';
import { useEffect } from 'react';

import { useTranslation } from '@/i18n';
import { reportBrowserError } from '@/platform/error-reporting';
import { getShellBridge } from '@/platform/shell/bridge';
import { noteNavigation, resetNavigationHistory } from '@/platform/shell/last-navigation';
import { LibrarySearchHost } from '@/routes/library/-ui/interactive-search-host';
import { UseFileHost } from '@/routes/library/-ui/use-file-host';
import { routeTree } from '@/routeTree.gen';

import { isMissingFile } from './other-pages';
import { createAppQueryClient } from './query-client';

export interface AppRouterContext {
  queryClient: QueryClient;
  platform: {
    getShellBridge: typeof getShellBridge;
  };
}

export function createAppRouter(
  options: {
    history?: RouterHistory;
    queryClient?: QueryClient;
    context?: Partial<AppRouterContext>;
  } = {},
) {
  const queryClient = options.queryClient ?? createAppQueryClient();
  const context: AppRouterContext = {
    ...options.context,
    queryClient,
    platform: {
      getShellBridge,
      ...options.context?.platform,
    },
  };

  const router = createRouter({
    routeTree,
    basepath:
      document.querySelector<HTMLMetaElement>('meta[name="soulsync-url-base"]')?.content || '/',
    history: options.history,
    context,
    defaultPreload: 'intent',
    defaultPreloadStaleTime: 0,
    /**
     * Restoring scroll is right for the long list pages — go back to the
     * library and you are where you left off. It reads wrong on artist detail:
     * the similar-artist bubbles are at the very bottom, so the position it
     * saves is the footer, and going back drops you there instead of at the
     * artist you just returned to.
     *
     * Returning false makes the router leave scroll ALONE for that route (it
     * bails before both the restore and the scroll-to-top), so the page can own
     * it with no race between the two.
     */
    scrollRestoration: ({ location }) => !location.pathname.startsWith('/artist-detail'),
    defaultErrorComponent: DefaultErrorComponent,
    defaultNotFoundComponent: DefaultNotFoundComponent,
  });
  // the artist page's back button labels itself with where you came from
  resetNavigationHistory();
  let navigationLocation = router.latestLocation;
  // onBeforeLoad, not onBeforeNavigate: TanStack keeps the last redirect in its
  // store and skips onBeforeNavigate while it is there, so after the library's
  // first header redirect no navigation was noted until a reload
  router.subscribe('onBeforeLoad', (event) => {
    // TanStack can omit fromLocation while the previous route is resolving,
    // or still report the older resolved page during a quick follow-up hop.
    // The last target seen here is the page the user visibly clicked on.
    noteNavigation(navigationLocation, event.toLocation);
    navigationLocation = event.toLocation;
  });
  return router;
}

export function AppRouterProvider({
  router,
  queryClient,
}: {
  router: ReturnType<typeof createAppRouter>;
  queryClient: QueryClient;
}) {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
      <LibrarySearchHost />
      <UseFileHost />
    </QueryClientProvider>
  );
}

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}

/**
 * What a page shows when it throws.
 *
 * It used to say "Something went wrong. Please refresh." and nothing else.
 * The console is muted by default (see the ?debug=1 notice in index.html), so
 * a user reporting this had literally nothing to send and we had nothing to
 * act on. The router hands us the error; show it, and make it one click to
 * copy.
 */
export function DefaultErrorComponent({ error }: { error?: unknown }) {
  const { t } = useTranslation();
  const missing = isMissingFile(error);
  const detail = missing ? '' : errorReport(error);
  // the server's log gets it too, so the admin's Problems list shows it
  useEffect(() => {
    if (error != null && !missing) reportBrowserError('react', error);
  }, [error, missing]);
  // nothing broke: this tab is older than the server, or the server is away
  if (missing)
    return (
      <div role="alert" className="app-error-boundary">
        <h2>
          {t('shellWindows.router.loadFailedTitle', {
            defaultValue: "This page couldn't be loaded",
          })}
        </h2>
        <p>
          {t('shellWindows.router.loadFailedBody', {
            defaultValue:
              "SoulSync was updated since this tab was opened, or it can't be reached right now. Reload to go on.",
          })}
        </p>
        <div className="app-error-boundary__actions">
          <button
            type="button"
            className="btn btn--sm btn--primary"
            onClick={() => window.location.reload()}
          >
            {t('shellWindows.router.reload', { defaultValue: 'Reload' })}
          </button>
        </div>
      </div>
    );
  return (
    <div role="alert" className="app-error-boundary">
      <h2>{t('shellWindows.router.errorTitle', { defaultValue: 'Something went wrong' })}</h2>
      <p>
        {t('shellWindows.router.errorBody', {
          defaultValue: 'This page failed to render. The rest of SoulSync still works.',
        })}
      </p>
      {detail ? (
        <>
          <pre className="app-error-boundary__detail">{detail}</pre>
          <div className="app-error-boundary__actions">
            <button
              type="button"
              className="btn btn--sm btn--secondary"
              onClick={() => void navigator.clipboard?.writeText(detail)}
            >
              {t('shellWindows.router.copyError', { defaultValue: 'Copy error' })}
            </button>
            <button
              type="button"
              className="btn btn--sm btn--primary"
              onClick={() => window.location.reload()}
            >
              {t('shellWindows.router.reload', { defaultValue: 'Reload' })}
            </button>
          </div>
          <p className="app-error-boundary__hint">
            {t('shellWindows.router.errorHint', {
              defaultValue: 'Please include this text in a bug report.',
            })}
          </p>
        </>
      ) : (
        <p>
          {t('shellWindows.router.refreshHint', {
            defaultValue: 'Please refresh the page and try again.',
          })}
        </p>
      )}
    </div>
  );
}

/** The message plus a trimmed stack, or null when there is nothing to show. */
export function errorReport(error: unknown, maxStackLines = 12): string | null {
  if (error == null) return null;
  if (error instanceof Error) {
    const stack = (error.stack ?? '').split('\n').slice(0, maxStackLines).join('\n');
    // A stack usually repeats the message on its first line; don't print twice.
    return stack.includes(error.message) ? stack : `${error.message}\n${stack}`.trim();
  }
  if (typeof error === 'string') return error;
  try {
    return JSON.stringify(error, null, 2);
  } catch {
    return String(error);
  }
}

export function DefaultNotFoundComponent() {
  const { t } = useTranslation();
  return (
    <div role="status">
      <h2>{t('shellWindows.router.notFoundTitle', { defaultValue: 'Page not found' })}</h2>
      <p>
        {t('shellWindows.router.notFoundBody', {
          defaultValue: 'The requested page could not be found.',
        })}
      </p>
    </div>
  );
}
