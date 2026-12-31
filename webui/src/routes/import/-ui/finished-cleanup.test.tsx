import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import type { FinishedFile, FinishedFolder } from '../-import.types';

import { clearFinishedFiles, lookAtFinishedFolders } from '../-import.api';
import { FinishedCleanup, qualityWords } from './finished-cleanup';

vi.mock('../-import.api', async (original) => ({
  ...(await original<object>()),
  lookAtFinishedFolders: vi.fn(),
  clearFinishedFiles: vi.fn(),
}));

const file = (name: string, extra: Partial<FinishedFile> = {}): FinishedFile => ({
  file: `/import/${name}`,
  name,
  size: 30 * 1024 * 1024,
  clear: true,
  why: null,
  quality: { format: 'FLAC', bit_depth: 16, sample_rate: 44100 },
  library: {
    path: `/music/${name}`,
    quality: { format: 'FLAC', bit_depth: 24, sample_rate: 96000 },
  },
  ...extra,
});
const folder = (name: string, files: FinishedFile[]): FinishedFolder => ({
  name,
  path: `/import/${name}`,
  artist: 'Burial',
  album: name,
  history_id: 1,
  files,
});
const left = [
  folder('Kept', [file('live.flac', { clear: false, why: 'length' })]),
  folder('Untrue', [
    file('one.flac'),
    file('two.flac'),
    file('x.flac', { clear: false, why: 'better' }),
  ]),
];

const show = () =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <FinishedCleanup open onOpenChange={vi.fn()} />
    </QueryClientProvider>,
  );
const button = (name: RegExp | string) => screen.getByRole('button', { name });

describe('cleaning up finished folders (#3159)', () => {
  beforeEach(() => {
    vi.mocked(lookAtFinishedFolders).mockReset().mockResolvedValue(left);
    vi.mocked(clearFinishedFiles)
      .mockReset()
      .mockResolvedValue({ success: true, cleared: 2, bytes: 63e6, folders: 1, kept: [] });
  });

  it('picks nothing by itself, and says what can go and why the rest stays', async () => {
    show();
    expect(await screen.findByText('2 songs can go (60 MB), 2 stay')).toBeInTheDocument();
    expect(button(/^Delete 0 songs/)).toBeDisabled();
    // what can go comes first, and a folder shows its songs when it's opened
    const rows = screen.getAllByRole('button', { expanded: false });
    expect(rows.map((row) => row.textContent)).toEqual([
      'UntrueBurial · Untrue',
      'KeptBurial · Kept',
    ]);
    expect(screen.queryByText(/x\.flac/)).toBeNull();
    fireEvent.click(rows[0]!);
    expect(screen.getByText('Better quality than the one in your library')).toBeInTheDocument();
    expect(screen.getByText('In your library: /music/one.flac (FLAC 24/96)')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Pick x.flac' })).toHaveAttribute('data-disabled');
    expect(screen.getByRole('checkbox', { name: 'Pick Kept' })).toHaveAttribute('data-disabled');
  });

  it('asks before it deletes, and only sends what is picked', async () => {
    show();
    fireEvent.click(await screen.findByRole('checkbox', { name: 'Pick Untrue' }));
    fireEvent.click(screen.getByRole('button', { name: /^Untrue/ }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Pick two.flac' }));
    fireEvent.click(button('Delete 1 song (30 MB)'));
    expect(clearFinishedFiles).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Delete 1 file from the import folder for good?',
    );
    // another pick takes the question back
    fireEvent.click(screen.getByRole('checkbox', { name: 'Pick two.flac' }));
    expect(screen.queryByRole('alert')).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Pick two.flac' }));
    fireEvent.click(button(/^Delete 1 song/));
    fireEvent.click(button('Keep them'));
    expect(clearFinishedFiles).not.toHaveBeenCalled();
    fireEvent.click(button(/^Delete 1 song/));
    fireEvent.click(button('Delete for good'));
    await waitFor(() => expect(clearFinishedFiles).toHaveBeenCalledOnce());
    expect(vi.mocked(clearFinishedFiles).mock.calls[0]![0]).toEqual(['/import/one.flac']);
  });

  it('says what was freed and what stayed after all, then looks again', async () => {
    vi.mocked(clearFinishedFiles).mockResolvedValue({
      success: true,
      cleared: 1,
      bytes: 31 * 1024 * 1024,
      folders: 0,
      kept: [{ folder: 'Untrue', name: 'two.flac', why: 'gone' }],
    });
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Pick all' }));
    vi.mocked(lookAtFinishedFolders).mockResolvedValue([]);
    fireEvent.click(button(/^Delete 2 songs/));
    fireEvent.click(button('Delete for good'));
    const said = (await screen.findByText(/Deleted 1 song, 31 MB free again/)).closest('div')!;
    expect(within(said).getByText(/two\.flac: Your library lists it/)).toBeInTheDocument();
    expect(await screen.findByText(/Nothing left over/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Delete/ })).toBeNull();
  });

  it('shows how far it is, and what went wrong with a way to try again', async () => {
    let fail: (e: Error) => void = () => {};
    vi.mocked(lookAtFinishedFolders).mockImplementationOnce((watch) => {
      watch?.onStep?.({ done: 12, total: 934 });
      return new Promise((_, reject) => (fail = reject));
    });
    show();
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('12 / 934'));
    fail(new Error('Auto-import not available'));
    expect(await screen.findByText('Auto-import not available')).toBeInTheDocument();
    fireEvent.click(button('Look again'));
    expect(await screen.findByText(/2 songs can go/)).toBeInTheDocument();
  });

  it('writes a quality the way people say it', () => {
    expect(qualityWords({ format: 'FLAC', bit_depth: 16, sample_rate: 44100 })).toBe(
      'FLAC 16/44.1',
    );
    expect(qualityWords({ format: 'MP3', bitrate: 320, sample_rate: 44100 })).toBe('MP3 320 kbps');
    expect(qualityWords({ format: 'OPUS' })).toBe('OPUS');
    expect(qualityWords(null)).toBe('');
  });
});
