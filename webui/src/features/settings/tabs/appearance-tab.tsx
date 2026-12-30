/**
 * The Appearance tab (settings-bic DESIGN.md 3.3), one page on the parts:
 * the hero reading the look back, Show only what you use (a door to the
 * feature picker), Look (accent, custom colour, sidebar visualizer), Effects
 * (the four switches, the two device-only ones marked), Sidebar weather
 * (open, with its own Save and Clear as before) and, on the video side,
 * Video pages.
 *
 * Same ids, keys and saves as the page it replaces. The accent applies at
 * once (applyAccentColor paints the whole app),
 * media-player.js still hears the visualizer select's change event, and the
 * four effect switches show init.js's window flags, which own them.
 */

import { type KeyboardEvent, useEffect, useReducer, useRef, useState } from 'react';

import { dateLocale, t as i18nT, useTranslation } from '@/i18n';
import { useFeaturesLocked } from '@/platform/features';
import { THEME_OPTIONS, type ThemePreference, useThemePreference } from '@/platform/theme';

import type { SettingsTabProps } from '../host';
import type { SettingsStore } from '../settings-store';
import type { WeatherLine } from './appearance/words';

import { useNav } from '../nav';
import { Btn, Card, FieldLine, Row, Say, Select, Switch, Tag, TextField } from '../ui';
import s from '../ui/settings.module.css';
import {
  ACCENT_PRESETS,
  VISUALIZERS,
  effectFlags,
  resolveAppearance,
  savedEffectValue,
} from './appearance';
import { LanguageCard } from './appearance/language-card';
import { useChanged, useValues } from './downloads/behaviour-view';
import { ViewPanel } from './downloads/downloads-page';
import { VideoPagesCard } from './library-video-prefs';

const TAB = 'appearance';

function toast(message: string, type: string) {
  window.showToast?.(message, type);
}

// ── sidebar weather ──

interface WeatherData {
  success?: boolean;
  error?: string;
  enabled?: boolean;
  units?: string;
  holidays?: boolean;
  /** an admin's view only: members without a town of their own read the household's */
  share_household?: boolean;
  location?: { name?: string; query?: string } | null;
  snapshot?: { fetched_at?: string; current?: { temp?: number } | null } | null;
}

