import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { AcquisitionModes } from './-requests.types';

import { normalizeModes } from './-requests.api';
import { ApprovalSettingsDialog, acquisitionRows, changedModes } from './-ui/approval-settings';

/**
 * PR 4 (anime requests, R-D4): anime gets its own row in Approval settings,
 * shown only while there is an anime side, and until it is saved it reads
 * tv's.
 */

const AUTO: AcquisitionModes = {
  music: 'auto',
  movie: 'auto',
  tv: 'auto',
  anime: 'auto',
  audiobook: 'auto',
};

describe('anime approval setting', () => {
  it('reads tv when the payload says nothing for anime', () => {
    expect(normalizeModes({ tv: 'manual' }).anime).toBe('manual');
    expect(normalizeModes({ tv: 'manual', anime: 'auto' }).anime).toBe('auto');
    expect(normalizeModes(undefined).anime).toBe('auto');
  });

  it('shows the anime row only with an anime side', () => {
    expect(acquisitionRows(false).map((r) => r.kind)).toEqual([
      'music',
      'movie',
      'tv',
      'audiobook',
    ]);
    expect(acquisitionRows(true).map((r) => r.kind)).toEqual([
      'music',
      'movie',
      'tv',
      'anime',
      'audiobook',
    ]);
  });

  it('saves anime as shown when tv changes, so it never follows tv unseen', () => {
    const draft = { ...AUTO, tv: 'manual' as const };
    expect(changedModes(draft, AUTO, true)).toEqual({ tv: 'manual', anime: 'auto' });
    expect(changedModes(draft, AUTO, false)).toEqual({ tv: 'manual' });
    expect(changedModes({ ...AUTO, anime: 'manual' }, AUTO, true)).toEqual({ anime: 'manual' });
  });

  it('lets an admin set anime apart from tv in the dialog', () => {
    const onSave = vi.fn();
    render(
      <ApprovalSettingsDialog
        open
        modes={{ ...AUTO, tv: 'manual', anime: 'manual' }}
        animeSide
        saving={false}
        onClose={() => undefined}
        onSave={onSave}
      />,
    );
    const dialog = screen.getByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Anime: download automatically' }));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
    expect(onSave).toHaveBeenCalledWith({ anime: 'auto' });
  });

  it('has no anime row without an anime side', () => {
    render(
      <ApprovalSettingsDialog
        open
        modes={AUTO}
        saving={false}
        onClose={() => undefined}
        onSave={() => undefined}
      />,
    );
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).queryByText('Anime')).not.toBeInTheDocument();
    expect(within(dialog).getByText('TV')).toBeInTheDocument();
  });
});
