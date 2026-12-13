/**
 * Player Settings -> Live TV -> Guide data (#2675): whether each guide source
 * refreshes and how far its listings run, which channels found their
 * listings and how, and a way to set a channel's guide id by hand. An admin
 * can tell an import failure from an unmatched channel from listings that
 * ran out, fix it, refresh and see the result, all on one page.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';

import {
  fetchEpgHealth,
  fetchGuideSources,
  saveGuideSources,
  type GuideSources,
  refreshLiveSource,
  setLiveRefreshHours,
  setLiveSourceOffset,
  updateLiveChannel,
  type EpgChannelHealth,
  type EpgHealth,
} from '../../-lib/live';
import p from './settings.module.css';

const HOURS = [3, 6, 12, 24, 48];

function when(ts: number | null): string {
  if (!ts) return 'never';
  const d = new Date(ts * 1000);
  const same = d.toDateString() === new Date().toDateString();
  return same
    ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : d.toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' });
}

function clock(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

function offsetLabel(min: number): string {
  if (!min) return 'No shift';
  const sign = min > 0 ? '+' : '−';
  const abs = Math.abs(min);
  const h = Math.floor(abs / 60);
  const m = abs % 60;
  return `${sign}${h}h${m ? ` ${m}m` : ''}`;
}

const OFFSETS = Array.from({ length: 49 }, (_, i) => (i - 24) * 30);

export function LiveGuideHealth({ version }: { version: number }) {
  const [data, setData] = useState<EpgHealth | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [onlyUnmatched, setOnlyUnmatched] = useState(true);
  const [find, setFind] = useState('');
  const [sources, setSources] = useState<GuideSources | null>(null);

  useEffect(() => {
    void fetchGuideSources()
      .then(setSources)
      .catch(() => setSources(null));
  }, []);

  const load = useCallback(async () => {
    try {
      setData(await fetchEpgHealth());
      setError('');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not read the guide data.');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, version]);

  const channels = useMemo(() => {
    const q = find.trim().toLowerCase();
    return (data?.channels ?? []).filter((c) => {
      if (onlyUnmatched && c.matched_by) return false;
      if (!q) return true;
      return [c.display_name, c.guide_number, c.tvg_id, c.epg_id, c.matched_epg].some((v) =>
        String(v ?? '')
          .toLowerCase()
          .includes(q),
      );
    });
  }, [data, onlyUnmatched, find]);

  const run = async (what: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await what();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'That did not work.');
    } finally {
      await load();
      setBusy(false);
    }
  };

  const refreshAll = () =>
    run(async () => {
      for (const src of data?.sources ?? []) {
        if (src.enabled) await refreshLiveSource(src.id).catch(() => null);
      }
    });

  const setGuideId = (ch: EpgChannelHealth, value: string) =>
    run(() => updateLiveChannel(ch.id, { epg_id: value }));

  if (!data) {
    return (
      <div className={p.card}>
        <div className={p.liveBody}>
          <h3 className={p.liveTitle}>Guide data</h3>
          <p className={p.quiet}>{error || 'Reading the guide data…'}</p>
        </div>
      </div>
    );
  }

  const guideSources = data.sources.filter((s) => s.kind !== 'm3u');
  return (
    <div className={p.card}>
      <div className={p.liveBody}>
        <div className={p.liveHead}>
          <h3 className={p.liveTitle}>Guide data</h3>
          <div className={p.buttons}>
            <label className={p.liveItemMeta}>
              Refresh every{' '}
              <select
                className={p.field}
                aria-label="Refresh the guide every"
                value={data.refresh_hours}
                disabled={busy}
                onChange={(e) => void run(() => setLiveRefreshHours(Number(e.target.value)))}
                data-nav
              >
                {[...new Set([...HOURS, data.refresh_hours])]
                  .sort((a, b) => a - b)
                  .map((h) => (
                    <option key={h} value={h}>
                      {h} hours
                    </option>
                  ))}
              </select>
            </label>
            <button
              type="button"
              className={p.pill}
              disabled={busy}
              onClick={() => void refreshAll()}
              data-nav
            >
              Refresh now
            </button>
          </div>
        </div>
        <p className={p.liveLead}>
          {data.counts.matched} {data.counts.matched === 1 ? 'channel has' : 'channels have'}{' '}
          listings, {data.counts.unmatched} {data.counts.unmatched === 1 ? 'has' : 'have'} none. A
          channel finds its listings by its guide id, then its tvg-id, number or name.
        </p>
        {error ? <p className={p.liveError}>{error}</p> : null}
        {sources ? (
          <div className={p.liveItemText}>
            <span className={p.liveItemName}>In the guide</span>
            <span className={p.liveItemMeta}>
              Hide a source and its channels leave the guide for everyone; it stays set up here.
            </span>
            <div className={p.buttons}>
              {(
                [
                  ['iptv', 'Playlists (M3U)'],
                  ['ota', 'Antenna tuners'],
                  ['generated', "SoulSync's channels"],
                  ['custom', 'Channels people made'],
                ] as [keyof GuideSources, string][]
              ).map(([key, label]) => (
                <label key={key} className={p.liveItemMeta}>
                  <input
                    type="checkbox"
                    checked={sources[key]}
                    disabled={busy}
                    onChange={(e) =>
                      void run(async () =>
                        setSources(await saveGuideSources({ [key]: e.target.checked })),
                      )
                    }
                    data-nav
                  />{' '}
                  {label}
                </label>
              ))}
            </div>
          </div>
        ) : null}

        {guideSources.length ? (
          <div className={p.liveList}>
            {guideSources.map((src) => (
              <div key={src.id} className={p.liveItem}>
                <div className={p.liveItemText}>
                  <span className={p.liveItemName}>{src.name}</span>
                  <span className={p.liveItemMeta}>
                    Last read {when(src.last_refresh_at)}
                    {src.next_refresh_at ? ` · next ${when(src.next_refresh_at)}` : ''} ·{' '}
                    {src.programs.toLocaleString()} programs for {src.epg_channels} channels
                    {src.coverage_end ? ` · listings until ${when(src.coverage_end)}` : ''}
                  </span>
                  {src.last_error ? <span className={p.liveError}>{src.last_error}</span> : null}
                </div>
                <label className={p.liveItemMeta}>
                  Time shift{' '}
                  <select
                    className={p.field}
                    aria-label={`Time shift for ${src.name}`}
                    value={src.offset_minutes}
                    disabled={busy}
                    onChange={(e) =>
                      void run(() => setLiveSourceOffset(src.id, Number(e.target.value)))
                    }
                    data-nav
                  >
                    {OFFSETS.map((m) => (
                      <option key={m} value={m}>
                        {offsetLabel(m)}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            ))}
          </div>
        ) : (
          <p className={p.quiet}>No XMLTV guide or tuner guide added yet.</p>
        )}

        <div className={p.liveHead}>
          <label className={p.liveItemMeta}>
            <input
              type="checkbox"
              checked={onlyUnmatched}
              onChange={(e) => setOnlyUnmatched(e.target.checked)}
              data-nav
            />{' '}
            Only channels without listings
          </label>
          <input
            type="search"
            className={p.field}
            placeholder="Find a channel or guide id…"
            aria-label="Find a channel or guide id"
            value={find}
            onChange={(e) => setFind(e.target.value)}
            data-nav
          />
        </div>
        <datalist id="live-guide-ids">
          {data.guide_ids.map((id) => (
            <option key={id} value={id} />
          ))}
        </datalist>
        {channels.length ? (
          <div className={`${p.liveList} ${p.liveChannels}`}>
            {channels.map((ch) => (
              <div key={ch.id} className={p.liveItem}>
                <div className={p.liveItemText}>
                  <span className={p.liveItemName}>
                    {ch.guide_number ? `${ch.guide_number} · ` : ''}
                    {ch.display_name}
                  </span>
                  <span className={p.liveItemMeta}>
                    {ch.matched_by
                      ? `Matched ${ch.matched_epg} by ${ch.matched_by} · ${ch.programs} programs${ch.until ? ` until ${when(ch.until)}` : ''}`
                      : `No listings. tvg-id ${ch.tvg_id || 'none'}`}
                    {ch.now ? ` · now: ${ch.now.title}` : ''}
                    {ch.next ? ` · next at ${clock(ch.next.start_ts)}: ${ch.next.title}` : ''}
                  </span>
                </div>
                <input
                  type="text"
                  list="live-guide-ids"
                  className={`${p.field} ${p.liveEpg}`}
                  defaultValue={ch.epg_id || ''}
                  placeholder="Guide id"
                  aria-label={`Guide id for ${ch.display_name}`}
                  disabled={busy}
                  onBlur={(e) => {
                    const next = e.target.value.trim();
                    if (next !== (ch.epg_id || '')) void setGuideId(ch, next);
                  }}
                  data-nav
                />
              </div>
            ))}
          </div>
        ) : (
          <p className={p.quiet}>
            {onlyUnmatched ? 'Every channel has listings.' : 'No channel matches that.'}
          </p>
        )}
      </div>
    </div>
  );
}
