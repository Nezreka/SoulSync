import { createFileRoute } from '@tanstack/react-router';
import { useEffect, useLayoutEffect, useState } from 'react';

import { mountSettingsHost } from '@/features/settings/host';
import { nav, navToSearch } from '@/features/settings/nav';
import { SettingsPage } from '@/features/settings/settings-page';
import { LegacyRouteController } from '@/platform/shell/route-controllers';
import { guardPageAccess } from '@/platform/shell/route-guard';
import { getShellRouteByPageId } from '@/platform/shell/route-manifest';

/**
 * Settings (SETTINGS_PORT.md step V4c). The video side's settings are this
 * page on ?media=video, handed off by video-side.js like Tools and the
 * calendar: the side stays video, and the video sections load when they hear
 * the video settings page was shown, as when the vanilla page was shared.
 */

function isReactOwned(): boolean {
  return getShellRouteByPageId('settings')?.kind === 'react';
}

export interface SettingsSearch {
  media?: 'video' | 'games';
  /** where on the page (features/settings/nav.ts): the tab, its pill, the
   *  kind of media a pill shows, and the open sheet */
  tab?: string;
  view?: string;
  kind?: string;
  open?: string;
}

const word = (value: unknown) =>
  typeof value === 'string' && /^[\w-]{1,40}$/.test(value) ? value : undefined;

export const Route = createFileRoute('/settings')({
  validateSearch: (search: Record<string, unknown>): SettingsSearch => {
    const out: SettingsSearch =
      search.media === 'video'
        ? { media: 'video' }
        : search.media === 'games'
          ? { media: 'games' }
          : {};
    for (const key of ['tab', 'view', 'kind', 'open'] as const) {
      const value = word(search[key]);
      if (value) out[key] = value;
    }
    return out;
  },
  beforeLoad: ({ context, search }) => {
    // the video side's settings ask for video-settings, as the dashboard and
    // automations do; the games side shares this page too (?media=games)
    guardPageAccess(
      context.shell.bridge,
      search.media === 'games' ? 'games' : 'settings',
      search.media === 'video' ? '?media=video' : undefined,
    );
  },
  component: SettingsRouteComponent,
});

function SettingsRouteComponent() {
  if (!isReactOwned()) return <LegacyRouteController pathname="/settings" />;
  return <SettingsRoutePage />;
}

function SettingsRoutePage() {
  // the tabs and what the shell reaches them through, before the page draws
  useState(() => mountSettingsHost());
  const search = Route.useSearch();
  const { media, tab, view, kind, open } = search;
  const navigate = Route.useNavigate();
  // Set the side attribute BEFORE reading nav.fromAddress so /settings?media=games
  // lands directly on Games pills (Connections > Games) even on a cold reload.
  useLayoutEffect(() => {
    if (media === 'games') {
      document.body.setAttribute('data-side', 'games');
      const w = window as Window & { _syncGamesNav?: (path?: string) => void };
      w._syncGamesNav?.('/settings?media=games');
    }
    nav.fromAddress({ tab, view, kind, open });
  }, [media, tab, view, kind, open]);
  // and the page moving (a tab, a pill, a sheet) is written back. a tab or a
  // pill is a new entry, so Back returns from it; the rest replaces
  useEffect(() => {
    const write = (how: 'push' | 'replace') =>
      void navigate({
        search: (prev) => ({
          ...(prev.media ? { media: prev.media } : {}),
          ...navToSearch(nav.get()),
        }),
        replace: how === 'replace',
      });
    // a bare /settings gets its tab written in
    if (!tab) write('replace');
    return nav.subscribe((_state, how) => {
      if (how !== 'address') write(how);
    });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  // each visit opens the page as init.js did (the first tab, the load), once
  // its markup is in the document
  useLayoutEffect(() => {
    // the shell bundle's (window): one copy of its state, the pending tab too
    void (window as Window & { openSettingsPage?: () => Promise<void> }).openSettingsPage?.();
    if (media === 'video') {
      document.dispatchEvent(
        new CustomEvent('soulsync:video-page-shown', { detail: 'video-settings' }),
      );
    }
  }, [media]);
  return <SettingsPage />;
}
