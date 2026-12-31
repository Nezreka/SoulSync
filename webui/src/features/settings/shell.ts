/**
 * The Settings page's own behaviour (SETTINGS_PORT.md step V4b): what was left
 * of settings.js once every tab was React. Opening the page (load, the first
 * tab), the tab switch, the search, the save status button and its save, the
 * keyboard on the section headers, / for the search, the password managers
 * kept off the credential fields, the masked secrets, and the Sources helpers
 * other pages call.
 *
 * The markup is still index.html's until the route is React (step V4c), so
 * this works on it exactly as settings.js did. It is in the shell bundle
 * (src/shell/index.ts SHELL_WINDOW_EXPORTS), a classic script that loads
 * before init.js, so its functions are on window as settings.js's were, for
 * init.js, the inline handlers and the pages that call them. It imports
 * nothing from the tabs (they are the deferred main bundle's): it reaches
 * them through window.SoulSyncSettings, as settings.js did.
 */

import { t as i18nT } from '@/i18n';

// rest: nothing changed or saved yet this visit (#2187)
// blocked: something is held back until its field is fixed (a naming
// template that would not work is not saved; a MusicBrainz address holds
// every save)
type SaveState = 'rest' | 'idle' | 'pending' | 'saving' | 'saved' | 'error' | 'blocked';

/** what is held back: the words (the host knows where the field is) */
interface Blocker {
  message: string;
}

interface Shell {
  _settingsPayload?: unknown;
  _settingsLoadFailed?: boolean;
  _suppressSettingsAutoSave?: boolean;
  _settingsAutosaveOff?: boolean;
  SoulSyncSettings?: {
    hydrate: (settings: unknown) => void;
    show: (tab: string) => void;
    flush: () => Promise<boolean>;
    musicbrainzError: () => string | null;
    /** how many changed settings wait to be saved */
    pendingCount?: () => number;
    /** what is held back right now */
    blockers?: () => Blocker[];
    /** go to the field the first of them is about */
    showBlocker?: () => void;
    /** what the server said when the last save failed */
    lastError?: () => string | null;
  };
  openSourceModal?: (id: string) => void;
  checkQobuzAuthStatus?: () => unknown;
  showToast?: (message: string, type: string, tag?: string) => void;
  showLoadingOverlay?: (message: string) => void;
  hideLoadingOverlay?: () => void;
  _forceServiceStatusRefresh?: () => void;
}
/** core.js's API.settings (a script const, not on window) */
const SETTINGS_URL = '/api/settings';
const shell = () => window as unknown as Shell & Record<string, unknown>;
/** showToast, with the tag only where the page passed one */
const toast = (message: string, type: string, tag?: string) =>
  tag === undefined ? shell().showToast?.(message, type) : shell().showToast?.(message, type, tag);

// ── the save status button (#1909) ──

// settings save themselves. the old Save Settings button and an "auto-saved"
// toast after every keystroke told two stories; the button is now the one
// quiet status, and still saves right away when clicked (the video side
// hangs its own saves on that click). at rest, before anything changed or
// saved, the music side shows nothing: "all changes saved" on a page that
// was only opened read as a notice from nowhere (#2187)
export const SETTINGS_SAVE_LABELS: Record<SaveState, string> = {
  get rest() {
    return i18nT('settings.page.shell.saveAllSaved', { defaultValue: 'All changes saved' });
  },
  get idle() {
    return i18nT('settings.page.shell.saveAllSaved', { defaultValue: 'All changes saved' });
  },
  get pending() {
    return i18nT('settings.page.shell.savePending', { defaultValue: 'Save now' });
  },
  get saving() {
    return i18nT('settings.page.shell.saveSaving', { defaultValue: 'Saving…' });
  },
  get saved() {
    return i18nT('settings.page.shell.saveSaved', { defaultValue: 'Saved' });
  },
  get error() {
    return i18nT('settings.page.shell.saveError', { defaultValue: 'Retry save' });
  },
  get blocked() {
    return i18nT('settings.page.shell.saveBlocked', { defaultValue: 'Something to fix' });
  },
};
let savedTimer: ReturnType<typeof setTimeout> | null = null;

