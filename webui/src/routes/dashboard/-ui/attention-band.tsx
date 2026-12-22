/**
 * What needs you, in one place at the top of the dashboard: one calm amber
 * row each for requests waiting on an answer (#2821), downloads to review,
 * imports that are stuck and problems people reported, with the way in.
 * Nothing at all when nothing waits. Finding this out used to mean opening
 * each of those pages.
 *
 * The requests numbers are the sidebar's own counts (src/shell/nav-badges.ts):
 * they already refresh on their clocks and on the profile-notify push, so
 * that row follows them without polling. The rest is one small request.
 */

import { useEffect, useState } from 'react';

import type { RequestsAttention } from '@/shell/nav-badges';

import { appURL } from '@/platform/url-base';
import { REQUESTS_ATTENTION_EVENT, requestsAttention } from '@/shell/nav-badges';

import type { AttentionPayload } from '../-dash.attention';

import { fetchAttention } from '../-dash.api';
import { attentionRows } from '../-dash.attention';

export const ATTENTION_POLL_MS = 60_000;

function openMusicRequests() {
  void window.navigateToPage?.('requests');
}

function openVideoRequests() {
  document.dispatchEvent(
    new CustomEvent('soulsync:video-navigate', { detail: { page: 'video-requests' } }),
  );
}

export function requestsAttentionLabel(n: number): string {
  return `${n.toLocaleString()} ${n === 1 ? 'request needs' : 'requests need'} your attention`;
}

function useRequests(): RequestsAttention {
  const [state, setState] = useState<RequestsAttention>(requestsAttention);
  useEffect(() => {
    const on = (e: Event) => setState((e as CustomEvent<RequestsAttention>).detail);
    window.addEventListener(REQUESTS_ATTENTION_EVENT, on);
    // a report may have landed between the first render and this listener
    setState(requestsAttention());
    return () => window.removeEventListener(REQUESTS_ATTENTION_EVENT, on);
  }, []);
  return state;
}

function useAttention(enabled: boolean): AttentionPayload | null {
  const [payload, setPayload] = useState<AttentionPayload | null>(null);
  useEffect(() => {
    if (!enabled) return undefined;
    let live = true;
    const pull = async () => {
      if (document.hidden) return;
      const next = await fetchAttention();
      // null: it couldn't be read. the last rows stay, rather than a list
      // that claims nothing waits
      if (live && next) setPayload(next);
    };
    void pull();
    const timer = setInterval(() => void pull(), ATTENTION_POLL_MS);
    // back on the tab: what was dealt with elsewhere leaves the list now
    const back = () => void pull();
    document.addEventListener('visibilitychange', back);
    return () => {
      live = false;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', back);
    };
  }, [enabled]);
  return payload;
}

function RequestsRow({ state }: { state: RequestsAttention }) {
  const both = state.music > 0 && state.video > 0;
  return (
    <div className="dash-alert dash-alert--warn dash-alert--calm" data-attention="requests">
      <span className="dash-alert-dot"></span>
      <span className="dash-alert-label">{requestsAttentionLabel(state.total)}</span>
      <span className="dash-alert-detail">
        {both ? `${state.music.toLocaleString()} music, ${state.video.toLocaleString()} video` : ''}
      </span>
      {both ? (
        <>
          <button
            type="button"
            className="dash-alert-action dash-alert-action--primary"
            onClick={openMusicRequests}
          >
            Review music
          </button>
          <button
            type="button"
            className="dash-alert-action dash-alert-action--primary"
            onClick={openVideoRequests}
          >
            Review video
          </button>
        </>
      ) : (
        <button
          type="button"
          className="dash-alert-action dash-alert-action--primary"
          onClick={state.music > 0 ? openMusicRequests : openVideoRequests}
        >
          Review requests
        </button>
      )}
    </div>
  );
}

/** `requestsOnly`: the video dashboard. the other rows are music's pages */
export function AttentionBand({ requestsOnly = false }: { requestsOnly?: boolean }) {
  const requests = useRequests();
  const rows = attentionRows(useAttention(!requestsOnly));
  if (requests.total <= 0 && rows.length === 0) return null;

  return (
    <article className="dash-card dash-alerts" data-card="attention" role="status">
      {requests.total > 0 ? <RequestsRow state={requests} /> : null}
      {rows.map((row) => (
        <div
          key={row.key}
          className="dash-alert dash-alert--warn dash-alert--calm"
          data-attention={row.key}
        >
          <span className="dash-alert-dot"></span>
          <span className="dash-alert-label">{row.label}</span>
          <span className="dash-alert-detail">{row.detail}</span>
          <a className="dash-alert-action dash-alert-action--primary" href={appURL(row.href)}>
            {row.action}
          </a>
        </div>
      ))}
    </article>
  );
}
