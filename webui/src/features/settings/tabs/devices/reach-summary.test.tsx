/**
 * The top of Settings > Devices: one plain answer to "can my devices reach
 * this server from outside", the cause in the title, the one next step, and
 * the parts it was worked out from.
 */

import { describe, expect, it } from 'vitest';

import type { PairingStatus, UpnpStatus } from './api';
import type { RemoteAccess } from './remote-access-api';

import { reachFacts, reachSummary, untilWords } from './reach-summary';

const CONNECTED: PairingStatus = {
  state: 'connected',
  ready: true,
  words: 'Connected to the pairing service.',
  error: null,
  listening: true,
  listener_error: null,
  tls_port: 8443,
  home_ready: true,
  certificate: 'public',
  public_wait_until: null,
  browser_ready: true,
  targets: [],
};

const MAPPED: UpnpStatus = {
  enabled: true,
  active: true,
  method: 'upnp',
  external_ip: '81.2.69.160',
  external_port: 8444,
  internal_port: 8443,
  waiting_for_certificate: false,
};
const LAPSED: UpnpStatus = {
  ...MAPPED,
  active: false,
  method: null,
  external_ip: null,
  external_port: null,
};

function ra(verdict: Partial<RemoteAccess['verdict']>, more: Partial<RemoteAccess> = {}) {
  return {
    verdict: { state: 'unknown', title: '', words: '', reasons: [], via: [], ...verdict },
    router: { ip: '81.2.69.160', method: 'upnp', kind: 'public' },
    public_ip: '81.2.69.160',
    upnp: { enabled: true, active: false, internal_port: 8443 },
    tailscale: {
      state: 'missing',
      ips: [],
      dns_name: '',
      source: 'none',
      cli: false,
      peers: [],
      peer_count: 0,
      urls: [],
    },
    tunnel: { url: '', check: null },
    require_login: true,
    env: { docker: true, os: 'linux' },
    web_port: 8008,
    tls_port: 8443,
    probe: null,
    ...more,
  } as RemoteAccess;
}

