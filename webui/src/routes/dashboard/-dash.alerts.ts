/**
 * Pure core for the dashboard's Alerts band — the exception surface that
 * earns the page its calm: invisible while everything is healthy, a slim
 * band of amber rows when a core connection is down.
 *
 * Health is read through the SAME presentation logic the retired Services
 * card used (-dash.services metadataSourceCard / genericServiceCard /
 * soulseekCard, each differentially tested against the vanilla), so an
 * alert fires exactly when the old card's indicator left its 'connected'
 * state — no second opinion about what "down" means.
 */

import { soulseekLoginNotice } from '@/features/downloads/soulseek-login';
import { t as i18nT } from '@/i18n';

import type { ServiceStatusPayload } from './-dash.api';

import { genericServiceCard, metadataSourceCard, soulseekCard } from './-dash.services';

export interface DashAlert {
  key: 'metadata' | 'server' | 'download' | 'soulseek-login';
  label: string;
  /** The service view's own status text ("Disconnected", "Rate limited"...). */
  detail: string;
  /** 'error' renders red, everything else amber. */
  severity: 'warn' | 'error';
  /** where it is fixed: the setting itself, not the front of Settings */
  href: string;
  action: string;
}

const SERVICES = '/settings?tab=connections&view=services';
const SOURCES = '/settings?tab=downloads&view=sources';

/** `open` is the card's id there; one Settings doesn't know opens the list */
function openCard(base: string, id: unknown): string {
  return typeof id === 'string' && /^[\w-]{1,40}$/.test(id) ? `${base}&open=${id}` : base;
}

function settingsOf(service: string): string {
  return i18nT('dashboard.alerts.serviceSettings', {
    defaultValue: '{{service}} settings',
    service,
  });
}

/** Settings has one Spotify card, signed in or not */
function metadataCard(source: unknown): unknown {
  return source === 'spotify_free' ? 'spotify' : source;
}

function severityOf(indicatorClass: string): 'warn' | 'error' {
  return indicatorClass.includes('error') ? 'error' : 'warn';
}

/** Alerts for the current /status payload; [] while healthy or before the
 *  first payload (null) — a booting page shows no false alarms. */
export function serviceAlerts(payload: ServiceStatusPayload | null): DashAlert[] {
  if (!payload) return [];
  const alerts: DashAlert[] = [];

  const meta = metadataSourceCard(payload.metadata_source || {}, payload.spotify || {});
  if (!meta.indicatorClass.includes(' connected')) {
    alerts.push({
      key: 'metadata',
      label:
        meta.title || i18nT('dashboard.alerts.metadataSource', { defaultValue: 'Metadata Source' }),
      detail: meta.statusText,
      severity: severityOf(meta.indicatorClass),
      href: openCard(SERVICES, metadataCard(payload.metadata_source?.source)),
      action: meta.title
        ? settingsOf(meta.title)
        : i18nT('dashboard.alerts.pickSource', { defaultValue: 'Pick a source' }),
    });
  }

  const server = genericServiceCard(payload.media_server || {});
  if (!server.indicatorClass.includes(' connected')) {
    alerts.push({
      key: 'server',
      label: i18nT('dashboard.alerts.mediaServer', { defaultValue: 'Media Server' }),
      detail: server.statusText,
      severity: severityOf(server.indicatorClass),
      // the servers are the first thing on this page
      href: SERVICES,
      action: i18nT('dashboard.alerts.serverSettings', { defaultValue: 'Server settings' }),
    });
  }

  // logged out of the Soulseek server says more than "Disconnected": the
  // downloads are waiting for the login, not failing
  const login = soulseekLoginNotice(payload);
  if (login) {
    alerts.push({
      key: 'soulseek-login',
      label: login.title,
      detail: login.detail,
      severity: 'warn',
      href: openCard(SOURCES, 'soulseek'),
      action: settingsOf('Soulseek'),
    });
    return alerts;
  }

  const dl = soulseekCard(payload.soulseek || {});
  if (!dl.indicatorClass.includes(' connected')) {
    alerts.push({
      key: 'download',
      label:
        dl.title || i18nT('dashboard.alerts.downloadSource', { defaultValue: 'Download Source' }),
      detail: dl.statusText,
      severity: severityOf(dl.indicatorClass),
      // "hybrid" is an order of sources, not a card
      href:
        payload.soulseek?.source === 'hybrid'
          ? SOURCES
          : openCard(SOURCES, payload.soulseek?.source),
      action: dl.title
        ? settingsOf(dl.title)
        : i18nT('dashboard.alerts.downloadSettings', { defaultValue: 'Download settings' }),
    });
  }

  return alerts;
}
