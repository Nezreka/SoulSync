/**
 * Games-side Service Status: the sidebar's rows (data-games-only in
 * index.html) and the window behind them. The games side has its own sources:
 * IGDB and ScreenScraper for what a game is, the game host that runs it, and
 * the order downloads are tried in. All shown here and changed in Settings,
 * like the media server and the chain on the other two sides (#1301).
 *
 * /api/games/service-status reads what's saved and on disk, so asking every
 * minute costs nothing. Only the bolt really asks IGDB and ScreenScraper.
 */

import { t as i18nT } from '@/i18n';

import { toast } from './html';
import { managerRests, whenManagerIsBack } from './manager-rest';
import { _ssDownloadInfo, ssChain } from './service-switch';

type Tab = 'metadata' | 'host' | 'download';

/** the game host or the remote play bridge: is it here, is it this version's */
interface InPlace {
  installed: boolean;
  outdated: boolean;
  can_install: boolean;
}

export interface GamesServiceStatus {
  metadata: { igdb: boolean; screenscraper: boolean };
  host: InPlace;
  bridge: InPlace;
  download: Array<{ id: string; ready: boolean | null }>;
}

const MINUTE = 60_000;

const TABS: Array<{ id: Tab; name: string; emoji: string }> = [
  {
    id: 'metadata',
    get name() {
      return i18nT('shellWindows.gamesStatus.tab.metadata', { defaultValue: 'Metadata' });
    },
    emoji: '🎮',
  },
  {
    id: 'host',
    get name() {
      return i18nT('shellWindows.gamesStatus.tab.host', { defaultValue: 'Game host' });
    },
    emoji: '🕹️',
  },
  {
    id: 'download',
    get name() {
      return i18nT('shellWindows.gamesStatus.tab.download', { defaultValue: 'Downloads' });
    },
    emoji: '⬇️',
  },
];

/** where each tab's button lands in Settings */
const SETTINGS: Record<Tab, string> = {
  metadata: '/settings?tab=connections&view=games',
  host: '/settings?tab=library&view=emulation',
  download: '/settings?tab=downloads&view=sources&kind=games',
};

let tab: Tab = 'metadata';
let status: GamesServiceStatus | null = null;

const updateReady = (part: InPlace) => part.installed && part.outdated && part.can_install;

/** a sidebar row: green, amber (works, but an update waits) or red */
export function gamesServiceRows(
  s: GamesServiceStatus,
): Record<Tab, { dot: 'connected' | 'fallback' | 'disconnected'; name: string }> {
  const { igdb, screenscraper } = s.metadata;
  const missing = igdb
    ? 'ScreenScraper'
    : screenscraper
      ? 'IGDB'
      : i18nT('shellWindows.gamesStatus.gameInfo', { defaultValue: 'Game info' });
  const order = s.download.map((d) => _ssDownloadInfo(d.id).name).join(' → ');
  return {
    metadata:
      igdb && screenscraper
        ? { dot: 'connected', name: 'IGDB / ScreenScraper' }
        : {
            dot: 'disconnected',
            name: i18nT('shellWindows.gamesStatus.notSetUp', {
              defaultValue: '{{missing}} not set up',
              missing,
            }),
          },
    host: !s.host.installed
      ? {
          dot: 'disconnected',
          name: i18nT('shellWindows.gamesStatus.noGameHost', { defaultValue: 'No game host' }),
        }
      : updateReady(s.host)
        ? {
            dot: 'fallback',
            name: i18nT('shellWindows.gamesStatus.gameHostUpdate', {
              defaultValue: 'Game host: update',
            }),
          }
        : updateReady(s.bridge)
          ? {
              dot: 'fallback',
              name: i18nT('shellWindows.gamesStatus.remotePlayUpdate', {
                defaultValue: 'Remote play: update',
              }),
            }
          : {
              dot: 'connected',
              name: i18nT('shellWindows.gamesStatus.gameHost', { defaultValue: 'Game host' }),
            },
    // a source whose setup can't be told is no reason for a red light
    download: {
      dot: s.download.some((d) => d.ready !== false) ? 'connected' : 'disconnected',
      name:
        order ||
        i18nT('shellWindows.gamesStatus.noDownloadSource', {
          defaultValue: 'No download source',
        }),
    },
  };
}

