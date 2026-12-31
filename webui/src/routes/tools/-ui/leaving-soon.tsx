/**
 * Leaving Soon (#2503): rules put titles on a dated list, a grace period
 * runs, then each title's rule acts (recycle bin, unfollow, off the
 * wishlist). The card switches it on, lists the rules, what's leaving and
 * when, and what already left (with undo). The rule editor builds the
 * conditions from the server's field list, and its Preview is the dry run.
 * Everything starts off; a new rule starts off.
 */
import { useCallback, useEffect, useState } from 'react';

import { DialogFrame } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

import {
  deleteLeavingRule,
  fetchLeavingSoon,
  keepLeaving,
  LEAVING_ACTIONS,
  leavingDate,
  previewLeaving,
  runLeavingSoon,
  saveLeavingRule,
  setLeavingSoonEnabled,
  undoLeaving,
  type LeavingAction,
  type LeavingCondition,
  type LeavingField,
  type LeavingFieldOption,
  type LeavingKind,
  type LeavingPreview,
  type LeavingRow,
  type LeavingRule,
  type LeavingSoonState,
} from '../-video-tools.api';
import s from './leaving-soon.module.css';
import { ToolCard } from './tool-card';

function toast(message: string, type = 'info') {
  window.showToast?.(message, type);
}

const OP_LABELS: Record<string, string> = {
  get is() {
    return i18nT('tools.leavingSoon.opLabels.is', { defaultValue: 'is' });
  },
  get is_not() {
    return i18nT('tools.leavingSoon.opLabels.isNot', { defaultValue: 'is not' });
  },
  get in() {
    return i18nT('tools.leavingSoon.opLabels.oneOf', { defaultValue: 'is one of' });
  },
  get not_in() {
    return i18nT('tools.leavingSoon.opLabels.noneOf', { defaultValue: 'is none of' });
  },
  get contains() {
    return i18nT('tools.leavingSoon.opLabels.contains', { defaultValue: 'contains' });
  },
  get gte() {
    return i18nT('tools.leavingSoon.opLabels.atLeast', { defaultValue: 'is at least' });
  },
  get lte() {
    return i18nT('tools.leavingSoon.opLabels.atMost', { defaultValue: 'is at most' });
  },
  get between() {
    return i18nT('tools.leavingSoon.opLabels.between', { defaultValue: 'is between' });
  },
  get before() {
    return i18nT('tools.leavingSoon.opLabels.before', { defaultValue: 'is before' });
  },
  get after() {
    return i18nT('tools.leavingSoon.opLabels.after', { defaultValue: 'is after' });
  },
  get in_last_days() {
    return i18nT('tools.leavingSoon.opLabels.inLastDays', {
      defaultValue: 'in the last … days',
    });
  },
  get not_in_last_days() {
    return i18nT('tools.leavingSoon.opLabels.notInLastDays', {
      defaultValue: 'not in the last … days',
    });
  },
  get older_than_days() {
    return i18nT('tools.leavingSoon.opLabels.olderThanDays', {
      defaultValue: 'more than … days ago',
    });
  },
  get never() {
    return i18nT('tools.leavingSoon.opLabels.never', { defaultValue: 'never' });
  },
  get exists() {
    return i18nT('tools.leavingSoon.opLabels.set', { defaultValue: 'is set' });
  },
};

const DAY_OPS = new Set(['in_last_days', 'not_in_last_days', 'older_than_days']);
const NO_VALUE_OPS = new Set(['never', 'exists']);

const KIND_LABEL: Record<LeavingKind, string> = {
  get movie() {
    return i18nT('tools.leavingSoon.kindMovies', { defaultValue: 'Movies' });
  },
  get show() {
    return i18nT('tools.leavingSoon.kindShows', { defaultValue: 'Shows' });
  },
};

export function blankRule(kind: LeavingKind = 'movie'): LeavingRule {
  return {
    name: '',
    kind,
    definition: {
      match: 'all',
      rules: [{ field: 'last_watched', op: 'not_in_last_days', value: 180 }],
    },
    grace_days: 14,
    action: 'recycle',
    enabled: false,
  };
}

