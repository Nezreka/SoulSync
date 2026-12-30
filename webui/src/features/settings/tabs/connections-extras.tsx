/**
 * Connections: the music side's hidden API Configuration group and the music
 * service cards not in connections-metadata.tsx (Concerts, Last.fm, Genius,
 * Pollinations, fanart.tv, AcoustID, ListenBrainz), on the settings parts.
 *
 * Nothing shows the group itself (style.css hides it): it is where the cards
 * live between visits to the service sheet. Each card portals into a wrapper
 * kept here (connections-services.tsx). Its Expand All and the row of six
 * Test buttons nobody could see went (settings-bic DESIGN 3.3).
 */

import { type ReactNode, useCallback, useEffect, useState, useSyncExternalStore } from 'react';

import { dateLocale, t as i18nT, useTranslation } from '@/i18n';

import type { SettingsStore } from '../settings-store';

import {
  ActionRow,
  Btn,
  CopyButton,
  FieldLine,
  More,
  Note,
  Row,
  SecretField,
  SheetField,
  SheetGroup,
  StatusWords,
  Switch,
  TextField,
} from '../ui';
import s from '../ui/settings.module.css';
import {
  HydrabaseCard,
  MetadataServiceCards,
  MusicbrainzCard,
  ServiceCard,
  testService,
  useText,
} from './connections-metadata';
import { ServiceHome } from './connections-services';
import { useLoadedDraft } from './library-card';
import { REDACTED_SECRET_SENTINEL } from './parts';
import { SAVED_KEY_NOTE, secretNote, text, useSettings } from './source-panels';

type Section_ = Record<string, unknown>;
type Shell = Window & {
  showToast?: (message: string, type?: string) => void;
  showLoadingOverlay?: (message?: string) => void;
  hideLoadingOverlay?: () => void;
  saveSettings?: (quiet?: boolean) => Promise<void>;
};
const shell = () => window as Shell;
const toast = (message: string, type: string) => shell().showToast?.(message, type);

function useLoads(store: SettingsStore) {
  return useSyncExternalStore(store.subscribe, () => store.getState().loads);
}

/** a field the page saved trimmed (settings.js _cfgStr with trim): what is
 *  typed shows as typed, until the next load */
function useTrimmed(
  store: SettingsStore,
  section: string,
  key: string,
  shape: (value: string) => string = (v) => v,
) {
  const settings = useSettings(store);
  const loads = useLoads(store);
  const saved = text(((settings[section] || {}) as Section_)[key] || '');
  const draft = useLoadedDraft(store, saved, (raw) => store.set(section, key, shape(raw.trim())));
  return { value: loads ? draft.value : '', onChange: draft.onChange };
}

function useChecked(store: SettingsStore, section: string, key: string) {
  const settings = useSettings(store);
  return {
    checked: ((settings[section] || {}) as Section_)[key] === true,
    onChange: (event: { target: { checked: boolean } }) =>
      store.set(section, key, event.target.checked),
  };
}

// ── Concerts ──

function ConcertsCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const tm = useTrimmed(store, 'concerts', 'ticketmaster_api_key');
  const country = useTrimmed(store, 'concerts', 'country', (v) => v.toUpperCase());
  const sl = useTrimmed(store, 'concerts', 'setlistfm_api_key');
  return (
    <ServiceCard
      service="concerts"
      colour="#00b4b3"
      title={t('settings.connections.extras.titleConcerts', { defaultValue: 'Concerts' })}
      test={() => testService(store, 'concerts')}
    >
      <Note info>
        {t('settings.connections.extras.concertsNoteLead', { defaultValue: 'Adds a' })}{' '}
        <strong>
          {t('settings.connections.extras.concertsLiveSection', { defaultValue: 'Live' })}
        </strong>{' '}
        {t('settings.connections.extras.concertsNoteRest', {
          defaultValue:
            'section to artist pages. Both keys are optional and independent: set up either, both, or neither.',
        })}
      </Note>
      <SheetGroup
        title={t('settings.connections.extras.groupUpcomingDates', {
          defaultValue: 'Upcoming dates',
        })}
      />
      <SheetField
        label={t('settings.connections.extras.ticketmasterKey', {
          defaultValue: 'Ticketmaster API key',
        })}
        htmlFor="concerts-ticketmaster-api-key"
        help={t('settings.connections.extras.ticketmasterHelp', {
          defaultValue:
            'Upcoming dates, venues and ticket links. A free self-service key from developer.ticketmaster.com (5,000 calls a day).',
        })}
      >
        <TextField
          full
          id="concerts-ticketmaster-api-key"
          placeholder={t('settings.connections.extras.ticketmasterPlaceholder', {
            defaultValue: 'Your Discovery API key',
          })}
          value={tm.value}
          onChange={(event) => tm.onChange(event.target.value)}
        />
      </SheetField>
      <Row
        label={t('settings.connections.extras.concertsCountry', {
          defaultValue: 'Concerts near you',
        })}
        htmlFor="concerts-country"
        field
        help={t('settings.connections.extras.concertsCountryHelp', {
          defaultValue:
            'Two letters, like US or GB. Keeps the concerts in your Discover inbox to one country. Leave it empty for everywhere. Artist pages always show every date.',
        })}
      >
        <TextField
          id="concerts-country"
          className={s.fieldCode}
          maxLength={2}
          placeholder="US"
          autoComplete="off"
          value={country.value}
          onChange={(event) => country.onChange(event.target.value)}
        />
      </Row>
      <SheetGroup
        title={t('settings.connections.extras.groupSetlists', { defaultValue: 'Setlists' })}
      />
      <SheetField
        label={t('settings.connections.extras.setlistfmKey', {
          defaultValue: 'Setlist.fm API key',
        })}
        htmlFor="concerts-setlistfm-api-key"
        help={t('settings.connections.extras.setlistfmHelp', {
          defaultValue:
            'What the artist played at recent shows, song by song, and a setlist can be played straight from your library. A free key from setlist.fm/settings/api (non-commercial use).',
        })}
      >
        <TextField
          full
          id="concerts-setlistfm-api-key"
          placeholder={t('settings.connections.extras.setlistfmPlaceholder', {
            defaultValue: 'Your setlist.fm API key',
          })}
          value={sl.value}
          onChange={(event) => sl.onChange(event.target.value)}
        />
      </SheetField>
    </ServiceCard>
  );
}

