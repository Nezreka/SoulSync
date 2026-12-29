import { dateLocale, t as i18nT, useTranslation } from '@/i18n';

import type {
  Automation,
  AutomationActivity,
  AutomationActivityDay,
  AutomationActivityRow,
  OutboxNote,
  OutboxProblems,
} from '../-automations.types';

import { displayName, timeAgo, timeUntil } from '../-automations.format';

interface Props {
  activity: AutomationActivity | undefined;
  loading: boolean;
  automations: Automation[];
  /** Open one automation's full run history. */
  onShowHistory: (a: Automation) => void;
  /** the notes that didn't go out */
  outbox?: OutboxProblems;
  /** admins may send a note again */
  canReplay?: boolean;
  /** the note being replayed right now */
  replaying?: number | null;
  onReplay?: (id: number) => void;
}

const BAR_PX = 116;

function took(value: number): string {
  if (!Number.isFinite(value) || value < 1)
    return i18nT('automations.activity.took.underSecond', { defaultValue: '<1s' });
  if (value < 90)
    return i18nT('automations.activity.took.seconds', {
      n: Math.round(value),
      defaultValue: '{{n}}s',
    });
  return i18nT('automations.activity.took.minutes', {
    n: Math.round(value / 60),
    defaultValue: '{{n}}m',
  });
}

function dayLabel(day: string): string {
  // a local calendar day, so it is built from its parts, never parsed as utc
  const [y, m, d] = day.split('-').map(Number);
  if (!y || !m || !d) return day;
  return new Date(y, m - 1, d).toLocaleDateString(dateLocale(), {
    weekday: 'short',
    day: 'numeric',
  });
}

function what(row: AutomationActivityRow): string {
  if (row.failed && row.last_error) return row.last_error;
  const done = row.runs - row.failed - row.skipped;
  // a clean row has nothing to add to its chip
  if (!row.failed && !row.skipped) return '';
  if (done > 0)
    return i18nT('automations.activity.what.done', {
      count: done,
      defaultValue_one: '{{count}} completed',
      defaultValue_other: '{{count}} completed',
    });
  return row.skipped
    ? i18nT('automations.activity.what.nothingToDo', {
        defaultValue: 'Nothing to do each time',
      })
    : '';
}

function DayBars({ days }: { days: AutomationActivityDay[] }) {
  const { t } = useTranslation();
  const peak = Math.max(1, ...days.map((d) => d.completed + d.failed + d.skipped));
  const px = (n: number) => `${Math.round((n / peak) * BAR_PX)}px`;
  return (
    <>
      <div className="automx-bars">
        {days.map((d, i) => (
          <div
            className="automx-bar-day"
            key={d.day}
            style={{ '--automx-i': i } as React.CSSProperties}
            title={t('automations.activity.dayBars.title', {
              day: dayLabel(d.day),
              completed: d.completed,
              failed: d.failed,
              skipped: d.skipped,
              defaultValue:
                '{{day}}: {{completed}} completed, {{failed}} failed, {{skipped}} skipped',
            })}
          >
            <i className="automx-bar-ok" style={{ height: px(d.completed) }} />
            {d.failed ? <i className="automx-bar-bad" style={{ height: px(d.failed) }} /> : null}
            {d.skipped ? <i className="automx-bar-skip" style={{ height: px(d.skipped) }} /> : null}
          </div>
        ))}
      </div>
      <div className="automx-bar-labels" aria-hidden="true">
        {days.map((d) => (
          <span key={d.day}>{dayLabel(d.day)}</span>
        ))}
      </div>
      <div className="automx-legend">
        <span>
          <i className="automx-bar-ok" />
          {t('automations.activity.dayBars.completed', { defaultValue: 'Completed' })}
        </span>
        <span>
          <i className="automx-bar-bad" />
          {t('automations.activity.dayBars.failed', { defaultValue: 'Failed' })}
        </span>
        <span>
          <i className="automx-bar-skip" />
          {t('automations.activity.dayBars.skipped', { defaultValue: 'Skipped' })}
        </span>
      </div>
    </>
  );
}

/** where a note came from: its automation, or the video connection */
function noteFrom(note: OutboxNote, byId: Map<number, Automation>): string {
  if (note.source === 'automation') {
    const a = byId.get(Number(note.source_id));
    if (a) return displayName(a);
  }
  if (note.source === 'video')
    return i18nT('automations.activity.note.fromConnection', {
      name:
        note.source_name ||
        i18nT('automations.activity.note.connection', { defaultValue: 'Connection' }),
      defaultValue: '{{name}} (connection)',
    });
  return (
    note.source_name || i18nT('automations.activity.note.anonymous', { defaultValue: 'A note' })
  );
}

