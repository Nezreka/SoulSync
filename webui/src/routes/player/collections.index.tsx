import { useQuery } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';
import { useMemo } from 'react';

import { COLLECTION_GROUPS, studioCollectionCards } from './-lib/collections';
import { plural } from './-lib/format';
import { studioCollectionsQuery, videoCatalogQuery } from './-player.api';
import { CardGrid, Empty, PageTitle, styles as s } from './-ui/kit';
import { NotPartOfProfile } from './-ui/not-part';
import { useSections } from './-ui/sections';

export const Route = createFileRoute('/player/collections/')({
  component: CollectionsPage,
});

/** every collection studio shelf this profile can see, home's "see all" */
function CollectionsPage() {
  const sections = useSections();
  const shelves = useQuery({ ...studioCollectionsQuery(), enabled: sections.video });
  const catalog = useQuery({ ...videoCatalogQuery(), enabled: sections.video });
  const cards = useMemo(
    () => studioCollectionCards(shelves.data ?? [], catalog.data?.movies, catalog.data?.shows),
    [shelves.data, catalog.data],
  );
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
          <CardGrid cards={g.cards} />
        </section>
      ))}
    </>
  );
}
