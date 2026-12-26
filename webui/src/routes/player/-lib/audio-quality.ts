/**
 * Wave 4: Format the Now Playing audio quality chip (e.g. "FLAC 24/96 · Direct",
 * "FLAC 16/44.1 · -3.2 dB", "MP3 320k") and determine its visual tier. A song
 * sent in a smaller size says so: "AAC 256k · from FLAC 24/96".
 */

import type { AudioInfo, ConvertedInfo, PlayerState } from '../-engine/engine';

export interface QualityChipInfo {
  label: string;
  tone: 'hires' | 'lossless' | 'standard';
  replayGain: string | null;
  path: 'Direct' | 'Converted';
}

function formatSampleRate(hz: number | null | undefined): string | null {
  if (!hz || hz <= 0) return null;
  const khz = hz / 1000;
  return Number.isInteger(khz) ? `${khz}` : khz.toFixed(1).replace(/\.0$/, '');
}

export function formatAudioQualityChip(
  audio: AudioInfo | null | undefined,
  converted: ConvertedInfo | null | undefined,
  level: PlayerState['level'],
  mime?: string | null,
  /** the size it's sent in, when that's not the file itself (kbps) */
  smaller?: number | null,
): QualityChipInfo | null {
  const fmt =
    audio?.format ||
    converted?.from ||
    (mime?.includes('flac')
      ? 'FLAC'
      : mime?.includes('mpeg')
        ? 'MP3'
        : mime?.includes('ogg') || mime?.includes('opus')
          ? 'OPUS'
          : mime?.includes('mp4') || mime?.includes('aac')
            ? 'AAC'
            : null);

  if (!fmt && !level) return null;

  const bit = audio?.bit_depth;
  const sr = formatSampleRate(audio?.sample_rate);
  const br = audio?.bitrate_kbps;

  let spec = fmt ?? 'Audio';
  if (audio?.lossless && bit && sr) {
    spec = `${spec} ${bit}/${sr}`;
  } else if (audio?.lossless && sr) {
    spec = `${spec} ${sr}kHz`;
  } else if (br) {
    spec = `${spec} ${br}k`;
  }

  const path: 'Direct' | 'Converted' = converted || smaller ? 'Converted' : 'Direct';
  const replayGain =
    level && Number.isFinite(level.db)
      ? `${level.db > 0 ? '+' : ''}${level.db.toFixed(1)} dB`
      : null;

  let tone: 'hires' | 'lossless' | 'standard' = 'standard';
  if (smaller) {
    tone = 'standard';
  } else if (
    audio?.lossless &&
    ((bit && bit >= 24) || (audio.sample_rate && audio.sample_rate > 48_000))
  ) {
    tone = 'hires';
  } else if (audio?.lossless || fmt === 'FLAC' || fmt === 'ALAC' || fmt === 'WAV') {
    tone = 'lossless';
  }

  const parts = smaller ? [`AAC ${smaller}k`] : [spec];
  if (smaller) {
    if (audio?.format) parts.push(`from ${spec}`);
  } else if (converted) parts.push(`${converted.to}`);
  else parts.push(path);
  if (replayGain) parts.push(replayGain);

  return {
    label: parts.join(' · '),
    tone,
    replayGain,
    path,
  };
}
