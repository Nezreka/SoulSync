import { expect, it, vi } from 'vitest';

import { candidateSender, PadHistory, PictureProgress } from './stream-recovery';
import { encodeBinaryInputPacketV2 as encode } from './use-games-webrtc';

const pad = (seq: number, mask: number, seat = 1, epoch = 1) =>
  encode(seat, mask, [0, 0, 0, 0], seq, epoch, 0, 0);
const sequences = (packet: ArrayBuffer) =>
  Array.from({ length: packet.byteLength / 26 }, (_, i) =>
    new DataView(packet).getUint32(i * 26 + 16, true),
  );

it('carries a one-tick press on the release and retry even if the first packet was lost', () => {
  const h = new PadHistory();
  expect(sequences(h.pack(pad(1, 1), true, 0))).toEqual([1]);
  expect(sequences(h.pack(pad(2, 0), true, 4))).toEqual([2, 1]);
  expect(sequences(h.pack(pad(2, 0), false, 8))).toEqual([2, 1]);
  expect(sequences(h.pack(pad(3, 0), false, 12))).toEqual([3, 1, 2]);
  expect(sequences(h.pack(pad(4, 0, 2), false, 13))).toEqual([4]);
  expect(sequences(h.pack(pad(5, 1), true, 14))).toEqual([5, 1, 2]);
  expect(sequences(h.pack(pad(6, 0), true, 15))).toEqual([6, 2, 5]);
  expect(sequences(h.pack(pad(7, 0, 1, 2), false, 16))).toEqual([7]);
  h.pack(pad(8, 1), true, 30);
  expect(sequences(h.pack(pad(9, 0), true, 71))).toEqual([9]);
});

it('refreshes once before reconnecting when video arrives but decode stalls', () => {
  const p = new PictureProgress();
  const actions = Array.from({ length: 8 }, (_, i) => p.sample(i * 100, 1, 1, i * 1000, true));
  expect(actions.filter(Boolean)).toEqual(['refresh', 'reconnect']);
});

it('does not request keyframes when the compositor alone stalls', () => {
  const p = new PictureProgress();
  const actions = Array.from({ length: 8 }, (_, i) => p.sample(i * 100, i, 1, i * 1000, true));
  expect(actions.filter(Boolean)).toEqual(['reconnect']);
});

it('ignores quiet, hidden, throttled or advancing video', () => {
  const p = new PictureProgress();
  for (let i = 0; i < 30; i++) {
    expect(p.sample(1, 1, 1, i * 1000, true)).toBeUndefined();
    expect(p.sample(i, 1, 1, i * 1000, false)).toBeUndefined();
  }
  for (let i = 0; i < 10; i++) expect(p.sample(i, 1, 1, i * 3000, true)).toBeUndefined();
  for (let i = 0; i < 10; i++) expect(p.sample(i, i, i, i * 1000, true)).toBeUndefined();
});

it('retries a failed early candidate only after the answer, scoped to its peer', async () => {
  let stale = false;
  const send = vi.fn().mockRejectedValueOnce(new Error('early')).mockResolvedValue({ ok: true });
  const offer = candidateSender(send, () => stale);
  offer.submit('early', '0');
  offer.submit('ok', '1');
  await Promise.resolve();
  await Promise.resolve();
  expect(send).toHaveBeenCalledTimes(2);
  offer.accepted();
  expect(send.mock.calls).toEqual([
    ['early', '0'],
    ['ok', '1'],
    ['early', '0'],
  ]);
  send.mockResolvedValueOnce({ ok: false });
  offer.submit('late', '2');
  stale = true;
  await Promise.resolve();
  await Promise.resolve();
  expect(send).toHaveBeenCalledTimes(4);
});