export function setSettingsSaveState(state: SaveState) {
  const btn = document.getElementById('save-settings');
  if (!btn || !SETTINGS_SAVE_LABELS[state]) return;
  if (savedTimer) {
    clearTimeout(savedTimer);
    savedTimer = null;
  }
  btn.dataset.state = state;
  // the words sit in the button's last span (the first may hold its icon)
  const spans = btn.querySelectorAll(':scope > span');
  const label = spans[spans.length - 1] ?? null;
  const manual = shell()._settingsAutosaveOff === true;
  const host = shell().SoulSyncSettings;
  const count = host?.pendingCount?.() ?? 0;
  const blockers = state === 'blocked' ? (host?.blockers?.() ?? []) : [];
  // what holds the save, or what the server said when it failed
  const note =
    state === 'blocked'
      ? (blockers[0]?.message ?? '')
      : state === 'error'
        ? (host?.lastError?.() ?? '')
        : '';
  let words = SETTINGS_SAVE_LABELS[state];
  if (state === 'pending') {
    // how many, when the store can say (#1909 said only "Save now")
    words =
      count > 0
        ? i18nT('settings.page.shell.saveNChanges', {
            count,
            defaultValue_one: 'Save {{count}} change',
            defaultValue_other: 'Save {{count}} changes',
          })
        : manual
          ? i18nT('settings.page.shell.saveChanges', { defaultValue: 'Save changes' })
          : words;
  } else if (state === 'blocked' && blockers.length) {
    words = i18nT('settings.page.shell.blockersToFix', {
      count: blockers.length,
      defaultValue_one: '{{count}} thing to fix',
      defaultValue_other: '{{count}} things to fix',
    });
  }
  if (label) label.textContent = words;
  // the page's note under the button and its phone bar follow this
  window.dispatchEvent(
    new CustomEvent('ss:settings-save-state', { detail: { state, count, note } }),
  );
  if (state === 'blocked')
    btn.title = note
      ? `${note} ${i18nT('settings.page.shell.blockedClickToGo', {
          defaultValue: 'Click to go to it.',
        })}`
      : '';
  else if (manual)
    btn.title =
      state === 'pending'
        ? i18nT('settings.page.shell.autosaveOffHint', {
            defaultValue: 'Autosave is off. Click to save your changes.',
          })
        : '';
  else
    btn.title =
      state === 'rest' || state === 'idle' || state === 'saved'
        ? i18nT('settings.page.shell.saveAsYouGoHint', {
            defaultValue: 'Settings save as you go. Click to save again now.',
          })
        : '';
  if (state === 'saved') savedTimer = setTimeout(() => setSettingsSaveState('idle'), 2000);
}

// ── the save ──

/**
 * The save button's save, and the one the pages' own code asks for. Every
 * control is React and saves through the store; this still refuses while
 * the settings never loaded or the MusicBrainz address would not work,
 * says what a naming template held back (only that key waits), still posts the page's
 * sections that have nothing left in them (the server re-reads its services
 * on a settings save), and flushes the store.
 */
