import { expect, it, vi } from 'vitest';

import { captureAxis, rightStick, saveStick } from './right-stick';

it('maps alternate and inverted axes, persists locally and resets', async () => {
  const rest = [0, 0, -1, 0, 0, 0];
  const pad = { id: 'test', mapping: '' as const, axes: [1, 1, -1, 0, -1, 0.8] };
  const x = captureAxis(rest, [0, 0, -1, 0, -1, 0])!;
  const y = captureAxis(rest, [0, 0, -1, 0, 0, 1], x.index)!;
  expect(rightStick(pad)).toEqual([-1, 0]);
  expect(saveStick(pad, { x, y })).toBe(true);
  expect(rightStick(pad)).toEqual([1, 0.8]);
  vi.resetModules();
  expect((await import('./right-stick')).rightStick(pad)).toEqual([1, 0.8]);
  expect(rightStick({ ...pad, mapping: 'standard' })).toEqual([-1, 0]);
  saveStick(pad, null);
  expect(rightStick(pad)).toEqual([-1, 0]);
});

it('ignores left stick, resting triggers, drift, diagonal and repeated axes', () => {
  const rest = [0, 0, -1, 0, 0];
  expect(captureAxis(rest, [1, 1, 1, 0.1, 0])).toBeNull();
  expect(captureAxis(rest, [0, 0, -1, 0.7, 0.7])).toBeNull();
  expect(captureAxis(rest, [0, 0, -1, 1, 0], 3)).toBeNull();
  expect(rightStick({ id: 'standard', mapping: 'standard', axes: [1, 1, -0.4, 0.9] })).toEqual([
    -0.4, 0.9,
  ]);
});
