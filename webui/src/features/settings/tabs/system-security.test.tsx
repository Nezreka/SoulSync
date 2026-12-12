/**
 * System > Security (settings-bic phase 6, on the parts): the cards and the
 * open-door note, the PIN, password and recovery flows against their endpoints, the
 * locks that keep anyone from shutting themselves out, the OIDC block, and
 * every security.* key it saves.
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createSettingsStore, type SettingsPayload, type SettingsStore } from '../settings-store';
import { badOrigins, pinError, SecurityView } from './system-security';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;

let store: SettingsStore;
let posted: SettingsPayload[];
let calls: Array<{ url: string; method: string; body?: unknown }>;
let admin: Record<string, unknown>;
let others: Array<Record<string, unknown>>;

beforeEach(() => {
  const sink: SettingsPayload[] = [];
  posted = sink;
  store = createSettingsStore({
    post: (body) => {
      sink.push(structuredClone(body));
      return Promise.resolve({ success: true });
    },
    delay: 0,
  });
  calls = [];
  admin = { is_admin: true, has_pin: false, has_password: false, has_recovery: false };
  others = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      calls.push({ url, method, body });
      let data: unknown = { success: true };
      if (url === '/api/profiles')
        data = { profiles: [{ id: 2, is_admin: false }, admin, ...others] };
      else if (url === '/api/auth/oidc/available')
        data = { callback_url: 'http://example.test/api/auth/oidc/callback' };
      return Promise.resolve({ ok: true, json: () => Promise.resolve(data) } as Response);
    }),
  );
  shell.showToast = vi.fn();
  shell.initOidcAdminStatus = vi.fn();
  shell.refreshOidcOnlySettingsStatus = vi.fn(() => Promise.resolve());
});

afterEach(async () => {
  await act(() => store.flush());
  vi.unstubAllGlobals();
  vi.useRealTimers();
  for (const k of [
    'showToast',
    'initOidcAdminStatus',
    'refreshOidcOnlySettingsStatus',
    'showConfirmDialog',
  ])
    delete shell[k];
});

const section = () => render(<SecurityView store={store} />);
const el = (id: string) => document.getElementById(id) as HTMLInputElement;
function saved(): SettingsPayload {
  const merged: SettingsPayload = {};
  for (const body of posted)
    for (const [k, v] of Object.entries(body)) merged[k] = { ...merged[k], ...v };
  return merged;
}
async function loaded(settings: SettingsPayload = { security: {} }) {
  act(() => store.hydrate(settings));
  await waitFor(() => expect(calls.some((c) => c.url === '/api/profiles')).toBe(true));
  await act(() => Promise.resolve());
}

describe('the cards', () => {
  it('five cards, every control in its own, named without a colon, no emoji or step numbers', () => {
    const { container } = section();
    const cards = [...container.querySelectorAll<HTMLElement>('[data-card]')];
    expect(cards.map((c) => c.dataset.card)).toEqual([
      'Lock with a PIN',
      'Sign-in',
      'Reverse proxy',
      "Confirm it's you",
      'Server identity',
    ]);
    const home: Record<string, string[]> = {
      'Lock with a PIN': ['security-require-pin', 'security-new-pin', 'security-confirm-pin'],
      'Sign-in': [
        'security-login-password',
        'security-recovery-question',
        'security-require-login',
        'security-session-days',
        'security-plex-signin',
        'security-plex-signin-auto-create',
        'security-oidc-signin',
        'security-oidc-issuer',
        'security-oidc-client-secret',
        'security-oidc-scopes',
        'security-oidc-public-client',
        'security-oidc-admin-groups-enabled',
        'security-oidc-logout-at-provider',
        'security-oidc-only',
        'security-signup-template-open',
      ],
      'Reverse proxy': [
        'security-trust-proxy',
        'security-auth-proxy-header',
        'security-auth-proxy-auto-create',
        'security-auth-proxy-logout-url',
        'security-cors-origins',
      ],
      "Confirm it's you": ['security-step-up-minutes'],
      'Server identity': ['security-server-fingerprint'],
    };
    for (const card of cards)
      for (const id of home[card.dataset.card!]) expect(card.contains(el(id)), id).toBe(true);
    for (const label of container.querySelectorAll('label, h4'))
      expect(label.textContent ?? '').not.toMatch(/:\s*$|—|Step \d|🔑|👤|🌐/);
    expect(container.querySelector('.form-group, .security-subgroup')).toBeNull();
    // the rare OIDC fields wait behind More options
    expect(el('security-oidc-scopes').closest('[data-more-body]')).not.toBeNull();
    expect(el('security-oidc-issuer').closest('[data-more-body]')).toBeNull();
    // the shell draws its two boxes once they are on the page
    expect(shell.initOidcAdminStatus).toHaveBeenCalledOnce();
    expect(shell.refreshOidcOnlySettingsStatus).toHaveBeenCalledOnce();
  });

  it('with no PIN and no sign-in, the page says anyone can get in, above the locks', async () => {
    section();
    await loaded({ security: {} });
    await waitFor(() =>
      expect(document.getElementById('security-open-note')!.textContent).toContain(
        'Anyone who can reach SoulSync can use it: there is no PIN and no sign-in.',
      ),
    );
  });
});

describe('the rules', () => {
  it('checks a PIN and the WebSocket origins as the page did', () => {
    expect(pinError('12a4')).toBe('Use digits only');
    expect(pinError('123')).toBe('Use at least 4 digits');
    expect(pinError('1'.repeat(21))).toBe('Use 20 digits at most');
    expect(pinError('1234')).toBe('');
    expect(
      badOrigins('https://a.example\n*, http://b.example:8888, a.example/, https://c/x'),
    ).toEqual(['a.example/', 'https://c/x']);
  });
});

describe('the PIN', () => {
  it('with none set: the lock is off and locked, and asking for it opens the setup', async () => {
    section();
    await loaded({ security: { require_pin_on_launch: true } });
    expect(el('security-require-pin').checked).toBe(false);
    expect(el('security-require-pin').disabled).toBe(true);
    expect(el('security-pin-setup').hidden).toBe(false);
    expect(el('security-change-pin-section').hidden).toBe(true);
  });

  it('a PIN saves through its endpoint, then the lock can be turned on and saves at once', async () => {
    section();
    await loaded();
    fireEvent.change(el('security-new-pin'), { target: { value: '1234' } });
    fireEvent.change(el('security-confirm-pin'), { target: { value: '1235' } });
    fireEvent.click(el('security-save-pin-btn'));
    expect(el('security-pin-msg').textContent).toBe('PINs do not match');
    fireEvent.change(el('security-confirm-pin'), { target: { value: '1234' } });
    fireEvent.click(el('security-save-pin-btn'));
    await waitFor(() =>
      expect(el('security-pin-msg').textContent).toBe(
        'PIN saved! You can now enable the lock screen.',
      ),
    );
    expect(calls.find((c) => c.url === '/api/profiles/1/set-pin')?.body).toEqual({ pin: '1234' });
    expect(el('security-pin-setup').hidden).toBe(true);
    expect(el('security-change-pin-section').hidden).toBe(false);
    expect(el('security-new-pin').value).toBe('');
    expect(el('security-require-pin').disabled).toBe(false);
    fireEvent.click(el('security-require-pin'));
    await waitFor(() => expect(saved().security).toEqual({ require_pin_on_launch: true }));
  });

  it('while a PIN is being changed, the lock waits for it', async () => {
    admin.has_pin = true;
    section();
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: 'Change PIN' }));
    expect(el('security-pin-setup').hidden).toBe(false);
    fireEvent.click(el('security-require-pin'));
    expect(el('security-require-pin').checked).toBe(false);
    expect(posted).toEqual([]);
  });
});

describe('user accounts', () => {
  it('Require login stays locked until the admin has a password', async () => {
    section();
    await loaded({ security: { require_login: true } });
    expect(el('security-require-login').disabled).toBe(true);
    expect(el('security-require-login').checked).toBe(false);
    expect(el('security-login-toggle-wrap').className).toMatch(/rowOff/);
    expect(el('security-require-login-help').textContent).toBe(
      'Set the admin password above first, then you can turn this on.',
    );
    fireEvent.change(el('security-login-password'), { target: { value: 'abc' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }));
    expect(el('security-login-password-msg').textContent).toBe(
      'Password must be at least 6 characters',
    );
    fireEvent.change(el('security-login-password'), { target: { value: 'secret1' } });
    fireEvent.change(el('security-login-password-confirm'), { target: { value: 'secret1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save password' }));
    await waitFor(() => expect(el('security-require-login').disabled).toBe(false));
    expect(calls.find((c) => c.url === '/api/profiles/1/set-password')?.body).toEqual({
      password: 'secret1',
    });
    expect(el('security-login-password-status').hidden).toBe(false);
    expect(el('security-login-password').placeholder).toBe('New password');
    expect(el('security-login-toggle-wrap').className).not.toMatch(/rowOff/);
    // the saved setting shows again now the lock is open
    expect(el('security-require-login').checked).toBe(true);
  });

  it('the saved recovery question shows, a custom one in its box; a new one saves', async () => {
    admin.has_recovery = true;
    admin.recovery_question = 'Who was my first boss?';
    section();
    await loaded();
    await waitFor(() => expect(el('security-recovery-question').value).toBe('__custom__'));
    expect(el('security-recovery-custom').value).toBe('Who was my first boss?');
    expect(el('security-recovery-custom').parentElement!.parentElement!.hidden).toBe(false);
    expect(el('security-recovery-status').textContent).toBe(
      'Saved: “Who was my first boss?”. Answer a new one below to change it.',
    );
    fireEvent.change(el('security-recovery-question'), {
      target: { value: 'What city were you born in?' },
    });
    expect(el('security-recovery-custom').parentElement!.parentElement!.hidden).toBe(true);
    const save = screen.getByRole('button', { name: 'Save recovery question' });
    fireEvent.click(save);
    expect(el('security-recovery-msg').textContent).toBe('Enter an answer');
    fireEvent.change(el('security-recovery-answer'), { target: { value: 'Leeds' } });
    fireEvent.click(save);
    await waitFor(() =>
      expect(el('security-recovery-status').textContent).toBe(
        'Saved: “What city were you born in?”. Answer a new one below to change it.',
      ),
    );
    expect(calls.find((c) => c.url === '/api/profiles/1/set-recovery')?.body).toEqual({
      question: 'What city were you born in?',
      answer: 'Leeds',
    });
  });
});

describe('OIDC and the rest', () => {
  it('the provider block follows the switch; the callback is the one the server sends', async () => {
    section();
    expect(el('security-oidc-provider').hidden).toBe(false);
    await loaded({ security: { oidc_client_secret: '__redacted_unchanged__' } });
    expect(el('security-oidc-provider').hidden).toBe(true);
    await waitFor(() =>
      expect(el('security-oidc-callback-url').textContent).toBe(
        'http://example.test/api/auth/oidc/callback',
      ),
    );
    // jsdom's page is http too: no warning
    expect(el('security-oidc-callback-warn').hidden).toBe(true);
    fireEvent.click(el('security-oidc-signin'));
    expect(el('security-oidc-provider').hidden).toBe(false);
    // the shell owns the admin box's contents
    expect(el('security-oidc-admin').querySelector('button')!.textContent).toBe(
      'Connect my admin account',
    );
    // what the shell draws there stays through React's next renders
    el('security-oidc-admin').innerHTML = '<span>drawn by the shell</span>';
    el('security-oidc-only-status').innerHTML = '<p>status</p>';
    fireEvent.click(el('security-oidc-signin'));
    act(() => store.set('security', 'plex_signin', true));
    expect(el('security-oidc-admin').textContent).toBe('drawn by the shell');
    expect(el('security-oidc-only-status').textContent).toBe('status');
  });

  it('each field saves its security key, text trimmed and the secret as typed', async () => {
    section();
    await loaded({
      security: { oidc_signin: true, oidc_client_secret: '__redacted_unchanged__' },
    });
    fireEvent.change(el('security-oidc-issuer'), { target: { value: ' https://id.example ' } });
    fireEvent.change(el('security-oidc-client-secret'), { target: { value: ' s3 ' } });
    fireEvent.click(el('security-oidc-signin-auto-create'));
    fireEvent.click(el('security-plex-signin'));
    fireEvent.click(el('security-trust-proxy'));
    fireEvent.change(el('security-auth-proxy-header'), { target: { value: ' Remote-User ' } });
    fireEvent.change(el('security-auth-proxy-trusted'), {
      target: { value: ' 172.18.0.2\n10.0.0.0/8 ' },
    });
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved().security).toEqual({
      oidc_issuer: 'https://id.example',
      oidc_client_secret: ' s3 ',
      oidc_signin_auto_create: false,
      plex_signin: true,
      trust_reverse_proxy: true,
      auth_proxy_header: 'Remote-User',
      auth_proxy_trusted: '172.18.0.2\n10.0.0.0/8',
    });
  });

  it('a proxy header with no trusted address says it is being ignored', async () => {
    section();
    await loaded({ security: { auth_proxy_header: 'Remote-User' } });
    expect(document.getElementById('security-auth-proxy-untrusted')?.textContent).toMatch(
      /header is being ignored/,
    );
    fireEvent.change(el('security-auth-proxy-trusted'), { target: { value: '172.18.0.2' } });
    expect(document.getElementById('security-auth-proxy-untrusted')).toBeNull();
  });

  it('no header, no warning', async () => {
    section();
    await loaded();
    expect(document.getElementById('security-auth-proxy-untrusted')).toBeNull();
  });

  it('a malformed WebSocket origin is saved, with the warning once the typing stops', async () => {
    section();
    await loaded();
    vi.useFakeTimers();
    fireEvent.change(el('security-cors-origins'), {
      target: { value: 'https://ok.example\nbad.example/ ' },
    });
    expect(shell.showToast).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(shell.showToast).toHaveBeenCalledWith(
      expect.stringMatching(/^Allowed Origins: 1 entry looks malformed/),
      'warning',
    );
    vi.useRealTimers();
    await act(() => store.flush());
    expect(saved().security).toEqual({ cors_origins: 'https://ok.example\nbad.example/' });
  });
});

describe('the auth upgrades', () => {
  it('a public client saves its switch', async () => {
    section();
    await loaded({ security: { oidc_signin: true } });
    fireEvent.click(el('security-oidc-public-client'));
    await act(() => store.flush());
    expect(saved().security).toMatchObject({ oidc_public_client: true });
  });

  it('admin groups stay off until their own switch is on', async () => {
    section();
    await loaded({ security: { oidc_signin: true } });
    expect(el('security-oidc-admin-groups').disabled).toBe(true);
    fireEvent.click(el('security-oidc-admin-groups-enabled'));
    await waitFor(() => expect(el('security-oidc-admin-groups').disabled).toBe(false));
    await act(() => store.flush());
    expect(saved().security).toMatchObject({ oidc_admin_groups_enabled: true });
  });

  it('signing out at the provider is on until turned off', async () => {
    section();
    await loaded({ security: { oidc_signin: true } });
    expect(el('security-oidc-logout-at-provider').checked).toBe(true);
  });

  it('the proxy profile rows only show once the header is set', async () => {
    section();
    await loaded({ security: {} });
    const box = document.getElementById('security-auth-proxy-profiles')!;
    expect(box.hidden).toBe(true);
    act(() => store.hydrate({ security: { auth_proxy_header: 'Remote-User' } }));
    await waitFor(() => expect(box.hidden).toBe(false));
    expect(el('security-auth-proxy-auto-create').checked).toBe(false);
  });

  it('one confirm lasts 15 minutes by default and saves a whole number', async () => {
    section();
    await loaded({ security: {} });
    const pick = document.getElementById('security-step-up-minutes') as HTMLSelectElement;
    expect(pick.value).toBe('15');
    fireEvent.change(pick, { target: { value: '30' } });
    await act(() => store.flush());
    expect(saved().security).toMatchObject({ step_up_minutes: 30 });
  });
});

describe('stay signed in (#2538)', () => {
  it('lasts 30 days by default and saves a whole number of days', async () => {
    section();
    await loaded({ security: {} });
    const pick = document.getElementById('security-session-days') as HTMLSelectElement;
    expect(pick.value).toBe('30');
    expect([...pick.options].map((o) => o.textContent)).toContain('Until the browser closes');
    fireEvent.change(pick, { target: { value: '0' } });
    await act(() => store.flush());
    expect(saved().security).toMatchObject({ session_days: 0 });
  });

  it('shows a saved value that is not one of the choices', async () => {
    section();
    await loaded({ security: { session_days: 14 } });
    const pick = document.getElementById('security-session-days') as HTMLSelectElement;
    expect(pick.value).toBe('14');
    expect(pick.selectedOptions[0].textContent).toBe('14 days');
  });
});

describe('the guest follows sign-in', () => {
  type Ask = { title?: string; confirmText?: string };
  const answer = (yes: boolean) => {
    const asked: Ask[] = [];
    shell.showConfirmDialog = vi.fn((opts?: Ask) => {
      if (opts) asked.push(opts);
      return Promise.resolve(yes);
    });
    return asked;
  };

  it('turning sign-in on with Guest on asks first, then saves it', async () => {
    admin.has_password = true;
    others = [{ id: 9, name: 'Guest', is_guest: true, disabled: false }];
    const asked = answer(true);
    section();
    await loaded();
    await act(async () => {
      fireEvent.click(el('security-require-login'));
    });
    await waitFor(() => expect(saved().security?.require_login).toBe(true));
    expect(asked.map((a) => a.confirmText)).toEqual(['Turn off Guest and require sign-in']);
  });

  it('a no leaves sign-in off', async () => {
    admin.has_password = true;
    others = [{ id: 9, name: 'Guest', is_guest: true, disabled: false }];
    answer(false);
    section();
    await loaded();
    await act(async () => {
      fireEvent.click(el('security-require-login'));
    });
    await act(() => store.flush());
    expect(saved().security?.require_login).toBeUndefined();
  });

  it('with no guest on, sign-in just turns on', async () => {
    admin.has_password = true;
    others = [{ id: 9, name: 'Guest', is_guest: true, disabled: true }];
    const asked = answer(true);
    section();
    await loaded();
    await act(async () => {
      fireEvent.click(el('security-require-login'));
    });
    await waitFor(() => expect(saved().security?.require_login).toBe(true));
    expect(asked).toEqual([]);
  });

  it('turning sign-in off offers Guest back, after the save lands', async () => {
    admin.has_password = true;
    others = [{ id: 9, name: 'Guest', is_guest: true, disabled: true }];
    const asked = answer(true);
    section();
    await loaded({ security: { require_login: true } });
    await act(async () => {
      fireEvent.click(el('security-require-login'));
    });
    await waitFor(() =>
      expect(calls.find((c) => c.url === '/api/profiles/9')).toEqual({
        url: '/api/profiles/9',
        method: 'PUT',
        body: { disabled: false },
      }),
    );
    expect(saved().security?.require_login).toBe(false);
    expect(asked.map((a) => a.confirmText)).toEqual(['Turn on Guest']);
  });
});