export async function saveSettings(quiet = false): Promise<void> {
  // #879: the form is showing defaults, not the user's config
  if (shell()._settingsLoadFailed) {
    if (!quiet)
      toast(
        i18nT('settings.page.shell.toastDidNotLoad', {
          defaultValue:
            "Settings didn't load — reload the page before saving (your config is untouched)",
        }),
        'error',
      );
    return;
  }
  const host = shell().SoulSyncSettings;
  // the MusicBrainz server fields (Connections) refuse the save while they
  // would not work
  const mbErr = host?.musicbrainzError?.();
  if (mbErr) {
    // the save status says so, and a click goes to the field
    setSettingsSaveState('blocked');
    if (!quiet) {
      toast(mbErr, 'error');
      host?.showBlocker?.();
    }
    return;
  }
  // a naming template that would not work no longer holds the save back:
  // the store keeps only that key waiting, and the status says so below

  // what saveSettings still posted once every control was React: the
  // sections with nothing left in them
  const settings = {
    soulseek: {},
    tidal_download: {},
    hifi_download: {},
    soundcloud_download: {},
    library: {},
    playlists: {},
    m3u_export: {},
  };

  try {
    if (!quiet)
      shell().showLoadingOverlay?.(
        i18nT('settings.page.shell.savingSettings', { defaultValue: 'Saving settings...' }),
      );
    setSettingsSaveState('saving');
    const response = await fetch(SETTINGS_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(settings),
    });
    const result = (await response.json()) as { success?: boolean; error?: string };
    // the React tabs hold their own values and save only what changed: the
    // save button reaches them here, and so do their changes with autosave
    // switched off
    let reactSaved = true;
    try {
      if (host) reactSaved = await host.flush();
    } catch (error) {
      console.error('Error saving React settings tabs:', error);
      reactSaved = false;
    }
    if (result.success && !reactSaved) {
      setSettingsSaveState('error');
      toast(
        i18nT('settings.page.shell.toastPartialFail', {
          defaultValue: 'Some settings failed to save',
        }),
        'error',
        'set-services',
      );
    } else if (result.success) {
      // everything else saved; a template that would not work did not
      const held = host?.blockers?.() ?? [];
      if (held.length) {
        setSettingsSaveState('blocked');
        if (!quiet) {
          toast(held[0].message, 'error');
          host?.showBlocker?.();
        }
      } else setSettingsSaveState('saved');
      shell()._forceServiceStatusRefresh?.();
    } else {
      setSettingsSaveState('error');
      toast(
        i18nT('settings.page.shell.toastSaveFailedWith', {
          defaultValue: 'Failed to save settings: {{error}}',
          error: String(result.error),
        }),
        'error',
        'set-services',
      );
    }
  } catch (error) {
    console.error('Error saving settings:', error);
    setSettingsSaveState('error');
    toast(
      i18nT('settings.page.shell.toastSaveFailed', { defaultValue: 'Failed to save settings' }),
      'error',
      'set-services',
    );
  } finally {
    if (!quiet) shell().hideLoadingOverlay?.();
  }
}

/** a modal closing lands an edit still waiting on the autosave: every
 *  control is React and its store lands its own, so nothing waits here */
export function landPendingSettingsSave() {
  // (settings.js held a page-wide autosave timer; no field starts it now)
}

// ── the load ──

// Mirrors ConfigManager.REDACTED_SENTINEL: configured secrets come back as
// this placeholder (rendered as dots in a password input)
export const REDACTED_SECRET_SENTINEL = '__redacted_unchanged__';

/** a password field outside the React tabs (another page's) clears the mask
 *  on focus and puts it back when left untouched, so a save round-trips it
 *  and the real secret is kept. a React field does this itself (SecretInput) */
export function wireRedactedSecrets(root: ParentNode = document) {
  for (const el of root.querySelectorAll<HTMLInputElement>('input[type="password"]')) {
    if (el.dataset.redactWired === '1') continue;
    if (el.closest('[data-stg-react]') && !el.closest('.src-config-panel:not([data-react-panel])'))
      continue;
    if (el.closest('.api-service-frame[data-react-panel]')) continue;
    el.dataset.redactWired = '1';
    el.addEventListener('focus', () => {
      if (el.value === REDACTED_SECRET_SENTINEL) {
        el.value = '';
        el.dataset.wasRedacted = '1';
      }
    });
    el.addEventListener('blur', () => {
      if (el.dataset.wasRedacted === '1' && el.value === '') {
        el.value = REDACTED_SECRET_SENTINEL;
        el.dataset.wasRedacted = '';
      }
    });
    // real typing is a real change or clear: blur won't mask it again
    el.addEventListener('input', () => {
      el.dataset.wasRedacted = '';
    });
  }
}

