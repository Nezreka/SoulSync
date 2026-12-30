/**
 * One video settings save: POST the body, read what the server said (#2847).
 * `error` is null when it saved, else the reason to show: the server's own
 * `error` when it gave one, else its status, else "the server didn't
 * answer". `data` is the answer's body. Never rejects, so a caller decides
 * what a failed save undoes.
 */

import { t as i18nT } from '@/i18n';

export interface Sent<T = unknown> {
  error: string | null;
  data: T | null;
}

export async function sendSettings<T = unknown>(url: string, body: unknown): Promise<Sent<T>> {
  let r: Response;
  try {
    r = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(body),
    });
  } catch {
    return {
      error: i18nT('settings.common.videoSave.errorNoAnswer', {
        defaultValue: "the server didn't answer",
      }),
      data: null,
    };
  }
  let data: unknown = null;
  try {
    data = await r.json();
  } catch {
    data = null;
  }
  const said =
    data && typeof data === 'object' ? (data as { error?: unknown; success?: unknown }) : null;
  const error = typeof said?.error === 'string' && said.error.trim() ? said.error.trim() : null;
  if (!r.ok)
    return {
      error:
        error ??
        i18nT('settings.common.videoSave.errorServerAnswered', {
          defaultValue: 'the server answered {{status}}',
          status: r.status,
        }),
      data: null,
    };
  // a 200 that still says it failed
  if (error || said?.success === false)
    return {
      error:
        error ??
        i18nT('settings.common.videoSave.errorRefused', { defaultValue: 'the server refused it' }),
      data: null,
    };
  return { error: null, data: data as T };
}

/** just whether it saved: null, else why not */
export async function postSettings(url: string, body: unknown): Promise<string | null> {
  return (await sendSettings(url, body)).error;
}

export const toast = (message: string, type: string) =>
  (window as Window & { showToast?: (m: string, t: string) => void }).showToast?.(message, type);
