import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { decodePng } from './assets.test';
import { buildKitbashCycle, seededRandom, type KitDistrictOpt } from './engine';
import {
  BUILTIN_SCENES,
  MAX_GLOW_POINTS,
  MAX_SCENE_DIM,
  MAX_SPRITE_COUNT,
  MAX_STAR_COUNT,
  parseManifest,
  sceneImages,
} from './scenes';

describe('the manifest', () => {
  it('keeps scenes that parse and drops the rest', () => {
    const scenes = parseManifest({
      version: 1,
      scenes: [BUILTIN_SCENES[0], { id: 4 }, null, 'nope'],
    });
    expect(scenes.map((s) => s.id)).toEqual(['city']);
    expect(parseManifest(null)).toEqual([]);
    expect(parseManifest({ scenes: 'no' })).toEqual([]);
  });

  it('drops a bad layer or sprite instead of letting it blank the saver', () => {
    const scenes = parseManifest({
      version: 1,
      scenes: [
        {
          id: 'mixed',
          name: 'Mixed',
          background: '#000',
          layers: [null, { image: 'a.png', speed: 3, height: 100 }, { image: 'b.png' }, 'nope'],
          sprites: [null, { image: 'c.png', width: 50, y: 0.5, speed: 10, count: 2 }],
        },
        // a scene whose only layer is junk has nothing to draw: it drops
        { id: 'hollow', name: 'Hollow', background: '#000', layers: [null], sprites: [] },
      ],
    });
    expect(scenes.map((s) => s.id)).toEqual(['mixed']);
    expect(scenes[0].layers.map((l) => l.image)).toEqual(['a.png']);
    expect(scenes[0].sprites.map((sp) => sp.image)).toEqual(['c.png']);
    // and what survives is always safe to enumerate art for
    expect(sceneImages(scenes[0])).toEqual(['a.png', 'c.png']);
  });

  it('a scene with layers: [null] alone never survives parsing', () => {
    expect(
      parseManifest({
        version: 1,
        scenes: [{ id: 'x', name: 'X', background: '#000', layers: [null], sprites: [null] }],
      }),
    ).toEqual([]);
  });

  it('drops a malformed audio block but keeps the scene silent, not broken', () => {
    const base = {
      id: 'quiet',
      name: 'Quiet',
      background: '#000',
      layers: [{ image: 'a.png', speed: 1, height: 10 }],
      sprites: [],
    };
    const [noChords] = parseManifest({ version: 1, scenes: [{ ...base, audio: {} }] });
    expect(noChords.audio).toBeUndefined();
    const [badWave] = parseManifest({
      version: 1,
      scenes: [{ ...base, audio: { wave: 'bogus', volume: 0.5, chords: [[220]] } }],
    });
    expect(badWave.audio).toBeUndefined();
    // junk chords drop out; the good ones stay
    const [someJunk] = parseManifest({
      version: 1,
      scenes: [
        {
          ...base,
          audio: { wave: 'sine', volume: 0.5, chords: [[220, 330], 'nope', [], [null], [440]] },
        },
      ],
    });
    expect(someJunk.audio?.chords).toEqual([[220, 330], [440]]);
  });

  it('the builtin scenes are the current launches, each with art to load', () => {
    expect(BUILTIN_SCENES.map((s) => s.id)).toEqual(['city', 'toybox']);
    for (const scene of BUILTIN_SCENES) {
      expect(scene.layers.length).toBeGreaterThan(0);
      expect(sceneImages(scene).length).toBeGreaterThan(0);
    }
  });

  it('the served manifest and the builtin fallback are the same scenes', () => {
    // the manifest is the source the apps and roku will read; the builtin
    // copy only covers a failed fetch. if they drift, the fallback quietly
    // becomes a different screensaver — pin them together.
    const raw = readFileSync(resolve(process.cwd(), 'static/screensaver/manifest.json'), 'utf8');
    const served = (JSON.parse(raw) as { scenes: unknown }).scenes;
    expect(served).toEqual(BUILTIN_SCENES);
    // and the served copy survives the manifest cleaner untouched
    expect(parseManifest(JSON.parse(raw))).toEqual(BUILTIN_SCENES);
  });

  it('the city runs two traffic lanes that cannot overlap', () => {
    const city = BUILTIN_SCENES[0];
    const cars = city.sprites.filter((sp) => sp.image === 'car.png');
    expect(cars).toHaveLength(2);
    const near = cars.find((sp) => sp.speed > 0)!;
    const far = cars.find((sp) => sp.speed < 0)!;
    // the near lane rides the street at full size; the far lane is
    // smaller, higher, fainter, and tinted back — per instance, from
    // its own muted palette, like the near lane's brighter one
    expect(near.groundOffset).toBe(2);
    expect(far.groundOffset).toBeGreaterThan(near.groundOffset ?? 0);
    expect(far.width).toBeLessThan(near.width);
    expect(far.tints?.length).toBeGreaterThanOrEqual(3);
    expect(near.tints?.length).toBeGreaterThanOrEqual(3);
    for (const lane of cars) expect(lane.minGap).toBeGreaterThan(0);
  });

  it('landmarks are rare visitors at layer depth, not tiling', () => {
    const city = BUILTIN_SCENES[0];
    const tower = city.sprites.find((sp) => sp.image === 'city-tower.png');
    // the bridge is not a visitor any more: it anchors the far
    // plane's waterfront district, guaranteed in every cycle — and
    // no timed sprite carries it, so it can never double up
    expect(city.sprites.some((sp) => sp.image === 'city-bridge.png')).toBe(false);
    const farWater = city.layers[2].kitbash?.districts?.find((d) => d.name === 'waterfront');
    expect(farWater?.gap?.art).toBe('city-bridge.png');
    expect(farWater?.gap?.water).toBe(true);
    // the tower rides the mid plane: v4 has five layers, and layer 4
    // is the front plane — at 4 it slid over the near skyline
    expect(tower?.layer).toBe(3);
    expect(tower?.speed).toBe(city.layers[3].speed);
    for (const hero of [tower]) {
      expect(hero?.spawnEveryMin).toBeGreaterThanOrEqual(120);
      expect(hero?.spawnEveryMax).toBeGreaterThan(hero?.spawnEveryMin ?? 0);
      expect(hero?.speed).toBeLessThanOrEqual(8);
    }
    // the street is drawn, not tiled: a band whose lamps pool light,
    // scrolling at the near plane's pace so traffic sits on it
    expect(city.street?.height).toBeGreaterThan(0);
    expect(city.street?.lampEvery).toBeGreaterThan(0);
    expect(city.street?.speed).toBe(city.layers[city.layers.length - 1].speed);
    // the long-loop landmarks ride their depth planes, minutes apart
    for (const name of [
      'lm-ferris.png',
      'lm-lighthouse.png',
      'lm-stadium.png',
      'lm-train.png',
      'lm-drivein.png',
    ]) {
      const lm = city.sprites.find((sp) => sp.image === name);
      expect(lm, name).toBeDefined();
      expect(lm?.layer).toBeDefined();
      expect(lm?.spawnEveryMin).toBeGreaterThanOrEqual(120);
      expect(lm?.spawnEveryMax).toBeGreaterThan(lm?.spawnEveryMin ?? 0);
    }
    // and the city has its haze band and its day-edge skies
    expect(city.fog?.[0].after).toBe(2);
    expect(city.skyDawn).toBeDefined();
    expect(city.skyDusk).toBeDefined();
  });

  it('the blimp stays small', () => {
    const blimp = BUILTIN_SCENES[0].sprites.find((sp) => sp.image === 'blimp.png');
    expect(blimp?.width).toBeLessThanOrEqual(220);
  });

  it('traffic is a mix of silhouettes and colors, not one repeated car', () => {
    const city = BUILTIN_SCENES[0];
    const cars = city.sprites.filter((sp) => sp.image === 'car.png');
    for (const lane of cars) {
      // sedan plus the wagon, the pickup and the cab, in both lanes
      expect(lane.images).toEqual(['car-wagon.png', 'car-pickup.png', 'car-taxi.png']);
      expect(sceneImages(city)).toContain('car-wagon.png');
      expect(sceneImages(city)).toContain('car-pickup.png');
      expect(sceneImages(city)).toContain('car-taxi.png');
    }
    const near = cars.find((sp) => sp.speed > 0)!;
    // the near lane wears a per-instance palette
    expect(near.tints?.length).toBeGreaterThanOrEqual(4);
  });

  it('the city gets its cameos: a hovering ufo, a hero, a balloon', () => {
    const city = BUILTIN_SCENES[0];
    const ufo = city.sprites.find((sp) => sp.image === 'ufo.png');
    expect(ufo?.hover).toBeGreaterThan(0);
    expect(ufo?.spawnEveryMin).toBeGreaterThanOrEqual(240);
    const hero = city.sprites.find((sp) => sp.image === 'superhero.png');
    expect(hero?.speed).toBeGreaterThanOrEqual(300);
    expect(hero?.spawnEveryMin).toBeGreaterThanOrEqual(420);
    const balloon = city.sprites.find((sp) => sp.image === 'balloon.png');
    expect(balloon?.spawnEveryMin).toBeGreaterThanOrEqual(360);
    expect(balloon?.spawnEveryMax).toBeLessThanOrEqual(600);
    // and the holiday visitors only fly in their season
    const sleigh = city.sprites.find((sp) => sp.image === 'sleigh.png');
    expect(sleigh?.holiday).toBe('christmas');
    expect(sleigh?.spawnEveryMin).toBeGreaterThanOrEqual(120);
    const bats = city.sprites.filter((sp) => sp.image === 'bat.png');
    expect(bats).toHaveLength(2);
    for (const bat of bats) {
      expect(bat.holiday).toBe('halloween');
      expect(bat.flutter).toBeGreaterThan(0);
    }
  });

  it('the density pass: bigger pools, smaller buildings, signature roofs split by plane', () => {
    const city = BUILTIN_SCENES[0];
    const bands = city.layers.slice(2).map((l) => l.kitbash!);
    // the pools grew: more parts to assemble variety from. the
    // roof floor is 11 on the far and mid bands since v5:
    // kb-roof-15 left the common pool for the near signature set
    // (it crowned two planes in one frame), and the near band's
    // pool grew past the old floor with it and the gargoyle
    for (const kb of bands) {
      expect(kb.bases.length).toBeGreaterThanOrEqual(24);
      expect(kb.mids.length).toBeGreaterThanOrEqual(27);
    }
    expect(bands[0].roofs.length).toBeGreaterThanOrEqual(11);
    expect(bands[1].roofs.length).toBeGreaterThanOrEqual(11);
    expect(bands[2].roofs.length).toBeGreaterThanOrEqual(12);
    // and the buildings shrank, so a screen holds more of them
    expect(bands[0].maxWidth).toBeLessThanOrEqual(200);
    expect(bands[1].maxWidth).toBeLessThanOrEqual(250);
    expect(bands[2].minWidth).toBeLessThan(200);
    expect(bands[0].maxHeight).toBeLessThanOrEqual(520);
    // signature roofs are partitioned: no plane's signature list
    // shares a piece with another plane's, so a distinctive roof
    // can never show twice in one screenful across planes
    const sig = bands.map((kb) => new Set(kb.signature?.roofs ?? []));
    for (let i = 0; i < sig.length; i++) {
      expect(sig[i].size).toBeGreaterThanOrEqual(3);
      for (let j = i + 1; j < sig.length; j++) {
        for (const f of sig[i]) expect(sig[j].has(f)).toBe(false);
      }
      // every signature roof is actually in its plane's pool
      for (const f of sig[i]) expect(bands[i].roofs).toContain(f);
    }
    // the big set-dressing roofs (garden, deco crown, landing
    // platform) roll on the near plane only, where their detail reads
    for (const f of ['kb-roof-10.png', 'kb-roof-13.png', 'kb-roof-07.png']) {
      expect(bands[2].roofs).toContain(f);
      expect(bands[0].roofs).not.toContain(f);
      expect(bands[1].roofs).not.toContain(f);
    }
    // and the blade-sign mid belongs to the mid plane alone
    expect(bands[1].mids).toContain('kb-mid-09.png');
    expect(bands[0].mids).not.toContain('kb-mid-09.png');
    expect(bands[2].mids).not.toContain('kb-mid-09.png');
    // the sidewalk is furnished, and the furniture loads with the scene
    expect(city.street?.props?.length).toBeGreaterThanOrEqual(4);
    for (const p of city.street?.props ?? []) {
      expect(sceneImages(city)).toContain(p.file);
      expect(p.every).toBeGreaterThan(800);
    }
  });

  it('street props draw at street scale, not building scale', () => {
    const city = BUILTIN_SCENES[0];
    // drawn height = the def's width times the real art's aspect.
    // the caps are set against the near plane's storey (a base
    // front's door runs ~55-60 units): a newsstand is a tall
    // kiosk (~85), a hydrant is knee-high (~28). the v4 widths
    // drew the newsstand 143 and the hydrant 55 — furniture the
    // size of the doors it stood beside. steam is vapour, not
    // furniture, and carries no cap.
    const caps: Record<string, number> = {
      'sp-newsstand.png': 92,
      'sp-hotdog.png': 110,
      'sp-hydrant.png': 34,
      'sp-mailbox.png': 46,
    };
    for (const p of city.street?.props ?? []) {
      const cap = caps[p.file];
      if (cap === undefined) continue;
      const img = decodePng(readFileSync(resolve(process.cwd(), 'static/screensaver', p.file)));
      const drawn = (p.width * img.height) / img.width;
      expect(drawn, `${p.file} draws ${drawn.toFixed(0)} units tall`).toBeLessThanOrEqual(cap);
    }
  });

  it('the promenade lamps stand lamp height at both ends of their gap range', () => {
    const city = BUILTIN_SCENES[0];
    // find the near waterfront gap and its two arts
    let gap: { minLength: number; maxLength: number; artAlt?: string } | undefined;
    for (const layer of city.layers) {
      for (const d of layer.kitbash?.districts ?? []) {
        if (d.gap?.art === 'lm-promenade.png') gap = d.gap;
      }
    }
    expect(gap).toBeDefined();
    expect(gap?.artAlt).toBe('lm-promenade-2.png');
    const loadArt = (file: string) => {
      const img = decodePng(readFileSync(resolve(process.cwd(), 'static/screensaver', file)));
      const { width: w, height: h, data } = img;
      const alphaAt = (x: number, y: number) => data[(y * w + x) * 4 + 3];
      // the deck line: the top of the solid block at the art's
      // bottom (deck, deck front and shadow band are one mass)
      let deckLine = h;
      for (let y = h - 1; y >= 0; y--) {
        let opaque = 0;
        for (let x = 0; x < w; x += 4) if (alphaAt(x, y) > 200) opaque++;
        if (opaque / Math.ceil(w / 4) < 0.85) {
          deckLine = y + 1;
          break;
        }
      }
      return { w, h, data, alphaAt, deckLine };
    };
    // drawn height = gap width * (lamp fraction of the art):
    // across the whole gap range a promenade lamp must stay a
    // lamp (140-150 at mid-range), never the two-storey tower
    // the old single-painting art drew at ~240-260
    const expectLamp = (file: string, lampArtH: number, artBand: [number, number], w: number) => {
      expect(lampArtH, `${file} lamp measures ${lampArtH} art px`).toBeGreaterThanOrEqual(
        artBand[0],
      );
      expect(lampArtH, `${file} lamp measures ${lampArtH} art px`).toBeLessThanOrEqual(artBand[1]);
      for (const gapW of [gap?.minLength ?? 0, gap?.maxLength ?? 0]) {
        const drawn = (gapW * lampArtH) / w;
        expect(
          drawn,
          `${file} lamp draws ${drawn.toFixed(0)} at gap ${gapW}`,
        ).toBeGreaterThanOrEqual(120);
        expect(drawn, `${file} lamp draws ${drawn.toFixed(0)} at gap ${gapW}`).toBeLessThanOrEqual(
          165,
        );
      }
    };
    // the alt art (lm-promenade-2.png): two ornate globe posts.
    // the globe's halo disc is hard-edged opaque art and the
    // highest warm thing in the piece (the booth's window sits
    // far lower, the telescope has no warm glass at all), so the
    // warm scan reads the lamp's full silhouette height: the art
    // was composed with the lamp at 313 of its 470 rows (deck
    // line 357, disc top 44)
    {
      const { w, h, data, deckLine } = loadArt('lm-promenade-2.png');
      let globeTop = h;
      for (let y = 0; y < h; y++) {
        let found = false;
        for (let x = 0; x < w; x++) {
          const i = (y * w + x) * 4;
          if (data[i + 3] > 200 && data[i] > 200 && data[i + 1] > 140 && data[i + 2] < 130) {
            found = true;
            break;
          }
        }
        if (found) {
          globeTop = y;
          break;
        }
      }
      expectLamp('lm-promenade-2.png', deckLine - globeTop, [290, 340], w);
    }
    // the primary art (lm-promenade.png): hanging lanterns on
    // T-posts, and the warm scan cannot read its lamp height —
    // the highest warm pixels in the piece are the sailboat
    // pennant flags (y 108) and the lantern glass sits lower
    // still (y 145-208). the lamp's height is its post: locate
    // the lantern glass (the largest warm cluster in the piece,
    // 3,133 warm px against a pennant's 808), widen its columns
    // by 90 to take in the post and top bar standing beside it,
    // and read the assembly's topmost opaque row — the post cap
    // at y 58, for a lamp of 299 art px. (a hand measure of the
    // same lamp read ~272, the bar's top edge without the cap;
    // the scan reads the cap, and either way the drawn lamp
    // lands in range at both gap ends.)
    {
      const { w, h, data, alphaAt, deckLine } = loadArt('lm-promenade.png');
      const warmAt = (x: number, y: number) => {
        const i = (y * w + x) * 4;
        return data[i + 3] > 200 && data[i] > 200 && data[i + 1] > 140 && data[i + 2] < 130;
      };
      const colWarm: number[] = Array.from({ length: w }, () => 0);
      const warmCols: number[] = [];
      for (let x = 0; x < w; x++) {
        for (let y = 0; y < h; y++) if (warmAt(x, y)) colWarm[x]++;
        if (colWarm[x] > 0) warmCols.push(x);
      }
      // group the warm columns (>3 clear columns splits a
      // cluster) and keep the cluster with the most warm pixels
      const groups: { count: number; x0: number; x1: number }[] = [];
      for (const x of warmCols) {
        const last = groups[groups.length - 1];
        if (last && x <= last.x1 + 3) {
          last.x1 = x;
          last.count += colWarm[x];
        } else {
          groups.push({ count: colWarm[x], x0: x, x1: x });
        }
      }
      const glass = groups.reduce((a, b) => (b.count > a.count ? b : a));
      const band0 = Math.max(0, glass.x0 - 90);
      const band1 = Math.min(w - 1, glass.x1 + 90);
      let postTop = h;
      for (let y = 0; y < h; y++) {
        let found = false;
        for (let x = band0; x <= band1; x++) {
          if (alphaAt(x, y) > 200) {
            found = true;
            break;
          }
        }
        if (found) {
          postTop = y;
          break;
        }
      }
      expectLamp('lm-promenade.png', deckLine - postTop, [280, 320], w);
    }
  });

  it('movie cameos visit rarely: the ape, the lizard, the far-lane cars', () => {
    const city = BUILTIN_SCENES[0];
    // the ape rides the mid plane like a landmark, minutes apart
    const ape = city.sprites.find((sp) => sp.image === 'cm-ape.png');
    expect(ape).toBeDefined();
    expect(ape?.layer).toBe(3);
    expect(ape?.speed).toBe(city.layers[3].speed);
    expect(ape?.spawnEveryMin).toBeGreaterThanOrEqual(420);
    // the lizard passes behind the far skyline, fading at the edges
    const lizard = city.sprites.find((sp) => sp.image === 'cm-lizard.png');
    expect(lizard).toBeDefined();
    expect(lizard?.layer).toBe(1);
    expect(lizard?.fade).toBe(true);
    expect(lizard?.spawnEveryMin).toBeGreaterThanOrEqual(480);
    // the movie cars share one far-lane visitor, a fresh one per visit
    const cameo = city.sprites.find((sp) => sp.image === 'car-time.png');
    expect(cameo).toBeDefined();
    expect(cameo?.images).toEqual(['car-ghost.png', 'car-mystery.png']);
    expect(cameo?.layer).toBe(4);
    expect(cameo?.groundOffset).toBe(46);
    expect(cameo?.spawnEveryMin).toBeGreaterThanOrEqual(300);
    // the season visitors: a plaza tree at christmas, a ghost at
    // halloween, each only in its season
    const tree = city.sprites.find((sp) => sp.image === 'lm-tree.png');
    expect(tree?.holiday).toBe('christmas');
    expect(tree?.layer).toBe(3);
    const ghost = city.sprites.find((sp) => sp.image === 'ghost.png');
    expect(ghost?.holiday).toBe('halloween');
    expect(ghost?.fade).toBe(true);
    expect(ghost?.spawnEveryMin).toBeGreaterThanOrEqual(200);
  });

  it('every scene stacks deep: many planes, far slower than near', () => {
    const city = BUILTIN_SCENES[0];
    // the city's skyline planes are kitbash assemblies now, not
    // strips: only the mountains and the horizon keep whole art
    expect(city.layers.map((l) => l.image)).toEqual([
      'mountains.png',
      'city-horizon.png',
      '',
      '',
      '',
    ]);
    for (const l of city.layers.slice(2)) expect(l.kitbash).toBeDefined();
    // parallax stays believable: speeds strictly rise toward the viewer
    const speeds = city.layers.map((l) => l.speed);
    expect(speeds).toEqual([...speeds].sort((a, b) => a - b));
    expect(new Set(speeds).size).toBe(speeds.length);
    // and so do the depth planes the grading melts toward the haze
    const depths = city.layers.map((l) => l.depth ?? -1);
    expect(depths).toEqual([...depths].sort((a, b) => a - b));
    // the horizon band is the twinkling one; traffic rides the near
    // plane, on the street the renderer draws at its feet
    expect(city.layers[1].twinkle).toBe(true);
    const cars = city.sprites.filter((sp) => sp.image === 'car.png');
    for (const lane of cars) expect(lane.layer).toBe(4);
  });
});