// ── Last.fm ──

/** From 1 December 2026 a Last.fm API key needs a Pro subscription. The
 *  server remembers a refused key (/api/lastfm/configured says so); the card
 *  then says it plainly instead of a bare "invalid key". */
export const LASTFM_PRO_NOTE =
  'Last.fm API keys need a Pro subscription from 1 December 2026. Without one, SoulSync fills in from free sources (ListenBrainz, Deezer). Scrobbling works without it.';

export interface LastfmKeyStatus {
  key_rejected: boolean;
  message: string;
}

export function useLastfmKeyStatus(): [LastfmKeyStatus, () => void] {
  const [status, setStatus] = useState<LastfmKeyStatus>({ key_rejected: false, message: '' });
  const refresh = useCallback(() => {
    fetch('/api/lastfm/configured')
      .then((resp) => (resp.ok ? resp.json() : null))
      .then((data: Partial<LastfmKeyStatus> | null) => {
        if (!data) return;
        const next = { key_rejected: !!data.key_rejected, message: data.message || '' };
        // unchanged: keep the same object, so nothing re-renders
        setStatus((prev) =>
          prev.key_rejected === next.key_rejected && prev.message === next.message ? prev : next,
        );
      })
      .catch(() => {});
  }, []);
  useEffect(refresh, [refresh]);
  return [status, refresh];
}

function LastfmCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const key = useText(store, 'lastfm', 'api_key');
  const secret = useText(store, 'lastfm', 'api_secret');
  const user = useTrimmed(store, 'lastfm', 'username');
  const scrobble = useChecked(store, 'lastfm', 'scrobble_enabled');
  const authorized = !!((settings.lastfm || {}) as Section_).session_key;
  const [keyStatus, refreshKeyStatus] = useLastfmKeyStatus();

  // save first, so the API secret is stored
  async function authorize() {
    try {
      await shell().saveSettings?.();
      const resp = await fetch('/api/lastfm/auth-url');
      const data = (await resp.json()) as { success?: boolean; url?: string; error?: string };
      if (data.success && data.url) {
        window.open(data.url, '_blank', 'width=600,height=500');
        toast(
          t('settings.connections.extras.lastfmAuthWindow', {
            defaultValue: 'Authorize SoulSync in the Last.fm window that opened',
          }),
          'info',
        );
      } else {
        toast(
          data.error ||
            t('settings.connections.extras.lastfmAuthUrlFailed', {
              defaultValue: 'Could not generate auth URL',
            }),
          'error',
        );
      }
    } catch {
      toast(
        t('settings.connections.extras.lastfmAuthFailed', {
          defaultValue: 'Failed to start Last.fm authorization',
        }),
        'error',
      );
    }
  }

  return (
    <ServiceCard
      service="lastfm"
      colour="#d51007"
      title="Last.fm"
      test={() => testService(store, 'lastfm').then(refreshKeyStatus)}
    >
      {keyStatus.key_rejected ? (
        <div id="lastfm-key-rejected" role="status">
          <Note>{keyStatus.message}</Note>
        </div>
      ) : null}
      <SheetGroup
        title={t('settings.connections.extras.groupLastfmAccount', {
          defaultValue: 'Your Last.fm API account',
        })}
      />
      <SheetField
        label={t('settings.connections.extras.apiKey', { defaultValue: 'API key' })}
        htmlFor="lastfm-api-key"
        help={secretNote(
          key.value,
          t('settings.connections.extras.lastfmKeyHelp', {
            defaultValue: 'Used for metadata enrichment.',
          }),
        )}
        more={
          <>
            {t('settings.connections.extras.lastfmKeyFrom', {
              defaultValue: 'Get the key and secret from',
            })}{' '}
            <a href="https://www.last.fm/api/account/create" target="_blank" rel="noreferrer">
              {t('settings.connections.extras.lastfmApiAccountLink', {
                defaultValue: 'Last.fm API Account',
              })}
            </a>
            .{' '}
            <span id="lastfm-pro-note">
              {t('settings.connections.extras.lastfmProNote', {
                defaultValue:
                  'Last.fm API keys need a Pro subscription from 1 December 2026. Without one, SoulSync fills in from free sources (ListenBrainz, Deezer). Scrobbling works without it.',
              })}
            </span>
          </>
        }
      >
        <SecretField
          id="lastfm-api-key"
          placeholder={t('settings.connections.extras.lastfmKeyPlaceholder', {
            defaultValue: 'Last.fm API Key',
          })}
          {...key}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.extras.apiSecret', { defaultValue: 'API secret' })}
        htmlFor="lastfm-api-secret"
        help={secretNote(
          secret.value,
          t('settings.connections.extras.lastfmSecretHelp', {
            defaultValue: 'Needed for scrobbling.',
          }),
        )}
      >
        <SecretField
          id="lastfm-api-secret"
          placeholder={t('settings.connections.extras.lastfmSecretPlaceholder', {
            defaultValue: 'Last.fm API Secret (required for scrobbling)',
          })}
          {...secret}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.extras.username', { defaultValue: 'Username' })}
        htmlFor="lastfm-username"
        help={t('settings.connections.extras.lastfmUsernameHelp', {
          defaultValue:
            'The Last.fm account whose listening history is imported. It can be corrected here or on the Stats page.',
        })}
      >
        <TextField
          full
          id="lastfm-username"
          placeholder={t('settings.connections.extras.lastfmUsernamePlaceholder', {
            defaultValue: 'Your Last.fm username',
          })}
          value={user.value}
          onChange={(event) => user.onChange(event.target.value)}
        />
      </SheetField>
      <SheetGroup
        title={t('settings.connections.extras.groupScrobbling', { defaultValue: 'Scrobbling' })}
      />
      <Row
        label={t('settings.connections.extras.lastfmScrobbleLabel', {
          defaultValue: 'Scrobble plays to Last.fm',
        })}
        htmlFor="lastfm-scrobble-enabled"
        help={t('settings.connections.extras.lastfmScrobbleHelp', {
          defaultValue: 'ListenBrainz is the recommended scrobbler: free, no subscription.',
        })}
      >
        <Switch id="lastfm-scrobble-enabled" {...scrobble} />
      </Row>
      <ActionRow
        id="lastfm-scrobble-actions"
        label={t('settings.connections.extras.lastfmAllowLabel', {
          defaultValue: 'Allow scrobbling',
        })}
        help={t('settings.connections.extras.lastfmAllowHelp', {
          defaultValue: 'Saves first, then opens Last.fm to let SoulSync scrobble for you.',
        })}
      >
        <StatusWords id="lastfm-scrobble-status" tone={authorized ? 'ok' : 'idle'}>
          {loads
            ? authorized
              ? t('settings.connections.extras.authorized', { defaultValue: 'Authorized' })
              : t('settings.connections.extras.notAuthorized', { defaultValue: 'Not authorized' })
            : ''}
        </StatusWords>
        <Btn small onClick={() => void authorize()}>
          {t('settings.connections.extras.lastfmAuthorize', {
            defaultValue: 'Authorize scrobbling',
          })}
        </Btn>
      </ActionRow>
    </ServiceCard>
  );
}

// ── Genius, Pollinations, fanart.tv ──

function GeniusCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const token = useText(store, 'genius', 'access_token');
  return (
    <ServiceCard
      service="genius"
      colour="#ffff64"
      title="Genius"
      test={() => testService(store, 'genius')}
    >
      <SheetField
        label={t('settings.connections.extras.geniusTokenLabel', {
          defaultValue: 'Client access token',
        })}
        htmlFor="genius-access-token"
        help={secretNote(
          token.value,
          t('settings.connections.extras.geniusTokenHelp', {
            defaultValue: 'Generate a Client Access Token. No sign-in flow needed.',
          }),
        )}
        more={
          <>
            {t('settings.connections.extras.getItFrom', { defaultValue: 'Get it from' })}{' '}
            <a href="https://genius.com/api-clients" target="_blank" rel="noreferrer">
              {t('settings.connections.extras.geniusApiClientsLink', {
                defaultValue: 'Genius API Clients',
              })}
            </a>{' '}
            {t('settings.connections.extras.geniusWithGenerate', {
              defaultValue: 'with Generate Access Token.',
            })}
          </>
        }
      >
        <SecretField
          id="genius-access-token"
          placeholder={t('settings.connections.extras.geniusPlaceholder', {
            defaultValue: 'Genius Client Access Token',
          })}
          {...token}
        />
      </SheetField>
    </ServiceCard>
  );
}

