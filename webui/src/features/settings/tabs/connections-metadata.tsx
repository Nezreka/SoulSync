/**
 * Connections, step 10a (SETTINGS_PORT.md): the primary metadata source
 * picker, the Library discography source under it, every Metadata service
 * card (Spotify, iTunes, Deezer, Discogs, Tidal, Qobuz, MusicBrainz,
 * Hydrabase) and System's Experimental switches, which the picker reads.
 *
 * The service cards are built on the settings parts (settings-bic phase 3):
 * connection fields first, a callback address as a quiet line to copy, sign-in
 * as the sheet's main action, rare things behind More. They sit in the hidden
 * API Configuration group until a tile opens one in the service sheet
 * (connections-services.tsx ServiceFrame).
 */

import {
  type ReactNode,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { createPortal } from 'react-dom';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsPayload, SettingsStore } from '../settings-store';

import {
  LIBRARY_DISCOGRAPHY_SOURCE_OPTIONS,
  normalizeLibraryDiscographySource,
} from '../library-discography-source';
import {
  ActionRow,
  Btn,
  Card,
  CopyButton,
  FieldNote,
  More,
  Note,
  NumberField,
  Row,
  SecretField,
  SectionLabel,
  Select,
  SheetField,
  SheetGroup,
  StatusWords,
  Switch,
  TextField,
  type Tone,
} from '../ui';
import {
  checkQobuzAuthStatus,
  hydrabaseLink,
  onQobuzAuth,
  type QobuzAuthState,
  jiosaavnOn,
  lockedMessage,
  musicbrainzKeys,
  musicbrainzRate,
  REDIRECT_DEFAULTS,
  savedSource,
  selectable,
  sourceKeys,
  sourceOptions,
  type StatusFrame,
  statusFrames,
} from './connections';
import { type CardActions, ServiceFrame } from './connections-services';
import { REDACTED_SECRET_SENTINEL, useDraft } from './parts';
import { secretNote, text, useSettings } from './source-panels';

type Section_ = Record<string, unknown>;

type Shell = Window & {
  showToast?: (message: string, type?: string, context?: string) => void;
  showLoadingOverlay?: (message?: string) => void;
  hideLoadingOverlay?: () => void;
  showConfirmDialog?: (options: { title: string; message: string }) => Promise<boolean>;
  saveSettings?: (quiet?: boolean) => Promise<void>;
  testConnection?: (service: string) => Promise<void>;
  refreshRateMonitorExperimentalVisibility?: () => void;
  renderEnrichmentRail?: () => void;
  _settingsAutosaveOff?: boolean;
};
const shell = () => window as Shell;
const toast = (message: string, type: string, context?: string) =>
  shell().showToast?.(message, type, context);

function useLoads(store: SettingsStore) {
  return useSyncExternalStore(store.subscribe, () => store.getState().loads);
}
export function useStatus(): StatusFrame | null {
  return useSyncExternalStore(statusFrames.subscribe, statusFrames.get);
}
function useHydrabase() {
  return useSyncExternalStore(hydrabaseLink.subscribe, hydrabaseLink.get);
}

const sec = (settings: SettingsPayload, name: string) => (settings[name] || {}) as Section_;

/** a change still waiting on autosave goes out first, so the server tests
 *  what is on screen (settings.js testConnection did this for its own save) */
async function flushFirst(store: SettingsStore) {
  if (shell()._settingsAutosaveOff !== true && store.hasPending()) await store.flush();
}

export async function testService(store: SettingsStore, service: string) {
  await flushFirst(store);
  await shell().testConnection?.(service);
}

/** settings.js syncMetadataSourceSelection: the server has already switched
 *  the source (a Spotify disconnect answers with its pick), so it is shown,
 *  not saved again */
export function syncMetadataSourceSelection(store: SettingsStore, source: string) {
  if (!source) return;
  store.assume('metadata', sourceKeys(source));
}

// ── the metadata source picker ──

