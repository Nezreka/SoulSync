import { describe, expect, it } from 'vitest';

import { InputLatencyMeter, intervalBufferMs, intervalLossPct } from './input-latency';

describe('press to screen', () => {
  it('times a change from sending to the frame that read it being shown', () => {
    const m = new InputLatencyMeter();
    m.noteSent(5, 1000);
    m.noteAck(5, 9000); // the echo first
    m.notePresented(9000, 1042); // then the frame shows
    expect(m.percentile(0.5)).toBe(42);
  });

  it('works with the frame shown before its echo arrives', () => {
    const m = new InputLatencyMeter();
    m.noteSent(7, 2000);
    m.notePresented(12000, 2031);
    m.noteAck(7, 12000);
    expect(m.count).toBe(1);
    expect(m.percentile(0.5)).toBe(31);
  });

  it('a frame carrying a later seq answers every earlier change', () => {
    const m = new InputLatencyMeter();
    m.noteSent(1, 0);
    m.noteSent(2, 10);
    m.noteAck(3, 500); // seq 3 was a heartbeat: not timed itself
    m.notePresented(500, 50);
    expect(m.count).toBe(2);
    expect(m.percentile(0)).toBe(40);
    expect(m.percentile(0.99)).toBe(50);
  });

  it('never times a heartbeat, a frame before the change, or a lost change', () => {
    const m = new InputLatencyMeter();
    m.noteSent(10, 100);
    m.noteAck(9, 700); // read input before the change: nothing
    m.notePresented(700, 120);
    expect(m.count).toBe(0);
    m.noteSent(11, 5000);
    m.noteAck(11, 800);
    m.notePresented(800, 5600); // the change from 100 ms is 5.5 s old: lost, not a sample
    expect(m.count).toBe(1);
    expect(m.percentile(0.5)).toBe(600);
  });

  it('uses the same tail ranks as a 100-trial camera run', () => {
    const meter = new InputLatencyMeter(100);
    for (let i = 1; i <= 100; i++) {
      meter.noteSent(i, 0);
      meter.noteAck(i, i);
      meter.notePresented(i, i);
    }
    expect(meter.percentile(0, 60)).toBe(41);
    expect(meter.percentile(0.95)).toBe(95);
    expect(meter.percentile(0.99)).toBe(99);
  });

  it('keeps the recent window', () => {
    const m = new InputLatencyMeter(3);
    for (let i = 1; i <= 5; i++) {
      m.noteSent(i, i * 100);
      m.noteAck(i, i);
      m.notePresented(i, i * 100 + i * 10);
    }
    expect(m.count).toBe(3);
    expect(m.percentile(0)).toBe(30);
  });
});

describe('the receiver report', () => {
  it('loss over the interval, not since the start', () => {
    expect(intervalLossPct(null, { packetsLost: 5, packetsReceived: 95 })).toBe(0);
    expect(
      intervalLossPct(
        { packetsLost: 5, packetsReceived: 95 },
        { packetsLost: 15, packetsReceived: 185 },
      ),
    ).toBe(10);
    expect(
      intervalLossPct(
        { packetsLost: 5, packetsReceived: 95 },
        { packetsLost: 5, packetsReceived: 95 },
      ),
    ).toBe(0);
    // NACK repaired every loss: nothing lost, whatever the NACK count
    expect(
      intervalLossPct(
        { packetsLost: 0, packetsReceived: 100, nackCount: 2 } as never,
        { packetsLost: 0, packetsReceived: 200, nackCount: 7 } as never,
      ),
    ).toBe(0);
  });

  it('buffer delay over the interval', () => {
    expect(
      intervalBufferMs(null, { jitterBufferDelay: 1, jitterBufferEmittedCount: 10 }),
    ).toBeNull();
    expect(
      intervalBufferMs(
        { jitterBufferDelay: 1, jitterBufferEmittedCount: 10 },
        { jitterBufferDelay: 3.4, jitterBufferEmittedCount: 70 },
      ),
    ).toBe(40);
  });
});
