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
    how: 'Add a server of the Subsonic kind. Server, username and password from here.',
  },
  {
    apps: 'Feishin',
    how: 'Add a server, pick OpenSubsonic, and use the server, username and password.',
  },
  {
    apps: 'Music Assistant',
    how: 'Add the Subsonic music provider with the server, username and password.',
  },
  {
    apps: 'Apps that take an API key',
    how: 'Paste the API key and leave the username and password empty.',
  },
];

export function MusicAppsCard({ opened, onMade }: { opened: number; onMade: () => void }) {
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
      title="Set up a music app"
      hint="Listen in a music app that speaks the Subsonic or OpenSubsonic API. It plays one profile's music, can only play, and gets its own password. Unpair it under Paired devices and it stops."
    >
      <div className={css.pad}>
        {error ? <Note>{error}</Note> : null}
        {!info && !error ? <StatusWords tone="busy">Loading…</StatusWords> : null}
        {info && !made ? (
          info.profiles.length ? (
            <>
              <Row
                label="Whose music"
                htmlFor="music-app-profile"
                help="Only profiles with Use music apps are here."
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
                label="Name"
                htmlFor="music-app-name"
                help="So you can tell it apart later."
              >
                <TextField
                  id="music-app-name"
                  value={name}
                  placeholder="Phone, car, kitchen speaker"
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
                  Set it up
                </Btn>
              </FieldLine>
            </>
          ) : (
            <Note info>
              No profile may use music apps yet. Turn on Use music apps for a profile in People.
            </Note>
          )
        ) : null}
        {made ? <ShownApp app={made} onDone={() => setMade(null)} /> : null}
      </div>
      {info ? (
        <More
          label="How music apps are served"
          names="converting, media servers, Daily Mixes, on the fly"
        >
          <Serving info={info} onSaved={() => void load()} />
        </More>
      ) : null}
    </Card>
  );
}

export function ShownApp({ app, onDone }: { app: NewMusicApp; onDone: () => void }) {
  return (
    <div role="region" aria-label="Music app sign-in">
      <div className={css.shown}>
        <div className={css.stack}>
          <Note>Copy these now. The password and API key are shown this once.</Note>
          <CopyValue label="Server" value={app.server} />
          <CopyValue label="Username" value={app.username} />
          <CopyValue id="music-app-password" label="Password" value={app.password} />
          <CopyValue label="API key" value={app.api_key} />
        </div>
        <QrImage className={css.qr} text={app.qr_text} label="Music app sign-in QR code" />
      </div>
      {app.addresses.length > 1 ? (
        <p className={css.guide}>
          Other addresses for this server: {app.addresses.map((a) => a.url).join(', ')}. At home the
          local one is faster.
        </p>
      ) : null}
      <ul className={css.guide} aria-label="How to add it">
        {APP_HINTS.map((h) => (
          <li key={h.apps}>
            <strong>{h.apps}:</strong> {h.how}
          </li>
        ))}
      </ul>
      <FieldLine>
        <Btn onClick={onDone}>Done</Btn>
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
  return (
    <div className={css.pad}>
      <Row
        label="Convert to"
        htmlFor="music-app-format"
        help="When an app asks for a lower bitrate, songs are converted to this on the fly."
        warn={
          info.ffmpeg ? undefined : "ffmpeg isn't installed, so songs always go out as they are."
        }
      >
        <Select
          id="music-app-format"
          value={info.transcode_format}
          onChange={(e) => void save({ transcode_format: e.target.value })}
          options={info.formats.map((f) => ({
            value: f,
            label: f === 'opus' ? 'Opus' : f === 'aac' ? 'AAC (best for iPhone apps)' : 'MP3',
          }))}
        />
      </Row>
      <Row
        label="Songs converted at once"
        htmlFor="music-app-slots"
        help="A song past this waits up to 20 seconds for its turn, then the app is told to try again. It never gets the bigger file instead. More uses more CPU."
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
          label={`Stream files SoulSync can't read through ${b.name}`}
          htmlFor={`music-app-bridge-${b.id}`}
          help={`Off: songs whose files SoulSync can't open say so. On: SoulSync plays them from ${b.name}, music only, and still records every play. A folder override in Settings > Library is the better fix when you can.`}
        >
          <Switch
            id={`music-app-bridge-${b.id}`}
            checked={b.on}
            onChange={(e) => void save({ bridge: { [b.id]: e.target.checked } })}
          />
        </Row>
      ))}
      <Row
        label="Show Daily Mixes as playlists"
        htmlFor="music-app-daily-mixes"
        help="Each profile's Daily Mixes from Discover show in its music apps as read-only playlists. Turn this off if you sync them to your media server instead, so they don't show twice."
        more="More Discover lists, like On Repeat, your blends, the mood mixes and Because You Listen To, come to your apps from Playlists, Add playlist, SoulSync Discovery. They renew every day."
      >
        <Switch
          id="music-app-daily-mixes"
          checked={info.show_daily_mixes !== false}
          onChange={(e) => void save({ show_daily_mixes: e.target.checked })}
        />
      </Row>
      <Row
        label="Show unowned songs and stream on the fly"
        htmlFor="music-app-otf-enabled"
        help="Show songs from mirrored or discover playlists and search results even when not in your library yet, downloading a temporary copy when played."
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
            label="Keep temporary files for"
            htmlFor="music-app-otf-ttl"
            help="Temporary on-the-fly files are cleaned up after this many days unless replayed, starred, or added to a playlist."
          >
            <Select
              id="music-app-otf-ttl"
              value={String(info.on_the_fly_ttl_days ?? 7)}
              onChange={(e) => void save({ on_the_fly_ttl_days: Number(e.target.value) })}
              options={[
                { value: '1', label: '1 day' },
                { value: '3', label: '3 days' },
                { value: '7', label: '7 days' },
                { value: '14', label: '14 days' },
                { value: '30', label: '30 days' },
              ]}
            />
          </Row>
          <Row
            label="Show missing album tracks"
            htmlFor="music-app-otf-missing-tracks"
            help="An album's tracks you don't have show in it too, and stream on the fly like any unowned song. Off, an album shows only what you have."
          >
            <Switch
              id="music-app-otf-missing-tracks"
              checked={info.show_missing_album_tracks === true}
              onChange={(e) => void save({ show_missing_album_tracks: e.target.checked })}
            />
          </Row>
          <Row
            label="Show artists and albums you don't have"
            htmlFor="music-app-otf-catalogue"
            help="Search lists artists and albums from Deezer too, an artist's page lists every release with their top songs, and an album you don't have plays on the fly. Opening one never downloads anything or changes your Watchlist."
          >
            <Switch
              id="music-app-otf-catalogue"
              checked={info.show_unowned_catalogue === true}
              onChange={(e) => void save({ show_unowned_catalogue: e.target.checked })}
            />
          </Row>
          <Row
            label="Promote appreciated songs to wishlist"
            htmlFor="music-app-otf-promote"
            help="When you replay, star, or add an on-the-fly song to a playlist, add it to the wishlist so your main download source grabs a permanent high-quality copy."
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
