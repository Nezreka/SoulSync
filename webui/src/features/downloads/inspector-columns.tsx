import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type {
  GrabRule,
  InspectorCandidate,
  InspectorPolicyFacet,
  RejectedSummary,
} from './inspector';

import { decisionPill, rejectionSummary } from './decisions';
import {
  DOWNLOAD_SERVICE_ICONS,
  DOWNLOAD_SERVICE_LABELS,
  msClock,
  overrideBlockedReason,
  overrideConfirm,
  scoreClass,
} from './inspector';
import { canListen, listenToCandidate } from './inspector-listen';

/**
 * One source's column in the candidate inspector: the accepted hits (pick one
 * by radio), then a quiet "Show N rejected" section with the reason pill, the
 * wanted-vs-found evidence, and "Grab anyway" behind a confirm.
 */

/** What the inspector searched for, as the evidence table compares it. */
export interface InspectorExpected {
  name?: string;
  artist?: string;
  album?: string;
  duration_ms?: number;
}

export interface SourceColumnData {
  source: string;
  candidates: InspectorCandidate[];
  rejected: RejectedSummary;
}

/** Sources whose filename is a dispatch key, mirroring the backend's
 * decode set (core/downloads/candidate_pool.py `DECODE_USERNAMES`). */
const KEYED_SERVICES = new Set([
  'youtube',
  'tidal',
  'qobuz',
  'hifi',
  'deezer_dl',
  'lidarr',
  'soundcloud',
  'amazon',
  'torrent',
  'usenet',
  'friend',
  'plugin',
]);

/**
 * The hover text for a row's name: a peer's full remote path is worth
 * showing (even with `||` in a folder name), but a dispatch-key source's
 * filename is a key (`id||name`, torrent/usenet: an opaque store token) —
 * for those the decoded display name is the meaningful hover (#1911).
 */
export function nameTip(row: InspectorCandidate): string {
  const filename = String(row.filename || '');
  // The backend decodes on the row's username, not its source label:
  // a torrent row's source can read 'hybrid' on the fallback search path
  // while its username is still 'torrent'.
  return filename.includes('||') && KEYED_SERVICES.has(String(row.username || ''))
    ? String(row.display_name || '')
    : filename;
}

