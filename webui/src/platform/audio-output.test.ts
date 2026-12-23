import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as Output from './audio-output';

/**
 * a browser with two outputs besides its default. jsdom has none of this, so
 * elements, contexts and the device list are stand-ins with the browser's rules:
 * setSinkId refuses an id that isn't connected.
 */
const HEADSET = { id: 'h1', label: 'USB headset' };
const TV = { id: 't1', label: 'Living room TV' };

const connected = new Map<string, string>();
const media = new EventTarget() as EventTarget & Record<string, unknown>;
const toasts: string[] = [];

const refuse = (id: string) => Promise.reject(new DOMException(id, 'NotFoundError'));
async function sink(this: { sink?: string }, id: string) {
  if (id && !connected.has(id)) return refuse(id);
  this.sink = id;
}

function element() {
  const el = document.createElement('audio') as HTMLAudioElement & { sink?: string };
  let paused = true;
  Object.defineProperty(el, 'paused', { get: () => paused });
  el.play = async () => {
    paused = false;
    el.dispatchEvent(new Event('play'));
  };
  el.pause = () => void (paused = true);
  return el;
}

function context(own: boolean) {
  const node = () => {
    const n = {
      to: [] as unknown[],
      connect: (x: unknown) => (n.to.push(x), x),
      disconnect: () => void (n.to = []),
    };
    return n;
  };
  const ctx = {
    state: 'running',
    destination: { name: 'default' },
    createGain: node,
    createMediaStreamDestination: () => ({ name: 'stream', stream: { id: 's' } }),
    ...(own ? { setSinkId: sink } : {}),
  };
  return ctx as unknown as AudioContext & { sink?: string };
}
type Node = { to: unknown[] };

async function plug(...outputs: Output.AudioOutput[]) {
  connected.clear();
  for (const o of outputs) connected.set(o.id, o.label);
  media.dispatchEvent(new Event('devicechange'));
  await new Promise((r) => setTimeout(r, 0));
}

beforeEach(async () => {
  localStorage.clear();
  toasts.length = 0;
  Object.defineProperty(HTMLMediaElement.prototype, 'setSinkId', {
    value: sink,
    configurable: true,
  });
  Object.defineProperty(HTMLMediaElement.prototype, 'srcObject', {
    value: null,
    writable: true,
    configurable: true,
  });
  Object.defineProperty(navigator, 'mediaDevices', { value: media, configurable: true });
  media.enumerateDevices = async () => [
    { kind: 'audioinput', deviceId: 'mic', label: 'Mic' },
    { kind: 'audiooutput', deviceId: 'default', label: 'Default' },
    ...[...connected].map(([deviceId, label]) => ({ kind: 'audiooutput', deviceId, label })),
  ];
  delete media.selectAudioOutput;
  vi.stubGlobal('showToast', (text: string) => toasts.push(text));
  Output.resetOutputForTests();
  await plug(HEADSET, TV);
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete (HTMLMediaElement.prototype as { setSinkId?: unknown }).setSinkId;
});

