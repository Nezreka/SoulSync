// bake_world.mjs: renders soul city's static world into tiles with the web's
// own renderer, so the roku draws the same streets the web player does.
//
// the web draws the city fresh every frame (journey.ts city()). most of it
// never moves relative to the street: facades, the bay, the bridges, the
// farms, the road and its furniture. that part is drawn here once, a tile
// at a time, with the clock frozen, and the roku scrolls the tiles. the
// parts that move on their own (traffic, trains, the ufo, sky traffic,
// lamp light, the lighthouse and the liner) are left out of the bake and
// drawn by the apps as nodes (docs/screensaver-rendering.md, "The TV apps' pack").
//
// two layers, in the web's draw order:
//   water  the bays (water, banks, inlets, boats), drawn before the
//          lighthouse and the liner; night and day variants
//   world  everything else on the street plane, night lighting with the
//          lamp light taken out (the roku lights the lamps itself)
//
// usage (from the checkout; ci and the docker image run it):
//   node scripts/screensaver_pack/bake_world.mjs <soulsync checkout> <out dir>
// needs the checkout's webui/node_modules (rolldown, playwright + chromium).
// writes <out>/raw/<layer>-<variant>-<tile>.png at 1:1 scene pixels and
// <out>/raw/bake.json. scripts/screensaver_pack/pack.py crops, scales and packs them.

import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const [, , checkout, outDir] = process.argv;
if (!checkout || !outDir) {
  console.error('usage: node bake_world.mjs <soulsync checkout> <out dir>');
  process.exit(2);
}
const webui = path.join(checkout, 'webui');
const saver = path.join(webui, 'src/routes/player/-ui/screensaver');
const art = path.join(webui, 'static/screensaver');
const work = path.join(outDir, 'src');
const raw = path.join(outDir, 'raw');
fs.mkdirSync(work, { recursive: true });
fs.mkdirSync(raw, { recursive: true });

// one tile is 1080 scene px: a lap (6 districts x 6480) is exactly 36 tiles
export const TILE = 1080;
// the frozen clock every tile is drawn at, so a window or a ripple that
// crosses a tile edge is the same on both sides of it
const FROZEN = 600;
// the seed the bake rolls its variants with; the roku reads it from the pack
// so its own encounters (the ufo's cow) land on the same animals
const SEED = 7;

