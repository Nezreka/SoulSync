/**
 * The paired devices: one quiet line each (what it is, whose, when it was
 * last used), a page at a time, found by search and filters. A line opens
 * for its address, a rename and Unpair; ticked ones are unpaired together,
 * so clearing out what nobody uses any more is one question, not a hundred.
 */

import { type ReactNode, useEffect, useMemo, useState } from 'react';

import { dateLocale, t as i18nT, useTranslation } from '@/i18n';
import { parseUtc } from '@/lib/server-time';

import { Btn, FieldLine, itemClass, Select, StatusWords, TextField } from '../../ui';
import { Icon } from '../../ui/icons';
import { ago } from '../people/model';
import { type Device, renameDevice, revokeDevice, unpairDevices } from './api';
import {
  deviceWhat,
  EVERYTHING,
  type Find,
  findDevices,
  namesOf,
  narrowed,
  PAGE_SIZE,
  peopleChoices,
  SEARCH_FROM,
  type Seen,
  type Sort,
  STALE_DAYS,
  typeChoices,
  unusedFor,
} from './device-list-model';
import css from './device-list.module.css';

const toast = (message: string, type = 'info') =>
  (window as Window & { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);

async function confirm(opts: {
  title: string;
  message: string;
  confirmText: string;
}): Promise<boolean> {
  const dialog = (
    window as Window & {
      showConfirmDialog?: (o: Record<string, unknown>) => Promise<boolean>;
    }
  ).showConfirmDialog;
  return dialog ? dialog({ ...opts, destructive: true }) : true;
}

const SEEN: Array<{ value: Seen; label: string }> = [
  {
    value: 'any',
    get label() {
      return i18nT('settings.devices.list.filters.seenAny', { defaultValue: 'Used any time' });
    },
  },
  {
    value: 'week',
    get label() {
      return i18nT('settings.devices.list.filters.seenWeek', { defaultValue: 'Used this week' });
    },
  },
  {
    value: 'month',
    get label() {
      return i18nT('settings.devices.list.filters.seenMonth', {
        defaultValue: 'Not used in 30 days',
      });
    },
  },
  {
    value: 'stale',
    get label() {
      return i18nT('settings.devices.list.filters.seenStale', {
        count: STALE_DAYS,
        defaultValue: 'Not used in {{count}} days',
      });
    },
  },
];

const SORTS: Array<{ value: Sort; label: string }> = [
  {
    value: 'recent',
    get label() {
      return i18nT('settings.devices.list.sort.recent', { defaultValue: 'Last used first' });
    },
  },
  {
    value: 'unused',
    get label() {
      return i18nT('settings.devices.list.sort.unused', { defaultValue: 'Longest unused first' });
    },
  },
  {
    value: 'name',
    get label() {
      return i18nT('settings.devices.list.sort.name', { defaultValue: 'By name' });
    },
  },
  {
    value: 'person',
    get label() {
      return i18nT('settings.devices.list.sort.person', { defaultValue: 'By person' });
    },
  },
];

const many = (n: number) =>
  i18nT('settings.devices.list.words.devices', {
    count: n,
    defaultValue_one: '{{count}} device',
    defaultValue_other: '{{count}} devices',
  });

export function DeviceList({ devices, onChanged }: { devices: Device[]; onChanged: () => void }) {
  const { t } = useTranslation();
  const [find, setFind] = useState<Find>(EVERYTHING);
  const [page, setPage] = useState(0);
  const [picked, setPicked] = useState<ReadonlySet<number>>(new Set());
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);

  const people = useMemo(() => peopleChoices(devices), [devices]);
  const types = useMemo(() => typeChoices(devices), [devices]);
  const found = useMemo(() => findDevices(devices, find), [devices, find]);
  const stale = useMemo(() => devices.filter((d) => unusedFor(d, STALE_DAYS)).length, [devices]);

  // one unpaired elsewhere is no longer ticked
  useEffect(() => {
    setPicked((prev) => {
      const here = new Set(devices.map((d) => d.id));
      const kept = [...prev].filter((id) => here.has(id));
      return kept.length === prev.size ? prev : new Set(kept);
    });
  }, [devices]);

  const pages = Math.max(1, Math.ceil(found.length / PAGE_SIZE));
  // the last page can empty under you
  const at = Math.min(page, pages - 1);
  const shown = found.slice(at * PAGE_SIZE, (at + 1) * PAGE_SIZE);

  // a new question starts at its first page, with nothing ticked out of sight
  const look = (next: Partial<Find>) => {
    setFind((prev) => ({ ...prev, ...next }));
    setPage(0);
    setOpen(null);
    if (Object.keys(next).some((k) => k !== 'sort')) setPicked(new Set());
  };

  const tick = (ids: number[], on: boolean) =>
    setPicked((prev) => {
      const next = new Set(prev);
      for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });

  const pageIds = shown.map((d) => d.id);
  const pageOn = pageIds.filter((id) => picked.has(id)).length;
  const chosen = devices.filter((d) => picked.has(d.id));

  const unpairPicked = async () => {
    const n = chosen.length;
    const ok = await confirm({
      title: t('settings.devices.list.bulk.confirmTitle', {
        devices: many(n),
        defaultValue: 'Unpair {{devices}}?',
      }),
      message: t('settings.devices.list.bulk.confirmMessage', {
        names: namesOf(chosen),
        defaultValue:
          '{{names}}. They stop working right away. To use one again, pair it with a new code.',
      }),
      confirmText: t('settings.devices.list.bulk.confirmAction', {
        n,
        defaultValue: 'Unpair {{n}}',
      }),
    });
    if (!ok) return;
    setBusy(true);
    const r = await unpairDevices(chosen.map((d) => d.id));
    setBusy(false);
    toast(
      r.ok
        ? t('settings.devices.list.bulk.toastUnpaired', {
            devices: many(r.data.revoked),
            defaultValue: '{{devices}} unpaired',
          })
        : r.message,
      r.ok ? 'info' : 'error',
    );
    if (r.ok) setPicked(new Set());
    onChanged();
  };

  const searchable = devices.length >= SEARCH_FROM;

  return (
    <div className={css.list}>
      {searchable ? (
        <div
          className={css.bar}
          role="search"
          aria-label={t('settings.devices.list.filters.findAria', {
            defaultValue: 'Find a device',
          })}
        >
          <TextField
            id="devices-find"
            className={css.find}
            icon="search"
            type="search"
            placeholder={t('settings.devices.list.filters.findPlaceholder', {
              defaultValue: 'Find by name, person or address',
            })}
            aria-label={t('settings.devices.list.filters.findPlaceholder', {
              defaultValue: 'Find by name, person or address',
            })}
            autoComplete="off"
            value={find.query}
            onChange={(e) => look({ query: e.target.value })}
          />
          {people.length > 1 ? (
            <Select
              aria-label={t('settings.devices.list.filters.whoseAria', {
                defaultValue: 'Whose devices',
              })}
              value={find.person}
              onChange={(e) => look({ person: e.target.value })}
              options={[
                {
                  value: '',
                  label: t('settings.devices.list.filters.everyone', { defaultValue: 'Everyone' }),
                },
                ...people,
              ]}
            />
          ) : null}
          {types.length > 1 ? (
            <Select
              aria-label={t('settings.devices.list.filters.kindAria', {
                defaultValue: 'What kind',
              })}
              value={find.type}
              onChange={(e) => look({ type: e.target.value })}
              options={[
                {
                  value: '',
                  label: t('settings.devices.list.filters.everyKind', {
                    defaultValue: 'Every kind',
                  }),
                },
                ...types,
              ]}
            />
          ) : null}
          <Select
            aria-label={t('settings.devices.list.filters.seenAria', {
              defaultValue: 'When it was used',
            })}
            value={find.seen}
            onChange={(e) => look({ seen: e.target.value as Seen })}
            options={SEEN}
          />
          <Select
            aria-label={t('settings.devices.list.filters.orderAria', { defaultValue: 'Order' })}
            value={find.sort}
            onChange={(e) => look({ sort: e.target.value as Sort })}
            options={SORTS}
          />
        </div>
      ) : null}

      {picked.size ? (
        <div
          className={css.picked}
          role="region"
          aria-label={t('settings.devices.list.bulk.tickedAria', {
            defaultValue: 'Ticked devices',
          })}
        >
          <b role="status">
            {t('settings.devices.list.bulk.ticked', {
              count: picked.size,
              defaultValue: '{{count}} ticked',
            })}
          </b>
          {found.length > picked.size ? (
            <Btn
              small
              kind="ghost"
              onClick={() =>
                tick(
                  found.map((d) => d.id),
                  true,
                )
              }
            >
              {narrowed(find)
                ? t('settings.devices.list.bulk.tickAllFound', {
                    count: found.length,
                    defaultValue: 'Tick all {{count}} found',
                  })
                : t('settings.devices.list.bulk.tickAll', {
                    count: found.length,
                    defaultValue: 'Tick all {{count}}',
                  })}
            </Btn>
          ) : null}
          <Btn small kind="ghost" onClick={() => setPicked(new Set())}>
            {t('settings.devices.list.bulk.clear', { defaultValue: 'Clear' })}
          </Btn>
          <Btn
            small
            kind="danger"
            className={css.end}
            busy={busy}
            onClick={() => void unpairPicked()}
          >
            {t('settings.devices.list.bulk.unpairCount', {
              count: picked.size,
              defaultValue: 'Unpair {{count}}',
            })}
          </Btn>
        </div>
      ) : (
        <div className={css.count}>
          <span role="status">
            {narrowed(find)
              ? t('settings.devices.list.words.filteredCount', {
                  found: found.length,
                  total: many(devices.length),
                  defaultValue: '{{found}} of {{total}}',
                })
              : many(devices.length)}
          </span>
          {narrowed(find) ? (
            <Btn small kind="ghost" onClick={() => look({ ...EVERYTHING, sort: find.sort })}>
              {t('settings.devices.list.words.showAll', { defaultValue: 'Show all' })}
            </Btn>
          ) : searchable && stale ? (
            <Btn small kind="ghost" onClick={() => look({ seen: 'stale', sort: 'unused' })}>
              {t('settings.devices.list.words.staleHint', {
                count: stale,
                days: STALE_DAYS,
                defaultValue: '{{count}} not used in {{days}} days',
              })}
            </Btn>
          ) : null}
        </div>
      )}

      {found.length ? (
        <div
          className={css.table}
          role="table"
          aria-label={t('settings.devices.list.row.tableAria', { defaultValue: 'Paired devices' })}
        >
          <div className={`${css.row} ${css.head}`} role="row">
            <span role="columnheader" className={css.tick}>
              <input
                type="checkbox"
                aria-label={t('settings.devices.list.row.tickPageAria', {
                  defaultValue: 'Tick every device on this page',
                })}
                checked={pageOn === pageIds.length}
                ref={(el) => {
                  if (el) el.indeterminate = pageOn > 0 && pageOn < pageIds.length;
                }}
                onChange={(e) => tick(pageIds, e.target.checked)}
              />
            </span>
            <span role="columnheader">
              {t('settings.devices.list.row.colDevice', { defaultValue: 'Device' })}
            </span>
            <span role="columnheader">
              {t('settings.devices.list.row.colPlaysAs', { defaultValue: 'Plays as' })}
            </span>
            <span role="columnheader">
              {t('settings.devices.list.row.colLastUsed', { defaultValue: 'Last used' })}
            </span>
            <span aria-hidden="true" />
          </div>
          {shown.map((d) => (
            <DeviceRow
              key={d.id}
              d={d}
              ticked={picked.has(d.id)}
              open={open === d.id}
              onTick={(on) => tick([d.id], on)}
              onOpen={() => setOpen(open === d.id ? null : d.id)}
              onChanged={onChanged}
            />
          ))}
        </div>
      ) : (
        <div className={css.none}>
          {t('settings.devices.list.empty.noMatch', {
            defaultValue: 'No paired device matches that.',
          })}
        </div>
      )}

      {pages > 1 ? (
        <nav
          className={css.pager}
          aria-label={t('settings.devices.list.row.pagerAria', {
            defaultValue: 'Pages of devices',
          })}
        >
          <Btn small disabled={at === 0} onClick={() => setPage(at - 1)}>
            {t('settings.devices.list.row.prev', { defaultValue: 'Back' })}
          </Btn>
          <span className={itemClass.dim} role="status">
            {t('settings.devices.list.row.pageRange', {
              from: at * PAGE_SIZE + 1,
              to: at * PAGE_SIZE + shown.length,
              total: found.length,
              defaultValue: '{{from}} to {{to}} of {{total}}',
            })}
          </span>
          <Btn small disabled={at === pages - 1} onClick={() => setPage(at + 1)}>
            {t('settings.devices.list.row.next', { defaultValue: 'Next' })}
          </Btn>
        </nav>
      ) : null}
    </div>
  );
}

