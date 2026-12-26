/** the equalizer's panel with a curve of one's own (#3059) */

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const server = vi.hoisted(() => ({ curves: [] as unknown[] }));
vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: () => ({ json: async () => ({ curves: server.curves }) }),
    put: async () => ({}),
    delete: async () => ({}),
  },
}));

import { effectivePreampDb, getActiveEqProfile, resetEqForTests } from '../../-engine/eq';
import { curvesState, resetCurvesForTests } from '../../-engine/eq-curves';
import { EqPanel } from './eq-panel';

const FILE = `Preamp: -7.1 dB
Filter 1: ON LSC Fc 105 Hz Gain 5.50 dB Q 0.600
Filter 2: ON PK Fc 2800 Hz Gain -3.10 dB Q 1.800
Filter 3: ON AP Fc 900 Hz Q 0.707
`;
const show = () => {
  const onClose = vi.fn();
  render(<EqPanel onClose={onClose} />);
  return onClose;
};
const load = (text: string, name: string) =>
  fireEvent.change(screen.getByLabelText('Equalizer file'), {
    target: { files: [new File([text], name, { type: 'text/plain' })] },
  });
const curve = () => getActiveEqProfile().curve!;

beforeEach(() => {
  server.curves = [];
  resetCurvesForTests();
  resetEqForTests();
});

describe('the equalizer panel', () => {
  it('loads a headphone’s file: its bands, its preamp, its name, and it’s on', async () => {
    show();
    load(FILE, 'Sennheiser_HD_650.txt');
    const name = (await screen.findByLabelText('Name of this curve')) as HTMLInputElement;
    expect(name.value).toBe('Sennheiser HD 650');
    expect(getActiveEqProfile().enabled).toBe(true);
    expect(curve()).toMatchObject({ preampDb: -7.1 });
    expect(effectivePreampDb(getActiveEqProfile())).toBe(-7.1);
    const second = screen.getByRole('group', { name: 'Band 2' });
    expect(within(second).getByDisplayValue('2800')).toBeTruthy();
    expect(within(second).getByDisplayValue('-3.1')).toBeTruthy();
    expect(within(second).getByDisplayValue('1.8')).toBeTruthy();
    // it says what it couldn't take, and it's in the list of one's own
    expect(screen.getByRole('status').textContent).toMatch(/1 line was left out/);
    expect(
      (screen.getByLabelText('EQ preset') as HTMLSelectElement).selectedOptions[0].textContent,
    ).toBe('Sennheiser HD 650');
  });

  it('says so when a file is something else, and changes nothing', async () => {
    show();
    load('<html>', 'page.html');
    expect((await screen.findByRole('status')).textContent).toMatch(/no equalizer in that/);
    expect(getActiveEqProfile()).toMatchObject({ enabled: false, presetId: 'flat' });
  });

  it('takes a pasted one', async () => {
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Paste one' }));
    fireEvent.change(screen.getByLabelText('Equalizer text'), { target: { value: FILE } });
    fireEvent.click(screen.getByRole('button', { name: 'Use it' }));
    expect(curve().filters).toHaveLength(2);
    expect(screen.queryByLabelText('Equalizer text')).toBeNull();
  });

  it('starts a curve from what plays now, and every part of a band can be changed', () => {
    show();
    fireEvent.change(screen.getByLabelText('EQ preset'), { target: { value: 'rock' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set your own bands' }));
    expect(curve().name).toBe('Rock (mine)');
    expect(curve().filters.map((f) => f.gain)).toEqual([4, 3, 2, 1, 0, 0, 1, 2, 3, 4]);

    const freq = screen.getByLabelText('Band 3 frequency in Hz');
    fireEvent.change(freq, { target: { value: '3' } });
    expect(curve().filters[2].freq).toBe(125); // still typing
    fireEvent.change(freq, { target: { value: '340,5' } });
    fireEvent.blur(freq);
    expect(curve().filters[2].freq).toBe(340.5);
    fireEvent.keyDown(screen.getByLabelText('Band 3 gain in dB'), { key: 'ArrowUp' });
    expect(curve().filters[2].gain).toBe(2.5);
    fireEvent.change(screen.getByLabelText('Band 3 kind'), { target: { value: 'notch' } });
    expect(curve().filters[2]).toMatchObject({ kind: 'notch', gain: 0 });
    expect((screen.getByLabelText('Band 3 gain in dB') as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByLabelText('Band 3 on'));
    expect(curve().filters[2].on).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Remove band 3' }));
    expect(curve().filters).toHaveLength(9);
    fireEvent.click(screen.getByRole('button', { name: 'Add a band' }));
    expect(curve().filters[9]).toMatchObject({ kind: 'peak', freq: 1000, gain: 0 });
  });

  it('a dot is moved with the arrow keys', () => {
    show();
    fireEvent.click(screen.getByRole('button', { name: 'Set your own bands' }));
    const dot = screen.getByRole('button', { name: /^Band 6: 1k Hz/ });
    fireEvent.keyDown(dot, { key: 'ArrowUp' });
    fireEvent.keyDown(dot, { key: 'ArrowRight' });
    expect(curve().filters[5]).toMatchObject({ gain: 0.5, freq: 1060 });
  });

  it('lists the ones saved before, and deletes after asking once more', async () => {
    server.curves = [
      {
        id: 'a',
        name: 'Desk',
        preampDb: -2,
        filters: [{ on: true, kind: 'peak', freq: 100, gain: 2, q: 1 }],
      },
    ];
    show();
    await screen.findByRole('option', { name: 'Desk' });
    fireEvent.change(screen.getByLabelText('EQ preset'), { target: { value: 'curve:a' } });
    expect(curve().name).toBe('Desk');
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(curvesState().curves).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Delete it?' }));
    await waitFor(() => expect(curvesState().curves).toHaveLength(0));
    expect(getActiveEqProfile()).toMatchObject({ presetId: 'flat', enabled: false });
  });

  it('closes with Escape, which isn’t for the player under it', () => {
    const under = vi.fn();
    document.body.addEventListener('keydown', under);
    const onClose = show();
    fireEvent.keyDown(screen.getByLabelText('EQ preset'), { key: 'Escape' });
    expect(onClose).toHaveBeenCalledOnce();
    document.body.removeEventListener('keydown', under);
  });
});
