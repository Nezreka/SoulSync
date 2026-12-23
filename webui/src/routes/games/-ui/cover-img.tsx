import { useState, type ReactNode } from 'react';

/** A cover or a logo; without one, or when it won't load, what stands in for
 *  it. Never the browser's broken picture. */
export function CoverImg({
  src,
  alt,
  className,
  loading,
  fallback,
}: {
  src: string | null | undefined;
  alt: string;
  className?: string;
  loading?: 'lazy';
  fallback: ReactNode;
}) {
  const [failed, setFailed] = useState<string | null>(null);
  if (!src || failed === src) return <>{fallback}</>;
  return (
    <img
      src={src}
      alt={alt}
      className={className}
      loading={loading}
      onError={() => setFailed(src)}
    />
  );
}