/** the same in two words, for the window's tabs */
function inShort(s: GamesServiceStatus): Record<Tab, string> {
  const rows = gamesServiceRows(s);
  const first = s.download[0] && _ssDownloadInfo(s.download[0].id).name;
  return {
    metadata:
      rows.metadata.dot === 'connected'
        ? i18nT('shellWindows.gamesStatus.setUp', { defaultValue: 'Set up' })
        : i18nT('shellWindows.gamesStatus.notSetUpShort', { defaultValue: 'Not set up' }),
    host: {
      connected: i18nT('shellWindows.gamesStatus.ready', { defaultValue: 'Ready' }),
      fallback: i18nT('shellWindows.gamesStatus.updateReady', { defaultValue: 'Update ready' }),
      disconnected: i18nT('shellWindows.gamesStatus.notInstalled', {
        defaultValue: 'Not installed',
      }),
    }[rows.host.dot],
    download: !first
      ? i18nT('shellWindows.gamesStatus.noneYet', { defaultValue: 'None yet' })
      : s.download.length > 1
        ? i18nT('shellWindows.gamesStatus.firstSource', {
            defaultValue: '{{name}} first',
            name: first,
          })
        : first,
  };
}

function section(): HTMLElement | null {
  return document.querySelector<HTMLElement>('.status-section[data-games-only]');
}

function paint(s: GamesServiceStatus): void {
  const rows = gamesServiceRows(s);
  for (const id of Object.keys(rows) as Tab[]) {
    const row = section()?.querySelector<HTMLElement>(`[data-games-service="${id}"]`);
    if (!row) continue;
    row.querySelector('.status-dot')!.className = `status-dot ${rows[id].dot}`;
    row.querySelector('.status-name')!.textContent = rows[id].name;
    row.dataset.statusReady = 'true';
  }
}

async function read(): Promise<GamesServiceStatus | null> {
  try {
    const res = await fetch('/api/games/service-status', {
      headers: { Accept: 'application/json' },
    });
    return res.ok ? ((await res.json()) as GamesServiceStatus) : null;
  } catch {
    return null;
  }
}

/** the section is the admin's (#2155) and the games side's: nobody else asks */
async function refresh(): Promise<void> {
  if (document.body.dataset.side !== 'games' || managerRests()) return;
  if (window.getCurrentProfileContext?.()?.isAdmin === false) return;
  const s = await read();
  if (!s) return;
  status = s;
  paint(s);
}

/** the bolt: one real request to each of the two */
async function test(): Promise<void> {
  window.showLoadingOverlay?.(
    i18nT('shellWindows.gamesStatus.testing', {
      defaultValue: 'Testing IGDB and ScreenScraper...',
    }),
  );
  const failed = i18nT('shellWindows.gamesStatus.testFailed', {
    defaultValue: 'Connection test failed',
  });
  try {
    const res = await fetch('/api/games/service-status/test', { method: 'POST' });
    const said = (await res.json()) as { success?: boolean; message?: string; error?: string };
    toast(said.message || said.error || failed, said.success ? 'success' : 'error');
  } catch {
    toast(failed, 'error');
  } finally {
    window.hideLoadingOverlay?.();
  }
}

// ── the window ──

const fact = (name: string, words: string) => `
        <div class="ss-fact"><span class="ss-fact-k">${name}</span><span class="ss-fact-v">${words}</span></div>`;

const light = (on: boolean, words: string) =>
  `<span class="ss-dot ss-dot--${on ? 'ok' : 'bad'}"></span>${words}`;

