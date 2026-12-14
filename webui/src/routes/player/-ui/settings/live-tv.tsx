/**
 * Player Settings -> Live TV (admin): add HDHomeRun network tuners (LAN
 * discovery or manual IP), user M3U playlists, and XMLTV guides, then manage
 * channels and guide-ID mappings. Free and legal: SoulSync ships no streams.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';

import {
  addLiveSource,
  deleteLiveSource,
  discoverHdHomeRun,
  fetchLiveChannels,
  fetchLiveSources,
  refreshLiveSource,
  updateLiveChannel,
  type DiscoveredHdhr,
  type LiveChannel,
  type LiveSource,
  type LiveSourceKind,
} from '../../-lib/live';
import { LiveGroupAccess } from './live-group-access';
import { LiveGuideHealth } from './live-guide-health';
import { LivePlaybackSettings } from './live-playback-settings';
import p from './settings.module.css';

const KIND_LABEL: Record<LiveSourceKind, string> = {
  hdhomerun: 'HDHomeRun tuner',
  m3u: 'M3U playlist',
  xmltv: 'XMLTV guide',
};

export function LiveTvSection() {
  const [sources, setSources] = useState<LiveSource[]>([]);
  const [channels, setChannels] = useState<LiveChannel[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [discovered, setDiscovered] = useState<DiscoveredHdhr[]>([]);

  const [kind, setKind] = useState<LiveSourceKind>('hdhomerun');
  const [name, setName] = useState('');
  const [url, setUrl] = useState('');
  const [chanFilter, setChanFilter] = useState('');
  // the guide data panel reads again after a source or channel changes
  const [version, setVersion] = useState(0);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [s, c] = await Promise.all([fetchLiveSources(), fetchLiveChannels(true)]);
      setSources(s);
      setChannels(c);
      setVersion((v) => v + 1);
    } catch {
      setNote('Could not load Live TV settings.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const onDiscover = async () => {
    setBusy(true);
    setNote('');
    try {
      const res = await discoverHdHomeRun();
      const found = res.devices ?? [];
      setDiscovered(found);
      setNote(
        found.length
          ? `Found ${found.length} HDHomeRun tuner${found.length === 1 ? '' : 's'} on your network.`
          : 'No HDHomeRun found via broadcast. You can still enter its IP address below.',
      );
    } catch {
      setNote('Network discovery failed. Try entering the tuner IP address directly.');
    } finally {
      setBusy(false);
    }
  };

  const onAddDiscovered = async (dev: DiscoveredHdhr) => {
    setBusy(true);
    setNote('');
    try {
      const res = await addLiveSource({
        kind: 'hdhomerun',
        name: dev.friendly_name || `HDHomeRun ${dev.model_number}`,
        url: dev.base_url,
        tuner_count: dev.tuner_count,
        device_id: dev.device_id,
        device_auth: dev.device_auth,
      });
      if (!res.success) {
        setNote(res.error || 'Could not add tuner.');
      } else {
        setDiscovered((prev) => prev.filter((d) => d.device_id !== dev.device_id));
        setNote(`Added ${dev.friendly_name}.`);
        await loadAll();
      }
    } finally {
      setBusy(false);
    }
  };

  const onAddManual = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !url.trim()) return;
    setBusy(true);
    setNote('');
    try {
      const res = await addLiveSource({ kind, name: name.trim(), url: url.trim() });
      if (!res.success) {
        setNote(res.error || 'Could not add source.');
      } else {
        setName('');
        setUrl('');
        setNote(`Added ${KIND_LABEL[kind]}.`);
        await loadAll();
      }
    } finally {
      setBusy(false);
    }
  };

  const onRefresh = async (id: string) => {
    setBusy(true);
    setNote('');
    try {
      const res = await refreshLiveSource(id);
      if (res.success) {
        setNote(
          `Refreshed (${res.added ?? 0} added, ${res.updated ?? 0} updated, ${res.programs ?? 0} guide entries).`,
        );
      } else {
        setNote(res.error || 'Refresh failed.');
      }
      await loadAll();
    } finally {
      setBusy(false);
    }
  };

  const onDelete = async (id: string) => {
    setBusy(true);
    try {
      await deleteLiveSource(id);
      await loadAll();
    } finally {
      setBusy(false);
    }
  };

  const onToggleChannel = async (ch: LiveChannel) => {
    const res = await updateLiveChannel(ch.id, { enabled: !ch.enabled });
    if (res.channel) {
      setChannels((prev) => prev.map((c) => (c.id === ch.id ? res.channel! : c)));
    }
  };

  // an admin's own logo for a station (#2691); a refused one says why
  const [logoError, setLogoError] = useState<Record<string, string>>({});
  const onLogo = async (ch: LiveChannel, url: string) => {
    try {
      const res = await updateLiveChannel(ch.id, { custom_logo_url: url });
      if (res.channel) {
        setChannels((prev) => prev.map((c) => (c.id === ch.id ? res.channel! : c)));
        setLogoError((prev) => ({ ...prev, [ch.id]: '' }));
      }
    } catch (e) {
      setLogoError((prev) => ({
        ...prev,
        [ch.id]: e instanceof Error ? e.message : 'That logo was not saved.',
      }));
    }
  };

  const onMapEpg = async (ch: LiveChannel, epgId: string) => {
    const res = await updateLiveChannel(ch.id, { epg_id: epgId });
    if (res.channel) {
      setChannels((prev) => prev.map((c) => (c.id === ch.id ? res.channel! : c)));
    }
  };

  const shownChannels = useMemo(() => {
    const q = chanFilter.trim().toLowerCase();
    if (!q) return channels;
    return channels.filter(
      (c) =>
        c.display_name.toLowerCase().includes(q) ||
        c.guide_number.toLowerCase().includes(q) ||
        (c.group_title || '').toLowerCase().includes(q),
    );
  }, [channels, chanFilter]);

  return (
    <div className={p.liveStack}>
      <div className={p.card}>
        <div className={p.liveBody}>
          <p className={p.liveLead}>
            Bring an antenna tuner (HDHomeRun) or an M3U playlist and XMLTV guide you have rights
            to. Viewers on the same channel share one tuner automatically, and encrypted DRM
            channels are hidden.
          </p>
          <div className={p.buttons}>
            <button
              type="button"
              className={p.pill}
              disabled={busy}
              onClick={() => void onDiscover()}
              data-nav
            >
              Discover HDHomeRun on network
            </button>
          </div>

          {discovered.length > 0 ? (
            <div className={p.liveList}>
              {discovered.map((d) => (
                <div key={d.device_id || d.base_url} className={p.liveItem}>
                  <div className={p.liveItemText}>
                    <span className={p.liveItemName}>{d.friendly_name}</span>
                    <span className={p.liveItemMeta}>
                      {d.model_number} · {d.tuner_count} tuners · {d.base_url}
                    </span>
                  </div>
                  <button
                    type="button"
                    className={p.pill}
                    data-tone="go"
                    disabled={busy}
                    onClick={() => void onAddDiscovered(d)}
                    data-nav
                  >
                    Add tuner
                  </button>
                </div>
              ))}
            </div>
          ) : null}

          <form onSubmit={(e) => void onAddManual(e)} className={p.liveForm}>
            <select
              aria-label="Live source type"
              className={p.field}
              value={kind}
              onChange={(e) => setKind(e.target.value as LiveSourceKind)}
              data-nav
            >
              <option value="hdhomerun">HDHomeRun (IP / URL)</option>
              <option value="m3u">M3U playlist (URL or file)</option>
              <option value="xmltv">XMLTV guide (URL or file)</option>
            </select>
            <input
              type="text"
              className={p.field}
              placeholder="Label (e.g. Attic Antenna)"
              aria-label="Source name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              data-nav
            />
            <input
              type="text"
              className={p.field}
              placeholder={
                kind === 'hdhomerun'
                  ? 'http://192.168.1.50'
                  : kind === 'm3u'
                    ? 'https://…/channels.m3u or /path/to/list.m3u'
                    : 'https://…/guide.xml.gz or /path/to/epg.xml'
              }
              aria-label="Source URL or path"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              data-nav
            />
            <button
              type="submit"
              className={p.pill}
              data-tone="go"
              disabled={busy || !name.trim() || !url.trim()}
              data-nav
            >
              Add source
            </button>
          </form>
          {note ? <p className={p.liveLead}>{note}</p> : null}
        </div>
      </div>

      <div className={p.card}>
        <div className={p.liveBody}>
          <h3 className={p.liveTitle}>Sources ({sources.length})</h3>
          {loading ? (
            <p className={p.quiet}>Loading…</p>
          ) : sources.length === 0 ? (
            <p className={p.quiet}>No live TV sources added yet.</p>
          ) : (
            <div className={p.liveList}>
              {sources.map((src) => (
                <div key={src.id} className={p.liveItem}>
                  <div className={p.liveItemText}>
                    <span className={p.liveItemName}>
                      {src.name} <span className={p.liveItemMeta}>({KIND_LABEL[src.kind]})</span>
                    </span>
                    <span className={p.liveItemMeta}>
                      {src.url}
                      {src.kind !== 'xmltv' ? ` · ${src.channel_count ?? 0} channels` : ''}
                      {src.tuner_count > 0 ? ` · ${src.tuner_count} tuners` : ''}
                    </span>
                    {src.last_error ? <span className={p.liveError}>{src.last_error}</span> : null}
                  </div>
                  <div className={p.buttons}>
                    <button
                      type="button"
                      className={p.pill}
                      disabled={busy}
                      onClick={() => void onRefresh(src.id)}
                      data-nav
                    >
                      Refresh
                    </button>
                    <button
                      type="button"
                      className={p.pill}
                      data-tone="bad"
                      disabled={busy}
                      onClick={() => void onDelete(src.id)}
                      data-nav
                    >
                      Remove
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      {sources.length > 0 ? <LiveGuideHealth version={version} /> : null}
      {sources.length > 0 ? <LivePlaybackSettings /> : null}
      {channels.length > 0 ? <LiveGroupAccess /> : null}

      {channels.length > 0 ? (
        <div className={p.card}>
          <div className={p.liveBody}>
            <div className={p.liveHead}>
              <h3 className={p.liveTitle}>Channels ({channels.length})</h3>
              <input
                type="search"
                className={p.field}
                placeholder="Filter channels…"
                aria-label="Filter live channels"
                value={chanFilter}
                onChange={(e) => setChanFilter(e.target.value)}
                data-nav
              />
            </div>
            <div className={`${p.liveList} ${p.liveChannels}`}>
              {shownChannels.map((ch) => (
                <div key={ch.id} className={p.liveChannel}>
                  <input
                    type="checkbox"
                    checked={ch.enabled}
                    aria-label={`Enable ${ch.display_name}`}
                    onChange={() => void onToggleChannel(ch)}
                    data-nav
                  />
                  <span className={p.liveNum}>{ch.guide_number || '·'}</span>
                  <span className={p.liveItemName}>{ch.display_name}</span>
                  <input
                    type="text"
                    className={`${p.field} ${p.liveEpg}`}
                    defaultValue={ch.epg_id || ''}
                    placeholder={ch.tvg_id || 'Guide ID'}
                    aria-label={`Guide ID for ${ch.display_name}`}
                    onBlur={(e) => {
                      const next = e.target.value.trim();
                      if (next !== (ch.epg_id || '')) void onMapEpg(ch, next);
                    }}
                    data-nav
                  />
                  <input
                    type="url"
                    className={`${p.field} ${p.liveEpg}`}
                    defaultValue={ch.custom_logo_url || ''}
                    placeholder={ch.logo ? `Logo (${ch.logo_source})` : 'Logo address'}
                    aria-label={`Logo for ${ch.display_name}`}
                    aria-invalid={logoError[ch.id] ? true : undefined}
                    title={
                      logoError[ch.id] ||
                      'Your own logo for this station. Empty: the playlist’s or the guide’s.'
                    }
                    onBlur={(e) => {
                      const next = e.target.value.trim();
                      if (next !== (ch.custom_logo_url || '')) void onLogo(ch, next);
                    }}
                    data-nav
                  />
                  {logoError[ch.id] ? (
                    <span className={p.liveError}>{logoError[ch.id]}</span>
                  ) : null}
                </div>
              ))}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
