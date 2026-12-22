import { describe, expect, it } from 'vitest';

import { DEFAULT_KEY_TO_RETRO_BIT, buildKeyMap, encodeBinaryInputPacket } from './use-games-webrtc';

describe('compact binary DataChannel input packet', () => {
  it('encodes 24-byte little-endian layout matching emu_host stream_control.hpp', () => {
    const buf = encodeBinaryInputPacket(2, 0x0000_0105, [-12345, 32767, -32767, 512], 42, 7);
    expect(buf.byteLength).toBe(24);
    const v = new DataView(buf);
    expect(v.getUint8(0)).toBe(0x53); // 'S'
    expect(v.getUint8(1)).toBe(0x01); // v1
    expect(v.getUint8(2)).toBe(2); // slot P2
    expect(v.getUint8(3)).toBe(0);
    expect(v.getUint32(4, true)).toBe(0x0105);
    expect(v.getInt16(8, true)).toBe(-12345);
    expect(v.getInt16(10, true)).toBe(32767);
    expect(v.getInt16(12, true)).toBe(-32767);
    expect(v.getInt16(14, true)).toBe(512);
    expect(v.getUint32(16, true)).toBe(42);
    expect(v.getUint32(20, true)).toBe(7);
  });

  it('clamps slot and axis bounds cleanly', () => {
    const buf = encodeBinaryInputPacket(99, 0, [99999, -99999, 0, 0], 1, 1);
    const v = new DataView(buf);
    expect(v.getUint8(2)).toBe(4);
    expect(v.getInt16(8, true)).toBe(32767);
    expect(v.getInt16(10, true)).toBe(-32767);
  });
});

describe('custom keyboard binding overrides', () => {
  it('replaces overridden default bit without leaving duplicate default key bound', () => {
    const map = buildKeyMap({ KeyJ: 0 }); // Rebind B (bit 0) from KeyZ -> KeyJ
    expect(map.KeyJ).toBe(0);
    expect(map.KeyZ).toBeUndefined();
    expect(map.KeyX).toBe(DEFAULT_KEY_TO_RETRO_BIT.KeyX);
  });
});