export async function loadSettingsData(): Promise<void> {
  try {
    const response = await fetch(SETTINGS_URL);
    const settings = (await response.json()) as Record<string, unknown> | null;
    // #879: a failed GET returns an error body, not settings. Saving from a
    // form filled with it would wipe the config: block saves until a good load
    if (!response.ok || !settings || typeof settings !== 'object' || settings.error) {
      shell()._settingsLoadFailed = true;
      const reason =
        typeof settings?.error === 'string' && settings.error
          ? settings.error
          : i18nT('settings.page.shell.loadFailedUnexpected', {
              defaultValue: 'unexpected response',
            });
      throw new Error(
        i18nT('settings.page.shell.loadFailedHttp', {
          defaultValue: 'settings load failed (HTTP {{status}}): {{error}}',
          status: response.status,
          error: reason,
        }),
      );
    }
    shell()._settingsLoadFailed = false;
    window.dispatchEvent(new CustomEvent('ss:settings-load', { detail: { failed: false } }));
    shell()._settingsPayload = settings;
    shell().SoulSyncSettings?.hydrate(settings);

    // autosave, on unless switched off. the form was just reloaded, so an
    // unsaved mark left over from a manual-save visit is stale, and nothing
    // was saved in it
    const appearance = settings.ui_appearance as { settings_autosave?: boolean } | undefined;
    shell()._settingsAutosaveOff = !(appearance?.settings_autosave !== false);
    if (document.getElementById('save-settings')?.dataset.state === 'pending')
      setSettingsSaveState('rest');

    // dev mode: the Hydrabase page's link, and the dashboard's orb and the
    // System tab follow the event
    try {
      const devResponse = await fetch('/api/dev-mode');
      const devData = (await devResponse.json()) as { enabled?: boolean };
      if (devData.enabled) {
        window.dispatchEvent(new CustomEvent('ss:dev-mode', { detail: { enabled: true } }));
        const nav = document.getElementById('hydrabase-nav');
        if (nav) nav.style.display = '';
      }
    } catch (error) {
      console.error('Error checking dev mode:', error);
    }

    // secrets arrive masked (#832 follow-up)
    wireRedactedSecrets();
  } catch (error) {
    console.error('Error loading settings:', error);
    // #879: a failed load blocks saves until the next good one
    shell()._settingsLoadFailed = true;
    // the page says so where the settings would be, with a way to try again
    window.dispatchEvent(
      new CustomEvent('ss:settings-load', {
        detail: { failed: true, message: error instanceof Error ? error.message : '' },
      }),
    );
    toast(
      i18nT('settings.page.shell.toastLoadFailed', {
        defaultValue:
          'Failed to load settings — reload the page before saving (your saved config is untouched)',
      }),
      'error',
    );
  }
}

// ── opening the page ──

/** password managers re-scan the whole (large) page on every change when
 *  they take its API key fields for logins: tell them to skip them */
export function markCredentialFieldsNoAutofill(root: ParentNode = document) {
  for (const el of root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(
    'input, textarea',
  )) {
    if (el.dataset.bwignore !== undefined) continue; // already tagged
    el.setAttribute('data-bwignore', ''); // Bitwarden
    el.setAttribute('data-1p-ignore', ''); // 1Password
    el.setAttribute('data-lpignore', 'true'); // LastPass
    if (!el.getAttribute('autocomplete')) el.setAttribute('autocomplete', 'off');
  }
}

/** the page, each time it is opened: the password managers kept off its
 *  fields. (the save button is the page's own, settings-page.tsx; every
 *  control is React and saves through its store: the page's own autosave
 *  listened to no field any more but the search box, where each letter typed
 *  queued a whole save. it is gone, SETTINGS_PORT.md step V4b) */
export function initializeSettings() {
  const page = document.getElementById('settings-page');
  if (page) markCredentialFieldsNoAutofill(page);
}

/** a tab asked for while the page is not on screen (a caller navigates to
 *  Settings, then switches tab after a moment): the page opens on it */
let pendingTab: string | null = null;

/** what opening Settings does each visit, as init.js did for the vanilla
 *  page: the autosave held off while the form fills, the first tab, the load */
export async function openSettingsPage() {
  const w = shell();
  w._suppressSettingsAutoSave = true;
  try {
    initializeSettings();
    // the address says which tab (nav.ts); a tab asked for before the page
    // was on screen outranks it
    if (pendingTab) {
      const tab = pendingTab;
      pendingTab = null;
      switchSettingsTab(tab);
    }
    await loadSettingsData();
    (w.loadBlacklistCount as (() => void) | undefined)?.();
  } finally {
    w._suppressSettingsAutoSave = false;
  }
}

