/**
 * Track Detail modal - ported from webui/static/track-detail.js.
 *
 * Opens from any track row in the download modal and shows a rich,
 * status-aware view: cover, title/artist/album, play/listen, source, quality,
 * AcoustID verdict, file location, expected-vs-downloaded, and the right
 * actions for the row's state (Accept/Search for quarantined, Search for
 * failed). Backed by /api/downloads/task/<id>/detail.
 *
 * showToast / showConfirmDialog come from downloads.js (still classic);
 * Search opens the one Interactive Search (window.openDownloadTaskInspector,
 * set by app/main.tsx, #2751) - both reached through window at call time.
 */

import { t as i18nT } from '@/i18n';

import type { CandidateDecision } from '../features/downloads/decisions';
import type { ApproveAnswer } from './quarantine-approve';

import { decisionLabel, decisionPill, rejectionSummary } from '../features/downloads/decisions';
import { escapeHtml } from './html';
import { approveQuarantined } from './quarantine-approve';
import { whenPageReady } from './when-page-ready';

declare global {
  /* eslint-disable no-var */
  var showConfirmDialog:
    | ((opts: {
        title: string;
        message: string;
        confirmText?: string;
        cancelText?: string;
      }) => Promise<boolean>)
    | undefined;
  /* eslint-enable no-var */
}

const _TD_STATUS: Record<string, { label: string; cls: string }> = {
  completed: {
    get label() {
      return i18nT('shellWindows.trackDetail.status.completed', { defaultValue: 'Completed' });
    },
    cls: 'td-badge-ok',
  },
  quarantined: {
    get label() {
      return i18nT('shellWindows.trackDetail.status.quarantined', { defaultValue: 'Quarantined' });
    },
    cls: 'td-badge-warn',
  },
  failed: {
    get label() {
      return i18nT('shellWindows.trackDetail.status.failed', { defaultValue: 'Failed' });
    },
    cls: 'td-badge-bad',
  },
  not_found: {
    get label() {
      return i18nT('shellWindows.trackDetail.status.notFound', { defaultValue: 'Not Found' });
    },
    cls: 'td-badge-muted',
  },
  in_progress: {
    get label() {
      return i18nT('shellWindows.trackDetail.status.inProgress', {
        defaultValue: 'In Progress',
      });
    },
    cls: 'td-badge-info',
  },
};

const _TD_ACOUSTID: Record<string, { label: string; cls: string }> = {
  pass: {
    get label() {
      return i18nT('shellWindows.trackDetail.acoustid.verified', { defaultValue: 'Verified' });
    },
    cls: 'td-aid-ok',
  },
  fail: {
    get label() {
      return i18nT('shellWindows.trackDetail.acoustid.failed', { defaultValue: 'Failed' });
    },
    cls: 'td-aid-bad',
  },
  error: {
    get label() {
      return i18nT('shellWindows.trackDetail.acoustid.error', { defaultValue: 'Error' });
    },
    cls: 'td-aid-bad',
  },
  skip: {
    get label() {
      return i18nT('shellWindows.trackDetail.acoustid.noMatch', { defaultValue: 'No match' });
    },
    cls: 'td-aid-muted',
  },
  disabled: {
    get label() {
      return i18nT('shellWindows.trackDetail.acoustid.off', { defaultValue: 'Off' });
    },
    cls: 'td-aid-muted',
  },
};

interface TrackDetailPayload {
  status_kind?: string;
  title?: string;
  artist?: string;
  album?: string;
  thumb_url?: string;
  source?: string;
  quality?: string;
  file_path?: string;
  acoustid_result?: string;
  reason?: string;
  quarantine_entry_id?: string | number;
  expected?: { title?: string; artist?: string };
  downloaded?: { title?: string; artist?: string };
  decision?: DecisionBlock | null;
}

/** A stored candidate, as core/downloads/candidate_pool.py summarizes it. */
export interface DecisionCandidate {
  username?: string;
  /** The row's identity (a peer path or a source's dispatch key); not rendered. */
  filename?: string;
  display_name?: string;
  source_service?: string;
  quality?: string;
  quality_label?: string;
  confidence?: number;
  duration?: number;
  decision?: CandidateDecision;
}

