/**
 * The shell bundle entry - the typed home for what used to be classic
 * scripts in webui/static. Built as a synchronous IIFE (vite.shell.config.ts
 * -> static/dist/shell.js) and loaded as a CLASSIC script tag in the same
 * slot the vanilla files occupied, because the modules ported here are
 * consumed by the remaining classic scripts and by inline onclick handlers -
 * both need the names on window before later scripts run, which a deferred
 * `type="module"` bundle cannot provide.
 *
 * Every port adds its module here and assigns its public names onto window.
 * The assignment list IS the compatibility contract - the census test pins it.
 */

import {
  initializeSettings,
  landPendingSettingsSave,
  loadSettingsData,
  openSettingsPage,
  openSourceConfig,
  probeSourceOnOpen,
  saveSettings,
  setSettingsSaveState,
  startSettingsShell,
  switchSettingsTab,
  toggleSourceCard,
  whenSettingsShow,
} from '@/features/settings/shell';

import {
  blockFromSearch,
  closeBlocklistModal,
  onBlocklistSearchInput,
  openBlocklistModal,
  switchBlocklistTab,
  unblockEntry,
} from './blocklist';
import { installBuildCheck } from './build-check';
import { refreshDiscoverInboxBadge, startDiscoverInboxBadge } from './discover-inbox-badge';
import { installFeatures } from './features';
import { askForSeekableFlac } from './flac-seek';
import { startGamesServiceStatus } from './games-service-status';
import { initGuestSignIn } from './guest-signin';
import {
  _handoffLibrarySearchToEnhancedSearch,
  _updateSidebarLibraryBreadcrumb,
  clearArtistDetailPageState,
  navigateToArtistDetail,
  playLibraryTrack,
  setLibraryArtistBreadcrumb,
} from './library-globals';
import { installManagerRest, managerCovered } from './manager-rest';
import {
  _mlmClose,
  _mlmDeleteMatch,
  _mlmLibraryDebounce,
  _mlmSaveMatch,
  _mlmSelectLibrary,
  _mlmSelectSource,
  _mlmSourceDebounce,
  openManualLibraryMatchTool,
} from './manual-library-match';
import {
  connectMyAccount,
  closeMyAccountsModal,
  disconnectMyAccount,
  openMyAccountsModal,
  openPersonalSettings,
  saveMyAccountToken,
} from './my-accounts';
import { installMyPermissions } from './my-permissions';
import { installNavBadges, reportRequestsPending } from './nav-badges';
import { initOidcOnlyAdmin, refreshOidcOnlySettingsStatus } from './oidc-only';
import { initOidcAdminStatus, initOidcSignIn } from './oidc-signin';
import './download-modal-library';
import './library-switch';
import {
  closeDownloadOriginsModal,
  deleteSelectedOriginEntries,
  removeSelectedOriginEntries,
  openDownloadOriginsModal,
  switchDownloadOriginTab,
  toggleAllOriginEntries,
  toggleOriginEntry,
  toggleOriginGroup,
} from './origin-history';
import './server-activity';
import { initPlexSignIn } from './plex-signin';
import { initProxyLink } from './proxy-link';
import { approveQuarantined } from './quarantine-approve';
import {
  closeServiceSwitchModal,
  openServiceSwitchModal,
  openServiceSwitchSettings,
  setActiveSource,
  switchServiceSwitchTab,
} from './service-switch';
import {
  bootSidebarWeather,
  getWeatherPreview,
  initSidebarWeather,
  setWeatherPreview,
  weatherPreviewPresets,
} from './sidebar-weather';
import { startSocialBadge } from './social-badge';
import { installStepUp } from './step-up';
import { closeTrackDetail, openTrackDetail } from './track-detail';
import {
  closeWatchlistHistoryModal,
  openWatchlistHistoryModal,
  toggleWatchlistHistoryRun,
} from './watchlist-history';
import { initWeatherPreviewSettings } from './weather-preview-settings';
import { whenPageReady } from './when-page-ready';

