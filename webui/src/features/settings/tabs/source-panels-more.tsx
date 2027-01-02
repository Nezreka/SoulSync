/**
 * The last four source panels: YouTube with its yt-dlp updater, Prowlarr, the
 * torrent client and the usenet client, on the settings parts (see
 * source-panels.tsx). Same ids, keys and save rules as before.
 *
 * The torrent and usenet panels each have a "For music" and a "For video"
 * group: the video side's seeding goals with their per-indexer rows, and what
 * happens to a usenet job once imported, are keys of the video downloads
 * config (video-source-blocks.tsx).
 *
 * The torrent and usenet clients are tested by the sheet's own Test (the same
 * request their Test Connection buttons sent); their connection light follows
 * what that test said.
 */

import { type ReactNode, useEffect, useState, useSyncExternalStore } from 'react';

import { dateLocale, t as i18nT, useTranslation } from '@/i18n';

import type { SettingsTabProps } from '../host';
import type { SettingsStore } from '../settings-store';

import {
  ActionRow,
  Btn,
  Card,
  FieldNote,
  Item,
  Items,
  More,
  Note,
  Pre,
  Row,
  Say,
  SecretField,
  Select,
  SheetField,
  SheetGroup,
  StatusWords,
  Switch,
  Tag,
  TextArea,
  TextField,
  type Tone,
  Value,
  itemClass,
} from '../ui';
import {
  type DownloadRoutingStore,
  downloadRoutingStore,
  findIndexerConflicts,
  formatIndexerIds,
  librariesUsingIndexer,
  parseIndexerIds,
  useDownloadRouting,
} from './downloads/download-routing-store';
import { useDraft } from './parts';
import {
  CHECKING,
  DraftNumber,
  Panel,
  SourceCooldown,
  type Status,
  json,
  secretNote,
  text,
  toast,
  useOnOpen,
  useSettings,
} from './source-panels';
import { type SourcesModel, sourcesModel } from './sources-model';
import { SEED_MODES, SEED_MORE, USENET_REMOVE } from './video-source-blocks';

type ShellTools = Window & { saveSettings?: () => Promise<void> };

/** the vanilla page saved first, so the server tests what is on screen */
async function saveFirst() {
  await (window as ShellTools).saveSettings?.();
}

/** the connection light of the *arr-style panels: kept by id for anything
 *  that reads it; the sheet's head says the same thing in words */
type Dot = 'unknown' | 'connected' | 'error';
const DOT_TITLE: Record<Dot, string> = {
  get unknown() {
    return i18nT('settings.common.sourcePanelsMore.status.notTested', {
      defaultValue: 'Not tested',
    });
  },
  get connected() {
    return i18nT('settings.common.sourcePanelsMore.status.connected', {
      defaultValue: 'Connected',
    });
  },
  get error() {
    return i18nT('settings.common.sourcePanelsMore.status.failed', {
      defaultValue: 'Connection failed',
    });
  },
};
function StatusDot({ id, dot }: { id: string; dot: Dot }) {
  return (
    <span
      className={`ind-status-dot ind-status-dot-${dot}`}
      id={id}
      title={DOT_TITLE[dot]}
      hidden
    />
  );
}

/** the light from the sources model: what the sheet's Test last said */
function useModelDot(model: SourcesModel, id: string): Dot {
  const state = useSyncExternalStore(model.subscribe, () => model.getState().status[id]);
  return state === 'ok' || state === 'warn' ? 'connected' : state === 'fail' ? 'error' : 'unknown';
}

/** Prowlarr's own Test: save the page, ask the server, light the dot */
function useConnectionTest(service: string) {
  const [status, setStatus] = useState<Status>({ text: '' });
  const [dot, setDot] = useState<Dot>('unknown');
  async function run(after?: () => void) {
    setStatus(CHECKING);
    try {
      await saveFirst();
      const data = await json('/api/test-connection', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ service }),
      });
      if (data.success) {
        setStatus({
          text:
            text(data.message) ||
            i18nT('settings.common.sourcePanelsMore.status.connected', {
              defaultValue: 'Connected',
            }),
          tone: 'ok',
        });
        setDot('connected');
        after?.();
      } else {
        setStatus({
          text:
            text(data.error) ||
            i18nT('settings.common.sourcePanelsMore.status.failed', {
              defaultValue: 'Connection failed',
            }),
          tone: 'bad',
        });
        setDot('error');
      }
    } catch {
      setStatus({
        text: i18nT('settings.common.sourcePanelsMore.status.error', {
          defaultValue: 'Connection error',
        }),
        tone: 'bad',
      });
      setDot('error');
    }
  }
  return { status, dot, run };
}

const str = (value: unknown, fallback = '') => text(value) || fallback;
const float = (raw: string, fallback: number) => {
  const n = parseFloat(raw);
  return Number.isFinite(n) ? n : fallback;
};
const integer = (raw: string, fallback: number) => {
  const n = parseInt(raw, 10);
  return Number.isFinite(n) ? n : fallback;
};

// ── Prowlarr ──

interface Indexer {
  id?: number | string;
  name?: string;
  protocol?: string;
  privacy?: string;
  enable?: boolean;
  /** Prowlarr's priority, 1 to 50: 1 is searched and preferred first (#2858) */
  priority?: number;
  /** unix seconds: it turned down a grab with a 429 and rests until then */
  resting_until?: number | null;
  /** which indexer manager lists it (#2860) */
  source?: 'prowlarr' | 'jackett';
}

/** "14:05", or "tomorrow 09:30" past midnight */
export function restingClock(unixSeconds: number, now: Date = new Date()): string {
  const when = new Date(unixSeconds * 1000);
  const clock = when.toLocaleTimeString(dateLocale(), { hour: '2-digit', minute: '2-digit' });
  return when.toDateString() === now.toDateString()
    ? clock
    : i18nT('settings.common.sourcePanelsMore.resting.tomorrow', {
        clock,
        defaultValue: 'tomorrow {{clock}}',
      });
}

