/**
 * Library > Folders, Music and Podcasts (settings-bic phase 4, mockup 03):
 * the download and library folders side by side, the other folders, the
 * extra libraries and the Sample Studio folders, each path with its folder
 * check in words under it. The Audiobooks folders are library-audiobooks.tsx,
 * the Video ones library-video-folders.tsx. Same ids and keys as the card it
 * replaces; a path saves through the store as it is typed, as before.
 *
 * The three M3U options went to Discovery > Playlists (DESIGN 3.3); they are
 * drawn by M3uExportOptions here, on that tab.
 *
 * folder-check.js checks every field marked data-folder-check; the field
 * draws the answer (PathField). A refresh once the values are in.
 */

import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { offerRemovedFolder } from '@/routes/tools/-removed-folders.api';

import type { SettingsStore } from '../settings-store';

import { Btn, Card, NumberField, Row, SectionLabel, Segmented, Switch, TextField } from '../ui';
import s from '../ui/settings.module.css';
import { audiobooksPath } from './library-audiobooks';
import { BestCopySection } from './library-best-copy';
import {
  FolderRows,
  LibPath,
  checkAttrs,
  isDocker,
  refreshChecks,
  shell,
  useLoadedDraft,
  useLoads,
  useSettings,
} from './library-card';
import { ServerFoldersSection } from './library-coverage';
import { ExtraLibraries } from './library-extra';
import { FolderWatchSection } from './library-folder-watch';
import { LidarrImport } from './library-lidarr-import';
import { SecondaryLibrary, withSecondaryFolder } from './library-secondary';
import { text } from './source-panels';

export { isDocker };

/** the podcasts folder as loadSettingsData filled it: Docker's own default
 *  replaces the bare './podcasts' */
export function podcastsPath(settings: Record<string, Record<string, unknown> | undefined>) {
  const fallback = isDocker(settings) ? '/app/podcasts' : './podcasts';
  const current = text(settings.podcasts?.download_path) || text(settings.library?.podcasts_path);
  return isDocker(settings) && (!current || current === './podcasts')
    ? fallback
    : current || fallback;
}

/** LIBRARY_SUMMARIES['library-paths'] */
export function pathsSummary(paths: string[]) {
  const named = paths.filter((p) => p.trim());
  if (!named.length) {
    return i18nT('settings.library.folders.music.summaryEmpty', {
      defaultValue: 'no folders set yet',
    });
  }
  const tail =
    named[0]
      .replace(/[\\/]+$/, '')
      .split(/[\\/]/)
      .pop() || '';
  return named.length === 1
    ? tail
    : `${tail} ${i18nT('settings.library.folders.music.summaryMore', {
        defaultValue: '+{{count}} more',
        count: named.length - 1,
      })}`;
}

/** the out-of-the-box library folder on a bare-metal install fills the
 *  install disk (an 8 GB LXC root hangs) */
export function isInstallDefault(transfer: string) {
  const out = transfer.trim();
  return out === '' || out === '.' || out.startsWith('./') || out.startsWith('.\\');
}

function musicValues(settings: Record<string, Record<string, unknown> | undefined>) {
  const soulseek = settings.soulseek || {};
  return {
    download: text(soulseek.download_path) || './downloads',
    transfer: text(soulseek.transfer_path) || './Transfer',
  };
}