function DeviceRow({
  d,
  ticked,
  open,
  onTick,
  onOpen,
  onChanged,
}: {
  d: Device;
  ticked: boolean;
  open: boolean;
  onTick: (on: boolean) => void;
  onOpen: () => void;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const used = d.last_seen_at
    ? ago(d.last_seen_at)
    : t('settings.devices.list.row.never', { defaultValue: 'never' });
  return (
    <div className={css.entry} data-device={d.id} data-open={open || undefined} role="rowgroup">
      <div className={css.row} role="row" data-ticked={ticked || undefined}>
        <span role="cell" className={css.tick}>
          <input
            type="checkbox"
            aria-label={t('settings.devices.list.row.tickAria', {
              name: d.name,
              defaultValue: 'Tick {{name}}',
            })}
            checked={ticked}
            onChange={(e) => onTick(e.target.checked)}
          />
        </span>
        <span role="cell" className={css.name}>
          {/* the whole line opens it: the button's box covers the row */}
          <button type="button" className={css.opener} aria-expanded={open} onClick={onOpen}>
            {d.name}
          </button>
          <span className={css.what}>
            <span className={css.whose}>{`${d.profile_name} · `}</span>
            {deviceWhat(d)}
          </span>
        </span>
        <span role="cell" className={css.person}>
          {d.profile_name}
        </span>
        <span role="cell" className={css.used}>
          {used}
        </span>
        <span className={css.chev} aria-hidden="true">
          <Icon name="down" size={14} />
        </span>
      </div>
      {open ? <DeviceMore d={d} onChanged={onChanged} /> : null}
    </div>
  );
}

const day = (value: string | null) =>
  parseUtc(value)?.toLocaleDateString(dateLocale(), {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  }) ?? '';

/** an opened line: where it connects from, a new name, and the way out */
function DeviceMore({ d, onChanged }: { d: Device; onChanged: () => void }) {
  const { t } = useTranslation();
  const [name, setName] = useState(d.name);
  const [saving, setSaving] = useState(false);
  const next = name.trim();

  const rename = async () => {
    if (!next || next === d.name) return;
    setSaving(true);
    const r = await renameDevice(d.id, next);
    setSaving(false);
    toast(
      r.ok ? t('settings.devices.list.row.renamed', { defaultValue: 'Renamed' }) : r.message,
      r.ok ? 'info' : 'error',
    );
    if (r.ok) onChanged();
  };

  const facts: Array<[string, ReactNode]> = [];
  if (d.last_ip)
    facts.push([
      t('settings.devices.list.row.lastAddress', { defaultValue: 'Last address' }),
      <span className={css.mono}>{d.last_ip}</span>,
    ]);
  if (day(d.created_at))
    facts.push([
      t('settings.devices.list.row.paired', { defaultValue: 'Paired' }),
      day(d.created_at),
    ]);

  return (
    <div className={css.more} role="row">
      <div role="cell" className={css.moreCell}>
        <dl className={css.facts}>
          {facts.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <FieldLine wrap>
          <TextField
            id={`devices-name-${d.id}`}
            className={css.rename}
            aria-label={t('settings.devices.list.row.nameAria', {
              name: d.name,
              defaultValue: 'Name for {{name}}',
            })}
            value={name}
            maxLength={80}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void rename();
              if (e.key === 'Escape') setName(d.name);
            }}
          />
          <Btn
            small
            busy={saving}
            disabled={!next || next === d.name}
            onClick={() => void rename()}
          >
            {t('settings.devices.list.row.rename', { defaultValue: 'Rename' })}
          </Btn>
          <Btn small kind="danger" className={css.end} onClick={() => void unpairOne(d, onChanged)}>
            {t('settings.devices.list.row.unpair', { defaultValue: 'Unpair' })}
          </Btn>
        </FieldLine>
      </div>
    </div>
  );
}

