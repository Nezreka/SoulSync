import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { createServer as httpServer } from 'node:http';
import { createServer } from 'node:net';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { zstdCompressSync } from 'node:zlib';

import { type Bundle, type Part, type Step, bundleFrom, dropOthers, fetchPictures, serverPlaces, toFetch, toFetchLater } from '../src/bundle';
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

/** three tiny parts and the web server that hands them out */
async function release(dir: string) {
  const files: Record<string, string> = {
    'python/python/bin/python3': 'x',
    'soulsync/soulsync/web_server.py': 'print(1)\n'.repeat(4000),
    'pictures/webui/static/screensaver/sea.png': 'sea',
  };
  for (const [name, text] of Object.entries(files)) {
    mkdirSync(join(dir, name, '..'), { recursive: true });
    writeFileSync(join(dir, name), text);
  }
  writeFileSync(join(dir, 'soulsync', 'soulsync', 'big.bin'), randomBytes(400_000));
  const tar = process.platform === 'win32' ? join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'tar.exe') : 'tar';
  const asked: string[] = [];
  const state = { bytes: {} as Record<string, Buffer>, cut: 0 };
  const web = httpServer((req, res) => {
    asked.push(`${req.url} ${req.headers.range ?? 'all'}`);
    const bytes = state.bytes[(req.url ?? '').slice(1)] as Buffer;
    const from = Number(/bytes=(\d+)-/.exec(req.headers.range ?? '')?.[1] ?? 0);
    res.writeHead(from ? 206 : 200, { 'Content-Length': bytes.length - from });
    if (state.cut && req.url === '/soulsync.tar.zst') {
      res.write(bytes.subarray(from, from + state.cut), () => setTimeout(() => res.destroy(), 150));
      state.cut = 0;
    } else res.end(bytes.subarray(from));
  });
  await new Promise<void>((ok) => web.listen(0, '127.0.0.1', ok));
  const parts = (['python', 'soulsync', 'pictures'] as const).map((name) => {
    const made = join(dir, `${name}.tar`);
    assert.equal(spawnSync(tar, ['-cf', made, '-C', join(dir, name), name === 'pictures' ? 'webui' : name]).status, 0);
    // the pictures are packed already
    const file = name === 'pictures' ? `${name}.tar` : `${name}.tar.zst`;
    const bytes = name === 'pictures' ? readFileSync(made) : zstdCompressSync(readFileSync(made));
    state.bytes[file] = bytes;
    return {
      name,
      key: `${name[0]}1`,
      file,
      url: `http://127.0.0.1:${(web.address() as AddressInfo).port}/${file}`,
      sha256: createHash('sha256').update(bytes).digest('hex'),
      size: bytes.length,
      ...(name === 'pictures' ? { links: ['webui/static/screensaver'] } : {}),
    };
  });
  const info: Bundle = { version: '3.7.6', parts };
  return { info, asked, state, end: () => web.close() };
}

/** another file for a part, with its right size and sum */
function swap(it: Part, state: { bytes: Record<string, Buffer> }, tar: Buffer): Part {
  const bytes = zstdCompressSync(tar);
  state.bytes[it.file] = bytes;
  return { ...it, size: bytes.length, sha256: createHash('sha256').update(bytes).digest('hex') };
}

const quiet = () => undefined;
const going = () => new AbortController().signal;

