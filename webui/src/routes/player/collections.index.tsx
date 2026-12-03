import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';
import { useMemo } from 'react';

import type { RailCard } from './-lib/rails';

import {
  COLLECTION_GROUPS,
  placementActions,
  placementNote,
  studioCollectionCards,
} from './-lib/collections';
import { plural } from './-lib/format';
import { setCollectionPlacement, studioCollectionsQuery, videoCatalogQuery } from './-player.api';
import { CardGrid, Empty, PageTitle, styles as s, type CardAction } from './-ui/kit';
import { NotPartOfProfile } from './-ui/not-part';
import { notifyError } from './-ui/notice';
import { useSections } from './-ui/sections';

export const Route = createFileRoute('/player/collections/')({
  component: CollectionsPage,
});

/** every collection studio shelf this profile can see, home's "see all" */
function CollectionsPage() {
  const sections = useSections();
  const shelves = useQuery({ ...studioCollectionsQuery(), enabled: sections.video });
  const catalog = useQuery({ ...videoCatalogQuery(), enabled: sections.video });
  const queryClient = useQueryClient();
  // an admin sees where each one shows, and switches it from the card's menu
  const cards = useMemo(() => {
    const all = studioCollectionCards(
      shelves.data ?? [],
      catalog.data?.movies,
      catalog.data?.shows,
    );
    if (!sections.isAdmin) return all;
    return all.map((c) => {
      const note = placementNote(c.collection);
      return note ? { ...c, subtitle: `${c.subtitle} · ${note}` } : c;
    });
  }, [shelves.data, catalog.data, sections.isAdmin]);
  const place = useMutation({
    mutationFn: (v: { id: number; body: { home?: boolean | null; guide?: boolean | null } }) =>
      setCollectionPlacement(v.id, v.body),
    onSettled: async () => {
      await queryClient.invalidateQueries({ queryKey: ['player', 'collections'] });
      await queryClient.invalidateQueries({ queryKey: ['player', 'home-layout'] });
    },
    onError: notifyError("Couldn't change where that collection shows"),
  });
  const byKey = useMemo(() => new Map(cards.map((c) => [c.key, c])), [cards]);
  const actionsFor = (card: RailCard): CardAction[] => {
    const c = byKey.get(card.key);
    if (!c) return [];
    return placementActions(c.collection).map((a) => ({
      label: a.label,
      onSelect: () => place.mutate({ id: c.collection.id, body: a.body }),
    }));
  };
  const groups = useMemo(() => {
    const pinned = cards.filter((c) => c.pinned);
    const out = pinned.length ? [{ id: 'pinned', title: 'Pinned', cards: pinned }] : [];
    const known = new Set(COLLECTION_GROUPS.map((g) => g.id));
    for (const g of COLLECTION_GROUPS) {
      const these = cards.filter(
        (c) => !c.pinned && (c.group === g.id || (g.id === 'other' && !known.has(c.group))),
      );
      if (these.length) out.push({ ...g, cards: these });
    }
    return out;
  }, [cards]);

  if (!sections.video) return <NotPartOfProfile what="Movies and TV" />;
  const loading = shelves.isLoading || catalog.isLoading;
  return (
    <>
      <div className={s.heroKicker} style={{ marginTop: '1.5rem' }}>
        Collection Studio
      </div>
      <PageTitle>Collections</PageTitle>
      {loading ? <div className={s.skeleton} style={{ height: '40vh' }} /> : null}
      {!loading && !cards.length ? (
        <Empty title="No collections yet">
          Collections you build in SoulSync's Collection Studio show up here.
        </Empty>
      ) : null}
      {groups.map((g) => (
        <section key={g.id} className={s.rail} aria-label={g.title}>
          <div className={s.railHead}>
            <h2 className={s.sectionTitle}>{g.title}</h2>
            <span className={s.notYet}>{plural(g.cards.length, 'collection')}</span>
          </div>
          <CardGrid cards={g.cards} actionsFor={sections.isAdmin ? actionsFor : undefined} />
        </section>
      ))}
    </>
  );
}
