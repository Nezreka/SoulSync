/**
 * The controls Global policy and Templates share: the category rail, a
 * category's rows (one control per permission kind), the quality list and
 * the save bar with its impact line. The per-person editor (piece E) has
 * its own sheet; these follow the same mockup.
 */

import { type KeyboardEvent, type ReactNode, useId, useRef } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type {
  Catalogue,
  CatalogueRow,
  Category,
  Count,
  Impact,
  PermMap,
  PermValue,
  QualityOption,
  QualityOptions,
} from './types';

import { Icon } from './icons';
import {
  MODES,
  RATINGS,
  aboveCeiling,
  capLine,
  heldAt,
  idOutside,
  impactLine,
  isCount,
  modeLabel,
  needsLine,
  periodWords,
  qualityFor,
  ratingLabel,
  rowById,
  rowsFor,
  showRated,
  str,
} from './model';
import css from './people.module.css';

export type Layer = 'P' | 'T';

// ── small parts ──

export function Switch({
  checked,
  label,
  disabled,
  small,
  warn,
  onChange,
}: {
  checked: boolean;
  label: string;
  disabled?: boolean;
  small?: boolean;
  warn?: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      className={[css.sw, small ? css.swSmall : '', warn ? css.swWarn : ''].join(' ')}
      onClick={() => onChange(!checked)}
    />
  );
}