export interface DecisionBlock {
  outcome: string;
  chosen?: DecisionCandidate | null;
  alternatives?: DecisionCandidate[];
  accepted_total?: number;
  rejected_total?: number;
  rejected_counts?: Record<string, number>;
  /** Search provenance (core/downloads/provenance.py): which search ran. */
  search_mode?: 'automatic' | 'interactive';
  searched_at?: string;
  policy_run_id?: string;
  /** Candidate policy facet: the ladder rung the winner reached. */
  policy?: {
    target_index?: number;
    target_label?: string;
    target_count?: number;
    tier_score?: number | null;
    fallback_enabled?: boolean;
  };
}

function _tdEsc(s: unknown): string {
  return escapeHtml(s == null ? '' : s);
}

function _tdSetText(id: string, value: unknown, fallback = '—'): void {
  const el = document.getElementById(id);
  if (el) el.textContent = value && String(value).trim() ? String(value) : fallback;
}

// Release the preview <audio> so the OS file handle is freed before any move
// (Windows locks an open file - same reason the quarantine chooser does this).
function _tdReleaseAudio(): Promise<void> {
  const a = document.getElementById('td-audio') as HTMLAudioElement | null;
  if (!a) return Promise.resolve();
  try {
    a.pause();
    a.removeAttribute('src');
    a.load();
  } catch {
    /* ignore */
  }
  return new Promise((r) => setTimeout(r, 400));
}

export function closeTrackDetail(): void {
  const o = document.getElementById('track-detail-overlay');
  if (!o) return;
  const a = document.getElementById('td-audio') as HTMLAudioElement | null;
  if (a) {
    try {
      a.pause();
      a.removeAttribute('src');
      a.load();
    } catch {
      /* ignore */
    }
  }
  o.classList.remove('visible');
  o.setAttribute('aria-hidden', 'true');
}

export async function openTrackDetail(taskId: string): Promise<void> {
  if (!taskId) return;
  const overlay = document.getElementById('track-detail-overlay');
  if (!overlay) {
    console.warn('track-detail modal not present');
    return;
  }

  let detail: TrackDetailPayload;
  try {
    const resp = await fetch(`/api/downloads/task/${encodeURIComponent(taskId)}/detail`);
    const data = (await resp.json()) as {
      success?: boolean;
      error?: string;
      detail?: TrackDetailPayload;
    };
    if (!data.success) {
      window.showToast?.(
        data.error ||
          i18nT('shellWindows.trackDetail.loadFailed', {
            defaultValue: 'Could not load track detail',
          }),
        'error',
      );
      return;
    }
    detail = data.detail!;
  } catch (err) {
    window.showToast?.(
      i18nT('shellWindows.trackDetail.loadFailedWith', {
        defaultValue: 'Could not load track detail: {{error}}',
        error: (err as Error).message,
      }),
      'error',
    );
    return;
  }

  _tdRender(detail, taskId);
  overlay.classList.add('visible');
  overlay.setAttribute('aria-hidden', 'false');
}

