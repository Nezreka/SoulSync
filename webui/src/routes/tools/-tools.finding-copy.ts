/**
 * What a finding says, in the words of the person reading it.
 *
 * A finding is stored the way its job wrote it: a title like "Metadata
 * issues" or "Missing lyrics: Brown Eyed Girl", a description like "genre:
 * mismatch" or '"X" by Y has no .lrc — lyrics found on LRClib.', and a bag of
 * details. Rows built from those repeat the type on every line, quote the
 * title back at you and lean on file extensions and field keys.
 *
 * This turns one finding into the four things a row has to say, the same way
 * for every type:
 *
 *   title    what it is about: the track, the album, the file
 *   sub      whose it is: artist and album, or the folder
 *   problem  what is wrong, as one plain sentence
 *   fix      what the fix button will do, when that is known for certain
 *
 * A type with no entry here keeps its stored title and description, so a new
 * job's findings still read as their job wrote them. Nothing here is guessed:
 * a `fix` line is only written for a fix whose behaviour is fixed in the
 * backend, and it names the button by the verb the catalog serves.
 *
 * Pure, so every line of copy is pinned by tests.
 */

import { t as i18nT } from '@/i18n';

type Details = Record<string, unknown>;

export interface FindingCopy {
  title: string;
  sub: string;
  problem: string;
  fix: string;
}

export interface FindingLike {
  finding_type: string;
  title: string;
  description?: string | null;
  file_path?: string | null;
  details?: Details | null;
  /** an open re-tag finding: each tag it would change, old value and new */
  preview?: unknown;
}

const str = (value: unknown): string =>
  typeof value === 'string' ? value.trim() : typeof value === 'number' ? String(value) : '';

const first = (...values: unknown[]): string => {
  for (const value of values) {
    const text = str(value);
    if (text) return text;
  }
  return '';
};

const obj = (value: unknown): Details =>
  value && typeof value === 'object' && !Array.isArray(value) ? (value as Details) : {};

const arr = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

function baseName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() || '';
}

function parentName(path: string): string {
  const parts = path.split(/[\\/]/).filter(Boolean);
  return parts.length > 1 ? parts[parts.length - 2] : '';
}

/** "Genre", "Genre and Year", "Genre, Year and Cover". */
export function listWords(words: readonly string[]): string {
  if (words.length <= 1) return words[0] || '';
  return i18nT('tools.copy.listAnd', {
    defaultValue: '{{head}} and {{tail}}',
    head: words.slice(0, -1).join(', '),
    tail: words[words.length - 1],
  });
}

/** the words for a tag check, as the tag is called in a player */
export const TAG_CHECK_LABELS: Record<string, string> = {
  get title() {
    return i18nT('tools.copy.tagCheck.title', { defaultValue: 'Title' });
  },
  get artist() {
    return i18nT('tools.copy.tagCheck.artist', { defaultValue: 'Artist' });
  },
  get album() {
    return i18nT('tools.copy.tagCheck.album', { defaultValue: 'Album' });
  },
  get albumartist() {
    return i18nT('tools.copy.tagCheck.albumArtist', { defaultValue: 'Album artist' });
  },
  get track_number() {
    return i18nT('tools.copy.tagCheck.trackNumber', { defaultValue: 'Track number' });
  },
  get disc_number() {
    return i18nT('tools.copy.tagCheck.discNumber', { defaultValue: 'Disc number' });
  },
  get total_tracks() {
    return i18nT('tools.copy.tagCheck.totalTracks', { defaultValue: 'Track total' });
  },
  get total_discs() {
    return i18nT('tools.copy.tagCheck.totalDiscs', { defaultValue: 'Disc total' });
  },
  get year() {
    return i18nT('tools.copy.tagCheck.year', { defaultValue: 'Year' });
  },
  get genre() {
    return i18nT('tools.copy.tagCheck.genre', { defaultValue: 'Genre' });
  },
  get cover() {
    return i18nT('tools.copy.tagCheck.cover', { defaultValue: 'Cover' });
  },
  get artwork_database() {
    return i18nT('tools.copy.tagCheck.artworkDatabase', { defaultValue: 'Library cover' });
  },
  get artwork_sidecar() {
    return i18nT('tools.copy.tagCheck.artworkSidecar', { defaultValue: 'Folder cover' });
  },
  get edition() {
    return i18nT('tools.copy.tagCheck.edition', { defaultValue: 'Edition' });
  },
};

export function tagCheckLabel(key: string): string {
  return TAG_CHECK_LABELS[key] || key.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
}

/** one tag a re-tag changes: what the file holds and what replaces it */
export interface TagChange {
  key: string;
  label: string;
  before: string;
  after: string;
  /** a value a person set by hand is what gets written */
  manual?: boolean;
}

