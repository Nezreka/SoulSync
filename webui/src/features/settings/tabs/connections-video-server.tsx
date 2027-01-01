/**
 * Connections > the video side's media server (SETTINGS_PORT.md, video pass
 * V3b; on the settings parts in settings-bic phase 3, the same card pattern
 * as the music side's): Plex or Jellyfin as a pick-one row with its state in
 * words, Test and View configuration in the card's head, and which Movies, TV
 * and other movie and TV libraries the scan reads as rows under it. View configuration
 * opens the server's fields (URL, token or key, the Jellyfin user) in the
 * side sheet (VideoServerFields). The state is video-server.ts. A field saves
 * when it is left, a pick or a switch at once.
 */

import { t as i18nT, useTranslation } from '@/i18n';

import {
  Btn,
  Card,
  FieldNote,
  Note,
  Row,
  Select,
  SheetField,
  SheetGroup,
  StatusWords,
  Switch,
  TextField,
} from '../ui';
import s from '../ui/settings.module.css';
import { useCommit } from './commit';
import {
  type ConnField,
  type MediaServer,
  type Server,
  leftWords,
  libWords,
  linksWords,
  otherMovies,
  otherTv,
  scanKey,
  useVideoServer,
  videoServer,
} from './video-server';

export const VIDEO_SERVERS: Array<{ id: Server; name: string; logo: string }> = [
  { id: 'plex', name: 'Plex', logo: '/static/img/brands/plex.png' },
  { id: 'jellyfin', name: 'Jellyfin', logo: '/static/img/brands/jellyfin.png' },
  // no media server: SoulSync scans its own Movies and TV folders (the music
  // side's Standalone, for video)
  {
    id: 'soulsync',
    get name() {
      return i18nT('settings.connections.videoServer.standalone', { defaultValue: 'Standalone' });
    },
    logo: '/static/trans2.png',
  },
];
export const videoServerName = (server: Server | null) =>
  VIDEO_SERVERS.find((v) => v.id === server)?.name ??
  i18nT('settings.connections.videoServer.mediaServer', { defaultValue: 'Media server' });

function ConnInput({
  field,
  type,
  placeholder,
}: {
  field: ConnField;
  type: string;
  placeholder: string;
}) {
  const { conn } = useVideoServer();
  const left = useCommit<HTMLInputElement>(() => void videoServer.saveConn());
  return (
    <TextField
      full
      mono={type !== 'password'}
      type={type}
      id={`video-conn-${field}`}
      data-video-conn={field}
      placeholder={placeholder}
      autoComplete="off"
      ref={left}
      value={conn[field]}
      onChange={(event) => videoServer.type(field, event.target.value)}
    />
  );
}

/** the chosen server's state in words: its last Test, else what is missing */
export function useVideoServerState(): { tone: 'ok' | 'bad' | 'warn' | 'idle'; text: string } {
  const { active, said, notes, unread } = useVideoServer();
  if (!active)
    return {
      tone: 'idle',
      text: i18nT('settings.connections.videoServer.loading', { defaultValue: 'Loading' }),
    };
  if (active === 'soulsync')
    return {
      tone: 'ok',
      text: i18nT('settings.connections.videoServer.noMediaServer', {
        defaultValue: 'no media server',
      }),
    };
  const tested = said[active];
  if (tested) return tested;
  if (unread)
    return {
      tone: 'bad',
      text: i18nT('settings.connections.videoServer.connLoadFailed', {
        defaultValue: "Couldn't load connection",
      }),
    };
  const note = notes[active] || '';
  if (/^Not connected|^Add the/.test(note))
    return {
      tone: 'warn',
      text: i18nT('settings.connections.videoServer.notSetUp', { defaultValue: 'Not set up' }),
    };
  return {
    tone: 'idle',
    text: i18nT('settings.connections.videoServer.notTested', { defaultValue: 'Not tested yet' }),
  };
}

