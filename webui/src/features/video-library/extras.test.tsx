import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { Extra } from './types';

import { Extras } from './extras';

const extra = (over: Partial<Extra> = {}): Extra =>
  ({
    key: 'k1',
    kind: 'Other',
    name: 'Gold Fever',
    filename: 'Gold Fever.mkv',
    size_bytes: 0,
    ...over,
  }) as Extra;

const specials = [
  { episode_number: 1, title: 'Gold Fever' },
  { episode_number: 2, title: 'The Dirt' },
];

let sent: { url: string; body: unknown }[];

beforeEach(() => {
  sent = [];
  window.showToast = vi.fn();
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      sent.push({ url, body: init?.body ? JSON.parse(init.body as string) : undefined });
      return Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve({ success: true, message: 'Filing it as S00E01', episode: 1 }),
      } as Response);
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.showToast;
});

describe('an extra that is one of the show’s specials (#2857)', () => {
  it('starts on the guess and files it as that special', async () => {
    const onFiled = vi.fn();
    render(
      <Extras
        kind="show"
        id={7}
        extras={[extra({ special: 1 })]}
        specials={specials}
        onFiled={onFiled}
      />,
    );
    const pick = screen.getByRole('combobox', {
      name: 'Which special is Gold Fever',
    }) as HTMLSelectElement;
    expect(pick.value).toBe('1');
    expect(pick.selectedOptions[0].textContent).toBe('S00E01 · Gold Fever (looks like it)');
    fireEvent.click(screen.getByRole('button', { name: 'File as special' }));
    await waitFor(() => expect(onFiled).toHaveBeenCalledOnce());
    expect(sent).toEqual([
      { url: '/api/video/detail/show/7/extras/k1/special', body: { episode: 1 } },
    ]);
    expect(window.showToast).toHaveBeenCalledWith('Filing it as S00E01', 'success');
  });

  it('with no guess nothing is filed until one is picked', () => {
    render(<Extras kind="show" id={7} extras={[extra()]} specials={specials} />);
    expect(screen.getByRole('button', { name: 'File as special' })).toHaveProperty(
      'disabled',
      true,
    );
    fireEvent.change(screen.getByRole('combobox'), { target: { value: '2' } });
    expect(screen.getByRole('button', { name: 'File as special' })).toHaveProperty(
      'disabled',
      false,
    );
  });

  it('a movie, or a show with every special filed, has no picker', () => {
    const { rerender } = render(
      <Extras kind="movie" id={7} extras={[extra()]} specials={specials} />,
    );
    expect(document.querySelector('[data-special-picker]')).toBeNull();
    rerender(<Extras kind="show" id={7} extras={[extra()]} specials={[]} />);
    expect(document.querySelector('[data-special-picker]')).toBeNull();
  });
});
