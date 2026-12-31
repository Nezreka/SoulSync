/**
 * Library > Naming, Music and Podcasts (settings-bic phase 4, mockup 03): the
 * naming templates, each with the path it produces right under it ("Saves
 * as", the server's own path builder against an example release, #1868),
 * the example switcher, the variables, the folder details and Library
 * Organize. Also the pieces DESIGN 3.3 moved out of the old Organization
 * card: the three tag options (Tags and artwork), the wishlist rules
 * (Downloads > Behaviour), the podcast media format and the re-download rule
 * (Import and files). Same ids and keys.
 *
 * Templates are one dict on the server (file_organization.templates), and so
 * are the tag options (metadata_enhancement.tags): each key is saved alone as
 * a dotted key, the rest of the dict kept (settings-store.ts).
 *
 * A template that would not work is not saved: the host holds only that key
 * back (templateFieldErrors in organization.ts), every other setting saves
 * as usual. Its field says why and that it is not saved, and the save
 * status names it and goes to it.
 */

import { type ReactNode, useEffect, useRef, useState, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsStore } from '../settings-store';

import {
  Btn,
  Card,
  More,
  NumberField,
  Row,
  SectionLabel,
  Segmented,
  Select,
  Switch,
  type TemplatePreview,
  TemplateField,
} from '../ui';
import s from '../ui/settings.module.css';
import { shell, useLoadedDraft, useLoads, useSettings } from './library-card';
import {
  PREVIEW_SCENARIOS,
  RESET_TEMPLATES,
  type Scenario,
  SCENARIO_KEY,
  type TemplateKey,
  VALID_VARS,
  playlistItemError,
  previewBody,
  savedScenario,
  templateFieldErrors,
  templateWaits,
  templatesOf,
} from './organization';
import { text } from './source-panels';

type Section = Record<string, unknown>;

// ── the template fields: what is typed shows; a load or Reset shows the saved ──

let resets = 0;
const resetListeners = new Set<() => void>();
function resetTyped() {
  resets += 1;
  for (const listener of resetListeners) listener();
}
function useResets() {
  return useSyncExternalStore(
    (listener) => {
      resetListeners.add(listener);
      return () => {
        resetListeners.delete(listener);
      };
    },
    () => resets,
  );
}

/**
 * A naming template's field: it shows what was typed, an emptied one too; a
 * load or Reset shows the saved one again (an empty saved one shows the
 * default, as loadSettingsData filled it). `onTyped` hears each keystroke.
 */
export function useTemplateField(
  store: SettingsStore,
  key: TemplateKey,
  onTyped?: (value: string) => void,
) {
  const settings = useSettings(store);
  const loads = useLoads(store);
  const resetCount = useResets();
  const [typed, setTyped] = useState<string | null>(null);
  useEffect(() => setTyped(null), [loads, resetCount]);
  const value = typed ?? templatesOf(settings)[key];
  return {
    value: loads ? value : '',
    onChange: (next: string) => {
      setTyped(next);
      store.set('file_organization', `templates.${key}`, next);
      onTyped?.(next);
    },
  };
}

/** a template's problems, read off the settings as they are now. A new
 *  value that would not work is not saved (the host holds that key back),
 *  and the field says so */
function useTemplateError(store: SettingsStore, key: TemplateKey): string | null {
  const settings = useSettings(store);
  const errors = templateFieldErrors(settings)[key];
  const problem =
    key === 'playlist_item'
      ? playlistItemError(settings)
      : errors?.length
        ? errors.join('. ')
        : null;
  if (!problem) return null;
  return templateWaits(store, key)
    ? i18nT('settings.common.libraryOrg.errorNotSaved', {
        defaultValue: '{{problem}}. Not saved until it is fixed.',
        problem: problem.replace(/\.$/, ''),
      })
    : problem;
}

// ── the path preview ──

type PreviewAnswer = {
  paths?: Record<string, unknown>;
  disc_label_used?: boolean;
};
type Preview = { data: PreviewAnswer } | { error: string } | null;

/** the server's answer for one template, as folders and the file */
export function previewOf(
  preview: Preview,
  key: string,
): {
  preview: TemplatePreview | null;
  note?: string;
  path?: string;
} {
  if (!preview) return { preview: null };
  if ('error' in preview) return { preview: null, note: preview.error };
  const result = preview.data.paths?.[key];
  if (!result || typeof result === 'object')
    return {
      preview: null,
      note:
        (result as { error?: string } | null)?.error ||
        i18nT('settings.common.libraryOrg.previewNothing', { defaultValue: 'Nothing to preview' }),
    };
  const path = text(result);
  const parts = path.split('/').filter(Boolean);
  return {
    preview: { folders: parts.slice(0, -1), file: parts[parts.length - 1] },
    path,
  };
}

/** what each template makes, rendered by the server's real path builder
 *  against a made-up release; refreshed as the fields change */
function usePathPreview(
  store: SettingsStore,
  on: boolean,
  shown: () => Record<TemplateKey, string>,
) {
  const loads = useLoads(store);
  const [scenario, setScenario] = useState<Scenario>(savedScenario);
  const [preview, setPreview] = useState<Preview>(null);
  const latest = useRef({ scenario, on });
  latest.current = { scenario, on };
  const seq = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  async function fetchNow() {
    // the field values right now, not the ones this render saw
    const now = { ...latest.current, settings: store.getState().settings };
    if (!now.on) return;
    const mine = ++seq.current;
    try {
      const response = await fetch('/api/settings/path-preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(previewBody(now.settings, now.scenario, shown())),
      });
      const data = (await response.json()) as PreviewAnswer & { success?: boolean; error?: string };
      if (!response.ok || !data.success) throw new Error(data.error || `HTTP ${response.status}`);
      // a slower answer to an older keystroke never paints over a newer one
      if (mine !== seq.current) return;
      setPreview({ data });
    } catch (error) {
      if (mine !== seq.current) return;
      setPreview({
        error: i18nT('settings.common.libraryOrg.previewUnavailable', {
          defaultValue: 'Preview unavailable: {{error}}',
          error: error instanceof Error ? error.message : String(error),
        }),
      });
    }
  }

  function refresh(delay = 250) {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void fetchNow(), delay);
  }

  // the loaded values, each time they arrive
  useEffect(() => {
    if (loads) refresh(0);
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => clearTimeout(timer.current), []);

  function pick(key: Scenario) {
    setScenario(key);
    latest.current.scenario = key;
    try {
      localStorage.setItem(SCENARIO_KEY, key);
    } catch {
      // fine
    }
    refresh(0);
  }
  return { scenario, pick, preview, refresh };
}

