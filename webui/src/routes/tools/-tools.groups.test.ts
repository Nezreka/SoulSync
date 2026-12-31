/**
 * The inbox arithmetic.
 *
 * These are the numbers a user reads as a verdict on their library, so the
 * assertions are literal values rather than expressions recomputed from the
 * source — a formula that drifts must break a test, not follow it.
 */

import { describe, expect, it } from 'vitest';

import type { FindingGroup, FindingTypeInfo } from './-tools.groups';

import {
  contributionSegments,
  FINDING_TYPE_BLURBS,
  findingTypeBlurb,
  findingsTrend,
  groupCountForStatus,
  groupWeight,
  healthBand,
  healthBandLabel,
  isAutoFixType,
  isSafeType,
  jobFilterOptions,
  libraryHealth,
  fixAllSafePlan,
  safeFixablePending,
  severityRank,
  severityWeight,
  sortInboxGroups,
  sparklinePoints,
  visibleGroups,
} from './-tools.groups';
import parity from './fix-kinds-parity.json';

const group = (over: Partial<FindingGroup> = {}): FindingGroup => ({
  finding_type: 'orphan_file',
  pending: 0,
  resolved: 0,
  dismissed: 0,
  total: 0,
  severity_max: 'info',
  last_seen: null,
  job_ids: [],
  ...over,
});

const info = (over: Partial<FindingTypeInfo> = {}): FindingTypeInfo => ({
  type: 'orphan_file',
  label: 'Orphan Files',
  verb: 'Review & Move',
  fixable: true,
  destructive: false,
  job_ids: [],
  ...over,
});

describe('severity', () => {
  it('ranks error above warning above info', () => {
    expect(severityRank('error')).toBe(0);
    expect(severityRank('warning')).toBe(1);
    expect(severityRank('info')).toBe(2);
  });

  it('treats an unknown severity as the quietest, never the loudest', () => {
    // An unrecognised value jumping the queue ahead of real errors would be
    // the worst possible failure mode for a triage list.
    expect(severityRank('catastrophic')).toBe(2);
    expect(severityRank(null)).toBe(2);
    expect(severityWeight('catastrophic')).toBe(0.02);
  });

  it('weights one error like fifty info rows', () => {
    expect(severityWeight('error')).toBe(1);
    expect(severityWeight('warning')).toBe(0.25);
    expect(severityWeight('info')).toBe(0.02);
  });

  it('costs a group at its worst pending severity', () => {
    expect(groupWeight(group({ pending: 4, severity_max: 'warning' }))).toBe(1);
    expect(groupWeight(group({ pending: 10, severity_max: 'error' }))).toBe(10);
    // A negative count is a server bug, not a bonus to the score.
    expect(groupWeight(group({ pending: -5, severity_max: 'error' }))).toBe(0);
  });
});

describe('libraryHealth', () => {
  it('scores an empty finding list 100', () => {
    expect(libraryHealth([], 12000)).toEqual({
      score: 100,
      band: 'healthy',
      weighted: 0,
      pending: 0,
    });
  });

  it('normalises per 1,000 tracks', () => {
    const groups = [group({ pending: 200, severity_max: 'warning' })]; // weight 50
    // 50 per 1,000 tracks in a 1,000-track library: half the library's worth
    // of trouble.
    expect(libraryHealth(groups, 1000).score).toBe(50);
    // The same 200 findings in 10,000 tracks cost a tenth as much.
    expect(libraryHealth(groups, 10000).score).toBe(95);
  });

  it('floors at zero rather than going negative', () => {
    expect(libraryHealth([group({ pending: 9000, severity_max: 'error' })], 1000).score).toBe(0);
  });

  it('treats an unknown library size as 1,000 tracks — pessimistic, not fake-perfect', () => {
    const groups = [group({ pending: 40, severity_max: 'warning' })]; // weight 10
    expect(libraryHealth(groups, null).score).toBe(90);
    expect(libraryHealth(groups, 0).score).toBe(90);
    // A tiny library must not be scored MORE leniently than the fallback.
    expect(libraryHealth(groups, 200).score).toBe(90);
  });

  it('bands at 90 and 70', () => {
    expect(healthBand(100)).toBe('healthy');
    expect(healthBand(90)).toBe('healthy');
    expect(healthBand(89)).toBe('attention');
    expect(healthBand(70)).toBe('attention');
    expect(healthBand(69)).toBe('unhealthy');
    expect(healthBandLabel('attention')).toBe('needs attention');
  });

  it('counts pending across every group', () => {
    const health = libraryHealth(
      [group({ pending: 3, severity_max: 'error' }), group({ pending: 7 })],
      1000,
    );
    expect(health.pending).toBe(10);
    expect(health.weighted).toBeCloseTo(3.14, 5);
  });
});

