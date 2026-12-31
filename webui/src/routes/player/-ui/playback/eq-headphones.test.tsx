/** finding headphones by name in the equalizer (#3059) */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

type Params = { q?: string; id?: string };
const server = vi.hoisted(() => ({
  asked: [] as { q?: string; id?: string }[],
  answer: (async () => ({})) as (p: { q?: string; id?: string }) => Promise<unknown>,
}));
vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (url: string, options?: { searchParams?: Params }) => ({
      json: async () => {
        if (url !== 'player/headphones') return { curves: [] };
        server.asked.push(options!.searchParams!);
        return server.answer(options!.searchParams!);
      },
    }),
    put: async () => ({}),
    delete: async () => ({}),
  },
}));

import { getActiveEqProfile, resetEqForTests } from '../../-engine/eq';
import { resetCurvesForTests } from '../../-engine/eq-curves';
import { EqPanel } from './eq-panel';

const HD = {
  id: 'oratory1990/over-ear/Sennheiser HD 650',
  name: 'Sennheiser HD 650',
  by: 'oratory1990',
};
const FILE = 'Preamp: -6.1 dB\nFilter 1: ON LSC Fc 105 Hz Gain 6.4 dB Q 0.70\n';
const refuse = (error: string) =>
  Object.assign(new Error('502'), { response: { json: async () => ({ error }) } });
const type = (value: string) =>
  fireEvent.change(screen.getByLabelText('Headphones', { selector: 'input' }), {
    target: { value },
  });

beforeEach(() => {
  server.asked.length = 0;
  server.answer = async (p) => (p.id ? { text: FILE } : { headphones: [HD] });
  resetCurvesForTests();
  resetEqForTests();
  render(<EqPanel onClose={() => undefined} />);
  fireEvent.click(screen.getByRole('button', { name: 'Find your headphones' }));
});

describe('find your headphones', () => {
  it('a name typed and picked is on, under its own name', async () => {
    for (const q of ['h', 'hd', 'hd 6', 'hd 650']) type(q);
    fireEvent.click(await screen.findByRole('button', { name: /Sennheiser HD 650/ }));
    await waitFor(() => expect(getActiveEqProfile().curve?.name).toBe('Sennheiser HD 650'));
    expect(getActiveEqProfile()).toMatchObject({ enabled: true, curve: { preampDb: -6.1 } });
    // one search for what it ended on, one for the file
    expect(server.asked).toEqual([{ q: 'hd 650' }, { id: HD.id }]);
    expect(screen.queryByLabelText('Headphones', { selector: 'input' })).toBeNull();
  });

  it('an older answer that comes late is dropped', async () => {
    let late: (v: unknown) => void = () => undefined;
    server.answer = (p) =>
      p.q === 'sony' ? new Promise((r) => (late = r)) : Promise.resolve({ headphones: [HD] });
    type('sony');
    await waitFor(() => expect(server.asked).toHaveLength(1));
    type('hd 650');
    await screen.findByRole('button', { name: /Sennheiser HD 650/ });
    late({ headphones: [{ ...HD, id: 'x', name: 'Sony WH-1000XM5' }] });
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByRole('button', { name: /Sony/ })).toBeNull();
  });

  it('says when there are none, and when the list can’t be reached', async () => {
    server.answer = async () => ({ headphones: [] });
    type('nothing');
    expect((await screen.findByRole('status')).textContent).toMatch(/No measurement/);
    server.answer = async () => {
      throw refuse("The list of headphones can't be reached right now.");
    };
    type('hd 650');
    await screen.findByText(/can't be reached right now/);
    expect(screen.queryByText(/No measurement/)).toBeNull();
  });

  it('a file that can’t be had changes nothing', async () => {
    server.answer = async (p) => {
      if (p.id) throw refuse("That one's file can't be reached right now.");
      return { headphones: [HD] };
    };
    type('hd 650');
    fireEvent.click(await screen.findByRole('button', { name: /Sennheiser HD 650/ }));
    await screen.findByText(/That one's file/);
    expect(getActiveEqProfile()).toMatchObject({ enabled: false, presetId: 'flat' });
  });
});