/** what one fix changed in one file, as the server keeps it on the finding */
export interface AppliedFile {
  path: string;
  /** not a file: what the library's album said (#3217) */
  library: boolean;
  fields: TagChange[];
  cover: 'added' | 'replaced' | null;
}

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function readTagChanges(value: unknown): TagChange[] {
  if (!Array.isArray(value)) return [];
  const rows: TagChange[] = [];
  for (const raw of value) {
    const row = record(raw);
    if (!row || typeof row.key !== 'string') continue;
    rows.push({
      key: row.key,
      label: typeof row.label === 'string' ? row.label : row.key,
      before: str(row.before),
      after: str(row.after),
      manual: row.manual === true,
    });
  }
  return rows;
}

/** `details.applied`: every file a fix wrote, and when */
export function readApplied(details: unknown): { at: string; files: AppliedFile[] } | null {
  const applied = record(record(details)?.applied);
  if (!applied || !Array.isArray(applied.changes)) return null;
  const files: AppliedFile[] = [];
  for (const raw of applied.changes) {
    const change = record(raw);
    if (!change) continue;
    const fields = readTagChanges(change.fields);
    const cover = change.cover === 'added' || change.cover === 'replaced' ? change.cover : null;
    if (!fields.length && !cover) continue;
    files.push({
      path: typeof change.path === 'string' ? change.path : '',
      library: record(change.library) !== null,
      fields,
      cover,
    });
  }
  return files.length ? { at: typeof applied.at === 'string' ? applied.at : '', files } : null;
}

/** `details.undone`: the note left when a fix was taken back */
export function readUndone(
  details: unknown,
): { at: string; kept: string[]; coverLeft: boolean } | null {
  const undone = record(record(details)?.undone);
  if (!undone) return null;
  return {
    at: typeof undone.at === 'string' ? undone.at : '',
    kept: Array.isArray(undone.kept) ? undone.kept.map(str).filter(Boolean) : [],
    coverLeft: undone.cover_left === true,
  };
}

const KEY_ALIASES: Record<string, string> = {
  album_artist: 'albumartist',
  cover_art: 'cover',
  cover_sidecar: 'artwork_sidecar',
};

/** the tag's name as a player shows it, whatever the writer calls it */
export function tagChangeLabel(change: Pick<TagChange, 'key' | 'label'>): string {
  const key = KEY_ALIASES[change.key] || change.key;
  // the tags a player shows share one vocabulary; anything else (a source
  // id, a file's location) comes with its own label
  return TAG_CHECK_LABELS[key] || change.label || tagCheckLabel(key);
}

export function tagChangeBefore(change: TagChange): string {
  if (change.key === 'cover_art')
    return change.before
      ? i18nT('tools.copy.before.coverEmbedded', { defaultValue: 'A cover is embedded' })
      : i18nT('tools.copy.before.noCoverEmbedded', { defaultValue: 'No cover embedded' });
  if (change.key === 'cover_sidecar')
    return i18nT('tools.copy.before.noCoverSidecar', {
      defaultValue: 'No cover.jpg in the folder',
    });
  return change.before;
}

export function tagChangeAfter(change: TagChange): string {
  if (change.key === 'cover_art')
    return i18nT('tools.copy.after.libraryCover', { defaultValue: "The library's cover" });
  if (change.key === 'cover_sidecar')
    return i18nT('tools.copy.after.sidecarSaved', {
      defaultValue: 'cover.jpg saved beside the tracks',
    });
  return change.after;
}

const PROVIDER_NAMES: Record<string, string> = {
  caa: 'Cover Art Archive',
  musicbrainz: 'MusicBrainz',
  discogs: 'Discogs',
  deezer: 'Deezer',
  spotify: 'Spotify',
  itunes: 'Apple Music',
  lastfm: 'Last.fm',
  qobuz: 'Qobuz',
  tidal: 'Tidal',
  audiodb: 'TheAudioDB',
};

const provider = (id: unknown): string => {
  const key = str(id).toLowerCase();
  return PROVIDER_NAMES[key] || str(id);
};

/** a source id as people know it: 'caa' is Cover Art Archive */
export const providerName = provider;

/** the stored title without the type it repeats: "Missing lyrics: X" -> "X" */
function withoutPrefix(title: string): string {
  const at = title.indexOf(': ');
  return at > 0 && at < 32 ? title.slice(at + 2).trim() : title;
}

interface Subject {
  track: string;
  artist: string;
  album: string;
  file: string;
  folder: string;
}

function subjectOf(finding: FindingLike, d: Details): Subject {
  const reference = obj(obj(d.validation).reference);
  const path = first(finding.file_path, d.file_path, d.original_path);
  return {
    track: first(
      d.track_title,
      d.title,
      d.expected_title,
      d.matched_title,
      d.file_title,
      reference.title,
    ),
    artist: first(
      d.artist,
      d.artist_name,
      d.expected_artist,
      reference.track_artist,
      reference.artist_name,
    ),
    album: first(d.album_title, d.album, reference.album_title),
    file: baseName(path),
    folder: first(d.folder) ? baseName(str(d.folder)) : parentName(path),
  };
}