async function weatherApi(method: string, path: string, body?: unknown): Promise<WeatherData> {
  const response = await fetch('/api/weather' + path, {
    // a request lost to a server restart never answered, and the card sat on
    // "Loading…" for good: it gives up and says so
    signal: AbortSignal.timeout(12_000),
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return (await response.json()) as WeatherData;
}

/** "2026-12-06T19:43:47.155586+00:00" -> "11:43 AM" (the viewer's clock); anything else as is */
export function updatedAt(raw: string | undefined): string {
  if (!raw) {
    return i18nT('settings.appearance.tab.weather.recently', { defaultValue: 'recently' });
  }
  const at = new Date(raw);
  if (!/\d{4}-\d{2}-\d{2}T/.test(raw) || Number.isNaN(at.getTime())) return raw;
  return at.toLocaleTimeString(dateLocale(), { hour: 'numeric', minute: '2-digit' });
}

/** the line under the location: where, how warm, how fresh */
export function weatherStatus(data: WeatherData): string {
  if (data.location && data.snapshot) {
    const current = data.snapshot.current;
    const temp = current && typeof current.temp === 'number' ? Math.round(current.temp) : null;
    const unit = data.units === 'celsius' ? '°C' : '°F';
    return temp === null
      ? i18nT('settings.appearance.tab.weather.waiting', {
          defaultValue: '{{name}}: waiting for the first forecast',
          name: data.location.name,
        })
      : i18nT('settings.appearance.tab.weather.updated', {
          defaultValue: '{{name}}, {{temp}}{{unit}}, updated {{time}}',
          name: data.location.name,
          temp,
          unit,
          time: updatedAt(data.snapshot.fetched_at),
        });
  }
  if (data.location) {
    // switched off also means no snapshot: say that, not "unavailable"
    return data.enabled === false
      ? i18nT('settings.appearance.tab.weather.displayOff', {
          defaultValue: '{{name}}: weather display off',
          name: data.location.name,
        })
      : i18nT('settings.appearance.tab.weather.unavailable', {
          defaultValue: '{{name}}: forecast unavailable right now',
          name: data.location.name,
        });
  }
  return i18nT('settings.appearance.tab.weather.notSet', {
    defaultValue: 'Off: set a location to turn it on',
  });
}

/** the sidebar line, popover and scene pick the change up without a reload */
function rebootSidebar() {
  if (typeof window.bootSidebarWeather !== 'function') {
    console.warn('sidebar weather re-boot skipped: bootSidebarWeather is not on window');
    return;
  }
  try {
    Promise.resolve(window.bootSidebarWeather()).catch((error: unknown) => {
      console.warn('sidebar weather re-boot failed', error);
    });
  } catch (error) {
    console.warn('sidebar weather re-boot failed', error);
  }
}

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

/** the weather settings: loaded each time the tab is opened, as before */
function useWeather(opened: number) {
  const { t } = useTranslation();
  const [location, setLocation] = useState('');
  const [enabled, setEnabled] = useState(true);
  const [holidays, setHolidays] = useState(true);
  const [celsius, setCelsius] = useState(false);
  /** null: not an admin, so no switch */
  const [household, setHousehold] = useState<boolean | null>(null);
  const [status, setStatus] = useState(
    t('settings.appearance.tab.weather.loading', { defaultValue: 'Loading…' }),
  );
  const [failed, setFailed] = useState(false);
  /** for the hero: null until it loaded */
  const [line, setLine] = useState<WeatherLine | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const load = async () => {
    try {
      const data = await weatherApi('GET', '');
      // GET /api/weather always answers success:true. a missing snapshot
      // just means no forecast is cached yet
      if (!data || data.success !== true) {
        setStatus(
          t('settings.appearance.tab.error.loadWeather', {
            defaultValue: 'Could not load weather settings',
          }),
        );
        setFailed(true);
        return;
      }
      // not while it is being typed in
      if (document.activeElement !== input.current) setLocation(data.location?.query || '');
      setEnabled(data.enabled !== false);
      setCelsius(data.units === 'celsius');
      setHolidays(data.holidays !== false);
      setHousehold(typeof data.share_household === 'boolean' ? data.share_household : null);
      setStatus(weatherStatus(data));
      setFailed(false);
      setLine({ place: data.location?.name || '', enabled: data.enabled !== false });
    } catch (error) {
      console.error('sidebar weather settings failed', error);
      setStatus(
        t('settings.appearance.tab.error.loadWeather', {
          defaultValue: 'Could not load weather settings',
        }),
      );
      setFailed(true);
    }
  };

  // every time the tab is opened, as the vanilla page did. not before: the
  // tab is put on the page when Settings opens on any tab (for the search)
  useEffect(() => {
    if (opened > 0) void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [opened]);

  return {
    input,
    location,
    setLocation,
    enabled,
    holidays,
    celsius,
    household,
    status,
    failed,
    line,
    async saveLocation() {
      const query = location.trim();
      if (!query) {
        toast(
          t('settings.appearance.tab.toast.enterLocation', {
            defaultValue: 'Enter a ZIP or city first',
          }),
          'error',
        );
        return;
      }
      try {
        const data = await weatherApi('PUT', '/location', { location: query });
        if (data.success) {
          toast(
            t('settings.appearance.tab.toast.locationSet', {
              defaultValue: 'Weather location set to {{name}}',
              name: data.location?.name,
            }),
            'success',
          );
          void load();
          rebootSidebar();
        } else {
          toast(
            data.error ||
              t('settings.appearance.tab.error.resolveLocation', {
                defaultValue: 'Could not resolve that location',
              }),
            'error',
          );
        }
      } catch (error) {
        toast(
          t('settings.appearance.tab.error.saveLocation', {
            defaultValue: 'Could not save location: {{error}}',
            error: message(error),
          }),
          'error',
        );
      }
    },
    async clearLocation() {
      try {
        const data = await weatherApi('PUT', '/location', { location: '' });
        if (data.success) {
          toast(
            t('settings.appearance.tab.toast.weatherTurnedOff', {
              defaultValue: 'Sidebar weather turned off',
            }),
            'success',
          );
          setLocation('');
          void load();
          rebootSidebar();
        } else {
          toast(
            data.error ||
              t('settings.appearance.tab.error.clearLocation', {
                defaultValue: 'Could not clear the location',
              }),
            'error',
          );
        }
      } catch (error) {
        toast(
          t('settings.appearance.tab.error.clearLocationDetail', {
            defaultValue: 'Could not clear location: {{error}}',
            error: message(error),
          }),
          'error',
        );
      }
    },
    async toggleEnabled(next: boolean) {
      setEnabled(next);
      setLine((l) => (l ? { ...l, enabled: next } : l));
      try {
        const data = await weatherApi('PUT', '/display', { enabled: next });
        if (data.success) {
          toast(
            next
              ? t('settings.appearance.tab.toast.weatherOn', { defaultValue: 'Sidebar weather on' })
              : t('settings.appearance.tab.toast.weatherOff', {
                  defaultValue: 'Sidebar weather off',
                }),
            'success',
          );
          rebootSidebar();
        } else {
          toast(
            data.error ||
              t('settings.appearance.tab.error.updateSetting', {
                defaultValue: 'Could not update the setting',
              }),
            'error',
          );
        }
      } catch (error) {
        toast(
          t('settings.appearance.tab.error.updateSettingDetail', {
            defaultValue: 'Could not update the setting: {{error}}',
            error: message(error),
          }),
          'error',
        );
      }
    },
    async toggleHolidays(next: boolean) {
      setHolidays(next);
      try {
        await fetch('/api/weather/holidays', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ enabled: next }),
        });
      } catch {
        // the sidebar is re-read either way and shows what the server holds
      } finally {
        rebootSidebar();
      }
    },
    async toggleHousehold(next: boolean) {
      setHousehold(next);
      try {
        const response = await fetch('/api/weather/household', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ enabled: next }),
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        toast(
          next
            ? t('settings.appearance.tab.toast.householdShared', {
                defaultValue: 'Household weather shared',
              })
            : t('settings.appearance.tab.toast.householdNotShared', {
                defaultValue: 'Household weather not shared',
              }),
          'success',
        );
      } catch (error) {
        setHousehold(!next);
        toast(
          t('settings.appearance.tab.error.updateSettingDetail', {
            defaultValue: 'Could not update the setting: {{error}}',
            error: message(error),
          }),
          'error',
        );
      }
    },
    async toggleUnits(next: boolean) {
      setCelsius(next);
      try {
        const data = await weatherApi('PUT', '/units', { use_celsius: next });
        if (data.success) {
          toast(
            t('settings.appearance.tab.toast.units', {
              defaultValue: 'Using °{{unit}}',
              unit: next ? 'C' : 'F',
            }),
            'success',
          );
          void load();
          rebootSidebar();
        } else {
          toast(
            data.error ||
              t('settings.appearance.tab.error.updateUnits', {
                defaultValue: 'Could not update units',
              }),
            'error',
          );
        }
      } catch (error) {
        toast(
          t('settings.appearance.tab.error.updateUnitsDetail', {
            defaultValue: 'Could not update units: {{error}}',
            error: message(error),
          }),
          'error',
        );
      }
    },
  };
}

