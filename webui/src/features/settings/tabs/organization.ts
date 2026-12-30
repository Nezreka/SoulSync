/**
 * Library > Organization rules (SETTINGS_PORT.md, step 8b): what the naming
 * fields show on load, the check that holds a save back
 * (validateFileOrganizationTemplates), the card summary and the path
 * preview's request.
 */

import { t as i18nT } from '@/i18n';

import type { SettingsPayload } from '../settings-store';

type Section = Record<string, unknown>;

/** what a field shows when the saved template is empty (loadSettingsData) */
export const TEMPLATE_DEFAULTS = {
  album_path: '$albumartist/$albumartist - $album/$track - $title',
  compilation_path: 'Compilations/$album/$track - $artist - $title',
  single_path: '$albumartist/$albumartist - $title/$title',
  playlist_path: '$playlist/$artist - $title',
  playlist_item: '',
  video_path: '$artist/$title-video',
  podcast_path: '$show/Season $season/$title',
  audiobook_path: '$author/$series/$seriespos - $title',
  sample_path: '$artist/$track - $chop',
} as const;

export type TemplateKey = keyof typeof TEMPLATE_DEFAULTS;

/** what Reset to Defaults writes (resetFileOrganizationTemplates). It wrote
 *  the old $artist single default, which the server and the next load both
 *  upgrade to this one, so it writes this one. The compilation template and
 *  playlist file naming are left as they are, as before. */
export const RESET_TEMPLATES = {
  album_path: '$albumartist/$albumartist - $album/$track - $title',
  single_path: '$albumartist/$albumartist - $title/$title',
  playlist_path: '$playlist/$artist - $title',
  video_path: '$artist/$title-video',
  podcast_path: '$show/Season $season/$title',
  audiobook_path: '$author/$series/$seriespos - $title',
  sample_path: '$artist/$track - $chop',
} as const;

const str = (value: unknown) =>
  typeof value === 'string' ? value : typeof value === 'number' ? String(value) : '';

/** the templates as the fields show them */
export function templatesOf(settings: SettingsPayload): Record<TemplateKey, string> {
  const saved = ((settings.file_organization || {}) as Section).templates as Section | undefined;
  const out = {} as Record<TemplateKey, string>;
  for (const key of Object.keys(TEMPLATE_DEFAULTS) as TemplateKey[]) {
    out[key] = str(saved?.[key]) || TEMPLATE_DEFAULTS[key];
  }
  // $albumartist honors the Collaborative Album Artist mode; the old $artist
  // default filed multi-artist singles under "A, B & C". A stored old default
  // upgrades server-side too (core/imports/paths.py)
  if (str(saved?.single_path) === '$artist/$artist - $title/$title') {
    out.single_path = TEMPLATE_DEFAULTS.single_path;
  }
  return out;
}

export const VALID_VARS = {
  album: [
    '$artist',
    '$albumartist',
    '$artistletter',
    '$albumartistletter',
    '$albumartistthe',
    '$albumartisttheletter',
    '$album',
    '$albumtype',
    '$atypes',
    '$title',
    '$track',
    '$disc',
    '$discnum',
    '$discalways',
    '$discnumalways',
    '$cdnum',
    '$media',
    '$year',
    '$date',
    '$quality',
    '$disambiguation',
    '$label',
    '$explicit',
    '$contentrating',
    '$contentratingfull',
    '$albumartistdisambiguation',
    '$albumartistcountry',
    '$albumartistgenre',
    '$albumartistinfo',
    '$albumartistcomposite',
    '$albumartistclash',
    '$artistdisambiguation',
    '$artistcountry',
    '$artistgenre',
    '$artistinfo',
    '$artistcomposite',
    '$artistclash',
  ],
  single: [
    '$artist',
    '$albumartist',
    '$artistletter',
    '$albumartistletter',
    '$albumartistthe',
    '$albumartisttheletter',
    '$album',
    '$albumtype',
    '$atypes',
    '$title',
    '$track',
    '$year',
    '$date',
    '$quality',
    '$explicit',
    '$contentrating',
    '$contentratingfull',
    '$albumartistdisambiguation',
    '$albumartistcountry',
    '$albumartistgenre',
    '$albumartistinfo',
    '$albumartistcomposite',
    '$albumartistclash',
    '$artistdisambiguation',
    '$artistcountry',
    '$artistgenre',
    '$artistinfo',
    '$artistcomposite',
    '$artistclash',
  ],
  playlist: ['$artist', '$artistletter', '$playlist', '$title', '$year', '$quality'],
  podcast: [
    '$show',
    '$podcast',
    '$author',
    '$artist',
    '$title',
    '$season',
    '$seasonnum',
    '$episode',
    '$episodenum',
    '$year',
    '$date',
    '$type',
  ],
  sample: ['$artist', '$track', '$album', '$chop', '$stem'],
} as const;