/** one line for a title that left or came off the list */
export function historyText(row: LeavingRow): string {
  const when = row.done_at ? leavingDate(row.done_at) : '';
  if (row.status === 'done') {
    const what =
      row.action === 'recycle'
        ? i18nT('tools.leavingSoon.historyRecycled', { defaultValue: 'went to the recycle bin' })
        : row.action === 'unmonitor'
          ? i18nT('tools.leavingSoon.historyUnfollowed', {
              defaultValue: 'stopped being followed',
            })
          : i18nT('tools.leavingSoon.historyWishlist', { defaultValue: 'came off the wishlist' });
    return when
      ? i18nT('tools.leavingSoon.historyWithDate', {
          defaultValue: '{{what}} on {{when}}',
          what,
          when,
        })
      : what;
  }
  if (row.status === 'rescued') {
    const reason =
      row.reason ??
      i18nT('tools.leavingSoon.historyLeftList', { defaultValue: 'came off the list' });
    return i18nT('tools.leavingSoon.historyStays', {
      defaultValue: 'stays: {{reason}}',
      reason,
    });
  }
  if (row.status === 'undone')
    return i18nT('tools.leavingSoon.historyUndone', { defaultValue: 'put back, and marked Keep' });
  const reason =
    row.reason ?? i18nT('tools.leavingSoon.historyFailed', { defaultValue: 'it failed' });
  return i18nT('tools.leavingSoon.historyDidntLeave', {
    defaultValue: "didn't leave: {{reason}}",
    reason,
  });
}

/** a title can be put back when it left, or when its removal stopped part
 *  way with something already in the recycle bin. a cleared wishlist can't */
export function canUndo(row: LeavingRow): boolean {
  if (row.action === 'unwish') return false;
  if (row.status === 'done') return true;
  return row.status === 'failed' && (row.result?.trash_entries?.length ?? 0) > 0;
}

function optionLabel(o: string | number | LeavingFieldOption): string {
  return typeof o === 'object' ? o.label : String(o);
}
function optionValue(o: string | number | LeavingFieldOption): string {
  return typeof o === 'object' ? String(o.value) : String(o);
}