export function ProwlarrPanel({
  store,
  model = sourcesModel,
  routingStore = downloadRoutingStore,
  inline = false,
}: {
  store: SettingsStore;
  model?: SourcesModel;
  routingStore?: DownloadRoutingStore;
  /** when true, renders directly as Cards on the Downloads > Indexers pill */
  inline?: boolean;
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const p = (settings.prowlarr || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('prowlarr', key, value);
  const test = useConnectionTest('prowlarr');
  const jackettTest = useConnectionTest('jackett');
  const j = (settings.jackett || {}) as Record<string, unknown>;
  const setJackett = (key: string, value: unknown) => store.set('jackett', key, value);
  const jackettKey = str(j.api_key);
  const sheetDot = useModelDot(model, 'prowlarr');
  const routing = useDownloadRouting(routingStore);
  const key = str(p.api_key);
  const [list, setList] = useState<
    | null
    | { state: 'loading' }
    | { state: 'error'; text: string }
    | { state: 'empty' }
    | { state: 'rows'; rows: Indexer[] }
  >(null);

  const globalIds = parseIndexerIds(str(p.indexer_ids));
  const restricted = globalIds.length > 0;
  const globalSet = new Set(globalIds);

  function toggleGlobalIndexer(id: number, allRows: Indexer[]) {
    const enabledIds = allRows
      .filter((r) => r.enable !== false)
      .map((r) => Number(r.id))
      .filter((n) => Number.isFinite(n) && n > 0);
    let next: number[];
    if (!restricted) {
      // Switching from "all enabled" to restricting: keep every enabled indexer except this one
      next = enabledIds.filter((n) => n !== id);
    } else if (globalSet.has(id)) {
      next = globalIds.filter((n) => n !== id);
    } else {
      next = [...globalIds, id];
      // If every enabled indexer is now selected, clear restriction back to "all"
      if (enabledIds.length > 0 && enabledIds.every((n) => next.includes(n))) next = [];
    }
    set('indexer_ids', formatIndexerIds(next));
  }

  async function loadIndexers() {
    setList({ state: 'loading' });
    try {
      const data = await json('/api/prowlarr/indexers');
      if (!data.success) {
        setList({
          state: 'error',
          text:
            text(data.error) ||
            t('settings.common.sourcePanelsMore.prowlarr.notConfigured', {
              defaultValue: 'Prowlarr not configured.',
            }),
        });
        return;
      }
      const rows = Array.isArray(data.indexers) ? (data.indexers as Indexer[]) : [];
      setList(rows.length ? { state: 'rows', rows } : { state: 'empty' });
      // Also hydrate the shared routing store so Library Downloads has names
      void downloadRoutingStore.loadIndexers();
    } catch (error) {
      setList({
        state: 'error',
        text: t('settings.common.sourcePanelsMore.prowlarr.loadFailed', {
          error: error instanceof Error ? error.message : String(error),
          defaultValue: 'Failed to load indexers: {{error}}',
        }),
      });
    }
  }

  /** set one indexer's priority in Prowlarr, then show the list in its new order */
  async function savePriority(
    id: number,
    raw: string,
    was: number | undefined,
    source: Indexer['source'],
  ) {
    const value = Number(raw);
    if (!Number.isInteger(value) || value === (was ?? 25)) return;
    if (value < 1 || value > 50) {
      toast(
        t('settings.common.sourcePanelsMore.prowlarr.priorityRange', {
          defaultValue: 'Priority is a number from 1 to 50',
        }),
        'error',
      );
      return;
    }
    try {
      const data = await json(`/api/prowlarr/indexers/${id}/priority`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ priority: value }),
      });
      if (!data.success) {
        toast(
          text(data.error) ||
            (source === 'jackett'
              ? t('settings.common.sourcePanelsMore.prowlarr.prioritySaveFailed', {
                  defaultValue: "Couldn't save the priority",
                })
              : t('settings.common.sourcePanelsMore.prowlarr.priorityRefused', {
                  defaultValue: 'Prowlarr refused the change',
                })),
          'error',
        );
        return;
      }
      setList((cur) =>
        cur?.state === 'rows'
          ? {
              state: 'rows',
              rows: cur.rows.map((r) => (Number(r.id) === id ? { ...r, priority: value } : r)),
            }
          : cur,
      );
      toast(
        source === 'jackett'
          ? t('settings.common.sourcePanelsMore.prowlarr.prioritySaved', {
              defaultValue: 'Priority saved',
            })
          : t('settings.common.sourcePanelsMore.prowlarr.prioritySavedProwlarr', {
              defaultValue: 'Priority saved in Prowlarr',
            }),
        'success',
      );
    } catch (error) {
      toast(
        t('settings.common.sourcePanelsMore.prowlarr.saveFailed', {
          error: error instanceof Error ? error.message : String(error),
          defaultValue: "Couldn't save: {{error}}",
        }),
        'error',
      );
    }
  }

  // Sync shared store's indexers if already loaded elsewhere
  const effectiveRows =
    list?.state === 'rows'
      ? list.rows
      : !list && routing.indexers && routing.indexers.length
        ? routing.indexers
        : null;

  const conflicts = findIndexerConflicts(
    routing.libraries,
    globalIds,
    effectiveRows
      ? effectiveRows
          .map((r) => ({
            id: Number(r.id),
            name:
              text(r.name) ||
              t('settings.common.sourcePanelsMore.prowlarr.indexerFallback', {
                id: text(r.id),
                defaultValue: 'Indexer {{id}}',
              }),
            protocol: text(r.protocol),
          }))
          .filter((r) => Number.isFinite(r.id) && r.id > 0)
      : routing.indexers,
  );

  let indexers: ReactNode;
  if (list?.state === 'loading') {
    indexers = (
      <FieldNote>
        {t('settings.common.sourcePanelsMore.prowlarr.loading', { defaultValue: 'Loading…' })}
      </FieldNote>
    );
  } else if (list?.state === 'error') {
    indexers = <StatusWords tone="bad">{list.text}</StatusWords>;
  } else if (list?.state === 'empty') {
    indexers = (
      <FieldNote>
        {t('settings.common.sourcePanelsMore.prowlarr.empty', {
          defaultValue: 'No indexers in Prowlarr or Jackett yet. Add some there, under Indexers.',
        })}
      </FieldNote>
    );
  } else if (effectiveRows && effectiveRows.length) {
    // Prowlarr's order (#2858): priority 1 first, then the name
    const ordered = [...effectiveRows].sort(
      (a, b) =>
        (a.priority ?? 25) - (b.priority ?? 25) ||
        text(a.name).localeCompare(text(b.name), undefined, { sensitivity: 'base' }),
    );
    indexers = ordered.map((idx, i) => {
      const numId = Number(idx.id);
      const allowed = !restricted || globalSet.has(numId);
      const usedBy = Number.isFinite(numId) ? librariesUsingIndexer(numId, routing.libraries) : [];
      const displayName =
        text(idx.name) ||
        t('settings.common.sourcePanelsMore.prowlarr.indexerFallback', {
          id: numId,
          defaultValue: 'Indexer {{id}}',
        });
      return (
        <Item key={`${text(idx.id)}-${i}`} off={!idx.enable || !allowed} data-indexer="">
          {inline && Number.isFinite(numId) && numId > 0 ? (
            <input
              type="checkbox"
              checked={allowed}
              disabled={!idx.enable}
              aria-label={t('settings.common.sourcePanelsMore.prowlarr.allowGloballyAria', {
                name: displayName,
                defaultValue: 'Allow {{name}} globally',
              })}
              onChange={() => toggleGlobalIndexer(numId, effectiveRows)}
            />
          ) : null}
          <span className={itemClass.dim}>#{text(idx.id)}</span>
          <span className={itemClass.main}>{text(idx.name)}</span>
          {idx.privacy ? <span className={itemClass.dim}>{idx.privacy}</span> : null}
          <span className={itemClass.dim}>
            {idx.protocol === 'usenet'
              ? t('settings.common.sourcePanelsMore.prowlarr.protocolUsenet', {
                  defaultValue: 'Usenet',
                })
              : t('settings.common.sourcePanelsMore.prowlarr.protocolTorrent', {
                  defaultValue: 'Torrent',
                })}
          </span>
          {idx.source === 'jackett' ? (
            <span className={itemClass.dim} data-indexer-source="jackett">
              Jackett
            </span>
          ) : null}
          {list?.state === 'rows' && Number.isFinite(numId) && numId > 0 ? (
            <label
              className={itemClass.dim}
              data-indexer-priority=""
              title={
                idx.source === 'jackett'
                  ? t('settings.common.sourcePanelsMore.prowlarr.priorityTitleJackett', {
                      defaultValue:
                        'Priority: 1 is searched first, and wins a tie between two equal releases. Jackett has no priority of its own, so SoulSync keeps it.',
                    })
                  : t('settings.common.sourcePanelsMore.prowlarr.priorityTitleProwlarr', {
                      defaultValue:
                        "Prowlarr's priority: 1 is searched first, and wins a tie between two equal releases. Saved in Prowlarr.",
                    })
              }
            >
              {t('settings.common.sourcePanelsMore.prowlarr.priorityLabel', {
                defaultValue: 'Priority',
              })}{' '}
              <input
                key={`${numId}-${idx.priority ?? 25}`}
                type="number"
                min={1}
                max={50}
                defaultValue={idx.priority ?? 25}
                aria-label={t('settings.common.sourcePanelsMore.prowlarr.priorityAria', {
                  name: displayName,
                  defaultValue: 'Priority of {{name}}',
                })}
                style={{ width: '4.5em' }}
                onBlur={(event) =>
                  void savePriority(numId, event.currentTarget.value, idx.priority, idx.source)
                }
                onKeyDown={(event) => {
                  if (event.key === 'Enter') event.currentTarget.blur();
                }}
              />
            </label>
          ) : null}
          {inline && usedBy.length > 0 ? (
            <span className={itemClass.cells}>
              {usedBy.map((lib) => (
                <Tag key={lib.key}>{lib.name}</Tag>
              ))}
            </span>
          ) : null}
          {idx.resting_until ? (
            <span
              className={itemClass.dim}
              data-indexer-resting=""
              title={t('settings.common.sourcePanelsMore.prowlarr.restingTitle', {
                defaultValue:
                  'It turned down a download (too many for now). SoulSync asks the other indexers until then.',
              })}
            >
              {t('settings.common.sourcePanelsMore.prowlarr.restingUntil', {
                defaultValue: 'resting until',
              })}{' '}
              {restingClock(idx.resting_until)}
            </span>
          ) : null}
        </Item>
      );
    });
  } else {
    indexers = (
      <FieldNote>
        {t('settings.common.sourcePanelsMore.prowlarr.testToSee', {
          defaultValue:
            'Test and load indexers to see the indexers SoulSync can search through Prowlarr and Jackett.',
        })}
      </FieldNote>
    );
  }

  const connectionFields = (
    <>
      <SheetField
        label={t('settings.common.sourcePanelsMore.prowlarr.urlLabel', {
          defaultValue: 'Prowlarr URL',
        })}
        htmlFor="prowlarr-url"
        help={t('settings.common.sourcePanelsMore.prowlarr.urlHelp', {
          defaultValue: 'The full address of your Prowlarr, for example http://192.168.1.100:9696.',
        })}
        more={
          <>
            {t('settings.common.sourcePanelsMore.prowlarr.aboutLead', {
              defaultValue:
                'Prowlarr keeps your usenet and torrent indexers in one place. SoulSync searches every indexer at once through it, for the Torrent and Usenet sources. No Prowlarr yet? Get it from',
            })}{' '}
            <code>prowlarr.com</code>{' '}
            {t('settings.common.sourcePanelsMore.prowlarr.aboutRest', {
              defaultValue:
                '(or your *arr stack), point it at your indexers, then point SoulSync at Prowlarr.',
            })}
          </>
        }
      >
        <TextField
          full
          id="prowlarr-url"
          placeholder="http://localhost:9696"
          value={str(p.url)}
          onChange={(event) => set('url', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.apiKey', { defaultValue: 'API key' })}
        htmlFor="prowlarr-api-key"
        help={secretNote(
          key,
          t('settings.common.sourcePanelsMore.prowlarr.apiKeyHelp', {
            defaultValue: 'In Prowlarr: Settings, General, Security, API Key.',
          }),
        )}
      >
        <SecretField
          id="prowlarr-api-key"
          placeholder={t('settings.common.sourcePanelsMore.prowlarr.apiKeyPlaceholder', {
            defaultValue: 'Your Prowlarr API key',
          })}
          value={key}
          onChange={(value) => set('api_key', value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.prowlarr.flaresolverrUrlLabel', {
          defaultValue: 'FlareSolverr URL',
        })}
        htmlFor="flaresolverr-url"
        help={t('settings.common.sourcePanelsMore.prowlarr.flaresolverrHelp', {
          defaultValue:
            'For the sites behind a browser check: EXT.to (Fresh Releases and its search) and Beatport when it blocks.',
        })}
        more={t('settings.common.sourcePanelsMore.prowlarr.flaresolverrMore', {
          defaultValue:
            'FlareSolverr, or a compatible solver such as Byparr, opens those pages in a real browser. Often the same one your Prowlarr uses for its Cloudflare-protected indexers.',
        })}
      >
        <TextField
          full
          id="flaresolverr-url"
          placeholder="http://localhost:8191"
          value={str((settings.flaresolverr as Record<string, unknown> | undefined)?.url)}
          onChange={(event) => store.set('flaresolverr', 'url', event.target.value)}
        />
      </SheetField>
    </>
  );

  // #2860: Jackett beside Prowlarr. Its torrent indexers join the list below
  // and every torrent search, music, video, audiobooks and games
  const jackettFields = (
    <>
      <SheetField
        label={t('settings.common.sourcePanelsMore.jackett.urlLabel', {
          defaultValue: 'Jackett URL',
        })}
        htmlFor="jackett-url"
        help={t('settings.common.sourcePanelsMore.jackett.urlHelp', {
          defaultValue:
            'The full address of your Jackett, for example http://192.168.1.100:9117. Use it instead of Prowlarr, or as well.',
        })}
        more={t('settings.common.sourcePanelsMore.jackett.urlMore', {
          defaultValue:
            "Jackett's torrent indexers are searched next to Prowlarr's, with the same pacing and the same indexer picks below. Jackett has no usenet, so usenet stays Prowlarr's.",
        })}
      >
        <TextField
          full
          id="jackett-url"
          placeholder="http://localhost:9117"
          value={str(j.url)}
          onChange={(event) => setJackett('url', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.jackett.apiKeyLabel', {
          defaultValue: 'Jackett API key',
        })}
        htmlFor="jackett-api-key"
        help={secretNote(
          jackettKey,
          t('settings.common.sourcePanelsMore.jackett.apiKeyHelp', {
            defaultValue: 'At the top of the Jackett page, API Key.',
          }),
        )}
      >
        <SecretField
          id="jackett-api-key"
          placeholder={t('settings.common.sourcePanelsMore.jackett.apiKeyPlaceholder', {
            defaultValue: 'Your Jackett API key',
          })}
          value={jackettKey}
          onChange={(value) => setJackett('api_key', value)}
        />
      </SheetField>
      <ActionRow
        label={t('settings.common.sourcePanelsMore.connection', { defaultValue: 'Connection' })}
        help={t('settings.common.sourcePanelsMore.jackett.connectionHelp', {
          defaultValue: 'Tests Jackett, then lists its indexers below.',
        })}
      >
        <StatusWords id="jackett-connection-status" tone={jackettTest.status.tone} live>
          {jackettTest.status.text}
        </StatusWords>
        <Btn
          id="jackett-test-btn"
          small
          onClick={() => void jackettTest.run(() => void loadIndexers())}
        >
          {t('settings.common.sourcePanelsMore.jackett.testAndLoad', {
            defaultValue: 'Test and load Jackett indexers',
          })}
        </Btn>
      </ActionRow>
    </>
  );

  const indexersBlock = (
    <>
      <ActionRow
        label={t('settings.common.sourcePanelsMore.indexers', { defaultValue: 'Indexers' })}
        help={
          inline
            ? restricted
              ? t('settings.common.sourcePanelsMore.prowlarr.restrictedGlobally', {
                  count: globalIds.length,
                  defaultValue_one:
                    'Restricted globally to {{count}} indexer. Tick or untick indexers below by name.',
                  defaultValue_other:
                    'Restricted globally to {{count}} indexers. Tick or untick indexers below by name.',
                })
              : t('settings.common.sourcePanelsMore.prowlarr.searchingAll', {
                  defaultValue:
                    'Searching all enabled indexers. Untick any indexer below to restrict globally.',
                })
            : t('settings.common.sourcePanelsMore.prowlarr.testsThenLists', {
                defaultValue: 'Tests the connection, then lists what Prowlarr searches.',
              })
        }
      >
        <StatusWords id="prowlarr-connection-status" tone={test.status.tone} live>
          {test.status.text}
        </StatusWords>
        {inline && restricted ? (
          <Btn small kind="ghost" onClick={() => set('indexer_ids', '')}>
            {t('settings.common.sourcePanelsMore.prowlarr.allowAll', {
              defaultValue: 'Allow all',
            })}
          </Btn>
        ) : null}
        <Btn id="prowlarr-test-btn" small onClick={() => void test.run(() => void loadIndexers())}>
          {t('settings.common.sourcePanelsMore.prowlarr.testAndLoad', {
            defaultValue: 'Test and load indexers',
          })}
        </Btn>
        <Btn
          id="prowlarr-refresh-indexers-btn"
          small
          kind="ghost"
          onClick={() => void loadIndexers()}
        >
          {t('settings.common.sourcePanelsMore.prowlarr.refreshList', {
            defaultValue: 'Refresh Indexer List',
          })}
        </Btn>
      </ActionRow>
      {inline && conflicts.length > 0 ? (
        <Note>
          <strong>
            {t('settings.common.sourcePanelsMore.prowlarr.conflictLead', {
              defaultValue: 'Global restriction blocks library indexers:',
            })}
          </strong>{' '}
          {conflicts
            .map((c) =>
              t('settings.common.sourcePanelsMore.prowlarr.conflictItem', {
                library: c.libraryName,
                indexers: c.blockedNames.join(', '),
                defaultValue: '{{library}} selects {{indexers}}',
              }),
            )
            .join('; ')}
          {t('settings.common.sourcePanelsMore.prowlarr.conflictRest', {
            defaultValue:
              '. Allow those indexers above or update the library in Library Downloads.',
          })}
        </Note>
      ) : null}
      <Items id="prowlarr-indexer-list">{indexers}</Items>
    </>
  );

  const searchingBlock = (
    <>
      {/* #2061: the pacing was always there (core/prowlarr_throttle.py), with
          no way to turn it down for a strict tracker. ?? not ||: 0 is off */}
      <Row
        field
        label={t('settings.common.sourcePanelsMore.prowlarr.minGapLabel', {
          defaultValue: 'Seconds between searches',
        })}
        htmlFor="prowlarr-search-min-gap"
        help={t('settings.common.sourcePanelsMore.prowlarr.minGapHelp', {
          defaultValue:
            'The shortest wait between two searches sent to Prowlarr, music and video together. Default 2. Raise it if a tracker answers 429 Too Many Requests or Prowlarr marks an indexer unhealthy: a tracker that asks for 11 seconds wants 12 or more here. 0 turns the wait off.',
        })}
      >
        <DraftNumber
          store={store}
          id="prowlarr-search-min-gap"
          unit={t('settings.common.sourcePanelsMore.unit.seconds', { defaultValue: 'seconds' })}
          min="0"
          max="600"
          step="0.5"
          placeholder="2"
          value={text(p.search_min_gap_seconds ?? 2)}
          save={(raw) => set('search_min_gap_seconds', float(raw, 2))}
        />
      </Row>
      <Row
        field
        label={t('settings.common.sourcePanelsMore.prowlarr.maxPerMinuteLabel', {
          defaultValue: 'Searches per minute, at most',
        })}
        htmlFor="prowlarr-max-searches-per-minute"
        help={t('settings.common.sourcePanelsMore.prowlarr.maxPerMinuteHelp', {
          defaultValue:
            'A ceiling on top of the wait above, so a long Wishlist run cannot keep up a fast pace for hours. Default 20. 0 turns the ceiling off. A search you start by hand waits its turn behind background searches.',
        })}
      >
        <DraftNumber
          store={store}
          id="prowlarr-max-searches-per-minute"
          unit={t('settings.common.sourcePanelsMore.unit.perMinute', {
            defaultValue: 'a minute',
          })}
          min="0"
          max="600"
          step="1"
          placeholder="20"
          value={text(p.max_searches_per_minute ?? 20)}
          save={(raw) => set('max_searches_per_minute', integer(raw, 20))}
        />
      </Row>
      <More
        count={1}
        names={t('settings.common.sourcePanelsMore.prowlarr.moreNames', {
          defaultValue: 'global indexer ID allowlist',
        })}
      >
        <SheetField
          label={t('settings.common.sourcePanelsMore.prowlarr.idsLabel', {
            defaultValue: 'Restrict to indexer IDs (optional)',
          })}
          htmlFor="prowlarr-indexer-ids"
          help={t('settings.common.sourcePanelsMore.prowlarr.idsHelp', {
            defaultValue:
              'Comma-separated Prowlarr indexer IDs. Synced with the checkboxes above. Leave blank to search every enabled indexer.',
          })}
        >
          <TextField
            full
            id="prowlarr-indexer-ids"
            placeholder={t('settings.common.sourcePanelsMore.prowlarr.idsPlaceholder', {
              defaultValue: 'e.g. 1,3,7 (blank = all enabled indexers)',
            })}
            value={str(p.indexer_ids)}
            onChange={(event) => set('indexer_ids', event.target.value)}
          />
        </SheetField>
      </More>
    </>
  );

  return (
    <Panel id="prowlarr-settings-container" inline={inline}>
      <StatusDot id="prowlarr-status-dot" dot={test.dot !== 'unknown' ? test.dot : sheetDot} />
      {inline ? (
        <>
          <Card
            title={t('settings.common.sourcePanelsMore.prowlarr.cardTitle', {
              defaultValue: 'Prowlarr connection',
            })}
            hint={t('settings.common.sourcePanelsMore.prowlarr.cardHint', {
              defaultValue:
                'Shared indexer hub searched by Torrent and Usenet across Music, Video and Audiobooks',
            })}
          >
            {connectionFields}
          </Card>
          <Card
            title={t('settings.common.sourcePanelsMore.jackett.cardTitle', {
              defaultValue: 'Jackett connection',
            })}
            hint={t('settings.common.sourcePanelsMore.jackett.cardHint', {
              defaultValue:
                "Optional: torrent indexers from Jackett, searched alongside Prowlarr's",
            })}
          >
            {jackettFields}
          </Card>
          <Card
            title={t('settings.common.sourcePanelsMore.prowlarr.availableTitle', {
              defaultValue: 'Available indexers',
            })}
            hint={t('settings.common.sourcePanelsMore.prowlarr.availableHint', {
              defaultValue:
                'Pick indexers by name to restrict globally, and see which libraries target each one',
            })}
          >
            {indexersBlock}
          </Card>
          <Card
            title={t('settings.common.sourcePanelsMore.prowlarr.pacingTitle', {
              defaultValue: 'Search pacing and restrictions',
            })}
            hint={t('settings.common.sourcePanelsMore.prowlarr.pacingHint', {
              defaultValue:
                'Shared rate limits across all media types, plus the distinction between indexer IDs and category IDs',
            })}
          >
            {searchingBlock}
            <Row
              stack
              label={t('settings.common.sourcePanelsMore.prowlarr.idsVsCategoriesLabel', {
                defaultValue: 'Indexer IDs vs Search Category IDs',
              })}
              help={t('settings.common.sourcePanelsMore.prowlarr.idsVsCategoriesHelp', {
                defaultValue:
                  'Indexer IDs (like #3) choose which sites Prowlarr queries. Search Category IDs (Newznab codes like 2000 Movies, 3000 Music, 3030 Audiobooks, 5000 TV) choose which section of those sites is searched and are set per library under Library Downloads.',
              })}
            >
              <Note info>
                {t('settings.common.sourcePanelsMore.prowlarr.idsNoteLead', {
                  defaultValue:
                    'Global indexer restrictions above apply to every library. If a library picks specific indexers under',
                })}{' '}
                <strong>
                  {t('settings.common.sourcePanelsMore.libraryDownloads', {
                    defaultValue: 'Library Downloads',
                  })}
                </strong>
                {t('settings.common.sourcePanelsMore.prowlarr.idsNoteRest', {
                  defaultValue: ', only indexers permitted by both lists are searched.',
                })}
              </Note>
            </Row>
          </Card>
        </>
      ) : (
        <>
          <SheetGroup
            title={t('settings.common.sourcePanelsMore.connection', { defaultValue: 'Connection' })}
          />
          {connectionFields}
          <SheetGroup title="Jackett" />
          {jackettFields}
          <SheetGroup
            title={t('settings.common.sourcePanelsMore.indexers', { defaultValue: 'Indexers' })}
          />
          {indexersBlock}
          <SheetGroup
            title={t('settings.common.sourcePanelsMore.searching', { defaultValue: 'Searching' })}
          />
          {searchingBlock}
        </>
      )}
    </Panel>
  );
}