describe('picking an output', () => {
  it('moves everything that plays, now and later, and is there after a reload', async () => {
    const [a, b] = [element(), element()];
    const ctx = context(true);
    Output.onOutput(a);
    Output.speakers(ctx);
    await Output.refreshOutputs();
    expect(Output.outputState().outputs).toEqual([HEADSET, TV]);
    expect(await Output.chooseOutput(HEADSET)).toBe(true);
    Output.onOutput(b); // a crossfade's other element
    expect([a.sink, b.sink, ctx.sink]).toEqual(['h1', 'h1', 'h1']);

    Output.resetOutputForTests();
    expect(Output.outputState().chosen).toEqual(HEADSET);
    const later = element();
    Output.onOutput(later);
    expect(later.sink).toBe('h1');
    await Output.chooseOutput(null);
    expect(later.sink).toBe('');
    Output.resetOutputForTests();
    expect(Output.outputState().chosen).toBeNull();
  });

  it('one that refuses leaves the last one playing', async () => {
    const a = element();
    Output.onOutput(a);
    await Output.chooseOutput(HEADSET);
    expect(await Output.chooseOutput({ id: 'gone', label: 'Gone' })).toBe(false);
    expect(a.sink).toBe('h1');
    expect(Output.outputState().chosen).toEqual(HEADSET);
  });

  it('a context that can’t be moved plays through an element that can', async () => {
    const ctx = context(false);
    const out = Output.speakers(ctx) as unknown as Node;
    expect(out.to).toEqual([ctx.destination]);
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockReturnValue();
    await Output.chooseOutput(TV);
    expect(out.to).toEqual([{ name: 'stream', stream: { id: 's' } }]);
    await Output.chooseOutput(null);
    expect(out.to).toEqual([ctx.destination]);
  });

  it('is not offered where the browser can’t', () => {
    delete (HTMLMediaElement.prototype as { setSinkId?: unknown }).setSinkId;
    expect(Output.canPickOutput()).toBe(false);
    const ctx = context(false);
    expect(Output.speakers(ctx)).toBe(ctx.destination);
  });
});

describe('an output that goes away', () => {
  it('the default takes over, it’s said once, and it plays again when it’s back', async () => {
    const a = element();
    Output.onOutput(a);
    await Output.chooseOutput(HEADSET);
    await a.play();
    await plug(TV);
    expect(a.sink).toBe('');
    expect(Output.outputInUse()).toBe('');
    await plug(TV);
    await a.play();
    expect(toasts).toEqual(["USB headset isn't connected. Playing on the default output."]);
    await plug(TV, HEADSET);
    expect(a.sink).toBe('h1');
    expect(Output.outputState()).toMatchObject({ chosen: HEADSET, missing: false });
    expect(toasts).toHaveLength(1);
  });

  it('gone since the last visit: it’s said when something plays, not before', async () => {
    localStorage.setItem('soulsync-audio-output', JSON.stringify(HEADSET));
    Output.resetOutputForTests();
    connected.delete('h1');
    const a = element();
    const said: string[] = [];
    Output.onOutput(a, (text) => said.push(text));
    await new Promise((r) => setTimeout(r, 0));
    expect(said).toEqual([]);
    await a.play();
    expect(said).toEqual(["USB headset isn't connected. Playing on the default output."]);
    // the choice is kept
    expect(Output.outputState().chosen).toEqual(HEADSET);
  });

  it('a browser that names no outputs says nothing about this one', async () => {
    const a = element();
    Output.onOutput(a);
    await Output.chooseOutput(HEADSET);
    media.enumerateDevices = async () => [{ kind: 'audiooutput', deviceId: '', label: '' }];
    await Output.refreshOutputs();
    expect(Output.outputState()).toMatchObject({ missing: false, more: 'allow', outputs: [] });
    expect(a.sink).toBe('h1');
  });
});

describe('seeing more outputs', () => {
  it('asks with the browser’s own picker where there is one', async () => {
    const a = element();
    Output.onOutput(a);
    media.selectAudioOutput = async () => ({ deviceId: 't1', label: TV.label });
    await Output.refreshOutputs();
    expect(Output.outputState().more).toBe('ask');
    expect(await Output.moreOutputs()).toBe(true);
    expect(a.sink).toBe('t1');
    media.selectAudioOutput = () => Promise.reject(new DOMException('', 'NotAllowedError'));
    expect(await Output.moreOutputs()).toBe(false);
    expect(a.sink).toBe('t1');
  });

  it('else for the leave that names them, and lets the microphone go at once', async () => {
    const stop = vi.fn();
    media.getUserMedia = vi.fn(async () => ({ getTracks: () => [{ stop }] }));
    expect(await Output.moreOutputs()).toBe(true);
    expect(stop).toHaveBeenCalledTimes(1);
    expect(Output.outputState().outputs).toEqual([HEADSET, TV]);
    expect(Output.outputState().more).toBeNull();
  });
});
