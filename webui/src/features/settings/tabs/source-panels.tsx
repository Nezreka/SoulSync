/**
 * The source panels shown in a source's side sheet (Downloads > Sources),
 * built on the settings parts (ui/): connection fields first, label over a
 * full-width field; tuning as rows, the control on the right; the rare ones
 * behind "More options". The sheet's foot has the one Test; a panel keeps its
 * own button only where it shows more than pass or fail (an account, a list).
 *
 * A panel is parked, hidden, in #source-config-home until its row opens it,
 * and portals itself into the sheet body while it is the open one. Every
 * control keeps its id, its key and when it saves.
 */

import type React from 'react';

import { type ReactNode, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsTabProps } from '../host';

import { type SettingsStore } from '../settings-store';
import {
  ActionRow,
  Btn,
  FieldLine,
  Item,
  Items,
  More,
  NumberField as NumberBox,
  Note,
  Row,
  SecretField,
  Select,
  SheetField,
  SheetGroup,
  StatusWords,
  Switch,
  TextField,
  type Tone,
  itemClass,
} from '../ui';
import { Icon } from '../ui/icons';
import { checkQobuzAuthStatus, onQobuzAuth, type QobuzAuthState } from './connections';
import { REDACTED_SECRET_SENTINEL, useDraft } from './parts';
import { SOURCE_CONFIG_ID_BY_SRC, type SourcesModel, sourcesModel } from './sources-model';

export function useSettings(store: SettingsStore) {
  return useSyncExternalStore(store.subscribe, () => store.getState().settings);
}

export const text = (value: unknown) =>
  typeof value === 'string' || typeof value === 'number' ? String(value) : '';

/** a panel: in the sheet while open, in its hidden home otherwise */
export function Panel({
  id,
  model = sourcesModel,
  inline = false,
  children,
}: {
  id: string;
  model?: SourcesModel;
  inline?: boolean;
  children: ReactNode;
}) {
  const open = useSyncExternalStore(model.subscribe, () => model.getState().open);
  if (inline) {
    return (
      <div id={id} data-react-panel="" data-ui="">
        {children}
      </div>
    );
  }
  const node = (
    <div id={id} className="src-config-panel" data-react-panel="" data-ui="">
      {children}
    </div>
  );
  const body =
    open && SOURCE_CONFIG_ID_BY_SRC[open] === id ? document.getElementById('src-modal-body') : null;
  return body ? createPortal(node, body) : node;
}

/** what a panel's own check said, in words and a tone */
export interface Status {
  text: string;
  tone?: Tone;
}

export const CHECKING: Status = {
  get text() {
    return i18nT('settings.common.sourcePanels.checking', { defaultValue: 'Checking...' });
  },
  tone: 'busy',
};

export async function json(url: string, init?: RequestInit) {
  const response = await fetch(url, init);
  return (await response.json()) as Record<string, unknown>;
}

/** under a saved key: why it shows as dots */
export const SAVED_KEY_NOTE = i18nT('settings.common.sourcePanels.savedKeyNote', {
  defaultValue: 'Saved keys are never sent back to the browser. Type a new one to replace it.',
});

/** a secret's note: the saved-key words while one is saved, else its own */
export const secretNote = (value: string, own?: string): ReactNode =>
  // a node, not a string: the whole sentence shows, it is not split behind an "i"
  value === REDACTED_SECRET_SENTINEL ? (
    <>
      {i18nT('settings.common.sourcePanels.savedKeyNote', {
        defaultValue:
          'Saved keys are never sent back to the browser. Type a new one to replace it.',
      })}
    </>
  ) : (
    own
  );

/** a number as typed, saved as it parses, shown again by each settings load;
 *  drawn as the parts' number field, the unit inside it */
export function DraftNumber({
  store,
  id,
  value,
  save,
  ...rest
}: {
  store: SettingsStore;
  id: string;
  value: string;
  save: (raw: string) => void;
  unit?: string;
} & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'type' | 'id'>) {
  const draft = useDraft(value, save);
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);
  useEffect(() => draft.reset(), [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <NumberBox
      {...rest}
      id={id}
      value={draft.value}
      onChange={(event) => draft.onChange(event.target.value)}
    />
  );
}

// ── download pacing (#2414) ──

/** one cooled source as GET /api/downloads/cooldowns says it */
export interface CooldownState {
  source: string;
  label: string;
  minutes: number;
  cooling: boolean;
  cooling_until: number | null;
  seconds_left: number;
  waiting: number;
  running: number;
}

const COOLDOWN_POLL_MS = 30_000;

