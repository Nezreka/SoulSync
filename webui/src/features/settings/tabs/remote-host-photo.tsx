/** what a paired console or PC looks like, on the Games page and in Settings.
 *  photos and their licenses: THIRD_PARTY_NOTICES.md */
import { appURL } from '@/platform/url-base';

export const PHOTOS: Record<string, string> = {
  PS5: '/static/img/consoles/photo/ps5.webp',
  PS4: '/static/img/consoles/photo/ps4.webp',
};

export const modelOf = (host: { kind: string; metadata?: Record<string, unknown> }) =>
  host.kind === 'moonlight'
    ? 'PC'
    : String(host.metadata?.host_type ?? 'PS5').toUpperCase() === 'PS4'
      ? 'PS4'
      : 'PS5';

export function HostPhoto({ model, className }: { model: string; className?: string }) {
  const photo = PHOTOS[model];
  if (photo)
    return (
      <img className={className} data-model={model} src={appURL(photo)} alt="" loading="lazy" />
    );
  return (
    <svg className={className} data-model="PC" viewBox="0 0 220 150" fill="none" aria-hidden="true">
      <defs>
        <linearGradient id="rp-screen" x1="0" y1="0" x2="1" y2="1">
          <stop stopColor="currentColor" stopOpacity="0.55" />
          <stop offset="1" stopColor="currentColor" stopOpacity="0.08" />
        </linearGradient>
      </defs>
      <rect x="4" y="10" width="146" height="90" rx="8" fill="black" />
      <rect x="10" y="16" width="134" height="78" rx="4" fill="url(#rp-screen)" />
      <path d="M66 100h22l5 26H61z" fill="black" />
      <rect x="46" y="124" width="62" height="6" rx="3" fill="black" />
      <rect x="160" y="22" width="54" height="108" rx="7" fill="black" />
      <rect x="166" y="28" width="42" height="96" rx="4" fill="url(#rp-screen)" />
      <circle cx="187" cy="54" r="15" stroke="currentColor" strokeWidth="2.5" />
      <circle cx="187" cy="92" r="15" stroke="currentColor" strokeWidth="2.5" />
    </svg>
  );
}
