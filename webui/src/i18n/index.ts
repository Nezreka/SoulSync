/* Interface translations for the React app.
 *
 * The server already resolved this request's language, and a script in the page's
 * head put the catalogs in window.__I18N__ (docs/adr/0008), so i18next starts
 * synchronously with real resources — no flash of English. English is the
 * fallback and is fetched in the background for keys the active language lacks.
 */
import i18next from 'i18next';
import { initReactI18next } from 'react-i18next';

export type LanguagePack = {
  code: string;
  builtin: boolean;
  instance: boolean;
  removable: boolean;
  coverage: number;
};

type ShellPayload = {
  language?: string;
  languages?: string[];
  packs?: LanguagePack[];
  namespaces?: string[];
  resources?: Record<string, unknown>;
};

const BUNDLE = 'translation';

const shell = ((window as unknown as { __I18N__?: ShellPayload }).__I18N__ || {}) as ShellPayload;
const initialLanguage = shell.language || 'en';
const initialResources =
  shell.resources && Object.keys(shell.resources).length
    ? { [initialLanguage]: { [BUNDLE]: shell.resources } }
    : {};
const namespaces =
  shell.namespaces && shell.namespaces.length ? shell.namespaces : ['common', 'nav'];

i18next.use(initReactI18next).init({
  lng: initialLanguage,
  fallbackLng: 'en',
  supportedLngs: [initialLanguage, 'en'],
  ns: [BUNDLE],
  defaultNS: BUNDLE,
  resources: initialResources,
  keySeparator: '.',
  nsSeparator: false, // a key never carries a "ns:" prefix
  pluralSeparator: '_',
  interpolation: { escapeValue: false }, // React escapes for us
  returnNull: false,
  // i18next logs an ad for its hosted service to every visitor's console
  showSupportNotice: false,
});

/** Key lookup for code outside React (legacy shell modules, event handlers). */
export const t = i18next.t.bind(i18next) as typeof i18next.t;

/** Language names are written in their own language — a person looking for
 *  Russian should not have to read "Russian" in English. */
const LANGUAGE_NAMES: Record<string, string> = {
  en: 'English',
  ru: 'Русский',
  de: 'Deutsch',
  fr: 'Français',
  es: 'Español',
  it: 'Italiano',
  pt: 'Português',
  pl: 'Polski',
  uk: 'Українська',
  zh: '中文',
  ja: '日本語',
  ko: '한국어',
};

/** What to call a language on a picker: its own name where it is known. */
export function languageLabel(code: string): string {
  if (LANGUAGE_NAMES[code]) return LANGUAGE_NAMES[code];
  try {
    // the browser knows every tag; the map above only covers the common ones
    return new Intl.DisplayNames([code], { type: 'language' }).of(code) || code.toUpperCase();
  } catch {
    return code.toUpperCase();
  }
}

/** Every language on disk, with where it came from and how complete it is. */
export function availablePacks(): LanguagePack[] {
  const packs = shell.packs;
  if (packs && packs.length) return packs;
  return availableLanguages().map((code) => ({
    code,
    builtin: code === 'en',
    instance: false,
    removable: false,
    coverage: code === 'en' ? 1 : 0,
  }));
}

/** Languages the server already resolved for this request — no fetch on mount. */
export function availableLanguages(): string[] {
  const list = shell.languages;
  return list && list.length ? list : [initialLanguage];
}

async function loadLanguage(language: string): Promise<void> {
  const response = await fetch(`/api/i18n/catalog?lang=${encodeURIComponent(language)}`, {
    credentials: 'same-origin',
  });
  if (!response.ok) return;
  const payload = (await response.json()) as ShellPayload;
  if (payload.resources) i18next.addResourceBundle(language, BUNDLE, payload.resources, true, true);
}

/** Switch the interface language and persist it on the profile (docs/adr/0006).
 *  The cookie goes first: before a profile exists (the setup flow) it is the
 *  only place the shell can read the choice from. */
export async function setLanguage(language: string): Promise<void> {
  if (language !== initialLanguage) await loadLanguage(language);
  await i18next.changeLanguage(language);
  document.documentElement.lang = language;
  try {
    document.cookie = `soulsync_lang=${encodeURIComponent(language)}; path=/; max-age=31536000; samesite=lax`;
  } catch {
    // a browser that refuses the cookie still gets the language for this page
  }
  try {
    await fetch('/api/i18n/preference', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({ language }),
    });
  } catch {
    // The language still applies for this page; a failed write retries on the next pick.
  }
}

export function getLanguage(): string {
  return i18next.language || initialLanguage;
}

/** The locale to hand to Intl for a date or a time.
 *
 * English leaves it to the browser (`undefined`): most people who read English
 * outside the US write the day first and use a 24 hour clock. Any other
 * language names itself, so its months come out in it. A pack's folder may not
 * be a valid tag (docs/i18n.md) and Intl throws on one, inside render: that
 * leaves it to the browser too. */
export function dateLocale(language: string = getLanguage()): string | undefined {
  if (!language || language === 'en') return undefined;
  try {
    new Intl.DateTimeFormat(language);
    return language;
  } catch {
    return undefined;
  }
}

export { i18next };
export { useTranslation } from 'react-i18next';

// English fallback for keys the active language does not define yet.
if (initialLanguage !== 'en') {
  // it's only a help: the code carries the english words too
  loadLanguage('en').catch(() => undefined);
}