/** which library on the chosen server the video side scans for movies or TV */
function LibraryRow({ kind }: { kind: 'movies' | 'tv' }) {
  const { t } = useTranslation();
  const { libs } = useVideoServer();
  const label =
    kind === 'movies'
      ? t('settings.connections.videoServer.moviesLibrary', { defaultValue: 'Movies library' })
      : t('settings.connections.videoServer.tvLibrary', { defaultValue: 'TV shows library' });
  if (!libs)
    return (
      <Row label={label} htmlFor={`video-lib-${kind}`} field>
        <Select
          id={`video-lib-${kind}`}
          data-video-lib-select={kind}
          value=""
          onChange={() => undefined}
        >
          <option value="">
            {t('settings.connections.videoServer.loadingEllipsis', { defaultValue: 'Loading...' })}
          </option>
        </Select>
      </Row>
    );
  const list = kind === 'movies' ? libs.movies : libs.tv;
  return (
    <Row label={label} htmlFor={`video-lib-${kind}`} field>
      <Select
        id={`video-lib-${kind}`}
        data-video-lib-select={kind}
        value={kind === 'movies' ? libs.movie : libs.show}
        onChange={(event) =>
          void videoServer.setLibs(
            kind === 'movies' ? { movie: event.target.value } : { show: event.target.value },
          )
        }
      >
        <option value="">
          {t('settings.connections.videoServer.none', { defaultValue: 'None' })}
        </option>
        {list.map((l) => (
          <option key={l.title} value={l.title}>
            {l.title}
          </option>
        ))}
      </Select>
    </Row>
  );
}

/** a library's size, or how its read is going (Reading 4K Movies… 312 found) */
function LibState({ kind, title }: { kind: 'movie' | 'show'; title: string }) {
  const { libs, scans } = useVideoServer();
  const list = kind === 'movie' ? libs?.movies : libs?.tv;
  const lib = list?.find((l) => l.title === title) ?? { title };
  const scan = scans[scanKey(kind, title)];
  const words = libWords(kind, lib, scan);
  if (!words) return null;
  return (
    <span data-video-lib-state={scanKey(kind, title)} data-state={scan?.state ?? ''}>
      {words}.{' '}
    </span>
  );
}

/** the other movie libraries, each with a Scan switch */
function OtherMovies() {
  const { t } = useTranslation();
  const { libs } = useVideoServer();
  const others = libs ? otherMovies(libs) : [];
  const tick = (title: string, on: boolean) => {
    if (!libs) return;
    const rest = libs.moviesMore.filter((item) => item !== title);
    void videoServer.setLibs({ moviesMore: on ? [...rest, title] : rest });
  };
  return (
    <div data-video-lib-movies-more-row="" hidden={!others.length}>
      <div data-video-lib-movies-more="">
        {others.map((l) => (
          <Row
            key={l.title}
            sub
            field
            label={l.title}
            help={
              <>
                <LibState kind="movie" title={l.title} />
                {t('settings.connections.videoServer.movieLibHelp', {
                  defaultValue:
                    'Another movie library on this server. Switched on, it is read at once.',
                })}
              </>
            }
          >
            <label className={s.inlineSwitch}>
              {t('settings.connections.videoServer.scan', { defaultValue: 'Scan' })}
              <Switch
                data-video-lib-movies-scan={l.title}
                aria-label={t('settings.connections.videoServer.scanAria', {
                  title: l.title,
                  defaultValue: 'Scan {{title}}',
                })}
                checked={libs!.moviesMore.includes(l.title)}
                onChange={(event) => tick(l.title, event.target.checked)}
              />
            </label>
          </Row>
        ))}
      </div>
    </div>
  );
}

/** the main TV library's Anime switch: always scanned, so that is its only one */
function MainTvAnime() {
  const { t } = useTranslation();
  const { libs } = useVideoServer();
  const title = libs?.tv.find((l) => l.title && l.title === libs.show)?.title;
  if (!libs || !title) return null;
  return (
    <div data-video-lib-tv-main="">
      <Row
        sub
        field
        label={title}
        help={t('settings.connections.videoServer.mainTvLibHelp', {
          defaultValue:
            'Your main TV library, always scanned. Anime is for a library of anime, numbered the way anime is; leave it off for anything else.',
        })}
      >
        <label className={s.inlineSwitch}>
          {t('settings.connections.videoServer.anime', { defaultValue: 'Anime' })}
          <Switch
            data-video-lib-tv-anime={title}
            aria-label={t('settings.connections.videoServer.animeAria', {
              title,
              defaultValue: '{{title}} is anime',
            })}
            checked={libs.anime.includes(title)}
            onChange={(event) =>
              void videoServer.setLibs({
                anime: [
                  ...libs.anime.filter((item) => item !== title),
                  ...(event.target.checked ? [title] : []),
                ],
              })
            }
          />
        </label>
      </Row>
    </div>
  );
}

