import { useEffect, useState } from 'react';

export type CoreThemePreference = 'system' | 'light' | 'dim' | 'dark' | 'oled';
export type ExtraThemePreference = 'nord' | 'forest' | 'synthwave' | 'terminal' | 'paper' | 'retro';
export type ThemePreference = CoreThemePreference | ExtraThemePreference;

export interface ThemeOption {
  value: ThemePreference;
  label: string;
  hint: string;
  swatch?: string;
  group: 'core' | 'extra';
}

export const CORE_THEME_OPTIONS: readonly ThemeOption[] = [
  { value: 'dark', label: 'Dark', hint: 'Classic SoulSync dark', swatch: '#0b0b0f', group: 'core' },
  { value: 'dim', label: 'Dim', hint: 'Soft slate dark', swatch: '#1b1f29', group: 'core' },
  { value: 'oled', label: 'OLED', hint: 'True black canvas', swatch: '#000000', group: 'core' },
  {
    value: 'light',
    label: 'Light',
    hint: 'Clean daylight canvas',
    swatch: '#f2f3f5',
    group: 'core',
  },
  { value: 'system', label: 'System', hint: 'Matches your device', group: 'core' },
] as const;

export const EXTRA_THEME_OPTIONS: readonly ThemeOption[] = [
  { value: 'nord', label: 'Nord', hint: 'Arctic blue-slate', swatch: '#2e3440', group: 'extra' },
  {
    value: 'forest',
    label: 'Forest',
    hint: 'Deep evergreen slate',
    swatch: '#0c1410',
    group: 'extra',
  },
  {
    value: 'synthwave',
    label: 'Synthwave',
    hint: '80s midnight neon',
    swatch: '#160d2b',
    group: 'extra',
  },
  {
    value: 'terminal',
    label: 'Terminal',
    hint: 'Phosphor CRT monospace',
    swatch: '#09130b',
    group: 'extra',
  },
  {
    value: 'paper',
    label: 'Warm Paper',
    hint: 'Soft sepia daylight',
    swatch: '#f3ece0',
    group: 'extra',
  },
  {
    value: 'retro',
    label: 'Retro 90s',
    hint: 'Classic beveled desktop',
    swatch: '#c6c6c6',
    group: 'extra',
  },
] as const;

export const THEME_OPTIONS: readonly ThemeOption[] = [
  ...CORE_THEME_OPTIONS,
  ...EXTRA_THEME_OPTIONS,
] as const;

const VALID = new Set<string>(THEME_OPTIONS.map((o) => o.value));

type ThemeWindow = Window & {
  applyThemePreference?: (pref: string) => string;
  getThemePreference?: () => string;
  SOULSYNC_BOOT_PROFILE?: { theme?: string | null } | null;
};

export function normalizeTheme(value: unknown): ThemePreference {
  const s = typeof value === 'string' ? value.trim().toLowerCase() : '';
  return VALID.has(s) ? (s as ThemePreference) : 'dark';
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
  return 'dark';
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
