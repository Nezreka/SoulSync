/**
 * Settings > Devices > Set up a music app: a music app that speaks the
 * Subsonic or OpenSubsonic API (api/subsonic.py) plays straight from
 * SoulSync as one profile. Setting one up makes a paired device with its
 * own app password and API key, shown once (and in a QR); it is unpaired
 * from Paired devices like any other.
 *
 * Below it, how music apps are served: the format songs are converted to
 * when an app asks for less, how many convert at once (one past that waits
 * its turn, never gets the bigger file instead), and, per media server, whether files SoulSync
 * can't read are played through that server.
 */

import { useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { QrImage } from '@/platform/qr/qr-image';

import {
  Btn,
  Card,
  CopyValue,
  FieldLine,
  More,
  Note,
  Row,
  Select,
  StatusWords,
  Switch,
  TextField,
} from '../../ui';
import {
  type BridgeServer,
  getMusicApps,
  type MusicApps,
  type NewMusicApp,
  saveMusicAppSettings,
  setUpMusicApp,
} from './api';
import css from './devices.module.css';

const toast = (message: string, type = 'info') =>
  (window as Window & { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);

export const APP_HINTS: { apps: string; how: string }[] = [
  {
    apps: 'Symfonium, Amperfy, play:Sub, Substreamer, DSub, Tempo',
    get how() {
      return i18nT('settings.devices.apps.row.hintSubsonic', {
        defaultValue: 'Add a server of the Subsonic kind. Server, username and password from here.',
      });
    },
  },
  {
    apps: 'Feishin',
    get how() {
      return i18nT('settings.devices.apps.row.hintOpenSubsonic', {
        defaultValue: 'Add a server, pick OpenSubsonic, and use the server, username and password.',
      });
    },
  },
  {
    apps: 'Music Assistant',
    get how() {
      return i18nT('settings.devices.apps.row.hintMusicAssistant', {
        defaultValue: 'Add the Subsonic music provider with the server, username and password.',
      });
    },
  },
  {
    get apps() {
      return i18nT('settings.devices.apps.row.appApiKeyApps', {
        defaultValue: 'Apps that take an API key',
      });
    },
    get how() {
      return i18nT('settings.devices.apps.row.hintApiKeyApps', {
        defaultValue: 'Paste the API key and leave the username and password empty.',
      });
    },
  },
];

export function MusicAppsCard({ opened, onMade }: { opened: number; onMade: () => void }) {
  const { t } = useTranslation();
  const [info, setInfo] = useState<MusicApps | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [profile, setProfile] = useState<number | null>(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<NewMusicApp | null>(null);

  const load = useCallback(async () => {
    const r = await getMusicApps();
    if (!r.ok) {
      setError(r.message);
      return;
    }
    setError(null);
    setInfo(r.data);
    setProfile((p) => p ?? r.data.profiles[0]?.id ?? null);
  }, []);

  useEffect(() => {
    if (opened > 0) void load();
  }, [opened, load]);

  const setUp = async () => {
    if (profile == null) return;
    setBusy(true);
    const r = await setUpMusicApp(profile, name.trim());
    setBusy(false);
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    setMade(r.data);
    setName('');
    onMade();
  };

  return (
    <Card
      title={t('settings.devices.apps.card.title', { defaultValue: 'Set up a music app' })}
      hint={t('settings.devices.apps.card.hint', {
        defaultValue:
          "Listen in a music app that speaks the Subsonic or OpenSubsonic API. It plays one profile's music, can only play, and gets its own password. Unpair it under Paired devices and it stops.",
      })}
    >
      <div className={css.pad}>
        {error ? <Note>{error}</Note> : null}
        {!info && !error ? (
          <StatusWords tone="busy">
            {t('settings.devices.apps.card.loading', { defaultValue: 'Loading…' })}
          </StatusWords>
        ) : null}
        {info && !made ? (
          info.profiles.length ? (
            <>
              <Row
                label={t('settings.devices.apps.form.profileLabel', {
                  defaultValue: 'Whose music',
                })}
                htmlFor="music-app-profile"
                help={t('settings.devices.apps.form.profileHelp', {
                  defaultValue: 'Only profiles with Use music apps are here.',
                })}
              >
                <Select
                  id="music-app-profile"
                  value={profile ?? ''}
                  onChange={(e) => setProfile(Number(e.target.value))}
                  options={info.profiles.map((p) => ({ value: String(p.id), label: p.name }))}
                />
              </Row>
              <Row
                field
                label={t('settings.devices.apps.form.nameLabel', { defaultValue: 'Name' })}
                htmlFor="music-app-name"
                help={t('settings.devices.apps.form.nameHelp', {
                  defaultValue: 'So you can tell it apart later.',
                })}
              >
                <TextField
                  id="music-app-name"
                  value={name}
                  placeholder={t('settings.devices.apps.form.namePlaceholder', {
                    defaultValue: 'Phone, car, kitchen speaker',
                  })}
                  maxLength={80}
                  onChange={(e) => setName(e.target.value)}
                />
              </Row>
              <FieldLine>
                <Btn
                  kind="primary"
                  id="music-app-set-up"
                  busy={busy}
                  disabled={profile == null}
                  onClick={() => void setUp()}
                >
                  {t('settings.devices.apps.form.setUp', { defaultValue: 'Set it up' })}
                </Btn>
              </FieldLine>
            </>
          ) : (
            <Note info>
              {t('settings.devices.apps.empty.noProfiles', {
                defaultValue:
                  'No profile may use music apps yet. Turn on Use music apps for a profile in People.',
              })}
            </Note>
          )
        ) : null}
        {made ? <ShownApp app={made} onDone={() => setMade(null)} /> : null}
      </div>
      {info ? (
        <More
          label={t('settings.devices.apps.card.moreLabel', {
            defaultValue: 'How music apps are served',
          })}
          names={t('settings.devices.apps.card.moreNames', {
            defaultValue: 'converting, media servers, Daily Mixes, on the fly',
          })}
        >
          <Serving info={info} onSaved={() => void load()} />
        </More>
      ) : null}
    </Card>
  );
}

export function ShownApp({ app, onDone }: { app: NewMusicApp; onDone: () => void }) {
  const { t } = useTranslation();
  return (
    <div
      role="region"
      aria-label={t('settings.devices.apps.row.signInAria', {
        defaultValue: 'Music app sign-in',
      })}
    >
      <div className={css.shown}>
        <div className={css.stack}>
          <Note>
            {t('settings.devices.apps.note.copyOnce', {
              defaultValue: 'Copy these now. The password and API key are shown this once.',
            })}
          </Note>
          <CopyValue
            label={t('settings.devices.apps.row.server', { defaultValue: 'Server' })}
            value={app.server}
          />
          <CopyValue
            label={t('settings.devices.apps.row.username', { defaultValue: 'Username' })}
            value={app.username}
          />
          <CopyValue
            id="music-app-password"
            label={t('settings.devices.apps.row.password', { defaultValue: 'Password' })}
            value={app.password}
          />
          <CopyValue
            label={t('settings.devices.apps.row.apiKey', { defaultValue: 'API key' })}
            value={app.api_key}
          />
        </div>
        <QrImage
          className={css.qr}
          text={app.qr_text}
          label={t('settings.devices.apps.row.qrLabel', {
            defaultValue: 'Music app sign-in QR code',
          })}
        />
      </div>
      {app.addresses.length > 1 ? (
        <p className={css.guide}>
          {t('settings.devices.apps.row.otherAddresses', {
            defaultValue:
              'Other addresses for this server: {{addresses}}. At home the local one is faster.',
            addresses: app.addresses.map((a) => a.url).join(', '),
          })}
        </p>
      ) : null}
      <ul
        className={css.guide}
        aria-label={t('settings.devices.apps.row.addAria', { defaultValue: 'How to add it' })}
      >
        {APP_HINTS.map((h) => (
          <li key={h.apps}>
            <strong>{h.apps}:</strong> {h.how}
          </li>
        ))}
      </ul>
      <FieldLine>
        <Btn onClick={onDone}>{t('settings.devices.apps.form.done', { defaultValue: 'Done' })}</Btn>
      </FieldLine>
    </div>
  );
}

/** 1 to 8, then a few bigger steps, always with the saved one */
function slotChoices(info: MusicApps): number[] {
  const [low, high] = info.slots_range;
  const picks = new Set([1, 2, 3, 4, 5, 6, 8, 12, 16, info.transcode_slots]);
  return [...picks].filter((n) => n >= low && n <= high).sort((a, b) => a - b);
}

function Serving({ info, onSaved }: { info: MusicApps; onSaved: () => void }) {
  const { t } = useTranslation();
  const save = async (body: Parameters<typeof saveMusicAppSettings>[0]) => {
    const r = await saveMusicAppSettings(body);
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    // read the card back from the server rather than trusting the reply's shape
    onSaved();
  };
  const servers = info.bridge.filter((b: BridgeServer) => b.active || b.on);
  const dayChoices = [1, 3, 7, 14, 30].map((n) => ({
    value: String(n),
    label: t('settings.devices.apps.settings.ttlDays', {
      count: n,
      defaultValue_one: '{{count}} day',
      defaultValue_other: '{{count}} days',
    }),
  }));
  return (
    <div className={css.pad}>
      <Row
        label={t('settings.devices.apps.settings.convertLabel', { defaultValue: 'Convert to' })}
        htmlFor="music-app-format"
        help={t('settings.devices.apps.settings.convertHelp', {
          defaultValue:
            'When an app asks for a lower bitrate, songs are converted to this on the fly.',
        })}
        warn={
          info.ffmpeg
            ? undefined
            : t('settings.devices.apps.settings.convertWarn', {
                defaultValue: "ffmpeg isn't installed, so songs always go out as they are.",
              })
        }
      >
        <Select
          id="music-app-format"
          value={info.transcode_format}
          onChange={(e) => void save({ transcode_format: e.target.value })}
          options={info.formats.map((f) => ({
            value: f,
            label:
              f === 'opus'
                ? 'Opus'
                : f === 'aac'
                  ? t('settings.devices.apps.settings.formatAac', {
                      defaultValue: 'AAC (best for iPhone apps)',
                    })
                  : 'MP3',
          }))}
        />
      </Row>
      <Row
        label={t('settings.devices.apps.settings.slotsLabel', {
          defaultValue: 'Songs converted at once',
        })}
        htmlFor="music-app-slots"
        help={t('settings.devices.apps.settings.slotsHelp', {
          defaultValue:
            'A song past this waits up to 20 seconds for its turn, then the app is told to try again. It never gets the bigger file instead. More uses more CPU.',
        })}
      >
        <Select
          id="music-app-slots"
          value={String(info.transcode_slots)}
          onChange={(e) => void save({ transcode_slots: Number(e.target.value) })}
          options={slotChoices(info).map((n) => ({ value: String(n), label: String(n) }))}
        />
      </Row>
      {servers.map((b) => (
        <Row
          key={b.id}
          label={t('settings.devices.apps.settings.bridgeLabel', {
            defaultValue: "Stream files SoulSync can't read through {{server}}",
            server: b.name,
          })}
          htmlFor={`music-app-bridge-${b.id}`}
          help={t('settings.devices.apps.settings.bridgeHelp', {
            defaultValue:
              "Off: songs whose files SoulSync can't open say so. On: SoulSync plays them from {{server}}, music only, and still records every play. A folder override in Settings > Library is the better fix when you can.",
            server: b.name,
          })}
        >
          <Switch
            id={`music-app-bridge-${b.id}`}
            checked={b.on}
            onChange={(e) => void save({ bridge: { [b.id]: e.target.checked } })}
          />
        </Row>
      ))}
      <Row
        label={t('settings.devices.apps.settings.dailyMixesLabel', {
          defaultValue: 'Show Daily Mixes as playlists',
        })}
        htmlFor="music-app-daily-mixes"
        help={t('settings.devices.apps.settings.dailyMixesHelp', {
          defaultValue:
            "Each profile's Daily Mixes from Discover show in its music apps as read-only playlists. Turn this off if you sync them to your media server instead, so they don't show twice.",
        })}
        more={t('settings.devices.apps.settings.dailyMixesMore', {
          defaultValue:
            'More Discover lists, like On Repeat, your blends, the mood mixes and Because You Listen To, come to your apps from Playlists, Add playlist, SoulSync Discovery. They renew every day.',
        })}
      >
        <Switch
          id="music-app-daily-mixes"
          checked={info.show_daily_mixes !== false}
          onChange={(e) => void save({ show_daily_mixes: e.target.checked })}
        />
      </Row>
      <Row
        label={t('settings.devices.apps.settings.otfLabel', {
          defaultValue: 'Show unowned songs and stream on the fly',
        })}
        htmlFor="music-app-otf-enabled"
        help={t('settings.devices.apps.settings.otfHelp', {
          defaultValue:
            'Show songs from mirrored or discover playlists and search results even when not in your library yet, downloading a temporary copy when played.',
        })}
      >
        <Switch
          id="music-app-otf-enabled"
          checked={Boolean(info.on_the_fly_enabled)}
          onChange={(e) => void save({ on_the_fly_enabled: e.target.checked })}
        />
      </Row>
      {info.on_the_fly_enabled ? (
        <>
          <Row
            label={t('settings.devices.apps.settings.ttlLabel', {
              defaultValue: 'Keep temporary files for',
            })}
            htmlFor="music-app-otf-ttl"
            help={t('settings.devices.apps.settings.ttlHelp', {
              defaultValue:
                'Temporary on-the-fly files are cleaned up after this many days unless replayed, starred, or added to a playlist.',
            })}
          >
            <Select
              id="music-app-otf-ttl"
              value={String(info.on_the_fly_ttl_days ?? 7)}
              onChange={(e) => void save({ on_the_fly_ttl_days: Number(e.target.value) })}
              options={dayChoices}
            />
          </Row>
          <Row
            label={t('settings.devices.apps.settings.missingTracksLabel', {
              defaultValue: 'Show missing album tracks',
            })}
            htmlFor="music-app-otf-missing-tracks"
            help={t('settings.devices.apps.settings.missingTracksHelp', {
              defaultValue:
                "An album's tracks you don't have show in it too, and stream on the fly like any unowned song. Off, an album shows only what you have.",
            })}
          >
            <Switch
              id="music-app-otf-missing-tracks"
              checked={info.show_missing_album_tracks === true}
              onChange={(e) => void save({ show_missing_album_tracks: e.target.checked })}
            />
          </Row>
          <Row
            label={t('settings.devices.apps.settings.catalogueLabel', {
              defaultValue: "Show artists and albums you don't have",
            })}
            htmlFor="music-app-otf-catalogue"
            help={t('settings.devices.apps.settings.catalogueHelp', {
              defaultValue:
                "Search lists artists and albums from Deezer too, an artist's page lists every release with their top songs, and an album you don't have plays on the fly. Opening one never downloads anything or changes your Watchlist.",
            })}
          >
            <Switch
              id="music-app-otf-catalogue"
              checked={info.show_unowned_catalogue === true}
              onChange={(e) => void save({ show_unowned_catalogue: e.target.checked })}
            />
          </Row>
          <Row
            label={t('settings.devices.apps.settings.promoteLabel', {
              defaultValue: 'Promote appreciated songs to wishlist',
            })}
            htmlFor="music-app-otf-promote"
            help={t('settings.devices.apps.settings.promoteHelp', {
              defaultValue:
                'When you replay, star, or add an on-the-fly song to a playlist, add it to the wishlist so your main download source grabs a permanent high-quality copy.',
            })}
          >
            <Switch
              id="music-app-otf-promote"
              checked={info.on_the_fly_promote_wishlist !== false}
              onChange={(e) => void save({ on_the_fly_promote_wishlist: e.target.checked })}
            />
          </Row>
        </>
      ) : null}
    </div>
  );
}
