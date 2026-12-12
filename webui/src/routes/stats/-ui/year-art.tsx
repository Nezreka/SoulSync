/**
 * An image that becomes its fallback when it fails to load, not only when it
 * has no url (#2483: the Year in Review showed broken-image squares wherever
 * a picture didn't load, a Safari "?" box on an iPhone). Every slide's art
 * goes through this, so a library with patchy pictures still reads cleanly.
 */
import { useState, type ReactNode } from 'react';

export function ArtOr({
  src,
  alt = '',
  className,
  fallback,
}: {
  src?: string | null;
  alt?: string;
  className?: string;
  /** what shows in its place: an initial, a note, or nothing */
  fallback: ReactNode;
}) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  if (!src || failedSrc === src) return <>{fallback}</>;
  return (
    <img
      className={className}
      src={src}
      alt={alt}
      loading="lazy"
      onError={() => setFailedSrc(src)}
    />
  );
}
