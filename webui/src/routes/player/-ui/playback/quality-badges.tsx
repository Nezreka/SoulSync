import type { PlayerState, QualityBadges } from '../../-engine/engine';

import { converting } from '../../-engine/describe';
import s from './playback.module.css';

export interface Badge {
  key: string;
  text: string;
  tone: 'plain' | 'hdr' | 'atmos' | 'direct' | 'converted';
}

/**
 * the badges, in the order they read: picture, hdr, atmos, sound, how it
 * plays. a fact the server left out has no badge. the converted badge
 * follows the browser: a 'maybe' file that fell back to the converter is
 * converted, whatever the answer said at the start
 */
export function qualityBadges(
  q: QualityBadges | null | undefined,
  transcode: PlayerState['transcode'],
): Badge[] {
  const out: Badge[] = [];
  if (q?.resolution) out.push({ key: 'res', text: q.resolution, tone: 'plain' });
  if (q?.hdr) out.push({ key: 'hdr', text: q.hdr, tone: 'hdr' });
  if (q?.audio?.atmos) out.push({ key: 'atmos', text: 'Atmos', tone: 'atmos' });
  const sound = [q?.audio?.codec, q?.audio?.channels].filter(Boolean).join(' ');
  if (sound) out.push({ key: 'audio', text: sound, tone: 'plain' });
  if (!q && !transcode) return out;
  if (transcode) {
    const rung = transcode.quality && transcode.quality !== 'original' ? transcode.quality : '';
    const to = (q?.delivery === 'converted' ? q.converted_to : '') || rung;
    out.push({ key: 'how', text: to ? `Converted · ${to}` : 'Converted', tone: 'converted' });
  } else {
    out.push({ key: 'how', text: 'Direct', tone: 'direct' });
  }
  return out;
}

/** the quality badges in the player's top corner; they fade with the controls */
export function QualityBadgeRow({ state }: { state: PlayerState }) {
  const badges = qualityBadges(state.source?.quality, state.transcode);
  if (!badges.length) return null;
  return (
    <ul className={s.qualityBadges} aria-label="Playing quality">
      {badges.map((b) => (
        <li
          key={b.key}
          className={s.qualityBadge}
          data-tone={b.tone}
          title={b.tone === 'converted' ? converting(state) : undefined}
        >
          {b.text}
        </li>
      ))}
    </ul>
  );
}