/** the template's name as the messages call it (Album, Single, ...) */
function templateName(name: keyof typeof VALID_VARS): string {
  switch (name) {
    case 'album':
      return i18nT('settings.common.organization.templateAlbum', { defaultValue: 'Album' });
    case 'single':
      return i18nT('settings.common.organization.templateSingle', { defaultValue: 'Single' });
    case 'playlist':
      return i18nT('settings.common.organization.templatePlaylist', { defaultValue: 'Playlist' });
    case 'podcast':
      return i18nT('settings.common.organization.templatePodcast', { defaultValue: 'Podcast' });
    case 'sample':
      return i18nT('settings.common.organization.templateSample', { defaultValue: 'Sample' });
  }
}

/** one template's problems, in validateFileOrganizationTemplates' words */
function check(
  name: keyof typeof VALID_VARS,
  value: string,
  { needsFolder }: { needsFolder: boolean },
): string[] {
  const errors: string[] = [];
  const path = value.trim();
  if (!path) return errors;
  const Name = templateName(name);
  if (path.endsWith('/'))
    errors.push(
      i18nT('settings.common.organization.checkEndSlash', {
        defaultValue: '{{name}} template cannot end with /',
        name: Name,
      }),
    );
  if (path.startsWith('/'))
    errors.push(
      i18nT('settings.common.organization.checkStartSlash', {
        defaultValue: '{{name}} template cannot start with /',
        name: Name,
      }),
    );
  if (needsFolder && !path.includes('/')) {
    errors.push(
      i18nT('settings.common.organization.checkNeedsFolder', {
        defaultValue: '{{name}} template must include at least one folder (use / separator)',
        name: Name,
      }),
    );
  }
  if (path.includes('//'))
    errors.push(
      i18nT('settings.common.organization.checkDoubleSlash', {
        defaultValue: '{{name}} template cannot have consecutive slashes //',
        name: Name,
      }),
    );
  const valid: readonly string[] = VALID_VARS[name];
  for (const v of path.match(/\$\{([a-zA-Z]+)\}|\$([a-zA-Z]+)/g) || []) {
    // ${var} is checked as $var; case is checked separately
    const normalized = v.startsWith('${') ? '$' + v.slice(2, -1) : v;
    const lower = normalized.toLowerCase();
    if (!valid.some((ok) => ok.toLowerCase() === lower)) {
      errors.push(
        i18nT('settings.common.organization.checkInvalidVar', {
          defaultValue: 'Invalid variable "{{var}}" in {{name}} template. Valid: {{valid}}',
          var: normalized,
          name: Name.toLowerCase(),
          valid: valid.join(', '),
        }),
      );
    } else if (normalized !== lower && valid.includes(lower)) {
      errors.push(
        i18nT('settings.common.organization.checkLowerVar', {
          defaultValue: 'Variable "{{var}}" should be lowercase: "{{lower}}"',
          var: normalized,
          lower,
        }),
      );
    }
  }
  return errors;
}

/** each template's problems, by its key: the field a problem is about is
 *  marked with it (settings-bic phase 4) */
export function templateFieldErrors(
  settings: SettingsPayload,
): Partial<Record<TemplateKey, string[]>> {
  const t = templatesOf(settings);
  const out: Partial<Record<TemplateKey, string[]>> = {};
  const add = (key: TemplateKey, errors: string[]) => {
    if (errors.length) out[key] = errors;
  };
  add('album_path', check('album', t.album_path, { needsFolder: true }));
  // a single may be a flat file ("$artist - $title")
  add('single_path', check('single', t.single_path, { needsFolder: false }));
  add('playlist_path', check('playlist', t.playlist_path, { needsFolder: true }));
  add('podcast_path', check('podcast', t.podcast_path, { needsFolder: false }));
  add('sample_path', check('sample', t.sample_path, { needsFolder: false }));
  return out;
}

/** every template's problems in one list (validateFileOrganizationTemplates) */
export function templateErrors(settings: SettingsPayload): string[] {
  return Object.values(templateFieldErrors(settings)).flat();
}

/** true while a template's new value waits to be saved: a template that
 *  would not work is held back there, unsaved, until it is fixed */
