import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { automationGroupName } from '@/features/automations/names';
import { useTranslation } from '@/i18n';
import { useProfile, useReactPageShell } from '@/platform/shell/route-controllers';

import type { Automation, AutomationsSearch, AutomationsSide } from '../-automations.types';

import {
  AUTOMATIONS_QUERY_KEY,
  automationsActivityQueryOptions,
  automationsListQueryOptions,
  automationsOutboxQueryOptions,
  automationBlocksQueryOptions,
  automationsMasterQueryOptions,
  automationsProgressQueryOptions,
  assignAutomationGroup,
  bulkToggleAutomations,
  deleteAutomation,
  duplicateAutomation,
  regroupAutomations,
  replayNote,
  runAutomation,
  setAutomationsMaster,
  toggleAutomation,
} from '../-automations.api';
import { useVanillaBuilder } from '../-automations.builder';
import { useAutomationDnd } from '../-automations.dnd';
import {
  blockLabelLookup,
  displayName,
  formatAction,
  formatTrigger,
  timeUntil,
} from '../-automations.format';
import {
  attentionItems,
  collectionAutomations,
  filterAutomations,
  filterOptions,
  forSide,
  librarySections,
  readAutomationsList,
  upcomingRuns,
} from '../-automations.helpers';
import { useAutomationProgress, useSecondTick } from '../-automations.progress';
import { Route } from '../route';
import { AutomationHub } from './automation-hub';
import { AutomationsActivity } from './automations-activity';
import {
  type LibraryGroupActions,
  type LibraryLens,
  AutomationsLibrary,
} from './automations-library';
import { AutomationsOverview } from './automations-overview';
import { type DeleteGroupChoice, DeleteGroupDialog } from './delete-group-dialog';
import { GroupDropdown } from './group-dropdown';

/**
 * One page for both sides. `side` picks whose automations it shows and whose
 * master switch it flips; the video side reaches it on /automations?media=video.
 */