type Weather = ReturnType<typeof useWeather>;

function WeatherCard({ weather }: { weather: Weather }) {
  const { t } = useTranslation();
  return (
    <Card
      title={t('settings.appearance.tab.weather.title', { defaultValue: 'Sidebar weather' })}
      hint={t('settings.appearance.tab.weather.hint', {
        defaultValue:
          'Time, temperature and a forecast line in the sidebar. Each change saves at once.',
      })}
    >
      <Row
        wide
        label={t('settings.appearance.tab.weather.location', { defaultValue: 'Location' })}
        htmlFor="sw-location"
        help={t('settings.appearance.tab.weather.locationHelp', {
          defaultValue:
            'A ZIP or a city. No API key and no other setup: the server looks the place up and fetches the forecast.',
        })}
        more={t('settings.appearance.tab.weather.locationMore', {
          defaultValue:
            'The forecast comes from Open-Meteo and is kept for 30 minutes. Clear turns the feature off.',
        })}
      >
        <FieldLine>
          <TextField
            full
            id="sw-location"
            placeholder={t('settings.appearance.tab.weather.locationPlaceholder', {
              defaultValue: 'ZIP or city, like 97501 or Medford',
            })}
            ref={weather.input}
            value={weather.location}
            onChange={(event) => weather.setLocation(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') void weather.saveLocation();
            }}
          />
          <Btn small kind="primary" onClick={() => void weather.saveLocation()}>
            {t('common.action.save', { defaultValue: 'Save' })}
          </Btn>
          <Btn small kind="ghost" onClick={() => void weather.clearLocation()}>
            {t('settings.appearance.tab.weather.clear', { defaultValue: 'Clear' })}
          </Btn>
        </FieldLine>
        <Say id="sw-status" tone={weather.failed ? 'bad' : undefined}>
          {weather.status}
        </Say>
      </Row>
      <Row
        label={t('settings.appearance.tab.weather.show', {
          defaultValue: 'Show weather in the sidebar',
        })}
        htmlFor="sw-enabled"
        help={t('settings.appearance.tab.weather.showHelp', {
          defaultValue:
            "The weather line, the forecast popover and the particle scene. The scene also follows your system's reduce motion setting.",
        })}
      >
        <Switch
          id="sw-enabled"
          checked={weather.enabled}
          onChange={(event) => void weather.toggleEnabled(event.target.checked)}
        />
      </Row>
      <Row
        label={t('settings.appearance.tab.weather.holidays', {
          defaultValue: 'Holiday decorations',
        })}
        htmlFor="sw-holidays"
        help={t('settings.appearance.tab.weather.holidaysHelp', {
          defaultValue:
            "Halloween, Thanksgiving, Christmas, New Year's and Lunar New Year in the sidebar around each, by your location's date.",
        })}
        more={t('settings.appearance.tab.weather.holidaysMore', {
          defaultValue: 'Christmas Day always snows.',
        })}
      >
        <Switch
          id="sw-holidays"
          checked={weather.holidays}
          onChange={(event) => void weather.toggleHolidays(event.target.checked)}
        />
      </Row>
      <Row
        label={t('settings.appearance.tab.weather.celsius', {
          defaultValue: 'Use °C instead of °F',
        })}
        htmlFor="sw-celsius"
        help={t('settings.appearance.tab.weather.celsiusHelp', {
          defaultValue:
            'Picked from the location: °F in the US, °C elsewhere. Flip it if you prefer the other.',
        })}
      >
        <Switch
          id="sw-celsius"
          checked={weather.celsius}
          onChange={(event) => void weather.toggleUnits(event.target.checked)}
        />
      </Row>
      {weather.household !== null ? (
        <Row
          label={t('settings.appearance.tab.weather.household', {
            defaultValue: 'Share with the household',
          })}
          htmlFor="sw-household"
          help={t('settings.appearance.tab.weather.householdHelp', {
            defaultValue:
              "Profiles that haven't set a town of their own (kids, a guest) see this weather and its holidays too.",
          })}
          more={t('settings.appearance.tab.weather.householdMore', {
            defaultValue:
              'Off, each profile sees only the town it sets for itself, for a server with people in other places.',
          })}
        >
          <Switch
            id="sw-household"
            checked={weather.household}
            onChange={(event) => void weather.toggleHousehold(event.target.checked)}
          />
        </Row>
      ) : null}
    </Card>
  );
}

