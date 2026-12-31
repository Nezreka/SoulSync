import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { ReassignAlbum, ReassignArtist, ReassignPreview } from '../-artist-detail.reassign';

import {
  albumBits,
  cssUrl,
  applyReassign,
  describeMapping,
  describeMatch,
  fetchReassignAlbums,
  previewReassign,
  searchReassignArtists,
} from '../-artist-detail.reassign';
import { fetchReidentifySources } from '../-artist-detail.reidentify';
import { BodyPortal } from './portal';

/**
 * Reassign an album to a different artist.
 *
 * Three steps in the order the user thinks about it: find the ARTIST it should
 * belong to, pick one of THEIR releases, review how the tracks line up.
 *
 * Steps 1 and 2 are the safety property. You never type an artist name — you
 * pick a real one and then a real release of theirs, so the identity handed to
 * the import pipeline is one the source can actually resolve.
 *
 * Step 3 exists because an album is many files. A silent wrong guess is many
 * misfiled tracks, so the mapping is shown — including WHY each pairing was
 * proposed and which files could not be placed — before anything is staged.
 *
 * LAYOUT: this is the album-scale sibling of the re-identify modal and uses its
 * chassis exactly. `.reid-modal` is a flex COLUMN whose children are hero /
 * tabs / search / `.reid-results` / footer as SIBLINGS. `.reid-results` is the
 * scroll region and holds only the step's content — an earlier version nested
 * the tabs and search bar inside it, which scrolled the controls away with the
 * list and is why it read as makeshift.
 */

type Step = 'artist' | 'album' | 'preview';

const STEP_ORDER: Step[] = ['artist', 'album', 'preview'];