describe('contributionSegments', () => {
  const label = (type: string) => type.toUpperCase();

  it('sizes segments by WEIGHT, so a few errors are not buried under many info rows', () => {
    const segments = contributionSegments(
      [
        group({ finding_type: 'corrupt_audio', pending: 3, severity_max: 'error' }), // 3.0
        group({ finding_type: 'missing_cover_art', pending: 400 }), // 8.0
      ],
      label,
    );
    expect(segments.map((s) => s.findingType)).toEqual(['missing_cover_art', 'corrupt_audio']);
    // 3 broken files are more than a quarter of the bar next to 400 missing
    // covers. By raw count they would be 0.7% of it.
    expect(segments[1].percent).toBeCloseTo((3 / 11) * 100, 5);
    expect(segments[0].label).toBe('MISSING_COVER_ART');
  });

  it('drops groups with nothing pending, and returns nothing at all when the total is zero', () => {
    expect(
      contributionSegments([group({ pending: 0, resolved: 40 })], label).map((s) => s.findingType),
    ).toEqual([]);
    expect(contributionSegments([], label)).toEqual([]);
  });
});

describe('sortInboxGroups', () => {
  const destructive = (type: string) => type === 'orphan_file' || type === 'corrupt_audio';

  it('sorts worst first, destructive last within a band, then biggest', () => {
    const sorted = sortInboxGroups(
      [
        group({ finding_type: 'missing_cover_art', pending: 400 }),
        group({ finding_type: 'orphan_file', pending: 90, severity_max: 'warning' }),
        group({ finding_type: 'metadata_gap', pending: 2, severity_max: 'warning' }),
        group({ finding_type: 'corrupt_audio', pending: 1, severity_max: 'error' }),
      ],
      destructive,
    );
    expect(sorted.map((g) => g.finding_type)).toEqual([
      'corrupt_audio',
      'metadata_gap',
      'orphan_file',
      'missing_cover_art',
    ]);
  });

  it('breaks a full tie on the type name, so the order never shuffles between loads', () => {
    const sorted = sortInboxGroups(
      [
        group({ finding_type: 'zeta', pending: 5, severity_max: 'warning' }),
        group({ finding_type: 'alpha', pending: 5, severity_max: 'warning' }),
      ],
      () => false,
    );
    expect(sorted.map((g) => g.finding_type)).toEqual(['alpha', 'zeta']);
  });

  it('does not mutate the array it was given', () => {
    const groups = [group({ finding_type: 'b' }), group({ finding_type: 'a' })];
    sortInboxGroups(groups, () => false);
    expect(groups.map((g) => g.finding_type)).toEqual(['b', 'a']);
  });
});