/** an optional key the page saved trimmed */
function OptionalKey({
  store,
  section,
  id,
  placeholder,
  help,
  more,
}: {
  store: SettingsStore;
  section: string;
  id: string;
  placeholder: string;
  help: string;
  more: ReactNode;
}) {
  const { t } = useTranslation();
  const key = useTrimmed(store, section, 'api_key');
  return (
    <SheetField
      label={t('settings.connections.extras.apiKeyOptional', {
        defaultValue: 'API key (optional)',
      })}
      htmlFor={id}
      help={secretNote(key.value, help)}
      more={more}
    >
      <SecretField id={id} placeholder={placeholder} autoComplete="off" {...key} />
    </SheetField>
  );
}

function PollinationsCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  return (
    <ServiceCard
      service="pollinations"
      colour="#7ad3a7"
      title="Pollinations"
      test={() => testService(store, 'pollinations')}
    >
      <Note info>
        {t('settings.connections.extras.pollinationsNote', {
          defaultValue:
            'Makes cover art for playlists, from the ⋯ menu on any playlist. It works without a key: one image every 45 seconds, with a small Pollinations mark in the corner.',
        })}
      </Note>
      <OptionalKey
        store={store}
        section="pollinations"
        id="pollinations-api-key"
        placeholder={t('settings.connections.extras.pollinationsPlaceholder', {
          defaultValue: 'Pollinations API key',
        })}
        help={t('settings.connections.extras.pollinationsKeyHelp', {
          defaultValue: 'A key removes the mark and the wait.',
        })}
        more={
          <>
            {t('settings.connections.extras.pollinationsFrom', { defaultValue: 'A key from' })}{' '}
            <a href="https://enter.pollinations.ai" target="_blank" rel="noopener noreferrer">
              enter.pollinations.ai
            </a>{' '}
            {t('settings.connections.extras.pollinationsFromRest', {
              defaultValue: 'removes the mark and the wait.',
            })}
          </>
        }
      />
    </ServiceCard>
  );
}

function FanartCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  return (
    <ServiceCard
      service="artist-fanart"
      colour="rgb(var(--accent-rgb))"
      title="fanart.tv"
      test={() => testService(store, 'fanart')}
    >
      <Note info>
        {t('settings.connections.extras.fanartNoteLead', {
          defaultValue:
            'HD artist photos and the wide background Plex and Jellyfin show behind an artist page, used by',
        })}{' '}
        <b>
          {t('settings.connections.extras.fanartNoteTool', {
            defaultValue: 'Update media server metadata',
          })}
        </b>{' '}
        {t('settings.connections.extras.fanartNoteRest', {
          defaultValue:
            'on the Tools page. Without a key SoulSync still tries TheAudioDB and Deezer.',
        })}
      </Note>
      {/* the music card's own id: the video side's fanart.tv card owns fanart-api-key */}
      <OptionalKey
        store={store}
        section="fanart"
        id="artist-fanart-api-key"
        placeholder={t('settings.connections.extras.fanartPlaceholder', {
          defaultValue: 'fanart.tv personal API key',
        })}
        help={t('settings.connections.extras.fanartKeyHelp', {
          defaultValue: "The video side's fanart.tv key is used when this is empty.",
        })}
        more={
          <>
            {t('settings.connections.extras.fanartFrom', { defaultValue: 'A free key from' })}{' '}
            <a href="https://fanart.tv/get-an-api-key/" target="_blank" rel="noopener noreferrer">
              fanart.tv
            </a>
            .{' '}
            {t('settings.connections.extras.fanartKeyHelp', {
              defaultValue: "The video side's fanart.tv key is used when this is empty.",
            })}
          </>
        }
      />
    </ServiceCard>
  );
}

// ── AcoustID ──

/** /api/acoustid/account (#2318): never carries a key */
export interface AcoustidAccount {
  has_user_key: boolean;
  source: '' | 'linked' | 'pasted';
  state: '' | 'pending' | 'approved' | 'declined' | 'expired' | 'revoked' | 'unknown';
  code: string;
  url: string;
  expires: string;
  has_app_key: boolean;
  builtin_app_key: boolean;
  /** linking needs an application key to ask with (SoulSync's or your own) */
  can_link: boolean;
  link_unavailable_message: string;
  /** the key a linked user key is bound to (#2411): 'shared' and 'missing'
   *  come with a "link again" message */
  link_app?: '' | 'preferred' | 'shared' | 'missing';
  required_from: string;
  required_now: boolean;
  needs_link: boolean;
  message: string;
  error?: string;
}

const ACOUSTID_POLL_MS = 4000;

export const ACOUSTID_LINK_LATER =
  'Linking with one click arrives in a coming update; paste your key from acoustid.org for now.';

/** where AcoustID sends the person back to once they approve or decline */
export const acoustidReturnUrl = () =>
  `${window.location.origin}/settings?tab=connections&view=services&open=acoustid`;

async function acoustidCall(path: string, init?: RequestInit): Promise<AcoustidAccount | null> {
  const resp = await fetch(path, init);
  const data = (await resp.json().catch(() => null)) as
    | (Partial<AcoustidAccount> & { success?: boolean; error?: string })
    | null;
  if (!resp.ok || !data || data.success === false) {
    throw new Error(
      data?.error ||
        i18nT('settings.connections.extras.acoustidNoAnswer', {
          defaultValue: 'AcoustID did not answer',
        }),
    );
  }
  return data as AcoustidAccount;
}

