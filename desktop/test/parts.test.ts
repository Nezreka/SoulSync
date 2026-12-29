import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { createServer as httpServer } from 'node:http';
import { createServer } from 'node:net';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';

import { type Bundle, bundleFrom, dropOthers, serverFolder } from '../src/bundle';
import { Discord, Status, activity, frame, places } from '../src/discord';
import { environment, firstSettings, isFree, lanAddress, portNear } from '../src/server';
import { Store, clean } from '../src/store';

const temp = () => mkdtempSync(join(process.env.SOULSYNC_TEST_TEMP ?? tmpdir(), 'ssd-'));

test('settings survive nonsense in the file, and a half written one', () => {
  assert.equal(clean('what').current, null);
  assert.equal(clean({ closeToTray: 'no', here: { port: 3 }, page: '//evil', current: 'gone' }).closeToTray, true);
  assert.equal(clean({ here: { port: 3 } }).here.port, 8008);
  assert.equal(clean({ page: '//evil' }).page, '/player');
  assert.equal(clean({ current: 'gone' }).current, null);
  assert.equal(clean({ servers: [{ id: 'a', home: 'javascript:1' }, null, { id: 'b', home: 'http://b' }] }).servers.length, 1);
  const dir = temp();
  const file = join(dir, 'in', 'settings.json');
  const store = new Store(file);
  store.keep({ id: 'a', name: 'nas', home: 'http://nas:8008' });
  store.change({ current: 'a' });
  store.keep({ id: 'a', name: 'nas', home: 'http://nas:8008', key: 'k' });
  assert.equal(new Store(file).server()?.key, 'k');
  assert.equal(existsSync(`${file}.new`), false);
  store.forget('a');
  assert.equal(new Store(file).value.current, null);
  writeFileSync(file, '{"servers": [');
  assert.deepEqual(new Store(file).value.servers, []);
  rmSync(dir, { recursive: true });
});

/** a tiny server.tar.gz and the web server that hands it out */
async function release(dir: string) {
  mkdirSync(join(dir, 'src', 'soulsync'), { recursive: true });
  writeFileSync(join(dir, 'src', 'soulsync', 'web_server.py'), 'print(1)\n'.repeat(4000));
  writeFileSync(join(dir, 'src', 'soulsync', 'big.bin'), randomBytes(400_000));
  const file = join(dir, 'server.tar.gz');
  const tar = process.platform === 'win32' ? join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'tar.exe') : 'tar';
  assert.equal(spawnSync(tar, ['-czf', file, '-C', join(dir, 'src'), 'soulsync']).status, 0);
  const bytes = readFileSync(file);
  const asked: (string | undefined)[] = [];
  const state = { bytes, cut: 0 };
  const web = httpServer((req, res) => {
    asked.push(req.headers.range);
    const from = Number(/bytes=(\d+)-/.exec(req.headers.range ?? '')?.[1] ?? 0);
    res.writeHead(from ? 206 : 200, { 'Content-Length': state.bytes.length - from });
    if (state.cut) {
      res.write(state.bytes.subarray(from, from + state.cut), () => setTimeout(() => res.destroy(), 150));
      state.cut = 0;
    } else res.end(state.bytes.subarray(from));
  });
  await new Promise<void>((ok) => web.listen(0, '127.0.0.1', ok));
  const info: Bundle = {
    version: '3.7.6',
    file: 'soulsync-server-3.7.6.tar.gz',
    url: `http://127.0.0.1:${(web.address() as AddressInfo).port}/x`,
    sha256: createHash('sha256').update(bytes).digest('hex'),
    size: bytes.length,
  };
  return { info, asked, state, end: () => web.close() };
}

test('the server is fetched once, goes on after a cut, and old ones go', async () => {
  const dir = temp();
  const root = join(dir, 'server');
  const { info, asked, state, end } = await release(dir);
  const none = () => undefined;
  const go = () => serverFolder(info, root, none, new AbortController().signal);
  state.cut = 250_000;
  await assert.rejects(go());
  const half = statSync(join(root, info.file)).size;
  assert.ok(half > 0 && half < info.size, String(half));
  const place = await go();
  assert.equal(asked.at(-1), `bytes=${half}-`);
  assert.ok(existsSync(join(place, 'soulsync', 'web_server.py')));
  assert.equal(existsSync(join(root, info.file)), false);
  const before = asked.length;
  assert.equal(await go(), place);
  assert.equal(asked.length, before);
  mkdirSync(join(root, '3.7.5', 'soulsync'), { recursive: true });
  dropOthers(info, root);
  assert.equal(existsSync(join(root, '3.7.5')), false);
  assert.ok(existsSync(place));
  end();
  rmSync(dir, { recursive: true });
});