describe('visibleGroups', () => {
  const groups = [
    group({ finding_type: 'orphan_file', pending: 3, total: 3, job_ids: ['orphan_file_detector'] }),
    group({
      finding_type: 'dead_file',
      pending: 0,
      dismissed: 4,
      total: 4,
      severity_max: 'warning',
      job_ids: ['dead_file_cleaner'],
    }),
  ];

  it('drops a group with nothing in the selected status', () => {
    expect(visibleGroups(groups, { status: 'pending' }).map((g) => g.finding_type)).toEqual([
      'orphan_file',
    ]);
    expect(visibleGroups(groups, { status: 'dismissed' }).map((g) => g.finding_type)).toEqual([
      'dead_file',
    ]);
  });

  it('filters by the job that raised it', () => {
    expect(
      visibleGroups(groups, { status: '', jobId: 'dead_file_cleaner' }).map((g) => g.finding_type),
    ).toEqual(['dead_file']);
  });

  it('filters by severity', () => {
    expect(
      visibleGroups(groups, { status: '', severity: 'warning' }).map((g) => g.finding_type),
    ).toEqual(['dead_file']);
  });

  // review 5 R5-L-3: the payload's per-status severity counts, not the worst
  // pending row, decide what a severity filter shows
  it('finds resolved errors and pending warnings under an error', () => {
    const real = [
      group({
        finding_type: 'corrupt_audio',
        resolved: 5,
        total: 5,
        severities: { resolved: { error: 5 } },
      }),
      group({
        finding_type: 'metadata_gap',
        pending: 301,
        total: 301,
        severity_max: 'error',
        severities: { pending: { warning: 300, error: 1 } },
      }),
    ];
    const types = (f: { status?: string; severity?: string }) =>
      visibleGroups(real, f).map((g) => g.finding_type);
    expect(types({ status: 'resolved', severity: 'error' })).toEqual(['corrupt_audio']);
    expect(types({ status: 'resolved', severity: 'info' })).toEqual([]);
    expect(types({ status: 'pending', severity: 'warning' })).toEqual(['metadata_gap']);
    expect(types({ status: '', severity: 'error' })).toEqual(['corrupt_audio', 'metadata_gap']);
    expect(groupCountForStatus(real[1], 'pending', 'warning')).toBe(300);
    expect(groupCountForStatus(real[1], '', 'error')).toBe(1);
  });

  it('an empty status means every status, using the total', () => {
    expect(visibleGroups(groups, {}).map((g) => g.finding_type)).toEqual([
      'orphan_file',
      'dead_file',
    ]);
  });
});

describe('groupCountForStatus', () => {
  it('reads the count the segmented control is showing', () => {
    const g = group({ pending: 1, resolved: 2, dismissed: 3, total: 6 });
    expect(groupCountForStatus(g, 'pending')).toBe(1);
    expect(groupCountForStatus(g, 'resolved')).toBe(2);
    expect(groupCountForStatus(g, 'dismissed')).toBe(3);
    expect(groupCountForStatus(g, '')).toBe(6);
  });
});

describe('fixAllSafePlan', () => {
  const catalog = new Map([
    ['library_retag', info({ type: 'library_retag', label: 'Library Re-tag', verb: 'Apply Tags' })],
    [
      'missing_lyrics',
      info({ type: 'missing_lyrics', label: 'Missing Lyrics', verb: 'Apply Lyrics' }),
    ],
    ['orphan_file', info({ type: 'orphan_file', label: 'Orphan Files', destructive: true })],
    ['quality_upgrade', info({ type: 'quality_upgrade', label: 'Upgrades', acquires: true })],
    ['album_needs_enrichment', info({ type: 'album_needs_enrichment', fixable: false })],
  ]);
  const lookup = (type: string) => catalog.get(type);
  const mixed = [
    group({ finding_type: 'missing_lyrics', pending: 48 }),
    group({ finding_type: 'library_retag', pending: 83177 }),
    group({ finding_type: 'orphan_file', pending: 37 }),
    group({ finding_type: 'quality_upgrade', pending: 9 }),
    group({ finding_type: 'album_needs_enrichment', pending: 4 }),
  ];

  it('names every kind it will fix, biggest first, with the count and the fix', () => {
    const plan = fixAllSafePlan(mixed, lookup);
    expect(plan.total).toBe(83225);
    expect(plan.confirmText).toBe('Fix 83,225');
    expect(plan.message).toContain('default fix to 83,225 findings:');
    expect(plan.message).toContain(
      '83,177  Library Re-tag (Apply Tags)\n48  Missing Lyrics (Apply Lyrics)',
    );
  });

  it('leaves out what the run leaves alone', () => {
    const { message } = fixAllSafePlan(mixed, lookup);
    // touches files, starts downloads, has no fix
    expect(message).not.toContain('Orphan Files');
    expect(message).not.toContain('Upgrades');
    expect(message).not.toContain('enrichment');
  });

  it('says what a tag fix writes into the file, only when there is one', () => {
    expect(fixAllSafePlan(mixed, lookup).message).toContain(
      "Library Re-tag writes into each file's tags",
    );
    const lyricsOnly = fixAllSafePlan(
      [group({ finding_type: 'missing_lyrics', pending: 1 })],
      lookup,
    );
    expect(lyricsOnly.message).not.toContain('Re-tag');
    expect(lyricsOnly.message).toContain('default fix to 1 finding:');
  });

  it('sums the long tail past six types', () => {
    const many = Array.from({ length: 8 }, (_, index) => `safe_${index}`);
    const names = new Map(many.map((type) => [type, info({ type, label: type })]));
    const plan = fixAllSafePlan(
      many.map((type, index) => group({ finding_type: type, pending: 10 - index })),
      (type) => names.get(type),
    );
    expect(plan.message).toContain('safe_5');
    expect(plan.message).not.toContain('safe_6');
    // 4 + 3 left over
    expect(plan.message).toContain('7  in 2 more types');
    expect(plan.total).toBe(52);
  });

  it('counts what the run takes, and says what stays for you (#3085)', () => {
    const groups = [
      group({ finding_type: 'library_retag', pending: 347, needs_you: 306 }),
      group({ finding_type: 'missing_lyrics', pending: 7 }),
    ];
    const plan = fixAllSafePlan(groups, lookup);
    expect(plan.total).toBe(48);
    expect(safeFixablePending(groups, lookup)).toBe(48);
    expect(plan.confirmText).toBe('Fix 48');
    expect(plan.message).toContain('41  Library Re-tag (Apply Tags)\n7  Missing Lyrics');
    expect(plan.message).toContain('306 more stay open for you to decide');
    expect(fixAllSafePlan([groups[1]], lookup).message).not.toContain('stay open');
  });

  it("a type with nothing for a run isn't named (#3085)", () => {
    const plan = fixAllSafePlan(
      [
        group({ finding_type: 'library_retag', pending: 5, needs_you: 5 }),
        group({ finding_type: 'missing_lyrics', pending: 1 }),
      ],
      lookup,
    );
    expect(plan.message).not.toContain('Library Re-tag');
    expect(plan.message).toContain('5 more stay open');
  });

  it('speaks for the video side in its own terms', () => {
    const plan = fixAllSafePlan(
      [group({ finding_type: 'missing_lyrics', pending: 2 })],
      lookup,
      true,
    );
    expect(plan.message).toContain('Nothing on disk is touched and nothing is downloaded.');
  });
});

