import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Milkdrop, MilkdropState } from '../lib/milkdrop/milkdrop';

import { loadDock } from './dock-player';

/**
 * milkdrop in the dock: it paints through lib/milkdrop, and its row under the
 * visuals shows the preset, the ones around it, favourites and the pace.
 */

const el = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
let state: MilkdropState;
let tell: () => void;
const md = {
  paint: vi.fn(),
  next: vi.fn(),
  previous: vi.fn(),
  toggleFavourite: vi.fn(),
  setEvery: vi.fn(),
  setOnlyFavourites: vi.fn(),
  getState: () => state,
  subscribe: vi.fn((l: () => void) => {
    tell = l;
    return () => true;
  }),
};

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  state = {
    status: 'on',
    name: 'Geiss - Desert Rose 2',
    favourite: false,
    every: 30,
    onlyFavourites: false,
    favourites: 0,
  };
  window.SoulSyncMilkdrop = md as unknown as Milkdrop;
});
afterEach(() => {
  delete window.SoulSyncMilkdrop;
  document.body.innerHTML = '';
});

describe('milkdrop in the dock', () => {
  it('shows its row only while it is the visual', () => {
    const dock = loadDock();
    dock.run("npv2SetTheme('aurora')");
    expect(el('np-v2-milkdrop').classList.contains('hidden')).toBe(true);
    dock.run("npv2SetTheme('milkdrop')");
    expect(el('np-v2-milkdrop').classList.contains('hidden')).toBe(false);
    expect(el('np-v2-milkdrop-name').textContent).toBe('Geiss - Desert Rose 2');
    dock.run("npv2SetTheme('none')");
    expect(el('np-v2-milkdrop').classList.contains('hidden')).toBe(true);
  });

  it('steps, keeps favourites and sets the pace', () => {
    const dock = loadDock();
    dock.run("npv2SetTheme('milkdrop'); npv2SetTheme('milkdrop')");
    expect(md.subscribe).toHaveBeenCalledTimes(1);
    el('np-v2-milkdrop-next').click();
    el('np-v2-milkdrop-prev').click();
    el('np-v2-milkdrop-fav').click();
    expect(md.next).toHaveBeenCalledTimes(1);
    expect(md.previous).toHaveBeenCalledTimes(1);
    expect(md.toggleFavourite).toHaveBeenCalledTimes(1);
    const every = el<HTMLSelectElement>('np-v2-milkdrop-every');
    expect(every.value).toBe('30');
    every.value = 'song';
    every.dispatchEvent(new Event('change'));
    every.value = '0';
    every.dispatchEvent(new Event('change'));
    expect(md.setEvery.mock.calls).toEqual([['song'], [0]]);
    expect(el<HTMLInputElement>('np-v2-milkdrop-only').disabled).toBe(true);
    state = { ...state, favourite: true, favourites: 1 };
    tell();
    expect(el('np-v2-milkdrop-fav').getAttribute('aria-pressed')).toBe('true');
    expect(el<HTMLInputElement>('np-v2-milkdrop-only').disabled).toBe(false);
  });

  it('says so where it cannot run', () => {
    state = { ...state, status: 'failed', name: '' };
    const dock = loadDock();
    dock.run("npv2SetTheme('milkdrop')");
    expect(el('np-v2-milkdrop-name').textContent).toContain('WebGL 2');
    expect(el<HTMLButtonElement>('np-v2-milkdrop-next').disabled).toBe(true);
  });

  it('paints through the engine, or aurora where the page has none', () => {
    const dock = loadDock();
    dock.run('window.__aurora = 0; NPV2_PAINT.aurora = () => { window.__aurora += 1; }');
    dock.run('window.__ctx = { fillRect: () => (window.__dimmed = (window.__dimmed || 0) + 1) }');
    dock.run('NPV2_PAINT.milkdrop(window.__ctx, 10, 10, NPV2_VIZ)');
    expect(dock.run('window.__dimmed')).toBe(1);
    // on its own, nothing to read over it
    dock.run('npv2VisualsModeOn = () => true');
    dock.run('NPV2_PAINT.milkdrop(window.__ctx, 10, 10, NPV2_VIZ)');
    expect(dock.run('window.__dimmed')).toBe(1);
    expect(md.paint).toHaveBeenCalledTimes(2);
    expect(dock.run('window.__aurora')).toBe(0);
    (md.paint.mock.calls[0][4] as () => void)();
    expect(dock.run('window.__aurora')).toBe(1);
    delete window.SoulSyncMilkdrop;
    dock.run('NPV2_PAINT.milkdrop({}, 10, 10, NPV2_VIZ)');
    expect(dock.run('window.__aurora')).toBe(2);
  });
});