/** the variables each template can use, in one place */
function Variables() {
  const { t } = useTranslation();
  const group = (title: string, vars: readonly string[], extra?: string) => (
    <div className={s.vars} key={title}>
      <span className={s.varsTitle}>{title}</span>
      <span className={s.varsList}>
        {vars.map((v) => (
          <code key={v}>{v}</code>
        ))}
        {extra ? <span className={s.varsMore}>{extra}</span> : null}
      </span>
    </div>
  );
  return (
    <div className={s.cardPad} id="template-variables">
      {group(
        t('settings.common.libraryOrg.varsAlbum', { defaultValue: 'Album, compilation' }),
        VALID_VARS.album,
        t('settings.common.libraryOrg.varsAlbumExtra', {
          defaultValue: '$track_disambiguation in the file name',
        }),
      )}
      {group(
        t('settings.common.libraryOrg.varsSingle', { defaultValue: 'Single' }),
        VALID_VARS.single,
      )}
      {group(
        t('settings.common.libraryOrg.varsPlaylist', { defaultValue: 'Playlist file naming' }),
        ['$position', '$artist', '$album', '$track', '$title'],
      )}
      {group(t('settings.common.libraryOrg.varsMusicVideo', { defaultValue: 'Music video' }), [
        '$artist',
        '$artistletter',
        '$title',
        '$year',
      ])}
      {group(
        t('settings.common.libraryOrg.varsSample', { defaultValue: 'Sample' }),
        VALID_VARS.sample,
      )}
      <p className={s.varsNote}>
        {t('settings.common.libraryOrg.varsNoteUse', { defaultValue: 'Use' })}{' '}
        <code>{'${var}'}</code>{' '}
        {t('settings.common.libraryOrg.varsNoteAfter', {
          defaultValue: 'to put text right after a variable:',
        })}{' '}
        <code>{'${albumtype}'}s</code>{' '}
        {t('settings.common.libraryOrg.varsNoteGives', {
          defaultValue: 'gives Albums. Variables are lowercase.',
        })}
      </p>
    </div>
  );
}

function AlbumMore() {
  const { t } = useTranslation();
  return (
    <>
      <code>$disc</code> (01), <code>$discnum</code> (1), <code>$cdnum</code>
      {t('settings.common.libraryOrg.albumMoreAndCd', { defaultValue: ' (CD01) and ' })}
      <code>$media</code>
      {t('settings.common.libraryOrg.albumMoreMediaDef', {
        defaultValue:
          " (the disc's format from MusicBrainz, like CD, Digital Media or 12\" Vinyl, else Unknown) only appear on a multi-disc album, so a single-disc album isn't stamped 01- on every file; with ",
      })}
      <code>$media</code>
      {t('settings.common.libraryOrg.albumMoreMediaTemplate', {
        defaultValue: " in the template, the release's number of discs decides when it is known. ",
      })}
      <code>$discalways</code>
      {t('settings.common.libraryOrg.andWord', { defaultValue: ' and ' })}
      <code>$discnumalways</code>{' '}
      {t('settings.common.libraryOrg.albumMoreAppear', {
        defaultValue: 'appear on every album. They work in a folder as well as the file name: ',
      })}
      <code>$albumartist/$album/Disc $discnum/$track - $title</code>
      {t('settings.common.libraryOrg.albumMoreDiscFolder', {
        defaultValue:
          " gives a disc folder only where there is more than one disc, and replaces the automatic disc folder from Multi-disc folder label. Lidarr's multi-disc folder ",
      })}
      <code>{'{Medium Format} {medium:00}'}</code>
      {t('settings.common.libraryOrg.albumMoreIs', { defaultValue: ' is ' })}
      <code>$media $disc</code> (CD 01). <code>$quality</code>
      {t('settings.common.libraryOrg.albumMoreQuality', {
        defaultValue:
          " works in a folder too, where it is the album's quality so one album stays in one folder. ",
      })}
      <code>$date</code>
      {t('settings.common.libraryOrg.albumMoreDate', {
        defaultValue:
          ' is the whole release date, like 2019-05-17, or as much of it as the source knows (2019-05, or only 2019). ',
      })}
      <code>$disambiguation</code>
      {t('settings.common.libraryOrg.albumMoreDisambiguation', {
        defaultValue: " is the release's edition note (like “baby punk version”) and ",
      })}
      <code>$track_disambiguation</code>
      {t('settings.common.libraryOrg.albumMoreTrackDisambiguation', {
        defaultValue:
          " the recording's version note (like “acoustic”); each is added on its own when the template leaves it out, unless Automatically add disambiguation is off. ",
      })}
      <code>$explicit</code>
      {t('settings.common.libraryOrg.albumMoreExplicit', {
        defaultValue: ' gives [E] on explicit tracks, ',
      })}
      <code>$contentrating</code>
      {t('settings.common.libraryOrg.albumMoreContentRating', { defaultValue: ' [E] or [C], ' })}
      <code>$contentratingfull</code>
      {t('settings.common.libraryOrg.albumMoreContentRatingFull', {
        defaultValue:
          " [Explicit] or [Clean]; empty when the source doesn't say, and in a folder they follow the album. ",
      })}
      <code>$albumartistthe</code>
      {t('settings.common.libraryOrg.albumMoreArtistThe', {
        defaultValue: ' moves a leading The, A or An to the end (Beatles, The) and ',
      })}
      <code>$albumartisttheletter</code>
      {t('settings.common.libraryOrg.albumMoreArtistTheLetter', {
        defaultValue: ' is its first letter or digit, else ',
      })}
      <code>_</code>{' '}
      {t('settings.common.libraryOrg.albumMoreLidarrOpen', { defaultValue: " (Lidarr's " })}
      <code>{'{Artist NameThe}'}</code>
      {t('settings.common.libraryOrg.andWord', { defaultValue: ' and ' })}
      <code>{'{Artist NameFirstCharacter}'}</code>
      {t('settings.common.libraryOrg.albumMoreToTell', {
        defaultValue: '). To tell same-named artists apart: ',
      })}
      <code>$albumartistdisambiguation</code>
      {t('settings.common.libraryOrg.albumMoreArtistDisambiguation', {
        defaultValue: " (MusicBrainz's note, like “US grunge band”), ",
      })}
      <code>$albumartistcountry</code>, <code>$albumartistgenre</code>,{' '}
      <code>$albumartistinfo</code>
      {t('settings.common.libraryOrg.albumMoreArtistInfo', {
        defaultValue: ' (the first of those three the artist has), ',
      })}
      <code>$albumartistcomposite</code>
      {t('settings.common.libraryOrg.albumMoreArtistComposite', {
        defaultValue: ' (the note, else country and genre together) and ',
      })}
      <code>$albumartistclash</code>
      {t('settings.common.libraryOrg.albumMoreArtistClash', {
        defaultValue: ' (info, but only when another artist in your library shares the name). The ',
      })}
      <code>$artist</code>
      {t('settings.common.libraryOrg.albumMoreArtistVersions', {
        defaultValue:
          ' versions describe the track artist. They come from enrichment, so an artist not matched to MusicBrainz yet renders nothing.',
      })}
    </>
  );
}