function _tdRender(d: TrackDetailPayload, taskId: string): void {
  const kind = d.status_kind || 'in_progress';

  // Header
  _tdSetText(
    'td-title',
    d.title,
    i18nT('shellWindows.trackDetail.unknownTrack', { defaultValue: 'Unknown Track' }),
  );
  _tdSetText('td-artist', d.artist, '');
  _tdSetText('td-album', d.album, '');

  const thumb = document.getElementById('td-thumb') as HTMLImageElement | null;
  const thumbPh = document.getElementById('td-thumb-ph');
  if (thumb && thumbPh) {
    if (d.thumb_url && /^https?:\/\//.test(d.thumb_url)) {
      thumb.src = d.thumb_url;
      thumb.hidden = false;
      thumbPh.hidden = true;
      thumb.onerror = () => {
        thumb.hidden = true;
        thumbPh.hidden = false;
      };
    } else {
      thumb.hidden = true;
      thumbPh.hidden = false;
    }
  }

  const badge = document.getElementById('td-status-badge');
  if (badge) {
    const s = _TD_STATUS[kind] || _TD_STATUS.in_progress;
    badge.textContent = s.label;
    badge.className = `td-status-badge ${s.cls}`;
  }

  // Info grid
  _tdSetText('td-f-source', d.source);
  _tdSetText('td-f-quality', d.quality);
  _tdSetText('td-f-location', d.file_path);
  const aidEl = document.getElementById('td-f-acoustid');
  if (aidEl) {
    const a = d.acoustid_result ? _TD_ACOUSTID[d.acoustid_result] : undefined;
    aidEl.textContent = a ? a.label : '—';
    aidEl.className = `td-value ${a ? a.cls : ''}`;
  }

  // Expected vs downloaded (only when we have provenance)
  const prov = document.getElementById('td-provenance');
  const exp = d.expected && (d.expected.title || d.expected.artist);
  const dl = d.downloaded && (d.downloaded.title || d.downloaded.artist);
  if (prov) {
    if (exp || dl) {
      prov.hidden = false;
      _tdSetText(
        'td-exp',
        exp ? `${d.expected!.title}${d.expected!.artist ? ' — ' + d.expected!.artist : ''}` : '',
        '—',
      );
      _tdSetText(
        'td-dl',
        dl
          ? `${d.downloaded!.title}${d.downloaded!.artist ? ' — ' + d.downloaded!.artist : ''}`
          : '',
        '—',
      );
    } else {
      prov.hidden = true;
    }
  }

  renderDecisionBlock(d.decision ?? null);

  // Reason banner (quarantined / failed)
  const reason = document.getElementById('td-reason');
  if (reason) {
    if ((kind === 'quarantined' || kind === 'failed') && d.reason) {
      reason.hidden = false;
      reason.innerHTML = `<strong>${
        kind === 'quarantined'
          ? i18nT('shellWindows.trackDetail.whyQuarantined', {
              defaultValue: 'Why it was quarantined',
            })
          : i18nT('shellWindows.trackDetail.whyFailed', { defaultValue: 'Why it failed' })
      }:</strong><br>${_tdEsc(d.reason)}`;
    } else {
      reason.hidden = true;
    }
  }

  // Audio: completed -> library stream; quarantined -> quarantine stream.
  const audio = document.getElementById('td-audio') as HTMLAudioElement | null;
  if (audio) {
    let src = '';
    if (kind === 'completed' && d.file_path) {
      src = `/stream/library-audio?path=${encodeURIComponent(d.file_path)}`;
    } else if (kind === 'quarantined' && d.quarantine_entry_id) {
      src = `/api/quarantine/${encodeURIComponent(d.quarantine_entry_id)}/stream`;
    }
    if (src) {
      audio.src = src;
      audio.hidden = false;
    } else {
      audio.removeAttribute('src');
      audio.hidden = true;
    }
  }

  _tdRenderActions(d, taskId, kind);
}

const SOURCE_NAMES: Record<string, string> = {
  soulseek: 'Soulseek',
  youtube: 'YouTube',
  tidal: 'Tidal',
  qobuz: 'Qobuz',
  hifi: 'HiFi',
  deezer_dl: 'Deezer',
  lidarr: 'Lidarr',
  amazon: 'Amazon Music',
  soundcloud: 'SoundCloud',
  torrent: 'Torrent',
  usenet: 'Usenet',
  get friend() {
    return i18nT('shellWindows.trackDetail.sourceFriend', { defaultValue: "Friend's server" });
  },
};

function _el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  cls: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

function _candidateLine(c: DecisionCandidate): string {
  const bits = [SOURCE_NAMES[c.source_service || ''] || c.source_service || ''];
  if (c.source_service === 'soulseek' && c.username) bits.push(c.username);
  if (c.quality_label || c.quality) bits.push(String(c.quality_label || c.quality));
  const score = c.decision?.score ?? c.confidence;
  if (score != null)
    bits.push(
      i18nT('shellWindows.trackDetail.match', {
        defaultValue: 'match {{percent}}%',
        percent: Math.round(Number(score) * 100),
      }),
    );
  return bits.filter(Boolean).join(' · ');
}