describe('the headline', () => {
  it('says plainly when devices get in from anywhere', () => {
    const s = reachSummary(
      CONNECTED,
      MAPPED,
      ra({ state: 'direct', words: 'A phone reached it.' }),
    );
    expect(s.tone).toBe('ok');
    expect(s.title).toBe('Your devices can reach this server from anywhere');
    expect(s.next).toBeNull();
  });

  it('names the lapsed router port and offers to ask again', () => {
    const s = reachSummary(CONNECTED, LAPSED, ra({ reasons: [{ id: 'port_closed', words: 'x' }] }));
    expect(s.tone).toBe('bad');
    expect(s.title).toBe("Only at home right now: your router isn't forwarding the port");
    expect(s.words).toContain('port 8443');
    expect(s.next).toBe('upnp-retry');
  });

  it('waits for the certificate instead of blaming the router', () => {
    const s = reachSummary(
      CONNECTED,
      { ...LAPSED, waiting_for_certificate: true },
      ra({ reasons: [{ id: 'port_closed', words: 'x' }] }),
    );
    expect(s.title).toMatch(/opens once the certificate is ready/);
    expect(s.next).toBeNull();
  });

  it('cgnat and a router in front point at the free ways', () => {
    const cgnat = reachSummary(
      CONNECTED,
      LAPSED,
      ra({ state: 'blocked', words: 'CGNAT words', reasons: [{ id: 'cgnat', words: 'x' }] }),
    );
    expect(cgnat.title).toMatch(/your internet provider shares its address/);
    expect(cgnat.words).toBe('CGNAT words');
    expect(cgnat.next).toBe('ways');
    const front = reachSummary(
      CONNECTED,
      LAPSED,
      ra({ state: 'blocked', reasons: [{ id: 'double_nat', words: 'x' }] }),
    );
    expect(front.title).toMatch(/a second router sits in front/);
  });

  it('nothing set up: offers to turn on automatic remote access', () => {
    const s = reachSummary(
      CONNECTED,
      { ...LAPSED, enabled: false },
      ra({ reasons: [{ id: 'upnp_off', words: 'x' }] }),
    );
    expect(s.next).toBe('upnp-on');
  });

  it('a mapped port is a maybe until a phone proves it', () => {
    const s = reachSummary(CONNECTED, MAPPED, ra({}));
    expect(s.title).toBe('Probably from anywhere: your router forwards port 8444');
    expect(s.next).toBe('phone-test');
  });

  it('through tailscale or a tunnel', () => {
    const s = reachSummary(CONNECTED, LAPSED, ra({ state: 'via', via: ['tailscale', 'tunnel'] }));
    expect(s.title).toBe(
      'Your devices reach this server through Tailscale and your Cloudflare Tunnel',
    );
  });

  it('on the local certificate it says a browser still waits', () => {
    const s = reachSummary(
      { ...CONNECTED, certificate: 'local' },
      MAPPED,
      ra({ state: 'direct', words: 'A phone reached it.' }),
    );
    expect(s.words).toContain('waits for the public certificate');
  });

  it('pairing broken on this machine comes before anything else', () => {
    expect(reachSummary({ ...CONNECTED, state: 'off', words: 'off' }, MAPPED, null).title).toBe(
      'Pairing is off on this server',
    );
    expect(
      reachSummary({ ...CONNECTED, state: 'displaced', words: 'd' }, MAPPED, ra({})).title,
    ).toMatch(/Another copy/);
    const port = reachSummary(
      { ...CONNECTED, listening: false, listener_error: 'address in use' },
      MAPPED,
      ra({ state: 'direct' }),
    );
    expect(port.tone).toBe('bad');
    expect(port.words).toContain('address in use');
  });

  it('still looking: says so', () => {
    expect(reachSummary(CONNECTED, MAPPED, null).tone).toBe('busy');
  });

  it('an older server with no upnp answer of its own uses the verdict one', () => {
    const s = reachSummary(
      undefined,
      undefined,
      ra({}, { upnp: { enabled: true, active: true, internal_port: 8443 } }),
    );
    expect(s.title).toBe('Probably from anywhere: your router forwards port 8443');
  });
});

describe('what it is based on', () => {
  it('says the external port that is actually mapped', () => {
    const facts = reachFacts(CONNECTED, MAPPED, ra({}));
    const port = facts.find((f) => f.id === 'router-port');
    expect(port?.tone).toBe('ok');
    expect(port?.words).toBe("Open: 81.2.69.160:8444 goes to this server's port 8443 (UPnP)");
  });

  it('a lapsed mapping is red, cgnat says a forward cannot help', () => {
    const facts = reachFacts(
      CONNECTED,
      LAPSED,
      ra({}, { router: { ip: '100.72.18.4', method: 'upnp', kind: 'cgnat' } }),
    );
    expect(facts.find((f) => f.id === 'router-port')?.tone).toBe('bad');
    expect(facts.find((f) => f.id === 'connection')?.words).toMatch(/CGNAT/);
  });

  it('the certificate wait is said in hours', () => {
    const now = Date.parse('2026-12-02T20:00:00Z');
    const facts = reachFacts(
      { ...CONNECTED, certificate: 'local', public_wait_until: now / 1000 + 5 * 3600 },
      MAPPED,
      ra({}),
      now,
    );
    expect(facts.find((f) => f.id === 'certificate')?.words).toContain('about 5 hours');
    expect(untilWords(now / 1000 + 600, now)).toBe('about 10 minutes');
  });

  it('a browser away from home needs sign-in', () => {
    const facts = reachFacts(
      { ...CONNECTED, browser_ready: false },
      MAPPED,
      ra({}, { require_login: false }),
    );
    expect(facts.find((f) => f.id === 'browser')?.words).toMatch(/Require sign-in/);
  });
});
