/**
 * Bring in an existing collection's metadata (#2776-#2781): a Batocera /
 * EmulationStation / ES-DE gamelist collection or a RomM server, previewed
 * and reconciled against the games SoulSync owns before anything is
 * written. Plus the source priority, the gaps count, media used in place
 * and bulk protection of curated fields.
 */

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';

import {
  Button,
  Checkbox,
  FormField,
  OptionCard,
  OptionCardGroup,
  Select,
  Switch,
  TextArea,
  TextInput,
} from '@/components/form/form';
import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, EmptyState, Notice, Skeleton } from '@/components/primitives';
import { stampText } from '@/lib/server-time';

import { fetchGamesDashboard } from '../-games.api';
import styles from './metadata-page.module.css';
import {
  applyMetaPreview,
  cancelMetaJob,
  discoverGamelists,
  FIELD_LABELS,
  fetchMetaJob,
  fetchMetaOverview,
  fetchMetaRows,
  fetchRommPlatforms,
  fieldText,
  IMPORT_FIELDS,
  lockGameFields,
  MEDIA_KINDS,
  type MetaApplyResult,
  type MetaJob,
  type MetaLayout,
  type MetaMediaMode,
  type MetaMode,
  type MetaPreviewBody,
  type MetaPreviewRow,
  type MetaPreviewSummary,
  type MetaPriorityGroup,
  type MetaRemap,
  type MetaRowStatus,
  type MetaSource,
  saveMediaRemaps,
  saveMetaPriority,
  saveRommConfig,
  SOURCE_LABELS,
  startFillGaps,
  startMetaPreview,
  testRomm,
  verifyMedia,
} from './metadata.api';

type SourceChoice = 'batocera' | 'esde' | 'romm';

const STATUS_LABELS: Record<MetaRowStatus, string> = {
  matched: 'Matched',
  duplicate: 'Duplicates',
  ambiguous: 'Need review',
  not_in_library: 'Not in library',
  missing_path: 'Missing files',
  inaccessible: 'Unreachable',
  unsupported_system: 'Unsupported',
  folder_entry: 'Folders',
};

const STATUS_HELP: Record<MetaRowStatus, string> = {
  matched: 'A verified game you own: its metadata can be brought in.',
  duplicate: 'A second record for a game that already matched (a disc of a playlist, a copy).',
  ambiguous: 'The file belongs to more than one game. Nothing is written for these.',
  not_in_library:
    'The file is there but isn’t a verified game in your library. Index the collection first; a record never adds a game.',
  missing_path: 'The record points at a file that isn’t there.',
  inaccessible: 'The folder can’t be read: a mount that’s offline or a path that needs mapping.',
  unsupported_system: 'A console SoulSync doesn’t catalog.',
  folder_entry:
    'A folder’s own entry (like “Hacks”): it describes a folder, not a game, so nothing is written.',
};

const MODE_CARDS: Array<{ mode: MetaMode; title: string; description: string }> = [
  {
    mode: 'fill_gaps',
    title: 'Reuse and fill gaps',
    description: 'Bring in what’s there, then ask online sources only for what’s still missing.',
  },
  {
    mode: 'import_only',
    title: 'Import only',
    description: 'Bring in what’s there. No online requests.',
  },
  {
    mode: 'scrape',
    title: 'Scrape from scratch',
    description: 'Skip the import and scrape the matched games online. Locked fields stay.',
  },
  {
    mode: 'defer',
    title: 'Decide later',
    description: 'Save this setup and change nothing for now.',
  },
];

const ACTION_LABEL: Record<string, string> = {
  fill: 'fills',
  replace: 'replaces',
  same: 'same',
  keep_locked: 'locked',
  keep_curated: 'hand edited',
  keep_better: 'kept',
  add: 'adds',
  unresolved: 'not found',
};

function useJob(jobId: string | null) {
  return useQuery({
    queryKey: ['games', 'metadata', 'job', jobId],
    queryFn: () => fetchMetaJob(jobId as string),
    enabled: Boolean(jobId),
    refetchInterval: (q) => (q.state.data?.status === 'running' ? 1000 : false),
  });
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : 'Something went wrong.';
}

function isPreview(result: MetaJob['result']): result is MetaPreviewSummary & MetaApplyResult {
  return Boolean(result && 'counts' in result);
}

