/**
 * Official console vector logos (bundled locally under /static/img/consoles/*.svg,
 * mirroring /static/img/brands/* for music & video services).
 *
 * Exports:
 *   - CONSOLE_BRAND_RGB: per-console RGB accent for ambient hero/card glows
 *   - consoleLogoUrl(code): resolved URL to the console's official SVG logo
 *   - ConsoleWordmark: full-width official console logo for Search cards & Console Hub hero
 *   - ConsoleLogo: compact official console logo for BIOS cards, Core cards & title pills
 */

import { appURL } from '@/platform/url-base';

export const CONSOLE_BRAND_RGB: Record<string, string> = {
  snes: '124, 58, 237',
  nes: '239, 68, 68',
  n64: '34, 197, 94',
  gba: '99, 102, 241',
  gbc: '168, 85, 247',
  gb: '148, 163, 184',
  nds: '56, 189, 248',
  gamecube: '129, 140, 248',
  gc: '129, 140, 248',
  genesis: '59, 130, 246',
  dreamcast: '249, 115, 22',
  dc: '249, 115, 22',
  saturn: '250, 204, 21',
  psx: '59, 130, 246',
  ps1: '59, 130, 246',
  ps2: '56, 189, 248',
  ps3: '125, 211, 252',
  ps4: '0, 112, 209',
  ps5: '0, 112, 209',
  xbox: '34, 197, 94',
  xbox360: '132, 204, 22',
  x360: '132, 204, 22',
  psp: '14, 165, 233',
  segacd: '96, 165, 250',
  sms: '239, 68, 68',
  gg: '34, 197, 94',
  pce: '244, 63, 94',
  atari2600: '239, 68, 68',
  neogeo: '217, 186, 99',
};

const CODE_TO_FILE: Record<string, string> = {
  snes: 'snes',
  sfc: 'snes',
  nes: 'nes',
  famicom: 'nes',
  n64: 'n64',
  gba: 'gba',
  gbc: 'gbc',
  gb: 'gb',
  nds: 'nds',
  ds: 'nds',
  gamecube: 'gamecube',
  gc: 'gamecube',
  gcn: 'gamecube',
  genesis: 'genesis',
  md: 'genesis',
  megadrive: 'genesis',
  dreamcast: 'dreamcast',
  dc: 'dreamcast',
  saturn: 'saturn',
  psx: 'psx',
  ps1: 'psx',
  playstation: 'psx',
  ps2: 'ps2',
  ps3: 'ps3',
  playstation3: 'ps3',
  xbox: 'xbox',
  xbox360: 'xbox360',
  x360: 'xbox360',
  psp: 'psp',
  segacd: 'segacd',
  sms: 'sms',
  gg: 'gg',
  pce: 'pce',
  tg16: 'pce',
  atari2600: 'atari2600',
  neogeo: 'neogeo',
};

export function consoleLogoUrl(code: string): string | null {
  const slug = CODE_TO_FILE[(code || '').trim().toLowerCase()];
  if (!slug) return null;
  return appURL(`/static/img/consoles/${slug}.svg`);
}

function FallbackMark({
  code,
  size,
  className,
}: {
  code: string;
  size: number;
  className?: string;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 36 36"
      fill="none"
      className={className}
      aria-hidden="true"
    >
      <rect x="4" y="9" width="28" height="18" rx="6" fill="currentColor" opacity="0.16" />
      <text
        x="18"
        y="21"
        textAnchor="middle"
        fill="currentColor"
        fontSize="9"
        fontWeight="800"
        fontFamily="system-ui, sans-serif"
      >
        {(code || 'GAME').slice(0, 4).toUpperCase()}
      </text>
    </svg>
  );
}

/**
 * Full-width official console brand wordmark logo.
 * Used on pure console cards (/games/search) and Console Hub hero banners (/games/$system).
 */
export function ConsoleWordmark({ code, className }: { code: string; className?: string }) {
  const src = consoleLogoUrl(code);
  if (!src) {
    return <FallbackMark code={code} size={44} className={className} />;
  }
  return (
    <img
      src={src}
      alt=""
      aria-hidden="true"
      className={className}
      decoding="async"
      draggable={false}
    />
  );
}

/**
 * Compact official console logo used in BIOS cards, Emulator Core cards,
 * console switcher chips, and title page pills.
 */
export function ConsoleLogo({
  code,
  size = 24,
  className,
}: {
  code: string;
  size?: number;
  className?: string;
}) {
  const src = consoleLogoUrl(code);
  if (!src) {
    return <FallbackMark code={code} size={size} className={className} />;
  }
  const width = Math.round(size * 2.15);
  return (
    <img
      src={src}
      alt=""
      aria-hidden="true"
      className={className}
      decoding="async"
      draggable={false}
      style={{
        height: size,
        width: 'auto',
        maxWidth: width,
        objectFit: 'contain',
        display: 'block',
        flexShrink: 0,
      }}
    />
  );
}