function MetadataPicker({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const status = useStatus();
  const hydrabase = useHydrabase();
  const options = sourceOptions(settings, status, hydrabase);
  const shown = savedSource(settings);
  const lastValid = useRef(shown);
  const select = useRef<HTMLSelectElement>(null);

  /** settings.js sanitizeMetadataSourceSelection: a source that cannot be
   *  picked goes back to the last one that could, else Deezer */
  const fallbackFor = (source: string) => {
    const last = lastValid.current;
    return last && last !== source && selectable(last, settings, status) ? last : 'deezer';
  };

  // quietly, on each /status frame and each Discogs token edit. the page
  // saved the switch with its next save of anything; this saves it now
  useEffect(() => {
    if (!status) return;
    if (selectable(shown, settings, status)) {
      lastValid.current = shown;
      return;
    }
    const fallback = fallbackFor(shown);
    lastValid.current = fallback;
    store.patch('metadata', sourceKeys(fallback));
  });

  // a saved source whose option is not there (Hydrabase before its status
  // answers) shows nothing picked, as the page's select did
  useLayoutEffect(() => {
    const el = select.current;
    if (el && !options.some((o) => o.value === shown)) el.selectedIndex = -1;
  });

  function change(value: string) {
    if (selectable(value, settings, status)) {
      lastValid.current = value;
      store.patch('metadata', sourceKeys(value));
      return;
    }
    const fallback = fallbackFor(value);
    lastValid.current = fallback;
    if (fallback !== shown) store.patch('metadata', sourceKeys(fallback));
    toast(lockedMessage(value), 'warning');
  }

  return (
    <Row
      field
      label={t('settings.connections.metadata.sourceLabel', {
        defaultValue: 'Primary metadata source',
      })}
      htmlFor="metadata-fallback-source"
      help={t('settings.connections.metadata.sourceHelp', {
        defaultValue:
          'Spotify and Discogs need their account connected below before they can be picked.',
      })}
      more={HELP_BODY()}
    >
      <Select
        id="metadata-fallback-source"
        ref={select}
        value={shown}
        onChange={(event) => change(event.target.value)}
      >
        {options.map((o) => (
          <option key={o.value} value={o.value} title={o.title} data-unavailable={o.unavailable}>
            {o.label}
          </option>
        ))}
      </Select>
    </Row>
  );
}

const HELP_BODY = () => (
  <>
    {i18nT('settings.connections.metadata.helpIntro', {
      defaultValue: 'Where artist, album and track metadata comes from:',
    })}
    <ul>
      <li>
        <strong>Spotify</strong>
        {i18nT('settings.connections.metadata.helpSpotify', {
          defaultValue:
            ': official Spotify; connect your account with the Spotify tile under Services.',
        })}
      </li>
      <li>
        <strong>
          Spotify
          {i18nT('settings.connections.metadata.noAuthShort', { defaultValue: ' (no auth)' })}
        </strong>
        {i18nT('settings.connections.metadata.helpSpotifyNoAuth', {
          defaultValue:
            ': the same Spotify catalog with no account needed. It is unofficial and best-effort (it may break if Spotify changes its site) and cannot read your own library or playlists.',
        })}
      </li>
      <li>
        <strong>Deezer</strong>
        {i18nT('settings.connections.metadata.helpAnd', { defaultValue: ' and ' })}
        <strong>iTunes</strong>
        {i18nT('settings.connections.metadata.helpFreeNoAccount', {
          defaultValue: ': free, no account.',
        })}
      </li>
      <li>
        <strong>MusicBrainz</strong>
        {i18nT('settings.connections.metadata.helpMusicbrainz', {
          defaultValue:
            ': free; the public server allows 1 request a second. Set up a self-hosted server in the MusicBrainz tile under Services.',
        })}
      </li>
      <li>
        <strong>Discogs</strong>
        {i18nT('settings.connections.metadata.helpDiscogs', {
          defaultValue: ': needs a personal access token.',
        })}
      </li>
      <li>
        <strong>JioSaavn</strong>
        {i18nT('settings.connections.metadata.helpJiosaavn', {
          defaultValue:
            ': opt in under System, Experimental. Strong for Indian and Bollywood catalogs.',
        })}
      </li>
    </ul>
    {i18nT('settings.connections.metadata.helpTipPrefix', { defaultValue: 'Tip: pick ' })}
    <strong>
      Spotify{i18nT('settings.connections.metadata.noAuthShort', { defaultValue: ' (no auth)' })}
    </strong>
    {i18nT('settings.connections.metadata.helpTipRest', {
      defaultValue:
        ' and connect a real Spotify account later, and the official account is used normally; no-auth is only used while Spotify is rate-limited, then it switches back by itself.',
    })}
  </>
);

/** the Library discography source, which library-discography-source.ts
 *  used to slip in under the picker. it saves at once, on its own */
function DiscographyPicker({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const value = normalizeLibraryDiscographySource(
    sec(settings, 'metadata').library_discography_source,
  );
  const [busy, setBusy] = useState(false);

  async function change(raw: string) {
    const source = normalizeLibraryDiscographySource(raw);
    setBusy(true);
    try {
      const response = await fetch('/api/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ metadata: { library_discography_source: source } }),
      });
      const result = (await response.json()) as { success?: boolean; error?: string };
      if (!response.ok || result.success !== true)
        throw new Error(
          result.error ||
            t('settings.connections.metadata.saveFailedHttp', {
              defaultValue: 'Settings save failed with HTTP {{status}}',
              status: response.status,
            }),
        );
      store.assume('metadata', { library_discography_source: source });
      toast(
        t('settings.connections.metadata.discographySaved', {
          defaultValue: 'Library discography source saved',
        }),
        'success',
      );
    } catch (error) {
      console.error('Failed to save Library discography source:', error);
      toast(
        error instanceof Error
          ? error.message
          : t('settings.connections.metadata.discographySaveFailed', {
              defaultValue: 'Failed to save Library discography source',
            }),
        'error',
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <Row
      field
      id="library-discography-source-group"
      label={t('settings.connections.metadata.discographyLabel', {
        defaultValue: 'Library discography source',
      })}
      htmlFor="library-discography-source"
      help={t('settings.connections.metadata.discographyHelp', {
        defaultValue:
          'Controls album, EP and single catalogues shown in Library artist views. Automatic tries iTunes, then Deezer.',
      })}
    >
      <Select
        id="library-discography-source"
        value={value}
        disabled={busy}
        onChange={(event) => void change(event.target.value)}
        options={LIBRARY_DISCOGRAPHY_SOURCE_OPTIONS.map((o) => ({
          value: o.value,
          label: o.label,
        }))}
      />
    </Row>
  );
}

export function MetadataSourceGroup({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  return (
    <div data-ui="" data-music-only="">
      <SectionLabel
        title={t('settings.connections.metadata.sectionTitle', { defaultValue: 'Metadata source' })}
        hint={t('settings.connections.metadata.sectionHint', {
          defaultValue: 'Where artist, album and track details come from',
        })}
      />
      <Card id="stg-metadata-source">
        <MetadataPicker store={store} />
        <SpotifyStandIn store={store} />
        <DiscographyPicker store={store} />
      </Card>
    </div>
  );
}

/** #2486: what metadata comes from while Spotify is the primary source but
 *  unavailable (a rate-limit ban, a lost sign-in). '' keeps the first free
 *  source, Deezer, as before */
export const SPOTIFY_STAND_IN_OPTIONS = [
  {
    value: '',
    get label() {
      return i18nT('settings.connections.metadata.standInDeezer', {
        defaultValue: 'Deezer (as before)',
      });
    },
  },
  { value: 'itunes', label: 'iTunes' },
  { value: 'musicbrainz', label: 'MusicBrainz' },
] as const;

function SpotifyStandIn({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const meta = (settings.metadata || {}) as Record<string, unknown>;
  if (savedSource(settings) !== 'spotify') return null;
  const value =
    typeof meta.spotify_unavailable_source === 'string' ? meta.spotify_unavailable_source : '';
  return (
    <Row
      sub
      field
      label={t('settings.connections.metadata.standInLabel', {
        defaultValue: 'While Spotify is unavailable',
      })}
      htmlFor="metadata-spotify-stand-in"
      help={t('settings.connections.metadata.standInHelp', {
        defaultValue:
          'During a Spotify rate limit or after its sign-in lapses, metadata comes from this source until Spotify is back. The switch is noted in the log.',
      })}
    >
      <Select
        id="metadata-spotify-stand-in"
        value={value}
        onChange={(event) =>
          store.set('metadata', 'spotify_unavailable_source', event.target.value)
        }
        options={SPOTIFY_STAND_IN_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
      />
    </Row>
  );
}

// ── the service cards ──

/** a music service's card (connections-services.tsx ServiceFrame) */
export function ServiceCard({
  service,
  colour,
  title,
  id,
  extra,
  test,
  primary,
  children,
}: {
  service: string;
  colour: string;
  title: string;
  id?: string;
  extra?: Record<string, string>;
  /** the sheet's Test: the same request the card's own button sent */
  test?: () => unknown;
  /** the sheet's main action, in place of Done (Authenticate) */
  primary?: CardActions['primary'];
  children: ReactNode;
}) {
  return (
    <ServiceFrame
      service={service}
      order={CARD_ORDER.indexOf(service)}
      colour={colour}
      title={title}
      id={id}
      extra={extra}
      test={test}
      primary={primary}
    >
      {children}
    </ServiceFrame>
  );
}

/** the music cards in page order (each part's cards keep it at home) */
const CARD_ORDER = [
  'spotify',
  'itunes',
  'deezer',
  'discogs',
  'tidal',
  'qobuz',
  'concerts',
  'lastfm',
  'genius',
  'pollinations',
  'artist-fanart',
  'musicbrainz',
  'acoustid',
  'listenbrainz',
  'hydrabase',
];

/** a text field for one key, as settings.js loaded it (`|| ''`) */
export function useText(store: SettingsStore, section: string, key: string) {
  const settings = useSettings(store);
  return {
    value: text(sec(settings, section)[key] || ''),
    onChange: (value: string) => store.set(section, key, value),
  };
}

/** a redirect uri: the saved one, else the default, once loaded; its copy
 *  button copies what is typed (or the default when it is emptied) */
function useRedirect({
  store,
  section,
  id,
}: {
  store: SettingsStore;
  section: keyof typeof REDIRECT_DEFAULTS;
  id: string;
}) {
  const settings = useSettings(store);
  const loads = useLoads(store);
  const fallback = REDIRECT_DEFAULTS[section];
  const value = loads ? text(sec(settings, section).redirect_uri || fallback) : '';
  // what was typed stays on screen, an emptied field too: the page filled the
  // default once, on load, and showed what was typed after it
  const draft = useDraft(value, (raw) => store.set(section, 'redirect_uri', raw));
  useEffect(() => draft.reset(), [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  return {
    input: (
      <TextField
        full
        mono
        id={`${id}-redirect-uri`}
        placeholder={fallback}
        value={draft.value}
        onChange={(event) => draft.onChange(event.target.value)}
        trailing={<CopyButton value={draft.value || fallback} />}
      />
    ),
  };
}

/** settings.js authenticateSpotify / Tidal / Deezer: save everything, then
 *  open the service's sign-in */
async function authenticate(name: string, path: string, errorContext?: string) {
  const w = shell();
  try {
    w.showLoadingOverlay?.(
      i18nT('settings.connections.metadata.authSaving', {
        defaultValue: 'Saving credentials and starting {{name}} authentication...',
        name,
      }),
    );
    await w.saveSettings?.();
    toast(
      i18nT('settings.connections.metadata.authStarted', {
        defaultValue: '{{name}} authentication started',
        name,
      }),
      'success',
    );
    const opened = window.open(path, '_blank');
    if (name === 'Spotify')
      (window as Window & { _spotifyAuthWindow?: unknown })._spotifyAuthWindow = opened;
  } catch (error) {
    console.error(`Error authenticating ${name}:`, error);
    toast(
      i18nT('settings.connections.metadata.authStartFailed', {
        defaultValue: 'Failed to start {{name}} authentication',
        name,
      }),
      'error',
      errorContext,
    );
  } finally {
    w.hideLoadingOverlay?.();
  }
}

/** a link out, in the help line */
function Out({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noreferrer">
      {children}
    </a>
  );
}

function SpotifyCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const status = useStatus();
  const id = useText(store, 'spotify', 'client_id');
  const secret = useText(store, 'spotify', 'client_secret');
  const redirect = useRedirect({ store, section: 'spotify', id: 'spotify' });
  const meta = sec(settings, 'metadata');
  const enrich = loads ? meta.spotify_free_enrichment !== false : false;
  const signedIn = status?.spotify?.authenticated === true;

  async function disconnect() {
    const w = shell();
    if (
      !(await w.showConfirmDialog?.({
        title: t('settings.connections.metadata.spotifyDisconnectTitle', {
          defaultValue: 'Disconnect Spotify',
        }),
        message: t('settings.connections.metadata.spotifyDisconnectMessage', {
          defaultValue:
            'Disconnect Spotify? Spotify-specific actions will stop until you reauthenticate.',
        }),
      }))
    )
      return;
    try {
      w.showLoadingOverlay?.(
        t('settings.connections.metadata.spotifyDisconnecting', {
          defaultValue: 'Disconnecting Spotify...',
        }),
      );
      const response = await fetch('/api/spotify/disconnect', { method: 'POST' });
      const data = (await response.json()) as {
        success?: boolean;
        message?: string;
        error?: string;
        source?: string;
      };
      if (data.success) {
        toast(
          data.message ||
            t('settings.connections.metadata.spotifyDisconnected', {
              defaultValue: 'Spotify disconnected.',
            }),
          'success',
        );
        syncMetadataSourceSelection(store, data.source || 'deezer');
        await Promise.resolve(w.fetchAndUpdateServiceStatus?.());
      } else {
        toast(
          t('settings.connections.metadata.disconnectFailed', {
            defaultValue: 'Failed to disconnect: {{error}}',
            error: data.error,
          }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error disconnecting Spotify:', error);
      toast(
        t('settings.connections.metadata.spotifyDisconnectFailed', {
          defaultValue: 'Failed to disconnect Spotify',
        }),
        'error',
      );
    } finally {
      w.hideLoadingOverlay?.();
    }
  }

  return (
    <ServiceCard
      service="spotify"
      colour="#1DB954"
      title={t('settings.connections.metadata.spotifyTitle', {
        defaultValue: 'Spotify (Metadata, playlists and your followed artists)',
      })}
      test={() => testService(store, 'spotify')}
      primary={{
        label: signedIn
          ? t('settings.connections.metadata.signInAgain', { defaultValue: 'Sign in again' })
          : t('settings.connections.metadata.authenticate', { defaultValue: 'Authenticate' }),
        id: 'spotify-auth-btn',
        onClick: () => authenticate('Spotify', '/auth/spotify', 'gs-connecting'),
      }}
    >
      <SheetGroup
        title={t('settings.connections.metadata.spotifyAppGroup', {
          defaultValue: 'Your Spotify app',
        })}
      />
      <SheetField
        label={t('settings.connections.metadata.clientId', { defaultValue: 'Client ID' })}
        htmlFor="spotify-client-id"
        help={secretNote(id.value)}
      >
        <SecretField
          id="spotify-client-id"
          placeholder={t('settings.connections.metadata.spotifyClientIdPlaceholder', {
            defaultValue: 'Spotify Client ID',
          })}
          value={id.value}
          onChange={id.onChange}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.metadata.clientSecret', { defaultValue: 'Client secret' })}
        htmlFor="spotify-client-secret"
        help={secretNote(secret.value)}
      >
        <SecretField
          id="spotify-client-secret"
          placeholder={t('settings.connections.metadata.spotifyClientSecretPlaceholder', {
            defaultValue: 'Spotify Client Secret',
          })}
          value={secret.value}
          onChange={secret.onChange}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.metadata.redirectUri', { defaultValue: 'Redirect URI' })}
        htmlFor="spotify-redirect-uri"
        help={t('settings.connections.metadata.spotifyRedirectHelp', {
          defaultValue:
            "Add this address to your Spotify app's Redirect URIs in the Spotify Developer Dashboard. Leave it as it is unless SoulSync runs on another machine.",
        })}
      >
        {redirect.input}
      </SheetField>
      <More
        label={t('settings.connections.metadata.nasMoreLabel', {
          defaultValue: 'On a NAS or remote server?',
        })}
        names={t('settings.connections.metadata.nasMoreNames', {
          defaultValue: 'Spotify needs HTTPS there',
        })}
      >
        <FieldNote>
          {t('settings.connections.metadata.spotifyHttpsNote', {
            defaultValue:
              'Spotify needs HTTPS for any address that is not this machine. On a NAS or remote server, put an HTTPS proxy address in Redirect URI above instead (Help and Docs, Getting started).',
          })}
        </FieldNote>
      </More>
      <ActionRow
        label={t('settings.connections.metadata.signedIn', { defaultValue: 'Signed in' })}
        help={t('settings.connections.metadata.spotifySignedInHelp', {
          defaultValue: 'Disconnecting stops Spotify-specific actions until you sign in again.',
        })}
        hidden={!signedIn}
      >
        <Btn small id="spotify-disconnect-btn" hidden={!signedIn} onClick={() => void disconnect()}>
          {t('settings.connections.metadata.disconnect', { defaultValue: 'Disconnect' })}
        </Btn>
      </ActionRow>
      <SheetGroup
        title={t('settings.connections.metadata.optionsGroup', { defaultValue: 'Options' })}
      />
      <Row
        label={t('settings.connections.metadata.enrichLabel', {
          defaultValue: 'Use Spotify (no auth) for background enrichment',
        })}
        htmlFor="metadata-spotify-free-enrichment"
        help={t('settings.connections.metadata.enrichHelp', {
          defaultValue: 'Keeps bulk enrichment off your connected account.',
        })}
        more={ENRICH_HELP()}
      >
        <Switch
          id="metadata-spotify-free-enrichment"
          checked={enrich}
          onChange={(event) =>
            store.set('metadata', 'spotify_free_enrichment', event.target.checked)
          }
        />
      </Row>
    </ServiceCard>
  );
}

const ENRICH_HELP = () => (
  <>
    {i18nT('settings.connections.metadata.enrichMore', {
      defaultValue:
        'Runs the background metadata enrichment on the no-auth Spotify source instead of this connected account. That keeps bulk enrichment off your official API quota (and away from rate-limit bans), so your account is kept for searches and playlist sync. ',
    })}
    <strong>
      {i18nT('settings.connections.metadata.enrichMoreDefault', {
        defaultValue: 'On by default.',
      })}
    </strong>
    {i18nT('settings.connections.metadata.enrichMoreAfter', {
      defaultValue:
        ' Turn it off to enrich through your connected account instead. Works with no account connected too. The no-auth source cannot supply artist genres.',
    })}
  </>
);

const ITUNES_COUNTRIES: Array<{ value: string; label: string }> = [
  {
    value: 'US',
    get label() {
      return i18nT('settings.connections.metadata.countryUS', {
        defaultValue: 'United States (US)',
      });
    },
  },
  {
    value: 'GB',
    get label() {
      return i18nT('settings.connections.metadata.countryGB', {
        defaultValue: 'United Kingdom (GB)',
      });
    },
  },
  {
    value: 'CA',
    get label() {
      return i18nT('settings.connections.metadata.countryCA', {
        defaultValue: 'Canada (CA)',
      });
    },
  },
  {
    value: 'AU',
    get label() {
      return i18nT('settings.connections.metadata.countryAU', {
        defaultValue: 'Australia (AU)',
      });
    },
  },
  {
    value: 'DE',
    get label() {
      return i18nT('settings.connections.metadata.countryDE', {
        defaultValue: 'Germany (DE)',
      });
    },
  },
  {
    value: 'FR',
    get label() {
      return i18nT('settings.connections.metadata.countryFR', {
        defaultValue: 'France (FR)',
      });
    },
  },
  {
    value: 'JP',
    get label() {
      return i18nT('settings.connections.metadata.countryJP', {
        defaultValue: 'Japan (JP)',
      });
    },
  },
  {
    value: 'KR',
    get label() {
      return i18nT('settings.connections.metadata.countryKR', {
        defaultValue: 'South Korea (KR)',
      });
    },
  },
  {
    value: 'BR',
    get label() {
      return i18nT('settings.connections.metadata.countryBR', {
        defaultValue: 'Brazil (BR)',
      });
    },
  },
  {
    value: 'SE',
    get label() {
      return i18nT('settings.connections.metadata.countrySE', {
        defaultValue: 'Sweden (SE)',
      });
    },
  },
  {
    value: 'NL',
    get label() {
      return i18nT('settings.connections.metadata.countryNL', {
        defaultValue: 'Netherlands (NL)',
      });
    },
  },
  {
    value: 'IT',
    get label() {
      return i18nT('settings.connections.metadata.countryIT', {
        defaultValue: 'Italy (IT)',
      });
    },
  },
  {
    value: 'ES',
    get label() {
      return i18nT('settings.connections.metadata.countryES', {
        defaultValue: 'Spain (ES)',
      });
    },
  },
  {
    value: 'MX',
    get label() {
      return i18nT('settings.connections.metadata.countryMX', {
        defaultValue: 'Mexico (MX)',
      });
    },
  },
  {
    value: 'IN',
    get label() {
      return i18nT('settings.connections.metadata.countryIN', {
        defaultValue: 'India (IN)',
      });
    },
  },
  {
    value: 'RU',
    get label() {
      return i18nT('settings.connections.metadata.countryRU', {
        defaultValue: 'Russia (RU)',
      });
    },
  },
];

function ItunesCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const country = text(sec(settings, 'itunes').country || 'US');
  return (
    <ServiceCard
      service="itunes"
      colour="#fc3c44"
      title="iTunes / Apple Music"
      test={() => testService(store, 'itunes')}
    >
      <Note info>
        {t('settings.connections.metadata.itunesNote', {
          defaultValue: 'No key needed. iTunes answers searches as it is.',
        })}
      </Note>
      <Row
        label={t('settings.connections.metadata.itunesCountryLabel', {
          defaultValue: 'Storefront country',
        })}
        htmlFor="itunes-country"
        field
        help={t('settings.connections.metadata.itunesCountryHelp', {
          defaultValue:
            'The Apple Music storefront searched first. Albums only sold in another region are looked for in the other storefronts too.',
        })}
      >
        <Select
          id="itunes-country"
          value={country}
          onChange={(event) => store.set('itunes', 'country', event.target.value || 'US')}
          options={ITUNES_COUNTRIES.map((o) => ({ value: o.value, label: o.label }))}
        />
      </Row>
    </ServiceCard>
  );
}

function DeezerCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const appId = useText(store, 'deezer', 'app_id');
  const appSecret = useText(store, 'deezer', 'app_secret');
  const redirect = useRedirect({ store, section: 'deezer', id: 'deezer' });
  // the same token as the Deezer source panel (deezer_download.arl)
  const arl = text(sec(settings, 'deezer_download').arl || '');

  // the card holds two logins: the oauth app (favorites, playlists) and an
  // ARL (playlists + downloads). each has its own check: run both, say both
  async function test() {
    if (!arl.trim()) return testService(store, 'deezer');
    // an untouched field holds the mask: empty tests the saved one (#870)
    const sent = arl === REDACTED_SECRET_SENTINEL ? '' : arl;
    const w = shell();
    try {
      await flushFirst(store);
      w.showLoadingOverlay?.(
        t('settings.connections.metadata.deezerTesting', {
          defaultValue: 'Testing Deezer connection...',
        }),
      );
      const post = (url: string, body: unknown) =>
        fetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        })
          .then((r) => r.json() as Promise<Section_>)
          .catch(
            () =>
              ({
                success: false,
                error: t('settings.connections.metadata.requestFailed', {
                  defaultValue: 'request failed',
                }),
              }) as Section_,
          );
      const [api, arlRes] = await Promise.all([
        post('/api/test-connection', { service: 'deezer' }),
        post('/api/deezer-download/test', { arl: sent }),
      ]);
      const apiMsg = api.success
        ? text(api.message) ||
          t('settings.connections.metadata.deezerReachable', {
            defaultValue: 'Deezer reachable',
          })
        : t('settings.connections.metadata.deezerFailed', {
            defaultValue: 'Deezer failed: {{error}}',
            error: text(api.error),
          });
      const arlUser =
        text(arlRes.user) ||
        t('settings.connections.metadata.unknown', { defaultValue: 'Unknown' });
      const arlTier =
        text(arlRes.tier) || t('settings.connections.metadata.freeTier', { defaultValue: 'Free' });
      const arlError =
        text(arlRes.error) ||
        t('settings.connections.metadata.arlRejected', { defaultValue: 'rejected' });
      const arlMsg = arlRes.success
        ? t('settings.connections.metadata.arlStatus', {
            defaultValue: 'ARL: {{user}} ({{tier}})',
            user: arlUser,
            tier: arlTier,
          })
        : t('settings.connections.metadata.arlFailed', {
            defaultValue: 'ARL failed: {{error}}',
            error: arlError,
          });
      const ok = !!api.success && !!arlRes.success;
      const warned = text(api.message).trim().startsWith('⚠');
      toast(
        `${apiMsg} · ${arlMsg}`,
        !ok ? 'error' : warned ? 'warning' : 'success',
        ok ? undefined : 'gs-connecting',
      );
    } finally {
      w.hideLoadingOverlay?.();
    }
  }

  return (
    <ServiceCard
      service="deezer"
      colour="#A238FF"
      title={t('settings.connections.metadata.deezerTitle', {
        defaultValue: 'Deezer (Favorites & Playlists)',
      })}
      test={test}
      primary={{
        label: t('settings.connections.metadata.authenticate', { defaultValue: 'Authenticate' }),
        id: 'deezer-auth-btn',
        onClick: () => authenticate('Deezer', '/auth/deezer'),
      }}
    >
      <Note info>
        {t('settings.connections.metadata.deezerNote', {
          defaultValue:
            'Searches work with no key. Sign in with your own Deezer app for favorites and playlists, or use an ARL token below for playlists and downloads.',
        })}
      </Note>
      <SheetGroup
        title={t('settings.connections.metadata.deezerAppGroup', {
          defaultValue: 'Your Deezer app',
        })}
      />
      <SheetField
        label={t('settings.connections.metadata.appId', { defaultValue: 'App ID' })}
        htmlFor="deezer-app-id"
        help={secretNote(appId.value)}
      >
        <SecretField
          id="deezer-app-id"
          placeholder={t('settings.connections.metadata.deezerAppIdPlaceholder', {
            defaultValue: 'Deezer App ID',
          })}
          value={appId.value}
          onChange={appId.onChange}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.metadata.appSecret', { defaultValue: 'App secret' })}
        htmlFor="deezer-app-secret"
        help={secretNote(appSecret.value)}
      >
        <SecretField
          id="deezer-app-secret"
          placeholder={t('settings.connections.metadata.deezerAppSecretPlaceholder', {
            defaultValue: 'Deezer App Secret',
          })}
          value={appSecret.value}
          onChange={appSecret.onChange}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.metadata.redirectUri', { defaultValue: 'Redirect URI' })}
        htmlFor="deezer-redirect-uri"
        help={t('settings.connections.metadata.deezerRedirectHelp', {
          defaultValue: 'Add this address to your Deezer app at developers.deezer.com.',
        })}
      >
        {redirect.input}
      </SheetField>
      <SheetGroup
        title={t('settings.connections.metadata.deezerArlGroup', {
          defaultValue: 'Or an ARL token',
        })}
      />
      <SheetField
        label={t('settings.connections.metadata.arlLabel', { defaultValue: 'ARL token' })}
        htmlFor="deezer-connection-arl"
        help={secretNote(
          arl,
          t('settings.connections.metadata.arlHelp', {
            defaultValue: 'Playlist access and downloads, with no Deezer app needed.',
          }),
        )}
        more={
          <>
            {t('settings.connections.metadata.deezerArlMorePrefix', {
              defaultValue: 'Sign in at ',
            })}
            <Out href="https://www.deezer.com">deezer.com</Out>
            {t('settings.connections.metadata.deezerArlMoreMid', {
              defaultValue: ', open DevTools (F12), then Application, Cookies, and copy the ',
            })}
            <code>arl</code>
            {t('settings.connections.metadata.deezerArlMoreAfter', {
              defaultValue: ' value. It is the same token as the Deezer download source.',
            })}
          </>
        }
      >
        <SecretField
          id="deezer-connection-arl"
          placeholder={t('settings.connections.metadata.deezerArlPlaceholder', {
            defaultValue: 'Paste your ARL cookie token here',
          })}
          value={arl}
          onChange={(value) => store.set('deezer_download', 'arl', value)}
        />
      </SheetField>
    </ServiceCard>
  );
}

function DiscogsCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const token = useText(store, 'discogs', 'token');
  return (
    <ServiceCard
      service="discogs"
      colour="#e0d4b8"
      title="Discogs"
      test={() => testService(store, 'discogs')}
    >
      <SheetField
        label={t('settings.connections.metadata.discogsTokenLabel', {
          defaultValue: 'Personal access token',
        })}
        htmlFor="discogs-token"
        help={secretNote(
          token.value,
          t('settings.connections.metadata.discogsTokenHelp', {
            defaultValue: 'Free, no app needed: Generate new token in Discogs Developer Settings.',
          }),
        )}
        more={
          <>
            {t('settings.connections.metadata.discogsMorePrefix', { defaultValue: 'Get it from' })}{' '}
            <Out href="https://www.discogs.com/settings/developers">
              {t('settings.connections.metadata.discogsDevSettings', {
                defaultValue: 'Discogs Developer Settings',
              })}
            </Out>{' '}
            {t('settings.connections.metadata.discogsMoreRest', {
              defaultValue:
                'with Generate new token. No app registration needed. It gives 60 requests a minute and cover art in search results.',
            })}
          </>
        }
      >
        <SecretField
          id="discogs-token"
          placeholder={t('settings.connections.metadata.discogsTokenPlaceholder', {
            defaultValue: 'Discogs Personal Access Token',
          })}
          value={token.value}
          onChange={token.onChange}
        />
      </SheetField>
    </ServiceCard>
  );
}

function TidalCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const id = useText(store, 'tidal', 'client_id');
  const secret = useText(store, 'tidal', 'client_secret');
  const redirect = useRedirect({ store, section: 'tidal', id: 'tidal' });

  // clears the saved token: for when re-authenticating does not pick up
  // newly added scopes. Authenticate again afterwards for a clean grant
  async function disconnect() {
    const w = shell();
    if (
      !(await w.showConfirmDialog?.({
        title: t('settings.connections.metadata.tidalDisconnectTitle', {
          defaultValue: 'Disconnect Tidal',
        }),
        message: t('settings.connections.metadata.tidalDisconnectMessage', {
          defaultValue:
            "Disconnect Tidal? The saved token is cleared and you'll need to authenticate again.",
        }),
      }))
    )
      return;
    try {
      w.showLoadingOverlay?.(
        t('settings.connections.metadata.tidalDisconnecting', {
          defaultValue: 'Disconnecting Tidal...',
        }),
      );
      const resp = await fetch('/api/tidal/disconnect', { method: 'POST' });
      const data = (await resp.json()) as { success?: boolean; error?: string };
      if (resp.ok && data.success) {
        toast(
          t('settings.connections.metadata.tidalDisconnected', {
            defaultValue:
              'Tidal disconnected. Click Authenticate to reconnect with current scopes.',
          }),
          'success',
        );
      } else {
        const detail =
          data.error ||
          t('settings.connections.metadata.unknownError', { defaultValue: 'unknown error' });
        toast(
          t('settings.connections.metadata.tidalDisconnectFailed', {
            defaultValue: 'Disconnect failed: {{error}}',
            error: detail,
          }),
          'error',
        );
      }
    } catch (error) {
      console.error('Error disconnecting Tidal:', error);
      toast(
        t('settings.connections.metadata.tidalDisconnectCatch', {
          defaultValue: 'Failed to disconnect Tidal',
        }),
        'error',
      );
    } finally {
      w.hideLoadingOverlay?.();
    }
  }

  return (
    <ServiceCard
      service="tidal"
      colour="#ff6600"
      title={t('settings.connections.metadata.tidalTitle', {
        defaultValue: 'Tidal (Playlists & Metadata)',
      })}
      test={() => testService(store, 'tidal')}
      primary={{
        label: t('settings.connections.metadata.authenticate', { defaultValue: 'Authenticate' }),
        id: 'tidal-auth-btn',
        onClick: () => authenticate('Tidal', '/auth/tidal'),
      }}
    >
      <SheetGroup
        title={t('settings.connections.metadata.tidalAppGroup', { defaultValue: 'Your Tidal app' })}
      />
      <SheetField
        label={t('settings.connections.metadata.clientId', { defaultValue: 'Client ID' })}
        htmlFor="tidal-client-id"
        help={secretNote(id.value)}
      >
        <SecretField
          id="tidal-client-id"
          placeholder={t('settings.connections.metadata.tidalClientIdPlaceholder', {
            defaultValue: 'Tidal Client ID',
          })}
          value={id.value}
          onChange={id.onChange}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.metadata.clientSecret', { defaultValue: 'Client secret' })}
        htmlFor="tidal-client-secret"
        help={secretNote(secret.value)}
      >
        <SecretField
          id="tidal-client-secret"
          placeholder={t('settings.connections.metadata.tidalClientSecretPlaceholder', {
            defaultValue: 'Tidal Client Secret',
          })}
          value={secret.value}
          onChange={secret.onChange}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.metadata.redirectUri', { defaultValue: 'Redirect URI' })}
        htmlFor="tidal-redirect-uri"
        help={t('settings.connections.metadata.tidalRedirectHelp', {
          defaultValue: "Add this address to your Tidal app's configuration.",
        })}
      >
        {redirect.input}
      </SheetField>
      <ActionRow
        label={t('settings.connections.metadata.tidalStartOverLabel', {
          defaultValue: 'Start over',
        })}
        help={t('settings.connections.metadata.tidalStartOverHelp', {
          defaultValue:
            'Clears the saved token, for when signing in again does not pick up new permissions. Authenticate afterwards.',
        })}
      >
        <Btn small id="tidal-disconnect-btn" onClick={() => void disconnect()}>
          {t('settings.connections.metadata.disconnect', { defaultValue: 'Disconnect' })}
        </Btn>
      </ActionRow>
    </ServiceCard>
  );
}

// ── Qobuz ──

type QobuzAuth = QobuzAuthState;

type Said = { text: string; tone?: Tone };

function QobuzCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const [auth, setAuth] = useState<QobuzAuth | null>(null);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [token, setToken] = useState('');
  const [login, setLogin] = useState<{ busy: boolean; said: Said }>({
    busy: false,
    said: { text: '' },
  });
  const [byToken, setByToken] = useState<{ busy: boolean; said: Said }>({
    busy: false,
    said: { text: '' },
  });

  useEffect(() => onQobuzAuth(setAuth), []);

  async function connect() {
    const address = email.trim();
    if (!address || !password) {
      toast(
        t('settings.connections.metadata.qobuzNeedEmailPassword', {
          defaultValue: 'Please enter your Qobuz email and password',
        }),
        'warning',
      );
      return;
    }
    setLogin({ busy: true, said: { text: '' } });
    let said: Said = { text: '' };
    try {
      const resp = await fetch('/api/qobuz/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: address, password }),
      });
      const data = (await resp.json()) as { success?: boolean; error?: string };
      if (data.success) {
        toast(
          t('settings.connections.metadata.qobuzConnected', {
            defaultValue: 'Qobuz connected successfully!',
          }),
          'success',
        );
        setPassword('');
        void checkQobuzAuthStatus();
      } else {
        said = {
          text:
            data.error ||
            t('settings.connections.metadata.loginFailed', { defaultValue: 'Login failed' }),
          tone: 'bad',
        };
        toast(
          data.error ||
            t('settings.connections.metadata.qobuzLoginFailed', {
              defaultValue: 'Qobuz login failed',
            }),
          'error',
        );
      }
    } catch (error) {
      console.error('Qobuz login error:', error);
      said = {
        text: t('settings.connections.metadata.connectionError', {
          defaultValue: 'Connection error',
        }),
        tone: 'bad',
      };
      toast(
        t('settings.connections.metadata.qobuzConnectFailed', {
          defaultValue: 'Failed to connect to Qobuz',
        }),
        'error',
      );
    } finally {
      setLogin({ busy: false, said });
    }
  }

  async function connectToken() {
    const value = token.trim();
    if (!value) {
      toast(
        t('settings.connections.metadata.qobuzNeedToken', {
          defaultValue: 'Please paste your Qobuz auth token',
        }),
        'warning',
      );
      return;
    }
    setByToken({ busy: true, said: { text: '' } });
    let said: Said = { text: '' };
    try {
      const resp = await fetch('/api/qobuz/auth/token', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: value }),
      });
      const data = (await resp.json()) as { success?: boolean; error?: string };
      if (data.success) {
        toast(
          t('settings.connections.metadata.qobuzTokenConnected', {
            defaultValue: 'Qobuz connected via token!',
          }),
          'success',
        );
        setToken('');
        void checkQobuzAuthStatus();
      } else {
        said = {
          text:
            data.error ||
            t('settings.connections.metadata.tokenLoginFailed', {
              defaultValue: 'Token login failed',
            }),
          tone: 'bad',
        };
        toast(
          data.error ||
            t('settings.connections.metadata.qobuzTokenLoginFailed', {
              defaultValue: 'Qobuz token login failed',
            }),
          'error',
        );
      }
    } catch (error) {
      console.error('Qobuz token login error:', error);
      said = {
        text: t('settings.connections.metadata.connectionError', {
          defaultValue: 'Connection error',
        }),
        tone: 'bad',
      };
      toast(
        t('settings.connections.metadata.qobuzConnectFailed', {
          defaultValue: 'Failed to connect to Qobuz',
        }),
        'error',
      );
    } finally {
      setByToken({ busy: false, said });
    }
  }

  async function logout() {
    try {
      await fetch('/api/qobuz/auth/logout', { method: 'POST' });
      toast(
        t('settings.connections.metadata.qobuzDisconnected', {
          defaultValue: 'Qobuz disconnected',
        }),
        'success',
      );
      void checkQobuzAuthStatus();
    } catch (error) {
      console.error('Qobuz logout error:', error);
    }
  }

  const user = auth?.user || {};
  const loggedIn = !!auth?.authenticated;
  const displayName =
    user.display_name ||
    t('settings.connections.metadata.qobuzUser', { defaultValue: 'Qobuz User' });
  const subscription =
    user.subscription || t('settings.connections.metadata.qobuzActive', { defaultValue: 'Active' });
  const connectedAs = t('settings.connections.metadata.qobuzConnectedAs', {
    defaultValue: 'Connected: {{name}} ({{subscription}})',
    name: displayName,
    subscription,
  });
  return (
    <ServiceCard
      service="qobuz"
      colour="#4285f4"
      title={t('settings.connections.metadata.qobuzTitle', {
        defaultValue: 'Qobuz (Metadata & Enrichment)',
      })}
      test={() => testService(store, 'qobuz')}
    >
      <Note info>
        {t('settings.connections.metadata.qobuzNote', {
          defaultValue:
            'Metadata enrichment (ISRC, labels, copyright). Also used for downloads when Qobuz is one of your download sources.',
        })}
      </Note>
      <ActionRow
        id="qobuz-connection-logged-in"
        label={t('settings.connections.metadata.signedIn', { defaultValue: 'Signed in' })}
        help={<span id="qobuz-connection-user-info">{loggedIn ? connectedAs : ''}</span>}
        hidden={!loggedIn}
      >
        <Btn small onClick={() => void logout()}>
          {t('settings.connections.metadata.disconnect', { defaultValue: 'Disconnect' })}
        </Btn>
      </ActionRow>
      <div id="qobuz-connection-form" hidden={!!auth && loggedIn}>
        <SheetGroup
          title={t('settings.connections.metadata.signInGroup', { defaultValue: 'Sign in' })}
        />
        <SheetField
          label={t('settings.connections.metadata.emailLabel', { defaultValue: 'Email' })}
          htmlFor="qobuz-connection-email"
        >
          <TextField
            full
            type="email"
            id="qobuz-connection-email"
            placeholder={t('settings.connections.metadata.qobuzEmailPlaceholder', {
              defaultValue: 'Qobuz email',
            })}
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </SheetField>
        <SheetField
          label={t('settings.connections.metadata.passwordLabel', { defaultValue: 'Password' })}
          htmlFor="qobuz-connection-password"
        >
          <TextField
            full
            type="password"
            id="qobuz-connection-password"
            placeholder={t('settings.connections.metadata.qobuzPasswordPlaceholder', {
              defaultValue: 'Qobuz password',
            })}
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </SheetField>
        <ActionRow
          label={t('settings.connections.metadata.qobuzSignInWithThese', {
            defaultValue: 'Sign in with these',
          })}
          help={t('settings.connections.metadata.qobuzPasswordHelp', {
            defaultValue: 'Your password is sent to Qobuz once, not kept.',
          })}
        >
          <StatusWords id="qobuz-connection-status" tone={login.said.tone} live>
            {login.said.text}
          </StatusWords>
          <Btn
            small
            kind="primary"
            id="qobuz-connection-login-btn"
            busy={login.busy}
            onClick={() => void connect()}
          >
            {login.busy
              ? t('settings.connections.metadata.connecting', { defaultValue: 'Connecting...' })
              : t('settings.connections.metadata.qobuzConnectButton', {
                  defaultValue: 'Connect Qobuz',
                })}
          </Btn>
        </ActionRow>
      </div>
      <More
        label={t('settings.connections.metadata.qobuzTokenMoreLabel', {
          defaultValue: 'Sign in with a token instead',
        })}
        names={t('settings.connections.metadata.qobuzTokenMoreNames', {
          defaultValue: 'when the email sign-in asks for a CAPTCHA',
        })}
      >
        <SheetField
          label={t('settings.connections.metadata.qobuzAuthTokenLabel', {
            defaultValue: 'Auth token',
          })}
          htmlFor="qobuz-connection-token"
          help={t('settings.connections.metadata.qobuzAuthTokenHelp', {
            defaultValue: 'If the email sign-in fails on a CAPTCHA, paste your token here.',
          })}
          more={
            <>
              {t('settings.connections.metadata.qobuzTokenMorePrefix', {
                defaultValue: 'Sign in at ',
              })}
              <Out href="https://play.qobuz.com">play.qobuz.com</Out>
              {t('settings.connections.metadata.qobuzTokenMoreMid', {
                defaultValue: ', open DevTools (F12), the Network tab, find a request to ',
              })}
              <code>www.qobuz.com/api.json</code>
              {t('settings.connections.metadata.qobuzTokenMoreAnd', {
                defaultValue: ', and copy the ',
              })}
              <code>X-User-Auth-Token</code>
              {t('settings.connections.metadata.qobuzTokenMoreAfter', {
                defaultValue: ' request header.',
              })}
            </>
          }
        >
          <TextField
            full
            type="password"
            id="qobuz-connection-token"
            placeholder={t('settings.connections.metadata.qobuzTokenPlaceholder', {
              defaultValue: 'Paste your Qobuz auth token here',
            })}
            value={token}
            onChange={(event) => setToken(event.target.value)}
          />
        </SheetField>
        <ActionRow
          label={t('settings.connections.metadata.qobuzSignInWithToken', {
            defaultValue: 'Sign in with the token',
          })}
        >
          <StatusWords id="qobuz-token-status" tone={byToken.said.tone} live>
            {byToken.said.text}
          </StatusWords>
          <Btn
            small
            id="qobuz-token-login-btn"
            busy={byToken.busy}
            onClick={() => void connectToken()}
          >
            {byToken.busy
              ? t('settings.connections.metadata.connecting', { defaultValue: 'Connecting...' })
              : t('settings.connections.metadata.qobuzConnectTokenButton', {
                  defaultValue: 'Connect with Token',
                })}
          </Btn>
        </ActionRow>
      </More>
    </ServiceCard>
  );
}