// ── the torrent client ──

/** a client's category: what is typed stays on screen (emptied, it stays
 *  empty while the next one is typed); blank saves the default, as _cfgStr's
 *  fallback did. a settings load shows the stored one again */
function CategoryInput({
  id,
  store,
  value,
  save,
}: {
  id: string;
  store: SettingsStore;
  value: string;
  save: (value: string) => void;
}) {
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);
  const draft = useDraft(value, (raw) => save(raw || 'soulsync'));
  useEffect(() => draft.reset(), [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <TextField
      full
      id={id}
      placeholder="soulsync"
      value={draft.value}
      onChange={(event) => draft.onChange(event.target.value)}
    />
  );
}

export function TorrentPanel({
  store,
  model = sourcesModel,
}: {
  store: SettingsStore;
  model?: SourcesModel;
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const tc = (settings.torrent_client || {}) as Record<string, unknown>;
  const d = (settings.download_source || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('torrent_client', key, value);
  const setSource = (key: string, value: unknown) => store.set('download_source', key, value);
  const dot = useModelDot(model, 'torrent');
  const password = str(tc.password);

  return (
    <Panel id="torrent-client-settings-container">
      <StatusDot id="torrent-client-status-dot" dot={dot} />
      <SheetGroup
        title={t('settings.common.sourcePanelsMore.connection', { defaultValue: 'Connection' })}
      />
      <SheetField
        label={t('settings.common.sourcePanelsMore.torrent.nameLabel', { defaultValue: 'Name' })}
        htmlFor="torrent-client-name"
        help={t('settings.common.sourcePanelsMore.torrent.nameHelp', {
          defaultValue:
            'Optional descriptive name for your default torrent client, such as Main qBittorrent.',
        })}
      >
        <TextField
          full
          id="torrent-client-name"
          placeholder={t('settings.common.sourcePanelsMore.torrent.namePlaceholder', {
            defaultValue: 'Default torrent client',
          })}
          value={str(tc.name)}
          onChange={(event) => set('name', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.torrent.clientLabel', {
          defaultValue: 'Client',
        })}
        htmlFor="torrent-client-type"
        more={t('settings.common.sourcePanelsMore.torrent.clientMore', {
          defaultValue:
            "Where SoulSync sends torrents once Prowlarr finds them. Add the address of the client's WebUI, sign in if it asks, and Test connection.",
        })}
      >
        <Select
          id="torrent-client-type"
          value={str(tc.type, 'qbittorrent')}
          onChange={(event) => set('type', event.target.value || 'qbittorrent')}
          options={[
            { value: 'qbittorrent', label: 'qBittorrent' },
            { value: 'transmission', label: 'Transmission' },
            { value: 'deluge', label: 'Deluge 2.x' },
            { value: 'aria2', label: 'Aria2 (RPC)' },
          ]}
        />
        <FieldNote id="torrent-client-help">
          {t('settings.common.sourcePanelsMore.torrent.portsNoteLead', {
            defaultValue:
              'qBittorrent: WebUI port (default 8080). Transmission: RPC port (default 9091). Deluge: WebUI port (default 8112). Aria2: RPC port (default 6800); leave Username blank and put your ',
          })}
          <code>--rpc-secret</code>
          {t('settings.common.sourcePanelsMore.torrent.portsNoteRest', {
            defaultValue: ' in Password.',
          })}
        </FieldNote>
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.torrent.webuiUrlLabel', {
          defaultValue: 'WebUI URL',
        })}
        htmlFor="torrent-client-url"
      >
        <TextField
          full
          id="torrent-client-url"
          placeholder="http://localhost:8080"
          value={str(tc.url)}
          onChange={(event) => set('url', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.torrent.usernameLabel', {
          defaultValue: 'Username',
        })}
        htmlFor="torrent-client-username"
        id="torrent-client-username-group"
        help={t('settings.common.sourcePanelsMore.torrent.usernameHelp', {
          defaultValue:
            'qBittorrent and Transmission use a username and password. Deluge uses the password only.',
        })}
      >
        <TextField
          full
          id="torrent-client-username"
          placeholder={t('settings.common.sourcePanelsMore.torrent.usernamePlaceholder', {
            defaultValue: "leave blank if WebUI doesn't require auth",
          })}
          value={str(tc.username)}
          onChange={(event) => set('username', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.torrent.passwordLabel', {
          defaultValue: 'Password',
        })}
        htmlFor="torrent-client-password"
        help={secretNote(password)}
      >
        <SecretField
          id="torrent-client-password"
          placeholder={t('settings.common.sourcePanelsMore.torrent.passwordPlaceholder', {
            defaultValue: 'WebUI password',
          })}
          value={password}
          onChange={(value) => set('password', value)}
        />
      </SheetField>

      <SheetGroup
        title={t('settings.common.sourcePanelsMore.whereItPutsThings', {
          defaultValue: 'Where it puts things',
        })}
      />
      <SheetField
        label={t('settings.common.sourcePanelsMore.torrent.categoryLabel', {
          defaultValue: 'Category or label',
        })}
        htmlFor="torrent-client-category"
        help={t('settings.common.sourcePanelsMore.torrent.categoryHelp', {
          defaultValue:
            'Default category/label for torrents unless a library overrides it in Library Downloads. Deluge needs the Label plugin.',
        })}
      >
        <CategoryInput
          id="torrent-client-category"
          store={store}
          value={str(tc.category, 'soulsync')}
          save={(value) => set('category', value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.torrent.savePathLabel', {
          defaultValue: 'Save path (optional)',
        })}
        htmlFor="torrent-client-save-path"
        help={t('settings.common.sourcePanelsMore.torrent.savePathHelp', {
          defaultValue:
            "Where the torrent client writes downloads, as the client sees it. Empty uses the client's own default.",
        })}
      >
        <TextField
          full
          mono
          id="torrent-client-save-path"
          placeholder={t('settings.common.sourcePanelsMore.torrent.savePathPlaceholder', {
            defaultValue: "leave blank to use the client's default",
          })}
          value={str(tc.save_path)}
          onChange={(event) => set('save_path', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.torrent.completedLabel', {
          defaultValue: 'Completed downloads folder, as SoulSync sees it (optional)',
        })}
        htmlFor="torrent-download-path"
        help={t('settings.common.sourcePanelsMore.torrent.completedHelp', {
          defaultValue:
            "Where SoulSync reads finished torrents in its own container path when different from the client's path.",
        })}
        more={
          <>
            {t('settings.common.sourcePanelsMore.torrent.completedMoreLead', {
              defaultValue: 'Where ',
            })}
            <strong>SoulSync</strong>
            {t('settings.common.sourcePanelsMore.torrent.completedMoreMid', {
              defaultValue:
                ' can read finished torrents, in its own in-container path. Set it when your client saves to a category folder (a “Music” category at ',
            })}
            <code>/data/downloads/music</code>
            {t('settings.common.sourcePanelsMore.torrent.completedMoreRest', {
              defaultValue:
                ') that is mounted here at a different path. SoulSync finds the release by name under this folder. Blank uses the Soulseek download folder and the music library folder.',
            })}
          </>
        }
      >
        <TextField
          full
          mono
          id="torrent-download-path"
          placeholder={t('settings.common.sourcePanelsMore.torrent.completedPlaceholder', {
            defaultValue: 'leave blank for the shared-volume default',
          })}
          value={str(d.torrent_download_path)}
          onChange={(event) => setSource('torrent_download_path', event.target.value)}
        />
      </SheetField>
      <Row
        label={t('settings.common.sourcePanelsMore.torrent.startTorrentsLabel', {
          defaultValue: 'Start the torrents SoulSync adds',
        })}
        htmlFor="torrent-client-start-torrents"
        help={t('settings.common.sourcePanelsMore.torrent.startTorrentsHelp', {
          defaultValue:
            "qBittorrent only. Turn it on if your qBittorrent adds torrents stopped, or stops them once the metadata is in. SoulSync's torrents then start anyway, and what other apps add keeps your qBittorrent setting.",
        })}
      >
        <Switch
          id="torrent-client-start-torrents"
          checked={tc.start_torrents === true}
          onChange={(event) => set('start_torrents', event.target.checked)}
        />
      </Row>
      <FieldNote>
        {t('settings.common.sourcePanelsMore.torrent.policiesNoteLead', {
          defaultValue: 'Seeding goals, minimum seeders, and stall rules live under ',
        })}
        <strong>
          {t('settings.common.sourcePanelsMore.policies', { defaultValue: 'Policies' })}
        </strong>
        {t('settings.common.sourcePanelsMore.torrent.policiesNoteMid', {
          defaultValue: '. Per-library categories and paths live under ',
        })}
        <strong>
          {t('settings.common.sourcePanelsMore.libraryDownloads', {
            defaultValue: 'Library Downloads',
          })}
        </strong>
        .
      </FieldNote>
    </Panel>
  );
}

