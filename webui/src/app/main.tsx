import '@vitejs/plugin-react/preamble';
import '@/i18n'; // initialize i18next before the first render
import { createRoot } from 'react-dom/client';

import { mountJobsActivityHost } from '@/features/activity/host';
import { installDockEqualizer } from '@/features/equalizer/dock';
import { mountFeaturePickerHost } from '@/features/feature-picker/host';
import { mountHelpHost } from '@/features/help/host';
import { mountOnboardingHost } from '@/features/onboarding/host';
import { installOneAtATime } from '@/features/playback/one-at-a-time';
import { mountAddToPlaylistHost } from '@/features/playlists/add-to-playlist';
import { mountServerActivityHost } from '@/features/server-activity/host';
import { mountSettingsHost } from '@/features/settings/host';
import { mountPersonEditorHost } from '@/features/settings/tabs/people/editor';
import { mountVideoLibraryTabHost } from '@/features/video-library/host';
import { mountVideoLibraryManagerHost } from '@/features/video-manager/host';
import { milkdrop } from '@/lib/milkdrop';
import { installDockOutput } from '@/platform/audio-output';
import { desktop } from '@/platform/desktop';
import { installErrorReporting } from '@/platform/error-reporting';
import { bindWindowWebRouter, SHELL_LIBRARY_SCOPE_CHANGED_EVENT } from '@/platform/shell/bridge';
import { ROUTER_ROOT_ID } from '@/platform/shell/route-controllers';
import {
  canSearchDownloadTask,
  openDownloadTaskSearch,
} from '@/routes/library/-ui/interactive-search-host';
import {
  dbToLinear,
  inAlbumContext,
  levelPrefsFrom,
  songLevelDb,
} from '@/routes/player/-engine/loudness';

import { createAppQueryClient } from './query-client';
import { AppRouterProvider, createAppRouter } from './router';

// Safeguard against browser translation and async unmount DOM race conditions:
// If an extension or rapid async unmount removes a DOM child before React reconciles it,
// parent.removeChild(child) throws NotFoundError, crashing the React app boundary.
if (typeof Node === 'function' && Node.prototype) {
  const originalRemoveChild = Node.prototype.removeChild;
  Node.prototype.removeChild = function <T extends Node>(child: T): T {
    if (child.parentNode !== this) {
      if (typeof console !== 'undefined' && console.warn) {
        console.warn('Cannot remove child: not a child of this node', child);
      }
      return child;
    }
    return originalRemoveChild.call(this, child) as T;
  };
  const originalInsertBefore = Node.prototype.insertBefore;
  Node.prototype.insertBefore = function <T extends Node>(
    newNode: T,
    referenceNode: Node | null,
  ): T {
    if (referenceNode && referenceNode.parentNode !== this) {
      if (typeof console !== 'undefined' && console.warn) {
        console.warn(
          'Cannot insert before: reference node is not a child of this node',
          referenceNode,
        );
      }
      return newNode;
    }
    return originalInsertBefore.call(this, newNode, referenceNode) as T;
  };
}

export async function bootstrapApp() {
  const container = document.getElementById(ROUTER_ROOT_ID);
  if (!container) return null;

  const queryClient = createAppQueryClient();
  const router = createAppRouter({ queryClient });

  bindWindowWebRouter(router);
  // #1199: another library was picked in the header. Every cached answer --
  // lists, "already in your library", download targets -- was for the old one.
  window.addEventListener(SHELL_LIBRARY_SCOPE_CHANGED_EVENT, () => {
    // the shared GET dedupe (static/fetch-dedupe.js) would replay old answers
    (
      window as { _apiGetDedupe?: { entries?: Map<string, unknown> } }
    )._apiGetDedupe?.entries?.clear();
    void queryClient.invalidateQueries();
  });
  createRoot(container).render(<AppRouterProvider router={router} queryClient={queryClient} />);
  // the desktop app's mini player asks this window to play
  if (desktop())
    void import('@/features/desktop/host').then((host) => host.installDesktop(queryClient));

  return { queryClient, router };
}

// first, so an error while the rest mounts reaches the server's log
installErrorReporting();
// before init.js's DOMContentLoaded handler, which opens it on first run
mountOnboardingHost();
// #2751: the classic pages' song searches (a failed or quarantined download's
// Search) open the one Interactive Search, in task mode.
window.openDownloadTaskInspector = (taskId, track) => void openDownloadTaskSearch(taskId, track);
// members don't get the action (retrying a task is an admin's)
window.canSearchDownloadTask = canSearchDownloadTask;
mountAddToPlaylistHost();
mountVideoLibraryTabHost();
mountVideoLibraryManagerHost();
// make soulsync yours (#1909): window.openFeaturePicker
mountFeaturePickerHost();
window.openKometaReview = async () => {
  const { openReview } = await import('@/features/kometa/review');
  openReview();
};
// Collection Studio's On server list (#2912, #2913), inside the vanilla studio
window.mountServerCollections = async (host, toast) => {
  const { mount } = await import('@/features/server-collections/server-collections');
  host.replaceChildren();
  return mount(host, toast);
};
// the mini player and /player's: one of them at a time
installOneAtATime();
// which speakers the dock player plays through (window.SoulSyncAudioOutput)
installDockOutput();
// and how loud each song: /player's rules, on the same measurements
window.SoulSyncLevelling = { dbToLinear, inAlbumContext, levelPrefsFrom, songLevelDb };
// the equalizer, the same one in both
installDockEqualizer();
// milkdrop, for the dock player's visuals
window.SoulSyncMilkdrop = milkdrop;
window.npv2SyncMilkdrop?.();
// Collection Studio's Collections page (#2942), inside the vanilla studio too
window.mountCollectionsGallery = async (host, studio) => {
  const { mount } = await import('@/features/collections-gallery/collections-gallery');
  host.replaceChildren();
  return mount(host, studio);
};
// the people & permissions sheet (#2166): window.openPersonEditor
mountPersonEditorHost();
// the Settings tabs ported to React (SETTINGS_PORT.md): window.SoulSyncSettings
mountSettingsHost();
// the server activity drawer (#2155: the shell opens it for admins only)
mountServerActivityHost();
// the Activity drawer the bell opens (#2769): window.SoulSyncJobs
mountJobsActivityHost();
// the help sheet the ? button opens (scrap/help/PLAN.md): window.SoulSyncHelp
mountHelpHost();
void bootstrapApp();
