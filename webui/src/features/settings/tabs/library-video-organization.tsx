/**
 * The video organization settings (video-organization.ts), drawn where DESIGN
 * 3.3 puts each one (settings-bic phase 4):
 *   Library > Naming, Video: the movie, episode and YouTube templates with an
 *     example under each, and colons in titles;
 *   Library > Import and files, Video: when a file finishes, ffprobe, replace,
 *     the recycle bin;
 *   Library > Tags and artwork, Video: subtitles carried along, artwork, NFO;
 *   Library > Subtitles: the whole subtitles group, the provider chain on the
 *     shared order list;
 *   Quality > YouTube: SponsorBlock and embedded subtitles (YoutubeFileOptions);
 *   Downloads > Behaviour, Video: the YouTube follow count (YoutubeFollowCount).
 * The minimum free disk space is drawn beside the download folder on Folders.
 *
 * It is one object on the server, saved whole: a switch or a pick saves at
 * once, a text field when it is left, as before. Each block listens for its
 * own fields being left (VoBlock).
 */

import { type ReactNode, useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import {
  Btn,
  Card,
  Mark,
  More,
  Note,
  NumberField,
  OrderList,
  Row,
  SectionLabel,
  Segmented,
  Select,
  StatusWords,
  Switch,
  TemplateField,
  TestAction,
  TextField,
  type Tone,
} from '../ui';
import s from '../ui/settings.module.css';
import { shell, useBusyGate } from './library-card';
import {
  ANIME_EG,
  EPISODE_EG,
  MISSING_SUBS_JOB,
  MOVIE_EG,
  RESOLUTION_KEYS,
  SUBCHAIN_NETWORK_IDS,
  YOUTUBE_EG,
  WHISPER_ORDER,
  episodeMinutes,
  etaWords,
  jobLine,
  renderTemplate,
  resLabelField,
  subchainMeta,
  useVideoOrganization,
  videoOrganization,
  whisperBytes,
  withResolutionLabel,
  type WhisperStatus,
} from './video-organization';

/** the text fields that save when left (the browser's change event) */
const SAVED_WHEN_LEFT: Record<string, true> = {
  'vo-res-label-2160p': true,
  'vo-res-label-1080p': true,
  'vo-res-label-720p': true,
  'vo-res-label-480p': true,
  'vo-movie-template': true,
  'vo-episode-template': true,
  'vo-anime-episode-template': true,
  'vo-youtube-template': true,
  'vo-recycle-days': true,
  'vo-recycle-path': true,
  'vo-min-free': true,
  'vo-yt-follow-count': true,
  'vo-sub-min-score': true,
  'vo-sub-daily-quota': true,
  'vo-sub-upgrade-delta': true,
  'vo-sub-worker-interval': true,
  'vo-sub-worker-batch': true,
  'vo-ai-wait': true,
};

const save = (key: string, value: string | boolean) =>
  void videoOrganization.change({ [key]: value });

const MOVIE_PH = '$title ($year)/$title ($year) $quality';
const EPISODE_PH = '$series/Season $season/$series - S$seasonE$episode - $episodetitle $quality';
const YOUTUBE_PH = '$channel/Season $year/$channel - $sxe - $title';
const ANIME_PH =
  '$series/Season $season/$series - S$seasonE$episode - $absolute - $episodetitle $quality';

/**
 * A block of video organization settings: it loads them, says when they are
 * loading or failed (with Retry), turns its controls off meanwhile, and saves
 * a text field that is left (the languages are checked first).
 */
function VoBlock({ id, children }: { id?: string; children: ReactNode }) {
  const { t } = useTranslation();
  const { status } = useVideoOrganization();
  const block = useRef<HTMLDivElement | null>(null);
  const busy = status === 'loading' || status === 'failed';
  useBusyGate(block, busy);
  useEffect(() => {
    const el = block.current;
    if (!el) return;
    const left = (event: Event) => {
      const target = (event.target as Element | null)?.id || '';
      if (target === 'vo-sub-langs') videoOrganization.commitLangs();
      else if (SAVED_WHEN_LEFT[target]) void videoOrganization.save();
    };
    el.addEventListener('change', left);
    return () => el.removeEventListener('change', left);
  }, []);
  return (
    <div
      id={id}
      ref={block}
      className={s.stack}
      aria-busy={status === 'idle' ? undefined : busy ? 'true' : 'false'}
    >
      {busy ? (
        <p className={s.loadNote} role="status">
          {status === 'loading' ? (
            t('settings.common.libraryVideoOrg.loadingNote', {
              defaultValue: 'Loading saved video settings...',
            })
          ) : (
            <>
              {t('settings.common.libraryVideoOrg.loadFailed', {
                defaultValue: 'Could not load saved video settings.',
              })}{' '}
              <button
                type="button"
                className="stg-library-retry"
                onClick={() => void videoOrganization.load()}
              >
                {t('common.action.retry', { defaultValue: 'Retry' })}
              </button>
            </>
          )}
        </p>
      ) : null}
      {children}
    </div>
  );
}

function Check({
  id,
  field,
  label,
  help,
  more,
  sub,
  disabled,
}: {
  id: string;
  field: string;
  label: ReactNode;
  help?: ReactNode;
  more?: ReactNode;
  sub?: boolean;
  disabled?: boolean;
}) {
  const { form, status } = useVideoOrganization();
  // off while the settings load, as every control of the block is
  const busy = status === 'loading' || status === 'failed';
  return (
    <Row label={label} htmlFor={id} help={help} more={more} sub={sub} off={disabled}>
      <Switch
        id={id}
        checked={!!form[field]}
        disabled={busy || disabled}
        onChange={(event) => save(field, event.target.checked)}
      />
    </Row>
  );
}

/** a field typed in: the value kept, saved when it is left (the block hears it) */
function useField(field: string) {
  const { form } = useVideoOrganization();
  return {
    value: String(form[field] ?? ''),
    onChange: (value: string) => videoOrganization.edit({ [field]: value }),
  };
}

function Num({
  id,
  field,
  min,
  max,
  step = '1',
  unit,
  placeholder,
}: {
  id: string;
  field: string;
  min: string;
  max?: string;
  step?: string;
  unit?: string;
  placeholder?: string;
}) {
  const f = useField(field);
  return (
    <NumberField
      id={id}
      min={min}
      max={max}
      step={step}
      unit={unit}
      placeholder={placeholder}
      value={f.value}
      onChange={(event) => f.onChange(event.target.value)}
    />
  );
}

// ── Naming > Video ──

function useExamples() {
  const { form, loads } = useVideoOrganization();
  const colons = String(form.colon_replacement || 'delete');
  const example = (field: string, placeholder: string, eg: Record<string, string>, ext: string) =>
    loads
      ? renderTemplate(
          String(form[field] || '') || placeholder,
          withResolutionLabel(eg, form),
          colons,
        ) + ext
      : null;
  return {
    movie: example('movie_template', MOVIE_PH, MOVIE_EG, '.mkv'),
    episode: example('episode_template', EPISODE_PH, EPISODE_EG, '.mkv'),
    // an empty anime template means anime uses the episode template, so that
    // is what it shows, drawn on an anime sample
    anime: loads
      ? renderTemplate(
          String(form.anime_episode_template || '') ||
            String(form.episode_template || '') ||
            EPISODE_PH,
          withResolutionLabel(ANIME_EG, form),
          colons,
        ) + '.mkv'
      : null,
    youtube: example('youtube_template', YOUTUBE_PH, YOUTUBE_EG, '.mp4'),
  };
}

/** "a/b/c.mkv" as the template field's folders and file */
const crumbs = (path: string | null) => {
  if (!path) return null;
  const parts = path.split('/').filter(Boolean);
  return { folders: parts.slice(0, -1), file: parts[parts.length - 1] };
};

function VideoTemplate({
  id,
  field,
  label,
  placeholder,
  example,
  help,
  more,
}: {
  id: string;
  field: string;
  label: string;
  placeholder: string;
  example: string | null;
  help: ReactNode;
  more?: ReactNode;
}) {
  const f = useField(field);
  return (
    <Row stack label={label} htmlFor={id} help={help} more={more}>
      <TemplateField
        id={id}
        value={f.value}
        onChange={f.onChange}
        placeholder={placeholder}
        preview={crumbs(example)}
      />
      {/* the example as one line too, as before */}
      <code hidden id={`${id.replace('-template', '')}-preview`}>
        {example ?? '…'}
      </code>
    </Row>
  );
}

export function VideoNaming() {
  const { t } = useTranslation();
  const { form } = useVideoOrganization();
  const eg = useExamples();
  async function reset() {
    const confirm = shell().showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: t('settings.common.libraryVideoOrg.resetTitle', {
          defaultValue: 'Put the standard layout back?',
        }),
        message: t('settings.common.libraryVideoOrg.resetMessage', {
          defaultValue:
            'The movie, episode and YouTube templates go back to the Radarr and Sonarr standard. So do when a file finishes (copy), ffprobe, replace and carry subtitles (on), artwork, NFO and downloading subtitles (off), subtitle languages (en), the recycle bin (on, 7 days), SponsorBlock (off), minimum free space (0) and the YouTube follow count (5). Colons, the provider chain, Whisper and the advanced subtitle numbers stay.',
        }),
        confirmText: t('settings.common.libraryVideoOrg.resetConfirm', {
          defaultValue: 'Put it back',
        }),
        cancelText: t('settings.common.libraryVideoOrg.resetCancel', {
          defaultValue: 'Keep mine',
        }),
      });
      if (!ok) return;
    }
    void videoOrganization.reset();
  }
  return (
    <VoBlock id="organization-video-panel">
      <SectionLabel
        title={t('settings.common.libraryVideoOrg.templatesTitle', {
          defaultValue: 'Path templates',
        })}
        hint={t('settings.common.libraryVideoOrg.templatesHint', {
          defaultValue: 'Folders split on /, the last part is the file name',
        })}
        action={
          <Btn kind="ghost" small icon="undo" id="vo-reset" onClick={() => void reset()}>
            {t('settings.common.libraryVideoOrg.resetToDefaults', {
              defaultValue: 'Reset to defaults',
            })}
          </Btn>
        }
      />
      <Card>
        <VideoTemplate
          id="vo-movie-template"
          field="movie_template"
          label={t('settings.common.libraryVideoOrg.movieTemplateLabel', {
            defaultValue: 'Movie path template',
          })}
          placeholder={MOVIE_PH}
          example={eg.movie}
          help={t('settings.common.libraryVideoOrg.movieTemplateHelp', {
            defaultValue: 'Filled in with The Matrix (1999) as the example.',
          })}
          more={
            <>
              {t('settings.common.libraryVideoOrg.movieMoreVars', {
                defaultValue:
                  'Variables: $title, $titlefirst, $year, $quality (like Bluray-1080p), $resolution, $source, $codec, $edition, $audiolangs, $sublangs, $tmdbid, $imdbid. ',
              })}
              <code>[$audiolangs]</code>
              {t('settings.common.libraryVideoOrg.movieMoreGives', {
                defaultValue: ' gives ',
              })}
              <code>[JA+EN]</code>
              {t('settings.common.libraryVideoOrg.movieMoreTail', {
                defaultValue: ' and disappears when a file has no language tags.',
              })}
            </>
          }
        />
        <VideoTemplate
          id="vo-episode-template"
          field="episode_template"
          label={t('settings.common.libraryVideoOrg.episodeTemplateLabel', {
            defaultValue: 'Episode path template',
          })}
          placeholder={EPISODE_PH}
          example={eg.episode}
          help={t('settings.common.libraryVideoOrg.episodeTemplateHelp', {
            defaultValue: 'Filled in with Dexter: Resurrection, its first episode, as the example.',
          })}
          more={t('settings.common.libraryVideoOrg.episodeTemplateMore', {
            defaultValue:
              "Variables: $series, $season (01), $seasonraw (1), $episode (01), $episodetitle, $year, $quality, $resolution, $source, $codec, $audiolangs, $sublangs, $tmdbid, $imdbid, $tvdbid (the show's ids), $absolute (001, the episode's number counted across every season, for anime).",
          })}
        />
        <VideoTemplate
          id="vo-anime-episode-template"
          field="anime_episode_template"
          label={t('settings.common.libraryVideoOrg.animeTemplateLabel', {
            defaultValue: 'Anime episode path template',
          })}
          placeholder={ANIME_PH}
          example={eg.anime}
          help={t('settings.common.libraryVideoOrg.animeTemplateHelp', {
            defaultValue:
              'Used for anime shows (set by hand, or in a library marked Anime) instead of the episode template. Leave it empty and anime is named like any other show.',
          })}
          more={t('settings.common.libraryVideoOrg.animeTemplateMore', {
            defaultValue:
              "Same variables as episodes. Add $absolute for the episode's number counted across every season (026 for S02E01 when season 1 has 25), the way anime releases are numbered, but keep S$seasonE$episode in it too: that's what your media server matches on.",
          })}
        />
        <Row
          label={t('settings.common.libraryVideoOrg.colonsLabel', {
            defaultValue: 'Colons in titles',
          })}
          htmlFor="vo-colon-replacement"
          help={t('settings.common.libraryVideoOrg.colonsHelp', {
            defaultValue:
              "File systems don't allow a colon, so it is replaced in movie and episode names. Mass Rename brings files you have in line.",
          })}
        >
          <Select
            id="vo-colon-replacement"
            value={String(form.colon_replacement ?? '')}
            onChange={(event) => save('colon_replacement', event.target.value)}
            options={[
              {
                value: 'delete',
                label: t('settings.common.libraryVideoOrg.colonDelete', {
                  defaultValue: 'Delete (Dexter Resurrection)',
                }),
              },
              {
                value: 'smart',
                label: t('settings.common.libraryVideoOrg.colonSmart', {
                  defaultValue: 'Smart (Dexter - Resurrection, 12:30 becomes 12-30)',
                }),
              },
              {
                value: 'space_dash_space',
                label: t('settings.common.libraryVideoOrg.colonSpaceDash', {
                  defaultValue: 'Space dash space (Dexter - Resurrection)',
                }),
              },
              {
                value: 'dash',
                label: t('settings.common.libraryVideoOrg.colonDash', {
                  defaultValue: 'Dash (Dexter- Resurrection)',
                }),
              },
            ]}
          />
        </Row>
        <VideoTemplate
          id="vo-youtube-template"
          field="youtube_template"
          label={t('settings.common.libraryVideoOrg.youtubeTemplateLabel', {
            defaultValue: 'YouTube path template',
          })}
          placeholder={YOUTUBE_PH}
          example={eg.youtube}
          help={t('settings.common.libraryVideoOrg.youtubeTemplateHelp', {
            defaultValue: 'Followed YouTube channels are organized as a TV show.',
          })}
          more={
            <>
              {t('settings.common.libraryVideoOrg.youtubeMoreVars', {
                defaultValue:
                  "Variables: $channel, $year, $sxe (s2024e0315, so Plex and Jellyfin index episodes without an online agent), $date (2024-03-15), $month (03), $day (15), $title, $videoid. Plex tip: set the YouTube library's agent to ",
              })}
              <strong>
                {t('settings.common.libraryVideoOrg.youtubeMoreAgent', {
                  defaultValue: 'Personal Media Shows',
                })}
              </strong>
              {t('settings.common.libraryVideoOrg.youtubeMoreTail', {
                defaultValue:
                  '; episode titles then come straight from the file name, and the channel folder gets its poster and fanart on its own.',
              })}
            </>
          }
        />
      </Card>
      <ResolutionLabels />
    </VoBlock>
  );
}

