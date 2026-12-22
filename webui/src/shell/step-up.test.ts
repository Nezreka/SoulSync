/**
 * confirm it's you (step-up.ts): a 403 reauth_required opens the modal, the
 * password goes to /api/auth/reauth, and the same call goes again. cancel
 * hands the caller the 403. reauth_unavailable never opens a modal.
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ask, installStepUp, promptFor, reauthBody } from './step-up';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

const REFUSAL = {
  success: false,
  error: 'reauth_required',
  reauth: { methods: ['password'], minutes: 15 },
};

describe('promptFor', () => {
  it('takes the password over the pin, never the 4 digits next to it', () => {
    expect(promptFor(['pin', 'password']).secret).toBe('password');
    expect(promptFor(['pin']).secret).toBe('pin');
    expect(promptFor(['oidc']).secret).toBeNull();
  });
});

describe('reauthBody', () => {
  it('only reads a 403 that is a step-up refusal', async () => {
    expect(await reauthBody(json(REFUSAL, 403))).not.toBeNull();
    expect(await reauthBody(json(REFUSAL, 401))).toBeNull();
    expect(await reauthBody(json({ error: 'not_allowed' }, 403))).toBeNull();
    expect(await reauthBody(new Response('nope', { status: 403 }))).toBeNull();
  });
});

describe('the fetch wrapper', () => {
  let calls: { url: string; init?: RequestInit }[];
  let answers: Response[];
  const realFetch = window.fetch;

  beforeEach(() => {
    calls = [];
    answers = [];
    const fake = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init });
      return answers.shift() ?? json({ success: true });
    });
    window.fetch = fake as unknown as typeof fetch;
    delete (window as unknown as { __soulsyncStepUp?: boolean }).__soulsyncStepUp;
    installStepUp();
  });

  afterEach(() => {
    window.fetch = realFetch;
    document.body.innerHTML = '';
  });

  const typeAndConfirm = async (secret: string) => {
    await vi.waitFor(() => expect(document.getElementById('step-up-secret')).not.toBeNull());
    const input = document.getElementById('step-up-secret') as HTMLInputElement;
    input.value = secret;
    const confirm = [...document.querySelectorAll('#step-up-overlay button')].find(
      (b) => b.textContent === 'Confirm',
    ) as HTMLButtonElement;
    confirm.click();
  };

  it('asks, then sends the same call again', async () => {
    answers = [json(REFUSAL, 403), json({ success: true }), json({ success: true, key: 'x' }, 201)];
    const pending = window.fetch('/api/v1/api-keys-internal/generate', {
      method: 'POST',
      body: '{"a":1}',
    });
    await typeAndConfirm('adminpw1');
    const resp = await pending;
    expect(resp.status).toBe(201);
    expect(calls.map((c) => c.url)).toEqual([
      '/api/v1/api-keys-internal/generate',
      '/api/auth/reauth',
      '/api/v1/api-keys-internal/generate',
    ]);
    expect(JSON.parse(String(calls[1].init?.body))).toEqual({ password: 'adminpw1' });
    expect(calls[2].init?.body).toBe('{"a":1}');
    expect(document.getElementById('step-up-overlay')).toBeNull();
  });

  it('a wrong password keeps asking and never retries', async () => {
    answers = [json(REFUSAL, 403), json({ success: false, error: "That isn't right." }, 401)];
    void window.fetch('/api/settings', { method: 'POST' });
    await typeAndConfirm('nope');
    await vi.waitFor(() =>
      expect(document.getElementById('step-up-error')?.textContent).toBe("That isn't right."),
    );
    expect(calls).toHaveLength(2);
    expect(document.getElementById('step-up-overlay')).not.toBeNull();
  });

  it('cancel hands back the 403', async () => {
    answers = [json(REFUSAL, 403)];
    const pending = window.fetch('/api/profiles/9', { method: 'DELETE' });
    await vi.waitFor(() => expect(document.getElementById('step-up-overlay')).not.toBeNull());
    const cancel = [...document.querySelectorAll('#step-up-overlay button')].find(
      (b) => b.textContent === 'Cancel',
    ) as HTMLButtonElement;
    cancel.click();
    const resp = await pending;
    expect(resp.status).toBe(403);
    expect(calls).toHaveLength(1);
  });

  it('never opens a modal for reauth_unavailable', async () => {
    answers = [json({ success: false, error: 'reauth_unavailable', message: 'no' }, 403)];
    const resp = await window.fetch('/api/x');
    expect(resp.status).toBe(403);
    expect(document.getElementById('step-up-overlay')).toBeNull();
  });

  it('other answers pass straight through', async () => {
    answers = [json({ error: 'Admin access required' }, 403)];
    const resp = await window.fetch('/api/settings');
    expect(resp.status).toBe(403);
    expect(document.getElementById('step-up-overlay')).toBeNull();
  });

  it('two refusals at once share one modal', async () => {
    const a = ask(['password'], window.fetch);
    const b = ask(['password'], window.fetch);
    expect(a).toBe(b);
    expect(document.querySelectorAll('#step-up-overlay')).toHaveLength(1);
  });
});

describe('over the player', () => {
  it('is one of the layers the player page leaves showing', () => {
    // index.html fades out everything in <body> but the player and a list of
    // layers. the prompt wasn't on it: it opened, took the focus, and nobody saw it
    const html = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8');
    const rule = /html\.ss-player-boot body > \*([^{]*)\{\s*opacity: 0;/.exec(html)?.[1];
    expect(rule).toContain(':not(#step-up-overlay)');
  });
});