/** the other TV libraries, each with a Scan and an Anime switch */
function OtherTv() {
  const { t } = useTranslation();
  const { libs } = useVideoServer();
  const others = libs ? otherTv(libs) : [];
  const tick = (title: string, kind: 'scan' | 'anime', on: boolean) => {
    if (!libs) return;
    const has = (list: string[]) =>
      on
        ? [...list.filter((item) => item !== title), title]
        : list.filter((item) => item !== title);
    // a library switched to Anime is one you want scanned: Scan comes on with it
    if (kind === 'anime')
      void videoServer.setLibs({
        anime: has(libs.anime),
        ...(on ? { tvMore: has(libs.tvMore) } : {}),
      });
    else void videoServer.setLibs({ tvMore: has(libs.tvMore) });
  };
  return (
    <div data-video-lib-tv-more-row="" hidden={!others.length}>
      <div data-video-lib-tv-more="">
        {others.map((l) => (
          <Row
            key={l.title}
            sub
            field
            label={l.title}
            help={
              <>
                <LibState kind="show" title={l.title} />
                {t('settings.connections.videoServer.tvLibHelp', {
                  defaultValue:
                    'Another TV library on this server. Scan reads it, at once. Anime is for a library of anime, numbered the way anime is; leave it off for anything else, like YouTube.',
                })}
              </>
            }
          >
            <label className={s.inlineSwitch}>
              {t('settings.connections.videoServer.scan', { defaultValue: 'Scan' })}
              <Switch
                data-video-lib-tv-scan={l.title}
                aria-label={t('settings.connections.videoServer.scanAria', {
                  title: l.title,
                  defaultValue: 'Scan {{title}}',
                })}
                checked={libs!.tvMore.includes(l.title)}
                onChange={(event) => tick(l.title, 'scan', event.target.checked)}
              />
            </label>
            <label className={s.inlineSwitch}>
              {t('settings.connections.videoServer.anime', { defaultValue: 'Anime' })}
              <Switch
                data-video-lib-tv-anime={l.title}
                aria-label={t('settings.connections.videoServer.animeAria', {
                  title: l.title,
                  defaultValue: '{{title}} is anime',
                })}
                checked={libs!.anime.includes(l.title)}
                onChange={(event) => tick(l.title, 'anime', event.target.checked)}
              />
            </label>
          </Row>
        ))}
      </div>
    </div>
  );
}

/** the home video libraries, each with a Scan switch: read into the player's
 *  home videos, never matched or renamed (core/video/home_videos.py) */
function HomeLibraries() {
  const { t } = useTranslation();
  const { libs } = useVideoServer();
  const home = libs?.home ?? [];
  const tick = (title: string, on: boolean) => {
    if (!libs) return;
    const rest = (libs.homeMore ?? []).filter((item) => item !== title);
    void videoServer.setLibs({ homeMore: on ? [...rest, title] : rest });
  };
  if (!home.length) return null;
  return (
    <div data-video-lib-home-row="">
      {home.map((l) => (
        <Row
          key={l.title}
          sub
          field
          label={l.title}
          help={
            l.count != null
              ? t('settings.connections.videoServer.homeHelpCount', {
                  formatted: l.count.toLocaleString(),
                  defaultValue:
                    "Home videos ({{formatted}}). Scan reads them into the player's Home videos, never looked up or renamed.",
                })
              : t('settings.connections.videoServer.homeHelp', {
                  defaultValue:
                    "Home videos. Scan reads them into the player's Home videos, never looked up or renamed.",
                })
          }
        >
          <label className={s.inlineSwitch}>
            {t('settings.connections.videoServer.scan', { defaultValue: 'Scan' })}
            <Switch
              data-video-lib-home-scan={l.title}
              aria-label={t('settings.connections.videoServer.scanHomeAria', {
                title: l.title,
                defaultValue: 'Scan {{title}} as home videos',
              })}
              checked={(libs!.homeMore ?? []).includes(l.title)}
              onChange={(event) => tick(l.title, event.target.checked)}
            />
          </label>
        </Row>
      ))}
    </div>
  );
}

/** plex and jellyfin as one library: shown only with both connected */
function LinkServers() {
  const { t } = useTranslation();
  const { links } = useVideoServer();
  if (!links) return null;
  const other = links.other === 'plex' ? 'Plex' : 'Jellyfin';
  const running = links.last?.state === 'running';
  return (
    <Row
      label={t('settings.connections.videoServer.keepInStep', {
        server: other,
        defaultValue: 'Keep {{server}} in step',
      })}
      htmlFor="video-link-servers"
      field
      help={
        <>
          {t('settings.connections.videoServer.linkServersHelp', {
            defaultValue:
              'Watched and unwatched follow across both servers, and switching the video server keeps your library.',
          })}{' '}
          <span data-video-links-status="">{linksWords(links)}</span>
        </>
      }
    >
      <Btn
        small
        data-video-links-run=""
        disabled={!links.enabled || running}
        busy={running}
        onClick={() => void videoServer.linkNow()}
      >
        {t('settings.connections.videoServer.linkNow', { defaultValue: 'Link now' })}
      </Btn>
      <Switch
        id="video-link-servers"
        data-video-links-switch=""
        aria-label={t('settings.connections.videoServer.keepInStep', {
          server: other,
          defaultValue: 'Keep {{server}} in step',
        })}
        checked={links.enabled}
        onChange={(event) => void videoServer.setLinks(event.target.checked)}
      />
    </Row>
  );
}

