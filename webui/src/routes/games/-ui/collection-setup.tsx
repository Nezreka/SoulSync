/**
 * Connect a collection where it sits, step by step (#2766 #2768 #2770-#2775).
 *
 * Folder → Consoles → Catalogs → Index → Results, with what each step
 * changes said up front. The collection is saved as soon as its folder
 * checks out: its console choices are kept with it as they're made, so
 * coming back (or after a restart) shows it as it was, without detecting
 * again. Saved collections are listed with Edit, Detect changes, Rescan
 * and Forget. A collection's running job is found again on page entry and
 * shown with its progress and Pause / Resume / Cancel; nothing has to be
 * started again to see it. SoulSync only reads the collection: nothing in
 * it is written, renamed, moved or deleted, so a read-only mount is fine.
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Button } from '@/components/form/form';
import { Badge, Notice, Skeleton } from '@/components/primitives';

import {
  type GamesCollection,
  type GamesCollectionDetect,
  type GamesJob,
  type GamesPlatformFolder,
  createGamesCollection,
  deleteGamesCollection,
  detectGamesCollection,
  fetchGamesCollections,
  indexGamesCollection,
  updateGamesCollection,
} from '../-games.api';
import { CatalogStep } from './catalog-step';
import { ConsoleReview } from './console-review';
import { formatDuration, isActiveJob, selectionTotals } from './games-jobs';
import styles from './games-jobs.module.css';
import { IndexJobPanel, summaryLine } from './index-job-panel';
import { useGamesJob } from './use-games-jobs';

type Step = 'folder' | 'consoles' | 'catalogs' | 'index' | 'results';

const STEPS: Array<[Step, string]> = [
  ['folder', 'Folder'],
  ['consoles', 'Consoles'],
  ['catalogs', 'Catalogs'],
  ['index', 'Index'],
  ['results', 'Results'],
];

const NEXT: Record<Step, string> = {
  folder:
    'Enter the folder as the server sees it (inside Docker, the container path). Checking it only lists the folders inside: no file is opened or changed.',
  consoles:
    'Pick which folders to index and which console each one is. Your choices are saved with this collection as you make them.',
  catalogs:
    'Each console needs its checksum catalog to verify games. Missing ones can be fetched now; they are saved in SoulSync’s own DAT folder.',
  index:
    'Indexing reads each game file and records the verified ones in SoulSync’s library database. Nothing in the collection is written, renamed, moved or deleted. You can leave this page: it keeps going and shows here when you come back.',
  results:
    'Verified games are in your library now. Artwork and descriptions are fetched for owned games as your library shows them.',
};

function Stepper({ step }: { step: Step }) {
  const at = STEPS.findIndex(([key]) => key === step);
  return (
    <ol className={styles.steps} aria-label="Setup steps">
      {STEPS.map(([key, label], i) => (
        <li
          key={key}
          className={styles.step}
          data-state={i === at ? 'current' : i < at ? 'done' : undefined}
          aria-current={i === at ? 'step' : undefined}
        >
          {label}
        </li>
      ))}
    </ol>
  );
}

function accessLine(detect: GamesCollectionDetect): string {
  const a = detect.access;
  if (!a.exists) return 'That folder doesn’t exist on the server.';
  if (!a.readable) return 'SoulSync can’t read that folder: check its permissions.';
  if (a.read_only) return 'Readable, on a read-only mount: that’s fine, SoulSync only reads it.';
  if (a.writable) return 'Readable. SoulSync could write here but never will: it only reads it.';
  return 'Readable. SoulSync only reads it.';
}

/** the collection's folders with the change flags of the last look kept */
function mergeFolders(
  fresh: GamesPlatformFolder[],
  saved: GamesPlatformFolder[],
): GamesPlatformFolder[] {
  const byName = new Map(saved.map((f) => [f.folder, f]));
  return fresh.map((f) => {
    const s = byName.get(f.folder);
    return s && f.change !== 'missing'
      ? { ...f, system: s.system, state: s.state, chosen: s.chosen, options: s.options }
      : f;
  });
}

