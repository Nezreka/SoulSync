/**
 * The last four source panels: YouTube with its yt-dlp updater, Prowlarr, the
 * torrent client and the usenet client, on the settings parts (see
 * source-panels.tsx). Same ids, keys and save rules as before.
 *
 * The torrent and usenet panels each have a "For music" and a "For video"
 * group: the video side's seeding goals with their per-indexer rows, and what
 * happens to a usenet job once imported, are keys of the video downloads
 * config (video-source-blocks.tsx).
 *
 * The torrent and usenet clients are tested by the sheet's own Test (the same
 * request their Test Connection buttons sent); their connection light follows
 * what that test said.
 */

import { type ReactNode, useEffect, useState, useSyncExternalStore } from 'react';

import type { SettingsTabProps } from '../host';
import type { SettingsStore } from '../settings-store';

import {
  ActionRow,
  Btn,
  Card,
  FieldNote,
  Item,
  Items,
  More,
  Note,
  Pre,
  Row,
  Say,
  SecretField,
  Select,
  SheetField,
  SheetGroup,
  StatusWords,
  Switch,
  Tag,
  TextArea,
  TextField,
  type Tone,
  Value,
  itemClass,
} from '../ui';
import {
  type DownloadRoutingStore,
  downloadRoutingStore,
  findIndexerConflicts,
  formatIndexerIds,
  librariesUsingIndexer,
  parseIndexerIds,
  useDownloadRouting,
} from './downloads/download-routing-store';
import { useDraft } from './parts';
import {
  CHECKING,
  DraftNumber,
  Panel,
  SourceCooldown,
  type Status,
  json,
  secretNote,
  text,
  toast,
  useOnOpen,
  useSettings,
} from './source-panels';
import { type SourcesModel, sourcesModel } from './sources-model';
import { SEED_MODES, SEED_MORE, USENET_REMOVE } from './video-source-blocks';

type ShellTools = Window & { saveSettings?: () => Promise<void> };

/** the vanilla page saved first, so the server tests what is on screen */
async function saveFirst() {
  await (window as ShellTools).saveSettings?.();
}

/** the connection light of the *arr-style panels: kept by id for anything
 *  that reads it; the sheet's head says the same thing in words */
type Dot = 'unknown' | 'connected' | 'error';
const DOT_TITLE: Record<Dot, string> = {
  unknown: 'Not tested',
  connected: 'Connected',
  error: 'Connection failed',
};
function StatusDot({ id, dot }: { id: string; dot: Dot }) {
  return (
    <span
      className={`ind-status-dot ind-status-dot-${dot}`}
      id={id}
      title={DOT_TITLE[dot]}
      hidden
    />
  );
}

/** the light from the sources model: what the sheet's Test last said */
function useModelDot(model: SourcesModel, id: string): Dot {
  const state = useSyncExternalStore(model.subscribe, () => model.getState().status[id]);
  return state === 'ok' || state === 'warn' ? 'connected' : state === 'fail' ? 'error' : 'unknown';
}

/** Prowlarr's own Test: save the page, ask the server, light the dot */
function useConnectionTest(service: string) {
  const [status, setStatus] = useState<Status>({ text: '' });
  const [dot, setDot] = useState<Dot>('unknown');
  async function run(after?: () => void) {
    setStatus(CHECKING);
    try {
      await saveFirst();
      const data = await json('/api/test-connection', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ service }),
      });
      if (data.success) {
        setStatus({ text: text(data.message) || 'Connected', tone: 'ok' });
        setDot('connected');
        after?.();
      } else {
        setStatus({ text: text(data.error) || 'Connection failed', tone: 'bad' });
        setDot('error');
      }
    } catch {
      setStatus({ text: 'Connection error', tone: 'bad' });
      setDot('error');
    }
  }
  return { status, dot, run };
}

const str = (value: unknown, fallback = '') => text(value) || fallback;
const float = (raw: string, fallback: number) => {
  const n = parseFloat(raw);
  return Number.isFinite(n) ? n : fallback;
};
const integer = (raw: string, fallback: number) => {
  const n = parseInt(raw, 10);
  return Number.isFinite(n) ? n : fallback;
};

// ── Prowlarr ──

interface Indexer {
  id?: number | string;
  name?: string;
  protocol?: string;
  privacy?: string;
  enable?: boolean;
  /** Prowlarr's priority, 1 to 50: 1 is searched and preferred first (#2858) */
  priority?: number;
  /** unix seconds: it turned down a grab with a 429 and rests until then */
  resting_until?: number | null;
  /** which indexer manager lists it (#2860) */
  source?: 'prowlarr' | 'jackett';
}

/** "14:05", or "tomorrow 09:30" past midnight */
export function restingClock(unixSeconds: number, now: Date = new Date()): string {
  const when = new Date(unixSeconds * 1000);
  const clock = when.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  return when.toDateString() === now.toDateString() ? clock : `tomorrow ${clock}`;
}