// ── the tabs ──

export const TAB_TITLES: Record<string, { title: string; sub: string }> = {
  connections: {
    get title() {
      return i18nT('settings.page.shell.tabConnectionsTitle', { defaultValue: 'Connections' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabConnectionsSub', {
        defaultValue: 'Media servers, accounts, MetaSync and notifications',
      });
    },
  },
  downloads: {
    get title() {
      return i18nT('settings.page.shell.tabDownloadsTitle', { defaultValue: 'Downloads' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabDownloadsSub', {
        defaultValue: 'Where downloads come from, in what order, and what gets skipped',
      });
    },
  },
  quality: {
    get title() {
      return i18nT('settings.page.shell.tabQualityTitle', { defaultValue: 'Quality' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabQualitySub', {
        defaultValue: 'Audio and video formats, release profiles and ladders',
      });
    },
  },
  library: {
    get title() {
      return i18nT('settings.page.shell.tabLibraryTitle', { defaultValue: 'Library' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabLibrarySub', {
        defaultValue:
          'Where your files live, how they are named and tagged, and what happens on import',
      });
    },
  },
  discovery: {
    get title() {
      return i18nT('settings.page.shell.tabDiscoveryTitle', { defaultValue: 'Discovery' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabDiscoverySub', {
        defaultValue: 'Playlists, listening stats, recommendations and import lists',
      });
    },
  },
  people: {
    get title() {
      return i18nT('settings.page.shell.tabPeopleTitle', { defaultValue: 'People' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabPeopleSub', {
        defaultValue: 'Who uses SoulSync here, templates, the global policy and invites',
      });
    },
  },
  devices: {
    get title() {
      return i18nT('settings.page.shell.tabDevicesTitle', { defaultValue: 'Devices' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabDevicesSub', {
        defaultValue:
          'Pair music apps, the addresses they use and whether outside can reach this server',
      });
    },
  },
  plugins: {
    get title() {
      return i18nT('settings.page.shell.tabPluginsTitle', { defaultValue: 'Plugins' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabPluginsSub', {
        defaultValue: 'Small programs people make that add to SoulSync',
      });
    },
  },
  appearance: {
    get title() {
      return i18nT('settings.page.shell.tabAppearanceTitle', { defaultValue: 'Appearance' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabAppearanceSub', {
        defaultValue: 'Accent color, effects and the sidebar weather',
      });
    },
  },
  advanced: {
    get title() {
      return i18nT('settings.page.shell.tabSystemTitle', { defaultValue: 'System' });
    },
    get sub() {
      return i18nT('settings.page.shell.tabSystemSub', {
        defaultValue: 'Security, the database, caches, the API, developer tools and logs',
      });
    },
  },
};

/**
 * Open a Settings tab. The page owns where it is (nav.ts, through the host):
 * this hands the key over, old keys included ('sources' is Downloads >
 * Sources now, 'logs' is System > Logs). Asked for while the page is not on
 * screen, the page opens on it.
 */
export function switchSettingsTab(tab: string) {
  const host = shell().SoulSyncSettings;
  if (!document.getElementById('settings-page') || !host) {
    pendingTab = tab;
    return;
  }
  try {
    host.show(tab);
  } catch (error) {
    console.error('settings tab switch failed', error);
  }
}

/**
 * run something on the Settings page once it's there. it's a file of its own:
 * a caller that navigated here can't tell how long that takes.
 */
export function whenSettingsShow(run: () => void): void {
  let tries = 0;
  const look = () => {
    tries += 1;
    if (document.getElementById('settings-page') && shell().SoulSyncSettings) run();
    else if (tries < 200) setTimeout(look, 50);
  };
  setTimeout(look, 50);
}

// ── the Sources helpers other pages and the chain call ──