function ConditionRow({
  cond,
  fields,
  onChange,
  onRemove,
  index,
}: {
  cond: LeavingCondition;
  fields: LeavingField[];
  onChange: (next: LeavingCondition) => void;
  onRemove: () => void;
  index: number;
}) {
  const { t } = useTranslation();
  const field = fields.find((f) => f.field === cond.field) ?? fields[0];
  const ops = field?.ops ?? [];
  const op = ops.includes(cond.op) ? cond.op : (ops[0] ?? '');
  const id = `leaving-cond-${index}`;
  const setField = (name: string) => {
    const next = fields.find((f) => f.field === name);
    onChange({ field: name, op: next?.ops[0] ?? '', value: undefined });
  };
  let input = null;
  if (!NO_VALUE_OPS.has(op) && field) {
    if (field.type === 'bool') {
      input = (
        <select
          aria-label={t('tools.leavingSoon.valueAria', { defaultValue: 'Value' })}
          value={cond.value === false || cond.value === 'false' ? 'false' : 'true'}
          onChange={(e) => onChange({ ...cond, op, value: e.target.value === 'true' })}
        >
          <option value="true">{t('tools.leavingSoon.yesOption', { defaultValue: 'yes' })}</option>
          <option value="false">{t('tools.leavingSoon.noOption', { defaultValue: 'no' })}</option>
        </select>
      );
    } else if (field.type === 'library' || (field.options?.length && field.type === 'multi')) {
      const picked = Array.isArray(cond.value)
        ? String(cond.value[0] ?? '')
        : String(cond.value ?? '');
      input = (
        <select
          aria-label={t('tools.leavingSoon.valueAria', { defaultValue: 'Value' })}
          value={picked}
          onChange={(e) => {
            const raw = e.target.value;
            onChange({ ...cond, op, value: [field.type === 'library' ? Number(raw) : raw] });
          }}
        >
          <option value="">{t('tools.leavingSoon.pickOne', { defaultValue: 'Pick one' })}</option>
          {(field.options ?? []).map((o) => (
            <option key={optionValue(o)} value={optionValue(o)}>
              {optionLabel(o)}
            </option>
          ))}
        </select>
      );
    } else if (field.type === 'number' || field.type === 'days' || DAY_OPS.has(op)) {
      input = (
        <input
          type="number"
          aria-label={
            DAY_OPS.has(op) || field.type === 'days'
              ? t('tools.leavingSoon.daysAria', { defaultValue: 'Days' })
              : t('tools.leavingSoon.valueAria', { defaultValue: 'Value' })
          }
          value={typeof cond.value === 'number' || typeof cond.value === 'string' ? cond.value : ''}
          onChange={(e) =>
            onChange({ ...cond, op, value: e.target.value === '' ? '' : Number(e.target.value) })
          }
        />
      );
    } else if (field.type === 'date') {
      input = (
        <input
          type="date"
          aria-label={t('tools.leavingSoon.dateAria', { defaultValue: 'Date' })}
          value={typeof cond.value === 'string' ? cond.value : ''}
          onChange={(e) => onChange({ ...cond, op, value: e.target.value })}
        />
      );
    } else {
      const text = Array.isArray(cond.value) ? cond.value.join(', ') : String(cond.value ?? '');
      const many = op === 'in' || op === 'not_in';
      input = (
        <input
          type="text"
          aria-label={t('tools.leavingSoon.valueAria', { defaultValue: 'Value' })}
          placeholder={
            many ? t('tools.leavingSoon.commaSeparated', { defaultValue: 'comma separated' }) : ''
          }
          value={text}
          onChange={(e) =>
            onChange({
              ...cond,
              op,
              value: many
                ? e.target.value
                    .split(',')
                    .map((v) => v.trim())
                    .filter(Boolean)
                : e.target.value,
            })
          }
        />
      );
    }
  }
  return (
    <div className={s.condition} data-condition={cond.field}>
      <select
        id={id}
        aria-label={t('tools.leavingSoon.fieldAria', { defaultValue: 'Field' })}
        value={field?.field ?? ''}
        onChange={(e) => setField(e.target.value)}
      >
        {fields.map((f) => (
          <option key={f.field} value={f.field}>
            {f.label}
          </option>
        ))}
      </select>
      <select
        aria-label={t('tools.leavingSoon.testAria', { defaultValue: 'Test' })}
        value={op}
        onChange={(e) => onChange({ ...cond, op: e.target.value })}
      >
        {ops.map((o) => (
          <option key={o} value={o}>
            {OP_LABELS[o] ?? o}
          </option>
        ))}
      </select>
      {input}
      <button
        type="button"
        className={s.quiet}
        onClick={onRemove}
        aria-label={t('tools.leavingSoon.removeConditionAria', {
          defaultValue: 'Remove this condition',
        })}
      >
        {t('tools.leavingSoon.removeButton', { defaultValue: 'Remove' })}
      </button>
    </div>
  );
}

function PreviewList({ preview }: { preview: LeavingPreview }) {
  const { t } = useTranslation();
  const items = preview.new ?? [];
  if (preview.error) return <p className={s.error}>{preview.error}</p>;
  if (!items.length)
    return (
      <p className={s.muted}>
        {t('tools.leavingSoon.previewEmpty', {
          defaultValue: 'Nothing matches right now. Nothing would change.',
        })}
      </p>
    );
  return (
    <div className={s.preview}>
      <p className={s.muted}>
        {t('tools.leavingSoon.dryRunLead', { defaultValue: 'A dry run: nothing changed.' })}{' '}
        {t('tools.leavingSoon.dryRunWouldGo', {
          count: items.length,
          formatted: items.length.toLocaleString(),
          defaultValue_one: '{{formatted}} title would go on the list now:',
          defaultValue_other: '{{formatted}} titles would go on the list now:',
        })}
      </p>
      <ul className={s.list}>
        {items.slice(0, 60).map((item) => (
          <li key={`${item.kind}:${item.item_id}`}>
            <span className={s.title}>
              {item.title}
              {item.year ? ` (${item.year})` : ''}
            </span>
            <span className={s.when}>
              {t('tools.leavingSoon.leavesLine', {
                defaultValue: 'leaves {{when}} · {{action}}',
                when: leavingDate(item.leaves_at),
                action: LEAVING_ACTIONS[item.action],
              })}
            </span>
          </li>
        ))}
      </ul>
      {items.length > 60 ? (
        <p className={s.muted}>
          {t('tools.leavingSoon.andMore', {
            count: items.length - 60,
            formatted: (items.length - 60).toLocaleString(),
            defaultValue: 'and {{formatted}} more',
          })}
        </p>
      ) : null}
    </div>
  );
}