export function ProwlarrPanel({
  store,
  model = sourcesModel,
  routingStore = downloadRoutingStore,
  inline = false,
}: {
  store: SettingsStore;
  model?: SourcesModel;
  routingStore?: DownloadRoutingStore;
  /** when true, renders directly as Cards on the Downloads > Indexers pill */
  inline?: boolean;
}) {
  const settings = useSettings(store);
  const p = (settings.prowlarr || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('prowlarr', key, value);
  const test = useConnectionTest('prowlarr');
  const jackettTest = useConnectionTest('jackett');
  const j = (settings.jackett || {}) as Record<string, unknown>;
  const setJackett = (key: string, value: unknown) => store.set('jackett', key, value);
  const jackettKey = str(j.api_key);
  const sheetDot = useModelDot(model, 'prowlarr');
  const routing = useDownloadRouting(routingStore);
  const key = str(p.api_key);
  const [list, setList] = useState<
    | null
    | { state: 'loading' }
    | { state: 'error'; text: string }
    | { state: 'empty' }
    | { state: 'rows'; rows: Indexer[] }
  >(null);

  const globalIds = parseIndexerIds(str(p.indexer_ids));
  const restricted = globalIds.length > 0;
  const globalSet = new Set(globalIds);

  function toggleGlobalIndexer(id: number, allRows: Indexer[]) {
    const enabledIds = allRows
      .filter((r) => r.enable !== false)
      .map((r) => Number(r.id))
      .filter((n) => Number.isFinite(n) && n > 0);
    let next: number[];
    if (!restricted) {
      // Switching from "all enabled" to restricting: keep every enabled indexer except this one
      next = enabledIds.filter((n) => n !== id);
    } else if (globalSet.has(id)) {
      next = globalIds.filter((n) => n !== id);
    } else {
      next = [...globalIds, id];
      // If every enabled indexer is now selected, clear restriction back to "all"
      if (enabledIds.length > 0 && enabledIds.every((n) => next.includes(n))) next = [];
    }
    set('indexer_ids', formatIndexerIds(next));
  }

  async function loadIndexers() {
    setList({ state: 'loading' });
    try {
      const data = await json('/api/prowlarr/indexers');
      if (!data.success) {
        setList({ state: 'error', text: text(data.error) || 'Prowlarr not configured.' });
        return;
      }
      const rows = Array.isArray(data.indexers) ? (data.indexers as Indexer[]) : [];
      setList(rows.length ? { state: 'rows', rows } : { state: 'empty' });
      // Also hydrate the shared routing store so Library Downloads has names
      void downloadRoutingStore.loadIndexers();
    } catch (error) {
      setList({
        state: 'error',
        text: `Failed to load indexers: ${error instanceof Error ? error.message : String(error)}`,
      });
    }
  }

  /** set one indexer's priority in Prowlarr, then show the list in its new order */
  async function savePriority(
    id: number,
    raw: string,
    was: number | undefined,
    source: Indexer['source'],
  ) {
    const value = Number(raw);
    if (!Number.isInteger(value) || value === (was ?? 25)) return;
    if (value < 1 || value > 50) {
      toast('Priority is a number from 1 to 50', 'error');
      return;
    }
    try {
      const data = await json(`/api/prowlarr/indexers/${id}/priority`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ priority: value }),
      });
      if (!data.success) {
        toast(
          text(data.error) ||
            (source === 'jackett' ? "Couldn't save the priority" : 'Prowlarr refused the change'),
          'error',
        );
        return;
      }
      setList((cur) =>
        cur?.state === 'rows'
          ? {
              state: 'rows',
              rows: cur.rows.map((r) => (Number(r.id) === id ? { ...r, priority: value } : r)),
            }
          : cur,
      );
      toast(source === 'jackett' ? 'Priority saved' : 'Priority saved in Prowlarr', 'success');
    } catch (error) {
      toast(`Couldn't save: ${error instanceof Error ? error.message : String(error)}`, 'error');
    }
  }

  // Sync shared store's indexers if already loaded elsewhere
  const effectiveRows =
    list?.state === 'rows'
      ? list.rows
      : !list && routing.indexers && routing.indexers.length
        ? routing.indexers
        : null;

  const conflicts = findIndexerConflicts(
    routing.libraries,
    globalIds,
    effectiveRows
      ? effectiveRows
          .map((r) => ({
            id: Number(r.id),
            name: text(r.name) || `Indexer ${text(r.id)}`,
            protocol: text(r.protocol),
          }))
          .filter((r) => Number.isFinite(r.id) && r.id > 0)
      : routing.indexers,
  );

  let indexers: ReactNode;
  if (list?.state === 'loading') {
    indexers = <FieldNote>Loading…</FieldNote>;
  } else if (list?.state === 'error') {
    indexers = <StatusWords tone="bad">{list.text}</StatusWords>;
  } else if (list?.state === 'empty') {
    indexers = (
      <FieldNote>No indexers in Prowlarr or Jackett yet. Add some there, under Indexers.</FieldNote>
    );
  } else if (effectiveRows && effectiveRows.length) {
    // Prowlarr's order (#2858): priority 1 first, then the name
    const ordered = [...effectiveRows].sort(
      (a, b) =>
        (a.priority ?? 25) - (b.priority ?? 25) ||
        text(a.name).localeCompare(text(b.name), undefined, { sensitivity: 'base' }),
    );
    indexers = ordered.map((idx, i) => {
      const numId = Number(idx.id);
      const allowed = !restricted || globalSet.has(numId);
      const usedBy = Number.isFinite(numId) ? librariesUsingIndexer(numId, routing.libraries) : [];
      return (
        <Item key={`${text(idx.id)}-${i}`} off={!idx.enable || !allowed} data-indexer="">
          {inline && Number.isFinite(numId) && numId > 0 ? (
            <input
              type="checkbox"
              checked={allowed}
              disabled={!idx.enable}
              aria-label={`Allow ${text(idx.name) || `Indexer ${numId}`} globally`}
              onChange={() => toggleGlobalIndexer(numId, effectiveRows)}
            />
          ) : null}
          <span className={itemClass.dim}>#{text(idx.id)}</span>
          <span className={itemClass.main}>{text(idx.name)}</span>
          {idx.privacy ? <span className={itemClass.dim}>{idx.privacy}</span> : null}
          <span className={itemClass.dim}>{idx.protocol === 'usenet' ? 'Usenet' : 'Torrent'}</span>
          {idx.source === 'jackett' ? (
            <span className={itemClass.dim} data-indexer-source="jackett">
              Jackett
            </span>
          ) : null}
          {list?.state === 'rows' && Number.isFinite(numId) && numId > 0 ? (
            <label
              className={itemClass.dim}
              data-indexer-priority=""
              title={
                idx.source === 'jackett'
                  ? 'Priority: 1 is searched first, and wins a tie between two equal releases. Jackett has no priority of its own, so SoulSync keeps it.'
                  : "Prowlarr's priority: 1 is searched first, and wins a tie between two equal releases. Saved in Prowlarr."
              }
            >
              Priority{' '}
              <input
                key={`${numId}-${idx.priority ?? 25}`}
                type="number"
                min={1}
                max={50}
                defaultValue={idx.priority ?? 25}
                aria-label={`Priority of ${text(idx.name) || `Indexer ${numId}`}`}
                style={{ width: '4.5em' }}
                onBlur={(event) =>
                  void savePriority(numId, event.currentTarget.value, idx.priority, idx.source)
                }
                onKeyDown={(event) => {
                  if (event.key === 'Enter') event.currentTarget.blur();
                }}
              />
            </label>
          ) : null}
          {inline && usedBy.length > 0 ? (
            <span className={itemClass.cells}>
              {usedBy.map((lib) => (
                <Tag key={lib.key}>{lib.name}</Tag>
              ))}
            </span>
          ) : null}
          {idx.resting_until ? (
            <span
              className={itemClass.dim}
              data-indexer-resting=""
              title="It turned down a download (too many for now). SoulSync asks the other indexers until then."
            >
              resting until {restingClock(idx.resting_until)}
            </span>
          ) : null}
        </Item>
      );
    });
  } else {
    indexers = (
      <FieldNote>
        Test and load indexers to see the indexers SoulSync can search through Prowlarr and Jackett.
      </FieldNote>
    );
  }

  const connectionFields = (
    <>
      <SheetField
        label="Prowlarr URL"
        htmlFor="prowlarr-url"
        help="The full address of your Prowlarr, for example http://192.168.1.100:9696."
        more={
          <>
            Prowlarr keeps your usenet and torrent indexers in one place. SoulSync searches every
            indexer at once through it, for the Torrent and Usenet sources. No Prowlarr yet? Get it
            from <code>prowlarr.com</code> (or your *arr stack), point it at your indexers, then
            point SoulSync at Prowlarr.
          </>
        }
      >
        <TextField
          full
          id="prowlarr-url"
          placeholder="http://localhost:9696"
          value={str(p.url)}
          onChange={(event) => set('url', event.target.value)}
        />
      </SheetField>
      <SheetField
        label="API key"
        htmlFor="prowlarr-api-key"
        help={secretNote(key, 'In Prowlarr: Settings, General, Security, API Key.')}
      >
        <SecretField
          id="prowlarr-api-key"
          placeholder="Your Prowlarr API key"
          value={key}
          onChange={(value) => set('api_key', value)}
        />
      </SheetField>
      <SheetField
        label="FlareSolverr URL"
        htmlFor="flaresolverr-url"
        help="For the sites behind a browser check: EXT.to (Fresh Releases and its search) and Beatport when it blocks."
        more="FlareSolverr, or a compatible solver such as Byparr, opens those pages in a real browser. Often the same one your Prowlarr uses for its Cloudflare-protected indexers."
      >
        <TextField
          full
          id="flaresolverr-url"
          placeholder="http://localhost:8191"
          value={str((settings.flaresolverr as Record<string, unknown> | undefined)?.url)}
          onChange={(event) => store.set('flaresolverr', 'url', event.target.value)}
        />
      </SheetField>
    </>
  );

  // #2860: Jackett beside Prowlarr. Its torrent indexers join the list below
  // and every torrent search, music, video, audiobooks and games
  const jackettFields = (
    <>
      <SheetField
        label="Jackett URL"
        htmlFor="jackett-url"
        help="The full address of your Jackett, for example http://192.168.1.100:9117. Use it instead of Prowlarr, or as well."
        more="Jackett's torrent indexers are searched next to Prowlarr's, with the same pacing and the same indexer picks below. Jackett has no usenet, so usenet stays Prowlarr's."
      >
        <TextField
          full
          id="jackett-url"
          placeholder="http://localhost:9117"
          value={str(j.url)}
          onChange={(event) => setJackett('url', event.target.value)}
        />
      </SheetField>
      <SheetField
        label="Jackett API key"
        htmlFor="jackett-api-key"
        help={secretNote(jackettKey, 'At the top of the Jackett page, API Key.')}
      >
        <SecretField
          id="jackett-api-key"
          placeholder="Your Jackett API key"
          value={jackettKey}
          onChange={(value) => setJackett('api_key', value)}
        />
      </SheetField>
      <ActionRow label="Connection" help="Tests Jackett, then lists its indexers below.">
        <StatusWords id="jackett-connection-status" tone={jackettTest.status.tone} live>
          {jackettTest.status.text}
        </StatusWords>
        <Btn
          id="jackett-test-btn"
          small
          onClick={() => void jackettTest.run(() => void loadIndexers())}
        >
          Test and load Jackett indexers
        </Btn>
      </ActionRow>
    </>
  );

  const indexersBlock = (
    <>
      <ActionRow
        label="Indexers"
        help={
          inline
            ? restricted
              ? `Restricted globally to ${globalIds.length} indexer${globalIds.length === 1 ? '' : 's'}. Tick or untick indexers below by name.`
              : 'Searching all enabled indexers. Untick any indexer below to restrict globally.'
            : 'Tests the connection, then lists what Prowlarr searches.'
        }
      >
        <StatusWords id="prowlarr-connection-status" tone={test.status.tone} live>
          {test.status.text}
        </StatusWords>
        {inline && restricted ? (
          <Btn small kind="ghost" onClick={() => set('indexer_ids', '')}>
            Allow all
          </Btn>
        ) : null}
        <Btn id="prowlarr-test-btn" small onClick={() => void test.run(() => void loadIndexers())}>
          Test and load indexers
        </Btn>
        <Btn
          id="prowlarr-refresh-indexers-btn"
          small
          kind="ghost"
          onClick={() => void loadIndexers()}
        >
          Refresh Indexer List
        </Btn>
      </ActionRow>
      {inline && conflicts.length > 0 ? (
        <Note>
          <strong>Global restriction blocks library indexers:</strong>{' '}
          {conflicts.map((c) => `${c.libraryName} selects ${c.blockedNames.join(', ')}`).join('; ')}
          . Allow those indexers above or update the library in Library Downloads.
        </Note>
      ) : null}
      <Items id="prowlarr-indexer-list">{indexers}</Items>
    </>
  );

  const searchingBlock = (
    <>
      {/* #2061: the pacing was always there (core/prowlarr_throttle.py), with
          no way to turn it down for a strict tracker. ?? not ||: 0 is off */}
      <Row
        field
        label="Seconds between searches"
        htmlFor="prowlarr-search-min-gap"
        help="The shortest wait between two searches sent to Prowlarr, music and video together. Default 2. Raise it if a tracker answers 429 Too Many Requests or Prowlarr marks an indexer unhealthy: a tracker that asks for 11 seconds wants 12 or more here. 0 turns the wait off."
      >
        <DraftNumber
          store={store}
          id="prowlarr-search-min-gap"
          unit="seconds"
          min="0"
          max="600"
          step="0.5"
          placeholder="2"
          value={text(p.search_min_gap_seconds ?? 2)}
          save={(raw) => set('search_min_gap_seconds', float(raw, 2))}
        />
      </Row>
      <Row
        field
        label="Searches per minute, at most"
        htmlFor="prowlarr-max-searches-per-minute"
        help="A ceiling on top of the wait above, so a long Wishlist run cannot keep up a fast pace for hours. Default 20. 0 turns the ceiling off. A search you start by hand waits its turn behind background searches."
      >
        <DraftNumber
          store={store}
          id="prowlarr-max-searches-per-minute"
          unit="a minute"
          min="0"
          max="600"
          step="1"
          placeholder="20"
          value={text(p.max_searches_per_minute ?? 20)}
          save={(raw) => set('max_searches_per_minute', integer(raw, 20))}
        />
      </Row>
      <More count={1} names="global indexer ID allowlist">
        <SheetField
          label="Restrict to indexer IDs (optional)"
          htmlFor="prowlarr-indexer-ids"
          help="Comma-separated Prowlarr indexer IDs. Synced with the checkboxes above. Leave blank to search every enabled indexer."
        >
          <TextField
            full
            id="prowlarr-indexer-ids"
            placeholder="e.g. 1,3,7 (blank = all enabled indexers)"
            value={str(p.indexer_ids)}
            onChange={(event) => set('indexer_ids', event.target.value)}
          />
        </SheetField>
      </More>
    </>
  );

  return (
    <Panel id="prowlarr-settings-container" inline={inline}>
      <StatusDot id="prowlarr-status-dot" dot={test.dot !== 'unknown' ? test.dot : sheetDot} />
      {inline ? (
        <>
          <Card
            title="Prowlarr connection"
            hint="Shared indexer hub searched by Torrent and Usenet across Music, Video and Audiobooks"
          >
            {connectionFields}
          </Card>
          <Card
            title="Jackett connection"
            hint="Optional: torrent indexers from Jackett, searched alongside Prowlarr's"
          >
            {jackettFields}
          </Card>
          <Card
            title="Available indexers"
            hint="Pick indexers by name to restrict globally, and see which libraries target each one"
          >
            {indexersBlock}
          </Card>
          <Card
            title="Search pacing and restrictions"
            hint="Shared rate limits across all media types, plus the distinction between indexer IDs and category IDs"
          >
            {searchingBlock}
            <Row
              stack
              label="Indexer IDs vs Search Category IDs"
              help="Indexer IDs (like #3) choose which sites Prowlarr queries. Search Category IDs (Newznab codes like 2000 Movies, 3000 Music, 3030 Audiobooks, 5000 TV) choose which section of those sites is searched and are set per library under Library Downloads."
            >
              <Note info>
                Global indexer restrictions above apply to every library. If a library picks
                specific indexers under <strong>Library Downloads</strong>, only indexers permitted
                by both lists are searched.
              </Note>
            </Row>
          </Card>
        </>
      ) : (
        <>
          <SheetGroup title="Connection" />
          {connectionFields}
          <SheetGroup title="Jackett" />
          {jackettFields}
          <SheetGroup title="Indexers" />
          {indexersBlock}
          <SheetGroup title="Searching" />
          {searchingBlock}
        </>
      )}
    </Panel>
  );
}

