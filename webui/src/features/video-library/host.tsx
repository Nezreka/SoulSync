/**
 * mounts the library tab into the vanilla video detail page. video-detail.js
 * calls window.VideoLibraryTab.mount(el, {kind, id}) for the island under the
 * hero and mountEpisodes(el, props) for a show's season, and unmount(el) when
 * the page moves on; a second mount on the same element re-renders in place.
 */

import { type QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type ReactNode, Suspense, lazy } from 'react';
import { createRoot, type Root } from 'react-dom/client';

import type { PageSlots } from './library-tab';
import type { EpisodeListProps, TitleKind } from './types';

import { createAppQueryClient } from '../../app/query-client';
import { type PageCommand, sendCommand } from './library-store';

export interface VideoLibraryTabApi {
  mount: (
    el: HTMLElement,
    opts: {
      kind: TitleKind | 'channel';
      id: number | string;
      /** a channel's name, for its folder and its settings */
      title?: string;
      heroSlot?: HTMLElement | null;
      slots?: PageSlots | null;
    },
  ) => void;
  unmount: (el: HTMLElement) => void;
  /** a show's season, its bar and its episodes; call again to re-render */
  mountEpisodes: (el: HTMLElement, props: EpisodeListProps) => void;
  /** the page's More menu opens one of the island's dialogs */
  open: (what: PageCommand) => void;
}

declare global {
  interface Window {
    VideoLibraryTab?: VideoLibraryTabApi;
  }
}

const ChannelLibrary = lazy(() =>
  import('./channel-library').then((m) => ({ default: m.ChannelLibrary })),
);
const EpisodeList = lazy(() => import('./episode-list').then((m) => ({ default: m.EpisodeList })));
const LibraryTab = lazy(() => import('./library-tab').then((m) => ({ default: m.LibraryTab })));

const roots = new WeakMap<HTMLElement, Root>();

// these islands mount outside the app's router, so they don't get its query
// client: a hook that reads one (the AI subtitles dialog) threw and React
// unmounted the file cards (#2363). one client shared by every island here
let islandQueryClient: QueryClient | null = null;
function withQueries(node: ReactNode) {
  islandQueryClient ??= createAppQueryClient();
  return (
    <QueryClientProvider client={islandQueryClient}>
      <Suspense fallback={null}>{node}</Suspense>
    </QueryClientProvider>
  );
}

export const videoLibraryTab: VideoLibraryTabApi = {
  mountEpisodes(el, props) {
    if (!el || !props?.season || !Number.isFinite(Number(props.show?.id))) return;
    let root = roots.get(el);
    if (!root) {
      root = createRoot(el);
      roots.set(el, root);
    }
    // no key: the same root follows the page from season to season, and an
    // opened episode stays open through a re-render
    root.render(withQueries(<EpisodeList {...props} />));
  },
  open(what) {
    sendCommand(what);
  },
  mount(el, { kind, id, title, heroSlot, slots }) {
    if (!el) return;
    if (kind === 'channel') {
      if (!id) return;
      let root = roots.get(el);
      if (!root) {
        root = createRoot(el);
        roots.set(el, root);
      }
      root.render(
        withQueries(
          <ChannelLibrary
            key={`channel:${id}`}
            channelId={String(id)}
            title={title ?? ''}
            slots={slots ?? null}
          />,
        ),
      );
      return;
    }
    if ((kind !== 'movie' && kind !== 'show') || !Number.isFinite(Number(id))) return;
    let root = roots.get(el);
    if (!root) {
      root = createRoot(el);
      roots.set(el, root);
    }
    root.render(
      withQueries(
        <LibraryTab
          key={`${kind}:${id}`}
          kind={kind}
          id={Number(id)}
          heroSlot={heroSlot ?? null}
          slots={slots ?? null}
        />,
      ),
    );
  },
  unmount(el) {
    const root = roots.get(el);
    if (!root) return;
    root.unmount();
    roots.delete(el);
  },
};

export function mountVideoLibraryTabHost(): void {
  if (typeof window === 'undefined') return;
  window.VideoLibraryTab = videoLibraryTab;
  // the page may have asked before this module loaded (main.tsx is deferred)
  document.dispatchEvent(new CustomEvent('soulsync:video-library-tab-ready'));
}