export function GamesMetadataPage() {
  const queryClient = useQueryClient();
  const overview = useQuery({
    queryKey: ['games', 'metadata', 'overview'],
    queryFn: fetchMetaOverview,
  });
  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const systems = dashboard.data?.systems ?? [];

  const [choice, setChoice] = useState<SourceChoice>('batocera');
  const [root, setRoot] = useState('');
  const [gamelistRoot, setGamelistRoot] = useState('');
  const [mediaRoot, setMediaRoot] = useState('');
  const [extraRoots, setExtraRoots] = useState('');
  const [remaps, setRemaps] = useState<MetaRemap[]>([]);
  const [platformPicks, setPlatformPicks] = useState<Record<number, string | null>>({});
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [applyId, setApplyId] = useState<string | null>(null);
  const [fillId, setFillId] = useState<string | null>(null);

  // the saved ones once: taking the last one away put them all back
  const remapsSeeded = useRef(false);
  useEffect(() => {
    if (!overview.data || remapsSeeded.current) return;
    remapsSeeded.current = true;
    if (overview.data.remaps.length > 0) {
      setRemaps((now) => (now.length ? now : overview.data.remaps));
    }
  }, [overview.data]);

  const source: MetaSource = choice === 'romm' ? 'romm' : 'gamelist';
  const body = (): MetaPreviewBody => {
    const cleanRemaps = remaps.filter((r) => r.from.trim() && r.to.trim());
    const media = extraRoots
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean);
    if (source === 'romm') {
      return {
        source,
        remaps: cleanRemaps,
        media_roots: media,
        platforms: Object.entries(platformPicks).map(([id, system]) => ({
          id: Number(id),
          system,
        })),
      };
    }
    return {
      source,
      layout: choice as MetaLayout,
      root: root.trim(),
      gamelist_root: choice === 'esde' ? gamelistRoot.trim() : undefined,
      media_root: choice === 'esde' ? mediaRoot.trim() : undefined,
      media_roots: media,
      remaps: cleanRemaps,
    };
  };

  const discover = useMutation({ mutationFn: () => discoverGamelists(body()) });
  const preview = useMutation({
    mutationFn: async () => {
      if (remaps.length || overview.data?.remaps.length)
        await saveMediaRemaps(remaps.filter((r) => r.from.trim() && r.to.trim()));
      return startMetaPreview(body());
    },
    onSuccess: (job) => {
      setPreviewId(job.job_id);
      setApplyId(null);
    },
    onError: (err) => window.showToast?.(errorText(err), 'error'),
  });
  const previewJob = useJob(previewId);
  const applyJob = useJob(applyId);
  const fillJob = useJob(fillId);

  useEffect(() => {
    if (applyJob.data?.status === 'done' || fillJob.data?.status === 'done') {
      void queryClient.invalidateQueries({ queryKey: ['games', 'metadata', 'overview'] });
    }
  }, [applyJob.data?.status, fillJob.data?.status, queryClient]);

  const summary =
    previewJob.data?.status === 'done' && isPreview(previewJob.data.result)
      ? previewJob.data.result
      : null;

  return (
    <PageFrame>
      <PageHeader
        title="Bring in existing metadata"
        subtitle="Reuse what Batocera, EmulationStation, ES-DE or RomM already scraped for your collection"
      />
      <div className={styles.page}>
        <Notice tone="info">
          Optional, and only for a collection another frontend already scraped. A new collection
          needs none of this: SoulSync scrapes new games as usual. Nothing here writes to your
          collection, adds games, or counts as a verified copy: only files SoulSync has checked
          against the DATs are games in your library, so index the collection first.
        </Notice>

        {overview.error ? (
          <Notice tone="danger">
            Couldn’t load the metadata settings: {errorText(overview.error)}
          </Notice>
        ) : null}

        {overview.data?.deferred ? (
          <Notice tone="neutral">
            A {overview.data.deferred.source === 'romm' ? 'RomM' : 'gamelist'} migration was saved
            for later on {stampText(overview.data.deferred.saved_at)}. Run the preview again to pick
            it up.
          </Notice>
        ) : null}

        <div className={styles.layout}>
          <div className={styles.main}>
            <section className={styles.panel} aria-labelledby="meta-source">
              <h2 id="meta-source" className={styles.panelTitle}>
                1. Where the metadata is
              </h2>
              <OptionCardGroup className={styles.cards}>
                <OptionCard
                  selected={choice === 'batocera'}
                  onClick={() => setChoice('batocera')}
                  title="Batocera / EmulationStation"
                  description="gamelist.xml in each console folder, media beside it."
                />
                <OptionCard
                  selected={choice === 'esde'}
                  onClick={() => setChoice('esde')}
                  title="ES-DE"
                  description="Gamelists and downloaded media in their own folders."
                />
                <OptionCard
                  selected={choice === 'romm'}
                  onClick={() => setChoice('romm')}
                  title="RomM"
                  description="Read from a RomM server over its API. Nothing is written to it."
                />
              </OptionCardGroup>

              {choice === 'romm' ? (
                <RommSetup
                  systems={systems}
                  picks={platformPicks}
                  onPicks={setPlatformPicks}
                  saved={overview.data?.romm}
                  onSaved={() =>
                    void queryClient.invalidateQueries({
                      queryKey: ['games', 'metadata', 'overview'],
                    })
                  }
                />
              ) : (
                <div className={styles.formGrid}>
                  <FormField
                    label={choice === 'esde' ? 'ROM folder' : 'Collection folder'}
                    helperText={
                      choice === 'esde'
                        ? 'The folder holding a folder per console (ES-DE’s ROMDirectory), as SoulSync sees it.'
                        : 'The share holding roms/<console>/gamelist.xml, as SoulSync sees it (read only is fine).'
                    }
                  >
                    <TextInput
                      value={root}
                      onChange={(e) => setRoot(e.target.value)}
                      placeholder="/mnt/batocera"
                    />
                  </FormField>
                  {choice === 'esde' ? (
                    <>
                      <FormField label="Gamelists folder" helperText="ES-DE/gamelists">
                        <TextInput
                          value={gamelistRoot}
                          onChange={(e) => setGamelistRoot(e.target.value)}
                          placeholder="/mnt/es-de/gamelists"
                        />
                      </FormField>
                      <FormField
                        label="Downloaded media folder"
                        helperText="ES-DE/downloaded_media: matched to each game by file name"
                      >
                        <TextInput
                          value={mediaRoot}
                          onChange={(e) => setMediaRoot(e.target.value)}
                          placeholder="/mnt/es-de/downloaded_media"
                        />
                      </FormField>
                    </>
                  ) : null}
                </div>
              )}

              <details className={styles.more}>
                <summary>Paths and media folders</summary>
                <RemapEditor remaps={remaps} onChange={setRemaps} />
                <FormField
                  label="More media folders"
                  helperText="One per line. Media is only ever used from inside these folders and the collection’s own."
                >
                  <TextArea
                    className={styles.textarea}
                    value={extraRoots}
                    onChange={(e) => setExtraRoots(e.target.value)}
                    placeholder="/mnt/media/batocera-images"
                    rows={2}
                  />
                </FormField>
              </details>

              <div className={styles.actions}>
                {source === 'gamelist' ? (
                  <Button
                    variant="secondary"
                    disabled={!root.trim() || discover.isPending}
                    onClick={() => discover.mutate()}
                  >
                    {discover.isPending ? 'Looking…' : 'Find gamelists'}
                  </Button>
                ) : null}
                <Button
                  variant="primary"
                  disabled={
                    preview.isPending ||
                    previewJob.data?.status === 'running' ||
                    (source === 'gamelist' ? !root.trim() : Object.keys(platformPicks).length === 0)
                  }
                  onClick={() => preview.mutate()}
                >
                  Preview
                </Button>
              </div>
              {discover.error ? <Notice tone="danger">{errorText(discover.error)}</Notice> : null}
              {discover.data ? (
                <ul className={styles.systemList}>
                  {discover.data.systems.length === 0 ? (
                    <li className={styles.muted}>No gamelist.xml found there.</li>
                  ) : (
                    discover.data.systems.map((s) => (
                      <li key={s.folder} className={styles.systemRow}>
                        <span className={styles.mono}>{s.folder}</span>
                        {s.system ? (
                          <Badge tone="success">{s.system.toUpperCase()}</Badge>
                        ) : (
                          <Badge tone="warning">
                            {s.state === 'ambiguous' ? 'choose a console' : s.state}
                          </Badge>
                        )}
                      </li>
                    ))
                  )}
                </ul>
              ) : null}
            </section>

            {previewJob.data ? (
              <JobProgress
                job={previewJob.data}
                onCancel={() => void cancelMetaJob(previewJob.data.job_id)}
              />
            ) : null}

            {summary && previewId ? (
              <PreviewResults
                jobId={previewId}
                summary={summary}
                applyJob={applyJob.data ?? null}
                onApply={(id) => setApplyId(id)}
              />
            ) : null}
          </div>

          <aside className={styles.side}>
            {overview.isPending ? <Skeleton className={styles.skeleton} /> : null}
            {overview.data ? (
              <>
                <PriorityCard
                  order={overview.data.priority}
                  onSaved={() =>
                    void queryClient.invalidateQueries({
                      queryKey: ['games', 'metadata', 'overview'],
                    })
                  }
                />
                <section className={styles.panel} aria-labelledby="meta-gaps">
                  <h2 id="meta-gaps" className={styles.panelTitle}>
                    Gaps in your library
                  </h2>
                  <p className={styles.panelSub}>
                    <strong>{overview.data.gaps.needs_online.toLocaleString()}</strong> of{' '}
                    {overview.data.gaps.owned.toLocaleString()} games still miss a description,
                    genre, date, company or picture. A complete game is never scraped again.
                  </p>
                  <Button
                    variant="secondary"
                    disabled={
                      overview.data.gaps.needs_online === 0 || fillJob.data?.status === 'running'
                    }
                    onClick={() =>
                      void startFillGaps().then(
                        (job) => setFillId(job.job_id),
                        (err: unknown) => window.showToast?.(errorText(err), 'error'),
                      )
                    }
                  >
                    Fill gaps online
                  </Button>
                  {fillJob.data ? (
                    <JobProgress
                      job={fillJob.data}
                      onCancel={() => void cancelMetaJob(fillJob.data.job_id)}
                    />
                  ) : null}
                </section>
                <MediaCard summary={overview.data.media} />
                <ProtectCard systems={systems} />
              </>
            ) : null}
          </aside>
        </div>
      </div>
    </PageFrame>
  );
}