function clockOf(epoch: number): string {
  return new Date(epoch * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

/** the words beside "Right now" */
export function cooldownWords(minutes: number, state: CooldownState | null): Status {
  const queued = state ? state.waiting + state.running : 0;
  const line = queued
    ? i18nT('settings.common.sourcePanels.cooldown.waiting', {
        count: queued,
        defaultValue: '{{count}} waiting',
      })
    : i18nT('settings.common.sourcePanels.cooldown.nothingWaiting', {
        defaultValue: 'nothing waiting',
      });
  if (state?.cooling && state.cooling_until)
    return {
      text: i18nT('settings.common.sourcePanels.cooldown.coolingUntil', {
        until: clockOf(state.cooling_until),
        line,
        defaultValue: 'Cooling down until {{until}}, {{line}}',
      }),
      tone: 'warn',
    };
  if (!minutes)
    return queued
      ? {
          text: i18nT('settings.common.sourcePanels.cooldown.offStarting', {
            line,
            defaultValue: 'Off, {{line}}, starting now',
          }),
          tone: 'busy',
        }
      : { text: i18nT('settings.common.sourcePanels.cooldown.off', { defaultValue: 'Off' }) };
  if (state?.running)
    return {
      text: i18nT('settings.common.sourcePanels.cooldown.starting', {
        line,
        defaultValue: 'Starting a waiting track, {{line}}',
      }),
      tone: 'busy',
    };
  return {
    text: i18nT('settings.common.sourcePanels.cooldown.ready', {
      line,
      defaultValue: 'Ready, {{line}}',
    }),
    tone: 'ok',
  };
}

/**
 * "Start at most one track every N minutes" for one streaming source. Off
 * (0) by default. Saved as download_source.cooldown_minutes, a map of
 * source to minutes, with the rest of the page. Its live state (cooling down
 * until, how many wait) is read while the source's sheet is open.
 */
export function SourceCooldown({
  store,
  source,
  name,
  model = sourcesModel,
}: {
  store: SettingsStore;
  /** the cooldown's source name (core/downloads/source_cooldown.py) */
  source: string;
  /** how the copy names it */
  name: string;
  model?: SourcesModel;
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const raw = settings.download_source?.cooldown_minutes;
  const map: Record<string, unknown> = raw && typeof raw === 'object' ? { ...raw } : {};
  const minutes = Math.max(0, Number(map[source]) || 0);
  const open = useSyncExternalStore(model.subscribe, () => model.getState().open);
  const sheet = source === 'deezer' ? 'deezer_dl' : source;
  const [state, setState] = useState<CooldownState | null>(null);

  useEffect(() => {
    if (open !== sheet) return;
    let live = true;
    const read = async () => {
      try {
        const data = await json('/api/downloads/cooldowns');
        const rows = Array.isArray(data.sources) ? (data.sources as CooldownState[]) : [];
        if (live) setState(rows.find((row) => row.source === source) ?? null);
      } catch {
        // the words stay as they were; the next read says it
      }
    };
    void read();
    const timer = setInterval(() => void read(), COOLDOWN_POLL_MS);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [open, sheet, source]);

  function save(value: string) {
    const parsed = Math.round(Number(value));
    const next = { ...map };
    if (Number.isFinite(parsed) && parsed > 0) next[source] = Math.min(parsed, 10080);
    else delete next[source];
    store.set('download_source', 'cooldown_minutes', next);
  }

  const said = cooldownWords(minutes, state);
  return (
    <More
      label={t('settings.common.sourcePanels.pacing.label', { defaultValue: 'Download pacing' })}
      names={
        minutes
          ? t('settings.common.sourcePanels.pacing.namesEvery', {
              count: minutes,
              defaultValue: 'one track every {{count}} min',
            })
          : t('settings.common.sourcePanels.pacing.namesOff', {
              defaultValue: 'off, for accounts that watch how much they stream',
            })
      }
    >
      <Row
        field
        label={t('settings.common.sourcePanels.pacing.everyLabel', {
          defaultValue: 'Start at most one track every',
        })}
        htmlFor={`${source}-cooldown-minutes`}
        help={t('settings.common.sourcePanels.pacing.everyHelp', {
          name,
          defaultValue:
            '0 is off. Once a track starts streaming from {{name}}, the next one waits this long.',
        })}
        more={t('settings.common.sourcePanels.pacing.everyMore', {
          name,
          defaultValue:
            'Some services watch how much an account streams. A search, or a track that fails before it starts streaming, does not count. When another source in your order has the track, that one is used. When nothing else has it, the track waits for {{name}} and starts on its own when the time is up, oldest first. Waiting tracks show on the Downloads page, where you can cancel them, and they keep waiting through a restart.',
        })}
      >
        <DraftNumber
          store={store}
          id={`${source}-cooldown-minutes`}
          unit={t('settings.common.sourcePanels.unit.minutes', { defaultValue: 'minutes' })}
          placeholder="0"
          min="0"
          max="10080"
          value={minutes ? String(minutes) : '0'}
          save={save}
        />
      </Row>
      <ActionRow
        label={t('settings.common.sourcePanels.pacing.rightNow', { defaultValue: 'Right now' })}
      >
        <StatusWords id={`${source}-cooldown-status`} tone={said.tone} live>
          {said.text}
        </StatusWords>
      </ActionRow>
    </More>
  );
}

// ── Deezer ──

/** one Deezer login: its token, and whose account that is. ``play``: the second
 *  one, only for playing songs you don't own (core/player/own_services.py) */
function DeezerLogin({
  store,
  play = false,
  said: [status, setStatus],
}: {
  store: SettingsStore;
  play?: boolean;
  // held by the panel: what's inside it is made anew each time its sheet opens
  said: [Status, (status: Status) => void];
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const key = play ? 'play_arl' : 'arl';
  const id = play ? 'deezer-play' : 'deezer-download';
  const arl = text(settings.deezer_download?.[key]);

  async function test() {
    setStatus(CHECKING);
    try {
      // an untouched field holds the mask: send empty so the server tests
      // the SAVED token, not the mask (#870)
      const sent = arl === REDACTED_SECRET_SENTINEL ? '' : arl;
      const data = await json('/api/deezer-download/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(play ? { arl: sent, login: 'play' } : { arl: sent }),
      });
      if (data.success) {
        const user =
          text(data.user) ||
          t('settings.common.sourcePanels.deezer.unknownUser', { defaultValue: 'Unknown' });
        const tier =
          text(data.tier) ||
          t('settings.common.sourcePanels.deezer.tierFree', { defaultValue: 'Free' });
        setStatus({
          text: t('settings.common.sourcePanels.deezer.connectedAs', {
            user,
            tier,
            defaultValue: 'Connected as {{user}} ({{tier}})',
          }),
          tone: 'ok',
        });
      } else {
        setStatus({
          text:
            text(data.error) ||
            t('settings.common.sourcePanels.deezer.authFailed', {
              defaultValue: 'Authentication failed',
            }),
          tone: 'bad',
        });
      }
    } catch {
      setStatus({
        text: t('settings.common.sourcePanels.common.connectionError', {
          defaultValue: 'Connection error',
        }),
        tone: 'bad',
      });
    }
  }

  // an emptied field keeps the saved token, so forgetting it is a button
  async function remove() {
    try {
      const data = await json('/api/deezer-download/play-login', { method: 'DELETE' });
      if (!data.success) throw new Error(text(data.error));
      store.assume('deezer_download', { play_arl: '' });
      setStatus({
        text: t('settings.common.sourcePanels.common.removed', { defaultValue: 'Removed' }),
        tone: 'ok',
      });
    } catch {
      setStatus({
        text: t('settings.common.sourcePanels.common.removeFailed', {
          defaultValue: "Couldn't remove it",
        }),
        tone: 'bad',
      });
    }
  }

  return (
    <>
      <SheetField
        label={t('settings.common.sourcePanels.deezer.arlLabel', { defaultValue: 'ARL token' })}
        htmlFor={`${id}-arl`}
        help={secretNote(
          arl,
          play
            ? t('settings.common.sourcePanels.deezer.arlHelpPlay', {
                defaultValue: "The other account's token. Songs you don't own play from it.",
              })
            : t('settings.common.sourcePanels.deezer.arlHelp', {
                defaultValue: 'The token that signs SoulSync in to your Deezer account.',
              }),
        )}
        more={
          <>
            {t('settings.common.sourcePanels.deezer.arlMoreStart', {
              defaultValue: 'To get it: sign in at',
            })}{' '}
            <a href="https://www.deezer.com" target="_blank" rel="noreferrer">
              deezer.com
            </a>
            {t('settings.common.sourcePanels.deezer.arlMoreThen', {
              defaultValue:
                ", open the browser's DevTools (F12), then Application, Cookies, and copy the",
            })}{' '}
            <code>arl</code>
            {t('settings.common.sourcePanels.deezer.arlMoreEnd', { defaultValue: ' value.' })}
          </>
        }
      >
        {/* the Connections tab's Deezer card holds the first token too (the same key) */}
        <SecretField
          id={`${id}-arl`}
          placeholder={t('settings.common.sourcePanels.deezer.arlPlaceholder', {
            defaultValue: 'Paste your ARL cookie token here',
          })}
          value={arl}
          onChange={(value) => store.set('deezer_download', key, value)}
        />
      </SheetField>
      <ActionRow
        label={t('settings.common.sourcePanels.common.account', { defaultValue: 'Account' })}
        help={
          play
            ? t('settings.common.sourcePanels.deezer.accountPlayHelp', {
                defaultValue: 'Whose it is.',
              })
            : t('settings.common.sourcePanels.deezer.accountHelp', {
                defaultValue: 'Signs in with the token and says whose account it is.',
              })
        }
      >
        <StatusWords id={`${id}-status`} tone={status.tone} live>
          {status.text}
        </StatusWords>
        <Btn id={`${id}-test-btn`} small onClick={() => void test()}>
          {t('settings.common.sourcePanels.deezer.checkAccount', { defaultValue: 'Check account' })}
        </Btn>
        {play && arl ? (
          <Btn id="deezer-play-remove-btn" small onClick={() => void remove()}>
            {t('settings.common.sourcePanels.common.remove', { defaultValue: 'Remove' })}
          </Btn>
        ) : null}
      </ActionRow>
    </>
  );
}

export function DeezerPanel({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const downloads = useState<Status>({ text: '' });
  const plays = useState<Status>({ text: '' });
  return (
    <Panel id="deezer-download-settings-container">
      <SheetGroup
        title={t('settings.common.sourcePanels.common.account', { defaultValue: 'Account' })}
      />
      <DeezerLogin store={store} said={downloads} />
      <More
        label={t('settings.common.sourcePanels.common.secondLogin', {
          defaultValue: 'A second login, only for playing',
        })}
        names={t('settings.common.sourcePanels.common.secondLoginNames', {
          defaultValue: 'never waits for a download',
        })}
      >
        <DeezerLogin store={store} play said={plays} />
      </More>
      <SourceCooldown store={store} source="deezer" name="Deezer" />
    </Panel>
  );
}

// ── SoundCloud ──

/** settings.js testSoundcloudConnection; also the probe when its sheet opens */
export async function soundcloudStatus(): Promise<Status> {
  try {
    const data = await json('/api/soundcloud/status');
    if (data.available && data.reachable)
      return {
        text: i18nT('settings.common.sourcePanels.soundcloud.statusConnected', {
          defaultValue: 'Connected (anonymous)',
        }),
        tone: 'ok',
      };
    // the client is up but the live probe failed: an outage or a passing
    // yt-dlp parse error
    if (data.available)
      return {
        text: i18nT('settings.common.sourcePanels.soundcloud.statusProbeFailed', {
          defaultValue: 'Reachable check failed. Try again.',
        }),
        tone: 'warn',
      };
    return {
      text:
        text(data.error) ||
        i18nT('settings.common.sourcePanels.soundcloud.statusUnavailable', {
          defaultValue: 'Unavailable',
        }),
      tone: 'bad',
    };
  } catch {
    return {
      text: i18nT('settings.common.sourcePanels.common.connectionError', {
        defaultValue: 'Connection error',
      }),
      tone: 'bad',
    };
  }
}

export function SoundcloudPanel({
  store,
  model = sourcesModel,
}: {
  store: SettingsStore;
  model?: SourcesModel;
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const [status, setStatus] = useState<Status>({ text: '' });
  const open = useSyncExternalStore(model.subscribe, () => model.getState().open);
  const token = text(settings.soundcloud_download?.oauth_token);

  async function test() {
    setStatus(CHECKING);
    setStatus(await soundcloudStatus());
  }

  // opening SoundCloud's sheet checks it, as probeSourceOnOpen did
  useEffect(() => {
    if (open === 'soundcloud') void test();
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Panel id="soundcloud-download-settings-container" model={model}>
      <Note info>
        {t('settings.common.sourcePanels.soundcloud.noteLead', {
          defaultValue:
            'SoundCloud downloads run anonymously, no account needed. Use it for DJ mixes, remixes and tracks that are not on Spotify, Tidal or Deezer.',
        })}{' '}
        <strong>
          {t('settings.common.sourcePanels.soundcloud.noteQualityLabel', {
            defaultValue: 'Quality:',
          })}
        </strong>{' '}
        {t('settings.common.sourcePanels.soundcloud.noteQuality', {
          defaultValue:
            '128 kbps MP3 or AAC, depending on the upload. SoundCloud does not offer lossless audio to anyone.',
        })}
      </Note>
      <ActionRow
        label="SoundCloud"
        help={t('settings.common.sourcePanels.soundcloud.help', {
          defaultValue: 'Whether SoundCloud answers right now.',
        })}
      >
        <StatusWords id="soundcloud-connection-status" tone={status.tone} live>
          {status.text}
        </StatusWords>
        <Btn id="soundcloud-test-btn" small onClick={() => void test()}>
          {t('settings.common.sourcePanels.common.checkStatus', { defaultValue: 'Check status' })}
        </Btn>
      </ActionRow>
      {/* #2116: a signed-in free account gets the original file where the
          uploader turned downloads on */}
      <SheetGroup
        title={t('settings.common.sourcePanels.soundcloud.accountOptional', {
          defaultValue: 'Account (optional)',
        })}
      />
      <SheetField
        label={t('settings.common.sourcePanels.soundcloud.oauthLabel', {
          defaultValue: 'OAuth token',
        })}
        htmlFor="soundcloud-download-oauth-token"
        help={t('settings.common.sourcePanels.soundcloud.oauthHelp', {
          defaultValue:
            'With a free account signed in, a track whose uploader turned on the free Download button comes as the original file instead of the 128 kbps stream.',
        })}
        more={
          <>
            {t('settings.common.sourcePanels.soundcloud.oauthMore', {
              defaultValue:
                'With a free SoundCloud account signed in, tracks whose uploader turned on the free Download button come as the original file instead of the 128 kbps stream. Everything else still uses the stream. To get it: sign in at soundcloud.com, open DevTools (F12), Application, Cookies, and copy the',
            })}{' '}
            <code>oauth_token</code>
            {t('settings.common.sourcePanels.soundcloud.oauthMoreEnd', { defaultValue: ' value.' })}
          </>
        }
      >
        <SecretField
          id="soundcloud-download-oauth-token"
          placeholder={t('settings.common.sourcePanels.soundcloud.oauthPlaceholder', {
            defaultValue: 'Paste your oauth_token cookie here',
          })}
          value={token}
          onChange={(value) => store.set('soundcloud_download', 'oauth_token', value)}
        />
      </SheetField>
      <SourceCooldown store={store} source="soundcloud" name="SoundCloud" model={model} />
    </Panel>
  );
}

// ── Lidarr ──

export function LidarrPanel({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const key = text(settings.lidarr_download?.api_key);

  return (
    <Panel id="lidarr-download-settings-container">
      <SheetGroup
        title={t('settings.common.sourcePanels.common.connection', { defaultValue: 'Connection' })}
      />
      <SheetField
        label={t('settings.common.sourcePanels.lidarr.urlLabel', { defaultValue: 'Lidarr URL' })}
        htmlFor="lidarr-url"
        help={t('settings.common.sourcePanels.lidarr.urlHelp', {
          defaultValue: 'The full address of your Lidarr, for example http://192.168.1.100:8686.',
        })}
      >
        <TextField
          full
          id="lidarr-url"
          placeholder="http://localhost:8686"
          value={text(settings.lidarr_download?.url)}
          onChange={(event) => store.set('lidarr_download', 'url', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanels.common.apiKey', { defaultValue: 'API key' })}
        htmlFor="lidarr-api-key"
        help={secretNote(
          key,
          t('settings.common.sourcePanels.lidarr.apiKeyHelp', {
            defaultValue: 'In Lidarr: Settings, General, Security, API Key.',
          }),
        )}
      >
        <SecretField
          id="lidarr-api-key"
          placeholder={t('settings.common.sourcePanels.lidarr.apiKeyPlaceholder', {
            defaultValue: 'Your Lidarr API key',
          })}
          value={key}
          onChange={(value) => store.set('lidarr_download', 'api_key', value)}
        />
      </SheetField>
      <Note info>
        {t('settings.common.sourcePanels.lidarr.noteLead', {
          defaultValue:
            'Lidarr downloads through its own indexers and download clients (usenet and torrent).',
        })}{' '}
        <strong>
          {t('settings.common.sourcePanels.lidarr.noteBest', {
            defaultValue: 'Best for whole albums.',
          })}
        </strong>{' '}
        {t('settings.common.sourcePanels.lidarr.noteRest', {
          defaultValue:
            'Lidarr is album-first: a search by track name usually finds nothing, so for playlists it mostly passes the search on to the next source in the order. Put it first in the music order only when you want whole albums through your indexers.',
        })}
      </Note>
      <SheetGroup
        title={t('settings.common.sourcePanels.lidarr.albumsFolders', {
          defaultValue: 'Albums and folders',
        })}
      />
      <Row
        label={t('settings.common.sourcePanels.lidarr.wholeAlbumLabel', {
          defaultValue: 'Whole album via Lidarr, on by default',
        })}
        htmlFor="lidarr-whole-album-default"
        help={t('settings.common.sourcePanels.lidarr.wholeAlbumHelp', {
          defaultValue:
            'Where the download dialogs\' and the wishlist\'s "Whole album via Lidarr" toggle starts, and what automatic wishlist runs do.',
        })}
        more={t('settings.common.sourcePanels.lidarr.wholeAlbumMore', {
          defaultValue:
            'The toggle is there in hybrid mode, with Lidarr and another source. On, Lidarr downloads the whole album; off, the next source (Soulseek, say) gets the tracks.',
        })}
      >
        <Switch
          id="lidarr-whole-album-default"
          checked={settings.lidarr_download?.whole_album_default !== false}
          onChange={(event) =>
            store.set('lidarr_download', 'whole_album_default', event.target.checked)
          }
        />
      </Row>
      <SheetField
        label={t('settings.common.sourcePanels.lidarr.importsFolderLabel', {
          defaultValue: 'Lidarr imports folder',
        })}
        htmlFor="lidarr-transfer-path"
        help={t('settings.common.sourcePanels.lidarr.importsFolderHelp', {
          defaultValue:
            'Where tracks that came from Lidarr are imported. Empty imports them like every other download.',
        })}
        more={t('settings.common.sourcePanels.lidarr.importsFolderMore', {
          defaultValue:
            'Lidarr already keeps the whole album in its own root folder; if that folder is your library, the copy SoulSync imports is a second one.',
        })}
      >
        <TextField
          full
          mono
          id="lidarr-transfer-path"
          placeholder={t('settings.common.sourcePanels.lidarr.importsFolderPlaceholder', {
            defaultValue: 'empty: the music library folder',
          })}
          value={text(settings.lidarr_download?.transfer_path)}
          onChange={(event) => store.set('lidarr_download', 'transfer_path', event.target.value)}
        />
      </SheetField>
      <Row
        label={t('settings.common.sourcePanels.lidarr.importAllLabel', {
          defaultValue: 'Lidarr imports every download',
        })}
        htmlFor="lidarr-import-through-lidarr"
        help={t('settings.common.sourcePanels.lidarr.importAllHelp', {
          defaultValue:
            'Downloads from every source wait in the Lidarr imports folder, and Lidarr imports them into its root folder when the batch is done.',
        })}
        more={t('settings.common.sourcePanels.lidarr.importAllMore', {
          defaultValue:
            'For a library that Lidarr keeps: Lidarr names the files and keeps one copy of each track, so an album SoulSync got from Soulseek and Lidarr got later is never there twice. Lidarr has to read the Lidarr imports folder at the same path, and it needs that folder set.',
        })}
      >
        <Switch
          id="lidarr-import-through-lidarr"
          checked={settings.lidarr_download?.import_through_lidarr === true}
          onChange={(event) =>
            store.set('lidarr_download', 'import_through_lidarr', event.target.checked)
          }
        />
      </Row>
      <Row
        label={t('settings.common.sourcePanels.lidarr.deleteCopyLabel', {
          defaultValue: "Delete Lidarr's copy after import",
        })}
        htmlFor="lidarr-cleanup-delete-files"
        help={t('settings.common.sourcePanels.lidarr.deleteCopyHelp', {
          defaultValue:
            "When SoulSync has imported an album from Lidarr, Lidarr's own files are deleted too, so they don't pile up beside SoulSync's copy.",
        })}
        more={t('settings.common.sourcePanels.lidarr.deleteCopyMore', {
          defaultValue:
            'For a Lidarr root folder that is only a download area. Leave it off if that folder is your library. It never applies while Lidarr imports every download. With hardlinks, your download client keeps seeding its own copy.',
        })}
      >
        <Switch
          id="lidarr-cleanup-delete-files"
          checked={settings.lidarr_download?.cleanup_delete_files === true}
          onChange={(event) =>
            store.set('lidarr_download', 'cleanup_delete_files', event.target.checked)
          }
        />
      </Row>
      <SheetField
        label={t('settings.common.sourcePanels.lidarr.downloadFolderLabel', {
          defaultValue: 'Lidarr download folder',
        })}
        htmlFor="lidarr-download-path"
        help={t('settings.common.sourcePanels.lidarr.downloadFolderHelp', {
          defaultValue: 'Where SoulSync copies a track out of Lidarr before it imports it.',
        })}
      >
        <TextField
          full
          mono
          id="lidarr-download-path"
          placeholder={t('settings.common.sourcePanels.lidarr.downloadFolderPlaceholder', {
            defaultValue: 'empty: the Soulseek download folder',
          })}
          value={text(settings.lidarr_download?.download_path)}
          onChange={(event) => store.set('lidarr_download', 'download_path', event.target.value)}
        />
      </SheetField>
    </Panel>
  );
}

export const toast = (message: string, type: string) => window.showToast?.(message, type);

/** opening this source's sheet runs its check, as probeSourceOnOpen did */
export function useOnOpen(model: SourcesModel, id: string, check: () => void) {
  const open = useSyncExternalStore(model.subscribe, () => model.getState().open);
  useEffect(() => {
    if (open === id) check();
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
}

// ── Tidal ──

/** one Tidal login, linked with a code. ``play``: the second one, only for
 *  playing songs you don't own (core/player/own_services.py). held by the
 *  panel: what's inside it is made anew each time its sheet opens, and a link
 *  still waiting must be there then */
function useTidalLogin(model: SourcesModel, play = false) {
  const { t } = useTranslation();
  const which = play ? '?login=play' : '';
  const [status, setStatus] = useState<Status>({ text: '' });
  const [button, setButton] = useState({
    text: t('settings.common.sourcePanels.tidal.linkButton', {
      defaultValue: 'Link Tidal Account',
    }),
    disabled: false,
  });
  const [code, setCode] = useState<{ uri: string; code: string } | null>(null);
  // the device link's poll runs until it completes or fails, Settings open or
  // not: the page's was never torn down, and its "linked" toast reached the
  // user wherever they were
  const poll = useRef<ReturnType<typeof setInterval> | null>(null);

  async function check() {
    try {
      const data = await json(`/api/tidal/download/auth/status${which}`);
      // the label only: a link still waiting keeps its button off
      // (checkTidalDownloadAuthStatus never touched it)
      if (data.authenticated) {
        setStatus({
          text: t('settings.common.sourcePanels.tidal.authenticated', {
            defaultValue: 'Authenticated',
          }),
          tone: 'ok',
        });
        setButton((b) => ({
          ...b,
          text: t('settings.common.sourcePanels.tidal.relinkButton', {
            defaultValue: 'Re-link Tidal Account',
          }),
        }));
      } else {
        setStatus({
          text: t('settings.common.sourcePanels.tidal.notAuthenticated', {
            defaultValue: 'Not authenticated',
          }),
          tone: 'warn',
        });
        setButton((b) => ({
          ...b,
          text: t('settings.common.sourcePanels.tidal.linkButton', {
            defaultValue: 'Link Tidal Account',
          }),
        }));
      }
    } catch {
      setStatus((s) => ({ ...s, text: '' }));
    }
  }
  useOnOpen(model, 'tidal', () => void check());

  async function start() {
    setButton({
      text: t('settings.common.sourcePanels.tidal.starting', { defaultValue: 'Starting...' }),
      disabled: true,
    });
    setStatus((s) => ({ ...s, text: '' }));
    try {
      const response = await fetch(`/api/tidal/download/auth/start${which}`, { method: 'POST' });
      const data = (await response.json()) as Record<string, unknown>;
      if (!response.ok || !data.success)
        throw new Error(
          text(data.error) ||
            t('settings.common.sourcePanels.tidal.startAuthFailed', {
              defaultValue: 'Failed to start auth',
            }),
        );
      // the link and code to enter there
      setCode({ uri: text(data.verification_uri), code: text(data.user_code) });
      setButton({
        text: t('settings.common.sourcePanels.tidal.waitingApproval', {
          defaultValue: 'Waiting for approval...',
        }),
        disabled: true,
      });
      setStatus({
        text: t('settings.common.sourcePanels.tidal.waiting', { defaultValue: 'Waiting...' }),
        tone: 'warn',
      });
      if (poll.current) clearInterval(poll.current);
      poll.current = setInterval(() => {
        void (async () => {
          try {
            const done = await json(`/api/tidal/download/auth/check${which}`);
            if (done.status === 'completed') {
              if (poll.current) clearInterval(poll.current);
              poll.current = null;
              setCode(null);
              setStatus({
                text: t('settings.common.sourcePanels.tidal.authenticated', {
                  defaultValue: 'Authenticated',
                }),
                tone: 'ok',
              });
              setButton({
                text: t('settings.common.sourcePanels.tidal.relinkButton', {
                  defaultValue: 'Re-link Tidal Account',
                }),
                disabled: false,
              });
              toast(
                play
                  ? t('settings.common.sourcePanels.tidal.linkedPlayToast', {
                      defaultValue: 'Tidal account for playing linked successfully',
                    })
                  : t('settings.common.sourcePanels.tidal.linkedDownloadToast', {
                      defaultValue: 'Tidal download account linked successfully',
                    }),
                'success',
              );
            } else if (done.status === 'error') {
              if (poll.current) clearInterval(poll.current);
              poll.current = null;
              setCode(null);
              setStatus({
                text: t('settings.common.sourcePanels.tidal.authFailed', {
                  defaultValue: 'Auth failed',
                }),
                tone: 'bad',
              });
              setButton({
                text: t('settings.common.sourcePanels.tidal.linkButton', {
                  defaultValue: 'Link Tidal Account',
                }),
                disabled: false,
              });
              const detail =
                text(done.message) ||
                t('settings.common.sourcePanels.common.unknownError', {
                  defaultValue: 'Unknown error',
                });
              toast(
                t('settings.common.sourcePanels.tidal.toastFailed', {
                  message: detail,
                  defaultValue: 'Tidal auth failed: {{message}}',
                }),
                'error',
              );
            }
            // pending: keep polling
          } catch (error) {
            console.error('Tidal auth poll error:', error);
          }
        })();
      }, 3000);
    } catch (error) {
      console.error('Tidal download auth error:', error);
      const detail = error instanceof Error ? error.message : String(error);
      toast(
        t('settings.common.sourcePanels.tidal.startToastFailed', {
          message: detail,
          defaultValue: 'Failed to start Tidal auth: {{message}}',
        }),
        'error',
      );
      setButton({
        text: t('settings.common.sourcePanels.tidal.linkButton', {
          defaultValue: 'Link Tidal Account',
        }),
        disabled: false,
      });
      setCode(null);
    }
  }

  async function remove() {
    try {
      const data = await json('/api/tidal/download/play-login', { method: 'DELETE' });
      if (!data.success) throw new Error(text(data.error));
      setStatus({
        text: t('settings.common.sourcePanels.common.removed', { defaultValue: 'Removed' }),
      });
      setButton({
        text: t('settings.common.sourcePanels.tidal.linkButton', {
          defaultValue: 'Link Tidal Account',
        }),
        disabled: false,
      });
    } catch {
      setStatus({
        text: t('settings.common.sourcePanels.common.removeFailed', {
          defaultValue: "Couldn't remove it",
        }),
        tone: 'bad',
      });
    }
  }

  return { play, status, button, code, start, remove };
}

function TidalLogin({ login }: { login: ReturnType<typeof useTidalLogin> }) {
  const { t } = useTranslation();
  const { play, status, button, code, start, remove } = login;
  const id = play ? 'tidal-play' : 'tidal-download';
  return (
    <>
      <ActionRow
        label={
          play
            ? t('settings.common.sourcePanels.tidal.playLabel', {
                defaultValue: 'Tidal account for playing',
              })
            : t('settings.common.sourcePanels.tidal.downloadLabel', {
                defaultValue: 'Tidal download account',
              })
        }
        help={
          play
            ? t('settings.common.sourcePanels.tidal.playHelp', {
                defaultValue:
                  "Songs you don't own play from it. You approve it on Tidal's own page with a code.",
              })
            : t('settings.common.sourcePanels.tidal.downloadHelp', {
                defaultValue:
                  "Link the account downloads use. You approve it on Tidal's own page with a code.",
              })
        }
      >
        <StatusWords id={`${id}-auth-status`} tone={status.tone} live>
          {status.text}
        </StatusWords>
        <Btn
          id={`${id}-auth-btn`}
          small
          kind={status.tone === 'ok' ? undefined : 'primary'}
          disabled={button.disabled}
          onClick={() => void start()}
        >
          {button.text}
        </Btn>
        {play && status.tone === 'ok' ? (
          <Btn id="tidal-play-remove-btn" small onClick={() => void remove()}>
            {t('settings.common.sourcePanels.common.remove', { defaultValue: 'Remove' })}
          </Btn>
        ) : null}
      </ActionRow>
      <div id={`${id}-auth-code`} hidden={!code}>
        {code ? (
          <Note info>
            {t('settings.common.sourcePanels.tidal.codeGo', { defaultValue: 'Go to' })}{' '}
            <a href={code.uri} target="_blank" rel="noreferrer">
              {code.uri}
            </a>{' '}
            {t('settings.common.sourcePanels.tidal.codeEnter', {
              defaultValue: 'and enter code:',
            })}{' '}
            <strong>{code.code}</strong>
          </Note>
        ) : null}
      </div>
    </>
  );
}

export function TidalPanel({
  model = sourcesModel,
  store,
}: {
  model?: SourcesModel;
  store?: SettingsStore;
}) {
  const { t } = useTranslation();
  const downloads = useTidalLogin(model);
  const plays = useTidalLogin(model, true);
  return (
    <Panel id="tidal-download-settings-container" model={model}>
      <SheetGroup
        title={t('settings.common.sourcePanels.common.account', { defaultValue: 'Account' })}
      />
      <TidalLogin login={downloads} />
      <More
        label={t('settings.common.sourcePanels.common.secondLogin', {
          defaultValue: 'A second login, only for playing',
        })}
        names={t('settings.common.sourcePanels.common.secondLoginNames', {
          defaultValue: 'never waits for a download',
        })}
      >
        <TidalLogin login={plays} />
      </More>
      {store ? <SourceCooldown store={store} source="tidal" name="Tidal" model={model} /> : null}
    </Panel>
  );
}

// ── Qobuz ──

/** what checkQobuzAuthStatus last heard (connections.ts): the Connections
 *  tab's Qobuz card hears it too */
type QobuzAuth = QobuzAuthState;

const refreshQobuz = () => void checkQobuzAuthStatus();

/** the second login, only for playing songs you don't own
 *  (core/player/own_services.py): email and password, or a token */
function QobuzPlayLogin({ model }: { model: SourcesModel }) {
  const { t } = useTranslation();
  const [auth, setAuth] = useState<QobuzAuth | null>(null);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<Status>({ text: '' });

  async function check() {
    try {
      setAuth((await json('/api/qobuz/auth/status?login=play')) as QobuzAuth);
    } catch {
      setAuth(null);
    }
  }
  useOnOpen(model, 'qobuz', () => void check());

  async function connect() {
    const byToken = !!token.trim();
    if (!byToken && (!email.trim() || !password)) {
      setStatus({
        text: t('settings.common.sourcePanels.qobuz.enterEmailOrToken', {
          defaultValue: 'Enter an email and password, or a token',
        }),
        tone: 'warn',
      });
      return;
    }
    setBusy(true);
    setStatus({ text: '' });
    try {
      const data = await json(`/api/qobuz/auth/${byToken ? 'token' : 'login'}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...(byToken ? { token: token.trim() } : { email: email.trim(), password }),
          login: 'play',
        }),
      });
      if (data.success) {
        setPassword('');
        setToken('');
        await check();
      } else {
        setStatus({
          text:
            text(data.error) ||
            t('settings.common.sourcePanels.qobuz.loginFailed', {
              defaultValue: 'Login failed',
            }),
          tone: 'bad',
        });
      }
    } catch {
      setStatus({
        text: t('settings.common.sourcePanels.common.connectionError', {
          defaultValue: 'Connection error',
        }),
        tone: 'bad',
      });
    }
    setBusy(false);
  }

  async function remove() {
    try {
      const data = await json('/api/qobuz/auth/logout?login=play', { method: 'POST' });
      if (!data.success) throw new Error(text(data.error));
      setAuth(null);
      setStatus({
        text: t('settings.common.sourcePanels.common.removed', { defaultValue: 'Removed' }),
      });
    } catch {
      setStatus({
        text: t('settings.common.sourcePanels.common.removeFailed', {
          defaultValue: "Couldn't remove it",
        }),
        tone: 'bad',
      });
    }
  }

  if (auth?.authenticated) {
    const user =
      auth.user?.display_name ||
      t('settings.common.sourcePanels.qobuz.defaultUser', { defaultValue: 'Qobuz User' });
    const plan =
      auth.user?.subscription ||
      t('settings.common.sourcePanels.qobuz.defaultPlan', { defaultValue: 'Active' });
    return (
      <ActionRow
        label={t('settings.common.sourcePanels.qobuz.playAccountLabel', {
          defaultValue: 'Qobuz account for playing',
        })}
        help={t('settings.common.sourcePanels.qobuz.playHelp', {
          defaultValue: "Songs you don't own play from it.",
        })}
      >
        <StatusWords id="qobuz-play-status" tone={status.tone ?? 'ok'} live>
          {status.text ||
            t('settings.common.sourcePanels.qobuz.connected', {
              user,
              plan,
              defaultValue: 'Connected: {{user}} ({{plan}})',
            })}
        </StatusWords>
        <Btn id="qobuz-play-remove-btn" small onClick={() => void remove()}>
          {t('settings.common.sourcePanels.common.remove', { defaultValue: 'Remove' })}
        </Btn>
      </ActionRow>
    );
  }
  return (
    <>
      <SheetField
        label={t('settings.common.sourcePanels.common.email', { defaultValue: 'Email' })}
        htmlFor="qobuz-play-email"
      >
        <TextField
          full
          type="email"
          id="qobuz-play-email"
          placeholder={t('settings.common.sourcePanels.qobuz.playEmailPlaceholder', {
            defaultValue: "The other account's email",
          })}
          autoComplete="off"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanels.common.password', { defaultValue: 'Password' })}
        htmlFor="qobuz-play-password"
      >
        <TextField
          full
          type="password"
          id="qobuz-play-password"
          placeholder={t('settings.common.sourcePanels.qobuz.playPasswordPlaceholder', {
            defaultValue: 'Its password',
          })}
          autoComplete="new-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanels.qobuz.playTokenLabel', {
          defaultValue: 'Or its auth token',
        })}
        htmlFor="qobuz-play-token"
        help={t('settings.common.sourcePanels.qobuz.playTokenHelp', {
          defaultValue: 'Instead of email and password, when those ask for a CAPTCHA.',
        })}
      >
        <TextField
          full
          type="password"
          id="qobuz-play-token"
          placeholder={t('settings.common.sourcePanels.qobuz.playTokenPlaceholder', {
            defaultValue: 'Paste its auth token here',
          })}
          autoComplete="off"
          value={token}
          onChange={(event) => setToken(event.target.value)}
        />
      </SheetField>
      <ActionRow
        label={t('settings.common.sourcePanels.common.signIn', { defaultValue: 'Sign in' })}
        help={t('settings.common.sourcePanels.qobuz.playSignInHelp', {
          defaultValue: "Songs you don't own play from this account.",
        })}
      >
        <StatusWords id="qobuz-play-status" tone={status.tone} live>
          {status.text}
        </StatusWords>
        <Btn id="qobuz-play-login-btn" small disabled={busy} onClick={() => void connect()}>
          {busy
            ? t('settings.common.sourcePanels.common.connecting', {
                defaultValue: 'Connecting...',
              })
            : t('settings.common.sourcePanels.common.connect', { defaultValue: 'Connect' })}
        </Btn>
      </ActionRow>
    </>
  );
}

export function QobuzPanel({
  model = sourcesModel,
  store,
}: { model?: SourcesModel; store?: SettingsStore } = {}) {
  const { t } = useTranslation();
  const [auth, setAuth] = useState<QobuzAuth | null>(null);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [token, setToken] = useState('');
  const [login, setLogin] = useState({ busy: false, status: { text: '' } as Status });
  const [byToken, setByToken] = useState({ busy: false, status: { text: '' } as Status });

  useEffect(() => onQobuzAuth(setAuth), []);

  async function connect() {
    if (!email.trim() || !password) {
      toast(
        t('settings.common.sourcePanels.qobuz.needEmailPassword', {
          defaultValue: 'Please enter your Qobuz email and password',
        }),
        'warning',
      );
      return;
    }
    setLogin({ busy: true, status: { text: '' } });
    let status: Status = { text: '' };
    try {
      const data = await json('/api/qobuz/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: email.trim(), password }),
      });
      if (data.success) {
        toast(
          t('settings.common.sourcePanels.qobuz.connectedToast', {
            defaultValue: 'Qobuz connected successfully!',
          }),
          'success',
        );
        setPassword('');
        refreshQobuz();
      } else {
        status = {
          text:
            text(data.error) ||
            t('settings.common.sourcePanels.qobuz.loginFailed', {
              defaultValue: 'Login failed',
            }),
          tone: 'bad',
        };
        toast(
          text(data.error) ||
            t('settings.common.sourcePanels.qobuz.loginFailedToast', {
              defaultValue: 'Qobuz login failed',
            }),
          'error',
        );
      }
    } catch (error) {
      console.error('Qobuz login error:', error);
      status = {
        text: t('settings.common.sourcePanels.common.connectionError', {
          defaultValue: 'Connection error',
        }),
        tone: 'bad',
      };
      toast(
        t('settings.common.sourcePanels.qobuz.connectFailedToast', {
          defaultValue: 'Failed to connect to Qobuz',
        }),
        'error',
      );
    }
    setLogin({ busy: false, status });
  }

  async function connectToken() {
    if (!token.trim()) {
      toast(
        t('settings.common.sourcePanels.qobuz.needToken', {
          defaultValue: 'Please paste your Qobuz auth token',
        }),
        'warning',
      );
      return;
    }
    setByToken({ busy: true, status: { text: '' } });
    let status: Status = { text: '' };
    try {
      const data = await json('/api/qobuz/auth/token', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: token.trim() }),
      });
      if (data.success) {
        toast(
          t('settings.common.sourcePanels.qobuz.connectedTokenToast', {
            defaultValue: 'Qobuz connected via token!',
          }),
          'success',
        );
        setToken('');
        refreshQobuz();
      } else {
        status = {
          text:
            text(data.error) ||
            t('settings.common.sourcePanels.qobuz.tokenLoginFailed', {
              defaultValue: 'Token login failed',
            }),
          tone: 'bad',
        };
        toast(
          text(data.error) ||
            t('settings.common.sourcePanels.qobuz.tokenLoginFailedToast', {
              defaultValue: 'Qobuz token login failed',
            }),
          'error',
        );
      }
    } catch (error) {
      console.error('Qobuz token login error:', error);
      status = {
        text: t('settings.common.sourcePanels.common.connectionError', {
          defaultValue: 'Connection error',
        }),
        tone: 'bad',
      };
      toast(
        t('settings.common.sourcePanels.qobuz.connectFailedToast', {
          defaultValue: 'Failed to connect to Qobuz',
        }),
        'error',
      );
    }
    setByToken({ busy: false, status });
  }

  async function disconnect() {
    try {
      await fetch('/api/qobuz/auth/logout', { method: 'POST' });
      toast(
        t('settings.common.sourcePanels.qobuz.disconnectedToast', {
          defaultValue: 'Qobuz disconnected',
        }),
        'success',
      );
      refreshQobuz();
    } catch (error) {
      console.error('Qobuz logout error:', error);
    }
  }

  const user = auth?.user || {};
  const loggedIn = !!auth?.authenticated;
  const displayUser =
    user.display_name ||
    t('settings.common.sourcePanels.qobuz.defaultUser', { defaultValue: 'Qobuz User' });
  const displayPlan =
    user.subscription ||
    t('settings.common.sourcePanels.qobuz.defaultPlan', { defaultValue: 'Active' });

  return (
    <Panel id="qobuz-settings-container">
      <SheetGroup
        title={t('settings.common.sourcePanels.common.account', { defaultValue: 'Account' })}
      />
      <Row
        id="qobuz-auth-logged-in"
        hidden={auth === null || !loggedIn}
        label={t('settings.common.sourcePanels.qobuz.accountLabel', {
          defaultValue: 'Qobuz account',
        })}
        help={
          <StatusWords id="qobuz-auth-user-info" tone="ok">
            {loggedIn
              ? t('settings.common.sourcePanels.qobuz.connected', {
                  user: displayUser,
                  plan: displayPlan,
                  defaultValue: 'Connected: {{user}} ({{plan}})',
                })
              : ''}
          </StatusWords>
        }
      >
        <Btn small onClick={() => void disconnect()}>
          {t('settings.common.sourcePanels.qobuz.disconnectButton', { defaultValue: 'Disconnect' })}
        </Btn>
      </Row>
      <div id="qobuz-auth-form" hidden={loggedIn}>
        <SheetField
          label={t('settings.common.sourcePanels.common.email', { defaultValue: 'Email' })}
          htmlFor="qobuz-email"
        >
          <TextField
            full
            type="email"
            id="qobuz-email"
            placeholder={t('settings.common.sourcePanels.qobuz.emailPlaceholder', {
              defaultValue: 'Qobuz email',
            })}
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </SheetField>
        <SheetField
          label={t('settings.common.sourcePanels.common.password', { defaultValue: 'Password' })}
          htmlFor="qobuz-password"
          help={t('settings.common.sourcePanels.qobuz.passwordHelp', {
            defaultValue: 'Needs a paid Qobuz subscription. Streams are DRM-free.',
          })}
        >
          <TextField
            full
            type="password"
            id="qobuz-password"
            placeholder={t('settings.common.sourcePanels.qobuz.passwordPlaceholder', {
              defaultValue: 'Qobuz password',
            })}
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </SheetField>
        <ActionRow
          label={t('settings.common.sourcePanels.common.signIn', { defaultValue: 'Sign in' })}
          help={t('settings.common.sourcePanels.qobuz.signInHelp', {
            defaultValue: 'Signs in once; SoulSync keeps the session, not the password.',
          })}
        >
          <StatusWords id="qobuz-auth-status" tone={login.status.tone} live>
            {login.status.text}
          </StatusWords>
          <Btn
            id="qobuz-login-btn"
            small
            kind="primary"
            disabled={login.busy}
            onClick={() => void connect()}
          >
            {login.busy
              ? t('settings.common.sourcePanels.common.connecting', {
                  defaultValue: 'Connecting...',
                })
              : t('settings.common.sourcePanels.qobuz.connectButton', {
                  defaultValue: 'Connect Qobuz',
                })}
          </Btn>
        </ActionRow>
      </div>
      <More
        label={t('settings.common.sourcePanels.qobuz.tokenLoginLabel', {
          defaultValue: 'Sign in with a token instead',
        })}
        names={t('settings.common.sourcePanels.qobuz.tokenLoginNames', {
          defaultValue: 'when email sign-in asks for a CAPTCHA',
        })}
      >
        <SheetField
          label={t('settings.common.sourcePanels.qobuz.tokenLabel', {
            defaultValue: 'Auth token',
          })}
          htmlFor="qobuz-download-token"
          help={t('settings.common.sourcePanels.qobuz.tokenHelp', {
            defaultValue: 'If email and password sign-in fails (a CAPTCHA), paste your token here.',
          })}
          more={
            <>
              {t('settings.common.sourcePanels.qobuz.tokenMoreStart', {
                defaultValue: 'To get your token: sign in at',
              })}{' '}
              <a href="https://play.qobuz.com" target="_blank" rel="noreferrer">
                play.qobuz.com
              </a>
              {t('settings.common.sourcePanels.qobuz.tokenMoreFind', {
                defaultValue: ', open DevTools (F12), the Network tab, find any request to',
              })}{' '}
              <code>www.qobuz.com/api.json</code>
              {t('settings.common.sourcePanels.qobuz.tokenMoreCopy', {
                defaultValue: ', and copy',
              })}{' '}
              <code>X-User-Auth-Token</code>{' '}
              {t('settings.common.sourcePanels.qobuz.tokenMoreEnd', {
                defaultValue: 'from its request headers.',
              })}
            </>
          }
        >
          <TextField
            full
            type="password"
            id="qobuz-download-token"
            placeholder={t('settings.common.sourcePanels.qobuz.tokenPlaceholder', {
              defaultValue: 'Paste your Qobuz auth token here',
            })}
            value={token}
            onChange={(event) => setToken(event.target.value)}
          />
        </SheetField>
        <ActionRow
          label={t('settings.common.sourcePanels.qobuz.tokenSignInLabel', {
            defaultValue: 'Sign in with the token',
          })}
        >
          <StatusWords id="qobuz-download-token-status" tone={byToken.status.tone} live>
            {byToken.status.text}
          </StatusWords>
          <Btn
            id="qobuz-download-token-btn"
            small
            disabled={byToken.busy}
            onClick={() => void connectToken()}
          >
            {byToken.busy
              ? t('settings.common.sourcePanels.common.connecting', {
                  defaultValue: 'Connecting...',
                })
              : t('settings.common.sourcePanels.qobuz.connectTokenButton', {
                  defaultValue: 'Connect with Token',
                })}
          </Btn>
        </ActionRow>
      </More>
      <More
        label={t('settings.common.sourcePanels.common.secondLogin', {
          defaultValue: 'A second login, only for playing',
        })}
        names={t('settings.common.sourcePanels.common.secondLoginNames', {
          defaultValue: 'never waits for a download',
        })}
      >
        <QobuzPlayLogin model={model} />
      </More>
      {store ? <SourceCooldown store={store} source="qobuz" name="Qobuz" /> : null}
    </Panel>
  );
}

// ── HiFi ──

interface HifiInstance {
  url: string;
  enabled?: boolean;
}

interface HifiCheck {
  url: string;
  version?: string;
  can_download?: boolean;
  can_search?: boolean;
  status?: string;
}

const say = (message: string) => window.showToast?.(message, 'error');
const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

/** one instance's state in Check All Instances */
function checkState(inst: HifiCheck): Status {
  if (inst.can_download)
    return {
      text: i18nT('settings.common.sourcePanels.hifi.stateDownload', { defaultValue: 'Download' }),
      tone: 'ok',
    };
  if (inst.can_search)
    return {
      text: i18nT('settings.common.sourcePanels.hifi.stateSearchOnly', {
        defaultValue: 'Search only',
      }),
      tone: 'warn',
    };
  if (inst.status === 'online')
    return {
      text: i18nT('settings.common.sourcePanels.hifi.stateOnlineLimited', {
        defaultValue: 'Online (limited)',
      }),
      tone: 'warn',
    };
  if (inst.status === 'ssl_error')
    return {
      text: i18nT('settings.common.sourcePanels.hifi.stateSslError', {
        defaultValue: 'SSL error',
      }),
      tone: 'bad',
    };
  if (inst.status === 'timeout')
    return {
      text: i18nT('settings.common.sourcePanels.hifi.stateTimeout', { defaultValue: 'Timeout' }),
      tone: 'bad',
    };
  if (inst.status === 'offline')
    return {
      text: i18nT('settings.common.sourcePanels.hifi.stateOffline', { defaultValue: 'Offline' }),
      tone: 'bad',
    };
  return { text: text(inst.status), tone: 'bad' };
}

export function HifiPanel({
  store,
  model = sourcesModel,
}: {
  store: SettingsStore;
  model?: SourcesModel;
}) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<Status>({ text: '' });
  // null: not read yet; an error string: the read failed
  const [list, setList] = useState<HifiInstance[] | string | null>(null);
  const [adding, setAdding] = useState('');
  const [restoring, setRestoring] = useState(false);
  const [checking, setChecking] = useState(false);
  const [checked, setChecked] = useState<
    | { state: 'busy' }
    | { state: 'error'; text: string }
    | { state: 'done'; rows: HifiCheck[]; active?: string }
    | null
  >(null);
  const [dragging, setDragging] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);

  async function test() {
    setStatus(CHECKING);
    try {
      const data = await json('/api/hifi/status');
      if (data.available) {
        const version = text(data.version) || '?';
        setStatus({
          text: t('settings.common.sourcePanels.hifi.connectedVersion', {
            version,
            defaultValue: 'Connected (v{{version}})',
          }),
          tone: 'ok',
        });
      } else
        setStatus({
          text: t('settings.common.sourcePanels.hifi.noInstancesReachable', {
            defaultValue: 'No instances reachable',
          }),
          tone: 'warn',
        });
    } catch {
      setStatus({
        text: t('settings.common.sourcePanels.common.connectionError', {
          defaultValue: 'Connection error',
        }),
        tone: 'bad',
      });
    }
  }
  useOnOpen(model, 'hifi', () => void test());

  async function load() {
    try {
      const data = await json('/api/hifi/instances/list');
      setList(Array.isArray(data.instances) ? (data.instances as HifiInstance[]) : []);
    } catch (error) {
      setList(message(error));
    }
  }
  // the list is read with the settings, on each visit
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);
  useEffect(() => {
    if (loads) void load();
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps

  async function post(url: string, init: RequestInit, failed: string) {
    try {
      const data = await json(url, init);
      if (data.success) {
        void load();
        return data;
      }
      say(text(data.error) || failed);
    } catch (error) {
      say(
        t('settings.common.sourcePanels.hifi.errorWithMessage', {
          message: message(error),
          defaultValue: 'Error: {{message}}',
        }),
      );
    }
    return null;
  }

  const jsonPost = (body: unknown): RequestInit => ({
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

  async function add() {
    const url = adding.trim();
    if (!url) return;
    if (!url.startsWith('http://') && !url.startsWith('https://')) {
      say(
        t('settings.common.sourcePanels.hifi.urlScheme', {
          defaultValue: 'URL must start with http:// or https://',
        }),
      );
      return;
    }
    if (
      await post(
        '/api/hifi/instances',
        jsonPost({ url }),
        t('settings.common.sourcePanels.hifi.addFailed', {
          defaultValue: 'Failed to add instance',
        }),
      )
    )
      setAdding('');
  }

  async function restore() {
    setRestoring(true);
    try {
      const data = await post(
        '/api/hifi/instances/reset',
        { method: 'POST' },
        t('settings.common.sourcePanels.hifi.restoreFailed', {
          defaultValue: 'Failed to restore defaults',
        }),
      );
      if (data) {
        const n = typeof data.restored === 'number' ? data.restored : 0;
        window.showToast?.(
          n
            ? t('settings.common.sourcePanels.hifi.restored', {
                count: n,
                defaultValue_one: 'Restored {{count}} default instance',
                defaultValue_other: 'Restored {{count}} default instances',
              })
            : t('settings.common.sourcePanels.hifi.restoreNone', {
                defaultValue: 'All default instances are already present',
              }),
          'success',
        );
      }
    } finally {
      setRestoring(false);
    }
  }

  async function check() {
    setChecked({ state: 'busy' });
    setChecking(true);
    try {
      const data = await json('/api/hifi/instances');
      const rows = Array.isArray(data.instances) ? (data.instances as HifiCheck[]) : [];
      setChecked({ state: 'done', rows, active: text(data.active) });
    } catch (error) {
      setChecked({ state: 'error', text: message(error) });
    } finally {
      setChecking(false);
    }
  }

  async function reorder(from: number, to: number) {
    if (!Array.isArray(list) || from === to) return;
    const next = list.slice();
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    setList(next);
    try {
      await fetch('/api/hifi/instances/reorder', jsonPost({ urls: next.map((i) => i.url) }));
    } catch (error) {
      console.error('Failed to save HiFi instance order:', error);
    }
  }

  let instances: ReactNode = null;
  if (typeof list === 'string') {
    instances = (
      <StatusWords tone="bad">
        {t('settings.common.sourcePanels.hifi.loadError', {
          message: list,
          defaultValue: 'Error loading instances: {{message}}',
        })}
      </StatusWords>
    );
  } else if (list && !list.length) {
    instances = (
      <span className={itemClass.dim}>
        {t('settings.common.sourcePanels.hifi.noneConfigured', {
          defaultValue: 'No instances configured.',
        })}
      </span>
    );
  } else if (list) {
    // the browser's own drag for now; the shared order list comes to it in
    // a later phase (it is the same control as the source order)
    instances = list.map((inst, i) => (
      <Item
        key={inst.url}
        off={!inst.enabled}
        lift={dragging === i}
        over={over === i}
        draggable
        data-url={inst.url}
        data-hifi-instance=""
        onDragStart={(event) => {
          setDragging(i);
          if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
        }}
        onDragEnd={() => {
          setDragging(null);
          setOver(null);
        }}
        onDragOver={(event) => {
          event.preventDefault();
          if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
          setOver(i);
        }}
        onDragLeave={() => setOver((o) => (o === i ? null : o))}
        onDrop={(event) => {
          event.preventDefault();
          setOver(null);
          if (dragging !== null) void reorder(dragging, i);
        }}
      >
        <span
          className={itemClass.grip}
          aria-hidden="true"
          title={t('settings.common.sourcePanels.hifi.dragTitle', {
            defaultValue: 'Drag to reorder',
          })}
        >
          <Icon name="grip" size={14} />
        </span>
        <span className={`${itemClass.main} ${itemClass.mono}`}>{inst.url}</span>
        <Btn
          small
          kind="ghost"
          data-hifi-toggle=""
          aria-pressed={!!inst.enabled}
          aria-label={
            inst.enabled
              ? t('settings.common.sourcePanels.hifi.turnOffAria', {
                  url: inst.url,
                  defaultValue: 'Turn off {{url}}',
                })
              : t('settings.common.sourcePanels.hifi.turnOnAria', {
                  url: inst.url,
                  defaultValue: 'Turn on {{url}}',
                })
          }
          title={
            inst.enabled
              ? t('settings.common.sourcePanels.hifi.inUseTitle', {
                  defaultValue: 'In use. Turn it off to skip it',
                })
              : t('settings.common.sourcePanels.hifi.offTitle', {
                  defaultValue: 'Off. Turn it on to use it',
                })
          }
          onClick={() =>
            void post(
              '/api/hifi/instances/toggle',
              jsonPost({ url: inst.url, enabled: !inst.enabled }),
              t('settings.common.sourcePanels.hifi.toggleFailed', {
                defaultValue: 'Failed to toggle instance',
              }),
            )
          }
        >
          {inst.enabled
            ? t('settings.common.sourcePanels.hifi.on', { defaultValue: 'On' })
            : t('settings.common.sourcePanels.hifi.off', { defaultValue: 'Off' })}
        </Btn>
        <Btn
          small
          kind="ghost"
          iconOnly
          icon="x"
          data-hifi-remove=""
          aria-label={t('settings.common.sourcePanels.hifi.removeAria', {
            url: inst.url,
            defaultValue: 'Remove {{url}}',
          })}
          onClick={() =>
            void post(
              `/api/hifi/instances?url=${encodeURIComponent(inst.url)}`,
              { method: 'DELETE' },
              t('settings.common.sourcePanels.hifi.removeFailed', {
                defaultValue: 'Failed to remove instance',
              }),
            )
          }
        />
      </Item>
    ));
  }

  let report: ReactNode = null;
  if (checked?.state === 'busy') {
    report = (
      <span className={itemClass.dim}>
        {t('settings.common.sourcePanels.hifi.checkingInstances', {
          defaultValue: 'Checking instances...',
        })}
      </span>
    );
  } else if (checked?.state === 'error') {
    report = (
      <StatusWords tone="bad">
        {t('settings.common.sourcePanels.hifi.checkError', {
          message: checked.text,
          defaultValue: 'Error checking instances: {{message}}',
        })}
      </StatusWords>
    );
  } else if (checked?.state === 'done' && !checked.rows.length) {
    report = (
      <StatusWords tone="warn">
        {t('settings.common.sourcePanels.hifi.noneConfigured', {
          defaultValue: 'No instances configured.',
        })}
      </StatusWords>
    );
  } else if (checked?.state === 'done') {
    report = checked.rows.map((inst) => {
      const state = checkState(inst);
      return (
        <Item key={inst.url} data-hifi-check="">
          <span className={`${itemClass.main} ${itemClass.mono}`}>
            {inst.url}
            {inst.version ? ` v${inst.version}` : ''}
          </span>
          {inst.url === checked.active ? (
            <span className={itemClass.dim}>
              {t('settings.common.sourcePanels.hifi.activeLabel', { defaultValue: 'Active' })}
            </span>
          ) : null}
          <StatusWords tone={state.tone}>{state.text}</StatusWords>
        </Item>
      );
    });
  }

  return (
    <Panel id="hifi-download-settings-container" model={model}>
      <Note info>
        {t('settings.common.sourcePanels.hifi.noteApi', {
          defaultValue:
            'Free lossless downloads through community-run hifi-api instances. No account or subscription needed.',
        })}
      </Note>
      <Note>
        <strong>
          {t('settings.common.sourcePanels.hifi.headsUp', { defaultValue: 'Heads up:' })}
        </strong>{' '}
        {t('settings.common.sourcePanels.hifi.warning', {
          defaultValue:
            'some HiFi instances only have 30-second Tidal previews of some tracks, with headers faked to look like the full song. SoulSync decodes every HiFi download to catch these and never lets a shorter clip replace a good library file, but if a track will not come through at full length here, get it from another source.',
        })}
      </Note>
      <ActionRow
        label="HiFi"
        help={t('settings.common.sourcePanels.hifi.help', {
          defaultValue: 'Whether any instance answers, and its version.',
        })}
      >
        <StatusWords id="hifi-connection-status" tone={status.tone} live>
          {status.text}
        </StatusWords>
        <Btn id="hifi-test-btn" small onClick={() => void test()}>
          {t('settings.common.sourcePanels.common.checkStatus', { defaultValue: 'Check status' })}
        </Btn>
      </ActionRow>
      <SheetGroup
        title={t('settings.common.sourcePanels.hifi.instances', { defaultValue: 'Instances' })}
      />
      <p className={itemClass.dim}>
        {t('settings.common.sourcePanels.hifi.orderHint', {
          defaultValue: 'Tried from the top. Drag to change the order.',
        })}
      </p>
      <Items id="hifi-instances-list">{instances}</Items>
      <SheetField
        label={t('settings.common.sourcePanels.hifi.addLabel', { defaultValue: 'Add an instance' })}
        htmlFor="hifi-new-instance"
      >
        <FieldLine>
          <TextField
            full
            type="url"
            id="hifi-new-instance"
            placeholder="https://example.com"
            value={adding}
            onChange={(event) => setAdding(event.target.value)}
          />
          <Btn icon="plus" onClick={() => void add()}>
            {t('settings.common.sourcePanels.hifi.addButton', { defaultValue: 'Add' })}
          </Btn>
        </FieldLine>
      </SheetField>
      <ActionRow
        label={t('settings.common.sourcePanels.hifi.everyLabel', {
          defaultValue: 'Every instance',
        })}
        help={t('settings.common.sourcePanels.hifi.everyHelp', {
          defaultValue: 'What each one can do right now, and which is in use.',
        })}
      >
        <Btn
          id="hifi-instances-check-btn"
          small
          busy={checking}
          disabled={checking}
          onClick={() => void check()}
        >
          {checking
            ? t('settings.common.sourcePanels.hifi.checkingButton', {
                defaultValue: 'Checking...',
              })
            : t('settings.common.sourcePanels.hifi.checkAllButton', {
                defaultValue: 'Check All Instances',
              })}
        </Btn>
        <Btn
          id="hifi-instances-restore-btn"
          small
          kind="ghost"
          title={t('settings.common.sourcePanels.hifi.restoreTitle', {
            defaultValue:
              'Re-add any of the built-in default instances you have removed (keeps the ones you added)',
          })}
          disabled={restoring}
          onClick={() => void restore()}
        >
          {restoring
            ? t('settings.common.sourcePanels.hifi.restoring', { defaultValue: 'Restoring…' })
            : t('settings.common.sourcePanels.hifi.restoreButton', {
                defaultValue: 'Restore Defaults',
              })}
        </Btn>
      </ActionRow>
      <Items id="hifi-instances-status-panel" hidden={!checked}>
        {report}
      </Items>
      <SourceCooldown store={store} source="hifi" name="HiFi" model={model} />
    </Panel>
  );
}

// ── Soulseek ──

type ShellTools = Window & {
  showLoadingOverlay?: (message: string) => void;
  hideLoadingOverlay?: () => void;
};

/** a number field that shows what is typed and saves what it parses to,
 *  reset by each settings load (the old field look: Library > Folders uses
 *  it until that tab is rebuilt) */
export function NumberField({
  store,
  id,
  value,
  save,
  ...rest
}: {
  store: SettingsStore;
  id: string;
  value: string;
  save: (raw: string) => void;
} & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'type' | 'id'>) {
  const draft = useDraft(value, save);
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);
  useEffect(() => draft.reset(), [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <input
      {...rest}
      type="number"
      id={id}
      value={draft.value}
      onChange={(event) => draft.onChange(event.target.value)}
    />
  );
}

export const int = (raw: string, fallback: number) => parseInt(raw, 10) || fallback;

const PEER_SPEEDS = [
  {
    value: '0',
    get label() {
      return i18nT('settings.common.sourcePanels.soulseek.speedAny', {
        defaultValue: 'Any speed',
      });
    },
  },
  { value: '1', label: '1 Mbps' },
  { value: '2', label: '2 Mbps' },
  { value: '3', label: '3 Mbps' },
  { value: '4', label: '4 Mbps' },
  { value: '5', label: '5 Mbps' },
  { value: '10', label: '10 Mbps' },
];

const PEER_QUEUES = [
  {
    value: '0',
    get label() {
      return i18nT('settings.common.sourcePanels.soulseek.queueNoLimit', {
        defaultValue: 'No limit',
      });
    },
  },
  { value: '5', label: '5' },
  { value: '10', label: '10' },
  { value: '20', label: '20' },
  { value: '50', label: '50' },
  { value: '100', label: '100' },
];

export function SoulseekPanel({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const s = (settings.soulseek || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('soulseek', key, value);
  const num = (value: unknown, fallback: number, keepZero = false) => {
    const n = keepZero ? (value ?? fallback) : value || fallback;
    return text(n);
  };
  const key = text(s.api_key);

  async function detect() {
    const w = window as ShellTools;
    try {
      w.showLoadingOverlay?.(
        t('settings.common.sourcePanels.soulseek.detecting', {
          defaultValue: 'Auto-detecting Soulseek (slskd) server...',
        }),
      );
      const result = await json('/api/detect-soulseek', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
      });
      if (result.success) {
        set('slskd_url', text(result.found_url));
        toast(
          t('settings.common.sourcePanels.soulseek.detectedToast', {
            url: text(result.found_url),
            defaultValue: 'Soulseek server detected: {{url}}',
          }),
          'success',
        );
      } else {
        toast(text(result.error), 'error');
      }
    } catch (error) {
      console.error('Error auto-detecting Soulseek:', error);
      toast(
        t('settings.common.sourcePanels.soulseek.detectFailed', {
          defaultValue: 'Failed to auto-detect Soulseek server',
        }),
        'error',
      );
    } finally {
      w.hideLoadingOverlay?.();
    }
  }

  return (
    <Panel id="soulseek-settings-container">
      <SheetGroup
        title={t('settings.common.sourcePanels.common.connection', { defaultValue: 'Connection' })}
      />
      <SheetField
        label={t('settings.common.sourcePanels.soulseek.urlLabel', { defaultValue: 'slskd URL' })}
        htmlFor="soulseek-url"
      >
        <FieldLine>
          <TextField
            full
            type="url"
            id="soulseek-url"
            placeholder="http://localhost:5030"
            value={text(s.slskd_url)}
            onChange={(event) => set('slskd_url', event.target.value)}
          />
          <Btn onClick={() => void detect()}>
            {t('settings.common.sourcePanels.soulseek.autoDetect', {
              defaultValue: 'Auto-detect',
            })}
          </Btn>
        </FieldLine>
      </SheetField>
      <SheetField
        label={t('settings.common.sourcePanels.common.apiKey', { defaultValue: 'API key' })}
        htmlFor="soulseek-api-key"
        help={secretNote(key)}
      >
        <SecretField
          id="soulseek-api-key"
          placeholder={t('settings.common.sourcePanels.soulseek.apiKeyPlaceholder', {
            defaultValue: 'Slskd API Key',
          })}
          value={key}
          onChange={(value) => set('api_key', value)}
        />
      </SheetField>

      <SheetGroup
        title={t('settings.common.sourcePanels.soulseek.searching', { defaultValue: 'Searching' })}
      />
      <Row
        field
        label={t('settings.common.sourcePanels.soulseek.searchTimeoutLabel', {
          defaultValue: 'Search timeout',
        })}
        htmlFor="soulseek-search-timeout"
        help={t('settings.common.sourcePanels.soulseek.searchTimeoutHelp', {
          defaultValue: 'How long to search for tracks (15 to 300 seconds).',
        })}
      >
        <DraftNumber
          store={store}
          id="soulseek-search-timeout"
          unit={t('settings.common.sourcePanels.unit.seconds', { defaultValue: 'seconds' })}
          placeholder="60"
          min="15"
          max="300"
          value={num(s.search_timeout, 60)}
          save={(raw) => set('search_timeout', int(raw, 60))}
        />
      </Row>
      <Row
        field
        label={t('settings.common.sourcePanels.soulseek.minSpeedLabel', {
          defaultValue: 'Minimum peer upload speed',
        })}
        htmlFor="soulseek-min-peer-speed"
        help={t('settings.common.sourcePanels.soulseek.minSpeedHelp', {
          defaultValue: 'Ignore results from peers slower than this.',
        })}
      >
        <Select
          id="soulseek-min-peer-speed"
          options={PEER_SPEEDS}
          value={num(s.min_peer_upload_speed, 0)}
          onChange={(event) => set('min_peer_upload_speed', int(event.target.value, 0))}
        />
      </Row>
      <Row
        field
        label={t('settings.common.sourcePanels.soulseek.maxQueueLabel', {
          defaultValue: 'Max peer queue length',
        })}
        htmlFor="soulseek-max-peer-queue"
        help={t('settings.common.sourcePanels.soulseek.maxQueueHelp', {
          defaultValue:
            'Skip peers with a longer queue. Peers with shorter queues are preferred either way.',
        })}
      >
        <Select
          id="soulseek-max-peer-queue"
          options={PEER_QUEUES}
          value={num(s.max_peer_queue, 0)}
          onChange={(event) => set('max_peer_queue', int(event.target.value, 0))}
        />
      </Row>
      <Row
        label={t('settings.common.sourcePanels.soulseek.wholeReleaseLabel', {
          defaultValue: 'Only take whole albums',
        })}
        htmlFor="soulseek-whole-release-only"
        help={t('settings.common.sourcePanels.soulseek.wholeReleaseHelp', {
          defaultValue:
            'Off by default. An album folder that misses even one song of the release is passed over. When nobody shares all of it, the songs are searched one by one.',
        })}
      >
        <Switch
          id="soulseek-whole-release-only"
          checked={s.whole_release_only === true}
          onChange={(event) => set('whole_release_only', event.target.checked)}
        />
      </Row>
      <Row
        label={t('settings.common.sourcePanels.soulseek.retrySlowLabel', {
          defaultValue: 'Retry slow Soulseek downloads',
        })}
        htmlFor="soulseek-observed-speed-fallback-enabled"
        help={t('settings.common.sourcePanels.soulseek.retrySlowHelp', {
          defaultValue:
            'Off by default. Tries another peer when one is slow. Applies to automatic tracks and album bundles when another eligible peer is there, never to files you picked by hand.',
        })}
      >
        <Switch
          id="soulseek-observed-speed-fallback-enabled"
          checked={s.observed_speed_fallback_enabled === true}
          onChange={(event) => set('observed_speed_fallback_enabled', event.target.checked)}
        />
      </Row>
      <More
        count={7}
        names={t('settings.common.sourcePanels.soulseek.moreNames', {
          defaultValue:
            'timeout buffer, search delay, slow download speed, download timeout, login wait, cleanup',
        })}
      >
        <Row
          field
          label={t('settings.common.sourcePanels.soulseek.bufferLabel', {
            defaultValue: 'Search timeout buffer',
          })}
          htmlFor="soulseek-search-timeout-buffer"
          help={t('settings.common.sourcePanels.soulseek.bufferHelp', {
            defaultValue: 'Extra time to wait for late results (5 to 60 seconds).',
          })}
        >
          <DraftNumber
            store={store}
            id="soulseek-search-timeout-buffer"
            unit={t('settings.common.sourcePanels.unit.seconds', { defaultValue: 'seconds' })}
            placeholder="15"
            min="5"
            max="60"
            value={num(s.search_timeout_buffer, 15)}
            save={(raw) => set('search_timeout_buffer', int(raw, 15))}
          />
        </Row>
        <Row
          field
          label={t('settings.common.sourcePanels.soulseek.minDelayLabel', {
            defaultValue: 'Minimum delay between searches',
          })}
          htmlFor="soulseek-search-min-delay-seconds"
          help={t('settings.common.sourcePanels.soulseek.minDelayHelp', {
            defaultValue:
              "Forces a gap between searches. Smooths out bursts that trip an ISP's anti-abuse (Bell Canada cuts the line after rapid spikes in peer connections). 0 turns it off.",
          })}
        >
          <DraftNumber
            store={store}
            id="soulseek-search-min-delay-seconds"
            unit={t('settings.common.sourcePanels.unit.seconds', { defaultValue: 'seconds' })}
            placeholder="0"
            min="0"
            max="60"
            value={num(s.search_min_delay_seconds, 0, true)}
            save={(raw) => set('search_min_delay_seconds', int(raw, 0))}
          />
        </Row>
        <Row
          field
          label={t('settings.common.sourcePanels.soulseek.minObservedLabel', {
            defaultValue: 'Minimum observed download speed',
          })}
          htmlFor="soulseek-min-observed-download-speed"
          help={t('settings.common.sourcePanels.soulseek.minObservedHelp', {
            defaultValue:
              'With Retry slow Soulseek downloads on, the next candidate is tried after about a minute below this speed. It reads the bytes that actually arrive, not the speed a peer advertises. The last candidate is always allowed to finish. 0 also turns it off.',
          })}
        >
          <DraftNumber
            store={store}
            id="soulseek-min-observed-download-speed"
            unit={t('settings.common.sourcePanels.unit.kbps', { defaultValue: 'KB/s' })}
            placeholder="250"
            min="0"
            step="50"
            value={num(s.min_observed_download_speed_kbps, 250, true)}
            save={(raw) => {
              // _cfgInt: blank or junk saves the default, 0 stays 0
              const n = parseInt(raw, 10);
              set('min_observed_download_speed_kbps', Number.isFinite(n) ? n : 250);
            }}
          />
        </Row>
        <Row
          field
          label={t('settings.common.sourcePanels.soulseek.downloadTimeoutLabel', {
            defaultValue: 'Download timeout',
          })}
          htmlFor="soulseek-download-timeout"
          help={t('settings.common.sourcePanels.soulseek.downloadTimeoutHelp', {
            defaultValue: 'Give up on a stuck download after this long.',
          })}
        >
          <DraftNumber
            store={store}
            id="soulseek-download-timeout"
            unit={t('settings.common.sourcePanels.unit.minutes', { defaultValue: 'minutes' })}
            placeholder="10"
            min="2"
            max="60"
            value={text(Math.round((Number(s.download_timeout) || 600) / 60))}
            // stored in seconds, shown in minutes
            save={(raw) => set('download_timeout', int(raw, 10) * 60)}
          />
        </Row>
        <Row
          field
          label={t('settings.common.sourcePanels.soulseek.loginWaitLabel', {
            defaultValue: 'Wait for the Soulseek login',
          })}
          htmlFor="soulseek-login-wait-minutes"
          help={t('settings.common.sourcePanels.soulseek.loginWaitHelp', {
            defaultValue:
              'When slskd loses its Soulseek login (a server ban, a reconnect), Soulseek downloads wait this long for it without using up their retries, then move on to your next source.',
          })}
          more={t('settings.common.sourcePanels.soulseek.loginWaitMore', {
            defaultValue: '0 never waits.',
          })}
        >
          <DraftNumber
            store={store}
            id="soulseek-login-wait-minutes"
            unit={t('settings.common.sourcePanels.unit.minutes', { defaultValue: 'minutes' })}
            placeholder="45"
            min="0"
            max="1440"
            value={num(s.login_wait_minutes, 45, true)}
            save={(raw) => {
              const n = parseInt(raw, 10);
              set('login_wait_minutes', Number.isFinite(n) && n >= 0 ? n : 45);
            }}
          />
        </Row>
        <Row
          label={t('settings.common.sourcePanels.soulseek.autoClearLabel', {
            defaultValue: 'Auto-clear slskd search history',
          })}
          htmlFor="soulseek-auto-clear-searches"
          help={t('settings.common.sourcePanels.soulseek.autoClearHelp', {
            defaultValue:
              "Cleans old searches out of slskd when there are more than 200. Turn it off to keep searches you ran by hand in slskd's list.",
          })}
        >
          <Switch
            id="soulseek-auto-clear-searches"
            checked={s.auto_clear_searches !== false}
            onChange={(event) => set('auto_clear_searches', event.target.checked)}
          />
        </Row>
        <Row
          field
          label={t('settings.common.sourcePanels.soulseek.cleanupScopeLabel', {
            defaultValue: 'slskd cleanup scope',
          })}
          htmlFor="soulseek-cleanup-scope"
          help={t('settings.common.sourcePanels.soulseek.cleanupScopeHelp', {
            defaultValue:
              "Which transfers and searches cleanup removes. Keep it on SoulSync's own if other apps (Lidarr, another SoulSync, slskd's own page) share this slskd. Everything clears every client's finished downloads and is only safe when SoulSync is the only one using it.",
          })}
        >
          <Select
            id="soulseek-cleanup-scope"
            value={s.cleanup_scope === 'all' ? 'all' : 'own'}
            onChange={(event) => set('cleanup_scope', event.target.value === 'all' ? 'all' : 'own')}
            options={[
              {
                value: 'own',
                label: t('settings.common.sourcePanels.soulseek.cleanupOwn', {
                  defaultValue: "Only SoulSync's own transfers",
                }),
              },
              {
                value: 'all',
                label: t('settings.common.sourcePanels.soulseek.cleanupAll', {
                  defaultValue: 'Everything in slskd',
                }),
              },
            ]}
          />
        </Row>
      </More>
    </Panel>
  );
}

/** the panels of one slot in #source-config-home, by part */
export function SourcePanels({ store, part }: SettingsTabProps) {
  if (part === 'soulseek') return <SoulseekPanel store={store} />;
  if (part === 'hifi') return <HifiPanel store={store} />;
  if (part === 'tidal-qobuz') {
    return (
      <>
        <TidalPanel store={store} />
        <QobuzPanel store={store} />
      </>
    );
  }
  if (part === 'deezer-soundcloud-lidarr') {
    return (
      <>
        <DeezerPanel store={store} />
        <SoundcloudPanel store={store} />
        <LidarrPanel store={store} />
      </>
    );
  }
  return null;
}