describe('the cleaning layer guards', () => {
  const base = {
    id: 'guarded',
    name: 'Guarded',
    background: '#101010',
    layers: [{ image: 'a.png', speed: 1, height: 10 }],
    sprites: [] as unknown[],
  };
  const glow = { points: [0.5], y: 0.9, radius: 40, color: '#ffdf9e', alpha: 0.2 };
  const parse = (scene: Record<string, unknown>) =>
    parseManifest({ version: 1, scenes: [{ ...base, ...scene }] })[0];

  it('drops junk colors everywhere the engine does math on them', () => {
    // a non-hex color reaches the hex helpers as NaN, and a NaN
    // gradient stop throws inside the frame loop — so no cleaned
    // scene may carry one, in any color field
    const scene = parse({
      sky: { from: 'sunset', to: '#123456' },
      skyDawn: { from: '#123456', to: 'purple' },
      skyDusk: { from: '#fff', to: '#654321' },
      fog: [{ after: 0, color: 'haze', alpha: 0.2, from: 0.5, to: 1 }],
      layers: [
        {
          image: 'a.png',
          speed: 1,
          height: 10,
          tint: 'sunset',
          tintAmount: 0.5,
          glow: { ...glow, color: '#fff' },
        },
      ],
      sprites: [
        { image: 's.png', width: 10, y: 0.5, speed: 5, count: 1, tint: 'red', tintAmount: 0.3 },
      ],
    });
    expect(scene.sky).toBeUndefined();
    expect(scene.skyDawn).toBeUndefined();
    expect(scene.skyDusk).toBeUndefined();
    expect(scene.fog).toBeUndefined();
    expect(scene.layers[0].tint).toBeUndefined();
    expect(scene.layers[0].glow).toBeUndefined();
    expect(scene.sprites[0].tint).toBeUndefined();
  });

  it('keeps valid hex colors untouched', () => {
    const scene = parse({
      sky: { from: '#0d0621', to: '#43257e' },
      skyDawn: { from: '#120b31', to: '#6d5ba6' },
      skyDusk: { from: '#170a38', to: '#8a4470' },
      fog: [{ after: 0, color: '#8a6fe0', alpha: 0.16, from: 0.58, to: 1 }],
      layers: [{ image: 'a.png', speed: 1, height: 10, tint: '#3a2470', tintAmount: 0.25, glow }],
      sprites: [
        { image: 's.png', width: 10, y: 0.5, speed: 5, count: 1, tint: '#43257e', tintAmount: 0.3 },
      ],
    });
    expect(scene.sky).toEqual({ from: '#0d0621', to: '#43257e' });
    expect(scene.skyDawn).toEqual({ from: '#120b31', to: '#6d5ba6' });
    expect(scene.skyDusk).toEqual({ from: '#170a38', to: '#8a4470' });
    expect(scene.fog?.[0].color).toBe('#8a6fe0');
    expect(scene.layers[0].tint).toBe('#3a2470');
    expect(scene.layers[0].glow?.color).toBe('#ffdf9e');
    expect(scene.sprites[0].tint).toBe('#43257e');
  });

  it('a junk backdrop falls back to black instead of dropping the scene', () => {
    expect(parse({ background: 'sunset' }).background).toBe('#000000');
    expect(parse({ background: '#abc' }).background).toBe('#abc');
    expect(parse({ background: '#150a33' }).background).toBe('#150a33');
  });

  it('caps absurd counts instead of allocating for them', () => {
    const scene = parse({
      stars: [{ count: 100000000, speed: 1, size: 2 }],
      layers: [
        {
          image: 'a.png',
          speed: 1,
          height: 10,
          glow: {
            ...glow,
            points: Array.from({ length: 1000 }, (_, i) => i / 1000),
          },
        },
      ],
      sprites: [{ image: 's.png', width: 10, y: 0.5, speed: 5, count: 100000000 }],
    });
    expect(scene.sprites[0].count).toBe(MAX_SPRITE_COUNT);
    expect(scene.stars?.[0].count).toBe(MAX_STAR_COUNT);
    expect(scene.layers[0].glow?.points).toHaveLength(MAX_GLOW_POINTS);
  });

  it('clamps a sprite layer into the scene layer range', () => {
    const sprite = { width: 10, y: 0.5, speed: 5, count: 1 };
    const scene = parse({
      layers: [
        { image: 'a.png', speed: 1, height: 10 },
        { image: 'b.png', speed: 1, height: 10 },
      ],
      sprites: [
        { ...sprite, image: 'lo.png', layer: -1 },
        { ...sprite, image: 'hi.png', layer: 99 },
        { ...sprite, image: 'ok.png', layer: 1 },
        { ...sprite, image: 'free.png' },
      ],
    });
    expect(scene.sprites.map((sp) => sp.layer)).toEqual([0, 1, 1, undefined]);
  });

  it('a visitor that cannot move is dropped, and a visitor is one of a kind', () => {
    const scene = parse({
      sprites: [
        // speed 0: it would spawn once and sit on stage forever
        {
          image: 'stuck.png',
          width: 10,
          y: 0.5,
          speed: 0,
          count: 1,
          spawnEveryMin: 10,
          spawnEveryMax: 20,
        },
        // hero-ness is per-instance: a pack would double-spawn the tower
        {
          image: 'trio.png',
          width: 10,
          y: 0.5,
          speed: 5,
          count: 3,
          spawnEveryMin: 10,
          spawnEveryMax: 20,
        },
        // a plain sprite may stand still; that is not a visitor's problem
        { image: 'still.png', width: 10, y: 0.5, speed: 0, count: 1 },
      ],
    });
    expect(scene.sprites.map((sp) => sp.image)).toEqual(['trio.png', 'still.png']);
    expect(scene.sprites[0].count).toBe(1);
  });

  it('the v4 fields round-trip: kitbash layers, depth, haze, street, jitter', () => {
    const kit = {
      bases: ['b1.png', 'b2.png'],
      mids: ['m1.png'],
      roofs: ['r1.png', 'r2.png'],
      minWidth: 120,
      maxWidth: 240,
      districts: [
        {
          name: 'old town',
          minLength: 900,
          maxLength: 1400,
          bases: ['b1.png'],
          heightScale: 0.6,
          gap: { minLength: 500, maxLength: 700, art: 'bridge.png', water: true },
        },
        { name: 'park', minLength: 800, maxLength: 1200, strip: 'park.png' },
      ],
    };
    const scene = parse({
      haze: '#2a1a5e',
      hazeAmount: 0.65,
      street: { height: 66, speed: 16, lampEvery: 300 },
      searchlights: true,
      layers: [
        { image: '', speed: 3, height: 400, depth: 0.25, kitbash: kit },
        { image: 'strip.png', speed: 1, height: 100, depth: 2 },
      ],
      sprites: [
        { image: 'car.png', width: 100, y: 'ground', speed: 90, count: 1, jitter: 0.8, depth: 0.9 },
      ],
    });
    expect(scene.haze).toBe('#2a1a5e');
    expect(scene.hazeAmount).toBe(0.65);
    expect(scene.street).toEqual({ height: 66, speed: 16, lampEvery: 300 });
    expect(scene.searchlights).toBe(true);
    expect(scene.layers[0].kitbash).toEqual(kit);
    expect(scene.layers[0].depth).toBe(0.25);
    // depth clamps into the plane range
    expect(scene.layers[1].depth).toBe(1);
    expect(scene.sprites[0].jitter).toBe(0.8);
    expect(scene.sprites[0].depth).toBe(0.9);
    // the kitbash layer's parts are art the loader must fetch —
    // including the districts' ground art
    expect(sceneImages(scene)).toEqual(
      expect.arrayContaining([
        'b1.png',
        'b2.png',
        'm1.png',
        'r1.png',
        'r2.png',
        'strip.png',
        'bridge.png',
        'park.png',
      ]),
    );
  });

  it('districts round-trip through the cleaner, and junk districts fall away', () => {
    const scene = parse({
      layers: [
        {
          image: '',
          speed: 3,
          height: 400,
          kitbash: {
            bases: ['b.png'],
            mids: ['m.png'],
            roofs: ['r.png'],
            minWidth: 100,
            maxWidth: 200,
            districts: [
              // a real district, with its scale clamped into range
              { name: 'tall town', minLength: 1000, maxLength: 2000, heightScale: 9 },
              // not districts: no name, backwards lengths, not an object
              { minLength: 100, maxLength: 200 },
              { name: 'backwards', minLength: 500, maxLength: 100 },
              'nope',
              // a gap with backwards lengths drops; the district stays
              {
                name: 'shore',
                minLength: 800,
                maxLength: 1600,
                gap: { minLength: 900, maxLength: 100 },
              },
            ],
          },
        },
      ],
    });
    expect(scene.layers[0].kitbash?.districts).toEqual([
      { name: 'tall town', minLength: 1000, maxLength: 2000, heightScale: 1.6 },
      { name: 'shore', minLength: 800, maxLength: 1600 },
    ]);
    // the city's skylines are districts all the way down: themed
    // sub-pools that stay inside their plane's pools, a park that
    // opens the near foreground, a promenade at the near waterfront
    const city = BUILTIN_SCENES[0];
    const bands = city.layers.slice(2).map((l) => l.kitbash!);
    for (const kb of bands) {
      expect(kb.districts?.length).toBeGreaterThanOrEqual(4);
      const names = kb.districts!.map((d) => d.name);
      for (const want of ['downtown', 'theater', 'brownstone', 'waterfront']) {
        expect(names).toContain(want);
      }
      for (const d of kb.districts!) {
        expect(d.maxLength).toBeGreaterThanOrEqual(d.minLength);
        // districts shrank with the v4 fix round's shorter cycles:
        // still substantial stretches of town, never slivers
        expect(d.minLength).toBeGreaterThanOrEqual(700);
        // district lists are written once and intersected with each
        // plane's pool at load: the contract is that every building
        // district can actually roll every kind on every plane it
        // rides (a strip district rolls no buildings at all)
        if (!d.strip) {
          for (const kind of ['bases', 'mids', 'roofs'] as const) {
            const sub = (d[kind] ?? []).filter((f) => kb[kind].includes(f));
            expect(sub.length, `${d.name} ${kind}`).toBeGreaterThanOrEqual(3);
          }
        }
        // heights step down as the town opens up
        if (d.name === 'waterfront') expect(d.heightScale).toBeLessThanOrEqual(0.6);
        if (d.name === 'downtown') expect(d.heightScale).toBeGreaterThan(1);
      }
    }
    const near = bands[2];
    expect(near.districts?.find((d) => d.name === 'park')?.strip).toBe('lm-park.png');
    const nearWater = near.districts?.find((d) => d.name === 'waterfront');
    expect(nearWater?.gap?.art).toBe('lm-promenade.png');
    // the near promenade alternates two variants down the cycle, so
    // one screenful never holds the same entrance twice, and its
    // water draws in front, over the street
    expect(nearWater?.gap?.artAlt).toBe('lm-promenade-2.png');
    expect(nearWater?.gap?.water).toBe(true);
    expect(nearWater?.gap?.front).toBe(true);
    // the mid waterfront carries its own ground now: a boardwalk
    // strip over its own water, with the far bridge beyond it
    const midWater = bands[1].districts?.find((d) => d.name === 'waterfront');
    expect(midWater?.gap).toBeDefined();
    expect(midWater?.gap?.art).toBe('lm-boardwalk.png');
    expect(midWater?.gap?.water).toBe(true);
    // the far waterfront's gap backs the bridge with a shore skyline
    const farWater = bands[0].districts?.find((d) => d.name === 'waterfront');
    expect(farWater?.gap?.art).toBe('city-bridge.png');
    expect(farWater?.gap?.backArt).toBe('city-shore.png');
    // and the district ground art loads with the scene
    for (const f of [
      'lm-park.png',
      'lm-promenade.png',
      'lm-promenade-2.png',
      'lm-boardwalk.png',
      'city-bridge.png',
      'city-shore.png',
    ]) {
      expect(sceneImages(city)).toContain(f);
    }
    // the retired two-face corner cafe is gone from every pool
    for (const kb of bands) expect(kb.bases).not.toContain('kb-base-05.png');
    expect(bands[0].bases).toContain('kb-base-27.png');
    // and the retired 3/4-view glass panel is gone from every roof
    // pool and every district's roofs: one perspective, flat frontal
    for (const kb of bands) {
      expect(kb.roofs).not.toContain('kb-roof-03.png');
      for (const d of kb.districts ?? []) {
        expect(d.roofs ?? []).not.toContain('kb-roof-03.png');
      }
    }
  });

  it('near-zero district and gap lengths floor up instead of hanging the builder', () => {
    // a hostile manifest of near-zero stretches: the cycle builder
    // lays districts out until it covers its minimum, and slivers
    // would keep it rolling effectively forever. the cleaner floors
    // every stretch to a real length before the builder ever sees it
    const scene = parse({
      layers: [
        {
          image: '',
          speed: 3,
          height: 400,
          kitbash: {
            bases: ['b.png'],
            mids: ['m.png'],
            roofs: ['r.png'],
            minWidth: 100,
            maxWidth: 200,
            districts: [
              { name: 'sliver', minLength: 0.001, maxLength: 0.002 },
              {
                name: 'shore sliver',
                minLength: 50,
                maxLength: 60,
                gap: { minLength: 3, maxLength: 9, art: 'w.png', water: true },
              },
            ],
          },
        },
      ],
    });
    const districts = scene.layers[0].kitbash?.districts ?? [];
    expect(districts).toHaveLength(2);
    for (const d of districts) {
      expect(d.minLength).toBeGreaterThanOrEqual(100);
      expect(d.maxLength).toBeGreaterThanOrEqual(d.minLength);
    }
    const gap = districts[1].gap;
    expect(gap).toBeDefined();
    expect(gap!.minLength).toBeGreaterThanOrEqual(250);
    expect(gap!.maxLength).toBeGreaterThanOrEqual(gap!.minLength);
    expect(gap!.art).toBe('w.png');
    expect(gap!.water).toBe(true);
  });

  it('roof width caps and rare roofs round-trip, and their junk falls away', () => {
    const scene = parse({
      layers: [
        {
          image: '',
          speed: 3,
          height: 400,
          kitbash: {
            bases: ['b.png'],
            mids: ['m.png'],
            roofs: ['r.png', 'fan.png'],
            minWidth: 100,
            maxWidth: 200,
            roofWidths: [
              { file: 'fan.png', frac: 0.55 },
              { file: 'fan.png', frac: 9 },
              { file: 42, frac: 0.5 },
              { frac: 0.5 },
              'nope',
            ],
            rareRoofs: ['fan.png', 42, null],
          },
        },
      ],
    });
    const kb = scene.layers[0].kitbash;
    expect(kb?.roofWidths).toEqual([
      { file: 'fan.png', frac: 0.55 },
      { file: 'fan.png', frac: 1 },
    ]);
    expect(kb?.rareRoofs).toEqual(['fan.png']);
    // the city carries the caps on every plane: the fan pair and
    // the machine housing never span their building
    const city = BUILTIN_SCENES[0];
    for (const l of city.layers.slice(2)) {
      const caps = new Map((l.kitbash?.roofWidths ?? []).map((r) => [r.file, r.frac]));
      expect(caps.get('kb-roof-22.png')).toBeLessThanOrEqual(0.55);
      expect(caps.get('kb-roof-12.png')).toBeLessThanOrEqual(0.55);
      expect(l.kitbash?.rareRoofs).toContain('kb-roof-16.png');
    }
  });

  it('runaway dimensions clamp to the scene ceiling instead of reaching the renderer', () => {
    // a hand-edited manifest with astronomical dimensions would hand
    // the renderer non-finite gradient coordinates, and a NaN stop
    // throws inside the frame loop: every dimension clamps on entry
    const scene = parse({
      street: { height: 1e308, speed: 16 },
      layers: [
        { image: 'a.png', speed: 1, height: 1e308 },
        {
          image: '',
          speed: 3,
          height: 400,
          kitbash: {
            bases: ['b.png'],
            mids: ['m.png'],
            roofs: ['r.png'],
            minWidth: 1e308,
            maxWidth: 1e308,
            maxHeight: 1e308,
          },
        },
      ],
    });
    expect(scene.street?.height).toBe(MAX_SCENE_DIM);
    expect(scene.layers[0].height).toBe(MAX_SCENE_DIM);
    const kit = scene.layers[1].kitbash;
    expect(kit?.minWidth).toBe(MAX_SCENE_DIM);
    expect(kit?.maxWidth).toBe(MAX_SCENE_DIM);
    expect(kit?.maxHeight).toBe(MAX_SCENE_DIM);
  });

  it('kitbash signs round-trip, and junk signs fall away', () => {
    const scene = parse({
      layers: [
        {
          image: '',
          speed: 3,
          height: 400,
          kitbash: {
            bases: ['b.png'],
            mids: ['m.png'],
            roofs: ['r.png'],
            minWidth: 100,
            maxWidth: 200,
            signs: [
              { file: 'b.png', text: 'SOULSYNC', color: '#8a2b23', y: 0.54, size: 0.075 },
              { file: 'r.png', text: 'HOTEL' },
              // not signs: no words, a novel, no file at all
              { file: 'b.png', text: '' },
              { file: 'b.png', text: 'this is far too long for a sign' },
              // a bad color drops off its sign, not the sign itself
              { file: 'b.png', text: 'OK', color: 'red' },
              { text: 'ORPHAN' },
              'nope',
            ],
          },
        },
      ],
    });
    expect(scene.layers[0].kitbash?.signs).toEqual([
      { file: 'b.png', text: 'SOULSYNC', color: '#8a2b23', y: 0.54, size: 0.075 },
      { file: 'r.png', text: 'HOTEL' },
      { file: 'b.png', text: 'OK' },
    ]);
    // the city's sign-bearing parts carry their words in every band
    const city = BUILTIN_SCENES[0];
    for (const l of city.layers.slice(2)) {
      const soul = l.kitbash?.signs?.find((s) => s.file === 'kb-base-04.png');
      expect(soul?.text).toBe('SOULSYNC');
    }
  });

  it('a kitbash layer with an empty pool drops, and junk fields fall away', () => {
    const scene = parse({
      haze: 'not-a-color',
      street: { height: -4, speed: 16 },
      layers: [
        {
          image: '',
          speed: 3,
          height: 400,
          kitbash: { bases: [], mids: ['m.png'], roofs: ['r.png'], minWidth: 10, maxWidth: 20 },
        },
        {
          image: '',
          speed: 3,
          height: 400,
          kitbash: {
            bases: ['b.png'],
            mids: ['m.png'],
            roofs: ['r.png'],
            minWidth: 300,
            maxWidth: 20,
          },
        },
        { image: 'ok.png', speed: 1, height: 50 },
      ],
    });
    expect(scene.haze).toBeUndefined();
    expect(scene.street).toBeUndefined();
    // both broken kitbash layers drop; the plain strip survives
    expect(scene.layers.map((l) => l.image)).toEqual(['ok.png']);
  });

  it('a gap-recurrence demand survives cleaning, clamped small', () => {
    const scene = parse({
      layers: [
        {
          image: '',
          speed: 3,
          height: 400,
          kitbash: {
            bases: ['b.png'],
            mids: ['m.png'],
            roofs: ['r.png'],
            minWidth: 10,
            maxWidth: 20,
            minGapSegments: 99,
          },
        },
        {
          image: '',
          speed: 3,
          height: 400,
          kitbash: {
            bases: ['b.png'],
            mids: ['m.png'],
            roofs: ['r.png'],
            minWidth: 10,
            maxWidth: 20,
            minGapSegments: -2,
          },
        },
      ],
    });
    // a recurrence demand is a handful of places, never a licence
    // to lay passes out all night — and a nonsense one drops off
    expect(scene.layers[0].kitbash?.minGapSegments).toBe(4);
    expect(scene.layers[1].kitbash?.minGapSegments).toBeUndefined();
  });

  it('glow never rides a variant-cycled layer', () => {
    // glow points are fractions of the base tile; the variant art
    // would put every pool of light in the wrong place
    const scene = parse({
      layers: [{ image: 'a.png', speed: 1, height: 10, variants: ['b.png'], glow }],
    });
    expect(scene.layers[0].variants).toEqual(['b.png']);
    expect(scene.layers[0].glow).toBeUndefined();
  });

  it('the sprite fields round-trip, and their junk drops off', () => {
    const full = {
      image: 'jelly.png',
      width: 100,
      y: 0.4,
      speed: 5,
      count: 2,
      images: ['jelly-b.png'],
      tints: ['#b84a6e', '#3f7fbf'],
      yJitter: 0.03,
      fade: true,
      hover: 4,
      flutter: 26,
      holiday: 'christmas',
    };
    const scene = parse({ sprites: [full] });
    expect(scene.sprites[0]).toEqual(full);
    // and the scene can enumerate every piece of art the sprite needs
    expect(sceneImages(scene)).toEqual(['a.png', 'jelly.png', 'jelly-b.png']);

    const junk = parse({
      sprites: [
        {
          image: 's.png',
          width: 10,
          y: 0.5,
          speed: 5,
          count: 1,
          images: ['ok.png', 7, ''],
          tints: ['#b84a6e', 'rose', '#fff'],
          hover: -3,
        },
      ],
    });
    const sp = junk.sprites[0];
    expect(sp.images).toEqual(['ok.png']);
    expect(sp.tints).toEqual(['#b84a6e']);
    expect(sp.hover).toBeUndefined();
  });

  it('layer twinkle round-trips', () => {
    const scene = parseManifest({
      scenes: [
        {
          id: 'deep',
          name: 'Deep',
          background: '#000',
          layers: [{ image: 'a.png', speed: 1, height: 10, twinkle: true }],
          sprites: [],
        },
        {
          id: 'junk',
          name: 'Junk',
          background: '#000',
          layers: [{ image: 'a.png', speed: 1, height: 10, twinkle: 'yes' }],
          sprites: [],
        },
      ],
    });
    expect(scene).toHaveLength(2);
    expect(scene[0].layers[0].twinkle).toBe(true);
    expect(scene[1].layers[0].twinkle).toBeUndefined();
  });
});