export function MusicNaming({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const org = (settings.file_organization || {}) as Section;
  const library = (settings.library || {}) as Section;
  const on = org.enabled !== false;

  // the fields as they show now, typed or saved: what the preview is asked
  const shown = useRef<Record<TemplateKey, string>>(templatesOf(settings));
  const { scenario, pick, preview, refresh } = usePathPreview(store, on, () => shown.current);
  const typed = (delay?: number) => () => refresh(delay);
  const fields = {
    album_path: useTemplateField(store, 'album_path', typed()),
    compilation_path: useTemplateField(store, 'compilation_path', typed()),
    single_path: useTemplateField(store, 'single_path', typed()),
    playlist_path: useTemplateField(store, 'playlist_path', typed()),
    playlist_item: useTemplateField(store, 'playlist_item', typed()),
    video_path: useTemplateField(store, 'video_path', typed()),
    sample_path: useTemplateField(store, 'sample_path', typed()),
  };
  shown.current = {
    ...templatesOf(settings),
    ...Object.fromEntries(Object.entries(fields).map(([k, f]) => [k, f.value])),
  } as Record<TemplateKey, string>;
  const errors = {
    album_path: useTemplateError(store, 'album_path'),
    single_path: useTemplateError(store, 'single_path'),
    playlist_path: useTemplateError(store, 'playlist_path'),
    playlist_item: useTemplateError(store, 'playlist_item'),
    sample_path: useTemplateError(store, 'sample_path'),
  };

  const setOrg = (key: string, value: unknown) => {
    store.set('file_organization', key, value);
    refresh(0);
  };

  async function resetTemplates() {
    const confirm = shell().showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: t('settings.common.libraryOrg.resetConfirmTitle', {
          defaultValue: 'Put the templates back?',
        }),
        message: t('settings.common.libraryOrg.resetConfirmMessage', {
          defaultValue:
            'The album, single, music video, sample, podcast and audiobook templates go back to the defaults, and downloads are organized like before. The compilation template and playlist file naming stay as they are.',
        }),
        confirmText: t('settings.common.libraryOrg.resetConfirmOk', {
          defaultValue: 'Put them back',
        }),
        cancelText: t('settings.common.libraryOrg.resetConfirmCancel', {
          defaultValue: 'Keep mine',
        }),
      });
      if (!ok) return;
    }
    const values: Section = {};
    for (const [key, value] of Object.entries(RESET_TEMPLATES)) values[`templates.${key}`] = value;
    // the podcast and audiobook templates too, on their own kinds
    store.patch('file_organization', values);
    resetTyped();
    refresh(0);
  }

  const template = (
    key: keyof typeof fields,
    id: string,
    label: string,
    placeholder: string,
    help: ReactNode,
    more?: ReactNode,
  ) => {
    const answer = previewOf(preview, key);
    const error = key in errors ? errors[key as keyof typeof errors] : null;
    return (
      <Row
        stack
        label={label}
        htmlFor={id}
        help={help}
        more={more}
        error={error}
        hidden={key === 'playlist_path' && !error}
      >
        <TemplateField
          id={id}
          value={fields[key].value}
          onChange={fields[key].onChange}
          placeholder={placeholder}
          invalid={!!error}
          preview={on && !error ? answer.preview : null}
          previewNote={on && !error && !answer.preview ? answer.note : undefined}
        />
        {key === 'single_path' &&
        on &&
        preview &&
        'data' in preview &&
        preview.data.paths?.single_as_album ? (
          <div className={s.fieldNote}>
            {t('settings.common.libraryOrg.singleAsAlbum', {
              defaultValue:
                'A release the source calls a single uses the album template until you change this one: ',
            })}
            <code>{text(preview.data.paths.single_as_album)}</code>
          </div>
        ) : null}
      </Row>
    );
  };

  const disc = text(org.disc_label) || 'Disc';
  const discAnswer = previewOf(preview, 'disc_label');
  const discLine =
    disc === 'none'
      ? // every disc shares one folder: two discs' same-named tracks would
        // land on one file name, and the second is kept out as a duplicate
        t('settings.common.libraryOrg.discLineNone', {
          defaultValue:
            'No disc folders: every disc lands in the album folder, so keep $disc in the file name (two discs can each have a track 1 called Intro).',
        })
      : on && preview && 'data' in preview
        ? preview.data.disc_label_used
          ? discAnswer.path
            ? t('settings.common.libraryOrg.discLineSaved', {
                defaultValue: 'Disc 2 of a two-disc album is saved in {{path}} /',
                path: discAnswer.path.split('/').slice(0, -1).join(' / '),
              })
            : t('settings.common.libraryOrg.discLineSecond', {
                defaultValue: 'Disc 2 of a two-disc album',
              })
          : t('settings.common.libraryOrg.discLineNotUsed', {
              defaultValue: 'Not used: your album template places the disc itself',
            })
        : t('settings.common.libraryOrg.discLineDefault', {
            defaultValue: 'The folder SoulSync adds for each disc of a multi-disc album.',
          });

  return (
    <>
      <SectionLabel
        title={t('settings.common.libraryOrg.sectionFileOrg', {
          defaultValue: 'File organization',
        })}
      />
      <Card>
        <Row
          label={t('settings.common.libraryOrg.enableTemplatesLabel', {
            defaultValue: 'Enable custom file organization templates',
          })}
          htmlFor="file-organization-enabled"
          help={t('settings.common.libraryOrg.enableTemplatesHelp', {
            defaultValue: "Off keeps SoulSync's built-in layout.",
          })}
        >
          <Switch
            id="file-organization-enabled"
            checked={on}
            onChange={(event) => setOrg('enabled', event.target.checked)}
          />
        </Row>
        <Row
          id="path-preview-scenarios-row"
          hidden={!on}
          label={t('settings.common.libraryOrg.previewRowLabel', {
            defaultValue: 'Your templates, filled in with an example release',
          })}
          help={t('settings.common.libraryOrg.previewRowHelp', {
            defaultValue: 'What each template below saves, for that release.',
          })}
        >
          <Segmented
            id="path-preview-scenarios"
            label={t('settings.common.libraryOrg.previewScenarioLabel', {
              defaultValue: 'Example release your templates are filled in with',
            })}
            itemAttr="data-scenario"
            value={scenario}
            options={PREVIEW_SCENARIOS.map(([value, label]) => ({ value, label }))}
            onChange={(value) => pick(value as Scenario)}
          />
        </Row>
        {template(
          'album_path',
          'template-album-path',
          t('settings.common.libraryOrg.albumPathLabel', { defaultValue: 'Album path template' }),
          '$albumartist/$albumartist - $album/$track - $title',
          t('settings.common.libraryOrg.albumPathHelp', {
            defaultValue:
              'Folders split on /, the last part is the file name. Variables are under Variables at the foot of this card.',
          }),
          <AlbumMore />,
        )}
        <Row
          sub
          label={t('settings.common.libraryOrg.detectCompilationsLabel', {
            defaultValue: 'Detect multi-artist compilations',
          })}
          htmlFor="detect-multi-artist-compilations"
          help={t('settings.common.libraryOrg.detectCompilationsHelp', {
            defaultValue:
              'A soundtrack or compilation is filed as a compilation, not under whichever contributor happened to be downloading.',
          })}
          more={
            <>
              {t('settings.common.libraryOrg.detectCompilationsMore', {
                defaultValue:
                  'Without this, one guitarist featured on 45 soundtracks collects all 45 albums. Compilations are filed with the Compilation path template below. Each track still credits the artist who recorded it. A release counts as a compilation when it is credited to Various Artists, when the metadata source types it one, or (when reorganizing, where the whole tracklist is known) when three or more tracks have different artists and none of them owns more than half the album. A soundtrack credited to one composer stays with that composer. It also decides whether reorganize gives compilations their own folder layout.',
              })}
            </>
          }
        >
          <Switch
            id="detect-multi-artist-compilations"
            checked={org.detect_multi_artist_compilations !== false}
            onChange={(event) =>
              store.set(
                'file_organization',
                'detect_multi_artist_compilations',
                event.target.checked,
              )
            }
          />
        </Row>
        {template(
          'compilation_path',
          'template-compilation-path',
          t('settings.common.libraryOrg.compilationPathLabel', {
            defaultValue: 'Compilation path template',
          }),
          'Compilations/$album/$track - $artist - $title',
          t('settings.common.libraryOrg.compilationPathHelp', {
            defaultValue: 'Used instead of the album template for soundtracks and compilations.',
          }),
          <>
            {t('settings.common.libraryOrg.compilationMoreSameVars', {
              defaultValue: 'Same variables as the album template; ',
            })}
            <code>$albumartist</code>
            {t('settings.common.libraryOrg.compilationMoreAlbumArtist', {
              defaultValue: " is the release's credit (often Various Artists) and ",
            })}
            <code>$artist</code>
            {t('settings.common.libraryOrg.compilationMoreArtist', {
              defaultValue:
                ' is whoever recorded the track. To file compilations exactly like albums, give it the same template as the album one.',
            })}
          </>,
        )}
        {template(
          'single_path',
          'template-single-path',
          t('settings.common.libraryOrg.singlePathLabel', { defaultValue: 'Single path template' }),
          '$albumartist/$albumartist - $title/$title',
          t('settings.common.libraryOrg.singlePathHelp', {
            defaultValue: 'A single may be a file on its own, with no folder.',
          }),
        )}
        {/* no longer drives anything (playlists import into Artist/Album and
            the Playlists folder mirrors the library), kept so the stored value
            round-trips. It shows only when it is what holds the save back */}
        {template(
          'playlist_path',
          'template-playlist-path',
          t('settings.common.libraryOrg.playlistPathLabel', {
            defaultValue: 'Playlist path template (no longer used)',
          }),
          '$playlist/$artist - $title',
          t('settings.common.libraryOrg.playlistPathHelp', {
            defaultValue:
              'An old template that nothing uses now. It is shown because it would not work: put it right or empty it.',
          }),
        )}
        {template(
          'playlist_item',
          'template-playlist-item',
          t('settings.common.libraryOrg.playlistItemLabel', {
            defaultValue: 'Playlist file naming',
          }),
          t('settings.common.libraryOrg.playlistItemPlaceholder', {
            defaultValue: 'Empty keeps the library file name',
          }),
          t('settings.common.libraryOrg.playlistItemHelp', {
            defaultValue:
              'Renames the files inside each Organize by playlist folder. A file name only, no folders.',
          }),
          <>
            {t('settings.common.libraryOrg.playlistItemMoreIntro', {
              defaultValue: 'Your real library files are never touched. Variables: ',
            })}
            <code>$position</code>
            {t('settings.common.libraryOrg.playlistItemMorePosition', {
              defaultValue: ' (playlist order), ',
            })}
            <code>$artist</code>, <code>$album</code>, <code>$track</code>, <code>$title</code>
            {t('settings.common.libraryOrg.playlistItemMoreMustInclude', {
              defaultValue: '. It must include ',
            })}
            <code>$title</code>
            {t('settings.common.libraryOrg.playlistItemMoreCannot', {
              defaultValue: ' and cannot contain /. Example: ',
            })}
            <code>$position - $artist - $title</code>
            {t('settings.common.libraryOrg.playlistItemMoreGives', { defaultValue: ' gives ' })}
            <code>01 - Daft Punk - One More Time.flac</code>
            {t('settings.common.libraryOrg.playlistItemMoreEmpty', {
              defaultValue: '. Empty keeps the library file name.',
            })}
          </>,
        )}
        <More
          label={t('settings.common.libraryOrg.moreTemplatesLabel', {
            defaultValue: 'More templates',
          })}
          names={[
            t('settings.common.libraryOrg.videoPathLabel', {
              defaultValue: 'Music video path template',
            }),
            t('settings.common.libraryOrg.samplePathLabel', {
              defaultValue: 'Sample path template',
            }),
          ].join(', ')}
          count={2}
        >
          {template(
            'video_path',
            'template-video-path',
            t('settings.common.libraryOrg.videoPathLabel', {
              defaultValue: 'Music video path template',
            }),
            '$artist/$title-video',
            t('settings.common.libraryOrg.videoPathHelp', {
              defaultValue: 'Where a music video is saved, inside the music videos folder.',
            }),
          )}
          {template(
            'sample_path',
            'template-sample-path',
            t('settings.common.libraryOrg.samplePathLabel', {
              defaultValue: 'Sample path template',
            }),
            '$artist/$track - $chop',
            t('settings.common.libraryOrg.samplePathHelp', {
              defaultValue: 'How Sample Studio files a chop inside the chosen sample folder.',
            }),
            <>
              <code>$chop</code>
              {t('settings.common.libraryOrg.sampleMoreChop', {
                defaultValue: ' is the save name, ',
              })}
              <code>$stem</code>
              {t('settings.common.libraryOrg.sampleMoreStem', {
                defaultValue:
                  ' is drums, vocals, bass or other (empty for the full mix). Every rendered file also carries its own tags. Empty parts collapse, so a chop with no album leaves no stray folder.',
              })}
            </>,
          )}
        </More>
        <More
          label={t('settings.common.libraryOrg.variablesLabel', { defaultValue: 'Variables' })}
          names={t('settings.common.libraryOrg.variablesNames', {
            defaultValue: 'what each template can use',
          })}
        >
          <Variables />
        </More>
      </Card>

      <SectionLabel
        title={t('settings.common.libraryOrg.folderDetailsTitle', {
          defaultValue: 'Folder details',
        })}
        action={
          <Btn
            kind="ghost"
            small
            icon="undo"
            id="file-org-reset"
            onClick={() => void resetTemplates()}
          >
            {t('settings.common.libraryOrg.resetToDefaults', { defaultValue: 'Reset to defaults' })}
          </Btn>
        }
      />
      <Card>
        <Row
          label={t('settings.common.libraryOrg.discLabelLabel', {
            defaultValue: 'Multi-disc folder label',
          })}
          htmlFor="disc-label"
          help={<span data-disc-preview="">{discLine}</span>}
          more={
            <>
              {t('settings.common.libraryOrg.discMoreIgnored', {
                defaultValue: 'Ignored when your template places the disc itself with ',
              })}
              <code>$disc</code>, <code>$discnum</code>
              {t('settings.common.libraryOrg.orWord', { defaultValue: ' or ' })}
              <code>$cdnum</code>
              {t('settings.common.libraryOrg.discMoreWins', {
                defaultValue: ': the template wins. ',
              })}
              <code>$media</code>{' '}
              {t('settings.common.libraryOrg.discMoreMedia', {
                defaultValue: "alone doesn't count, since two CDs share one format.",
              })}
            </>
          }
        >
          <Segmented
            id="disc-label"
            label={t('settings.common.libraryOrg.discLabelLabel', {
              defaultValue: 'Multi-disc folder label',
            })}
            value={disc}
            options={[
              {
                value: 'Disc',
                get label() {
                  return i18nT('settings.common.libraryOrg.discOptDisc', { defaultValue: 'Disc' });
                },
              },
              { value: 'CD', label: 'CD' },
              {
                value: 'none',
                get label() {
                  return i18nT('settings.common.libraryOrg.discOptNone', { defaultValue: 'None' });
                },
              },
            ]}
            onChange={(value) => setOrg('disc_label', value)}
          />
        </Row>
        <Row
          label={t('settings.common.libraryOrg.collabLabel', {
            defaultValue: 'Collaborative album artist',
          })}
          htmlFor="collab-artist-mode"
          help={t('settings.common.libraryOrg.collabHelp', {
            defaultValue: 'Which artist a shared album is filed under.',
          })}
          more={
            <>
              {t('settings.common.libraryOrg.collabMoreHow', { defaultValue: 'How ' })}
              <code>$albumartist</code>
              {t('settings.common.libraryOrg.collabMoreRest', {
                defaultValue:
                  ' resolves when a release has several artists, for albums and singles. First listed uses only the primary artist for folder names (Larry June, not Larry June, Curren$y & The Alchemist). The full artist list is always kept in the tags.',
              })}
            </>
          }
        >
          <Segmented
            id="collab-artist-mode"
            label={t('settings.common.libraryOrg.collabLabel', {
              defaultValue: 'Collaborative album artist',
            })}
            value={text(org.collab_artist_mode) || 'first'}
            options={[
              {
                value: 'first',
                get label() {
                  return i18nT('settings.common.libraryOrg.collabOptFirst', {
                    defaultValue: 'First listed artist',
                  });
                },
              },
              {
                value: 'all',
                get label() {
                  return i18nT('settings.common.libraryOrg.collabOptAll', {
                    defaultValue: 'All artists combined',
                  });
                },
              },
            ]}
            onChange={(value) => setOrg('collab_artist_mode', value)}
          />
        </Row>
        <Row
          label={t('settings.common.libraryOrg.autoDisambiguationLabel', {
            defaultValue: 'Automatically add disambiguation to folder and file names',
          })}
          htmlFor="auto-disambiguation"
          help={t('settings.common.libraryOrg.autoDisambiguationHelp', {
            defaultValue: "Adds a release's edition note when your template doesn't place it.",
          })}
          more={
            <>
              {t('settings.common.libraryOrg.autoDisambiguationMoreNote', {
                defaultValue:
                  "A release's MusicBrainz edition note goes on the album folder when the template leaves out ",
              })}
              <code>$disambiguation</code>
              {t('settings.common.libraryOrg.autoDisambiguationMoreTrack', {
                defaultValue:
                  ", and a recording's version note (like “acoustic”) on the file name when it leaves out ",
              })}
              <code>$track_disambiguation</code>
              {t('settings.common.libraryOrg.autoDisambiguationMoreRest', {
                defaultValue:
                  '. This keeps same-named releases and same-titled recordings apart. Off, your template is used exactly as written.',
              })}
            </>
          }
        >
          <Switch
            id="auto-disambiguation"
            checked={org.auto_disambiguation !== false}
            onChange={(event) => setOrg('auto_disambiguation', event.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.common.libraryOrg.artistLetterLabel', {
            defaultValue: 'Group numbers and symbols under "#"',
          })}
          htmlFor="artistletter-symbol-fallback"
          help={t('settings.common.libraryOrg.artistLetterHelp', {
            defaultValue:
              'With $artistletter, artists starting with a digit, symbol or non-Latin script share one # folder.',
          })}
          more={
            <>
              {t('settings.common.libraryOrg.artistLetterMoreGo', {
                defaultValue: '“365 Days” and “北京” both go to ',
              })}
              <code>#/</code>
              {t('settings.common.libraryOrg.artistLetterMoreAccents', {
                defaultValue: '. Accented letters fold to their base letter (Édith Piaf goes to ',
              })}
              <code>E/</code>
              {t('settings.common.libraryOrg.artistLetterMoreOff', {
                defaultValue: '). Off, the literal first character is used, as before.',
              })}
            </>
          }
        >
          <Switch
            id="artistletter-symbol-fallback"
            checked={org.artistletter_symbol_fallback === true}
            onChange={(event) => setOrg('artistletter_symbol_fallback', event.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.common.libraryOrg.unicodeLabel', {
            defaultValue: 'Keep symbols in names with lookalike characters',
          })}
          htmlFor="unicode-substitution"
          help={t('settings.common.libraryOrg.unicodeHelp', {
            defaultValue:
              'Windows does not allow : ? / \\ " * | < > in names. On, they become lookalikes that work everywhere.',
          })}
          more={
            <>
              {t('settings.common.libraryOrg.unicodeMoreOff', {
                defaultValue: 'Off, they become ',
              })}
              <code>_</code> (<code>AC_DC</code>)
              {t('settings.common.libraryOrg.unicodeMoreOn', { defaultValue: '. On, ' })}
              <code>AC∕DC</code>
              {t('settings.common.libraryOrg.andWord', { defaultValue: ' and ' })}
              <code>What's Going On？</code>
              {t('settings.common.libraryOrg.unicodeMoreKept', {
                defaultValue: ', and a trailing dot is kept (',
              })}
              <code>DAMN․</code>
              {t('settings.common.libraryOrg.unicodeMoreRest', {
                defaultValue:
                  "). Colons in names set to anything but Underscore, and Other symbols in names set to Lidarr style, come first; lookalikes then cover only what they leave, such as a trailing dot. New downloads only; run Reorganize to rename what's already there.",
              })}
            </>
          }
        >
          <Switch
            id="unicode-substitution"
            checked={org.unicode_substitution === true}
            onChange={(event) => setOrg('unicode_substitution', event.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.common.libraryOrg.colonsLabel', { defaultValue: 'Colons in names' })}
          htmlFor="colon-replacement"
          help={t('settings.common.libraryOrg.colonsHelp', {
            defaultValue:
              'Windows does not allow a colon in names, so it is replaced in folder and file names.',
          })}
          more={
            <>
              {t('settings.common.libraryOrg.colonsMoreUnderscore', {
                defaultValue: 'Underscore is how SoulSync has always named it (',
              })}
              <code>Vol. 4_ Live</code>
              {t('settings.common.libraryOrg.colonsMoreSmart', {
                defaultValue:
                  '). Smart writes a colon followed by a space as a dash between spaces (',
              })}
              <code>Vol. 4 - Live</code>
              {t('settings.common.libraryOrg.colonsMoreOtherColon', {
                defaultValue: ') and any other colon as a dash (',
              })}
              <code>12:30</code>
              {t('settings.common.libraryOrg.colonsMoreBecomes', { defaultValue: ' becomes ' })}
              <code>12-30</code>
              {t('settings.common.libraryOrg.colonsMoreLidarr', {
                defaultValue: '), as Lidarr does, so a colon at the end gives ',
              })}
              <code>Title-</code>
              {t('settings.common.libraryOrg.colonsMoreLookalike', {
                defaultValue:
                  ". With lookalike characters on, Underscore gives the lookalike instead. Music video names keep their own rules. New downloads only; run Reorganize to rename what's already there.",
              })}
            </>
          }
        >
          <Select
            id="colon-replacement"
            value={text(org.colon_replacement) || 'underscore'}
            onChange={(event) => setOrg('colon_replacement', event.target.value || 'underscore')}
            options={[
              {
                value: 'underscore',
                label: t('settings.common.libraryOrg.colonOptUnderscore', {
                  defaultValue: 'Underscore (Vol. 4_ Live)',
                }),
              },
              {
                value: 'delete',
                label: t('settings.common.libraryOrg.colonOptDelete', {
                  defaultValue: 'Delete (Vol. 4 Live)',
                }),
              },
              {
                value: 'smart',
                label: t('settings.common.libraryOrg.colonOptSmart', {
                  defaultValue: 'Smart (Vol. 4 - Live, 12:30 becomes 12-30)',
                }),
              },
              {
                value: 'space_dash_space',
                label: t('settings.common.libraryOrg.colonOptSpaceDash', {
                  defaultValue: 'Space dash space (Vol. 4 - Live)',
                }),
              },
              {
                value: 'dash',
                label: t('settings.common.libraryOrg.colonOptDash', {
                  defaultValue: 'Dash (Vol. 4- Live)',
                }),
              },
            ]}
          />
        </Row>
        <Row
          label={t('settings.common.libraryOrg.otherSymbolsLabel', {
            defaultValue: 'Other symbols in names',
          })}
          htmlFor="illegal-character-replacement"
          help={t('settings.common.libraryOrg.otherSymbolsHelp', {
            defaultValue:
              'How the other characters Windows does not allow (? / \\ " * | < >) are replaced.',
          })}
          more={
            <>
              {t('settings.common.libraryOrg.otherSymbolsMoreUnderscore', {
                defaultValue: 'Underscore writes ',
              })}
              <code>AC_DC</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreLidarr', {
                defaultValue: '. Lidarr style writes ',
              })}
              <code>/</code>
              {t('settings.common.libraryOrg.andWord', { defaultValue: ' and ' })}
              <code>\</code>
              {t('settings.common.libraryOrg.asWord', { defaultValue: ' as ' })}
              <code>+</code>
              {' ('}
              <code>AC+DC</code>
              {'), '}
              <code>?</code>
              {t('settings.common.libraryOrg.asWord', { defaultValue: ' as ' })}
              <code>!</code>
              {t('settings.common.libraryOrg.andWord', { defaultValue: ' and ' })}
              <code>*</code>
              {t('settings.common.libraryOrg.asWord', { defaultValue: ' as ' })}
              <code>-</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreDrops', { defaultValue: ', drops ' })}
              <code>&lt; &gt; | &quot;</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreRun', {
                defaultValue: ', writes a run of the same dot, dash, underscore or space as one (',
              })}
              <code>...</code>
              {t('settings.common.libraryOrg.asWord', { defaultValue: ' as ' })}
              <code>.</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreTrims', {
                defaultValue:
                  "), trims leading dots and spaces, and keeps a title's final dot inside a folder name (",
              })}
              <code>DAMN. (2017)</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreOtherRules', {
                defaultValue:
                  "). It also follows Lidarr's other rules: a track title loses trailing spaces, dots and ",
              })}
              <code>?</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreFirst', { defaultValue: ' first; ' })}
              <code>$albumartisttheletter</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreLetterTable', {
                defaultValue: " uses Lidarr's letter table (",
              })}
              <code>Ø</code>
              {t('settings.common.libraryOrg.asWord', { defaultValue: ' as ' })}
              <code>O</code>
              {', '}
              <code>Æ</code>
              {t('settings.common.libraryOrg.asWord', { defaultValue: ' as ' })}
              <code>A</code>
              {'; '}
              <code>坂</code>
              {t('settings.common.libraryOrg.andWord', { defaultValue: ' and ' })}
              <code>웅</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreStay', {
                defaultValue:
                  ' stay as they are; a name starting with a symbol uses the next letter, else ',
              })}
              <code>_</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreArtistFolder', {
                defaultValue:
                  '); an artist-only folder is trimmed of spaces and dots at both ends, and every other folder and the file name of a trailing ',
              })}
              <code>-</code>
              {', '}
              <code>.</code>
              {t('settings.common.libraryOrg.orWord', { defaultValue: ' or ' })}
              <code>_</code>
              {t('settings.common.libraryOrg.otherSymbolsMoreLeadingDash', {
                defaultValue:
                  " (a leading dash stays). With lookalike characters on, Underscore gives the lookalike instead. Music video names keep their own rules. New downloads only; run Reorganize to rename what's already there.",
              })}
            </>
          }
        >
          <Select
            id="illegal-character-replacement"
            value={text(org.illegal_character_replacement) || 'underscore'}
            onChange={(event) =>
              setOrg('illegal_character_replacement', event.target.value || 'underscore')
            }
            options={[
              {
                value: 'underscore',
                label: t('settings.common.libraryOrg.otherSymbolsOptUnderscore', {
                  defaultValue: 'Underscore (AC_DC)',
                }),
              },
              {
                value: 'lidarr',
                label: t('settings.common.libraryOrg.otherSymbolsOptLidarr', {
                  defaultValue: 'Lidarr style (AC+DC)',
                }),
              },
            ]}
          />
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.common.libraryOrg.organizeTitle', { defaultValue: 'Library Organize' })}
        hint={t('settings.common.libraryOrg.organizeHint', {
          defaultValue: 'How the Library Organize tool treats what you have',
        })}
      />
      <Card>
        <Row
          label={t('settings.common.libraryOrg.preserveCasingLabel', {
            defaultValue: 'Preserve my casing, year and disc layout',
          })}
          htmlFor="reorganize-preserve-casing"
          help={t('settings.common.libraryOrg.preserveCasingHelp', {
            defaultValue: 'Reorganize keeps the folder names you already have.',
          })}
          more={
            <>
              {t('settings.common.libraryOrg.preserveCasingMoreLead', {
                defaultValue:
                  'When the tool re-matches a track, the metadata source often differs from files you already organized: letter case, the release year (a reissue [2023] “corrected” to 2020), or the disc layout (a single-disc album matched to a deluxe 2-disc edition, stamping a bogus “0211” prefix). On, a title or album differing ',
              })}
              <em>
                {t('settings.common.libraryOrg.preserveCasingMoreOnly', { defaultValue: 'only' })}
              </em>
              {t('settings.common.libraryOrg.preserveCasingMoreRest', {
                defaultValue:
                  " by letter case, your own album year, and a single-disc album's numbering are left alone. Off matches the metadata source exactly.",
              })}
            </>
          }
        >
          <Switch
            id="reorganize-preserve-casing"
            checked={library.reorganize_preserve_casing !== false}
            onChange={(event) =>
              store.set('library', 'reorganize_preserve_casing', event.target.checked)
            }
          />
        </Row>
        <Row
          label={t('settings.common.libraryOrg.writeArtistNfoLabel', {
            defaultValue: 'Write artist.nfo and artwork (Plex / Jellyfin / Kodi / Emby)',
          })}
          htmlFor="write-artist-nfo"
          help={t('settings.common.libraryOrg.writeArtistNfoHelp', {
            defaultValue:
              'A new artist folder gets an artist.nfo with the MusicBrainz ID, and artwork when it has none.',
          })}
          more={
            <>
              {t('settings.common.libraryOrg.writeArtistNfoMoreLead', { defaultValue: 'The ' })}
              <em>artist.nfo</em>
              {t('settings.common.libraryOrg.writeArtistNfoMoreCarries', {
                defaultValue:
                  " carries the artist's name and MusicBrainz artist ID, so Jellyfin, Kodi and Emby identify the artist instead of guessing by name. A folder with no artist artwork also gets ",
              })}
              <em>poster.jpg</em>
              {t('settings.common.libraryOrg.andWord', { defaultValue: ' and ' })}
              <em>background.jpg</em>
              {t('settings.common.libraryOrg.writeArtistNfoMoreArt', {
                defaultValue:
                  ' (fanart.tv, TheAudioDB or Deezer), which Plex reads as local art. Nothing in the folder is replaced. To fill folders you already have, run the ',
              })}
              <em>
                {t('settings.common.libraryOrg.writeArtistNfoMoreJob', {
                  defaultValue: 'Artist NFO Backfill',
                })}
              </em>
              {t('settings.common.libraryOrg.writeArtistNfoMoreEnd', {
                defaultValue: ' repair job.',
              })}
            </>
          }
        >
          <Switch
            id="write-artist-nfo"
            checked={library.write_artist_nfo === true}
            onChange={(event) => store.set('library', 'write_artist_nfo', event.target.checked)}
          />
        </Row>
      </Card>
    </>
  );
}

