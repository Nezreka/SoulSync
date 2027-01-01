/**
 * The server activity routes (scrap/CONTRACT.md). Every one is admin only
 * (#2155) except the artwork proxy. Errors come back as values, not throws,
 * so the views can say what went wrong in words.
 */

import type {
  ActivityPayload,
  ControlResult,
  HistoryGroupDetail,
  HistoryPayload,
  ServerActivitySettings,
  StatsPayload,
} from '@/shell/server-activity-types';

import { t as i18nT } from '@/i18n';
import { appURL } from '@/platform/url-base';
import { remoteImage } from '@/routes/player/-lib/images';

const BASE = '/api/server-activity';

export type Result<T> = { ok: true; data: T } | { ok: false; error: string; status: number };

async function request<T>(path: string, init?: RequestInit): Promise<Result<T>> {
  let response: Response;
  try {
    response = await fetch(appURL(path), {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      },
    });
  } catch (error) {
    if ((error as Error)?.name === 'AbortError') throw error;
    return {
      ok: false,
      error: i18nT('serverActivity.errors.unreachable', {
        defaultValue: "Couldn't reach SoulSync.",
      }),
      status: 0,
    };
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  const payload = (body ?? {}) as { error?: string; ok?: boolean };
  if (!response.ok) {
    const fallback =
      response.status === 403
        ? i18nT('serverActivity.errors.adminOnly', {
            defaultValue: 'Server Activity is for admins.',
          })
        : i18nT('serverActivity.errors.somethingWrong', { defaultValue: 'Something went wrong.' });
    return { ok: false, error: payload.error || fallback, status: response.status };
  }
  return { ok: true, data: body as T };
}

const post = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) });

/** a SoulSync player stream's art is SoulSync's own url (or a web image), not a server path */
function ownArt(thumb: string): boolean {
  return /^https?:\/\//.test(thumb) || /^(\/[^/]+)?\/api\//.test(thumb);
}

/**
 * A picture at the width it is drawn. `image` is the query the server built
 * for the row (its own picture plus the family to fall back on); a bare
 * thumb path still works. The server rounds the width up to a few sizes.
 * Art from SoulSync's own player loads the way the player loads it.
 */
export function imageSrc(
  image: string | null | undefined,
  thumb: string | null | undefined,
  width: number,
): string {
  if (!image && thumb && ownArt(thumb))
    return remoteImage(thumb, width > 400 ? 'hero' : 'card') ?? '';
  const query = image || (thumb ? `path=${encodeURIComponent(thumb)}` : '');
  return query ? appURL(`${BASE}/image?${query}&w=${Math.round(width)}`) : '';
}

/** avatars come as ready-made urls; only the url base is ours to add */
export function avatarUrl(url: string | null | undefined): string {
  return url ? appURL(url) : '';
}

export function getActivity(signal?: AbortSignal) {
  return request<ActivityPayload>(BASE, { signal });
}

export interface HistoryQuery {
  kind?: string | null;
  user?: string | null;
  method?: string | null;
  server?: string | null;
  days?: number | null;
  q?: string | null;
  page?: number;
  per_page?: number;
  tz?: string;
}

export function historyParams(query: HistoryQuery): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined || value === '') continue;
    params.set(key, String(value));
  }
  const qs = params.toString();
  return qs ? `?${qs}` : '';
}

export function getHistory(query: HistoryQuery, signal?: AbortSignal) {
  return request<HistoryPayload>(`${BASE}/history${historyParams(query)}`, { signal });
}

export function getHistoryGroup(groupKey: string, signal?: AbortSignal) {
  return request<HistoryGroupDetail>(`${BASE}/history/${encodeURIComponent(groupKey)}`, {
    signal,
  });
}

export function getStats(days: number, tz: string | undefined, signal?: AbortSignal) {
  return request<StatsPayload>(`${BASE}/stats${historyParams({ days, tz })}`, { signal });
}

export function stopStream(sessionKey: string, message: string) {
  return request<ControlResult>(`${BASE}/stop`, post({ session_key: sessionKey, message }));
}

export function sendMessage(sessionKey: string, message: string) {
  return request<ControlResult>(`${BASE}/message`, post({ session_key: sessionKey, message }));
}

export function getSettings(signal?: AbortSignal) {
  return request<{ ok: boolean; settings: ServerActivitySettings }>(`${BASE}/settings`, {
    signal,
  });
}

export function saveSettings(patch: Partial<ServerActivitySettings>) {
  return request<{ ok: boolean; settings: ServerActivitySettings; error?: string }>(
    `${BASE}/settings`,
    post(patch),
  );
}

export function clearPlays() {
  return request<{ ok: boolean; removed: number }>(`${BASE}/plays/clear`, post({}));
}
