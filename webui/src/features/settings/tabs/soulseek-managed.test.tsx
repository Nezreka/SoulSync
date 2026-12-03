/**
 * The Soulseek sheet's "who runs slskd" choice (soulseek-managed.tsx): "I
 * run slskd myself" is the sheet as it always was; "Let SoulSync run it"
 * asks for the Soulseek login, then shows what the slskd SoulSync runs is
 * doing, its controls, the login, sharing and the rest.
 */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createSettingsStore, type SettingsStore } from '../settings-store';
import { REDACTED_SECRET_SENTINEL } from './parts';
import { type ManagedStatus, networkWords, programWords, SlskdRunChoice } from './soulseek-managed';
import { createSourcesModel, type SourcesModel } from './sources-model';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;

let store: SettingsStore;
let model: SourcesModel;
let calls: Array<{ url: string; method: string; body: unknown }>;
let routes: Record<string, (body: unknown) => { status?: number; body: unknown }>;

export function running(over: Partial<ManagedStatus> = {}): ManagedStatus {
  return {
    enabled: true,
    state: 'running',
    detail: 'slskd 0.26.2',
    error: '',
    version: '0.26.2',
    installed: true,
    verified: 'sha256 of the zip matched the sha256 github publishes for this release asset',
    sha256: 'ffe186ecbedce15bf19b6a690c6213c669f34acc793ef53aa92390a5cd9c48f0',
    pid: 1234,
    uptime: 60,
    restarts: 0,
    retry_in: null,
    install_progress: null,
    network: {
      connected: true,
      logged_in: true,
      state: 'Connected, LoggedIn',
      why: '',
      why_code: '',
    },
    update: { latest: '0.26.2', checked_at: 1796321195, result: 'up to date', waiting: false },
    auto_update: true,
    http_port: 38953,
    listen_port: 50300,
    expose_web: false,
    username: 'me',
    has_password: true,
    url: 'http://127.0.0.1:38953',
    folder: '/app/data/slskd',
    downloads: '/app/downloads',
    shares: [],
    ...over,
  };
}

beforeEach(() => {
  store = createSettingsStore({ post: () => Promise.resolve({ success: true }), delay: 0 });
  model = createSourcesModel({ store, autoTestDelay: 0 });
  calls = [];
  routes = {};
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ url, method, body });
      const key = `${method} ${url.split('?')[0]}`;
      const answer = routes[key]?.(body) ?? { body: { success: true, status: running() } };
      return Promise.resolve({
        ok: (answer.status ?? 200) < 400,
        status: answer.status ?? 200,
        json: () => Promise.resolve(answer.body),
      } as unknown as Response);
    }),
  );
  shell.showToast = vi.fn();
  shell.showConfirmDialog = vi.fn(() => Promise.resolve(true));
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete shell.showToast;
  delete shell.showConfirmDialog;
});

function draw(mode: 'self' | 'managed', settings: Record<string, unknown> = {}) {
  store.hydrate({
    soulseek: { run_mode: mode, slskd_url: 'http://192.168.1.5:5030', ...settings },
  });
  act(() => model.openModal('soulseek'));
  return render(
    <SlskdRunChoice
      store={store}
      model={model}
      mode={mode}
      own={<input id="soulseek-url" defaultValue="http://192.168.1.5:5030" />}
    />,
  );
}

