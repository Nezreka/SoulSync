/**
 * Coming from Lidarr: look at a Lidarr setup and bring in its music folders
 * (read-only by default, so Lidarr's files are never touched) and its artists
 * (to the watchlist, by MusicBrainz id). Lidarr is only read, never changed.
 * The server side is core/lidarr_import.py.
 */

import { useState } from 'react';

import { useTranslation } from '@/i18n';

import { Btn, Card, Row, SectionLabel, Segmented, Switch, TextField } from '../ui';
import s from '../ui/settings.module.css';
import { postJson } from './quality';

type Root = {
  lidarr_path: string;
  name: string;
  artists: number;
  visible: boolean;
  already_added: boolean;
};
type Preview = {
  success?: boolean;
  error?: string;
  roots: Root[];
  artists: { total: number; monitored: number; with_mbid: number; sample: string[] };
  missing_albums: number | null;
};
type Pick = { on: boolean; path: string; readOnly: boolean };
type Result = {
  success?: boolean;
  error?: string;
  folders?: {
    added: { path: string; read_only: boolean; new: boolean }[];
    refused: { path: string; why: string }[];
  };
  artists?: { added?: number; already?: number; skipped?: number; error?: string };
  scan?: boolean;
};

export function LidarrImport() {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [picks, setPicks] = useState<Record<string, Pick>>({});
  const [artists, setArtists] = useState('monitored');
  const [result, setResult] = useState<Result | null>(null);

  const look = async () => {
    setBusy(true);
    setError('');
    setResult(null);
    try {
      const got = (await postJson('/api/lidarr-import/preview', {})) as unknown as Preview;
      if (!got.success) {
        setError(
          got.error ||
            t('settings.library.lidarrImport.errorRead', { defaultValue: 'Couldn’t read Lidarr.' }),
        );
        return;
      }
      setPreview(got);
      const next: Record<string, Pick> = {};
      for (const r of got.roots) {
        next[r.lidarr_path] = {
          on: !r.already_added && r.visible,
          path: r.lidarr_path,
          readOnly: true,
        };
      }
      setPicks(next);
    } catch {
      setError(
        t('settings.library.lidarrImport.errorReach', { defaultValue: 'Couldn’t reach SoulSync.' }),
      );
    } finally {
      setBusy(false);
    }
  };

  const bring = async () => {
    setBusy(true);
    setError('');
    try {
      const folders = Object.values(picks)
        .filter((p) => p.on && p.path.trim())
        .map((p) => ({ path: p.path.trim(), read_only: p.readOnly }));
      const got = (await postJson('/api/lidarr-import/apply', {
        folders,
        artists,
      })) as unknown as Result;
      if (!got.success)
        setError(
          got.error ||
            t('settings.library.lidarrImport.errorBring', {
              defaultValue: 'Couldn’t bring it in.',
            }),
        );
      else setResult(got);
    } catch {
      setError(
        t('settings.library.lidarrImport.errorReach', { defaultValue: 'Couldn’t reach SoulSync.' }),
      );
    } finally {
      setBusy(false);
    }
  };

  const set = (key: string, change: Partial<Pick>) =>
    setPicks((all) => ({ ...all, [key]: { ...all[key], ...change } }));

  return (
    <>
      <SectionLabel
        title={t('settings.library.lidarrImport.title', { defaultValue: 'Coming from Lidarr' })}
        hint={t('settings.library.lidarrImport.hint', {
          defaultValue:
            "Bring a Lidarr setup's folders and artists in. Lidarr is only read, never changed.",
        })}
      />
      <Card>
        <div className={s.cardPad} id="lidarr-import">
          {!preview ? (
            <Row
              label={t('settings.library.lidarrImport.lookLabel', {
                defaultValue: 'Look at my Lidarr',
              })}
              help={t('settings.library.lidarrImport.lookHelp', {
                defaultValue: 'Uses the Lidarr address and API key from Downloads > Lidarr.',
              })}
            >
              <Btn id="lidarr-import-look" busy={busy} onClick={() => void look()}>
                {t('settings.library.lidarrImport.lookButton', { defaultValue: 'Look at Lidarr' })}
              </Btn>
            </Row>
          ) : (
            <>
              <p className={s.cardFoot}>
                {t('settings.library.lidarrImport.hasArtists', { defaultValue: 'Lidarr has ' })}
                <strong>{preview.artists.total}</strong>
                {t('settings.library.lidarrImport.artistsOpen', { defaultValue: ' artists (' })}
                {preview.artists.monitored}
                {t('settings.library.lidarrImport.monitoredClose', {
                  defaultValue: ' monitored)',
                })}
                {preview.missing_albums != null ? (
                  <>
                    {' '}
                    {t('settings.library.lidarrImport.missingText', {
                      defaultValue: 'and is missing ',
                    })}
                    <strong>{preview.missing_albums}</strong>
                    {t('settings.library.lidarrImport.missingTail', {
                      defaultValue: ' monitored albums',
                    })}
                  </>
                ) : null}
                .
              </p>
              {preview.roots.map((r) => {
                const p = picks[r.lidarr_path];
                if (!p) return null;
                return (
                  <Row
                    key={r.lidarr_path}
                    label={t('settings.library.lidarrImport.rootLabel', {
                      defaultValue: '{{name}} ({{count}} artists)',
                      count: r.artists,
                      name: r.name,
                    })}
                    help={
                      r.already_added
                        ? t('settings.library.lidarrImport.rootAlready', {
                            defaultValue: 'Already one of your music folders.',
                          })
                        : r.visible
                          ? t('settings.library.lidarrImport.rootVisible', {
                              defaultValue: 'SoulSync can see this folder.',
                            })
                          : t('settings.library.lidarrImport.rootHidden', {
                              defaultValue:
                                'SoulSync can’t see this path. In Docker, mount it and type the path inside the container.',
                            })
                    }
                    wide
                  >
                    <label className={s.inlineSwitch}>
                      {t('settings.library.lidarrImport.addLabel', { defaultValue: 'Add' })}
                      <Switch
                        data-lidarr-root={r.lidarr_path}
                        aria-label={t('settings.library.lidarrImport.addAria', {
                          defaultValue: 'Add {{name}}',
                          name: r.name,
                        })}
                        checked={p.on}
                        onChange={(e) => set(r.lidarr_path, { on: e.target.checked })}
                      />
                    </label>
                    <TextField
                      wide
                      mono
                      aria-label={t('settings.library.lidarrImport.whereAria', {
                        defaultValue: 'Where SoulSync sees {{name}}',
                        name: r.name,
                      })}
                      value={p.path}
                      disabled={!p.on}
                      onChange={(e) => set(r.lidarr_path, { path: e.target.value })}
                    />
                    <label className={s.inlineSwitch}>
                      {t('settings.library.lidarrImport.readOnlyLabel', {
                        defaultValue: 'Read-only',
                      })}
                      <Switch
                        aria-label={t('settings.library.lidarrImport.readOnlyAria', {
                          defaultValue: 'Read-only: {{name}}',
                          name: r.name,
                        })}
                        checked={p.readOnly}
                        disabled={!p.on}
                        onChange={(e) => set(r.lidarr_path, { readOnly: e.target.checked })}
                      />
                    </label>
                  </Row>
                );
              })}
              <Row
                label={t('settings.library.lidarrImport.artistsLabel', {
                  defaultValue: 'Artists to your watchlist',
                })}
                help={t('settings.library.lidarrImport.artistsHelp', {
                  defaultValue:
                    "By their MusicBrainz id. The watchlist's discography backfill fills what's missing.",
                })}
              >
                <Segmented
                  id="lidarr-import-artists"
                  label={t('settings.library.lidarrImport.artistsLabel', {
                    defaultValue: 'Artists to your watchlist',
                  })}
                  value={artists}
                  onChange={setArtists}
                  options={[
                    {
                      value: 'monitored',
                      label: t('settings.library.lidarrImport.optMonitored', {
                        count: preview.artists.monitored,
                        defaultValue: 'Monitored ({{count}})',
                      }),
                    },
                    {
                      value: 'all',
                      label: t('settings.library.lidarrImport.optAll', {
                        count: preview.artists.total,
                        defaultValue: 'All ({{count}})',
                      }),
                    },
                    {
                      value: 'none',
                      label: t('settings.library.lidarrImport.optNone', { defaultValue: 'None' }),
                    },
                  ]}
                />
              </Row>
              <Row
                label={t('settings.library.lidarrImport.bringLabel', {
                  defaultValue: 'Bring it in',
                })}
                help={t('settings.library.lidarrImport.bringHelp', {
                  defaultValue: 'Adds the folders, scans them, and adds the artists.',
                })}
              >
                <Btn
                  kind="primary"
                  id="lidarr-import-apply"
                  busy={busy}
                  onClick={() => void bring()}
                >
                  {t('settings.library.lidarrImport.bringLabel', { defaultValue: 'Bring it in' })}
                </Btn>
              </Row>
            </>
          )}
          <div
            className={s.rowSay}
            role="status"
            hidden={!error && !result}
            data-tone={error ? 'error' : 'ok'}
          >
            {error ||
              (result
                ? [
                    result.folders?.added.length
                      ? t('settings.library.lidarrImport.addedFolders', {
                          count: result.folders.added.length,
                          defaultValue: '{{count}} folder(s) added',
                        }) +
                        (result.scan
                          ? t('settings.library.lidarrImport.scanningNow', {
                              defaultValue: ', scanning now',
                            })
                          : '') +
                        '.'
                      : t('settings.library.lidarrImport.noNewFolders', {
                          defaultValue: 'No new folders.',
                        }),
                    ...(result.folders?.refused ?? []).map((r) => `${r.path}: ${r.why}`),
                    result.artists?.error
                      ? result.artists.error
                      : result.artists
                        ? t('settings.library.lidarrImport.addedArtists', {
                            count: result.artists.added ?? 0,
                            defaultValue: '{{count}} artist(s) added to your watchlist',
                          }) +
                          (result.artists.already
                            ? t('settings.library.lidarrImport.alreadyThere', {
                                count: result.artists.already,
                                defaultValue: ', {{count}} already there',
                              })
                            : '') +
                          '.'
                        : '',
                  ]
                    .filter(Boolean)
                    .join(' ')
                : '')}
          </div>
        </div>
      </Card>
    </>
  );
}
