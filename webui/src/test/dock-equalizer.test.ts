import { act, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { close, dockEqualizer, installDockEqualizer } from '../features/equalizer/dock';
import {
  getActiveEqProfile,
  resetEqForTests,
  setEffects,
  setEqBand,
} from '../routes/player/-engine/eq';
import { loadDock } from './dock-player';

/**
 * the dock's equalizer is /player's: its button opens the same panel, and the
 * sliders the theater once had of its own are carried over.
 */

/** the two scripts load in either order: whoever comes second joins them */
const start = (dockFirst = true) => {
  const dock = loadDock();
  dock.run('window.npv2SyncEqualizer = npv2SyncEqualizer');
  if (!dockFirst) installDockEqualizer();
  dock.run('npv2Init()');
  if (dockFirst) installDockEqualizer();
  return dock;
};
const button = () => document.getElementById('np-v2-eq-btn')!;

beforeEach(() => {
  localStorage.clear();
  resetEqForTests();
});
afterEach(() => {
  act(() => close());
  delete window.SoulSyncEqualizer;
  delete window.npv2SyncEqualizer;
  vi.unstubAllGlobals();
});

describe('the dock’s equalizer', () => {
  it('its button opens the panel, and a second press closes it', async () => {
    start();
    button().click();
    await screen.findByRole('region', { name: 'Equalizer' });
    // it takes the focus a moment after it shows
    await waitFor(() =>
      expect(document.activeElement?.closest('[data-popover-layer]')).not.toBeNull(),
    );
    act(() => button().click());
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Equalizer' })).toBeNull());
    expect(dockEqualizer.isOpen()).toBe(false);
  });

  it('shift and click turns it on and off, and the settings follow', () => {
    start();
    const press = () => button().dispatchEvent(new MouseEvent('click', { shiftKey: true }));
    press();
    expect(getActiveEqProfile().enabled).toBe(true);
    expect(button().getAttribute('aria-pressed')).toBe('true');
    const on = document.getElementById('np-v2-eq-toggle') as HTMLInputElement;
    expect(on.checked).toBe(true);
    press();
    expect(on.checked).toBe(false);
    // set in /player meanwhile
    setEqBand(0, 3);
    expect(on.checked).toBe(true);
    expect(document.getElementById('np-v2-eq-name')!.textContent).toBe('Custom');
  });

  it('shows it’s on for an effect alone, and the reset puts that back too', () => {
    start();
    setEffects({ room: 40 });
    expect(dockEqualizer.isHeard()).toBe(true);
    expect(button().getAttribute('aria-pressed')).toBe('true');
    expect((document.getElementById('np-v2-eq-toggle') as HTMLInputElement).checked).toBe(false);
    dockEqualizer.reset();
    expect(dockEqualizer.isHeard()).toBe(false);
    expect(button().getAttribute('aria-pressed')).toBe('false');
  });

  it.each([true, false])('carries over the sliders it had, once', (dockFirst) => {
    localStorage.setItem('soulsync-npv2-eq-on:default', '1');
    localStorage.setItem('soulsync-npv2-eq-preset:default', 'Jazz');
    localStorage.setItem('soulsync-npv2-eq-gains:default', '[3,2,1,0,0,0,1,2,3,2]');
    start(dockFirst);
    expect(getActiveEqProfile()).toMatchObject({ enabled: true, presetId: 'jazz' });
    expect(localStorage.getItem('soulsync-npv2-eq-gains:default')).toBeNull();
    expect(document.getElementById('np-v2-eq-name')!.textContent).toBe('Jazz');
  });
});
