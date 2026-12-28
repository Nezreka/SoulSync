import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { SharedSkin } from '../../../-skins/shared';

import { OURS } from '../../../-skins/color';
import { DEFAULT_SKIN, SHELF } from '../../../-skins/shelf';
import { skin, writeSkin } from '../../../-skins/skin';
import { drawable } from '../../../-skins/stages';
import { skins } from '../../../-skins/store';
import { SkinPicker } from './skin-picker';

const server = vi.hoisted(() => ({ list: [] as unknown[], share: vi.fn(), unshare: vi.fn() }));
vi.mock('../../../-skins/shared', async (real) => ({
  ...(await real<typeof import('../../../-skins/shared')>()),
  sharedSkins: () => Promise.resolve(server.list),
  shareSkin: server.share,
  unshareSkin: server.unshare,
}));

const mine = skin({ id: 'mine', name: 'Mine', stage: 'vinyl' });
const mias = skin({ id: 'mias', name: 'Harbour Night', stage: 'cassette', by: 'Mia' });
const fromMia = { id: 7, skin: mias, yours: false } as unknown as SharedSkin;
const song = {
  title: 'We Disappear',
  artist: 'Jon Hopkins',
  duration: 200,
  wave: [],
  cover: { img: null, colors: OURS },
};
const show = async () => {
  const onClose = vi.fn();
  const view = render(<SkinPicker song={song} onClose={onClose} />);
  await act(async () => undefined);
  return { ...view, onClose };
};
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const toast = vi.fn();

beforeEach(() => {
  localStorage.clear();
  skins.reload();
  server.list = [];
  server.share.mockResolvedValue(undefined);
  server.unshare.mockResolvedValue(undefined);
  window.showToast = toast;
  Element.prototype.scrollIntoView = vi.fn();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe('the list of skins', () => {
  it('has every one this player can draw, and a click puts it on', async () => {
    await show();
    for (const one of SHELF.filter(drawable)) expect(button(one.name)).toBeTruthy();
    fireEvent.click(button('Turntable'));
    expect(skins.get().on.id).toBe('turntable');
    expect(button('Turntable').getAttribute('aria-pressed')).toBe('true');
    expect(button(DEFAULT_SKIN.name).getAttribute('aria-pressed')).toBe('false');
  });

  it("only copies somebody's skin when you leave with it on", async () => {
    server.list = [fromMia];
    const { unmount } = await show();
    fireEvent.click(button(/^Harbour Night/));
    expect(skins.get().own).toEqual([]);
    fireEvent.click(button('Turntable'));
    unmount();
    expect(skins.get().own).toEqual([]);

    const again = await show();
    fireEvent.click(button(/^Harbour Night/));
    again.unmount();
    expect(skins.get().own.map((s) => s.name)).toEqual(['Harbour Night']);
    expect(skins.get().on.name).toBe('Harbour Night');
  });

  it('shares one of yours, and only yours', async () => {
    await show();
    expect(screen.queryByRole('button', { name: /^Share/ })).toBeNull();
    act(() => void skins.take(mine));
    fireEvent.click(button('Share with everyone here'));
    await waitFor(() => expect(server.share).toHaveBeenCalledTimes(1));
    expect(server.share.mock.calls[0][0]).toMatchObject({ name: 'Mine', stage: 'vinyl' });
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith('Everyone on this server can use Mine now', 'success'),
    );
  });

  it('says so when sharing failed, and keeps the skin', async () => {
    server.share.mockRejectedValue(new Error('HTTP 502'));
    await show();
    act(() => void skins.take(mine));
    fireEvent.click(button('Share with everyone here'));
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith("Couldn't share it. Try again in a moment.", 'error'),
    );
    expect(skins.get().own.map((s) => s.id)).toEqual(['mine']);
  });

  it('asks before it deletes one', async () => {
    window.showConfirmDialog = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    await show();
    act(() => void skins.take(mine));
    fireEvent.click(button('Delete'));
    await waitFor(() => expect(window.showConfirmDialog).toHaveBeenCalledTimes(1));
    expect(skins.get().own).toHaveLength(1);
    fireEvent.click(button('Delete'));
    await waitFor(() => expect(skins.get().own).toEqual([]));
  });

  it('takes a file, and says what is wrong with one it cannot read', async () => {
    const { container } = await show();
    const file = container.querySelector('input[type=file]')!;
    fireEvent.change(file, { target: { files: [new File([writeSkin(mias)], 'a.json')] } });
    await waitFor(() => expect(skins.get().own.map((s) => s.name)).toEqual(['Harbour Night']));
    fireEvent.change(file, { target: { files: [new File(['not a skin'], 'b.json')] } });
    await waitFor(() => expect(toast).toHaveBeenLastCalledWith(expect.any(String), 'error'));
    expect(skins.get().own).toHaveLength(1);
  });

  it('is closed by its cross', async () => {
    const { onClose } = await show();
    fireEvent.click(button('Close the skins'));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