/** the src id → the config panel that belongs to it */
export const SOURCE_CONFIG_ID_BY_SRC: Record<string, string> = {
  soulseek: 'soulseek-settings-container',
  youtube: 'youtube-settings-container',
  tidal: 'tidal-download-settings-container',
  qobuz: 'qobuz-settings-container',
  hifi: 'hifi-download-settings-container',
  deezer_dl: 'deezer-download-settings-container',
  lidarr: 'lidarr-download-settings-container',
  soundcloud: 'soundcloud-download-settings-container',
  torrent: 'torrent-client-settings-container',
  usenet: 'usenet-client-settings-container',
  prowlarr: 'prowlarr-settings-container',
};

/** a source's live check, run when its modal opens (best-effort) */
const SOURCE_OPEN_PROBE: Record<string, () => unknown> = {
  // the Connections tab's (connections.ts), on window from the settings host
  qobuz: () => shell().checkQobuzAuthStatus?.(),
};
export function probeSourceOnOpen(srcId: string) {
  const probe = SOURCE_OPEN_PROBE[srcId];
  if (!probe) return;
  try {
    void probe();
  } catch {
    // the modal still opens
  }
}

/** a source's panel, by its container id: its tile's modal */
export function openSourceConfig(containerId: string) {
  const srcId = Object.keys(SOURCE_CONFIG_ID_BY_SRC).find(
    (k) => SOURCE_CONFIG_ID_BY_SRC[k] === containerId,
  );
  if (srcId) shell().openSourceModal?.(srcId);
}

/** kept so an older cached page cannot throw: tiles replaced the row cards */
export function toggleSourceCard(header: HTMLElement | null) {
  if (header && header.dataset) shell().openSourceModal?.(header.dataset.sourceId || '');
}

// ── keyboard ──

/** the section headers are role="button": Enter and Space toggle them, and
 *  aria-expanded follows; / goes to the search */
function wireKeyboard() {
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return;
    const header = (e.target as Element | null)?.closest?.<HTMLElement>(
      '#settings-page .settings-section-header[role="button"]',
    );
    if (!header) return;
    e.preventDefault(); // Space would scroll the page
    header.click(); // its own toggle: one behaviour, not two
  });
  document.addEventListener('click', (e) => {
    const header = (e.target as Element | null)?.closest?.<HTMLElement>(
      '#settings-page .settings-section-header[role="button"]',
    );
    if (!header) return;
    // after the header's own handler, so it reports the state it ended in
    requestAnimationFrame(() =>
      header.setAttribute(
        'aria-expanded',
        header.classList.contains('collapsed') ? 'false' : 'true',
      ),
    );
  });
  document.addEventListener('keydown', onSettingsSearchKey);
}

function typingIn(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el || !el.tagName) return false;
  return (
    el.tagName === 'INPUT' ||
    el.tagName === 'TEXTAREA' ||
    el.tagName === 'SELECT' ||
    el.isContentEditable
  );
}

/** on screen and taking clicks: not hidden, not display:none, not faded out
 *  with its clicks off (the track detail overlay at rest) */
function showing(el: HTMLElement): boolean {
  for (let node: HTMLElement | null = el; node; node = node.parentElement) {
    if (node.hidden) return false;
    const style = getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
  }
  return getComputedStyle(el).pointerEvents !== 'none';
}

/** `/` on the Settings page goes to its search. Ctrl/Cmd K is the help
 *  palette's everywhere, Settings included (features/help/host.tsx), and the
 *  palette finds settings too. */
export function onSettingsSearchKey(e: KeyboardEvent) {
  if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
  if (typingIn(e.target)) return;
  const page = document.getElementById('settings-page');
  const input = document.getElementById('stg-search-input') as HTMLInputElement | null;
  if (!page || !input || !page.offsetParent) return;
  // a modal on top (a service or source sheet) keeps its own keys. The
  // closed sheets stay in the page with aria-modal, hidden, so only one that
  // is showing counts
  if ([...document.querySelectorAll<HTMLElement>('[aria-modal="true"]')].some(showing)) return;
  e.preventDefault();
  input.focus();
  input.select();
}

// ── at load ──

/** what settings.js did as it loaded: the keyboard, and the password
 *  managers kept off every page's fields */
export function startSettingsShell() {
  if (document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', () => markCredentialFieldsNoAutofill());
  else markCredentialFieldsNoAutofill();
  wireKeyboard();
}
