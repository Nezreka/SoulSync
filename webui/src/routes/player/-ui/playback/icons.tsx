/** the playback controls' icons, on the player's icon grid */

import { Icon } from '../icons';

export const RepeatIcon = () => (
  <Icon>
    <path d="M17 2l3 3-3 3" />
    <path d="M4 11V9a4 4 0 0 1 4-4h12" />
    <path d="M7 22l-3-3 3-3" />
    <path d="M20 13v2a4 4 0 0 1-4 4H4" />
  </Icon>
);

export const RepeatOneIcon = () => (
  <Icon>
    <path d="M17 2l3 3-3 3" />
    <path d="M4 11V9a4 4 0 0 1 4-4h12" />
    <path d="M7 22l-3-3 3-3" />
    <path d="M20 13v2a4 4 0 0 1-4 4H4" />
    <path d="M11.5 10.5 13 9.5V15" strokeWidth={1.6} />
  </Icon>
);

export const EndlessIcon = () => (
  <Icon>
    <path d="M12 12c-1.9-2.6-3.7-4-5.8-4a4 4 0 0 0 0 8c2.1 0 3.9-1.4 5.8-4 1.9-2.6 3.7-4 5.8-4a4 4 0 0 1 0 8c-2.1 0-3.9-1.4-5.8-4z" />
  </Icon>
);

export const VolumeIcon = ({ level }: { level: 0 | 1 | 2 }) => (
  <Icon>
    <path d="M4 9.5h3.5L12 5v14l-4.5-4.5H4z" fill="currentColor" />
    {level === 0 ? <path d="m16 9.5 5 5M21 9.5l-5 5" /> : null}
    {level >= 1 ? <path d="M15.5 9a4 4 0 0 1 0 6" /> : null}
    {level === 2 ? <path d="M18 6.5a7.5 7.5 0 0 1 0 11" /> : null}
  </Icon>
);

export const HeadphonesIcon = () => (
  <Icon>
    <path d="M4 15v-3a8 8 0 0 1 16 0v3" />
    <path d="M4 14.5h2.5a1 1 0 0 1 1 1V19a1 1 0 0 1-1 1H5.5A1.5 1.5 0 0 1 4 18.5z" />
    <path d="M20 14.5h-2.5a1 1 0 0 0-1 1V19a1 1 0 0 0 1 1h1a1.5 1.5 0 0 0 1.5-1.5z" />
  </Icon>
);

/** a turntable: the DJ */
export const TurntableIcon = () => (
  <Icon>
    <rect x="3" y="5" width="18" height="14" rx="2.5" />
    <circle cx="9.5" cy="12" r="4" />
    <path d="M9.5 12h.01M17.5 8v5.5l-2 2" />
  </Icon>
);

export const QueueIcon = () => (
  <Icon>
    <path d="M4 6h12M4 12h12M4 18h8" />
    <path d="M17 15v6l4-3z" fill="currentColor" />
  </Icon>
);

export const BackSecondsIcon = ({ n }: { n: number }) => (
  <Icon>
    <path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3" />
    <path d="M4 3.5v3.7h3.7" />
    <text
      x="12"
      y="15.2"
      textAnchor="middle"
      fontSize="6.6"
      fontWeight="700"
      fill="currentColor"
      stroke="none"
    >
      {n}
    </text>
  </Icon>
);

export const ForwardSecondsIcon = ({ n }: { n: number }) => (
  <Icon>
    <path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3" />
    <path d="M20 3.5v3.7h-3.7" />
    <text
      x="12"
      y="15.2"
      textAnchor="middle"
      fontSize="6.6"
      fontWeight="700"
      fill="currentColor"
      stroke="none"
    >
      {n}
    </text>
  </Icon>
);

export const SleepIcon = () => (
  <Icon>
    <path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5Z" />
  </Icon>
);

export const ChaptersIcon = () => (
  <Icon>
    <path d="M5 5h14M5 10h14M5 15h9M5 20h6" />
  </Icon>
);