export function CollectionSetup({
  defaultRoot,
  focus,
}: {
  defaultRoot: string;
  /** open this collection (a job's Open button elsewhere on the page) */
  focus?: { id: number; at: number } | null;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const collections = useQuery({
    queryKey: ['games', 'collections'],
    queryFn: fetchGamesCollections,
    refetchInterval: (q) =>
      q.state.data?.collections.some((c) => c.active_job?.state === 'running') ? 4000 : false,
  });
  const list = collections.data?.collections ?? [];
  const [openId, setOpenId] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);
  const [step, setStep] = useState<Step>('folder');
  const [root, setRoot] = useState(defaultRoot);
  const [detected, setDetected] = useState<GamesCollectionDetect | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const open = list.find((c) => c.id === openId) ?? null;
  const openNow = useRef(openId);
  openNow.current = openId;

  // a running job is found again on page entry (#2766): its collection opens on it
  const [reconnected, setReconnected] = useState(false);
  useEffect(() => {
    if (reconnected || !collections.data) return;
    setReconnected(true);
    const busy = collections.data.collections.find((c) => c.active_job);
    if (busy && openId == null && !adding) {
      setOpenId(busy.id);
      setJobId(busy.active_job?.job_id ?? null);
      setStep('index');
    }
  }, [collections.data, reconnected, openId, adding]);

  const focused = useRef<number | null>(null);
  useEffect(() => {
    if (!focus || focused.current === focus.at) return;
    const c = collections.data?.collections.find((x) => x.id === focus.id);
    if (!c) return;
    focused.current = focus.at;
    setReconnected(true);
    setAdding(false);
    setOpenId(c.id);
    setDetected(null);
    setJobId((c.active_job ?? c.last_job)?.job_id ?? null);
    setStep(c.active_job ? 'index' : 'results');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus, collections.data]);

  const job = useGamesJob(jobId);
  // a job that ends moves the steps on to its report
  useEffect(() => {
    if (step === 'index' && job.data && !isActiveJob(job.data.state)) setStep('results');
  }, [job.data, step]);

  const putCollection = (next: GamesCollection) => {
    queryClient.setQueryData<{ collections: GamesCollection[] }>(
      ['games', 'collections'],
      (old) => {
        const rest = (old?.collections ?? []).filter((c) => c.id !== next.id);
        return { collections: [...rest, next].sort((a, b) => a.name.localeCompare(b.name)) };
      },
    );
  };

  const check = useMutation({
    mutationFn: async (target: { root: string; id?: number }) => {
      let collection: GamesCollection;
      if (target.id != null) {
        collection = await updateGamesCollection(target.id, { root: target.root });
      } else {
        collection = await createGamesCollection(target.root);
      }
      putCollection(collection);
      return detectGamesCollection(collection.id);
    },
    onMutate: () => setError(null),
    onSuccess: (res) => {
      putCollection(res.collection);
      setOpenId(res.collection.id);
      setAdding(false);
      setDetected(res);
      if (res.available) setStep('consoles');
      else setError(res.error ?? 'That folder can’t be read.');
    },
    onError: (err) =>
      setError(err instanceof Error ? err.message : 'That folder can’t be checked.'),
  });

  const detect = useMutation({
    mutationFn: (id: number) => detectGamesCollection(id),
    onMutate: () => setError(null),
    onSuccess: (res) => {
      putCollection(res.collection);
      // a big share takes a minute: you may have opened another one by now
      if (openNow.current !== res.collection.id) return;
      setDetected(res);
      setStep('consoles');
      if (!res.available) setError(res.error ?? 'That folder can’t be read right now.');
    },
    onError: (err, id) => {
      if (openNow.current === id)
        setError(err instanceof Error ? err.message : 'That didn’t work.');
    },
  });

  const edit = useMutation({
    mutationFn: (edits: Record<string, string | null>) =>
      updateGamesCollection(open?.id as number, { folder_map: edits }),
    onSuccess: (next) => {
      putCollection(next);
      setDetected((d) =>
        d && d.collection.id === next.id
          ? { ...d, folders: mergeFolders(d.folders, next.folders) }
          : d,
      );
    },
    onError: (err) =>
      window.showToast?.(
        err instanceof Error ? err.message : 'Couldn’t save that choice.',
        'error',
      ),
  });

  const follow = (started: GamesJob) => {
    setJobId(started.job_id);
    queryClient.setQueryData(['games', 'jobs', 'one', started.job_id], started);
    setStep('index');
  };
  const start = useMutation({
    mutationFn: (args: { id: number; folders?: string[] }) =>
      indexGamesCollection(args.id, args.folders),
    onMutate: () => setError(null),
    onSuccess: (started) => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'collections'] });
      void queryClient.invalidateQueries({ queryKey: ['games', 'jobs'] });
      follow(started);
    },
    onError: (err) => setError(err instanceof Error ? err.message : 'Couldn’t start indexing.'),
  });

  const forget = useMutation({
    mutationFn: (id: number) => deleteGamesCollection(id),
    onSuccess: () => {
      setOpenId(null);
      void queryClient.invalidateQueries({ queryKey: ['games', 'collections'] });
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });

  const folders = useMemo(() => {
    if (!open) return [];
    if (detected && detected.collection.id === open.id) return detected.folders;
    return open.folders;
  }, [open, detected]);
  const totals = selectionTotals(folders);

  const close = () => {
    setOpenId(null);
    setAdding(false);
    setDetected(null);
    setJobId(null);
    setError(null);
  };

  const openAt = (c: GamesCollection, at: Step) => {
    setAdding(false);
    setOpenId(c.id);
    setDetected(null);
    setRoot(c.root);
    setError(null);
    const current = c.active_job ?? c.last_job;
    setJobId(current?.job_id ?? null);
    setStep(at);
  };

  const askForget = async (c: GamesCollection) => {
    const ok = await window.showConfirmDialog?.({
      title: 'Forget collection',
      message: `Forget ${c.name} and its console choices? Games already indexed stay in your library, and nothing in the folder is touched.`,
      confirmText: 'Forget',
      destructive: true,
    });
    if (ok) forget.mutate(c.id);
  };

  if (collections.isPending) return <Skeleton style={{ height: 160, borderRadius: 12 }} />;

  // ── the list of saved collections ──────────────────────────────────────
  if (!open && !adding) {
    return (
      <div className={styles.stack}>
        <div className={styles.spread}>
          <div>
            <h2 className={styles.title}>Collections used where they sit</h2>
            <p className={styles.sub}>
              Each one keeps its folder and console choices. Detect changes looks again for new or
              gone folders; Rescan indexes it again (unchanged files aren’t read twice).
            </p>
          </div>
          <Button
            variant={list.length ? 'secondary' : 'primary'}
            onClick={() => {
              setAdding(true);
              setOpenId(null);
              setRoot(list.length ? '' : defaultRoot);
              setStep('folder');
              setError(null);
            }}
          >
            Connect a collection
          </Button>
        </div>
        {collections.isError ? (
          <Notice tone="danger">
            {collections.error instanceof Error
              ? collections.error.message
              : 'Couldn’t load your collections.'}
          </Notice>
        ) : null}
        {list.length === 0 ? (
          <Notice tone="info">
            No collection yet. Connect one to index a Batocera, RomM or EmulationStation folder
            where it sits.
          </Notice>
        ) : (
          <div className={styles.cards}>
            {list.map((c) => (
              <CollectionCard
                key={c.id}
                collection={c}
                busy={detect.isPending || start.isPending}
                onOpen={() =>
                  openAt(c, c.active_job ? 'index' : c.last_job ? 'results' : 'consoles')
                }
                onEdit={() => openAt(c, 'consoles')}
                onDetect={() => {
                  openAt(c, 'consoles');
                  detect.mutate(c.id);
                }}
                onRescan={() => {
                  openAt(c, 'index');
                  start.mutate({ id: c.id });
                }}
                onForget={() => void askForget(c)}
              />
            ))}
          </div>
        )}
        {error ? <Notice tone="danger">{error}</Notice> : null}
      </div>
    );
  }

  // ── one collection, step by step ────────────────────────────────────────
  return (
    <div className={styles.stack}>
      <div className={styles.spread}>
        <div>
          <h2 className={styles.title}>{open ? open.name : 'Connect a collection'}</h2>
          {open ? <span className={styles.mono}>{open.root}</span> : null}
        </div>
        <Button size="sm" variant="ghost" onClick={close}>
          {list.length ? 'All collections' : 'Back'}
        </Button>
      </div>
      <Stepper step={step} />
      <div className={styles.next}>{NEXT[step]}</div>
      {error ? <Notice tone="danger">{error}</Notice> : null}

      {step === 'folder' ? (
        <div className={styles.stack}>
          <div className={styles.row}>
            <input
              className={styles.input}
              value={root}
              onChange={(e) => setRoot(e.target.value)}
              placeholder="/roms or /batocera (the folder holding snes, psx, …)"
              aria-label="Collection folder"
            />
            <Button
              variant="primary"
              disabled={!root.trim() || check.isPending}
              onClick={() => check.mutate({ root: root.trim(), id: open?.id })}
            >
              {check.isPending ? 'Checking…' : 'Check folder'}
            </Button>
          </div>
          {check.isPending ? (
            <span className={styles.muted}>
              Listing the folders and counting their game files. On a big share this can take a
              minute; nothing is hashed.
            </span>
          ) : null}
        </div>
      ) : null}

      {step === 'consoles' && open ? (
        detect.isPending && detect.variables === open.id ? (
          <Skeleton style={{ height: 200, borderRadius: 12 }} />
        ) : (
          <div className={styles.stack}>
            {detected && detected.collection.id === open.id ? (
              <span className={styles.muted}>{accessLine(detected)}</span>
            ) : open.detected_at ? (
              <span className={styles.muted}>
                As found {formatDuration(Date.now() / 1000 - open.detected_at)} ago.{' '}
                <Button size="sm" variant="ghost" onClick={() => detect.mutate(open.id)}>
                  Detect changes
                </Button>
              </span>
            ) : null}
            {!open.available ? (
              <Notice tone="warning">
                The folder can’t be reached right now (is the drive or share mounted?). Your choices
                are kept; Detect changes again once it’s back.
              </Notice>
            ) : null}
            {folders.length === 0 ? (
              <Notice tone="info">No console folders found there.</Notice>
            ) : (
              <ConsoleReview
                folders={folders}
                saving={edit.isPending}
                onEdit={(e) => edit.mutate(e)}
              >
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setStep('folder')}
                  title="Change the collection’s folder"
                >
                  Change folder
                </Button>
                <Button
                  size="sm"
                  variant="primary"
                  disabled={totals.folders === 0 || !open.available}
                  onClick={() => setStep('catalogs')}
                >
                  Continue with {totals.consoles.length} console
                  {totals.consoles.length === 1 ? '' : 's'}
                </Button>
              </ConsoleReview>
            )}
          </div>
        )
      ) : null}

      {step === 'catalogs' && open ? (
        <div className={styles.stack}>
          <CatalogStep
            consoles={totals.consoles}
            busy={start.isPending}
            onContinue={(ready) => {
              const all = ready.length === totals.consoles.length;
              const only = folders
                .filter((f) => f.system && f.change !== 'missing' && ready.includes(f.system))
                .map((f) => f.folder);
              start.mutate({ id: open.id, folders: all ? undefined : only });
            }}
          />
          <div className={styles.row}>
            <Button size="sm" variant="ghost" onClick={() => setStep('consoles')}>
              Back to consoles
            </Button>
          </div>
        </div>
      ) : null}

      {(step === 'index' || step === 'results') && open ? (
        job.data ? (
          <div className={styles.stack}>
            <IndexJobPanel job={job.data} onRetry={follow} />
            {step === 'results' ? (
              <div className={styles.row}>
                <Button variant="primary" onClick={() => void navigate({ to: '/games/library' })}>
                  Browse your library
                </Button>
                <Button variant="secondary" onClick={() => setStep('consoles')}>
                  Review consoles
                </Button>
                <Button
                  variant="ghost"
                  disabled={start.isPending}
                  onClick={() => start.mutate({ id: open.id })}
                >
                  Index again
                </Button>
              </div>
            ) : null}
          </div>
        ) : jobId || start.isPending ? (
          <Skeleton style={{ height: 160, borderRadius: 12 }} />
        ) : (
          <div className={styles.row}>
            <Notice tone="info">Not indexed yet.</Notice>
            <Button variant="primary" onClick={() => setStep('consoles')}>
              Review consoles
            </Button>
          </div>
        )
      ) : null}
    </div>
  );
}