test('tar being done before the last bytes are through is no failure, half an archive is', async () => {
  const dir = temp();
  const { info, state, end } = await release(dir);
  const [python, soulsync, pictures] = info.parts as [Part, Part, Part];
  // what comes after the end mark: tar has no use for it and leaves
  const long = swap(python, state, Buffer.concat([readFileSync(join(dir, 'python.tar')), Buffer.alloc(24_000_000)]));
  const places = await serverPlaces({ ...info, parts: [long, soulsync, pictures] }, join(dir, 'a'), quiet, going());
  assert.ok(existsSync(join(places.python, 'python', 'bin', 'python3')));
  assert.ok(existsSync(join(places.soulsync, 'soulsync', 'web_server.py')));

  const whole = readFileSync(join(dir, 'soulsync.tar'));
  const half = swap(soulsync, state, whole.subarray(0, Math.floor(whole.length / 2)));
  await assert.rejects(serverPlaces({ ...info, parts: [long, half, pictures] }, join(dir, 'a2'), quiet, going()), /Couldn't unpack the server/);
  assert.equal(readdirSync(join(dir, 'a2')).includes('soulsync-s1'), false);
  end();
  rmSync(dir, { recursive: true });
});

test('every part is fetched once, goes on after a cut, and only what changed comes again', async () => {
  const dir = temp();
  const root = join(dir, 'server');
  const { info, asked, state, end } = await release(dir);
  const [python, soulsync] = info.parts as [Part, Part, Part];
  const all = python.size + soulsync.size;
  assert.equal(toFetch(info, root), all);
  // the pictures come once soulsync runs, and the first page says so
  assert.equal(toFetchLater(info, root), info.parts[2]?.size);
  const steps: Step[] = [];
  const go = (what = info) => serverPlaces(what, root, (at) => steps.push(at), going());
  state.cut = 250_000;
  await assert.rejects(go());
  const half = statSync(join(root, soulsync.file)).size;
  assert.ok(half > 0 && half < soulsync.size, String(half));
  assert.equal(toFetch(info, root), soulsync.size);
  const places = await go();
  assert.equal(asked.at(-1), `/soulsync.tar.zst bytes=${half}-`);
  assert.equal(asked.filter((it) => it.startsWith('/python')).length, 1);
  assert.deepEqual(steps.at(-1), { what: 'unpack', done: soulsync.size, all: soulsync.size });
  assert.ok(existsSync(join(places.python, 'python', 'bin', 'python3')));
  assert.ok(existsSync(join(places.soulsync, 'soulsync', 'web_server.py')));
  assert.equal(existsSync(join(root, soulsync.file)), false);

  // the pictures come later, into the places that were kept for them
  const sea = (at: string) => join(at, 'soulsync', 'webui', 'static', 'screensaver', 'sea.png');
  assert.equal(existsSync(sea(places.soulsync)), false);
  await fetchPictures(info, root, going());
  assert.equal(readFileSync(sea(places.soulsync), 'utf8'), 'sea');

  const before = asked.length;
  assert.deepEqual(await go(), places);
  await fetchPictures(info, root, going());
  assert.equal(asked.length, before);

  // the next version: python and the pictures stay, and outlive the old one
  const next = { version: '3.7.7', parts: info.parts.map((it) => (it.name === 'soulsync' ? { ...it, key: 's2' } : it)) };
  assert.equal(toFetch(next, root), soulsync.size);
  const newer = await go(next);
  assert.equal(newer.python, places.python);
  assert.deepEqual(asked.slice(before), ['/soulsync.tar.zst all']);
  dropOthers(next, root);
  assert.equal(existsSync(places.soulsync), false);
  assert.equal(readFileSync(sea(newer.soulsync), 'utf8'), 'sea');
  assert.deepEqual(readdirSync(root).sort(), ['pictures-p1', 'python-p1', 'soulsync-s2']);
  end();
  rmSync(dir, { recursive: true });
});

test('a file that is not the one it should be is never unpacked', async () => {
  const dir = temp();
  const root = join(dir, 'server');
  const { info, state, end } = await release(dir);
  const go = () => serverPlaces(info, root, quiet, going());
  const name = 'python.tar.zst';
  const good = state.bytes[name] as Buffer;
  const bad = (state.bytes[name] = Buffer.from(good));
  bad[30]! ^= 1;
  await assert.rejects(go(), /isn't the file/);
  assert.deepEqual(readdirSync(root), []);
  state.bytes[name] = Buffer.concat([good, good]);
  await assert.rejects(go(), /bigger/);
  state.bytes[name] = good;
  assert.ok(await go());
  end();
  rmSync(dir, { recursive: true });
});

test('a file that ends too early leaves nothing that looks whole', async () => {
  const dir = temp();
  const root = join(dir, 'server');
  const { info, state, end } = await release(dir);
  const soulsync = info.parts[1] as Part;
  const torn = (state.bytes[soulsync.file] as Buffer).subarray(0, 200_000);
  state.bytes[soulsync.file] = torn;
  Object.assign(soulsync, { size: torn.length, sha256: createHash('sha256').update(torn).digest('hex') });
  await assert.rejects(serverPlaces(info, root, quiet, going()), /unpack/);
  assert.equal(existsSync(join(root, 'soulsync-s1')), false);
  end();
  rmSync(dir, { recursive: true });
});

test('what the app was built with is checked before it is believed', () => {
  const dir = temp();
  const file = join(dir, 'server.json');
  assert.equal(bundleFrom(file), null);
  const one = (name: string, more = {}) => ({ name, key: 'k1', file: `${name}.tar`, url: 'https://x', sha256: 'a'.repeat(64), size: 5, ...more });
  const with_ = (more = {}, version = '3.7.6') => ({ version, parts: [one('python'), one('soulsync', more), one('pictures', { links: ['webui/static/docs'] })] });
  const cases: [unknown, boolean][] = [
    [with_(), true],
    [with_({}, '../..'), false],
    [with_({ file: '../a' }), false],
    [with_({ key: '..' }), false],
    [with_({ sha256: '' }), false],
    [with_({ links: ['../../x'] }), false],
    [with_({ links: ['/etc'] }), false],
    [{ version: '1', parts: [one('python'), one('python'), one('soulsync')] }, false],
    [{ version: '1' }, false],
  ];
  for (const [it, ok] of cases) {
    writeFileSync(file, JSON.stringify(it));
    assert.equal(!!bundleFrom(file), ok, JSON.stringify(it));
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
  const folders = { python: '/app', soulsync: '/soul', data: '/data', music: '/music' };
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