/** the account, and while a link waits for approval, a check every few
 *  seconds until AcoustID answers or the code runs out */
export function useAcoustidAccount() {
  const [account, setAccount] = useState<AcoustidAccount | null>(null);
  const refresh = useCallback((check = false) => {
    acoustidCall(`/api/acoustid/account${check ? '?check=1' : ''}`)
      .then(setAccount)
      .catch(() => {});
  }, []);
  useEffect(() => refresh(true), [refresh]);
  const pending = account?.state === 'pending';
  useEffect(() => {
    if (!pending) return;
    const timer = setInterval(() => refresh(true), ACOUSTID_POLL_MS);
    return () => clearInterval(timer);
  }, [pending, refresh]);
  return { account, setAccount, refresh };
}

type LinkTone = 'ok' | 'warn' | 'bad' | 'idle' | 'busy';

const LINK_WORDS: Record<string, () => [string, LinkTone]> = {
  approved: () => [
    i18nT('settings.connections.extras.acoustidLinked', { defaultValue: 'Linked' }),
    'ok',
  ],
  pending: () => [
    i18nT('settings.connections.extras.acoustidWaiting', {
      defaultValue: 'Waiting for you to approve on acoustid.org',
    }),
    'busy',
  ],
  declined: () => [
    i18nT('settings.connections.extras.acoustidDeclined', {
      defaultValue: 'Declined on acoustid.org',
    }),
    'bad',
  ],
  expired: () => [
    i18nT('settings.connections.extras.acoustidExpired', {
      defaultValue: 'The code ran out. Link again',
    }),
    'warn',
  ],
  revoked: () => [
    i18nT('settings.connections.extras.acoustidRevoked', {
      defaultValue: 'Disconnected on acoustid.org',
    }),
    'bad',
  ],
  unknown: () => [
    i18nT('settings.connections.extras.acoustidUnknown', {
      defaultValue: 'AcoustID no longer knows that key. Link again',
    }),
    'warn',
  ],
};

export function acoustidStatusWords(
  account: AcoustidAccount | null,
): [string, 'ok' | 'warn' | 'bad' | 'idle' | 'busy'] {
  if (!account) return ['', 'idle'];
  if (account.source === 'pasted')
    return [
      i18nT('settings.connections.extras.acoustidUserKeySaved', {
        defaultValue: 'Your user key is saved',
      }),
      'ok',
    ];
  if (account.state && LINK_WORDS[account.state]) return LINK_WORDS[account.state]();
  if (account.has_user_key)
    return [i18nT('settings.connections.extras.acoustidLinked', { defaultValue: 'Linked' }), 'ok'];
  return [
    account.needs_link
      ? i18nT('settings.connections.extras.acoustidNotLinkedNeeds', {
          defaultValue: 'Not linked: lookups stop',
        })
      : i18nT('settings.connections.extras.acoustidNotLinked', { defaultValue: 'Not linked' }),
    account.needs_link ? 'bad' : 'idle',
  ];
}

function AcoustidCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const enabled = useChecked(store, 'acoustid', 'enabled');
  const approveUnknown = useChecked(store, 'acoustid', 'approve_unknown');
  const key = useText(store, 'acoustid', 'api_key');
  const userKey = useText(store, 'acoustid', 'user_key');
  const { account, setAccount, refresh } = useAcoustidAccount();
  const [busy, setBusy] = useState(false);
  const [words, tone] = acoustidStatusWords(account);
  const canLink = account?.can_link === true;
  const pending = canLink && account?.state === 'pending';
  const linked = !!account?.has_user_key && !pending;
  const required = account?.required_from
    ? new Date(`${account.required_from}T00:00:00`).toLocaleDateString(dateLocale(), {
        day: 'numeric',
        month: 'long',
        year: 'numeric',
      })
    : t('settings.connections.extras.acoustidRequiredFallback', {
        defaultValue: '1 January 2027',
      });

  async function link() {
    setBusy(true);
    try {
      // a key typed above goes first, so the link uses it
      await shell().saveSettings?.(true);
      const next = await acoustidCall('/api/acoustid/link', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ return_url: acoustidReturnUrl() }),
      });
      setAccount(next);
      if (next?.url) window.open(next.url, '_blank', 'noopener');
    } catch (error) {
      toast(
        error instanceof Error
          ? error.message
          : t('settings.connections.extras.acoustidLinkStartFailed', {
              defaultValue: 'Could not start linking',
            }),
        'error',
      );
    } finally {
      setBusy(false);
    }
  }

  async function unlink() {
    setBusy(true);
    try {
      setAccount(await acoustidCall('/api/acoustid/unlink', { method: 'POST' }));
      toast(
        t('settings.connections.extras.acoustidKeyForgotten', {
          defaultValue: 'AcoustID key forgotten',
        }),
        'success',
      );
    } catch (error) {
      toast(
        error instanceof Error
          ? error.message
          : t('settings.connections.extras.acoustidUnlinkFailed', {
              defaultValue: 'Could not unlink',
            }),
        'error',
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <ServiceCard
      service="acoustid"
      colour="#ba55d3"
      title={t('settings.connections.extras.titleAcoustid', {
        defaultValue: 'AcoustID Verification',
      })}
      test={() => Promise.resolve(testService(store, 'acoustid')).then(() => refresh())}
    >
      {account?.needs_link || (account?.message && !pending) ? (
        <div id="acoustid-needs-link" role="status">
          <Note>{account.message}</Note>
        </div>
      ) : !linked && !pending && canLink ? (
        <Note info>
          {t('settings.connections.extras.acoustidFromLead', { defaultValue: 'From' })} {required}{' '}
          {t('settings.connections.extras.acoustidNeedsLinkRest', {
            defaultValue:
              'AcoustID only answers when your own AcoustID account is linked. Link it once below: it takes a minute and needs no copying.',
          })}
        </Note>
      ) : null}
      {account && !canLink ? (
        <div id="acoustid-link-later">
          <Note info>
            {t('settings.connections.extras.acoustidFromLead', { defaultValue: 'From' })} {required}{' '}
            {t('settings.connections.extras.acoustidNeedsKeyRest', {
              defaultValue: 'AcoustID only answers with your own AcoustID user key.',
            })}{' '}
            {account.link_unavailable_message ||
              t('settings.connections.extras.acoustidLinkLater', {
                defaultValue:
                  'Linking with one click arrives in a coming update; paste your key from acoustid.org for now.',
              })}
          </Note>
        </div>
      ) : null}
      <SheetGroup
        title={t('settings.connections.extras.groupAcoustidAccount', {
          defaultValue: 'Your AcoustID account',
        })}
      />
      {canLink ? (
        <ActionRow
          id="acoustid-link-row"
          label={t('settings.connections.extras.acoustidLinkLabel', {
            defaultValue: 'Link your AcoustID account',
          })}
          help={t('settings.connections.extras.acoustidLinkHelp', {
            defaultValue:
              'Opens acoustid.org, where you sign in (MusicBrainz, Google or an email address) and approve SoulSync. Then it comes back here.',
          })}
        >
          <StatusWords id="acoustid-link-status" tone={tone} live>
            {words}
          </StatusWords>
          {linked ? (
            <Btn small kind="ghost" busy={busy} onClick={() => void unlink()}>
              {t('settings.connections.extras.acoustidUnlink', { defaultValue: 'Unlink' })}
            </Btn>
          ) : null}
          <Btn small kind={linked ? undefined : 'primary'} busy={busy} onClick={() => void link()}>
            {linked || pending
              ? t('settings.connections.extras.acoustidLinkAgain', { defaultValue: 'Link again' })
              : t('settings.connections.extras.acoustidLinkAccount', {
                  defaultValue: 'Link account',
                })}
          </Btn>
        </ActionRow>
      ) : null}
      {pending ? (
        <div id="acoustid-link-pending">
          <SheetField
            label={t('settings.connections.extras.acoustidApproveLabel', {
              defaultValue: 'Approve on acoustid.org',
            })}
            htmlFor="acoustid-link-code"
            help={
              <>
                {t('settings.connections.extras.acoustidApproveOpen', { defaultValue: 'Open' })}{' '}
                <a href={account.url} target="_blank" rel="noreferrer">
                  {t('settings.connections.extras.acoustidLinkPage', {
                    defaultValue: 'the AcoustID link page',
                  })}
                </a>
                {t('settings.connections.extras.acoustidApproveRest', {
                  defaultValue:
                    ', or go to acoustid.org/link on any device and type this code. This page notices on its own once you approve.',
                })}
              </>
            }
          >
            <TextField
              full
              mono
              readOnly
              id="acoustid-link-code"
              value={account.code}
              trailing={<CopyButton value={account.code} />}
            />
          </SheetField>
        </div>
      ) : null}
      <SheetField
        label={
          canLink
            ? t('settings.connections.extras.acoustidPasteLabel', {
                defaultValue: 'Or paste your user API key',
              })
            : t('settings.connections.extras.acoustidUserKeyLabel', {
                defaultValue: 'Your user API key',
              })
        }
        htmlFor="acoustid-user-key"
        help={
          userKey.value === REDACTED_SECRET_SENTINEL || account?.has_user_key ? (
            SAVED_KEY_NOTE
          ) : (
            <>
              {t('settings.connections.extras.acoustidKeyOn', {
                defaultValue: 'The key on your',
              })}{' '}
              <a href="https://acoustid.org/api-key" target="_blank" rel="noreferrer">
                {t('settings.connections.extras.acoustidAccountPageLink', {
                  defaultValue: 'acoustid.org account page',
                })}
              </a>
              .
              {canLink
                ? t('settings.connections.extras.acoustidNotNeeded', {
                    defaultValue: ' Not needed once your account is linked.',
                  })
                : ''}
            </>
          )
        }
      >
        <SecretField
          id="acoustid-user-key"
          placeholder={t('settings.connections.extras.acoustidUserKeyPlaceholder', {
            defaultValue: 'AcoustID user API key',
          })}
          {...userKey}
        />
      </SheetField>
      {/* optional with soulsync's own key, but acoustid's rate limit is per
          application key, so an install's own one gets a budget of its own (#2390) */}
      <SheetField
        label={t('settings.connections.extras.acoustidAppKeyLabel', {
          defaultValue: 'Application API key',
        })}
        htmlFor="acoustid-api-key"
        help={secretNote(
          key.value,
          account?.builtin_app_key
            ? t('settings.connections.extras.acoustidAppKeyHelpBuiltin', {
                defaultValue:
                  "Optional: your own key gets its own rate limit. SoulSync's shared key is used otherwise.",
              })
            : t('settings.connections.extras.acoustidAppKeyHelp', {
                defaultValue: 'An application key, not your user account key.',
              }),
        )}
        more={
          <>
            {t('settings.connections.extras.acoustidAppKeyOnlyFor', {
              defaultValue: 'Only for an application you registered yourself at',
            })}{' '}
            <a href="https://acoustid.org/new-application" target="_blank" rel="noreferrer">
              acoustid.org/new-application
            </a>
            .{' '}
            {t('settings.connections.extras.acoustidAppKeyMore', {
              defaultValue:
                'Your user key above is still needed with it. Linking your account uses this key too, so save it before you link (or link again after). The fpcalc fingerprint tool is downloaded when needed.',
            })}
          </>
        }
      >
        <SecretField
          id="acoustid-api-key"
          placeholder={t('settings.connections.extras.acoustidAppKeyPlaceholder', {
            defaultValue: 'AcoustID Application API Key',
          })}
          {...key}
        />
      </SheetField>
      <SheetGroup
        title={t('settings.connections.extras.groupOptions', { defaultValue: 'Options' })}
      />
      <Row
        label={t('settings.connections.extras.acoustidVerifyLabel', {
          defaultValue: 'Verify downloads',
        })}
        htmlFor="acoustid-enabled"
        help={t('settings.connections.extras.acoustidVerifyHelp', {
          defaultValue:
            'Checks a downloaded file is the expected track by its fingerprint. A file that fails goes to the quarantine folder.',
        })}
        more={t('settings.connections.extras.acoustidVerifyMore', {
          defaultValue:
            'Turning it off only stops the check on new downloads: the AcoustID Scanner in Tools still scans when you run it yourself. Clear the quarantine folder from System, Maintenance.',
        })}
      >
        <Switch id="acoustid-enabled" {...enabled} />
      </Row>
      <Row
        label={t('settings.connections.extras.acoustidApproveUnknownLabel', {
          defaultValue: "Approve songs AcoustID doesn't know",
        })}
        htmlFor="acoustid-approve-unknown"
        help={t('settings.connections.extras.acoustidApproveUnknownHelp', {
          defaultValue:
            "Only when the MusicBrainz ID in the file's tags is the song's and the length is within 3 seconds. Otherwise the file waits in Review, as it does now.",
        })}
        more={t('settings.connections.extras.acoustidApproveUnknownMore', {
          defaultValue:
            "New and small releases often have no entry there. This never approves a mismatch or an unclear answer. The ID and the length don't prove what it sounds like, so a cover or a live take of the same length would get in too. These songs show as Matched by ID, and the AcoustID Scanner keeps checking them. A quality profile that only allows AcoustID-verified tracks still quarantines them.",
        })}
      >
        <Switch id="acoustid-approve-unknown" {...approveUnknown} />
      </Row>
    </ServiceCard>
  );
}

// ── ListenBrainz ──

/** self-hosted scrobblers that speak the ListenBrainz API, and the port
 *  each listens on out of the box */
export const SCROBBLER_PRESETS = [
  { id: 'maloja', label: 'Maloja', port: 42010 },
  { id: 'koito', label: 'Koito', port: 4110 },
] as const;

/** the ListenBrainz address on a self-hosted scrobbler: keeps the server
 *  already typed (and any reverse-proxy path before its api), else
 *  localhost on the scrobbler's own port */
export function scrobblerPresetUrl(current: string, preset: { port: number }): string {
  let root = (current || '').trim().replace(/\/+$/, '');
  root = root.replace(/\/apis\/(listenbrainz|lbrnz)(\/1)?$/i, '').replace(/\/1$/, '');
  if (!root || /api\.listenbrainz\.org/i.test(root)) root = `http://localhost:${preset.port}`;
  if (!/^https?:\/\//i.test(root)) root = `http://${root}`;
  return `${root}/apis/listenbrainz`;
}

function ListenbrainzCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const base = useText(store, 'listenbrainz', 'base_url');
  const token = useText(store, 'listenbrainz', 'token');
  const user = useTrimmed(store, 'listenbrainz', 'username');
  const scrobble = useChecked(store, 'listenbrainz', 'scrobble_enabled');
  return (
    <ServiceCard
      service="listenbrainz"
      colour="#eb743b"
      title="ListenBrainz"
      test={() => testService(store, 'listenbrainz')}
    >
      <SheetField
        label={t('settings.connections.extras.lbTokenLabel', { defaultValue: 'User token' })}
        htmlFor="listenbrainz-token"
        help={secretNote(
          token.value,
          t('settings.connections.extras.lbTokenHelp', {
            defaultValue: 'From your ListenBrainz settings.',
          }),
        )}
        more={
          <>
            {t('settings.connections.extras.getItFrom', { defaultValue: 'Get it from' })}{' '}
            <a href="https://listenbrainz.org/profile/" target="_blank" rel="noreferrer">
              {t('settings.connections.extras.lbSettingsLink', {
                defaultValue: 'ListenBrainz Settings',
              })}
            </a>
            .
          </>
        }
      >
        <SecretField
          id="listenbrainz-token"
          placeholder={t('settings.connections.extras.lbTokenPlaceholder', {
            defaultValue: 'ListenBrainz User Token',
          })}
          {...token}
        />
      </SheetField>
      <SheetField
        label={t('settings.connections.extras.lbUsernameLabel', {
          defaultValue: 'Username (optional)',
        })}
        htmlFor="listenbrainz-username"
        help={t('settings.connections.extras.lbUsernameHelp', {
          defaultValue: 'Found from the token when left empty.',
        })}
      >
        <TextField
          full
          id="listenbrainz-username"
          placeholder={t('settings.connections.extras.lbUsernamePlaceholder', {
            defaultValue: 'Auto-detected from token if blank',
          })}
          value={user.value}
          onChange={(event) => user.onChange(event.target.value)}
        />
      </SheetField>
      <Row
        label={t('settings.connections.extras.lbScrobbleLabel', {
          defaultValue: 'Scrobble plays to ListenBrainz',
        })}
        htmlFor="listenbrainz-scrobble-enabled"
        help={
          <span id="listenbrainz-recommended">
            {t('settings.connections.extras.lbScrobbleHelp', {
              defaultValue:
                'Recommended for scrobbling: free and open, no subscription. Last.fm API keys need Pro from 1 December 2026.',
            })}
          </span>
        }
      >
        <Switch id="listenbrainz-scrobble-enabled" {...scrobble} />
      </Row>
      <More
        label={t('settings.connections.extras.moreOptions', { defaultValue: 'More options' })}
        count={1}
        names={t('settings.connections.extras.moreNamesSelfHosted', {
          defaultValue: 'your own server, Maloja or Koito',
        })}
      >
        <SheetField
          label={t('settings.connections.extras.lbBaseUrlLabel', { defaultValue: 'API base URL' })}
          htmlFor="listenbrainz-base-url"
          help={t('settings.connections.extras.lbBaseUrlHelp', {
            defaultValue:
              "Self-hosted? Your server's address, for example http://localhost:8093. Leave it empty for the official one.",
          })}
          more={
            <>
              {t('settings.connections.extras.lbBaseUrlMore', {
                defaultValue:
                  'Maloja: http://your-server:42010/apis/listenbrainz and your Maloja API key. Koito: http://your-server:4110/apis/listenbrainz and a Koito API key. Start the history sync from Stats.',
              })}
            </>
          }
        >
          <FieldLine wrap>
            <TextField
              full
              mono
              id="listenbrainz-base-url"
              placeholder={t('settings.connections.extras.lbBaseUrlPlaceholder', {
                defaultValue: 'Leave empty for official (api.listenbrainz.org)',
              })}
              value={base.value}
              onChange={(event) => base.onChange(event.target.value)}
            />
            {SCROBBLER_PRESETS.map((preset) => (
              <Btn
                key={preset.id}
                small
                id={`listenbrainz-preset-${preset.id}`}
                aria-label={t('settings.connections.extras.lbPresetAria', {
                  label: preset.label,
                  defaultValue: 'Fill in the address for {{label}}',
                })}
                onClick={() => base.onChange(scrobblerPresetUrl(base.value, preset))}
              >
                {preset.label}
              </Btn>
            ))}
          </FieldLine>
        </SheetField>
      </More>
    </ServiceCard>
  );
}

// ── the group ──

/** the hidden home of the music cards: a tile opens one in the service sheet */
export function MusicApiGroup({ store }: { store: SettingsStore }) {
  const [home, setHome] = useState<HTMLElement | null>(null);
  return (
    <div data-music-only="" data-svc-legacy="" ref={setHome}>
      <ServiceHome.Provider value={home}>
        <Cards store={store} />
      </ServiceHome.Provider>
    </div>
  );
}

/** the cards, in the group's order (the wrappers keep it, see CARD_ORDER) */
function Cards({ store }: { store: SettingsStore }) {
  return (
    <>
      <MetadataServiceCards store={store} />
      <ConcertsCard store={store} />
      <LastfmCard store={store} />
      <GeniusCard store={store} />
      <PollinationsCard store={store} />
      <FanartCard store={store} />
      <MusicbrainzCard store={store} />
      <AcoustidCard store={store} />
      <ListenbrainzCard store={store} />
      <HydrabaseCard store={store} />
    </>
  );
}
