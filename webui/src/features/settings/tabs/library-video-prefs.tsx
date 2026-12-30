/**
 * What was Library > Video Preferences (settings-bic phase 4, DESIGN 3.3):
 * Autoplay trailers and the where-to-watch region are what pages show, so
 * Appearance draws them (VideoPagesCard, video-prefs.ts); which title the
 * library shows is Library > Naming's (VideoTitlesCard, #2407); Monitor Specials is
 * an acquisition rule, so Downloads > Behaviour, Video draws it
 * (MonitorSpecialsRow, a key of the video downloads config, posted alone so
 * nothing else there is written back). Each saves when changed, as before.
 */

import { t as i18nT, useTranslation } from '@/i18n';

import { Card, Row, Select, Switch } from '../ui';
import s from '../ui/settings.module.css';
import { DOWNLOADS_URL, useVideoDownloads, videoDownloads } from './video-downloads';
import { useVideoPrefs, videoPrefs } from './video-prefs';
import { postSettings } from './video-save';

export const REGIONS: Array<[string, string]> = [
  ['US', 'United States'],
  ['GB', 'United Kingdom'],
  ['CA', 'Canada'],
  ['AU', 'Australia'],
  ['IE', 'Ireland'],
  ['NZ', 'New Zealand'],
  ['DE', 'Germany'],
  ['FR', 'France'],
  ['ES', 'Spain'],
  ['IT', 'Italy'],
  ['NL', 'Netherlands'],
  ['SE', 'Sweden'],
  ['NO', 'Norway'],
  ['DK', 'Denmark'],
  ['BR', 'Brazil'],
  ['MX', 'Mexico'],
  ['IN', 'India'],
  ['JP', 'Japan'],
  ['KR', 'South Korea'],
];

/** the region names as the current language shows them */
const REGION_LABELS: Record<string, string> = {
  get US() {
    return i18nT('settings.common.libraryVideoPrefs.regionUS', { defaultValue: 'United States' });
  },
  get GB() {
    return i18nT('settings.common.libraryVideoPrefs.regionGB', { defaultValue: 'United Kingdom' });
  },
  get CA() {
    return i18nT('settings.common.libraryVideoPrefs.regionCA', { defaultValue: 'Canada' });
  },
  get AU() {
    return i18nT('settings.common.libraryVideoPrefs.regionAU', { defaultValue: 'Australia' });
  },
  get IE() {
    return i18nT('settings.common.libraryVideoPrefs.regionIE', { defaultValue: 'Ireland' });
  },
  get NZ() {
    return i18nT('settings.common.libraryVideoPrefs.regionNZ', { defaultValue: 'New Zealand' });
  },
  get DE() {
    return i18nT('settings.common.libraryVideoPrefs.regionDE', { defaultValue: 'Germany' });
  },
  get FR() {
    return i18nT('settings.common.libraryVideoPrefs.regionFR', { defaultValue: 'France' });
  },
  get ES() {
    return i18nT('settings.common.libraryVideoPrefs.regionES', { defaultValue: 'Spain' });
  },
  get IT() {
    return i18nT('settings.common.libraryVideoPrefs.regionIT', { defaultValue: 'Italy' });
  },
  get NL() {
    return i18nT('settings.common.libraryVideoPrefs.regionNL', { defaultValue: 'Netherlands' });
  },
  get SE() {
    return i18nT('settings.common.libraryVideoPrefs.regionSE', { defaultValue: 'Sweden' });
  },
  get NO() {
    return i18nT('settings.common.libraryVideoPrefs.regionNO', { defaultValue: 'Norway' });
  },
  get DK() {
    return i18nT('settings.common.libraryVideoPrefs.regionDK', { defaultValue: 'Denmark' });
  },
  get BR() {
    return i18nT('settings.common.libraryVideoPrefs.regionBR', { defaultValue: 'Brazil' });
  },
  get MX() {
    return i18nT('settings.common.libraryVideoPrefs.regionMX', { defaultValue: 'Mexico' });
  },
  get IN() {
    return i18nT('settings.common.libraryVideoPrefs.regionIN', { defaultValue: 'India' });
  },
  get JP() {
    return i18nT('settings.common.libraryVideoPrefs.regionJP', { defaultValue: 'Japan' });
  },
  get KR() {
    return i18nT('settings.common.libraryVideoPrefs.regionKR', { defaultValue: 'South Korea' });
  },
};

const regionLabel = (code: string, fallback: string) => REGION_LABELS[code] ?? fallback;

const toast = (message: string, type: string) => window.showToast?.(message, type);

/** saveMonitorSpecials: the one key, alone. the switch goes back when the
 *  server doesn't take it (#2847) */
async function saveSpecials(on: boolean) {
  videoDownloads.edit({ monitor_specials: on });
  const error = await postSettings(DOWNLOADS_URL, { monitor_specials: on });
  if (error === null) {
    videoDownloads.accepted({ monitor_specials: on });
    toast(
      on
        ? i18nT('settings.common.libraryVideoPrefs.specialsMonitored', {
            defaultValue: 'Specials monitored',
          })
        : i18nT('settings.common.libraryVideoPrefs.specialsUnmonitored', {
            defaultValue: 'Specials unmonitored',
          }),
      'success',
    );
  } else {
    videoDownloads.edit({ monitor_specials: !on });
    toast(
      i18nT('settings.common.libraryVideoPrefs.specialsSaveFailed', {
        defaultValue: "Couldn't save Monitor Specials: {{error}}",
        error,
      }),
      'error',
    );
  }
}

