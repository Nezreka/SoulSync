import assert from 'node:assert/strict';
import { createHash, generateKeyPairSync, sign } from 'node:crypto';
import { test } from 'node:test';

import { type Ask, candidates, find, isPrivate, lookAt, reach } from '../src/address';

const pair = generateKeyPairSync('ed25519');
const raw = pair.publicKey.export({ format: 'der', type: 'spki' }).subarray(12);
const KEY = raw.toString('base64url');
const ID = createHash('sha256').update(raw).digest('hex').slice(0, 12);

const answer = (url: string, away = '', key = pair.privateKey) => {
  const c = new URL(url).searchParams.get('c') ?? '';
  const sig = sign(null, Buffer.from(`soulsync-whoami-v1\n${c}\n${away}`), key).toString('base64url');
  return JSON.stringify({ soulsync_whoami: 1, c, fingerprint: ID, public_url: away, sig });
};
/** servers by address: what they answer, how late, or why not */
const net =
  (hosts: Record<string, { after?: number; status?: number; body?: (url: string) => string; error?: string }>, asked: string[] = []): Ask =>
  async (url) => {
    asked.push(url.split('/api/')[0]!);
    const it = hosts[url.split('/api/')[0]!];
    if (it?.after) await new Promise((ok) => setTimeout(ok, it.after));
    if (!it || it.error) throw new Error(it?.error ?? 'ECONNREFUSED');
    return { status: it.status ?? 200, text: async () => (it.body ?? answer)(url) };
  };

test('what somebody types becomes the likely addresses', () => {
  assert.deepEqual(candidates('192.168.1.20'), ['http://192.168.1.20:8008', 'http://192.168.1.20', 'https://192.168.1.20']);
  assert.deepEqual(candidates(' nas:8008 '), ['http://nas:8008', 'https://nas:8008']);
  assert.deepEqual(candidates('music.example.com'), ['https://music.example.com']);
  assert.deepEqual(candidates('http://music.example.com'), ['http://music.example.com']);
  assert.deepEqual(candidates('https://example.com/soulsync/player'), [
    'https://example.com',
    'https://example.com/soulsync',
    'https://example.com/soulsync/player',
  ]);
  assert.deepEqual(candidates('http://10.0.0.4:80'), ['http://10.0.0.4']);
  for (const nothing of ['', '   ', 'ftp://nas', 'file:///etc/passwd', 'http://']) assert.deepEqual(candidates(nothing), [], nothing);
});

test('a password never goes over plain http to a public name by itself', () => {
  for (const host of ['music.example.com', 'music.example.com:8008', '8.8.8.8:8008'])
    assert.ok(candidates(host).every((it) => it.startsWith('https://')), host);
});

test('which addresses are at home', () => {
  for (const yes of ['localhost', 'nas', 'nas.local', '10.1.2.3', '172.20.0.1', '192.168.0.9', '100.90.1.1', '127.0.0.1', '[::1]', '[fd12::4]'])
    assert.ok(isPrivate(yes), yes);
  for (const no of ['example.com', '8.8.8.8', '172.40.0.1', '100.20.0.1', '[2001:db8::1]', 'nas.local.example.com'])
    assert.ok(!isPrivate(no), no);
});

test('the server is found behind whatever was typed', async () => {
  const ask = net({ 'http://nas:8008': { body: () => '<html>' }, 'https://nas:8008': {} });
  const look = await find('nas:8008/player/music', ask);
  assert.deepEqual(look.ok && [look.base, look.id], ['https://nas:8008', ID]);
});

test('why there is none is said as exactly as it can be', async () => {
  const code = async (typed: string, ask: Ask) => {
    const look = await find(typed, ask);
    return look.ok ? 'ok' : look.code;
  };
  assert.equal(await code('', net({})), 'empty');
  assert.equal(await code('nas:8008', net({})), 'nobody');
  assert.equal(await code('nas:8008', net({ 'http://nas:8008': { body: () => '{"hello":1}' } })), 'other');
  assert.equal(await code('music.example.com', net({ 'https://music.example.com': { status: 302 } })), 'gate');
  assert.equal(await code('music.example.com', net({ 'https://music.example.com': { error: 'net::ERR_CERT_AUTHORITY_INVALID' } })), 'cert');
});

test('an answer to another question is no answer', async () => {
  const old = answer('http://nas:8008/api/devices/whoami?c=something-from-yesterday');
  const look = await lookAt('http://nas:8008', net({ 'http://nas:8008': { body: () => old } }));
  assert.equal(look.ok, false);
});

const server = { id: ID, name: 'nas', home: 'http://192.168.1.20:8008', away: 'https://music.example.com', key: KEY };

test('at home the home address wins, also when it is the slower one', async () => {
  const asked: string[] = [];
  assert.equal(await reach(server, net({ [server.home]: { after: 60 }, [server.away]: {} }, asked), 200), server.home);
  assert.deepEqual(asked, [server.home]);
});

test('away from home the other one is taken', async () => {
  assert.equal(await reach(server, net({ [server.away]: { body: (u) => answer(u, server.away) } }), 5000), server.away);
  assert.equal(await reach(server, net({ [server.home]: { after: 400 }, [server.away]: {} }), 30), server.away);
  assert.equal(await reach(server, net({}), 10), null);
});

test("the same numbers in somebody else's network are not your server", async () => {
  const other = generateKeyPairSync('ed25519').privateKey;
  const fake = { body: (u: string) => answer(u, '', other) };
  assert.equal(await reach(server, net({ [server.home]: fake, [server.away]: {} }), 10), server.away);
  assert.equal(await reach(server, net({ [server.home]: fake }), 10), null);
});

test('without its key a server is only looked for one address after the other', async () => {
  const { key: _key, ...plain } = server;
  assert.equal(await reach(plain, net({ [server.home]: {}, [server.away]: {} }), 10), server.home);
  assert.equal(await reach(plain, net({ [server.away]: {} }), 10), server.away);
});
