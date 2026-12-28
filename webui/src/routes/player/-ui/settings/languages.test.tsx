/**
 * Settings > You > Languages: what films start in, and when subtitles show.
 * saved with the profile, so the app and the tv follow it too.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const at = vi.hoisted(() => ({
  calls: [] as Record<string, unknown>[],
  settings: {} as Record<string, unknown>,
}));

vi.mock('../../-player.api', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  playerSettingsQuery: () => ({
    queryKey: ['player-settings-languages-test'],
    queryFn: async () => ({
      settings: { ...at.settings },
      languages: [
        { code: 'en', name: 'English' },
        { code: 'ja', name: 'Japanese' },
      ],
    }),
  }),
  savePlayerSettings: async (changes: Record<string, unknown>) => {
    at.calls.push(changes);
    Object.assign(at.settings, changes);
    return { ...at.settings };
  },
}));

import { LanguagesSection } from './you';

const mount = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <LanguagesSection />
    </QueryClientProvider>,
  );

const select = async (name: string) => {
  const el = await screen.findByRole<HTMLSelectElement>('combobox', { name });
  await waitFor(() => expect(el.disabled).toBe(false));
  return el;
};

describe('the languages films start in', () => {
  beforeEach(() => {
    at.calls = [];
    at.settings = { audio_language: 'en', subtitle_language: 'en', subtitles: 'auto' };
  });

  it('shows what the profile has and saves a change', async () => {
    mount();
    const audio = await select('Audio language');
    expect(audio.value).toBe('en');
    expect([...audio.options].map((o) => o.text)).toEqual([
      'As the file has it',
      'English',
      'Japanese',
    ]);
    fireEvent.change(audio, { target: { value: 'file' } });
    await waitFor(() => expect(at.calls).toEqual([{ audio_language: 'file' }]));
    const subs = await select('Subtitle language');
    expect([...subs.options].map((o) => o.text)).toEqual(['English', 'Japanese']);
    fireEvent.change(subs, { target: { value: 'ja' } });
    await waitFor(() => expect(at.calls).toContainEqual({ subtitle_language: 'ja' }));
  });

  it('subtitles: by themselves when they are needed, always, or off', async () => {
    mount();
    await select('Audio language');
    const auto = screen.getByRole('radio', { name: 'Automatically' });
    expect(auto.getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByRole('radio', { name: 'Always' }));
    await waitFor(() => expect(at.calls).toEqual([{ subtitles: 'always' }]));
    expect(
      await screen.findByText('On for everything that has them in your language.'),
    ).toBeTruthy();
  });

  it('a language the list leaves out is still named', async () => {
    at.settings.audio_language = 'cy';
    mount();
    const audio = await select('Audio language');
    expect(audio.selectedOptions[0].text).toBe('Welsh');
  });
});
