import { describe, expect, it } from 'vitest';

import { pageIdFrom } from './page';
import { pageHelpFor, registeredPageIds } from './pages';
import './pages/register';

describe('help on the games side', () => {
  it("names the games pages as its own, not music's", () => {
    expect(pageIdFrom('/games')).toBe('games-dashboard');
    expect(pageIdFrom('/games/library')).toBe('games-library');
    expect(pageIdFrom('/active-downloads', '?media=games')).toBe('games-downloads');
    expect(pageIdFrom('/automations', '?media=games')).toBe('games-automations');
    expect(pageIdFrom('/settings', '?media=games')).toBe('games-settings');
    // music's own pages are untouched
    expect(pageIdFrom('/active-downloads')).toBe('active-downloads');
  });

  it('every games page has help that points at the games article', () => {
    for (const id of [
      'games-dashboard',
      'games-library',
      'games-downloads',
      'games-settings',
      'games-issues',
    ]) {
      expect(registeredPageIds()).toContain(id);
      const help = pageHelpFor(id);
      expect(help.articles?.length ?? 0, id).toBeGreaterThan(0);
      expect(
        (help.articles ?? []).every((a) => a.id.startsWith('games-')),
        id,
      ).toBe(true);
    }
  });
});