function JobProgress({ job, onCancel }: { job: MetaJob; onCancel: () => void }) {
  const pct =
    job.total && job.total > 0
      ? Math.min(100, Math.round((job.processed / job.total) * 100))
      : null;
  return (
    <div className={styles.progress} role="status" aria-live="polite">
      <div className={styles.progressHead}>
        <span>{job.phase}</span>
        {job.status === 'running' ? (
          <Button size="sm" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        ) : (
          <Badge
            tone={
              job.status === 'done'
                ? 'success'
                : job.status === 'failed' || job.status === 'lost'
                  ? 'danger'
                  : 'neutral'
            }
          >
            {job.status}
          </Badge>
        )}
      </div>
      {job.status === 'running' ? (
        <div className={styles.bar} aria-hidden="true">
          <div
            className={pct == null ? styles.barIndeterminate : styles.barFill}
            style={pct == null ? undefined : { width: `${pct}%` }}
          />
        </div>
      ) : null}
      <span className={styles.muted}>
        {job.total ? `${job.processed.toLocaleString()} of ${job.total.toLocaleString()} · ` : ''}
        {Math.round(job.elapsed_s)}s
      </span>
      {job.error ? <Notice tone="danger">{job.error}</Notice> : null}
    </div>
  );
}

function RemapEditor({
  remaps,
  onChange,
}: {
  remaps: MetaRemap[];
  onChange: (next: MetaRemap[]) => void;
}) {
  const rows = remaps.length ? remaps : [{ from: '', to: '' }];
  const set = (i: number, patch: Partial<MetaRemap>) =>
    onChange(rows.map((r, n) => (n === i ? { ...r, ...patch } : r)));
  return (
    <div className={styles.remaps}>
      <span className={styles.fieldHint}>
        Paths as the other system wrote them, and where they are for SoulSync (Docker mounts).
      </span>
      {rows.map((r, i) => (
        <div key={i} className={styles.remapRow}>
          <TextInput
            aria-label="Path as written"
            value={r.from}
            onChange={(e) => set(i, { from: e.target.value })}
            placeholder="/userdata/roms"
          />
          <span aria-hidden="true">→</span>
          <TextInput
            aria-label="Path for SoulSync"
            value={r.to}
            onChange={(e) => set(i, { to: e.target.value })}
            placeholder="/mnt/batocera/roms"
          />
          <Button
            size="sm"
            variant="ghost"
            aria-label="Remove this mapping"
            onClick={() => onChange(rows.filter((_, n) => n !== i))}
          >
            ✕
          </Button>
        </div>
      ))}
      <Button size="sm" variant="ghost" onClick={() => onChange([...rows, { from: '', to: '' }])}>
        Add a mapping
      </Button>
    </div>
  );
}

