/**
 * Downloads > Indexers (#2415): centralized Prowlarr & FlareSolverr connection,
 * interactive by-name indexer selection, per-library usage visibility, global
 * restriction conflict alerts, and shared search rate limits.
 */

import { useEffect } from 'react';

import type { SettingsStore } from '../../settings-store';

import s from '../../ui/settings.module.css';
import { ProwlarrPanel } from '../source-panels-more';
import { type SourcesModel, sourcesModel } from '../sources-model';
import { type DownloadRoutingStore, downloadRoutingStore } from './download-routing-store';

export function IndexersView({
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
  // Hydrate library routing + Prowlarr indexers when visiting Indexers
  useEffect(() => {
    if (!active) return;
    void routingStore.loadRouting();
    // either indexer manager has indexers to list (#2860)
    const urls = [store.getState().settings.prowlarr?.url, store.getState().settings.jackett?.url];
    const url = urls.some((u) => typeof u === 'string' && u.trim() !== '');
    if (url && routingStore.getState().indexersStatus === 'idle') {
      void routingStore.loadIndexers();
    }
  }, [active, routingStore, store]);

  return (
    <div id="download-indexers-view" className={s.cards}>
      <ProwlarrPanel store={store} model={model} routingStore={routingStore} inline />
    </div>
  );
}
