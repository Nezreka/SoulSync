import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { chooseOutput } from '@/platform/audio-output';

import { startEqualPowerCrossfade } from '../../-engine/crossfade';
import { getEqState, resetEqForTests, setEqDevice } from '../../-engine/eq';
import { OutputMenu } from './output-menu';

const notify = vi.hoisted(() => vi.fn());
vi.mock('../notice', () => ({ notify }));

const connected = new Map([
  ['h1', 'USB headset'],
  ['t1', 'Living room TV'],
]);
const media = Object.assign(new EventTarget(), {
  enumerateDevices: async () =>
    [...connected].map(([deviceId, label]) => ({ kind: 'audiooutput', deviceId, label })),
});
const sinks = new Map<HTMLMediaElement, string>();
async function setSinkId(this: HTMLMediaElement, id: string) {
  if (id && !connected.has(id)) throw new DOMException(id, 'NotFoundError');
  sinks.set(this, id);
}

beforeEach(() => {
  localStorage.clear();
  resetEqForTests();
  Object.defineProperty(HTMLMediaElement.prototype, 'setSinkId', {
    value: setSinkId,
    configurable: true,
  });
  Object.defineProperty(navigator, 'mediaDevices', { value: media, configurable: true });
});
afterEach(async () => {
  await chooseOutput(null);
  delete (HTMLMediaElement.prototype as { setSinkId?: unknown }).setSinkId;
  vi.clearAllMocks();
});

const items = () => screen.getAllByRole('menuitemradio').map((x) => x.textContent);

describe('the output menu', () => {
  it('lists the outputs, plays through the one picked and says which', async () => {
    render(<OutputMenu />);
    await act(async () => undefined);
    fireEvent.click(screen.getByRole('button', { name: 'Output: default' }));
    expect(items()).toEqual(['Default output✓', 'USB headset', 'Living room TV']);
    fireEvent.click(screen.getByText('Living room TV'));
    expect(await screen.findByRole('button', { name: 'Output: Living room TV' })).toBeTruthy();
  });

  it('one that’s unplugged stays in the list', async () => {
    render(<OutputMenu />);
    await act(async () => void (await chooseOutput({ id: 'h1', label: 'USB headset' })));
    connected.delete('h1');
    media.dispatchEvent(new Event('devicechange'));
    fireEvent.click(await screen.findByRole('button', { name: 'Output: default' }));
    expect(items()).toEqual(['Default output', 'Living room TV', 'USB headsetNot connected✓']);
    connected.set('h1', 'USB headset');
  });

  it('nothing to see where the browser can’t pick', () => {
    delete (HTMLMediaElement.prototype as { setSinkId?: unknown }).setSinkId;
    const { container } = render(<OutputMenu />);
    expect(container.innerHTML).toBe('');
  });
});

describe('a crossfade', () => {
  it('fades the last song out on the picked output too', async () => {
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockReturnValue();
    vi.spyOn(HTMLMediaElement.prototype, 'load').mockReturnValue();
    await chooseOutput({ id: 't1', label: 'Living room TV' });
    sinks.clear();
    const stop = startEqualPowerCrossfade(document.createElement('audio'), 1, 1);
    expect([...sinks.values()]).toEqual(['t1']);
    stop();
  });
});

describe('the equalizer', () => {
  it('goes with the output: each has the profile it was last heard with', async () => {
    setEqDevice('speakers');
    await chooseOutput({ id: 'h1', label: 'USB headset' });
    expect(getEqState().device).toBe('speakers'); // a new one keeps what's on
    setEqDevice('headphones');
    await chooseOutput(null);
    expect(getEqState().device).toBe('speakers');
    await chooseOutput({ id: 'h1', label: 'USB headset' });
    expect(getEqState().device).toBe('headphones');
    // and is still known after a reload
    expect(JSON.parse(localStorage.getItem('ss-player:eq_v1')!).outputs).toEqual({
      '': 'speakers',
      h1: 'headphones',
    });
  });
});