describe('the cycle lengths', () => {
  it('cycles come back around in minutes: the reachability bounds', () => {
    // one pass of a layer's stretches at the layer's speed is the
    // longest a viewer can wait for a place to come back around;
    // the v4 fix round shortened districts and zones until the
    // near planes — the ones a viewer lives in — cycle in roughly
    // five to seven minutes
    const passMinutes = (lengths: { minLength: number; maxLength: number }[], speed: number) => {
      const min = lengths.reduce((a, d) => a + d.minLength, 0) / speed / 60;
      const max = lengths.reduce((a, d) => a + d.maxLength, 0) / speed / 60;
      return { min, max, avg: (min + max) / 2 };
    };
    const city = BUILTIN_SCENES[0];
    // the DINER storefront is a signature base on every plane: it
    // repeated inside one frame in the v4-06 capture
    for (const layer of city.layers) {
      if (layer.kitbash) {
        expect(layer.kitbash.signature?.bases).toContain('kb-base-20.png');
      }
    }
    const nearCity = city.layers[4];
    const cityPass = passMinutes(nearCity.kitbash!.districts!, Math.abs(nearCity.speed));
    expect(cityPass.avg).toBeGreaterThanOrEqual(4.5);
    expect(cityPass.avg).toBeLessThanOrEqual(7.5);
    expect(nearCity.kitbash!.cycleMin).toBeLessThanOrEqual(4500);
    // every assembled layer carries a shortened cycle now
    for (const layer of city.layers) {
      if (!layer.kitbash) continue;
      expect(layer.kitbash.cycleMin).toBeDefined();
      expect(layer.kitbash.cycleMin!).toBeLessThan(6000);
    }
    // share is the other half of reachability: the far planes
    // crawl, so a hero place only exists for a viewer in
    // proportion to its slice of the cycle. the final fix round
    // fattened the heroes' slices — the far waterfront (bridge
    // included) now holds an outsized share of its far cycle, and
    // the near waterfront's promenade a real slice of the near one
    const avgLen = (d: { minLength: number; maxLength: number }) => (d.minLength + d.maxLength) / 2;
    const farCity = city.layers[2];
    const farDistricts = farCity.kitbash!.districts!;
    const farTotal = farDistricts.reduce((a, d) => a + avgLen(d), 0);
    const farWater = farDistricts.find((d) => d.name === 'waterfront')!;
    expect(avgLen(farWater) / farTotal).toBeGreaterThanOrEqual(0.4);
    expect(farWater.gap!.minLength).toBeGreaterThanOrEqual(1900);
    const nearDistricts = nearCity.kitbash!.districts!;
    const nearTotal = nearDistricts.reduce((a, d) => a + avgLen(d), 0);
    const nearWater = nearDistricts.find((d) => d.name === 'waterfront')!;
    expect(avgLen(nearWater) / nearTotal).toBeGreaterThanOrEqual(0.27);
    expect(nearWater.gap!.minLength).toBeGreaterThanOrEqual(700);
    // and the near waterfront's recurrence is demanded, not hoped
    // for: the near def makes the builder keep laying passes until
    // the promenade has opened up twice in the one cycle, so the
    // longest wait for the bay is one pass, never the whole cycle
    expect(nearCity.kitbash!.minGapSegments).toBe(2);
  });

  it('the built city cycles hold their water: promenade twice, boardwalk and bridge in every one', () => {
    // the defs promise water on all three planes; the promise that
    // matters is the built cycle's. two capture passes once
    // reported the promenade unreachable while every def looked
    // perfect on paper — so this builds all three kitbash planes
    // from the real defs with the real art sizes, translated the
    // way setScene translates them, and counts the water in what
    // actually comes out
    const artSize = (file: string) => {
      const buf = readFileSync(resolve(process.cwd(), 'static/screensaver', file));
      return { w: buf.readUInt32BE(16), h: buf.readUInt32BE(20) };
    };
    const city = BUILTIN_SCENES[0];
    const build = (layerIdx: number, seed: number) => {
      const def = city.layers[layerIdx];
      const kb = def.kitbash!;
      const idx = (files: string[] | undefined, pool: string[]) => {
        if (!files?.length) return undefined;
        const out = files.map((f) => pool.indexOf(f)).filter((i) => i >= 0);
        return out.length ? out : undefined;
      };
      const districts: KitDistrictOpt[] = (kb.districts ?? []).map((d) => {
        const o: KitDistrictOpt = { name: d.name, minLength: d.minLength, maxLength: d.maxLength };
        const b = idx(d.bases, kb.bases);
        if (b) o.bases = b;
        const m = idx(d.mids, kb.mids);
        if (m) o.mids = m;
        const r = idx(d.roofs, kb.roofs);
        if (r) o.roofs = r;
        if (d.heightScale !== undefined) o.heightScale = d.heightScale;
        if (d.strip) o.strip = d.strip;
        if (d.gap) o.gap = d.gap;
        return o;
      });
      return buildKitbashCycle(
        {
          bases: kb.bases.map(artSize),
          mids: kb.mids.map(artSize),
          roofs: kb.roofs.map(artSize),
        },
        {
          minWidth: kb.minWidth,
          maxWidth: kb.maxWidth,
          targetHeight: def.height,
          maxHeight: kb.maxHeight,
          districts,
          cycleMin: kb.cycleMin,
          minGapSegments: kb.minGapSegments,
        },
        seededRandom(seed * 999 + 7),
      );
    };
    for (const seed of [1, 2, 3, 4, 5, 6]) {
      // near: the promenade, front water over the street, twice in
      // every cycle, both of its arts across the two visits
      const near = build(4, seed);
      const proms = near.opens.filter((o) => o.water && o.front);
      expect(proms.length, `near seed ${seed}`).toBeGreaterThanOrEqual(2);
      for (const p of proms) expect(p.w).toBeGreaterThanOrEqual(700);
      expect(new Set(proms.map((o) => o.art)).size).toBeGreaterThanOrEqual(2);
      // mid: the boardwalk over its own water, in every cycle
      const mid = build(3, seed);
      const boards = mid.opens.filter((o) => o.water);
      expect(boards.length, `mid seed ${seed}`).toBeGreaterThanOrEqual(1);
      for (const b of boards) expect(b.w).toBeGreaterThanOrEqual(500);
      // far: the bridge gap, in every cycle
      const far = build(2, seed);
      const bridges = far.opens.filter((o) => o.water);
      expect(bridges.length, `far seed ${seed}`).toBeGreaterThanOrEqual(1);
      for (const b of bridges) expect(b.w).toBeGreaterThanOrEqual(1900);
      // and on no plane does a front ever stand in the water
      for (const cycle of [near, mid, far]) {
        for (const o of cycle.opens) {
          for (const b of cycle.buildings) {
            expect(b.x + b.w <= o.x || b.x >= o.x + o.w).toBe(true);
          }
        }
      }
    }
  });
});
