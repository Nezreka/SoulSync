import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { apiClient } from '@/app/api-client';

import styles from './editorial-explore.module.css';

export interface ExploreChannel {
  id: string;
  label: string;
  tags: string[];
  taste_ring: 'core' | 'adjacent' | 'stretch';
  affinity: number;
}

export interface EditorialCard {
  id: string;
  archetype: string;
  title: string;
  subtitle: string;
  channel: string;
  tags: string[];
  seed_artists: string[];
  taste_ring: 'core' | 'adjacent' | 'stretch';
  affinity: number;
  clock_match: boolean;
  weekend_boost: boolean;
  in_cooldown: boolean;
  score: number;
}

export interface ExploreFeedResponse {
  clock_bucket: string;
  is_weekend: boolean;
  archetypes: string[];
  taste_rings: string[];
  rings_summary: Record<string, number>;
  channels: ExploreChannel[];
  cards: EditorialCard[];
  taste_map_available?: boolean;
  fresh_releases_pack_available?: boolean;
}

export interface TasteMapRecItem {
  mbid: string;
  name: string;
  genres: string[];
  listeners: number;
  score: number;
  obscurity_percentile: number;
}

export interface TasteMapResponse {
  available: boolean;
  license: string;
  artist_count?: number;
  items: TasteMapRecItem[];
  genre_lift: Array<{ genre: string; lift: number; user_share: number; global_share: number }>;
}

const RING_LABELS: Array<{ key: '' | 'core' | 'adjacent' | 'stretch'; label: string }> = [
  { key: '', label: 'All Rings' },
  { key: 'core', label: 'Core Taste' },
  { key: 'adjacent', label: 'Adjacent' },
  { key: 'stretch', label: 'Stretch' },
];

export function EditorialExplore() {
  const queryClient = useQueryClient();
  const [selectedChannel, setSelectedChannel] = useState<string>('');
  const [selectedRing, setSelectedRing] = useState<'' | 'core' | 'adjacent' | 'stretch'>('');

  const exploreQuery = useQuery({
    queryKey: ['player', 'discovery', 'explore', selectedChannel, selectedRing],
    queryFn: () => {
      const searchParams: Record<string, string> = {};
      if (selectedChannel) searchParams.channel = selectedChannel;
      if (selectedRing) searchParams.ring = selectedRing;
      return apiClient.get('discovery/explore', { searchParams }).json<ExploreFeedResponse>();
    },
    staleTime: 60_000,
  });

  const tasteMapQuery = useQuery({
    queryKey: ['player', 'discovery', 'taste-map'],
    queryFn: () =>
      apiClient
        .get('discovery/taste-map/recommendations', { searchParams: { limit: 12 } })
        .json<TasteMapResponse>(),
    staleTime: 5 * 60_000,
  });

  const dismissMutation = useMutation({
    mutationFn: (cardId: string) =>
      apiClient
        .post('discovery/explore/impression', {
          json: { card_id: cardId, dismissed: true },
        })
        .json(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['player', 'discovery', 'explore'] });
    },
  });

  const feed = exploreQuery.data;

  return (
    <div className={styles.wrap} data-testid="editorial-explore">
      <div className={styles.headerRow}>
        <div className={styles.filterBar} role="group" aria-label="Taste ring filter">
          {RING_LABELS.map((item) => (
            <button
              key={item.key || 'all'}
              type="button"
              className={
                selectedRing === item.key ? `${styles.pill} ${styles.pillActive}` : styles.pill
              }
              aria-pressed={selectedRing === item.key}
              onClick={() => setSelectedRing(item.key)}
            >
              {item.label}
            </button>
          ))}
        </div>
        {feed ? (
          <span className={styles.clockBadge}>
            {feed.clock_bucket}
            {feed.is_weekend ? ' · weekend mix' : ' · weekday mix'}
          </span>
        ) : null}
      </div>

      {feed?.channels?.length ? (
        <div className={styles.channelsRail} role="region" aria-label="Genre channels">
          <button
            type="button"
            className={
              !selectedChannel
                ? `${styles.channelChip} ${styles.channelChipActive}`
                : styles.channelChip
            }
            onClick={() => setSelectedChannel('')}
          >
            All Channels
          </button>
          {feed.channels.map((ch) => (
            <button
              key={ch.id}
              type="button"
              className={
                selectedChannel === ch.id
                  ? `${styles.channelChip} ${styles.channelChipActive}`
                  : styles.channelChip
              }
              onClick={() => setSelectedChannel(selectedChannel === ch.id ? '' : ch.id)}
            >
              <span>{ch.label}</span>
              <span className={styles.ringDot}>{ch.taste_ring}</span>
            </button>
          ))}
        </div>
      ) : null}

      {feed?.cards?.length ? (
        <div className={styles.cardGrid}>
          {feed.cards.map((card) => (
            <article key={card.id} className={styles.card}>
              <div className={styles.cardMeta}>
                <span>{card.archetype}</span>
                <span>{card.taste_ring}</span>
              </div>
              <h3 className={styles.cardTitle}>{card.title}</h3>
              <p className={styles.cardSubtitle}>{card.subtitle}</p>
              <div className={styles.seedList}>
                {card.seed_artists.map((artist) => (
                  <span key={artist} className={styles.seedTag}>
                    {artist}
                  </span>
                ))}
              </div>
              <div className={styles.cardFooter}>
                <span className={styles.recMeta}>
                  {card.clock_match ? 'Fits this time of day' : card.channel}
                </span>
                <button
                  type="button"
                  className={styles.dismissBtn}
                  onClick={() => dismissMutation.mutate(card.id)}
                >
                  Hide 7d
                </button>
              </div>
            </article>
          ))}
        </div>
      ) : null}

      {tasteMapQuery.data?.available && tasteMapQuery.data.items.length > 0 ? (
        <section className={styles.tasteMapSection} aria-label="Offline CC0 taste-map picks">
          <div className={styles.headerRow}>
            <h3 className={styles.cardTitle}>Offline Taste-Map Picks</h3>
            <span className={styles.recMeta}>
              {tasteMapQuery.data.license} · {tasteMapQuery.data.artist_count ?? 0} indexed artists
            </span>
          </div>
          <div className={styles.recList}>
            {tasteMapQuery.data.items.map((item) => (
              <div key={item.mbid} className={styles.recItem}>
                <span className={styles.recName}>{item.name}</span>
                <span className={styles.recMeta}>
                  {item.genres.slice(0, 2).join(' · ') || 'Match'} · Top{' '}
                  {Math.max(1, Math.round(100 - item.obscurity_percentile))}%
                </span>
              </div>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
