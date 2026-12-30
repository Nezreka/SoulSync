/**
 * Downloads > Sources (settings-bic DESIGN.md section 5): where downloads come
 * from and in what order. One list per kind (music, video, audiobooks): the
 * order itself, the sources not used under it, the indexers, and each source's
 * settings in the side sheet.
 *
 * It draws the sources model (sources-model.ts), which is unchanged: a source
 * is on by being in the order, music and audiobooks save with the page, video
 * saves at once.
 */

import { type ReactNode, useEffect, useState, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { useSidesOff } from '@/platform/features';

import type { SettingsTabProps } from '../../host';
import type { SettingsStore } from '../../settings-store';

import { KindSwitch, shownKinds } from '../../kinds';
import { nav } from '../../nav';
import {
  Btn,
  Card,
  KindBar,
  KindSay,
  Mark,
  type OrderChange,
  type OrderItem,
  OrderList,
  type PoolItem,
  Row,
  SectionLabel,
  Sheet,
  SheetFootSay,
  StatusWords,
  type Tone,
} from '../../ui';
import { AudiobookMarketplaceCard } from '../library-audiobooks';
import { SourcePanels } from '../source-panels';
import { MoreSourcePanels } from '../source-panels-more';
import {
  CHAIN_KINDS,
  type ChainKind,
  DLCHAIN_GROUPS,
  SOURCE_CONFIG_ID_BY_SRC,
  type SourcesModel,
  chainUses,
  sourcesModel,
} from '../sources-model';
import { AlbumOrder } from './album-order';
import { downloadRoutingStore } from './download-routing-store';
import {
  KIND_WORD,
  changeText,
  dropText,
  orderText,
  lookOf,
  roleText,
  statusOf,
  usedIn,
} from './words';

type ShellFns = Window & {
  probeSourceOnOpen?: (id: string) => void;
  landPendingSettingsSave?: () => void;
  _settingsAutosaveOff?: boolean;
  showToast?: (
    message: string,
    type?: string,
    context?: string | number | null,
    opts?: { action?: { label: string; run: () => void } },
  ) => void;
};
const shell = () => window as unknown as ShellFns;

function useModel(model: SourcesModel) {
  return useSyncExternalStore(model.subscribe, model.getState);
}

export function SourceMark({ id, size }: { id: string; size?: 'sm' | 'lg' }) {
  const look = lookOf(id);
  return (
    <Mark
      src={look.logo}
      pad={look.pad}
      invert={look.invert}
      icon={look.icon}
      brand={look.brand}
      size={size}
    />
  );
}

const KIND_OPTIONS = (Object.keys(CHAIN_KINDS) as ChainKind[]).map((kind) => ({
  value: kind,
  get label() {
    return CHAIN_KINDS[kind].label;
  },
}));

/** the orders of the sides this server runs (a chain is labelled as its side) */
const chainsOn = <T extends { label: string }>(chains: T[], off: string[]) =>
  chains.filter((chain) => !off.includes(chain.label.toLowerCase()));

const ORDER_HINT: Record<ChainKind, string> = {
  get music() {
    return i18nT('settings.downloads.sources.orderHintMusic', {
      defaultValue: 'Tried from the top. The next one only runs when the one above finds nothing.',
    });
  },
  get video() {
    return i18nT('settings.downloads.sources.orderHintVideo', {
      defaultValue:
        'Tried from the top. The next one only runs when the one above finds nothing. This order saves at once.',
    });
  },
  get audiobooks() {
    return i18nT('settings.downloads.sources.orderHintAudiobooks', {
      defaultValue:
        'Asked from the top. A book is fetched as a whole folder, so this decides who is asked first.',
    });
  },
  get games() {
    return i18nT('settings.downloads.sources.orderHintGames', {
      defaultValue:
        'Tried from the top. Every acquired ROM enters the DAT hash-verification gate before filing. This order saves at once.',
    });
  },
};

/** how many sources in the music order the server will skip until they are set up */
export function useSourcesAttention(model: SourcesModel = sourcesModel): number {
  const count = () => {
    const state = model.getState();
    return state.music.filter((id) => state.unready[id]).length;
  };
  return useSyncExternalStore(model.subscribe, count, () => 0);
}

/** the server's fresh word on which sources are set up, after a sheet closes */
async function refreshReadiness(store: SettingsStore, model: SourcesModel) {
  try {
    const fresh = (await (await fetch('/api/settings')).json()) as Record<string, unknown> | null;
    if (!fresh || typeof fresh !== 'object' || fresh.error || !fresh._source_status) return;
    model.load({
      ...store.getState().settings,
      _source_status: fresh._source_status as Record<string, unknown>,
    });
  } catch {
    // the next settings load says it
  }
  void downloadRoutingStore.loadRouting();
}

// ── the sheet ──

export function SourceSheet({
  store,
  model = sourcesModel,
}: {
  store: SettingsStore;
  model?: SourcesModel;
}) {
  const { t } = useTranslation();
  const state = useModel(model);
  // where a source is used follows the settings too (the audiobook order)
  useSyncExternalStore(store.subscribe, () => store.getState().settings);
  const id = state.open;
  const [testing, setTesting] = useState(false);
  const [answer, setAnswer] = useState<{ tone: Tone; text: string }>({ tone: 'idle', text: '' });

  // open: what is known is shown, and the source is probed (Qobuz's sign-in)
  useEffect(() => {
    if (!id) return;
    if (!document.getElementById(SOURCE_CONFIG_ID_BY_SRC[id] || '')) {
      model.closeModal();
      return;
    }
    const known = model.getState();
    const dot = known.status[id] || 'unknown';
    setAnswer(
      known.said[id] && dot !== 'unknown' ? statusOf(id, known) : { tone: 'idle', text: '' },
    );
    setTesting(false);
    try {
      shell().probeSourceOnOpen?.(id);
    } catch {
      // a probe that throws must not stop the sheet
    }
  }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  /** an edit made seconds ago would sit on the 2 s autosave: land it now */
  async function land() {
    shell().landPendingSettingsSave?.();
    if (shell()._settingsAutosaveOff !== true && store.hasPending()) await store.flush();
  }

  function close() {
    model.closeModal();
    // then ask the server again whether it is set up, so "Needs setup" goes
    // without a reload
    void land().then(() => refreshReadiness(store, model));
  }

  async function test() {
    if (!id) return;
    if (!model.canTest(id)) {
      setAnswer({
        tone: 'idle',
        text: t('settings.downloads.sources.noConnectionTest', {
          defaultValue: 'This source has no connection test.',
        }),
      });
      return;
    }
    setTesting(true);
    // what is typed is what gets tested
    await land();
    const dot = (await model.testOne(id)) || 'fail';
    const said = statusOf(id, model.getState());
    const good = dot === 'ok' || dot === 'warn';
    setAnswer({
      tone: said.tone,
      text: model.getState().said[id]
        ? said.text
        : good
          ? t('settings.downloads.sources.connected', { defaultValue: 'Connected.' })
          : t('settings.downloads.sources.connectionFailed', {
              defaultValue: 'Connection failed.',
            }),
    });
    setTesting(false);
  }

  const off = useSidesOff();
  const uses = id ? chainUses(id, chainsOn(model.chains(), off)) : [];
  const sub = !id
    ? ''
    : id === 'prowlarr'
      ? t('settings.downloads.sources.prowlarrSub', {
          defaultValue: 'Searched by Torrent and Usenet',
        })
      : uses.length
        ? usedIn(uses).replaceAll(', ', ' · ')
        : t('settings.downloads.sources.notInOrder', { defaultValue: 'Not in an order yet' });
  const status = id ? statusOf(id, state, { inOrder: state.music.includes(id) }) : null;

  return (
    <Sheet
      open={!!id}
      onClose={close}
      id="source-config-modal"
      title={
        id
          ? lookOf(id).name
          : t('settings.downloads.sources.sheetFallbackTitle', { defaultValue: 'Source' })
      }
      titleId="src-modal-title"
      sub={<span id="src-modal-sub">{sub}</span>}
      mark={
        <span id="src-modal-icon" data-src={id || undefined}>
          {id ? <SourceMark id={id} /> : null}
        </span>
      }
      status={
        status ? (
          <span id="src-modal-meta">
            <StatusWords tone={status.tone}>{status.text}</StatusWords>
          </span>
        ) : null
      }
      bodyId="src-modal-body"
      bodyClass="src-modal-open"
      foot={
        <>
          <Btn
            id="src-modal-test"
            icon="refresh"
            busy={testing}
            hidden={!!id && !model.canTest(id)}
            onClick={() => void test()}
          >
            {testing
              ? t('settings.downloads.sources.testing', { defaultValue: 'Testing…' })
              : t('settings.downloads.sources.testConnection', {
                  defaultValue: 'Test connection',
                })}
          </Btn>
          <SheetFootSay>
            <StatusWords id="src-modal-result" tone={testing ? 'busy' : answer.tone} live>
              {testing
                ? t('settings.downloads.sources.testing', { defaultValue: 'Testing…' })
                : answer.text}
            </StatusWords>
          </SheetFootSay>
          <Btn kind="primary" onClick={close}>
            {t('settings.downloads.sources.btnDone', { defaultValue: 'Done' })}
          </Btn>
        </>
      }
    />
  );
}

/** every source's settings panel, parked hidden until its sheet opens (the
 *  open one moves itself into the sheet's body, source-panels.tsx Panel).
 *  Prowlarr renders directly on the Downloads > Indexers pill (#2415). */
export function SourcePanelsHome(props: SettingsTabProps) {
  return (
    <div id="source-config-home" hidden>
      <SourcePanels {...props} part="soulseek" />
      <SourcePanels {...props} part="tidal-qobuz" />
      <SourcePanels {...props} part="hifi" />
      <SourcePanels {...props} part="deezer-soundcloud-lidarr" />
      <MoreSourcePanels {...props} part="youtube" />
      <MoreSourcePanels {...props} part="torrent-usenet" />
    </div>
  );
}

// ── the view ──

export function SourcesView({
  store,
  opened,
  active,
  model = sourcesModel,
}: SettingsTabProps & { model?: SourcesModel }) {
  const { t } = useTranslation();
  const state = useModel(model);
  const settings = useSyncExternalStore(store.subscribe, () => store.getState().settings);
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);

  // each settings load re-reads the open order (the audiobook order is a
  // settings key)
  useEffect(() => {
    if (loads) void model.loadChain();
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps

  // arriving: the statuses fill once, and the video order (video.db can
  // change from the video side) is read again
  useEffect(() => {
    if (!active || !opened) return;
    model.autoTestOnce();
    void model.loadChain();
    void model.loadVideoChain();
  }, [opened, active]); // eslint-disable-line react-hooks/exhaustive-deps

  const kind = state.kind;
  const spec = CHAIN_KINDS[kind];
  const all = spec.sources();
  const full = state.order;
  const order = full.filter((id) => all.includes(id));
  // an id this page does not know stays in the saved order, after the known ones
  const unknown = full.filter((id) => !all.includes(id));
  // grouped as the kinds of source are: peer-to-peer, streaming, video, indexers
  const grouped = [...DLCHAIN_GROUPS.flatMap((group) => group.ids), ...all];
  const unused = [...new Set(grouped)].filter((id) => all.includes(id) && !order.includes(id));
  const unready = kind === 'music' ? state.unready : {};
  const off = useSidesOff();
  const chains = chainsOn(model.chains(), off);
  const hasPanel = (id: string) => !!SOURCE_CONFIG_ID_BY_SRC[id];

  function change(next: string[], what: OrderChange) {
    // a friend can be away for days: never the only place to look
    if (next.length && next.every((id) => id === 'friend')) {
      shell().showToast?.(
        t('settings.downloads.sources.toastKeepOwnSource', {
          defaultValue: 'Keep one source of your own beside friend servers.',
        }),
        'info',
      );
      return;
    }
    const previous = full.slice();
    model.commit([...next, ...unknown]);
    shell().showToast?.(changeText(kind, what, next), 'success', null, {
      action: {
        label: t('common.action.undo', { defaultValue: 'Undo' }),
        // the same save, with the order it had
        run: () => {
          if (model.getState().kind !== kind) model.switchChain(kind);
          model.commit(previous);
        },
      },
    });
  }

  const settingsButton = (id: string): ReactNode => {
    if (id === 'friend' || id === 'plugin')
      return (
        <Btn
          kind="ghost"
          small
          icon="gear"
          aria-label={t('settings.downloads.sources.ariaSourceSettings', {
            defaultValue: '{{name}} settings',
            name: lookOf(id).name,
          })}
          onClick={() => nav.go(id === 'friend' ? 'devices' : 'plugins')}
        >
          {t('settings.downloads.sources.btnSettings', { defaultValue: 'Settings' })}
        </Btn>
      );
    if (!hasPanel(id)) return null;
    return unready[id] ? (
      <Btn
        kind="primary"
        small
        data-open-source={id}
        aria-label={t('settings.downloads.sources.ariaSetUpSource', {
          defaultValue: 'Set up {{name}}',
          name: lookOf(id).name,
        })}
        onClick={() => model.openModal(id)}
      >
        {t('settings.downloads.sources.btnSetUp', { defaultValue: 'Set up' })}
      </Btn>
    ) : (
      <Btn
        kind="ghost"
        small
        icon="gear"
        data-open-source={id}
        aria-label={t('settings.downloads.sources.ariaSourceSettings', {
          defaultValue: '{{name}} settings',
          name: lookOf(id).name,
        })}
        onClick={() => model.openModal(id)}
      >
        {t('settings.downloads.sources.btnSettings', { defaultValue: 'Settings' })}
      </Btn>
    );
  };

  const items: OrderItem[] = order.map((id) => ({
    id,
    name: lookOf(id).name,
    mark: <SourceMark id={id} />,
    status: statusOf(id, { ...state, unready }, { inOrder: true }),
    warn: !!unready[id],
    action: settingsButton(id),
    menu: [
      ...(hasPanel(id)
        ? [
            {
              key: 'settings',
              label: unready[id]
                ? t('settings.downloads.sources.btnSetUp', { defaultValue: 'Set up' })
                : t('settings.downloads.sources.btnSettings', { defaultValue: 'Settings' }),
              icon: 'gear' as const,
              onSelect: () => model.openModal(id),
            },
          ]
        : []),
      ...(model.canTest(id)
        ? [
            {
              key: 'test',
              label: t('settings.downloads.sources.btnTest', { defaultValue: 'Test' }),
              icon: 'refresh' as const,
              onSelect: () => void model.testOne(id),
            },
          ]
        : []),
    ],
  }));

  const pool: PoolItem[] = unused.map((id) => {
    const look = lookOf(id);
    const elsewhere = chainUses(
      id,
      chains.filter((chain) => chain.label !== spec.label),
    );
    return {
      id,
      name: look.name,
      mark: <SourceMark id={id} size="sm" />,
      line:
        id === 'friend'
          ? t('settings.downloads.sources.poolFriendLine', {
              defaultValue: 'Asked last by itself once you search a friend. Add it to ask sooner.',
            })
          : id === 'plugin'
            ? t('settings.downloads.sources.poolPluginLine', {
                defaultValue:
                  'Asked last by itself once a plugin finds downloads. Add it to ask sooner.',
              })
            : `${look.group} · ${elsewhere.length ? usedIn(elsewhere) : statusOf(id, state).text}`,
      action: hasPanel(id) ? (
        <Btn
          kind="ghost"
          small
          iconOnly
          icon="gear"
          data-open-source={id}
          aria-label={t('settings.downloads.sources.ariaSourceSettings', {
            defaultValue: '{{name}} settings',
            name: look.name,
          })}
          onClick={() => model.openModal(id)}
        />
      ) : null,
    };
  });

  const word = KIND_WORD[kind];
  const savedUrl = settings.prowlarr?.url;
  const prowlarrUrl = typeof savedUrl === 'string' ? savedUrl.trim() : '';
  const prowlarr = statusOf('prowlarr', state);

  return (
    <>
      <div id="download-chain-widget" data-kind={kind}>
        <KindBar>
          <KindSwitch
            id="dlchain-tabs"
            label={t('settings.downloads.sources.orderSwitchLabel', {
              defaultValue: 'Which downloads this order is for',
            })}
            value={kind}
            options={KIND_OPTIONS}
            panel="dlchain-panel"
            onChange={(next) => model.switchChain(next)}
          />
          <KindSay>
            {shownKinds(KIND_OPTIONS, kind, off).length > 1
              ? t('settings.downloads.sources.kindSayShared', {
                  defaultValue: 'Each has its own order. Accounts and clients are shared.',
                })
              : null}
          </KindSay>
          <Btn
            id="test-all-sources-btn"
            icon="refresh"
            busy={state.testingAll}
            title={t('settings.downloads.sources.testAllTitle', {
              defaultValue: 'Checks every source in use and every configured connection',
            })}
            onClick={() => void model.testAll()}
          >
            {state.testingAll
              ? t('settings.downloads.sources.testing', { defaultValue: 'Testing…' })
              : t('settings.downloads.sources.testAllSources', {
                  defaultValue: 'Test all sources',
                })}
          </Btn>
        </KindBar>

        <div
          id="dlchain-panel"
          role="tabpanel"
          aria-label={t('settings.downloads.sources.orderPanelAria', {
            defaultValue: '{{label}} download order',
            label: spec.label,
          })}
        >
          <SectionLabel
            title={t('settings.page.headings.downloadOrder', { defaultValue: 'Download order' })}
            hint={ORDER_HINT[kind]}
          />
          <OrderList
            label={t('settings.downloads.sources.orderListLabel', {
              defaultValue: 'Download order for {{word}}',
              word,
            })}
            items={items}
            role={(id, index, live) => roleText(kind, id, index, live, unready)}
            dropText={(id, index) => dropText(kind, id, index)}
            afterText={(live) => orderText(kind, live)}
            onChange={change}
            pool={pool}
            poolHead={
              <SectionLabel
                title={t('settings.downloads.sources.notUsedTitle', {
                  defaultValue: 'Not used for {{word}}',
                  word,
                })}
                hint={t('settings.downloads.sources.notUsedHint', {
                  defaultValue:
                    'Set one up any time. It only downloads once you add it to the order.',
                })}
              />
            }
            poolEmpty={t('settings.downloads.sources.poolEmpty', {
              defaultValue: 'Every source is in the {{word}} order.',
              word,
            })}
            removeLabel={t('settings.downloads.sources.removeLabel', {
              defaultValue: 'Stop using for {{word}}',
              word,
            })}
            keepText={t('settings.downloads.sources.keepOneSource', {
              defaultValue: 'Keep at least one source',
            })}
            menuBodyClass="stg-menu-open"
          />
        </div>
      </div>

      {/* whole albums can take the music sources in their own order */}
      <div hidden={kind !== 'music'}>
        <AlbumOrder store={store} music={state.music} />
      </div>

      {/* Audible marketplace storefront: where audiobook catalogues come from */}
      <div hidden={kind !== 'audiobooks'}>
        <SectionLabel
          title={t('settings.downloads.sources.audiobookCatalogTitle', {
            defaultValue: 'Audiobook catalogue',
          })}
          hint={t('settings.downloads.sources.audiobookCatalogHint', {
            defaultValue: 'Only books use this',
          })}
        />
        <AudiobookMarketplaceCard store={store} />
      </div>

      <SectionLabel
        title={t('settings.downloads.sources.sharedInfraTitle', {
          defaultValue: 'Shared download infrastructure',
        })}
        hint={t('settings.downloads.sources.sharedInfraHint', {
          defaultValue:
            'Clients, indexers, and per-library overrides are configured once and shared across Music, Video, Audiobooks, and Games',
        })}
      />
      <Card>
        <Row
          field
          mark={<SourceMark id="torrent" size="sm" />}
          label={t('settings.downloads.sources.downloadClientsLabel', {
            defaultValue: 'Download clients',
          })}
          help={t('settings.downloads.sources.downloadClientsHelp', {
            defaultValue:
              'Manage all default and additional Torrent & Usenet client connections in one place.',
          })}
        >
          <Btn small kind="ghost" onClick={() => nav.go('downloads', 'clients')}>
            {t('settings.downloads.sources.btnOpenClients', { defaultValue: 'Open Clients' })}
          </Btn>
        </Row>
        <Row
          field
          mark={<SourceMark id="prowlarr" size="sm" />}
          label={t('settings.downloads.sources.indexersLabel', {
            defaultValue: 'Indexers (Prowlarr)',
          })}
          help={
            prowlarrUrl ||
            t('settings.downloads.sources.indexersNotSetUp', {
              defaultValue: 'Not set up yet, searched by Torrent and Usenet',
            })
          }
        >
          <StatusWords tone={prowlarr.tone}>{prowlarr.text}</StatusWords>
          <Btn
            kind="ghost"
            small
            icon="gear"
            data-open-source="prowlarr"
            aria-label={t('settings.downloads.sources.ariaOpenIndexers', {
              defaultValue: 'Open Indexers settings',
            })}
            onClick={() => nav.go('downloads', 'indexers')}
          >
            {t('settings.downloads.sources.btnOpenIndexers', { defaultValue: 'Open Indexers' })}
          </Btn>
        </Row>
        <Row
          field
          label={t('settings.downloads.sources.perLibraryLabel', {
            defaultValue: 'Per-library source and client overrides',
          })}
          help={t('settings.downloads.sources.perLibraryHelp', {
            defaultValue:
              'Override source priority, client assignments, indexers, categories, and save paths for individual libraries.',
          })}
        >
          <Btn small kind="ghost" onClick={() => nav.go('downloads', 'libraries')}>
            {t('settings.downloads.sources.btnOpenLibraryDownloads', {
              defaultValue: 'Open Library Downloads',
            })}
          </Btn>
        </Row>
      </Card>
    </>
  );
}
