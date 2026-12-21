import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { CoreSetting, CoreVersions } from '../-games.types';

import * as api from '../-games.api';
import { CoreManagerDialog, GameEmulator, pickSettings, settingName } from './core-manager';

vi.mock('../-games.api');
const m = vi.mocked(api);

const NEW = { hash: 'new', label: 'Daily build, 2026-12-21', source: 'latest' as const };
const OLD = { hash: 'old', label: 'RetroArch 1.22.2', source: 'stable' as const };
const more = { installed_at: '', size_bytes: 13_000_000 };
const SPEED: CoreSetting = {
  key: 'pcsx2_ee_cycle_rate',
  label: 'EE speed',
  default: '100%',
  values: ['50%', '100%', '180%'],
};
const FIX: CoreSetting = {
  key: 'pcsx2_fast_boot',
  label: '',
  default: 'enabled',
  values: ['enabled', 'disabled'],
};

let versions: CoreVersions;
beforeEach(() => {
  vi.clearAllMocks();
  versions = {
    core_id: 'lrps2',
    display_name: 'LRPS2',
    job: null,
    versions: [
      { ...NEW, ...more, is_default: true, games: [] },
      { ...OLD, ...more, is_default: false, games: [{ id: 7, name: 'Freekstyle' }] },
    ],
  };
  m.fetchCoreVersions.mockImplementation(async () => versions);
  m.fetchCoreReleases.mockResolvedValue({ releases: ['1.22.2', '1.22.1'] });
  m.fetchCoreSettings.mockResolvedValue({
    core_id: 'lrps2',
    display_name: 'LRPS2',
    settings: [SPEED, FIX],
    auto: { pcsx2_fast_boot: 'disabled' },
    saved: { pcsx2_ee_cycle_rate: '180%' },
  });
  m.saveGameOverride.mockResolvedValue({ override: {} });
  m.saveCoreSettings.mockResolvedValue({ saved: {} });
  m.addCoreRelease.mockResolvedValue({});
  m.setDefaultCoreVersion.mockResolvedValue(versions);
});

const draw = (ui: React.ReactElement) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {ui}
    </QueryClientProvider>,
  );

describe('an emulator’s versions', () => {
  it('lists them, and a game’s version can’t be removed from under it', async () => {
    draw(<CoreManagerDialog coreId="lrps2" onClose={() => {}} />);
    expect(await screen.findByText(/held for Freekstyle/)).toBeInTheDocument();
    const remove = screen.getAllByRole('button', { name: 'Remove' });
    expect(remove[0]).toBeEnabled();
    expect(remove[1]).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Make default' }));
    await waitFor(() => expect(m.setDefaultCoreVersion).toHaveBeenCalledWith('lrps2', 'old'));
  });

  it('gets an older release', async () => {
    draw(<CoreManagerDialog coreId="lrps2" onClose={() => {}} />);
    await screen.findByRole('option', { name: 'RetroArch 1.22.1' });
    fireEvent.change(screen.getByLabelText('An older release'), { target: { value: '1.22.1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Get it' }));
    await waitFor(() => expect(m.addCoreRelease).toHaveBeenCalledWith('lrps2', '1.22.1'));
  });

  it('shows how far a download is, and why one failed', async () => {
    versions.job = { state: 'running', release: '1.22.1', progress: 0.42, error: null };
    const { unmount } = draw(<CoreManagerDialog coreId="lrps2" onClose={() => {}} />);
    expect(await screen.findByRole('button', { name: 'Getting it… 42%' })).toBeDisabled();
    unmount();
    versions.job = { state: 'failed', release: '1.22.1', progress: 0, error: 'No such build.' };
    draw(<CoreManagerDialog coreId="lrps2" onClose={() => {}} />);
    expect(await screen.findByText('No such build.')).toBeInTheDocument();
  });

  it('saves a setting for every game, and putting it back to default removes it', async () => {
    draw(<CoreManagerDialog coreId="lrps2" onClose={() => {}} />);
    fireEvent.change(await screen.findByLabelText('EE speed'), { target: { value: '50%' } });
    await waitFor(() =>
      expect(m.saveCoreSettings).toHaveBeenCalledWith('lrps2', { pcsx2_ee_cycle_rate: '50%' }),
    );
    fireEvent.change(screen.getByLabelText('EE speed'), { target: { value: '' } });
    await waitFor(() => expect(m.saveCoreSettings).toHaveBeenLastCalledWith('lrps2', {}));
  });
});

describe('one game’s emulator', () => {
  it('is held to a version, or follows the default again', async () => {
    draw(<GameEmulator gameId={7} coreId="lrps2" version={null} settings={{}} />);
    await screen.findByRole('option', { name: 'RetroArch 1.22.2' });
    const pick = screen.getByLabelText('Emulator version');
    fireEvent.change(pick, { target: { value: 'old' } });
    await waitFor(() =>
      expect(m.saveGameOverride).toHaveBeenCalledWith(7, { core_version_hash: 'old' }),
    );
  });

  it('shows the emulator’s setting as what the game follows', async () => {
    draw(<GameEmulator gameId={7} coreId="lrps2" version="old" settings={{}} />);
    fireEvent.click(screen.getByRole('button', { name: /Show emulator settings/ }));
    expect(await screen.findByRole('option', { name: 'Default (180%)' })).toBeInTheDocument();
    // what SoulSync picks by itself, where the admin set nothing
    expect(screen.getByRole('option', { name: 'Default (disabled)' })).toBeInTheDocument();
    expect(m.fetchCoreSettings).toHaveBeenCalledWith('lrps2', 'old');
    fireEvent.change(screen.getByLabelText('EE speed'), { target: { value: '100%' } });
    await waitFor(() =>
      expect(m.saveGameOverride).toHaveBeenCalledWith(7, {
        core_settings: { pcsx2_ee_cycle_rate: '100%' },
      }),
    );
  });
});

describe('finding a setting', () => {
  it('names one without a label, and puts the changed ones first', () => {
    expect(settingName(FIX)).toBe('fast boot');
    expect(pickSettings([SPEED, FIX], { [FIX.key]: 'disabled' }, '')[0]).toBe(FIX);
    expect(pickSettings([SPEED, FIX], {}, 'boot')).toEqual([FIX]);
    expect(pickSettings([{ ...FIX, values: ['only'] }], {}, '')).toEqual([]);
  });
});
