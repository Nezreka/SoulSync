/**
 * The Downloads tab (#2415): Sources, Clients, Indexers, Library Downloads,
 * Policies, and Filtering: one pill each. Every pill stays mounted while
 * another is shown, so an edit that has not saved yet survives any switch,
 * and Settings Search / the Settings Key Guard find every control.
 */

import { type ReactNode, useEffect, useRef, useSyncExternalStore } from 'react';

import { sidesOffNow, startKind } from '@/platform/sides-off';

import type { SettingsTabProps } from '../../host';

import { TABS, nav, useNav } from '../../nav';
import { Hero } from '../../ui';
import s from '../../ui/settings.module.css';
import { aboutOf } from '../about';
import { CHAIN_KINDS, type SourcesModel, sourcesModel } from '../sources-model';
import { ClientsView } from './clients-view';
import { FilteringView } from './filtering-view';
import { IndexersView } from './indexers-view';
import { LibraryDownloadsView } from './library-downloads-view';
import { type PolicyScope, PoliciesView } from './policies-view';
import { SourcePanelsHome, SourceSheet, SourcesView } from './sources-view';

const TAB = 'downloads';
const POLICY_SCOPES = new Set<string>(['shared', 'music', 'video', 'audiobooks', 'games']);

/** one pill's page: in the document always, on screen when it is the open
 *  one. It opens with what the pill is for (about.ts); a pill whose kinds
 *  differ (Library) says its own under the kind it shows */
export function ViewPanel({
  tab,
  view,
  open,
  children,
}: {
  tab: string;
  view: string;
  open: boolean;
  children: ReactNode;
}) {
  // a tab with one view says what it is for in its subtitle: no second line
  const single = TABS.find((t) => t.key === tab)?.views.length === 1;
  const about = single ? null : aboutOf(tab, view);
  return (
    <div
      className={s.view}
      role="tabpanel"
      id={`stg-view-${tab}-${view}`}
      aria-labelledby={`stg-pill-${tab}-${view}`}
      data-stg-tab={tab}
      data-stg-view={view}
      data-ui=""
      hidden={!open}
    >
      {about ? <Hero>{about}</Hero> : null}
      {children}
    </div>
  );
}

const side = (): PolicyScope => {
  const raw = document.body.getAttribute('data-side');
  return startKind<PolicyScope>(
    ['music', 'audiobooks', 'video', 'games'],
    raw === 'video' ? 'video' : raw === 'games' ? 'games' : 'music',
    sidesOffNow(),
  );
};

/** the address and the sources model say the same kind and the same open
 *  sheet, whichever of them changed (a link, Back, a click, an old caller) */
function useAddressSync(model: SourcesModel) {
  const state = useNav();
  const kind = useSyncExternalStore(model.subscribe, () => model.getState().kind);
  const open = useSyncExternalStore(model.subscribe, () => model.getState().open);
  const onSources = state.tab === TAB && state.view === 'sources';
  // the first pass only hears the address: nothing has been clicked yet, and
  // the address may have moved on since this render
  const fromAddress = useRef({ kind: true, open: true });

  useEffect(() => {
    if (!onSources || !state.kind || !(state.kind in CHAIN_KINDS)) return;
    // a kind the address names is a pick: it outranks the side's own default
    const now = model.getState();
    if (state.kind === now.kind && now.kindChosen) return;
    fromAddress.current.kind = true;
    model.switchChain(state.kind);
  }, [state.kind, onSources]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (fromAddress.current.kind) {
      fromAddress.current.kind = false;
      return;
    }
    const now = model.getState();
    const at = nav.get();
    if (at.tab === TAB && at.view === 'sources' && now.kindChosen && now.kind !== at.kind)
      nav.patch({ kind: now.kind });
  }, [kind, onSources]); // eslint-disable-line react-hooks/exhaustive-deps

  // what the address said last time, so a tab change is not read as a close
  const addressOpen = useRef(state.open);
  useEffect(() => {
    const was = addressOpen.current;
    addressOpen.current = state.open;
    // Prowlarr moved inline onto the dedicated Indexers pill (#2415)
    if (state.tab === TAB && state.open === 'prowlarr') {
      if (model.getState().open) {
        fromAddress.current.open = true;
        model.closeModal();
      }
      nav.go(TAB, 'indexers');
      return;
    }
    const now = model.getState().open;
    if (state.open === now) return;
    // opened from somewhere else (window.openSourceModal) as the tab arrived:
    // the address had no sheet before either, so the sheet stays and the
    // address follows it (the effect below)
    if (state.tab === TAB && !state.open && !was && now) return;
    // the sheet belongs to this tab: leaving the tab closes it
    if (state.tab !== TAB || !state.open) {
      if (now) {
        fromAddress.current.open = true;
        model.closeModal();
      }
      return;
    }
    model.openModal(state.open);
    // the model follows unless it is not a source with settings
    fromAddress.current.open = model.getState().open !== now;
    // not a source with settings: the address says so
    if (model.getState().open !== state.open) nav.patch({ open: model.getState().open });
  }, [state.open, state.tab]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (fromAddress.current.open) {
      fromAddress.current.open = false;
      return;
    }
    if (open === 'prowlarr') {
      fromAddress.current.open = true;
      model.closeModal();
      nav.go(TAB, 'indexers');
      return;
    }
    const at = nav.get();
    if (open === at.open) return;
    // opened from somewhere else on the page (window.openSourceModal): land on
    // Downloads > Sources (or stay on Clients if editing default torrent/usenet)
    if (open && at.tab !== TAB) nav.go(TAB, 'sources', { open });
    else nav.patch({ open });
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
}

export function DownloadsPage(props: SettingsTabProps & { model?: SourcesModel }) {
  const { store, model = sourcesModel } = props;
  const state = useNav();
  useAddressSync(model);
  const here = state.tab === TAB;
  const view = here ? state.view : 'sources';
  // Policies' scope: the address when it names one, the active side otherwise
  const policyScope: PolicyScope =
    here && view === 'policies' && state.kind && POLICY_SCOPES.has(state.kind)
      ? (state.kind as PolicyScope)
      : side();

  return (
    <div data-stg-new={TAB} hidden={!here}>
      <ViewPanel tab={TAB} view="sources" open={view === 'sources'}>
        <SourcesView {...props} model={model} active={props.active && view === 'sources'} />
      </ViewPanel>

      <ViewPanel tab={TAB} view="clients" open={view === 'clients'}>
        <ClientsView
          onOpenDefault={(kind) => model.openModal(kind)}
          active={props.active && view === 'clients'}
        />
      </ViewPanel>

      <ViewPanel tab={TAB} view="indexers" open={view === 'indexers'}>
        <IndexersView store={store} model={model} active={props.active && view === 'indexers'} />
      </ViewPanel>

      <ViewPanel tab={TAB} view="libraries" open={view === 'libraries'}>
        <LibraryDownloadsView
          store={store}
          model={model}
          active={props.active && view === 'libraries'}
        />
      </ViewPanel>

      <ViewPanel tab={TAB} view="policies" open={view === 'policies'}>
        <PoliciesView
          store={store}
          scope={policyScope}
          onScopeChange={(next) => nav.patch({ kind: next })}
        />
      </ViewPanel>

      <ViewPanel tab={TAB} view="filtering" open={view === 'filtering'}>
        <div className={s.cards}>
          <FilteringView store={store} />
        </div>
      </ViewPanel>

      <SourceSheet store={store} model={model} />
      <SourcePanelsHome {...props} />
    </div>
  );
}