/** Appearance, video side: what the movie and show pages show */
export function VideoPagesCard() {
  const { t } = useTranslation();
  const { autoplay, region } = useVideoPrefs();
  return (
    <div data-ui="" data-video-only="" className={s.stack}>
      <Card
        title={t('settings.common.libraryVideoPrefs.pagesTitle', { defaultValue: 'Video pages' })}
        hint={t('settings.common.libraryVideoPrefs.pagesHint', {
          defaultValue: 'What the movie and show pages show. Saves at once.',
        })}
      >
        <Row
          label={t('settings.common.libraryVideoPrefs.autoplayLabel', {
            defaultValue: 'Autoplay trailers in the billboard',
          })}
          htmlFor="video-billboard-autoplay"
          help={t('settings.common.libraryVideoPrefs.autoplayHelp', {
            defaultValue:
              'Plays a muted trailer behind the hero after a moment (uses more bandwidth).',
          })}
        >
          <Switch
            id="video-billboard-autoplay"
            data-video-pref="billboard_autoplay"
            checked={autoplay}
            onChange={(event) => void videoPrefs.change({ autoplay: event.target.checked })}
          />
        </Row>
        <Row
          field
          label={t('settings.common.libraryVideoPrefs.regionLabel', {
            defaultValue: 'Where-to-watch region',
          })}
          htmlFor="video-watch-region"
          help={t('settings.common.libraryVideoPrefs.regionHelp', {
            defaultValue: 'The country whose streaming services a title lists.',
          })}
        >
          <Select
            id="video-watch-region"
            data-video-pref="watch_region"
            value={region}
            onChange={(event) => void videoPrefs.change({ region: event.target.value })}
            options={REGIONS.map(([value, label]) => ({
              value,
              label: regionLabel(value, label),
            }))}
          />
        </Row>
      </Card>
    </div>
  );
}

/** Library > Naming, Movies and TV: which title the library shows (#2367).
 *  it was on Appearance's video pages card, seen only on the video side, so
 *  from the music side the setting looked missing (#2405); naming is where
 *  people look for it (#2407), and the Library tab is the same on both
 *  sides. only what you see changes, files keep their names */
export function VideoTitlesCard() {
  const { t } = useTranslation();
  const { libraryTitle } = useVideoPrefs();
  return (
    <Card
      title={t('settings.common.libraryVideoPrefs.titlesTitle', {
        defaultValue: 'Titles in your library',
      })}
      hint={t('settings.common.libraryVideoPrefs.titlesHint', {
        defaultValue:
          "Only what you see. File names and searches keep your server's title. Saves at once.",
      })}
    >
      <Row
        field
        label={t('settings.common.libraryVideoPrefs.titlesShownAs', {
          defaultValue: 'Titles shown as',
        })}
        htmlFor="video-library-title"
        help={t('settings.common.libraryVideoPrefs.titlesHelp', {
          defaultValue: 'The name movies and shows go by in your library and the player.',
        })}
        more={t('settings.common.libraryVideoPrefs.titlesMore', {
          defaultValue:
            "How to Train Your Dragon is “Dragons” in France. The names come from TMDB and fill in over a few minutes; a title without one keeps your server's name. Searches always use your server's title, plus the countries picked under Downloads.",
        })}
      >
        <Select
          id="video-library-title"
          data-video-pref="library_title"
          value={libraryTitle ?? ''}
          disabled={libraryTitle == null}
          onChange={(event) => void videoPrefs.change({ libraryTitle: event.target.value })}
          options={[
            {
              value: '',
              label: t('settings.common.libraryVideoPrefs.titleServer', {
                defaultValue: 'Your server’s title',
              }),
            },
            {
              value: 'original',
              label: t('settings.common.libraryVideoPrefs.titleOriginal', {
                defaultValue: 'Original title',
              }),
            },
            ...REGIONS.map(([value, label]) => ({
              value,
              label: t('settings.common.libraryVideoPrefs.titleInCountry', {
                defaultValue: 'The title in {{country}}',
                country: regionLabel(value, label),
              }),
            })),
          ]}
        />
      </Row>
    </Card>
  );
}

/** Downloads > Behaviour, Video: specials (season 0) hunted or not
 *  (monitor_specials in the video db; VideoDatabase._apply_specials_policy) */
export function MonitorSpecialsRow() {
  const { t } = useTranslation();
  const { config } = useVideoDownloads();
  return (
    <Row
      label={t('settings.common.libraryVideoPrefs.monitorSpecialsLabel', {
        defaultValue: 'Monitor Specials (season 0)',
      })}
      htmlFor="video-monitor-specials"
      help={t('settings.common.libraryVideoPrefs.monitorSpecialsHelp', {
        defaultValue:
          "Off: every show's Specials season is unmonitored, so its episodes are never searched or added to the wishlist.",
      })}
      more={t('settings.common.libraryVideoPrefs.monitorSpecialsMore', {
        defaultValue:
          "A show that is nothing but specials keeps them, and a Specials season you switch on by hand on a show's page stays on. Turning this back on monitors the ones it switched off.",
      })}
    >
      <Switch
        id="video-monitor-specials"
        checked={config ? config.monitor_specials !== false : true}
        onChange={(event) => void saveSpecials(event.target.checked)}
      />
    </Row>
  );
}
