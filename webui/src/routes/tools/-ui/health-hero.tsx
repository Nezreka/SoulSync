/**
 * Library health — the one number the maintenance surface opens with.
 *
 * The old opener was four count pills (pending / resolved / dismissed /
 * auto-fixed). Those answer "how many rows are in a table", which is a
 * question nobody has. This answers "is my library alright, and if not, what
 * is dragging it down" — the score, then the contribution bar that decomposes
 * it, then the one button that fixes everything safe in a single decision.
 *
 * All the arithmetic lives in -tools.groups.ts so it can be pinned by tests;
 * this file is the rendering of it.
 */

import { useTranslation } from '@/i18n';

import type { FindingGroup, FindingTypeInfo } from '../-tools.groups';
import type { RepairJobRun } from '../-tools.types';

import {
  contributionSegments,
  findingsTrend,
  healthBandLabel,
  isAutoFixType,
  isSafeType,
  libraryHealth,
  sparklinePoints,
} from '../-tools.groups';
import { useToolsMedia } from '../-tools.media';

export interface HealthHeroProps {
  groups: readonly FindingGroup[];
  /** type slug → catalog row, for labels. */
  typeInfo: (findingType: string) => FindingTypeInfo | undefined;
  /** Library size, for the per-1,000-tracks normalisation. Null until the
   *  database stats land. */
  trackCount: number | null;
  /** what the library size is, said in its own words ("8,864 movies · 105,472
   *  episodes"). absent = tracks. */
  sizeLabel?: string | null;
  /** the groups haven't arrived yet: say so instead of scoring an empty
   *  list as a perfect library */
  loading?: boolean;
  runs: readonly RepairJobRun[];
  runningJobs: number;
  /** How many pending findings "Fix all safe" would touch. */
  safeCount: number;
  onFixAllSafe: () => void;
  fixAllBusy: boolean;
  /** Clicking a bar segment opens that group in the inbox. */
  onPickType: (findingType: string) => void;
}

const SPARK_WIDTH = 132;
const SPARK_HEIGHT = 30;
/** how many types the legend under the bar names */
const LEGEND_MAX = 6;