function inPlace(name: string, part: InPlace, needed: boolean): string {
  if (updateReady(part))
    return fact(
      name,
      `<span class="ss-chip ss-chip--warn">${i18nT('shellWindows.gamesStatus.updateReady', {
        defaultValue: 'Update ready',
      })}</span>`,
    );
  if (part.installed)
    return fact(
      name,
      light(true, i18nT('shellWindows.gamesStatus.ready', { defaultValue: 'Ready' })),
    );
  const notInstalled = i18nT('shellWindows.gamesStatus.notInstalled', {
    defaultValue: 'Not installed',
  });
  return fact(name, needed ? light(false, notInstalled) : notInstalled);
}

function panel(s: GamesServiceStatus): string {
  if (tab === 'metadata') {
    const account = (name: string, on: boolean) =>
      fact(
        name,
        light(
          on,
          on
            ? i18nT('shellWindows.gamesStatus.setUp', { defaultValue: 'Set up' })
            : i18nT('shellWindows.gamesStatus.notSetUpYet', { defaultValue: 'Not set up yet' }),
        ),
      );
    return `<div class="ss-facts">${account('IGDB', s.metadata.igdb)}${account('ScreenScraper', s.metadata.screenscraper)}</div>${foot(
      i18nT('shellWindows.gamesStatus.metadataNote', {
        defaultValue:
          'Names and details come from IGDB, box art and screenshots from ScreenScraper. The games side needs both.',
      }),
    )}`;
  }
  if (tab === 'host') {
    return `<div class="ss-facts">${inPlace(
      i18nT('shellWindows.gamesStatus.gameHost', { defaultValue: 'Game host' }),
      s.host,
      true,
    )}${inPlace(
      i18nT('shellWindows.gamesStatus.remotePlayBridge', { defaultValue: 'Remote play bridge' }),
      s.bridge,
      false,
    )}</div>${foot(
      i18nT('shellWindows.gamesStatus.hostNote', {
        defaultValue:
          'The game host runs your games on this server. The bridge streams a PlayStation or a PC.',
      }),
    )}`;
  }
  const several = s.download.length > 1;
  return (
    (s.download.length
      ? `<div class="ss-section-title">${
          several
            ? i18nT('shellWindows.gamesStatus.downloadChain', { defaultValue: 'Download chain' })
            : i18nT('shellWindows.gamesStatus.downloadSource', {
                defaultValue: 'Download source',
              })
        }</div>${ssChain(s.download)}`
      : `<div class="ss-empty">${i18nT('shellWindows.gamesStatus.noDownloadSourceYet', {
          defaultValue: 'No download source set yet.',
        })}</div>`) +
    foot(
      several
        ? i18nT('shellWindows.gamesStatus.chainNote', {
            defaultValue: 'Tried top to bottom until one has the game.',
          })
        : i18nT('shellWindows.gamesStatus.sourceNote', {
            defaultValue: 'Pick where games come from, and in what order.',
          }),
    )
  );
}

const foot = (note: string) => `
        <div class="ss-foot">
            <p class="ss-foot-note">${note}</p>
            <button class="ss-cta" data-go>${i18nT('shellWindows.gamesStatus.changeInSettings', {
              defaultValue: 'Change in Settings',
            })}<span class="ss-cta-arrow" aria-hidden="true">&rarr;</span></button>
        </div>`;

function render(): void {
  const overlay = document.getElementById('games-sources-overlay');
  if (!overlay) return;
  const now = status && inShort(status);
  overlay.querySelector('.ss-rail')!.innerHTML = TABS.map(
    (t) => `
            <button class="ss-tab${t.id === tab ? ' active' : ''}" data-tab="${t.id}">
                <span class="ss-tab-disc"><span class="ss-tab-emoji">${t.emoji}</span></span>
                <span class="ss-tab-text"><span class="ss-tab-cat">${t.name}</span><span class="ss-tab-cur">${now ? now[t.id] : '…'}</span></span>
            </button>`,
  ).join('');
  overlay.querySelector('.ss-panel')!.innerHTML = status
    ? panel(status)
    : `<div class="ss-empty">${i18nT('shellWindows.gamesStatus.loading', {
        defaultValue: 'Loading…',
      })}</div>`;
}

