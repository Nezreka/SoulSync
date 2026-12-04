import { useEffect, useState } from 'react';

export type ThemePreference = 'system' | 'light' | 'dim' | 'dark' | 'oled';

export interface ThemeOption {
  value: ThemePreference;
  label: string;
  hint: string;
}

export const THEME_OPTIONS: readonly ThemeOption[] = [
  { value: 'system', label: 'System', hint: 'Matches your device' },
  { value: 'light', label: 'Light', hint: 'Clean daylight canvas' },
  { value: 'dim', label: 'Dim', hint: 'Soft slate dark' },
  { value: 'dark', label: 'Dark', hint: 'Classic SoulSync dark' },
  { value: 'oled', label: 'OLED', hint: 'True black canvas' },
] as const;

const VALID = new Set<string>(THEME_OPTIONS.map((o) => o.value));

type ThemeWindow = Window & {
  applyThemePreference?: (pref: string) => string;
  getThemePreference?: () => string;
  SOULSYNC_BOOT_PROFILE?: { theme?: string | null } | null;
};

export function normalizeTheme(value: unknown): ThemePreference {
  const s = typeof value === 'string' ? value.trim().toLowerCase() : '';
  return VALID.has(s) ? (s as ThemePreference) : 'system';
}

export function readCurrentTheme(): ThemePreference {
  const w = window as ThemeWindow;
  if (typeof w.getThemePreference === 'function') {
    return normalizeTheme(w.getThemePreference());
  }
  const attr = document.documentElement.dataset.themePref;
  if (attr && VALID.has(attr)) return attr as ThemePreference;
  const boot = w.SOULSYNC_BOOT_PROFILE?.theme;
  if (boot && VALID.has(boot)) return boot as ThemePreference;
  try {
    const stored = localStorage.getItem('soulsync-theme');
    if (stored && VALID.has(stored)) return stored as ThemePreference;
  } catch {
    // storage blocked
  }
  return 'system';
}

export function applyThemeLocally(pref: ThemePreference): void {
  const w = window as ThemeWindow;
  if (typeof w.applyThemePreference === 'function') {
    w.applyThemePreference(pref);
    return;
  }
  const resolved =
    pref === 'system'
      ? window.matchMedia?.('(prefers-color-scheme: light)').matches
        ? 'light'
        : 'dark'
      : pref;
  document.documentElement.dataset.theme = resolved;
  document.documentElement.dataset.themePref = pref;
  try {
    localStorage.setItem('soulsync-theme', pref);
  } catch {
    // storage blocked
  }
  window.dispatchEvent(new CustomEvent('soulsync:theme-changed', { detail: { pref, resolved } }));
}

export async function saveProfileTheme(pref: ThemePreference): Promise<boolean> {
  applyThemeLocally(pref);
  try {
    const response = await fetch('/api/profiles/current/theme', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ theme: pref }),
    });
    if (!response.ok) return false;
    const data = (await response.json()) as { success?: boolean };
    return data?.success === true;
  } catch {
    return false;
  }
}

export function useThemePreference(): [
  ThemePreference,
  (next: ThemePreference) => Promise<boolean>,
] {
  const [pref, setPref] = useState<ThemePreference>(() => readCurrentTheme());

  useEffect(() => {
    const onChanged = (event: Event) => {
      const detail = (event as CustomEvent<{ pref?: string }>).detail;
      if (detail?.pref) setPref(normalizeTheme(detail.pref));
      else setPref(readCurrentTheme());
    };
    window.addEventListener('soulsync:theme-changed', onChanged);
    return () => window.removeEventListener('soulsync:theme-changed', onChanged);
  }, []);

  const pick = async (next: ThemePreference) => {
    setPref(next);
    return saveProfileTheme(next);
  };

  return [pref, pick];
}