/** #2466: what $resolution says, per resolution, with the movie template's
 *  result for each one as you type */
function ResolutionLabels() {
  const { t } = useTranslation();
  const { form, loads } = useVideoOrganization();
  const colons = String(form.colon_replacement || 'delete');
  const tmpl = String(form.movie_template || '') || MOVIE_PH;
  const usesIt = /\$\{?resolution\b/.test(tmpl);
  return (
    <>
      <SectionLabel
        title={t('settings.common.libraryVideoOrg.resTitle', {
          defaultValue: 'Resolution labels',
        })}
        hint={t('settings.common.libraryVideoOrg.resHint', {
          defaultValue: 'What $resolution says in your templates. Leave one empty to keep it as is',
        })}
      />
      <Card>
        {RESOLUTION_KEYS.map((key) => (
          <ResolutionLabel
            key={key}
            res={key}
            preview={
              loads && usesIt
                ? renderTemplate(
                    tmpl,
                    withResolutionLabel({ ...MOVIE_EG, resolution: key }, form),
                    colons,
                  )
                    .split('/')
                    .pop() + '.mkv'
                : null
            }
          />
        ))}
        {usesIt ? null : (
          <Note info>
            {t('settings.common.libraryVideoOrg.resNoteLead', {
              defaultValue:
                "Your movie template doesn't use $resolution, so these change nothing there yet. Add it like ",
            })}
            <code>$title ($year) [$resolution]</code>
            {t('settings.common.libraryVideoOrg.resNoteTail', {
              defaultValue: '. Mass Rename brings files you have in line.',
            })}
          </Note>
        )}
      </Card>
    </>
  );
}

function ResolutionLabel({ res, preview }: { res: string; preview: string | null }) {
  const { t } = useTranslation();
  const f = useField(resLabelField(res));
  return (
    <Row
      label={
        res === '480p'
          ? t('settings.common.libraryVideoOrg.sdLabel', { defaultValue: 'SD (480p, 576p)' })
          : res
      }
      htmlFor={`vo-res-label-${res}`}
      help={
        preview
          ? t('settings.common.libraryVideoOrg.resExample', {
              defaultValue: 'Example: {{preview}}',
              preview,
            })
          : undefined
      }
    >
      <TextField
        id={`vo-res-label-${res}`}
        placeholder={res}
        value={f.value}
        onChange={(event) => f.onChange(event.target.value)}
      />
    </Row>
  );
}

/** what the last torrent import did, from GET /api/video/organization/hardlinks */
export interface HardlinkLast {
  ok?: boolean;
  message?: string;
  download_dir?: string;
  library_dir?: string;
}

/** one real link test, from POST /api/video/organization/hardlinks/check */
export interface HardlinkCheck {
  ok?: boolean;
  message?: string;
  download_dir?: string;
  library_dir?: string;
}

const HARDLINKS_URL = '/api/video/organization/hardlinks';

/**
 * Whether hardlinks really work (#2763): the last torrent import's outcome
 * (a copy because the folders are on two mounts is said here, not only in a
 * log line), and a Check hardlinks button that makes a real link between
 * the download and library folders.
 */
export function HardlinkStatus({ on }: { on: boolean }) {
  const { t } = useTranslation();
  // asked once the video settings loaded, so the tab still loads on demand
  const { status } = useVideoOrganization();
  const loaded = status === 'loaded';
  const [last, setLast] = useState<HardlinkLast | null>(null);
  const [folder, setFolder] = useState('');
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ tone: Tone; text: string; results: HardlinkCheck[] }>({
    tone: 'idle',
    text: '',
    results: [],
  });
  useEffect(() => {
    if (!loaded) return;
    let live = true;
    fetch(HARDLINKS_URL, { headers: { Accept: 'application/json' } })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: { last?: HardlinkLast | null } | null) => {
        if (live) setLast(data?.last ?? null);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [loaded]);
  const check = async () => {
    setBusy(true);
    try {
      const r = await fetch(`${HARDLINKS_URL}/check`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(folder.trim() ? { download_dir: folder.trim() } : {}),
      });
      const data = (await r.json().catch(() => ({}))) as {
        success?: boolean;
        ok?: boolean;
        error?: string;
        results?: HardlinkCheck[];
      };
      const checkFailed = t('settings.common.libraryVideoOrg.checkFailed', {
        defaultValue: 'The check failed.',
      });
      if (!data.success) {
        setSaid({ tone: 'bad', text: data.error || checkFailed, results: [] });
      } else {
        setSaid({
          tone: data.ok ? 'ok' : 'bad',
          text: data.ok
            ? t('settings.common.libraryVideoOrg.hardlinksWork', {
                defaultValue: 'Hardlinks work',
              })
            : t('settings.common.libraryVideoOrg.hardlinksImpossible', {
                defaultValue: "Hardlinks aren't possible",
              }),
          results: data.results || [],
        });
      }
    } catch {
      setSaid({
        tone: 'bad',
        text: t('settings.common.libraryVideoOrg.checkFailed', {
          defaultValue: 'The check failed.',
        }),
        results: [],
      });
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      {on && last && !last.ok && last.message ? (
        <Note>
          <span id="vo-hardlinks-last">{last.message}</span>
        </Note>
      ) : null}
      {on && last?.ok ? (
        <Note info>
          <span id="vo-hardlinks-last">
            {t('settings.common.libraryVideoOrg.lastHardlinkNote', {
              defaultValue:
                'The last torrent went in as a hardlink: the torrent folder and the library show the same file under two names, and it takes the disk once, not twice.',
            })}
          </span>
        </Note>
      ) : null}
      <Row
        sub
        off={!on}
        label={t('settings.common.libraryVideoOrg.checkHardlinks', {
          defaultValue: 'Check hardlinks',
        })}
        htmlFor="vo-hardlinks-folder"
        help={t('settings.common.libraryVideoOrg.checkHardlinksHelp', {
          defaultValue:
            'Makes a real hardlink from the download folder into each library folder and says if it worked. Leave the folder empty to use the one your last torrent came from.',
        })}
      >
        <TextField
          id="vo-hardlinks-folder"
          placeholder="/downloads/complete"
          value={folder}
          onChange={(event) => setFolder(event.target.value)}
        />
        <TestAction
          label={t('settings.common.libraryVideoOrg.checkHardlinks', {
            defaultValue: 'Check hardlinks',
          })}
          buttonId="vo-hardlinks-check"
          statusId="vo-hardlinks-said"
          tone={said.tone}
          said={said.text}
          busy={busy}
          onTest={() => void check()}
        />
      </Row>
      {said.results.map((res, i) => (
        <Note key={i} info={!!res.ok}>
          <span className="vo-hardlinks-result">{res.message}</span>
        </Note>
      ))}
    </>
  );
}

export function VideoImport() {
  const { t } = useTranslation();
  const { form } = useVideoOrganization();
  const recyclePath = useField('recycle_path');
  const recycle = !!form.recycle_deletes;
  return (
    <VoBlock>
      <SectionLabel
        title={t('settings.common.libraryVideoOrg.whenFileFinishes', {
          defaultValue: 'When a file finishes',
        })}
      />
      <Card>
        <Row
          label={t('settings.common.libraryVideoOrg.whenFileFinishes', {
            defaultValue: 'When a file finishes',
          })}
          htmlFor="vo-transfer-mode"
          help={t('settings.common.libraryVideoOrg.whenFileFinishesHelp', {
            defaultValue:
              'How a finished download goes from the download folder into your library.',
          })}
        >
          <Segmented
            id="vo-transfer-mode"
            label={t('settings.common.libraryVideoOrg.whenFileFinishes', {
              defaultValue: 'When a file finishes',
            })}
            value={String(form.transfer_mode || 'copy')}
            options={[
              {
                value: 'copy',
                label: t('settings.common.libraryVideoOrg.transferCopy', {
                  defaultValue: 'Copy in, then remove the source',
                }),
              },
              {
                value: 'move',
                label: t('settings.common.libraryVideoOrg.transferMove', {
                  defaultValue: 'Move into the library',
                }),
              },
            ]}
            onChange={(value) => save('transfer_mode', value)}
          />
        </Row>
        <Check
          id="vo-hardlinks"
          field="torrent_hardlinks"
          label={t('settings.common.libraryVideoOrg.hardlinkLabel', {
            defaultValue: 'Hardlink torrents instead of copying',
          })}
          help={t('settings.common.libraryVideoOrg.hardlinkHelp', {
            defaultValue:
              "A torrent keeps seeding the same file your library plays, so it doesn't take the disk twice. Needs the download and library folders on one mount; a copy is made when they aren't.",
          })}
        />
        <HardlinkStatus on={!!form.torrent_hardlinks} />
        <Check
          id="vo-verify"
          field="verify_with_ffprobe"
          label={t('settings.common.libraryVideoOrg.verifyLabel', {
            defaultValue: 'Verify with ffprobe',
          })}
          help={t('settings.common.libraryVideoOrg.verifyHelp', {
            defaultValue:
              "Tag by the file's real resolution and reject corrupt or sample files. Needs ffmpeg; uses the release name without it.",
          })}
        />
        <Check
          id="vo-replace"
          field="replace_existing"
          label={t('settings.common.libraryVideoOrg.replaceLabel', {
            defaultValue: 'Replace an existing copy when the new one is better',
          })}
          help={t('settings.common.libraryVideoOrg.replaceHelp', {
            defaultValue: 'Deletes the old file when an upgrade lands.',
          })}
        />
      </Card>

      <SectionLabel
        title={t('settings.common.libraryVideoOrg.deletingTitle', { defaultValue: 'Deleting' })}
      />
      <Card>
        <Check
          id="vo-recycle"
          field="recycle_deletes"
          label={t('settings.common.libraryVideoOrg.recycleLabel', {
            defaultValue: 'Recycle deleted files instead of erasing them',
          })}
          help={t('settings.common.libraryVideoOrg.recycleHelp', {
            defaultValue:
              'Replaced copies, cleaned-up YouTube episodes and dismissed imports go to a recycle folder instead of being deleted.',
          })}
          more={
            <>
              {t('settings.common.libraryVideoOrg.recycleMoreLead', {
                defaultValue: 'A hidden ',
              })}
              <code>.ss_recycle</code>
              {t('settings.common.libraryVideoOrg.recycleMoreTail', {
                defaultValue:
                  ' folder inside the library (Plex, Jellyfin and Navidrome are told to skip it): a safety net if something is replaced by mistake. Copies are kept for torrents.',
              })}
            </>
          }
        />
        <Row
          sub
          field
          off={!recycle}
          label={t('settings.common.libraryVideoOrg.recycleKeepLabel', {
            defaultValue: 'Keep recycled files for',
          })}
          htmlFor="vo-recycle-days"
          help={t('settings.common.libraryVideoOrg.recycleKeepHelp', {
            defaultValue: 'Older recycled files are removed for good, as new files are recycled.',
          })}
        >
          <Num
            id="vo-recycle-days"
            field="recycle_keep_days"
            min="1"
            max="365"
            placeholder="7"
            unit={t('settings.common.libraryVideoOrg.unitDays', { defaultValue: 'days' })}
          />
        </Row>
        <Row
          sub
          wide
          off={!recycle}
          label={t('settings.common.libraryVideoOrg.recyclePathLabel', {
            defaultValue: 'Recycle folder',
          })}
          htmlFor="vo-recycle-path"
          help={t('settings.common.libraryVideoOrg.recyclePathHelp', {
            defaultValue:
              'Optional. One folder for everything; keep it on the same drive as your libraries so moves are instant, and outside any folder your media server scans. Empty uses a hidden .ss_recycle folder per library.',
          })}
        >
          <TextField
            full
            mono
            id="vo-recycle-path"
            placeholder={t('settings.common.libraryVideoOrg.recyclePathPlaceholder', {
              defaultValue: 'empty: .ss_recycle inside each library',
            })}
            value={recyclePath.value}
            onChange={(event) => recyclePath.onChange(event.target.value)}
          />
        </Row>
      </Card>
    </VoBlock>
  );
}

export function VideoTags() {
  const { t } = useTranslation();
  return (
    <VoBlock>
      <Card>
        <Check
          id="vo-subs"
          field="carry_subtitles"
          label={t('settings.common.libraryVideoOrg.carrySubsLabel', {
            defaultValue: 'Carry matching subtitles',
          })}
          help={t('settings.common.libraryVideoOrg.carrySubsHelp', {
            defaultValue:
              'Sibling .srt and .ass files come along with the video, renamed to match.',
          })}
        />
        <Check
          id="vo-artwork"
          field="save_artwork"
          label={t('settings.common.libraryVideoOrg.artworkLabel', {
            defaultValue: 'Save artwork into the folder',
          })}
          help={t('settings.common.libraryVideoOrg.artworkHelp', {
            defaultValue:
              'poster.jpg, fanart.jpg and clearlogo.png (and season posters for shows) next to the movie or in the show folder.',
          })}
          more={t('settings.common.libraryVideoOrg.artworkMore', {
            defaultValue:
              'Off by default: Plex and Jellyfin usually fetch their own once the folder is named cleanly. Turn it on to pin specific art, or for offline and local-assets setups.',
          })}
        />
        <Check
          id="vo-nfo"
          field="write_nfo"
          label={t('settings.common.libraryVideoOrg.nfoLabel', {
            defaultValue: 'Write NFO metadata files',
          })}
          help={t('settings.common.libraryVideoOrg.nfoHelp', {
            defaultValue:
              'Kodi and Jellyfin style movie.nfo and tvshow.nfo (title, plot, rating, genres, cast, ids), so the library is fully portable.',
          })}
          more={t('settings.common.libraryVideoOrg.nfoMore', {
            defaultValue: 'Off by default. Plex ignores them; Jellyfin, Kodi and Emby use them.',
          })}
        />
      </Card>
    </VoBlock>
  );
}

// ── Quality > YouTube and Downloads > Behaviour, Video ──

export function YoutubeFileOptions() {
  const { t } = useTranslation();
  const { form } = useVideoOrganization();
  // Quality > YouTube: the video settings load with the pill, from either side
  useEffect(() => void videoOrganization.load(), []);
  return (
    <VoBlock>
      <SectionLabel
        title={t('settings.common.libraryVideoOrg.ytContainsTitle', {
          defaultValue: 'What a YouTube file contains',
        })}
      />
      <Card>
        <Row
          label={t('settings.common.libraryVideoOrg.sponsorblockLabel', {
            defaultValue: 'YouTube: SponsorBlock',
          })}
          htmlFor="vo-sponsorblock"
          help={t('settings.common.libraryVideoOrg.sponsorblockHelp', {
            defaultValue: 'Uses the community SponsorBlock database at download time.',
          })}
          more={
            <>
              <strong>
                {t('settings.common.libraryVideoOrg.sponsorblockMoreMark', {
                  defaultValue: 'Mark',
                })}
              </strong>
              {t('settings.common.libraryVideoOrg.sponsorblockMoreMarkTail', {
                defaultValue: ' adds chapters you can skip (sponsor, self-promo, intro, outro); ',
              })}
              <strong>
                {t('settings.common.libraryVideoOrg.sponsorblockMoreCut', { defaultValue: 'Cut' })}
              </strong>
              {t('settings.common.libraryVideoOrg.sponsorblockMoreCutTail', {
                defaultValue:
                  ' removes sponsor, self-promo and interaction segments from the file.',
              })}
            </>
          }
        >
          <Segmented
            id="vo-sponsorblock"
            label={t('settings.common.libraryVideoOrg.sponsorblockLabel', {
              defaultValue: 'YouTube: SponsorBlock',
            })}
            value={String(form.youtube_sponsorblock || 'off')}
            options={[
              {
                value: 'off',
                label: t('settings.common.libraryVideoOrg.ytBlockOff', { defaultValue: 'Off' }),
              },
              {
                value: 'mark',
                label: t('settings.common.libraryVideoOrg.ytBlockMark', {
                  defaultValue: 'Mark as chapters',
                }),
              },
              {
                value: 'remove',
                label: t('settings.common.libraryVideoOrg.ytBlockCut', {
                  defaultValue: 'Cut them out',
                }),
              },
            ]}
            onChange={(value) => save('youtube_sponsorblock', value)}
          />
        </Row>
        <Check
          id="vo-yt-subs"
          field="youtube_embed_subs"
          label={t('settings.common.libraryVideoOrg.ytEmbedSubsLabel', {
            defaultValue: 'YouTube: embed subtitles',
          })}
          help={t('settings.common.libraryVideoOrg.ytEmbedSubsHelp', {
            defaultValue:
              "YouTube's subtitles in your subtitle languages (Library, Subtitles) go into the file, so Plex and Jellyfin offer them without sidecar files.",
          })}
        />
      </Card>
    </VoBlock>
  );
}

export function YoutubeFollowCount() {
  const { t } = useTranslation();
  // Behaviour on the music side: the video settings were never shown there
  useEffect(() => void videoOrganization.load(), []);
  return (
    <VoBlock>
      <Card
        title="YouTube"
        hint={t('settings.common.libraryVideoOrg.ytFollowHint', {
          defaultValue: 'Followed channels. Saves when the field is left.',
        })}
      >
        <Row
          field
          label={t('settings.common.libraryVideoOrg.ytFollowLabel', {
            defaultValue: 'Videos to grab when you follow a channel',
          })}
          htmlFor="vo-yt-follow-count"
          help={t('settings.common.libraryVideoOrg.ytFollowHelp', {
            defaultValue:
              'Following a channel grabs its most recent ones, then watches for anything new. 0 grabs only new uploads.',
          })}
          more={t('settings.common.libraryVideoOrg.ytFollowMore', {
            defaultValue:
              'It is also the rolling keep the last few current net the channel scan uses. It never pulls the whole back catalogue.',
          })}
        >
          <Num
            id="vo-yt-follow-count"
            field="youtube_follow_count"
            min="0"
            max="100"
            placeholder="5"
            unit={t('settings.common.libraryVideoOrg.unitVideos', { defaultValue: 'videos' })}
          />
        </Row>
      </Card>
    </VoBlock>
  );
}

// ── Subtitles ──

/** the subtitle provider chain, on the shared order list; Whisper stays
 *  pinned last while it is on, downloaded and has its engine */
function SubtitleChain() {
  const { t } = useTranslation();
  const { order, whisper, loads } = useVideoOrganization();
  const whisperOn = !!(
    whisper &&
    whisper.enabled &&
    (whisper.installed?.length || whisper.downloaded) &&
    whisper.engine
  );
  const name = (id: string) => subchainMeta(id).name;
  const mark = (id: string) => (
    <Mark icon={id === 'embedded' ? 'box' : id === 'whisper' ? 'wave' : 'news'} size="sm" />
  );
  const pool = SUBCHAIN_NETWORK_IDS.filter((id) => !order.includes(id));
  // nothing is drawn until the settings load, as before
  return (
    <div id="subchain-widget">
      {loads ? (
        <OrderList
          label={t('settings.common.libraryVideoOrg.chainLabel', {
            defaultValue: 'Subtitle providers, tried from the top',
          })}
          items={order.map((id) => ({ id, name: name(id), mark: mark(id) }))}
          role={(_id, index) =>
            index === 0
              ? t('settings.common.libraryVideoOrg.chainTriedFirst', {
                  defaultValue: 'Tried first',
                })
              : t('settings.common.libraryVideoOrg.chainFallback', {
                  defaultValue: 'Fallback {{index}}',
                  index,
                })
          }
          dropText={(_id, index) =>
            index === 0
              ? t('settings.common.libraryVideoOrg.chainDropFirst', {
                  defaultValue: 'Drop here: tried first',
                })
              : t('settings.common.libraryVideoOrg.chainDropFallback', {
                  defaultValue: 'Drop here: fallback {{index}}',
                  index,
                })
          }
          afterText={(next) =>
            t('settings.common.libraryVideoOrg.chainAfter', {
              defaultValue: '{{name}} is tried first.',
              name: name(next[0] ?? ''),
            })
          }
          onChange={(next) => videoOrganization.setOrder(next)}
          pool={pool.map((id) => ({
            id,
            name: name(id),
            mark: mark(id),
            line:
              id === 'embedded'
                ? t('settings.common.libraryVideoOrg.chainNeedsNoKey', {
                    defaultValue: 'Needs no key',
                  })
                : t('settings.common.libraryVideoOrg.chainNeedsKey', {
                    defaultValue: 'Needs its API key (Connections)',
                  }),
          }))}
          poolHead={
            <>
              {/* right under the order: it is tried after every one of them */}
              {whisperOn ? (
                <div className={s.pinned} data-pinned="whisper">
                  {mark('whisper')}
                  <span>
                    <b>{name('whisper')}</b>
                    <StatusWords tone="ok">
                      {t('settings.common.libraryVideoOrg.whisperLastResort', {
                        defaultValue: 'Last resort, after the wait, on its own queue',
                      })}
                    </StatusWords>
                  </span>
                </div>
              ) : null}
              <SectionLabel
                title={t('settings.common.libraryVideoOrg.chainPoolTitle', {
                  defaultValue: 'Not used',
                })}
                hint={t('settings.common.libraryVideoOrg.chainPoolHint', {
                  defaultValue: 'Add one to try it after the others',
                })}
              />
            </>
          }
          poolEmpty={t('settings.common.libraryVideoOrg.chainPoolEmpty', {
            defaultValue: 'Every provider is in the chain.',
          })}
          keepText={t('settings.common.libraryVideoOrg.chainKeepText', {
            defaultValue: 'Keep at least one provider: subtitles need somewhere to come from',
          })}
          removeLabel={t('settings.common.libraryVideoOrg.chainRemoveLabel', {
            defaultValue: 'Stop using',
          })}
          menuBodyClass="stg-menu-open"
        />
      ) : null}
    </div>
  );
}

/** AI subtitles: this server's hardware, the models (several can be
 *  installed), the quick test, the switch, and the queue */
function Whisper() {
  const { t } = useTranslation();
  const { whisper: st, form, whisperError, status, ai } = useVideoOrganization();
  const busy = status === 'loading' || status === 'failed';
  const picked = String(form.whisper_model || '');
  const dl = st?.download || {};
  const downloading = dl.state === 'downloading';
  const installed = st?.installed ?? (st?.downloaded && st?.model ? [st.model] : []);
  const pickedReady = installed.includes(picked);
  const usable = installed.length > 0 && !!st?.engine;
  const meta = st?.models?.[picked];
  const pct =
    downloading && (dl.total_bytes || 0) > 0
      ? Math.round(((dl.downloaded_bytes || 0) / (dl.total_bytes || 1)) * 100)
      : 0;
  const testing = ai?.bench?.running || null;
  const deviceName =
    meta?.bench?.device === 'cuda'
      ? t('settings.common.libraryVideoOrg.deviceGraphicsCard', {
          defaultValue: 'graphics card',
        })
      : 'CPU';
  const gpuName =
    st?.hardware?.gpu ||
    t('settings.common.libraryVideoOrg.nvidiaCard', { defaultValue: 'An NVIDIA card' });

  let button = t('settings.common.libraryVideoOrg.installModel', {
    defaultValue: 'Install model',
  });
  let buttonOff = false;
  if (st) {
    if (downloading) {
      button = t('settings.common.libraryVideoOrg.installingModel', {
        defaultValue: 'Installing {{model}}… {{pct}}%',
        model: dl.model || picked,
        pct,
      });
      buttonOff = true;
    } else if (pickedReady) {
      button = t('settings.common.libraryVideoOrg.modelInstalled', {
        defaultValue: '{{model}} installed',
        model: picked,
      });
      buttonOff = true;
    } else if (meta?.size_bytes)
      button = t('settings.common.libraryVideoOrg.installWithSize', {
        defaultValue: 'Install {{model}} ({{size}})',
        model: picked,
        size: whisperBytes(meta.size_bytes),
      });
    else
      button = t('settings.common.libraryVideoOrg.installModelNamed', {
        defaultValue: 'Install {{model}}',
        model: picked,
      });
  }

  let statusText = '';
  if (st) {
    const bits: string[] = [];
    if (installed.length)
      bits.push(
        t('settings.common.libraryVideoOrg.installedList', {
          defaultValue: 'Installed: {{list}}.',
          list: installed
            .map((n) => {
              const m = st.models?.[n];
              return `${n} (${whisperBytes(m?.disk_bytes || m?.size_bytes)})`;
            })
            .join(', '),
        }),
      );
    else
      bits.push(
        t('settings.common.libraryVideoOrg.noModelInstalled', {
          defaultValue: 'No model installed yet.',
        }),
      );
    const speed = meta?.bench?.speed;
    if (pickedReady && speed)
      bits.push(
        t('settings.common.libraryVideoOrg.quickTestLine', {
          defaultValue: 'Quick test: {{speed}}x real time on the {{device}}, {{estimate}}.',
          speed,
          device: deviceName,
          estimate: episodeMinutes(speed),
        }),
      );
    if (!st.engine) {
      const hint =
        st.engine_hint ||
        t('settings.common.libraryVideoOrg.installEngine', {
          defaultValue: 'install faster-whisper',
        });
      bits.push(
        t('settings.common.libraryVideoOrg.engineMissing', {
          defaultValue: 'The transcription engine is missing on the server: {{hint}}.',
          hint,
        }),
      );
    }
    statusText = bits.join(' ');
  }
  const order = WHISPER_ORDER.filter((n) => !st?.models || st.models[n]);
  const option = (value: string) => {
    const m = st?.models?.[value];
    const tags = [
      installed.includes(value)
        ? t('settings.common.libraryVideoOrg.tagInstalled', { defaultValue: 'installed' })
        : '',
      st?.recommended === value
        ? t('settings.common.libraryVideoOrg.tagSuggested', { defaultValue: 'suggested here' })
        : '',
    ].filter(Boolean);
    return {
      value,
      label: m ? `${m.label}: ${m.blurb}${tags.length ? ` (${tags.join(', ')})` : ''}` : value,
    };
  };
  const hw = st?.hardware;
  const pack = st?.gpu_pack;
  const hwBits: string[] = [];
  if (hw?.summary) {
    hwBits.push(
      t('settings.common.libraryVideoOrg.serverSummary', {
        defaultValue: 'This server: {{summary}}.',
        summary: hw.summary,
      }),
    );
    if (st?.recommended)
      hwBits.push(
        t('settings.common.libraryVideoOrg.suggestedModel', {
          defaultValue: 'Suggested model: {{model}}.',
          model: st.recommended,
        }),
      );
    if (hw.cuda_problem && hw.gpu)
      hwBits.push(
        t('settings.common.libraryVideoOrg.gpuUnusable', {
          defaultValue: "The graphics card can't be used: {{problem}}.",
          problem: hw.cuda_problem,
        }),
      );
  }
  const jobs = ai?.jobs ?? [];
  const running = jobs.find((j) => j.state === 'running');
  const waiting = jobs.filter((j) => j.state !== 'running').length;

  return (
    <>
      <Row
        wide
        label={t('settings.common.libraryVideoOrg.aiLabel', { defaultValue: 'AI subtitles' })}
        htmlFor="vo-whisper-model"
        help={t('settings.common.libraryVideoOrg.aiHelp', {
          defaultValue:
            "When no provider has subtitles, this server listens to the video's own audio and writes them. No key, no quota, nothing leaves the server.",
        })}
        more={t('settings.common.libraryVideoOrg.aiMore', {
          defaultValue:
            'The files are named Movie.ai.en.srt so Plex, Jellyfin, Emby and Kodi still read them as English, and SoulSync replaces them with the first real subtitle that turns up. Bigger models are slower and better. Several can be installed; the one picked here is used.',
        })}
      >
        <div className={s.fieldNote} id="vo-ai-hardware">
          {hwBits.join(' ')}
        </div>
        <div className={s.whisperLine}>
          <Select
            id="vo-whisper-model"
            aria-label={t('settings.common.libraryVideoOrg.aiModelAria', {
              defaultValue: 'AI subtitle model',
            })}
            value={picked}
            onChange={(event) => videoOrganization.pickModel(event.target.value)}
            options={order.map(option)}
          />
          <Btn
            small
            icon={pickedReady ? 'check' : 'dl'}
            id="vo-whisper-dl"
            disabled={busy || buttonOff}
            onClick={() => void videoOrganization.download()}
          >
            {button}
          </Btn>
          {downloading ? (
            <Btn
              small
              kind="ghost"
              icon="x"
              id="vo-whisper-cancel"
              onClick={() => void videoOrganization.cancelDownload()}
            >
              {t('common.action.cancel', { defaultValue: 'Cancel' })}
            </Btn>
          ) : null}
          {pickedReady && !downloading ? (
            <>
              <Btn
                small
                kind="ghost"
                icon="refresh"
                id="vo-ai-bench"
                busy={testing === picked}
                disabled={busy || !!testing || !st?.engine}
                onClick={() => void videoOrganization.bench(picked)}
              >
                {testing === picked
                  ? t('settings.common.libraryVideoOrg.testingBtn', { defaultValue: 'Testing…' })
                  : t('settings.common.libraryVideoOrg.quickTestBtn', {
                      defaultValue: 'Quick test',
                    })}
              </Btn>
              <Btn
                small
                kind="ghost"
                icon="x"
                id="vo-ai-remove"
                disabled={busy}
                onClick={() => void videoOrganization.removeModel(picked)}
              >
                {t('settings.common.libraryVideoOrg.removeBtn', { defaultValue: 'Remove' })}
              </Btn>
            </>
          ) : null}
        </div>
        <div className={s.progress} id="vo-whisper-progress" hidden={!downloading}>
          <div
            className={s.progressBar}
            id="vo-whisper-progress-bar"
            style={st ? { width: `${downloading ? Math.min(100, pct) : 0}%` } : undefined}
          />
        </div>
        <div className={s.fieldNote} id="vo-whisper-status">
          {statusText}
        </div>
        <div className={s.lineError} id="vo-whisper-error" hidden={!whisperError} role="alert">
          {whisperError}
        </div>
      </Row>
      <Row
        sub
        label={t('settings.common.libraryVideoOrg.whisperEnabledLabel', {
          defaultValue: 'Make subtitles with AI when none can be found',
        })}
        htmlFor="vo-whisper-enabled"
        off={!!st && !usable}
        help={
          st && !usable
            ? t('settings.common.libraryVideoOrg.whisperNeedModel', {
                defaultValue: 'Install a model first (and the transcription engine on the server).',
              })
            : t('settings.common.libraryVideoOrg.whisperEnabledHelp', {
                defaultValue:
                  'For a wanted language that no provider has, after the wait below. You can always make them by hand in the player or on a title.',
              })
        }
      >
        <Switch
          id="vo-whisper-enabled"
          checked={!!form.whisper_enabled}
          // off until a model is installed and the engine is there; never
          // switched off here, so a later save keeps what was asked for
          disabled={busy || (!!st && !usable)}
          onChange={(event) => void videoOrganization.toggleWhisper(event.target.checked)}
        />
      </Row>
      <Row
        sub
        field
        label={t('settings.common.libraryVideoOrg.waitLabel', {
          defaultValue: 'Wait for real subtitles first',
        })}
        htmlFor="vo-ai-wait"
        help={t('settings.common.libraryVideoOrg.waitHelp', {
          defaultValue: 'Hours a new title waits for a real subtitle before AI makes one.',
        })}
      >
        <Num
          id="vo-ai-wait"
          field="ai_subs_wait_hours"
          min="0"
          max="720"
          unit={t('settings.common.libraryVideoOrg.unitHours', { defaultValue: 'hours' })}
        />
      </Row>
      <Check
        sub
        id="vo-ai-pause"
        field="ai_subs_pause_while_watching"
        label={t('settings.common.libraryVideoOrg.pauseLabel', {
          defaultValue: 'Wait while someone is watching',
        })}
        help={t('settings.common.libraryVideoOrg.pauseHelp', {
          defaultValue:
            'Background AI work pauses so playback keeps the CPU. Subtitles someone asked for keep going, and a graphics card never waits.',
        })}
      />
      <Row
        sub
        label={t('settings.common.libraryVideoOrg.deviceLabel', { defaultValue: 'Run it on' })}
        htmlFor="vo-ai-device"
        help={
          hw?.cuda
            ? t('settings.common.libraryVideoOrg.gpuFound', {
                defaultValue: '{{gpu}} found.',
                gpu: gpuName,
              })
            : pack?.offer
              ? t('settings.common.libraryVideoOrg.gpuNeedsLib', {
                  defaultValue:
                    "{{gpu}} is visible, but the libraries to use it aren't installed, so the CPU does the work.",
                  gpu: gpuName,
                })
              : t('settings.common.libraryVideoOrg.noGpu', {
                  defaultValue: 'No usable NVIDIA card found.',
                })
        }
        more={t('settings.common.libraryVideoOrg.deviceMore', {
          defaultValue:
            "An NVIDIA graphics card makes AI subtitles and Whisper lyrics many times faster than the CPU. It needs NVIDIA's CUDA libraries, which the standard image leaves out because they are about 2 GB. When a card is visible without them, Add GPU support downloads them once, next to the models. Any other card, or none, uses the CPU.",
        })}
      >
        <Select
          id="vo-ai-device"
          aria-label={t('settings.common.libraryVideoOrg.deviceAria', {
            defaultValue: 'Where AI subtitles run',
          })}
          value={String(form.whisper_device || 'auto')}
          onChange={(event) => save('whisper_device', event.target.value)}
          options={[
            {
              value: 'auto',
              label: t('settings.common.libraryVideoOrg.deviceAuto', {
                defaultValue: 'The graphics card when there is one',
              }),
            },
            {
              value: 'cpu',
              label: t('settings.common.libraryVideoOrg.deviceCpu', {
                defaultValue: 'The CPU only',
              }),
            },
            {
              value: 'cuda',
              label: t('settings.common.libraryVideoOrg.deviceCuda', {
                defaultValue: 'The NVIDIA graphics card',
              }),
            },
          ]}
        />
        <GpuPack pack={pack} />
      </Row>
      <div className={s.fieldNote} id="vo-ai-queue" hidden={!jobs.length}>
        {running
          ? running.eta_seconds
            ? t('settings.common.libraryVideoOrg.makingNowEta', {
                defaultValue: 'Making {{language}} subtitles now: {{progress}}%, {{eta}}.',
                language: running.language,
                progress: Math.round((running.progress || 0) * 100),
                eta: etaWords(running.eta_seconds),
              })
            : t('settings.common.libraryVideoOrg.makingNow', {
                defaultValue: 'Making {{language}} subtitles now: {{progress}}%.',
                language: running.language,
                progress: Math.round((running.progress || 0) * 100),
              })
          : ai?.watching
            ? t('settings.common.libraryVideoOrg.waitingWhileWatching', {
                defaultValue: 'Waiting while someone watches.',
              })
            : ''}
        {waiting
          ? t('settings.common.libraryVideoOrg.waitingCount', {
              defaultValue: ' {{count}} waiting.',
              count: waiting,
            })
          : ''}{' '}
        {running ? (
          <Btn
            small
            kind="ghost"
            icon="x"
            id="vo-ai-cancel"
            onClick={() => void videoOrganization.cancelAiJob(running.id)}
          >
            {t('settings.common.libraryVideoOrg.stopBtn', { defaultValue: 'Stop' })}
          </Btn>
        ) : null}
      </div>
    </>
  );
}

export function VideoSubtitles() {
  const { t } = useTranslation();
  const { form, loads, langsError, job } = useVideoOrganization();
  const langs = useField('subtitle_langs');
  // the ignore switches only mean something while embedded subs count
  const ignoresOff = loads > 0 && !form.subtitle_use_embedded;
  return (
    <VoBlock>
      <SectionLabel
        title={t('settings.common.libraryVideoOrg.whichSubsTitle', {
          defaultValue: 'Which subtitles',
        })}
      />
      <Card>
        <Check
          id="vo-subs-dl"
          field="download_subtitles"
          label={t('settings.common.libraryVideoOrg.dlSubsLabel', {
            defaultValue: 'Download subtitles',
          })}
          help={t('settings.common.libraryVideoOrg.dlSubsHelp', {
            defaultValue:
              "External .srt files next to the video, from the providers below, only for what's missing.",
          })}
          more={t('settings.common.libraryVideoOrg.dlSubsMore', {
            defaultValue:
              'On by default for new imports. Free tiers are limited (about 20 downloads a day each), so anything missed is tried again later.',
          })}
        />
        <Row
          field
          label={t('settings.common.libraryVideoOrg.langsLabel', {
            defaultValue: 'Subtitle languages',
          })}
          htmlFor="vo-sub-langs"
          help={t('settings.common.libraryVideoOrg.langsHelp', {
            defaultValue:
              'Language codes in order, like en,es. Each is 2 or 3 letters, separated by commas, spaces or semicolons.',
          })}
          more={t('settings.common.libraryVideoOrg.langsMore', {
            defaultValue: 'One .srt per language is written as <video>.<lang>.srt.',
          })}
        >
          <TextField
            id="vo-sub-langs"
            placeholder="en"
            invalid={!!langsError}
            value={langs.value}
            onChange={(event) => langs.onChange(event.target.value)}
          />
          <div className={s.lineError} id="vo-sub-langs-error" hidden={!langsError} role="alert">
            {langsError}
          </div>
        </Row>
        <Row
          label={t('settings.common.libraryVideoOrg.hiLabel', {
            defaultValue: 'Hearing-impaired preference',
          })}
          htmlFor="vo-sub-hi-forced"
          help={t('settings.common.libraryVideoOrg.hiHelp', {
            defaultValue:
              'A tiebreak only, never a filter: when two subtitles score the same, the hearing-impaired one (sound cues, speaker names) wins.',
          })}
        >
          <Segmented
            id="vo-sub-hi-forced"
            label={t('settings.common.libraryVideoOrg.hiLabel', {
              defaultValue: 'Hearing-impaired preference',
            })}
            value={String(form.subtitle_hi_forced || 'off')}
            options={[
              {
                value: 'off',
                label: t('settings.common.libraryVideoOrg.hiOff', {
                  defaultValue: 'Off, best match wins',
                }),
              },
              {
                value: 'prefer_hi',
                label: t('settings.common.libraryVideoOrg.hiPrefer', {
                  defaultValue: 'Prefer hearing-impaired',
                }),
              },
            ]}
            onChange={(value) => save('subtitle_hi_forced', value)}
          />
        </Row>
        <Check
          id="vo-sub-forced"
          field="subtitle_forced"
          label={t('settings.common.libraryVideoOrg.forcedLabel', {
            defaultValue: 'Also grab forced subtitles',
          })}
          help={t('settings.common.libraryVideoOrg.forcedHelp', {
            defaultValue:
              'A forced track (the lines for scenes in another language) per language, as <video>.<lang>.forced.srt.',
          })}
          more={t('settings.common.libraryVideoOrg.forcedMore', {
            defaultValue:
              'For when you watch without full subtitles. Many titles have none, so these often stay missing.',
          })}
        />
      </Card>

      <SectionLabel
        title={t('settings.common.libraryVideoOrg.haveItTitle', {
          defaultValue: 'Already have it when',
        })}
        hint={t('settings.common.libraryVideoOrg.haveItHint', {
          defaultValue:
            'What the video already has: a sidecar next to it, and its own embedded tracks',
        })}
      />
      <Card>
        <Check
          id="vo-sub-use-embedded"
          field="subtitle_use_embedded"
          label={t('settings.common.libraryVideoOrg.embeddedLabel', {
            defaultValue: 'Count embedded subtitles',
          })}
          help={t('settings.common.libraryVideoOrg.embeddedHelp', {
            defaultValue:
              'A sidecar (.en.srt, .eng.srt, .English.sdh.srt, or an unlabeled .srt whose language is detected) always counts.',
          })}
        />
        <Check
          sub
          id="vo-sub-ignore-pgs"
          field="subtitle_ignore_pgs"
          label={t('settings.common.libraryVideoOrg.ignorePgs', {
            defaultValue: '…except PGS (Blu-ray image subs)',
          })}
          disabled={ignoresOff}
        />
        <Check
          sub
          id="vo-sub-ignore-vobsub"
          field="subtitle_ignore_vobsub"
          label={t('settings.common.libraryVideoOrg.ignoreVobsub', {
            defaultValue: '…except VobSub (DVD image subs)',
          })}
          disabled={ignoresOff}
        />
        <Check
          sub
          id="vo-sub-ignore-ass"
          field="subtitle_ignore_ass"
          label={t('settings.common.libraryVideoOrg.ignoreAss', {
            defaultValue: '…except ASS/SSA (styled subs)',
          })}
          disabled={ignoresOff}
          help={t('settings.common.libraryVideoOrg.ignoreAssHelp', {
            defaultValue:
              "Ignore image subs if your players can't show them (or transcode for them) and you'd rather have a text .srt.",
          })}
        />
      </Card>

      <SectionLabel
        title={t('settings.common.libraryVideoOrg.providersTitle', { defaultValue: 'Providers' })}
        hint={t('settings.common.libraryVideoOrg.providersHint', {
          defaultValue: 'Tried from the top until one has subtitles. API keys are on Connections',
        })}
      />
      <Card>
        <div className={s.cardPad}>
          <SubtitleChain />
        </div>
        <Whisper />
        <Check
          id="vo-sub-autosync"
          field="subtitle_autosync"
          label={t('settings.common.libraryVideoOrg.autosyncLabel', {
            defaultValue: 'Auto-sync subtitles to audio',
          })}
          help={t('settings.common.libraryVideoOrg.autosyncHelp', {
            defaultValue:
              "After a download, the timing is shifted to match the video's own audio (ffsubsync, offline). A failed sync keeps the original.",
          })}
          more={t('settings.common.libraryVideoOrg.autosyncMore', {
            defaultValue: 'Needs the ffsubsync Python package on the server.',
          })}
        />
        <More
          label={t('settings.common.libraryVideoOrg.moreOptions', { defaultValue: 'More options' })}
          count={5}
          names={t('settings.common.libraryVideoOrg.moreNames', {
            defaultValue: 'match score, daily quota, upgrade threshold, retry timing',
          })}
        >
          <Row
            field
            label={t('settings.common.libraryVideoOrg.minScoreLabel', {
              defaultValue: 'Minimum match score',
            })}
            htmlFor="vo-sub-min-score"
            help={t('settings.common.libraryVideoOrg.minScoreHelp', {
              defaultValue: 'A candidate scoring below this is a miss and never downloads.',
            })}
          >
            <Num id="vo-sub-min-score" field="subtitle_min_score" min="0" max="200" />
          </Row>
          <Row
            field
            label={t('settings.common.libraryVideoOrg.quotaLabel', {
              defaultValue: 'Daily quota per provider',
            })}
            htmlFor="vo-sub-daily-quota"
            help={t('settings.common.libraryVideoOrg.quotaHelp', {
              defaultValue: 'The most subtitle downloads per provider per day (UTC).',
            })}
          >
            <Num id="vo-sub-daily-quota" field="subtitle_daily_quota" min="1" max="1000" />
          </Row>
          <Row
            field
            label={t('settings.common.libraryVideoOrg.upgradeLabel', {
              defaultValue: 'Upgrade threshold',
            })}
            htmlFor="vo-sub-upgrade-delta"
            help={t('settings.common.libraryVideoOrg.upgradeHelp', {
              defaultValue:
                'A new candidate must beat the current subtitle by this much to replace it.',
            })}
          >
            <Num id="vo-sub-upgrade-delta" field="subtitle_upgrade_min_delta" min="0" max="200" />
          </Row>
          <Row
            field
            label={t('settings.common.libraryVideoOrg.retryEveryLabel', {
              defaultValue: 'Retry every',
            })}
            htmlFor="vo-sub-worker-interval"
            help={t('settings.common.libraryVideoOrg.retryEveryHelp', {
              defaultValue: 'How often the wanted loop tries misses again.',
            })}
          >
            <Num
              id="vo-sub-worker-interval"
              field="subtitle_worker_interval_min"
              min="5"
              max="1440"
              unit={t('settings.common.libraryVideoOrg.unitMinutes', {
                defaultValue: 'minutes',
              })}
            />
          </Row>
          <Row
            field
            label={t('settings.common.libraryVideoOrg.retryCycleLabel', {
              defaultValue: 'Retries per cycle',
            })}
            htmlFor="vo-sub-worker-batch"
            help={t('settings.common.libraryVideoOrg.retryCycleHelp', {
              defaultValue: 'The most wanted rows tried in one worker cycle.',
            })}
          >
            <Num id="vo-sub-worker-batch" field="subtitle_worker_batch" min="1" max="200" />
          </Row>
        </More>
      </Card>

      <SectionLabel
        title={t('settings.common.libraryVideoOrg.inLibraryTitle', {
          defaultValue: 'Videos already in your library',
        })}
      />
      <Card>
        <Row
          label={t('settings.common.libraryVideoOrg.jobLabel', {
            defaultValue: 'Missing Subtitles job',
          })}
          help={
            <span id="vo-sub-job-status">
              {jobLine(job) ||
                t('settings.common.libraryVideoOrg.jobOnTools', {
                  defaultValue: 'On the Tools page',
                })}
            </span>
          }
          more={t('settings.common.libraryVideoOrg.jobMore', {
            defaultValue:
              "New imports are covered on their own. The Missing Subtitles job on the Tools page checks everything you already have on a schedule and queues what's missing; turn on its Dry Run to review findings first.",
          })}
        >
          <Btn
            small
            id="vo-sub-open-job"
            onClick={() =>
              // Tools opens the job's card and lights it up from ?job=
              document.dispatchEvent(
                new CustomEvent('soulsync:video-navigate', {
                  detail: { page: 'video-tools', job: MISSING_SUBS_JOB },
                }),
              )
            }
          >
            {t('settings.common.libraryVideoOrg.openOnTools', { defaultValue: 'Open on Tools' })}
          </Btn>
        </Row>
      </Card>
    </VoBlock>
  );
}

/** the GPU pack (#2442): the NVIDIA libraries Whisper needs on a graphics
 *  card. the plain image leaves them out (about 2 GB), so a visible card
 *  can't be used until they're downloaded, once, beside the models */
function GpuPack({ pack }: { pack: WhisperStatus['gpu_pack'] }) {
  const { t } = useTranslation();
  if (!pack || (!pack.offer && !pack.installed)) return null;
  async function remove() {
    const confirm = shell().showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: t('settings.common.libraryVideoOrg.gpuRemoveTitle', {
          defaultValue: 'Remove GPU support?',
        }),
        message: t('settings.common.libraryVideoOrg.gpuRemoveMessage', {
          defaultValue:
            'The NVIDIA libraries are deleted and AI subtitles and Whisper lyrics go back to the CPU after the next restart. You can add them again any time.',
        }),
        confirmText: t('settings.common.libraryVideoOrg.removeBtn', { defaultValue: 'Remove' }),
        cancelText: t('settings.common.libraryVideoOrg.gpuRemoveCancel', {
          defaultValue: 'Keep it',
        }),
      });
      if (!ok) return;
    }
    void videoOrganization.removeGpuPack();
  }
  if (pack.installed) {
    return (
      <div className={s.fieldNote} id="vo-gpu-pack">
        {pack.working
          ? t('settings.common.libraryVideoOrg.gpuWorking', {
              defaultValue: 'GPU support is installed and working.',
            })
          : t('settings.common.libraryVideoOrg.gpuNotWorking', {
              defaultValue:
                "GPU support is installed, but the card still can't be used. Restart the server, and check the container can see the card.",
            })}{' '}
        <Btn small kind="ghost" icon="x" id="vo-gpu-pack-remove" onClick={() => void remove()}>
          {t('settings.common.libraryVideoOrg.removeBtn', { defaultValue: 'Remove' })}
        </Btn>
      </div>
    );
  }
  if (pack.state === 'installing') {
    return (
      <div className={s.fieldNote} id="vo-gpu-pack">
        {t('settings.common.libraryVideoOrg.gpuDownloading', {
          defaultValue:
            'Downloading GPU support (about 2 GB). This takes a few minutes; it keeps going if you leave the page.',
        })}
      </div>
    );
  }
  return (
    <div className={s.fieldNote} id="vo-gpu-pack">
      {pack.state === 'failed' && pack.error
        ? t('settings.common.libraryVideoOrg.gpuAddFailed', {
            defaultValue: 'Adding GPU support failed: {{error}}. ',
            error: pack.error,
          })
        : ''}
      <Btn
        small
        icon="dl"
        id="vo-gpu-pack-add"
        onClick={() => void videoOrganization.installGpuPack()}
      >
        {pack.state === 'failed'
          ? t('settings.common.libraryVideoOrg.gpuTryAgain', { defaultValue: 'Try again' })
          : t('settings.common.libraryVideoOrg.gpuAddBtn', {
              defaultValue: 'Add GPU support (about 2 GB)',
            })}
      </Btn>{' '}
      {t('settings.common.libraryVideoOrg.gpuBlurb', {
        defaultValue:
          'Downloads the NVIDIA libraries once, next to the models. They survive updates, and no container change is needed.',
      })}
    </div>
  );
}
