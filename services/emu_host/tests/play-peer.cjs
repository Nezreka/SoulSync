// what a player gets from a real host, in a real browser: stereo sound, both
// rumble motors, the pull of a trigger, a picture from a paused game, input
// that still counts after a reconnect, whole sound over a lossy network, and a
// goodbye from a game that closes itself.
//   node services/emu_host/tests/play-peer.cjs <host> <test core>
const { chromium } = require('../../../webui/node_modules/playwright');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');

function start(env, ...args) {
  const proc = spawn(
    path.resolve(process.argv[2]),
    ['--core', path.resolve(process.argv[3]), '--rom', __filename, ...args],
    {
      windowsHide: true,
      env: {
        ...process.env,
        ...env,
        PATH: path.resolve(__dirname, '../bin/windows-x86_64') + path.delimiter + process.env.PATH,
      },
    },
  );
  const lines = require('node:readline').createInterface({ input: proc.stdout })[Symbol.asyncIterator]();
  const host = {
    proc,
    said: '',
    rpc: async (msg) => {
      if (msg) proc.stdin.write(JSON.stringify(msg) + '\n');
      const value = JSON.parse((await lines.next()).value);
      assert.equal(value.ok, true, value.error);
      return value;
    },
  };
  proc.stderr.on('data', (d) => (host.said += d));
  return host;
}
const main = start({
  SOULSYNC_TEST_CORE_LEFT: '1',
  SOULSYNC_TEST_CORE_PULLS: '1',
  // bsnes makes its sound on a stack this small: encoding there ends the game
  SOULSYNC_TEST_CORE_STACK_KB: '32',
  SOULSYNC_EMU_HOST_TEST_HOOKS: '1',
});
const { proc, rpc } = main;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (what, fn, ms = 8000) => {
  for (const end = Date.now() + ms; Date.now() < end; await wait(50)) if (await fn()) return;
  assert.fail(`never happened: ${what}`);
};
const failed = [];
async function check(name, fn) {
  try {
    const note = await fn();
    console.log(`ok   ${name}${note ? ` (${note})` : ''}`);
  } catch (e) {
    failed.push(name);
    console.log(`FAIL ${name}: ${e.message}`);
  }
}