describe('safeFixablePending', () => {
  const catalog = new Map([
    ['missing_cover_art', info({ type: 'missing_cover_art', destructive: false })],
    ['orphan_file', info({ type: 'orphan_file', destructive: true })],
    [
      'album_needs_enrichment',
      info({ type: 'album_needs_enrichment', fixable: false, destructive: false }),
    ],
  ]);
  const lookup = (type: string) => catalog.get(type);

  it('counts only what a safe run would actually touch', () => {
    const total = safeFixablePending(
      [
        group({ finding_type: 'missing_cover_art', pending: 10 }),
        group({ finding_type: 'orphan_file', pending: 20 }),
        // Unfixable: counting it is how a button comes to report
        // "Fixed 0 of 1,204".
        group({ finding_type: 'album_needs_enrichment', pending: 5 }),
        // Unknown to the catalog — no evidence it is safe.
        group({ finding_type: 'brand_new_type', pending: 99 }),
      ],
      lookup,
    );
    expect(total).toBe(10);
  });
});

describe('the blurbs', () => {
  /**
   * Every finding type the worker can emit, transcribed from
   * `FINDING_TYPE_META` in core/repair_worker.py. A pytest asserts the two
   * lists agree; this asserts each one reads like a sentence.
   */
  const SLUGS = [
    'dead_file',
    'orphan_file',
    'track_number_mismatch',
    'missing_cover_art',
    'missing_lyrics',
    'missing_replaygain',
    'replaygain_retag',
    'untagged_download',
    'empty_folder',
    'expired_download',
    'metadata_gap',
    'duplicate_tracks',
    'single_album_redundant',
    'mbid_mismatch',
    'album_mbid_mismatch',
    'album_tag_inconsistency',
    'incomplete_album',
    'path_mismatch',
    'missing_lossy_copy',
    'unwanted_content',
    'unknown_artist',
    'acoustid_mismatch',
    'quality_upgrade',
    'quality_upgrade_review',
    'quality_format_not_targeted',
    'quality_unknown',
    'missing_discography_track',
    'library_retag',
    'short_preview_track',
    'corrupt_audio',
    'canonical_version',
    'genre_cleanup',
    'comma_artist_split',
    'fake_lossless',
    'album_needs_enrichment',
    'album_release_year_mismatch',
    'provider_id_mismatch',
    'wrong_recording',
    'changed_release_facts',
    'mass_metadata_change',
    'misfiled_song_repair',
  ];

  it('covers every finding type', () => {
    const missing = SLUGS.filter((slug) => !FINDING_TYPE_BLURBS[slug]);
    expect(missing).toEqual([]);
  });

  it('keeps each one to a single scannable line', () => {
    const tooLong = Object.entries(FINDING_TYPE_BLURBS).filter(([, text]) => text.length > 70);
    expect(tooLong).toEqual([]);
  });

  it('writes them as sentences, not slugs', () => {
    for (const [slug, text] of Object.entries(FINDING_TYPE_BLURBS)) {
      expect(text, slug).toMatch(/[.!]$/);
      expect(text, slug).not.toContain('_');
    }
  });

  it('says nothing rather than echoing the slug for a type it has never heard of', () => {
    expect(findingTypeBlurb('some_future_type')).toBe('');
  });
});