/** every name the rest of the app may reach through window. */
export const SHELL_WINDOW_EXPORTS = {
  // blocklist.js (ported aug 26)
  openBlocklistModal,
  closeBlocklistModal,
  switchBlocklistTab,
  onBlocklistSearchInput,
  blockFromSearch,
  unblockEntry,
  // origin-history.js (ported aug 26)
  openDownloadOriginsModal,
  closeDownloadOriginsModal,
  switchDownloadOriginTab,
  toggleOriginGroup,
  toggleOriginEntry,
  toggleAllOriginEntries,
  deleteSelectedOriginEntries,
  removeSelectedOriginEntries,
  // watchlist-history.js (ported aug 26)
  openWatchlistHistoryModal,
  closeWatchlistHistoryModal,
  toggleWatchlistHistoryRun,
  // my-accounts.js (ported aug 26)
  openMyAccountsModal,
  closeMyAccountsModal,
  connectMyAccount,
  saveMyAccountToken,
  disconnectMyAccount,
  // the old My Settings entry point, now the same modal
  openPersonalSettings,
  // service-switch.js (ported aug 26)
  openServiceSwitchModal,
  closeServiceSwitchModal,
  switchServiceSwitchTab,
  setActiveSource,
  openServiceSwitchSettings,
  // library-globals.js (ported aug 26; the state objects self-assign inside)
  navigateToArtistDetail,
  playLibraryTrack,
  clearArtistDetailPageState,
  _updateSidebarLibraryBreadcrumb,
  setLibraryArtistBreadcrumb,
  _handoffLibrarySearchToEnhancedSearch,
  // track-detail.js (ported aug 26)
  openTrackDetail,
  closeTrackDetail,
  approveQuarantined,
  // manual-library-match.js (ported aug 26)
  openManualLibraryMatchTool,
  _mlmClose,
  _mlmSourceDebounce,
  _mlmLibraryDebounce,
  _mlmSelectSource,
  _mlmSelectLibrary,
  _mlmSaveMatch,
  _mlmDeleteMatch,
  // server-activity.js (ported aug 26): self-assigns window.ServerActivity
  // the Discover inbox badge (sept 26)
  refreshDiscoverInboxBadge,
  // is the player lying over the manager? every poll and clock asks (dec 30)
  managerCovered,
  // the sidebar's count badges: requests waiting on you go amber (#2821)
  reportRequestsPending,
  // the sidebar weather line + particle scene (oct 6)
  initSidebarWeather,
  // re-runnable boot, called from settings.js after a location/enabled change
  bootSidebarWeather,
  // settings > advanced > developer: preview any sky in this tab
  getWeatherPreview,
  setWeatherPreview,
  weatherPreviewPresets,
  // ...whose controls the React System tab renders and wires through this
  // (the shell is its own bundle: an import would be a second weather state)
  initWeatherPreviewSettings,
  // the OIDC boxes inside Security & Access, drawn once the React System tab
  // has put them on the page (SETTINGS_PORT.md step 9c)
  initOidcAdminStatus,
  refreshOidcOnlySettingsStatus,
  // settings.js (ported nov 16, SETTINGS_PORT.md step V4b)
  initializeSettings,
  openSettingsPage,
  switchSettingsTab,
  whenSettingsShow,
  loadSettingsData,
  saveSettings,
  setSettingsSaveState,
  landPendingSettingsSave,
  probeSourceOnOpen,
  openSourceConfig,
  toggleSourceCard,
} as const;

Object.assign(window, SHELL_WINDOW_EXPORTS);
// ss:manager-covered: the player opened over the manager, or closed
installManagerRest();
// window.SoulSyncFeatures (#1909): what this profile chose to see
installFeatures();
// window.SoulSyncStepUp: confirm it's you before the big actions, then retry
installStepUp();
// once a profile is in: offer to link the auth proxy's name to it
window.addEventListener('ss:webui-profile-context-changed', () => void initProxyLink());
// a tab left open across a server update offers a reload (never forces one)
installBuildCheck();
// before anything plays: safari needs its flac in an mp4 to seek in it
askForSeekableFlac();
// window.SoulSyncPerms (#2166): what this profile may do, from the server
installMyPermissions();
// the Settings page's keyboard, and password managers kept off its fields
startSettingsShell();
startDiscoverInboxBadge();
startSocialBadge();
// sidebar counts read 18,467, not a squeezed 18467 (#2822)
installNavBadges();
initSidebarWeather();
const onReady = () => {
  startGamesServiceStatus();
  initWeatherPreviewSettings();
  void initPlexSignIn();
  void initGuestSignIn();
  void initOidcSignIn();
  initOidcAdminStatus();
  initOidcOnlyAdmin();
};
whenPageReady(onReady);
