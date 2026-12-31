// The leading snapshot remains v2. Capability 4 adds up to two earlier
// digital transitions in the same datagram, oldest first. Repeating the
// release also repeats the missing press, even when the axis has moved.
export class PadHistory {
  private edges = new Map<number, { packet: ArrayBuffer; at: number; seq: number }[]>();

  pack(packet: ArrayBuffer, edge: boolean, now: number) {
    const view = new DataView(packet);
    const seat = view.getUint8(2);
    const seq = view.getUint32(16, true);
    const epoch = view.getUint32(20, true);
    let log = this.edges.get(seat);
    if (!log && !edge) return packet;
    if (!log || (log.length && new DataView(log[0].packet).getUint32(20, true) !== epoch)) {
      log = [];
      this.edges.set(seat, log);
    }
    while (log.length && now - log[0].at > 40) log.shift();
    // Retrying the same sequence must never append itself.
    const count = log.length - Number(log.at(-1)?.seq === seq);
    let out = packet;
    if (count) {
      out = new ArrayBuffer(26 * (1 + count));
      const bytes = new Uint8Array(out);
      bytes.set(new Uint8Array(packet));
      for (let i = 0; i < count; i++) bytes.set(new Uint8Array(log[i].packet), 26 * (i + 1));
    }
    if (edge && log.at(-1)?.seq !== seq) {
      log.push({ packet, at: now, seq });
      if (log.length > 2) log.shift();
    }
    return out;
  }
}

// A peer can remain connected while the decoder or presentation stops.
// With no incoming bytes require fresh evidence from the host. A quiet
// stream, missing replies or an older host may just mean a paused game.
// Read once per stats interval, only on a visible, playing video.
export class PictureProgress {
  private last?: { bytes: number; decoded: number; shown: number; at: number; sent: number };
  probe = false;
  private blocked = 0;

  sample(bytes: number, decoded: number, shown: number, at: number, playing: boolean, sent = 0) {
    const prev = this.last;
    this.probe = playing && !!prev && bytes === prev.bytes && shown === prev.shown;
    this.last = playing ? { bytes, decoded, shown, at, sent } : undefined;
    if (
      !playing ||
      !prev ||
      bytes < prev.bytes ||
      (bytes === prev.bytes && (!prev.sent || sent <= prev.sent)) ||
      decoded < prev.decoded ||
      shown !== prev.shown ||
      at - prev.at > 2500 ||
      at - prev.at < 500
    ) {
      this.blocked = 0;
      return;
    }
    this.blocked++;
    if (this.blocked === 2 && decoded === prev.decoded) return 'refresh';
    if (this.blocked === 5) return 'reconnect';
  }
}

// Candidates can arrive before the offer's HTTP request has installed the
// new peer. Keep trickling immediately, retry a rejection once after the
// answer. Disposal invalidates both in-flight and queued candidates.
export function candidateSender(
  send: (candidate: string, mid: string) => Promise<{ ok: boolean }>,
  stale: () => boolean,
  waitForOffer = false,
) {
  let answered = false;
  const pending: Array<() => void> = [];
  function submit(candidate: string, mid: string) {
    if (stale()) return;
    if (waitForOffer && !answered) {
      if (pending.length < 64) pending.push(() => submit(candidate, mid));
      return;
    }
    const retry = () => {
      if (!stale()) void send(candidate, mid).catch(() => {});
    };
    void send(candidate, mid)
      .catch(() => ({ ok: false }))
      .then(({ ok }) => {
        if (ok || stale()) return;
        if (answered) retry();
        else if (pending.length < 64) pending.push(retry);
      });
  }
  return {
    submit,
    accepted() {
      answered = true;
      pending.splice(0).forEach((retry) => retry());
    },
  };
}