/**
 * "Why this file": what won and why, what came next, what got turned away.
 * Built from DOM nodes, never innerHTML: file names come from other people.
 */
export function renderDecisionBlock(decision: DecisionBlock | null): void {
  const box = document.getElementById('td-decision');
  if (!box) return;
  box.replaceChildren();
  if (!decision || !decision.outcome) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  const counts = decision.rejected_counts || {};
  const rejected = decision.rejected_total || 0;
  const accepted = decision.accepted_total || 0;

  // Search provenance: which search produced this decision (automatic worker
  // vs interactive inspection) and the policy rung the winner reached.
  const modeLabel =
    decision.search_mode === 'interactive'
      ? i18nT('shellWindows.trackDetail.interactiveSearch', { defaultValue: 'Interactive Search' })
      : i18nT('shellWindows.trackDetail.automaticSearch', { defaultValue: 'Automatic Search' });
  const searchedDate = String(decision.searched_at || '').split(' ')[0];
  box.append(
    _el(
      'p',
      'td-decision-provenance',
      searchedDate
        ? i18nT('shellWindows.trackDetail.searchedAt', {
            defaultValue: '{{mode}} · searched {{date}}',
            mode: modeLabel,
            date: searchedDate,
          })
        : modeLabel,
    ),
  );
  const policy = decision.policy;
  if (policy && policy.target_label) {
    const rung = (policy.target_index ?? 0) + 1;
    const total = policy.target_count ?? 0;
    const tier =
      policy.tier_score == null
        ? ''
        : i18nT('shellWindows.trackDetail.tier', {
            defaultValue: ' · tier {{score}}',
            score: policy.tier_score,
          });
    box.append(
      _el(
        'p',
        'td-decision-policy',
        i18nT('shellWindows.trackDetail.ladderRung', {
          defaultValue: 'Ladder rung {{rung}} of {{total}}: {{label}}{{tier}}',
          rung,
          total,
          label: policy.target_label,
          tier,
        }),
      ),
    );
  }

  if (decision.outcome === 'chosen') {
    box.append(
      _el(
        'h3',
        'td-decision-title',
        i18nT('shellWindows.trackDetail.whyThisFile', { defaultValue: 'Why this file' }),
      ),
    );
    const chosen = decision.chosen;
    if (chosen) {
      const win = _el('div', 'td-decision-win');
      win.append(
        _el('span', 'td-decision-name', chosen.display_name || ''),
        _el('span', 'td-decision-meta', _candidateLine(chosen)),
      );
      box.append(win);
    }
    const runnersUp = Math.max(0, accepted - 1);
    const parts = [];
    if (runnersUp)
      parts.push(
        i18nT('shellWindows.trackDetail.runnersUp', {
          count: runnersUp,
          defaultValue_one: '{{count}} other also passed',
          defaultValue_other: '{{count}} others also passed',
        }),
      );
    if (rejected)
      parts.push(
        i18nT('shellWindows.trackDetail.passedOver', {
          defaultValue_one: '{{count}} passed over: {{summary}}',
          defaultValue_other: '{{count}} passed over: {{summary}}',
          count: rejected,
          summary: rejectionSummary(counts),
        }),
      );
    box.append(
      _el(
        'p',
        'td-decision-summary',
        parts.length
          ? `${parts.join('. ')}.`
          : i18nT('shellWindows.trackDetail.onlyMatch', { defaultValue: 'It was the only match.' }),
      ),
    );
  } else {
    box.append(
      _el(
        'h3',
        'td-decision-title',
        decision.outcome === 'nothing_passed'
          ? i18nT('shellWindows.trackDetail.whyNothing', {
              defaultValue: 'Why nothing was downloaded',
            })
          : i18nT('shellWindows.trackDetail.whyStopped', { defaultValue: 'Why it stopped' }),
      ),
    );
    const text =
      decision.outcome === 'nothing_passed'
        ? rejected
          ? i18nT('shellWindows.trackDetail.nothingPassed', {
              defaultValue: 'Nothing passed: {{summary}}.',
              summary: rejectionSummary(counts),
            })
          : i18nT('shellWindows.trackDetail.searchEmpty', {
              defaultValue: 'The search came back empty.',
            })
        : i18nT('shellWindows.trackDetail.noneWouldStart', {
            defaultValue_one:
              '{{count}} passed the checks, but none of them would start downloading.',
            defaultValue_other:
              '{{count}} passed the checks, but none of them would start downloading.',
            count: accepted,
          }) +
          (rejected
            ? i18nT('shellWindows.trackDetail.passedOverSuffix', {
                defaultValue: ' Passed over: {{summary}}.',
                summary: rejectionSummary(counts),
              })
            : '');
    box.append(_el('p', 'td-decision-summary', text));
  }

  const alternatives = (decision.alternatives || []).slice(0, 5);
  if (alternatives.length) {
    box.append(
      _el(
        'div',
        'td-decision-subtitle',
        decision.chosen
          ? i18nT('shellWindows.trackDetail.nextInLine', { defaultValue: 'Next in line' })
          : i18nT('shellWindows.trackDetail.closestResults', { defaultValue: 'Closest results' }),
      ),
    );
    const list = _el('ul', 'td-decision-list');
    for (const alt of alternatives) {
      const item = _el('li', 'td-decision-item');
      const text = _el('div', 'td-decision-text');
      text.append(
        _el('span', 'td-decision-name', alt.display_name || ''),
        _el('span', 'td-decision-meta', _candidateLine(alt)),
      );
      const d = alt.decision;
      const pill = _el(
        'span',
        `td-decision-pill stage-${d && !d.accepted ? d.stage || 'decision' : 'ok'}`,
        d && !d.accepted
          ? decisionPill(alt) || decisionLabel(d.code)
          : i18nT('shellWindows.trackDetail.passed', { defaultValue: 'passed' }),
      );
      if (d?.detail) pill.title = d.detail;
      item.append(text, pill);
      list.append(item);
    }
    box.append(list);
  }
}