export function SourceColumn({
  column,
  selectedIdx,
  bestIdx,
  onPick,
  expected,
  onOverride,
  cannotGrab,
  isHad,
}: {
  column: SourceColumnData;
  selectedIdx: number | null;
  bestIdx: number;
  onPick: (globalIdx: number) => void;
  expected: InspectorExpected;
  onOverride: (row: InspectorCandidate) => void;
  cannotGrab?: GrabRule;
  /** the song came from this file before */
  isHad?: (row: InspectorCandidate) => boolean;
}) {
  const { t } = useTranslation();
  const [showRejected, setShowRejected] = useState(false);
  const { rejected } = column;
  return (
    <div className="rdl-src-col">
      <div className="rdl-src-col-header">
        <span className="rdl-src-col-icon">{DOWNLOAD_SERVICE_ICONS[column.source] || '📦'}</span>
        <span className="rdl-src-col-label">
          {DOWNLOAD_SERVICE_LABELS[column.source] || column.source}
        </span>
        <span className="rdl-src-col-count">{column.candidates.length}</span>
      </div>
      <div className="rdl-src-col-body">
        {column.candidates.length === 0 ? (
          <div className="rdl-src-col-empty">
            {rejected.total > 0
              ? t('shellWindows.inspector.nothingPassed', { defaultValue: 'Nothing passed' })
              : t('shellWindows.inspector.noResults', { defaultValue: 'No results' })}
          </div>
        ) : (
          column.candidates.slice(0, 10).map((c) => {
            const confPct = Math.round((c.confidence || 0) * 100);
            const confCls = scoreClass(confPct);
            const isRec = c._globalIdx === bestIdx;
            const refusal = cannotGrab?.(c) ?? null;
            const unpickable = c.blacklisted || refusal != null;
            return (
              <label
                className={`rdl-src-item${unpickable ? ' blacklisted' : ''}${isRec ? ' recommended' : ''}`}
                title={refusal ?? undefined}
                key={c._globalIdx}
              >
                {unpickable ? (
                  <div className="rdl-src-radio-placeholder" />
                ) : (
                  <input
                    type="radio"
                    name="source-choice"
                    value={c._globalIdx}
                    checked={selectedIdx === c._globalIdx}
                    onChange={() => onPick(c._globalIdx)}
                  />
                )}
                <div className="rdl-src-item-body">
                  <div className="rdl-src-item-top">
                    <div className="rdl-src-item-name" title={nameTip(c)}>
                      {c.display_name}
                    </div>
                    <ListenButton row={c} expected={expected} />
                    {isRec ? (
                      <span className="rdl-src-recommended">
                        {t('shellWindows.inspector.best', { defaultValue: 'Best' })}
                      </span>
                    ) : null}
                    {isHad?.(c) ? (
                      <span className="rdl-src-detail">
                        {t('shellWindows.inspector.hadThis', { defaultValue: 'You had this one' })}
                      </span>
                    ) : null}
                  </div>
                  <CandidateDetails row={c} source={column.source} />
                  <div className="rdl-src-conf-bar">
                    <div
                      className={`rdl-src-conf-fill ${confCls}`}
                      style={{ width: `${confPct}%` }}
                    />
                  </div>
                </div>
                <div className={`rdl-src-conf-pct ${confCls}`}>{confPct}%</div>
                {c.blacklisted ? (
                  <span className="rdl-src-bl">
                    {t('shellWindows.inspector.blacklisted', { defaultValue: 'Blacklisted' })}
                  </span>
                ) : null}
                {refusal && !c.blacklisted ? (
                  <span className="rdl-src-bl">
                    {t('shellWindows.inspector.cantPick', { defaultValue: "Can't pick here" })}
                  </span>
                ) : null}
              </label>
            );
          })
        )}
        {rejected.total > 0 ? (
          <div className="rdl-rej">
            <button
              type="button"
              className="rdl-rej-toggle"
              aria-expanded={showRejected}
              onClick={() => setShowRejected((v) => !v)}
            >
              {showRejected
                ? t('shellWindows.inspector.hideRejected', {
                    defaultValue: 'Hide {{count}} rejected',
                    count: rejected.total,
                  })
                : t('shellWindows.inspector.showRejected', {
                    defaultValue: 'Show {{count}} rejected',
                    count: rejected.total,
                  })}
            </button>
            {showRejected ? (
              <>
                <div className="rdl-rej-summary">{rejectionSummary(rejected.counts)}</div>
                {rejected.rows.map((row) => (
                  <RejectedRow
                    row={row}
                    cannotGrab={cannotGrab}
                    source={column.source}
                    expected={expected}
                    onOverride={onOverride}
                    key={`${row.username}|${row.filename}`}
                  />
                ))}
                {rejected.rows.length < rejected.total ? (
                  <div className="rdl-rej-more">
                    {t('shellWindows.inspector.showingClosest', {
                      defaultValue: 'Showing the closest {{shown}} of {{total}}',
                      shown: rejected.rows.length,
                      total: rejected.total,
                    })}
                  </div>
                ) : null}
              </>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}

/**
 * Play the hit before picking it. It sits inside the row's label, so the
 * click mustn't also pick the row.
 */
function ListenButton({ row, expected }: { row: InspectorCandidate; expected: InspectorExpected }) {
  const { t } = useTranslation();
  if (!canListen(row)) return null;
  const name =
    row.display_name || t('shellWindows.inspector.thisResult', { defaultValue: 'this result' });
  return (
    <button
      type="button"
      className="rdl-src-listen"
      title={t('shellWindows.inspector.listenTip', { defaultValue: 'Listen before you pick' })}
      aria-label={t('shellWindows.inspector.listenTo', {
        defaultValue: 'Listen to {{name}}',
        name,
      })}
      onClick={(event) => {
        event.preventDefault();
        event.stopPropagation();
        void listenToCandidate(row, expected);
      }}
    >
      ▶
    </button>
  );
}

function CandidateDetails({ row, source }: { row: InspectorCandidate; source: string }) {
  const { t } = useTranslation();
  const dur = msClock(row.duration);
  const rung = policyRung(row.policy);
  return (
    <div className="rdl-src-item-details">
      {row.quality ? <span className="rdl-src-fmt">{row.quality}</span> : null}
      {row.bitrate ? <span className="rdl-src-detail">{row.bitrate}k</span> : null}
      <span className="rdl-src-detail">{row.size_display}</span>
      {dur ? <span className="rdl-src-detail">{dur}</span> : null}
      {rung ? (
        <span
          className="rdl-src-detail"
          title={t('shellWindows.inspector.ladderRung', {
            defaultValue: 'Ladder rung: {{rung}}',
            rung: rung.label,
          })}
        >
          {rung.short}
        </span>
      ) : null}
      {source === 'soulseek' ? (
        <span className="rdl-src-detail rdl-src-user">{row.username}</span>
      ) : null}
      {source === 'soulseek' && row.free_upload_slots != null ? (
        <span className="rdl-src-detail">
          {t('shellWindows.inspector.slots', {
            defaultValue: '{{count}} slots',
            count: row.free_upload_slots,
          })}
        </span>
      ) : null}
    </div>
  );
}

/**
 * A candidate's rung on the quality ladder, from its per-row policy facet
 * (core/downloads/candidate_pool.py). Rows from a search that predates the
 * facet carry none and render as before.
 */
function policyRung(policy?: InspectorPolicyFacet): { short: string; label: string } | null {
  const label = policy?.target_label;
  if (!label) return null;
  const index = typeof policy?.target_index === 'number' ? policy.target_index : null;
  const count = typeof policy?.target_count === 'number' ? policy.target_count : null;
  const short =
    index !== null && count !== null
      ? i18nT('shellWindows.inspector.rung', {
          defaultValue: 'rung {{index}}/{{count}}',
          index: index + 1,
          count,
        })
      : i18nT('shellWindows.inspector.onLadder', { defaultValue: 'on ladder' });
  return { short, label };
}

function RejectedRow({
  row,
  source,
  expected,
  onOverride,
  cannotGrab,
}: {
  row: InspectorCandidate;
  source: string;
  expected: InspectorExpected;
  onOverride: (row: InspectorCandidate) => void;
  cannotGrab?: GrabRule;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const blocked = overrideBlockedReason(row) ?? cannotGrab?.(row) ?? null;
  const stage = row.decision?.stage || 'decision';

  const grab = async () => {
    const ok = await window.showConfirmDialog?.(
      overrideConfirm(row, expected, expected.duration_ms),
    );
    if (ok) onOverride(row);
  };

  return (
    <div
      className={`rdl-src-item rdl-rej-item${open ? ' open' : ''}`}
      data-code={row.decision?.code}
    >
      <div className="rdl-src-radio-placeholder" />
      <div className="rdl-src-item-body">
        <div className="rdl-src-item-top">
          <div className="rdl-src-item-name" title={nameTip(row)}>
            {row.display_name}
          </div>
          <ListenButton row={row} expected={expected} />
          <span className={`rdl-rej-pill stage-${stage}`}>
            {decisionPill(row, expected.duration_ms)}
          </span>
        </div>
        <CandidateDetails row={row} source={source} />
        <div className="rdl-rej-actions">
          <button
            type="button"
            className="rdl-rej-why"
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
          >
            {open
              ? t('shellWindows.inspector.hideDetails', { defaultValue: 'Hide details' })
              : t('shellWindows.inspector.why', { defaultValue: 'Why?' })}
          </button>
          <button
            type="button"
            className="rdl-rej-grab"
            disabled={blocked != null}
            title={blocked ?? undefined}
            onClick={() => void grab()}
          >
            {t('shellWindows.inspector.grabAnyway', { defaultValue: 'Grab anyway' })}
          </button>
        </div>
        {open ? <Evidence row={row} expected={expected} blocked={blocked} /> : null}
      </div>
    </div>
  );
}

function Evidence({
  row,
  expected,
  blocked,
}: {
  row: InspectorCandidate;
  expected: InspectorExpected;
  blocked: string | null;
}) {
  const { t } = useTranslation();
  const d = row.decision;
  const score = d?.score ?? row.confidence;
  const lines: [string, string, string][] = [
    [
      t('shellWindows.inspector.field.title', { defaultValue: 'Title' }),
      expected.name || '',
      row.title || row.display_name || '',
    ],
    [
      t('shellWindows.inspector.field.artist', { defaultValue: 'Artist' }),
      expected.artist || '',
      row.artist || '',
    ],
    [
      t('shellWindows.inspector.field.length', { defaultValue: 'Length' }),
      msClock(expected.duration_ms),
      msClock(row.duration),
    ],
    [
      t('shellWindows.inspector.field.quality', { defaultValue: 'Quality' }),
      t('shellWindows.inspector.field.profile', { defaultValue: 'your profile' }),
      row.quality_label || row.quality || '',
    ],
  ];
  return (
    <div className="rdl-rej-evidence">
      <div className="rdl-rej-reason">
        {d?.detail || decisionPill(row, expected.duration_ms)}
        {score != null ? (
          <span className="rdl-rej-score">
            {' · '}
            {t('shellWindows.inspector.match', {
              defaultValue: 'match {{percent}}%',
              percent: Math.round(score * 100),
            })}
          </span>
        ) : null}
      </div>
      <table className="rdl-rej-grid">
        <thead>
          <tr>
            <th scope="col">
              <span className="lib-sr-only">
                {t('shellWindows.inspector.fieldLabel', { defaultValue: 'Field' })}
              </span>
            </th>
            <th scope="col">{t('shellWindows.inspector.wanted', { defaultValue: 'Wanted' })}</th>
            <th scope="col">{t('shellWindows.inspector.found', { defaultValue: 'Found' })}</th>
          </tr>
        </thead>
        <tbody>
          {lines.map(([label, want, found]) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              <td>{want || '—'}</td>
              <td>{found || '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {blocked ? <div className="rdl-rej-blocked">{blocked}</div> : null}
    </div>
  );
}
