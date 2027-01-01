/**
 * Browser errors, sent to the server's log (POST /api/help/client-errors,
 * core/help/browser_errors.py). A window error, an unhandled promise
 * rejection, and a page the router's error boundary caught
 * (app/router.tsx DefaultErrorComponent) each go once, so the admin's
 * Problems list and the report bundle carry what broke in the browser too.
 *
 * What goes: the kind, the message, the stack (15 frames) and the page's
 * path. Never a query string or a hash (tokens ride there), never who you
 * are: the server adds the profile's name. The same error goes once in 5
 * minutes, and no more than 10 a minute go at all. The server limits again.
 */

import { t as i18nT } from '@/i18n';

import { appURL } from './url-base';

export type ClientErrorKind = 'error' | 'rejection' | 'react';

export interface ClientErrorReport {
  kind: ClientErrorKind;
  message: string;
  stack?: string;
  page: string;
  source?: string;
}

const FRAMES = 15;
const SAME_ERROR_MS = 5 * 60_000;
const PER_MINUTE = 10;
const ENDPOINT = '/api/help/client-errors';

const sentAt = new Map<string, number>();
let recent: number[] = [];
let installed = false;

/** tests start clean */
export function resetErrorReporting(): void {
  sentAt.clear();
  recent = [];
}

/** urls and paths without their query strings and fragments */
export function stripQueries(text: string): string {
  // a stack's :line:col after the query stays
  const tail = String.raw`(?=(?::\d+){1,2}(?:[\s"'<>()]|$)|[\s"'<>()]|$)`;
  return text
    .replace(
      new RegExp(
        String.raw`(\b[a-z][a-z0-9+.-]*:\/\/[^\s?#"'<>()]*)[?#][^\s"'<>()]*?` + tail,
        'gi',
      ),
      '$1',
    )
    .replace(new RegExp(String.raw`((?:^|[\s("'])\/[\w./~-]*)\?[^\s"'<>()]*?` + tail, 'g'), '$1');
}

/** the stack with at most 15 lines that are frames */
export function cutStack(stack: string): string {
  let frames = 0;
  const out: string[] = [];
  for (const line of stack.split('\n')) {
    const isFrame = /^\s*at\s|@\S*:\d+/.test(line);
    if (isFrame && ++frames > FRAMES) continue;
    out.push(line);
  }
  if (frames > FRAMES)
    out.push(
      i18nT('shellWindows.errorReporting.framesLeftOut', {
        defaultValue: '    ... {{count}} more frames left out',
        count: frames - FRAMES,
      }),
    );
  return out.join('\n').slice(0, 6000);
}

function pagePath(): string {
  try {
    return window.location.pathname || '/';
  } catch {
    return '/';
  }
}

function describe(reason: unknown): { message: string; stack?: string } {
  if (reason instanceof Error)
    return { message: `${reason.name}: ${reason.message}`, stack: reason.stack };
  if (typeof reason === 'string') return { message: reason };
  // a DOMException or an error from another frame isn't instanceof Error
  const r = reason as { name?: unknown; message?: unknown; stack?: unknown } | null;
  if (r && typeof r.message === 'string') {
    return {
      message: `${typeof r.name === 'string' ? r.name : 'Error'}: ${r.message}`,
      stack: typeof r.stack === 'string' ? r.stack : undefined,
    };
  }
  try {
    return { message: JSON.stringify(reason)?.slice(0, 500) ?? String(reason) };
  } catch {
    return { message: String(reason) };
  }
}

/** builds the report from what was thrown; null for noise not worth sending */
export function buildReport(
  kind: ClientErrorKind,
  reason: unknown,
  source?: string,
): ClientErrorReport | null {
  const { message, stack } = describe(reason);
  const text = stripQueries(String(message || '').trim()).slice(0, 500);
  if (!text) return null;
  // a script on another origin: the browser hides everything, nothing to act on
  if (text === 'Script error.' || text === 'Script error') return null;
  // the user navigating away mid-fetch, not a bug
  if (/AbortError|The user aborted a request|signal is aborted/i.test(text)) return null;
  // ResizeObserver's loop notice is a browser warning, not an error
  if (/ResizeObserver loop/i.test(text)) return null;
  return {
    kind,
    message: text,
    stack: stack ? stripQueries(cutStack(String(stack))) : undefined,
    page: pagePath(),
    source: source ? stripQueries(source).slice(0, 300) : undefined,
  };
}

/** true when it went (or was queued to go); false when deduped or limited */
export function sendReport(report: ClientErrorReport | null, now = Date.now()): boolean {
  if (!report) return false;
  const key = `${report.kind}|${report.message}`;
  const last = sentAt.get(key);
  if (last !== undefined && now - last < SAME_ERROR_MS) return false;
  recent = recent.filter((t) => now - t < 60_000);
  if (recent.length >= PER_MINUTE) return false;
  recent.push(now);
  sentAt.set(key, now);
  if (sentAt.size > 200) {
    for (const [k, t] of sentAt) if (now - t >= SAME_ERROR_MS) sentAt.delete(k);
  }
  try {
    void fetch(appURL(ENDPOINT), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(report),
      keepalive: true,
      credentials: 'same-origin',
    }).catch(() => undefined);
  } catch {
    // reporting an error never throws one
  }
  return true;
}

export function reportBrowserError(
  kind: ClientErrorKind,
  reason: unknown,
  source?: string,
): boolean {
  try {
    return sendReport(buildReport(kind, reason, source));
  } catch {
    return false;
  }
}

function onError(event: ErrorEvent): void {
  const where = event.filename ? `${event.filename}:${event.lineno}:${event.colno}` : undefined;
  reportBrowserError('error', event.error ?? event.message, where);
}

function onRejection(event: PromiseRejectionEvent): void {
  reportBrowserError('rejection', event.reason);
}

/** once, from app/main.tsx */
export function installErrorReporting(): void {
  if (installed || typeof window === 'undefined') return;
  installed = true;
  window.addEventListener('error', onError);
  window.addEventListener('unhandledrejection', onRejection);
}

export function uninstallErrorReporting(): void {
  if (!installed) return;
  installed = false;
  window.removeEventListener('error', onError);
  window.removeEventListener('unhandledrejection', onRejection);
}