function _tdRenderActions(d: TrackDetailPayload, taskId: string, kind: string): void {
  const el = document.getElementById('td-actions');
  if (!el) return;
  el.innerHTML = '';
  const add = (label: string, cls: string, onClick: (e: MouseEvent) => void) => {
    const b = document.createElement('button');
    b.className = `td-action-btn ${cls}`;
    b.textContent = label;
    b.addEventListener('click', onClick);
    el.appendChild(b);
    return b;
  };

  // #2751: one Interactive Search for the song, the same window every other
  // page opens: every source, the pipeline's verdict on each hit, a retype or
  // a pasted link; a pick retries this task inside its batch.
  const search = () => {
    closeTrackDetail();
    if (!taskId) return;
    if (!window.openDownloadTaskInspector) {
      window.showToast?.(
        i18nT('shellWindows.trackDetail.searchStillLoading', {
          defaultValue: 'Interactive Search is still loading. Try again in a moment.',
        }),
        'error',
      );
      return;
    }
    window.openDownloadTaskInspector(taskId, { name: d.title, artist: d.artist, album: d.album });
  };
  // a member can't retry a task (403): no action rather than a refusal
  const maySearch = window.canSearchDownloadTask?.() ?? true;
  const searchLabel = i18nT('shellWindows.trackDetail.interactiveSearchAction', {
    defaultValue: '🔍 Interactive Search',
  });
  if (kind === 'quarantined') {
    add(
      i18nT('shellWindows.trackDetail.acceptImport', { defaultValue: '✓ Accept & Import' }),
      'td-action-primary',
      (e) => void _tdAccept(e.currentTarget as HTMLButtonElement, d.quarantine_entry_id, taskId),
    );
    if (maySearch) add(searchLabel, 'td-action-secondary', search);
  } else if ((kind === 'failed' || kind === 'not_found') && maySearch) {
    add(searchLabel, 'td-action-secondary', search);
  }
  // completed / in_progress: no destructive actions - the player + info is it.
}

