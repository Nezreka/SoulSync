import { useState } from 'react';

import { automationGroupName } from '@/features/automations/names';
import { t as i18nT, useTranslation } from '@/i18n';

import type { AutomationRunState } from '../-automations.progress';
import type { Automation, AutomationsSearch } from '../-automations.types';

import { formatAction, formatTrigger } from '../-automations.format';
import { type CollectionDef, collectionGroupName } from '../-automations.helpers';
import { AUTO_FILTER_BAR_MIN } from '../-automations.types';
import { type AutomationCardHandlers, AutomationCard } from './automation-card';

export interface LibraryGroupActions {
  /** Every member is enabled: drives the Enable all / Disable all label. */
  allEnabled: boolean;
  onBulkToggle: () => void;
  onRename: (next: string) => void;
  onDeleteGroup: () => void;
}

export interface LibraryLens {
  key: string;
  label: string;
  count: number;
}

export interface LibrarySection {
  def: CollectionDef;
  /** the section's automations after the lens and the filters */
  rows: Automation[];
}

export interface SectionDnd {
  zoneProps: (
    key: string,
    group: string | null,
    opts?: { isProtected?: boolean; onExpand?: () => void },
  ) => Record<string, unknown>;
  overKey: string | null;
  dragging: boolean;
}

interface Props extends AutomationCardHandlers {
  /** All, Needs attention, Scheduled, Event-driven, Switched off. */
  lenses: LibraryLens[];
  /** the lens in force, or a section key when one section is shown alone */
  active: string;
  onLens: (key: string) => void;
  sections: LibrarySection[];
  /** every automation on this side, before any lens or filter */
  total: number;
  /** how many the lens holds before the text and type filters */
  lensTotal: number;
  filtering: boolean;
  search: AutomationsSearch;
  setSearch: (patch: Partial<AutomationsSearch>) => void;
  filterOptions: { triggers: string[]; actions: string[] };
  progressFor: (id: number) => AutomationRunState | undefined;
  cardDragProps: (a: Automation) => Record<string, unknown>;
  isCardDragging: (id: number) => boolean;
  /** Bulk toggle, rename and delete for a user group. */
  groupActionsFor: (groupName: string) => LibraryGroupActions;
  dnd: SectionDnd;
  onNew: () => void;
  onClearFilters: () => void;
}

/** The section's one-line note: a built-in section, a user group, or the def's own words. */
function sectionNote(key: string, def: CollectionDef, isGroup: boolean): string {
  if (key === 'operations')
    return i18nT('automations.library.sections.operations', {
      defaultValue: 'The pipeline: wishlist, watchlist, scans, database',
    });
  if (key === 'maintenance')
    return i18nT('automations.library.sections.maintenance', {
      defaultValue: 'Cleanup, backups and the Tools jobs on a timer',
    });
  if (key === 'ungrouped')
    return i18nT('automations.library.sections.ungrouped', {
      defaultValue: 'Ones you built, not filed into a group',
    });
  return isGroup
    ? i18nT('automations.library.sections.yours', { defaultValue: 'A group of yours' })
    : def.description;
}

/** The empty state for a lens that holds nothing, or null when the lens has none. */
function emptyLens(key: string): { title: string; text: string } | null {
  switch (key) {
    case 'attention':
      return {
        title: i18nT('automations.library.empty.attentionTitle', {
          defaultValue: 'Nothing needs attention',
        }),
        text: i18nT('automations.library.empty.attentionText', {
          defaultValue: 'Every automation that is on ran as configured.',
        }),
      };
    case 'off':
      return {
        title: i18nT('automations.library.empty.offTitle', {
          defaultValue: 'Nothing switched off',
        }),
        text: i18nT('automations.library.empty.offText', {
          defaultValue: 'Every automation is on.',
        }),
      };
    case 'scheduled':
      return {
        title: i18nT('automations.library.empty.scheduledTitle', {
          defaultValue: 'No scheduled automations',
        }),
        text: i18nT('automations.library.empty.scheduledText', {
          defaultValue: 'Ones on a timer show here.',
        }),
      };
    case 'events':
      return {
        title: i18nT('automations.library.empty.eventsTitle', {
          defaultValue: 'No event-driven automations',
        }),
        text: i18nT('automations.library.empty.eventsText', {
          defaultValue: 'Ones that wait for something to happen show here.',
        }),
      };
    default:
      return null;
  }
}

