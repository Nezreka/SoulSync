// node services/emu_host/tests/keyboard-peer.cjs <host> <test core>
// a player types over a real connection: the core hears each key once, in
// order, and none stays down when the menu, the seat or the connection goes
const { chromium } = require('../../../webui/node_modules/playwright');
const { spawn } = require('node:child_process');
const { resolve, delimiter } = require('node:path');
const assert = require('node:assert/strict');

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

function start(env) {
  const proc = spawn(resolve(process.argv[2]), ['--core', resolve(process.argv[3]), '--rom', __filename], {
    windowsHide: true,
    env: { ...process.env, ...env, PATH: resolve(__dirname, '../bin/windows-x86_64') + delimiter + process.env.PATH },
  });
  const keys = [];
  let rest = '';
  proc.stderr.on('data', (data) => {
    const lines = (rest + data).split(/\r?\n/);
    rest = lines.pop();
    for (const line of lines) {
      const m = /^test key (down|up) (\d+) '(.)' mods (\d+) state (-?\d+)/.exec(line);
      if (m) keys.push({ down: m[1] === 'down', code: +m[2], char: m[3], mods: +m[4], state: +m[5] });
    }
  });
  const lines = require('node:readline').createInterface({ input: proc.stdout })[Symbol.asyncIterator]();
  const rpc = async (msg) => {
    if (msg) proc.stdin.write(JSON.stringify(msg) + '\n');
    const value = JSON.parse((await lines.next()).value);
    assert.notEqual(value.ok, false, value.error);
    return value;
  };
  return { proc, keys, rpc };
}

async function connect(page, rpc, id, slot, profile) {
  const sdp = await page.evaluate(async (id) => {
    const pc = (window[id] = new RTCPeerConnection());
    for (const kind of ['video', 'audio']) pc.addTransceiver(kind, { direction: 'recvonly' });
    pc.dc = pc.createDataChannel('input', { ordered: false, maxRetransmits: 0 });
    await pc.setLocalDescription(await pc.createOffer());
    await new Promise((done) => {
      pc.onicegatheringstatechange = () => pc.iceGatheringState === 'complete' && done();
      setTimeout(done, 1200);
    });
    return pc.localDescription.sdp;
  }, id);
  const answer = await rpc({ cmd: 'webrtc_offer', peer_slot: slot, peer_profile: profile, viewer: id, action: 'offer', sdp });
  await page.evaluate(([id, sdp]) => window[id].setRemoteDescription({ type: 'answer', sdp }), [id, answer.sdp]);
  await page.waitForFunction((id) => window[id].dc.readyState === 'open', id);
  return answer;
}

(async () => {
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const hosts = [];
  try {
    const page = await browser.newPage();
    const send = (id, ...msgs) =>
      page.evaluate(([id, msgs]) => msgs.forEach((m) => window[id].dc.send(JSON.stringify(m))), [id, msgs]);
    const type = (vk, mods = 0) => [
      { type: 'key', vk, down: true, mods },
      { type: 'key', vk, down: false, mods },
      { type: 'key', vk, down: false, mods },
    ];

    // a core that takes no keyboard says so, and hears nothing
    const deaf = start({});
    hosts.push(deaf);
    await deaf.rpc();
    assert.equal((await deaf.rpc({ cmd: 'stats' })).keyboard, false);

    const host = start({ SOULSYNC_TEST_CORE_KEYBOARD: '1' });
    hosts.push(host);
    await host.rpc();
    assert.equal((await host.rpc({ cmd: 'stats' })).keyboard, true);
    assert.equal((await connect(page, host.rpc, 'player', 0)).input_version, 3);

    await send('player', { type: 'keyboard', open: true }, ...type(0x48, 1), ...type(0x49), ...type(0x49), ...type(0x31, 1));
    for (let i = 0; i < 50 && host.keys.length < 8; i++) await sleep(100);
    await sleep(300); // and no more than those
    const downs = host.keys.filter((k) => k.down);
    assert.equal(downs.map((k) => k.char).join(''), 'Hii!');
    assert.ok(host.keys.every((k) => k.state === (k.down ? 1 : 0)), 'the state agrees with the call');
    assert.equal(host.keys.length, 8);

    // closing the keyboard lets go of what's held
    const now = () => host.keys.splice(0);
    now();
    await send('player', { type: 'key', vk: 0x57, down: true, mods: 0 });
    await sleep(300);
    await send('player', { type: 'keyboard', open: false });
    await sleep(300);
    assert.deepEqual(now().map((k) => [k.down, k.code]), [[true, 119], [false, 119]]);

    // a seat's own player types; somebody whose seat was taken back doesn't
    await host.rpc({ cmd: 'bind_slot', slot: 2, profile: 22 });
    await connect(page, host.rpc, 'coop', 2, 22);
    await send('coop', ...type(0x42));
    await sleep(300);
    assert.deepEqual(now().map((k) => k.code), [98, 98]);

    // nonsense is dropped, and the game goes on
    await send('player', { type: 'key' }, { type: 'key', vk: 'x' }, { type: 'key', vk: 9999, down: true }, { type: 'key', vk: -5, down: true });
    await send('player', ...type(0x5a));
    await sleep(300);
    assert.deepEqual(now().map((k) => k.code), [122, 122]);

    // numbered presses: one that got lost comes with the next, one that comes
    // twice or late counts once, and nonsense in between doesn't stop them
    const log = (...numbers) => ({
      type: 'presses',
      log: numbers.map((n) => ({ n, type: 'key', vk: 0x40 + Math.ceil(n / 2), down: n % 2 === 1, mods: 0 })),
    });
    await send('player', log(1)); // a down
    await send('player', log(1, 2, 3)); // a up, b down
    await sleep(100);
    await send('player', log(1), log(2, 3), log(4, 5, 6)); // the first again, late
    await send('player', { type: 'presses' }, { type: 'presses', log: [{ n: 'x' }] }, { type: 'presses', log: [{ n: 7 }] });
    await send('player', log(8, 9, 10));
    await sleep(300);
    const heard = now().map((k) => (k.down ? 'v' : '^') + String.fromCharCode(k.code));
    assert.equal(heard.join(' '), 'va ^a vb ^b vc ^c ve ^e');

    // the connection goes with a key down
    await send('player', { type: 'key', vk: 0x41, down: true, mods: 0 });
    await sleep(300);
    await page.evaluate(() => { window.player.close(); window.coop.close(); });
    for (let i = 0; i < 60 && host.keys.length < 2; ++i) await sleep(250);
    assert.deepEqual(now().map((k) => [k.down, k.code]), [[true, 97], [false, 97]]);
    console.log('keyboard: ok');
  } finally {
    await browser.close();
    for (const h of hosts) h.proc.kill();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