export function AutomationsPage({ side = 'music' }: { side?: AutomationsSide }) {
  useReactPageShell(
    'automations',
    side === 'video' ? '?media=video' : side === 'games' ? '?media=games' : undefined,
  );

  const { t } = useTranslation();

  const { profileId, isAdmin } = useProfile();
  const search = Route.useSearch();
  const navigate = useNavigate({ from: Route.fullPath });

  const queryClient = useQueryClient();
  const listQuery = useQuery(automationsListQueryOptions(profileId));
  // What every automation did in the last day. The overview's Needs attention
  // reads it too: `last_error` alone forgets a failure after one clean run.
  const activityQuery = useQuery(automationsActivityQueryOptions(profileId, side));
  const masterQuery = useQuery(automationsMasterQueryOptions());
  // the notes that didn't go out: retrying and dead, with the reason
  const outboxQuery = useQuery(automationsOutboxQueryOptions(profileId, side));
  // Live run state, merged from the socket mirror. Not query-cached: it is a
  // stream of transient frames, not a resource with a canonical server copy.
  //
  // Seeded from /api/automations/progress so a page opened DURING a run shows
  // that run immediately. Without the seed the card stays blank until the next
  // socket frame — which for a long quiet phase can be a while. loadAutomations
  // did the same catch-up fetch right after painting.
  // Labels for trigger/action types the static maps do not cover. Cached
  // indefinitely — block definitions only change when the app ships new ones.
  const blocksQuery = useQuery(automationBlocksQueryOptions(side));
  const blockLabel = useMemo(() => blockLabelLookup(blocksQuery.data), [blocksQuery.data]);

  const progressSeed = useQuery(automationsProgressQueryOptions());
  const progress = useAutomationProgress(progressSeed.data);
  // The builder stays in vanilla and is shared by both sides; this hands the
  // shell over for the edit and takes it back on close.
  const openBuilder = useVanillaBuilder(() => void refresh(), side);

  const refresh = () => queryClient.invalidateQueries({ queryKey: AUTOMATIONS_QUERY_KEY });

  // The Guides tab is vanilla markup, and deploying a pipeline from it creates
  // rows behind this page's back. It says so with this event.
  useEffect(() => {
    const changed = () => void queryClient.invalidateQueries({ queryKey: AUTOMATIONS_QUERY_KEY });
    document.addEventListener('soulsync:automations-changed', changed);
    return () => document.removeEventListener('soulsync:automations-changed', changed);
  }, [queryClient]);
  const fail = (error: Error) =>
    window.showToast?.(
      t('automations.page.errorToast', {
        defaultValue: 'Error: {{message}}',
        message: error.message,
      }),
      'error',
    );

  const replay = useMutation({
    mutationFn: (id: number) => replayNote(id),
    onSuccess: async () => {
      window.showToast?.(
        t('automations.page.sendingAgain', { defaultValue: 'Sending it again' }),
        'success',
      );
      await refresh();
    },
    onError: fail,
  });

  const toggle = useMutation({
    mutationFn: (a: Automation) => toggleAutomation(a.id, !a.enabled),
    // Silent on success, as the vanilla toggle was — the switch itself is the
    // feedback, and a toast per flick would be noise.
    onSuccess: () => refresh(),
    // a slow answer may still have landed: show what the server has now (#2582)
    onError: (error: Error) => {
      fail(error);
      void refresh();
    },
  });

  const run = useMutation({
    mutationFn: (a: Automation) => runAutomation(a.id),
    onSuccess: () => {
      window.showToast?.(
        t('automations.page.automationTriggered', { defaultValue: 'Automation triggered' }),
        'success',
      );
      // The run is async server-side; the vanilla page waited 1.5s before
      // refetching so last_run/run_count have a chance to move. Refetching
      // immediately would just redraw the same card.
      setTimeout(() => void refresh(), 1500);
    },
    onError: fail,
  });

  const duplicate = useMutation({
    mutationFn: (a: Automation) => duplicateAutomation(a.id),
    onSuccess: async () => {
      window.showToast?.(
        t('automations.page.automationDuplicated', { defaultValue: 'Automation duplicated' }),
        'success',
      );
      await refresh();
    },
    onError: fail,
  });

  const remove = useMutation({
    mutationFn: (a: Automation) => deleteAutomation(a.id),
    onSuccess: async () => {
      window.showToast?.(
        t('automations.page.automationDeleted', { defaultValue: 'Automation deleted' }),
        'success',
      );
      await refresh();
    },
    onError: fail,
  });

  const bulkToggle = useMutation({
    mutationFn: ({ ids, enabled }: { ids: number[]; enabled: boolean }) =>
      bulkToggleAutomations(ids, enabled),
    onSuccess: async (updated, { enabled }) => {
      window.showToast?.(
        enabled
          ? t('automations.page.bulkEnabled', {
              count: updated,
              defaultValue_one: 'Enabled {{count}} automations',
              defaultValue_other: 'Enabled {{count}} automations',
            })
          : t('automations.page.bulkDisabled', {
              count: updated,
              defaultValue_one: 'Disabled {{count}} automations',
              defaultValue_other: 'Disabled {{count}} automations',
            }),
        'success',
      );
      await refresh();
    },
    onError: fail,
  });

  const master = useMutation({
    mutationFn: (enabled: boolean) => setAutomationsMaster(side, enabled),
    onSuccess: async (_v, enabled) => {
      const sideLabel =
        side === 'video'
          ? t('automations.page.sideVideo', { defaultValue: 'Video' })
          : side === 'games'
            ? t('automations.page.sideGames', { defaultValue: 'Games' })
            : t('automations.page.sideMusic', { defaultValue: 'Music' });
      window.showToast?.(
        enabled
          ? t('automations.page.masterResumed', {
              defaultValue: '{{side}} automations resumed',
              side: sideLabel,
            })
          : t('automations.page.masterPaused', {
              defaultValue: '{{side}} automations paused',
              side: sideLabel,
            }),
        enabled ? 'success' : 'info',
      );
      await refresh();
    },
    onError: fail,
  });

  // Destructive, so it is confirm-gated exactly as the vanilla handler was.
  const confirmDelete = async (a: Automation) => {
    const ok = await window.showConfirmDialog?.({
      title: t('automations.page.deleteTitle', { defaultValue: 'Delete Automation' }),
      message: t('automations.page.deleteMessage', {
        defaultValue: 'Delete automation "{{name}}"?',
        name: displayName(a),
      }),
      confirmText: t('automations.page.deleteConfirm', { defaultValue: 'Delete' }),
      destructive: true,
    });
    if (ok === false) return;
    remove.mutate(a);
  };

  const assign = useMutation({
    mutationFn: ({ id, group }: { id: number; group: string | null }) =>
      assignAutomationGroup(id, group),
    onSuccess: async (_v, { group }) => {
      window.showToast?.(
        group
          ? t('automations.page.movedToGroup', {
              defaultValue: 'Moved to "{{group}}"',
              group: automationGroupName(group),
            })
          : t('automations.page.removedFromGroup', { defaultValue: 'Removed from group' }),
        'success',
      );
      await refresh();
    },
    onError: fail,
  });

  const regroup = useMutation({
    mutationFn: ({
      ids,
      group,
    }: {
      ids: number[];
      group: string | null;
      toast: (n: number) => string;
    }) => regroupAutomations(ids, group),
    onSuccess: async (updated, { toast }) => {
      window.showToast?.(toast(updated), 'success');
      await refresh();
    },
    onError: fail,
  });

  // Deleting every automation in a group is N deletes; the API has no bulk
  // delete. Sequential rather than parallel so a mid-way failure leaves a
  // comprehensible state instead of a scatter of partial results.
  const deleteGroupAll = useMutation({
    mutationFn: async (ids: number[]) => {
      for (const id of ids) await deleteAutomation(id);
      return ids.length;
    },
    onSuccess: async (n) => {
      window.showToast?.(
        t('automations.page.deletedAutomations', {
          count: n,
          defaultValue_one: 'Deleted {{count}} automation',
          defaultValue_other: 'Deleted {{count}} automations',
        }),
        'success',
      );
      await refresh();
    },
    onError: fail,
  });

  // Dragging a row onto a group section reuses the same single-row PUT the
  // row's "Move to group" issues, so both paths land on one endpoint.
  const dnd = useAutomationDnd((dragged, toGroup) =>
    assign.mutate({ id: dragged.id, group: toGroup }),
  );

  // Both sides share ONE endpoint; only owned_by separates them.
  const automations = useMemo(
    () => forSide(readAutomationsList(listQuery.data), side),
    [listQuery.data, side],
  );
  const recent = useMemo(() => activityQuery.data?.recent ?? [], [activityQuery.data]);

  const setSearch = (patch: Partial<AutomationsSearch>) =>
    void navigate({ search: (prev) => ({ ...prev, ...patch }), replace: true });

  // ── Navigation ─────────────────────────────────────────────────────
  //
  // Four places: the overview, every automation, what they did, the guides.
  // Inside the list, `nav` is a lens across the sections (all, attention,
  // scheduled, events, off) or, from an older link, one section on its own.

  const sections = useMemo(() => librarySections(automations), [automations]);
  const sectionKeys = useMemo(() => new Set(sections.map((c) => c.key)), [sections]);

  // A search only exists inside the list: a bare ?q= URL (old bookmark, or a
  // shared link) lands there too, rather than on an overview that would
  // silently swallow the query.
  const searchActive = Boolean(search.q || search.trigger || search.action);
  // A fresh install has no overview to show: the "No automations yet" state
  // lives in the list.
  const noneYet = automations.length === 0;
  // The guides are reference material for existing automations; a fresh
  // install sees the empty state alone, not the empty state plus docs.
  const showGuides = !noneYet;
  const wantsGuides = search.view === 'library' && search.nav === 'guides' && !searchActive;
  const place: 'overview' | 'all' | 'activity' | 'guides' =
    wantsGuides && showGuides
      ? 'guides'
      : search.view === 'activity' && !searchActive && !noneYet
        ? 'activity'
        : search.view === 'library' || searchActive || noneYet
          ? 'all'
          : 'overview';

  const LENS_KEYS = ['all', 'attention', 'scheduled', 'events', 'off'];
  // `system` was one section once; it reads as everything now, which shows both
  const activeNav =
    place === 'all' && (LENS_KEYS.includes(search.nav) || sectionKeys.has(search.nav))
      ? search.nav
      : 'all';

  // Leaving the list leaves the search behind with it: otherwise the
  // searchActive half of `place` would trap the other pills out of reach.
  const cleared = { q: '', trigger: '', action: '' };
  const goOverview = () => setSearch({ view: 'overview', nav: 'all', ...cleared });
  const goLens = (nav: string) => setSearch({ view: 'library', nav, ...cleared });
  const goActivity = () => setSearch({ view: 'activity', nav: 'all', ...cleared });
  const goGuides = () => setSearch({ view: 'library', nav: 'guides', ...cleared });
  const onFind = (name: string) => setSearch({ view: 'library', nav: 'all', q: name });

  const attention = useMemo(
    () => attentionItems(automations, recent).map((item) => item.automation),
    [automations, recent],
  );

  // What the lens holds, before the text and type filters. Needs attention is
  // not `collectionAutomations('attention')`: that one only knows the last run.
  const lensMembers = useCallback(
    (key: string) => (key === 'attention' ? attention : collectionAutomations(automations, key)),
    [attention, automations],
  );
  const members = useMemo(() => lensMembers(activeNav), [lensMembers, activeNav]);

  // The filter matches the rendered label text, so the same formatters that
  // build the row must produce the strings the filter searches.
  const labelFor = useCallback(
    (a: Automation) => ({
      trigger: formatTrigger(a.trigger_type, a.trigger_config, blockLabel),
      action: formatAction(a.action_type, blockLabel),
    }),
    [blockLabel],
  );
  const options = useMemo(() => filterOptions(members), [members]);
  const visible = useMemo(
    () => filterAutomations(members, search, labelFor),
    [members, search, labelFor],
  );
  const filtering = Boolean(search.q || search.trigger || search.action);

  const lenses: LibraryLens[] = [
    {
      key: 'all',
      label: t('automations.page.lensAll', { defaultValue: 'All' }),
      count: automations.length,
    },
    {
      key: 'attention',
      label: t('automations.page.lensAttention', { defaultValue: 'Needs attention' }),
      count: attention.length,
    },
    {
      key: 'scheduled',
      label: t('automations.page.lensScheduled', { defaultValue: 'Scheduled' }),
      count: lensMembers('scheduled').length,
    },
    {
      key: 'events',
      label: t('automations.page.lensEvents', { defaultValue: 'Event-driven' }),
      count: lensMembers('events').length,
    },
    {
      key: 'off',
      label: t('automations.page.lensOff', { defaultValue: 'Switched off' }),
      count: lensMembers('off').length,
    },
  ];

  const librarySectionRows = useMemo(() => {
    const shown = new Set(visible.map((a) => a.id));
    // an older link to one section shows that section alone
    const only = sectionKeys.has(activeNav) ? activeNav : null;
    // on before off, then by the name the row shows
    const inOrder = (rows: Automation[]) =>
      [...rows].sort(
        (a, b) =>
          Number(b.enabled === true || b.enabled === 1) -
            Number(a.enabled === true || a.enabled === 1) ||
          displayName(a).localeCompare(displayName(b)),
      );
    return sections
      .filter((def) => only === null || def.key === only)
      .map((def) => ({
        def,
        rows: inOrder(collectionAutomations(automations, def.key)).filter(
          (a) => only !== null || shown.has(a.id),
        ),
      }))
      .map((section) =>
        only === null
          ? section
          : { ...section, rows: filterAutomations(section.rows, search, labelFor) },
      );
  }, [sections, sectionKeys, activeNav, visible, automations, search, labelFor]);

  const [groupMenu, setGroupMenu] = useState<{
    id: number;
    current: string | null;
    anchor: { top: number; bottom: number; right: number };
  } | null>(null);
  const [deletingGroup, setDeletingGroup] = useState<{ name: string; count: number } | null>(null);

  // music runs unless someone paused it; video and games start paused until
  // turned on, so they are on only once the engine says so
  const masterOn =
    side === 'video'
      ? masterQuery.data?.video === true
      : side === 'games'
        ? masterQuery.data?.games === true
        : masterQuery.data?.music !== false;

  const idsInGroup = (name: string) =>
    collectionAutomations(automations, `group:${name}`).map((a) => a.id);

  const onDeleteGroupChoice = (choice: DeleteGroupChoice) => {
    if (!deletingGroup) return;
    const { name } = deletingGroup;
    const ids = idsInGroup(name);
    setDeletingGroup(null);
    if (choice === 'ungroup') {
      regroup.mutate({
        ids,
        group: null,
        toast: (n) =>
          t('automations.page.groupDissolved', {
            count: n,
            name: automationGroupName(name),
            defaultValue_one:
              'Dissolved group "{{name}}". {{count}} automations moved to My Automations',
            defaultValue_other:
              'Dissolved group "{{name}}". {{count}} automations moved to My Automations',
          }),
      });
    } else {
      deleteGroupAll.mutate(ids);
    }
  };

  const groupActionsFor = (name: string): LibraryGroupActions => {
    const groupMembers = collectionAutomations(automations, `group:${name}`);
    const allEnabled =
      groupMembers.length > 0 && groupMembers.every((a) => a.enabled === true || a.enabled === 1);
    return {
      allEnabled,
      onBulkToggle: () =>
        bulkToggle.mutate({ ids: groupMembers.map((a) => a.id), enabled: !allEnabled }),
      onRename: (next: string) =>
        regroup.mutate({
          ids: groupMembers.map((a) => a.id),
          group: next,
          toast: () =>
            t('automations.page.renamedTo', {
              defaultValue: 'Renamed to "{{name}}"',
              name: next,
            }),
        }),
      onDeleteGroup: () => {
        const count = groupMembers.length;
        // Nothing to decide about an empty group; just refresh it away.
        if (count === 0) return void refresh();
        setDeletingGroup({ name, count });
      },
    };
  };

  const showHistory = (a: Automation) =>
    // Body-attached modal, so unlike the builder it needs no shell handoff.
    window.showAutomationHistory?.(a.id, a.name, a.action_type ?? '');

  const cardHandlers = {
    // Every row needs to know the side is paused, or it goes on advertising
    // countdowns and "Listening" for runs the engine is skipping.
    paused: !masterOn,
    onToggle: (a: Automation) => toggle.mutate(a),
    onRun: (a: Automation) => run.mutate(a),
    onDuplicate: (a: Automation) => duplicate.mutate(a),
    onDelete: (a: Automation) => void confirmDelete(a),
    onEdit: (a: Automation) => openBuilder(a.id),
    // The When block on an opened row edits the server's copy directly.
    onRefresh: () => void refresh(),
    onShowHistory: showHistory,
    progressFor: (id: number) => progress[id],
    blockLabel,
    onAssignGroup: (a: Automation, event: React.MouseEvent) => {
      const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
      setGroupMenu({
        id: a.id,
        current: a.group_name ?? null,
        anchor: { top: rect.top, bottom: rect.bottom, right: rect.right },
      });
    },
  };

  const cardDragProps = (a: Automation) =>
    dnd.cardProps(a.id, a.group_name ?? null, a.is_system === true || a.is_system === 1);

  const pills: { key: typeof place; label: string; count?: number; go: () => void }[] = [
    {
      key: 'overview',
      label: t('automations.page.pillOverview', { defaultValue: 'Overview' }),
      go: goOverview,
    },
    {
      key: 'all',
      label: t('automations.page.pillAll', { defaultValue: 'All automations' }),
      count: automations.length,
      go: () => goLens('all'),
    },
    {
      key: 'activity',
      label: t('automations.page.pillActivity', { defaultValue: 'Activity' }),
      go: goActivity,
    },
    ...(showGuides
      ? [
          {
            key: 'guides' as const,
            label: t('automations.page.pillGuides', { defaultValue: 'Guides' }),
            go: goGuides,
          },
        ]
      : []),
  ];

  const armed = automations.filter((a) => a.enabled === true || a.enabled === 1).length;

  return (
    <div className="page-shell automx">
      <div className="automx-page">
        <header className="automx-head">
          <div className="automx-head-main">
            <h1>{t('automations.page.title', { defaultValue: 'Automations' })}</h1>
            <HeadStatus
              automations={automations}
              armed={armed}
              paused={!masterOn}
              attention={attention.length}
            />
          </div>
          <div className="automx-head-acts">
            <button
              type="button"
              className={`automx-cap automx-master${masterOn ? ' on' : ''}`}
              disabled={master.isPending}
              aria-pressed={masterOn}
              onClick={() => master.mutate(!masterOn)}
              title={
                masterOn
                  ? t('automations.page.masterTitleOn', {
                      defaultValue:
                        'Automations are live. Click to pause every scheduled and event run on this side. Individual switches keep their state, and manual Run still works.',
                    })
                  : t('automations.page.masterTitleOff', {
                      defaultValue:
                        'Automations are paused: nothing runs on a schedule or event. Individual switches keep their state, and manual Run still works.',
                    })
              }
            >
              <span className="automx-master-sw" aria-hidden="true" />
              <span className="automx-master-label">
                {masterOn
                  ? t('automations.page.masterLabelOn', { defaultValue: 'Automations on' })
                  : t('automations.page.masterLabelOff', { defaultValue: 'Paused' })}
              </span>
            </button>
            <button
              type="button"
              className="automx-cap automx-cap-primary automx-new-btn"
              onClick={() => openBuilder()}
            >
              {t('automations.page.newAutomation', { defaultValue: 'New automation' })}
            </button>
          </div>
        </header>

        <PillBar pills={pills} active={place} />

        {/* Keyed so the view settles in on every navigation, not just the
            first paint. */}
        <div className="automx-view" key={place}>
          {place === 'overview' ? (
            <AutomationsOverview
              automations={automations}
              paused={!masterOn}
              blockLabel={blockLabel}
              recent={recent}
              onRun={(a) => run.mutate(a)}
              onEdit={(a) => openBuilder(a.id)}
              onReviewAttention={() => goLens('attention')}
              onFind={onFind}
              onResume={() => master.mutate(true)}
            />
          ) : place === 'guides' ? (
            <div className="automx-guides">
              <AutomationHub />
            </div>
          ) : place === 'activity' ? (
            <AutomationsActivity
              activity={activityQuery.data}
              loading={activityQuery.isPending}
              automations={automations}
              onShowHistory={showHistory}
              outbox={outboxQuery.data}
              canReplay={isAdmin}
              replaying={replay.isPending ? replay.variables : null}
              onReplay={(id) => replay.mutate(id)}
            />
          ) : (
            <AutomationsLibrary
              lenses={lenses}
              active={activeNav}
              onLens={goLens}
              sections={librarySectionRows}
              total={automations.length}
              lensTotal={members.length}
              filtering={filtering}
              search={search}
              setSearch={setSearch}
              filterOptions={options}
              cardDragProps={cardDragProps}
              isCardDragging={dnd.isDraggingCard}
              groupActionsFor={groupActionsFor}
              dnd={{ zoneProps: dnd.zoneProps, overKey: dnd.overKey, dragging: dnd.dragging }}
              onNew={() => openBuilder()}
              onClearFilters={() => setSearch(cleared)}
              {...cardHandlers}
            />
          )}
        </div>
      </div>

      {groupMenu ? (
        <GroupDropdown
          groups={sections.filter((c) => c.kind === 'group').map((c) => c.groupName as string)}
          currentGroup={groupMenu.current}
          anchor={groupMenu.anchor}
          onClose={() => setGroupMenu(null)}
          onAssign={(name) => {
            assign.mutate({ id: groupMenu.id, group: name });
            setGroupMenu(null);
          }}
        />
      ) : null}

      {deletingGroup ? (
        <DeleteGroupDialog
          groupName={automationGroupName(deletingGroup.name)}
          count={deletingGroup.count}
          onChoose={onDeleteGroupChoice}
          onCancel={() => setDeletingGroup(null)}
        />
      ) : null}
    </div>
  );
}