describe('the trend line', () => {
  it('reverses the newest-first history into oldest-first points', () => {
    const runs = [{ findings_created: 3 }, { findings_created: 9 }, { findings_created: 1 }];
    expect(findingsTrend(runs)).toEqual([1, 9, 3]);
  });

  it('keeps zero-finding runs as points — a flat line is the shape of a quiet library', () => {
    expect(findingsTrend([{ findings_created: 0 }, { findings_created: 4 }])).toEqual([4, 0]);
    expect(findingsTrend([{}])).toEqual([0]);
  });

  it('takes only the most recent N', () => {
    const runs = Array.from({ length: 40 }, (_, index) => ({ findings_created: index }));
    expect(findingsTrend(runs, 5)).toEqual([4, 3, 2, 1, 0]);
  });

  it('draws a flat series at mid-height instead of dividing by a zero range', () => {
    expect(sparklinePoints([5, 5, 5], 100, 20)).toBe('0.0,10.0 50.0,10.0 100.0,10.0');
    expect(sparklinePoints([7], 100, 20)).toBe('0,10 100,10');
    expect(sparklinePoints([], 100, 20)).toBe('');
  });

  it('puts the highest value at the top of the box', () => {
    // SVG y grows downward, so the max must land at y=0.
    expect(sparklinePoints([0, 10], 100, 20)).toBe('0.0,20.0 100.0,0.0');
  });
});

describe('jobFilterOptions (#2113)', () => {
  const job = (job_id: string, display_name: string) =>
    ({ job_id, display_name, enabled: true, is_running: false, interval_hours: 24 }) as never;
  const jobs = [
    job('track_number_repair', 'Track Number Repair'),
    job('album_tag_consistency', 'Album Tag Consistency'),
    job('quality_profile_audit', 'Quality Profile Audit'),
    job('lyrics', 'Lyrics Filler'),
  ];
  const types: FindingTypeInfo[] = [
    {
      type: 'album_tag_inconsistency',
      label: 'Album Tag Drift',
      verb: null,
      fixable: false,
      destructive: false,
    },
    {
      type: 'track_number_mismatch',
      label: 'Track Number Mismatch',
      verb: null,
      fixable: false,
      destructive: false,
    },
  ];
  const groups = [
    group({
      finding_type: 'album_tag_inconsistency',
      pending: 3,
      total: 3,
      job_ids: ['album_tag_consistency'],
    }),
    group({
      finding_type: 'track_number_mismatch',
      dismissed: 2,
      total: 2,
      job_ids: ['track_number_repair'],
    }),
    group({
      finding_type: 'quality_upgrade',
      pending: 1,
      total: 1,
      job_ids: ['quality_profile_audit'],
    }),
    group({
      finding_type: 'quality_unknown',
      pending: 1,
      total: 1,
      job_ids: ['quality_profile_audit'],
    }),
  ];

  it('names a job after the finding it raises, A to Z, and hides empty ones', () => {
    expect(jobFilterOptions(jobs, groups, types, 'pending')).toEqual([
      { value: 'album_tag_consistency', label: 'Album Tag Drift' },
      { value: 'quality_profile_audit', label: 'Quality Profile Audit' },
    ]);
    expect(jobFilterOptions(jobs, groups, types, '').map((o) => o.label)).toEqual([
      'Album Tag Drift',
      'Quality Profile Audit',
      'Track Number Mismatch',
    ]);
  });

  it('keeps the picked job even with nothing under this status', () => {
    const labels = jobFilterOptions(jobs, groups, types, 'pending', 'track_number_repair');
    expect(labels.map((o) => o.value)).toContain('track_number_repair');
  });

  it('shows every job by its own name before the groups load', () => {
    expect(jobFilterOptions(jobs, [], types, 'pending').map((o) => o.label)).toEqual([
      'Album Tag Consistency',
      'Lyrics Filler',
      'Quality Profile Audit',
      'Track Number Repair',
    ]);
  });
});

