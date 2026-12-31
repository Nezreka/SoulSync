import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Plugin, Plugins, Seen } from './api';

import { nav } from '../../nav';
import { startWith } from './install-sheet';
import { pluginLine, PluginsTab } from './plugins-tab';

vi.mock('../people/data', () => ({ useViewer: () => ({ admin: true }) }));
const confirmIdentity = vi.fn(async () => true);
vi.mock('@/platform/step-up', () => ({ confirmIdentity: () => confirmIdentity() }));

const PLUGIN: Plugin = {
  id: 'owl',
  name: 'Night Owl',
  version: '1.0.0',
  description: 'What you play at night',
  author: 'June',
  homepage: '',
  source: 'june/owl',
  newer: null,
  is_on: true,
  running: false,
  error: null,
  installed_at: 1,
  every: null,
  ran_at: null,
  wants: [{ what: 'can:sections', text: 'Show rows in the player', allowed: true }],
  settings: true,
  test: false,
};
const SEEN: Seen = {
  look: 'look1',
  manifest: { ...PLUGIN, version: '2.0.0' },
  source: 'june/owl',
  ref: 'v2.0.0',
  files: 2,
  bytes: 2048,
  wants: [
    { what: 'can:sections', text: 'Show rows in the player' },
    { what: 'asks:plays', text: 'See what people play' },
  ],
  installed: null,
  older: false,
  other_source: false,
  allowed: [],
  had: [],
};

let state: Plugins;
let calls: { path: string; method: string; body: unknown }[];
let answers: Record<string, unknown>;

beforeEach(() => {
  state = {
    safe_mode: false,
    safe_mode_forced: false,
    needs_pin: false,
    dev_key_until: null,
    plugins: [PLUGIN],
    ready: [],
  };
  calls = [];
  answers = { 'GET /api/plugins/owl/settings': { fields: [] } };
  confirmIdentity.mockClear();
  confirmIdentity.mockResolvedValue(true);
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = String(url).replace(/^https?:\/\/[^/]+/, '');
      const method = init?.method ?? 'GET';
      calls.push({
        path,
        method,
        body: typeof init?.body === 'string' ? JSON.parse(init.body) : init?.body,
      });
      const body = answers[`${method} ${path}`] ?? (path === '/api/plugins' ? state : {});
      return new Response(JSON.stringify({ success: true, ...(body as object) }), {
        headers: { 'Content-Type': 'application/json' },
      });
    }),
  );
  act(() => nav.go('plugins'));
});

const page = async () => {
  render(<PluginsTab part="page" opened={1} active store={null as never} />);
  await waitFor(() => expect(calls.some((c) => c.path === '/api/plugins')).toBe(true));
};
const sent = (method: string, path: string) =>
  calls.find((c) => c.method === method && c.path === path);

