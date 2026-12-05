/**
 * Reach from anywhere: the verdict in words, the two free ways when the
 * server can't be reached (folded away when it can), Tailscale's live
 * checks, and a tunnel address that is only saved when it answers as this
 * server.
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { RemoteAccess } from './remote-access-api';

import { RemoteAccessCard, tailscaleLine } from './remote-access';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;

const BASE: RemoteAccess = {
  verdict: {
    state: 'blocked',
    title: 'No, not from outside your home',
    words: 'Your internet provider shares one public address between many homes (CGNAT).',
    reasons: [{ id: 'cgnat', words: 'CGNAT' }],
    via: [],
  },
  router: { ip: '100.72.4.5', method: 'upnp', kind: 'cgnat' },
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
  require_login: false,
  env: { docker: true, os: 'linux' },
  web_port: 8008,
  tls_port: 8443,
  probe: null,
};

let state: RemoteAccess;
let calls: Array<{ url: string; method: string; body?: unknown }>;
let tunnelAnswer: { ok: boolean; code: string; words: string };

beforeEach(() => {
  state = structuredClone(BASE);
  calls = [];
  tunnelAnswer = { ok: true, code: 'ok', words: 'https://music.example.com answered in 80 ms.' };
  shell.showToast = vi.fn();
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      calls.push({ url, method, body });
      let data: unknown = { success: true, ...state };
      if (url === '/api/devices/remote-access/tunnel' && method === 'POST') {
        if (tunnelAnswer.ok) {
          state = {
            ...state,
            tunnel: {
              url: 'https://music.example.com',
              check: { url: 'https://music.example.com', ok: true, at: 1, words: '' },
            },
          };
        }
        data = { success: true, ...state, result: tunnelAnswer, saved: tunnelAnswer.ok };
      } else if (url === '/api/devices/remote-access/phone-test') {
        data = {
          success: true,
          probe: {
            nonce: 'n',
            seconds_left: 600,
            hits: [],
            urls: { tailscale: 'http://100.101.102.103:8008/api/devices/reachability/n' },
          },
        };
      }
      return Promise.resolve(new Response(JSON.stringify(data), { status: 200 }));
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function shown() {
  const view = render(<RemoteAccessCard active />);
  await waitFor(() => expect(view.getByTestId('remote-access')).toBeTruthy());
  return view;
}

describe('the verdict', () => {
  it('says why it is blocked and offers the two ways', async () => {
    const view = await shown();
    expect(view.getByText('No, not from outside your home')).toBeTruthy();
    expect(view.getByText(/CGNAT/)).toBeTruthy();
    expect(view.getByText('Two free ways around it')).toBeTruthy();
    const tabs = view.getAllByRole('tab');
    expect(tabs.map((t) => t.getAttribute('data-way'))).toEqual(['tailscale', 'tunnel']);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    expect(view.getAllByText('Not on this server yet')).toHaveLength(2); // the tile and step 1
    // docker: the host install comes first
    expect(view.getByText(/install Tailscale on the machine that runs Docker/)).toBeTruthy();
  });

  it('folds the guides away when the server is reachable', async () => {
    state.verdict = {
      state: 'direct',
      title: 'Yes, it reaches this server',
      words: 'A phone reached this server from 81.2.69.1.',
      reasons: [],
      via: [],
    };
    const view = await shown();
    expect(view.queryByText('Two free ways around it')).toBeNull();
    expect(view.queryAllByRole('tab')).toHaveLength(0);
    fireEvent.click(view.getByText(/Other ways in/));
    expect(view.getAllByRole('tab')).toHaveLength(2);
  });

  it('check again asks the router afresh', async () => {
    const view = await shown();
    await act(async () => {
      fireEvent.click(view.getByText('Check again'));
    });
    expect(calls.some((c) => c.url === '/api/devices/remote-access?fresh=1')).toBe(true);
  });
});

describe('tailscale', () => {
  it('shows what was found and makes a phone test link on the tailnet', async () => {
    state.tailscale = {
      ...state.tailscale,
      state: 'running',
      ips: ['100.101.102.103'],
      dns_name: 'box.tail1234.ts.net',
      cli: true,
      peers: [{ name: 'pixel', os: 'android', online: true, handheld: true }],
      peer_count: 1,
      urls: ['http://box.tail1234.ts.net:8008'],
    };
    const view = await shown();
    expect(view.getAllByText(/Running on this server: box.tail1234.ts.net/).length).toBeGreaterThan(
      0,
    );
    expect(view.getByText('Seen on your tailnet: pixel')).toBeTruthy();
    expect(view.getByText('http://box.tail1234.ts.net:8008')).toBeTruthy();
    await act(async () => {
      fireEvent.click(view.getByText('Test from your phone', { selector: 'button' }));
    });
    expect(view.getByText('http://100.101.102.103:8008/api/devices/reachability/n')).toBeTruthy();
  });

  it('a hit over the tailnet ticks the test off', async () => {
    state.tailscale = { ...state.tailscale, state: 'running', ips: ['100.101.102.103'] };
    state.probe = {
      nonce: 'n',
      seconds_left: 500,
      hits: [{ ip: '100.90.1.1', at: 1, via: 'outside', from_home: true, tailnet: true }],
      urls: {},
    };
    const view = await shown();
    expect(view.getByText(/reached this server through Tailscale \(100.90.1.1\)/)).toBeTruthy();
  });

  it('tells the states apart', () => {
    expect(tailscaleLine({ ...BASE.tailscale, state: 'needs_login' }).words).toMatch(
      /not signed in/,
    );
    expect(tailscaleLine({ ...BASE.tailscale, state: 'missing' }).tone).toBe('idle');
  });
});

describe('cloudflare tunnel', () => {
  async function tunnelGuide() {
    const view = await shown();
    fireEvent.click(view.getAllByRole('tab')[1]);
    return view;
  }

  it('checks the address and says it was saved', async () => {
    const view = await tunnelGuide();
    expect(view.getByText('soulsync:8008')).toBeTruthy();
    expect(view.getByText(/terms don.t allow streaming video/)).toBeTruthy();
    expect(view.getByText(/Require login is off/)).toBeTruthy();
    fireEvent.change(view.container.querySelector('#remote-tunnel-url')!, {
      target: { value: 'https://music.example.com' },
    });
    await act(async () => {
      fireEvent.click(view.container.querySelector('#remote-tunnel-check')!);
    });
    const post = calls.find((c) => c.method === 'POST');
    expect(post?.body).toEqual({ url: 'https://music.example.com' });
    expect(view.getByText('It answered as this server.')).toBeTruthy();
    expect(view.getByText(/Working: https:\/\/music.example.com/)).toBeTruthy();
  });

  it('a lookalike is not saved and says why', async () => {
    tunnelAnswer = {
      ok: false,
      code: 'other_server',
      words: 'https://music.example.com leads to a different SoulSync.',
    };
    const view = await tunnelGuide();
    fireEvent.change(view.container.querySelector('#remote-tunnel-url')!, {
      target: { value: 'https://music.example.com' },
    });
    await act(async () => {
      fireEvent.click(view.container.querySelector('#remote-tunnel-check')!);
    });
    expect(view.getByText('Not saved.')).toBeTruthy();
    expect(view.getByText(/different SoulSync/)).toBeTruthy();
    expect(view.queryByText(/Working:/)).toBeNull();
  });
});
