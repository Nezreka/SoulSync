/**
 * Settings -> Emulation & BIOS knows the PS3, Xbox and Xbox 360: their cores
 * install like any other, say what Vulkan they need, and their firmware
 * cards explain each file.
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { GamesEmulationAndBios, GamesQualityView, gamesSettingsStore } from './games-settings';

const core = (core_id: string, display_name: string, system: string, extra = {}) => ({
  core_id,
  display_name,
  systems: [system],
  tier: 'tier2',
  license: 'GPL-2.0',
  osi_approved: true,
  arch_floor: 'x86_64',
  arch_supported: true,
  supports_run_ahead: false,
  default_run_ahead_frames: 0,
  notes: '',
  status: 'missing',
  version_hash: null,
  serialization_verified: false,
  installed_at: null,
  size_bytes: null,
  vulkan: null,
  host_vulkan: null,
  ...extra,
});

const file = (filename: string, description: string, required = true) => ({
  filename,
  description,
  expected_md5: '',
  required,
  status: 'missing',
  actual_md5: null,
  matched_location: null,
});

let hostVulkan: boolean;

beforeEach(() => {
  hostVulkan = false;
  const answers: Record<string, unknown> = {
    '/api/games/setup': { folders: { bios_folder: '/bios' } },
    '/api/games/cores': {
      cores: [
        core('rpcs3', 'RPCS3', 'ps3', {
          vulkan: 'preferred',
          host_vulkan: false,
          status: 'installed',
          version_hash: 'abcdef0123456789',
          size_bytes: 52_428_800,
        }),
        core('xemu', 'xemu', 'xbox', { vulkan: 'preferred', host_vulkan: false }),
        core('xenia_edge', 'Xenia Edge', 'xbox360', { vulkan: 'required', host_vulkan: false }),
        core('bsnes', 'bsnes (Accurate SNES)', 'snes'),
      ],
    },
    '/api/games/bios': {
      configured: true,
      folder_reachable: true,
      needs_organize: false,
      unrecognized_files: [],
      systems: [
        {
          system: 'ps3',
          system_name: 'Sony PlayStation 3',
          subfolder: 'ps3',
          status: 'missing',
          ready: false,
          files: [file('PS3UPDAT.PUP', 'PS3 system software update file, 100 to 512 MB.')],
        },
        {
          system: 'xbox',
          system_name: 'Microsoft Xbox',
          subfolder: 'xbox',
          status: 'missing',
          ready: false,
          files: [
            file('mcpx_1.0.bin', 'MCPX 1.0 boot ROM, exactly 512 bytes.'),
            file('Complex_4627v1.03.bin', 'Xbox flash ROM, 256 KiB or 1 MiB.'),
            file('xbox_hdd.qcow2', 'Optional xemu hard disk image.', false),
          ],
        },
      ],
    },
    '/api/games/tools/chdman': { installed: true },
  };
  vi.stubGlobal(
    'fetch',
    vi.fn((input: RequestInfo | URL) => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      const path = new URL(raw, 'http://x').pathname;
      const data = path.endsWith('/api/games/host')
        ? { installed: true, outdated: false, can_install: false, vulkan: hostVulkan }
        : (answers[path] ?? {});
      return Promise.resolve(
        new Response(JSON.stringify(data), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Emulation & BIOS for the PS3 and both Xboxes', () => {
  it('lists their cores with install, size and what Vulkan they need', async () => {
    render(<GamesEmulationAndBios open />);
    expect(await screen.findByText('Xenia Edge')).toBeTruthy();
    expect(screen.getByText('RPCS3')).toBeTruthy();
    expect(screen.getByText('xemu')).toBeTruthy();
    // the installed one shows its size and can be updated or removed
    expect(screen.getByText(/sha256 abcdef0123 · 50(\.0)? MB/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Remove' })).toBeTruthy();
    expect(screen.getAllByRole('button', { name: 'Download' }).length).toBe(3);
    // a host without Vulkan: Xbox 360 can't start, the other two fall back
    expect(screen.getAllByText(/this core can't start yet/).length).toBe(1);
    expect(screen.getAllByText(/this core draws through OpenGL/).length).toBe(2);
    await waitFor(() => expect(screen.getByText(/It has no Vulkan/)).toBeTruthy());
  });

  it('opens an installed core’s versions and settings', async () => {
    render(<GamesEmulationAndBios open />);
    // only the installed one has any
    const open = await screen.findByRole('button', { name: 'Versions & settings' });
    fireEvent.click(open);
    expect(await screen.findByRole('region', { name: 'Versions' })).toBeTruthy();
    expect(await screen.findByLabelText('An older release')).toBeTruthy();
  });

  it('explains the firmware files and shows no MD5 for them', async () => {
    render(<GamesEmulationAndBios open />);
    expect(await screen.findByText('Microsoft Xbox')).toBeTruthy();
    expect(screen.getByText(/100 to 512 MB/)).toBeTruthy();
    expect(screen.getByText(/exactly 512 bytes/)).toBeTruthy();
    expect(screen.getByText(/xbox_hdd.qcow2 \(optional\)/)).toBeTruthy();
    expect(screen.getByText(/Xbox 360 \(Xenia Edge\) needs no BIOS/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /MD5/ })).toBeNull();
  });

  it('cannot be saved before it was read: it would send the defaults (#3173)', async () => {
    const real = vi.mocked(globalThis.fetch);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const href =
          typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        return href.includes('/api/games/setup')
          ? new Response('{}', { status: 500 })
          : real(input, init);
      }),
    );
    render(<GamesQualityView open />);
    await act(() => gamesSettingsStore.load(true));
    const save = () => screen.getByRole('button', { name: 'Save Games quality settings' });
    expect(save()).toHaveProperty('disabled', true);
    expect(screen.getByText('Could not load Games settings.')).toBeTruthy();
    vi.stubGlobal('fetch', real);
    await act(() => gamesSettingsStore.load(true));
    expect(save()).toHaveProperty('disabled', false);
  });

  it('offers the quality, picture, frame rate and HDR of PC and PS5 streams, and saves them', async () => {
    const fetchMock = vi.mocked(globalThis.fetch);
    render(<GamesQualityView open />);
    const select = (await screen.findByLabelText('Remote Play quality (LAN)')) as HTMLSelectElement;
    const optionValues = Array.from(select.options).map((o) => o.value);
    const optionLabels = Array.from(select.options).map((o) => o.textContent || '');
    expect(optionValues).toEqual(['auto', 'standard', 'high', 'max']);
    expect(optionLabels.some((l) => l.includes('15 Mbps'))).toBe(true);
    expect(optionLabels.some((l) => l.includes('30 Mbps'))).toBe(true);
    expect(optionLabels.some((l) => l.includes('50 Mbps'))).toBe(true);
    // how much of the network it takes. how large the picture is has a setting of its own
    expect(optionLabels.some((l) => /1440p|2160p|4K/i.test(l))).toBe(false);

    fireEvent.change(select, { target: { value: 'high' } });
    fireEvent.change(screen.getByLabelText('PC streaming frame rate'), {
      target: { value: '120' },
    });
    // a server from before these had them on, and the screen's own size
    const size = screen.getByLabelText('PC streaming picture') as HTMLSelectElement;
    expect(size.value).toBe('0');
    fireEvent.change(size, { target: { value: '1440' } });
    fireEvent.click(screen.getByLabelText('HDR in PC and PS5 streaming'));
    fireEvent.click(screen.getByRole('button', { name: 'Save Games quality settings' }));
    await waitFor(() => {
      const postCall = fetchMock.mock.calls.find(([input, init]) => {
        const href =
          typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        return href.includes('/api/games/settings') && init?.method === 'POST';
      });
      expect(postCall).toBeTruthy();
      const rawBody = postCall?.[1]?.body;
      const body = JSON.parse(typeof rawBody === 'string' ? rawBody : '{}') as Record<
        string,
        unknown
      >;
      expect(body.remote_play_quality).toBe('high');
      expect(body.remote_play_fps).toBe(120);
      expect(body.remote_play_resolution).toBe(1440);
      expect(body.remote_play_hdr).toBe(false);
      expect(body.remote_play_surround).toBe(true);
    });
  });
});
