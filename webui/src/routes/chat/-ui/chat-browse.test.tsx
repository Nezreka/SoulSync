import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { ChatShareBrowser } from './chat-browse';

function fakeApi() {
  return {
    shares: vi.fn(async () => ({
      directories: [
        { name: 'Music\\Sigur Ros - Takk [FLAC]', file_count: 2 },
        { name: 'Music\\Bjork - Homogenic', file_count: 1 },
      ],
    })),
    shareFolder: vi.fn(async (_u: string, dir: string) => ({
      files: dir.includes('Takk')
        ? [
            { filename: 'Music\\Sigur Ros - Takk [FLAC]\\01 Takk.flac', size: 1000 },
            { filename: 'Music\\Sigur Ros - Takk [FLAC]\\02 Glosoli.flac', size: 2000 },
          ]
        : [{ filename: 'Music\\Bjork - Homogenic\\01 Hunter.mp3', size: 500 }],
    })),
    downloadFrom: vi.fn(async () => ({ queued: 2 })),
    user: vi.fn(async () => ({ info: { queueLength: 3, hasFreeUploadSlot: true } })),
  };
}

describe('the share browser', () => {
  it('lists folders, opens one, ticks a whole folder and downloads the selection', async () => {
    const api = fakeApi();
    render(
      <ChatShareBrowser
        user="zed"
        api={api}
        onClose={vi.fn()}
        onMessage={vi.fn()}
        onListsChanged={vi.fn()}
      />,
    );
    expect(await screen.findByText('Sigur Ros - Takk [FLAC]')).toBeTruthy();
    expect(screen.getByText('Yes')).toBeTruthy(); // a free upload slot
    fireEvent.click(screen.getByText('Sigur Ros - Takk [FLAC]'));
    expect(await screen.findByText('01 Takk.flac')).toBeTruthy();
    fireEvent.click(screen.getByLabelText(/Select all in this folder/));
    expect(screen.getByText('2 files selected')).toBeTruthy();
    fireEvent.click(screen.getByText('Download Selected'));
    await waitFor(() =>
      expect(api.downloadFrom).toHaveBeenCalledWith('zed', [
        { filename: 'Music\\Sigur Ros - Takk [FLAC]\\01 Takk.flac', size: 1000 },
        { filename: 'Music\\Sigur Ros - Takk [FLAC]\\02 Glosoli.flac', size: 2000 },
      ]),
    );
    await waitFor(() => expect(screen.queryByText('2 files selected')).toBeNull());
  });

  it('downloads a whole folder in one go, fetching its files first', async () => {
    const api = fakeApi();
    render(
      <ChatShareBrowser
        user="zed"
        api={api}
        onClose={vi.fn()}
        onMessage={vi.fn()}
        onListsChanged={vi.fn()}
      />,
    );
    await screen.findByText('Bjork - Homogenic');
    fireEvent.click(screen.getAllByText('⬇ Download Folder')[1]!);
    await waitFor(() =>
      expect(api.downloadFrom).toHaveBeenCalledWith('zed', [
        { filename: 'Music\\Bjork - Homogenic\\01 Hunter.mp3', size: 500 },
      ]),
    );
  });

  it('the format chip narrows the folders', async () => {
    render(
      <ChatShareBrowser
        user="zed"
        api={fakeApi()}
        onClose={vi.fn()}
        onMessage={vi.fn()}
        onListsChanged={vi.fn()}
      />,
    );
    await screen.findByText('Bjork - Homogenic');
    fireEvent.click(screen.getByText('FLAC / Lossless'));
    expect(screen.queryByText('Bjork - Homogenic')).toBeNull();
    expect(screen.getByText('Sigur Ros - Takk [FLAC]')).toBeTruthy();
  });

  it('a refusal says why and can be tried again', async () => {
    const api = fakeApi();
    api.shares.mockRejectedValueOnce(new Error('zed is offline'));
    render(
      <ChatShareBrowser
        user="zed"
        api={api}
        onClose={vi.fn()}
        onMessage={vi.fn()}
        onListsChanged={vi.fn()}
      />,
    );
    expect(await screen.findByText('zed is offline')).toBeTruthy();
    fireEvent.click(screen.getByText('Try again'));
    expect(await screen.findByText('Bjork - Homogenic')).toBeTruthy();
  });
});