// ── the look ──

/** the accent presets as swatches, one pick of eight. The select it was:
 *  same values, same key */
function AccentSwatches({
  value,
  custom,
  onPick,
}: {
  value: string;
  custom: string;
  onPick: (value: string) => void;
}) {
  const { t } = useTranslation();
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step =
      event.key === 'ArrowRight' || event.key === 'ArrowDown'
        ? 1
        : event.key === 'ArrowLeft' || event.key === 'ArrowUp'
          ? -1
          : 0;
    if (!step) return;
    event.preventDefault();
    const at = ACCENT_PRESETS.findIndex((o) => o.value === value);
    const next = ACCENT_PRESETS[(at + step + ACCENT_PRESETS.length) % ACCENT_PRESETS.length];
    onPick(next.value);
    event.currentTarget
      .querySelector<HTMLElement>(`[data-value="${CSS.escape(next.value)}"]`)
      ?.focus();
  };
  return (
    <div
      id="accent-preset"
      className={s.swatches}
      role="radiogroup"
      aria-label={t('settings.appearance.tab.look.accentColor', { defaultValue: 'Accent color' })}
      data-value={value}
      onKeyDown={onKeyDown}
    >
      {ACCENT_PRESETS.map((option) => {
        const on = option.value === value;
        const isCustom = option.value === 'custom';
        return (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={on}
            aria-label={option.label}
            title={option.label}
            tabIndex={on ? 0 : -1}
            data-value={option.value}
            className={isCustom ? s.swatchCustom : s.swatch}
            onClick={() => onPick(option.value)}
          >
            <span
              className={s.swatchDot}
              style={{ background: isCustom ? custom : option.value }}
            />
            {isCustom ? t('settings.appearance.tab.look.custom', { defaultValue: 'Custom' }) : null}
          </button>
        );
      })}
    </div>
  );
}