async function _tdAccept(
  button: HTMLButtonElement,
  entryId: string | number | undefined,
  taskId: string,
): Promise<void> {
  if (!entryId) {
    window.showToast?.(
      i18nT('shellWindows.trackDetail.missingQuarantineId', {
        defaultValue: 'Cannot accept — missing quarantine id.',
      }),
      'error',
    );
    return;
  }
  const confirmed = await showConfirmDialog?.({
    title: i18nT('shellWindows.trackDetail.acceptDialogTitle', {
      defaultValue: 'Accept Quarantined File',
    }),
    message: i18nT('shellWindows.trackDetail.acceptDialogMessage', {
      defaultValue: 'Import this file and skip the quarantine checks for this approved pass?',
    }),
    confirmText: i18nT('shellWindows.trackDetail.acceptAndImport', {
      defaultValue: 'Accept & Import',
    }),
    cancelText: i18nT('shellWindows.trackDetail.cancel', { defaultValue: 'Cancel' }),
  });
  if (!confirmed) return;
  const original = button.textContent;
  button.disabled = true;
  button.textContent = i18nT('shellWindows.trackDetail.importing', { defaultValue: 'Importing…' });
  await _tdReleaseAudio(); // free the file handle before the move (Windows lock)
  try {
    const data = await approveQuarantined(async (extra) => {
      const resp = await fetch(`/api/quarantine/${encodeURIComponent(entryId)}/approve`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: taskId || '', ...extra }),
      });
      return (await resp.json()) as ApproveAnswer;
    });
    if (!data) {
      button.disabled = false;
      button.textContent = original;
      return;
    }
    if (data.success) {
      window.showToast?.(
        i18nT('shellWindows.trackDetail.accepted', {
          defaultValue: 'Accepted. Re-running post-processing.',
        }),
        'success',
      );
      closeTrackDetail();
      return;
    }
    const needsRecover =
      /thin sidecar|recover to staging|embedded context|missing file or sidecar/i.test(
        data.error || '',
      );
    if (needsRecover) {
      button.textContent = i18nT('shellWindows.trackDetail.recovering', {
        defaultValue: 'Recovering…',
      });
      const rec = await fetch(`/api/quarantine/${encodeURIComponent(entryId)}/recover`, {
        method: 'POST',
      });
      const recData = (await rec.json()) as { success?: boolean; error?: string };
      if (recData.success) {
        window.showToast?.(
          i18nT('shellWindows.trackDetail.movedToStaging', {
            defaultValue: 'Older entry — moved to Staging. Finish it from the Import page.',
          }),
          'success',
        );
        closeTrackDetail();
        return;
      }
      const unknown = i18nT('shellWindows.trackDetail.unknownError', {
        defaultValue: 'Unknown error',
      });
      window.showToast?.(
        i18nT('shellWindows.trackDetail.recoverFailed', {
          defaultValue: 'Recover failed: {{error}}',
          error: recData.error || unknown,
        }),
        'error',
      );
    } else {
      window.showToast?.(
        i18nT('shellWindows.trackDetail.acceptFailed', {
          defaultValue: 'Accept failed: {{error}}',
          error:
            data.error ||
            i18nT('shellWindows.trackDetail.unknownError', { defaultValue: 'Unknown error' }),
        }),
        'error',
      );
    }
  } catch (err) {
    window.showToast?.(
      i18nT('shellWindows.trackDetail.acceptFailed', {
        defaultValue: 'Accept failed: {{error}}',
        error: (err as Error).message,
      }),
      'error',
    );
  }
  button.disabled = false;
  button.textContent = original;
}

// Close on backdrop click + Escape.
whenPageReady(() => {
  const overlay = document.getElementById('track-detail-overlay');
  if (overlay) {
    overlay.addEventListener('mousedown', (e) => {
      if (e.target === overlay) closeTrackDetail();
    });
  }
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    const o = document.getElementById('track-detail-overlay');
    if (o && o.classList.contains('visible')) closeTrackDetail();
  }
});