(async () => {
  let browser;
  try {
    await rpc();
    browser = await chromium.launch({
      channel: 'chrome',
      headless: true,
      args: ['--autoplay-policy=no-user-gesture-required'],
    });
    const page = await browser.newPage();
    await page.goto('about:blank');
    // a connection as the player's page makes one; `stereo` says so in the offer
    const connect = async (id, stereo, red = true, ask = rpc) => {
      const sdp = await page.evaluate(
        async ([id, stereo, red]) => {
          const pc = (window[id] = new RTCPeerConnection());
          for (const kind of ['video', 'audio']) {
            const t = pc.addTransceiver(kind, { direction: 'recvonly' });
            const all = RTCRtpReceiver.getCapabilities(kind).codecs;
            if (kind === 'audio' && !red) t.setCodecPreferences(all.filter((c) => c.mimeType !== 'audio/red'));
          }
          pc.heard = [];
          pc.dc = pc.createDataChannel('soulsync-input', { ordered: false, maxRetransmits: 0 });
          pc.dc.onmessage = (e) => pc.heard.push(JSON.parse(e.data));
          pc.ontrack = (e) => {
            const el = document.createElement(e.track.kind);
            el.autoplay = true;
            el.srcObject = new MediaStream([e.track]);
            document.body.append(el);
            pc[e.track.kind] = el;
          };
          const offer = await pc.createOffer();
          if (stereo) offer.sdp = offer.sdp.replace(/(a=fmtp:\d+ [^\r\n]*useinbandfec=1)/, '$1;stereo=1');
          await pc.setLocalDescription(offer);
          await new Promise((done) => {
            pc.onicegatheringstatechange = () => pc.iceGatheringState === 'complete' && done();
            setTimeout(done, 1200);
          });
          return pc.localDescription.sdp;
        },
        [id, stereo, red],
      );
      const answer = await ask({ cmd: 'webrtc_offer', peer_slot: 0, sdp });
      assert.ok(answer.input_version >= 2, "it doesn't say it reads a trigger's pull");
      await page.evaluate(([id, sdp]) => window[id].setRemoteDescription({ type: 'answer', sdp }), [id, answer.sdp]);
      await page.waitForFunction((id) => window[id].dc.readyState === 'open', id);
    };
    const frames = (id) =>
      page.evaluate(async (id) => {
        for (const s of (await window[id].getStats()).values())
          if (s.type === 'inbound-rtp' && s.kind === 'video') return s.framesDecoded || 0;
        return 0;
      }, id);
    // the loudness of each ear over half a second
    const ears = (id) =>
      page.evaluate(async (id) => {
        const ctx = new AudioContext();
        await ctx.resume();
        const split = ctx.createChannelSplitter(2);
        ctx.createMediaStreamSource(window[id].audio.srcObject).connect(split);
        const taps = [0, 1].map((ch) => {
          const a = ctx.createAnalyser();
          split.connect(a, ch);
          return a;
        });
        await new Promise((r) => setTimeout(r, 1500));
        const loud = taps.map((a) => {
          const b = new Float32Array(a.fftSize);
          a.getFloatTimeDomainData(b);
          return Math.sqrt(b.reduce((n, v) => n + v * v, 0) / b.length);
        });
        await ctx.close();
        return loud.map((v) => Math.round(v * 10000) / 10000);
      }, id);
    const pad = (id, { buttons = 0, seq, l2, r2 }) =>
      page.evaluate(
        ([id, buttons, seq, l2, r2]) => {
          const v = new DataView(new ArrayBuffer(l2 === null ? 24 : 26));
          v.setUint8(0, 0x53);
          v.setUint8(1, l2 === null ? 1 : 2);
          v.setUint8(2, 1);
          v.setUint32(4, buttons, true);
          v.setUint32(16, seq, true);
          v.setUint32(20, 1, true);
          if (l2 !== null) {
            v.setUint8(24, l2);
            v.setUint8(25, r2);
          }
          window[id].dc.send(v.buffer);
        },
        [id, buttons, seq, l2 ?? null, r2 ?? 0],
      );

    await connect('one', true);
    await until('a picture', async () => (await frames('one')) > 30);
    await check('the sound is stereo when the offer says so', async () => {
      const [l, r] = await ears('one');
      assert.ok(l > 0.05 && r < l / 20, `left ${l}, right ${r}`);
      return `left ${l}, right ${r}`;
    });
    await check('a half-pulled trigger is half way', async () => {
      await pad('one', { seq: 1, l2: 128, r2: 0 });
      await until('the pull', () => /test pulls 16\d\d\d 0/.test(main.said));
      await pad('one', { seq: 2, buttons: 1 << 13, l2: 0, r2: 0 }); // R2, from a keyboard
      await until('the button', () => /test pulls 0 32767/.test(main.said));
      await pad('one', { seq: 3, buttons: 1 << 12 }); // an old client's packet
      await until('the old packet', () => /test pulls 32767 0/.test(main.said));
    });
    await check('rumble runs both motors at once, and stops', async () => {
      await pad('one', { seq: 4, buttons: 1 << 3 });
      await wait(1000);
      await pad('one', { seq: 5 });
      await until('the stop', () =>
        page.evaluate(() => {
          const last = window.one.heard.filter((m) => m.type === 'rumble').at(-1);
          return !!last && last.strong === 0 && last.weak === 0;
        }),
      );
      const all = await page.evaluate(() => window.one.heard.filter((m) => m.type === 'rumble'));
      const on = all.filter((m) => m.strong > 0 || m.weak > 0);
      assert.ok(on.every((m) => m.strong > 0.7 && m.weak > 0.2), JSON.stringify(on.slice(0, 4)));
      assert.ok(on.length >= 5 && on.length <= 20, `${on.length} messages in a second`);
      return `${on.length} messages for a second of it`;
    });
    await check('a paused game shows its picture to whoever joins', async () => {
      await rpc({ cmd: 'pause' });
      await wait(700);
      await page.evaluate(() => window.one.close());
      await connect('two', true);
      await until('a picture', async () => (await frames('two')) > 0);
      const now = await frames('two');
      await wait(1000);
      const later = await frames('two');
      assert.ok(later - now <= 3, `${later - now} frames a second of a still picture`);
    });
    await check('input counts after a reconnect, paused or not', async () => {
      await rpc({ cmd: 'resume' });
      await pad('two', { seq: 1, l2: 255, r2: 255 });
      await until('the pull', () => /test pulls 32767 32767/.test(main.said), 2000);
    });
    await check('without it in the offer the ears are mixed', async () => {
      await page.evaluate(() => window.two.close());
      await connect('three', false);
      await until('a picture', async () => (await frames('three')) > 30);
      const [l, r] = await ears('three');
      assert.ok(r > l / 2, `left ${l}, right ${r}: a browser needs no stereo=1 now`);
      return `left ${l}, right ${r}`;
    });
    // the share of the sound the browser had to make up, over three seconds
    const madeUp = (id) =>
      page.evaluate(async (id) => {
        const heard = async () => {
          for (const s of (await window[id].getStats()).values())
            if (s.type === 'inbound-rtp' && s.kind === 'audio')
              return [s.concealedSamples || 0, s.totalSamplesReceived || 0];
        };
        const [a, all] = await heard();
        await new Promise((r) => setTimeout(r, 3000));
        const [b, now] = await heard();
        return Math.round(((b - a) / (now - all)) * 1000) / 10;
      }, id);
    await check('a tenth of the sound packets lost is hardly heard', async () => {
      const shares = {};
      for (const [id, red] of [['once', false], ['twice', true]]) {
        await connect(id, true, red);
        await until('a picture', async () => (await frames(id)) > 30);
        await rpc({ cmd: 'test_network', audio_drop_pct: 10 });
        await wait(1000);
        shares[id] = await madeUp(id);
        await rpc({ cmd: 'test_network' });
        await page.evaluate((id) => window[id].close(), id);
      }
      const note = `made up: ${shares.twice} %, ${shares.once} % without the second copy`;
      assert.ok(shares.once > 3 && shares.twice < shares.once / 2.5, note);
      return note;
    });
    await check('a game that closes itself hangs up, and leaves its save and its words', async () => {
      const save = path.join(require('node:os').tmpdir(), `closes-${process.pid}.srm`);
      const quits = start({ SOULSYNC_TEST_CORE_CLOSES_AT: '250' }, '--sram-path', save);
      try {
        const gone = new Promise((done) => quits.proc.once('exit', done));
        await quits.rpc();
        await connect('quits', true, true, quits.rpc);
        await page.evaluate(() => (window.quits.dc.onclose = () => (window.quits.over = true)));
        assert.equal(await Promise.race([gone, wait(15000)]), 40, 'how it ended');
        await until('the goodbye', () => page.evaluate(() => window.quits.over), 300);
        assert.equal(fs.readFileSync(save)[0], 250, "the last frame's save");
        assert.match(quits.said, /the game closed itself: Goodbye\.\s*$/);
      } finally {
        quits.proc.kill();
        fs.rmSync(save, { force: true });
      }
    });
  } finally {
    await browser?.close();
    proc.stdin.end();
    proc.kill();
  }
  if (failed.length) process.exitCode = 1;
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
