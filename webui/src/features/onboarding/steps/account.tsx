/** Step: the admin profile and how SoulSync gets unlocked. */

import { useTranslation } from 'react-i18next';

import type { LockMode } from '../types';

import { PROFILE_COLORS } from '../plan';
import { useOnboarding } from '../store';
import { Field, Option, s, StepFrame } from '../ui';

export function AccountStep() {
  const { t } = useTranslation();
  const account = useOnboarding((st) => st.draft.account);
  const update = useOnboarding((st) => st.update);
  const initial = account.name.trim().charAt(0).toUpperCase() || 'S';

  const locks: { id: LockMode; title: string; desc: string }[] = [
    {
      id: 'open',
      title: t('onboarding.steps.account.locks.open.title', { defaultValue: 'Leave it open' }),
      desc: t('onboarding.steps.account.locks.open.desc', {
        defaultValue: 'Fine on a home network only you can reach.',
      }),
    },
    {
      id: 'pin',
      title: t('onboarding.steps.account.locks.pin.title', { defaultValue: 'Lock with a PIN' }),
      desc: t('onboarding.steps.account.locks.pin.desc', {
        defaultValue: 'One PIN for the admin. Good for a home server.',
      }),
    },
    {
      id: 'password',
      title: t('onboarding.steps.account.locks.password.title', {
        defaultValue: 'Usernames and passwords',
      }),
      desc: t('onboarding.steps.account.locks.password.desc', {
        defaultValue: 'Each person signs in. Use this if it faces the internet.',
      }),
    },
  ];

  const colorNames = [
    t('onboarding.steps.account.colors.green', { defaultValue: 'Green' }),
    t('onboarding.steps.account.colors.violet', { defaultValue: 'Violet' }),
    t('onboarding.steps.account.colors.sky', { defaultValue: 'Sky' }),
    t('onboarding.steps.account.colors.amber', { defaultValue: 'Amber' }),
    t('onboarding.steps.account.colors.rose', { defaultValue: 'Rose' }),
    t('onboarding.steps.account.colors.silver', { defaultValue: 'Silver' }),
  ];

  return (
    <StepFrame
      step="account"
      title={t('onboarding.steps.account.title', { defaultValue: 'Make it yours first' })}
      lead={t('onboarding.steps.account.lead', {
        defaultValue:
          'This is the admin profile. It can change every setting and invite everyone else.',
      })}
    >
      <section className={s.inputRow} style={{ gap: 20, flexWrap: 'wrap' }}>
        <div className={s.avatar} style={{ background: account.color }} aria-hidden="true">
          {initial}
        </div>
        <div style={{ flex: '1 1 260px', maxWidth: 360 }}>
          <Field
            id="ob-name"
            label={t('onboarding.steps.account.name', { defaultValue: 'Your name' })}
            value={account.name}
            autoComplete="nickname"
            placeholder={t('onboarding.steps.account.name', { defaultValue: 'Your name' })}
            maxLength={40}
            onChange={(e) => update((d) => void (d.account.name = e.target.value))}
            autoFocus
          />
        </div>
        <div
          className={s.swatches}
          role="radiogroup"
          aria-label={t('onboarding.steps.account.colorLabel', { defaultValue: 'Profile colour' })}
          style={{ paddingBottom: 8 }}
        >
          {PROFILE_COLORS.map((c, i) => (
            <button
              key={c}
              type="button"
              role="radio"
              aria-checked={account.color === c}
              aria-label={colorNames[i]}
              className={s.swatch}
              data-own-size=""
              style={{ background: c }}
              onClick={() => update((d) => void (d.account.color = c))}
            />
          ))}
        </div>
      </section>

      <section className={s.section}>
        <h2 className={s.h2}>
          {t('onboarding.steps.account.unlockTitle', {
            defaultValue: 'How should SoulSync be unlocked?',
          })}
        </h2>
        <div
          className={s.grid3}
          role="radiogroup"
          aria-label={t('onboarding.steps.account.unlockGroup', {
            defaultValue: 'How SoulSync is unlocked',
          })}
        >
          {locks.map((l) => (
            <Option
              key={l.id}
              title={l.title}
              desc={l.desc}
              checked={account.lock === l.id}
              onSelect={() => update((d) => void (d.account.lock = l.id))}
            />
          ))}
        </div>
        {account.lock === 'pin' ? (
          <div className={s.inputRow} style={{ alignItems: 'center', gap: 16, marginTop: 6 }}>
            <Field
              id="ob-pin"
              label={t('onboarding.steps.account.choosePin', { defaultValue: 'Choose a PIN' })}
              type="password"
              inputMode="numeric"
              autoComplete="new-password"
              maxLength={8}
              value={account.pin}
              className={s.pinInput}
              onChange={(e) =>
                update((d) => void (d.account.pin = e.target.value.replace(/\D/g, '')))
              }
            />
          </div>
        ) : null}
        {account.lock === 'password' ? (
          <div
            style={{
              maxWidth: 360,
              marginTop: 6,
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <Field
              id="ob-password"
              label={t('onboarding.steps.account.password', { defaultValue: 'Password' })}
              type="password"
              autoComplete="new-password"
              value={account.password}
              onChange={(e) => update((d) => void (d.account.password = e.target.value))}
            />
            <p className={s.note}>
              {t('onboarding.steps.account.signInNote', {
                defaultValue:
                  'You sign in as {{name}}. Everyone you invite gets their own. Guest turns off, so nobody gets in without signing in.',
                name:
                  account.name.trim() ||
                  t('onboarding.steps.account.yourNameFallback', { defaultValue: 'your name' }),
              })}
            </p>
          </div>
        ) : null}
        <p className={s.note}>
          {t('onboarding.steps.account.behindAuth', {
            defaultValue:
              'Behind Authelia, Authentik or oauth2-proxy? You can trust its header later in Settings, Security.',
          })}
        </p>
      </section>
    </StepFrame>
  );
}