// #2789: safe means one thing on both sides. the rows come from
// core/repair_fix_kinds.py (tests/repair/test_fix_kinds_2789.py checks them)
describe('fix kinds parity', () => {
  const rows = parity.rows as unknown as Array<FindingTypeInfo & { side: string; safe: boolean }>;

  it('has every music type the server classifies', () => {
    expect(rows.filter((row) => row.side === 'music').length).toBeGreaterThan(40);
  });

  it.each(rows.map((row) => [row.side, row.type, row] as const))(
    "isSafeType's own rule agrees with the server for %s %s",
    (_side, _type, row) => {
      // with no verdict sent, the page's fallback rule must say the same
      const { safe, ...flags } = row;
      expect(isSafeType({ ...flags, label: row.type, verb: 'Fix' })).toBe(safe);
      // and the verdict wins when it is sent
      expect(isSafeType({ ...row, label: row.type, verb: 'Fix' })).toBe(safe);
    },
  );
});

describe('isAutoFixType', () => {
  it('follows the switch when the server sends one, else safe', () => {
    expect(isAutoFixType(info({ acquires: true, auto_fix: true }))).toBe(true);
    expect(isAutoFixType(info({ writes_tags: true, safe: true, auto_fix: false }))).toBe(false);
    expect(isAutoFixType(info({ moves_files: true }))).toBe(false);
    expect(isAutoFixType(info({}))).toBe(true);
    expect(isAutoFixType(info({ fixable: false, auto_fix: true }))).toBe(false);
    expect(isAutoFixType(undefined)).toBe(false);
  });
});

describe('fixAllSafePlan with types switched on (#2789)', () => {
  const catalog = new Map([
    ['missing_lyrics', info({ type: 'missing_lyrics', label: 'Missing Lyrics', safe: true })],
    [
      'quality_below_cutoff',
      info({
        type: 'quality_below_cutoff',
        label: 'Below Cutoff',
        acquires: true,
        safe: false,
        auto_fix: true,
      }),
    ],
    [
      'path_mismatch',
      info({ type: 'path_mismatch', label: 'Path Mismatch', moves_files: true, safe: false }),
    ],
    [
      'artist_merge_doubt',
      info({ type: 'artist_merge_doubt', label: 'Merge Doubt', needs_decision: true }),
    ],
  ]);
  const lookup = (type: string) => catalog.get(type);
  const groups = [
    group({ finding_type: 'missing_lyrics', pending: 4 }),
    group({ finding_type: 'quality_below_cutoff', pending: 3 }),
    group({ finding_type: 'path_mismatch', pending: 2 }),
    group({ finding_type: 'artist_merge_doubt', pending: 1 }),
  ];

  it('takes what fixes itself and names the risky ones outright', () => {
    const plan = fixAllSafePlan(groups, lookup);
    expect(plan.total).toBe(7);
    expect(plan.chosen).toEqual(['Below Cutoff']);
    expect(plan.message).toContain(
      'You set Below Cutoff to fix automatically, so this also starts downloads for it.',
    );
    expect(plan.message).not.toContain('Path Mismatch');
    expect(plan.message).not.toContain('Merge Doubt');
    expect(safeFixablePending(groups, lookup)).toBe(7);
  });

  it('says safe when only safe types are in it', () => {
    const plan = fixAllSafePlan([groups[0]], lookup);
    expect(plan.chosen).toEqual([]);
    expect(plan.message).toContain('nothing is downloaded');
  });
});
