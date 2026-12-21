/**
 * "5 requests need your attention" (#2821): one calm amber row at the top of
 * the dashboard while asks wait on you, with the way in. Nothing at zero.
 *
 * The numbers are the sidebar's own Requests counts (src/shell/nav-badges.ts):
 * they already refresh on their clocks and on the profile-notify push, so
 * this row follows them without polling anything itself.
 */

import { useEffect, useState } from 'react';

import type { RequestsAttention } from '@/shell/nav-badges';

import { t as i18nT, useTranslation } from '@/i18n';
import { REQUESTS_ATTENTION_EVENT, requestsAttention } from '@/shell/nav-badges';

function openMusicRequests() {
  void window.navigateToPage?.('requests');
}

function openVideoRequests() {
  document.dispatchEvent(
    new CustomEvent('soulsync:video-navigate', { detail: { page: 'video-requests' } }),
  );
}

export function requestsAttentionLabel(n: number): string {
  return i18nT('dashboard.requests.attention', {
    count: n,
    formatted: n.toLocaleString(),
    defaultValue_one: '{{formatted}} request needs your attention',
    defaultValue_other: '{{formatted}} requests need your attention',
  });
}

export function RequestsAttentionBand() {
  const { t } = useTranslation();
  const [state, setState] = useState<RequestsAttention>(requestsAttention);

  useEffect(() => {
    const on = (e: Event) => setState((e as CustomEvent<RequestsAttention>).detail);
    window.addEventListener(REQUESTS_ATTENTION_EVENT, on);
    // a report may have landed between the first render and this listener
    setState(requestsAttention());
    return () => window.removeEventListener(REQUESTS_ATTENTION_EVENT, on);
  }, []);

  if (state.total <= 0) return null;
  const both = state.music > 0 && state.video > 0;

  return (
    <article className="dash-card dash-alerts" data-card="requests-attention" role="status">
      <div className="dash-alert dash-alert--warn dash-alert--calm">
        <span className="dash-alert-dot"></span>
        <span className="dash-alert-label">{requestsAttentionLabel(state.total)}</span>
        <span className="dash-alert-detail">
          {both
            ? t('dashboard.requests.mix', {
                defaultValue: '{{music}} music, {{video}} video',
                music: state.music.toLocaleString(),
                video: state.video.toLocaleString(),
              })
            : ''}
        </span>
        {both ? (
          <>
            <button
              type="button"
              className="dash-alert-action dash-alert-action--primary"
              onClick={openMusicRequests}
            >
              {t('dashboard.requests.reviewMusic', { defaultValue: 'Review music' })}
            </button>
            <button
              type="button"
              className="dash-alert-action dash-alert-action--primary"
              onClick={openVideoRequests}
            >
              {t('dashboard.requests.reviewVideo', { defaultValue: 'Review video' })}
            </button>
          </>
        ) : (
          <button
            type="button"
            className="dash-alert-action dash-alert-action--primary"
            onClick={state.music > 0 ? openMusicRequests : openVideoRequests}
          >
            {t('dashboard.requests.reviewRequests', { defaultValue: 'Review requests' })}
          </button>
        )}
      </div>
    </article>
  );
}
