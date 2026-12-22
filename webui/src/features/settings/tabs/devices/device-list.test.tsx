/**
 * The paired device list (device-list.tsx and its rules): made for a house
 * with hundreds of devices, so what matters is that one can be found, a
 * page stays a page, and clearing out old ones is one question and one
 * request.
 */

import { act, fireEvent, render, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Device } from './api';

import { DeviceList } from './device-list';
import {
  deviceType,
  deviceWhat,
  EVERYTHING,
  type Find,
  findDevices,
  namesOf,
  PAGE_SIZE,
  peopleChoices,
  typeChoices,
} from './device-list-model';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;

const daysAgo = (n: number) => new Date(Date.now() - n * 86_400_000).toISOString();
const PEOPLE = ['Ash', 'Kit', 'Robin'];

const device = (id: number, over: Partial<Device> = {}): Device => ({
  id,
  name: `Device ${id}`,
  platform: 'android',
  app: 'player',
  kind: 'music',
  profile_id: (id % 3) + 1,
  profile_name: PEOPLE[id % 3],
  created_at: daysAgo(400),
  last_seen_at: daysAgo(id - 0.5),
  last_ip: `192.168.1.${id % 250}`,
  state: 'live',
  pick_seconds_left: null,
  ...over,
});
const house = (n: number) => Array.from({ length: n }, (_, i) => device(i + 1));
const found = (devices: Device[], find: Partial<Find>) =>
  findDevices(devices, { ...EVERYTHING, ...find }).map((d) => d.id);

let calls: Array<{ url: string; method: string; body: unknown }>;
beforeEach(() => {
  calls = [];
  shell.showToast = vi.fn();
  shell.showConfirmDialog = vi.fn(() => Promise.resolve(true));
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      calls.push({ url, method: init?.method || 'GET', body });
      const revoked = (body as { ids?: number[] } | undefined)?.ids?.length ?? 0;
      return Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve({ success: true, revoked }),
      });
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  for (const k of ['showToast', 'showConfirmDialog']) delete shell[k];
});

describe('finding a device', () => {
  const some = [
    device(1, { name: 'Living room TV', platform: 'roku', last_seen_at: daysAgo(0) }),
    device(2, { name: 'Car', app: 'Music app', platform: '', last_seen_at: daysAgo(40) }),
    device(3, { name: 'Old phone', last_ip: '203.0.113.7', last_seen_at: daysAgo(200) }),
    device(4, { name: 'Never used', last_seen_at: null, created_at: daysAgo(120) }),
  ];

  it('looks at the name, the person, what it is and its address, every word of it', () => {
    expect(found(some, { query: 'living' })).toEqual([1]);
    expect(found(some, { query: 'robin' })).toEqual([2]);
    expect(found(some, { query: 'roku' })).toEqual([1]);
    expect(found(some, { query: '203.0' })).toEqual([3]);
    expect(found(some, { query: 'phone kit' })).toEqual([]);
    expect(found(some, { query: ' PHONE  ash ' })).toEqual([3]);
  });

  it('narrows to a person, a kind and how long since it was used', () => {
    expect(found(some, { person: '2' })).toEqual([1, 4]);
    expect(found(some, { type: 'Music app' })).toEqual([2]);
    expect(found(some, { seen: 'week' })).toEqual([1]);
    expect(found(some, { seen: 'month' })).toEqual([2, 4, 3]);
    // one that never came back counts from the day it was paired
    expect(found(some, { seen: 'stale' })).toEqual([4, 3]);
  });

  it('orders by last used, longest unused, name and person', () => {
    expect(found(some, { sort: 'recent' })).toEqual([1, 2, 4, 3]);
    expect(found(some, { sort: 'unused' })).toEqual([3, 4, 2, 1]);
    expect(found(some, { sort: 'name' })).toEqual([2, 1, 4, 3]);
    expect(found(some, { sort: 'person' })).toEqual([3, 1, 4, 2]);
    // numbers in names in their own order
    const tvs = [device(10, { name: 'TV 10' }), device(2, { name: 'TV 2' })];
    expect(found(tvs, { sort: 'name' })).toEqual([2, 10]);
  });

  it('says what a device is in words', () => {
    expect(deviceWhat(some[0])).toBe('SoulSync Player on Roku');
    expect(deviceWhat(some[1])).toBe('Music app');
    expect(deviceType(device(9, { app: '', platform: '' }))).toBe('Other');
    expect(typeChoices(some).map((c) => c.label)).toEqual([
      'Android (2)',
      'Music app (1)',
      'Roku (1)',
    ]);
    expect(peopleChoices(some).map((c) => c.label)).toEqual(['Ash (1)', 'Kit (2)', 'Robin (1)']);
    expect(namesOf(house(7))).toBe('Device 1, Device 2, Device 3, Device 4 and 3 more');
    expect(namesOf(house(2))).toBe('Device 1 and Device 2');
  });
});