// ── shared & per-media torrent/usenet policy blocks (rendered on Downloads > Policies) ──

/** Shared torrent safety rules: minimum seeders, stall timeout & action */
export function TorrentSafetyPolicies({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const d = (settings.download_source || {}) as Record<string, unknown>;
  const setSource = (key: string, value: unknown) => store.set('download_source', key, value);
  const stall = d.torrent_stall_timeout_seconds;
  const minSeeders = d.torrent_min_seeders;

  return (
    <>
      <Row
        field
        label={t('settings.common.sourcePanelsMore.torrentSafety.minSeedersLabel', {
          defaultValue: 'Minimum seeders',
        })}
        htmlFor="torrent-min-seeders"
        help={t('settings.common.sourcePanelsMore.torrentSafety.minSeedersHelp', {
          defaultValue:
            'Skip a release with fewer seeders than this instead of waiting on something nobody is serving. A release that reports no seeder count (usenet, and indexers that leave it out) is never skipped. 0 turns it off.',
        })}
      >
        <DraftNumber
          store={store}
          id="torrent-min-seeders"
          min="0"
          step="1"
          placeholder="1"
          value={text(minSeeders === undefined || minSeeders === null ? 1 : Number(minSeeders))}
          // #1139: blank or junk is 1; 0 stays 0 (gate off)
          save={(raw) => {
            const n = parseInt(raw, 10);
            setSource('torrent_min_seeders', Number.isFinite(n) && n >= 0 ? n : 1);
          }}
        />
      </Row>
      <Row
        field
        label={t('settings.common.sourcePanelsMore.torrentSafety.stallTimeoutLabel', {
          defaultValue: 'Stalled torrent timeout',
        })}
        htmlFor="torrent-stall-timeout"
        help={t('settings.common.sourcePanelsMore.torrentSafety.stallTimeoutHelp', {
          defaultValue: 'Give up on a torrent that makes no download progress for this long.',
        })}
        more={
          <>
            {t('settings.common.sourcePanelsMore.torrentSafety.stallTimeoutMoreLead', {
              defaultValue: 'Give up on a torrent that makes ',
            })}
            <strong>
              {t('settings.common.sourcePanelsMore.torrentSafety.stallTimeoutMoreNoProgress', {
                defaultValue: 'no download progress',
              })}
            </strong>
            {t('settings.common.sourcePanelsMore.torrentSafety.stallTimeoutMoreMid', {
              defaultValue:
                ' for this long: a dead magnet stuck on “downloading metadata”, or a swarm with no seeders. Without it, a dud torrent holds a download slot for the full 6-hour limit.',
            })}{' '}
            <strong>
              {t('settings.common.sourcePanelsMore.torrentSafety.stallTimeoutMoreOff', {
                defaultValue: '0 turns it off',
              })}
            </strong>
            {t('settings.common.sourcePanelsMore.torrentSafety.stallTimeoutMoreRest', {
              defaultValue: ' (wait the full limit).',
            })}
          </>
        }
      >
        <DraftNumber
          store={store}
          id="torrent-stall-timeout"
          unit={t('settings.common.sourcePanelsMore.unit.minutes', { defaultValue: 'minutes' })}
          min="0"
          step="1"
          placeholder="10"
          // stored in seconds, shown in minutes
          value={text(stall === undefined || stall === null ? 10 : Math.round(Number(stall) / 60))}
          save={(raw) => {
            const m = parseInt(raw, 10);
            setSource(
              'torrent_stall_timeout_seconds',
              (Number.isFinite(m) && m >= 0 ? m : 10) * 60,
            );
          }}
        />
      </Row>
      <Row
        field
        label={t('settings.common.sourcePanelsMore.torrentSafety.stallActionLabel', {
          defaultValue: 'When a torrent stalls',
        })}
        htmlFor="torrent-stall-action"
        help={t('settings.common.sourcePanelsMore.torrentSafety.stallActionHelp', {
          defaultValue:
            'Abandon frees the slot so the next source can try; it and its partial data are removed and the download fails. Pause keeps the torrent in your client so you can look at it or resume it yourself.',
        })}
      >
        <Select
          id="torrent-stall-action"
          value={str(d.torrent_stall_action, 'abandon')}
          onChange={(event) => setSource('torrent_stall_action', event.target.value || 'abandon')}
          options={[
            {
              value: 'abandon',
              label: t('settings.common.sourcePanelsMore.torrentSafety.stallActionAbandon', {
                defaultValue: 'Abandon and remove it',
              }),
            },
            {
              value: 'pause',
              label: t('settings.common.sourcePanelsMore.torrentSafety.stallActionPause', {
                defaultValue: 'Pause it in the client',
              }),
            },
          ]}
        />
      </Row>
    </>
  );
}

/** the same for usenet jobs of the music side (#3236): stall timeout & action */
export function UsenetSafetyPolicies({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const d = (settings.download_source || {}) as Record<string, unknown>;
  const setSource = (key: string, value: unknown) => store.set('download_source', key, value);
  const stall = d.usenet_stall_timeout_seconds;

  return (
    <>
      <Row
        field
        label={t('settings.common.sourcePanelsMore.usenetSafety.stallTimeoutLabel', {
          defaultValue: 'Stalled usenet timeout',
        })}
        htmlFor="usenet-stall-timeout"
        help={t('settings.common.sourcePanelsMore.usenetSafety.stallTimeoutHelp', {
          defaultValue:
            "Give up on a music download from usenet that makes no progress for this long. Waiting behind other jobs, a paused client and unpacking don't count. 0 turns it off.",
        })}
      >
        <DraftNumber
          store={store}
          id="usenet-stall-timeout"
          unit={t('settings.common.sourcePanelsMore.unit.minutes', { defaultValue: 'minutes' })}
          min="0"
          step="1"
          placeholder="30"
          // stored in seconds, shown in minutes
          value={text(stall === undefined || stall === null ? 30 : Math.round(Number(stall) / 60))}
          save={(raw) => {
            const m = parseInt(raw, 10);
            setSource('usenet_stall_timeout_seconds', (Number.isFinite(m) && m >= 0 ? m : 30) * 60);
          }}
        />
      </Row>
      <Row
        field
        label={t('settings.common.sourcePanelsMore.usenetSafety.stallActionLabel', {
          defaultValue: 'When a usenet download stalls',
        })}
        htmlFor="usenet-stall-action"
        help={t('settings.common.sourcePanelsMore.usenetSafety.stallActionHelp', {
          defaultValue:
            'Abandon takes the job and its partial data out of your client and tries the next release. Pause keeps it there for you to look at, and the next release is tried too.',
        })}
      >
        <Select
          id="usenet-stall-action"
          value={str(d.usenet_stall_action, 'abandon')}
          onChange={(event) => setSource('usenet_stall_action', event.target.value || 'abandon')}
          options={[
            {
              value: 'abandon',
              label: t('settings.common.sourcePanelsMore.torrentSafety.stallActionAbandon', {
                defaultValue: 'Abandon and remove it',
              }),
            },
            {
              value: 'pause',
              label: t('settings.common.sourcePanelsMore.torrentSafety.stallActionPause', {
                defaultValue: 'Pause it in the client',
              }),
            },
          ]}
        />
      </Row>
    </>
  );
}

/** Music torrent seeding & retention goals */
export function MusicSeedingPolicies({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const tc = (settings.torrent_client || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('torrent_client', key, value);

  return (
    <div id="music-seeding-goals">
      <Row
        field
        label={t('settings.common.sourcePanelsMore.seeding.seedRatioLabel', {
          defaultValue: 'Seed until a ratio of',
        })}
        htmlFor="music-seed-ratio"
        help={t('settings.common.sourcePanelsMore.seeding.musicRatioHelp', {
          defaultValue:
            'Remove a finished music torrent once it reaches this ratio or the hours below, whichever comes first.',
        })}
        more={SEED_MORE}
      >
        <DraftNumber
          store={store}
          id="music-seed-ratio"
          min="0"
          step="0.1"
          placeholder="0"
          value={text(tc.seed_ratio_goal ?? 0)}
          save={(raw) => set('seed_ratio_goal', float(raw, 0))}
        />
      </Row>
      <Row
        field
        sub
        label={t('settings.common.sourcePanelsMore.seeding.hoursSeededLabel', {
          defaultValue: 'Or hours seeded',
        })}
        htmlFor="music-seed-hours"
      >
        <DraftNumber
          store={store}
          id="music-seed-hours"
          unit={t('settings.common.sourcePanelsMore.unit.hours', { defaultValue: 'hours' })}
          min="0"
          step="1"
          placeholder="0"
          value={text(tc.seed_time_goal_hours ?? 0)}
          save={(raw) => set('seed_time_goal_hours', integer(raw, 0))}
        />
      </Row>
      <Row
        sub
        label={t('settings.common.sourcePanelsMore.seeding.deleteClientCopyLabel', {
          defaultValue: "Also delete the client's copy",
        })}
        htmlFor="music-seed-remove-data"
      >
        <Switch
          id="music-seed-remove-data"
          checked={tc.seed_remove_data !== false}
          onChange={(event) => set('seed_remove_data', event.target.checked)}
        />
      </Row>
      <Row
        field
        sub
        label={t('settings.common.sourcePanelsMore.seeding.enforcedByLabel', {
          defaultValue: 'Enforced by',
        })}
        htmlFor="music-seed-mode"
      >
        <Select
          id="music-seed-mode"
          value={str(tc.seed_mode, 'soulsync')}
          onChange={(event) => set('seed_mode', event.target.value || 'soulsync')}
          options={SEED_MODES}
        />
      </Row>
    </div>
  );
}

/** Music Usenet post-import cleanup */
export function MusicUsenetPolicy({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const u = (settings.usenet_client || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('usenet_client', key, value);

  return (
    <Row
      field
      id="music-usenet-remove-completed-group"
      label={t('settings.common.sourcePanelsMore.usenet.whenImportedLabel', {
        defaultValue: 'When a download has imported',
      })}
      htmlFor="music-usenet-remove-completed"
      help={t('settings.common.sourcePanelsMore.usenet.musicRemoveHelp', {
        defaultValue:
          "Music grabs copy the audio out, so without this the whole release stays in your client's completed folder. Only downloads SoulSync has imported are touched: an album goes once every track in it imported, and a failed or unmatched download stays for you.",
      })}
    >
      <Select
        id="music-usenet-remove-completed"
        value={str(u.remove_completed, 'off')}
        onChange={(event) => set('remove_completed', event.target.value || 'off')}
        options={USENET_REMOVE}
      />
    </Row>
  );
}

/** Audiobook torrent seeding & retention policies (#2415) */
export function AudiobookSeedingPolicies({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const ab = (settings.audiobooks || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('audiobooks', key, value);

  return (
    <div id="audiobook-seeding-goals">
      <Row
        field
        label={t('settings.common.sourcePanelsMore.seeding.seedRatioLabel', {
          defaultValue: 'Seed until a ratio of',
        })}
        htmlFor="audiobook-seed-ratio"
        help={t('settings.common.sourcePanelsMore.seeding.audiobookRatioHelp', {
          defaultValue:
            'Default 0 (seed indefinitely) to protect private audiobook trackers with strict hit-and-run rules.',
        })}
        more={SEED_MORE}
      >
        <DraftNumber
          store={store}
          id="audiobook-seed-ratio"
          min="0"
          step="0.1"
          placeholder="0"
          value={text(ab.seed_ratio_goal ?? 0)}
          save={(raw) => set('seed_ratio_goal', float(raw, 0))}
        />
      </Row>
      <Row
        field
        sub
        label={t('settings.common.sourcePanelsMore.seeding.hoursSeededLabel', {
          defaultValue: 'Or hours seeded',
        })}
        htmlFor="audiobook-seed-hours"
      >
        <DraftNumber
          store={store}
          id="audiobook-seed-hours"
          unit={t('settings.common.sourcePanelsMore.unit.hours', { defaultValue: 'hours' })}
          min="0"
          step="1"
          placeholder="0"
          value={text(ab.seed_time_goal_hours ?? 0)}
          save={(raw) => set('seed_time_goal_hours', integer(raw, 0))}
        />
      </Row>
      <Row
        sub
        label={t('settings.common.sourcePanelsMore.seeding.deleteClientCopyLabel', {
          defaultValue: "Also delete the client's copy",
        })}
        htmlFor="audiobook-seed-remove-data"
      >
        <Switch
          id="audiobook-seed-remove-data"
          checked={ab.seed_remove_data !== false}
          onChange={(event) => set('seed_remove_data', event.target.checked)}
        />
      </Row>
      <Row
        field
        sub
        label={t('settings.common.sourcePanelsMore.seeding.enforcedByLabel', {
          defaultValue: 'Enforced by',
        })}
        htmlFor="audiobook-seed-mode"
      >
        <Select
          id="audiobook-seed-mode"
          value={str(ab.seed_mode, 'soulsync')}
          onChange={(event) => set('seed_mode', event.target.value || 'soulsync')}
          options={SEED_MODES}
        />
      </Row>
    </div>
  );
}

/** Audiobook Usenet post-import cleanup (#2415) */
export function AudiobookUsenetPolicy({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const ab = (settings.audiobooks || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('audiobooks', key, value);

  return (
    <Row
      field
      id="audiobook-usenet-remove-completed-group"
      label={t('settings.common.sourcePanelsMore.usenet.audiobookImportedLabel', {
        defaultValue: 'When a book has imported',
      })}
      htmlFor="audiobook-usenet-remove-completed"
      help={t('settings.common.sourcePanelsMore.usenet.audiobookRemoveHelp', {
        defaultValue:
          'Audiobooks are copied into your library on import. Leave this off to keep jobs in your client, or clean them up once imported cleanly.',
      })}
    >
      <Select
        id="audiobook-usenet-remove-completed"
        value={str(ab.usenet_remove_completed, 'off')}
        onChange={(event) => set('usenet_remove_completed', event.target.value || 'off')}
        options={USENET_REMOVE}
      />
    </Row>
  );
}

// ── the usenet client ──

export function UsenetPanel({
  store,
  model = sourcesModel,
}: {
  store: SettingsStore;
  model?: SourcesModel;
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const u = (settings.usenet_client || {}) as Record<string, unknown>;
  const d = (settings.download_source || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('usenet_client', key, value);
  const dot = useModelDot(model, 'usenet');
  const type = str(u.type, 'sabnzbd');
  const key = str(u.api_key);
  const password = str(u.password);

  return (
    <Panel id="usenet-client-settings-container">
      <StatusDot id="usenet-client-status-dot" dot={dot} />
      <SheetGroup
        title={t('settings.common.sourcePanelsMore.connection', { defaultValue: 'Connection' })}
      />
      <SheetField
        label={t('settings.common.sourcePanelsMore.usenet.nameLabel', { defaultValue: 'Name' })}
        htmlFor="usenet-client-name"
        help={t('settings.common.sourcePanelsMore.usenet.nameHelp', {
          defaultValue:
            'Optional descriptive name for your default usenet client, such as Main SABnzbd.',
        })}
      >
        <TextField
          full
          id="usenet-client-name"
          placeholder={t('settings.common.sourcePanelsMore.usenet.namePlaceholder', {
            defaultValue: 'Default usenet client',
          })}
          value={str(u.name)}
          onChange={(event) => set('name', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.usenet.clientLabel', { defaultValue: 'Client' })}
        htmlFor="usenet-client-type"
        help={t('settings.common.sourcePanelsMore.usenet.clientHelp', {
          defaultValue: 'SABnzbd: default WebUI port 8080. NZBGet: default WebUI port 6789.',
        })}
        more={t('settings.common.sourcePanelsMore.usenet.clientMore', {
          defaultValue:
            'Where SoulSync sends NZBs once Prowlarr finds them. Pick one usenet downloader. SABnzbd signs in with an API key; NZBGet with a username and password.',
        })}
      >
        <Select
          id="usenet-client-type"
          value={type}
          onChange={(event) => set('type', event.target.value || 'sabnzbd')}
          options={[
            { value: 'sabnzbd', label: 'SABnzbd' },
            { value: 'nzbget', label: 'NZBGet' },
          ]}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.usenet.webuiUrlLabel', {
          defaultValue: 'WebUI URL',
        })}
        htmlFor="usenet-client-url"
      >
        <TextField
          full
          id="usenet-client-url"
          placeholder="http://localhost:8080"
          value={str(u.url)}
          onChange={(event) => set('url', event.target.value)}
        />
      </SheetField>
      {/* SABnzbd signs in with a key, NZBGet with a login */}
      <SheetField
        label={t('settings.common.sourcePanelsMore.apiKey', { defaultValue: 'API key' })}
        htmlFor="usenet-client-api-key"
        id="usenet-apikey-group"
        hidden={type !== 'sabnzbd'}
        help={secretNote(
          key,
          t('settings.common.sourcePanelsMore.usenet.apiKeyHelp', {
            defaultValue: 'In SABnzbd: Config, General, API Key. SABnzbd only.',
          }),
        )}
      >
        <SecretField
          id="usenet-client-api-key"
          placeholder={t('settings.common.sourcePanelsMore.usenet.apiKeyPlaceholder', {
            defaultValue: 'SABnzbd API key',
          })}
          value={key}
          onChange={(value) => set('api_key', value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.usenet.usernameLabel', {
          defaultValue: 'Username',
        })}
        htmlFor="usenet-client-username"
        id="usenet-username-group"
        hidden={type === 'sabnzbd'}
      >
        <TextField
          full
          id="usenet-client-username"
          placeholder={t('settings.common.sourcePanelsMore.usenet.usernamePlaceholder', {
            defaultValue: 'NZBGet WebUI username',
          })}
          value={str(u.username)}
          onChange={(event) => set('username', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.usenet.passwordLabel', {
          defaultValue: 'Password',
        })}
        htmlFor="usenet-client-password"
        id="usenet-password-group"
        hidden={type === 'sabnzbd'}
        help={secretNote(password)}
      >
        <SecretField
          id="usenet-client-password"
          placeholder={t('settings.common.sourcePanelsMore.usenet.passwordPlaceholder', {
            defaultValue: 'NZBGet WebUI password',
          })}
          value={password}
          onChange={(value) => set('password', value)}
        />
      </SheetField>

      <SheetGroup
        title={t('settings.common.sourcePanelsMore.whereItPutsThings', {
          defaultValue: 'Where it puts things',
        })}
      />
      <SheetField
        label={t('settings.common.sourcePanelsMore.usenet.categoryLabel', {
          defaultValue: 'Category or label',
        })}
        htmlFor="usenet-client-category"
        help={t('settings.common.sourcePanelsMore.usenet.categoryHelp', {
          defaultValue:
            'Default category for NZBs unless a library overrides it in Library Downloads.',
        })}
      >
        <CategoryInput
          id="usenet-client-category"
          store={store}
          value={str(u.category, 'soulsync')}
          save={(value) => set('category', value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanelsMore.usenet.completedLabel', {
          defaultValue: 'Completed downloads folder, as SoulSync sees it (optional)',
        })}
        htmlFor="usenet-download-path"
        help={t('settings.common.sourcePanelsMore.usenet.completedHelp', {
          defaultValue:
            "Where SoulSync reads finished NZB downloads in its own container path when different from the client's path.",
        })}
        more={
          <>
            {t('settings.common.sourcePanelsMore.usenet.completedMoreLead', {
              defaultValue: 'Where ',
            })}
            <strong>SoulSync</strong>
            {t('settings.common.sourcePanelsMore.usenet.completedMoreMid', {
              defaultValue:
                ' can read finished NZB downloads, in its own in-container path. Set it when SABnzbd or NZBGet writes that category to a folder (',
            })}
            <code>/data/downloads/music</code>
            {t('settings.common.sourcePanelsMore.usenet.completedMoreRest', {
              defaultValue:
                ') mounted here at a different path. SoulSync finds the release by name under this folder. Blank uses the Soulseek download folder and the music library folder.',
            })}
          </>
        }
      >
        <TextField
          full
          mono
          id="usenet-download-path"
          placeholder={t('settings.common.sourcePanelsMore.usenet.completedPlaceholder', {
            defaultValue: 'leave blank for the shared-volume default',
          })}
          value={str(d.usenet_download_path)}
          onChange={(event) =>
            store.set('download_source', 'usenet_download_path', event.target.value)
          }
        />
      </SheetField>
      <FieldNote>
        {t('settings.common.sourcePanelsMore.usenet.policiesNoteLead', {
          defaultValue: 'Post-import cleanup rules live under ',
        })}
        <strong>
          {t('settings.common.sourcePanelsMore.policies', { defaultValue: 'Policies' })}
        </strong>
        {t('settings.common.sourcePanelsMore.usenet.policiesNoteMid', {
          defaultValue: '. Per-library categories and paths live under ',
        })}
        <strong>
          {t('settings.common.sourcePanelsMore.libraryDownloads', {
            defaultValue: 'Library Downloads',
          })}
        </strong>
        .
      </FieldNote>
    </Panel>
  );
}

// ── YouTube ──

/** Chromium browsers seal their cookies with App-Bound Encryption on
 *  Windows, which yt-dlp cannot read (yt-dlp issue 10927) */
const ABE_BROWSERS = ['chrome', 'edge', 'brave', 'opera', 'vivaldi', 'chromium'];
const COOKIE_BROWSERS: Array<{ value: string; label: string }> = [
  {
    value: '',
    get label() {
      return i18nT('settings.common.sourcePanelsMore.youtube.cookieNone', {
        defaultValue: 'None (No cookies)',
      });
    },
  },
  { value: 'chrome', label: 'Chrome' },
  { value: 'firefox', label: 'Firefox' },
  { value: 'edge', label: 'Edge' },
  { value: 'brave', label: 'Brave' },
  { value: 'opera', label: 'Opera' },
  { value: 'safari', label: 'Safari' },
  {
    value: 'custom',
    get label() {
      return i18nT('settings.common.sourcePanelsMore.youtube.cookiePaste', {
        defaultValue: 'Paste cookies.txt (server / Docker)',
      });
    },
  },
];

interface YtdlpState {
  installed: string;
  installedWarn: boolean;
  latest: string;
  latestWarn: boolean;
  /** a newer build the daily check got ready for the next start */
  staged: string;
  badge: { hidden: boolean; title: string };
}

const YTDLP_LOADING: YtdlpState = {
  get installed() {
    return i18nT('settings.common.sourcePanelsMore.youtube.ytdlpLoading', {
      defaultValue: 'Loading...',
    });
  },
  installedWarn: false,
  get latest() {
    return i18nT('settings.common.sourcePanelsMore.youtube.ytdlpLoading', {
      defaultValue: 'Loading...',
    });
  },
  latestWarn: false,
  staged: '',
  badge: { hidden: true, title: '' },
};

export function YoutubePanel({
  store,
  model = sourcesModel,
  opened,
  active,
}: {
  store: SettingsStore;
  model?: SourcesModel;
  opened: number;
  active: boolean;
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const y = (settings.youtube || {}) as Record<string, unknown>;
  const d = (settings.download_source || {}) as Record<string, unknown>;
  const env = (settings._environment || {}) as Record<string, unknown>;
  const windows = !!env.windows;
  const set = (key: string, value: unknown) => store.set('youtube', key, value);

  const browser = str(y.cookies_browser);
  const transcode = y.transcode !== false;
  const codec = str(y.transcode_codec, 'mp3');
  const rawBitrate = str(y.transcode_bitrate, '320');
  // Opus tops out at 256 kbps: 320 is greyed out and falls to 256
  const bitrate = codec === 'opus' && rawBitrate === '320' ? '256' : rawBitrate;
  const [paste, setPaste] = useState('');

  // ── yt-dlp ──
  const channel = str(y.ytdlp_channel, 'nightly');
  const [ytdlp, setYtdlp] = useState<YtdlpState>(YTDLP_LOADING);
  const [updating, setUpdating] = useState(false);
  const [update, setUpdate] = useState<{ text: string; tone: Tone } | null>(null);
  const [detail, setDetail] = useState('');
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);

  async function loadYtdlp() {
    const loading = t('settings.common.sourcePanelsMore.youtube.ytdlpLoading', {
      defaultValue: 'Loading...',
    });
    setYtdlp((s) => ({ ...s, installed: loading, latest: loading }));
    try {
      const data = await json('/api/ytdlp/status?channel=' + encodeURIComponent(channel));
      // after an update the running yt-dlp and the one on disk differ until a
      // restart: say both, or a good update reads as "still behind"
      const pending = !!data.restart_pending;
      setYtdlp({
        installed: pending
          ? t('settings.common.sourcePanelsMore.youtube.ytdlpPending', {
              running: text(data.installed),
              installed: text(data.on_disk),
              defaultValue: '{{running}} running, {{installed}} installed. Restart to finish.',
            })
          : text(data.installed) ||
            t('settings.common.sourcePanelsMore.youtube.ytdlpNotInstalled', {
              defaultValue: 'Not installed',
            }),
        installedWarn: pending,
        // a PyPI outage is not "up to date"
        latest:
          text(data.latest) ||
          (data.lookup_error
            ? t('settings.common.sourcePanelsMore.youtube.ytdlpLookupError', {
                defaultValue: "Couldn't check: no connection to PyPI",
              })
            : t('settings.common.sourcePanelsMore.youtube.ytdlpUnknown', {
                defaultValue: 'Unknown',
              })),
        latestWarn: !!data.behind,
        staged: text(data.staged),
        badge: {
          hidden: !(data.behind || pending),
          title: pending
            ? t('settings.common.sourcePanelsMore.youtube.ytdlpBadgePending', {
                defaultValue: 'yt-dlp is updated on disk. Restart SoulSync to use it',
              })
            : data.staged
              ? t('settings.common.sourcePanelsMore.youtube.ytdlpBadgeStaged', {
                  defaultValue: 'A newer yt-dlp is ready. Restart SoulSync to use it',
                })
              : data.behind
                ? t('settings.common.sourcePanelsMore.youtube.ytdlpBadgeBehind', {
                    defaultValue: 'A newer yt-dlp is available',
                  })
                : '',
        },
      });
    } catch (error) {
      const unknown = t('settings.common.sourcePanelsMore.youtube.ytdlpUnknown', {
        defaultValue: 'Unknown',
      });
      setYtdlp((s) => ({ ...s, installed: unknown, latest: unknown }));
      console.error('yt-dlp status failed:', error);
    }
  }

  // read where it now lives: arriving on Sources, opening YouTube, and for
  // another channel
  useEffect(() => {
    if (active && opened) void loadYtdlp();
  }, [opened, active, channel]); // eslint-disable-line react-hooks/exhaustive-deps
  useOnOpen(model, 'youtube', () => void loadYtdlp());

  async function runUpdate() {
    setUpdating(true);
    setDetail('');
    setUpdate({
      text: t('settings.common.sourcePanelsMore.youtube.updateInstalling', {
        channel,
        defaultValue: 'Installing the newest {{channel}} build. This can take a minute...',
      }),
      tone: 'idle',
    });
    try {
      const data = await json('/api/ytdlp/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ channel }),
      });
      setUpdate({
        text:
          text(data.message) ||
          (data.success
            ? t('settings.common.sourcePanelsMore.youtube.updateDone', { defaultValue: 'Done.' })
            : t('settings.common.sourcePanelsMore.youtube.updateFailed', {
                defaultValue: 'Update failed.',
              })),
        tone: data.success ? (data.restart_required ? 'warn' : 'ok') : 'bad',
      });
      // pip's own words: each failure needs a different fix, and they say which
      if (data.detail) setDetail(text(data.detail));
      if (data.success) {
        toast(
          data.restart_required
            ? t('settings.common.sourcePanelsMore.youtube.updateToastRestart', {
                defaultValue: 'yt-dlp updated. Restart SoulSync to use it',
              })
            : text(data.message) ||
                t('settings.common.sourcePanelsMore.youtube.upToDate', {
                  defaultValue: 'Already up to date',
                }),
          data.restart_required ? 'info' : 'success',
        );
      } else {
        toast(
          t('settings.common.sourcePanelsMore.youtube.updateFailedToast', {
            defaultValue: 'yt-dlp update failed. See Settings for details',
          }),
          'error',
        );
      }
      void loadYtdlp();
    } catch (error) {
      setUpdate({
        text: t('settings.common.sourcePanelsMore.youtube.updateRequestFailed', {
          error: String(error),
          defaultValue: 'Update request failed: {{error}}',
        }),
        tone: 'bad',
      });
      toast(
        t('settings.common.sourcePanelsMore.youtube.updateFailedShort', {
          defaultValue: 'yt-dlp update failed',
        }),
        'error',
      );
    } finally {
      setUpdating(false);
    }
  }

  // each settings load forgets a half-pasted cookie file, as the page reload did
  useEffect(() => setPaste(''), [loads]);

  const abe = windows && ABE_BROWSERS.includes(browser);
  const browserLabel = COOKIE_BROWSERS.find((item) => item.value === browser)?.label || browser;

  return (
    <Panel id="youtube-settings-container" model={model}>
      <SheetGroup
        title={t('settings.common.sourcePanelsMore.youtube.cookiesTitle', {
          defaultValue: 'Cookies',
        })}
      />
      <SheetField
        label={t('settings.common.sourcePanelsMore.youtube.browserCookiesLabel', {
          defaultValue: 'Browser cookies',
        })}
        htmlFor="youtube-cookies-browser"
        help={t('settings.common.sourcePanelsMore.youtube.browserCookiesHelp', {
          defaultValue:
            'Only needed for private playlists, your Liked Music, age-gated videos and Premium audio. Public videos download fine with None.',
        })}
        more={
          <>
            {t('settings.common.sourcePanelsMore.youtube.browserCookiesMoreLead', {
              defaultValue:
                'Only needed for private playlists, your Liked Music, age-gated videos and Premium audio qualities. Public videos download fine with ',
            })}
            <strong>
              {t('settings.common.sourcePanelsMore.youtube.noneBold', { defaultValue: 'None' })}
            </strong>
            {t('settings.common.sourcePanelsMore.youtube.browserCookiesMoreMid', {
              defaultValue:
                '. Reading a browser only works when that browser is on the same machine as SoulSync, so on a server or in Docker choose ',
            })}
            <strong>
              {t('settings.common.sourcePanelsMore.youtube.pasteCookiesLabel', {
                defaultValue: 'Paste cookies.txt',
              })}
            </strong>
            {t('settings.common.sourcePanelsMore.youtube.browserCookiesMoreMid2', {
              defaultValue:
                '. On Windows, Chrome and the other Chromium browsers seal their cookies in a way yt-dlp cannot read at all: use ',
            })}
            <strong>Firefox</strong>
            {t('settings.common.sourcePanelsMore.youtube.browserCookiesMoreOr', {
              defaultValue: ' or ',
            })}
            <strong>
              {t('settings.common.sourcePanelsMore.youtube.pasteCookiesLabel', {
                defaultValue: 'Paste cookies.txt',
              })}
            </strong>
            .
          </>
        }
      >
        <Select
          id="youtube-cookies-browser"
          value={browser}
          onChange={(event) => set('cookies_browser', event.target.value)}
        >
          {COOKIE_BROWSERS.map(({ value, label }) => (
            <option key={value} value={value}>
              {/* marked, not disabled: a selected disabled option reads as ''
                  and the next save would wipe the setting */}
              {windows && ABE_BROWSERS.includes(value)
                ? t('settings.common.sourcePanelsMore.youtube.cookieWindowsUnsupported', {
                    label,
                    defaultValue: '{{label}} (not supported on Windows)',
                  })
                : label}
            </option>
          ))}
        </Select>
      </SheetField>
      <div id="youtube-cookie-abe-warning" role="status" hidden={!abe}>
        {abe ? (
          <Note>
            {t('settings.common.sourcePanelsMore.youtube.abeWarning', {
              browser: browserLabel,
              defaultValue:
                '{{browser}} seals its cookies with App-Bound Encryption on Windows, which yt-dlp cannot read. This will not work. Choose "Paste cookies.txt" instead, or "None" if you only download public videos.',
            })}
          </Note>
        ) : null}
      </div>
      <SheetField
        label={t('settings.common.sourcePanelsMore.youtube.pasteCookiesLabel', {
          defaultValue: 'Paste cookies.txt',
        })}
        htmlFor="youtube-cookies-paste"
        id="youtube-cookies-paste-group"
        hidden={browser !== 'custom'}
        help={t('settings.common.sourcePanelsMore.youtube.pasteCookiesHelp', {
          defaultValue:
            'For a server or Docker install with no browser on it. Paste the whole Netscape cookies.txt file.',
        })}
        more={
          <>
            {t('settings.common.sourcePanelsMore.youtube.pasteMoreLead', {
              defaultValue:
                'For server and Docker installs with no local browser. Paste a Netscape/Mozilla ',
            })}
            <code>cookies.txt</code>
            {t('settings.common.sourcePanelsMore.youtube.pasteMoreMid1', {
              defaultValue:
                '. Export it with a "Get cookies.txt LOCALLY" extension and paste the whole file: the ',
            })}
            <code># Netscape HTTP Cookie File</code>
            {t('settings.common.sourcePanelsMore.youtube.pasteMoreMid2', {
              defaultValue: ' header alone is not enough. Needed for private playlists like your ',
            })}
            <strong>
              {t('settings.common.sourcePanelsMore.youtube.likedMusic', {
                defaultValue: 'Liked Music',
              })}
            </strong>
            {t('settings.common.sourcePanelsMore.youtube.pasteMoreMid3', {
              defaultValue:
                ', and for Premium audio. Cookies expire now and then: paste again if YouTube stops working.',
            })}
          </>
        }
      >
        <TextArea
          id="youtube-cookies-paste"
          mono
          rows={6}
          // the saved file is never sent back (a secret, kept in a file): say
          // one is there, so a blank save is not mistaken for a wipe
          placeholder={
            y.cookies_file
              ? t('settings.common.sourcePanelsMore.youtube.pastePlaceholderSaved', {
                  defaultValue:
                    'A cookies.txt is saved. Paste again to replace it, or leave blank to keep it.',
                })
              : '# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t...\tNAME\tVALUE'
          }
          value={paste}
          onChange={(event) => {
            setPaste(event.target.value);
            set('cookies_paste', event.target.value);
          }}
        />
      </SheetField>

      <SheetGroup
        title={t('settings.common.sourcePanelsMore.youtube.downloadingTitle', {
          defaultValue: 'Downloading',
        })}
      />
      <Row
        field
        label={t('settings.common.sourcePanelsMore.youtube.downloadDelayLabel', {
          defaultValue: 'Download delay',
        })}
        htmlFor="youtube-download-delay"
        help={t('settings.common.sourcePanelsMore.youtube.downloadDelayHelp', {
          defaultValue:
            'Time between YouTube downloads, so YouTube does not take SoulSync for a bot. Default 3.',
        })}
      >
        <DraftNumber
          store={store}
          id="youtube-download-delay"
          unit={t('settings.common.sourcePanelsMore.unit.seconds', { defaultValue: 'seconds' })}
          min="0"
          max="30"
          step="1"
          placeholder="3"
          value={text(y.download_delay ?? 3)}
          save={(raw) => set('download_delay', parseInt(raw, 10) || 3)}
        />
      </Row>
      <Row
        label={t('settings.common.sourcePanelsMore.youtube.albumBundleLabel', {
          defaultValue: 'Download whole albums from YouTube Music',
        })}
        htmlFor="youtube-album-bundle"
        help={t('settings.common.sourcePanelsMore.youtube.albumBundleHelp', {
          defaultValue:
            "For an album, find the album itself on YouTube Music and download its playlist, instead of searching for each song. Helps with albums whose songs never show up in a song search. The artist and album title must both match; if they don't, SoulSync searches track by track as usual. Some albums need YouTube Music Premium cookies. Off by default.",
        })}
      >
        {/* #1851: it lives in download_source because the album flow reads it */}
        <Switch
          id="youtube-album-bundle"
          checked={d.youtube_album_bundle === true}
          onChange={(event) =>
            store.set('download_source', 'youtube_album_bundle', event.target.checked)
          }
        />
      </Row>
      <Row
        label={t('settings.common.sourcePanelsMore.youtube.transcodeLabel', {
          defaultValue: 'Re-encode YouTube audio',
        })}
        htmlFor="youtube-transcode"
        help={t('settings.common.sourcePanelsMore.youtube.transcodeHelp', {
          defaultValue:
            'YouTube serves Opus or AAC, not FLAC or MP3. With this on, the quality list must include the converted format (default MP3 320). With it off, add Opus or AAC to the list, or turn Fallback on.',
        })}
      >
        <Switch
          id="youtube-transcode"
          checked={transcode}
          onChange={(event) => set('transcode', event.target.checked)}
        />
      </Row>
      <div id="youtube-transcode-options" hidden={!transcode}>
        <Row
          field
          sub
          label={t('settings.common.sourcePanelsMore.youtube.codecLabel', {
            defaultValue: 'Codec',
          })}
          htmlFor="youtube-transcode-codec"
        >
          <Select
            id="youtube-transcode-codec"
            value={codec}
            onChange={(event) => {
              const next = event.target.value || 'mp3';
              // the bitrate the field shows goes with it: a stored 320 under Opus
              // shows 256, and the old page's save wrote what it showed
              store.patch('youtube', {
                transcode_codec: next,
                transcode_bitrate: next === 'opus' && bitrate === '320' ? '256' : bitrate,
              });
            }}
            options={[
              { value: 'mp3', label: 'MP3' },
              { value: 'opus', label: 'Opus' },
              { value: 'aac', label: 'AAC (M4A)' },
            ]}
          />
        </Row>
        <Row
          field
          sub
          label={t('settings.common.sourcePanelsMore.youtube.bitrateLabel', {
            defaultValue: 'Bitrate',
          })}
          htmlFor="youtube-transcode-bitrate"
        >
          <Select
            id="youtube-transcode-bitrate"
            value={bitrate}
            onChange={(event) => set('transcode_bitrate', event.target.value || '320')}
            options={[
              { value: '320', label: '320 kbps', disabled: codec === 'opus' },
              { value: '256', label: '256 kbps' },
              { value: '192', label: '192 kbps' },
              { value: '128', label: '128 kbps' },
            ]}
          />
        </Row>
      </div>

      {/* the yt-dlp updater lives with YouTube: it is what breaks YouTube
          downloads when it goes stale */}
      <SheetGroup title="yt-dlp">
        <span
          id="ytdlp-hint-badge"
          hidden={ytdlp.badge.hidden}
          title={ytdlp.badge.title || undefined}
        >
          <StatusWords tone="warn">
            {ytdlp.badge.title
              ? t('settings.common.sourcePanelsMore.youtube.needsLook', {
                  defaultValue: 'Needs a look',
                })
              : ''}
          </StatusWords>
        </span>
      </SheetGroup>
      <Row
        label={t('settings.common.sourcePanelsMore.youtube.installedLabel', {
          defaultValue: 'Installed',
        })}
      >
        <Value id="ytdlp-installed" tone={ytdlp.installedWarn ? 'warn' : undefined}>
          {ytdlp.installed}
        </Value>
      </Row>
      <Row
        label={t('settings.common.sourcePanelsMore.youtube.newestAvailableLabel', {
          defaultValue: 'Newest available',
        })}
      >
        <Value id="ytdlp-latest" tone={ytdlp.latestWarn ? 'warn' : undefined}>
          {ytdlp.latest}
        </Value>
      </Row>
      <Row
        field
        label={t('settings.common.sourcePanelsMore.youtube.releaseChannelLabel', {
          defaultValue: 'Release channel',
        })}
        htmlFor="ytdlp-channel"
        help={t('settings.common.sourcePanelsMore.youtube.releaseChannelHelp', {
          defaultValue:
            "YouTube changes how it serves video far more often than yt-dlp cuts a stable release, so nightly is what actually keeps downloads working. Stable is there if you'd rather move slowly.",
        })}
      >
        <Select
          id="ytdlp-channel"
          value={channel}
          onChange={(event) => set('ytdlp_channel', event.target.value)}
          options={[
            {
              value: 'nightly',
              label: t('settings.common.sourcePanelsMore.youtube.channelNightly', {
                defaultValue: 'Nightly (recommended)',
              }),
            },
            {
              value: 'stable',
              label: t('settings.common.sourcePanelsMore.youtube.channelStable', {
                defaultValue: 'Stable',
              }),
            },
          ]}
        />
      </Row>
      <Row
        label={t('settings.common.sourcePanelsMore.youtube.autoUpdateLabel', {
          defaultValue: 'Keep yt-dlp up to date',
        })}
        htmlFor="ytdlp-auto-update"
        help={t('settings.common.sourcePanelsMore.youtube.autoUpdateHelp', {
          defaultValue:
            "Looks for a newer build once a day and gets it ready. It's used after the next restart, and SoulSync goes back to the one you have if the new one doesn't start. Off by default.",
        })}
      >
        <Switch
          id="ytdlp-auto-update"
          checked={y.ytdlp_auto_update === true}
          onChange={(event) => set('ytdlp_auto_update', event.target.checked)}
        />
      </Row>
      <Say id="ytdlp-staged" hidden={!ytdlp.staged} tone="ok">
        {ytdlp.staged
          ? t('settings.common.sourcePanelsMore.youtube.stagedReady', {
              version: ytdlp.staged,
              defaultValue:
                "A newer version is ready ({{version}}). It's used after the next restart.",
            })
          : null}
      </Say>
      <ActionRow
        label={t('settings.common.sourcePanelsMore.youtube.updateLabel', {
          defaultValue: 'Update yt-dlp',
        })}
        help={t('settings.common.sourcePanelsMore.youtube.updateHelp', {
          defaultValue:
            'When YouTube downloads start failing with 403 Forbidden, an out-of-date yt-dlp is nearly always why. An update takes effect only after you restart SoulSync: the running process keeps the version it loaded at startup.',
        })}
      >
        <Btn
          id="ytdlp-update-btn"
          small
          busy={updating}
          disabled={updating}
          onClick={() => void runUpdate()}
        >
          {updating
            ? t('settings.common.sourcePanelsMore.youtube.updating', {
                defaultValue: 'Updating...',
              })
            : t('settings.common.sourcePanelsMore.youtube.updateLabel', {
                defaultValue: 'Update yt-dlp',
              })}
        </Btn>
      </ActionRow>
      <Say id="ytdlp-status" hidden={!update} tone={update?.tone}>
        {update?.text}
      </Say>
      <Pre id="ytdlp-detail" hidden={!detail}>
        {detail}
      </Pre>
      <SourceCooldown store={store} source="youtube" name="YouTube" model={model} />
    </Panel>
  );
}

/** the panels of the last slots in #source-config-home, by part */
export function MoreSourcePanels({ store, part, opened, active }: SettingsTabProps) {
  if (part === 'youtube') return <YoutubePanel store={store} opened={opened} active={active} />;
  if (part === 'torrent-usenet') {
    return (
      <>
        <TorrentPanel store={store} />
        <UsenetPanel store={store} />
      </>
    );
  }
  if (part === 'prowlarr-torrent-usenet') {
    return (
      <>
        <ProwlarrPanel store={store} />
        <TorrentPanel store={store} />
        <UsenetPanel store={store} />
      </>
    );
  }
  return null;
}

export const MORE_SOURCE_PARTS = ['youtube', 'torrent-usenet', 'prowlarr-torrent-usenet'];
