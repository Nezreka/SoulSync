/**
 * The per-source modal host — the wiring layer every tab shares: renders the
 * shared DiscoveryModal for the open playlist, mounts the React-native
 * FixModal (key'd by row index — its prefill and auto-search read the row
 * once), runs unmatch with the vanilla's toasts (wishlist-tools.js 701-703),
 * and hands downloads to the vanilla engine with the config's vpid + the
 * two-format track builder. WHICH engine entry is per-source drift
 * (ux.downloadEntry): tidal/qobuz/deezer/spotify_public/itunes_link go to the
 * generic openDownloadMissingModalForTidal (sync-services.js 1312 — it alone
 * takes options and hydrates the organize preference at 1494);
 * youtube/beatport/listenbrainz/mirrored go to
 * openDownloadMissingModalForYouTube (downloads.js 429, no options), which is
 * what startYouTubeDownloadMissing 10755-10775 calls.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { FixTrack } from '../-sync.fix';
import type { SourceVerticalConfig } from '../-sync.sources';
import type { SourcePlaylistState } from '../-sync.state';
import type { DiscoveryRow } from '../-sync.transform';
import type { SourceVertical } from '../-sync.use-vertical';

import { postUnmatch } from '../-sync.fix';
import { retryFailedMirroredDiscovery } from '../-sync.mirrored';
import { mirroredDetailSourceLabel } from '../-sync.mirrored';
import { buildDownloadTracks } from '../-sync.modal-core';
import { applyFixedMatch, applyUnmatched } from '../-sync.state';
import { DiscoveryModal } from './discovery-modal';
import { FixModal } from './fix-modal';

function statePlaylistTracks(state: SourcePlaylistState): unknown[] {
  return Array.isArray(state.playlist?.tracks) ? (state.playlist.tracks as unknown[]) : [];
}

/**
 * The discovery start body the source's policy asks for, derived from the
 * config so a wiring omission cannot break a start invisibly. ListenBrainz
 * REQUIRES {playlist}; beatport REQUIRES its chart_data (startSourceDiscovery
 * wraps it as {chart_data}), and without it the endpoint answers 400, which
 * left beatport's Start and Rediscover buttons dead. Everyone else sends nothing.
 */
export function defaultDiscoveryStartBody(
  config: SourceVerticalConfig,
  state: SourcePlaylistState,
): unknown {
  if (config.discovery.startBody === 'playlist') {
    return { playlist: { name: state.playlist?.name, tracks: statePlaylistTracks(state) } };
  }
  if (config.discovery.startBody === 'chart_data') {
    const chart = state.playlist?.chart_data;
    if (chart && typeof chart === 'object') return chart;
    return { name: state.playlist?.name, tracks: statePlaylistTracks(state) };
  }
  return undefined;
}

// Both engine entries are declared by the shell globals (globals.d.ts) with
// their real signatures.

export interface SourceModalsProps {
  config: SourceVerticalConfig;
  vertical: SourceVertical;
  /** The open playlist's source id; null = no modal. */
  openId: string | null;
  onClose: () => void;
  standalone: boolean;
  mirroredSource?: string;
  /** Optional per-source discovery-start body builder (LB sends {playlist}). */
  discoveryStartBody?: (state: SourcePlaylistState) => unknown;
}

interface DownloadOptions {
  forcePlaylistFolder?: boolean;
  /** Already asked (or already retried): download what's identified. */
  skipRetryPrompt?: boolean;
}