// ── a patched copy of the renderer ────────────────────────────────────
// each patch must match exactly once: a renamed line in the web source
// fails the bake instead of quietly baking a moving thing into the street
const patches = {
  'journey.ts': [
    // walkers move along the sidewalk: the roku walks them
    ['  person(x: number, y: number, i: number) {\n', '  person(x: number, y: number, i: number) {\n    if ((globalThis as any).BAKE) return;\n'],
    // the pony trots at its own pace across the pasture
    ['  pony(x: number, y: number, t: number) {\n', '  pony(x: number, y: number, t: number) {\n    if ((globalThis as any).BAKE) return;\n'],
    // lamp light flickers and fades with daylight: the roku lights it
    ["      this.cutout('lamps', rect, x + [0, 100, 128][kind] * scale, 957, rect[2] * scale);\n",
      "      this.cutout('lamps', rect, x + [0, 100, 128][kind] * scale, 957, rect[2] * scale);\n      if ((globalThis as any).BAKE) continue;\n"],
    // the castle hill and the cove cabin slide at their own parallax
    ['    const hill = x + 2460', '    if (!(globalThis as any).BAKE) {\n    const hill = x + 2460'],
    ['    c.globalAlpha = 1;\n    // The ridge art ends at deck level.', '    }\n    c.globalAlpha = 1;\n    // The ridge art ends at deck level.'],
    // the express runs its own timetable
    ['    if (head < w && head + 380 + coaches * 384 > 0) {', '    if (!(globalThis as any).BAKE && head < w && head + 380 + coaches * 384 > 0) {'],
    // the lighthouse and the liner hold their place on screen as the bay passes
    ['    if (beacon) {\n      const { depth, dx, y: v, targetX, targetY, opacity } = beaconSweep',
      '    if ((globalThis as any).BAKE) {\n      // drawn on the roku\n    } else if (beacon) {\n      const { depth, dx, y: v, targetX, targetY, opacity } = beaconSweep'],
    // ripples drift by the screen in the web; anchor them to the water so a
    // tile doesn't repeat its neighbour's ripples
    ['      const u = mod(hash(i) * 6200 - t * (6 + depth * 15), 6200) - 120;',
      '      const u = mod(hash(i) * 6200 - ((globalThis as any).BAKE ? (globalThis as any).BAKE.scroll : t * (6 + depth * 15)), 6200) - 120;'],
  ],
  'city-life.ts': [
    // the saucer and its cow: the roku flies them
    ['      if (chosen && Math.abs(age) < 14) {', '      if ((globalThis as any).BAKE && chosen) continue;\n      if (chosen && Math.abs(age) < 14) {'],
  ],
};
for (const f of ['journey.ts', 'city-life.ts', 'expeditions.ts', 'holidays.ts', 'weather.ts']) {
  let text = fs.readFileSync(path.join(saver, f), 'utf8').replace(/\r\n/g, '\n');
  text = text.replaceAll('../../../../../static/screensaver/journey.json', './journey.json');
  for (const [from, to] of patches[f] ?? []) {
    const n = text.split(from).length - 1;
    if (n !== 1) throw new Error(`patch for ${f} matched ${n} times: ${from.slice(0, 60)}`);
    text = text.replace(from, to);
  }
  fs.writeFileSync(path.join(work, f), text);
}
fs.copyFileSync(path.join(art, 'journey.json'), path.join(work, 'journey.json'));
fs.writeFileSync(
  path.join(work, 'entry.ts'),
  "import * as journey from './journey';\nimport * as life from './city-life';\nimport plan from './journey.json';\n(window as any).SS = { journey, life, plan };\n",
);

// ── bundle it ─────────────────────────────────────────────────────────
// SOULSYNC_NODE_MODULES points at another checkout's webui/node_modules
// (a worktree without its own install)
const modules = process.env.SOULSYNC_NODE_MODULES || path.join(webui, 'node_modules');
const { rolldown } = await import(pathToFileURL(path.join(modules, 'rolldown/dist/index.mjs')).href);
const bundle = await rolldown({ input: path.join(work, 'entry.ts') });
await bundle.write({ file: path.join(work, 'bundle.js'), format: 'iife' });
await bundle.close();

// ── draw the tiles ────────────────────────────────────────────────────
const { chromium } = await import(pathToFileURL(path.join(modules, 'playwright/index.mjs')).href);
// --disable-dev-shm-usage: a container's /dev/shm is 64 MB, too small for the canvas
const browser = await chromium.launch({ args: ['--allow-file-access-from-files', '--disable-dev-shm-usage'] });
const page = await (await browser.newContext({ viewport: { width: TILE, height: 1080 } })).newPage();
page.on('console', (m) => console.log('page:', m.text()));
page.on('pageerror', (e) => console.log('page error:', e.message));
await page.goto(pathToFileURL(path.join(art, 'journey.json')).href);
await page.setContent(`<canvas id="c" width="${TILE}" height="1080"></canvas>`);
await page.addScriptTag({ path: path.join(work, 'bundle.js') });
const plan = JSON.parse(fs.readFileSync(path.join(art, 'journey.json'), 'utf8'));
const lap = plan.route.length * plan.block;
const tiles = lap / TILE;
if (!Number.isInteger(tiles)) throw new Error(`a lap (${lap}) is not a whole number of tiles`);

await page.evaluate(async ({ base, files, seed }) => {
  const S = window.SS;
  const map = new Map();
  await Promise.all(files.map((f) => new Promise((ok) => {
    const img = new Image();
    img.onload = () => { map.set(f, img); ok(); };
    img.onerror = () => ok();
    img.src = base + f;
  })));
  const c = document.getElementById('c').getContext('2d');
  window.J = new S.journey.Journey(c, map, seed);
  // road() also stamps the city scene's sidewalk props (manifest art, not
  // journey.json's): load them too or downtown's sidewalks come out bare
}, { base: pathToFileURL(art).href + '/', files: [...plan.art, 'sp-hotdog.png', 'sp-hydrant.png', 'sp-mailbox.png', 'sp-newsstand.png'], seed: SEED });

