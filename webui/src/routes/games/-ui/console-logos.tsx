/**
 * Crisp inline SVG console emblem marks (`ConsoleLogo`) and full wide brand
 * wordmark lockups (`ConsoleWordmark`) for pure-logo Browse by Console tiles
 * and dedicated Console Hub hero banners.
 */

export const CONSOLE_BRAND_RGB: Record<string, string> = {
  snes: '139, 92, 246',
  nes: '229, 57, 53',
  n64: '30, 136, 229',
  gba: '92, 107, 192',
  gbc: '168, 85, 247',
  gb: '132, 169, 76',
  nds: '56, 189, 248',
  gamecube: '124, 92, 250',
  genesis: '59, 130, 246',
  dreamcast: '255, 107, 43',
  saturn: '251, 191, 36',
  psx: '239, 68, 68',
  ps2: '56, 189, 248',
  psp: '161, 161, 170',
};

export function ConsoleLogo({ code, size = 34 }: { code: string; size?: number }) {
  const key = code.toLowerCase();
  switch (key) {
    case 'snes':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <g transform="rotate(-18 20 20)">
            <ellipse cx="14.5" cy="14" rx="5.2" ry="3.8" fill="#E53935" />
            <ellipse cx="25.5" cy="14" rx="5.2" ry="3.8" fill="#1E88E5" />
            <ellipse cx="14.5" cy="25.5" rx="5.2" ry="3.8" fill="#FDD835" />
            <ellipse cx="25.5" cy="25.5" rx="5.2" ry="3.8" fill="#43A047" />
          </g>
        </svg>
      );

    case 'nes':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect x="3" y="10" width="34" height="20" rx="3.5" fill="#E5E7EB" />
          <rect x="5.5" y="12.5" width="29" height="15" rx="2" fill="#27272A" />
          <path d="M11 16.5v7M7.5 20h7" stroke="#E5E7EB" strokeWidth="2.4" strokeLinecap="square" />
          <rect x="17.5" y="21.5" width="3.5" height="1.8" rx="0.9" fill="#9CA3AF" />
          <rect x="22" y="21.5" width="3.5" height="1.8" rx="0.9" fill="#9CA3AF" />
          <circle cx="28.3" cy="21" r="2.1" fill="#E53935" />
          <circle cx="32.5" cy="21" r="2.1" fill="#E53935" />
        </svg>
      );

    case 'n64':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <polygon points="8,11 14,8 14,32 8,29" fill="#1E88E5" />
          <polygon points="14,8 26,24 26,32 14,16" fill="#E53935" />
          <polygon points="26,8 32,11 32,29 26,32" fill="#43A047" />
          <polygon points="8,11 14,8 20,11 14,14" fill="#FDD835" />
          <polygon points="20,11 26,8 32,11 26,14" fill="#FDD835" />
        </svg>
      );

    case 'gba':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect x="3" y="10" width="34" height="20" rx="8" fill="#5C6BC0" />
          <rect x="12" y="13.5" width="16" height="12.5" rx="2" fill="#18181B" />
          <rect x="13.5" y="15" width="13" height="9.5" rx="1" fill="#90CAF9" opacity="0.85" />
          <path d="M8.5 18v5M6 20.5h5" stroke="#E5E7EB" strokeWidth="2" strokeLinecap="round" />
          <circle cx="31" cy="21.5" r="1.7" fill="#E5E7EB" />
          <circle cx="34.2" cy="19" r="1.7" fill="#E5E7EB" />
        </svg>
      );

    case 'gbc':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect x="10" y="4" width="20" height="32" rx="4" fill="#7E57C2" />
          <rect x="13" y="7.5" width="14" height="11" rx="1.5" fill="#18181B" />
          <path
            d="M15 13a5 5 0 0 1 10 0"
            stroke="#EF5350"
            strokeWidth="2.2"
            strokeLinecap="round"
          />
          <path
            d="M16.5 14.5a3.5 3.5 0 0 1 7 0"
            stroke="#FFCA28"
            strokeWidth="2"
            strokeLinecap="round"
          />
          <path d="M18 16a2 2 0 0 1 4 0" stroke="#66BB6A" strokeWidth="1.8" strokeLinecap="round" />
          <path
            d="M15 24v4.5M12.8 26.2h4.4"
            stroke="#E5E7EB"
            strokeWidth="1.8"
            strokeLinecap="round"
          />
          <circle cx="24" cy="27.2" r="1.4" fill="#EC407A" />
          <circle cx="26.8" cy="25" r="1.4" fill="#EC407A" />
        </svg>
      );

    case 'gb':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <path
            d="M10 6a3 3 0 0 1 3-3h14a3 3 0 0 1 3 3v26a5 5 0 0 1-5 5H13a3 3 0 0 1-3-3V6z"
            fill="#D4D4D8"
          />
          <rect x="13" y="6.5" width="14" height="11" rx="1.5" fill="#3F3F46" />
          <rect x="15" y="8.2" width="10" height="7.6" rx="0.8" fill="#84A94C" />
          <path
            d="M15 23v4.5M12.8 25.2h4.4"
            stroke="#27272A"
            strokeWidth="1.9"
            strokeLinecap="round"
          />
          <circle cx="23.8" cy="26.4" r="1.5" fill="#9D174D" />
          <circle cx="26.6" cy="24.2" r="1.5" fill="#9D174D" />
        </svg>
      );

    case 'nds':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect x="7" y="7" width="17" height="13" rx="2.5" stroke="#E5E7EB" strokeWidth="2.8" />
          <rect x="16" y="20" width="17" height="13" rx="2.5" stroke="#94A3B8" strokeWidth="2.8" />
          <rect x="10.5" y="10.5" width="10" height="6" rx="1" fill="#38BDF8" opacity="0.85" />
          <rect x="19.5" y="23.5" width="10" height="6" rx="1" fill="#38BDF8" opacity="0.55" />
        </svg>
      );

    case 'gamecube':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <polygon points="20,4 34,12 34,28 20,36 6,28 6,12" fill="#5E4DB2" />
          <polygon points="20,4 34,12 20,20 6,12" fill="#8B7CE6" />
          <polygon points="20,20 34,12 34,28 20,36" fill="#43358B" />
          <polygon points="20,12 27,16 27,24 20,28 13,24 13,16" fill="#18181B" />
          <polygon
            points="20,14.5 24.8,17.2 24.8,22.8 20,25.5 15.2,22.8 15.2,17.2"
            fill="#A594F9"
          />
        </svg>
      );

    case 'genesis':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect
            x="4"
            y="10"
            width="32"
            height="20"
            rx="4"
            fill="#18181B"
            stroke="#3B82F6"
            strokeWidth="2"
          />
          <path d="M9 17h22M9 23h22" stroke="#60A5FA" strokeWidth="2.2" strokeLinecap="round" />
        </svg>
      );

    case 'dreamcast':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <path
            d="M21 21.5c1.5-1.5 1.2-4-0.8-4.8-2.6-1-5.4 0.8-5.7 3.6-0.4 3.8 2.8 7 6.8 6.8 5.2-0.2 9.2-4.8 8.7-10.2-0.6-6.6-6.6-11.2-13.2-10.4-7.5 0.9-12.7 7.8-11.6 15.3 1 6.7 6.8 11.7 13.8 12"
            stroke="#FF6B2B"
            strokeWidth="3.2"
            strokeLinecap="round"
          />
        </svg>
      );

    case 'saturn':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <circle cx="20" cy="20" r="9.5" fill="#3B82F6" />
          <ellipse
            cx="20"
            cy="20"
            rx="16.5"
            ry="5.2"
            transform="rotate(-22 20 20)"
            stroke="#FBBF24"
            strokeWidth="2.8"
          />
        </svg>
      );

    case 'psx':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <path
            d="M16 7v25l5-1.6V14.5l4.2 1.4c2.4.8 3.6 2.3 3.6 4.4 0 2.1-1.3 3.3-3.6 2.5L21 21.4v4.8l4.5 1.5c5.2 1.7 8.5-.7 8.5-5.6 0-4.4-2.8-7.4-7.8-9L16 7z"
            fill="#EF4444"
          />
          <path
            d="M5 27.6c0 2.5 3.1 4.1 8.4 2.4l2.6-.8v-4l-4.2 1.4c-1.8.6-2.8.1-2.8-.7 0-.8 1-1.5 2.9-2.1l4.1-1.3v-4l-7.2 2.4C6.2 21.8 5 24.4 5 27.6z"
            fill="#3B82F6"
          />
          <path
            d="M21 29.8l11.2-3.7c2.4-.8 3.3-2 3.3-3.4 0-1.9-1.9-3.1-5.2-3.1-2.2 0-4.6.6-7.3 1.5l-2 .7v3.8l4.9-1.6c2-.7 3.3-.4 3.3.4 0 .7-.8 1.3-2.5 1.9L21 27.8v2z"
            fill="#FACC15"
          />
          <path d="M16 7v25l3-1V8l-3-1z" fill="#22C55E" opacity="0.9" />
        </svg>
      );

    case 'ps2':
      return (
        <svg width={size} height={size} viewBox="0 0 44 40" fill="none" aria-hidden="true">
          <path
            d="M4 27V13h9v7H7.5M18 27h8v-7h-8v-7h8M31 13h9v7h-9v7h9"
            stroke="#38BDF8"
            strokeWidth="2.8"
            strokeLinecap="square"
            strokeLinejoin="miter"
          />
        </svg>
      );

    case 'psp':
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect
            x="3"
            y="11"
            width="34"
            height="18"
            rx="9"
            fill="#27272A"
            stroke="#A1A1AA"
            strokeWidth="1.8"
          />
          <rect
            x="11"
            y="14"
            width="18"
            height="12"
            rx="1.5"
            fill="#0F172A"
            stroke="#38BDF8"
            strokeWidth="1.2"
          />
          <circle cx="7.5" cy="20" r="1.8" fill="#E5E7EB" />
          <circle cx="32.5" cy="20" r="1.8" fill="#E5E7EB" />
        </svg>
      );

    default:
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect
            x="4"
            y="10"
            width="32"
            height="20"
            rx="6"
            stroke="currentColor"
            strokeWidth="2.2"
          />
          <path d="M12 17v6M9 20h6" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
          <circle cx="27" cy="18.5" r="1.6" fill="currentColor" />
          <circle cx="30" cy="21.5" r="1.6" fill="currentColor" />
        </svg>
      );
  }
}

