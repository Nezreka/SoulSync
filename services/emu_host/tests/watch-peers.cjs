// node services/emu_host/tests/watch-peers.cjs <host> <test core>
const { chromium } = require('../../../webui/node_modules/playwright');
const { spawn } = require('node:child_process');
const { resolve } = require('node:path');
const assert = require('node:assert/strict');
const proc = spawn(
  resolve(process.argv[2]),
  ['--core', resolve(process.argv[3]), '--rom', __filename],
  {
    windowsHide: true,
    env: {
      ...process.env,
      SOULSYNC_TEST_P2_AXES: '1',
      PATH:
        resolve(__dirname, '../bin/windows-x86_64') +
        require('node:path').delimiter +
        process.env.PATH,
    },
  },
);
proc.stderr.pipe(process.stderr);
let diagnostics = '';
proc.stderr.on('data', (data) => { diagnostics += data; });
const lines = require('node:readline')
  .createInterface({ input: proc.stdout })
  [Symbol.asyncIterator]();
async function rpc(msg) {
  if (msg) proc.stdin.write(JSON.stringify(msg) + '\n');
  const value = JSON.parse((await lines.next()).value);
  assert.equal(value.ok, true, value.error);
  return value;
}
(async () => {
  let browser;
  try {
    assert.ok((await rpc()).caps.watch_rtc);
    browser = await chromium.launch({ channel: 'chrome', headless: true });
    const page = await browser.newPage();
    await rpc({ cmd: 'bind_slot', slot: 2, profile: 22 });
    await rpc({ cmd: 'bind_slot', slot: 3, profile: 43 });
    await rpc({ cmd: 'bind_slot', slot: 4, profile: 44 });
    const connect = async (viewer, slot, profile) => {
      const sdp = await page.evaluate(async (id) => {
        const pc = (window[id] = new RTCPeerConnection());
        for (const kind of ['video', 'audio']) pc.addTransceiver(kind, { direction: 'recvonly' });
        if (['player', 'coop', 'third', 'fourth', 'guest'].includes(id)) {
          pc.acks = [];
          pc.dc = pc.createDataChannel('input');
          pc.dc.onmessage = (e) => {
            const msg = JSON.parse(e.data);
            if (msg.type === 'frame') pc.acks.push([msg.slot, msg.seq]);
          };
        }
        await pc.setLocalDescription(await pc.createOffer());
        await new Promise((done) => {
          pc.onicegatheringstatechange = () => {
            if (pc.iceGatheringState === 'complete') done();
          };
          setTimeout(done, 1200);
        });
        return pc.localDescription.sdp;
      }, viewer);
      const answer = await rpc({
        cmd: slot !== undefined ? 'webrtc_offer' : 'watch_rtc',
        peer_slot: slot,
        peer_profile: profile,
        viewer,
        action: 'offer',
        sdp,
      });
      await page.evaluate(
        ([id, sdp]) => window[id].setRemoteDescription({ type: 'answer', sdp }),
        [viewer, answer.sdp],
      );
    };
    await connect('player', 0);
    await connect('first');
    await connect('second');
    await connect('coop', 2, 22);
    await connect('third', 3, 43);
    await connect('fourth', 4, 44);
    const input = async (id, slot, seq, epoch, buttons_mask = 1, axes = []) =>
      page.evaluate(
        ([id, packet]) => window[id].dc.send(JSON.stringify(packet)),
        [id, { slot, seq, epoch, buttons_mask, axes }],
      );
    const ack = (id, slot, seq) =>
      page.waitForFunction(
        ([id, slot, seq]) => window[id].acks.some(([s, n]) => s === slot && n === seq),
        [id, slot, seq],
        { timeout: 3000 },
      );
    const sample = (ids) =>
      page.evaluate(
        async (ids) =>
          Promise.all(
            ids.map(async (id) => {
              const stats = await window[id].getStats();
              const inbound = [...stats.values()].filter((s) => s.type === 'inbound-rtp');
              return [
                inbound.find((s) => s.kind === 'video')?.framesDecoded || 0,
                inbound.find((s) => s.kind === 'audio')?.packetsReceived || 0,
              ];
            }),
          ),
        ids,
      );
    const all = ['player', 'first', 'second', 'coop', 'third', 'fourth'];
    // a busy PC's first encoder and first Chrome take their time
    let before = [];
    for (let i = 0; i < 24 && !(i > 6 && before.flat().every((n) => n > 0)); i++) {
      await page.waitForTimeout(500);
      before = await sample(all);
    }
    console.log('Decoded frames and received audio packets', before);
    assert.ok(before.flat().every((n) => n > 0));
    await input('coop', 1, 999, 1);
    await input('player', 2, 999, 1);
    await input('player', 1, 10, 1);
    await input('coop', 2, 20, 1, 1, [123, -456, -31000, 27456]);
    await input('third', 3, 40, 1);
    await input('fourth', 4, 50, 1);
    await Promise.all([
      ack('player', 1, 10), ack('coop', 2, 20),
      ack('third', 3, 40), ack('fourth', 4, 50),
    ]);
    await rpc({ cmd: 'handoff', epoch: 2, guest: 33 });
    await connect('guest', 1, 33);
    await page.waitForFunction(() => window.guest.dc.readyState === 'open');
    await input('player', 1, 999, 2, 0);
    await input('guest', 1, 30, 2);
    await input('coop', 2, 21, 2);
    await Promise.all([ack('guest', 1, 30), ack('coop', 2, 21)]);
    await input('player', 1, 31, 2);
    await page.waitForTimeout(200);
    assert.equal((await rpc({ cmd: 'player_status' })).reclaim, true);
    await rpc({ cmd: 'handoff', epoch: 3 });
    await input('player', 1, 32, 3);
    await ack('player', 1, 32);
    console.log(
      'Independent controller inputs, slot isolation, guest handoff and host reclaim passed',
    );
    await rpc({ cmd: 'watch_rtc', viewer: 'second', action: 'renew' });
    await rpc({ cmd: 'watch_rtc', viewer: 'first', action: 'close' });
    await page.waitForTimeout(1500);
    const after = await sample(all);
    console.log('After first viewer leaves', after);
    for (const i of [0, 2, 3, 4, 5]) assert.ok(after[i].every((n, j) => n > before[i][j]));
    await rpc({ cmd: 'unbind_slot', slot: 4 });
    await rpc({ cmd: 'unbind_slot', slot: 3 });
    await rpc({ cmd: 'unbind_slot', slot: 2 });
    assert.match(diagnostics, /test P2 right stick -31000 27456/);
    assert.ok(!(await rpc({ cmd: 'player_status' })).connected.includes(2));
  } finally {
    proc.stdin.end();
    proc.kill();
    await browser?.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