const made = [];
for (let k = 0; k < tiles; k++) {
  for (const [layer, variant] of [['water', 'night'], ['water', 'day'], ['world', 'night']]) {
    const url = await page.evaluate(({ scroll, w, layer, variant, T }) => {
      const S = window.SS, j = window.J, c = j.c, plan = S.plan;
      const { district } = S.journey;
      const spacing = plan.block, block = spacing - plan.buffer;
      globalThis.BAKE = { scroll };
      c.setTransform(1, 0, 0, 1, 0, 0);
      c.globalAlpha = 1;
      c.clearRect(0, 0, w, 1080);
      j.time = T;
      j.weather = null;
      j.holiday = null;
      j.windSign = 1;
      // the day bake takes the clear noon value city() computes (clouds 0.28)
      j.daylight = variant === 'day' ? 1 - 0.28 * 0.55 : 0;
      j.reflectionStrength = 0;
      j.title = '';
      j.banners = [];
      c.save();
      const first = Math.floor(scroll / spacing), last = Math.floor((scroll + w) / spacing);
      if (layer === 'water') {
        for (let i = first - 1; i <= last + 1; i++) {
          const x = i * spacing - scroll, d = district(i);
          if ((d === 'beacon' || d === 'cruise') && x < w + plan.coastOverlap && x + block > -plan.coastOverlap)
            j.bay(x, d === 'beacon', w, undefined);
        }
      } else {
        // city()'s street plane, in its order, minus what moves on its own
        j.strips(scroll, w, false);
        for (let i = first; i <= last; i++) {
          const x = i * spacing - scroll, d = district(i);
          const lapN = Math.floor(scroll / (spacing * plan.route.length));
          if (d === 'highway') {
            j.railway(x, w);
            j.billboard(x + 570, 524, lapN * 3 + 1, 947);
            j.billboard(x + 2890, 530, lapN * 3 + 2, 947);
          }
          if (d === 'valley') j.farm(x, w, i);
          if (d === 'downtown') {
            S.life.lookout(j, x + 1290, 434, i);
            if (S.life.encounter(i + 19, j.seed) < 0.6) j.cutout('cameos', plan.cameos[0], x + 1491, 647, 67);
            j.glow(x + 957, 777, 240, '#ff965522');
            j.glow(x + 1590, 778, 136, '#ff58ce' + (32 + 19).toString(16));
          } else if (d === 'neighborhood') {
            j.cutout('cameos', plan.cameos[2], x + 1775, 942, 70);
          }
          if (d === 'beacon' || d === 'cruise') j.bridge(x, w, i);
        }
        for (let i = first - 1; i <= last + 1; i++) {
          const zone = district(i);
          S.life.greenway(j, i * spacing - scroll + block, w, i, T);
          if (zone !== 'beacon' && zone !== 'cruise') continue;
          const origin = i * spacing - scroll;
          j.approach(origin, w, 1, zone === 'beacon' ? 0 : 1);
          j.approach(origin + block, w, -1, zone === 'beacon' ? 1 : 0);
        }
        j.road(w, scroll);
        S.life.neighbors(j, w, T, false);
      }
      c.restore();
      globalThis.BAKE = null;
      return c.canvas.toDataURL('image/png');
    }, { scroll: k * TILE, w: TILE, layer, variant, T: FROZEN });
    const name = `${layer}-${variant}-${String(k).padStart(2, '0')}.png`;
    fs.writeFileSync(path.join(raw, name), Buffer.from(url.split(',')[1], 'base64'));
    made.push({ tile: k, layer, variant, file: name });
  }
  console.log('tile', k + 1, 'of', tiles);
}
await browser.close();
fs.writeFileSync(
  path.join(raw, 'bake.json'),
  JSON.stringify({ tile: TILE, tiles, frozen: FROZEN, seed: SEED, lap, made }, null, 1),
);
console.log('baked', made.length, 'images into', raw);