/** Rebuild playlist folders now, and what it said */
function useRebuild() {
  const [rebuild, setRebuild] = useState<{
    busy: boolean;
    text: string;
    tone: 'ok' | 'bad' | '';
    /** nothing to rebuild: say where the switch is (#2112) */
    none?: boolean;
  }>({ busy: false, text: '', tone: '' });
  async function rebuildNow() {
    setRebuild({
      busy: true,
      text: i18nT('settings.library.folders.m3u.rebuildBusyStatus', {
        defaultValue: 'Rebuilding playlist folders…',
      }),
      tone: '',
    });
    try {
      const response = await fetch('/api/playlists/materialize/rebuild', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      const data = (await response.json()) as {
        success?: boolean;
        error?: string;
        count?: number;
        results?: Array<{ linked?: number; copied?: number; removed_stale?: number }>;
      };
      if (!response.ok || !data.success)
        throw new Error(
          data.error ||
            i18nT('settings.library.folders.error.rebuildFailed', {
              defaultValue: 'Rebuild failed',
            }),
        );
      const n = data.count || 0;
      let linked = 0;
      let copied = 0;
      let removed = 0;
      for (const r of data.results || []) {
        linked += r.linked || 0;
        copied += r.copied || 0;
        removed += r.removed_stale || 0;
      }
      setRebuild(
        n === 0
          ? {
              // the switch lives on each playlist, not here, and people
              // looked for it in this panel (#2112)
              busy: false,
              tone: 'ok',
              none: true,
              text: i18nT('settings.library.folders.m3u.rebuildNone', {
                defaultValue:
                  'No playlists have Organize by playlist on yet. Turn it on per playlist: ',
              }),
            }
          : {
              busy: false,
              tone: 'ok',
              text: i18nT('settings.library.folders.m3u.rebuildDone', {
                count: n,
                linked,
                copied,
                removed,
                defaultValue_one:
                  'Rebuilt {{count}} playlist folder: {{linked}} linked, {{copied}} copied, {{removed}} stale removed.',
                defaultValue_other:
                  'Rebuilt {{count}} playlist folders: {{linked}} linked, {{copied}} copied, {{removed}} stale removed.',
              }),
            },
      );
      shell().showToast?.(
        i18nT('settings.library.folders.toast.playlistRebuilt', {
          defaultValue: 'Playlist folders rebuilt',
        }),
        'success',
      );
    } catch (error) {
      setRebuild({
        busy: false,
        tone: 'bad',
        text: i18nT('settings.library.folders.error.rebuildFailedDetail', {
          defaultValue: 'Rebuild failed: {{error}}',
          error: error instanceof Error ? error.message : String(error),
        }),
      });
      shell().showToast?.(
        i18nT('settings.library.folders.toast.rebuildFailed', {
          defaultValue: 'Playlist rebuild failed',
        }),
        'error',
      );
    }
  }
  return { rebuild, rebuildNow };
}

const MUSIC_CHECK = 'music';

export function MusicFolders({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const soulseek = settings.soulseek || {};
  const library = settings.library || {};
  const playlists = settings.playlists || {};
  const docker = !!settings._environment?.docker;
  const { download, transfer } = musicValues(settings);

  // the two lists hold their rows here and save the trimmed, non-empty ones
  const [music, setMusic] = useState<string[]>([]);
  // the extra folders soulsync reads but never changes (read_only_paths)
  const [readOnly, setReadOnly] = useState<string[]>([]);
  const [samples, setSamples] = useState<string[]>([]);
  useEffect(() => {
    if (!loads) return;
    setMusic((library.music_paths as string[] | undefined) || []);
    setReadOnly((library.read_only_paths as string[] | undefined) || []);
    const saved = (library.sample_paths as string[] | undefined) || [];
    // a config from before the key gets the Docker-aware default row
    setSamples(saved.length ? saved : [isDocker(settings) ? '/app/samples' : './samples']);
    // the folder values are in now, so the live checks can run
    refreshChecks('music', 'audiobooks', 'podcasts');
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  const saveList = (key: string, rows: string[]) =>
    store.set('library', key, rows.map((r) => r.trim()).filter(Boolean));
  // a library card's folder joins the additional music libraries (#2473)
  const libraryFolder = (path: string, replaces: string | null) => {
    // the saved list, not this page's rows: on a load the card can ask
    // before the rows are filled in, and saving those would drop folders
    const saved = (store.getState().settings.library?.music_paths as string[] | undefined) || [];
    const rows = saved.map((r) => String(r).trim()).filter(Boolean);
    const { next, added } = withSecondaryFolder(rows, path, replaces);
    if (next.length !== rows.length || next.some((r, i) => r !== rows[i])) {
      setMusic(next);
      saveList('music_paths', next);
    }
    return added;
  };

  const musicRows = (rows: string[]) => {
    setMusic(rows);
    saveList('music_paths', rows);
    // a folder taken out (or retyped) leaves the read-only list too
    const kept = readOnly.filter((p) => rows.map((r) => r.trim()).includes(p));
    if (kept.length !== readOnly.length) {
      setReadOnly(kept);
      saveList('read_only_paths', kept);
    }
  };

  // the install default warns on the field it is about (bare metal only)
  const defaultOut = isInstallDefault(transfer);
  const installDefault = loads && !docker && defaultOut;

  const minFree = useLoadedDraft(store, text(soulseek.min_free_disk_gb ?? 5), (raw) => {
    const n = parseFloat(raw);
    store.set('soulseek', 'min_free_disk_gb', Number.isFinite(n) ? n : 0);
  });
  const { rebuild, rebuildNow } = useRebuild();
  const mode = text(playlists.materialize_mode) || 'symlink';

  return (
    <>
      <SectionLabel
        title={t('settings.library.folders.music.whereTitle', { defaultValue: 'Where files go' })}
        hint={t('settings.library.folders.music.whereHint', {
          defaultValue: 'Keep the two side by side, not one inside the other',
        })}
        action={
          <span
            className={s.flow}
            aria-label={t('settings.library.folders.music.flowAria', {
              defaultValue: 'How files flow',
            })}
          >
            <b>
              {t('settings.library.folders.music.downloadLabel', {
                defaultValue: 'Download folder',
              })}
            </b>
            <span className={s.flowSep}>›</span>
            {t('settings.library.folders.music.flowSteps', {
              defaultValue: 'tagging, artwork, organizing',
            })}
            <span className={s.flowSep}>›</span>
            <b>
              {t('settings.library.folders.music.flowLibrary', {
                defaultValue: 'Music library',
              })}
            </b>
          </span>
        }
      />
      {/* one of these shows, picked by the detected deployment */}
      <div className={s.guides}>
        <p className={s.guide} data-paths-guide="docker" hidden={loads > 0 && !docker}>
          <strong>
            {t('settings.library.folders.music.guideDockerTitle', {
              defaultValue: 'Docker / Unraid detected:',
            })}
          </strong>{' '}
          {t('settings.library.folders.music.guideDockerBody', {
            defaultValue:
              'leave these as the container-internal paths and map your real folders in the container config. Wrong values here break downloads.',
          })}
        </p>
        <p className={s.guide} data-paths-guide="native" hidden={loads > 0 && docker}>
          <strong>
            {t('settings.library.folders.music.guideNativeTitle', {
              defaultValue: 'Bare metal / Proxmox LXC / systemd:',
            })}
          </strong>{' '}
          {t('settings.library.folders.music.guideNativeBody', {
            defaultValue:
              "there is no container, so you're expected to unlock these and point them at your real folders.",
          })}
        </p>
      </div>
      <Card>
        <Row
          wide
          label={t('settings.library.folders.music.downloadLabel', {
            defaultValue: 'Download folder',
          })}
          htmlFor="download-path"
          help={t('settings.library.folders.music.downloadHelp', {
            defaultValue:
              'Where new downloads land before processing. Match this to your slskd download folder.',
          })}
          more={
            <>
              {t('settings.library.folders.music.downloadMoreIntro', {
                defaultValue: 'How files flow: the ',
              })}
              <strong>
                {t('settings.library.folders.music.downloadMoreStrong', {
                  defaultValue: 'download folder',
                })}
              </strong>
              {t('settings.library.folders.music.downloadMoreMiddle', {
                defaultValue:
                  ' (raw downloads land here), then post-processing (tagging, artwork, organizing), then the ',
              })}
              <strong>
                {t('settings.library.folders.music.libraryFolderStrong', {
                  defaultValue: 'music library folder',
                })}
              </strong>
              {t('settings.library.folders.music.downloadMoreTail', {
                defaultValue:
                  ' (their final home: point your media server here). Keeping the two separate stops half-finished files being scanned.',
              })}
            </>
          }
        >
          <LibPath
            store={store}
            id="download-path"
            check={checkAttrs(
              MUSIC_CHECK,
              t('settings.library.folders.music.downloadLabel', {
                defaultValue: 'Download folder',
              }),
              'input',
            )}
            placeholder="./downloads"
            value={download}
            onChange={(v) => store.set('soulseek', 'download_path', v)}
          />
        </Row>
        <Row
          wide
          label={t('settings.library.folders.music.libraryLabel', {
            defaultValue: 'Music library folder',
          })}
          htmlFor="transfer-path"
          help={t('settings.library.folders.music.libraryHelp', {
            defaultValue:
              'Your main music library. Finished tracks are moved here, organized into Artist/Album folders.',
          })}
        >
          <LibPath
            store={store}
            id="transfer-path"
            check={checkAttrs(
              MUSIC_CHECK,
              t('settings.library.folders.music.libraryLabel', {
                defaultValue: 'Music library folder',
              }),
            )}
            placeholder="./Transfer"
            value={transfer}
            onChange={(v) => store.set('soulseek', 'transfer_path', v)}
            warn={
              installDefault
                ? t('settings.library.folders.music.libraryWarn', {
                    defaultValue:
                      'Still the install folder default. Music fills the disk SoulSync runs on, and on a small Proxmox LXC that can hang it. Unlock it and point it at your real music folder.',
                  })
                : null
            }
          />
        </Row>
        <Row
          field
          label={t('settings.library.folders.music.minFreeLabel', {
            defaultValue: 'Minimum free disk space',
          })}
          htmlFor="min-free-disk-gb"
          help={t('settings.library.folders.music.minFreeHelp', {
            defaultValue:
              'New downloads are refused when the download disk drops below this. 0 turns it off.',
          })}
          more={t('settings.library.folders.music.minFreeMore', {
            defaultValue: 'Stops a full disk from hanging the whole system.',
          })}
        >
          <NumberField
            id="min-free-disk-gb"
            min="0"
            step="0.5"
            placeholder="5"
            unit={t('settings.library.folders.music.minFreeUnit', { defaultValue: 'GB' })}
            value={minFree.value}
            onChange={(event) => minFree.onChange(event.target.value)}
          />
        </Row>
      </Card>

      <FolderWatchSection store={store} />

      <BestCopySection />

      <SectionLabel
        title={t('settings.library.folders.music.otherTitle', { defaultValue: 'Other folders' })}
      />
      <Card>
        <Row
          wide
          label={t('settings.library.folders.music.importLabel', { defaultValue: 'Import folder' })}
          htmlFor="staging-path"
          help={t('settings.library.folders.music.importHelp', {
            defaultValue: 'Files you drop here show up on the Import page.',
          })}
        >
          <LibPath
            store={store}
            id="staging-path"
            check={checkAttrs(
              MUSIC_CHECK,
              t('settings.library.folders.music.importLabel', { defaultValue: 'Import folder' }),
              'input',
            )}
            placeholder="./Staging"
            value={text(settings.import?.staging_path) || './Staging'}
            onChange={(v) => store.set('import', 'staging_path', v || './Staging')}
          />
        </Row>
        <Row
          wide
          label={t('settings.library.folders.music.musicVideosLabel', {
            defaultValue: 'Music videos folder',
          })}
          htmlFor="music-videos-path"
          help={t('settings.library.folders.music.musicVideosHelp', {
            defaultValue: 'Where music videos are saved.',
          })}
        >
          <LibPath
            store={store}
            id="music-videos-path"
            check={checkAttrs(
              MUSIC_CHECK,
              t('settings.library.folders.music.musicVideosLabel', {
                defaultValue: 'Music videos folder',
              }),
            )}
            placeholder="./MusicVideos"
            value={text(library.music_videos_path) || './MusicVideos'}
            onChange={(v) => store.set('library', 'music_videos_path', v || './MusicVideos')}
          />
        </Row>
        <Row
          wide
          label={t('settings.library.folders.music.playlistsLabel', {
            defaultValue: 'Playlists folder',
          })}
          htmlFor="playlists-materialize-path"
          help={t('settings.library.folders.music.playlistsHelp', {
            defaultValue:
              'Where Organize by playlist builds playlist folders, as shortcuts into your library.',
          })}
          more={
            <>
              {t('settings.library.folders.music.playlistsMoreIntro', {
                defaultValue: 'Songs are never stored twice. Keep this ',
              })}
              <strong>
                {t('settings.library.folders.music.outside', { defaultValue: 'outside' })}
              </strong>
              {t('settings.library.folders.music.playlistsMoreTail', {
                defaultValue:
                  " your music library folder so your media server doesn't scan the same tracks twice. Organize by playlist is turned on per playlist: Playlists, a playlist's ⋯ menu, Settings.",
              })}
            </>
          }
        >
          <LibPath
            store={store}
            id="playlists-materialize-path"
            check={checkAttrs(
              MUSIC_CHECK,
              t('settings.library.folders.music.playlistsLabel', {
                defaultValue: 'Playlists folder',
              }),
            )}
            placeholder="./Playlists"
            value={text(playlists.materialize_path) || './Playlists'}
            onChange={(v) => store.set('playlists', 'materialize_path', v || './Playlists')}
          />
        </Row>
        <Row
          sub
          label={t('settings.library.folders.music.playlistStyleLabel', {
            defaultValue: 'Playlist folder style',
          })}
          htmlFor="playlists-materialize-mode"
          help={t('settings.library.folders.music.playlistStyleHelp', {
            defaultValue:
              "Symlinks use almost no space. Copies are for USB sticks and players that can't follow links.",
          })}
          more={t('settings.library.folders.music.playlistStyleMore', {
            defaultValue:
              "Symlinks fall back to copies on their own where the filesystem can't link (Windows without privileges, some network shares, FAT and exFAT drives).",
          })}
        >
          <Segmented
            id="playlists-materialize-mode"
            label={t('settings.library.folders.music.playlistStyleLabel', {
              defaultValue: 'Playlist folder style',
            })}
            value={mode}
            options={[
              {
                value: 'symlink',
                label: t('settings.library.folders.music.styleSymlinks', {
                  defaultValue: 'Symlinks',
                }),
              },
              {
                value: 'copy',
                label: t('settings.library.folders.music.styleCopies', { defaultValue: 'Copies' }),
              },
            ]}
            onChange={(value) => store.set('playlists', 'materialize_mode', value || 'symlink')}
          />
          <Btn
            small
            id="playlists-rebuild-btn"
            busy={rebuild.busy}
            onClick={() => void rebuildNow()}
          >
            {rebuild.busy
              ? t('settings.library.folders.m3u.rebuilding', { defaultValue: 'Rebuilding…' })
              : t('settings.library.folders.m3u.rebuildNow', {
                  defaultValue: 'Rebuild playlist folders now',
                })}
          </Btn>
        </Row>
        <div
          className={s.rowSay}
          id="playlists-rebuild-status"
          data-tone={rebuild.tone || undefined}
          role="status"
          hidden={!rebuild.text}
        >
          {rebuild.text}
          {rebuild.none ? (
            <>
              <a
                href="/sync"
                onClick={(event) => {
                  const go = shell().navigateToPage;
                  if (typeof go !== 'function') return;
                  event.preventDefault();
                  void go('sync');
                }}
              >
                {t('settings.library.folders.m3u.noneLink', { defaultValue: 'Playlists' })}
              </a>
              {t('settings.library.folders.m3u.noneAfterLink', {
                defaultValue: ", open a playlist's ⋯ menu, Settings.",
              })}
            </>
          ) : null}
        </div>
      </Card>

      <SectionLabel
        title={t('settings.library.folders.music.additionalTitle', {
          defaultValue: 'Additional music libraries',
        })}
        hint={t('settings.library.folders.music.additionalHint', {
          defaultValue:
            'Extra folders SoulSync should read. Your music library folder is already covered.',
        })}
      />
      <Card>
        <div className={s.cardPad}>
          <FolderRows
            id="music-paths-list"
            shown={loads > 0}
            rows={music}
            onRows={musicRows}
            onRemove={(rows) => {
              // a folder taken out on purpose: its records can be checked (#2827)
              const left = rows.map((r) => r.trim());
              const gone = music.map((r) => r.trim()).filter((p) => p && !left.includes(p));
              musicRows(rows);
              for (const path of gone) void offerRemovedFolder(path, () => store.flush());
            }}
            rowControl={(value) => {
              const path = value.trim();
              if (!path) return null;
              return (
                <label
                  className={s.inlineSwitch}
                  title={t('settings.library.folders.music.readOnlyTitle', {
                    defaultValue:
                      'SoulSync reads, plays and catalogues it, and never changes a file in it',
                  })}
                >
                  {t('settings.library.folders.music.readOnly', { defaultValue: 'Read-only' })}
                  <Switch
                    data-read-only-path={path}
                    aria-label={t('settings.library.folders.music.readOnlyAria', {
                      defaultValue: 'Read-only: {{path}}',
                      path,
                    })}
                    checked={readOnly.includes(path)}
                    onChange={(event) => {
                      const next = event.target.checked
                        ? [...readOnly.filter((p) => p !== path), path]
                        : readOnly.filter((p) => p !== path);
                      setReadOnly(next);
                      saveList('read_only_paths', next);
                    }}
                  />
                </label>
              );
            }}
            empty={t('settings.library.folders.music.extraEmpty', {
              defaultValue: 'No paths configured. Add path adds your music folders.',
            })}
            addLabel={t('settings.library.folders.music.addPath', { defaultValue: 'Add path' })}
            placeholder={t('settings.library.folders.music.extraPlaceholder', {
              defaultValue: '/music or C:\\Music',
            })}
            itemLabel={t('settings.library.folders.music.extraMusicFolder', {
              defaultValue: 'Extra music folder',
            })}
            check={checkAttrs(
              MUSIC_CHECK,
              t('settings.library.folders.music.extraMusicFolder', {
                defaultValue: 'Extra music folder',
              }),
              'existing',
            )}
          />
        </div>
        <p className={s.cardFoot}>
          <strong>
            {t('settings.library.folders.music.footRepeatStrong', {
              defaultValue: "You don't need to repeat it here.",
            })}
          </strong>
          {t('settings.library.folders.music.footRepeatOnly', { defaultValue: ' Only for ' })}
          <em>{t('settings.library.folders.music.footRepeatExtra', { defaultValue: 'extra' })}</em>
          {t('settings.library.folders.music.footRepeatTail', {
            defaultValue:
              ' music, like a second collection or an archive drive. Your music library folder is already read.',
          })}{' '}
          <strong>{t('settings.library.folders.music.docker', { defaultValue: 'Docker:' })}</strong>
          {t('settings.library.folders.music.footDockerTail', {
            defaultValue:
              ' mount the folder into the container read-write and add its container path here (like ',
          })}
          <code>/music2</code>
          {t('settings.library.folders.music.footDockerClose', { defaultValue: ').' })}
        </p>
        <p className={s.cardFoot}>
          <strong>
            {t('settings.library.folders.music.readOnly', { defaultValue: 'Read-only' })}
          </strong>
          {t('settings.library.folders.music.readOnlyFootTail', {
            defaultValue:
              " is for music that isn't SoulSync's to change: a shared NAS folder, another app's library, a collection you keep by hand. SoulSync reads, plays and catalogues it, and never writes a tag, a cover, lyrics or a ReplayGain value into it, never renames, moves, upgrades or deletes anything in it. Missing tracks of its albums download into your music library folder. A read-only mount works too.",
          })}
        </p>
      </Card>

      <LidarrImport />

      <SecondaryLibrary store={store} onFolder={libraryFolder} />

      <ExtraLibraries store={store} onFolder={libraryFolder} />

      {/* every music folder the media server has, and whether SoulSync scans
          it (library-coverage.tsx). "Add as a library folder" adds a row to
          the list above */}
      <SectionLabel
        title={t('settings.library.folders.music.serverFoldersTitle', {
          defaultValue: "Your media server's folders",
        })}
        hint={t('settings.library.folders.music.serverFoldersHint', {
          defaultValue: 'Which of them SoulSync can read, and what the rest need.',
        })}
      />
      <Card>
        <div className={s.cardPad}>
          <ServerFoldersSection
            bare
            onAddLibraryFolder={(path) => {
              const rows = music.map((r) => r.trim()).filter(Boolean);
              if (rows.includes(path)) return;
              const next = [...rows, path];
              setMusic(next);
              saveList('music_paths', next);
              refreshChecks('music');
            }}
          />
        </div>
      </Card>

      <SectionLabel
        title={t('settings.library.folders.music.sampleTitle', {
          defaultValue: 'Sample Studio folders',
        })}
        hint={t('settings.library.folders.music.sampleHint', {
          defaultValue: 'Where Sample Studio saves your chops. The first folder is the default.',
        })}
      />
      <Card>
        <div className={s.cardPad}>
          <FolderRows
            id="sample-paths-list"
            shown={loads > 0}
            rows={samples}
            onRows={(rows) => {
              setSamples(rows);
              saveList('sample_paths', rows);
            }}
            empty={t('settings.library.folders.music.sampleEmpty', {
              defaultValue:
                'No sample folders configured. Saved chops fall back to the default folder.',
            })}
            addLabel={t('settings.library.folders.music.addPath', { defaultValue: 'Add path' })}
            placeholder={t('settings.library.folders.music.samplePlaceholder', {
              defaultValue: '/samples or C:\\Samples',
            })}
            itemLabel={t('settings.library.folders.music.sampleFolder', {
              defaultValue: 'Sample folder',
            })}
            tagFor={(index) =>
              index === 0
                ? t('settings.library.folders.music.sampleDefaultTag', { defaultValue: 'default' })
                : null
            }
          />
        </div>
        <p className={s.cardFoot}>
          {t('settings.library.folders.music.sampleFootIntro', {
            defaultValue:
              'Chops are organized into Artist/Track folders inside the folder; the save dialog lets you pick another one per chop. Keep these ',
          })}
          <strong>
            {t('settings.library.folders.music.outside', { defaultValue: 'outside' })}
          </strong>
          {t('settings.library.folders.music.sampleFootTail', {
            defaultValue:
              " your music library so your media server doesn't index chops as albums. ",
          })}
          <strong>{t('settings.library.folders.music.docker', { defaultValue: 'Docker:' })}</strong>
          {t('settings.library.folders.music.sampleFootDocker', {
            defaultValue: ' mount the folder into the container, then add the ',
          })}
          <em>
            {t('settings.library.folders.music.sampleFootEm', { defaultValue: 'container-side' })}
          </em>
          {t('settings.library.folders.music.sampleFootEnd', { defaultValue: ' path here.' })}
        </p>
      </Card>
    </>
  );
}

export function PodcastFolders({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  return (
    <Card>
      <Row
        wide
        label={t('settings.library.folders.podcasts.label', { defaultValue: 'Podcasts folder' })}
        htmlFor="podcasts-path"
        help={t('settings.library.folders.podcasts.help', {
          defaultValue: 'Where downloaded podcast episodes are saved and organized.',
        })}
      >
        <LibPath
          store={store}
          id="podcasts-path"
          check={checkAttrs(
            'podcasts',
            t('settings.library.folders.podcasts.label', { defaultValue: 'Podcasts folder' }),
          )}
          placeholder={isDocker(settings) ? '/app/podcasts' : './podcasts'}
          value={podcastsPath(settings)}
          onChange={(v) => {
            // one folder, saved under both keys, as the collector did
            store.set('podcasts', 'download_path', v || './podcasts');
            store.set('library', 'podcasts_path', v || './podcasts');
          }}
        />
      </Row>
    </Card>
  );
}

/**
 * The three M3U path options. They were in Library > Folders; DESIGN 3.3 puts
 * every M3U setting on Discovery > Playlists, so that tab draws these.
 */
export function M3uExportOptions({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const m3u = settings.m3u_export || {};
  return (
    <div data-ui="" data-m3u-paths="" className={s.stack}>
      <Card
        title={t('settings.library.folders.m3u.title', { defaultValue: 'M3U paths' })}
        hint={t('settings.library.folders.m3u.hint', {
          defaultValue: 'How track paths are written in saved M3U files',
        })}
      >
        <Row
          label={t('settings.library.folders.m3u.relativeLabel', {
            defaultValue: 'Write M3U entries relative to the playlist file',
          })}
          htmlFor="m3u-relative-paths"
          help={t('settings.library.folders.m3u.relativeHelp', {
            defaultValue:
              'Entries become ../Artist/Album/01 - Song.flac instead of the full path SoulSync sees.',
          })}
          more={t('settings.library.folders.m3u.relativeMore', {
            defaultValue:
              "So a saved M3U still works when the folder is opened from a network share, another machine or a sync tool. Tracks that don't share a folder with the playlist keep their full path, and the base path and prefix rewrite below still apply to those.",
          })}
        >
          <Switch
            id="m3u-relative-paths"
            checked={m3u.relative_paths === true}
            onChange={(event) => store.set('m3u_export', 'relative_paths', event.target.checked)}
          />
        </Row>
        <Row
          wide
          label={t('settings.library.folders.m3u.baseLabel', {
            defaultValue: 'M3U entry base path',
          })}
          htmlFor="m3u-entry-base-path"
          help={t('settings.library.folders.m3u.baseHelp', {
            defaultValue: 'An optional prefix added to every track path in exported M3U files.',
          })}
          more={
            <>
              {t('settings.library.folders.m3u.baseMoreIntro', {
                defaultValue: 'Use this when your media server needs absolute paths (like ',
              })}
              <code>/mnt/music</code>
              {t('settings.library.folders.m3u.baseMoreTail', { defaultValue: ').' })}
            </>
          }
        >
          <LibPath
            store={store}
            id="m3u-entry-base-path"
            placeholder={t('settings.library.folders.m3u.basePlaceholder', {
              defaultValue: 'like /mnt/music (empty uses paths as stored)',
            })}
            value={text(m3u.entry_base_path)}
            onChange={(v) => store.set('m3u_export', 'entry_base_path', v)}
          />
        </Row>
        <Row
          wide
          label={t('settings.library.folders.m3u.rewriteLabel', {
            defaultValue: 'M3U path prefix rewrite',
          })}
          htmlFor="m3u-rewrite-from"
          help={t('settings.library.folders.m3u.rewriteHelp', {
            defaultValue:
              'Swaps a path prefix on every entry, so a playlist written inside a container plays on another machine.',
          })}
          more={
            <>
              {t('settings.library.folders.m3u.rewriteMoreIntro', {
                defaultValue: 'A playlist written inside a container (',
              })}
              <code>/data/media/…</code>
              {t('settings.library.folders.m3u.rewriteMoreMiddle', {
                defaultValue:
                  ') then plays directly on the machine that mounts the same storage elsewhere (',
              })}
              <code>M:/media/…</code>
              {t('settings.library.folders.m3u.rewriteMoreTail', {
                defaultValue:
                  "). Entries that don't start with the prefix pass through unchanged. Leave both empty to turn it off.",
              })}
            </>
          }
        >
          <div className={s.pair}>
            <TextField
              full
              mono
              id="m3u-rewrite-from"
              aria-label={t('settings.library.folders.m3u.replaceAria', {
                defaultValue: 'Replace this prefix',
              })}
              placeholder={t('settings.library.folders.m3u.replacePlaceholder', {
                defaultValue: 'replace this prefix, like /data/media',
              })}
              value={text(m3u.rewrite_from)}
              onChange={(event) => store.set('m3u_export', 'rewrite_from', event.target.value)}
            />
            <TextField
              full
              mono
              id="m3u-rewrite-to"
              aria-label={t('settings.library.folders.m3u.withAria', {
                defaultValue: 'With this',
              })}
              placeholder={t('settings.library.folders.m3u.withPlaceholder', {
                defaultValue: 'with this, like M:/media',
              })}
              value={text(m3u.rewrite_to)}
              onChange={(event) => store.set('m3u_export', 'rewrite_to', event.target.value)}
            />
          </div>
        </Row>
      </Card>
    </div>
  );
}

export { audiobooksPath };
