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
      PATH:
        resolve(__dirname, '../bin/windows-x86_64') +
        require('node:path').delimiter +
        process.env.PATH,
    },
  },
);
proc.stderr.pipe(process.stderr);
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
    for (const viewer of ['player', 'first', 'second']) {
      const sdp = await page.evaluate(async (id) => {
        const pc = (window[id] = new RTCPeerConnection());
        for (const kind of ['video', 'audio']) pc.addTransceiver(kind, { direction: 'recvonly' });
        if (id === 'player') pc.createDataChannel('input');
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
        cmd: viewer === 'player' ? 'webrtc_offer' : 'watch_rtc',
        viewer,
        action: 'offer',
        sdp,
      });
      await page.evaluate(
        ([id, sdp]) => window[id].setRemoteDescription({ type: 'answer', sdp }),
        [viewer, answer.sdp],
      );
    }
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
    const all = ['player', 'first', 'second'];
    await page.waitForTimeout(3500);
    const before = await sample(all);
    console.log('Decoded frames and received audio packets', before);
    assert.ok(before.flat().every((n) => n > 0));
    await rpc({ cmd: 'watch_rtc', viewer: 'second', action: 'renew' });
    await rpc({ cmd: 'watch_rtc', viewer: 'first', action: 'close' });
    await page.waitForTimeout(1500);
    const after = await sample(all);
    console.log('After first viewer leaves', after);
    for (const i of [0, 2]) assert.ok(after[i].every((n, j) => n > before[i][j]));
  } finally {
    proc.stdin.end();
    proc.kill();
    await browser?.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