export function MetadataServiceCards({ store }: { store: SettingsStore }) {
  return (
    <>
      <SpotifyCard store={store} />
      <ItunesCard store={store} />
      <DeezerCard store={store} />
      <DiscogsCard store={store} />
      <TidalCard store={store} />
      <QobuzCard store={store} />
    </>
  );
}

// ── MusicBrainz ──

let mbError: string | null = null;
/** what is wrong with the MusicBrainz server fields: every save waits while
 *  it is set, as the page refused its whole save */
export const musicbrainzError = () => mbError;

export function MusicbrainzCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const saved = sec(settings, 'musicbrainz');
  const [draft, setDraft] = useState<{ url: string; mode: string; rate: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  // each load shows what is saved (settings.js loadMusicBrainzServerSettings)
  useEffect(() => {
    setDraft(null);
    setError(null);
    mbError = null;
  }, [loads]);

  const base = loads
    ? { url: text(saved.base_url || ''), ...musicbrainzRate(settings) }
    : { url: '', mode: 'fixed', rate: '1' };
  const shown = draft ?? { url: base.url, mode: base.mode, rate: base.rate };

  function change(next: { url: string; mode: string; rate: string }) {
    setDraft(next);
    const keys = musicbrainzKeys(next.url, next.mode, next.rate);
    if ('error' in keys) {
      mbError = keys.error;
      setError(keys.error);
      return;
    }
    mbError = null;
    setError(null);
    store.patch('musicbrainz', keys);
  }

  return (
    <ServiceCard
      service="musicbrainz"
      colour="#ba478f"
      title="MusicBrainz"
      id="musicbrainz-server-settings"
      test={() => testService(store, 'musicbrainz')}
    >
      <Note info>
        {t('settings.connections.metadata.musicbrainzNote', {
          defaultValue: 'No key needed. Public MusicBrainz works as it is.',
        })}
      </Note>
      <SheetField
        label={t('settings.connections.metadata.musicbrainzUrlLabel', {
          defaultValue: 'MusicBrainz server URL',
        })}
        htmlFor="musicbrainz-base-url"
        help={t('settings.connections.metadata.musicbrainzUrlHelp', {
          defaultValue:
            'Only for your own MusicBrainz server. Leave it empty for public MusicBrainz.',
        })}
        more={
          <span id="musicbrainz-server-help">
            {t('settings.connections.metadata.musicbrainzUrlMore', {
              defaultValue:
                "Optional: your self-hosted server's address. Leave it empty to use public MusicBrainz. It applies to search, matching and enrichment as soon as settings are saved. Your server needs its search indexes; use its final URL.",
            })}
          </span>
        }
      >
        <TextField
          full
          mono
          type="url"
          id="musicbrainz-base-url"
          placeholder="https://musicbrainz.org"
          aria-describedby="musicbrainz-server-help"
          invalid={!!error && /URL/.test(error)}
          value={shown.url}
          onChange={(event) => change({ ...shown, url: event.target.value })}
        />
      </SheetField>
      <Row
        label={t('settings.connections.metadata.musicbrainzRateLabel', {
          defaultValue: 'Request rate',
        })}
        htmlFor="musicbrainz-rate-mode"
        field
        error={error}
        help={t('settings.connections.metadata.musicbrainzRateHelp', {
          defaultValue: 'How fast SoulSync may ask. Public MusicBrainz always keeps its limit.',
        })}
        more={
          <span id="musicbrainz-rate-help">
            {t('settings.connections.metadata.musicbrainzRateMore', {
              defaultValue:
                'For a fixed limit, enter requests a second (for example, 10). With No limit (adaptive), SoulSync finds the most requests a second your server can take. Only use it when you host the MusicBrainz server yourself and nothing else uses it. Public MusicBrainz always keeps its rate limit. Environment overrides take precedence over these fields.',
            })}
          </span>
        }
      >
        <Select
          id="musicbrainz-rate-mode"
          aria-describedby="musicbrainz-rate-help"
          value={shown.mode}
          onChange={(event) => change({ ...shown, mode: event.target.value })}
          options={[
            {
              value: 'fixed',
              label: t('settings.connections.metadata.rateModeFixed', {
                defaultValue: 'Fixed limit',
              }),
            },
            {
              value: 'adaptive',
              label: t('settings.connections.metadata.rateModeAdaptive', {
                defaultValue: 'No limit (adaptive)',
              }),
            },
          ]}
        />
      </Row>
      <Row
        label={t('settings.connections.metadata.musicbrainzMaxRequestsLabel', {
          defaultValue: 'Maximum requests',
        })}
        htmlFor="musicbrainz-request-rate"
        sub
        field
        off={shown.mode === 'adaptive'}
        help={
          shown.mode === 'adaptive'
            ? t('settings.connections.metadata.musicbrainzMaxRequestsHelp', {
                defaultValue: 'Not used with No limit.',
              })
            : undefined
        }
      >
        <NumberField
          id="musicbrainz-request-rate"
          min="0.001"
          step="any"
          unit={t('settings.connections.metadata.unitPerSecond', { defaultValue: 'a second' })}
          aria-describedby="musicbrainz-rate-help"
          disabled={shown.mode === 'adaptive'}
          value={shown.rate}
          onChange={(event) => change({ ...shown, rate: event.target.value })}
        />
      </Row>
    </ServiceCard>
  );
}