/** the card on the Connections page (video side) */
export function VideoServerConnection({ onView }: { onView?: () => void }) {
  const { t } = useTranslation();
  const { active, status, left } = useVideoServer();
  const state = useVideoServerState();
  const standalone = active === 'soulsync';
  return (
    <Card
      title={t('settings.page.headings.serverConnections', { defaultValue: 'Server connections' })}
      hint={t('settings.connections.videoServer.serverHint', {
        defaultValue:
          "Pick one. A server's fields start as your music side's: change them to point video at another server. Standalone needs no server: SoulSync scans your own folders.",
      })}
      id="stg-video-server-card"
      data-video-only=""
      data-svc-side="video"
      actions={
        <>
          <StatusWords tone={state.tone}>{`${videoServerName(active)}: ${state.text}`}</StatusWords>
          <Btn
            small
            data-video-conn-test={active ?? ''}
            disabled={!active || standalone}
            onClick={() => active && active !== 'soulsync' && void videoServer.test(active)}
          >
            {t('settings.connections.videoServer.testServer', { defaultValue: 'Test server' })}
          </Btn>
          <Btn small icon="gear" disabled={!active || standalone} onClick={() => onView?.()}>
            {t('settings.connections.videoServer.viewConfiguration', {
              defaultValue: 'View configuration',
            })}
          </Btn>
        </>
      }
    >
      <div
        id="video-server-pick"
        className={s.servers}
        data-count={VIDEO_SERVERS.length}
        role="radiogroup"
        aria-label={t('settings.connections.videoServer.videoMediaServer', {
          defaultValue: 'Video media server',
        })}
      >
        {VIDEO_SERVERS.map((server) => (
          <button
            key={server.id}
            type="button"
            role="radio"
            aria-checked={server.id === active}
            data-video-server-toggle={server.id}
            className={server.id === active ? `${s.server} ${s.serverOn}` : s.server}
            onClick={() => void videoServer.pick(server.id)}
          >
            <img src={server.logo} alt="" className={s.serverLogo} />
            <span className={s.serverName}>{server.name}</span>
          </button>
        ))}
      </div>
      {left ? (
        <div className={s.cardPad} data-video-left={left.server}>
          <Note info>{leftWords(left)}</Note>
        </div>
      ) : null}
      {standalone ? (
        <p className={s.cardFoot} data-video-standalone="">
          {t('settings.connections.videoServer.standaloneNote', {
            defaultValue:
              "SoulSync scans your Movies and TV folders (Settings, Library) and works out what each title is. A title it isn't sure of is listed under Tools as unmatched for you to pick, never guessed. Downloads appear in the library the moment they land.",
          })}
        </p>
      ) : (
        <>
          <div className={s.cardRows}>
            <LibraryRow kind="movies" />
            <OtherMovies />
            <LibraryRow kind="tv" />
            <MainTvAnime />
            <OtherTv />
            <HomeLibraries />
            <LinkServers />
          </div>
          <p className={s.cardFoot}>
            {t('settings.connections.videoServer.libsFoot', {
              defaultValue:
                "Which libraries the video side scans. A library switched to Anime files its shows' new episodes in the Anime folder (Settings, Library).",
            })}{' '}
            <span data-video-lib-save-status="">{status}</span>
          </p>
        </>
      )}
    </Card>
  );
}

/** the second server's own Test, and what it said: the sheet's foot is the
 *  video server's */
function SecondTest({ server }: { server: MediaServer }) {
  const { t } = useTranslation();
  const { said } = useVideoServer();
  return (
    <Row
      label={
        said[server] ? (
          <StatusWords tone={said[server].tone} live>
            {said[server].text}
          </StatusWords>
        ) : (
          t('settings.connections.videoServer.notTested', { defaultValue: 'Not tested yet' })
        )
      }
      field
    >
      <Btn
        small
        icon="refresh"
        data-video-second-test={server}
        onClick={() => void videoServer.test(server)}
      >
        {t('settings.connections.videoServer.testNamed', {
          server: videoServerName(server),
          defaultValue: 'Test {{server}}',
        })}
      </Btn>
    </Row>
  );
}