function CollectionCard({
  collection: c,
  busy,
  onOpen,
  onEdit,
  onDetect,
  onRescan,
  onForget,
}: {
  collection: GamesCollection;
  busy: boolean;
  onOpen: () => void;
  onEdit: () => void;
  onDetect: () => void;
  onRescan: () => void;
  onForget: () => void;
}) {
  const totals = selectionTotals(c.folders);
  const active = c.active_job;
  return (
    <article className={styles.card} aria-label={c.name}>
      <div className={styles.spread}>
        <strong>{c.name}</strong>
        {!c.available ? <Badge tone="warning">Unavailable</Badge> : null}
      </div>
      <span className={styles.mono}>{c.root}</span>
      <span className={styles.muted}>
        {totals.folders} folder{totals.folders === 1 ? '' : 's'} selected · {totals.consoles.length}{' '}
        console{totals.consoles.length === 1 ? '' : 's'}
        {totals.files ? ` · ${totals.files.toLocaleString()} files` : ''}
      </span>
      {active ? (
        <IndexJobPanel job={active} compact onOpen={onOpen} />
      ) : c.last_job ? (
        <span className={styles.sub}>
          Last indexed: {c.last_job.state === 'done' ? '' : `${c.last_job.state} · `}
          {summaryLine(c.last_job)}
        </span>
      ) : (
        <span className={styles.sub}>Not indexed yet.</span>
      )}
      <div className={styles.row}>
        <Button size="sm" variant="secondary" onClick={onOpen}>
          Open
        </Button>
        <Button size="sm" variant="ghost" onClick={onEdit}>
          Edit
        </Button>
        <Button size="sm" variant="ghost" disabled={busy} onClick={onDetect}>
          Detect changes
        </Button>
        <Button
          size="sm"
          variant="ghost"
          disabled={busy || Boolean(active) || !c.available || totals.folders === 0}
          onClick={onRescan}
        >
          Rescan
        </Button>
        <Button size="sm" variant="ghost" disabled={Boolean(active)} onClick={onForget}>
          Forget
        </Button>
      </div>
    </article>
  );
}
