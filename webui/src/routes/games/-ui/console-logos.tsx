/**
 * Crisp inline SVG console emblem marks for Browse by Console tiles and
 * title-page headers. Pure vector, scales cleanly at any DPI, zero external
 * network dependencies.
 */

export function ConsoleLogo({ code, size = 34 }: { code: string; size?: number }) {
  const key = code.toLowerCase();
  switch (key) {
    case 'snes':
      // Iconic 4-button slanted diamond emblem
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
      // Classic NES controller / red-accent pill emblem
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
      // 3D four-color isometric "N" prism mark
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
      // Wide-body handheld silhouette with accent screen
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
      // Game Boy Color rainbow arc + handheld mark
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
      // Classic vertical DMG Game Boy silhouette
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
      // Iconic Nintendo DS dual offset screen squares
      return (
        <svg width={size} height={size} viewBox="0 0 40 40" fill="none" aria-hidden="true">
          <rect x="7" y="7" width="17" height="13" rx="2.5" stroke="#E5E7EB" strokeWidth="2.8" />
          <rect x="16" y="20" width="17" height="13" rx="2.5" stroke="#94A3B8" strokeWidth="2.8" />
          <rect x="10.5" y="10.5" width="10" height="6" rx="1" fill="#38BDF8" opacity="0.85" />
          <rect x="19.5" y="23.5" width="10" height="6" rx="1" fill="#38BDF8" opacity="0.55" />
        </svg>
      );

    case 'gamecube':
      // Iconic GameCube isometric purple cube-in-cube "G"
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
      // Classic Sega Genesis bold twin-stripe blue emblem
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
          <text
            x="20"
            y="22.8"
            textAnchor="middle"
            fill="#F8FAFC"
            fontSize="8.5"
            fontWeight="900"
            fontFamily="system-ui, sans-serif"
            letterSpacing="0.8"
          >
            16-BIT
          </text>
        </svg>
      );

    case 'dreamcast':
      // Iconic Dreamcast orange swirl spiral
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
      // Sega Saturn ringed planet emblem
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
      // Iconic PlayStation 4-color P + ribbon S mark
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
      // Iconic PlayStation 2 sleek blue geometric wordmark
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
      // PSP wide handheld pill silhouette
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