// ── Hydrabase ──

export function HydrabaseCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const hb = sec(settings, 'hydrabase');
  const url = text(hb.url || '');
  const apiKey = text(hb.api_key || '');
  const connected = useHydrabase();
  const [said, setSaid] = useState<Said>({ text: '' });

  // each load asks whether it is connected, and only ever says so
  useEffect(() => {
    if (!loads) return;
    fetch('/api/hydrabase/status')
      .then((r) => r.json() as Promise<{ connected?: boolean }>)
      .then((s) => {
        if (!s.connected) return;
        hydrabaseLink.set(true);
        setSaid({
          text: t('settings.connections.metadata.statusConnected', { defaultValue: 'Connected' }),
          tone: 'ok',
        });
      })
      .catch(() => {});
  }, [loads, t]);

  async function toggle() {
    const u = url.trim();
    const key = apiKey.trim();
    if (!u || !key) {
      setSaid((s) => ({
        ...s,
        text: t('settings.connections.metadata.hydrabaseNeedFields', {
          defaultValue: 'URL and API Key required',
        }),
      }));
      return;
    }
    // save first
    await shell().saveSettings?.(true);
    try {
      const statusRes = await fetch('/api/hydrabase/status');
      const statusData = (await statusRes.json()) as { connected?: boolean };
      if (statusData.connected) {
        await fetch('/api/hydrabase/disconnect', { method: 'POST' });
        hydrabaseLink.set(false);
        setSaid({
          text: t('settings.connections.metadata.statusDisconnected', {
            defaultValue: 'Disconnected',
          }),
          tone: 'idle',
        });
        // the picker leaves it for iTunes if it was on it
        if (savedSource(store.getState().settings) === 'hydrabase')
          store.patch('metadata', sourceKeys('itunes'));
        toast(
          t('settings.connections.metadata.hydrabaseDisconnected', {
            defaultValue: 'Hydrabase disconnected',
          }),
          'info',
        );
      } else {
        const res = await fetch('/api/hydrabase/connect', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url: u, api_key: key }),
        });
        const data = (await res.json()) as { success?: boolean; error?: string };
        if (data.success) {
          hydrabaseLink.set(true);
          setSaid({
            text: t('settings.connections.metadata.statusConnected', { defaultValue: 'Connected' }),
            tone: 'ok',
          });
          toast(
            t('settings.connections.metadata.hydrabaseConnected', {
              defaultValue: 'Hydrabase connected',
            }),
            'success',
          );
        } else {
          setSaid((s) => ({
            ...s,
            text:
              data.error ||
              t('settings.connections.metadata.connectionFailed', {
                defaultValue: 'Connection failed',
              }),
          }));
          toast(
            t('settings.connections.metadata.hydrabaseConnectFailed', {
              defaultValue: 'Hydrabase connection failed',
            }),
            'error',
          );
        }
      }
    } catch {
      setSaid((s) => ({
        ...s,
        text: t('settings.connections.metadata.errorStatus', { defaultValue: 'Error' }),
      }));
      toast(
        t('settings.connections.metadata.hydrabaseConnectionError', {
          defaultValue: 'Hydrabase connection error',
        }),
        'error',
      );
    }
  }

  return (
    <ServiceCard
      service="hydrabase"
      colour="#00b4d8"
      title="Hydrabase"
      extra={{ 'data-stg': 'connections' }}
    >
      <input type="hidden" id="hydrabase-enabled" value="false" />
      <Note info>
        {t('settings.connections.metadata.hydrabaseNote', {
          defaultValue:
            'A peer-to-peer metadata network. Connected, it takes over from Spotify and iTunes as the primary source for searches.',
        })}
      </Note>
      <SheetGroup
        title={t('settings.connections.metadata.hydrabaseConnectionGroup', {
          defaultValue: 'Connection',
        })}
      />
      <SheetField
        label={t('settings.connections.metadata.hydrabaseUrlLabel', {
          defaultValue: 'WebSocket URL',
        })}
        htmlFor="hydrabase-url"
      >
        <TextField
          full
          mono
          id="hydrabase-url"
          placeholder="ws://localhost:4545"
          value={url}
          onChange={(event) => store.set('hydrabase', 'url', event.target.value)}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.metadata.apiKeyLabel', { defaultValue: 'API key' })}
        htmlFor="hydrabase-api-key"
        help={secretNote(apiKey)}
      >
        <SecretField
          id="hydrabase-api-key"
          placeholder={t('settings.connections.metadata.hydrabaseApiKeyPlaceholder', {
            defaultValue: 'Hydrabase API Key',
          })}
          value={apiKey}
          onChange={(value) => store.set('hydrabase', 'api_key', value)}
        />
      </SheetField>
      <ActionRow
        label={t('settings.connections.metadata.hydrabaseLinkLabel', { defaultValue: 'Link' })}
        help={t('settings.connections.metadata.hydrabaseLinkHelp', {
          defaultValue: 'Saves first, then opens or closes the link.',
        })}
      >
        <StatusWords id="hydrabase-settings-status" tone={said.tone} live>
          {said.text}
        </StatusWords>
        <Btn small id="hydrabase-connect-btn" onClick={() => void toggle()}>
          {connected
            ? t('settings.connections.metadata.disconnect', { defaultValue: 'Disconnect' })
            : t('settings.connections.metadata.connect', { defaultValue: 'Connect' })}
        </Btn>
      </ActionRow>
      <SheetGroup
        title={t('settings.connections.metadata.optionsGroup', { defaultValue: 'Options' })}
      />
      <Row
        label={t('settings.connections.metadata.hydrabaseAutoConnectLabel', {
          defaultValue: 'Connect when SoulSync starts',
        })}
        htmlFor="hydrabase-auto-connect"
      >
        <Switch
          id="hydrabase-auto-connect"
          checked={!!hb.auto_connect}
          onChange={(event) => store.set('hydrabase', 'auto_connect', event.target.checked)}
        />
      </Row>
    </ServiceCard>
  );
}