/**
 * The line under the title: how many are on, and when the next one runs. Its
 * own component so the page does not re-render every second for a countdown.
 */
function HeadStatus({
  automations,
  armed,
  paused,
  attention,
}: {
  automations: Automation[];
  armed: number;
  paused: boolean;
  attention: number;
}) {
  useSecondTick();
  const { t } = useTranslation();
  const next = upcomingRuns(automations, paused)[0];
  const off = automations.length - armed;
  if (automations.length === 0)
    return (
      <p className="automx-head-sub">
        {t('automations.page.nothingSetUp', { defaultValue: 'Nothing set up yet' })}
      </p>
    );
  return (
    <p className="automx-head-sub">
      {t('automations.page.headOn', { defaultValue: '{{n}} on', n: armed })}
      {off ? t('automations.page.headOff', { defaultValue: ' · {{n}} off', n: off }) : ''}
      {paused ? (
        t('automations.page.headPaused', { defaultValue: ' · paused' })
      ) : next?.next_run ? (
        <>
          {t('automations.page.headNextRun', { defaultValue: ' · next run ' })}
          <i>{timeUntil(next.next_run)}</i>
        </>
      ) : null}
      {attention ? (
        <b>
          {t('automations.page.headAttention', {
            count: attention,
            defaultValue_one: ' · {{count}} needs attention',
            defaultValue_other: ' · {{count}} need attention',
          })}
        </b>
      ) : null}
    </p>
  );
}

/** The four places, with a pill that slides under the one in view. */
function PillBar<K extends string>({
  pills,
  active,
}: {
  pills: { key: K; label: string; count?: number; go: () => void }[];
  active: K;
}) {
  const { t } = useTranslation();
  const bar = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const host = bar.current;
    const tab = host?.querySelector<HTMLElement>('[aria-selected="true"]');
    if (!host || !tab) return;
    host.style.setProperty('--automx-pill-x', `${tab.offsetLeft}px`);
    host.style.setProperty('--automx-pill-w', `${tab.offsetWidth}px`);
  }, [active, pills.length]);

  return (
    <div
      className="automx-pills"
      role="tablist"
      aria-label={t('automations.page.title', { defaultValue: 'Automations' })}
      ref={bar}
    >
      <span className="automx-pill-ink" aria-hidden="true" />
      {pills.map((pill) => (
        <button
          key={pill.key}
          type="button"
          role="tab"
          className="automx-pill"
          aria-selected={pill.key === active}
          onClick={pill.go}
        >
          {pill.label}
          {pill.count !== undefined ? <small>{pill.count}</small> : null}
        </button>
      ))}
    </div>
  );
}
