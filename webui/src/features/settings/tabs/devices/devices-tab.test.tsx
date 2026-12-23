/**
 * Settings > Devices (PAIRING_SPEC.md 7): admins only, the paired devices
 * with an unprofiled one shown apart, the codes waiting, adding a device
 * shows the code and its QR, unpairing asks first, and the remote address
 * and reachability check say what happened.
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { nav } from '../../nav';
import { createSettingsStore } from '../../settings-store';
import { clock, DevicesTab } from './devices-tab';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;

const SERVER = {
  success: true,
  lookup_id: 'ae0396a668c3' + 'f'.repeat(52),
  fingerprint: 'ae0396a668c3',
  public_key: 'x',
  addresses: [
    { kind: 'local', url: 'http://192.168.1.5:8008' },
    { kind: 'remote', url: 'http://music.example.com' },
  ],
  remote_url: 'http://music.example.com',
  custom_urls: [],
  warnings: ['http://music.example.com is plain http: put it behind https.'],
  probe: null,
  guidance: [{ id: 'tailscale', title: 'Tailscale', body: 'One private network.' }],
};

const DEVICES = [
  {
    id: 1,
    name: 'Car',
    platform: 'Android',
    app: 'Player',
    kind: 'music',
    profile_id: 2,
    profile_name: 'Mags',
    created_at: '2026-11-20 10:00:00',
    last_seen_at: '2026-11-20 10:00:00',
    last_ip: '203.0.113.7',
    state: 'live',
    pick_seconds_left: null,
  },
  {
    id: 2,
    name: 'Kitchen speaker',
    platform: '',
    app: '',
    kind: 'music',
    profile_id: null,
    profile_name: null,
    created_at: '2026-11-20 10:00:00',
    last_seen_at: null,
    last_ip: null,
    state: 'unprofiled',
    pick_seconds_left: 600,
  },
];

const MUSIC_APPS = {
  success: true,
  profiles: [
    { id: 1, name: 'Admin' },
    { id: 3, name: 'Robin' },
  ],
  addresses: SERVER.addresses,
  bridge: [
    { id: 'plex', name: 'Plex', on: false, active: true },
    { id: 'jellyfin', name: 'Jellyfin', on: false, active: false },
  ],
  transcode_format: 'mp3',
  transcode_slots: 4,
  slots_range: [1, 16],
  formats: ['mp3', 'opus'],
  ffmpeg: true,
};

// #2328: what the server says about pairing, swapped per test
const NOT_CONNECTED = {
  state: 'connecting',
  ready: false,
  words: "Not connected to the pairing service right now, so the app can't find this server.",
  error: 'connection refused',
  listening: true,
  listener_error: null,
  tls_port: 8443,
  targets: [
    { ip: '192.168.1.5', port: 8443, home: true },
    { ip: '203.0.113.9', port: 8443, home: false },
  ],
  upnp: {
    enabled: false,
    active: false,
    method: null,
    external_ip: null,
    external_port: null,
    internal_port: 8443,
  },
};
let connect: Record<string, unknown> | undefined;
// /api/devices/remote-access, swapped per test (unset: the server says nothing)
let remoteAccess: Record<string, unknown> | undefined;

let calls: Array<{ url: string; method: string; body?: unknown }>;

beforeEach(() => {
  calls = [];
  connect = undefined;
  remoteAccess = undefined;
  shell.getCurrentProfileContext = () => ({ profileId: 1, isAdmin: true });
  shell.showToast = vi.fn();
  shell.showConfirmDialog = vi.fn(() => Promise.resolve(true));
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      calls.push({ url, method, body });
      let data: unknown = { success: true };
      if (url === '/api/devices' && method === 'GET') data = { success: true, devices: DEVICES };
      else if (url === '/api/devices/codes' && method === 'GET')
        data = {
          success: true,
          codes: [
            { id: 9, note: null, created_at: '', expires_at: 0, seconds_left: 300, wrong_tries: 2 },
          ],
        };
      else if (url === '/api/devices/codes' && method === 'POST')
        data = {
          success: true,
          id: 10,
          code: '7KQ4-M2XD-9FHA-T3VB',
          code_hash: 'h',
          expires_at: 0,
          seconds_left: 600,
          payload: { fingerprint: 'ae0396a668c3' },
          payload_text: '{"code":"7KQ4-M2XD-9FHA-T3VB"}',
          qr_text: 'soulsync://pair?d=eyJjb2RlIjoiN0tRNC1NMlhELTlGSEEtVDNWQiJ9',
          warnings: [],
          connect,
        };
      else if (url === '/api/devices/server') data = { ...SERVER, connect, upnp: connect?.upnp };
      else if (url.startsWith('/api/devices/remote-access') && remoteAccess)
        data = { success: true, ...remoteAccess };
      else if (url === '/api/devices/reachability' && method === 'POST')
        data = {
          success: true,
          result: { ok: false, code: 'timeout', words: 'Nothing answered in time.' },
          probe: {
            nonce: 'n',
            path: '/api/devices/reachability/n',
            url: 'http://music.example.com/api/devices/reachability/n',
            seconds_left: 600,
            hits: [],
          },
          guidance: SERVER.guidance,
        };
      else if (url === '/api/devices/reachability') data = { success: true, probe: null };
      else if (url === '/api/profiles/invites') data = { success: true, invites: [] };
      else if (url === '/api/devices/music-apps' && method === 'GET') data = MUSIC_APPS;
      else if (url === '/api/devices/music-apps' && method === 'POST')
        data = {
          success: true,
          device_id: 5,
          name: 'Phone',
          server: 'http://music.example.com',
          addresses: SERVER.addresses,
          username: 'Robin',
          password: 'Abc123Def456Ghi789Jk',
          api_key: 'sdt_secret',
          qr_text: '{"type":"soulsync-music-app"}',
        };
      else if (url === '/api/devices/music-apps/settings')
        data = { ...MUSIC_APPS, bridge: [{ ...MUSIC_APPS.bridge[0], on: true }] };
      return Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve(data),
      } as Response);
    }),
  );
});

afterEach(() => {
  nav.reset();
  vi.unstubAllGlobals();
  for (const k of ['getCurrentProfileContext', 'showToast', 'showConfirmDialog']) delete shell[k];
});

const tab = (opened = 1, view?: string) => {
  nav.go('devices', view);
  return render(
    <DevicesTab store={createSettingsStore()} part="page" opened={opened} active={true} />,
  );
};

describe('Settings > Devices', () => {
  it('draws nothing for a member', () => {
    shell.getCurrentProfileContext = () => ({ profileId: 2, isAdmin: false });
    const { container } = tab();
    expect(container.innerHTML).toBe('');
    expect(calls).toEqual([]);
  });

  it('asks nothing until the tab is opened', () => {
    tab(0);
    expect(calls).toEqual([]);
  });

  it('lists devices, with one still picking shown apart', async () => {
    const { findByText, getByText } = tab();
    await findByText('Car');
    expect(getByText('Mags')).toBeTruthy();
    expect(getByText(/No profile picked yet/)).toBeTruthy();
    expect(getByText(/runs out in [45]:[0-9]{2} · 2 wrong tries/)).toBeTruthy();
  });

  it("draws the devices before this server's details come back (first loads were slow)", async () => {
    const real = globalThis.fetch;
    let release: () => void = () => undefined;
    const held = new Promise<void>((r) => (release = r));
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === '/api/devices/server') await held;
        return real(url, init);
      }),
    );
    const { findByText, queryByText } = tab();
    await findByText('Car');
    expect(queryByText(/Loading devices/)).toBeNull();
    release();
    await waitFor(() => expect(calls.some((c) => c.url === '/api/devices/server')).toBe(true));
  });

  it('shows the server, its addresses and the plain http warning', async () => {
    const { findByText } = tab();
    await findByText('http://192.168.1.5:8008');
    // once, on the remote address row it is about
    const warned = [...document.querySelectorAll('[data-row]')].filter((r) =>
      /plain http/.test(r.textContent || ''),
    );
    expect(warned).toHaveLength(1);
    expect(warned[0].textContent).toContain('Remote address');
    expect(document.body.textContent).toContain('AE03-96A6-68C3');
  });

  it('adding a device shows the code and its QR', async () => {
    const { findByText, getByText, getByRole } = tab();
    await findByText('Car');
    await act(async () => {
      fireEvent.click(getByText('Add a device'));
    });
    expect(getByText('7KQ4-M2XD-9FHA-T3VB')).toBeTruthy();
    expect(getByRole('img', { name: 'Pairing QR code' })).toBeTruthy();
    expect(getByText(/Scan with your phone's camera/)).toBeTruthy();
    const get = getByRole('link', { name: 'github.com/Nezreka/soulsync-mobile-app/releases' });
    expect(get.getAttribute('href')).toBe(
      'https://github.com/Nezreka/soulsync-mobile-app/releases',
    );
    expect(calls.some((c) => c.url === '/api/devices/codes' && c.method === 'POST')).toBe(true);
  });

  it('says before the code when the app cannot find this server (#2328)', async () => {
    connect = NOT_CONNECTED;
    const { findByText, getByText, getByTestId } = tab();
    await findByText('Car');
    await act(async () => {
      fireEvent.click(getByText('Add a device'));
    });
    const ready = getByTestId('pairing-readiness');
    expect(ready.textContent).toContain("The app can't find this server yet.");
    expect(ready.textContent).toContain('Last error: connection refused.');
    expect(ready.textContent).toContain('192.168.1.5:8443');
    expect(ready.textContent).toContain('203.0.113.9:8443');
    // the warning comes before the code
    const code = getByTestId('pairing-code');
    expect(ready.compareDocumentPosition(code) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await act(async () => {
      fireEvent.click(getByText('Turn on automatic remote access'));
    });
    const put = calls.find((c) => c.url === '/api/devices/upnp');
    expect(put?.body).toEqual({ enabled: true });
  });

  it('says when this server is connected for pairing', async () => {
    connect = {
      ...NOT_CONNECTED,
      state: 'connected',
      ready: true,
      error: null,
      upnp: { ...NOT_CONNECTED.upnp, enabled: true },
    };
    const { findByText, getByText, getByTestId, queryByText } = tab();
    await findByText('Car');
    await act(async () => {
      fireEvent.click(getByText('Add a device'));
    });
    expect(getByTestId('pairing-readiness').textContent).toContain('Connected for pairing');
    expect(queryByText(/can't find this server yet/)).toBeNull();
    expect(queryByText('Turn on automatic remote access')).toBeNull();
  });

  it('says home pairing works on the local certificate while the public one waits', async () => {
    connect = {
      ...NOT_CONNECTED,
      state: 'setting_up',
      ready: false,
      home_ready: true,
      certificate: 'local',
      listening: true,
      public_wait_until: 1_900_000_000,
      error: "Let's Encrypt rate limit: too many certificates",
      words:
        'Home pairing works now. It uses a local certificate until the public one is issued. ' +
        'The app works from anywhere now. Browser access from outside waits for the public certificate ' +
        '(until then a browser shows a certificate warning). ' +
        "Let's Encrypt's weekly limit for new ssync.net certificates was reached, so SoulSync asks again in about 5 hours (2030-03-17 17:46 UTC). It does that by itself.",
    };
    const { findByText, getByText, getByTestId, queryByText } = tab();
    await findByText('Car');
    await act(async () => {
      fireEvent.click(getByText('Add a device'));
    });
    const ready = getByTestId('pairing-readiness');
    expect(ready.textContent).toContain('Home pairing ready');
    expect(ready.textContent).toContain('uses a local certificate until the public one is issued');
    expect(ready.textContent).toContain('about 5 hours');
    // the wait already says it in words, no raw error on top
    expect(ready.textContent).not.toContain('Last error');
    expect(queryByText(/can't find this server yet/)).toBeNull();
  });

  it('connected on the local certificate: the app works anywhere, says what a browser still needs', async () => {
    connect = {
      ...NOT_CONNECTED,
      state: 'connected',
      ready: true,
      error: null,
      home_ready: true,
      certificate: 'local',
      listening: true,
      browser_ready: false,
      words:
        'Connected to the pairing service. The app works from anywhere now. ' +
        'To use a browser from outside, turn on Require sign-in in Settings > Security.',
    };
    const { findByText, getByText, getByTestId } = tab();
    await findByText('Car');
    await act(async () => {
      fireEvent.click(getByText('Add a device'));
    });
    const ready = getByTestId('pairing-readiness');
    expect(ready.textContent).toContain('Connected for pairing');
    expect(ready.textContent).toContain('The app works from anywhere now.');
    expect(ready.textContent).toContain('turn on Require sign-in in Settings > Security');
    expect(ready.textContent).not.toContain('Connected to the pairing service.');
  });

  it('says when no home address is known', async () => {
    connect = { ...NOT_CONNECTED, ready: true, state: 'connected', targets: [] };
    const { findByText, getByText, getByTestId } = tab();
    await findByText('Car');
    await act(async () => {
      fireEvent.click(getByText('Add a device'));
    });
    expect(getByTestId('pairing-readiness').textContent).toContain('No home address found');
  });

  it('has a pill per job, and only the open one shows', async () => {
    const { container, findByText } = tab();
    await findByText('Car');
    const shown = () =>
      [...container.querySelectorAll<HTMLElement>('[data-stg-view]')]
        .filter((el) => !el.hidden)
        .map((el) => el.dataset.stgView);
    expect(shown()).toEqual(['paired']);
    for (const view of ['outside', 'apps', 'friends']) {
      act(() => nav.view(view));
      expect(shown()).toEqual([view]);
    }
  });

  it('says over the list whether devices get in from outside, and goes there', async () => {
    const { findByText, getByTestId } = tab();
    await findByText('Car');
    fireEvent.click(getByTestId('devices-reach-line'));
    expect(nav.get()).toMatchObject({ tab: 'devices', view: 'outside' });
  });

  it('unpairing asks first, then unpairs', async () => {
    const { findByRole, getAllByText } = tab();
    fireEvent.click(await findByRole('button', { name: 'Car' }));
    await act(async () => {
      fireEvent.click(getAllByText('Unpair').at(-1)!);
    });
    expect(shell.showConfirmDialog).toHaveBeenCalled();
    await waitFor(() =>
      expect(calls.some((c) => c.url === '/api/devices/1' && c.method === 'DELETE')).toBe(true),
    );
  });

  it('renames a device from its row', async () => {
    const { findByRole, getByLabelText, getByText } = tab();
    fireEvent.click(await findByRole('button', { name: 'Car' }));
    // where it was seen is in the opened row
    expect(getByText('203.0.113.7')).toBeTruthy();
    fireEvent.change(getByLabelText('Name for Car'), { target: { value: 'Car stereo' } });
    await act(async () => {
      fireEvent.click(getByText('Rename'));
    });
    const patch = calls.find((c) => c.url === '/api/devices/1' && c.method === 'PATCH');
    expect(patch?.body).toEqual({ name: 'Car stereo' });
  });

  it('is hidden while another tab is open', async () => {
    const { container, findByText } = tab();
    await findByText('Car');
    act(() => nav.go('people'));
    expect((container.querySelector('[data-stg-new="devices"]') as HTMLElement).hidden).toBe(true);
  });

  it('saves the remote address and says what the reachability check found', async () => {
    const { findByText, getByText, getByLabelText } = tab();
    await findByText('Car');
    // the saved address first, or it lands on top of what's typed here
    const remote = getByLabelText(/Remote address/) as HTMLInputElement;
    await waitFor(() => expect(remote.value).toBe('http://music.example.com'));
    fireEvent.change(remote, {
      target: { value: 'https://music.example.com' },
    });
    await act(async () => {
      fireEvent.click(getByText('Save addresses'));
    });
    const put = calls.find((c) => c.url === '/api/devices/addresses');
    expect(put?.body).toEqual({ remote_url: 'https://music.example.com', custom_urls: [] });
    await act(async () => {
      fireEvent.click(getByText('Check reachability'));
    });
    expect(getByText(/Nothing answered in time/)).toBeTruthy();
    expect(getByText(/Turn wifi off on your phone/)).toBeTruthy();
    expect(getByText(/One private network/)).toBeTruthy();
  });
});

// the router's mapping lapsed (Dec 2): upnp on, nothing forwarded
const LAPSED = {
  verdict: {
    state: 'unknown',
    title: 'Probably not, check from your phone',
    words: 'Automatic remote access is on, but no router opened port 8443.',
    reasons: [{ id: 'port_closed', words: 'x' }],
    via: [],
  },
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
};

describe('the top of the page', () => {
  it('says the router stopped forwarding, and asking again asks the router', async () => {
    connect = {
      ...NOT_CONNECTED,
      state: 'connected',
      ready: true,
      error: null,
      certificate: 'public',
      upnp: { ...NOT_CONNECTED.upnp, enabled: true },
    };
    remoteAccess = LAPSED;
    const { getByTestId } = tab();
    const top = await waitFor(() => getByTestId('devices-reach-summary'));
    await waitFor(() =>
      expect(top.textContent).toContain(
        "Only at home right now: your router isn't forwarding the port",
      ),
    );
    // and in one line over the paired devices
    expect(getByTestId('devices-reach-line').textContent).toContain('Only at home right now');
    expect(top.textContent).toContain("On, but your router isn't forwarding port 8443");
    // the answer is said once, at the top: the card below is only the ways in
    expect(document.body.textContent).not.toContain('Probably not, check from your phone');
    expect(
      [...document.querySelectorAll('button')].filter((b) => b.textContent === 'Check again'),
    ).toHaveLength(1);
    await act(async () => {
      fireEvent.click(top.querySelector('[data-step="upnp-retry"]')!);
    });
    const put = calls.find((c) => c.url === '/api/devices/upnp');
    expect(put?.body).toEqual({ enabled: true });
    // and it looks again, the router afresh
    await waitFor(() =>
      expect(calls.some((c) => c.url === '/api/devices/remote-access?fresh=1')).toBe(true),
    );
  });

  it('says the mapped external port when it works', async () => {
    const mapped = {
      enabled: true,
      active: true,
      method: 'upnp',
      external_ip: '81.2.69.160',
      external_port: 8444,
      internal_port: 8443,
    };
    connect = { ...NOT_CONNECTED, state: 'connected', ready: true, error: null, upnp: mapped };
    remoteAccess = {
      ...LAPSED,
      upnp: mapped,
      verdict: { state: 'direct', title: 'Yes', words: 'A phone got in.', reasons: [], via: [] },
    };
    const { findAllByText, getByTestId } = tab();
    await findAllByText('Your devices can reach this server from anywhere');
    expect(getByTestId('devices-reach-summary').textContent).toContain(
      "Open: 81.2.69.160:8444 goes to this server's port 8443 (UPnP)",
    );
    expect(getByTestId('devices-router-status').textContent).toContain('81.2.69.160:8444');
  });

  it('keeps the technical details and the music app settings behind a disclosure', async () => {
    const { findByText, findByLabelText } = tab();
    await findByText('Car');
    const fp = (await findByText('AE03-96A6-68C3')).closest('[data-more-body]') as HTMLElement;
    expect(fp.hidden).toBe(true);
    const slots = await findByLabelText('Songs converted at once');
    expect((slots.closest('[data-more-body]') as HTMLElement).hidden).toBe(true);
  });
});

describe('the words', () => {
  it('counts down as m:ss', () => {
    expect(clock(600)).toBe('10:00');
    expect(clock(61.9)).toBe('1:01');
    expect(clock(-3)).toBe('0:00');
  });

  it('sets up a music app for a profile and shows its sign-in once', async () => {
    const { findByLabelText, getByLabelText, getByText, getByRole, queryByLabelText } = tab(
      1,
      'apps',
    );
    const pick = await findByLabelText('Whose music');
    fireEvent.change(pick, { target: { value: '3' } });
    fireEvent.change(getByLabelText('Name'), { target: { value: 'Phone' } });
    await act(async () => {
      fireEvent.click(getByText('Set it up'));
    });
    const post = calls.find((c) => c.url === '/api/devices/music-apps' && c.method === 'POST');
    expect(post?.body).toEqual({ profile_id: 3, name: 'Phone' });
    expect(getByText('Abc123Def456Ghi789Jk')).toBeTruthy();
    expect(getByText('sdt_secret')).toBeTruthy();
    expect(getByRole('img', { name: 'Music app sign-in QR code' })).toBeTruthy();
    // the devices list is fetched again so the new app shows up
    expect(
      calls.filter((c) => c.url === '/api/devices' && c.method === 'GET').length,
    ).toBeGreaterThan(1);
    await act(async () => {
      fireEvent.click(getByText('Done'));
    });
    expect(queryByLabelText('Music app sign-in')).toBeNull();
  });

  it('the media server switch shows for the active server and saves itself', async () => {
    const { findByLabelText, queryByLabelText } = tab();
    const plex = await findByLabelText("Stream files SoulSync can't read through Plex");
    expect(queryByLabelText("Stream files SoulSync can't read through Jellyfin")).toBeNull();
    await act(async () => {
      fireEvent.click(plex);
    });
    const put = calls.find((c) => c.url === '/api/devices/music-apps/settings');
    expect(put?.body).toEqual({ bridge: { plex: true } });
  });

  it('saves how many songs convert at once', async () => {
    const { findByLabelText } = tab();
    const slots = (await findByLabelText('Songs converted at once')) as HTMLSelectElement;
    expect(slots.value).toBe('4');
    expect([...slots.options].map((o) => o.value)).toEqual([
      '1',
      '2',
      '3',
      '4',
      '5',
      '6',
      '8',
      '12',
      '16',
    ]);
    await act(async () => {
      fireEvent.change(slots, { target: { value: '2' } });
    });
    const put = calls.find((c) => c.url === '/api/devices/music-apps/settings');
    expect(put?.body).toEqual({ transcode_slots: 2 });
  });
});
