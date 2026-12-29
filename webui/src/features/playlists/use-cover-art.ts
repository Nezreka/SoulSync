/**
 * making a cover for a playlist: opens straight into making one, shows it as a
 * preview, and only `use` puts it on the playlist. the manager's sheet and the
 * player's are two looks at this. an ai image on the free tier is one every
 * 45s, so a refusal is a countdown instead of an error you have to read.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import {
  applyCoverArt,
  CoverArtError,
  type CoverArtPreview,
  type CoverLook,
  discardCoverArtPreview,
  generateCoverArt,
  needsName,
  setCoverArtName,
} from './cover-art';

/** the server's message without its own "try again in Ns", the button counts down instead. */
export function withoutRetryHint(message: string): string {
  return message.replace(/\s*(?:Try again in \d+s|Повторите через \d+ с)\.?\s*$/i, '').trim();
}

export function useCoverArt({
  playlistId,
  onClose,
  onApplied,
}: {
  playlistId: number;
  onClose: () => void;
  /** the cover is on the playlist now: refetch it. */
  onApplied: () => void;
}) {
  const { t } = useTranslation();
  const [preview, setPreview] = useState<CoverArtPreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [readyAt, setReadyAt] = useState<number | null>(null);
  // the playlist's name drawn on the cover. a ref too, so generate reads the
  // current choice without being rebuilt (that would re-run the first generate)
  const [showName, setShowName] = useState(true);
  const showNameRef = useRef(true);
  const [look, setLook] = useState<CoverLook>('collage');
  const lookRef = useRef<CoverLook>('collage');
  const [renaming, setRenaming] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const attempt = useRef(0);
  const alive = useRef(true);
  // the apply owns the preview from here: closing mid-save must not throw it away
  const saving = useRef(false);
  const madePreview = useRef(false);

  const close = useCallback(() => {
    if (madePreview.current && !saving.current) void discardCoverArtPreview(playlistId);
    onClose();
  }, [onClose, playlistId]);

  const generate = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await generateCoverArt(
        playlistId,
        attempt.current,
        showNameRef.current,
        lookRef.current,
      );
      if (!alive.current) return;
      madePreview.current = true;
      attempt.current += 1;
      setPreview(result);
      // keyed: no wait. free: the next one is 45s out, show that up front
      const at = Date.now();
      setNow(at);
      setReadyAt(result.keyed || lookRef.current !== 'ai' ? null : at + 46_000);
    } catch (err) {
      if (!alive.current) return;
      const wait = err instanceof CoverArtError ? err.retryAfter : null;
      setError(
        withoutRetryHint(
          err instanceof Error
            ? err.message
            : t('sync.playlist.couldNotMakeCover', { defaultValue: "Couldn't make a cover" }),
        ),
      );
      const at = Date.now();
      setNow(at);
      setReadyAt(wait ? at + wait * 1000 : null);
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [playlistId, t]);

  // once per open. strict mode runs effects twice, and a second free call
  // inside 45s would just come back refused
  const started = useRef(false);
  useEffect(() => {
    alive.current = true;
    if (!started.current) {
      started.current = true;
      void generate();
    }
    return () => {
      alive.current = false;
    };
  }, [generate]);

  // tick only while there's a countdown to show
  const waiting = readyAt !== null && readyAt > now;
  useEffect(() => {
    if (readyAt === null) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [readyAt]);
  const secondsLeft = waiting && readyAt !== null ? Math.ceil((readyAt - now) / 1000) : 0;

  const setName = async (next: boolean) => {
    showNameRef.current = next;
    setShowName(next);
    if (!preview) return;
    setRenaming(true);
    setError(null);
    try {
      const result = await setCoverArtName(playlistId, next, lookRef.current);
      if (!alive.current) return;
      setPreview((current) => (current ? { ...current, ...result } : current));
    } catch (err) {
      if (!alive.current) return;
      showNameRef.current = !next;
      setShowName(!next);
      setError(
        err instanceof Error
          ? err.message
          : t('sync.playlist.couldNotChangeCover', { defaultValue: "Couldn't change the cover" }),
      );
    } finally {
      if (alive.current) setRenaming(false);
    }
  };

  const pick = (next: CoverLook) => {
    if (lookRef.current === next) return;
    lookRef.current = next;
    setLook(next);
    attempt.current = 0;
    setReadyAt(null);
    void generate();
  };

  const use = async () => {
    if (!preview || applying) return;
    saving.current = true;
    setApplying(true);
    setError(null);
    try {
      await applyCoverArt(playlistId);
      onApplied();
      onClose();
    } catch (err) {
      saving.current = false;
      setError(
        err instanceof Error
          ? err.message
          : t('sync.playlist.couldNotSaveCover', { defaultValue: "Couldn't save the cover" }),
      );
    } finally {
      if (alive.current) setApplying(false);
    }
  };

  return {
    preview,
    loading,
    applying,
    error,
    /** the free tier's wait, in whole seconds */
    waiting,
    secondsLeft,
    look,
    pick,
    /** the name is on it: always, for a cover that's nothing else */
    showName: showName || needsName(look),
    setName,
    another: generate,
    use,
    close,
    busy: loading || applying || renaming,
  };
}
