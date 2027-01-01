/**
 * your own api keys, in My Account (core/security/profile_keys.py). a key
 * acts as you and never as more: the scopes on offer are the ones your
 * profile may hold. made keys are shown once. making one asks you to
 * confirm it's you (the step-up fetch wrapper does that and retries).
 */

import { t as i18nT } from '@/i18n';

import { escapeHtml } from './html';

export interface MyKey {
  id: string;
  label: string;
  key_prefix: string;
  scope: string;
  created_at?: string | null;
  last_used_at?: string | null;
}

export interface MyKeys {
  keys: MyKey[];
  scopes: string[];
  can_create: boolean;
  reason?: string | null;
}

export const SCOPE_WORDS: Record<string, string> = {
  get read() {
    return i18nT('shellWindows.apiKeys.scope.read', { defaultValue: 'Read: look around as you' });
  },
  get playback() {
    return i18nT('shellWindows.apiKeys.scope.playback', {
      defaultValue: 'Playback: read, and play',
    });
  },
  get requests() {
    return i18nT('shellWindows.apiKeys.scope.requests', {
      defaultValue: 'Requests: playback, ask for things, change your lists',
    });
  },
  get admin() {
    return i18nT('shellWindows.apiKeys.scope.admin', {
      defaultValue: 'Admin: everything, as you',
    });
  },
};

/** the section, or '' when there is nothing to show (no keys, can't make one) */
export function myKeysSection(state: MyKeys | null, made: string | null): string {
  if (!state || (!state.keys.length && !state.can_create)) return '';
  const rows = state.keys
    .map(
      (k) => `
        <div class="ma-row">
          <div class="ma-row-main">
            <div class="ma-row-text">
              <div class="ma-row-name">${escapeHtml(k.label || k.key_prefix)}</div>
              <div class="ma-row-sub">${escapeHtml(k.scope)} · <code>${escapeHtml(k.key_prefix)}…</code>${
                k.last_used_at
                  ? i18nT('shellWindows.apiKeys.lastUsed', {
                      defaultValue: ' · used {{date}}',
                      date: escapeHtml(String(k.last_used_at).slice(0, 10)),
                    })
                  : i18nT('shellWindows.apiKeys.neverUsed', { defaultValue: ' · never used' })
              }</div>
            </div>
            <button type="button" class="ma-btn ma-btn-danger" data-ma="key-revoke" data-id="${escapeHtml(k.id)}">${i18nT('shellWindows.apiKeys.revoke', { defaultValue: 'Revoke' })}</button>
          </div>
        </div>`,
    )
    .join('');
  const shown = made
    ? `<div class="ma-row"><div class="ma-row-text"><div class="ma-row-name">${i18nT('shellWindows.apiKeys.newKey', { defaultValue: "Your new key. Copy it now, it won't be shown again." })}</div>
        <input class="ma-input" id="ma-key-made" readonly value="${escapeHtml(made)}" aria-label="${i18nT('shellWindows.apiKeys.newKeyAria', { defaultValue: 'Your new API key' })}"></div></div>`
    : '';
  const form = state.can_create
    ? `<div class="ma-row"><div class="ma-row-main">
        <input class="ma-input" id="ma-key-label" maxlength="80" placeholder="${i18nT('shellWindows.apiKeys.labelPlaceholder', { defaultValue: "What it's for" })}" aria-label="${i18nT('shellWindows.apiKeys.labelAria', { defaultValue: 'Key label' })}">
        <select class="ma-input" id="ma-key-scope" aria-label="${i18nT('shellWindows.apiKeys.scopeAria', { defaultValue: 'What the key may do' })}">${state.scopes
          .map(
            (s) => `<option value="${escapeHtml(s)}">${escapeHtml(SCOPE_WORDS[s] ?? s)}</option>`,
          )
          .join('')}</select>
        <button type="button" class="ma-btn ma-btn-outline" data-ma="key-make">${i18nT('shellWindows.apiKeys.make', { defaultValue: 'Make a key' })}</button>
      </div></div>`
    : '';
  return `
    <section class="ma-section" aria-labelledby="ma-keys-h">
      <h4 class="ma-section-title" id="ma-keys-h">${i18nT('shellWindows.apiKeys.title', { defaultValue: 'API keys' })}</h4>
      <div class="ma-group">${shown}${rows}${form}</div>
      <p class="ma-foot">${i18nT('shellWindows.apiKeys.foot', { defaultValue: 'A key acts as you, never as more. Keep it secret: anyone with it can do what it allows.' })}</p>
    </section>`;
}

/** make a key. the raw key, or null (the server said why in a toast) */
export async function makeKey(label: string, scope: string, say: (m: string, t: string) => void) {
  try {
    const res = await fetch('/api/profiles/me/api-keys', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label, scope }),
    });
    const body = (await res.json().catch(() => ({}))) as {
      key?: string;
      error?: string;
      message?: string;
    };
    if (res.ok && body.key) return body.key;
    say(
      body.message ||
        body.error ||
        i18nT('shellWindows.apiKeys.makeFailed', { defaultValue: "Couldn't make the key." }),
      'error',
    );
  } catch {
    say(
      i18nT('shellWindows.apiKeys.unreachable', { defaultValue: "Couldn't reach the server." }),
      'error',
    );
  }
  return null;
}

export async function revokeKey(id: string, say: (m: string, t: string) => void): Promise<boolean> {
  try {
    const res = await fetch(`/api/profiles/me/api-keys/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    });
    if (res.ok) return true;
    say(
      i18nT('shellWindows.apiKeys.revokeFailed', { defaultValue: "Couldn't revoke the key." }),
      'error',
    );
  } catch {
    say(
      i18nT('shellWindows.apiKeys.unreachable', { defaultValue: "Couldn't reach the server." }),
      'error',
    );
  }
  return false;
}
