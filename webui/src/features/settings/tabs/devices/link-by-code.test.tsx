/**
 * a TV shows ABC-123, an admin types it under Paired devices: who is asking is
 * shown before anything is let in, and every refusal says why.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { LinkByCode, shortCode } from './link-by-code';

let calls: Array<{ url: string; method: string; body?: unknown }>;
let status: Record<string, unknown>;
let answers: Record<string, { status: number; body: Record<string, unknown> }>;

const CLAIM = {
  claim_id: 'c1',
  code: 'ABC-123',
  device_name: 'Living room TV',
  app: 'SoulSync Player',
  app_version: '1.0.34',
  binds_profile: false,
  seconds_left: 600,
};

beforeEach(() => {
  calls = [];
  answers = {};
  status = {
    available: true,
    allowed: true,
    words: null,
    fingerprint: 'ae0396a668c3',
    own_devices: false,
  };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      calls.push({ url, method, body });
      const set = answers[url];
      let data: Record<string, unknown> = { success: true };
      if (url === '/api/devices/link') data = { success: true, ...status };
      else if (url === '/api/devices/link/claim')
        data = { success: true, claim: { ...CLAIM, ...status }, profile_name: 'Mags' };
      return Promise.resolve(
        new Response(JSON.stringify(set?.body ?? data), { status: set?.status ?? 200 }),
      );
    }),
  );
});

const draw = async (onLinked = vi.fn()) => {
  render(<LinkByCode opened={1} onLinked={onLinked} />);
  return { field: await screen.findByPlaceholderText('ABC-123'), onLinked };
};

const type = async () => {
  const { field, onLinked } = await draw();
  fireEvent.change(field, { target: { value: 'abc123' } });
  fireEvent.click(screen.getByRole('button', { name: 'Link it' }));
  await screen.findByText('Living room TV wants to join');
  return onLinked;
};

describe('a device that shows a short code', () => {
  it('reads as it is shown on the screen', () => {
    expect(shortCode('ab')).toBe('AB');
    expect(shortCode('abc1')).toBe('ABC-1');
    expect(shortCode(' abc-123 99')).toBe('ABC-123');
  });

  it('is asked about first, then let in', async () => {
    const onLinked = await type();
    expect(calls.find((c) => c.url.endsWith('/claim'))?.body).toEqual({ code: 'ABC-123' });
    expect(screen.getByText(/SoulSync Player 1\.0\.34\./)).toBeTruthy();
    expect(calls.some((c) => c.url.endsWith('/approve'))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Let it in' }));
    await screen.findByText(/Living room TV is linked\. Now pick a profile/);
    expect(screen.getByText(/AE03-96A6-68C3/)).toBeTruthy();
    expect(calls.some((c) => c.url === '/api/devices/link/c1/approve')).toBe(true);
    expect(onLinked).toHaveBeenCalledOnce();
  });

  it('is turned away', async () => {
    const onLinked = await type();
    fireEvent.click(screen.getByRole('button', { name: 'Not mine' }));
    const field = await screen.findByPlaceholderText<HTMLInputElement>('ABC-123');
    expect(field.value).toBe('');
    expect(calls.some((c) => c.url === '/api/devices/link/c1/deny')).toBe(true);
    expect(onLinked).not.toHaveBeenCalled();
  });

  it("says why a code didn't work, in the server's words", async () => {
    answers['/api/devices/link/claim'] = {
      status: 404,
      body: { success: false, error: 'claim_failed', message: "That code didn't work." },
    };
    const { field } = await draw();
    fireEvent.change(field, { target: { value: 'ZZZ999' } });
    fireEvent.keyDown(field, { key: 'Enter' });
    await screen.findByText("That code didn't work.");
    expect(screen.queryByText('claim_failed')).toBeNull();
  });

  it('can be tried again when the confirm was closed', async () => {
    answers['/api/devices/link/c1/approve'] = {
      status: 403,
      body: { success: false, error: 'reauth_required', message: "Confirm it's you to do this." },
    };
    await type();
    fireEvent.click(screen.getByRole('button', { name: 'Let it in' }));
    await screen.findByText("Confirm it's you to do this.");
    expect(screen.getByRole('button', { name: 'Let it in' })).toBeTruthy();
  });

  it("says so when the service isn't there, and the switch stays", async () => {
    status = { ...status, available: false, words: "Linking with a code isn't available." };
    render(<LinkByCode opened={1} onLinked={vi.fn()} />);
    await screen.findByText("Linking with a code isn't available.");
    expect(screen.queryByPlaceholderText('ABC-123')).toBeNull();
    fireEvent.click(screen.getByRole('switch'));
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PUT')).toEqual({
        url: '/api/devices/link/settings',
        method: 'PUT',
        body: { own_devices: true },
      }),
    );
  });
});
