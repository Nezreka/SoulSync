/**
 * settings, link a device: type the code a TV shows, see which device asks,
 * approve or turn it away. members are told to ask an admin unless the
 * server lets people link their own; admins see that switch.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  status: {} as Record<string, unknown>,
  calls: [] as { method: string; url: string; json?: unknown }[],
  claimFails: false,
  confirms: true,
}));

vi.mock('@/platform/step-up', () => ({
  confirmIdentity: async () => {
    api.calls.push({ method: 'confirm', url: '' });
    return api.confirms;
  },
}));

vi.mock('@/app/api-client', () => {
  const run = (method: string) => (url: string, opts?: { json?: unknown }) => {
    api.calls.push({ method, url, json: opts?.json });
    const json = async () => {
      if (url === 'devices/link') return api.status;
      if (url === 'devices/link/claim') {
        if (api.claimFails) throw new Error("That code didn't work.");
        return {
          success: true,
          profile_name: 'Sam',
          claim: {
            claim_id: 'c1',
            code: 'ABC-123',
            device_name: 'Living room TV',
            app: 'SoulSync Player',
            app_version: '1.0.8',
            binds_profile: Boolean(api.status.binds_profile),
            seconds_left: 590,
          },
        };
      }
      if (url.endsWith('/approve'))
        return { success: true, device_name: 'Living room TV', binds_profile: false };
      return { success: true };
    };
    return { json };
  };
  return {
    readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
    refusalText: async (_e: unknown, fallback: string) => fallback,
    apiClient: { get: run('get'), put: run('put'), post: run('post'), delete: run('delete') },
  };
});

const { LinkDeviceSection, formatShortCode } = await import('./link-device');

const base = {
  success: true,
  available: true,
  allowed: true,
  words: null,
  fingerprint: '7ec6b624de80',
  binds_profile: false,
  profile_name: 'Sam',
  own_devices: false,
  is_admin: true,
};

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <LinkDeviceSection />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.status = { ...base };
  api.calls = [];
  api.claimFails = false;
  api.confirms = true;
});

describe('link a device', () => {
  it('shapes what is typed into ABC-123', () => {
    expect(formatShortCode('abc123')).toBe('ABC-123');
    expect(formatShortCode('ab')).toBe('AB');
    expect(formatShortCode('a b-c 1 2 3 4')).toBe('ABC-123');
  });

  it('claims the code, shows the device, and approves it', async () => {
    mount();
    const field = await screen.findByLabelText('Code on the device');
    const go = screen.getByRole('button', { name: 'Continue' });
    expect(go).toBeDisabled();
    fireEvent.change(field, { target: { value: 'abc123' } });
    expect(field).toHaveValue('ABC-123');
    fireEvent.click(go);
    expect(await screen.findByText('Living room TV wants to join')).toBeInTheDocument();
    expect(screen.getByText(/picks its profile on its own screen/)).toBeInTheDocument();
    expect(api.calls.find((c) => c.url === 'devices/link/claim')?.json).toEqual({
      code: 'ABC-123',
    });
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(await screen.findByText('Living room TV is linked')).toBeInTheDocument();
    expect(screen.getByText(/fingerprint it shows should be 7EC6-B624-DE80/)).toBeInTheDocument();
    expect(api.calls.some((c) => c.url === 'devices/link/c1/approve')).toBe(true);
  });

  it("asks to confirm it's you before the approval, and a cancel keeps the device waiting", async () => {
    api.confirms = false;
    mount();
    fireEvent.change(await screen.findByLabelText('Code on the device'), {
      target: { value: 'ABC123' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    const approve = await screen.findByRole('button', { name: 'Approve' });
    fireEvent.click(approve);
    await waitFor(() => expect(api.calls.some((c) => c.method === 'confirm')).toBe(true));
    await waitFor(() => expect(approve).toBeEnabled());
    expect(api.calls.some((c) => c.url.endsWith('/approve'))).toBe(false);
    expect(screen.getByText('Living room TV wants to join')).toBeInTheDocument();

    api.confirms = true;
    fireEvent.click(approve);
    expect(await screen.findByText('Living room TV is linked')).toBeInTheDocument();
    const order = api.calls.filter((c) => c.method === 'confirm' || c.url.endsWith('/approve'));
    expect(order.map((c) => c.url)).toEqual(['', '', 'devices/link/c1/approve']);
  });

  it('says who the device joins as when the setting binds it', async () => {
    api.status = { ...base, binds_profile: true, own_devices: true };
    mount();
    fireEvent.change(await screen.findByLabelText('Code on the device'), {
      target: { value: 'ABC123' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    expect(await screen.findByText(/It will sign in as Sam/)).toBeInTheDocument();
  });

  it('turns a device away', async () => {
    mount();
    fireEvent.change(await screen.findByLabelText('Code on the device'), {
      target: { value: 'ABC123' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Not mine' }));
    await waitFor(() => expect(api.calls.some((c) => c.url === 'devices/link/c1/deny')).toBe(true));
    expect(await screen.findByLabelText('Code on the device')).toHaveValue('');
  });

  it('a code that fails says so and stays on the form', async () => {
    api.claimFails = true;
    mount();
    fireEvent.change(await screen.findByLabelText('Code on the device'), {
      target: { value: 'ZZZ999' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Continue' }));
    expect(await screen.findByText("That code didn't work.")).toBeInTheDocument();
  });

  it('a member on a server without the setting is told to ask an admin', async () => {
    api.status = { ...base, allowed: false, is_admin: false };
    mount();
    expect(await screen.findByText('Ask an admin to link your device')).toBeInTheDocument();
    expect(screen.queryByLabelText('Code on the device')).toBeNull();
    expect(screen.queryByRole('switch')).toBeNull();
  });

  it('the admin switch saves', async () => {
    mount();
    const sw = await screen.findByRole('switch', { name: 'Let people link their own devices' });
    fireEvent.click(sw);
    await waitFor(() =>
      expect(api.calls.find((c) => c.url === 'devices/link/settings')?.json).toEqual({
        own_devices: true,
      }),
    );
  });

  it('when the service is out of reach it says why', async () => {
    api.status = { ...base, available: false, words: 'The connect service is out of reach.' };
    mount();
    expect(await screen.findByText('The connect service is out of reach.')).toBeInTheDocument();
  });
});
