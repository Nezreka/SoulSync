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
  'city-seasons.ts': [
    ['const elves = [', 'export const elves = ['],
    ['const wings = [', 'export const wings = ['],
    ['const flock = [', 'export const flock = ['],
    ['  const opacity = j.c.globalAlpha;', '  if ((globalThis as any).BAKE) return;\n  const opacity = j.c.globalAlpha;'],
    ['  for (let i = 0; i < 9; i++) {', '  if ((globalThis as any).BAKE) return;\n  for (let i = 0; i < 9; i++) {'],
    ['  if (id === 1 || id === 2) {', '  if (!(globalThis as any).BAKE && (id === 1 || id === 2)) {'],
  ],
  'festive.ts': [
    ['    c.drawImage(halo(color),', '    ;(globalThis as any).BAKE?.bulb(c,px,py,halo(color),size);\n    c.drawImage(halo(color),'],
    ['        c.drawImage(halo(i % 5', '        ;(globalThis as any).BAKE?.bulb(c,u,v,halo(i % 5 === 0 ? 1 : 0),24);\n        c.drawImage(halo(i % 5'],
  ],
  'journey.ts': [
    // Cut one vehicle at a time through the web renderer, including its trailer.
    ['const positions = trafficGroup(group, lane, this.seed, t);', 'const positions = group === 0 && lane === (globalThis as any).lane ? [0] : [];'],
    ['let car = this.drivers.get(key);', 'let car = (globalThis as any).vehicle;'],
    ['const light = 1 - Math.abs(location - lamp.bulb) / 106;', 'const light = 0;'],
    // the pony trots at its own pace across the pasture
    ['  pony(x: number, y: number, t: number) {\n', '  pony(x: number, y: number, t: number) {\n    if ((globalThis as any).BAKE) return;\n'],
    // lamp light flickers and fades with daylight: the roku lights it
    ["      if (this.holiday) trim(this, this.holiday, x, top, k);\n",
      "      if (this.holiday) trim(this, this.holiday, x, top, k);\n      if ((globalThis as any).BAKE) continue;\n"],
    // the castle hill and the cove cabin slide at their own parallax
    ['    const hill = winter', '    if (!(globalThis as any).BAKE) {\n    const hill = winter'],
    ['    // Tie the banks to the railway,', '    }\n    // Tie the banks to the railway,'],
    ['    // The snow sprite includes a transparent apron.', '    if (!(globalThis as any).BAKE) {\n    // The snow sprite includes a transparent apron.'],
    ['    // The ridge art ends at deck level.', '    }\n    // The ridge art ends at deck level.'],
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
for (const f of ['city-motion.ts', 'journey.ts', 'city-life.ts', 'expeditions.ts', 'holidays.ts', 'weather.ts', 'city-seasons.ts', 'festive.ts', 'seasonal-paint.ts', 'street-secrets.ts']) {
  let text = fs.readFileSync(path.join(saver, f), 'utf8').replace(/\r\n/g, '\n');
  text = text.replaceAll('../../../../../static/screensaver/journey.json', './journey.json');
  text = text.replaceAll('../../../../../static/screensaver/festive.json', './festive.json');
  // Parallax is a camera transform. Baking each tile as a viewport would
  // shear the square and docks at every seam.
  if (f === 'city-seasons.ts') text = text.replace('0.46 * offset','offset').replace('0.79 * offset','offset').replace(/return at \+ \(tree.*;/, 'return at;');
  if (f === 'city-life.ts') text = text.replace('bird(j, 0, 0, t * 9 + n * 1.2, 53, true);','').replace(/const drift = 175.*;/, 'const drift = 0;');
  if (f === 'journey.ts') text = text.replace(/const origin = w \/ 2 \+ \(edge.*;/,'const origin = edge - block/2;').replace(/const distance = .*origin.*;/,'const distance = 0;');
  for (const [from, to] of patches[f] ?? []) {
    const n = text.split(from).length - 1;
    if (n !== 1) throw new Error(`patch for ${f} matched ${n} times: ${from.slice(0, 60)}`);
    text = text.replace(from, to);
  }
  fs.writeFileSync(path.join(work, f), text);
}
fs.copyFileSync(path.join(art, 'festive.json'), path.join(work, 'festive.json'));
fs.copyFileSync(path.join(art, 'journey.json'), path.join(work, 'journey.json'));
fs.writeFileSync(
  path.join(work, 'entry.ts'),
  "import * as motion from './city-motion';import * as seasons from './city-seasons';\nimport * as secrets from './street-secrets';\nimport * as journey from './journey';\nimport * as life from './city-life';\nimport plan from './journey.json';\nimport atlas from './festive.json';\n(window as any).SS = { journey, life, plan, seasons, secrets, atlas, motion };\n",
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
  await Promise.all(files.map((f) => new Promise((ok, reject) => {
    const img = new Image();
    img.onload = () => { map.set(f, img); ok(); };
    img.onerror = () => reject(new Error(f));
    img.src = base + f;
  })));
  const c = document.getElementById('c').getContext('2d');
  window.J = new S.journey.Journey(c, map, seed);
  // road() also stamps the city scene's sidewalk props (manifest art, not
  // journey.json's): load them too or downtown's sidewalks come out bare
}, { base: pathToFileURL(art).href + '/', files: [...plan.art, ...fs.readdirSync(art).filter(f => /^fest-.*\.png$/.test(f)), 'sleigh.png', 'sp-hotdog.png', 'sp-hydrant.png', 'sp-mailbox.png', 'sp-newsstand.png'], seed: SEED });

// Export the same moving artwork for SceneGraph and Canvas. The anchor
// stays in scene pixels after transparent margins are cropped by pack.py.
const actors = {};
// Keep the transparent bounds. Every client anchors the same texture at
// its centre and interpolates the sampled paths at its own display rate.
const motion = await page.evaluate(() => {
  const {tracks,motionTexture} = window.SS.motion;
  const plates = {};
  for(const {ink} of tracks) plates[ink] ??= motionTexture(ink).toDataURL();
  return {plates,tracks};
});
for(const [ink,url] of Object.entries(motion.plates)){
  const key = 'emit-motion-'+ink;
  fs.writeFileSync(path.join(raw,key+'.png'),Buffer.from(url.split(',')[1],'base64'));
  actors[key]={ax:0,ay:0};
}
const cuts = [];
for (const [li, lane] of plan.lanes.entries()) {
  for (const name of ['locals','parade','fleet','commuters','workday']) {
    for (const [index] of plan[name].entries()) {
      for (const winter of [false,true]) {
        if (winter ? name === 'parade' : !['locals','parade'].includes(name)) continue;
        cuts.push({ key: (winter ? 'winter-' : '') + ['car',li,name,index].join('-'), li, name, index, winter });
      }
    }
  }
}
for (let i=0;i<48;i++) for(let frame=0;frame<8;frame++)
  cuts.push({key:'walk-'+i+'-'+frame, i,frame});
for (let frame=0;frame<8;frame++) {
  for (const room of ['door','garage']) cuts.push({key:room+'-'+frame,room,frame});
  cuts.push({key:'bike-'+frame,frame,bike:true});
  for(const gull of [false,true]) cuts.push({key:(gull?'gull-':'goose-')+frame,frame,bird:true,gull});
}
cuts.push({key:'aviator',pilot:true},{key:'jet',jet:true});
for (let i=0;i<8;i++) cuts.push({key:'find-'+(12+i),treasure:i});
cuts.push({key:'letterboard',board:true});
// Native clients share travel distances, headings, foot positions and cycle times.
// Each trajectory wraps outside the visible square, including its approaches.
const visitors = {christmas:[], halloween:[], thanksgiving:[], fireworks:[]};
function visitor(season,actor,x,y,span,speed,phase,facing,period) {
  visitors[season].push({actor,x,y,span,speed,phase,facing,period});
}
for(let i=0;i<9;i++) {
  const facing = i%3 ? 1 : -1;
  const speed = i%2 ? 36 : 46;
  visitor('christmas','elf',facing>0?-2040:6360,924+i%3*10,8400,speed,i*907,facing,24/speed);
  if(i%2===0) visitor('halloween','ghost',facing>0?-950:5150,801,6100,speed,i*907,facing,6.48);
}
for(let i=0;i<4;i++) {
  visitor('thanksgiving','flock',[-790,1380,2930,4780][i],935,0,0,0,i%2?1:-1,3.2);
  visitor('halloween','bat',i%2?-1540:5860,285+i*53,7400,132+i*13,i*1561,i%2?1:-1,.51);
}
// An integer number of journeys per loop keeps the workshop flyby on cue.
const pass = await page.evaluate(()=>window.SS.seasons.workshopFlight);
const flight = pass.speed * pass.lap / 6;
visitor('christmas','sleigh',pass.x-flight/2,318,flight,pass.speed,(flight/2-pass.at*pass.speed+4*flight)%flight,1,9);
visitor('fireworks','balloon',-1630,407,7940,21,5400,1,11);
for(const actor of new Set(Object.values(visitors).flat().map(v=>v.actor))) {
  for(let frame=0;frame<8;frame++) cuts.push({key:actor+'-'+frame,actor,frame});
}
for (const cut of cuts) {
  const {url,ax,ay} = await page.evaluate(cut => {
    const {plan, journey} = window.SS;
    const canvas = document.createElement('canvas');
    canvas.width = cut.actor ? 700 : cut.jet ? 620 : cut.pilot ? 160 : cut.name ? 900 : cut.board ? 218 : 80;
    canvas.height = cut.actor ? 480 : cut.pilot ? 120 : cut.name ? 300 : cut.board ? 26 : 80;
    const ax = canvas.width/2, ay = cut.actor ? 300 : canvas.height - (cut.name ? 76 : 6);
    const c = canvas.getContext('2d');
    const j = new journey.Journey(c,window.J.art,7);
    if (cut.actor) {
      const {elves,wings,flock}=window.SS.seasons;
      const n=cut.frame, bob=Math.sin(n*Math.PI/4);
      const draw=(r,x,y,w)=>j.cutout('revelers',r,ax+x,ay+y,w);
      if(cut.actor==='elf') draw(elves[n%4],0,0,45);
      if(cut.actor==='ghost') {
        j.glow(ax,ay-25,65,'#c2fafe70');
        c.globalAlpha=.64+.09*bob;
        draw([285,893,270,278],0,0,64);
      }
      if(cut.actor==='bat') {
        const r=wings[[0,1,2,3,3,2,1,0][n]];
        draw(r,0,r[3]*.085,r[2]*.17);
      }
      if(cut.actor==='flock') for(let i=0;i<3;i++) {
        const r=flock[[0,1,0,1,2,3,2,3][(n+i*3)%8]];
        draw(r,117*i+7*bob,-12*i,r[2]*(.25-i*.027));
      }
      if(cut.actor==='sleigh') {
        for(let i=0;i<24;i++){
          const p=(i*.293+n/8)%1;
          c.globalAlpha=1-p;
          j.oval(ax-121-p*192,ay-29+p*28*Math.sin(i*71)+10*Math.sin(p*5),2,2,'#fff2af');
        }
        c.globalAlpha=1;
        window.SS.seasons.drawSleigh(j,ax,ay,n*Math.PI/4);
      }
      if(cut.actor==='balloon') {
        draw([1001,858,253,375],0,0,122);
        j.glow(ax,ay-51,31+8*bob,'#ffb748ab');
      }
    } else if (cut.treasure !== undefined) {
      j.treasure(cut.treasure,ax,ay,plan.curioSizes[12+cut.treasure]);
    } else if (cut.room) {
      const door = cut.room === 'door';
      canvas.width = door ? 26 : 98;
      canvas.height = 96;
      c.translate(door ? -530 : -227,96 - 568*1440/2172);
      c.drawImage(j.art.get('homes.png'),0,0,1440,480);
      c.scale(1440/640,1440/640);
      j.homeLife(0,cut.frame/7);
    } else if (cut.pilot) {
      c.translate(ax,ay-48);
      window.SS.life.biplane(j);
    } else if (cut.jet) {
      c.translate(ax,40);
      const trail=c.createLinearGradient(26,0,288,0);
      trail.addColorStop(0,'#fff4df80');
      trail.addColorStop(1,'#ffffff00');
      for(const dy of [2,7]) j.path(trail,0,24,dy,288,dy-7,288,dy+3);
      const rect=plan.skyTraffic[0];
      j.cutout('parks',rect,0,59*rect[3]/rect[2],118);
    } else if (cut.board) {
      c.drawImage(j.art.get('palace.png'),810,458,13,26,0,0,218,26);
    } else if (cut.bike) {
      j.cyclist(ax,ay,cut.frame*Math.PI/4);
    } else if (cut.bird) {
      window.SS.seasons.bird(j,ax,40,cut.frame,cut.gull?53:38,cut.gull);
    } else if (cut.name) {
      window.lane = plan.lanes[cut.li];
      window.vehicle = { sheet:cut.name,index:cut.index,rect:plan[cut.name][cut.index],scale:plan.sizes[cut.name][cut.index] };
      j.holiday = cut.winter ? 'christmas' : null;
      c.translate(ax,ay-1080+window.lane.groundOffset);
      j.traffic(1,0);
    } else {
      const id = cut.i + 1;
      const r = Math.sin((id+73)*73.41+97)*19373;
      const size = .91+.25*(r-Math.floor(r));
      j.time = (cut.frame*Math.PI/4-id)*size*6.6/25;
      j.person(ax,ay,id);
    }
    return {url:canvas.toDataURL(),ax,ay};
  },cut);
  fs.writeFileSync(path.join(raw,cut.key+'.png'), Buffer.from(url.split(',')[1],'base64'));
  actors[cut.key]={ax,ay};
}
// The same light masks are used on the web. Preserve transparent margins so
// a client can attach a mask to the exact transform of its parent sprite.
for (const [key,url] of await page.evaluate(()=>{
  const {journey,plan}=window.SS;
  const result=[];
  for (const name of ['harbor','light','towers','cove','castle','coach','engine']){
    const rail = ['castle','coach','engine'].includes(name);
    const source=window.J.art.get((rail?'railway':name)+'.png');
    const rect=rail?plan.railway[name]:[0,0,source.width,source.height];
    const width=name==='towers'?850:Math.min(540,Math.round(rect[2]/2));
    const banks=journey.lightBanks(source,rect,width,Math.round(width*rect[3]/rect[2]));
    banks.forEach((mask,i)=>{
      if(mask)result.push(['emit-'+name+'-'+i,mask.toDataURL()]);
    });
  }
  for (const name of ['harbor','light','castle','coach','engine','cove']) {
    const id = name==='light'||name==='harbor' ? 'coast' : 'winter';
    const source = window.J.art.get('fest-'+(name==='cove'?'cove':id)+'.png');
    const rect = name==='cove' ? [0,0,source.width,source.height] : window.SS.atlas.frames[id][name];
    const width = Math.min(540,Math.round(rect[2]/2));
    journey.lightBanks(source,rect,width,Math.round(width*rect[3]/rect[2])).forEach((mask,i)=>{
      if(mask)result.push(['emit-winter-'+name+'-'+i,mask.toDataURL()]);
    });
  }
  return result;
})){
  fs.writeFileSync(path.join(raw,key+'.png'),Buffer.from(url.split(',')[1],'base64'));
  actors[key]={ax:0,ay:0};
}
const made = [];
const seasons = {};
const chimneys = {};
for (const holiday of [null, 'christmas', 'halloween', 'thanksgiving', 'fireworks']) {
const tiles = (plan.route.length + Number(!!holiday)) * plan.block / TILE;
if (holiday) seasons[holiday] = tiles;
chimneys[holiday || 'normal'] = [];
for (let k = 0; k < tiles; k++) {
  for (const [layer, variant] of (holiday ? [['world', holiday]] : [['water', 'night'], ['water', 'day'], ['world', 'night']])) {
    const {url, vents, panels} = await page.evaluate(({ scroll, w, layer, variant, T, holiday }) => {
      const S = window.SS, j = window.J, c = j.c, plan = S.plan;
      const district = i => S.journey.district(i, holiday);
      const vents = [];
      j.person = () => {};
      j.homeLife = () => {};
      const rooms = [];
      const streams = [];
      j.illuminated = () => {};
      j.shimmer = (x,y,width,depth)=>{
        const m=c.getTransform();
        const u=m.a*x+m.e;
        if (u+width/2>0 && u-width/2<w) streams.push([u,m.d*y+m.f,width,depth]);
      };
      delete j.windows;
      delete j.interiorLayer;
      delete j.signal;
      if (layer === 'world') {
        // Seasonal paintings call windows directly in atlas coordinates.
        if (holiday) j.windows = (...args) => rooms.push({matrix:c.getTransform(),args});
        else j.interiorLayer = (...args) => rooms.push({matrix:c.getTransform(),args});
        // Bake unlit mast tips. Clients pulse their own halos at the recorded positions.
        j.signal = (x,y) => j.oval(x,y,2.5,2.6,'#37223a');
      }
      j.chimney = (x, y, key, size = 1) => {
        const m = c.getTransform();
        const u = m.a*x + m.e;
        if (u >= 0 && u < w) vents.push([Math.round(scroll+u), Math.round(m.d*y+m.f), Math.round(size*m.d*100)/100]);
      };
      const spacing = plan.block, block = spacing - plan.buffer;
      const circuits = [];
      globalThis.BAKE = { scroll, bulb(ctx,x,y,halo,size) {
        const m=ctx.getTransform();
        const u=m.a*x+m.c*y+m.e, v=m.b*x+m.d*y+m.f;
        const r=size*Math.hypot(m.a,m.b)/2;
        if(u+r<0 || u-r>w || v+r<0 || v-r>947) return;
        const group=Math.abs(Math.floor((scroll+u)/47))%2;
        if(!circuits[group]) {
          const surface=document.createElement('canvas');
          surface.width=surface.height=360;
          circuits[group]=surface.getContext('2d');
          circuits[group].scale(1/3,1/3);
        }
        circuits[group].drawImage(halo,u-r,v-r,2*r,2*r);
      }};
      c.setTransform(1, 0, 0, 1, 0, 0);
      c.globalAlpha = 1;
      c.clearRect(0, 0, w, 1080);
      j.time = T;
      j.weather = null;
      j.holiday = holiday;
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
        if (holiday) {
          // Anchor the square at the district centre across all tiles.
          for (let i = first-1; i <= last+1; i++) if (district(i) === 'holiday')
            S.seasons.holidayWoods(j, i*spacing-scroll, w);
        }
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
          if (!holiday && d === 'downtown') {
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
          const slot = S.seasons.section(i, holiday);
          if (slot === null) S.seasons.holidayTown(j, i*spacing-scroll, w, holiday, T);
          else if (!holiday || zone !== 'valley') S.life.greenway(j, i * spacing - scroll + block, w, slot, T);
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
      const panels = [];
      // Use the composited tile so foliage, rooflines and bridge piers occlude
      // the lamps behind them. Do not tint road markings or vehicle lanes.
      const tileKey=layer+'-'+variant+'-'+scroll/w;
      circuits.forEach((ctx,i)=>panels.push({key:'emit-'+tileKey+'-'+(3+i),url:ctx.canvas.toDataURL()}));
      const banks=S.journey.lightBanks(c.canvas,[0,0,w,1080],360,360);
      banks.forEach((bank,i)=>{
        if(!bank)return;
        const mask = bank.getContext('2d');
        mask.clearRect(0,316,360,44);
        // Downtown glass is animated separately. Never sample shop lettering,
        // including the marquee where it crosses a tile boundary.
        if (!holiday) for (const {matrix:m,args:[name,img]} of rooms) {
          if (!['palace','shops','corner'].includes(name)) continue;
          const top = Math.floor(m.f / 3) - 1;
          const left = Math.floor(m.e / 3) - 1;
          mask.clearRect(left, top, Math.ceil(m.a * plan.referenceWidth / 3) + 3,
            Math.ceil(m.d * plan.referenceWidth * img.height / img.width / 3) + 3);
        }
        panels.push({key:'emit-'+tileKey+'-'+i,url:bank.toDataURL()});
      });
      if(streams.length){
        const glints=document.createElement('canvas');
        glints.width=540; glints.height=540;
        const gc=glints.getContext('2d');
        gc.scale(.5,.5);
        for(const [x,y,width,depth] of streams){
          for(let k=0;k<width/7+6;k++){
            const p=(k*.618034)%1;
            gc.fillStyle=k%3?'#accde899':'#ffe2ae99';
            gc.fillRect(x+(p-.5)*width,y+depth*((k*.384+y*.007)%1),5+k%9,2.4);
          }
        }
        panels.push({key:'emit-'+tileKey+'-2',url:glints.toDataURL()});
      }
      if (rooms.length) {
        // Sparse half-resolution glass overlays keep the TV texture budget bounded.
        // Architectural glass changes slowly. The storefronts run on a faster clock.
        const glass = document.createElement('canvas');
        glass.width = w/2;
        glass.height = 540;
        const ctx = glass.getContext('2d', {willReadFrequently:true});
        const live = new S.journey.Journey(ctx,j.art,7);
        live.holiday = holiday;
        for (const kind of holiday ? ['rooms','guests'] : ['rooms','guests','shops']) {
          const sequence = [];
          if (kind==='shops' && scroll >= 4320) continue;
          for (let n=0;n<8;n++) {
            ctx.resetTransform();
            ctx.clearRect(0,0,w/2,540);
            live.time = kind==='rooms' ? n*plan.motion.roomStep : n*.44;
            for (const {matrix:m,args} of rooms) {
              ctx.save();
              ctx.setTransform(m.a/2,0,0,m.d/2,m.e/2,m.f/2);
              if (holiday) live.windows(...args,n,kind==='guests');
              else if (kind!=='shops') live.windows(args[1],args[0],args[2],args[3],args[1].width/plan.referenceWidth,n,kind==='guests');
              else live.interiorLayer(args[0],args[1],[],args[3]);
              ctx.restore();
            }
            const visible = ctx.getImageData(0,0,w/2,540).data.some((a,i)=>i%4===3 && a);
            const prefix = holiday ? holiday+'-' : '';
            sequence.push({key:prefix+kind+'-'+scroll/w+'-'+n,url:visible?glass.toDataURL():null});
          }
          // An empty phase means every light is on. Keep that slot in the
          // manifest so both clients can distinguish it from a cache miss.
          if (kind==='guests') {
            panels.push(...sequence.filter(p=>p.url));
          } else if (sequence.some(p=>p.url)) {
            ctx.clearRect(0,0,w/2,540);
            for (const p of sequence) panels.push({...p,url:p.url??glass.toDataURL()});
          }
        }
      }
      return {url: c.canvas.toDataURL('image/png'), vents, panels};
    }, { scroll: k * TILE, w: TILE, layer, variant, T: FROZEN, holiday });
    for (const panel of panels) {
      fs.writeFileSync(path.join(raw,panel.key+'.png'),Buffer.from(panel.url.split(',')[1],'base64'));
      actors[panel.key]={ax:0,ay:0};
    }
    chimneys[holiday || 'normal'].push(...vents);
    const name = `${layer}-${variant}-${String(k).padStart(2, '0')}.png`;
    fs.writeFileSync(path.join(raw, name), Buffer.from(url.split(',')[1], 'base64'));
    made.push({ tile: k, layer, variant, file: name });
  }
  console.log('tile', k + 1, 'of', tiles);
}
}
await browser.close();
fs.writeFileSync(
  path.join(raw, 'bake.json'),
  JSON.stringify({ tile: TILE, tiles, frozen: FROZEN, seed: SEED, lap, made, seasons, chimneys, actors, visitors, motion: motion.tracks }, null, 1),
);
console.log('baked', made.length, 'images into', raw);