describe('Settings > Plugins', () => {
  it('shows what a plugin wants first, and sends what was allowed', async () => {
    answers['POST /api/plugins/look'] = SEEN;
    answers['POST /api/plugins/install'] = { plugin: PLUGIN };
    await page();
    fireEvent.change(screen.getByLabelText('GitHub address of a plugin'), {
      target: { value: ' june/owl ' },
    });
    fireEvent.click(screen.getByText('Look at it'));
    const sheet = await screen.findByRole('dialog', { name: 'Night Owl' });
    expect(sent('POST', '/api/plugins/look')?.body).toEqual({ source: 'june/owl' });
    expect(sent('POST', '/api/plugins/install')).toBeUndefined();
    fireEvent.click(within(sheet).getByLabelText('See what people play'));
    fireEvent.click(within(sheet).getByText('Add it'));
    await waitFor(() =>
      expect(sent('POST', '/api/plugins/install')?.body).toEqual({
        look: 'look1',
        allow: ['can:sections'],
      }),
    );
    expect(confirmIdentity).toHaveBeenCalled();
  });

  it('one that comes with SoulSync goes in without a PIN', async () => {
    state.needs_pin = true;
    state.plugins = [];
    state.ready = [
      {
        id: 'lights',
        name: 'Lights',
        description: 'Dims them',
        source: 'soulsync:lights',
        wants: [],
      },
    ];
    answers['POST /api/plugins/look'] = { ...SEEN, source: 'soulsync:lights' };
    await page();
    fireEvent.click(await screen.findByLabelText('Add Lights'));
    const sheet = await screen.findByRole('dialog', { name: 'Night Owl' });
    expect(sent('POST', '/api/plugins/look')?.body).toEqual({ source: 'soulsync:lights' });
    expect(within(sheet).getByText(/comes with SoulSync/)).toBeTruthy();
    expect(within(sheet).queryByText('Read its code')).toBeNull();
    expect(within(sheet).queryByText(/when you trust who made it/)).toBeNull();
  });

  it('tries one with what is typed, and says what came of it', async () => {
    const fields = [
      { key: 'address', type: 'text', label: 'Address', value: '' },
      { key: 'who', type: 'tags', label: 'Players', value: ['Den'] },
    ];
    state.plugins = [{ ...PLUGIN, test: true }];
    answers['GET /api/plugins/owl/settings'] = { fields };
    answers['PUT /api/plugins/owl/settings'] = { fields };
    answers['POST /api/plugins/owl/test'] = { message: 'It took the test' };
    await page();
    fireEvent.click(await screen.findByText('Open'));
    const sheet = within(await screen.findByRole('dialog', { name: 'Night Owl' }));
    const who = await sheet.findByLabelText('Players');
    expect(who).toHaveValue('Den');
    fireEvent.change(who, { target: { value: 'Den\nKitchen' } });
    fireEvent.click(sheet.getByText('Test'));
    expect(await sheet.findByText('It took the test')).toBeTruthy();
    expect(sent('PUT', '/api/plugins/owl/settings')?.body).toEqual({
      settings: { who: ['Den', 'Kitchen'] },
    });
  });

  it('installs nothing when they cancel who they are', async () => {
    confirmIdentity.mockResolvedValue(false);
    answers['POST /api/plugins/look'] = SEEN;
    await page();
    fireEvent.change(screen.getByLabelText('GitHub address of a plugin'), {
      target: { value: 'june/owl' },
    });
    fireEvent.click(screen.getByText('Look at it'));
    fireEvent.click(await screen.findByText('Add it'));
    await waitFor(() => expect(confirmIdentity).toHaveBeenCalled());
    expect(sent('POST', '/api/plugins/install')).toBeUndefined();
  });

  it('an update keeps what was allowed, what is new starts off', () => {
    expect(startWith(SEEN)).toEqual(['can:sections', 'asks:plays']);
    const update = {
      ...SEEN,
      installed: '1.0.0',
      allowed: ['can:sections'],
      had: ['can:sections'],
    };
    expect(startWith(update)).toEqual(['can:sections']);
    // somebody else's plugin with the same name starts like a first one
    expect(startWith({ ...update, other_source: true })).toHaveLength(2);
  });

  it('a file goes up as it is', async () => {
    answers['POST /api/plugins/look'] = SEEN;
    await page();
    fireEvent.change(screen.getByTestId('plugin-file'), {
      target: { files: [new File(['zip'], 'owl.zip')] },
    });
    await screen.findByRole('dialog', { name: 'Night Owl' });
    const form = sent('POST', '/api/plugins/look')?.body;
    expect(form instanceof FormData && form.get('file')).toBeInstanceOf(File);
  });

  it('asks for a PIN before anything can be added', async () => {
    state.needs_pin = true;
    await page();
    expect(await screen.findByText(/Give your profile a PIN or a password first/)).toBeTruthy();
    expect(screen.getByText('From a file').closest('button')).toBeDisabled();
    expect(screen.getByLabelText('GitHub address of a plugin')).toBeDisabled();
    expect(screen.getByText('Make a key for an AI assistant').closest('button')).toBeDisabled();
  });

  it('switches one off, and all of them', async () => {
    await page();
    fireEvent.click(await screen.findByLabelText('Use Night Owl'));
    await waitFor(() => expect(sent('PUT', '/api/plugins/owl/on')?.body).toEqual({ on: false }));
    fireEvent.click(screen.getByLabelText('Safe mode'));
    await waitFor(() => expect(sent('PUT', '/api/plugins/safe-mode')?.body).toEqual({ on: true }));
  });

  it('saves only what was changed, and never shows a secret', async () => {
    const fields = [
      { key: 'token', type: 'secret', label: 'Token', is_set: true },
      { key: 'size', type: 'number', label: 'Size', value: 5 },
    ];
    answers['GET /api/plugins/owl/settings'] = { fields };
    answers['PUT /api/plugins/owl/settings'] = { fields };
    answers['GET /api/plugins/owl/log'] = { lines: [{ at: 1, level: 'info', text: 'hello' }] };
    await page();
    fireEvent.click(await screen.findByText('Open'));
    const sheet = await screen.findByRole('dialog', { name: 'Night Owl' });
    expect((await within(sheet).findByLabelText('Token')) as HTMLInputElement).toHaveValue('');
    expect(within(sheet).getByText(/hello/)).toBeTruthy();
    fireEvent.change(within(sheet).getByLabelText('Size'), { target: { value: '9' } });
    fireEvent.click(within(sheet).getByText('Save'));
    await waitFor(() =>
      expect(sent('PUT', '/api/plugins/owl/settings')?.body).toEqual({ settings: { size: '9' } }),
    );
  });

  it('deletes after a question', async () => {
    const ask = vi.fn(async () => true);
    vi.stubGlobal('showConfirmDialog', ask);
    await page();
    fireEvent.click(await screen.findByText('Open'));
    fireEvent.click(await screen.findByText('Delete the plugin'));
    await waitFor(() => expect(sent('DELETE', '/api/plugins/owl')).toBeTruthy());
    expect(ask).toHaveBeenCalled();
  });

  it('shows the key for an assistant once', async () => {
    answers['POST /api/plugins/dev-key'] = { key: 'sk_plugin_x', until: 1 };
    await page();
    fireEvent.click(await screen.findByText('Make a key for an AI assistant'));
    expect(await screen.findByText('sk_plugin_x')).toBeTruthy();
    expect(screen.getByText(/\/mcp$/)).toBeTruthy();
  });

  it('says how a plugin is doing in one line', () => {
    expect(pluginLine(PLUGIN, false)).toBe('On.');
    expect(pluginLine(PLUGIN, true)).toBe('Off while safe mode is on.');
    expect(pluginLine({ ...PLUGIN, every: '1h' }, false)).toContain('every hour');
    expect(pluginLine({ ...PLUGIN, is_on: false, error: 'It crashed' }, false)).toBe(
      'Switched off. It crashed',
    );
    expect(
      pluginLine({ ...PLUGIN, wants: [{ ...PLUGIN.wants[0], allowed: false }] }, false),
    ).toContain('1 of the things it asks for is not allowed');
  });
});