export function RuleDialog({
  rule,
  fields,
  onClose,
}: {
  rule: LeavingRule;
  fields: Record<LeavingKind, LeavingField[]>;
  /** saved: the caller reloads */
  onClose: (saved: boolean) => void;
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<LeavingRule>(rule);
  const [preview, setPreview] = useState<LeavingPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const kindFields = fields[draft.kind] ?? [];
  const conds = draft.definition.rules;
  const setConds = (rules: LeavingCondition[]) =>
    setDraft({ ...draft, definition: { ...draft.definition, rules } });

  const dryRun = async () => {
    setBusy(true);
    setError('');
    try {
      setPreview(await previewLeaving(draft));
    } finally {
      setBusy(false);
    }
  };
  const save = async () => {
    setBusy(true);
    setError('');
    try {
      const got = await saveLeavingRule(draft);
      if (got.error) setError(got.error);
      else onClose(true);
    } finally {
      setBusy(false);
    }
  };

  return (
    <DialogFrame
      open
      onOpenChange={(next) => {
        if (!next) onClose(false);
      }}
      className={s.dialog}
      aria-label={
        rule.id
          ? t('tools.leavingSoon.editRuleAria', { defaultValue: 'Edit a Leaving Soon rule' })
          : t('tools.leavingSoon.newRuleAria', { defaultValue: 'A new Leaving Soon rule' })
      }
    >
      <h3 className={s.dialogTitle}>
        {rule.id
          ? t('tools.leavingSoon.editRuleTitle', { defaultValue: 'Edit the rule' })
          : t('tools.leavingSoon.newRuleTitle', { defaultValue: 'A new rule' })}
      </h3>
      <label className={s.field} htmlFor="leaving-rule-name">
        {t('tools.leavingSoon.nameLabel', { defaultValue: 'Name' })}
        <input
          id="leaving-rule-name"
          type="text"
          value={draft.name}
          placeholder={t('tools.leavingSoon.namePlaceholder', {
            defaultValue: 'Never watched, after 6 months',
          })}
          onChange={(e) => setDraft({ ...draft, name: e.target.value })}
        />
      </label>
      <div className={s.row}>
        <label className={s.field} htmlFor="leaving-rule-kind">
          {t('tools.leavingSoon.forLabel', { defaultValue: 'For' })}
          <select
            id="leaving-rule-kind"
            value={draft.kind}
            onChange={(e) => {
              const kind = e.target.value as LeavingKind;
              setDraft({
                ...blankRule(kind),
                id: draft.id,
                name: draft.name,
                enabled: draft.enabled,
              });
              setPreview(null);
            }}
          >
            <option value="movie">
              {t('tools.leavingSoon.kindMovies', { defaultValue: 'Movies' })}
            </option>
            <option value="show">
              {t('tools.leavingSoon.kindShows', { defaultValue: 'Shows' })}
            </option>
          </select>
        </label>
        <label className={s.field} htmlFor="leaving-rule-match">
          {t('tools.leavingSoon.matchesLabel', { defaultValue: 'Matches' })}
          <select
            id="leaving-rule-match"
            value={draft.definition.match}
            onChange={(e) =>
              setDraft({
                ...draft,
                definition: { ...draft.definition, match: e.target.value as 'all' | 'any' },
              })
            }
          >
            <option value="all">
              {t('tools.leavingSoon.matchAll', { defaultValue: 'every condition' })}
            </option>
            <option value="any">
              {t('tools.leavingSoon.matchAny', { defaultValue: 'any condition' })}
            </option>
          </select>
        </label>
      </div>
      <div className={s.conditions}>
        {conds.map((c, i) => (
          <ConditionRow
            key={`${i}:${c.field}`}
            index={i}
            cond={c}
            fields={kindFields}
            onChange={(next) => setConds(conds.map((x, j) => (j === i ? next : x)))}
            onRemove={() => setConds(conds.filter((_, j) => j !== i))}
          />
        ))}
        <button
          type="button"
          className={s.quiet}
          onClick={() =>
            setConds([
              ...conds,
              { field: kindFields[0]?.field ?? '', op: kindFields[0]?.ops[0] ?? '' },
            ])
          }
        >
          {t('tools.leavingSoon.addCondition', { defaultValue: 'Add a condition' })}
        </button>
      </div>
      <div className={s.row}>
        <label className={s.field} htmlFor="leaving-rule-grace">
          {t('tools.leavingSoon.graceLabel', { defaultValue: 'Grace period' })}
          <span className={s.inline}>
            <input
              id="leaving-rule-grace"
              type="number"
              min={1}
              max={365}
              value={draft.grace_days}
              onChange={(e) => setDraft({ ...draft, grace_days: Number(e.target.value) })}
            />
            {t('tools.leavingSoon.daysUnit', { defaultValue: 'days' })}
          </span>
        </label>
        <label className={s.field} htmlFor="leaving-rule-action">
          {t('tools.leavingSoon.thenLabel', { defaultValue: 'Then' })}
          <select
            id="leaving-rule-action"
            value={draft.action}
            onChange={(e) => setDraft({ ...draft, action: e.target.value as LeavingAction })}
          >
            {(Object.keys(LEAVING_ACTIONS) as LeavingAction[]).map((a) => (
              <option key={a} value={a}>
                {LEAVING_ACTIONS[a]}
              </option>
            ))}
          </select>
        </label>
      </div>
      <label className={s.check} htmlFor="leaving-rule-enabled">
        <input
          id="leaving-rule-enabled"
          type="checkbox"
          checked={draft.enabled}
          onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
        />
        {t('tools.leavingSoon.ruleOnLabel', { defaultValue: 'This rule is on' })}
      </label>
      <p className={s.muted}>
        {t('tools.leavingSoon.ruleHelp', {
          defaultValue:
            "Anyone watching, starting or requesting a title in its grace period keeps it. Locked titles, titles marked Keep and ones someone is part-way through are never picked. A rule limited to one library takes only that library's version. The recycle bin keeps what goes for as long as Settings says (7 days unless you changed it), and Undo puts it back. Taking a show off the wishlist leaves it followed; Stop following is its own action.",
        })}
      </p>
      {error ? <p className={s.error}>{error}</p> : null}
      {preview ? <PreviewList preview={preview} /> : null}
      <div className={s.actions}>
        <button type="button" disabled={busy} onClick={() => void dryRun()}>
          {t('tools.leavingSoon.previewButton', { defaultValue: 'Preview' })}
        </button>
        <button type="button" className={s.primary} disabled={busy} onClick={() => void save()}>
          {t('common.action.save', { defaultValue: 'Save' })}
        </button>
        <button type="button" className={s.quiet} onClick={() => onClose(false)}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </button>
      </div>
    </DialogFrame>
  );
}

export function LeavingSoonCard() {
  const { t } = useTranslation();
  const [state, setState] = useState<LeavingSoonState | null>(null);
  const [editing, setEditing] = useState<LeavingRule | null>(null);
  const [preview, setPreview] = useState<LeavingPreview | null>(null);
  const [busy, setBusy] = useState('');

  const load = useCallback(() => {
    void fetchLeavingSoon().then((got) =>
      // an older server, or an error: the card shows as empty, never breaks
      setState(
        got && typeof got === 'object'
          ? {
              enabled: !!got.enabled,
              rules: Array.isArray(got.rules) ? got.rules : [],
              pending: Array.isArray(got.pending) ? got.pending : [],
              history: Array.isArray(got.history) ? got.history : [],
              fields: {
                movie: got.fields?.movie ?? [],
                show: got.fields?.show ?? [],
              },
            }
          : null,
      ),
    );
  }, []);
  useEffect(load, [load]);

  const toggle = async (on: boolean) => {
    if (on) {
      const ok = await window.showConfirmDialog?.({
        title: t('tools.leavingSoon.confirmEnableTitle', {
          defaultValue: 'Switch Leaving Soon on?',
        }),
        message: t('tools.leavingSoon.confirmEnableMessage', {
          defaultValue:
            'Rules that are on put titles on the list with their date, and at that date their action happens. Use Preview first to see exactly which titles. Deletes only ever go to the recycle bin.',
        }),
        confirmText: t('tools.leavingSoon.confirmEnableButton', { defaultValue: 'Switch it on' }),
      });
      if (ok === false) return;
    }
    setBusy('toggle');
    try {
      await setLeavingSoonEnabled(on);
    } finally {
      setBusy('');
      load();
    }
  };
  const remove = async (rule: LeavingRule) => {
    const ok = await window.showConfirmDialog?.({
      title: t('tools.leavingSoon.confirmDeleteTitle', {
        defaultValue: 'Delete "{{name}}"?',
        name: rule.name,
      }),
      message: t('tools.leavingSoon.confirmDeleteMessage', {
        defaultValue: 'Its titles come off the Leaving Soon list. Nothing is deleted.',
      }),
      confirmText: t('tools.leavingSoon.confirmDeleteButton', {
        defaultValue: 'Delete the rule',
      }),
      destructive: true,
    });
    if (!ok || !rule.id) return;
    await deleteLeavingRule(rule.id);
    load();
  };
  const dryRunAll = async () => {
    setBusy('preview');
    try {
      setPreview(await previewLeaving());
    } finally {
      setBusy('');
    }
  };
  const runNow = async () => {
    setBusy('run');
    try {
      const got = await runLeavingSoon();
      if (got.error) toast(got.error, 'error');
      else {
        const base = t('tools.leavingSoon.toastRun', {
          defaultValue: '{{added}} added, {{rescued}} kept, {{done}} left',
          added: got.added ?? 0,
          rescued: got.rescued ?? 0,
          done: got.done ?? 0,
        });
        toast(
          got.failed
            ? t('tools.leavingSoon.toastRunWithFailed', {
                defaultValue: "{{base}}, {{failed}} couldn't",
                base,
                failed: got.failed,
              })
            : base,
          'success',
        );
      }
    } finally {
      setBusy('');
      load();
    }
  };
  const keep = async (row: LeavingRow) => {
    setBusy(`keep:${row.id}`);
    try {
      await keepLeaving(row.id);
      toast(
        t('tools.leavingSoon.toastKeep', {
          defaultValue: '{{title}} stays, and no rule will take it',
          title: row.title,
        }),
        'success',
      );
    } finally {
      setBusy('');
      load();
    }
  };
  const undo = async (row: LeavingRow) => {
    setBusy(`undo:${row.id}`);
    try {
      const got = await undoLeaving(row.id);
      toast(got.message ?? got.error ?? '', got.success ? 'success' : 'error');
    } finally {
      setBusy('');
      load();
    }
  };

  const enabled = !!state?.enabled;
  const pending = state?.pending ?? [];
  const history = state?.history ?? [];
  return (
    <ToolCard
      id="video-leaving-soon-card"
      icon="film"
      title={t('tools.leavingSoon.cardTitle', { defaultValue: 'Leaving Soon' })}
      info={t('tools.leavingSoon.cardInfo', {
        defaultValue:
          'Rules put titles nobody watches on a dated list. Everyone gets a grace period to watch them, then each leaves the way its rule says: to the recycle bin, unfollowed, or off the wishlist. Watching, starting or requesting one keeps it.',
      })}
      controls={
        <label className={s.check} htmlFor="video-leaving-soon-enabled">
          <input
            id="video-leaving-soon-enabled"
            type="checkbox"
            checked={enabled}
            disabled={!state || busy === 'toggle'}
            onChange={(e) => void toggle(e.target.checked)}
          />
          {enabled
            ? t('tools.leavingSoon.statusOn', { defaultValue: 'Leaving Soon is on' })
            : t('tools.leavingSoon.statusOff', { defaultValue: 'Leaving Soon is off' })}
        </label>
      }
    >
      <div className={s.body}>
        <section aria-label={t('tools.leavingSoon.rulesTitle', { defaultValue: 'Rules' })}>
          <h4 className={s.head}>{t('tools.leavingSoon.rulesTitle', { defaultValue: 'Rules' })}</h4>
          {state?.rules.length ? (
            <ul className={s.list}>
              {state.rules.map((rule) => (
                <li key={rule.id} data-rule={rule.id}>
                  <span className={s.title}>
                    {rule.name} <span className={s.tag}>{KIND_LABEL[rule.kind]}</span>
                    {rule.enabled ? null : (
                      <span className={s.tag}>
                        {t('tools.leavingSoon.tagOff', { defaultValue: 'off' })}
                      </span>
                    )}
                  </span>
                  <span className={s.when}>
                    {t('tools.leavingSoon.ruleSummary', {
                      count: rule.grace_days,
                      days: rule.grace_days,
                      action: LEAVING_ACTIONS[rule.action].toLowerCase(),
                      defaultValue: '{{days}} days, then {{action}}',
                    })}
                  </span>
                  <span className={s.rowActions}>
                    <button type="button" onClick={() => setEditing(rule)}>
                      {t('tools.leavingSoon.editButton', { defaultValue: 'Edit' })}
                    </button>
                    <button type="button" className={s.quiet} onClick={() => void remove(rule)}>
                      {t('common.action.delete', { defaultValue: 'Delete' })}
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className={s.muted}>
              {t('tools.leavingSoon.noRules', { defaultValue: 'No rules yet.' })}
            </p>
          )}
          <div className={s.actions}>
            <button type="button" disabled={!state} onClick={() => setEditing(blankRule())}>
              {t('tools.leavingSoon.newRuleButton', { defaultValue: 'New rule' })}
            </button>
            <button
              type="button"
              disabled={!state || busy === 'preview'}
              onClick={() => void dryRunAll()}
            >
              {t('tools.leavingSoon.previewButton', { defaultValue: 'Preview' })}
            </button>
            <button
              type="button"
              disabled={!enabled || busy === 'run'}
              onClick={() => void runNow()}
            >
              {t('tools.leavingSoon.runNowButton', { defaultValue: 'Run now' })}
            </button>
          </div>
          {preview ? <PreviewList preview={preview} /> : null}
        </section>
        <section aria-label={t('tools.leavingSoon.leavingTitle', { defaultValue: 'Leaving' })}>
          <h4 className={s.head}>
            {t('tools.leavingSoon.leavingTitle', { defaultValue: 'Leaving' })}
          </h4>
          {pending.length ? (
            <ul className={s.list}>
              {pending.slice(0, 12).map((row) => (
                <li key={row.id} data-leaving={row.id}>
                  <span className={s.title}>
                    {row.title}
                    {row.year ? ` (${row.year})` : ''}
                  </span>
                  <span className={s.when}>
                    {leavingDate(row.leaves_at)} · {LEAVING_ACTIONS[row.action].toLowerCase()}
                  </span>
                  <span className={s.rowActions}>
                    <button
                      type="button"
                      disabled={busy === `keep:${row.id}`}
                      onClick={() => void keep(row)}
                      title={t('tools.leavingSoon.keepTitle', {
                        defaultValue: 'Keep it for good: no rule takes it again',
                      })}
                    >
                      {t('tools.leavingSoon.keepButton', { defaultValue: 'Keep' })}
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className={s.muted}>
              {t('tools.leavingSoon.nothingLeaving', { defaultValue: 'Nothing is leaving.' })}
            </p>
          )}
          {pending.length > 12 ? (
            <p className={s.muted}>
              {t('tools.leavingSoon.andMore', {
                count: pending.length - 12,
                formatted: (pending.length - 12).toLocaleString(),
                defaultValue: 'and {{formatted}} more',
              })}
            </p>
          ) : null}
        </section>
        {history.length ? (
          <section aria-label={t('tools.leavingSoon.latelyTitle', { defaultValue: 'Lately' })}>
            <h4 className={s.head}>
              {t('tools.leavingSoon.latelyTitle', { defaultValue: 'Lately' })}
            </h4>
            <ul className={s.list}>
              {history.slice(0, 10).map((row) => (
                <li key={row.id} data-history={row.id}>
                  <span className={s.title}>
                    {row.title}
                    {row.year ? ` (${row.year})` : ''}
                  </span>
                  <span className={s.when}>{historyText(row)}</span>
                  {canUndo(row) ? (
                    <span className={s.rowActions}>
                      <button
                        type="button"
                        disabled={busy === `undo:${row.id}`}
                        onClick={() => void undo(row)}
                      >
                        {t('common.action.undo', { defaultValue: 'Undo' })}
                      </button>
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          </section>
        ) : null}
      </div>
      {editing && state ? (
        <RuleDialog
          rule={editing}
          fields={state.fields}
          onClose={(saved) => {
            setEditing(null);
            if (saved) load();
          }}
        />
      ) : null}
    </ToolCard>
  );
}
