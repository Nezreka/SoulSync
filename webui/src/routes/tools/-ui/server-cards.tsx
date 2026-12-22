/**
 * The two server-conditional cards.
 *
 * Media Server Scan shows for Plex only; the Metadata Updater shows for Plex
 * AND Jellyfin (Navidrome supports neither image upload nor a manual scan
 * trigger). Both are hidden with an inline `display:none` in the markup and
 * revealed by the media-server check, so that is what is reproduced here.
 *
 * IMPORTANT — the media scan carries the FIXED behaviour from the bugfix PR,
 * not the original:
 *
 *   - the completion path re-enables the button. The vanilla websocket handler
 *     looked up `media-scan-btn`, which is the CLASS; the id is
 *     `media-scan-button`, so it never re-enabled anything and the button died
 *     after one click.
 *   - the poll is BOUNDED. The vanilla incremented its counter after an early
 *     return, so on a socket-connected client the counter never advanced, the
 *     clearInterval was unreachable and one 2s timer leaked per click.
 *
 * Here the poll counts every tick and the hook clears it on unmount, so neither
 * can come back.
 *
 * P6: the card now takes the live `scan:media` frame through `ss:media-scan`
 * rather than waiting on its own poll. The vanilla `updateMediaScanFromData`
 * still runs and still writes #media-scan-* — those nodes only disappear when P7
 * deletes the vanilla markup, at which point its getElementById guards make it a
 * no-op. Both agree on the text meanwhile.
 *
 * Two live bugs P6 found in that handler and fixed on BOTH sides:
 *
 *   - `is_scanning` is a phantom field. /api/scan/status and the scan:media emit
 *     both return web_scan_manager.get_scan_status(), which reports
 *     status: 'idle' | 'scheduled' | 'scanning' and has never carried
 *     is_scanning — so the "Media server scanning…" arm was unreachable in the
 *     vanilla AND in this card's poll, which had faithfully ported the typo.
 *   - a bare idle frame is not a completed scan. The server pushes scan:media
 *     every two seconds regardless of activity, so treating idle as "finished"
 *     popped "✅ Media scan completed" about two seconds after EVERY page load.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import type { MetadataUpdateState } from '../-tools.types';

import {
  fetchActiveMediaServer,
  fetchMediaScanStatus,
  fetchMetadataUpdateStatus,
  requestMediaScan,
  startMetadataUpdate,
  stopMetadataUpdate,
} from '../-tools.api';
import { isMediaScanCompletion, mediaScanStatusKey, useMediaScanEvent } from '../-tools.events';
import { usePolledStatus } from '../-tools.polling';
import { ToolCard, ToolProgress } from './tool-card';

/**
 * Matches the vanilla's call ARITY, not just its arguments: most call sites pass
 * two args and the media-scan ones pass an explicit duration. Always passing a
 * third `undefined` would be invisible at runtime but is a real difference in
 * what the shell's showToast receives.
 */
function toast(message: string, type = 'info', duration?: number) {
  if (duration === undefined) window.showToast?.(message, type);
  else window.showToast?.(message, type, duration);
}

/** Shared by both conditional cards; null until the check resolves. */
function useActiveMediaServer(): string | null {
  const [server, setServer] = useState<string | null>(null);
  useEffect(() => {
    let cancelled = false;
    void fetchActiveMediaServer().then((next) => {
      if (!cancelled) setServer(next);
    });
    return () => {
      cancelled = true;
    };
  }, []);
  return server;
}

// ── Media Server Scan (Plex only) ────────────────────────────────────────────

const SCAN_POLL_MS = 2000;
const SCAN_MAX_POLLS = 150; // 5 minutes
const IDLE_STATUS_COLOR = '#b3b3b3';
const ERROR_STATUS_COLOR = '#f44336';
const ACTIVE_STATUS_COLOR = 'rgb(var(--accent-rgb))';

