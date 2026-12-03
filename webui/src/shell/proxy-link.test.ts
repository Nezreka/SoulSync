/**
 * link your auth proxy sign-in (proxy-link.ts): asked only when the proxy's
 * name isn't linked and this profile can prove itself, once per session,
 * and the name from the header is only ever text.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { initProxyLink, shouldAsk } from './proxy-link';

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

describe('shouldAsk', () => {
  it('asks only for an unlinked name a profile can claim', () => {
    expect(shouldAsk({ active: true, linked: false, can_link: true })).toBe(true);
    expect(shouldAsk({ active: true, linked: true, can_link: true })).toBe(false);
    expect(shouldAsk({ active: true, linked: false, can_link: false })).toBe(false);
    expect(shouldAsk({ active: false })).toBe(false);
    expect(shouldAsk(null)).toBe(false);
  });
});

describe('initProxyLink', () => {
  const realFetch = window.fetch;
  beforeEach(() => {
    sessionStorage.clear();
    document.body.innerHTML = '';
  });
  afterEach(() => {
    window.fetch = realFetch;
    document.body.innerHTML = '';
  });

  it('shows the name as text, never as markup', async () => {
    const evil = '<img src=x onerror="window.__pwned=1">';
    window.fetch = vi.fn(async () =>
      json({ active: true, user: evil, linked: false, can_link: true, proof: 'pin' }),
    ) as unknown as typeof fetch;
    await initProxyLink();
    const words = document.getElementById('proxy-link-words');
    expect(words?.textContent).toContain(evil);
    expect(document.querySelector('#proxy-link-overlay img')).toBeNull();
    expect((document.getElementById('proxy-link-secret') as HTMLInputElement).placeholder).toBe(
      'PIN',
    );
  });

  it('asks once per session', async () => {
    window.fetch = vi.fn(async () =>
      json({ active: true, user: 'dora', linked: false, can_link: true, proof: 'password' }),
    ) as unknown as typeof fetch;
    await initProxyLink();
    (document.getElementById('proxy-link-later') as HTMLButtonElement).click();
    expect(document.getElementById('proxy-link-overlay')).toBeNull();
    await initProxyLink();
    expect(document.getElementById('proxy-link-overlay')).toBeNull();
  });

  it('never asks without a proxy', async () => {
    window.fetch = vi.fn(async () => json({ active: false })) as unknown as typeof fetch;
    await initProxyLink();
    expect(document.getElementById('proxy-link-overlay')).toBeNull();
  });
});