export function SourceModals({
  config,
  vertical,
  openId,
  onClose,
  standalone,
  mirroredSource,
  discoveryStartBody,
}: SourceModalsProps) {
  const { t } = useTranslation();
  const [fixRow, setFixRow] = useState<DiscoveryRow | null>(null);
  // a download waiting for the misses to be identified again (#1912)
  const downloadAfterRetry = useRef<{
    id: string;
    options?: DownloadOptions;
    sawRetry: boolean;
  } | null>(null);

  const state = openId !== null ? vertical.states[openId] : undefined;

  const close = useCallback(() => {
    // closing the window means never mind, so a waiting download is dropped
    downloadAfterRetry.current = null;
    if (openId !== null) void vertical.closeModalReset(openId);
    setFixRow(null);
    onClose();
  }, [openId, vertical, onClose]);

  /**
   * Hide WITHOUT the close-reset. startYouTubeDownloadMissing only hides the
   * modal (10768-10772); the phase reset + update_phase POST live solely in
   * closeYouTubeDiscoveryModal (10253-10455), i.e. the Close button.
   */
  const hideWithoutReset = useCallback(() => {
    setFixRow(null);
    onClose();
  }, [onClose]);

  const onDownloadMissing = useCallback(
    async (options?: DownloadOptions) => {
      if (!state || openId === null) return;
      // The vanilla's two distinct guards (10715-10716, 10755-10757). The
      // FIRST tests ABSENCE (`!discoveryResults`), not emptiness, so an empty
      // array falls through to the second. Both are defensive in the port:
      // the footer early-returns on !hasResults (discovery-modal 349), so the
      // Download button never renders with no rows. Transcribed faithfully
      // anyway rather than left as a silent expression drift.
      if (!state.rawResults) {
        window.showToast?.(
          t('sync.import.noDiscoveryResultsDownload', {
            defaultValue: 'No discovery results available for download',
          }),
          'error',
        );
        return;
      }
      const tracks = buildDownloadTracks(state.rawResults);
      // a track identification didn't find never reaches the download, and
      // that used to happen without a word: a lookup that failed once stayed
      // failed until someone thought to re-identify (#1912). so ask, and
      // retrying only the misses carries on into the download by itself
      const misses = state.rawResults.length - tracks.length;
      if (config.id === 'mirrored' && misses > 0 && !options?.skipRetryPrompt) {
        const retry = await window.showConfirmDialog?.({
          title: t('sync.import.someTracksNotIdentified', {
            defaultValue: "Some tracks aren't identified",
          }),
          message: t('sync.import.notIdentifiedWarning', {
            defaultValue:
              "{{misses}} of {{total}} tracks aren't identified yet, so a download skips them. Try identifying them again first? The download starts once that's done.",
            misses,
            total: state.rawResults.length,
          }),
          confirmText: t('sync.import.retryThenDownload', {
            defaultValue: 'Retry, then download',
          }),
          cancelText: t('sync.import.downloadTheRest', { defaultValue: 'Download the rest' }),
        });
        if (retry) {
          downloadAfterRetry.current = { id: openId, options, sawRetry: false };
          const started = await retryFailedMirroredDiscovery(openId, vertical);
          if (started) return; // the effect below takes it from here
          downloadAfterRetry.current = null;
          if (started === null) return; // couldn't retry; it said why
        }
      }
      if (tracks.length === 0) {
        window.showToast?.(
          t('sync.import.noSpotifyMatchesDownload', {
            defaultValue: 'No Spotify matches found for download',
          }),
          'error',
        );
        return;
      }
      const vpid = `${config.ids.vpidPrefix}${openId}`;
      const name =
        typeof state.playlist?.name === 'string'
          ? state.playlist.name
          : t('sync.import.playlistDefault', { defaultValue: 'Playlist' });
      // The vanilla stores the hand-off on the STATE (10765) — the converted
      // id keeps the Download button available and lets rehydration find the
      // engine modal later.
      vertical.patchState(openId, (s) => ({ ...s, convertedSpotifyPlaylistId: vpid }));
      // Hide ours BEFORE the engine's opens (10768-10771): the engine modal is
      // z-index 9000 vs this overlay's 10000.
      hideWithoutReset();
      try {
        // WHICH entry point is per-source drift: tidal/qobuz/deezer/
        // spotify_public/itunes_link go through the generic (misnamed)
        // ...ForTidal, which takes options and hydrates the organize
        // preference (1494); youtube + beatport use ...ForYouTube, which has
        // no options parameter (downloads.js 429).
        if (config.ux.downloadEntry === 'tidal') {
          await window.openDownloadMissingModalForTidal?.(vpid, name, tracks, {
            forcePlaylistFolder: options?.forcePlaylistFolder ?? false,
          });
        } else {
          // the modal sniffs the id prefix for its "by …" line, and a mirror's
          // youtube_mirrored_ id read as YouTube. a mirror says its own source
          // (#1910); the real youtube vertical keeps the sniff.
          if (config.id === 'mirrored') {
            const label =
              mirroredDetailSourceLabel(mirroredSource || '') ||
              t('sync.import.playlistDefault', { defaultValue: 'Playlist' });
            await window.openDownloadMissingModalForYouTube?.(
              vpid,
              name,
              tracks,
              null,
              null,
              label,
            );
          } else {
            await window.openDownloadMissingModalForYouTube?.(vpid, name, tracks);
          }
        }
      } catch (error) {
        window.showToast?.(
          t('sync.import.errorStartingDownloads', {
            defaultValue: 'Error starting downloads: {{error}}',
            error:
              error instanceof Error
                ? error.message
                : t('sync.import.unknownError', { defaultValue: 'unknown error' }),
          }),
          'error',
        );
      }
    },
    [config, vertical, state, openId, hideWithoutReset, mirroredSource, t],
  );

  // the retry the download is waiting on: once it has run and finished, carry
  // on into the download with whatever is identified now
  useEffect(() => {
    const pending = downloadAfterRetry.current;
    if (!pending || pending.id !== openId) return;
    const phase = vertical.states[pending.id]?.phase;
    if (phase === 'discovering') {
      pending.sawRetry = true;
      return;
    }
    if (!pending.sawRetry) return;
    downloadAfterRetry.current = null;
    if (phase === 'discovered') {
      void onDownloadMissing({ ...pending.options, skipRetryPrompt: true });
    }
  }, [vertical.states, openId, onDownloadMissing]);

  const onUnmatchTrack = useCallback(
    async (row: DiscoveryRow) => {
      if (openId === null) return;
      try {
        const data = await postUnmatch(config, openId, row.index);
        if (data.success) {
          vertical.patchState(openId, (s) => applyUnmatched(s, config, row.index));
          window.showToast?.(
            t('sync.import.matchRemoved', { defaultValue: 'Match removed' }),
            'success',
          );
        } else {
          window.showToast?.(
            data.error ||
              t('sync.import.failedRemoveMatch', { defaultValue: 'Failed to remove match' }),
            'error',
          );
        }
      } catch {
        window.showToast?.(
          t('sync.import.failedRemoveMatch', { defaultValue: 'Failed to remove match' }),
          'error',
        );
      }
    },
    [config, vertical, openId, t],
  );

  const onFixed = useCallback(
    (trackIndex: number, track: FixTrack) => {
      if (openId === null) return;
      vertical.patchState(openId, (s) => applyFixedMatch(s, config, trackIndex, track));
    },
    [config, vertical, openId],
  );

  if (!state || openId === null) return null;

  return (
    <>
      <DiscoveryModal
        config={config}
        state={state}
        standalone={standalone}
        mirroredSource={mirroredSource}
        onClose={close}
        onStartDiscovery={() => {
          // the prop stays as an override of the config-derived body
          const body = discoveryStartBody?.(state) ?? defaultDiscoveryStartBody(config, state);
          void vertical.startDiscovery(openId, body);
        }}
        onStartSync={() => void vertical.startSync(openId)}
        onCancelSync={() => void vertical.cancelSync(openId)}
        onDownloadMissing={(options) => void onDownloadMissing(options)}
        onRediscover={
          config.api.reset
            ? async () => {
                const reset = await vertical.resetDiscovery(openId);
                if (!reset) {
                  return; // Reset failed
                }
                const body =
                  discoveryStartBody?.(state) ?? defaultDiscoveryStartBody(config, state);
                void vertical.startDiscovery(openId, body);
              }
            : undefined
        }
        onRetryFailed={
          config.id === 'mirrored'
            ? () => void retryFailedMirroredDiscovery(openId, vertical)
            : undefined
        }
        onFixTrack={(row) => setFixRow(row)}
        onUnmatchTrack={(row) => void onUnmatchTrack(row)}
      >
        {fixRow && (
          <FixModal
            key={fixRow.index}
            config={config}
            sourceId={openId}
            row={fixRow}
            onClose={() => setFixRow(null)}
            onFixed={onFixed}
          />
        )}
      </DiscoveryModal>
    </>
  );
}