/** one server's connection. `second`: not the video server, so what it is for
 *  is said over its fields (#3176) */
function ServerFields({ server, second }: { server: MediaServer; second: boolean }) {
  const { t } = useTranslation();
  const { active, users, notes } = useVideoServer();
  return (
    <div data-video-server-config={server} data-second={second ? '' : undefined}>
      <SheetGroup
        title={
          second
            ? t('settings.connections.videoServer.secondServer', {
                server: videoServerName(server),
                defaultValue: '{{server}} as well',
              })
            : t('settings.connections.videoServer.connection', { defaultValue: 'Connection' })
        }
      />
      {second ? (
        <FieldNote>
          {t('settings.connections.videoServer.secondServerHint', {
            server: videoServerName(server),
            active: videoServerName(active),
            defaultValue:
              'Only if you use both. {{active}} stays your video server. Once {{server}} is connected, the page can keep the two in step: watched marks, new files, and your library when you switch.',
          })}
        </FieldNote>
      ) : null}
      {server === 'plex' ? (
        <>
          <SheetField
            label={t('settings.connections.videoServer.plexUrlLabel', {
              defaultValue: 'Plex server URL',
            })}
            htmlFor="video-conn-plex-url"
          >
            <ConnInput field="plex-url" type="text" placeholder="http://localhost:32400" />
          </SheetField>
          <SheetField
            label={t('settings.connections.videoServer.plexTokenLabel', {
              defaultValue: 'Plex token',
            })}
            htmlFor="video-conn-plex-token"
            help={<span data-video-conn-note="plex">{notes.plex}</span>}
          >
            <ConnInput field="plex-token" type="password" placeholder="X-Plex-Token" />
          </SheetField>
        </>
      ) : (
        <>
          <SheetField
            label={t('settings.connections.videoServer.jellyfinUrlLabel', {
              defaultValue: 'Jellyfin server URL',
            })}
            htmlFor="video-conn-jellyfin-url"
          >
            <ConnInput field="jellyfin-url" type="text" placeholder="http://localhost:8096" />
          </SheetField>
          <SheetField
            label={t('settings.connections.videoServer.apiKey', { defaultValue: 'API key' })}
            htmlFor="video-conn-jellyfin-key"
            help={<span data-video-conn-note="jellyfin">{notes.jellyfin}</span>}
          >
            <ConnInput
              field="jellyfin-key"
              type="password"
              placeholder={t('settings.connections.videoServer.jellyfinKeyPlaceholder', {
                defaultValue: 'Jellyfin API Key',
              })}
            />
          </SheetField>
          <div data-video-jellyfin-user-wrap="" hidden={!users}>
            <Row
              label={t('settings.connections.videoServer.jellyfinUserLabel', {
                defaultValue: 'Jellyfin user',
              })}
              htmlFor="video-jellyfin-user"
              field
              help={
                second
                  ? t('settings.connections.videoServer.jellyfinUserHelpSecond', {
                      defaultValue:
                        'Whose watched marks are kept in step, and whose libraries are read.',
                    })
                  : t('settings.connections.videoServer.jellyfinUserHelp', {
                      defaultValue:
                        'Whose libraries are scanned. The library lists follow this user: pick an admin to see everything.',
                    })
              }
            >
              <Select
                id="video-jellyfin-user"
                data-video-jellyfin-user=""
                value={users?.selected ?? ''}
                onChange={(event) => void videoServer.pickUser(event.target.value)}
              >
                <option value="">
                  {t('settings.connections.videoServer.selectUser', {
                    defaultValue: 'Select User',
                  })}
                </option>
                {users?.list.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.name +
                      (u.admin
                        ? t('settings.connections.videoServer.adminSuffix', {
                            defaultValue: ' (admin)',
                          })
                        : '')}
                  </option>
                ))}
              </Select>
            </Row>
          </div>
        </>
      )}
      {second ? <SecondTest server={server} /> : null}
    </div>
  );
}

/** the sheet's fields: the video server's own, then the other server's, so it
 *  can be connected without switching to it first */
export function VideoServerFields() {
  const { active } = useVideoServer();
  const order: MediaServer[] = active === 'jellyfin' ? ['jellyfin', 'plex'] : ['plex', 'jellyfin'];
  return (
    <div
      data-ui=""
      data-video-only=""
      data-video-server-fields=""
      hidden={!active || active === 'soulsync'}
    >
      {order.map((server) => (
        <ServerFields key={server} server={server} second={server !== active} />
      ))}
    </div>
  );
}
