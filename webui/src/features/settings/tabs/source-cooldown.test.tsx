/**
 * Download pacing in a streaming source's sheet (#2414): one number, saved
 * into download_source.cooldown_minutes beside the other sources' minutes,
 * and the live words read from /api/downloads/cooldowns while the sheet is
 * open.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createSettingsStore, type SettingsPayload, type SettingsStore } from '../settings-store';
import { cooldownWords, SourceCooldown } from './source-panels';
import { createSourcesModel, type SourcesModel } from './sources-model';

let store: SettingsStore;
let model: SourcesModel;
let posted: SettingsPayload[];
let answer: unknown;

beforeEach(() => {
  const sink: SettingsPayload[] = [];
  posted = sink;
  store = createSettingsStore({
    post: (body) => {
      sink.push(structuredClone(body));
      return Promise.resolve({ success: true });
    },
    delay: 0,
  });
  model = createSourcesModel({ store });
  answer = { success: true, sources: [] };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) =>
      url === '/api/downloads/cooldowns'
        ? Promise.resolve({ ok: true, json: () => Promise.resolve(answer) } as Response)
        : Promise.reject(new Error('down')),
    ),
  );
});

afterEach(async () => {
  await act(() => store.flush());
  vi.unstubAllGlobals();
});

const field = () => document.getElementById('qobuz-cooldown-minutes') as HTMLInputElement;

describe('download pacing', () => {
  it('is off by default and says so', () => {
    act(() => store.hydrate({ download_source: {} }));
    render(<SourceCooldown store={store} source="qobuz" name="Qobuz" model={model} />);
    fireEvent.click(screen.getByText('Download pacing'));
    expect(field().value).toBe('0');
    expect(document.getElementById('qobuz-cooldown-status')?.textContent).toBe('Off');
  });

  it('saves its minutes beside the other sources and 0 takes it out', async () => {
    act(() => store.hydrate({ download_source: { cooldown_minutes: { tidal: 10 } } }));
    render(<SourceCooldown store={store} source="qobuz" name="Qobuz" model={model} />);
    fireEvent.click(screen.getByText('Download pacing'));
    fireEvent.change(field(), { target: { value: '30' } });
    await waitFor(() => expect(posted.length).toBeGreaterThan(0));
    expect(posted.at(-1)).toEqual({
      download_source: { cooldown_minutes: { tidal: 10, qobuz: 30 } },
    });
    act(() => store.hydrate({ download_source: { cooldown_minutes: { tidal: 10, qobuz: 30 } } }));
    fireEvent.change(field(), { target: { value: '0' } });
    await waitFor(() =>
      expect(posted.at(-1)).toEqual({ download_source: { cooldown_minutes: { tidal: 10 } } }),
    );
  });

  it('reads the live state while its sheet is open', async () => {
    act(() => store.hydrate({ download_source: { cooldown_minutes: { qobuz: 30 } } }));
    const until = Date.UTC(2026, 11, 3, 14, 32) / 1000;
    answer = {
      success: true,
      sources: [
        {
          source: 'qobuz',
          label: 'Qobuz',
          minutes: 30,
          cooling: true,
          cooling_until: until,
          seconds_left: 600,
          waiting: 3,
          running: 0,
        },
      ],
    };
    render(<SourceCooldown store={store} source="qobuz" name="Qobuz" model={model} />);
    expect(fetch).not.toHaveBeenCalled();
    act(() => model.openModal('qobuz'));
    fireEvent.click(screen.getByText('Download pacing'));
    await waitFor(() =>
      expect(document.getElementById('qobuz-cooldown-status')?.textContent).toMatch(
        /^Cooling down until .+, 3 waiting$/,
      ),
    );
  });

  it('words', () => {
    expect(cooldownWords(30, null)).toEqual({ text: 'Ready, nothing waiting', tone: 'ok' });
    expect(
      cooldownWords(0, {
        source: 'qobuz',
        label: 'Qobuz',
        minutes: 0,
        cooling: false,
        cooling_until: null,
        seconds_left: 0,
        waiting: 2,
        running: 0,
      }).text,
    ).toBe('Off, 2 waiting, starting now');
  });
});