function noteState(note: OutboxNote, now: number): string {
  if (note.status === 'dead')
    return i18nT('automations.activity.note.gaveUp', {
      count: note.attempts,
      defaultValue_one: 'Gave up after {{count}} try',
      defaultValue_other: 'Gave up after {{count}} tries',
    });
  const next = note.next_attempt_at ? timeUntil(note.next_attempt_at, now) : '';
  if (!next)
    return i18nT('automations.activity.note.try', {
      attempt: note.attempts,
      max: note.max_attempts,
      defaultValue: 'Try {{attempt}} of {{max}} failed',
    });
  return i18nT('automations.activity.note.tryNext', {
    attempt: note.attempts,
    max: note.max_attempts,
    next,
    defaultValue: 'Try {{attempt}} of {{max}} failed, next {{next}}',
  });
}

/**
 * Notes that didn't go out: the ones waiting to retry and the dead letters,
 * with the reason. A dead note can be sent again by an admin.
 */
export function OutboxSection({
  outbox,
  byId,
  canReplay,
  replaying,
  onReplay,
  now,
}: {
  outbox: OutboxProblems;
  byId: Map<number, Automation>;
  canReplay: boolean;
  replaying: number | null;
  onReplay?: (id: number) => void;
  now: number;
}) {
  const notes = outbox.notes ?? [];
  const sent = outbox.sent_24h ?? 0;
  const { t } = useTranslation();
  return (
    <section
      className="automx-card"
      aria-label={t('automations.activity.outbox.aria', {
        defaultValue: "Notes that didn't go out",
      })}
    >
      <div className="automx-card-head">
        <h2>
          {t('automations.activity.outbox.title', { defaultValue: 'Notes that didn’t go out' })}
        </h2>
        <span>
          {t('automations.activity.outbox.subtitle', {
            sent: sent.toLocaleString(),
            defaultValue:
              '{{sent}} sent in the last 24 hours. A failed note tries again a few times, then waits here.',
          })}
        </span>
      </div>
      {notes.length === 0 ? (
        <div className="automx-none">
          {t('automations.activity.outbox.none', { defaultValue: 'Every note went out.' })}
        </div>
      ) : (
        <div className="automx-table-scroll">
          <div className="automx-table automx-notes" role="table">
            <div className="automx-tr automx-th" role="row">
              <span role="columnheader">
                {t('automations.activity.outbox.columns.from', { defaultValue: 'From' })}
              </span>
              <span role="columnheader">
                {t('automations.activity.outbox.columns.sendsTo', { defaultValue: 'Sends to' })}
              </span>
              <span role="columnheader">
                {t('automations.activity.outbox.columns.state', { defaultValue: 'State' })}
              </span>
              <span role="columnheader">
                {t('automations.activity.outbox.columns.why', { defaultValue: 'Why' })}
              </span>
              <span role="columnheader">
                {t('automations.activity.outbox.columns.when', { defaultValue: 'When' })}
              </span>
              <span
                role="columnheader"
                aria-label={t('automations.activity.outbox.columns.replay', {
                  defaultValue: 'Replay',
                })}
              />
            </div>
            {notes.map((note) => (
              <div key={note.id} role="row" className="automx-tr" data-note={note.id}>
                <span role="cell" className="automx-td-name">
                  {noteFrom(note, byId)}
                </span>
                <span role="cell">{note.channel_label}</span>
                <span role="cell" className="automx-td-chips">
                  <span className={`automx-chip ${note.status === 'dead' ? 'bad' : ''}`}>
                    {noteState(note, now)}
                  </span>
                </span>
                <span role="cell" className="automx-td-what" title={note.reason}>
                  {note.reason}
                </span>
                <span role="cell" className="automx-td-num">
                  {note.updated_at ? timeAgo(note.updated_at, now) : ''}
                </span>
                <span role="cell">
                  {canReplay && note.replayable && onReplay ? (
                    <button
                      type="button"
                      className="automx-replay"
                      disabled={replaying === note.id}
                      onClick={() => onReplay(note.id)}
                      aria-label={t('automations.activity.outbox.replayAria', {
                        channel: note.channel_label,
                        defaultValue: 'Send the {{channel}} note again',
                      })}
                    >
                      {replaying === note.id
                        ? t('automations.activity.outbox.sending', { defaultValue: 'Sending…' })
                        : t('automations.activity.outbox.replay', { defaultValue: 'Replay' })}
                    </button>
                  ) : null}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}

/**
 * What the automations did: the last 24 hours by automation, trouble first,
 * over a week of runs by day.
 *
 * Runs are grouped by automation on purpose. A flat list of runs is four
 * hundred lines a day, and three hundred of them are "Clean Completed
 * Downloads, completed". One line per automation says the same and leaves
 * room for the one that failed twenty three times.
 */
export function AutomationsActivity({
  activity,
  loading,
  automations,
  onShowHistory,
  outbox,
  canReplay = false,
  replaying = null,
  onReplay,
}: Props) {
  const rows = activity?.recent ?? [];
  const days = activity?.days ?? [];
  const totals = activity?.totals ?? { runs: 0, failed: 0, skipped: 0 };
  const byId = new Map(automations.map((a) => [a.id, a]));
  const now = Date.now();
  const { t } = useTranslation();

  if (loading && !activity)
    return (
      <div className="automx-none">
        {t('automations.activity.loading', { defaultValue: 'Loading activity…' })}
      </div>
    );

  return (
    <div className="automx-activity">
      <section
        className="automx-card"
        aria-label={t('automations.activity.totals.aria', { defaultValue: 'Totals' })}
      >
        <div className="automx-totals">
          <div>
            <b>{totals.runs.toLocaleString()}</b>
            <span>
              {t('automations.activity.totals.runs', {
                count: totals.runs,
                defaultValue_one: 'runs in the last 24 hours',
                defaultValue_other: 'runs in the last 24 hours',
              })}
            </span>
          </div>
          <div>
            <b className={totals.failed ? 'bad' : ''}>{totals.failed.toLocaleString()}</b>
            <span>
              {t('automations.activity.totals.failed', {
                count: totals.failed,
                defaultValue_one: 'failed',
                defaultValue_other: 'failed',
              })}
            </span>
          </div>
          <div>
            <b>{totals.skipped.toLocaleString()}</b>
            <span>
              {t('automations.activity.totals.skipped', { defaultValue: 'skipped, nothing to do' })}
            </span>
          </div>
          <div>
            <b>{rows.length.toLocaleString()}</b>
            <span>
              {t('automations.activity.totals.automationsRan', {
                count: rows.length,
                defaultValue_one: 'automations ran',
                defaultValue_other: 'automations ran',
              })}
            </span>
          </div>
        </div>
        {days.length > 1 ? <DayBars days={days} /> : null}
      </section>

      <section
        className="automx-card"
        aria-label={t('automations.activity.recent.aria', {
          defaultValue: 'The last 24 hours, by automation',
        })}
      >
        <div className="automx-card-head">
          <h2>
            {t('automations.activity.recent.aria', {
              defaultValue: 'The last 24 hours, by automation',
            })}
          </h2>
          <span>
            {t('automations.activity.recent.subtitle', {
              defaultValue: 'Trouble first. A row opens that automation’s run history.',
            })}
          </span>
        </div>
        {rows.length === 0 ? (
          <div className="automx-none">
            {t('automations.activity.recent.none', {
              defaultValue: 'Nothing ran in the last 24 hours.',
            })}
          </div>
        ) : (
          <div className="automx-table-scroll">
            <div className="automx-table" role="table">
              <div className="automx-tr automx-th" role="row">
                <span role="columnheader">
                  {t('automations.activity.recent.columns.automation', {
                    defaultValue: 'Automation',
                  })}
                </span>
                <span role="columnheader">
                  {t('automations.activity.recent.columns.runs', { defaultValue: 'Runs' })}
                </span>
                <span role="columnheader">
                  {t('automations.activity.recent.columns.result', { defaultValue: 'Result' })}
                </span>
                <span role="columnheader">
                  {t('automations.activity.recent.columns.whatHappened', {
                    defaultValue: 'What happened',
                  })}
                </span>
                <span role="columnheader">
                  {t('automations.activity.recent.columns.avg', { defaultValue: 'Avg' })}
                </span>
                <span role="columnheader">
                  {t('automations.activity.recent.columns.last', { defaultValue: 'Last' })}
                </span>
              </div>
              {rows.map((row) => {
                const automation = byId.get(row.automation_id);
                return (
                  <button
                    key={row.automation_id}
                    type="button"
                    role="row"
                    className="automx-tr"
                    disabled={!automation}
                    onClick={() => automation && onShowHistory(automation)}
                  >
                    <span role="cell" className="automx-td-name">
                      {automation ? displayName(automation) : displayName({ name: row.name })}
                    </span>
                    <span role="cell" className="automx-td-num">
                      {row.runs}
                    </span>
                    <span role="cell" className="automx-td-chips">
                      {row.failed ? (
                        <span className="automx-chip bad">
                          {t('automations.activity.recent.row.failed', {
                            failed: row.failed,
                            defaultValue: '{{failed}} failed',
                          })}
                        </span>
                      ) : null}
                      {row.skipped ? (
                        <span className="automx-chip">
                          {t('automations.activity.recent.row.skipped', {
                            skipped: row.skipped,
                            defaultValue: '{{skipped}} skipped',
                          })}
                        </span>
                      ) : null}
                      {!row.failed && !row.skipped ? (
                        <span className="automx-chip ok">
                          {t('automations.activity.recent.row.allCompleted', {
                            defaultValue: 'All completed',
                          })}
                        </span>
                      ) : null}
                    </span>
                    <span role="cell" className="automx-td-what" title={what(row)}>
                      {what(row)}
                    </span>
                    <span role="cell" className="automx-td-num">
                      {took(row.avg_seconds)}
                    </span>
                    <span role="cell" className="automx-td-num">
                      {row.last_started ? timeAgo(row.last_started, now) : ''}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </section>

      {outbox && !outbox.error ? (
        <OutboxSection
          outbox={outbox}
          byId={byId}
          canReplay={canReplay}
          replaying={replaying}
          onReplay={onReplay}
          now={now}
        />
      ) : null}
    </div>
  );
}
