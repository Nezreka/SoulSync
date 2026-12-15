import { chromium } from '@playwright/test';
// From webui: node scripts/render-voyage.mjs /path/to/voyage.mp4
// Requires Playwright Chromium (or CHROME_CHANNEL=chrome) and ffmpeg.
// Silent by design: clients can loop this independently of the selected score.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const output = process.argv[2];
if (!output?.endsWith('.mp4')) throw new Error('Supply a new output path ending in .mp4');
const root = fileURLToPath(new URL('../', import.meta.url));
const server = await createServer({
  configFile: false,
  root,
  publicDir: false,
  server: { host: '127.0.0.1', port: 0, hmr: false },
  optimizeDeps: { noDiscovery: true },
});
let browser, ff;
try {
  await server.listen();
  browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL || undefined });
  const page = await browser.newPage();
  await page.goto(server.resolvedUrls.local[0] + 'static/screensaver/journey.json');
  const seconds = await page.evaluate(async () => {
    const { default: plan } = await import('/static/screensaver/journey.json?import');
    const { Journey } = await import('/src/routes/player/-ui/screensaver/journey.ts');
    const { cockpit } = await import('/src/routes/player/-ui/screensaver/cockpit.ts');
    const art = new Map();
    await Promise.all(
      plan.voyage.map(async (file) => {
        const image = new Image();
        image.src = '/static/screensaver/' + file;
        await image.decode();
        art.set(file, image);
      }),
    );
    const make = () => {
      const canvas = document.createElement('canvas');
      canvas.width = 1280;
      canvas.height = 720;
      const ctx = canvas.getContext('2d', { alpha: false });
      ctx.scale(2 / 3, 2 / 3);
      return new Journey(ctx, art, 56);
    };
    const view = make(),
      intro = make(),
      lap = plan.flight.seconds * plan.flight.order.length;
    window.renderFrame = (t) => {
      // Match eight complete clue cycles to the flight. Blend only while the
      // next ship is above the glass and the planetary positions coincide.
      const phase = t + 0.5;
      const finds = (phase * plan.findPeriod) / plan.flight.seconds;
      cockpit(view, 1920, phase, false, finds);
      if (phase > lap) {
        cockpit(intro, 1920, phase - lap, false, finds);
        view.c.save();
        view.c.globalAlpha = (phase - lap) * 2;
        view.c.drawImage(intro.c.canvas, 0, 0, 1920, 1080);
        view.c.restore();
      }
      return view.c.canvas.toDataURL('image/jpeg', 0.94).split(',')[1];
    };
    return lap;
  });
  const fps = 24;
  const duration = process.argv.includes('--sample') ? 12 : seconds;
  ff = spawn(
    'ffmpeg',
    [
      '-n',
      '-loglevel',
      'error',
      '-f',
      'image2pipe',
      '-framerate',
      String(fps),
      '-i',
      '-',
      '-c:v',
      'libx264',
      '-threads',
      '4',
      '-preset',
      'veryfast',
      '-crf',
      '18',
      '-pix_fmt',
      'yuv420p',
      '-g',
      '48',
      '-movflags',
      '+faststart',
      output,
    ],
    { windowsHide: true, stdio: ['pipe', 'ignore', 'inherit'] },
  );
  const done = once(ff, 'close');
  for (let frame = 0; frame < duration * fps; frame++) {
    const data = await page.evaluate((t) => window.renderFrame(t), frame / fps);
    if (ff.exitCode !== null) throw new Error('Encoder exited early');
    if (!ff.stdin.write(Buffer.from(data, 'base64'))) await once(ff.stdin, 'drain');
    if (frame % (fps * 40) === 0) console.log(frame / fps, '/', duration);
  }
  ff.stdin.end();
  const [code] = await done;
  if (code !== 0) throw new Error('Encoding failed with exit code ' + code);
} finally {
  ff?.stdin.end();
  await browser?.close();
  await server.close();
}
