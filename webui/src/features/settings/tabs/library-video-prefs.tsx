/**
 * What was Library > Video Preferences (settings-bic phase 4, DESIGN 3.3):
 * Autoplay trailers and the where-to-watch region are what pages show, so
 * Appearance draws them (VideoPagesCard, video-prefs.ts); which title the
 * library shows is Library > Naming's (VideoTitlesCard, #2407); Monitor Specials is
 * an acquisition rule, so Downloads > Behaviour, Video draws it
 * (MonitorSpecialsRow, a key of the video downloads config, posted alone so
 * nothing else there is written back). Each saves when changed, as before.
 */

import { Card, Row, Select, Switch } from '../ui';
import s from '../ui/settings.module.css';
import { DOWNLOADS_URL, responseError, useVideoDownloads, videoDownloads } from './video-downloads';
import { useVideoPrefs, videoPrefs } from './video-prefs';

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

const toast = (message: string, type: string) => window.showToast?.(message, type);

/** saveMonitorSpecials: the one key, alone */
async function saveSpecials(on: boolean) {
  const before = videoDownloads.get().config;
  const hadBefore =
    before != null && Object.prototype.hasOwnProperty.call(before, 'monitor_specials');
  const prevValue = before?.monitor_specials;
  videoDownloads.edit({ monitor_specials: on });
  try {
    const r = await fetch(DOWNLOADS_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ monitor_specials: on }),
    });
    if (!r.ok) throw new Error(await responseError(r, 'Could not save Monitor Specials'));
    videoDownloads.recordSaved({ monitor_specials: on });
    toast(on ? 'Specials monitored' : 'Specials unmonitored', 'success');
  } catch (err) {
    if (videoDownloads.get().config)
      videoDownloads.edit({ monitor_specials: hadBefore ? prevValue : undefined });
    toast(
      err instanceof Error && err.message ? err.message : 'Could not save Monitor Specials',
      'error',
    );
  }
}

/** Appearance, video side: what the movie and show pages show */
export function VideoPagesCard() {
  const { autoplay, region } = useVideoPrefs();
  return (
    <div data-ui="" data-video-only="" className={s.stack}>
      <Card title="Video pages" hint="What the movie and show pages show. Saves at once.">
        <Row
          label="Autoplay trailers in the billboard"
          htmlFor="video-billboard-autoplay"
          help="Plays a muted trailer behind the hero after a moment (uses more bandwidth)."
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
          label="Where-to-watch region"
          htmlFor="video-watch-region"
          help="The country whose streaming services a title lists."
        >
          <Select
            id="video-watch-region"
            data-video-pref="watch_region"
            value={region}
            onChange={(event) => void videoPrefs.change({ region: event.target.value })}
            options={REGIONS.map(([value, label]) => ({ value, label }))}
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
  const { libraryTitle } = useVideoPrefs();
  return (
    <Card
      title="Titles in your library"
      hint="Only what you see. File names and searches keep your server's title. Saves at once."
    >
      <Row
        field
        label="Titles shown as"
        htmlFor="video-library-title"
        help="The name movies and shows go by in your library and the player."
        more="How to Train Your Dragon is “Dragons” in France. The names come from TMDB and fill in over a few minutes; a title without one keeps your server's name. Searches always use your server's title, plus the countries picked under Downloads."
      >
        <Select
          id="video-library-title"
          data-video-pref="library_title"
          value={libraryTitle ?? ''}
          disabled={libraryTitle == null}
          onChange={(event) => void videoPrefs.change({ libraryTitle: event.target.value })}
          options={[
            { value: '', label: 'Your server’s title' },
            { value: 'original', label: 'Original title' },
            ...REGIONS.map(([value, label]) => ({ value, label: `The title in ${label}` })),
          ]}
        />
      </Row>
    </Card>
  );
}

/** Downloads > Behaviour, Video: specials (season 0) hunted or not
 *  (monitor_specials in the video db; VideoDatabase._apply_specials_policy) */
export function MonitorSpecialsRow() {
  const { config } = useVideoDownloads();
  return (
    <Row
      label="Monitor Specials (season 0)"
      htmlFor="video-monitor-specials"
      help="Off: every show's Specials season is unmonitored, so its episodes are never searched or added to the wishlist."
      more="A show that is nothing but specials keeps them, and a Specials season you switch on by hand on a show's page stays on. Turning this back on monitors the ones it switched off."
    >
      <Switch
        id="video-monitor-specials"
        checked={config ? config.monitor_specials !== false : true}
        onChange={(event) => void saveSpecials(event.target.checked)}
      />
    </Row>
  );
}