function SectionHead({
  def,
  count,
  open,
  onToggle,
  actions,
}: {
  def: CollectionDef;
  count: number;
  open: boolean;
  onToggle: () => void;
  actions?: LibraryGroupActions;
}) {
  const [renaming, setRenaming] = useState<string | null>(null);
  const { t } = useTranslation();
  const groupName = collectionGroupName(def.key);
  const system = def.key === 'operations' || def.key === 'maintenance';
  const note = sectionNote(def.key, def, groupName !== null);

  const commitRename = () => {
    setRenaming((draft) => {
      if (draft === null) return null;
      const next = draft.trim();
      if (next && groupName && next !== groupName) actions?.onRename(next);
      return null;
    });
  };

  return (
    <div className="automx-sec-head">
      {renaming === null ? (
        <button type="button" className="automx-sec-toggle" aria-expanded={open} onClick={onToggle}>
          <h3>{def.label}</h3>
          <span className="automx-sec-note">
            {count} · {note}
          </span>
        </button>
      ) : (
        <input
          className="automx-rename-input"
          aria-label={t('automations.library.renameGroupInputAria', {
            group: automationGroupName(groupName ?? ''),
            defaultValue: 'Rename group {{group}}',
          })}
          value={renaming}
          autoFocus
          onChange={(e) => setRenaming(e.target.value)}
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === 'Enter') {
              e.preventDefault();
              commitRename();
            }
            if (e.key === 'Escape') setRenaming(null);
          }}
          onBlur={commitRename}
        />
      )}
      <span className="automx-sec-side">
        {system ? (
          <span className="automx-chip">
            {t('automations.library.systemChip', { defaultValue: 'System' })}
          </span>
        ) : null}
        {actions && open ? (
          <>
            <button
              type="button"
              className="automx-cap"
              title={
                actions.allEnabled
                  ? t('automations.library.disableAll', { defaultValue: 'Disable all' })
                  : t('automations.library.enableAll', { defaultValue: 'Enable all' })
              }
              onClick={actions.onBulkToggle}
            >
              {actions.allEnabled
                ? t('automations.library.disableAll', { defaultValue: 'Disable all' })
                : t('automations.library.enableAll', { defaultValue: 'Enable all' })}
            </button>
            <button
              type="button"
              className="automx-cap"
              title={t('automations.library.renameGroupTitle', { defaultValue: 'Rename group' })}
              onClick={() => setRenaming(groupName ?? '')}
            >
              {t('automations.library.renameGroupButton', { defaultValue: 'Rename' })}
            </button>
            <button
              type="button"
              className="automx-cap automx-cap-danger"
              title={t('automations.library.deleteGroupTitle', { defaultValue: 'Delete group' })}
              onClick={actions.onDeleteGroup}
            >
              {t('automations.library.deleteGroupButton', { defaultValue: 'Delete' })}
            </button>
          </>
        ) : null}
        <button
          type="button"
          className="automx-icon-btn automx-chevron"
          aria-label={
            open
              ? t('automations.library.collapseSection', {
                  name: def.label,
                  defaultValue: 'Collapse {{name}}',
                })
              : t('automations.library.expandSection', {
                  name: def.label,
                  defaultValue: 'Expand {{name}}',
                })
          }
          aria-expanded={open}
          onClick={onToggle}
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="m4 6 4 4 4-4" />
          </svg>
        </button>
      </span>
    </div>
  );
}

/**
 * Every automation, as sections of rows.
 *
 * The lenses across the top (All, Needs attention, Scheduled, Event-driven,
 * Switched off) cut across the sections. Maintenance starts folded under All:
 * it is fifty rows that mirror the Tools page jobs, and it would bury the
 * twenty a person came for. Any lens or search unfolds it.
 */