test('a file that is not the one it should be is never unpacked', async () => {
  const dir = temp();
  const root = join(dir, 'server');
  const { info, state, end } = await release(dir);
  const go = () => serverFolder(info, root, () => undefined, new AbortController().signal);
  const good = state.bytes;
  state.bytes = Buffer.from(good);
  state.bytes[30]! ^= 1;
  await assert.rejects(go(), /isn't the file/);
  assert.equal(existsSync(join(root, '3.7.6')), false);
  assert.equal(existsSync(join(root, info.file)), false);
  state.bytes = Buffer.concat([good, good]);
  await assert.rejects(go(), /bigger/);
  state.bytes = good;
  assert.ok(await go());
  end();
  rmSync(dir, { recursive: true });
});

test('what the app was built with is checked before it is believed', () => {
  const dir = temp();
  const file = join(dir, 'server.json');
  assert.equal(bundleFrom(file), null);
  const good = { version: '3.7.6', file: 'a.tar.gz', url: 'https://x', sha256: 'a'.repeat(64), size: 5 };
  for (const [bad, ok] of [[good, true], [{ ...good, version: '../..' }, false], [{ ...good, file: '../a' }, false], [{ ...good, sha256: '' }, false]] as const) {
    writeFileSync(file, JSON.stringify(bad));
    assert.equal(!!bundleFrom(file), ok, JSON.stringify(bad));
  }
  rmSync(dir, { recursive: true });
});

test('a taken port is left alone', async () => {
  const taken = createServer();
  await new Promise<void>((ok) => taken.listen(0, '0.0.0.0', ok));
  const port = (taken.address() as AddressInfo).port;
  assert.equal(await isFree(port), false);
  assert.notEqual(await portNear(port), port);
  taken.close();
  assert.equal(await portNear(8008, async (p) => p === 8010), 8010);
  await assert.rejects(portNear(8008, async () => false));
});

test("the server gets its own folders and nothing of the person's python", () => {
  const folders = { app: '/app', data: '/data', music: '/music' };
  const env = environment(folders, 8010, false, { Path: '/usr/bin', PYTHONPATH: '/evil', SOULSYNC_WEB_BIND_HOST: '0.0.0.0', DATABASE_PATH: '/other.db', HOME: '/me', HTTP_PROXY: 'p' });
  assert.equal(env.PYTHONPATH, undefined);
  assert.equal(env.SOULSYNC_WEB_BIND_HOST, '127.0.0.1');
  assert.equal(environment(folders, 8010, true, {}).SOULSYNC_WEB_BIND_HOST, '0.0.0.0');
  assert.equal(env.DATABASE_PATH, join('/data', 'music_library.db'));
  assert.equal(env.HTTP_PROXY, 'p');
  assert.ok(env.Path?.startsWith(join('/app', 'bin')) && env.Path.endsWith('/usr/bin'));
  assert.equal((firstSettings(folders).soulseek as Record<string, string>).transfer_path, '/music');
});

test('the address for other devices is one they can use', () => {
  const net = (address: string) => [{ family: 'IPv4', internal: false, address }] as never;
  assert.equal(lanAddress(8008, { 'vEthernet (WSL)': net('172.20.1.1'), Ethernet: net('192.168.1.7') }), 'http://192.168.1.7:8008');
  assert.equal(lanAddress(8008, { docker0: net('172.17.0.1'), eth0: net('8.8.4.4') }), null);
});

test('a song on the discord profile', () => {
  const at = 1_800_000_000_000;
  assert.deepEqual(activity({ title: 'U', artist: 'Halden', album: 'Paper', cover: 'https://c', position: 30, duration: 200 }, at), {
    type: 2,
    status_display_type: 2,
    details: '"U"',
    instance: false,
    state: 'Halden',
    timestamps: { start: 1_799_999_970, end: 1_800_000_170 },
    assets: { large_image: 'https://c', large_text: 'Paper' },
  });
  assert.equal((activity({ title: 'x'.repeat(300) }, at) as { details: string }).details.length, 128);
});

test('it is only told when something changed, and a discord that is off is left alone', async () => {
  const said: (object | null)[] = [];
  let there = true;
  const status = new Status({ show: async (what) => (said.push(what), there), end: () => undefined });
  const song = (position: number, title = 'Paper Boats') => ({ title, position, duration: 200 });
  await status.tick(null, 100_000);
  assert.equal(said.length, 0);
  await status.tick(song(0), 110_000);
  await status.tick(song(5), 115_000);
  await status.tick(song(10), 120_000);
  assert.equal(said.length, 1);
  await status.tick(song(90), 125_000);
  assert.equal(said.length, 2);
  await status.tick(null, 130_000);
  assert.equal(said.at(-1), null);
  there = false;
  await status.tick(song(0), 140_000);
  await status.tick(song(5), 145_000);
  assert.equal(said.length, 4);
  there = true;
  await status.tick(song(16), 156_000);
  assert.equal(said.length, 5);
  assert.equal(status.there, true);
});

test('discord is talked to the way it wants it', async () => {
  const dir = temp();
  const path = process.platform === 'win32' ? `\\\\?\\pipe\\ssd-test-${process.pid}` : join(dir, 's');
  const got: { op: number; body: Record<string, unknown> }[] = [];
  const discord = createServer((line) => {
    let rest = Buffer.alloc(0);
    line.on('data', (d) => {
      rest = Buffer.concat([rest, d]);
      while (rest.length >= 8 && rest.length >= 8 + rest.readUInt32LE(4)) {
        const size = rest.readUInt32LE(4);
        const body = JSON.parse(rest.subarray(8, 8 + size).toString()) as Record<string, unknown>;
        got.push({ op: rest.readUInt32LE(0), body });
        rest = rest.subarray(8 + size);
        if (got.length === 1) line.write(Buffer.concat([frame(3, { a: 1 }), frame(1, { evt: 'READY' })]));
      }
    });
  });
  await new Promise<void>((ok) => discord.listen(path, ok));
  const mine = new Discord('123', () => [`${path}-nobody`, path]);
  assert.equal(await mine.show({ details: 'x' }), true);
  await new Promise((ok) => setTimeout(ok, 100));
  assert.deepEqual(got.map((it) => it.op), [0, 4, 1]);
  assert.deepEqual(got[0]!.body, { v: 1, client_id: '123' });
  assert.equal(got[2]!.body.cmd, 'SET_ACTIVITY');
  mine.end();
  discord.close();
  assert.equal(await new Discord('123', () => [`${path}-nobody`]).show(null), false);
  assert.ok(places('linux', { XDG_RUNTIME_DIR: '/run/user/1' }).includes(join('/run/user/1', 'discord-ipc-0')));
  rmSync(dir, { recursive: true });
});
