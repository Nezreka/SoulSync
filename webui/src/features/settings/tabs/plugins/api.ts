/** plugins (api/plugins.py, the admin's side), drawn in Settings > Plugins. */

import { t as i18nT } from '@/i18n';
import { appURL } from '@/platform/url-base';

import { call, type Result } from '../devices/api';

/** one thing a plugin does or asks for, in words */
export interface Want {
  what: string;
  text: string;
}

export interface Plugin {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  homepage: string;
  /** owner/repo on github, soulsync:<id> for one that comes with it, null for one from a file */
  source: string | null;
  /** a newer version found on github */
  newer: string | null;
  is_on: boolean;
  running: boolean;
  /** why it was switched off, or what went wrong last */
  error: string | null;
  installed_at: number;
  every: string | null;
  ran_at: number | null;
  wants: (Want & { allowed: boolean })[];
  settings: boolean;
  /** it can be tried with a button */
  test: boolean;
}

/** one that comes with SoulSync and isn't in yet */
export interface Ready {
  id: string;
  name: string;
  description: string;
  source: string;
  wants: Want[];
}

export interface Plugins {
  safe_mode: boolean;
  safe_mode_forced: boolean;
  needs_pin: boolean;
  dev_key_until: number | null;
  plugins: Plugin[];
  ready: Ready[];
}

const OURS = 'soulsync:';
export const isOurs = (source: string | null) => !!source?.startsWith(OURS);
/** where it's from, in words */
export const from = (source: string | null) =>
  isOurs(source)
    ? i18nT('settings.plugins.api.comesWith', { defaultValue: 'comes with SoulSync' })
    : (source ?? i18nT('settings.plugins.api.fromFile', { defaultValue: 'from a file' }));

/** a plugin that was looked at. nothing is installed yet */
export interface Seen {
  look: string;
  manifest: {
    id: string;
    name: string;
    version: string;
    description: string;
    author: string;
    homepage: string;
  };
  source: string | null;
  ref: string | null;
  files: number;
  bytes: number;
  wants: Want[];
  installed: string | null;
  older: boolean;
  other_source: boolean;
  allowed: string[];
  had: string[];
}

export type FieldValue = string | number | boolean | string[] | null;

export interface PluginField {
  key: string;
  type: 'text' | 'number' | 'switch' | 'secret' | 'choice' | 'tags';
  label: string;
  help?: string;
  choices?: string[];
  min?: number;
  max?: number;
  required?: boolean;
  value?: FieldValue;
  /** a secret never comes back, only that there is one */
  is_set?: boolean;
}

export interface LogLine {
  at: number;
  level: string;
  text: string;
}

const send = (method: string, body?: unknown): RequestInit => ({
  method,
  body: JSON.stringify(body ?? {}),
});
const one = (id: string) => `/api/plugins/${encodeURIComponent(id)}`;

export const getPlugins = () => call<Plugins>('/api/plugins');
export const lookAt = (source: string) => call<Seen>('/api/plugins/look', send('POST', { source }));
export const lookAtUpdate = (id: string) => call<Seen>(`${one(id)}/look`, send('POST'));
export const install = (look: string, allow: string[]) =>
  call<{ plugin: Plugin }>('/api/plugins/install', send('POST', { look, allow }));
export const findNewer = () => call<{ found: number }>('/api/plugins/newer', send('POST'));
export const setSafeMode = (on: boolean) => call('/api/plugins/safe-mode', send('PUT', { on }));
export const switchPlugin = (id: string, on: boolean) => call(`${one(id)}/on`, send('PUT', { on }));
export const allowPlugin = (id: string, what: string, yes: boolean) =>
  call(`${one(id)}/allow`, send('PUT', { what, yes }));
export const deletePlugin = (id: string) => call(one(id), send('DELETE'));
export const testPlugin = (id: string) =>
  call<{ message: string }>(`${one(id)}/test`, send('POST'));
export const getLog = (id: string) => call<{ lines: LogLine[] }>(`${one(id)}/log`);
export const getFields = (id: string) => call<{ fields: PluginField[] }>(`${one(id)}/settings`);
export const saveFields = (id: string, settings: Record<string, unknown>) =>
  call<{ fields: PluginField[] }>(`${one(id)}/settings`, send('PUT', { settings }));
export const makeDevKey = () =>
  call<{ key: string; until: number }>('/api/plugins/dev-key', send('POST'));
export const endDevKey = () => call('/api/plugins/dev-key', send('DELETE'));

/** a zip from this computer. the browser writes the form's own header */
export async function lookAtFile(file: File): Promise<Result<Seen>> {
  const form = new FormData();
  form.append('file', file);
  try {
    const r = await fetch(appURL('/api/plugins/look'), {
      method: 'POST',
      credentials: 'same-origin',
      body: form,
    });
    const body = (await r.json().catch(() => ({}))) as Seen & { success?: boolean; error?: string };
    if (!r.ok || body.success === false)
      return {
        ok: false,
        status: r.status,
        message:
          body.error || i18nT('settings.plugins.api.failed', { defaultValue: "That didn't work." }),
      };
    return { ok: true, data: body };
  } catch {
    return {
      ok: false,
      status: 0,
      message: i18nT('settings.plugins.api.unreachable', {
        defaultValue: "SoulSync can't be reached right now.",
      }),
    };
  }
}
