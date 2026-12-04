import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { applyThemeLocally, normalizeTheme, readCurrentTheme, saveProfileTheme } from './theme';

describe('platform/theme', () => {
  beforeEach(() => {
    delete document.documentElement.dataset.theme;
    delete document.documentElement.dataset.themePref;
    localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('normalizes valid theme preferences and falls back to system', () => {
    expect(normalizeTheme('light')).toBe('light');
    expect(normalizeTheme('DIM')).toBe('dim');
    expect(normalizeTheme('oled')).toBe('oled');
    expect(normalizeTheme('dark')).toBe('dark');
    expect(normalizeTheme('system')).toBe('system');
    expect(normalizeTheme('unknown')).toBe('system');
    expect(normalizeTheme(null)).toBe('system');
  });

  it('applies theme to documentElement, stores preference, and emits event', () => {
    const events: Array<{ pref?: string; resolved?: string }> = [];
    const onEvent = (e: Event) => events.push((e as CustomEvent).detail);
    window.addEventListener('soulsync:theme-changed', onEvent);

    applyThemeLocally('dim');
    expect(document.documentElement.dataset.theme).toBe('dim');
    expect(document.documentElement.dataset.themePref).toBe('dim');
    expect(localStorage.getItem('soulsync-theme')).toBe('dim');
    expect(readCurrentTheme()).toBe('dim');
    expect(events).toEqual([{ pref: 'dim', resolved: 'dim' }]);

    window.removeEventListener('soulsync:theme-changed', onEvent);
  });

  it('saves profile theme via PUT /api/profiles/current/theme', async () => {
    const fetchSpy = vi.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({ success: true, theme: 'light' }),
    });
    vi.stubGlobal('fetch', fetchSpy);

    const ok = await saveProfileTheme('light');
    expect(ok).toBe(true);
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/profiles/current/theme',
      expect.objectContaining({
        method: 'PUT',
        body: JSON.stringify({ theme: 'light' }),
      }),
    );
  });
});