describe('the list', () => {
  const rows = (c: HTMLElement) => [...c.querySelectorAll<HTMLElement>('[data-device]')];
  const draw = (devices: Device[], onChanged = vi.fn()) => ({
    onChanged,
    ...render(<DeviceList devices={devices} onChanged={onChanged} />),
  });

  it('draws a page of three hundred, and the next one', () => {
    const { container, getByText } = draw(house(300));
    expect(rows(container)).toHaveLength(PAGE_SIZE);
    expect(getByText('1 to 25 of 300')).toBeTruthy();
    fireEvent.click(getByText('Next'));
    expect(getByText('26 to 50 of 300')).toBeTruthy();
    expect(rows(container)[0].dataset.device).toBe('26');
  });

  it('a short list has no search and no pages', () => {
    const { queryByRole, getByText } = draw(house(5));
    expect(getByText('5 devices')).toBeTruthy();
    expect(queryByRole('search')).toBeNull();
    expect(queryByRole('navigation')).toBeNull();
  });

  it('a new search starts at its first page, with nothing left ticked out of sight', () => {
    const { container, getByText, getByRole, getByLabelText } = draw(house(300));
    fireEvent.click(getByText('Next'));
    fireEvent.click(getByLabelText('Tick Device 26'));
    expect(getByText('1 ticked')).toBeTruthy();
    fireEvent.change(getByRole('searchbox'), { target: { value: 'device 299' } });
    expect(rows(container).map((r) => r.dataset.device)).toEqual(['299']);
    expect(getByText('1 of 300 devices')).toBeTruthy();
    fireEvent.click(getByText('Show all'));
    expect(rows(container)).toHaveLength(PAGE_SIZE);
  });

  it('says so when nothing matches', () => {
    const { getByText, getByRole } = draw(house(20));
    fireEvent.change(getByRole('searchbox'), { target: { value: 'nothing like this' } });
    expect(getByText('No paired device matches that.')).toBeTruthy();
  });

  it('clears out what nobody uses: one question, one request', async () => {
    const { getByText, getByLabelText, onChanged } = draw(house(130));
    // 130 devices, the nth last used n days ago
    fireEvent.click(getByText('40 not used in 90 days'));
    fireEvent.click(getByLabelText('Tick every device on this page'));
    expect(getByText('25 ticked')).toBeTruthy();
    fireEvent.click(getByText('Tick all 40 found'));
    await act(async () => {
      fireEvent.click(getByText('Unpair 40'));
    });
    expect(shell.showConfirmDialog).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Unpair 40 devices?', destructive: true }),
    );
    expect(calls).toHaveLength(1);
    expect(calls[0]).toMatchObject({ url: '/api/devices/unpair', method: 'POST' });
    expect((calls[0].body as { ids: number[] }).ids.sort((a, b) => a - b)).toEqual(
      Array.from({ length: 40 }, (_, i) => 91 + i),
    );
    expect(shell.showToast).toHaveBeenCalledWith('40 devices unpaired', 'info');
    expect(onChanged).toHaveBeenCalled();
  });

  it('a no to the question unpairs nothing and keeps the ticks', async () => {
    shell.showConfirmDialog = vi.fn(() => Promise.resolve(false));
    const { getByText, getByLabelText } = draw(house(12));
    fireEvent.click(getByLabelText('Tick Device 3'));
    await act(async () => {
      fireEvent.click(getByText('Unpair 1'));
    });
    expect(calls).toEqual([]);
    expect(getByText('1 ticked')).toBeTruthy();
  });

  it('one unpaired elsewhere is no longer ticked, and an emptied last page steps back', () => {
    const { getByText, getByLabelText, queryByText, rerender } = draw(house(26));
    fireEvent.click(getByText('Next'));
    fireEvent.click(getByLabelText('Tick Device 26'));
    rerender(<DeviceList devices={house(25)} onChanged={vi.fn()} />);
    expect(queryByText(/ticked/)).toBeNull();
    expect(getByLabelText('Tick Device 1')).toBeTruthy();
  });

  it('opens one line at a time', () => {
    const { container, getByRole } = draw(house(12));
    fireEvent.click(getByRole('button', { name: 'Device 1' }));
    fireEvent.click(getByRole('button', { name: 'Device 2' }));
    const open = rows(container).filter((r) => r.dataset.open);
    expect(open.map((r) => r.dataset.device)).toEqual(['2']);
    expect(within(open[0]).getByText('192.168.1.2')).toBeTruthy();
    // a tick is not an open
    fireEvent.click(within(rows(container)[4]).getByRole('checkbox'));
    expect(rows(container).filter((r) => r.dataset.open)).toHaveLength(1);
  });
});