export function templateWaits(
  store: { getState: () => { pending: SettingsPayload } },
  key: TemplateKey,
): boolean {
  const pending = store.getState().pending.file_organization;
  return !!pending && (`templates.${key}` in pending || 'templates' in pending);
}

/** the Playlist File Naming rule saveSettings checked on its own: a file
 *  name, so no folder separator, and it must include $title. Empty is off */
export function playlistItemError(settings: SettingsPayload): string | null {
  const item = templatesOf(settings).playlist_item.trim();
  if (!item) return null;
  if (item.includes('/') || item.includes('\\'))
    return i18nT('settings.common.organization.playlistSeparator', {
      defaultValue:
        "Playlist File Naming can't contain a folder separator ( / or \\ ): it names the file, not a path.",
    });
  if (!item.includes('$title'))
    return i18nT('settings.common.organization.playlistNeedsTitle', {
      defaultValue: 'Playlist File Naming must include $title so every file has a name.',
    });
  return null;
}

/** LIBRARY_SUMMARIES['library-music-org'] */
export function musicOrgSummary(enabled: boolean, album: string): string {
  if (!enabled)
    return i18nT('settings.common.organization.summaryOff', { defaultValue: 'organizing off' });
  const tpl = album.trim();
  // the template is what is being decided here, but it is long: its shape
  return tpl
    ? tpl.split('/').slice(-2).join('/')
    : i18nT('settings.common.organization.summaryOn', { defaultValue: 'organizing on' });
}

/** the preview's fields, by the key the server answers under */
export const PREVIEW_FIELDS = [
  ['template-album-path', 'album_path'],
  ['template-compilation-path', 'compilation_path'],
  ['template-single-path', 'single_path'],
  ['template-playlist-item', 'playlist_item'],
  ['template-video-path', 'video_path'],
  ['template-sample-path', 'sample_path'],
  ['disc-label', 'disc_label'],
] as const;

/** a scenario row: the label resolves in the current language when it is read */
function scenario<T extends string>(value: T, label: () => string): [T, string] {
  const row = [value, ''] as [T, string];
  Object.defineProperty(row, 1, { get: label, enumerable: true });
  return row;
}

export const PREVIEW_SCENARIOS = [
  scenario('standard', () =>
    i18nT('settings.common.organization.scenarioStandard', { defaultValue: 'Standard' }),
  ),
  scenario('explicit', () =>
    i18nT('settings.common.organization.scenarioExplicit', { defaultValue: 'Explicit' }),
  ),
  scenario('multidisc', () =>
    i18nT('settings.common.organization.scenarioMultidisc', { defaultValue: 'Multi-disc' }),
  ),
  scenario('samename', () =>
    i18nT('settings.common.organization.scenarioSamename', {
      defaultValue: 'Shared artist name',
    }),
  ),
  scenario('symbols', () =>
    i18nT('settings.common.organization.scenarioSymbols', { defaultValue: 'Symbols' }),
  ),
];
export type Scenario = (typeof PREVIEW_SCENARIOS)[number][0];
export const SCENARIO_KEY = 'soulsync.pathPreviewScenario';

/** the scenario picked last time, standard when none or storage is blocked */
export function savedScenario(): Scenario {
  try {
    const saved = localStorage.getItem(SCENARIO_KEY);
    const hit = PREVIEW_SCENARIOS.find(([key]) => key === saved);
    if (hit) return hit[0];
  } catch {
    // storage blocked, standard it is
  }
  return 'standard';
}

/** what /api/settings/path-preview is asked (_fetchPathPreview): the
 *  templates as the fields show them */
export function previewBody(
  settings: SettingsPayload,
  scenario: Scenario,
  t: Record<TemplateKey, string> = templatesOf(settings),
) {
  const org = (settings.file_organization || {}) as Section;
  return {
    scenario,
    templates: {
      album_path: t.album_path,
      compilation_path: t.compilation_path,
      single_path: t.single_path,
      playlist_item: t.playlist_item,
      video_path: t.video_path,
      sample_path: t.sample_path,
    },
    settings: {
      auto_disambiguation: org.auto_disambiguation !== false,
      collab_artist_mode: str(org.collab_artist_mode) || 'first',
      artistletter_symbol_fallback: org.artistletter_symbol_fallback === true,
      unicode_substitution: org.unicode_substitution === true,
      colon_replacement: str(org.colon_replacement) || 'underscore',
      illegal_character_replacement: str(org.illegal_character_replacement) || 'underscore',
      disc_label: str(org.disc_label) || 'Disc',
    },
  };
}
