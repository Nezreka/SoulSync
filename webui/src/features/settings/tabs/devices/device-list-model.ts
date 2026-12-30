/**
 * What the paired device list shows and in what order: found by name,
 * person or address, narrowed to one person, one kind or how long since it
 * was used. Plain functions, so a house with hundreds of them stays quick
 * and every rule has a test.
 */

import { t as i18nT } from '@/i18n';
import { parseUtc } from '@/lib/server-time';

import type { Device } from './api';

/** a device nobody has used for this long is worth a look */
export const STALE_DAYS = 90;
export const PAGE_SIZE = 25;
/** with fewer than this the list is short enough to read: no search bar */
export const SEARCH_FROM = 9;

const DAY = 86_400_000;

/** what the apps call themselves, as a person would say it */
const PLATFORMS: Record<string, string> = {
  android: 'Android',
  androidtv: 'Android TV',
  firetv: 'Fire TV',
  ios: 'iPhone or iPad',
  ipados: 'iPad',
  roku: 'Roku',
  tvos: 'Apple TV',
};

const platformWords = (d: Device) =>
  PLATFORMS[(d.platform || '').toLowerCase()] ?? (d.platform || '');

const appWords = (d: Device) =>
  (d.app || '').toLowerCase() === 'player' ? 'SoulSync Player' : d.app || '';

/** the kind a device is filtered by: "Android", "Roku", "Music app" */
export const deviceType = (d: Device) =>
  platformWords(d) ||
  appWords(d) ||
  i18nT('settings.devices.list.filters.typeOther', { defaultValue: 'Other' });

/** "SoulSync Player on Android" */
export const deviceWhat = (d: Device) => {
  const app = appWords(d);
  const platform = platformWords(d);
  if (app && platform)
    return i18nT('settings.devices.list.row.what', {
      app,
      platform,
      defaultValue: '{{app}} on {{platform}}',
    });
  return app || platform;
};

/** when it was last used; one that never was counts from its pairing */
const usedAt = (d: Device) => (parseUtc(d.last_seen_at) ?? parseUtc(d.created_at))?.getTime() ?? 0;

export const unusedFor = (d: Device, days: number, now = Date.now()) =>
  now - usedAt(d) > days * DAY;

export type Seen = 'any' | 'week' | 'month' | 'stale';
export type Sort = 'recent' | 'unused' | 'name' | 'person';

export interface Find {
  query: string;
  /** a profile id, or '' for everyone */
  person: string;
  /** a deviceType, or '' for every kind */
  type: string;
  seen: Seen;
  sort: Sort;
}

export const EVERYTHING: Find = { query: '', person: '', type: '', seen: 'any', sort: 'recent' };

/** narrowed at all? (the order alone hides nothing) */
export const narrowed = (f: Find) => !!(f.query.trim() || f.person || f.type || f.seen !== 'any');

export function findDevices(devices: Device[], find: Find, now = Date.now()): Device[] {
  const words = find.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const kept = devices.filter((d) => {
    if (find.person && String(d.profile_id) !== find.person) return false;
    if (find.type && deviceType(d) !== find.type) return false;
    if (find.seen === 'week' && unusedFor(d, 7, now)) return false;
    if (find.seen === 'month' && !unusedFor(d, 30, now)) return false;
    if (find.seen === 'stale' && !unusedFor(d, STALE_DAYS, now)) return false;
    if (!words.length) return true;
    const text = [d.name, d.profile_name, deviceWhat(d), d.last_ip].join(' ').toLowerCase();
    return words.every((w) => text.includes(w));
  });
  const byName = (a: Device, b: Device) =>
    a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }) || a.id - b.id;
  const order: Record<Sort, (a: Device, b: Device) => number> = {
    recent: (a, b) => usedAt(b) - usedAt(a) || byName(a, b),
    unused: (a, b) => usedAt(a) - usedAt(b) || byName(a, b),
    name: byName,
    person: (a, b) => (a.profile_name ?? '').localeCompare(b.profile_name ?? '') || byName(a, b),
  };
  return kept.sort(order[find.sort]);
}

export interface Choice {
  value: string;
  label: string;
}

/** who has devices here, with how many: "Robin (12)" */
export function peopleChoices(devices: Device[]): Choice[] {
  const people = new Map<string, { name: string; n: number }>();
  for (const d of devices) {
    if (d.profile_id == null) continue;
    const key = String(d.profile_id);
    const seen = people.get(key);
    if (seen) seen.n += 1;
    else
      people.set(key, {
        name:
          d.profile_name ||
          i18nT('settings.devices.list.filters.someone', { defaultValue: 'Someone' }),
        n: 1,
      });
  }
  return [...people]
    .sort((a, b) => a[1].name.localeCompare(b[1].name))
    .map(([value, p]) => ({ value, label: `${p.name} (${p.n})` }));
}

export function typeChoices(devices: Device[]): Choice[] {
  const types = new Map<string, number>();
  for (const d of devices) types.set(deviceType(d), (types.get(deviceType(d)) ?? 0) + 1);
  return [...types]
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([value, n]) => ({ value, label: `${value} (${n})` }));
}

/** "Kitchen, Car and 10 more", for a question about several */
export function namesOf(devices: Device[], most = 4): string {
  const names = devices.slice(0, most).map((d) => d.name);
  const more = devices.length - names.length;
  if (more > 0)
    return i18nT('settings.devices.list.words.andMore', {
      names: names.join(', '),
      more,
      count: more,
      defaultValue: '{{names}} and {{more}} more',
    });
  if (names.length < 2) return names.join('');
  return i18nT('settings.devices.list.words.and', {
    names: names.slice(0, -1).join(', '),
    last: names[names.length - 1],
    defaultValue: '{{names}} and {{last}}',
  });
}