export function ReassignModal({
  albumId,
  albumTitle,
  currentArtist,
  imageUrl,
  onClose,
  onApplied,
}: {
  albumId: unknown;
  albumTitle: string;
  currentArtist: string;
  imageUrl?: string;
  onClose: () => void;
  onApplied?: () => void;
}) {
  const { t } = useTranslation();
  const stepLabels: Record<Step, string> = {
    artist: t('artist.reassignModal.stepArtist', { defaultValue: 'Artist' }),
    album: t('artist.reassignModal.stepRelease', { defaultValue: 'Release' }),
    preview: t('artist.reassignModal.stepReview', { defaultValue: 'Review' }),
  };
  const [sources, setSources] = useState<{ id: string; label: string; active: boolean }[] | null>(
    null,
  );
  const [source, setSource] = useState<string | null>(null);
  const [step, setStep] = useState<Step>('artist');

  const [query, setQuery] = useState('');
  const [artists, setArtists] = useState<ReassignArtist[] | null>(null);
  const [artist, setArtist] = useState<ReassignArtist | null>(null);

  const [albums, setAlbums] = useState<ReassignAlbum[] | null>(null);
  const [album, setAlbum] = useState<ReassignAlbum | null>(null);

  const [preview, setPreview] = useState<ReassignPreview | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    void fetchReidentifySources().then((rows) => {
      if (!alive) return;
      // The endpoint's field is `source`, not `id`, and it flags the active
      // one — pre-select THAT rather than whichever happens to be first.
      const list = (rows || []).map((r) => ({
        id: String(r.source),
        label: String(r.label ?? r.source),
        active: Boolean(r.active),
      }));
      setSources(list);
      setSource((current) => current ?? list.find((s) => s.active)?.id ?? list[0]?.id ?? null);
    });
    return () => {
      alive = false;
    };
  }, []);

  const runSearch = async () => {
    if (!source || !query.trim()) return;
    setBusy(true);
    try {
      setArtists(await searchReassignArtists(source, query));
    } finally {
      setBusy(false);
    }
  };

  const pickArtist = async (picked: ReassignArtist) => {
    setArtist(picked);
    setAlbums(null);
    setStep('album');
    setBusy(true);
    try {
      setAlbums(await fetchReassignAlbums(source as string, picked.id));
    } finally {
      setBusy(false);
    }
  };

  const pickAlbum = async (picked: ReassignAlbum) => {
    setAlbum(picked);
    setPreview(null);
    setStep('preview');
    setBusy(true);
    try {
      setPreview(
        await previewReassign({
          source: source as string,
          local_album_id: albumId,
          album_id: picked.id,
        }),
      );
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!album || !artist || !source) return;
    setBusy(true);
    try {
      const result = await applyReassign({
        source,
        local_album_id: albumId,
        album_id: album.id,
        album_name: album.name,
        artist_id: artist.id,
        artist_name: artist.name,
        album_type: album.album_type ?? null,
        // #2193: a reassign moves the files. it never leaves the originals
        // behind as a second copy of the album
        replace: true,
        // Only ever true because the preview above showed the user exactly
        // which tracks would be left behind.
        allow_partial: (preview?.unmapped_count ?? 0) > 0,
      });
      if (!result.success) {
        window.showToast?.(
          result.error ||
            t('artist.reassignModal.reassignFailed', { defaultValue: 'Reassign failed' }),
          'error',
        );
        return;
      }
      const moved = result.staged?.length ?? 0;
      const left = (result.failed?.length ?? 0) + (result.skipped?.length ?? 0);
      window.showToast?.(
        left
          ? t('artist.reassignModal.stagedPartial', {
              count: moved,
              left,
              defaultValue_one:
                'Staged {{count}} track — {{left}} left where they were. Import them to finish.',
              defaultValue_other:
                'Staged {{count}} tracks — {{left}} left where they were. Import them to finish.',
            })
          : t('artist.reassignModal.stagedDone', {
              count: moved,
              defaultValue_one: 'Staged {{count}} track. Import them to finish the reassign.',
              defaultValue_other: 'Staged {{count}} tracks. Import them to finish the reassign.',
            }),
        left ? 'info' : 'success',
      );
      onApplied?.();
      onClose();
    } finally {
      setBusy(false);
    }
  };

  const stepIndex = STEP_ORDER.indexOf(step);
  const canApply =
    step === 'preview' && !busy && Boolean(preview?.success) && Boolean(preview?.mapped_count);

  return (
    <BodyPortal>
      <div className="modal-overlay" onClick={onClose}>
        <div className="reid-modal" onClick={(e) => e.stopPropagation()}>
          <div className="reid-hero">
            <div className="reid-hero-decor">
              <div
                className="reid-hero-bg"
                style={imageUrl ? { backgroundImage: cssUrl(imageUrl) } : undefined}
              />
              <div className="reid-hero-overlay" />
            </div>
            <span className="reid-close" onClick={onClose}>
              ×
            </span>
            <div className="reid-hero-content">
              <div
                className={`reid-hero-art${imageUrl ? '' : ' empty'}`}
                style={imageUrl ? { backgroundImage: cssUrl(imageUrl) } : undefined}
              />
              <div className="reid-hero-meta">
                <div className="reid-hero-eyebrow">
                  {t('artist.reassignModal.eyebrow', { defaultValue: 'Reassign album' })}
                </div>
                <div className="reid-hero-title">
                  {albumTitle || t('artist.reassignModal.albumFallback', { defaultValue: 'Album' })}
                </div>
                <div className="reid-hero-sub">
                  {t('artist.reassignModal.currentlyFiled', {
                    defaultValue: 'currently filed under {{artist}}',
                    artist: currentArtist,
                  })}
                </div>
              </div>
            </div>
          </div>

          {/* Where you are in the flow. Three steps is enough to lose your place
            in, and the release/review steps have no other chrome. */}
          <div className="reassign-steps">
            {STEP_ORDER.map((s, index) => (
              <div
                key={s}
                className={`reassign-step${index === stepIndex ? ' active' : ''}${
                  index < stepIndex ? ' done' : ''
                }`}
              >
                <span className="reassign-step-num">{index < stepIndex ? '✓' : index + 1}</span>
                {stepLabels[s]}
              </div>
            ))}
          </div>

          {step === 'artist' ? (
            <>
              <div className="reid-tabs">
                {sources && sources.length === 0 ? (
                  <span className="reid-tab active">
                    {t('artist.reassignModal.noSources', {
                      defaultValue: 'No metadata sources available',
                    })}
                  </span>
                ) : (
                  (sources ?? []).map((s) => (
                    <div
                      key={s.id}
                      className={`reid-tab${s.id === source ? ' active' : ''}`}
                      onClick={() => setSource(s.id)}
                    >
                      {s.label}
                    </div>
                  ))
                )}
              </div>

              <div className="reid-search">
                <svg className="reid-search-icon" viewBox="0 0 24 24" width="18" height="18">
                  <path
                    fill="currentColor"
                    d="M15.5 14h-.79l-.28-.27a6.5 6.5 0 1 0-.7.7l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0A4.5 4.5 0 1 1 14 9.5 4.5 4.5 0 0 1 9.5 14z"
                  />
                </svg>
                <input
                  type="text"
                  className="reid-search-input"
                  placeholder={t('artist.reassignModal.searchPlaceholder', {
                    defaultValue: 'Search for the correct artist…',
                  })}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void runSearch();
                  }}
                />
                <button type="button" className="reid-search-btn" onClick={() => void runSearch()}>
                  {t('artist.reassignModal.search', { defaultValue: 'Search' })}
                </button>
              </div>
            </>
          ) : null}

          <div className="reid-results">
            {step === 'artist' && busy ? (
              <div className="reid-state">
                <div className="reid-spinner" />
              </div>
            ) : null}

            {step === 'artist' && !busy && artists === null ? (
              <div className="reid-state">
                <div className="reid-state-icon">🎤</div>
                <p>
                  {t('artist.reassignModal.hint', {
                    defaultValue:
                      'Search for the artist this album should belong to — a featured artist is often picked up as the album artist by mistake.',
                  })}
                </p>
              </div>
            ) : null}

            {step === 'artist' && !busy && artists?.length === 0 ? (
              <div className="reid-state">
                <div className="reid-state-icon">🔍</div>
                <p>
                  {t('artist.reassignModal.noArtists', {
                    defaultValue: 'No artists matched that search on this source.',
                  })}
                </p>
              </div>
            ) : null}

            {step === 'artist' && !busy
              ? (artists ?? []).map((row) => (
                  <div key={row.id} className="reid-result" onClick={() => void pickArtist(row)}>
                    <div
                      className={`reid-result-art${row.image_url ? '' : ' empty'}`}
                      style={row.image_url ? { backgroundImage: cssUrl(row.image_url) } : undefined}
                    />
                    <div className="reid-result-info">
                      <div className="reid-result-title">{row.name}</div>
                      <div className="reid-result-release">
                        {t('artist.reassignModal.pickReleases', {
                          defaultValue: 'Pick to see their releases',
                        })}
                      </div>
                    </div>
                    <div className="reid-result-meta">
                      <span className="reid-result-check" />
                    </div>
                  </div>
                ))
              : null}

            {step === 'album' && busy ? (
              <div className="reid-state">
                <div className="reid-spinner" />
              </div>
            ) : null}

            {step === 'album' && !busy && albums?.length === 0 ? (
              <div className="reid-state">
                <div className="reid-state-icon">💿</div>
                <p>
                  {t('artist.reassignModal.noReleases', {
                    defaultValue: 'No releases found for {{artist}} on this source.',
                    artist: artist?.name ?? '',
                  })}
                </p>
              </div>
            ) : null}

            {step === 'album' && !busy
              ? (albums ?? []).map((row) => (
                  <div key={row.id} className="reid-result" onClick={() => void pickAlbum(row)}>
                    <div
                      className={`reid-result-art${row.image_url ? '' : ' empty'}`}
                      style={row.image_url ? { backgroundImage: cssUrl(row.image_url) } : undefined}
                    />
                    <div className="reid-result-info">
                      <div className="reid-result-title">{row.name}</div>
                      <div className="reid-result-release">
                        {albumBits(row) ||
                          t('artist.reassignModal.releaseFallback', { defaultValue: 'release' })}
                      </div>
                    </div>
                    <div className="reid-result-meta">
                      <span className="reid-result-check" />
                    </div>
                  </div>
                ))
              : null}

            {step === 'preview' && busy ? (
              <div className="reid-state">
                <div className="reid-spinner" />
              </div>
            ) : null}

            {step === 'preview' && !busy && preview && !preview.success ? (
              <div className="reid-state">
                <div className="reid-state-icon">⚠️</div>
                <p>{preview.error}</p>
              </div>
            ) : null}

            {step === 'preview' && !busy && preview?.success ? (
              <>
                <div className={`reassign-summary${preview.unmapped_count ? ' warn' : ''}`}>
                  {describeMapping(preview)}
                </div>
                {(preview.pairings ?? []).map((p, index) => (
                  <div
                    key={`${String(p.local_id)}-${index}`}
                    className={`reassign-row${p.mapped ? '' : ' unmapped'}`}
                  >
                    <span className="reassign-row-local">
                      {p.local_track_number ? `${p.local_track_number}. ` : ''}
                      {p.local_title}
                    </span>
                    <span className="reassign-row-arrow">{p.mapped ? '→' : '✕'}</span>
                    <span className="reassign-row-target">
                      {p.mapped
                        ? p.target_title
                        : t('artist.reassignModal.staysWithArtist', {
                            defaultValue: 'stays with the current artist',
                          })}
                    </span>
                    <span className="reassign-row-why">{describeMatch(p)}</span>
                  </div>
                ))}
              </>
            ) : null}
          </div>

          <div className="reid-footer">
            <span className="reid-replace-text">
              {t('artist.reassignModal.replaceInfo', {
                defaultValue:
                  "The files move to the new release, nothing is copied. For one song that belongs on an album you already have, pick Use a file I have on that album's missing row.",
              })}
            </span>
            <div className="reid-footer-actions">
              {step !== 'artist' ? (
                <button
                  type="button"
                  className="btn btn--secondary"
                  onClick={() => setStep(step === 'preview' ? 'album' : 'artist')}
                >
                  {t('artist.reassignModal.back', { defaultValue: 'Back' })}
                </button>
              ) : null}
              <button type="button" className="btn btn--secondary" onClick={onClose}>
                {t('artist.reassignModal.cancel', { defaultValue: 'Cancel' })}
              </button>
              <button
                type="button"
                className="btn btn--primary"
                disabled={!canApply}
                onClick={() => void apply()}
              >
                {busy
                  ? t('artist.reassignModal.working', { defaultValue: 'Working…' })
                  : t('artist.reassignModal.reassign', { defaultValue: 'Reassign' })}
              </button>
            </div>
          </div>
        </div>
      </div>
    </BodyPortal>
  );
}
