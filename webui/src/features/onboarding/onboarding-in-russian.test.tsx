// The setup flow in Russian: the welcome screen, the language picker beside
// it, and the first step after it. Everything else in the flow is checked in
// the per-step tests; this one is the language itself.

import { act, render, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/onboarding.json')).default;
  const common = (await import('@/i18n/locales/ru/common.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: { ...common, ...words } },
  });
  return words.onboarding;
});

import { Onboarding } from './onboarding';
import { useOnboarding } from './store';

beforeEach(() => {
  server.use(
    http.get('*/api/onboarding/environment', () =>
      HttpResponse.json({ docker: false, platform: 'linux', folders: {} }),
    ),
    http.post('*/api/onboarding/discover', () => HttpResponse.json({ found: {} })),
  );
  localStorage.clear();
  sessionStorage.clear();
  act(() => useOnboarding.getState().close());
});

afterEach(() => {
  act(() => useOnboarding.getState().close());
});

describe('the setup flow speaks Russian', () => {
  it('welcomes in Russian and offers the language picker', () => {
    useOnboarding.getState().begin({});
    const { container } = render(<Onboarding />);

    expect(container.querySelector('h1')?.textContent).toBe(ru.welcome.title);
    expect(
      within(container).getByRole('button', { name: /Настроить SoulSync/ }),
    ).toBeInTheDocument();
    expect(within(container).getByText(/Настройка занимает около пяти минут/)).toBeInTheDocument();

    const select = container.querySelector('select') as HTMLSelectElement | null;
    expect(select).not.toBeNull();
    expect(select?.value).toBe('ru');
    expect([...(select?.options ?? [])].map((o) => o.textContent)).toEqual(['English', 'Русский']);
  });

  it('draws the admin step in Russian too', () => {
    useOnboarding.getState().begin({});
    const { container } = render(<Onboarding />);
    act(() => useOnboarding.getState().go('account'));

    expect(container.querySelector('h1')?.textContent).toBe(ru.steps.account.title);
    expect(within(container).getByText('Имена пользователей и пароли')).toBeInTheDocument();
    expect(within(container).getByRole('button', { name: 'Продолжить' })).toBeInTheDocument();
  });
});