function close(): void {
  document.getElementById('games-sources-overlay')?.remove();
  document.removeEventListener('keydown', onKey);
}

function onKey(e: KeyboardEvent): void {
  if (e.key === 'Escape') close();
}

async function openSettings(): Promise<void> {
  close();
  const href = SETTINGS[tab];
  if (await window.SoulSyncWebRouter?.navigateToHref(href)) return;
  window.location.assign(href);
}

async function open(at: Tab): Promise<void> {
  close();
  tab = at;
  const overlay = document.createElement('div');
  overlay.id = 'games-sources-overlay';
  overlay.className = 'modal-overlay ss-overlay';
  const title = i18nT('shellWindows.gamesStatus.title', { defaultValue: 'Games Sources' });
  overlay.innerHTML = `
            <div class="ss-modal ss-in" role="dialog" aria-modal="true" aria-label="${title}" tabindex="-1">
                <div class="ss-topbar">
                    <div class="ss-topbar-icon"><img src="/static/trans2.png" alt="SoulSync" class="ss-topbar-logo"></div>
                    <div class="ss-topbar-titles">
                        <h3 class="ss-topbar-title">${title}</h3>
                        <div class="ss-topbar-sub">${i18nT('shellWindows.gamesStatus.sub', {
                          defaultValue:
                            'What the games side uses for game info, playing, and downloads',
                        })}</div>
                    </div>
                    <button class="ss-icon-btn ss-icon-btn--close" title="${i18nT(
                      'shellWindows.gamesStatus.close',
                      { defaultValue: 'Close' },
                    )}" data-close>&times;</button>
                </div>
                <div class="ss-body"><div class="ss-rail"></div><div class="ss-panel"></div></div>
            </div>`;
  overlay.addEventListener('click', (e) => {
    const at = e.target as HTMLElement;
    const picked = at.closest<HTMLElement>('[data-tab]');
    if (at === overlay || at.closest('[data-close]')) close();
    else if (at.closest('[data-go]')) void openSettings();
    else if (picked) {
      tab = picked.dataset.tab as Tab;
      render();
    }
  });
  document.body.appendChild(overlay);
  document.addEventListener('keydown', onKey);
  overlay.querySelector<HTMLElement>('.ss-modal')!.focus();
  render();
  const s = await read();
  if (s) {
    status = s;
    paint(s);
    render();
  } else if (!status) {
    const box = document.querySelector('#games-sources-overlay .ss-panel');
    if (box)
      box.innerHTML = `<div class="ss-empty">${i18nT('shellWindows.gamesStatus.loadFailed', {
        defaultValue: "Couldn't load the games status.",
      })}</div>`;
  }
}

export function startGamesServiceStatus(): void {
  const el = section();
  if (!el) return;
  const rowOf = (target: EventTarget | null) =>
    (target as HTMLElement).closest<HTMLElement>('[data-games-service]')?.dataset.gamesService;
  el.addEventListener('click', (e) => {
    if ((e.target as HTMLElement).closest('[data-games-test]')) void test();
    else void open((rowOf(e.target) as Tab) || 'metadata');
  });
  el.addEventListener('keydown', (e) => {
    if (e.target !== el || (e.key !== 'Enter' && e.key !== ' ')) return;
    e.preventDefault();
    void open('metadata');
  });
  // at once when the side is opened or the tab comes back, then once a minute
  new MutationObserver(() => void refresh()).observe(document.body, {
    attributes: true,
    attributeFilter: ['data-side'],
  });
  document.addEventListener('visibilitychange', () => void refresh());
  whenManagerIsBack(() => void refresh());
  window.setInterval(() => void refresh(), MINUTE);
  void refresh();
}
