/**
 * Watchlist sync (#2845): your watchlist kept in step with your own Plex
 * watchlist, or your Jellyfin or Emby favorites. each person links their
 * own account; nothing here downloads or asks for anything.
 *
 * a first sync, and the first after the direction changes, shows what would
 * move before it moves anything.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import {
  checkPlexWatchlistPin,
  connectWatchlistService,
  disconnectWatchlistService,
  runWatchlistSync,
  setWatchlistSyncEnabled,
  startPlexWatchlistPin,
  updateWatchlistSync,
  watchlistSyncQuery,
  type SyncDirection,
  type SyncTitle,
  type WatchlistService,
  type WatchlistSyncResult,
  type WatchlistSyncService,
  type WatchlistSyncStatus,
} from '../../-player.api';
import { styles as k } from '../kit';
import { notifyError } from '../notice';
import { Card, Choices, Row, Switch, useSaved } from './kit';
import p from './settings.module.css';

const NAMES: Record<WatchlistService, string> = {
  plex: 'Plex watchlist',
  jellyfin: 'Jellyfin or Emby favorites',
};

const DIRECTIONS: readonly { value: SyncDirection; label: string }[] = [
  { value: 'import', label: 'Bring in' },
  { value: 'export', label: 'Send out' },
  { value: 'both', label: 'Both ways' },
];

const DIRECTION_HELP: Record<SyncDirection, string> = {
  import: 'What you add or remove there shows up here. Nothing here is changed there.',
  export: 'What you add or remove here goes there. Changes made there stay there.',
  both: 'Add or remove a title on either side and the other follows.',
};

const PIN_POLL_MS = 2000;
const PIN_GIVE_UP_MS = 5 * 60 * 1000;

export function WatchlistSyncSection() {
  const status = useQuery(watchlistSyncQuery());
  if (status.isLoading) return <div className={p.card} aria-busy="true" />;
  const data = status.data;
  if (!data) {
    return (
      <Card>
        <Row label="Couldn't load watchlist sync" help="Try again in a moment.">
          <span />
        </Row>
      </Card>
    );
  }
  return (
    <>
      {data.is_admin ? <ServerSwitch enabled={data.enabled} /> : null}
      {!data.enabled ? (
        <Card>
          <Row label="Turned off on this server" help="An admin can turn watchlist sync on here.">
            <span />
          </Row>
        </Card>
      ) : data.services.length === 0 ? (
        <Card>
          <Row label="Not for guests" help="Watchlist sync is for people with their own profile.">
            <span />
          </Row>
        </Card>
      ) : (
        data.services.map((svc) => <ServiceCard key={svc.service} svc={svc} />)
      )}
    </>
  );
}

function useServices() {
  const queryClient = useQueryClient();
  return (services?: WatchlistSyncService[]) => {
    if (services) {
      queryClient.setQueryData<WatchlistSyncStatus>(watchlistSyncQuery().queryKey, (old) =>
        old ? { ...old, services } : old,
      );
    } else {
      void queryClient.invalidateQueries({ queryKey: watchlistSyncQuery().queryKey });
    }
  };
}

function ServerSwitch({ enabled }: { enabled: boolean }) {
  const queryClient = useQueryClient();
  const onSaved = useSaved();
  const save = useMutation({
    mutationFn: setWatchlistSyncEnabled,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: watchlistSyncQuery().queryKey });
      onSaved();
    },
    onError: notifyError("Couldn't save that setting"),
  });
  return (
    <Card label="On this server">
      <Row
        label="Let people sync their watchlist"
        help="Each person links their own Plex, Jellyfin or Emby account. Off: nobody's list syncs."
      >
        <Switch
          on={enabled}
          label="Let people sync their watchlist"
          busy={save.isPending}
          onChange={(on) => save.mutate(on)}
        />
      </Row>
    </Card>
  );
}

function ServiceCard({ svc }: { svc: WatchlistSyncService }) {
  const name = NAMES[svc.service];
  if (!svc.available) {
    return (
      <Card label={name}>
        <Row
          label={name}
          help={`This server isn't connected to ${svc.service === 'plex' ? 'Plex' : 'Jellyfin or Emby'}.`}
        >
          <span />
        </Row>
      </Card>
    );
  }
  return svc.connected ? <Linked svc={svc} /> : <NotLinked svc={svc} />;
}

function NotLinked({ svc }: { svc: WatchlistSyncService }) {
  const setServices = useServices();
  const onSaved = useSaved();
  const [waiting, setWaiting] = useState(false);
  const timer = useRef<number | null>(null);
  useEffect(
    () => () => {
      if (timer.current) window.clearTimeout(timer.current);
    },
    [],
  );

  const connect = useMutation({
    mutationFn: (serverAccount: boolean) => connectWatchlistService(svc.service, serverAccount),
    onSuccess: (r) => {
      setServices(r.services);
      onSaved();
    },
    onError: notifyError("Couldn't connect"),
  });

  const plexSignIn = async () => {
    // open the window first: a popup opened after an await is blocked
    const win = window.open('', '_blank', 'width=600,height=720');
    try {
      const pin = await startPlexWatchlistPin();
      if (win) win.location.href = pin.url;
      else window.open(pin.url, '_blank');
      setWaiting(true);
      const started = Date.now();
      const poll = async () => {
        try {
          const r = await checkPlexWatchlistPin(pin.pin_id);
          if (r.connected) {
            setWaiting(false);
            setServices(r.services);
            onSaved();
            return;
          }
        } catch (e) {
          setWaiting(false);
          notifyError("Couldn't finish connecting Plex")(e);
          return;
        }
        if (Date.now() - started > PIN_GIVE_UP_MS) {
          setWaiting(false);
          return;
        }
        timer.current = window.setTimeout(() => void poll(), PIN_POLL_MS);
      };
      timer.current = window.setTimeout(() => void poll(), PIN_POLL_MS);
    } catch (e) {
      win?.close();
      notifyError("Couldn't reach Plex")(e);
    }
  };

  if (svc.service === 'plex') {
    return (
      <Card label={NAMES.plex}>
        <Row
          stacked
          label={NAMES.plex}
          help={
            waiting
              ? 'Approve SoulSync in the Plex window. This page picks it up on its own.'
              : 'Connect your own Plex account. Plex asks you to approve SoulSync; your password stays with Plex. Your watchlist holds any title, owned or not.'
          }
        >
          <div className={k.toolbar}>
            <button
              type="button"
              className={k.btnPrimary}
              onClick={() => void plexSignIn()}
              disabled={waiting}
              data-nav
            >
              {waiting ? 'Waiting for Plex…' : 'Connect Plex'}
            </button>
            {svc.can_use_server_account ? (
              <button
                type="button"
                className={k.btn}
                onClick={() => connect.mutate(true)}
                disabled={connect.isPending}
                data-nav
              >
                Use the server's Plex account
              </button>
            ) : null}
          </div>
        </Row>
      </Card>
    );
  }
  return (
    <Card label={NAMES.jellyfin}>
      <Row
        stacked
        label={NAMES.jellyfin}
        help={
          svc.user_set
            ? 'Your favorites on the server, kept in step with your watchlist. Favorites only hold titles the server has; others wait until it does.'
            : "Your profile isn't set to a Jellyfin or Emby user yet. An admin sets it in Settings > Profiles."
        }
      >
        {svc.user_set ? (
          <button
            type="button"
            className={k.btnPrimary}
            onClick={() => connect.mutate(false)}
            disabled={connect.isPending}
            data-nav
          >
            Connect
          </button>
        ) : (
          <span />
        )}
      </Row>
    </Card>
  );
}

function Linked({ svc }: { svc: WatchlistSyncService }) {
  const setServices = useServices();
  const queryClient = useQueryClient();
  const onSaved = useSaved();
  const [preview, setPreview] = useState<WatchlistSyncResult | null>(null);
  // a new link, or a new direction, shows what would move before it moves
  // anything; it syncs on its own only after that (the server holds it)
  const askFirst = !svc.synced_once;

  const update = useMutation({
    mutationFn: (body: { direction?: SyncDirection; auto?: boolean }) =>
      updateWatchlistSync(svc.service, body),
    onSuccess: (r) => {
      setServices(r.services);
      setPreview(null);
      onSaved();
    },
    onError: notifyError("Couldn't save that setting"),
  });
  const run = useMutation({
    mutationFn: (body: { preview?: boolean; force?: boolean }) =>
      runWatchlistSync(svc.service, body),
    onSuccess: (r, body) => {
      setServices(r.services);
      if (body.preview) {
        setPreview(r);
        return;
      }
      setPreview(null);
      void queryClient.invalidateQueries({ queryKey: ['player', 'watchlist'] });
      if (r.status === 'error') notifyError("Couldn't sync")(new Error(r.error ?? 'sync failed'));
    },
    onError: notifyError("Couldn't sync"),
  });
  const disconnect = useMutation({
    mutationFn: () => disconnectWatchlistService(svc.service),
    onSuccess: (r) => {
      setServices(r.services);
      onSaved();
    },
    onError: notifyError("Couldn't disconnect"),
  });

  const busy = run.isPending || update.isPending || disconnect.isPending;
  const where = svc.service === 'plex' ? 'Plex' : 'the server';
  const held = svc.counts?.held ?? 0;

  return (
    <Card label={NAMES[svc.service]}>
      <Row
        label={NAMES[svc.service]}
        help={
          svc.uses_server_account ? "Using the server's Plex account" : `Linked to ${svc.account}`
        }
      >
        <button
          type="button"
          className={k.btn}
          onClick={() => disconnect.mutate()}
          disabled={busy}
          data-nav
        >
          Disconnect
        </button>
      </Row>
      <Row stacked label="Direction" help={DIRECTION_HELP[svc.direction]}>
        <Choices
          label="Direction"
          options={DIRECTIONS}
          value={svc.direction}
          disabled={busy}
          onPick={(direction) => update.mutate({ direction })}
        />
      </Row>
      <Row
        label="Sync on its own"
        help="Every 30 minutes, and soon after you change your watchlist."
      >
        <Switch
          on={svc.auto}
          label="Sync on its own"
          busy={busy}
          onChange={(auto) => update.mutate({ auto })}
        />
      </Row>
      <Row stacked label="Last sync" help={<LastSync svc={svc} where={where} />}>
        <div className={k.toolbar}>
          <button
            type="button"
            className={k.btnPrimary}
            onClick={() => run.mutate(askFirst ? { preview: true } : {})}
            disabled={busy}
            data-nav
          >
            {run.isPending ? 'Syncing…' : askFirst ? 'Check what would change' : 'Sync now'}
          </button>
          {held > 0 ? (
            <button
              type="button"
              className={k.btn}
              onClick={() => run.mutate({ force: true })}
              disabled={busy}
              data-nav
            >
              Sync anyway
            </button>
          ) : null}
        </div>
      </Row>
      {preview ? (
        <Preview
          result={preview}
          where={where}
          busy={busy}
          onConfirm={() => run.mutate({})}
          onCancel={() => setPreview(null)}
        />
      ) : null}
    </Card>
  );
}

function when(ts: number | null) {
  if (!ts) return 'never';
  return new Date(ts * 1000).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

function LastSync({ svc, where }: { svc: WatchlistSyncService; where: string }) {
  const c = svc.counts;
  const parts: string[] = [];
  if (c) {
    if (c.added_here) parts.push(`${c.added_here} added here`);
    if (c.removed_here) parts.push(`${c.removed_here} removed here`);
    if (c.added_there) parts.push(`${c.added_there} added to ${where}`);
    if (c.removed_there) parts.push(`${c.removed_there} removed from ${where}`);
    if (c.waiting) parts.push(`${c.waiting} waiting for ${where} to have them`);
    if (!parts.length) parts.push('nothing to change');
  }
  return (
    <>
      {svc.last_run ? `${when(svc.last_run)}: ${parts.join(', ') || 'checked'}` : 'Not synced yet.'}
      {svc.last_error ? (
        <>
          <br />
          {svc.last_error}
        </>
      ) : null}
    </>
  );
}

function titles(list: SyncTitle[] | undefined) {
  const names = (list ?? []).map((t) => (t.year ? `${t.title} (${t.year})` : t.title));
  if (names.length <= 6) return names.join(', ');
  return `${names.slice(0, 6).join(', ')} and ${names.length - 6} more`;
}

function Preview({
  result,
  where,
  busy,
  onConfirm,
  onCancel,
}: {
  result: WatchlistSyncResult;
  where: string;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  if (result.status === 'error') {
    return (
      <Row stacked label="Couldn't read the lists" help={result.error}>
        <span />
      </Row>
    );
  }
  const lines: { label: string; list?: SyncTitle[] }[] = [
    { label: 'Comes to your watchlist', list: result.to_watchlist },
    { label: 'Leaves your watchlist', list: result.off_watchlist },
    { label: `Goes to ${where}`, list: result.to_service },
    { label: `Leaves ${where}`, list: result.off_service },
  ].filter((l) => l.list && l.list.length);
  return (
    <>
      {lines.length ? (
        lines.map((l) => (
          <Row key={l.label} stacked label={`${l.label}: ${l.list?.length}`} help={titles(l.list)}>
            <span />
          </Row>
        ))
      ) : (
        <Row label="Nothing would change" help="Both lists already match.">
          <span />
        </Row>
      )}
      {(result.warnings ?? []).map((w) => (
        <Row key={w} label="Held back" help={w}>
          <span />
        </Row>
      ))}
      <Row
        label="Sync now to make these changes"
        help={result.first_sync ? 'After this it syncs on its own, if that is on.' : undefined}
      >
        <div className={k.toolbar}>
          <button
            type="button"
            className={k.btnPrimary}
            onClick={onConfirm}
            disabled={busy}
            data-nav
          >
            Sync now
          </button>
          <button type="button" className={k.btn} onClick={onCancel} disabled={busy} data-nav>
            Not now
          </button>
        </div>
      </Row>
    </>
  );
}