// ── Experimental (System) ──

/** settings.js syncJiosaavnEnrichmentBubble: the dashboard's JioSaavn orb,
 *  the rate monitor and the enrichment rail follow the switch */
function jiosaavnBubble(enabled: boolean) {
  window.dispatchEvent(new CustomEvent('ss:jiosaavn-experimental', { detail: { enabled } }));
  shell().refreshRateMonitorExperimentalVisibility?.();
  if (enabled) shell().renderEnrichmentRail?.();
}

type Asking = { title: string; message: string; resolve: (ok: boolean) => void } | null;

function EnableDialog({ asking, close }: { asking: Asking; close: (ok: boolean) => void }) {
  const { t } = useTranslation();
  const [ack, setAck] = useState(false);
  useEffect(() => setAck(false), [asking]);
  return createPortal(
    <div
      className={asking ? 'modal-overlay' : 'modal-overlay hidden'}
      id="experimental-enable-modal-overlay"
    >
      <div className="confirm-modal experimental-enable-modal">
        <div className="confirm-modal-header">
          <h2 id="experimental-enable-modal-title">
            {asking?.title ||
              t('settings.connections.metadata.enableExperimentalTitle', {
                defaultValue: 'Enable experimental feature',
              })}
          </h2>
          <button className="confirm-modal-close" type="button" onClick={() => close(false)}>
            ✕
          </button>
        </div>
        <div className="confirm-modal-content">
          <p id="experimental-enable-modal-message">{asking?.message || ''}</p>
          <label className="experimental-enable-ack">
            <input
              type="checkbox"
              id="experimental-enable-ack-checkbox"
              checked={ack}
              onChange={(event) => setAck(event.target.checked)}
            />{' '}
            <span>
              {t('settings.connections.metadata.enableAck', {
                defaultValue:
                  'I understand the implications of enabling this experimental feature.',
              })}
            </span>
          </label>
        </div>
        <div className="confirm-modal-actions">
          <button
            className="modal-button modal-button--secondary"
            type="button"
            onClick={() => close(false)}
          >
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>{' '}
          <button
            className="modal-button modal-button--primary"
            type="button"
            id="experimental-enable-confirm-btn"
            disabled={!ack}
            onClick={() => close(ack)}
          >
            {t('settings.connections.metadata.enableButton', { defaultValue: 'Enable' })}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

const JIOSAAVN_ASK = {
  get title() {
    return i18nT('settings.connections.metadata.askJiosaavnTitle', {
      defaultValue: 'Enable JioSaavn',
    });
  },
  get message() {
    return i18nT('settings.connections.metadata.askJiosaavnMessage', {
      defaultValue:
        'JioSaavn uses a third-party public API proxy. Coverage and availability may change without notice. Once enabled, JioSaavn will appear as a metadata source on the Connections tab and in search.',
    });
  },
};
const BANDCAMP_ASK = {
  get title() {
    return i18nT('settings.connections.metadata.askBandcampTitle', {
      defaultValue: 'Enable Bandcamp',
    });
  },
  get message() {
    return i18nT('settings.connections.metadata.askBandcampMessage', {
      defaultValue:
        "Bandcamp has no official public search/metadata API — this uses Bandcamp's own public search and release-page endpoints. Coverage and availability may change without notice. Once enabled, Bandcamp will appear as a search source in Discover and as a metadata enrichment source for downloaded tracks.",
    });
  },
};

export function ExperimentalCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const exp = sec(settings, 'experimental');
  const jiosaavn = jiosaavnOn(settings);
  const [asking, setAsking] = useState<Asking>(null);

  // each load tells the dashboard, the rate monitor and the rail
  useEffect(() => {
    if (loads) jiosaavnBubble(jiosaavnOn(store.getState().settings));
  }, [loads, store]);

  function ask(question: { title: string; message: string }) {
    return new Promise<boolean>((resolve) => {
      setAsking((previous) => {
        // a second ask answers the first one no
        previous?.resolve(false);
        return { ...question, resolve };
      });
    });
  }
  function close(ok: boolean) {
    asking?.resolve(ok);
    setAsking(null);
  }

  async function toggleJiosaavn(on: boolean) {
    if (!on) {
      // the picker cannot keep a source that is gone
      const now = store.getState().settings;
      if (savedSource(now) === 'jiosaavn') store.patch('metadata', sourceKeys('deezer'));
      store.set('experimental', 'jiosaavn_enabled', false);
      jiosaavnBubble(false);
      return;
    }
    if (!(await ask(JIOSAAVN_ASK))) return;
    store.set('experimental', 'jiosaavn_enabled', true);
    jiosaavnBubble(true);
  }

  async function toggleBandcamp(on: boolean) {
    if (on && !(await ask(BANDCAMP_ASK))) return;
    store.set('experimental', 'bandcamp_enabled', on);
  }

  return (
    <>
      <Card
        title={t('settings.connections.metadata.experimentalTitle', {
          defaultValue: 'Experimental',
        })}
        hint={t('settings.connections.metadata.experimentalHint', {
          defaultValue:
            'Optional preview features. They may change without notice and are not held to the same support standard as the core metadata sources.',
        })}
        data-music-only=""
        id="stg-experimental"
      >
        <Row
          label={t('settings.connections.metadata.jiosaavnLabel', {
            defaultValue: 'JioSaavn metadata source',
          })}
          htmlFor="experimental-jiosaavn-enabled"
          help={t('settings.connections.metadata.jiosaavnHelp', {
            defaultValue:
              'Offers JioSaavn as a primary metadata source on Connections and in search. Strong for Indian and Bollywood catalogs.',
          })}
          more={t('settings.connections.metadata.jiosaavnMore', {
            defaultValue:
              'Free, no account. It goes through a public proxy API, limited to one request a second. Off by default. Turning it off moves the metadata source back to Deezer if JioSaavn was picked.',
          })}
        >
          <Switch
            id="experimental-jiosaavn-enabled"
            checked={jiosaavn}
            onChange={(event) => void toggleJiosaavn(event.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.connections.metadata.bandcampLabel', {
            defaultValue: 'Bandcamp search and enrichment',
          })}
          htmlFor="experimental-bandcamp-enabled"
          help={t('settings.connections.metadata.bandcampHelp', {
            defaultValue:
              'Adds Bandcamp as a search source in Discover and fills in tags, label and credits for downloaded tracks.',
          })}
          more={t('settings.connections.metadata.bandcampMore', {
            defaultValue:
              "Free, no account. It uses Bandcamp's own public search and release pages, which are unofficial: no promised uptime or rate limits. Off by default.",
          })}
        >
          <Switch
            id="experimental-bandcamp-enabled"
            checked={exp.bandcamp_enabled === true}
            onChange={(event) => void toggleBandcamp(event.target.checked)}
          />
        </Row>
      </Card>
      <EnableDialog asking={asking} close={close} />
    </>
  );
}