export function AutomationsLibrary({
  lenses,
  active,
  onLens,
  sections,
  total,
  lensTotal,
  filtering,
  search,
  setSearch,
  filterOptions,
  progressFor,
  cardDragProps,
  isCardDragging,
  groupActionsFor,
  dnd,
  onNew,
  onClearFilters,
  ...cardHandlers
}: Props) {
  // sections the user folded or unfolded by hand; the rest follow the default
  const [folded, setFolded] = useState<Record<string, boolean>>({});
  const [openId, setOpenId] = useState<number | null>(null);
  const { t } = useTranslation();

  const plain = active === 'all' && !filtering;
  const isOpen = (key: string) => folded[key] ?? !(plain && key === 'maintenance');
  const shown = sections.reduce((n, s) => n + s.rows.length, 0);

  // A fresh install: the only thing on the page is the invitation.
  if (total === 0) {
    return (
      <div className="automx-empty">
        <div className="automx-empty-title">
          {t('automations.library.empty.title', { defaultValue: 'No automations yet' })}
        </div>
        <div className="automx-empty-text">
          {t('automations.library.empty.text', {
            defaultValue:
              'Automations watch for things happening and do the tedious work for you: retrying downloads, scanning for new releases, tidying the library.',
          })}
        </div>
        <button type="button" className="automx-cap automx-cap-primary" onClick={onNew}>
          {t('automations.library.newAutomation', { defaultValue: 'New automation' })}
        </button>
      </div>
    );
  }

  return (
    <div className="automx-library">
      <div className="automx-bar">
        <div
          className="automx-lenses"
          role="group"
          aria-label={t('automations.library.lensesAria', { defaultValue: 'Show' })}
        >
          {lenses.map((lens) => (
            <button
              key={lens.key}
              type="button"
              className={`automx-cap automx-lens${lens.key === 'attention' && lens.count > 0 ? ' alert' : ''}`}
              aria-pressed={active === lens.key}
              onClick={() => onLens(lens.key)}
            >
              {lens.label} <small>{lens.count}</small>
            </button>
          ))}
        </div>
        {/* one group, so a narrow bar moves the search and its two filters to
            the next line together instead of orphaning the last one */}
        <div className="automx-filters">
          <input
            type="search"
            className="automx-search"
            placeholder={t('automations.library.searchPlaceholder', {
              defaultValue: 'Search automations',
            })}
            aria-label={t('automations.library.searchPlaceholder', {
              defaultValue: 'Search automations',
            })}
            value={search.q}
            onChange={(e) => setSearch({ q: e.target.value })}
          />
          {lensTotal >= AUTO_FILTER_BAR_MIN ? (
            <>
              <select
                className="automx-select"
                aria-label={t('automations.library.filterByTrigger', {
                  defaultValue: 'Filter by trigger',
                })}
                value={search.trigger}
                onChange={(e) => setSearch({ trigger: e.target.value })}
              >
                <option value="">
                  {t('automations.library.allTriggers', { defaultValue: 'All Triggers' })}
                </option>
                {filterOptions.triggers.map((type) => (
                  <option key={type} value={type}>
                    {formatTrigger(type, {}, cardHandlers.blockLabel)}
                  </option>
                ))}
              </select>
              <select
                className="automx-select"
                aria-label={t('automations.library.filterByAction', {
                  defaultValue: 'Filter by action',
                })}
                value={search.action}
                onChange={(e) => setSearch({ action: e.target.value })}
              >
                <option value="">
                  {t('automations.library.allActions', { defaultValue: 'All Actions' })}
                </option>
                {filterOptions.actions.map((type) => (
                  <option key={type} value={type}>
                    {formatAction(type, cardHandlers.blockLabel)}
                  </option>
                ))}
              </select>
            </>
          ) : null}
          {filtering ? (
            <span className="automx-filter-count">
              {t('automations.library.filterCount', {
                shown,
                total: lensTotal,
                defaultValue: '{{shown}} of {{total}}',
              })}
            </span>
          ) : null}
        </div>
      </div>

      {shown === 0 && filtering ? (
        <div className="automx-empty automx-empty-small">
          <div className="automx-empty-title">
            {t('automations.library.noMatches', { defaultValue: 'No matches' })}
          </div>
          <div className="automx-empty-text">
            {t('automations.library.noMatchesText', {
              defaultValue: 'Nothing in here matches those filters.',
            })}
          </div>
          <button type="button" className="automx-cap" onClick={onClearFilters}>
            {t('automations.library.clearFilters', { defaultValue: 'Clear filters' })}
          </button>
        </div>
      ) : shown === 0 && emptyLens(active) ? (
        <div className="automx-empty automx-empty-small">
          <div className="automx-empty-title">{emptyLens(active)?.title}</div>
          <div className="automx-empty-text">{emptyLens(active)?.text}</div>
        </div>
      ) : (
        sections.map(({ def, rows }) => {
          const groupName = collectionGroupName(def.key);
          const system = def.key === 'operations' || def.key === 'maintenance';
          const droppable = groupName !== null || def.key === 'ungrouped';
          // an empty section only shows when nothing is narrowing the list:
          // the unfiled one, as the place to start
          if (rows.length === 0 && !(plain && def.key === 'ungrouped')) return null;
          const open = isOpen(def.key);
          const toggle = () => setFolded((f) => ({ ...f, [def.key]: !open }));
          const zone = droppable
            ? dnd.zoneProps(def.key, groupName, {
                onExpand: () => setFolded((f) => ({ ...f, [def.key]: false })),
              })
            : {};
          return (
            <section
              key={def.key}
              className={`automx-sec${open ? ' open' : ''}${
                droppable && dnd.overKey === def.key ? ' automx-drop-target' : ''
              }${system && dnd.dragging ? ' automx-drop-off' : ''}`}
              data-section={def.key}
              aria-label={def.label}
              {...zone}
            >
              <SectionHead
                def={def}
                count={rows.length}
                open={open}
                onToggle={toggle}
                actions={groupName !== null ? groupActionsFor(groupName) : undefined}
              />
              {open ? (
                <div className="automx-sec-body">
                  {rows.length === 0 ? (
                    <div className="automx-empty automx-empty-small">
                      <div className="automx-empty-title">
                        {t('automations.library.nothingHereTitle', {
                          defaultValue: 'Nothing here yet',
                        })}
                      </div>
                      <div className="automx-empty-text">
                        {t('automations.library.nothingHereText', {
                          defaultValue:
                            'New automation builds one. Drag a row onto a group to file it.',
                        })}
                      </div>
                    </div>
                  ) : (
                    rows.map((a) => (
                      <AutomationCard
                        key={a.id}
                        automation={a}
                        progress={progressFor(a.id)}
                        dragProps={cardDragProps(a)}
                        isDragging={isCardDragging(a.id)}
                        open={openId === a.id}
                        onOpenChange={(next) => setOpenId(next ? a.id : null)}
                        {...cardHandlers}
                      />
                    ))
                  )}
                </div>
              ) : null}
            </section>
          );
        })
      )}
    </div>
  );
}