const THEME_GROUPS: readonly { id: 'core' | 'classics' | 'daylight' | 'vibes'; label: string }[] = [
  {
    id: 'core',
    get label() {
      return i18nT('settings.appearance.tab.theme.groupCore', { defaultValue: 'Core' });
    },
  },
  {
    id: 'classics',
    get label() {
      return i18nT('settings.appearance.tab.theme.groupClassics', { defaultValue: 'Classics' });
    },
  },
  {
    id: 'daylight',
    get label() {
      return i18nT('settings.appearance.tab.theme.groupDaylight', { defaultValue: 'Daylight' });
    },
  },
  {
    id: 'vibes',
    get label() {
      return i18nT('settings.appearance.tab.theme.groupVibes', { defaultValue: 'Retro & Wild' });
    },
  },
];

function ThemeSwatches({
  value,
  onPick,
}: {
  value: ThemePreference;
  onPick: (value: ThemePreference) => void;
}) {
  const { t } = useTranslation();
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step =
      event.key === 'ArrowRight' || event.key === 'ArrowDown'
        ? 1
        : event.key === 'ArrowLeft' || event.key === 'ArrowUp'
          ? -1
          : 0;
    if (!step) return;
    event.preventDefault();
    const at = THEME_OPTIONS.findIndex((o) => o.value === value);
    const next = THEME_OPTIONS[(at + step + THEME_OPTIONS.length) % THEME_OPTIONS.length];
    onPick(next.value);
    event.currentTarget
      .querySelector<HTMLElement>(`[data-value="${CSS.escape(next.value)}"]`)
      ?.focus();
  };
  return (
    <div
      id="profile-theme-picker"
      className={s.themeGroups}
      role="radiogroup"
      aria-label={t('settings.appearance.tab.theme.label', { defaultValue: 'Theme' })}
      data-value={value}
      onKeyDown={onKeyDown}
    >
      {THEME_GROUPS.map((group) => (
        <div key={group.id} className={s.themeGroup}>
          <span className={s.themeGroupLabel}>{group.label}</span>
          <div className={s.themeGrid}>
            {THEME_OPTIONS.filter((o) => o.group === group.id).map((option) => {
              const on = option.value === value;
              return (
                <button
                  key={option.value}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  title={option.hint}
                  tabIndex={on ? 0 : -1}
                  data-value={option.value}
                  data-theme-opt={option.value}
                  className={s.themeOpt}
                  onClick={() => onPick(option.value)}
                >
                  <span className={s.themeChip} data-chip={option.value} aria-hidden="true" />
                  <span>{option.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

function LookCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const { state } = useValues(store);
  const values = resolveAppearance(state.settings);
  const [theme, setTheme] = useThemePreference();
  const changed = (key: string) => useChanged(store, 'ui_appearance', key); // eslint-disable-line react-hooks/rules-of-hooks

  const pickTheme = (next: ThemePreference) => {
    void setTheme(next);
  };
  const pickPreset = (preset: string) => {
    window.applyAccentColor?.(preset === 'custom' ? values.custom : preset);
    store.set('ui_appearance', 'accent_preset', preset);
  };
  const pickCustom = (hex: string) => {
    window.applyAccentColor?.(hex);
    store.set('ui_appearance', 'accent_color', hex);
  };

  return (
    <Card
      title={t('settings.appearance.tab.look.title', { defaultValue: 'Look' })}
      hint={t('settings.appearance.tab.look.hint', {
        defaultValue: "Your profile's theme, the app's accent color, and the sidebar visualizer",
      })}
    >
      <Row
        field
        label={t('settings.appearance.tab.theme.label', { defaultValue: 'Theme' })}
        help={t('settings.appearance.tab.theme.help', {
          defaultValue:
            'Saved per profile and followed by the player too. System switches automatically with your device.',
        })}
      >
        <ThemeSwatches value={theme} onPick={pickTheme} />
      </Row>
      <Row
        field
        label={t('settings.appearance.tab.look.accentColor', { defaultValue: 'Accent color' })}
        changed={changed('accent_preset')}
        help={t('settings.appearance.tab.look.accentHelp', {
          defaultValue:
            'The color of what is picked, switched on and pressed, across the whole app. It changes as you pick.',
        })}
      >
        <AccentSwatches value={values.preset} custom={values.custom} onPick={pickPreset} />
      </Row>
      <Row
        sub
        id="custom-color-group"
        hidden={values.preset !== 'custom'}
        label={t('settings.appearance.tab.look.customColor', { defaultValue: 'Custom color' })}
        htmlFor="accent-custom-color"
        changed={changed('accent_color')}
        help={t('settings.appearance.tab.look.customHelp', {
          defaultValue: 'Any color you like: the app follows it as you move.',
        })}
      >
        <input
          type="color"
          id="accent-custom-color"
          className={s.colorPick}
          value={values.custom}
          onChange={(event) => pickCustom(event.target.value)}
        />
      </Row>
      <Row
        field
        label={t('settings.appearance.tab.visualizer.label', {
          defaultValue: 'Sidebar visualizer',
        })}
        htmlFor="sidebar-visualizer-type"
        changed={changed('sidebar_visualizer')}
        help={t('settings.appearance.tab.visualizer.help', {
          defaultValue: "An audio-reactive visualizer on the sidebar's edge while music plays.",
        })}
      >
        <Select
          id="sidebar-visualizer-type"
          value={values.visualizer}
          options={VISUALIZERS.map((o) => ({ ...o }))}
          // media-player.js hears the same change event and swaps the visualizer
          onChange={(event) => store.set('ui_appearance', 'sidebar_visualizer', event.target.value)}
        />
      </Row>
    </Card>
  );
}

function EffectsCard({ store, reread }: { store: SettingsStore; reread: () => void }) {
  const { t } = useTranslation();
  useValues(store);
  const flags = effectFlags();
  const max = flags.maxPerformance;
  const effect = (
    key: 'particles' | 'workerOrbs' | 'reduceEffects' | 'maxPerformance',
    setting: string,
    apply: ((enabled: boolean) => void) | undefined,
    enabled: boolean,
  ) => {
    apply?.(enabled);
    store.set('ui_appearance', setting, savedEffectValue(key));
    reread();
  };
  const locked = t('settings.appearance.tab.effects.locked', {
    defaultValue: 'Off while max performance is on. It comes back as it was.',
  });
  const device = (
    <Tag>
      <span
        title={t('settings.appearance.tab.effects.deviceTitle', {
          defaultValue: 'Kept by this browser; another device keeps its own',
        })}
      >
        {t('settings.appearance.tab.effects.deviceTag', { defaultValue: 'This device' })}
      </span>
    </Tag>
  );

  return (
    <Card
      title={t('settings.appearance.tab.effects.title', { defaultValue: 'Effects' })}
      hint={t('settings.appearance.tab.effects.hint', {
        defaultValue:
          'What moves and glows. The last two are kept per device, so a slow machine can go light on its own.',
      })}
    >
      <Row
        off={max}
        label={t('settings.appearance.tab.effects.particles', {
          defaultValue: 'Background particles',
        })}
        htmlFor="particles-enabled"
        help={
          max
            ? locked
            : t('settings.appearance.tab.effects.particlesHelp', {
                defaultValue:
                  'Animated particles behind each page. Off by default; they use the GPU.',
              })
        }
      >
        <Switch
          id="particles-enabled"
          checked={flags.particles}
          disabled={max}
          onChange={(event) =>
            effect(
              'particles',
              'particles_enabled',
              window.applyParticlesSetting,
              event.target.checked,
            )
          }
        />
      </Row>
      <Row
        off={max}
        label={t('settings.appearance.tab.effects.workerOrbs', { defaultValue: 'Worker orbs' })}
        htmlFor="worker-orbs-enabled"
        help={
          max
            ? locked
            : t('settings.appearance.tab.effects.workerOrbsHelp', {
                defaultValue:
                  'The Dashboard header buttons float as orbs; hover the header to open them. Desktop only.',
              })
        }
      >
        <Switch
          id="worker-orbs-enabled"
          checked={flags.workerOrbs}
          disabled={max}
          onChange={(event) =>
            effect(
              'workerOrbs',
              'worker_orbs_enabled',
              window.applyWorkerOrbsSetting,
              event.target.checked,
            )
          }
        />
      </Row>
      <Row
        off={max}
        label={
          <>
            {t('settings.appearance.tab.effects.reduce', {
              defaultValue: 'Reduce visual effects',
            })}{' '}
            {device}
          </>
        }
        htmlFor="reduce-effects-enabled"
        help={
          max
            ? locked
            : t('settings.appearance.tab.effects.reduceHelp', {
                defaultValue:
                  'Turns off backdrop blur and shadows, the GPU-heavy parts. Loading spinners keep moving. Good for low-end devices.',
              })
        }
      >
        <Switch
          id="reduce-effects-enabled"
          checked={flags.reduceEffects}
          disabled={max}
          onChange={(event) =>
            effect(
              'reduceEffects',
              'reduce_effects',
              window.applyReduceEffects,
              event.target.checked,
            )
          }
        />
      </Row>
      <Row
        label={
          <>
            {t('settings.appearance.tab.effects.max', { defaultValue: 'Max performance' })} {device}
          </>
        }
        htmlFor="max-performance-enabled"
        help={t('settings.appearance.tab.effects.maxHelp', {
          defaultValue:
            'For setups with no GPU, like Docker or remote desktop: orbs, particles, blur, shadows and every animation go, loading spinners included.',
        })}
        more={t('settings.appearance.tab.effects.maxMore', {
          defaultValue:
            'It overrides the three above while it is on, and they come back as they were when it goes off.',
        })}
      >
        <Switch
          id="max-performance-enabled"
          checked={max}
          onChange={(event) =>
            effect(
              'maxPerformance',
              'max_performance',
              window.applyMaxPerformance,
              event.target.checked,
            )
          }
        />
      </Row>
    </Card>
  );
}

/** what shows in the app (#1909). per profile, so it lives in the picker:
 *  this is a door to it */
function FeaturesCard() {
  const { t } = useTranslation();
  return (
    <Card
      title={t('settings.page.headings.showOnlyWhatYouUse', {
        defaultValue: 'Show only what you use',
      })}
      hint={t('settings.appearance.tab.showOnly.hint', {
        defaultValue:
          "Hide the parts of SoulSync you don't use, like podcasts, audiobooks or the video side. They keep working and come back with one switch. Each profile picks its own.",
      })}
      actions={
        <Btn small id="settings-open-feature-picker" onClick={() => window.openFeaturePicker?.()}>
          {t('settings.appearance.tab.showOnly.button', { defaultValue: 'Customize SoulSync' })}
        </Btn>
      }
    >
      {null}
    </Card>
  );
}

export function AppearancePage({ store, opened }: SettingsTabProps) {
  const state = useNav();
  const here = state.tab === TAB;
  // the effect switches live in window flags the appliers own: re-read after each
  const [, reread] = useReducer((n: number) => n + 1, 0);
  const weather = useWeather(opened);
  // an admin set what this profile shows and locked it: no door to the picker (#2164)
  const featuresLocked = useFeaturesLocked();

  return (
    <div data-stg-new={TAB} hidden={!here}>
      <ViewPanel tab={TAB} view="all" open={here}>
        <div className={s.cards}>
          {featuresLocked ? null : <FeaturesCard />}
          <LookCard store={store} />
          <LanguageCard />
          <EffectsCard store={store} reread={reread} />
          <WeatherCard weather={weather} />
          <VideoPagesCard />
        </div>
      </ViewPanel>
    </div>
  );
}

/** the Appearance tab: one page (settings-bic phase 5) */
export function AppearanceTab(props: SettingsTabProps) {
  if (props.part === 'page') return <AppearancePage {...props} />;
  return null;
}
