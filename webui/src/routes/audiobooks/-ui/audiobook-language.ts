/**
 * The audiobook search language filter: naming, matching and remembering.
 *
 * Keys come from the server (core/audiobook_language.py): an iso 639-1 code,
 * with a region where the catalogue sells separate editions ("pt-br"), or a
 * slug for a language nobody mapped. The browser names a code in the
 * listener's own ui language; anything else falls back to the server's label.
 */

import { getLanguage } from '@/i18n';
import { getShellProfileContext } from '@/platform/shell/bridge';

const STORAGE_KEY = 'soulsync.audiobooks.searchLanguage.v1';

const CODE = /^[a-z]{2,3}(-[a-z]{2,4})?$/;

let names: Intl.DisplayNames | null | undefined;
let namesLocale: string | undefined;

function displayNames(): Intl.DisplayNames | null {
  const locale = getLanguage();
  if (names === undefined || namesLocale !== locale) {
    try {
      names =
        typeof Intl !== 'undefined' && 'DisplayNames' in Intl
          ? new Intl.DisplayNames([locale], { type: 'language' })
          : null;
    } catch {
      names = null;
    }
    namesLocale = locale;
  }
  return names;
}

/** A language key named for the listener, e.g. "de" -> "German" / "Deutsch". */
export function languageName(key: string, fallback = ''): string {
  if (CODE.test(key)) {
    try {
      const named = displayNames()?.of(key);
      if (named && named.toLowerCase() !== key) {
        return named.charAt(0).toLocaleUpperCase() + named.slice(1);
      }
    } catch {
      // an unknown code: fall through to the server's label
    }
  }
  return fallback || key;
}

/**
 * Same rule as the server: a regional edition counts as the bare language
 * (Brazilian Portuguese is Portuguese), never the other way round, and a book
 * with no language never matches a chosen one.
 */
export function matchesLanguage(have: string | undefined, want: string): boolean {
  if (!want) return true;
  if (!have) return false;
  return have === want || (!want.includes('-') && have.split('-')[0] === want);
}

/**
 * Languages worth offering when the current results do not happen to contain
 * them: the ones the Audible storefronts sell in. Choosing one runs a deeper
 * search, so a language that sits past the first page can still be found.
 */
export const CATALOGUE_LANGUAGES = ['en', 'de', 'fr', 'es', 'it', 'ja', 'pt', 'nl', 'pl', 'sv'];

/** Storefront codes, named as Audible names its stores. */
export const STOREFRONT_NAMES: Record<string, string> = {
  us: 'Audible US',
  uk: 'Audible UK',
  ca: 'Audible Canada',
  au: 'Audible Australia',
  in: 'Audible India',
  de: 'Audible Germany',
  fr: 'Audible France',
  it: 'Audible Italy',
  es: 'Audible Spain',
  jp: 'Audible Japan',
};

function owner(): string {
  try {
    const pid = getShellProfileContext()?.profileId;
    return pid != null ? `profile:${pid}` : 'device';
  } catch {
    return 'device';
  }
}

function readAll(): Record<string, string> {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, string>) : {};
  } catch {
    return {};
  }
}

/** The language this profile (or, signed out, this browser) last chose. */
export function recallLanguage(): string {
  const value = readAll()[owner()];
  return typeof value === 'string' ? value : '';
}

/** Remember a choice for this profile; "" (Any) forgets it. */
export function rememberLanguage(key: string): void {
  try {
    const all = readAll();
    if (key) all[owner()] = key;
    else delete all[owner()];
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(all));
  } catch {
    // private mode or a full store: the choice lasts this visit only
  }
}