const joinSub = (...parts: string[]): string => parts.filter(Boolean).join(' · ');

type Writer = (finding: FindingLike, d: Details, s: Subject, verb: string) => Partial<FindingCopy>;

/**
 * what the button on a bad file does. with a track behind the file it opens
 * the source picker; a file the library does not know can only be deleted,
 * and the row's button says so ("Delete File"). any other verb is left
 * unexplained rather than guessed at.
 */
const redownload = (verb: string) =>
  /or remove/i.test(verb)
    ? // dead files (#2505): the click asks which, and nothing is on disk to delete
      i18nT('tools.copy.redownload.orRemove', {
        defaultValue:
          '{{verb}} asks whether to get a fresh copy or take the track out of your library.',
        verb,
      })
    : /delete/i.test(verb)
      ? i18nT('tools.copy.redownload.delete', {
          defaultValue: '{{verb}} removes this file. It asks first.',
          verb,
        })
      : /download|upgrade/i.test(verb)
        ? i18nT('tools.copy.redownload.download', {
            defaultValue: '{{verb}} lets you pick where to get a fresh copy from.',
            verb,
          })
        : '';

const WRITERS: Record<string, Writer> = {
  library_retag: (finding, d, s, verb) => {
    const checks = obj(obj(d.validation).checks);
    const wrong: string[] = [];
    const missing: string[] = [];
    for (const [key, value] of Object.entries(checks)) {
      if (value === 'mismatch') wrong.push(tagCheckLabel(key));
      else if (value === 'missing') missing.push(tagCheckLabel(key));
    }
    const lower = (words: string[]) =>
      words.map((word, index) => (index === 0 ? word : word.toLowerCase()));
    const sentences = [];
    if (wrong.length) {
      sentences.push(
        i18nT('tools.copy.retag.wrong', {
          count: wrong.length,
          words: listWords(lower(wrong)),
          defaultValue_one: '{{words}} in the file does not match the library.',
          defaultValue_other: '{{words}} in the file do not match the library.',
        }),
      );
    }
    if (missing.length) {
      sentences.push(
        i18nT('tools.copy.retag.missing', {
          count: missing.length,
          words: listWords(lower(missing)),
          defaultValue_one: '{{words}} is missing from the file.',
          defaultValue_other: '{{words}} are missing from the file.',
        }),
      );
    }
    if (!s.track || !sentences.length) return {};
    // with the values to hand, the row says the change itself: "Year 2024 to
    // 2025" beats "year does not match" when there are few enough to read
    const changes = readTagChanges(finding.preview);
    const short = (value: string) => (value.length > 36 ? `${value.slice(0, 35)}…` : value);
    const spelled =
      changes.length > 0 && changes.length <= 3
        ? changes
            .map((change) => {
              const label = tagChangeLabel(change);
              if (change.key === 'cover_art' || change.key === 'cover_sidecar') {
                return i18nT('tools.copy.retag.changeCover', {
                  defaultValue: '{{label}}: {{after}}',
                  label,
                  after: tagChangeAfter(change).toLowerCase(),
                });
              }
              return change.before
                ? i18nT('tools.copy.retag.changeArrow', {
                    defaultValue: '{{label}}: {{before}} → {{after}}',
                    label,
                    before: short(change.before),
                    after: short(change.after),
                  })
                : i18nT('tools.copy.retag.changeFromEmpty', {
                    defaultValue: '{{label}}: empty → {{after}}',
                    label,
                    after: short(change.after),
                  });
            })
            .join('  ·  ')
        : '';
    return {
      title: s.track,
      sub: joinSub(s.artist, s.album),
      problem: spelled || sentences.join(' '),
      // #2476: what the fix writes, from the rows it will write when the
      // finding has them, so the sentence and the table agree
      fix: i18nT('tools.copy.retag.fix', {
        defaultValue:
          "{{verb}} writes the library's {{words}} into the file. Nothing else in it changes.",
        verb,
        words: listWords(
          changes.length
            ? [...new Set(changes.map((change) => tagChangeLabel(change).toLowerCase()))]
            : [...wrong, ...missing].map((word) => word.toLowerCase()),
        ),
      }),
    };
  },

  missing_lyrics: (finding, d, s, verb) => {
    const desc = finding.description || '';
    const isWhisper =
      d.source === 'whisper' ||
      (!/found on lrclib/i.test(desc) && /whisper can generate/i.test(desc));
    return {
      title: s.track || withoutPrefix(finding.title),
      sub: joinSub(s.artist, s.album),
      problem: isWhisper
        ? i18nT('tools.copy.lyrics.problemWhisper', {
            defaultValue: 'No lyrics saved for this track. Whisper can transcribe them locally.',
          })
        : /found on lrclib/i.test(desc)
          ? i18nT('tools.copy.lyrics.problemLrclib', {
              defaultValue: 'No lyrics saved for this track. LRClib has them.',
            })
          : i18nT('tools.copy.lyrics.problem', {
              defaultValue: 'No lyrics saved for this track.',
            }),
      fix: isWhisper
        ? i18nT('tools.copy.lyrics.fixWhisper', {
            defaultValue:
              '{{verb}} transcribes the audio with Whisper and saves the synced lyrics beside the track and inside its tags.',
            verb,
          })
        : i18nT('tools.copy.lyrics.fix', {
            defaultValue: '{{verb}} saves the lyrics beside the track and inside its tags.',
            verb,
          }),
    };
  },

  missing_cover_art: (finding, d, s, verb) => {
    const places = [
      d.db_missing === true
        ? i18nT('tools.copy.cover.placeLibrary', { defaultValue: 'the library' })
        : '',
      d.embed_missing === true
        ? i18nT('tools.copy.cover.placeFiles', { defaultValue: 'the audio files' })
        : '',
      d.sidecar_missing === true
        ? i18nT('tools.copy.cover.placeFolder', { defaultValue: 'the album folder' })
        : '',
    ].filter(Boolean);
    const source = provider(d.artwork_source);
    // #2169: say who has a cover to give, the library's own first. #2202:
    // a saved cover that no longer loads is said so, not offered
    const broken = d.library_cover_broken === true;
    const fromLibrary = d.db_missing === false;
    const found = !fromLibrary && Boolean(d.found_artwork_url);
    const sourceLabel = source || i18nT('tools.copy.cover.aSource', { defaultValue: 'A source' });
    const has = `${
      broken
        ? i18nT('tools.copy.cover.broken', {
            defaultValue: " The library's saved cover no longer loads.",
          })
        : ''
    }${
      fromLibrary
        ? i18nT('tools.copy.cover.fromLibrary', {
            defaultValue: ' The library has a cover to copy.',
          })
        : found
          ? i18nT('tools.copy.cover.found', {
              defaultValue: ' {{source}} has one.',
              source: sourceLabel,
            })
          : d.sidecar_from_embedded === true
            ? i18nT('tools.copy.cover.sidecarFromEmbedded', {
                defaultValue: ' The audio files have one to copy.',
              })
            : d.artwork_source === 'folder'
              ? i18nT('tools.copy.cover.folderSource', {
                  defaultValue: ' The album folder has one to copy.',
                })
              : ''
    }`;
    // #2202: the cover is picked on the finding, so the line names no
    // source: it said "from the cover inside the audio files" over files
    // with no cover
    const fix = i18nT('tools.copy.cover.fix', {
      defaultValue: '{{verb}} puts the cover picked below in each place without one.',
      verb,
    });
    return {
      title: s.album || withoutPrefix(finding.title),
      sub: s.artist,
      problem: `${
        places.length
          ? i18nT('tools.copy.cover.problemPlaces', {
              defaultValue: 'No cover in {{places}}.',
              places: listWords(places),
            })
          : i18nT('tools.copy.cover.problemMissing', {
              defaultValue: 'This album is missing artwork.',
            })
      }${has}`,
      fix: i18nT('tools.copy.cover.fixKeep', {
        defaultValue: '{{fix}} A cover you already have is kept.',
        fix,
      }),
    };
  },

  canonical_version: (finding, d, s, verb) => {
    const best = obj(arr(d.candidates)[0]);
    const score = Number(best.score);
    const owned = Number(d.file_track_count);
    const listed = Number(best.track_count);
    const percent = Math.round(score * 100);
    let fit = '';
    if (Number.isFinite(score) && score > 0) {
      fit =
        owned > 0 && listed > 0
          ? i18nT('tools.copy.canonical.closestOwned', {
              count: owned,
              source: provider(best.source),
              percent,
              listed,
              defaultValue_one:
                ' The closest is a {{source}} release at {{percent}}% (you have {{count}} track, it lists {{listed}}).',
              defaultValue_other:
                ' The closest is a {{source}} release at {{percent}}% (you have {{count}} tracks, it lists {{listed}}).',
            })
          : i18nT('tools.copy.canonical.closest', {
              defaultValue: ' The closest is a {{source}} release at {{percent}}%.',
              source: provider(best.source),
              percent,
            });
    }
    return {
      title: s.album || withoutPrefix(finding.title),
      sub: s.artist,
      problem: i18nT('tools.copy.canonical.problem', {
        defaultValue: 'Several editions match this album and none is chosen.{{fit}}',
        fit,
      }),
      fix: i18nT('tools.copy.canonical.fix', {
        defaultValue: '{{verb}} records that edition as the one you have. No file is touched.',
        verb,
      }),
    };
  },

  orphan_file: (finding, d, s, verb) => {
    const format = str(d.format).toUpperCase();
    const bitrate = Number(d.bitrate);
    const quality = [format, bitrate > 0 ? `${bitrate} kbps` : ''].filter(Boolean).join(' ');
    return {
      title: s.file || withoutPrefix(finding.title),
      sub: s.folder,
      problem: quality
        ? i18nT('tools.copy.orphan.problemWithQuality', {
            defaultValue: 'This audio file is on disk but not in your library. It is {{quality}}.',
            quality,
          })
        : i18nT('tools.copy.orphan.problem', {
            defaultValue: 'This audio file is on disk but not in your library.',
          }),
      fix: i18nT('tools.copy.orphan.fix', {
        defaultValue:
          '{{verb}} asks whether to send it to staging to be imported, add it where it is from its own tags, or delete it.',
        verb,
      }),
    };
  },

  dead_file: (finding, d, s, verb) => {
    const looked = str(arr(d.looked_at)[0]);
    const twin = obj(d.live_twin);
    const live = str(twin.path);
    const where = looked
      ? i18nT('tools.copy.dead.where', {
          defaultValue: ' SoulSync looked for it at {{path}}.',
          path: looked,
        })
      : '';
    if (live) {
      return {
        title: s.track || withoutPrefix(finding.title),
        sub: joinSub(s.artist, s.album),
        problem: i18nT('tools.copy.dead.problemLive', {
          defaultValue:
            "The library's record of this track points at a file that is gone, but the song is on disk at {{path}}.{{where}}",
          path: live,
          where,
        }),
        fix:
          twin.kind === 'same_track'
            ? i18nT('tools.copy.dead.fixSameTrack', {
                defaultValue:
                  "Use the file that's there drops the old record; the track keeps the file it has.",
              })
            : i18nT('tools.copy.dead.fixMerge', {
                defaultValue:
                  "Use the file that's there makes the two records one song on that file, keeping plays, ratings and playlists.",
              }),
      };
    }
    return {
      title: s.track || withoutPrefix(finding.title),
      sub: joinSub(s.artist, s.album),
      problem: i18nT('tools.copy.dead.problem', {
        defaultValue: 'The library lists this track, but its file is gone.{{where}}',
        where,
      }),
      fix: [
        redownload(verb),
        i18nT('tools.copy.dead.removeNote', {
          defaultValue: 'Remove takes the track out of your library and downloads nothing.',
        }),
      ]
        .filter(Boolean)
        .join(' '),
    };
  },

  library_unreachable: (finding, d, _s, verb) => {
    const outage = obj(d.outage);
    const count = Number(outage.unreachable) || 0;
    const checked = Number(outage.checked) || 0;
    return {
      title: count
        ? i18nT('tools.copy.unreachable.title', {
            count,
            formatted: count.toLocaleString(),
            checked: checked.toLocaleString(),
            defaultValue: "{{formatted}} of {{checked}} files can't be reached",
          })
        : withoutPrefix(finding.title),
      sub: str(outage.example_path),
      problem: i18nT('tools.copy.unreachable.problem', {
        defaultValue:
          'This many files missing at once is usually a disconnected drive or a path mapping, so nothing was marked missing.',
      }),
      fix: i18nT('tools.copy.unreachable.fix', {
        defaultValue:
          'If you deleted them yourself, {{verb}} marks them missing and lists each one under Dead Files.',
        verb,
      }),
    };
  },

  untagged_download: (finding, d, s, verb) => {
    const missing = arr(d.missing).map(str).filter(Boolean);
    return {
      title: s.track || s.file || withoutPrefix(finding.title),
      sub: joinSub(s.artist, s.album),
      problem: missing.length
        ? i18nT('tools.copy.untagged.problem', {
            defaultValue: 'This download has no {{tags}} tag.',
            tags: listWords(missing),
          })
        : i18nT('tools.copy.untagged.problemGeneric', {
            defaultValue: 'This download arrived with tags missing.',
          }),
      fix: i18nT('tools.copy.untagged.fix', {
        defaultValue: '{{verb}} fills them in from what SoulSync knows about the track.',
        verb,
      }),
    };
  },

  native_duplicate_tracks: (finding, _d, s, verb) => ({
    title: s.track || withoutPrefix(finding.title),
    sub: joinSub(s.artist, s.album),
    problem: i18nT('tools.copy.dupTracks.problem', {
      defaultValue: 'More than one file holds this recording.',
    }),
    fix: i18nT('tools.copy.dupTracks.fix', {
      defaultValue:
        '{{verb}} keeps the best copy and moves the others to quarantine, where they can be restored.',
      verb,
    }),
  }),

  native_duplicate_releases: (finding, d, s, verb) => ({
    title: s.album || withoutPrefix(finding.title),
    sub: s.artist,
    problem: i18nT('tools.copy.dupReleases.problem', {
      defaultValue: 'Two entries in your library look like the same release.',
    }),
    // #2146: a blocked pair can't be merged, so don't promise it
    fix:
      d.merge_eligible === true
        ? i18nT('tools.copy.dupReleases.fix', {
            defaultValue: '{{verb}} joins them under one release. Every file and edition is kept.',
            verb,
          })
        : i18nT('tools.copy.dupReleases.fixBlocked', {
            defaultValue: "These can't be merged yet. The reason is below.",
          }),
  }),

  duplicate_tracks: (finding, _d, s) => ({
    title: s.track || withoutPrefix(finding.title),
    sub: joinSub(s.artist, s.album),
    problem: i18nT('tools.copy.dupLegacy.problem', {
      defaultValue:
        'More than one copy of this song was found before the library upgrade. Run the Duplicate Detector to review them with today’s checks.',
    }),
  }),

  fake_lossless: (finding, d, s, verb) => {
    const cutoff = Number(d.cutoff_khz ?? d.detected_cutoff_khz ?? d.cutoff);
    const format =
      str(d.format).toUpperCase() ||
      i18nT('tools.copy.fakeLossless.losslessFile', { defaultValue: 'lossless file' });
    // #2482: what the check measured: music up to one point and nothing from
    // another up, in every part of the song it could read
    const musicTo = Number(d.music_to_khz);
    const silentFrom = Number(d.silent_from_khz);
    const measured =
      Number.isFinite(musicTo) && Number.isFinite(silentFrom) && silentFrom > 0
        ? i18nT('tools.copy.fakeLossless.measured', {
            defaultValue:
              ': it has music up to {{musicTo}} kHz and nothing above {{silentFrom}} kHz, where an MP3 or AAC encoder cuts off.',
            musicTo,
            silentFrom,
          })
        : null;
    const detail =
      measured ??
      (Number.isFinite(cutoff) && cutoff > 0
        ? i18nT('tools.copy.fakeLossless.cutoff', {
            defaultValue: ': its audio stops at {{cutoff}} kHz.',
            cutoff,
          })
        : i18nT('tools.copy.fakeLossless.guess', {
            defaultValue: ', going by where its audio stops.',
          }));
    return {
      title: s.track || s.file || withoutPrefix(finding.title),
      sub: joinSub(s.artist, s.album),
      problem: i18nT('tools.copy.fakeLossless.problem', {
        defaultValue: 'This {{format}} looks like it was made from a lossy file{{detail}}',
        format,
        detail,
      }),
      fix: redownload(verb),
    };
  },

  corrupt_audio: (finding, _d, s, verb) => ({
    title: s.track || s.file || withoutPrefix(finding.title),
    sub: joinSub(s.artist, s.album),
    problem: i18nT('tools.copy.corrupt.problem', {
      defaultValue: 'This file does not play through. It is cut off or damaged.',
    }),
    fix: redownload(verb),
  }),

  short_preview_track: (finding, d, s, verb) => {
    const has = d.file_duration_s != null && d.expected_duration_s != null;
    return {
      title: s.track || withoutPrefix(finding.title),
      sub: joinSub(s.artist, s.album),
      problem: has
        ? i18nT('tools.copy.preview.problemTimed', {
            defaultValue:
              'This file is {{actual}} seconds long. The real track runs {{expected}} seconds, so this is a preview clip.',
            actual: str(d.file_duration_s),
            expected: str(d.expected_duration_s),
          })
        : i18nT('tools.copy.preview.problem', {
            defaultValue: 'This file is a short preview clip, not the full track.',
          }),
      fix: redownload(verb),
    };
  },

  quality_upgrade: (finding, d, s, verb) => {
    const quality = first(d.current_quality, d.current_format);
    return {
      title: s.track || withoutPrefix(finding.title),
      sub: joinSub(s.artist, s.album),
      problem: quality
        ? i18nT('tools.copy.quality.problemWith', {
            defaultValue: 'This track is below your quality profile: it is {{quality}}.',
            quality,
          })
        : i18nT('tools.copy.quality.problem', {
            defaultValue: 'This track is below your quality profile.',
          }),
      fix: redownload(verb),
    };
  },

  acoustid_mismatch: (finding, d, s) => {
    const heard = [str(d.acoustid_title), str(d.acoustid_artist)].filter(Boolean);
    return {
      title: s.track || withoutPrefix(finding.title),
      sub: joinSub(s.artist, s.album),
      problem: heard.length
        ? heard[1]
          ? i18nT('tools.copy.acoustid.problemWithArtist', {
              defaultValue:
                'The audio itself matches “{{title}}” by {{artist}}, not what the file is tagged as.',
              title: heard[0],
              artist: heard[1],
            })
          : i18nT('tools.copy.acoustid.problemTitle', {
              defaultValue: 'The audio itself matches “{{title}}”, not what the file is tagged as.',
              title: heard[0],
            })
        : i18nT('tools.copy.acoustid.problemGeneric', {
            defaultValue: 'The audio does not match what the file is tagged as.',
          }),
    };
  },

  acoustid_no_match: (finding, _d, s) => ({
    title: s.track || withoutPrefix(finding.title),
    sub: joinSub(s.artist, s.album),
    problem: i18nT('tools.copy.acoustidNoMatch.problem', {
      defaultValue: 'No fingerprint match was found for this audio, so it could not be confirmed.',
    }),
  }),

  track_number_mismatch: (finding, d, s, verb) => {
    const has = d.correct_track_num !== undefined && d.correct_track_num !== null;
    const heal = Boolean(d.heal);
    const file = d.file_track_num !== undefined && d.file_track_num !== null;
    return {
      title: first(d.file_title, d.matched_title) || s.track || withoutPrefix(finding.title),
      sub: joinSub(s.artist, s.album),
      problem: !has
        ? i18nT('tools.copy.trackNum.problemNoExpected', {
            defaultValue: 'The track number does not match the release.',
          })
        : heal
          ? i18nT('tools.copy.trackNum.problemHeal', {
              defaultValue:
                'The library has it as track {{current}}. The release lists it as track {{correct}}.',
              current: str(d.current_track_num),
              correct: str(d.correct_track_num),
            })
          : i18nT('tools.copy.trackNum.problemTagged', {
              defaultValue:
                'Tagged as track {{file}}. The library and the release list it as track {{correct}}.',
              file: file ? str(d.file_track_num) : '?',
              correct: str(d.correct_track_num),
            }),
      fix:
        (heal
          ? i18nT('tools.copy.trackNum.fixHeal', {
              defaultValue:
                "{{verb}} corrects the library's number and writes it into the file's tags.",
              verb,
            })
          : i18nT('tools.copy.trackNum.fix', {
              defaultValue: "{{verb}} writes the library's number into the file's tags.",
              verb,
            })) +
        (d.reorganize_files === false
          ? ''
          : i18nT('tools.copy.trackNum.reorganizeNote', {
              defaultValue: ' The file name follows your folder template.',
            })),
    };
  },

  comma_artist_split: (finding, d, _s, verb) => {
    const parts = arr(d.split_artists).map(str).filter(Boolean);
    const count = Number(d.track_count);
    // names alone proposed it: no provider credits these artists on its tracks
    const unconfirmed = Boolean(d.needs_confirmation);
    const howMany = parts.length || i18nT('tools.copy.comma.several', { defaultValue: 'several' });
    const names = listWords(parts);
    return {
      title: first(d.combined_name) || withoutPrefix(finding.title),
      sub:
        count > 0
          ? i18nT('tools.copy.comma.sub', {
              count,
              defaultValue_one: '{{count}} track',
              defaultValue_other: '{{count}} tracks',
            })
          : '',
      problem: unconfirmed
        ? i18nT('tools.copy.comma.problemUnconfirmed', {
            count: parts.length,
            artists: howMany,
            defaultValue: 'This may be {{artists}} artists in one name. No provider confirms it.',
          })
        : i18nT('tools.copy.comma.problem', {
            count: parts.length,
            artists: howMany,
            defaultValue: 'This artist is really {{artists}} artists in one name.',
          }),
      // the split happens in the library; Re-tag and Reorganize bring the files along
      fix: parts.length
        ? unconfirmed
          ? i18nT('tools.copy.comma.fixUnconfirmed', {
              defaultValue: 'Check it first. {{verb}} splits it into {{names}} in your library.',
              verb,
              names,
            })
          : i18nT('tools.copy.comma.fix', {
              defaultValue: '{{verb}} splits it into {{names}} in your library.',
              verb,
              names,
            })
        : '',
    };
  },

  album_genre_differs: (finding, d, s, verb) => ({
    title: s.album || withoutPrefix(finding.title),
    sub: s.artist || '',
    problem: i18nT('tools.copy.albumGenre.problem', {
      defaultValue: 'The Library and the files of this album do not say the same genre.',
    }),
    fix: i18nT('tools.copy.albumGenre.fix', {
      defaultValue: '{{verb}} writes {{genres}} into both.',
      verb,
      genres: listWords(arr(d.new_genres).map(str).filter(Boolean)),
    }),
  }),

  genre_cleanup: (finding, d, s, verb) => {
    const removed = arr(d.removed_genres).map(str).filter(Boolean);
    const kept = arr(d.kept_genres).map(str).filter(Boolean);
    return {
      title: s.album || s.artist || withoutPrefix(finding.title),
      sub: s.album ? s.artist : '',
      problem: removed.length
        ? i18nT('tools.copy.genre.problem', {
            count: removed.length,
            genres: listWords(removed),
            defaultValue_one: '{{genres}} is not on your genre list.',
            defaultValue_other: '{{genres}} are not on your genre list.',
          })
        : i18nT('tools.copy.genre.problemGeneric', {
            defaultValue: 'Some of these genres are not on your genre list.',
          }),
      fix: kept.length
        ? i18nT('tools.copy.genre.fixKept', {
            defaultValue: '{{verb}} keeps {{kept}} and removes the rest.',
            verb,
            kept: listWords(kept),
          })
        : i18nT('tools.copy.genre.fix', {
            defaultValue: '{{verb}} removes them.',
            verb,
          }),
    };
  },

  missing_replaygain: (finding, _d, s, verb) => ({
    title: s.track || withoutPrefix(finding.title),
    sub: joinSub(s.artist, s.album),
    problem: i18nT('tools.copy.replaygain.problem', {
      defaultValue:
        'This track has no loudness tag, so it may play louder or quieter than the rest.',
    }),
    fix: i18nT('tools.copy.replaygain.fix', {
      defaultValue: '{{verb}} measures the track and writes the tag.',
      verb,
    }),
  }),

  zero_length_mp4: (finding, _d, s, verb) => ({
    title: s.track || s.file || withoutPrefix(finding.title),
    sub: joinSub(s.artist, s.album),
    problem: i18nT('tools.copy.zeroLength.problem', {
      defaultValue: 'This file shows 0:00 and cannot be skipped through.',
    }),
    fix: i18nT('tools.copy.zeroLength.fix', {
      defaultValue: '{{verb}} repairs the file in place. Nothing is downloaded again.',
      verb,
    }),
  }),

  empty_folder: (finding, d, _s, verb) => {
    const path = first(d.folder_path, finding.file_path);
    const junk = arr(d.junk_files).length;
    return {
      title: baseName(path) || withoutPrefix(finding.title),
      sub: parentName(path),
      problem: junk
        ? i18nT('tools.copy.emptyFolder.problemJunk', {
            count: junk,
            defaultValue_one: 'This folder holds no music, only {{count}} leftover file.',
            defaultValue_other: 'This folder holds no music, only {{count}} leftover files.',
          })
        : i18nT('tools.copy.emptyFolder.problem', {
            defaultValue: 'This folder is empty.',
          }),
      fix: i18nT('tools.copy.emptyFolder.fix', {
        defaultValue: '{{verb}} removes the folder.',
        verb,
      }),
    };
  },

  path_mismatch: (finding, _d, s, verb) => ({
    title: s.track || s.file || withoutPrefix(finding.title),
    sub: joinSub(s.artist, s.album),
    problem: i18nT('tools.copy.path.problem', {
      defaultValue: 'This file is not where your folder template says it belongs.',
    }),
    fix: i18nT('tools.copy.path.fix', {
      defaultValue: '{{verb}} moves it to the expected place.',
      verb,
    }),
  }),

  suspect_album_tag: (finding, d, s, verb) => {
    const reasons = arr(d.reasons).map(str).filter(Boolean);
    return {
      title: s.track || s.album || withoutPrefix(finding.title),
      sub: joinSub(s.artist, s.album),
      problem: reasons.length
        ? i18nT('tools.copy.suspectAlbum.problemReasons', {
            defaultValue: 'This is probably filed under the wrong album. {{reasons}}.',
            reasons: reasons.join('. '),
          })
        : i18nT('tools.copy.suspectAlbum.problem', {
            defaultValue: 'This is probably filed under the wrong album.',
          }),
      fix: i18nT('tools.copy.suspectAlbum.fix', {
        defaultValue: '{{verb}} lets you pick the right release.',
        verb,
      }),
    };
  },

  incomplete_album: (finding, d, s) => {
    const have = Number(d.actual_tracks ?? d.owned_tracks);
    const want = Number(d.expected_tracks ?? d.total_tracks);
    return {
      title: s.album || withoutPrefix(finding.title),
      sub: s.artist,
      problem:
        have >= 0 && want > 0
          ? i18nT('tools.copy.incomplete.problem', {
              count: have,
              have,
              want,
              defaultValue: 'You have {{have}} of {{want}} tracks.',
            })
          : i18nT('tools.copy.incomplete.problemGeneric', {
              defaultValue: 'Some tracks of this album are missing.',
            }),
    };
  },
};

/**
 * The title, second line, problem and fix sentence of one finding.
 *
 * `verb` is the fix button's label from the served catalog ("Apply Tags"). A
 * finding with no fix gets no `fix` line.
 */
export function describeFinding(finding: FindingLike, verb?: string | null): FindingCopy {
  const d = obj(finding.details);
  const subject = subjectOf(finding, d);
  const stored: FindingCopy = {
    title: finding.title,
    sub: joinSub(subject.artist, subject.album),
    problem: finding.description || '',
    fix: '',
  };
  const writer = WRITERS[finding.finding_type];
  if (!writer) return stored;
  const written = writer(
    finding,
    d,
    subject,
    verb || i18nT('tools.copy.defaultVerb', { defaultValue: 'The fix' }),
  );
  const copy = {
    title: written.title || stored.title,
    sub: written.sub ?? stored.sub,
    problem: written.problem || stored.problem,
    fix: verb ? written.fix || '' : '',
  };
  // a second line that only repeats the title says nothing
  if (copy.sub === copy.title) copy.sub = '';
  return copy;
}