export function HealthHero({
  groups,
  typeInfo,
  trackCount,
  sizeLabel,
  loading = false,
  runs,
  runningJobs,
  safeCount,
  onFixAllSafe,
  fixAllBusy,
  onPickType,
}: HealthHeroProps) {
  const { t } = useTranslation();
  const video = useToolsMedia() === 'video';
  const health = libraryHealth(groups, trackCount);
  // #2789: a download or file type someone set to fix automatically is in
  // the run too, so the button stops calling it all safe
  const chosen = groups.some((group) => {
    const info = typeInfo(group.finding_type);
    return (group.pending || 0) > 0 && isAutoFixType(info) && !isSafeType(info);
  });
  const labelOf = (findingType: string) =>
    typeInfo(findingType)?.label || findingType.replace(/_/g, ' ');
  const segments = contributionSegments(groups, labelOf);
  const trend = findingsTrend(runs);

  const meta: string[] = [];
  if (sizeLabel) meta.push(sizeLabel);
  else if (trackCount) {
    meta.push(
      t('tools.health.tracks', {
        count: trackCount,
        formatted: trackCount.toLocaleString(),
        defaultValue: '{{formatted}} tracks',
      }),
    );
  }
  meta.push(
    loading
      ? t('tools.health.lookingAtFindings', { defaultValue: 'looking at your findings…' })
      : health.pending > 0
        ? t('tools.health.openFindings', {
            count: health.pending,
            formatted: health.pending.toLocaleString(),
            defaultValue: '{{formatted}} open findings',
          })
        : t('tools.health.nothingOutstanding', { defaultValue: 'nothing outstanding' }),
  );
  if (runningJobs > 0) {
    meta.push(
      t('tools.health.jobsRunning', {
        count: runningJobs,
        defaultValue_one: '{{count}} job running',
        defaultValue_other: '{{count}} jobs running',
      }),
    );
  }

  const legend = segments.slice(0, LEGEND_MAX);
  const band = loading
    ? t('tools.health.checking', { defaultValue: 'checking' })
    : healthBandLabel(health.band);
  const fixTitle =
    safeCount === 0
      ? t('tools.health.fixTitleNothingSafe', { defaultValue: 'Nothing safe to fix right now' })
      : video
        ? t('tools.health.fixTitleVideo', {
            defaultValue:
              "Fixes every finding that only changes SoulSync's data: no file is touched, nothing downloads",
          })
        : chosen
          ? t('tools.health.fixTitleChosen', {
              defaultValue:
                'Fixes every finding set to Fix automatically, the downloads and file moves you switched on included. Never deletes a file',
            })
          : t('tools.health.fixTitleSafe', {
              defaultValue:
                'Fixes every finding that only writes tags or library data. Never moves or deletes a file, never downloads',
            });
  const fixLabel = fixAllBusy
    ? t('tools.health.fixing', { defaultValue: 'Fixing…' })
    : chosen
      ? safeCount > 0
        ? t('tools.health.fixAllChosenCount', {
            count: safeCount,
            formatted: safeCount.toLocaleString(),
            defaultValue: 'Fix all chosen ({{formatted}})',
          })
        : t('tools.health.fixAllChosen', { defaultValue: 'Fix all chosen' })
      : safeCount > 0
        ? t('tools.health.fixAllSafeCount', {
            count: safeCount,
            formatted: safeCount.toLocaleString(),
            defaultValue: 'Fix all safe ({{formatted}})',
          })
        : t('tools.health.fixAllSafe', { defaultValue: 'Fix all safe' });

  return (
    <div className="repair-health" id="repair-section-health">
      <div className="repair-health-main">
        <div
          className={`repair-health-score ${loading ? '' : health.band}`}
          style={{ ['--score' as string]: loading ? 0 : health.score }}
        >
          {/* the score as a ring that draws itself to the number */}
          <svg className="repair-health-ring" viewBox="0 0 80 80" aria-hidden="true">
            <circle className="repair-health-ring-track" cx="40" cy="40" r="36" />
            <circle className="repair-health-ring-value" cx="40" cy="40" r="36" pathLength="100" />
          </svg>
          {loading ? '–' : health.score}
        </div>

        <div className="repair-health-body">
          <div className={`repair-health-band ${loading ? '' : health.band}`}>{band}</div>
          <div className="repair-health-meta">{meta.join(' · ')}</div>
        </div>

        {trend.length > 1 ? (
          <div
            className="repair-health-trend"
            title={t('tools.health.trendTitle', {
              defaultValue: 'Findings created per run, last 20 runs',
            })}
          >
            <svg
              width={SPARK_WIDTH}
              height={SPARK_HEIGHT}
              viewBox={`0 0 ${SPARK_WIDTH} ${SPARK_HEIGHT}`}
              aria-hidden="true"
              preserveAspectRatio="none"
            >
              <polyline
                points={sparklinePoints(trend, SPARK_WIDTH, SPARK_HEIGHT)}
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinejoin="round"
                strokeLinecap="round"
              />
            </svg>
            <span className="repair-health-trend-label">
              {t('tools.health.trendLabel', { defaultValue: 'findings / run' })}
            </span>
          </div>
        ) : null}

        <div className="repair-health-actions">
          <button
            type="button"
            className="repair-health-fix-safe"
            disabled={safeCount === 0 || fixAllBusy}
            onClick={onFixAllSafe}
            title={fixTitle}
          >
            {fixLabel}
          </button>
          <span className="repair-health-actions-note">
            {video
              ? t('tools.health.noteVideo', {
                  defaultValue: 'Safe fixes never touch a file or start a download.',
                })
              : chosen
                ? t('tools.health.noteChosen', {
                    defaultValue: 'Includes the downloads and moves you set to fix automatically.',
                  })
                : t('tools.health.noteSafe', {
                    defaultValue: 'Safe fixes never move, delete or download anything.',
                  })}
          </span>
        </div>
      </div>

      {segments.length > 0 ? (
        <div className="repair-health-breakdown">
          <div
            className="repair-health-bar"
            role="group"
            aria-label={t('tools.health.barAria', {
              defaultValue: 'What is affecting library health',
            })}
          >
            {segments.map((segment) => (
              <button
                type="button"
                key={segment.findingType}
                className={`repair-health-seg ${segment.severity}`}
                style={{ flexGrow: segment.percent }}
                title={t('tools.health.segmentTitle', {
                  label: segment.label,
                  count: segment.pending,
                  formatted: segment.pending.toLocaleString(),
                  defaultValue: '{{label}} — {{formatted}} open',
                })}
                aria-label={t('tools.health.segmentAria', {
                  label: segment.label,
                  count: segment.pending,
                  open: segment.pending,
                  defaultValue: '{{label}}, {{open}} open findings',
                })}
                onClick={() => onPickType(segment.findingType)}
              />
            ))}
          </div>
          {/* the bar's widths are weighted, so a sliver can be the biggest
              count. the names and numbers say which is which. */}
          <div className="repair-health-legend">
            {legend.map((segment) => (
              <button
                type="button"
                className="repair-health-legend-item"
                key={segment.findingType}
                onClick={() => onPickType(segment.findingType)}
              >
                <span
                  className={`repair-health-legend-dot ${segment.severity}`}
                  aria-hidden="true"
                />
                {segment.label}
                <span className="repair-health-legend-count">
                  {segment.pending.toLocaleString()}
                </span>
              </button>
            ))}
            {segments.length > legend.length ? (
              <span className="repair-health-legend-more">
                {t('tools.health.legendMore', {
                  count: segments.length - legend.length,
                  defaultValue: '+{{count}} more',
                })}
              </span>
            ) : null}
          </div>
        </div>
      ) : loading ? null : (
        <div className="repair-health-bar-empty">
          {t('tools.health.empty', { defaultValue: 'Nothing is dragging your library down.' })}
        </div>
      )}
    </div>
  );
}