// ── the torrent client ──

/** a client's category: what is typed stays on screen (emptied, it stays
 *  empty while the next one is typed); blank saves the default, as _cfgStr's
 *  fallback did. a settings load shows the stored one again */
function CategoryInput({
  id,
  store,
  value,
  save,
}: {
  id: string;
  store: SettingsStore;
  value: string;
  save: (value: string) => void;
}) {
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);
  const draft = useDraft(value, (raw) => save(raw || 'soulsync'));
  useEffect(() => draft.reset(), [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <TextField
      full
      id={id}
      placeholder="soulsync"
      value={draft.value}
      onChange={(event) => draft.onChange(event.target.value)}
    />
  );
}

export function TorrentPanel({
  store,
  model = sourcesModel,
}: {
  store: SettingsStore;
  model?: SourcesModel;
}) {
  const settings = useSettings(store);
  const t = (settings.torrent_client || {}) as Record<string, unknown>;
  const d = (settings.download_source || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('torrent_client', key, value);
  const setSource = (key: string, value: unknown) => store.set('download_source', key, value);
  const dot = useModelDot(model, 'torrent');
  const password = str(t.password);

  return (
    <Panel id="torrent-client-settings-container">
      <StatusDot id="torrent-client-status-dot" dot={dot} />
      <SheetGroup title="Connection" />
      <SheetField
        label="Name"
        htmlFor="torrent-client-name"
        help="Optional descriptive name for your default torrent client, such as Main qBittorrent."
      >
        <TextField
          full
          id="torrent-client-name"
          placeholder="Default torrent client"
          value={str(t.name)}
          onChange={(event) => set('name', event.target.value)}
        />
      </SheetField>
      <SheetField
        label="Client"
        htmlFor="torrent-client-type"
        more="Where SoulSync sends torrents once Prowlarr finds them. Add the address of the client's WebUI, sign in if it asks, and Test connection."
      >
        <Select
          id="torrent-client-type"
          value={str(t.type, 'qbittorrent')}
          onChange={(event) => set('type', event.target.value || 'qbittorrent')}
          options={[
            { value: 'qbittorrent', label: 'qBittorrent' },
            { value: 'transmission', label: 'Transmission' },
            { value: 'deluge', label: 'Deluge 2.x' },
            { value: 'aria2', label: 'Aria2 (RPC)' },
          ]}
        />
        <FieldNote id="torrent-client-help">
          qBittorrent: WebUI port (default 8080). Transmission: RPC port (default 9091). Deluge:
          WebUI port (default 8112). Aria2: RPC port (default 6800); leave Username blank and put
          your <code>--rpc-secret</code> in Password.
        </FieldNote>
      </SheetField>
      <SheetField label="WebUI URL" htmlFor="torrent-client-url">
        <TextField
          full
          id="torrent-client-url"
          placeholder="http://localhost:8080"
          value={str(t.url)}
          onChange={(event) => set('url', event.target.value)}
        />
      </SheetField>
      <SheetField
        label="Username"
        htmlFor="torrent-client-username"
        id="torrent-client-username-group"
        help="qBittorrent and Transmission use a username and password. Deluge uses the password only."
      >
        <TextField
          full
          id="torrent-client-username"
          placeholder="leave blank if WebUI doesn't require auth"
          value={str(t.username)}
          onChange={(event) => set('username', event.target.value)}
        />
      </SheetField>
      <SheetField label="Password" htmlFor="torrent-client-password" help={secretNote(password)}>
        <SecretField
          id="torrent-client-password"
          placeholder="WebUI password"
          value={password}
          onChange={(value) => set('password', value)}
        />
      </SheetField>

      <SheetGroup title="Where it puts things" />
      <SheetField
        label="Category or label"
        htmlFor="torrent-client-category"
        help="Default category/label for torrents unless a library overrides it in Library Downloads. Deluge needs the Label plugin."
      >
        <CategoryInput
          id="torrent-client-category"
          store={store}
          value={str(t.category, 'soulsync')}
          save={(value) => set('category', value)}
        />
      </SheetField>
      <SheetField
        label="Save path (optional)"
        htmlFor="torrent-client-save-path"
        help="Where the torrent client writes downloads, as the client sees it. Empty uses the client's own default."
      >
        <TextField
          full
          mono
          id="torrent-client-save-path"
          placeholder="leave blank to use the client's default"
          value={str(t.save_path)}
          onChange={(event) => set('save_path', event.target.value)}
        />
      </SheetField>
      <SheetField
        label="Completed downloads folder, as SoulSync sees it (optional)"
        htmlFor="torrent-download-path"
        help="Where SoulSync reads finished torrents in its own container path when different from the client's path."
        more={
          <>
            Where <strong>SoulSync</strong> can read finished torrents, in its own in-container
            path. Set it when your client saves to a category folder (a &ldquo;Music&rdquo; category
            at <code>/data/downloads/music</code>) that is mounted here at a different path.
            SoulSync finds the release by name under this folder. Blank uses the Soulseek download
            folder and the music library folder.
          </>
        }
      >
        <TextField
          full
          mono
          id="torrent-download-path"
          placeholder="leave blank for the shared-volume default"
          value={str(d.torrent_download_path)}
          onChange={(event) => setSource('torrent_download_path', event.target.value)}
        />
      </SheetField>
      <Row
        label="Start the torrents SoulSync adds"
        htmlFor="torrent-client-start-torrents"
        help="qBittorrent only. Turn it on if your qBittorrent adds torrents stopped, or stops them once the metadata is in. SoulSync's torrents then start anyway, and what other apps add keeps your qBittorrent setting."
      >
        <Switch
          id="torrent-client-start-torrents"
          checked={t.start_torrents === true}
          onChange={(event) => set('start_torrents', event.target.checked)}
        />
      </Row>
      <FieldNote>
        Seeding goals, minimum seeders, and stall rules live under <strong>Policies</strong>.
        Per-library categories and paths live under <strong>Library Downloads</strong>.
      </FieldNote>
    </Panel>
  );
}

// ── shared & per-media torrent/usenet policy blocks (rendered on Downloads > Policies) ──

/** Shared torrent safety rules: minimum seeders, stall timeout & action */
export function TorrentSafetyPolicies({ store }: { store: SettingsStore }) {
  const settings = useSettings(store);
  const d = (settings.download_source || {}) as Record<string, unknown>;
  const setSource = (key: string, value: unknown) => store.set('download_source', key, value);
  const stall = d.torrent_stall_timeout_seconds;
  const minSeeders = d.torrent_min_seeders;

  return (
    <>
      <Row
        field
        label="Minimum seeders"
        htmlFor="torrent-min-seeders"
        help="Skip a release with fewer seeders than this instead of waiting on something nobody is serving. A release that reports no seeder count (usenet, and indexers that leave it out) is never skipped. 0 turns it off."
      >
        <DraftNumber
          store={store}
          id="torrent-min-seeders"
          min="0"
          step="1"
          placeholder="1"
          value={text(minSeeders === undefined || minSeeders === null ? 1 : Number(minSeeders))}
          // #1139: blank or junk is 1; 0 stays 0 (gate off)
          save={(raw) => {
            const n = parseInt(raw, 10);
            setSource('torrent_min_seeders', Number.isFinite(n) && n >= 0 ? n : 1);
          }}
        />
      </Row>
      <Row
        field
        label="Stalled torrent timeout"
        htmlFor="torrent-stall-timeout"
        help="Give up on a torrent that makes no download progress for this long."
        more={
          <>
            Give up on a torrent that makes <strong>no download progress</strong> for this long: a
            dead magnet stuck on &ldquo;downloading metadata&rdquo;, or a swarm with no seeders.
            Without it, a dud torrent holds a download slot for the full 6-hour limit.{' '}
            <strong>0 turns it off</strong> (wait the full limit).
          </>
        }
      >
        <DraftNumber
          store={store}
          id="torrent-stall-timeout"
          unit="minutes"
          min="0"
          step="1"
          placeholder="10"
          // stored in seconds, shown in minutes
          value={text(stall === undefined || stall === null ? 10 : Math.round(Number(stall) / 60))}
          save={(raw) => {
            const m = parseInt(raw, 10);
            setSource(
              'torrent_stall_timeout_seconds',
              (Number.isFinite(m) && m >= 0 ? m : 10) * 60,
            );
          }}
        />
      </Row>
      <Row
        field
        label="When a torrent stalls"
        htmlFor="torrent-stall-action"
        help="Abandon frees the slot so the next source can try; it and its partial data are removed and the download fails. Pause keeps the torrent in your client so you can look at it or resume it yourself."
      >
        <Select
          id="torrent-stall-action"
          value={str(d.torrent_stall_action, 'abandon')}
          onChange={(event) => setSource('torrent_stall_action', event.target.value || 'abandon')}
          options={[
            { value: 'abandon', label: 'Abandon and remove it' },
            { value: 'pause', label: 'Pause it in the client' },
          ]}
        />
      </Row>
    </>
  );
}

/** Music torrent seeding & retention goals */
export function MusicSeedingPolicies({ store }: { store: SettingsStore }) {
  const settings = useSettings(store);
  const t = (settings.torrent_client || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('torrent_client', key, value);

  return (
    <div id="music-seeding-goals">
      <Row
        field
        label="Seed until a ratio of"
        htmlFor="music-seed-ratio"
        help="Remove a finished music torrent once it reaches this ratio or the hours below, whichever comes first."
        more={SEED_MORE}
      >
        <DraftNumber
          store={store}
          id="music-seed-ratio"
          min="0"
          step="0.1"
          placeholder="0"
          value={text(t.seed_ratio_goal ?? 0)}
          save={(raw) => set('seed_ratio_goal', float(raw, 0))}
        />
      </Row>
      <Row field sub label="Or hours seeded" htmlFor="music-seed-hours">
        <DraftNumber
          store={store}
          id="music-seed-hours"
          unit="hours"
          min="0"
          step="1"
          placeholder="0"
          value={text(t.seed_time_goal_hours ?? 0)}
          save={(raw) => set('seed_time_goal_hours', integer(raw, 0))}
        />
      </Row>
      <Row sub label="Also delete the client's copy" htmlFor="music-seed-remove-data">
        <Switch
          id="music-seed-remove-data"
          checked={t.seed_remove_data !== false}
          onChange={(event) => set('seed_remove_data', event.target.checked)}
        />
      </Row>
      <Row field sub label="Enforced by" htmlFor="music-seed-mode">
        <Select
          id="music-seed-mode"
          value={str(t.seed_mode, 'soulsync')}
          onChange={(event) => set('seed_mode', event.target.value || 'soulsync')}
          options={SEED_MODES}
        />
      </Row>
    </div>
  );
}

/** Music Usenet post-import cleanup */
export function MusicUsenetPolicy({ store }: { store: SettingsStore }) {
  const settings = useSettings(store);
  const u = (settings.usenet_client || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('usenet_client', key, value);

  return (
    <Row
      field
      id="music-usenet-remove-completed-group"
      label="When a download has imported"
      htmlFor="music-usenet-remove-completed"
      help="Music grabs copy the audio out, so without this the whole release stays in your client's completed folder. Only downloads SoulSync has imported are touched: an album goes once every track in it imported, and a failed or unmatched download stays for you."
    >
      <Select
        id="music-usenet-remove-completed"
        value={str(u.remove_completed, 'off')}
        onChange={(event) => set('remove_completed', event.target.value || 'off')}
        options={USENET_REMOVE}
      />
    </Row>
  );
}

/** Audiobook torrent seeding & retention policies (#2415) */
export function AudiobookSeedingPolicies({ store }: { store: SettingsStore }) {
  const settings = useSettings(store);
  const ab = (settings.audiobooks || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('audiobooks', key, value);

  return (
    <div id="audiobook-seeding-goals">
      <Row
        field
        label="Seed until a ratio of"
        htmlFor="audiobook-seed-ratio"
        help="Default 0 (seed indefinitely) to protect private audiobook trackers with strict hit-and-run rules."
        more={SEED_MORE}
      >
        <DraftNumber
          store={store}
          id="audiobook-seed-ratio"
          min="0"
          step="0.1"
          placeholder="0"
          value={text(ab.seed_ratio_goal ?? 0)}
          save={(raw) => set('seed_ratio_goal', float(raw, 0))}
        />
      </Row>
      <Row field sub label="Or hours seeded" htmlFor="audiobook-seed-hours">
        <DraftNumber
          store={store}
          id="audiobook-seed-hours"
          unit="hours"
          min="0"
          step="1"
          placeholder="0"
          value={text(ab.seed_time_goal_hours ?? 0)}
          save={(raw) => set('seed_time_goal_hours', integer(raw, 0))}
        />
      </Row>
      <Row sub label="Also delete the client's copy" htmlFor="audiobook-seed-remove-data">
        <Switch
          id="audiobook-seed-remove-data"
          checked={ab.seed_remove_data !== false}
          onChange={(event) => set('seed_remove_data', event.target.checked)}
        />
      </Row>
      <Row field sub label="Enforced by" htmlFor="audiobook-seed-mode">
        <Select
          id="audiobook-seed-mode"
          value={str(ab.seed_mode, 'soulsync')}
          onChange={(event) => set('seed_mode', event.target.value || 'soulsync')}
          options={SEED_MODES}
        />
      </Row>
    </div>
  );
}

/** Audiobook Usenet post-import cleanup (#2415) */
export function AudiobookUsenetPolicy({ store }: { store: SettingsStore }) {
  const settings = useSettings(store);
  const ab = (settings.audiobooks || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('audiobooks', key, value);

  return (
    <Row
      field
      id="audiobook-usenet-remove-completed-group"
      label="When a book has imported"
      htmlFor="audiobook-usenet-remove-completed"
      help="Audiobooks are copied into your library on import. Leave this off to keep jobs in your client, or clean them up once imported cleanly."
    >
      <Select
        id="audiobook-usenet-remove-completed"
        value={str(ab.usenet_remove_completed, 'off')}
        onChange={(event) => set('usenet_remove_completed', event.target.value || 'off')}
        options={USENET_REMOVE}
      />
    </Row>
  );
}

// ── the usenet client ──

export function UsenetPanel({
  store,
  model = sourcesModel,
}: {
  store: SettingsStore;
  model?: SourcesModel;
}) {
  const settings = useSettings(store);
  const u = (settings.usenet_client || {}) as Record<string, unknown>;
  const d = (settings.download_source || {}) as Record<string, unknown>;
  const set = (key: string, value: unknown) => store.set('usenet_client', key, value);
  const dot = useModelDot(model, 'usenet');
  const type = str(u.type, 'sabnzbd');
  const key = str(u.api_key);
  const password = str(u.password);

  return (
    <Panel id="usenet-client-settings-container">
      <StatusDot id="usenet-client-status-dot" dot={dot} />
      <SheetGroup title="Connection" />
      <SheetField
        label="Name"
        htmlFor="usenet-client-name"
        help="Optional descriptive name for your default usenet client, such as Main SABnzbd."
      >
        <TextField
          full
          id="usenet-client-name"
          placeholder="Default usenet client"
          value={str(u.name)}
          onChange={(event) => set('name', event.target.value)}
        />
      </SheetField>
      <SheetField
        label="Client"
        htmlFor="usenet-client-type"
        help="SABnzbd: default WebUI port 8080. NZBGet: default WebUI port 6789."
        more="Where SoulSync sends NZBs once Prowlarr finds them. Pick one usenet downloader. SABnzbd signs in with an API key; NZBGet with a username and password."
      >
        <Select
          id="usenet-client-type"
          value={type}
          onChange={(event) => set('type', event.target.value || 'sabnzbd')}
          options={[
            { value: 'sabnzbd', label: 'SABnzbd' },
            { value: 'nzbget', label: 'NZBGet' },
          ]}
        />
      </SheetField>
      <SheetField label="WebUI URL" htmlFor="usenet-client-url">
        <TextField
          full
          id="usenet-client-url"
          placeholder="http://localhost:8080"
          value={str(u.url)}
          onChange={(event) => set('url', event.target.value)}
        />
      </SheetField>
      {/* SABnzbd signs in with a key, NZBGet with a login */}
      <SheetField
        label="API key"
        htmlFor="usenet-client-api-key"
        id="usenet-apikey-group"
        hidden={type !== 'sabnzbd'}
        help={secretNote(key, 'In SABnzbd: Config, General, API Key. SABnzbd only.')}
      >
        <SecretField
          id="usenet-client-api-key"
          placeholder="SABnzbd API key"
          value={key}
          onChange={(value) => set('api_key', value)}
        />
      </SheetField>
      <SheetField
        label="Username"
        htmlFor="usenet-client-username"
        id="usenet-username-group"
        hidden={type === 'sabnzbd'}
      >
        <TextField
          full
          id="usenet-client-username"
          placeholder="NZBGet WebUI username"
          value={str(u.username)}
          onChange={(event) => set('username', event.target.value)}
        />
      </SheetField>
      <SheetField
        label="Password"
        htmlFor="usenet-client-password"
        id="usenet-password-group"
        hidden={type === 'sabnzbd'}
        help={secretNote(password)}
      >
        <SecretField
          id="usenet-client-password"
          placeholder="NZBGet WebUI password"
          value={password}
          onChange={(value) => set('password', value)}
        />
      </SheetField>

      <SheetGroup title="Where it puts things" />
      <SheetField
        label="Category or label"
        htmlFor="usenet-client-category"
        help="Default category for NZBs unless a library overrides it in Library Downloads."
      >
        <CategoryInput
          id="usenet-client-category"
          store={store}
          value={str(u.category, 'soulsync')}
          save={(value) => set('category', value)}
        />
      </SheetField>
      <SheetField
        label="Completed downloads folder, as SoulSync sees it (optional)"
        htmlFor="usenet-download-path"
        help="Where SoulSync reads finished NZB downloads in its own container path when different from the client's path."
        more={
          <>
            Where <strong>SoulSync</strong> can read finished NZB downloads, in its own in-container
            path. Set it when SABnzbd or NZBGet writes that category to a folder (
            <code>/data/downloads/music</code>) mounted here at a different path. SoulSync finds the
            release by name under this folder. Blank uses the Soulseek download folder and the music
            library folder.
          </>
        }
      >
        <TextField
          full
          mono
          id="usenet-download-path"
          placeholder="leave blank for the shared-volume default"
          value={str(d.usenet_download_path)}
          onChange={(event) =>
            store.set('download_source', 'usenet_download_path', event.target.value)
          }
        />
      </SheetField>
      <FieldNote>
        Post-import cleanup rules live under <strong>Policies</strong>. Per-library categories and
        paths live under <strong>Library Downloads</strong>.
      </FieldNote>
    </Panel>
  );
}

// ── YouTube ──

/** Chromium browsers seal their cookies with App-Bound Encryption on
 *  Windows, which yt-dlp cannot read (yt-dlp issue 10927) */
const ABE_BROWSERS = ['chrome', 'edge', 'brave', 'opera', 'vivaldi', 'chromium'];
const COOKIE_BROWSERS: Array<[string, string]> = [
  ['', 'None (No cookies)'],
  ['chrome', 'Chrome'],
  ['firefox', 'Firefox'],
  ['edge', 'Edge'],
  ['brave', 'Brave'],
  ['opera', 'Opera'],
  ['safari', 'Safari'],
  ['custom', 'Paste cookies.txt (server / Docker)'],
];

interface YtdlpState {
  installed: string;
  installedWarn: boolean;
  latest: string;
  latestWarn: boolean;
  /** a newer build the daily check got ready for the next start */
  staged: string;
  badge: { hidden: boolean; title: string };
}

const YTDLP_LOADING: YtdlpState = {
  installed: 'Loading...',
  installedWarn: false,
  latest: 'Loading...',
  latestWarn: false,
  staged: '',
  badge: { hidden: true, title: '' },
};

export function YoutubePanel({
  store,
  model = sourcesModel,
  opened,
  active,
}: {
  store: SettingsStore;
  model?: SourcesModel;
  opened: number;
  active: boolean;
}) {
  const settings = useSettings(store);
  const y = (settings.youtube || {}) as Record<string, unknown>;
  const d = (settings.download_source || {}) as Record<string, unknown>;
  const env = (settings._environment || {}) as Record<string, unknown>;
  const windows = !!env.windows;
  const set = (key: string, value: unknown) => store.set('youtube', key, value);

  const browser = str(y.cookies_browser);
  const transcode = y.transcode !== false;
  const codec = str(y.transcode_codec, 'mp3');
  const rawBitrate = str(y.transcode_bitrate, '320');
  // Opus tops out at 256 kbps: 320 is greyed out and falls to 256
  const bitrate = codec === 'opus' && rawBitrate === '320' ? '256' : rawBitrate;
  const [paste, setPaste] = useState('');

  // ── yt-dlp ──
  const channel = str(y.ytdlp_channel, 'nightly');
  const [ytdlp, setYtdlp] = useState<YtdlpState>(YTDLP_LOADING);
  const [updating, setUpdating] = useState(false);
  const [update, setUpdate] = useState<{ text: string; tone: Tone } | null>(null);
  const [detail, setDetail] = useState('');
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);

  async function loadYtdlp() {
    setYtdlp((s) => ({ ...s, installed: 'Loading...', latest: 'Loading...' }));
    try {
      const data = await json('/api/ytdlp/status?channel=' + encodeURIComponent(channel));
      // after an update the running yt-dlp and the one on disk differ until a
      // restart: say both, or a good update reads as "still behind"
      const pending = !!data.restart_pending;
      setYtdlp({
        installed: pending
          ? `${text(data.installed)} running, ${text(data.on_disk)} installed. Restart to finish.`
          : text(data.installed) || 'Not installed',
        installedWarn: pending,
        // a PyPI outage is not "up to date"
        latest:
          text(data.latest) ||
          (data.lookup_error ? "Couldn't check: no connection to PyPI" : 'Unknown'),
        latestWarn: !!data.behind,
        staged: text(data.staged),
        badge: {
          hidden: !(data.behind || pending),
          title: pending
            ? 'yt-dlp is updated on disk. Restart SoulSync to use it'
            : data.staged
              ? 'A newer yt-dlp is ready. Restart SoulSync to use it'
              : data.behind
                ? 'A newer yt-dlp is available'
                : '',
        },
      });
    } catch (error) {
      setYtdlp((s) => ({ ...s, installed: 'Unknown', latest: 'Unknown' }));
      console.error('yt-dlp status failed:', error);
    }
  }

  // read where it now lives: arriving on Sources, opening YouTube, and for
  // another channel
  useEffect(() => {
    if (active && opened) void loadYtdlp();
  }, [opened, active, channel]); // eslint-disable-line react-hooks/exhaustive-deps
  useOnOpen(model, 'youtube', () => void loadYtdlp());

  async function runUpdate() {
    setUpdating(true);
    setDetail('');
    setUpdate({
      text: 'Installing the newest ' + channel + ' build. This can take a minute...',
      tone: 'idle',
    });
    try {
      const data = await json('/api/ytdlp/update', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ channel }),
      });
      setUpdate({
        text: text(data.message) || (data.success ? 'Done.' : 'Update failed.'),
        tone: data.success ? (data.restart_required ? 'warn' : 'ok') : 'bad',
      });
      // pip's own words: each failure needs a different fix, and they say which
      if (data.detail) setDetail(text(data.detail));
      if (data.success) {
        toast(
          data.restart_required
            ? 'yt-dlp updated. Restart SoulSync to use it'
            : text(data.message) || 'Already up to date',
          data.restart_required ? 'info' : 'success',
        );
      } else {
        toast('yt-dlp update failed. See Settings for details', 'error');
      }
      void loadYtdlp();
    } catch (error) {
      setUpdate({ text: 'Update request failed: ' + String(error), tone: 'bad' });
      toast('yt-dlp update failed', 'error');
    } finally {
      setUpdating(false);
    }
  }

  // each settings load forgets a half-pasted cookie file, as the page reload did
  useEffect(() => setPaste(''), [loads]);

  const abe = windows && ABE_BROWSERS.includes(browser);
  const browserLabel = COOKIE_BROWSERS.find(([v]) => v === browser)?.[1] || browser;

  return (
    <Panel id="youtube-settings-container" model={model}>
      <SheetGroup title="Cookies" />
      <SheetField
        label="Browser cookies"
        htmlFor="youtube-cookies-browser"
        help="Only needed for private playlists, your Liked Music, age-gated videos and Premium audio. Public videos download fine with None."
        more={
          <>
            Only needed for private playlists, your Liked Music, age-gated videos and Premium audio
            qualities. Public videos download fine with <strong>None</strong>. Reading a browser
            only works when that browser is on the same machine as SoulSync, so on a server or in
            Docker choose <strong>Paste cookies.txt</strong>. On Windows, Chrome and the other
            Chromium browsers seal their cookies in a way yt-dlp cannot read at all: use{' '}
            <strong>Firefox</strong> or <strong>Paste cookies.txt</strong>.
          </>
        }
      >
        <Select
          id="youtube-cookies-browser"
          value={browser}
          onChange={(event) => set('cookies_browser', event.target.value)}
        >
          {COOKIE_BROWSERS.map(([value, label]) => (
            <option key={value} value={value}>
              {/* marked, not disabled: a selected disabled option reads as ''
                  and the next save would wipe the setting */}
              {windows && ABE_BROWSERS.includes(value)
                ? `${label} (not supported on Windows)`
                : label}
            </option>
          ))}
        </Select>
      </SheetField>
      <div id="youtube-cookie-abe-warning" role="status" hidden={!abe}>
        {abe ? (
          <Note>
            {`${browserLabel} seals its cookies with App-Bound Encryption on Windows, which yt-dlp cannot read. This will not work. Choose "Paste cookies.txt" instead, or "None" if you only download public videos.`}
          </Note>
        ) : null}
      </div>
      <SheetField
        label="Paste cookies.txt"
        htmlFor="youtube-cookies-paste"
        id="youtube-cookies-paste-group"
        hidden={browser !== 'custom'}
        help="For a server or Docker install with no browser on it. Paste the whole Netscape cookies.txt file."
        more={
          <>
            For server and Docker installs with no local browser. Paste a Netscape/Mozilla{' '}
            <code>cookies.txt</code>. Export it with a "Get cookies.txt LOCALLY" extension and paste
            the whole file: the <code># Netscape HTTP Cookie File</code> header alone is not enough.
            Needed for private playlists like your <strong>Liked Music</strong>, and for Premium
            audio. Cookies expire now and then: paste again if YouTube stops working.
          </>
        }
      >
        <TextArea
          id="youtube-cookies-paste"
          mono
          rows={6}
          // the saved file is never sent back (a secret, kept in a file): say
          // one is there, so a blank save is not mistaken for a wipe
          placeholder={
            y.cookies_file
              ? 'A cookies.txt is saved. Paste again to replace it, or leave blank to keep it.'
              : '# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t...\tNAME\tVALUE'
          }
          value={paste}
          onChange={(event) => {
            setPaste(event.target.value);
            set('cookies_paste', event.target.value);
          }}
        />
      </SheetField>

      <SheetGroup title="Downloading" />
      <Row
        field
        label="Download delay"
        htmlFor="youtube-download-delay"
        help="Time between YouTube downloads, so YouTube does not take SoulSync for a bot. Default 3."
      >
        <DraftNumber
          store={store}
          id="youtube-download-delay"
          unit="seconds"
          min="0"
          max="30"
          step="1"
          placeholder="3"
          value={text(y.download_delay ?? 3)}
          save={(raw) => set('download_delay', parseInt(raw, 10) || 3)}
        />
      </Row>
      <Row
        label="Download whole albums from YouTube Music"
        htmlFor="youtube-album-bundle"
        help="For an album, find the album itself on YouTube Music and download its playlist, instead of searching for each song. Helps with albums whose songs never show up in a song search. The artist and album title must both match; if they don't, SoulSync searches track by track as usual. Some albums need YouTube Music Premium cookies. Off by default."
      >
        {/* #1851: it lives in download_source because the album flow reads it */}
        <Switch
          id="youtube-album-bundle"
          checked={d.youtube_album_bundle === true}
          onChange={(event) =>
            store.set('download_source', 'youtube_album_bundle', event.target.checked)
          }
        />
      </Row>
      <Row
        label="Re-encode YouTube audio"
        htmlFor="youtube-transcode"
        help="YouTube serves Opus or AAC, not FLAC or MP3. With this on, the quality list must include the converted format (default MP3 320). With it off, add Opus or AAC to the list, or turn Fallback on."
      >
        <Switch
          id="youtube-transcode"
          checked={transcode}
          onChange={(event) => set('transcode', event.target.checked)}
        />
      </Row>
      <div id="youtube-transcode-options" hidden={!transcode}>
        <Row field sub label="Codec" htmlFor="youtube-transcode-codec">
          <Select
            id="youtube-transcode-codec"
            value={codec}
            onChange={(event) => {
              const next = event.target.value || 'mp3';
              // the bitrate the field shows goes with it: a stored 320 under Opus
              // shows 256, and the old page's save wrote what it showed
              store.patch('youtube', {
                transcode_codec: next,
                transcode_bitrate: next === 'opus' && bitrate === '320' ? '256' : bitrate,
              });
            }}
            options={[
              { value: 'mp3', label: 'MP3' },
              { value: 'opus', label: 'Opus' },
              { value: 'aac', label: 'AAC (M4A)' },
            ]}
          />
        </Row>
        <Row field sub label="Bitrate" htmlFor="youtube-transcode-bitrate">
          <Select
            id="youtube-transcode-bitrate"
            value={bitrate}
            onChange={(event) => set('transcode_bitrate', event.target.value || '320')}
            options={[
              { value: '320', label: '320 kbps', disabled: codec === 'opus' },
              { value: '256', label: '256 kbps' },
              { value: '192', label: '192 kbps' },
              { value: '128', label: '128 kbps' },
            ]}
          />
        </Row>
      </div>

      {/* the yt-dlp updater lives with YouTube: it is what breaks YouTube
          downloads when it goes stale */}
      <SheetGroup title="yt-dlp">
        <span
          id="ytdlp-hint-badge"
          hidden={ytdlp.badge.hidden}
          title={ytdlp.badge.title || undefined}
        >
          <StatusWords tone="warn">{ytdlp.badge.title ? 'Needs a look' : ''}</StatusWords>
        </span>
      </SheetGroup>
      <Row label="Installed">
        <Value id="ytdlp-installed" tone={ytdlp.installedWarn ? 'warn' : undefined}>
          {ytdlp.installed}
        </Value>
      </Row>
      <Row label="Newest available">
        <Value id="ytdlp-latest" tone={ytdlp.latestWarn ? 'warn' : undefined}>
          {ytdlp.latest}
        </Value>
      </Row>
      <Row
        field
        label="Release channel"
        htmlFor="ytdlp-channel"
        help="YouTube changes how it serves video far more often than yt-dlp cuts a stable release, so nightly is what actually keeps downloads working. Stable is there if you'd rather move slowly."
      >
        <Select
          id="ytdlp-channel"
          value={channel}
          onChange={(event) => set('ytdlp_channel', event.target.value)}
          options={[
            { value: 'nightly', label: 'Nightly (recommended)' },
            { value: 'stable', label: 'Stable' },
          ]}
        />
      </Row>
      <Row
        label="Keep yt-dlp up to date"
        htmlFor="ytdlp-auto-update"
        help="Looks for a newer build once a day and gets it ready. It's used after the next restart, and SoulSync goes back to the one you have if the new one doesn't start. Off by default."
      >
        <Switch
          id="ytdlp-auto-update"
          checked={y.ytdlp_auto_update === true}
          onChange={(event) => set('ytdlp_auto_update', event.target.checked)}
        />
      </Row>
      <Say id="ytdlp-staged" hidden={!ytdlp.staged} tone="ok">
        {ytdlp.staged
          ? `A newer version is ready (${ytdlp.staged}). It's used after the next restart.`
          : null}
      </Say>
      <ActionRow
        label="Update yt-dlp"
        help="When YouTube downloads start failing with 403 Forbidden, an out-of-date yt-dlp is nearly always why. An update takes effect only after you restart SoulSync: the running process keeps the version it loaded at startup."
      >
        <Btn
          id="ytdlp-update-btn"
          small
          busy={updating}
          disabled={updating}
          onClick={() => void runUpdate()}
        >
          {updating ? 'Updating...' : 'Update yt-dlp'}
        </Btn>
      </ActionRow>
      <Say id="ytdlp-status" hidden={!update} tone={update?.tone}>
        {update?.text}
      </Say>
      <Pre id="ytdlp-detail" hidden={!detail}>
        {detail}
      </Pre>
      <SourceCooldown store={store} source="youtube" name="YouTube" model={model} />
    </Panel>
  );
}

/** the panels of the last slots in #source-config-home, by part */
export function MoreSourcePanels({ store, part, opened, active }: SettingsTabProps) {
  if (part === 'youtube') return <YoutubePanel store={store} opened={opened} active={active} />;
  if (part === 'torrent-usenet') {
    return (
      <>
        <TorrentPanel store={store} />
        <UsenetPanel store={store} />
      </>
    );
  }
  if (part === 'prowlarr-torrent-usenet') {
    return (
      <>
        <ProwlarrPanel store={store} />
        <TorrentPanel store={store} />
        <UsenetPanel store={store} />
      </>
    );
  }
  return null;
}

export const MORE_SOURCE_PARTS = ['youtube', 'torrent-usenet', 'prowlarr-torrent-usenet'];
