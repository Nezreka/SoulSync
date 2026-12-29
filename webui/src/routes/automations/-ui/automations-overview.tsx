import { useMemo, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { Automation, AutomationActivityRow } from '../-automations.types';

import {
  automationMeta,
  displayName,
  formatTrigger,
  timeAgo,
  timeUntil,
} from '../-automations.format';
import {
  type LaneDot,
  attentionItems,
  recentRuns,
  scheduleLanes,
  upcomingRuns,
} from '../-automations.helpers';
import { useSecondTick } from '../-automations.progress';
import { AutomationArt, Glyph, playlistCover } from './automation-art';

interface Props {
  automations: Automation[];
  paused: boolean;
  blockLabel: (type: string) => string | undefined;
  /** the last 24 hours by automation; empty until it loads */
  recent: AutomationActivityRow[];
  onRun: (a: Automation) => void;
  onEdit: (a: Automation) => void;
  /** Jump to the Needs attention lens. */
  onReviewAttention: () => void;
  /** Jump to the library filtered to one automation's name. */
  onFind: (name: string) => void;
  /** Resume the side from the paused state. */
  onResume: () => void;
}

const LANE_HOURS = 24;
const LANE_TICKS = [0, 6, 12, 18, 24];

function laneMinute(minute: number): string {
  if (minute < 1) return i18nT('automations.overview.now', { defaultValue: 'now' });
  if (minute < 60)
    return i18nT('automations.overview.inMinutes', {
      defaultValue: 'in {{minutes}}m',
      minutes: Math.ceil(minute),
    });
  return i18nT('automations.overview.inHours', {
    defaultValue: 'in {{hours}}h',
    hours: Math.round(minute / 60),
  });
}

/**
 * The overview: what the page opens on, and the answer to what people bring
 * here: is it working, and what happens next.
 *
 * It leads with the next 24 hours as lanes of runs, because a list of six
 * countdowns cannot show that eleven playlists all sync at the same hour.
 * Then what is next, what wants a look, the playlists that keep themselves in
 * sync (with their covers, since that is how a person knows a playlist), and
 * what ran last, in words.
 */
export function AutomationsOverview({
  automations,
  paused,
  blockLabel,
  recent,
  onRun,
  onEdit,
  onReviewAttention,
  onFind,
  onResume,
}: Props) {
  // One shared tick for every countdown on the overview.
  useSecondTick();
  const { t } = useTranslation();
  const now = Date.now();
  const [tip, setTip] = useState<LaneDot | null>(null);

  const lanes = useMemo(
    () => scheduleLanes(automations, paused, now, LANE_HOURS),
    // minute precision is plenty for a 24 hour lane
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [automations, paused, Math.floor(now / 60000)],
  );
  const upcoming = useMemo(
    () => upcomingRuns(automations, paused).slice(0, 6),
    [automations, paused],
  );
  const attention = useMemo(() => attentionItems(automations, recent), [automations, recent]);
  const ran = useMemo(() => recentRuns(automations).slice(0, 6), [automations]);
  const playlists = useMemo(
    () =>
      upcomingRuns(automations, false).filter(
        (a) => Boolean(a.playlist) || a.owned_by === 'auto_sync',
      ),
    [automations],
  );
  const withCover = playlists.filter((a) => playlistCover(a.playlist)).length;

  return (
    <div className="automx-overview">
      {paused ? (
        <div className="automx-paused">
          <div>
            <b>
              {t('automations.overview.pausedTitle', { defaultValue: 'Automations are paused' })}
            </b>
            <span>
              {t('automations.overview.pausedBody', {
                defaultValue:
                  'Nothing runs on a schedule or an event. Each switch kept its state, and Run now still works.',
              })}
            </span>
          </div>
          <button type="button" className="automx-cap automx-cap-primary" onClick={onResume}>
            {t('automations.overview.resumeAutomations', { defaultValue: 'Resume automations' })}
          </button>
        </div>
      ) : null}

      <section
        className="automx-card"
        aria-label={t('automations.overview.next24Hours', { defaultValue: 'The next 24 hours' })}
      >
        <div className="automx-card-head">
          <h2>{t('automations.overview.next24Hours', { defaultValue: 'The next 24 hours' })}</h2>
          <span>
            {t('automations.overview.eachDotHint', {
              defaultValue: 'Each dot is a run. The dashed line is what runs every hour or so.',
            })}
          </span>
        </div>
        {lanes.length === 0 ? (
          <div className="automx-none">
            {paused
              ? t('automations.overview.resumeToSee', {
                  defaultValue: 'Resume automations to see what is coming up.',
                })
              : t('automations.overview.nothingIsScheduled', {
                  defaultValue: 'Nothing is scheduled.',
                })}
          </div>
        ) : (
          <div className="automx-lanes-scroll">
            <div className="automx-lanes">
              <div className="automx-axis" aria-hidden="true">
                {LANE_TICKS.map((h) => (
                  <span
                    key={h}
                    className="automx-axis-tick"
                    style={{ left: `${(h / LANE_HOURS) * 100}%` }}
                  >
                    <i />
                    <b>
                      {h === 0
                        ? t('automations.overview.now', { defaultValue: 'now' })
                        : t('automations.overview.plusHours', {
                            defaultValue: '+{{hours}}h',
                            hours: h,
                          })}
                    </b>
                  </span>
                ))}
                <span className="automx-nowline" />
              </div>
              {lanes.map((lane) => (
                <div className="automx-lane" key={lane.key}>
                  <div className="automx-lane-name">
                    {lane.label}
                    <small>
                      {t('automations.overview.onTimer', {
                        defaultValue: '{{n}} on a timer',
                        n: lane.count,
                      })}
                    </small>
                  </div>
                  <div className="automx-lane-track">
                    {lane.frequent ? (
                      <span
                        className="automx-lane-band"
                        title={t('automations.overview.frequentBand', {
                          count: lane.frequent,
                          defaultValue_one: '{{count}} run every hour or so',
                          defaultValue_other: '{{count}} run every hour or so',
                        })}
                      />
                    ) : null}
                    {lane.dots.map((dot, i) => (
                      <button
                        key={`${dot.automation.id}-${i}`}
                        type="button"
                        className={`automx-dot${dot.minute < 120 ? ' soon' : ''}`}
                        style={
                          {
                            left: `${(dot.minute / (LANE_HOURS * 60)) * 100}%`,
                            '--automx-step': dot.step,
                          } as React.CSSProperties
                        }
                        aria-label={`${displayName(dot.automation)}, ${laneMinute(dot.minute)}`}
                        onMouseEnter={() => setTip(dot)}
                        onMouseLeave={() => setTip(null)}
                        onFocus={() => setTip(dot)}
                        onBlur={() => setTip(null)}
                        onClick={() => onFind(dot.automation.name)}
                      />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
        <div className="automx-lane-tip" aria-live="polite">
          {tip ? (
            <>
              <b>{displayName(tip.automation)}</b>
              {' · '}
              {formatTrigger(
                tip.automation.trigger_type,
                tip.automation.trigger_config,
                blockLabel,
              )}
              {' · '}
              {laneMinute(tip.minute)}
            </>
          ) : (
            ' '
          )}
        </div>
      </section>

      <div className="automx-two">
        <section
          className="automx-card"
          aria-label={t('automations.overview.upNext', { defaultValue: 'Up next' })}
        >
          <div className="automx-card-head">
            <h2>{t('automations.overview.upNext', { defaultValue: 'Up next' })}</h2>
            <span>{t('automations.overview.soonestFirst', { defaultValue: 'Soonest first' })}</span>
          </div>
          {upcoming.length === 0 ? (
            <div className="automx-none">
              {paused
                ? t('automations.overview.resumeToSee', {
                    defaultValue: 'Resume automations to see what is coming up.',
                  })
                : t('automations.overview.nothingScheduled', {
                    defaultValue: 'Nothing scheduled.',
                  })}
            </div>
          ) : (
            <ol className="automx-list">
              {upcoming.map((a) => (
                <li key={a.id}>
                  <button
                    type="button"
                    className="automx-line"
                    title={t('automations.overview.findInList', {
                      defaultValue: '{{name}}: find in the list',
                      name: displayName(a),
                    })}
                    onClick={() => onFind(displayName(a))}
                  >
                    <span className="automx-tile">
                      <AutomationArt automation={a} />
                    </span>
                    <span className="automx-line-text">
                      <span className="automx-line-name">{displayName(a)}</span>
                      <span className="automx-line-sub">
                        {formatTrigger(a.trigger_type, a.trigger_config, blockLabel)}
                      </span>
                    </span>
                    <span className="automx-line-when">
                      {a.next_run ? timeUntil(a.next_run, now) : ''}
                    </span>
                  </button>
                </li>
              ))}
            </ol>
          )}
        </section>

        <section
          className="automx-card"
          aria-label={t('automations.overview.needsAttention', { defaultValue: 'Needs attention' })}
        >
          <div className="automx-card-head">
            <h2>{t('automations.overview.needsAttention', { defaultValue: 'Needs attention' })}</h2>
            {attention.length > 4 ? (
              <button type="button" className="automx-cap" onClick={onReviewAttention}>
                {t('automations.overview.viewAll', {
                  defaultValue: 'View all {{count}}',
                  count: attention.length,
                })}
              </button>
            ) : null}
          </div>
          {attention.length === 0 ? (
            <div className="automx-none automx-none-good">
              <b>{t('automations.overview.nothingStuck', { defaultValue: 'Nothing is stuck' })}</b>
              {t('automations.overview.nothingStuckBody', {
                defaultValue:
                  'Every automation that is on ran as configured, and none failed in the last day.',
              })}
            </div>
          ) : (
            <ul className="automx-list">
              {attention.slice(0, 4).map(({ automation: a, kind, text }) => (
                <li key={a.id} className={`automx-attn ${kind}`}>
                  <button
                    type="button"
                    className="automx-line"
                    title={t('automations.overview.findInList', {
                      defaultValue: '{{name}}: find in the list',
                      name: displayName(a),
                    })}
                    onClick={() => onFind(displayName(a))}
                  >
                    <span className="automx-tile automx-tile-alert">
                      <Glyph name={kind === 'idle' ? 'clock' : 'bolt'} />
                    </span>
                    <span className="automx-line-text">
                      <span className="automx-line-name">{displayName(a)}</span>
                      <span className="automx-line-sub automx-wrap">{text}</span>
                    </span>
                  </button>
                  <span className="automx-attn-acts">
                    <button type="button" className="automx-cap" onClick={() => onRun(a)}>
                      {t('automations.overview.runNow', { defaultValue: 'Run now' })}
                    </button>
                    <button
                      type="button"
                      className="automx-cap automx-cap-quiet"
                      onClick={() => onEdit(a)}
                    >
                      {t('automations.overview.edit', { defaultValue: 'Edit' })}
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {playlists.length > 0 ? (
        <section
          className="automx-card"
          aria-label={t('automations.overview.playlistsOnSchedule', {
            defaultValue: 'Playlists on a schedule',
          })}
        >
          <div className="automx-card-head">
            <h2>
              {t('automations.overview.playlistsOnSchedule', {
                defaultValue: 'Playlists on a schedule',
              })}
            </h2>
            <span>
              {t('automations.overview.playlistSyncs', {
                count: playlists.length,
                defaultValue_one: '{{count}} playlist syncs on a timer. The tag is the next sync.',
                defaultValue_other:
                  '{{count}} playlists sync on a timer. The tag is the next sync.',
              })}
            </span>
          </div>
          <div className={`automx-shelf${withCover === 0 ? ' plain' : ''}`}>
            {playlists.map((a) => (
              <button
                key={a.id}
                type="button"
                className="automx-pl"
                title={t('automations.overview.findInList', {
                  defaultValue: '{{name}}: find in the list',
                  name: displayName(a),
                })}
                onClick={() => onFind(displayName(a))}
              >
                <span
                  className="automx-pl-art"
                  style={{ '--automx-hue': (a.id * 47) % 360 } as React.CSSProperties}
                >
                  <AutomationArt automation={a} named={displayName(a)} />
                  <em>
                    {paused
                      ? t('automations.overview.pausedSmall', { defaultValue: 'paused' })
                      : a.next_run
                        ? timeUntil(a.next_run, now)
                        : ''}
                  </em>
                </span>
                <span className="automx-line-text">
                  <span className="automx-line-name">{a.playlist?.name || displayName(a)}</span>
                  <span className="automx-line-sub">
                    {formatTrigger(a.trigger_type, a.trigger_config, blockLabel)}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </section>
      ) : null}

      <section
        className="automx-card"
        aria-label={t('automations.overview.recentlyRan', { defaultValue: 'Recently ran' })}
      >
        <div className="automx-card-head">
          <h2>{t('automations.overview.recentlyRan', { defaultValue: 'Recently ran' })}</h2>
          <span>
            {t('automations.overview.whatEachDid', { defaultValue: 'What each one did' })}
          </span>
        </div>
        {ran.length === 0 ? (
          <div className="automx-none">
            {t('automations.overview.noRunsYet', { defaultValue: 'No runs yet.' })}
          </div>
        ) : (
          <ul className="automx-list">
            {ran.map((a) => {
              const meta = automationMeta(a, now, paused);
              const said = meta.error
                ? t('automations.overview.failedWith', {
                    defaultValue: 'Failed: {{error}}',
                    error: meta.error,
                  })
                : (meta.result?.text ??
                  t('automations.overview.completed', { defaultValue: 'Completed' }));
              return (
                <li key={a.id}>
                  <button
                    type="button"
                    className="automx-line"
                    title={t('automations.overview.findInList', {
                      defaultValue: '{{name}}: find in the list',
                      name: displayName(a),
                    })}
                    onClick={() => onFind(displayName(a))}
                  >
                    <span className="automx-tile">
                      <AutomationArt automation={a} />
                    </span>
                    <span className="automx-line-text">
                      <span className="automx-line-name">{displayName(a)}</span>
                      <span className={`automx-line-sub${meta.error ? ' bad' : ''}`}>{said}</span>
                    </span>
                    <span className="automx-line-when">
                      {a.last_run ? timeAgo(a.last_run, now) : ''}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