function RommSetup({
  systems,
  picks,
  onPicks,
  saved,
  onSaved,
}: {
  systems: Array<{ code: string; name: string }>;
  picks: Record<number, string | null>;
  onPicks: (next: Record<number, string | null>) => void;
  saved: import('./metadata.api').MetaRommConfig | undefined;
  onSaved: () => void;
}) {
  const [url, setUrl] = useState(saved?.url ?? '');
  const [username, setUsername] = useState(saved?.username ?? '');
  const [password, setPassword] = useState('');
  const [token, setToken] = useState('');
  const [libraryPath, setLibraryPath] = useState(saved?.library_path ?? '');
  const [resourcesPath, setResourcesPath] = useState(saved?.resources_path ?? '');

  const test = useMutation({
    mutationFn: () => testRomm({ url, username, password, api_token: token }),
  });
  const save = useMutation({
    mutationFn: () =>
      saveRommConfig({
        url,
        username,
        password,
        api_token: token,
        library_path: libraryPath,
        resources_path: resourcesPath,
      }),
    onSuccess: () => {
      setPassword('');
      setToken('');
      onSaved();
      void platforms.refetch();
    },
    onError: (err) => window.showToast?.(errorText(err), 'error'),
  });
  const platforms = useQuery({
    queryKey: ['games', 'romm', 'platforms'],
    queryFn: fetchRommPlatforms,
    enabled: Boolean(saved?.url && (saved.has_password || saved.has_token)),
    retry: false,
  });

  return (
    <div className={styles.romm}>
      <div className={styles.formGrid}>
        <FormField label="RomM address">
          <TextInput
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="http://romm.lan:8080"
          />
        </FormField>
        <FormField label="Username">
          <TextInput
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="off"
          />
        </FormField>
        <FormField
          label="Password"
          helperText={saved?.has_password ? 'Saved. Leave empty to keep it.' : undefined}
        >
          <TextInput
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="new-password"
          />
        </FormField>
        <FormField
          label="Or an API token"
          helperText={
            saved?.has_token
              ? 'Saved. Leave empty to keep it.'
              : 'Needs roms.read and platforms.read.'
          }
        >
          <TextInput
            type="password"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            autoComplete="off"
            placeholder="rmm_…"
          />
        </FormField>
        <FormField
          label="RomM library, as SoulSync sees it"
          helperText="The folder mounted in RomM at /romm/library: how its games are matched to yours."
        >
          <TextInput
            value={libraryPath}
            onChange={(e) => setLibraryPath(e.target.value)}
            placeholder="/mnt/romm/library"
          />
        </FormField>
        <FormField
          label="RomM resources, as SoulSync sees it (optional)"
          helperText="Mounted, artwork, videos and manuals are used in place. Without it, pictures are copied from RomM."
        >
          <TextInput
            value={resourcesPath}
            onChange={(e) => setResourcesPath(e.target.value)}
            placeholder="/mnt/romm/resources"
          />
        </FormField>
      </div>
      <div className={styles.actions}>
        <Button variant="secondary" disabled={!url || test.isPending} onClick={() => test.mutate()}>
          {test.isPending ? 'Testing…' : 'Test connection'}
        </Button>
        <Button variant="secondary" disabled={!url || save.isPending} onClick={() => save.mutate()}>
          Save
        </Button>
      </div>
      {test.data ? (
        test.data.ok ? (
          <Notice tone="success">
            Connected to RomM {test.data.version}: {test.data.platforms} platforms,{' '}
            {test.data.roms?.toLocaleString()} games.
          </Notice>
        ) : (
          <Notice tone="danger">{test.data.error}</Notice>
        )
      ) : null}
      {test.error ? <Notice tone="danger">{errorText(test.error)}</Notice> : null}
      {platforms.error ? <Notice tone="danger">{errorText(platforms.error)}</Notice> : null}
      {platforms.data ? (
        <ul className={styles.platformList} aria-label="RomM platforms">
          {platforms.data.platforms.map((p) => {
            const picked = p.id in picks;
            return (
              <li key={p.id} className={styles.platformRow}>
                <label className={styles.checkLabel}>
                  <Checkbox
                    checked={picked}
                    onCheckedChange={(on) => {
                      const next = { ...picks };
                      if (on) next[p.id] = p.system;
                      else delete next[p.id];
                      onPicks(next);
                    }}
                  />
                  <span>{p.name}</span>
                  <span className={styles.muted}>{p.rom_count.toLocaleString()} games</span>
                </label>
                <Select
                  size="sm"
                  aria-label={`SoulSync console for ${p.name}`}
                  value={(picked ? picks[p.id] : p.system) ?? ''}
                  onChange={(e) => onPicks({ ...picks, [p.id]: e.target.value || null })}
                >
                  <option value="">Not a SoulSync console</option>
                  {systems.map((s) => (
                    <option key={s.code} value={s.code}>
                      {s.name}
                    </option>
                  ))}
                </Select>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}

function PreviewResults({
  jobId,
  summary,
  applyJob,
  onApply,
}: {
  jobId: string;
  summary: MetaPreviewSummary;
  applyJob: MetaJob | null;
  onApply: (jobId: string) => void;
}) {
  const [filter, setFilter] = useState<MetaRowStatus | 'conflicts'>('matched');
  const [mode, setMode] = useState<MetaMode>('fill_gaps');
  const [fields, setFields] = useState<string[]>([...IMPORT_FIELDS]);
  const [kinds, setKinds] = useState<string[]>([...MEDIA_KINDS]);
  const [mediaMode, setMediaMode] = useState<MetaMediaMode>('reference');
  const [onlyEmpty, setOnlyEmpty] = useState(false);
  const [overrides, setOverrides] = useState<Set<string>>(new Set());

  const pages = useInfiniteQuery({
    queryKey: ['games', 'metadata', 'rows', jobId, filter],
    queryFn: ({ pageParam }) =>
      fetchMetaRows(jobId, {
        status: filter === 'conflicts' ? undefined : filter,
        conflicts: filter === 'conflicts',
        limit: 100,
        offset: pageParam,
      }),
    initialPageParam: 0,
    getNextPageParam: (last, all) => {
      const have = all.reduce((n, p) => n + p.rows.length, 0);
      return last.rows.length > 0 && have < last.total ? have : undefined;
    },
  });
  const rows = {
    isPending: pages.isPending,
    data: pages.data && {
      total: pages.data.pages[pages.data.pages.length - 1].total,
      rows: pages.data.pages.flatMap((p) => p.rows),
    },
  };
  const apply = useMutation({
    mutationFn: () =>
      applyMetaPreview(jobId, {
        mode,
        fields,
        media_kinds: kinds,
        media_mode: mediaMode,
        replace: !onlyEmpty,
        overrides: [...overrides],
      }),
    onSuccess: (job) => onApply(job.job_id),
    onError: (err) => window.showToast?.(errorText(err), 'error'),
  });

  const pills = useMemo(
    () =>
      (Object.keys(STATUS_LABELS) as MetaRowStatus[]).filter(
        (s) => (summary.counts[s] ?? 0) > 0 || s === 'matched',
      ),
    [summary.counts],
  );
  const result = applyJob?.status === 'done' ? (applyJob.result as MetaApplyResult | null) : null;
  const toggle = (list: string[], item: string, on: boolean) =>
    on ? [...new Set([...list, item])] : list.filter((x) => x !== item);

  return (
    <>
      <section className={styles.panel} aria-labelledby="meta-preview">
        <h2 id="meta-preview" className={styles.panelTitle}>
          2. What it found
        </h2>
        <div className={styles.stats}>
          <Stat value={summary.counts.matched ?? 0} label="Matched to your games" tone="good" />
          <Stat value={summary.complete} label="Complete, no scraping" />
          <Stat value={summary.needs_online} label="Still need online requests" />
          <Stat value={summary.conflicts} label="Locked or hand-edited values kept" />
          <Stat value={summary.unresolved_media} label="Media not found" />
          <Stat
            value={
              (summary.counts.missing_path ?? 0) +
              (summary.counts.inaccessible ?? 0) +
              (summary.counts.not_in_library ?? 0)
            }
            label="Records with no game"
          />
        </div>
        {summary.systems.some((s) => s.error) ? (
          <Notice tone="warning">
            {summary.systems
              .filter((s) => s.error)
              .map((s) => `${s.name ?? s.folder}: ${s.error}`)
              .join(' · ')}
          </Notice>
        ) : null}
        <FieldTable summary={summary} />
        <div className={styles.pills} role="group" aria-label="Show records">
          {pills.map((s) => (
            <button
              key={s}
              type="button"
              className={styles.pill}
              aria-pressed={filter === s}
              title={STATUS_HELP[s]}
              onClick={() => {
                setFilter(s);
              }}
            >
              {STATUS_LABELS[s]}
              <span className={styles.pillCount}>{(summary.counts[s] ?? 0).toLocaleString()}</span>
            </button>
          ))}
          {summary.conflicts > 0 ? (
            <button
              type="button"
              className={styles.pill}
              aria-pressed={filter === 'conflicts'}
              onClick={() => setFilter('conflicts')}
            >
              Conflicts
              <span className={styles.pillCount}>{summary.conflicts.toLocaleString()}</span>
            </button>
          ) : null}
        </div>
        {filter !== 'conflicts' ? (
          <p className={styles.panelSub}>{STATUS_HELP[filter]}</p>
        ) : (
          <p className={styles.panelSub}>
            These values are locked or were edited by hand, so they’re kept. Tick one to replace it
            with the imported value anyway.
          </p>
        )}
        {rows.isPending ? <Skeleton className={styles.skeleton} /> : null}
        {rows.data && rows.data.rows.length === 0 ? (
          <EmptyState title="Nothing here" description="No records in this group." />
        ) : null}
        {rows.data ? (
          <ul className={styles.rows}>
            {rows.data.rows.map((row) => (
              <PreviewRow
                key={row.key}
                row={row}
                overrides={overrides}
                onOverride={(key, on) => {
                  const next = new Set(overrides);
                  if (on) next.add(key);
                  else next.delete(key);
                  setOverrides(next);
                }}
              />
            ))}
          </ul>
        ) : null}
        {rows.data && rows.data.total > rows.data.rows.length ? (
          <Button
            variant="ghost"
            disabled={pages.isFetchingNextPage}
            onClick={() => void pages.fetchNextPage()}
          >
            Show more ({(rows.data.total - rows.data.rows.length).toLocaleString()} left)
          </Button>
        ) : null}
      </section>

      <section className={styles.panel} aria-labelledby="meta-import">
        <h2 id="meta-import" className={styles.panelTitle}>
          3. Bring it in
        </h2>
        <OptionCardGroup className={styles.cards}>
          {MODE_CARDS.map((c) => (
            <OptionCard
              key={c.mode}
              selected={mode === c.mode}
              onClick={() => setMode(c.mode)}
              title={c.title}
              description={
                c.mode === 'fill_gaps'
                  ? `${c.description} That’s ${summary.needs_online.toLocaleString()} game${summary.needs_online === 1 ? '' : 's'}.`
                  : c.mode === 'scrape'
                    ? `${c.description} That’s ${(summary.counts.matched ?? 0).toLocaleString()} games.`
                    : c.description
              }
            />
          ))}
        </OptionCardGroup>
        {mode === 'fill_gaps' || mode === 'import_only' ? (
          <>
            <fieldset className={styles.fieldset}>
              <legend>Fields</legend>
              {IMPORT_FIELDS.map((f) => (
                <label key={f} className={styles.checkLabel}>
                  <Checkbox
                    checked={fields.includes(f)}
                    onCheckedChange={(on) => setFields(toggle(fields, f, Boolean(on)))}
                  />
                  <span>{FIELD_LABELS[f]}</span>
                </label>
              ))}
            </fieldset>
            <fieldset className={styles.fieldset}>
              <legend>Media</legend>
              {MEDIA_KINDS.map((k) => (
                <label key={k} className={styles.checkLabel}>
                  <Checkbox
                    checked={kinds.includes(k)}
                    onCheckedChange={(on) => setKinds(toggle(kinds, k, Boolean(on)))}
                  />
                  <span>{FIELD_LABELS[`art:${k}`]}</span>
                </label>
              ))}
            </fieldset>
            <div className={styles.formGrid}>
              <FormField
                label="Media files"
                helperText="In place reads them from your folders (nothing copied, removing a game never touches them)."
              >
                <Select
                  value={mediaMode}
                  onChange={(e) => setMediaMode(e.target.value as MetaMediaMode)}
                >
                  <option value="reference">Use them where they are</option>
                  <option value="copy">Copy them into SoulSync</option>
                </Select>
              </FormField>
              <label className={styles.switchRow}>
                <Switch checked={onlyEmpty} onCheckedChange={(on) => setOnlyEmpty(Boolean(on))} />
                <span>
                  Only fill empty fields (keep every value SoulSync already has, even from online
                  sources)
                </span>
              </label>
            </div>
            {overrides.size > 0 ? (
              <Notice tone="warning">
                {overrides.size} locked or hand-edited value{overrides.size === 1 ? '' : 's'} will
                be replaced. Locks stay on.
              </Notice>
            ) : null}
          </>
        ) : null}
        <div className={styles.actions}>
          <Button
            variant="primary"
            disabled={apply.isPending || applyJob?.status === 'running'}
            onClick={() => apply.mutate()}
          >
            {mode === 'defer' ? 'Save for later' : 'Start'}
          </Button>
        </div>
        {applyJob ? (
          <JobProgress job={applyJob} onCancel={() => void cancelMetaJob(applyJob.job_id)} />
        ) : null}
        {result && !result.deferred ? (
          <Notice tone={result.errors && result.errors.length > 0 ? 'warning' : 'success'}>
            {result.games ?? 0} games updated, {result.fields_written ?? 0} fields and{' '}
            {result.media_added ?? 0} media files brought in
            {result.overridden ? `, ${result.overridden} locked values replaced` : ''}
            {result.online ? `; online asked about ${result.online.attempted ?? 0} games` : ''}.
            {result.errors && result.errors.length > 0
              ? ` ${result.errors.length} records failed: ${result.errors.slice(0, 3).join('; ')}`
              : ''}
          </Notice>
        ) : null}
        {result?.deferred ? (
          <Notice tone="success">Saved for later. Nothing changed.</Notice>
        ) : null}
      </section>
    </>
  );
}

function Stat({ value, label, tone }: { value: number; label: string; tone?: 'good' }) {
  return (
    <div className={styles.stat} data-tone={tone}>
      <span className={styles.statValue}>{value.toLocaleString()}</span>
      <span className={styles.statLabel}>{label}</span>
    </div>
  );
}

function FieldTable({ summary }: { summary: MetaPreviewSummary }) {
  const fields = Object.entries(summary.fields);
  const media = Object.entries(summary.media);
  if (fields.length === 0 && media.length === 0) return null;
  const line = (counts: Record<string, number>) =>
    Object.entries(counts)
      .filter(([, n]) => n > 0)
      .map(([a, n]) => `${n.toLocaleString()} ${ACTION_LABEL[a] ?? a}`)
      .join(' · ');
  return (
    <details className={styles.more}>
      <summary>By field</summary>
      <dl className={styles.fieldTable}>
        {fields.map(([f, counts]) => (
          <div key={f} className={styles.fieldTableRow}>
            <dt>{FIELD_LABELS[f] ?? f}</dt>
            <dd>{line(counts as Record<string, number>)}</dd>
          </div>
        ))}
        {media.map(([k, counts]) => (
          <div key={k} className={styles.fieldTableRow}>
            <dt>{FIELD_LABELS[`art:${k}`] ?? k}</dt>
            <dd>{line(counts)}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function PreviewRow({
  row,
  overrides,
  onOverride,
}: {
  row: MetaPreviewRow;
  overrides: Set<string>;
  onOverride: (key: string, on: boolean) => void;
}) {
  const conflicts = Object.entries(row.fields).filter(([, p]) =>
    ['keep_locked', 'keep_curated'].includes(p.action),
  );
  const changes = Object.entries(row.fields).filter(([, p]) =>
    ['fill', 'replace'].includes(p.action),
  );
  const mediaAdds = Object.entries(row.media).filter(([, m]) =>
    ['add', 'replace'].includes(m.action ?? ''),
  );
  const mediaMissing = Object.entries(row.media).filter(([, m]) => m.status !== 'ok');
  return (
    <li className={styles.row}>
      <div className={styles.rowHead}>
        <span className={styles.rowTitle}>{row.game_name ?? row.title ?? row.path}</span>
        {row.how && row.how !== 'path' ? <Badge tone="info">by {row.how}</Badge> : null}
        {row.system ? <Badge tone="neutral">{row.system.toUpperCase()}</Badge> : null}
      </div>
      <span className={styles.mono}>
        {row.folder}/{row.path}
      </span>
      {row.duplicate_of ? (
        <span className={styles.muted}>Same game as {row.duplicate_of}</span>
      ) : null}
      {row.candidates.length > 0 ? (
        <span className={styles.muted}>
          Could be: {row.candidates.map((c) => c.name ?? `#${c.game_id}`).join(', ')}
        </span>
      ) : null}
      {changes.length > 0 || mediaAdds.length > 0 ? (
        <span className={styles.muted}>
          {changes.map(([f, p]) => `${ACTION_LABEL[p.action]} ${FIELD_LABELS[f] ?? f}`).join(' · ')}
          {changes.length && mediaAdds.length ? ' · ' : ''}
          {mediaAdds.map(([k]) => `adds ${FIELD_LABELS[`art:${k}`] ?? k}`).join(' · ')}
        </span>
      ) : null}
      {mediaMissing.length > 0 ? (
        <span className={styles.warn}>
          Not found:{' '}
          {mediaMissing
            .map(([k, m]) => `${FIELD_LABELS[`art:${k}`] ?? k} (${m.status.replace('_', ' ')})`)
            .join(', ')}
        </span>
      ) : null}
      {row.needs_online.length > 0 && row.status === 'matched' ? (
        <span className={styles.muted}>
          Online would fill:{' '}
          {row.needs_online.map((f) => FIELD_LABELS[f] ?? FIELD_LABELS[`art:${f}`] ?? f).join(', ')}
        </span>
      ) : null}
      {conflicts.length > 0 && row.game_id != null ? (
        <div className={styles.conflicts}>
          {conflicts.map(([f, p]) => {
            const key = `${row.game_id}:${f}`;
            return (
              <label key={f} className={styles.conflict}>
                <Checkbox
                  checked={overrides.has(key)}
                  onCheckedChange={(on) => onOverride(key, Boolean(on))}
                />
                <span>
                  <strong>{FIELD_LABELS[f] ?? f}</strong> (
                  {p.action === 'keep_locked' ? 'locked' : 'hand edited'}
                  ): keep “{fieldText(p.current)}”, or replace with “{fieldText(p.incoming)}”
                </span>
              </label>
            );
          })}
        </div>
      ) : null}
    </li>
  );
}

function PriorityCard({ order, onSaved }: { order: MetaPriorityGroup[]; onSaved: () => void }) {
  const [list, setList] = useState<MetaPriorityGroup[]>(order);
  useEffect(() => setList(order), [order]);
  const save = useMutation({
    mutationFn: (next: MetaPriorityGroup[]) => saveMetaPriority(next),
    onSuccess: onSaved,
    onError: (err) => {
      setList(order); // what the server still has
      window.showToast?.(errorText(err), 'error');
    },
  });
  const move = (i: number, delta: number) => {
    const next = [...list];
    const j = i + delta;
    if (j < 0 || j >= next.length) return;
    [next[i], next[j]] = [next[j], next[i]];
    setList(next);
    save.mutate(next);
  };
  return (
    <section className={styles.panel} aria-labelledby="meta-priority">
      <h2 id="meta-priority" className={styles.panelTitle}>
        Which source wins
      </h2>
      <p className={styles.panelSub}>
        A value you typed or locked always stays. After that, a higher source replaces a lower one,
        and a lower one only fills what’s empty.
      </p>
      <ol className={styles.priority}>
        <li className={styles.priorityRow}>
          <span>Your edits and locks</span>
          <Badge tone="success">always first</Badge>
        </li>
        {list.map((g, i) => (
          <li key={g} className={styles.priorityRow}>
            <span>{g === 'online' ? 'Online (IGDB, ScreenScraper)' : SOURCE_LABELS[g]}</span>
            <span className={styles.priorityButtons}>
              <Button
                size="sm"
                variant="ghost"
                disabled={i === 0}
                aria-label={`Move ${g} up`}
                onClick={() => move(i, -1)}
              >
                ↑
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={i === list.length - 1}
                aria-label={`Move ${g} down`}
                onClick={() => move(i, 1)}
              >
                ↓
              </Button>
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function MediaCard({ summary }: { summary: import('./metadata.api').MetaMediaSummary }) {
  const queryClient = useQueryClient();
  const verify = useMutation({
    mutationFn: verifyMedia,
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: ['games', 'metadata', 'overview'] }),
    onError: (err) => window.showToast?.(errorText(err), 'error'),
  });
  return (
    <section className={styles.panel} aria-labelledby="meta-media">
      <h2 id="meta-media" className={styles.panelTitle}>
        Media used in place
      </h2>
      <p className={styles.panelSub}>
        {summary.total.toLocaleString()} files read from your own folders ·{' '}
        {(summary.by_status.missing ?? 0).toLocaleString()} missing ·{' '}
        {(summary.by_status.offline ?? 0).toLocaleString()} on a folder that’s offline (kept for
        when it’s back)
      </p>
      {summary.roots.length > 0 ? (
        <ul className={styles.rootList}>
          {summary.roots.map((r) => (
            <li key={r.id} className={styles.systemRow}>
              <span className={styles.mono}>{r.path}</span>
              <Badge tone={r.reachable ? 'success' : r.reachable === null ? 'neutral' : 'warning'}>
                {r.reachable ? 'reachable' : r.reachable === null ? 'not answering yet' : 'offline'}
              </Badge>
            </li>
          ))}
        </ul>
      ) : null}
      <Button
        variant="secondary"
        size="sm"
        disabled={summary.total === 0 || verify.isPending}
        onClick={() => verify.mutate()}
      >
        {verify.isPending ? 'Checking…' : 'Check them again'}
      </Button>
    </section>
  );
}

function ProtectCard({ systems }: { systems: Array<{ code: string; name: string }> }) {
  const [scope, setScope] = useState<string>('imported');
  const lock = useMutation({
    mutationFn: (locked: boolean) =>
      lockGameFields({
        scope: scope === 'imported' ? 'imported' : 'system',
        system: scope === 'imported' ? undefined : scope,
        fields: 'all',
        locked,
      }),
    onSuccess: (res, locked) =>
      window.showToast?.(
        `${locked ? 'Locked' : 'Unlocked'} every field of ${res.games.toLocaleString()} games.`,
        'success',
      ),
    onError: (err) => window.showToast?.(errorText(err), 'error'),
  });
  return (
    <section className={styles.panel} aria-labelledby="meta-protect">
      <h2 id="meta-protect" className={styles.panelTitle}>
        Protect curated games
      </h2>
      <p className={styles.panelSub}>
        Locked fields and artwork stay as they are through imports, re-indexing and online
        refreshes. Lock single fields on a game’s page.
      </p>
      <Select value={scope} onChange={(e) => setScope(e.target.value)} aria-label="Which games">
        <option value="imported">Every game brought in from a gamelist or RomM</option>
        {systems.map((s) => (
          <option key={s.code} value={s.code}>
            Every {s.name} game in the library
          </option>
        ))}
      </Select>
      <div className={styles.actions}>
        <Button
          variant="secondary"
          size="sm"
          disabled={lock.isPending}
          onClick={() => lock.mutate(true)}
        >
          Lock all fields
        </Button>
        <Button
          variant="ghost"
          size="sm"
          disabled={lock.isPending}
          onClick={() => lock.mutate(false)}
        >
          Unlock
        </Button>
      </div>
    </section>
  );
}