describe('who runs slskd', () => {
  it('is "I run slskd myself" by default, the sheet as it was, and asks nothing', async () => {
    draw('self');
    expect(screen.getByRole('radio', { name: 'I run slskd myself' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    expect(document.getElementById('soulseek-url')).not.toBeNull();
    expect(document.getElementById('soulseek-managed-setup')).toBeNull();
    await act(async () => {});
    expect(calls.filter((c) => c.url.startsWith('/api/soulseek/managed'))).toEqual([]);
  });

  it('asks for the Soulseek login, then sets it up', async () => {
    draw('self');
    fireEvent.click(screen.getByRole('radio', { name: 'Let SoulSync run it' }));
    expect(document.getElementById('soulseek-url')).toBeNull();
    const go = document.getElementById('soulseek-managed-start') as HTMLButtonElement;
    expect(go).toBeDisabled();
    fireEvent.change(document.getElementById('soulseek-managed-username')!, {
      target: { value: 'me' },
    });
    fireEvent.change(document.getElementById('soulseek-managed-password')!, {
      target: { value: 'hunter2' },
    });
    routes['POST /api/soulseek/managed/setup'] = () => ({
      body: {
        success: true,
        status: running({
          state: 'installing',
          detail: 'downloading slskd 0.26.2',
          install_progress: { bytes: 25, total: 100 },
        }),
      },
    });
    await act(async () => fireEvent.click(go));
    expect(calls.find((c) => c.url === '/api/soulseek/managed/setup')?.body).toEqual({
      username: 'me',
      password: 'hunter2',
    });
    const soulseek = store.getState().settings.soulseek!;
    expect(soulseek.run_mode).toBe('managed');
    expect(soulseek.slskd_url).toBe('http://127.0.0.1:38953');
    expect(soulseek.api_key).toBe(REDACTED_SECRET_SENTINEL);
  });

  it('says what went wrong with the login', async () => {
    draw('self');
    fireEvent.click(screen.getByRole('radio', { name: 'Let SoulSync run it' }));
    fireEvent.change(document.getElementById('soulseek-managed-username')!, {
      target: { value: 'me' },
    });
    fireEvent.change(document.getElementById('soulseek-managed-password')!, {
      target: { value: 'x' },
    });
    routes['POST /api/soulseek/managed/setup'] = () => ({
      status: 400,
      body: { success: false, error: 'type your Soulseek password' },
    });
    await act(async () => fireEvent.click(document.getElementById('soulseek-managed-start')!));
    expect(document.getElementById('soulseek-managed-setup-error')).toHaveTextContent(
      'type your Soulseek password',
    );
    expect(store.getState().settings.soulseek!.run_mode).toBe('self');
  });

  it('Cancel goes back to the sheet as it was', () => {
    draw('self');
    fireEvent.click(screen.getByRole('radio', { name: 'Let SoulSync run it' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(document.getElementById('soulseek-url')).not.toBeNull();
  });

  it('switching back asks first and gives the own slskd back', async () => {
    draw('managed');
    await screen.findByText('Running, version 0.26.2');
    routes['POST /api/soulseek/managed/disable'] = () => ({
      body: {
        success: true,
        status: running({ enabled: false, state: 'off' }),
        connection: { slskd_url: 'http://192.168.1.5:5030', api_key_set: true },
      },
    });
    await act(async () =>
      fireEvent.click(screen.getByRole('radio', { name: 'I run slskd myself' })),
    );
    expect(shell.showConfirmDialog).toHaveBeenCalled();
    expect(calls.some((c) => c.url === '/api/soulseek/managed/disable')).toBe(true);
    const soulseek = store.getState().settings.soulseek!;
    expect(soulseek.run_mode).toBe('self');
    expect(soulseek.slskd_url).toBe('http://192.168.1.5:5030');
    expect(soulseek.api_key).toBe(REDACTED_SECRET_SENTINEL);
    expect(document.getElementById('soulseek-url')).not.toBeNull();
  });

  it('a no to the question changes nothing', async () => {
    shell.showConfirmDialog = vi.fn(() => Promise.resolve(false));
    draw('managed');
    await screen.findByText('Running, version 0.26.2');
    await act(async () =>
      fireEvent.click(screen.getByRole('radio', { name: 'I run slskd myself' })),
    );
    expect(calls.some((c) => c.url === '/api/soulseek/managed/disable')).toBe(false);
    expect(document.getElementById('soulseek-managed')).not.toBeNull();
  });
});

describe('the slskd SoulSync runs', () => {
  it('shows running, the version and the network, with Restart and Stop', async () => {
    draw('managed');
    expect(await screen.findByText('Running, version 0.26.2')).toBeInTheDocument();
    expect(screen.getByText('Connected as me')).toBeInTheDocument();
    await act(async () => fireEvent.click(document.getElementById('soulseek-managed-stop')!));
    expect(calls.some((c) => c.url === '/api/soulseek/managed/stop' && c.method === 'POST')).toBe(
      true,
    );
  });

  it('stopped shows Start', async () => {
    routes['GET /api/soulseek/managed'] = () => ({
      body: { success: true, status: running({ state: 'stopped', pid: null }) },
    });
    draw('managed');
    expect(await screen.findByText('Stopped')).toBeInTheDocument();
    await act(async () => fireEvent.click(document.getElementById('soulseek-managed-run')!));
    expect(calls.some((c) => c.url === '/api/soulseek/managed/start')).toBe(true);
  });

  it('a failure says its reason in full under the status', async () => {
    routes['GET /api/soulseek/managed'] = () => ({
      body: {
        success: true,
        status: running({
          state: 'error',
          pid: null,
          detail: 'another slskd is already running on this machine',
          network: {
            connected: false,
            logged_in: false,
            state: '',
            why: '',
            why_code: 'another_slskd',
          },
        }),
      },
    });
    draw('managed');
    expect(await screen.findByText('Stopped with an error')).toBeInTheDocument();
    expect(document.getElementById('soulseek-managed-error')).toHaveTextContent(
      'another slskd is already running on this machine',
    );
    expect(screen.getByText(/slskd runs only one copy per machine/)).toBeInTheDocument();
  });

  it('says why it is not on the network', async () => {
    routes['GET /api/soulseek/managed'] = () => ({
      body: {
        success: true,
        status: running({
          network: {
            connected: true,
            logged_in: false,
            state: 'Disconnected',
            why: 'Soulseek turned down the username or password',
            why_code: 'bad_login',
          },
        }),
      },
    });
    draw('managed');
    expect(
      await screen.findByText('Not connected: Soulseek turned down the username or password'),
    ).toBeInTheDocument();
  });

  it('sends a new login and never shows the saved password', async () => {
    draw('managed');
    await screen.findByText('Running, version 0.26.2');
    const pw = document.getElementById('soulseek-managed-account-password') as HTMLInputElement;
    expect(pw.value).not.toContain('hunter');
    expect(document.getElementById('soulseek-managed-account-save')).toBeNull();
    fireEvent.change(document.getElementById('soulseek-managed-account-username')!, {
      target: { value: 'me2' },
    });
    await act(async () =>
      fireEvent.click(document.getElementById('soulseek-managed-account-save')!),
    );
    expect(calls.find((c) => c.url === '/api/soulseek/managed/account')?.body).toEqual({
      username: 'me2',
      password: REDACTED_SECRET_SENTINEL,
    });
  });

  it('shares nothing at first, shows a folder size before sharing it', async () => {
    let saved: Array<Record<string, unknown>> = [];
    routes['GET /api/soulseek/managed/shares'] = () => ({ body: { success: true, shares: saved } });
    routes['POST /api/soulseek/managed/folder-size'] = () => ({
      body: {
        success: true,
        path: '/music/Shared',
        bytes: 5 * 1024 ** 3,
        files: 812,
        complete: true,
      },
    });
    routes['POST /api/soulseek/managed/shares'] = (body) => {
      saved = [
        { path: '/music/Shared', bytes: 5 * 1024 ** 3, files: 812, complete: true, exists: true },
      ];
      return {
        body: {
          success: true,
          status: running({ shares: (body as { paths: string[] }).paths }),
          shares: [
            {
              path: '/music/Shared',
              bytes: 5 * 1024 ** 3,
              files: 812,
              complete: true,
              exists: true,
            },
          ],
        },
      };
    };
    draw('managed');
    await screen.findByText('Running, version 0.26.2');
    expect(screen.getByText('Nothing shared')).toBeInTheDocument();
    fireEvent.change(document.getElementById('soulseek-managed-share-path')!, {
      target: { value: '/music/Shared' },
    });
    await act(async () =>
      fireEvent.click(document.getElementById('soulseek-managed-share-check')!),
    );
    expect(document.getElementById('soulseek-managed-share-size')).toHaveTextContent(
      '5.00 GB in 812 files',
    );
    expect(calls.some((c) => c.url === '/api/soulseek/managed/shares' && c.method === 'POST')).toBe(
      false,
    );
    await act(async () => fireEvent.click(document.getElementById('soulseek-managed-share-add')!));
    expect(
      calls.find((c) => c.url === '/api/soulseek/managed/shares' && c.method === 'POST')?.body,
    ).toEqual({ paths: ['/music/Shared'] });
    await waitFor(() => expect(document.getElementById('soulseek-managed-shares')).not.toBeNull());
    const list = document.getElementById('soulseek-managed-shares')!;
    expect(within(list).getByText('/music/Shared')).toBeInTheDocument();
  });

  it('a folder that cannot be shared says why', async () => {
    routes['POST /api/soulseek/managed/folder-size'] = () => ({
      status: 400,
      body: { success: false, error: "/app/data holds SoulSync's own data, it can't be shared" },
    });
    draw('managed');
    await screen.findByText('Running, version 0.26.2');
    fireEvent.change(document.getElementById('soulseek-managed-share-path')!, {
      target: { value: '/app/data' },
    });
    await act(async () =>
      fireEvent.click(document.getElementById('soulseek-managed-share-check')!),
    );
    expect(document.getElementById('soulseek-managed-share-error')).toHaveTextContent('own data');
    expect(document.getElementById('soulseek-managed-share-add')).toBeNull();
  });

  it('shows the log on asking', async () => {
    routes['GET /api/soulseek/managed/log'] = () => ({
      body: { success: true, lines: ['[INF] started', '[INF] password [hidden]'] },
    });
    draw('managed');
    await screen.findByText('Running, version 0.26.2');
    fireEvent.click(screen.getByText(/More options/));
    await act(async () => fireEvent.click(document.getElementById('soulseek-managed-log-toggle')!));
    await waitFor(() =>
      expect(document.getElementById('soulseek-managed-log')).toHaveTextContent('[hidden]'),
    );
  });

  it('polls only while its sheet is open', async () => {
    draw('managed');
    await screen.findByText('Running, version 0.26.2');
    act(() => model.closeModal());
    const before = calls.length;
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });
    expect(calls.length).toBe(before);
  });
});

describe('the words', () => {
  it('say each state', () => {
    expect(programWords(running()).tone).toBe('ok');
    expect(
      programWords(
        running({
          state: 'installing',
          detail: 'downloading slskd 0.26.2',
          install_progress: { bytes: 50, total: 100 },
        }),
      ).text,
    ).toBe('Setting up: downloading slskd 0.26.2 (50%)');
    expect(programWords(running({ state: 'error', detail: 'slskd stopped on its own' })).tone).toBe(
      'bad',
    );
    expect(networkWords(running({ state: 'stopped' })).tone).toBe('idle');
    expect(
      networkWords(
        running({
          network: { connected: false, logged_in: false, state: '', why: '', why_code: '' },
        }),
      ).text,
    ).toBe('Connecting to Soulseek');
  });
});
