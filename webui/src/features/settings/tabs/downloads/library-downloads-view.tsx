/**
 * Downloads > Library Downloads (#2415): one centralized view showing the
 * complete, effective download configuration for every library (Music,
 * Audiobooks, and every Movie & TV library) with clear Inherited vs Custom
 * provenance and a consistent Configure sheet backed by the real underlying
 * config (no duplicate or competing settings).
 */

import { useEffect, useState, useSyncExternalStore } from 'react';

import { useSidesOff } from '@/platform/features';

import type { SettingsStore } from '../../settings-store';

import { KindSwitch, shownKinds } from '../../kinds';
import { nav } from '../../nav';
import {
  Btn,
  Card,
  FieldNote,
  KindBar,
  KindSay,
  Note,
  Row,
  Select,
  Sheet,
  SheetField,
  SheetFootSay,
  SheetGroup,
  StatusWords,
  Switch,
  Tag,
  TextField,
  type Tone,
} from '../../ui';
import s from '../../ui/settings.module.css';
import { gamesSettingsStore } from '../games-settings';
import { AudiobookCategoryFields } from '../library-audiobooks';
import { type SourcesModel, audiobookActiveOf, fetchJson, sourcesModel } from '../sources-model';
import { useVideoDownloads, videoDownloads } from '../video-downloads';
import {
  type Client,
  type ClientKind,
  type DownloadRoutingStore,
  type LibraryRouting,
  type ProwlarrIndexer,
  downloadRoutingStore,
  findIndexerConflicts,
  librariesOn,
  libraryIndexerIds,
  mediaBucket,
  parseIndexerIds,
  shownLibraries,
  typeLabel,
  useDownloadRouting,
} from './download-routing-store';
import { nameOf } from './words';

type MediaFilter = 'all' | 'music' | 'audiobooks' | 'video' | 'games';

const FILTERS: Array<{ value: MediaFilter; label: string }> = [
  { value: 'all', label: 'All libraries' },
  { value: 'music', label: 'Music' },
  { value: 'audiobooks', label: 'Audiobooks' },
  { value: 'video', label: 'Movies & TV' },
  { value: 'games', label: 'Games' },
];

const VIDEO_SOURCES: Array<[string, string]> = [
  ['soulseek', 'Soulseek'],
  ['usenet', 'Usenet'],
  ['torrent', 'Torrent'],
  ['extto', 'External'],
  ['friend', 'Friend servers'],
];

const text = (v: unknown) => (typeof v === 'string' ? v : '');

function mediaBadgeLabel(lib: LibraryRouting): string {
  const bucket = mediaBucket(lib);
  if (bucket === 'music') return 'Music';
  if (bucket === 'audiobooks') return 'Audiobooks';
  if (lib.kind === 'show' || lib.key === 'tv') return 'TV';
  return 'Movies';
}

function clientDisplayName(
  clients: Record<ClientKind, Client[]>,
  kind: ClientKind,
  id: string,
): { name: string; isCustom: boolean } {
  const cid = id && id !== 'default' ? id : 'default';
  const found = clients[kind].find((c) => c.id === cid) || clients[kind].find((c) => c.is_default);
  if (!found)
    return { name: cid === 'default' ? 'Not configured' : cid, isCustom: cid !== 'default' };
  const label = found.is_default
    ? found.custom_name || found.name || `Default (${typeLabel(found.type)})`
    : found.name;
  return { name: label, isCustom: !found.is_default };
}

