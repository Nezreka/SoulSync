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

  it.each([true, false])(
    'uses the first subsequent display across RTP wrap (echo first %s)',
    (early) => {
      const m = new InputLatencyMeter();
      m.noteSent(1, 100);
      m.notePresented(0xfffff900, 110);
      if (early) m.noteAck(1, 0xffffff00);
      m.notePresented(494, 130);
      m.notePresented(1994, 148);
      if (!early) m.noteAck(1, 0xffffff00);
      m.noteAck(1, 0xffffff00);
      expect(m.count).toBe(1);
      expect(m.percentile(0.5)).toBe(30);
    },
  );

  it('does not carry an acknowledged change across a stall to another press', () => {
    const m = new InputLatencyMeter();
    m.noteSent(1, 10);
    m.noteAck(1, 1000);
    m.notePresented(5501, 80);
    m.noteSent(2, 200);
    m.noteAck(2, 18000);
    m.notePresented(18000, 240);
    expect(m.count).toBe(1);
    expect(m.percentile(0.99)).toBe(40);
  });

  it('accepts 50 ms exactly and resolves coalesced inputs across sequence wrap', () => {
    const m = new InputLatencyMeter();
    m.noteSent(0xffffffff, 10);
    m.noteSent(1, 25);
    m.noteAck(1, 9000);
    m.notePresented(13500, 80);
    expect(m.count).toBe(2);
    expect(m.percentile(0)).toBe(55);
    expect(m.percentile(1)).toBe(70);
  });

  it('resolves a 120 fps source on a 60 Hz callback schedule without timing the next change', () => {
    const m = new InputLatencyMeter(240);
    for (let i = 0; i < 120; i++) {
      const pts = i * 15000;
      m.noteSent(i + 1, i * 166);
      m.noteAck(i + 1, pts + 750);
      m.notePresented(pts + 1500, i * 166 + 34);
    }
    expect(m.count).toBe(120);
    expect(m.percentile(0.99)).toBe(34);
  });

  it('keeps exact and skipped acknowledgements independent even when they share one presentation', () => {
    const m = new InputLatencyMeter();
    m.noteSent(1, 100);
    m.noteAck(1, 750);
    m.noteSent(2, 110);
    m.noteAck(2, 1500);
    m.notePresented(1500, 140);
    expect(m.count).toBe(2);
    expect(m.percentile(0)).toBe(30);
    expect(m.percentile(1)).toBe(40);
  });

  it('does not use an old presentation or a distant one for a late acknowledgement', () => {
    const m = new InputLatencyMeter();
    m.noteSent(1, 0);
    m.notePresented(11000, 15);
    m.notePresented(17000, 85);
    m.noteAck(1, 12000);
    m.noteSent(2, 105);
    m.noteAck(2, 19000);
    m.notePresented(19000, 125);
    expect(m.count).toBe(1);
    expect(m.percentile(0.99)).toBe(20);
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