export const ExpandIcon = () => (
  <Icon>
    <path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7" />
  </Icon>
);

export const FullscreenIcon = ({ on }: { on: boolean }) =>
  on ? (
    <Icon>
      <path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" />
    </Icon>
  ) : (
    <Icon>
      <path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" />
    </Icon>
  );

export const PipIcon = () => (
  <Icon>
    <rect x="3" y="5" width="18" height="14" rx="2" />
    <rect x="12" y="12" width="7" height="5" rx="1" fill="currentColor" />
  </Icon>
);

export const CloseIcon = () => (
  <Icon>
    <path d="M6 6l12 12M18 6 6 18" />
  </Icon>
);

export const SpeedIcon = () => (
  <Icon>
    <path d="M12 20a8 8 0 1 1 8-8" />
    <path d="m12 12 4-3" />
  </Icon>
);

export const QualityIcon = () => (
  <Icon>
    <rect x="3" y="5" width="18" height="14" rx="2" />
    <path
      d="M7.5 9.5v5M7.5 12h3M10.5 9.5v5M14 9.5h2a2 2 0 0 1 2 2v1a2 2 0 0 1-2 2h-2z"
      strokeWidth={1.5}
    />
  </Icon>
);

export const AudioIcon = () => (
  <Icon>
    <path d="M3 12h2M7 8v8M11 5v14M15 9v6M19 11v2" />
  </Icon>
);

export const SubtitlesIcon = () => (
  <Icon>
    <rect x="3" y="5" width="18" height="14" rx="2.5" />
    <path d="M7 13h4M13 13h4M7 16h7" />
  </Icon>
);

export const StatsIcon = () => (
  <Icon>
    <circle cx="12" cy="12" r="9" />
    <path d="M12 11v5.5M12 7.5v.01" />
  </Icon>
);

export const BrightnessIcon = () => (
  <Icon>
    <circle cx="12" cy="12" r="4" />
    <path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4" />
  </Icon>
);

export const EpisodesIcon = () => (
  <Icon>
    <rect x="3" y="5" width="13" height="10" rx="1.5" />
    <path d="M19 8v9a2 2 0 0 1-2 2H7" />
  </Icon>
);

export const LyricsIcon = () => (
  <Icon>
    <path d="M4 6h10M4 10h14M4 14h8" />
    <path d="M17 13v5.5a1.5 1.5 0 1 1-1.5-1.5H17" />
  </Icon>
);

export const VisualsIcon = () => (
  <Icon>
    <path d="M3 17c2.5-6 5-9 7-9s3 4 5 4 3.5-3 6-5" />
    <path d="M3 21h18" />
  </Icon>
);

export const SkinsIcon = () => (
  <Icon>
    <circle cx="12" cy="12" r="9" />
    <circle cx="12" cy="12" r="2.5" />
    <path d="M12 6.5a5.5 5.5 0 0 1 5.5 5.5" />
  </Icon>
);

export const ChevronDownBigIcon = () => (
  <Icon>
    <path d="m6 9 6 6 6-6" />
  </Icon>
);

export const ChannelUpIcon = () => (
  <Icon>
    <path d="m7 14 5-5 5 5" />
  </Icon>
);

export const ChannelDownIcon = () => (
  <Icon>
    <path d="m7 10 5 5 5-5" />
  </Icon>
);

export const MarkIcon = () => (
  <Icon>
    <path d="M6 4h12v17l-6-4-6 4V4Z" />
    <path d="M12 8v5M9.5 10.5h5" />
  </Icon>
);

export const StartOverIcon = () => (
  <Icon>
    <path d="M4 5v6h6" />
    <path d="M5.5 15a7 7 0 1 0 1.6-7.3L4 11" />
  </Icon>
);

export const LastChannelIcon = () => (
  <Icon>
    <path d="M9 7 4 12l5 5" />
    <path d="M4 12h10a6 6 0 0 1 6 6" />
  </Icon>
);
