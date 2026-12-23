/**
 * the direct share sheets (chat.js's share confirm and incoming share
 * modals, same classes so both pages look the same): offering a wanted
 * release from our library, and an offer someone made us. one component,
 * two sides.
 */
import { useEffect, useRef } from 'react';

import { sizeText } from '../-chat.share';

export interface ShareSheetData {
  /** "offer": we're sending it; "incoming": someone offered it to us */
  side: 'offer' | 'incoming';
  /** who it goes to, or who it comes from */
  who: string;
  title: string;
  artist: string;
  year: string;
  type: string;
  image: string;
  artistImage: string;
  trackCount: number;
  totalSize: number;
  format: string;
  tracks: { filename: string; size: number }[];
}

export function ChatShareSheet({
  data,
  busy,
  onConfirm,
  onClose,
}: {
  data: ShareSheetData;
  busy: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const confirmRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    confirmRef.current?.focus();
  }, []);
  const offer = data.side === 'offer';
  const name = (f: string) => f.split(/[\\/]/).pop() ?? f;
  return (
    <div
      className="chat-share-modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-label={offer ? 'Direct share' : 'Direct share offer'}
      onClick={(e) => e.target === e.currentTarget && onClose()}
      onKeyDown={(e) => e.key === 'Escape' && onClose()}
    >
      <div className={`chat-share-modal${offer ? '' : ' chat-share-modal--incoming'}`}>
        <div className="chat-share-modal-head">
          <div className="chat-share-modal-title">
            <span className="chat-share-icon">{offer ? '⚡' : '🎁'}</span>
            <div>
              <div className="chat-share-heading">
                {offer ? 'Direct P2P Share' : 'Direct Share Offer'}
              </div>
              <div className="chat-share-sub">
                {offer ? (
                  <>
                    Offer your library files directly to{' '}
                    <span className="chat-share-target-user">@{data.who}</span>
                  </>
                ) : (
                  <>
                    <span className="chat-share-target-user">@{data.who}</span> is sharing their
                    library copy with you!
                  </>
                )}
              </div>
            </div>
          </div>
          <button type="button" className="chat-peer-close" title="Close (Esc)" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="chat-share-hero">
          <div
            className="chat-share-hero-bg"
            style={
              data.image
                ? { backgroundImage: `url("${data.image.replace(/"/g, '%22')}")` }
                : undefined
            }
          />
          <div className="chat-share-hero-images">
            <div className="chat-share-cover-wrap">
              {data.image ? (
                <img className="chat-share-cover-img" src={data.image} alt="" loading="lazy" />
              ) : data.type === 'track' ? (
                '🎵'
              ) : (
                '💿'
              )}
            </div>
            {data.artistImage ? (
              <img className="chat-share-artist-avatar" src={data.artistImage} alt="" />
            ) : null}
          </div>
          <div className="chat-share-hero-meta">
            <div className="chat-share-hero-title">{data.title}</div>
            <div className="chat-share-hero-artist">
              <span className="chat-share-artist-name">{data.artist}</span>
              {data.year ? <span className="chat-share-hero-year">{data.year}</span> : null}
            </div>
            <div className="chat-share-pills">
              <span className="chat-share-pill chat-share-pill--type">
                {(data.type || 'album').toUpperCase()}
              </span>
              <span className="chat-share-pill">
                {data.trackCount} {data.trackCount === 1 ? 'track' : 'tracks'}
              </span>
              {data.totalSize ? (
                <span className="chat-share-pill">{sizeText(data.totalSize)}</span>
              ) : null}
              <span className="chat-share-pill chat-share-pill--format">{data.format}</span>
            </div>
          </div>
        </div>
        <div className="chat-share-tracklist-label">
          {offer ? 'Tracks in your share:' : 'Offered tracks:'}
        </div>
        <div className="chat-share-tracklist">
          {data.tracks.map((t, i) => (
            <div className="chat-share-track-item" key={`${t.filename}-${i}`}>
              <span className="chat-share-track-num">{i + 1}</span>
              <span className="chat-share-track-name" title={t.filename}>
                {name(t.filename)}
              </span>
              <span className="chat-share-track-size">{sizeText(t.size)}</span>
            </div>
          ))}
          {data.trackCount > data.tracks.length ? (
            <div className="chat-share-track-item">
              <span className="chat-share-track-name">
                and {data.trackCount - data.tracks.length} more from the same folder
              </span>
            </div>
          ) : null}
        </div>
        <div className="chat-share-modal-foot">
          <button type="button" className="chat-card-btn" onClick={onClose}>
            {offer ? 'Cancel' : 'Decline'}
          </button>
          <button
            ref={confirmRef}
            type="button"
            className={`chat-card-btn ${offer ? 'chat-card-btn--share' : 'chat-card-btn--success'} chat-card-btn--glow`}
            disabled={busy}
            onClick={onConfirm}
          >
            {offer
              ? busy
                ? 'Sending…'
                : '🚀 Send Share Offer'
              : busy
                ? 'Queueing…'
                : '📥 Accept & Start Download'}
          </button>
        </div>
      </div>
    </div>
  );
}
