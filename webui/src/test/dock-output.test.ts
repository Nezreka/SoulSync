import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { loadDock, settle } from './dock-player';

/** the dock's output picker, over the one both players share */

const HEADSET = { id: 'h1', label: 'USB headset' };
const TV = { id: 't1', label: 'Living room TV' };

function output(over = {}) {
  let changed = () => {};
  const state = {
    chosen: null as typeof TV | null,
    missing: false,
    outputs: [HEADSET, TV],
    more: null,
    ...over,
  };
  const api = {
    canPickOutput: () => true,
    outputState: () => state,
    refreshOutputs: vi.fn(async () => undefined),
    chooseOutput: vi.fn(async (o: typeof TV | null) => {
      state.chosen = o;
      changed();
      return true;
    }),
    moreOutputs: vi.fn(async () => false),
    speakers: vi.fn(() => ({ name: 'speakers' })),
    subscribeOutput: (fn: () => void) => ((changed = fn), () => undefined),
  };
  window.SoulSyncAudioOutput = api as unknown as typeof window.SoulSyncAudioOutput;
  return { api, state, change: () => changed() };
}

const select = () => document.getElementById('np-v2-output') as HTMLSelectElement;
const rows = () => [...select().options].map((o) => o.textContent);
async function pick(value: string) {
  select().value = value;
  select().dispatchEvent(new Event('change'));
  await settle();
}

beforeEach(() => localStorage.clear());
afterEach(() => delete window.SoulSyncAudioOutput);

describe('the dock output picker', () => {
  it('lists the outputs and plays through the one picked', async () => {
    const { api } = output();
    const dock = loadDock();
    dock.run("npv2SelectTab('settings')");
    expect(api.refreshOutputs).toHaveBeenCalled();
    expect(rows()).toEqual(['Default output', 'USB headset', 'Living room TV']);
    await pick('t1');
    expect(api.chooseOutput).toHaveBeenCalledWith(TV);
    expect(select().value).toBe('t1');
    await pick('');
    expect(api.chooseOutput).toHaveBeenLastCalledWith(null);
    api.chooseOutput.mockResolvedValueOnce(false);
    await pick('h1');
    expect(dock.toasts.at(-1)).toBe("Couldn't play on USB headset");
    expect(select().value).toBe('');
  });

  it('keeps an unplugged one, and says what seeing more asks for', async () => {
    const { api, state, change } = output({ more: 'allow', outputs: [TV] });
    const dock = loadDock();
    dock.run("npv2SelectTab('settings')");
    Object.assign(state, { chosen: HEADSET, missing: true });
    change();
    expect(rows()).toEqual([
      'Default output',
      'Living room TV',
      'USB headset (not connected)',
      'Show all outputs…',
    ]);
    expect(document.getElementById('np-v2-output-note')!.textContent).toBe(
      'To show all of them your browser asks for the microphone. Nothing is recorded.',
    );
    await pick('more');
    expect(api.moreOutputs).toHaveBeenCalledTimes(1);
    expect(dock.toasts.at(-1)).toBe("Your browser didn't allow it");
    expect(select().value).toBe('h1');
  });

  it('isn’t there when the browser can’t pick', () => {
    const { api } = output();
    api.canPickOutput = () => false;
    loadDock().run("npv2SelectTab('settings')");
    expect(document.getElementById('np-v2-output-row')!.classList.contains('hidden')).toBe(true);
  });

  it('the visualizer’s sound goes to the picked output too', () => {
    const { api } = output();
    const to: unknown[] = [];
    const node = () => ({ connect: (x: unknown) => to.push(x) });
    vi.stubGlobal(
      'AudioContext',
      class {
        state = 'running';
        destination = { name: 'default' };
        createMediaElementSource = node;
        createAnalyser = node;
      },
    );
    loadDock().run('initVisualizerForReal()');
    vi.unstubAllGlobals();
    expect(api.speakers).toHaveBeenCalledTimes(1);
    expect(to.at(-1)).toEqual({ name: 'speakers' });
  });
});
