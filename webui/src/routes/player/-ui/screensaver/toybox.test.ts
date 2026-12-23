import { readFileSync, readdirSync } from 'node:fs';
import { describe, expect, it, vi } from 'vitest';

import scores from '../../../../../static/screensaver/scores.json';
import { BUILTIN_SCENES, loadScenes, playbackScene, playbackImages } from './scenes';
import { arrangements } from './scores';
import { marbleRun, toyLap, toyRoute } from './toybox';

describe("Toybox '98", () => {
  const scene = BUILTIN_SCENES.find((sc) => sc.id === 'toybox')!;
  it('loads the whole shelf from the player and embedded TV catalog, even in winter', () => {
    const files = readdirSync('static/screensaver')
      .filter((file) => file.startsWith('toy-'))
      .sort();
    expect(files).toHaveLength(10);
    for (const file of files)
      expect(readFileSync('static/screensaver/' + file).toString('ascii', 8, 12)).toBe('WEBP');
    expect(playbackImages(playbackScene(scene)).sort()).toEqual(files);
    expect(playbackImages(playbackScene(scene), 'christmas').sort()).toEqual(files);
  });
  const old = (id: string) => ({
    id,
    name: id,
    background: '#000000',
    layers: [{ image: id + '.png', height: 330, speed: 4 }],
    sprites: [],
  });
  it('retires the old routes even if a TV still has the previous catalog cached', async () => {
    vi.stubGlobal('fetch', async () => ({
      ok: true,
      json: async () => ({ scenes: [BUILTIN_SCENES[0], old('sea'), old('voyage')] }),
    }));
    try {
      expect((await loadScenes()).map((s) => s.id)).toEqual(['city', 'toybox']);
    } finally {
      vi.unstubAllGlobals();
    }
  });
  it('keeps all the old scores selectable alongside its music box melody', () => {
    const [original, ...extra] = arrangements(scene.id, scene.audio!);
    expect(original.melody?.length).toBe(scene.audio!.chords.length);
    expect(extra.map((s) => s.title)).toEqual(
      [
        ['Deep Sea', ...scores.sea.map((s) => s.title)],
        ['Voyage', ...scores.voyage.map((s) => s.title)],
      ].flat(),
    );
    expect(new Set(extra.map((s) => s.title)).size).toBe(extra.length);
  });
  it('gives each passage as much time as its adjacent set', () => {
    expect(new Set(toyRoute).size).toBe(12);
    expect(toyLap).toBe(480);
  });
  it('rolls downhill and depresses the left end before the duck leaves the right', () => {
    const start = marbleRun(0),
      half = marbleRun(1.5),
      edge = marbleRun(3);
    expect(half.x - start.x).toBeCloseTo((edge.x - start.x) / 4);
    expect(edge.y - start.y).toBeCloseTo(157);
    const impact = marbleRun(3.3);
    expect(impact.y).toBeGreaterThan(edge.y);
    expect(impact.x).toBeLessThan(362);
    expect(impact.leap).toBe(0);
    expect(marbleRun(3.55).angle).toBeLessThan(0);
    expect(marbleRun(4.345).leap).toBeCloseTo(1);
    expect(marbleRun(6.7).angle).toEqual(start.angle);
    expect(marbleRun(9)).toEqual(start);
  });
  it('never jumps the visible marble across an impact or a cycle boundary', () => {
    for (let i = 1; i < 910; i++) {
      const a = marbleRun((i - 1) / 100),
        b = marbleRun(i / 100);
      if (a.visibility || b.visibility) expect(Math.hypot(b.x - a.x, b.y - a.y)).toBeLessThan(12);
    }
  });
});