function policySummaryFor(
  bucket: 'music' | 'audiobooks' | 'video',
  settings: Record<string, Record<string, unknown> | undefined>,
  videoCfg: Record<string, unknown> | null,
  lib: LibraryRouting,
): string {
  const parts: string[] = [];
  if (bucket === 'video') {
    const opts = lib.options || {};
    parts.push(opts.auto_search === false ? 'Manual search only' : 'Auto search');
    if (opts.upgrades === false) parts.push('No upgrades');
    const ratio = Number(videoCfg?.seed_ratio_goal || 0);
    const hours = Number(videoCfg?.seed_time_goal_hours || 0);
    if (ratio || hours) {
      parts.push(
        `Seed ${[ratio ? `${ratio}×` : '', hours ? `${hours}h` : ''].filter(Boolean).join(' / ')}`,
      );
    } else {
      parts.push('Seed forever');
    }
    const uClean = text(videoCfg?.usenet_remove_completed);
    if (uClean && uClean !== 'off') parts.push(`Usenet: ${uClean}`);
  } else if (bucket === 'audiobooks') {
    const ab = (settings.audiobooks || {}) as Record<string, unknown>;
    const ratio = Number(ab.seed_ratio_goal || 0);
    const hours = Number(ab.seed_time_goal_hours || 0);
    parts.push(
      ratio || hours
        ? `Seed ${[ratio ? `${ratio}×` : '', hours ? `${hours}h` : ''].filter(Boolean).join(' / ')}`
        : 'Seed forever (private-tracker safe)',
    );
    const uClean = text(ab.usenet_remove_completed);
    if (uClean && uClean !== 'off') parts.push(`Usenet: ${uClean}`);
  } else {
    const tc = (settings.torrent_client || {}) as Record<string, unknown>;
    const uc = (settings.usenet_client || {}) as Record<string, unknown>;
    const ratio = Number(tc.seed_ratio_goal || 0);
    const hours = Number(tc.seed_time_goal_hours || 0);
    parts.push(
      ratio || hours
        ? `Seed ${[ratio ? `${ratio}×` : '', hours ? `${hours}h` : ''].filter(Boolean).join(' / ')}`
        : 'Seed forever',
    );
    const uClean = text(uc.remove_completed);
    if (uClean && uClean !== 'off') parts.push(`Usenet: ${uClean}`);
  }
  return parts.join(' · ');
}

interface ConfigDraft {
  lib: LibraryRouting;
  torrent_client_id: string;
  usenet_client_id: string;
  torrent_category: string;
  usenet_category: string;
  torrent_save_path: string;
  completed_path: string;
  indexer_ids: number[];
  sources: string[];
  auto_search: boolean;
  upgrades: boolean;
}