/** unpair one, after asking */
export async function unpairOne(d: Device, onChanged: () => void) {
  const ok = await confirm({
    title: i18nT('settings.devices.list.row.unpairTitle', {
      name: d.name,
      defaultValue: 'Unpair {{name}}?',
    }),
    message: i18nT('settings.devices.list.row.unpairMessage', {
      defaultValue: 'It stops working right away. To use it again, pair it with a new code.',
    }),
    confirmText: i18nT('settings.devices.list.row.unpair', { defaultValue: 'Unpair' }),
  });
  if (!ok) return;
  const r = await revokeDevice(d.id);
  toast(
    r.ok
      ? i18nT('settings.devices.list.row.unpairedToast', {
          name: d.name,
          defaultValue: '{{name}} unpaired',
        })
      : r.message,
    r.ok ? 'info' : 'error',
  );
  onChanged();
}

/** a device that has its code but no profile yet: it counts down apart */
export function WaitingDevice({
  d,
  left,
  onChanged,
}: {
  d: Device;
  /** "8:58" */
  left: string;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  return (
    <>
      <span className={`${itemClass.main} ${css.waiting}`}>
        {d.name} <span className={itemClass.dim}>{deviceWhat(d)}</span>
      </span>
      <span className={itemClass.cells}>
        <StatusWords tone="warn">
          {t('settings.devices.list.row.waiting', {
            left,
            defaultValue: 'No profile picked yet · {{left}} left',
          })}
        </StatusWords>
        <Btn small kind="ghost" onClick={() => void unpairOne(d, onChanged)}>
          {t('settings.devices.list.row.unpair', { defaultValue: 'Unpair' })}
        </Btn>
      </span>
    </>
  );
}