/**
 * Wide, iconic pure-logo console brand lockup for Browse by Console cards and
 * Console Hub heroes (zero extra card prose needed).
 */
export function ConsoleWordmark({ code, className }: { code: string; className?: string }) {
  const key = code.toLowerCase();
  const baseProps = {
    viewBox: '0 0 220 72',
    fill: 'none',
    className,
    'aria-hidden': true as const,
  };

  switch (key) {
    case 'snes':
      return (
        <svg {...baseProps}>
          <g transform="translate(12 14) rotate(-18 22 22)">
            <ellipse cx="14" cy="15" rx="7.2" ry="5.1" fill="#E53935" />
            <ellipse cx="30" cy="15" rx="7.2" ry="5.1" fill="#1E88E5" />
            <ellipse cx="14" cy="29" rx="7.2" ry="5.1" fill="#FDD835" />
            <ellipse cx="30" cy="29" rx="7.2" ry="5.1" fill="#43A047" />
          </g>
          <text
            x="66"
            y="34"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="16"
            fontWeight="900"
            fontStyle="italic"
            letterSpacing="2.4"
          >
            SUPER
          </text>
          <text
            x="66"
            y="53"
            fill="#E2E8F0"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="19"
            fontWeight="900"
            letterSpacing="1.6"
          >
            NINTENDO
          </text>
        </svg>
      );

    case 'nes':
      return (
        <svg {...baseProps}>
          <rect x="22" y="13" width="176" height="46" rx="23" stroke="#EF4444" strokeWidth="3.2" />
          <text
            x="110"
            y="45"
            textAnchor="middle"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="28"
            fontWeight="900"
            fontStyle="italic"
            letterSpacing="5"
          >
            NES
          </text>
        </svg>
      );

    case 'n64':
      return (
        <svg {...baseProps}>
          <g transform="translate(22 10) scale(1.25)">
            <polygon points="8,10 14,7 14,33 8,30" fill="#1E88E5" />
            <polygon points="14,7 26,24 26,33 14,16" fill="#E53935" />
            <polygon points="26,7 32,10 32,30 26,33" fill="#43A047" />
            <polygon points="8,10 14,7 20,10 14,13" fill="#FDD835" />
            <polygon points="20,10 26,7 32,10 26,13" fill="#FDD835" />
          </g>
          <text
            x="76"
            y="34"
            fill="#CBD5E1"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="12"
            fontWeight="800"
            letterSpacing="2.5"
          >
            NINTENDO
          </text>
          <text
            x="76"
            y="56"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="28"
            fontWeight="900"
            fontStyle="italic"
            letterSpacing="1"
          >
            64
          </text>
        </svg>
      );

    case 'gba':
      return (
        <svg {...baseProps}>
          <text
            x="110"
            y="31"
            textAnchor="middle"
            fill="#A5B4FC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="14"
            fontWeight="800"
            fontStyle="italic"
            letterSpacing="2.8"
          >
            GAME BOY
          </text>
          <text
            x="110"
            y="54"
            textAnchor="middle"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="24"
            fontWeight="900"
            fontStyle="italic"
            letterSpacing="2.2"
          >
            ADVANCE
          </text>
        </svg>
      );

    case 'gbc':
      return (
        <svg {...baseProps}>
          <text
            x="110"
            y="30"
            textAnchor="middle"
            fill="#E2E8F0"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="15"
            fontWeight="900"
            fontStyle="italic"
            letterSpacing="2.5"
          >
            GAME BOY
          </text>
          <text
            x="110"
            y="54"
            textAnchor="middle"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="22"
            fontWeight="900"
            letterSpacing="3"
          >
            <tspan fill="#F43F5E">C</tspan>
            <tspan fill="#A855F7">O</tspan>
            <tspan fill="#38BDF8">L</tspan>
            <tspan fill="#FACC15">O</tspan>
            <tspan fill="#4ADE80">R</tspan>
          </text>
        </svg>
      );

    case 'gb':
      return (
        <svg {...baseProps}>
          <text
            x="110"
            y="44"
            textAnchor="middle"
            fill="#E2E8F0"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="24"
            fontWeight="900"
            fontStyle="italic"
            letterSpacing="2.4"
          >
            GAME BOY
          </text>
          <rect x="44" y="52" width="132" height="3" rx="1.5" fill="#84A94C" opacity="0.85" />
        </svg>
      );

    case 'nds':
      return (
        <svg {...baseProps}>
          <text
            x="22"
            y="44"
            fill="#CBD5E1"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="16"
            fontWeight="800"
            letterSpacing="2.4"
          >
            NINTENDO
          </text>
          <g transform="translate(132 18)">
            <rect x="0" y="0" width="19" height="14" rx="2.5" stroke="#F8FAFC" strokeWidth="2.8" />
            <rect x="9" y="16" width="19" height="14" rx="2.5" stroke="#94A3B8" strokeWidth="2.8" />
          </g>
          <text
            x="166"
            y="46"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="24"
            fontWeight="900"
            letterSpacing="1"
          >
            DS
          </text>
        </svg>
      );

    case 'gamecube':
      return (
        <svg {...baseProps}>
          <g transform="translate(16 12) scale(1.18)">
            <polygon points="20,4 34,12 34,28 20,36 6,28 6,12" fill="#5E4DB2" />
            <polygon points="20,4 34,12 20,20 6,12" fill="#8B7CE6" />
            <polygon points="20,20 34,12 34,28 20,36" fill="#43358B" />
            <polygon points="20,12 27,16 27,24 20,28 13,24 13,16" fill="#18181B" />
            <polygon
              points="20,14.5 24.8,17.2 24.8,22.8 20,25.5 15.2,22.8 15.2,17.2"
              fill="#A594F9"
            />
          </g>
          <text
            x="66"
            y="44"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="21"
            fontWeight="900"
            letterSpacing="1.8"
          >
            GAMECUBE
          </text>
        </svg>
      );

    case 'genesis':
      return (
        <svg {...baseProps}>
          <text
            x="110"
            y="24"
            textAnchor="middle"
            fill="#60A5FA"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="13"
            fontWeight="900"
            letterSpacing="5"
          >
            SEGA
          </text>
          <text
            x="110"
            y="50"
            textAnchor="middle"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="25"
            fontWeight="900"
            fontStyle="italic"
            letterSpacing="3.4"
          >
            GENESIS
          </text>
          <line x1="32" y1="57" x2="188" y2="57" stroke="#3B82F6" strokeWidth="2" opacity="0.85" />
        </svg>
      );

    case 'dreamcast':
      return (
        <svg {...baseProps}>
          <g transform="translate(14 14) scale(1.1)">
            <path
              d="M21 21.5c1.5-1.5 1.2-4-0.8-4.8-2.6-1-5.4 0.8-5.7 3.6-0.4 3.8 2.8 7 6.8 6.8 5.2-0.2 9.2-4.8 8.7-10.2-0.6-6.6-6.6-11.2-13.2-10.4-7.5 0.9-12.7 7.8-11.6 15.3 1 6.7 6.8 11.7 13.8 12"
              stroke="#FF6B2B"
              strokeWidth="3.3"
              strokeLinecap="round"
            />
          </g>
          <text
            x="64"
            y="44"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="23"
            fontWeight="700"
            letterSpacing="0.8"
          >
            Dreamcast
          </text>
        </svg>
      );

    case 'saturn':
      return (
        <svg {...baseProps}>
          <g transform="translate(14 14) scale(1.1)">
            <circle cx="20" cy="20" r="9.5" fill="#3B82F6" />
            <ellipse
              cx="20"
              cy="20"
              rx="16.5"
              ry="5.2"
              transform="rotate(-22 20 20)"
              stroke="#FBBF24"
              strokeWidth="2.8"
            />
          </g>
          <text
            x="66"
            y="30"
            fill="#94A3B8"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="11"
            fontWeight="800"
            letterSpacing="4"
          >
            SEGA
          </text>
          <text
            x="66"
            y="50"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="23"
            fontWeight="900"
            letterSpacing="2.4"
          >
            SATURN
          </text>
        </svg>
      );

    case 'psx':
      return (
        <svg {...baseProps}>
          <g transform="translate(12 13) scale(1.15)">
            <path
              d="M16 7v25l5-1.6V14.5l4.2 1.4c2.4.8 3.6 2.3 3.6 4.4 0 2.1-1.3 3.3-3.6 2.5L21 21.4v4.8l4.5 1.5c5.2 1.7 8.5-.7 8.5-5.6 0-4.4-2.8-7.4-7.8-9L16 7z"
              fill="#EF4444"
            />
            <path
              d="M5 27.6c0 2.5 3.1 4.1 8.4 2.4l2.6-.8v-4l-4.2 1.4c-1.8.6-2.8.1-2.8-.7 0-.8 1-1.5 2.9-2.1l4.1-1.3v-4l-7.2 2.4C6.2 21.8 5 24.4 5 27.6z"
              fill="#3B82F6"
            />
            <path
              d="M21 29.8l11.2-3.7c2.4-.8 3.3-2 3.3-3.4 0-1.9-1.9-3.1-5.2-3.1-2.2 0-4.6.6-7.3 1.5l-2 .7v3.8l4.9-1.6c2-.7 3.3-.4 3.3.4 0 .7-.8 1.3-2.5 1.9L21 27.8v2z"
              fill="#FACC15"
            />
            <path d="M16 7v25l3-1V8l-3-1z" fill="#22C55E" opacity="0.9" />
          </g>
          <text
            x="64"
            y="44"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="23"
            fontWeight="800"
            letterSpacing="0.6"
          >
            PlayStation
          </text>
        </svg>
      );

    case 'ps2':
      return (
        <svg {...baseProps}>
          <path
            d="M42 54V18h30v18H54M92 54h28V36H92V18h28M140 18h34v18h-34v18h34"
            stroke="#38BDF8"
            strokeWidth="5.2"
            strokeLinecap="square"
            strokeLinejoin="miter"
          />
        </svg>
      );

    case 'psp':
      return (
        <svg {...baseProps}>
          <path
            d="M44 52V20h26c6 0 10 3.5 10 9s-4 9-10 9H54M94 52h24c6 0 10-3 10-8s-4-8-10-8h-14c-6 0-10-3-10-8s4-8 10-8h24M144 52V20h26c6 0 10 3.5 10 9s-4 9-10 9h-16"
            stroke="#E5E7EB"
            strokeWidth="4.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      );

    default:
      return (
        <svg {...baseProps}>
          <text
            x="110"
            y="44"
            textAnchor="middle"
            fill="#F8FAFC"
            fontFamily="system-ui, -apple-system, sans-serif"
            fontSize="24"
            fontWeight="900"
            letterSpacing="2"
          >
            {code.toUpperCase()}
          </text>
        </svg>
      );
  }
}