// ── Tags and artwork > Music: the three tag options ──

export function MusicTagOptions({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const tags = ((settings.metadata_enhancement || {}) as Section).tags as Section | undefined;
  return (
    <>
      <Row
        label={t('settings.common.libraryOrg.artistSeparatorLabel', {
          defaultValue: 'Artist tag separator',
        })}
        htmlFor="artist-separator"
        help={t('settings.common.libraryOrg.artistSeparatorHelp', {
          defaultValue:
            'Between several artists in the ARTIST tag. & matches MusicBrainz and Picard.',
        })}
      >
        <Segmented
          id="artist-separator"
          label={t('settings.common.libraryOrg.artistSeparatorLabel', {
            defaultValue: 'Artist tag separator',
          })}
          value={text(tags?.artist_separator) || ', '}
          options={[
            {
              value: ', ',
              label: t('settings.common.libraryOrg.separatorOptComma', {
                defaultValue: ', comma',
              }),
            },
            {
              value: '; ',
              label: t('settings.common.libraryOrg.separatorOptSemicolon', {
                defaultValue: '; semicolon',
              }),
            },
            {
              value: ' / ',
              label: t('settings.common.libraryOrg.separatorOptSlash', {
                defaultValue: '/ slash',
              }),
            },
            {
              value: ' & ',
              label: t('settings.common.libraryOrg.separatorOptAmpersand', {
                defaultValue: '& ampersand',
              }),
            },
          ]}
          onChange={(value) => store.set('metadata_enhancement', 'tags.artist_separator', value)}
        />
      </Row>
      <Row
        label={t('settings.common.libraryOrg.writeMultiArtistLabel', {
          defaultValue: 'Write multi-value ARTISTS and GENRE tags',
        })}
        htmlFor="write-multi-artist"
        help={t('settings.common.libraryOrg.writeMultiArtistHelp', {
          defaultValue:
            'Each artist and each genre as its own tag value (one GENRE= per genre), for Navidrome, Jellyfin and Plex. Off writes one value joined with commas.',
        })}
      >
        <Switch
          id="write-multi-artist"
          checked={!!tags?.write_multi_artist}
          onChange={(event) =>
            store.set('metadata_enhancement', 'tags.write_multi_artist', event.target.checked)
          }
        />
      </Row>
      <Row
        label={t('settings.common.libraryOrg.featInTitleLabel', {
          defaultValue: 'Move featured artists to title',
        })}
        htmlFor="feat-in-title"
        // a node, not a string: the "." in "feat." is not the end of a sentence
        help={
          <>
            {t('settings.common.libraryOrg.featInTitleHelp', {
              defaultValue:
                'Only the primary artist in the ARTIST tag; the others go in the title as (feat. Name).',
            })}
          </>
        }
      >
        <Switch
          id="feat-in-title"
          checked={!!tags?.feat_in_title}
          onChange={(event) =>
            store.set('metadata_enhancement', 'tags.feat_in_title', event.target.checked)
          }
        />
      </Row>
    </>
  );
}

// ── Downloads > Behaviour > Music: the wishlist rules ──

export function WishlistRules({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const wishlist = (settings.wishlist || {}) as Section;
  const releaseMode = ['watchlist', 'custom'].includes(String(wishlist.auto_release_filter))
    ? String(wishlist.auto_release_filter)
    : 'all';
  const rules = (
    wishlist.auto_release_rules && typeof wishlist.auto_release_rules === 'object'
      ? wishlist.auto_release_rules
      : {}
  ) as Record<string, boolean>;
  const ttl = useLoadedDraft(store, text(wishlist.ignore_ttl_days) || '30', (raw) => {
    const n = parseInt(raw, 10);
    store.set(
      'wishlist',
      'ignore_ttl_days',
      Math.max(1, Math.min(365, Number.isFinite(n) ? n : 30)),
    );
  });
  return (
    <Card
      title={t('settings.common.libraryOrg.wishlistTitle', { defaultValue: 'Wishlist' })}
      hint={t('settings.common.libraryOrg.wishlistHint', {
        defaultValue: 'What the wishlist adds, searches and remembers',
      })}
    >
      <Row
        label={t('settings.common.libraryOrg.allowDuplicatesLabel', {
          defaultValue: 'Allow duplicate tracks across albums',
        })}
        htmlFor="allow-duplicate-tracks"
        help={t('settings.common.libraryOrg.allowDuplicatesHelp', {
          defaultValue:
            'The same song can be wished for from different albums (completing a discography where albums share tracks). Off skips a track with the same name and artist.',
        })}
      >
        <Switch
          id="allow-duplicate-tracks"
          checked={wishlist.allow_duplicate_tracks !== false}
          onChange={(event) =>
            store.set('wishlist', 'allow_duplicate_tracks', event.target.checked)
          }
        />
      </Row>
      <Row
        label={t('settings.common.libraryOrg.wingItGuessesLabel', {
          defaultValue: 'Search Wing It guesses as wishlist tracks',
        })}
        htmlFor="wishlist-wing-it-guesses"
        help={t('settings.common.libraryOrg.wingItGuessesHelp', {
          defaultValue: 'Off by default: guesses stay in the Wing It Pool for you to review.',
        })}
        more={t('settings.common.libraryOrg.wingItGuessesMore', {
          defaultValue:
            "Wing It means a track couldn't be matched in the metadata catalogue: these are unmatched guesses, not tracks missing from your library. On, guesses are searched like any other wishlist track.",
        })}
      >
        <Switch
          id="wishlist-wing-it-guesses"
          checked={wishlist.wing_it_guesses === true}
          onChange={(event) => store.set('wishlist', 'wing_it_guesses', event.target.checked)}
        />
      </Row>
      <Row
        field
        label={t('settings.common.libraryOrg.retryWindowLabel', {
          defaultValue: 'Removed-track re-try window',
        })}
        htmlFor="wishlist-ignore-ttl"
        help={t('settings.common.libraryOrg.retryWindowHelp', {
          defaultValue:
            "A track you remove or cancel isn't added back on its own for this long. Lower it (to 7, say) to give removed tracks another chance sooner.",
        })}
      >
        <NumberField
          id="wishlist-ignore-ttl"
          min="1"
          max="365"
          step="1"
          unit={t('settings.common.libraryOrg.retryWindowUnit', { defaultValue: 'days' })}
          value={ttl.value}
          onChange={(event) => ttl.onChange(event.target.value)}
        />
      </Row>
      <Row
        label={t('settings.common.libraryOrg.scheduledRetryLabel', {
          defaultValue: 'Scheduled runs retry',
        })}
        htmlFor="wishlist-release-filter"
        help={t('settings.common.libraryOrg.scheduledRetryHelp', {
          defaultValue:
            "Which release types a scheduled Process Wishlist run searches for. Tracks it leaves out stay on the wishlist, aren't searched and don't count as failed tries; a run you start yourself takes everything.",
        })}
        more={t('settings.common.libraryOrg.scheduledRetryMore', {
          defaultValue:
            'A Process Wishlist action can pick its own in Automations. My Watchlist rules uses the release types set in Watchlist settings.',
        })}
      >
        <Segmented
          id="wishlist-release-filter"
          label={t('settings.common.libraryOrg.scheduledRetrySegLabel', {
            defaultValue: 'Release types scheduled runs retry',
          })}
          value={releaseMode}
          options={[
            {
              value: 'all',
              label: t('settings.common.libraryOrg.releaseOptAll', { defaultValue: 'Everything' }),
            },
            {
              value: 'watchlist',
              label: t('settings.common.libraryOrg.releaseOptWatchlist', {
                defaultValue: 'My Watchlist rules',
              }),
            },
            {
              value: 'custom',
              label: t('settings.common.libraryOrg.releaseOptPick', { defaultValue: 'Pick' }),
            },
          ]}
          onChange={(value) => store.set('wishlist', 'auto_release_filter', value)}
        />
      </Row>
      {releaseMode === 'custom'
        ? RELEASE_RULES.map(({ key, label }) => (
            <Row key={key} sub label={label} htmlFor={`wishlist-rule-${key}`}>
              <Switch
                id={`wishlist-rule-${key}`}
                checked={rules[key] ?? RELEASE_RULE_DEFAULTS[key]}
                onChange={(event) =>
                  store.set('wishlist', 'auto_release_rules', {
                    ...rules,
                    [key]: event.target.checked,
                  })
                }
              />
            </Row>
          ))
        : null}
    </Card>
  );
}

// the release rules a scheduled wishlist run can follow (#2685), the same
// names and fresh-install values as the Watchlist's (core/watchlist_defaults)
const RELEASE_RULES: { key: string; get label(): string }[] = [
  {
    key: 'include_albums',
    get label() {
      return i18nT('settings.common.libraryOrg.releaseRuleAlbums', { defaultValue: 'Albums' });
    },
  },
  {
    key: 'include_eps',
    get label() {
      return i18nT('settings.common.libraryOrg.releaseRuleEps', { defaultValue: 'EPs' });
    },
  },
  {
    key: 'include_singles',
    get label() {
      return i18nT('settings.common.libraryOrg.releaseRuleSingles', { defaultValue: 'Singles' });
    },
  },
  {
    key: 'include_compilations',
    get label() {
      return i18nT('settings.common.libraryOrg.releaseRuleCompilations', {
        defaultValue: 'Compilations',
      });
    },
  },
  {
    key: 'include_live',
    get label() {
      return i18nT('settings.common.libraryOrg.releaseRuleLive', { defaultValue: 'Live albums' });
    },
  },
  {
    key: 'include_live_tracks',
    get label() {
      return i18nT('settings.common.libraryOrg.releaseRuleLiveTracks', {
        defaultValue: 'Live tracks on other releases',
      });
    },
  },
  {
    key: 'include_remixes',
    get label() {
      return i18nT('settings.common.libraryOrg.releaseRuleRemixes', { defaultValue: 'Remixes' });
    },
  },
  {
    key: 'include_acoustic',
    get label() {
      return i18nT('settings.common.libraryOrg.releaseRuleAcoustic', {
        defaultValue: 'Acoustic versions',
      });
    },
  },
  {
    key: 'include_instrumentals',
    get label() {
      return i18nT('settings.common.libraryOrg.releaseRuleInstrumentals', {
        defaultValue: 'Instrumentals',
      });
    },
  },
];
const RELEASE_RULE_DEFAULTS: Record<string, boolean> = {
  include_albums: true,
  include_eps: true,
  include_singles: true,
  include_compilations: false,
  include_live: false,
  include_live_tracks: false,
  include_remixes: false,
  include_acoustic: false,
  include_instrumentals: false,
};

// ── Import and files > Music: re-download what was deleted outside ──

export function RedownloadDeleted({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const library = (settings.library || {}) as Section;
  return (
    <Row
      label={t('settings.common.libraryOrg.redownloadDeletedLabel', {
        defaultValue: 'Re-download files deleted outside SoulSync',
      })}
      htmlFor="redownload-externally-deleted"
      help={t('settings.common.libraryOrg.redownloadDeletedHelp', {
        defaultValue:
          'A watched track whose file was deleted outside SoulSync goes back to the Wishlist (on by default, like Lidarr).',
      })}
      more={
        <>
          {t('settings.common.libraryOrg.redownloadDeletedMoreLead', {
            defaultValue: 'Found by a library scan. Off treats such a deletion like ',
          })}
          <em>
            {t('settings.common.libraryOrg.redownloadDeletedMoreCant', {
              defaultValue: "Don't download again",
            })}
          </em>
          {t('settings.common.libraryOrg.redownloadDeletedMoreRest', {
            defaultValue: ': the track is no longer watched instead.',
          })}
        </>
      }
    >
      <Switch
        id="redownload-externally-deleted"
        checked={library.redownload_externally_deleted !== false}
        onChange={(event) =>
          store.set('library', 'redownload_externally_deleted', event.target.checked)
        }
      />
    </Row>
  );
}

export function PodcastNaming({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const field = useTemplateField(store, 'podcast_path');
  const error = useTemplateError(store, 'podcast_path');
  return (
    <Card>
      <Row
        stack
        label={t('settings.common.libraryOrg.podcastPathLabel', {
          defaultValue: 'Podcast path template',
        })}
        htmlFor="template-podcast-path"
        error={error}
        help={t('settings.common.libraryOrg.podcastPathHelp', {
          defaultValue:
            'Season and episode folders collapse cleanly when the feed leaves them out.',
        })}
        more={
          <>
            {t('settings.common.libraryOrg.podcastPathMoreVars', {
              defaultValue: 'Variables: ',
            })}
            <code>$show</code>, <code>$author</code>, <code>$title</code>, <code>$season</code>{' '}
            (01), <code>$seasonnum</code> (1), <code>$episode</code> (01), <code>$episodenum</code>{' '}
            (1), <code>$year</code>, <code>$date</code> (YYYY-MM-DD), <code>$type</code>
            {t('settings.common.libraryOrg.podcastPathMoreDefault', {
              defaultValue: '. Default: ',
            })}
            <code>$show/Season $season/$title</code>
            {t('settings.common.libraryOrg.podcastPathMoreUse', { defaultValue: '. Use ' })}
            <code>{'${var}'}</code>
            {t('settings.common.libraryOrg.podcastPathMoreAfter', {
              defaultValue: ' to put text right after a variable.',
            })}
          </>
        }
      >
        <TemplateField
          id="template-podcast-path"
          placeholder="$show/Season $season/$title"
          value={field.value}
          onChange={field.onChange}
          invalid={!!error}
        />
      </Row>
    </Card>
  );
}

export function PodcastImport({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const podcasts = (settings.podcasts || {}) as Section;
  return (
    <Card>
      <Row
        field
        label={t('settings.common.libraryOrg.podcastFormatLabel', {
          defaultValue: 'Podcast media format',
        })}
        htmlFor="podcast-media-format"
        help={t('settings.common.libraryOrg.podcastFormatHelp', {
          defaultValue: 'Which formats your podcast folders keep.',
        })}
        more={
          <>
            <strong>
              {t('settings.common.libraryOrg.podcastFormatMoreAudioOnly', {
                defaultValue: 'Audio only',
              })}
            </strong>
            {t('settings.common.libraryOrg.podcastFormatMoreAudioRest', {
              defaultValue: ' keeps standard audio files with tags. ',
            })}
            <strong>
              {t('settings.common.libraryOrg.podcastFormatMoreVideoOnly', {
                defaultValue: 'Video only',
              })}
            </strong>
            {t('settings.common.libraryOrg.podcastFormatMoreVideoRest', {
              defaultValue:
                ' puts the audio in an MP4 with the episode artwork as a still frame and TV tags, so Plex, Jellyfin and Emby list them as TV shows with seasons, episode posters and resume. ',
            })}
            <strong>
              {t('settings.common.libraryOrg.podcastFormatMoreBoth', {
                defaultValue: 'Audio and video',
              })}
            </strong>
            {t('settings.common.libraryOrg.podcastFormatMoreBothRest', {
              defaultValue:
                ' keeps both side by side in the same folder with shared NFO sidecars, so a music library and a TV library can both index it.',
            })}
          </>
        }
      >
        <Select
          id="podcast-media-format"
          value={text(podcasts.media_format) || 'audio'}
          onChange={(event) => store.set('podcasts', 'media_format', event.target.value)}
          options={[
            {
              value: 'audio',
              label: t('settings.common.libraryOrg.podcastFormatOptAudio', {
                defaultValue: 'Audio only (MP3 / M4A), the default',
              }),
            },
            {
              value: 'video',
              label: t('settings.common.libraryOrg.podcastFormatOptVideo', {
                defaultValue: 'Video only (MP4 with artwork, for TV media servers)',
              }),
            },
            {
              value: 'both',
              label: t('settings.common.libraryOrg.podcastFormatOptBoth', {
                defaultValue: 'Audio and video, side by side',
              }),
            },
          ]}
        />
      </Row>
    </Card>
  );
}