export function Seg<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: Array<{ value: T; label: string; disabled?: boolean }>;
  value: T;
  onChange: (next: T) => void;
}) {
  return (
    <div className={css.seg} role="group" aria-label={label}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          className={css.segB}
          aria-pressed={o.value === value}
          disabled={o.disabled}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function LockLine({ children }: { children: ReactNode }) {
  return (
    <div className={css.prov}>
      <span className={css.provLock}>
        <Icon name="lock" />
        {children}
      </span>
    </div>
  );
}

// ── the rail ──

export function Rail({
  label,
  categories,
  current,
  marked,
  markTitle,
  onSelect,
  note,
  idPrefix,
}: {
  label: string;
  categories: Category[];
  current: string;
  marked: Set<string>;
  markTitle: string;
  onSelect: (id: string) => void;
  note?: ReactNode;
  idPrefix: string;
}) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const move = (event: KeyboardEvent, index: number) => {
    const keys: Record<string, number> = {
      ArrowDown: 1,
      ArrowRight: 1,
      ArrowUp: -1,
      ArrowLeft: -1,
    };
    let next = -1;
    if (event.key in keys) next = (index + keys[event.key] + categories.length) % categories.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = categories.length - 1;
    if (next < 0) return;
    event.preventDefault();
    const id = categories[next].id;
    onSelect(id);
    refs.current[id]?.focus();
  };
  return (
    <div className={css.rail} role="tablist" aria-label={label} aria-orientation="vertical">
      {categories.map((c, i) => (
        <button
          key={c.id}
          ref={(el) => {
            refs.current[c.id] = el;
          }}
          type="button"
          role="tab"
          id={`${idPrefix}-tab-${c.id}`}
          aria-controls={`${idPrefix}-pane`}
          aria-selected={c.id === current}
          tabIndex={c.id === current ? 0 : -1}
          className={css.railB}
          onClick={() => onSelect(c.id)}
          onKeyDown={(e) => move(e, i)}
        >
          <Icon name={c.id} />
          {c.label}
          {marked.has(c.id) ? <span className={css.mk} title={markTitle} /> : null}
          {marked.has(c.id) ? <span className={css.srOnly}>{markTitle}</span> : null}
        </button>
      ))}
      {note ? (
        <>
          <div className={css.railSep} />
          <p className={css.railNote}>{note}</p>
        </>
      ) : null}
    </div>
  );
}

// ── one row's control ──

const COUNT_N = [0, 1, 2, 3, 5, 10, 15, 20, 30, 50, 100];
const COUNT_DAYS = [1, 7, 30];

function CountControl({
  row,
  value,
  disabled,
  onChange,
}: {
  row: CatalogueRow;
  value: Count;
  disabled?: boolean;
  onChange: (v: Count) => void;
}) {
  const { t } = useTranslation();
  const ns = COUNT_N.includes(value.n) ? COUNT_N : [...COUNT_N, value.n].sort((a, b) => a - b);
  const days = COUNT_DAYS.includes(value.days)
    ? COUNT_DAYS
    : [...COUNT_DAYS, value.days].sort((a, b) => a - b);
  return (
    <>
      <select
        className={css.sel}
        aria-label={t('settings.people.controls.countHowManyAria', {
          label: row.label,
          defaultValue: '{{label}}: how many',
        })}
        value={value.n}
        disabled={disabled}
        onChange={(e) => onChange({ ...value, n: Number(e.target.value) })}
      >
        {ns.map((n) => (
          <option key={n} value={n}>
            {n === 0
              ? t('settings.people.controls.countNoLimit', { defaultValue: 'No limit' })
              : t('settings.people.controls.countAsksOption', {
                  count: n,
                  defaultValue_one: '{{count}} ask',
                  defaultValue_other: '{{count}} asks',
                })}
          </option>
        ))}
      </select>
      {value.n ? (
        <select
          className={css.sel}
          aria-label={t('settings.people.controls.countPerAria', {
            label: row.label,
            defaultValue: '{{label}}: per',
          })}
          value={value.days}
          disabled={disabled}
          onChange={(e) => onChange({ ...value, days: Number(e.target.value) })}
        >
          {days.map((d) => (
            <option key={d} value={d}>
              {d === 1
                ? t('settings.people.controls.perDay', { defaultValue: 'per day' })
                : d === 7
                  ? t('settings.people.controls.perWeek', { defaultValue: 'per week' })
                  : d === 30
                    ? t('settings.people.controls.perMonth', { defaultValue: 'per month' })
                    : periodWords(d)}
            </option>
          ))}
        </select>
      ) : null}
    </>
  );
}

const MODE_HELP: Record<string, string> = {
  get download() {
    return i18nT('settings.people.controls.helpAutoApprove', {
      defaultValue: 'Auto-approve: it downloads as soon as they pick it.',
    });
  },
  get ask() {
    return i18nT('settings.people.controls.helpRequireApproval', {
      defaultValue: 'Require approval: what they pick lands in your Requests.',
    });
  },
  get none() {
    return i18nT('settings.people.controls.helpRequestsOff', {
      defaultValue: 'Requests off: they can look, but not ask.',
    });
  },
};

/** a podcast's own words: following is always allowed, episodes are asked for */
const PODCAST_HELP: Record<string, string> = {
  get download() {
    return i18nT('settings.people.controls.helpPodcastAutoApprove', {
      defaultValue: 'Auto-approve: new episodes of shows they follow download on their own.',
    });
  },
  get ask() {
    return i18nT('settings.people.controls.helpPodcastRequireApproval', {
      defaultValue: 'Require approval: they ask for episodes, and each one lands in your Requests.',
    });
  },
  get none() {
    return i18nT('settings.people.controls.helpPodcastFollowOnly', {
      defaultValue: 'Follow only: they follow shows and play episodes, nothing downloads for them.',
    });
  },
};

function modeHelpFor(row: CatalogueRow, value: PermValue): string {
  const words = row.id === 'podcasts.get' ? PODCAST_HELP : MODE_HELP;
  return words[str(value)] ?? row.help;
}

const POLICY_TITLE: Partial<Record<string, (row: CatalogueRow) => string>> = {
  rating: () =>
    i18nT('settings.people.controls.policyTitleRating', {
      defaultValue: 'Maximum content rating',
    }),
  count: () =>
    i18nT('settings.people.controls.policyTitleCount', {
      defaultValue: 'Maximum request limit',
    }),
};

function policyHelp(row: CatalogueRow): string {
  switch (row.kind) {
    case 'mode':
      return row.id === 'podcasts.get'
        ? i18nT('settings.people.controls.helpPolicyModePodcasts', {
            defaultValue:
              'Require approval sends every episode to your Requests. Follow only: they follow shows, nothing downloads for them.',
          })
        : i18nT('settings.people.controls.helpPolicyMode', {
            defaultValue:
              'Require approval sends every one to your Requests, even for people whose template says Auto-approve.',
          });
    case 'rating':
      if (row.id.startsWith('games.'))
        return i18nT('settings.people.controls.helpPolicyRatingGames', {
          defaultValue: 'Same as movies keeps games at the movie limit for every member.',
        });
      if (showRated(row)) {
        const subject = row.id.startsWith('anime.')
          ? i18nT('settings.people.controls.subjectAnime', { defaultValue: 'anime' })
          : i18nT('settings.people.controls.subjectShows', { defaultValue: 'shows' });
        return i18nT('settings.people.controls.helpPolicyRatingShows', {
          subject,
          defaultValue: 'Same as movies keeps {{subject}} at the movie limit for every member.',
        });
      }
      return i18nT('settings.people.controls.helpPolicyRating', {
        defaultValue: 'Titles above it, or with no rating, stay out of sight for every member.',
      });
    case 'count':
      return i18nT('settings.people.controls.helpPolicyCount', {
        defaultValue:
          'No template or person can go above this. An album, a movie or a season is one ask.',
      });
    case 'restrict':
      return i18nT('settings.people.controls.helpPolicyRestrict', {
        defaultValue: 'On: left out for every member, whatever their template says.',
      });
    case 'bool':
      return i18nT('settings.people.controls.helpPolicyBool', {
        help: row.help,
        defaultValue: '{{help}} Off: only admins get it.',
      });
    default:
      return row.help;
  }
}

function RowControl({
  row,
  value,
  ceiling,
  layer,
  disabled,
  onChange,
}: {
  row: CatalogueRow;
  value: PermValue;
  ceiling: PermValue | undefined;
  layer: Layer;
  disabled: boolean;
  onChange: (v: PermValue) => void;
}) {
  const capped = layer === 'T' && ceiling !== undefined && aboveCeiling(row, value, ceiling);
  switch (row.kind) {
    case 'bool':
    case 'restrict': {
      const forced = row.kind === 'restrict' && layer === 'T' && ceiling === true;
      const shown = row.kind === 'bool' ? value === true && !capped : value === true || forced;
      return (
        <Switch
          checked={shown}
          label={row.label}
          disabled={disabled || capped || forced}
          onChange={(next) => onChange(next)}
        />
      );
    }
    case 'mode': {
      // the option in force is the pressed one: a template asking for more
      // than the policy allows shows what it gets, never what it asks (#2189)
      const shown = layer === 'T' ? heldAt(row, value, ceiling) : value;
      const options = MODES.filter((m) => row.values.includes(m)).map((m) => ({
        value: m,
        label: modeLabel(row, m, layer),
        disabled:
          disabled || (layer === 'T' && ceiling !== undefined && aboveCeiling(row, m, ceiling)),
      }));
      return (
        <Seg
          label={row.label}
          options={options}
          value={str(shown) as (typeof MODES)[number]}
          onChange={(m) => onChange(m)}
        />
      );
    }
    case 'rating': {
      const tv = showRated(row);
      const games = row.id.startsWith('games.');
      const values = tv || games ? ['follow', ...RATINGS] : RATINGS;
      const shown = layer === 'T' ? heldAt(row, value ?? 'any', ceiling) : value;
      return (
        <select
          className={css.sel}
          aria-label={row.label}
          value={str(shown ?? 'any')}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
        >
          {values.map((r) => (
            <option
              key={r}
              value={r}
              disabled={layer === 'T' && ceiling !== undefined && aboveCeiling(row, r, ceiling)}
            >
              {ratingLabel(r, games ? 'games' : tv)}
            </option>
          ))}
        </select>
      );
    }
    case 'count': {
      const raw = isCount(value) ? value : { n: 0, days: 7 };
      const shown = layer === 'T' ? heldAt(row, raw, ceiling) : raw;
      return (
        <CountControl
          row={row}
          value={isCount(shown) ? shown : raw}
          disabled={disabled}
          onChange={onChange}
        />
      );
    }
    default:
      return null;
  }
}

// ── quality ──

function ids(value: PermValue, options: QualityOption[]): number[] {
  if (value === '*') return options.map((o) => o.id);
  return Array.isArray(value) ? (value.filter((v) => typeof v === 'number') as number[]) : [];
}

function tagClass(tag: string) {
  return tag === '4k' ? css.tagGold : css.tagInfo;
}

function QualityGroup({
  setRow,
  choiceRow,
  flagRow,
  values,
  ceiling,
  layer,
  quality,
  disabled,
  onChange,
}: {
  setRow: CatalogueRow;
  choiceRow?: CatalogueRow;
  flagRow?: CatalogueRow;
  values: PermMap;
  ceiling: PermMap | null;
  layer: Layer;
  quality: QualityOptions | null;
  disabled: boolean;
  onChange: (id: string, v: PermValue) => void;
}) {
  const { t } = useTranslation();
  const options = qualityFor(setRow, quality);
  const value = values[setRow.id];
  const chosen = ids(value, options);
  const ceil = ceiling?.[setRow.id];
  const flags = flagRow ? values[flagRow.id] : undefined;
  const flagList = Array.isArray(flags) ? flags : [];
  const ceilFlags = flagRow && ceiling ? ceiling[flagRow.id] : undefined;
  const policyAsks = (o: QualityOption) =>
    Array.isArray(ceilFlags) &&
    (ceilFlags.includes(o.id) || (o.tags ?? []).some((t) => ceilFlags.includes(t)));

  const toggle = (id: number, on: boolean) => {
    const next = on ? [...new Set([...chosen, id])] : chosen.filter((x) => x !== id);
    const all = options.every((o) => next.includes(o.id));
    onChange(setRow.id, all ? '*' : options.filter((o) => next.includes(o.id)).map((o) => o.id));
  };
  const flag = (id: number, on: boolean) => {
    if (!flagRow) return;
    const next = on ? [...new Set([...flagList, id])] : flagList.filter((x) => x !== id);
    onChange(flagRow.id, next);
  };
  const choice = choiceRow ? values[choiceRow.id] : null;
  const outsideOf = (o: QualityOption) =>
    layer === 'T' && ceil !== undefined && idOutside(ceil, o.id);
  const allowed = options.filter((o) => chosen.includes(o.id) && !outsideOf(o));

  if (!options.length) {
    return (
      <div className={css.row}>
        <div>
          <div className={css.rowT}>{setRow.label}</div>
          <div className={css.rowD}>
            {t('settings.people.controls.qualityNoProfiles', {
              defaultValue: 'No quality profiles for this kind of title yet.',
            })}
          </div>
        </div>
      </div>
    );
  }
  return (
    <>
      <div className={css.qlist}>
        {options.map((o) => {
          const outside = outsideOf(o);
          const on = chosen.includes(o.id) && !outside;
          const asks = policyAsks(o);
          return (
            <div className={css.q} key={o.id}>
              <button
                type="button"
                role="checkbox"
                className={css.cb}
                aria-checked={on}
                aria-label={o.name}
                disabled={disabled || outside}
                onClick={() => toggle(o.id, !on)}
              />
              <div>
                <div className={css.qn}>
                  {o.name}
                  {(o.tags ?? []).map((tag) => (
                    <span key={tag} className={`${css.tag} ${tagClass(tag)}`}>
                      {tag === '4k' ? '4K' : tag.charAt(0).toUpperCase() + tag.slice(1)}
                    </span>
                  ))}
                  {o.is_default || (o.id === 0 && o.name === 'Default') ? (
                    <span className={`${css.tag} ${css.tagAccent}`}>
                      {t('settings.people.controls.qualityDefault', { defaultValue: 'Default' })}
                    </span>
                  ) : null}
                </div>
                {o.range ? <div className={css.qRange}>{o.range}</div> : null}
                {outside ? (
                  <LockLine>
                    {t('settings.people.controls.lockAdminsOnly', {
                      defaultValue: 'Global policy: admins only',
                    })}
                  </LockLine>
                ) : null}
              </div>
              {flagRow && on ? (
                <span className={css.qAsk}>
                  {asks
                    ? t('settings.people.controls.policyAsks', {
                        defaultValue: 'Global policy asks',
                      })
                    : t('settings.people.controls.needsMyOk', { defaultValue: 'Needs my OK' })}
                  <Switch
                    small
                    warn
                    checked={asks || flagList.includes(o.id)}
                    label={t('settings.people.controls.switchNeedsOkAria', {
                      name: o.name,
                      defaultValue: '{{name}} needs your OK',
                    })}
                    disabled={disabled || asks}
                    onChange={(next) => flag(o.id, next)}
                  />
                </span>
              ) : !on && layer === 'P' ? (
                <span className={css.t2}>
                  {t('settings.people.controls.adminsOnly', { defaultValue: 'Admins only' })}
                </span>
              ) : (
                <span />
              )}
            </div>
          );
        })}
      </div>
      {choiceRow ? (
        <div className={css.qFoot}>
          <label>
            {t('settings.people.controls.defaultQualityProfile', {
              defaultValue: 'Default quality profile',
            })}
            <select
              className={css.sel}
              aria-label={choiceRow.label}
              value={choice == null ? '' : str(choice)}
              disabled={disabled}
              onChange={(e) =>
                onChange(choiceRow.id, e.target.value === '' ? null : Number(e.target.value))
              }
            >
              <option value="">
                {t('settings.people.controls.serverDefault', { defaultValue: 'Server default' })}
              </option>
              {allowed.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </select>
          </label>
          <span className={`${css.t2} ${css.wrap}`}>
            {allowed.length === 0
              ? t('settings.people.controls.qualityNothingTicked', {
                  defaultValue: 'Nothing ticked: they can still ask, and get the server default.',
                })
              : allowed.length === 1
                ? t('settings.people.controls.qualityOneAllowed', {
                    defaultValue: 'With one allowed there is no menu.',
                  })
                : t('settings.people.controls.qualityAllowedCount', {
                    count: allowed.length,
                    defaultValue: 'With {{count}} allowed they get a short menu of just these.',
                  })}
          </span>
        </div>
      ) : null}
    </>
  );
}

// ── a category's rows ──

function RowShell({
  title,
  help,
  dim,
  lock,
  children,
}: {
  title: string;
  help?: string;
  dim?: boolean;
  lock?: string | null;
  children?: ReactNode;
}) {
  return (
    <div className={`${css.row} ${dim ? css.dim : ''}`}>
      <div>
        <div className={css.rowT}>{title}</div>
        {help ? <div className={css.rowD}>{help}</div> : null}
        {lock ? <LockLine>{lock}</LockLine> : null}
      </div>
      {children ? <div className={css.rowCtl}>{children}</div> : null}
    </div>
  );
}

export function CategoryRows({
  catalogue,
  category,
  layer,
  values,
  ceiling,
  quality,
  onChange,
}: {
  catalogue: Catalogue;
  category: string;
  layer: Layer;
  values: PermMap;
  ceiling: PermMap | null;
  quality: QualityOptions | null;
  onChange: (id: string, v: PermValue) => void;
}) {
  const { t } = useTranslation();
  const byId = rowById(catalogue);
  const rows = rowsFor(catalogue, category, layer);
  const plainRows: CatalogueRow[] = [];
  const groups = new Map<string, CatalogueRow[]>();
  const qualitySets: CatalogueRow[] = [];
  for (const row of rows) {
    if (row.kind === 'set') qualitySets.push(row);
    else if (row.kind === 'choice' || row.kind === 'set_flag') continue;
    else if (row.group) groups.set(row.group, [...(groups.get(row.group) ?? []), row]);
    else plainRows.push(row);
  }

  const renderRow = (row: CatalogueRow) => {
    if (row.kind === 'fixed') {
      const always =
        row.id === 'admin.everything'
          ? t('settings.people.controls.fixedAdminAlways', { defaultValue: 'Admins only, always' })
          : t('settings.people.controls.fixedAlwaysOn', {
              defaultValue: 'Always on, for everyone',
            });
      return <RowShell key={row.id} title={row.label} lock={always} dim />;
    }
    const value = values[row.id];
    const ceil = ceiling?.[row.id];
    const needs = layer === 'T' ? needsLine(row, values, byId) : null;
    const capped = layer === 'T' && ceil !== undefined && aboveCeiling(row, value, ceil);
    const forced = layer === 'T' && row.kind === 'restrict' && ceil === true;
    const title = layer === 'P' ? (POLICY_TITLE[row.kind]?.(row) ?? row.label) : row.label;
    const help =
      layer === 'P'
        ? policyHelp(row)
        : row.kind === 'mode'
          ? modeHelpFor(row, heldAt(row, value, ceil))
          : row.help;
    const lock =
      needs ?? (capped || forced ? capLine(row, ceil as PermValue, quality, value) : null);
    return (
      <RowShell
        key={row.id}
        title={title}
        help={help}
        dim={!!needs || capped || forced}
        lock={lock}
      >
        <RowControl
          row={row}
          value={value}
          ceiling={ceil}
          layer={layer}
          disabled={!!needs}
          onChange={(v) => onChange(row.id, v)}
        />
      </RowShell>
    );
  };

  const sections: ReactNode[] = [];
  if (plainRows.length) {
    sections.push(
      <div className={css.group} key="main">
        {plainRows.map(renderRow)}
      </div>,
    );
  }
  for (const setRow of qualitySets) {
    const choiceRow = rows.find((r) => r.kind === 'choice' && r.set_row === setRow.id);
    const flagRow = rows.find((r) => r.kind === 'set_flag' && r.media === setRow.media);
    const needs = layer === 'T' ? needsLine(setRow, values, byId) : null;
    sections.push(
      <div key={setRow.id}>
        <div className={css.sect}>
          {t('settings.people.controls.allowedQualityProfiles', {
            defaultValue: 'Allowed quality profiles',
          })}
        </div>
        <div className={`${css.group} ${needs ? css.dim : ''}`}>
          {needs ? <RowShell title={setRow.label} lock={needs} dim /> : null}
          <QualityGroup
            setRow={setRow}
            choiceRow={choiceRow}
            flagRow={layer === 'T' ? flagRow : undefined}
            values={values}
            ceiling={ceiling}
            layer={layer}
            quality={quality}
            disabled={!!needs}
            onChange={onChange}
          />
        </div>
        {layer === 'P' && flagRow ? (
          <PolicyFlags
            row={flagRow}
            value={values[flagRow.id]}
            onChange={(v) => onChange(flagRow.id, v)}
          />
        ) : null}
      </div>,
    );
  }
  for (const [group, list] of groups) {
    const sharedNote =
      list.some((r) => r.also_in.length) && category !== 'movies'
        ? t('settings.people.controls.sharedNote', {
            defaultValue: ', the same as under Movies',
          })
        : '';
    sections.push(
      <div key={group}>
        <div className={css.sect}>
          {group}
          {sharedNote}
        </div>
        <div className={css.group}>{list.map(renderRow)}</div>
      </div>,
    );
  }
  return <>{sections}</>;
}

/** the policy's "always needs your OK": 4K for anyone allowed it */
function PolicyFlags({
  row,
  value,
  onChange,
}: {
  row: CatalogueRow;
  value: PermValue;
  onChange: (v: PermValue) => void;
}) {
  const { t } = useTranslation();
  const list = Array.isArray(value) ? value : [];
  const on = list.includes('4k');
  return (
    <>
      <div className={css.sect}>
        {t('settings.people.controls.alwaysNeedsOk', { defaultValue: 'Always needs your OK' })}
      </div>
      <div className={css.group}>
        <RowShell
          title={t('settings.people.controls.title4k', {
            defaultValue: '4K for anyone allowed it',
          })}
          help={t('settings.people.controls.help4k', {
            defaultValue:
              "A profile marked 4K always comes to you first, whatever someone's template says.",
          })}
        >
          <Switch
            checked={on}
            label={t('settings.people.controls.switch4kAria', {
              label: row.label,
              defaultValue: '{{label}}: 4K always asks',
            })}
            onChange={(next) =>
              onChange(
                next ? [...list.filter((x) => x !== '4k'), '4k'] : list.filter((x) => x !== '4k'),
              )
            }
          />
        </RowShell>
      </div>
    </>
  );
}

// ── the save bar ──

export function SaveBar({
  dirty,
  checking,
  impact,
  catalogue,
  quality,
  scope,
  error,
  saving,
  saveLabel,
  onDiscard,
  onSave,
}: {
  dirty: boolean;
  checking: boolean;
  impact: Impact | null;
  catalogue: Catalogue;
  quality: QualityOptions | null;
  scope: 'policy' | 'template';
  error: string | null;
  saving: boolean;
  saveLabel: string;
  onDiscard: () => void;
  onSave: () => void;
}) {
  const { t } = useTranslation();
  const id = useId();
  if (!dirty) {
    return (
      <div className={css.srOnly} aria-live="polite" id={id}>
        {''}
      </div>
    );
  }
  const line = impact ? impactLine(impact, catalogue, quality, scope) : null;
  return (
    <div className={css.impact}>
      <span className={css.dotw} aria-hidden="true" />
      <span className={css.impactText} aria-live="polite" id={id}>
        {error ? (
          <span className={css.error}>{error}</span>
        ) : checking || !line ? (
          t('settings.people.controls.workingOut', {
            defaultValue: 'Working out who this reaches...',
          })
        ) : (
          <>
            {line.lead}
            {line.people.map((p) => (
              <span key={p.name}>
                {' '}
                <b>{p.name}</b>: {p.text}.
              </span>
            ))}
            {line.more
              ? t('settings.people.controls.saveMore', {
                  count: line.more,
                  defaultValue: ' And {{count}} more.',
                })
              : null}
            {line.tail ? ` ${line.tail}` : null}
          </>
        )}
      </span>
      <span className={css.impactActs}>
        <button
          type="button"
          className={`${css.btn} ${css.secondary}`}
          onClick={onDiscard}
          disabled={saving}
        >
          {t('settings.people.controls.discard', { defaultValue: 'Discard' })}
        </button>
        <button
          type="button"
          className={`${css.btn} ${css.primary}`}
          onClick={onSave}
          disabled={saving || checking || !!error}
        >
          {saving ? t('settings.people.controls.saving', { defaultValue: 'Saving...' }) : saveLabel}
        </button>
      </span>
    </div>
  );
}
