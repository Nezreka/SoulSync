/** the list of a person's equalizer curves, and the server that keeps it */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const server = vi.hoisted(() => ({
  curves: [] as { id: string; name: string; preampDb: number; filters: unknown[] }[],
  puts: [] as [string, { name: string }][],
  refuse: null as string | null,
}));
vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: () => ({ json: async () => ({ curves: server.curves }) }),
    put: async (url: string, { json }: { json: { name: string } }) => {
      if (server.refuse)
        throw Object.assign(new Error('400'), {
          response: { json: async () => ({ error: server.refuse }) },
        });
      server.puts.push([url, json]);
      return {};
    },
    delete: async () => {
      if (server.refuse) throw new Error('gone');
      return {};
    },
  },
}));

import { addCurve, editCurve, getActiveEqProfile, refreshCurves, resetEqForTests } from './eq';
import { curvesState, deleteCurve, keepCurve, loadCurves, resetCurvesForTests } from './eq-curves';

const curve = (id: string, name: string) => ({ id, name, preampDb: 0, filters: [] });

beforeEach(() => {
  vi.useFakeTimers();
  Object.assign(server, { curves: [], puts: [], refuse: null });
  resetEqForTests();
  resetCurvesForTests();
});
afterEach(() => vi.useRealTimers());

describe('the list of curves', () => {
  it('a drag is one save, of where it ended', async () => {
    for (const name of ['a', 'ab', 'abc']) keepCurve(curve('x', name));
    expect(curvesState().curves).toEqual([curve('x', 'abc')]);
    expect(server.puts).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1000);
    expect(server.puts).toEqual([
      ['player/eq-curves/x', { name: 'abc', preampDb: 0, filters: [] }],
    ]);
  });

  it('a change on its way isn’t undone by the server’s older list', async () => {
    server.curves = [curve('x', 'old'), curve('y', 'Beta')];
    keepCurve(curve('x', 'Alpha'));
    await loadCurves();
    expect(curvesState().curves.map((c) => c.name)).toEqual(['Alpha', 'Beta']);
  });

  it('says so when the server doesn’t keep it, and stops once it does', async () => {
    server.refuse = '60 curves are saved already: delete one first';
    keepCurve(curve('x', 'one'));
    await vi.advanceTimersByTimeAsync(1000);
    expect(curvesState().unsaved).toBe(server.refuse);
    server.refuse = null;
    keepCurve(curve('x', 'two'));
    await vi.advanceTimersByTimeAsync(1000);
    expect(curvesState().unsaved).toBeNull();
  });

  it('a delete that failed puts it back', async () => {
    server.curves = [curve('x', 'one')];
    await loadCurves();
    server.refuse = 'no';
    await deleteCurve('x');
    expect(curvesState().curves).toHaveLength(1);
    expect(curvesState().unsaved).toBeTruthy();
  });

  it('one changed on another device is that one here too', async () => {
    const mine = addCurve('Mine', -3, [{ on: true, kind: 'peak', freq: 100, gain: 2, q: 1 }]);
    await vi.advanceTimersByTimeAsync(1000);
    server.curves = [{ ...mine, name: 'Renamed', preampDb: -5 }];
    await refreshCurves();
    expect(getActiveEqProfile().curve).toMatchObject({ name: 'Renamed', preampDb: -5 });
    // and one that isn't in the list (another person's) goes on playing
    server.curves = [];
    await refreshCurves();
    expect(getActiveEqProfile().curve?.name).toBe('Renamed');
    editCurve({ name: 'Mine again' });
    expect(curvesState().curves.map((c) => c.name)).toEqual(['Mine again']);
  });
});
