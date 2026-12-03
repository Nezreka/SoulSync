import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * the api monitor's outage pause (core/outage.py): the rate detail modal says
 * a paused service is paused and until when, and its Resume button asks the
 * server to unpause it. Manage Workers shows the same banner.
 */

const SOURCE = readFileSync(resolve(process.cwd(), 'static/api-monitor.js'), 'utf8');

type Api = {
  _handleRateMonitorUpdate: (data: unknown) => void;
  _openRateModal: (svc: string) => void;
  _closeRateModal: () => void;
  _rateOutageText: (snap: unknown) => string;
  _rateOutageFor: (svc: string) => unknown;
  _resumeRateOutage: (svc: string) => Promise<void>;
};

function load(): Api {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(
    `${SOURCE}\n;return { _handleRateMonitorUpdate, _openRateModal, _closeRateModal, _rateOutageText, _rateOutageFor, _resumeRateOutage };`,
  )() as Api;
}

const until = Math.floor(Date.now() / 1000) + 600;
const paused = {
  service: 'musicbrainz',
  label: 'MusicBrainz',
  state: 'paused',
  paused: true,
  paused_until: until,
  seconds_left: 600,
  reason: 'could not connect',
};
const ok = { ...paused, state: 'ok', paused: false, paused_until: null, reason: '' };

const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation((url: string, init?: RequestInit) => {
    if (init?.method === 'POST')
      return Promise.resolve(
        new Response(JSON.stringify({ success: true, resumed: true, service: ok })),
      );
    return Promise.resolve(new Response(JSON.stringify({ history: [], rate_limit: 60 })));
  });
  vi.stubGlobal('fetch', fetchMock);
  // the canvas the chart draws on: jsdom has none
  HTMLCanvasElement.prototype.getContext = (() => null) as never;
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

describe('the rate modal outage banner', () => {
  it('says until when, and Resume unpauses it', async () => {
    const api = load();
    api._handleRateMonitorUpdate({
      musicbrainz: { cpm: 0, limit: 60, outage: paused },
      outages: [paused],
    });
    api._openRateModal('musicbrainz');
    const box = document.getElementById('rate-modal-outage')!;
    expect(box.hidden).toBe(false);
    expect(box.textContent).toContain('MusicBrainz is paused until');
    expect(box.textContent).toContain('could not connect');
    const resume = box.querySelector('button')!;
    expect(resume.textContent).toBe('Resume');
    // an inline onclick: the classic script makes the function a global.
    // jsdom runs inline handlers in its own scope, so press it by name
    expect(resume.getAttribute('onclick')).toBe("_resumeRateOutage('musicbrainz')");
    await api._resumeRateOutage('musicbrainz');
    await vi.waitFor(() => expect(box.hidden).toBe(true));
    const post = fetchMock.mock.calls.find(
      (c) => (c[1] as RequestInit | undefined)?.method === 'POST',
    );
    expect(post?.[0]).toBe('/api/rate-monitor/outages/musicbrainz/resume');
    api._closeRateModal();
  });

  it('stays hidden for a service that answers', () => {
    const api = load();
    api._handleRateMonitorUpdate({ musicbrainz: { cpm: 1, limit: 60, outage: ok }, outages: [ok] });
    api._openRateModal('musicbrainz');
    expect(document.getElementById('rate-modal-outage')!.hidden).toBe(true);
    api._closeRateModal();
  });

  it('follows the live feed while open', () => {
    const api = load();
    api._handleRateMonitorUpdate({ musicbrainz: { cpm: 1, limit: 60, outage: ok }, outages: [ok] });
    api._openRateModal('musicbrainz');
    api._handleRateMonitorUpdate({
      musicbrainz: { cpm: 0, limit: 60, outage: paused },
      outages: [paused],
    });
    expect(document.getElementById('rate-modal-outage')!.hidden).toBe(false);
    api._closeRateModal();
  });

  it('finds a service with no gauge in the outages list', () => {
    const api = load();
    const tm = { ...paused, service: 'ticketmaster', label: 'Ticketmaster' };
    api._handleRateMonitorUpdate({ outages: [tm] });
    expect(api._rateOutageText(api._rateOutageFor('ticketmaster'))).toContain(
      'Ticketmaster is paused',
    );
    expect(api._rateOutageText({ ...tm, state: 'probing' })).toContain("checking if it's back");
  });
});