export function MediaScanCard() {
  const server = useActiveMediaServer();
  const [busy, setBusy] = useState(false);
  const [lastScan, setLastScan] = useState('Never');
  const [status, setStatus] = useState({ text: 'Idle', color: IDLE_STATUS_COLOR });
  const [phase, setPhase] = useState('Ready to scan');
  const [details, setDetails] = useState('Waiting for scan request');
  const [percent, setPercent] = useState(0);

  const countdownRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  /**
   * `finish()` is reachable from BOTH detectors — the HTTP poll a manual scan
   * starts, and the ss:media-scan event — and neither knows the other fired.
   * Without this latch a manual scan's completion toasted twice (poll sees
   * idle, then the scanning→idle frame arrives). Re-armed whenever a scan is
   * running again.
   */
  const completionAnnouncedRef = useRef(false);

  const clearTimers = useCallback(() => {
    if (countdownRef.current) {
      clearInterval(countdownRef.current);
      countdownRef.current = null;
    }
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  // Unmount is what actually bounds these now — the vanilla's own clearInterval
  // was unreachable on a socket-connected client.
  useEffect(() => clearTimers, [clearTimers]);

  const finish = useCallback(() => {
    clearTimers();
    setBusy(false);
    setPhase('Scan completed successfully');
    setPercent(0);
    setDetails('Ready for next scan');
    setStatus({ text: 'Idle', color: IDLE_STATUS_COLOR });
    if (!completionAnnouncedRef.current) {
      completionAnnouncedRef.current = true;
      toast('✅ Media scan completed', 'success', 3000);
    }
  }, [clearTimers]);

  const startPolling = useCallback(() => {
    let polls = 0;
    pollRef.current = setInterval(() => {
      polls += 1;
      if (polls > SCAN_MAX_POLLS) {
        clearTimers();
        setBusy(false);
        setPhase('Scan completed');
        setPercent(0);
        setDetails('Ready for next scan');
        setStatus({ text: 'Idle', color: IDLE_STATUS_COLOR });
        if (!completionAnnouncedRef.current) {
          completionAnnouncedRef.current = true;
          toast('✅ Media scan completed', 'success', 3000);
        }
        return;
      }
      void fetchMediaScanStatus().then((state) => {
        if (!state) return; // a blip is not a result
        if (state.status === 'scanning') {
          completionAnnouncedRef.current = false;
          setPhase('Media server scanning...');
          setDetails(state.progress_message || 'Scan in progress');
        } else if (state.status === 'idle') {
          finish();
        }
      });
    }, SCAN_POLL_MS);
  }, [clearTimers, finish]);

  /** The vanilla's `_lastMediaScanStatus`, per card instead of per module. */
  const lastScanKey = useRef<string | null>(null);

  // Live frames. Mirrors updateMediaScanFromData: the scanning arm only relabels,
  // and only a scanning → idle transition counts as a completion.
  useMediaScanEvent(
    useCallback(
      (frame) => {
        if (!frame.success || !frame.status) return;
        const key = mediaScanStatusKey(frame.status);
        const previous = lastScanKey.current;
        if (previous === key && key !== 'scanning') return;
        lastScanKey.current = key;

        if (key === 'scanning') {
          completionAnnouncedRef.current = false;
          setPhase('Media server scanning...');
          setDetails(frame.status.progress_message || 'Scan in progress');
          return;
        }
        if (key !== 'idle') return;
        // The button recovers on ANY return to idle, matching the vanilla's
        // unconditional `button.disabled = false`. A scheduled scan that gets
        // cancelled never reaches 'scanning', and nothing else re-enables it.
        clearTimers();
        setBusy(false);
        // Only the MESSAGING is gated: a bare idle frame is not a finished scan.
        if (isMediaScanCompletion(previous, key)) finish();
      },
      [clearTimers, finish],
    ),
  );

  const onClick = useCallback(async () => {
    completionAnnouncedRef.current = false;
    setBusy(true);
    setPhase('Requesting scan...');
    setPercent(30);
    setDetails('Sending scan request to Plex');
    setStatus({ text: 'Scanning...', color: ACTIVE_STATUS_COLOR });

    try {
      const result = await requestMediaScan('Manual scan triggered from dashboard');
      if (!result.success) {
        toast(`❌ Scan request failed: ${result.error}`, 'error', 5000);
        setBusy(false);
        setPhase('Scan failed');
        setPercent(0);
        setDetails(result.error || 'Unknown error');
        setStatus({ text: 'Error', color: ERROR_STATUS_COLOR });
        return;
      }

      const delaySeconds = result.scan_info?.delay_seconds || 60;
      setLastScan(new Date().toLocaleTimeString());
      setPhase('Scan scheduled...');
      setPercent(0);

      let remaining = delaySeconds;
      countdownRef.current = setInterval(() => {
        remaining -= 1;
        setPercent(((delaySeconds - remaining) / delaySeconds) * 100);
        setDetails(remaining > 0 ? `Starting scan in ${remaining}s...` : 'Scan starting now...');
        if (remaining <= 0) {
          if (countdownRef.current) {
            clearInterval(countdownRef.current);
            countdownRef.current = null;
          }
          setPhase('Scan in progress...');
          setPercent(100);
          setDetails('Media server is scanning library...');
          toast('📡 Media scan started', 'success', 3000);
          startPolling();
        }
      }, 1000);
    } catch (error) {
      toast('❌ Failed to request media scan', 'error', 3000);
      setBusy(false);
      setPhase('Error');
      setPercent(0);
      setDetails(error instanceof Error ? error.message : String(error));
      setStatus({ text: 'Error', color: ERROR_STATUS_COLOR });
    }
  }, [startPolling]);

  return (
    <ToolCard
      id="media-scan-card"
      icon="server"
      title="Media Server Scan"
      helpTool="media-scan"
      hidden={server !== 'plex'}
      info="Manually trigger Plex media library scan for music"
      stats={[
        { label: 'Last Scan:', valueId: 'media-scan-last-time', value: lastScan },
        {
          label: 'Status:',
          valueId: 'media-scan-status',
          value: status.text,
          valueStyle: { color: status.color },
        },
      ]}
      controls={
        <button
          type="button"
          id="media-scan-button"
          className="media-scan-btn"
          disabled={busy}
          onClick={() => void onClick()}
        >
          <span className="scan-text">Scan Library</span>
        </button>
      }
      progress={
        <ToolProgress
          phase={phase}
          details={details}
          percent={percent}
          phaseId="media-scan-phase-label"
          barId="media-scan-progress-bar"
          detailsId="media-scan-progress-label"
        />
      }
    />
  );
}

// ── Metadata Updater (Plex + Jellyfin) ───────────────────────────────────────

const JELLYFIN_DESCRIPTION =
  'HD artist photos and backgrounds from fanart.tv, TheAudioDB and Deezer, plus genres, for Jellyfin artists missing them.';
const PLEX_DESCRIPTION =
  'HD artist photos and backgrounds from fanart.tv, TheAudioDB and Deezer, plus genres, album art and biographies, for Plex artists missing them.';
const DEFAULT_DESCRIPTION = 'Updates artist photos, genres, and album art from Spotify.';

export function MetadataUpdaterCard() {
  const server = useActiveMediaServer();
  const [interval, setIntervalDays] = useState('30');
  // which artist photo goes first; the saved choice arrives with the status
  const [photoSource, setPhotoSource] = useState<'hd' | 'spotify' | null>(null);
  const [stopping, setStopping] = useState(false);
  const announcedRef = useRef(false);
  // The vanilla's `stopping` branch touches ONLY the button and the phase line:
  // the progress label, the bar and the disabled select all keep whatever the
  // running branch last set. Holding the last running values reproduces that.
  const lastProgressRef = useRef({ details: '0 / 0 artists (0.0%)', percent: 0 });

  const poll = usePolledStatus<MetadataUpdateState>({
    fetcher: fetchMetadataUpdateStatus,
    isRunning: (state) => state.status === 'running',
    intervalMs: 1000,
    onState: (state) => {
      if (photoSource === null && state.photo_source_setting) {
        setPhotoSource(state.photo_source_setting === 'spotify' ? 'spotify' : 'hd');
      }
      if (state.status === 'running') {
        announcedRef.current = false;
        setStopping(false);
        return;
      }
      if (state.status === 'stopping') return;
      setStopping(false);
      if (state.status === 'completed' && !announcedRef.current) {
        announcedRef.current = true;
        toast(
          `Metadata update completed: ${state.successful} artists updated, ${state.failed} failed`,
          'success',
        );
      }
    },
  });

  const state = poll.state;
  const running = state?.status === 'running';
  const isStopping = stopping || state?.status === 'stopping';

  const onClick = useCallback(async () => {
    if (!running && !isStopping) {
      try {
        await startMetadataUpdate(Number.parseInt(interval, 10), photoSource ?? undefined);
        toast('Metadata update started!', 'success');
        announcedRef.current = false;
        await poll.refresh();
        poll.arm();
      } catch (error) {
        toast(`Error: ${error instanceof Error ? error.message : String(error)}`, 'error');
      }
      return;
    }
    setStopping(true);
    try {
      await stopMetadataUpdate();
    } catch {
      setStopping(false);
    }
  }, [interval, isStopping, poll, running]);

  let phase = 'Current Artist: Not running';
  let details = '0 / 0 artists (0.0%)';
  let percent = 0;

  if (running) {
    phase = `Current Artist: ${state?.current_artist || 'Processing...'}`;
    const pct = state?.percentage || 0;
    details = `${state?.processed || 0} / ${state?.total || 0} artists (${pct.toFixed(1)}%)`;
    percent = pct;
    lastProgressRef.current = { details, percent };
  } else if (state?.status === 'stopping') {
    phase = 'Current Artist: Stopping...';
    // Frozen at the last running values — the vanilla never rewrites them here.
    details = lastProgressRef.current.details;
    percent = lastProgressRef.current.percent;
  } else if (state?.status === 'completed') {
    phase = 'Current Artist: Completed';
    details = `Completed: ${state.processed || 0} processed, ${state.successful || 0} successful, ${state.failed || 0} failed`;
    percent = 100;
  } else if (state?.status === 'error') {
    phase = 'Current Artist: Error occurred';
    details = state.error || 'Unknown error';
  }

  const serverName = server ? server.charAt(0).toUpperCase() + server.slice(1) : null;
  const description = !server
    ? DEFAULT_DESCRIPTION
    : server === 'jellyfin'
      ? JELLYFIN_DESCRIPTION
      : PLEX_DESCRIPTION;

  return (
    <ToolCard
      id="metadata-updater-card"
      icon="sparkle"
      title={serverName ? `${serverName} Metadata Updater` : 'Metadata Updater'}
      helpTool="metadata-updater"
      hidden={server !== null && server !== 'plex' && server !== 'jellyfin'}
      info={description}
      infoClassName="metadata-updater-description tool-card-info"
      controls={
        <>
          <select
            id="metadata-refresh-interval"
            value={interval}
            disabled={running || isStopping}
            onChange={(event) => setIntervalDays(event.target.value)}
          >
            <option value="180">6 months</option>
            <option value="90">3 months</option>
            <option value="30">1 month</option>
            <option value="14">2 weeks</option>
            <option value="7">1 week</option>
            <option value="0">Full refresh</option>
          </select>
          <select
            id="metadata-photo-source"
            aria-label="Artist photos"
            title="Where an artist's photo comes from first. The other is the fallback."
            value={photoSource ?? 'hd'}
            disabled={running || isStopping}
            onChange={(event) =>
              setPhotoSource(event.target.value === 'spotify' ? 'spotify' : 'hd')
            }
          >
            <option value="hd">Photos: HD first</option>
            <option value="spotify">Photos: Spotify first</option>
          </select>
          <button
            type="button"
            id="metadata-update-button"
            disabled={isStopping}
            onClick={() => void onClick()}
          >
            {running ? 'Stop Update' : isStopping ? 'Stopping...' : 'Begin Update'}
          </button>
        </>
      }
      progress={
        <ToolProgress
          phase={phase}
          details={details}
          percent={percent}
          phaseId="metadata-phase-label"
          barId="metadata-progress-bar"
          detailsId="metadata-progress-label"
        />
      }
    />
  );
}