export function LibraryDownloadsView({
  store,
  model = sourcesModel,
  routingStore = downloadRoutingStore,
  active = false,
}: {
  store: SettingsStore;
  model?: SourcesModel;
  routingStore?: DownloadRoutingStore;
  active?: boolean;
}) {
  const settings = useSyncExternalStore(store.subscribe, () => store.getState().settings);
  const srcState = useSyncExternalStore(model.subscribe, model.getState);
  const { config: videoCfg } = useVideoDownloads();
  const gamesSnap = useSyncExternalStore(
    gamesSettingsStore.subscribe,
    gamesSettingsStore.get,
    gamesSettingsStore.get,
  );
  const routing = useDownloadRouting(routingStore);
  const [filter, setFilter] = useState<MediaFilter>('all');
  const [draft, setDraft] = useState<ConfigDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [say, setSay] = useState<{ tone: Tone; text: string } | null>(null);

  useEffect(() => {
    void routingStore.loadRouting();
    void videoDownloads.load();
  }, [routingStore]);

  useEffect(() => {
    if (!active) return;
    void routingStore.loadRouting();
    void model.loadVideoChain();
    void model.loadGamesChain();
    if (!gamesSnap.loaded && !gamesSnap.loading) void gamesSettingsStore.load();
    const url = text(settings.prowlarr?.url).trim();
    if (url && routingStore.getState().indexersStatus === 'idle') {
      void routingStore.loadIndexers();
    }
  }, [active, gamesSnap.loaded, gamesSnap.loading, model, routingStore, settings.prowlarr?.url]);

  const off = useSidesOff();
  const libraries = librariesOn(routing.libraries, off);
  const allShown = shownLibraries(libraries);
  const visible =
    filter === 'games'
      ? []
      : filter === 'all'
        ? allShown
        : allShown.filter((lib) => mediaBucket(lib) === filter);
  const showGamesCard = !off.includes('games') && (filter === 'all' || filter === 'games');
  const totalShownCount = visible.length + (showGamesCard ? 1 : 0);

  const globalIds = parseIndexerIds(
    settings.prowlarr?.indexer_ids ?? routing.prowlarrGlobalIndexerIds,
  );
  const globalSet = new Set(globalIds);
  const conflicts = findIndexerConflicts(libraries, globalIds, routing.indexers);
  const conflictMap = new Map(conflicts.map((c) => [c.libraryKey, c]));

  const indexerName = (id: number) => routing.indexers?.find((i) => i.id === id)?.name || `#${id}`;

  const defaultSourcesFor = (bucket: 'music' | 'audiobooks' | 'video'): string[] => {
    if (bucket === 'music') return srcState.music || [];
    if (bucket === 'audiobooks') return audiobookActiveOf(settings);
    return srcState.video || [];
  };

  const openConfigure = (lib: LibraryRouting) => {
    setSay(null);
    const isVideoLib = lib.key.startsWith('video_library:') && lib.id !== undefined;
    const o = lib.overrides || {};
    const opts = lib.options || {};
    const tCat = isVideoLib
      ? text(opts.torrent_category) || text(o.torrent_category)
      : text(o.torrent_category);
    const uCat = isVideoLib
      ? text(opts.usenet_category) || text(o.usenet_category)
      : text(o.usenet_category);
    setDraft({
      lib,
      torrent_client_id: text(o.torrent_client_id) === 'default' ? '' : text(o.torrent_client_id),
      usenet_client_id: text(o.usenet_client_id) === 'default' ? '' : text(o.usenet_client_id),
      torrent_category: tCat,
      usenet_category: uCat,
      torrent_save_path: text(o.torrent_save_path),
      completed_path: text(o.completed_path),
      indexer_ids: libraryIndexerIds(lib),
      sources: Array.isArray(opts.sources) ? [...opts.sources] : [],
      auto_search: opts.auto_search !== false,
      upgrades: opts.upgrades !== false,
    });
    if (routingStore.getState().indexersStatus === 'idle') {
      void routingStore.loadIndexers();
    }
  };

  const saveConfigure = async (reset = false) => {
    if (!draft) return;
    setBusy(true);
    setSay(null);
    const { lib } = draft;
    const isVideoLib = lib.key.startsWith('video_library:') && lib.id !== undefined;
    try {
      const routingUrl = `/api/download-clients/routing/${encodeURIComponent(lib.key)}`;
      const routingRes = reset
        ? await fetchJson(routingUrl, { method: 'DELETE' })
        : await fetchJson(routingUrl, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              torrent_client_id: draft.torrent_client_id.trim(),
              usenet_client_id: draft.usenet_client_id.trim(),
              torrent_category: draft.torrent_category.trim(),
              usenet_category: draft.usenet_category.trim(),
              torrent_save_path: draft.torrent_save_path.trim(),
              completed_path: draft.completed_path.trim(),
              prowlarr_indexer_ids: isVideoLib ? [] : draft.indexer_ids,
            }),
          });
      if (!routingRes.success) {
        setSay({ tone: 'bad', text: text(routingRes.error) || 'Couldn’t save routing.' });
        return;
      }

      if (isVideoLib) {
        const videoPayload = reset
          ? {
              sources: [],
              indexer_ids: [],
              torrent_category: '',
              usenet_category: '',
              auto_search: true,
              upgrades: true,
            }
          : {
              sources: draft.sources,
              indexer_ids: draft.indexer_ids,
              torrent_category: draft.torrent_category.trim(),
              usenet_category: draft.usenet_category.trim(),
              auto_search: draft.auto_search,
              upgrades: draft.upgrades,
            };
        const videoRes = await fetchJson(`/api/video/libraries/folders/${lib.id}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(videoPayload),
        });
        if (videoRes.success === false) {
          setSay({
            tone: 'bad',
            text: text(videoRes.error) || 'Couldn’t save video library options.',
          });
          return;
        }
        window.dispatchEvent(new CustomEvent('ss:video-libraries-changed'));
      }

      setDraft(null);
      await routingStore.loadRouting();
    } catch {
      setSay({ tone: 'bad', text: 'Couldn’t reach SoulSync.' });
    } finally {
      setBusy(false);
    }
  };

  const pickOptions = (kind: ClientKind) => {
    const def = routing.clients[kind].find((c) => c.is_default);
    const defLabel = def
      ? `${def.custom_name || def.name || `Default (${typeLabel(def.type)})`} (default)`
      : 'The default client';
    return [
      { value: '', label: defLabel },
      ...routing.clients[kind]
        .filter((c) => !c.is_default)
        .map((c) => ({ value: c.id, label: `${c.name} (${typeLabel(c.type)})` })),
    ];
  };

  const abCatsRaw = settings.audiobooks?.prowlarr_categories;
  const abSearchCats = Array.isArray(abCatsRaw) && abCatsRaw.length ? abCatsRaw.join(', ') : '3030';

  return (
    <div id="library-downloads-view" data-library-downloads="">
      <KindBar>
        <KindSwitch
          id="stg-libdl-filter"
          label="Filter libraries by media type"
          value={filter}
          // with music alone, all of them is music
          options={shownKinds(FILTERS, filter, off).length > 2 ? FILTERS : []}
          panel="library-downloads-list"
          onChange={(next) => setFilter(next as MediaFilter)}
        />
        <KindSay>
          {totalShownCount} {totalShownCount === 1 ? 'library' : 'libraries'} shown. Every card
          reads and writes the live library configuration.
        </KindSay>
      </KindBar>

      {conflicts.length > 0 ? (
        <div className={s.dlBannerWrap}>
          <Note>
            <strong>Global indexer restriction conflict:</strong>{' '}
            {conflicts.map((c) => `${c.libraryName} picks ${c.blockedNames.join(', ')}`).join('; ')}
            , which {conflicts.length === 1 ? 'is' : 'are'} excluded by your global allowlist under{' '}
            <strong>Indexers</strong>.
          </Note>
        </div>
      ) : null}

      {routing.error ? (
        <Card>
          <Row label="Library Downloads" help={routing.error}>
            <Btn small onClick={() => void routingStore.loadRouting()}>
              Try again
            </Btn>
          </Row>
        </Card>
      ) : (
        <div id="library-downloads-list" className={s.cards}>
          {visible.map((lib) => {
            const bucket = mediaBucket(lib);
            const isVideoLib = lib.key.startsWith('video_library:') && lib.id !== undefined;
            const opts = lib.options || {};
            const ov = lib.overrides || {};
            const eff = lib.effective || {};

            const ownSources =
              isVideoLib && Array.isArray(opts.sources) && opts.sources.length > 0
                ? opts.sources
                : null;
            const effSources = ownSources || defaultSourcesFor(bucket);

            const tClient = clientDisplayName(
              routing.clients,
              'torrent',
              text(ov.torrent_client_id) || text(eff.torrent_client_id),
            );
            const uClient = clientDisplayName(
              routing.clients,
              'usenet',
              text(ov.usenet_client_id) || text(eff.usenet_client_id),
            );

            const pickedIdx = libraryIndexerIds(lib);
            const conflict = conflictMap.get(lib.key);
            const indexerText = pickedIdx.length
              ? pickedIdx.map(indexerName).join(', ')
              : globalIds.length
                ? `Global allowlist (${globalIds.map(indexerName).join(', ')})`
                : 'All enabled Prowlarr indexers';

            const searchCatText =
              bucket === 'audiobooks'
                ? `${abSearchCats} (Audiobooks)`
                : bucket === 'music'
                  ? '3000 (Music)'
                  : lib.kind === 'show' || lib.key === 'tv'
                    ? '5000 (TV)'
                    : '2000 (Movies)';

            const hasCustomTCat = !!(
              (isVideoLib && text(opts.torrent_category)) ||
              text(ov.torrent_category)
            );
            const hasCustomUCat = !!(
              (isVideoLib && text(opts.usenet_category)) ||
              text(ov.usenet_category)
            );
            const effTCat =
              (isVideoLib && text(opts.torrent_category)) ||
              text(ov.torrent_category) ||
              text(eff.torrent_category) ||
              (bucket === 'audiobooks'
                ? text(settings.audiobooks?.torrent_category) || 'audiobooks'
                : text(settings.torrent_client?.category) || 'soulsync');
            const effUCat =
              (isVideoLib && text(opts.usenet_category)) ||
              text(ov.usenet_category) ||
              text(eff.usenet_category) ||
              (bucket === 'audiobooks'
                ? text(settings.audiobooks?.usenet_category) || 'audiobooks'
                : text(settings.usenet_client?.category) || 'soulsync');

            const hasCustomSave = !!text(ov.torrent_save_path);
            const hasCustomCompleted = !!text(ov.completed_path);
            const effSave =
              text(ov.torrent_save_path) || text(eff.torrent_save_path) || 'Client default';
            const effCompleted =
              text(ov.completed_path) || text(eff.completed_path) || 'Shared default';

            const overrideCount = [
              !!ownSources,
              tClient.isCustom,
              uClient.isCustom,
              pickedIdx.length > 0,
              hasCustomTCat || hasCustomUCat,
              hasCustomSave,
              hasCustomCompleted,
            ].filter(Boolean).length;

            return (
              <Card key={lib.key} id={`libdl-card-${lib.key.replace(':', '-')}`}>
                <div className={s.dlLibHead} data-routing={lib.key}>
                  <div className={s.dlLibTitleWrap}>
                    <div className={s.dlLibTitleRow}>
                      <span className={s.dlLibTitle}>{lib.name}</span>
                      <Tag>{mediaBadgeLabel(lib)}</Tag>
                      {overrideCount > 0 ? (
                        <Tag accent>
                          {overrideCount} {overrideCount === 1 ? 'override' : 'overrides'}
                        </Tag>
                      ) : (
                        <span className={s.dlInheritTag}>Using defaults</span>
                      )}
                      {isVideoLib && lib.usable === false ? (
                        <StatusWords tone="warn">
                          {lib.enabled ? 'No folder set' : 'Switched off'}
                        </StatusWords>
                      ) : null}
                    </div>
                    {lib.path ? <div className={s.dlLibPath}>{lib.path}</div> : null}
                  </div>
                  <div className={s.dlLibActions}>
                    <Btn
                      small
                      kind="ghost"
                      icon="gear"
                      aria-label={`Configure ${lib.name}`}
                      onClick={() => openConfigure(lib)}
                    >
                      Configure
                    </Btn>
                  </div>
                </div>

                <div className={s.dlEffGrid}>
                  <EffCell
                    label="Sources"
                    value={effSources.length ? effSources.map(nameOf).join(' → ') : 'Not set'}
                    badge={ownSources ? 'Custom' : 'Inherited'}
                    custom={!!ownSources}
                  />
                  <EffCell
                    label="Torrent client"
                    value={tClient.name}
                    badge={tClient.isCustom ? 'Custom' : 'Default'}
                    custom={tClient.isCustom}
                  />
                  <EffCell
                    label="Usenet client"
                    value={uClient.name}
                    badge={uClient.isCustom ? 'Custom' : 'Default'}
                    custom={uClient.isCustom}
                  />
                  <EffCell
                    label="Permitted indexers"
                    value={indexerText}
                    badge={conflict ? 'Blocked by global' : pickedIdx.length ? 'Custom' : 'Global'}
                    custom={pickedIdx.length > 0}
                    warn={!!conflict}
                  />
                  <EffCell
                    label="Search categories"
                    value={searchCatText}
                    badge={bucket === 'audiobooks' ? 'Configurable' : 'Standard'}
                    custom={false}
                  />
                  <EffCell
                    label="Client categories"
                    value={
                      effTCat === effUCat ? effTCat : `Torrent: ${effTCat} · Usenet: ${effUCat}`
                    }
                    badge={hasCustomTCat || hasCustomUCat ? 'Custom' : 'Inherited'}
                    custom={hasCustomTCat || hasCustomUCat}
                  />
                  <EffCell
                    label="Save path (client)"
                    value={effSave}
                    badge={hasCustomSave ? 'Custom' : 'Inherited'}
                    custom={hasCustomSave}
                    mono={hasCustomSave}
                  />
                  <EffCell
                    label="Completed path (SoulSync)"
                    value={effCompleted}
                    badge={hasCustomCompleted ? 'Custom' : 'Inherited'}
                    custom={hasCustomCompleted}
                    mono={hasCustomCompleted}
                  />
                </div>

                <div className={s.dlLibPolicyBar}>
                  <span>
                    <strong>Policies:</strong> {policySummaryFor(bucket, settings, videoCfg, lib)}
                  </span>
                  <Btn
                    small
                    kind="ghost"
                    onClick={() => nav.go('downloads', 'policies', { kind: bucket })}
                  >
                    Edit policies
                  </Btn>
                </div>
              </Card>
            );
          })}

          {showGamesCard
            ? (() => {
                const gSetup = gamesSnap.setup;
                const gAcq = gSetup?.acquisition;
                const gSources = srcState.games ||
                  gAcq?.acquisition_sources || ['torrent', 'usenet', 'soulseek'];
                const gFolder = gSetup?.folders?.library_folder || '';
                const gTClient = clientDisplayName(routing.clients, 'torrent', 'default');
                const gUClient = clientDisplayName(routing.clients, 'usenet', 'default');
                const gIndexerText = globalIds.length
                  ? `Global allowlist (${globalIds.map(indexerName).join(', ')})`
                  : 'All enabled Prowlarr indexers';
                const gRatio = Number(gAcq?.seed_ratio_goal || 0);
                const gHours = Number(gAcq?.seed_time_goal_hours || 0);
                const gSeedText =
                  gRatio || gHours
                    ? `Seed ${[gRatio ? `${gRatio}×` : '', gHours ? `${gHours}h` : ''].filter(Boolean).join(' / ')}`
                    : 'Seed forever';
                const gPolicyLine = [
                  `Regions: ${gAcq?.region_preference_order || 'USA,World,Europe,Japan'}`,
                  `Disc: ${(gAcq?.disc_format_preference || 'chd').toUpperCase()}`,
                  gSeedText,
                  'DAT hash-verified only',
                ].join(' · ');

                return (
                  <Card key="games" id="libdl-card-games">
                    <div className={s.dlLibHead} data-routing="games">
                      <div className={s.dlLibTitleWrap}>
                        <div className={s.dlLibTitleRow}>
                          <span className={s.dlLibTitle}>Games Library</span>
                          <Tag>Games</Tag>
                          {gFolder ? (
                            <span className={s.dlInheritTag}>Shared clients &amp; indexers</span>
                          ) : (
                            <StatusWords tone="warn">No library folder set</StatusWords>
                          )}
                        </div>
                        {gFolder ? <div className={s.dlLibPath}>{gFolder}</div> : null}
                      </div>
                      <div className={s.dlLibActions}>
                        <Btn
                          small
                          kind="ghost"
                          icon="gear"
                          aria-label="Configure Games download sources"
                          onClick={() => nav.go('downloads', 'sources', { kind: 'games' })}
                        >
                          Sources
                        </Btn>
                        <Btn
                          small
                          kind="ghost"
                          onClick={() => nav.go('library', 'folders', { kind: 'games' })}
                        >
                          Folders
                        </Btn>
                      </div>
                    </div>

                    <div className={s.dlEffGrid}>
                      <EffCell
                        label="Sources"
                        value={gSources.length ? gSources.map(nameOf).join(' → ') : 'Not set'}
                        badge="Games hierarchy"
                        custom
                      />
                      <EffCell
                        label="Torrent client"
                        value={gTClient.name}
                        badge="Default"
                        custom={false}
                      />
                      <EffCell
                        label="Usenet client"
                        value={gUClient.name}
                        badge="Default"
                        custom={false}
                      />
                      <EffCell
                        label="Permitted indexers"
                        value={gIndexerText}
                        badge="Global"
                        custom={false}
                      />
                      <EffCell
                        label="Search categories"
                        value="1000 / 4050 (Console & PC Games)"
                        badge="Standard"
                        custom={false}
                      />
                      <EffCell
                        label="Filing template"
                        value={gAcq?.organization_template || '$system/$rom'}
                        badge="DAT canonical"
                        custom={false}
                        mono
                      />
                    </div>

                    <div className={s.dlLibPolicyBar}>
                      <span>
                        <strong>Policies:</strong> {gPolicyLine}
                      </span>
                      <Btn
                        small
                        kind="ghost"
                        onClick={() => nav.go('downloads', 'policies', { kind: 'games' })}
                      >
                        Edit policies
                      </Btn>
                    </div>
                  </Card>
                );
              })()
            : null}

          {/* Always mounted in DOM so Settings Key Guard & Search find #audiobook-torrent-category
              and #audiobook-prowlarr-categories regardless of active filter */}
          <div
            hidden={off.includes('audiobooks') || (filter !== 'all' && filter !== 'audiobooks')}
            data-audiobook-options=""
          >
            <Card
              title="Audiobook category defaults"
              hint="Default downloader category and Prowlarr Newznab search category IDs used by Audiobooks"
              id="audiobook-download-options"
            >
              <AudiobookCategoryFields store={store} />
            </Card>
          </div>
        </div>
      )}

      <Sheet
        open={!!draft}
        onClose={() => setDraft(null)}
        id="download-routing-sheet"
        title={draft ? `${draft.lib.name} downloads` : 'Library downloads'}
        titleId="download-routing-sheet-title"
        sub={draft ? `${mediaBadgeLabel(draft.lib)} library download configuration` : undefined}
        foot={
          <>
            <SheetFootSay>
              {say && draft ? <StatusWords tone={say.tone}>{say.text}</StatusWords> : null}
            </SheetFootSay>
            <Btn kind="ghost" onClick={() => void saveConfigure(true)}>
              Use the defaults
            </Btn>
            <Btn onClick={() => setDraft(null)}>Cancel</Btn>
            <Btn kind="primary" busy={busy} onClick={() => void saveConfigure()}>
              Save
            </Btn>
          </>
        }
      >
        {draft ? (
          <ConfigureLibraryFields
            draft={draft}
            setDraft={setDraft}
            pickOptions={pickOptions}
            indexers={routing.indexers}
            indexersStatus={routing.indexersStatus}
            globalSet={globalSet}
            globalRestricted={globalIds.length > 0}
            onLoadIndexers={() => void routingStore.loadIndexers()}
          />
        ) : null}
      </Sheet>
    </div>
  );
}

function EffCell({
  label,
  value,
  badge,
  custom,
  warn,
  mono,
}: {
  label: string;
  value: string;
  badge: string;
  custom: boolean;
  warn?: boolean;
  mono?: boolean;
}) {
  return (
    <div className={s.dlEffCell}>
      <div className={s.dlEffLabelRow}>
        <span className={s.dlEffLabel}>{label}</span>
        <span className={warn ? s.dlBadgeWarn : custom ? s.dlBadgeCustom : s.dlBadgeInherit}>
          {badge}
        </span>
      </div>
      <div className={mono ? `${s.dlEffVal} ${s.dlMono}` : s.dlEffVal}>{value}</div>
    </div>
  );
}

function ConfigureLibraryFields({
  draft,
  setDraft,
  pickOptions,
  indexers,
  indexersStatus,
  globalSet,
  globalRestricted,
  onLoadIndexers,
}: {
  draft: ConfigDraft;
  setDraft: React.Dispatch<React.SetStateAction<ConfigDraft | null>>;
  pickOptions: (kind: ClientKind) => { value: string; label: string }[];
  indexers: ProwlarrIndexer[] | null;
  indexersStatus: 'idle' | 'loading' | 'loaded' | 'error';
  globalSet: Set<number>;
  globalRestricted: boolean;
  onLoadIndexers: () => void;
}) {
  const bucket = mediaBucket(draft.lib);
  const isVideoLib = draft.lib.key.startsWith('video_library:') && draft.lib.id !== undefined;
  const patch = (p: Partial<ConfigDraft>) => setDraft((d) => (d ? { ...d, ...p } : d));

  const toggleSource = (key: string) => {
    const at = draft.sources.indexOf(key);
    patch({
      sources: at >= 0 ? draft.sources.filter((k) => k !== key) : [...draft.sources, key],
    });
  };

  const toggleIndexer = (id: number) => {
    const has = draft.indexer_ids.includes(id);
    patch({
      indexer_ids: has ? draft.indexer_ids.filter((x) => x !== id) : [...draft.indexer_ids, id],
    });
  };

  return (
    <>
      <SheetGroup title="Sources & priority" />
      {isVideoLib ? (
        <SheetField
          label="Download sources, in order"
          help="Click sources in the order you want this library to try them. Leave all unselected to inherit the Video order from Sources."
        >
          <div className={s.libSources}>
            {VIDEO_SOURCES.map(([key, label]) => {
              const at = draft.sources.indexOf(key);
              return (
                <button
                  key={key}
                  type="button"
                  className={at >= 0 ? `${s.chip} ${s.chipOn}` : s.chip}
                  aria-pressed={at >= 0}
                  onClick={() => toggleSource(key)}
                >
                  {at >= 0 ? `${at + 1} ` : ''}
                  {label}
                </button>
              );
            })}
          </div>
        </SheetField>
      ) : (
        <FieldNote>
          {draft.lib.name} uses the {bucket} download order configured under{' '}
          <strong>Downloads → Sources</strong>.
        </FieldNote>
      )}

      <SheetGroup title="Download clients" />
      <SheetField label="Torrent client" htmlFor="dlr-torrent">
        <Select
          id="dlr-torrent"
          value={draft.torrent_client_id}
          options={pickOptions('torrent')}
          onChange={(e) => patch({ torrent_client_id: e.target.value })}
        />
      </SheetField>
      <SheetField label="Usenet client" htmlFor="dlr-usenet">
        <Select
          id="dlr-usenet"
          value={draft.usenet_client_id}
          options={pickOptions('usenet')}
          onChange={(e) => patch({ usenet_client_id: e.target.value })}
        />
      </SheetField>

      <SheetGroup title="Permitted indexers" />
      <SheetField
        label="Prowlarr indexers for this library"
        help="Pick indexers by name. Leave all unchecked to search every globally enabled indexer."
      >
        {indexersStatus === 'loading' ? (
          <FieldNote>Loading Prowlarr indexers…</FieldNote>
        ) : indexers && indexers.length > 0 ? (
          <div className={s.dlIndexerPickList}>
            {indexers.map((idx) => {
              const checked = draft.indexer_ids.includes(idx.id);
              const blockedGlobally = globalRestricted && !globalSet.has(idx.id);
              return (
                <label key={idx.id} className={s.dlIndexerPick}>
                  <input type="checkbox" checked={checked} onChange={() => toggleIndexer(idx.id)} />
                  <span>{idx.name}</span>
                  <span className={s.dlIndexerMeta}>
                    #{idx.id} · {idx.protocol === 'usenet' ? 'Usenet' : 'Torrent'}
                    {idx.privacy ? ` · ${idx.privacy}` : ''}
                  </span>
                  {blockedGlobally ? (
                    <span className={s.dlBadgeWarn}>Excluded globally</span>
                  ) : null}
                </label>
              );
            })}
          </div>
        ) : (
          <div className={s.dlIndexerEmpty}>
            <FieldNote>
              {indexersStatus === 'error'
                ? 'Could not reach Prowlarr. Configure Prowlarr under Indexers first.'
                : 'No indexers loaded yet.'}
            </FieldNote>
            <Btn small kind="ghost" onClick={onLoadIndexers}>
              Load Prowlarr indexers
            </Btn>
          </div>
        )}
      </SheetField>

      <SheetGroup title="Downloader categories" />
      <SheetField
        label="Torrent category / label"
        htmlFor="dlr-tcat"
        help="Leave blank to inherit the client's (or media type's) default category."
      >
        <TextField
          id="dlr-tcat"
          full
          value={draft.torrent_category}
          placeholder={bucket === 'audiobooks' ? 'audiobooks' : 'Inherit client default'}
          onChange={(e) => patch({ torrent_category: e.target.value })}
        />
      </SheetField>
      <SheetField
        label="Usenet category"
        htmlFor="dlr-ucat"
        help="Leave blank to inherit the client's (or media type's) default category."
      >
        <TextField
          id="dlr-ucat"
          full
          value={draft.usenet_category}
          placeholder={bucket === 'audiobooks' ? 'audiobooks' : 'Inherit client default'}
          onChange={(e) => patch({ usenet_category: e.target.value })}
        />
      </SheetField>

      <SheetGroup title="Download & completed paths" />
      <SheetField
        label="Download save path (client view)"
        htmlFor="dlr-tsave"
        help="Where the torrent client saves this library's downloads, as the client sees it. Leave blank to inherit the client's path."
      >
        <TextField
          id="dlr-tsave"
          full
          mono
          value={draft.torrent_save_path}
          placeholder="Inherit client default"
          onChange={(e) => patch({ torrent_save_path: e.target.value })}
        />
      </SheetField>
      <SheetField
        label="Completed download path (SoulSync view)"
        htmlFor="dlr-completed"
        help="Where SoulSync reads this library's finished downloads when mounted differently from the client. Leave blank to inherit."
      >
        <TextField
          id="dlr-completed"
          full
          mono
          value={draft.completed_path}
          placeholder="Inherit client default"
          onChange={(e) => patch({ completed_path: e.target.value })}
        />
      </SheetField>

      {isVideoLib ? (
        <>
          <SheetGroup title="Library automation" />
          <Row
            label="Search automatically"
            htmlFor="dlr-auto-search"
            help="Wishlist and RSS sync hunt titles in this library; off means manual searches only."
          >
            <Switch
              id="dlr-auto-search"
              checked={draft.auto_search}
              onChange={(e) => patch({ auto_search: e.target.checked })}
            />
          </Row>
          <Row
            label="Upgrade existing titles"
            htmlFor="dlr-upgrades"
            help="Continue upgrading owned titles in this library toward their quality profile cutoff."
          >
            <Switch
              id="dlr-upgrades"
              checked={draft.upgrades}
              onChange={(e) => patch({ upgrades: e.target.checked })}
            />
          </Row>
        </>
      ) : null}
    </>
  );
}
