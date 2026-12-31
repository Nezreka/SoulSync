import type { ReactNode } from 'react';

import { useId, useState } from 'react';

import { useTranslation } from '@/i18n';
import { thumb } from '@/platform/artwork-thumb';

import type { Scene } from './scene';

import { useDebounced } from '../../player/-lib/use-debounced';
import { useArtistSearch } from './map-api';
import styles from './map.module.css';
import { findDots, initial, nameKey } from './scene';

export interface FinderProps {
  scene: Scene | null;
  placeholder: string;
  inputRef?: React.Ref<HTMLInputElement>;
  autoFocus?: boolean;
  /** somebody on this map */
  onDot: (dot: number) => void;
  /** anybody else: a map of their own. not offered when missing */
  onArtist?: (name: string) => void;
}

/**
 * finds somebody: first on the map you're looking at, then everywhere. enter
 * takes the first one, and only ever a real artist, never the typed letters
 */
export function Finder({ scene, placeholder, inputRef, autoFocus, onDot, onArtist }: FinderProps) {
  const { t } = useTranslation();
  const [words, setWords] = useState('');
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  const listId = useId();
  const typed = words.trim();
  const settled = useDebounced(typed, 300);
  const search = useArtistSearch(onArtist && open ? settled : '');

  const here = scene && typed ? findDots(scene, typed, onArtist ? 6 : 9) : [];
  const known = new Set(here.map((i) => nameKey(scene!.dots[i].name)));
  const others =
    onArtist && typed
      ? (search.data ?? []).filter((a) => !known.has(nameKey(a.name))).slice(0, 7)
      : [];
  const searching = !!onArtist && typed.length > 1 && (settled !== typed || search.isFetching);

  const picks: { key: string; name: string; pic?: string | null; note?: string; go: () => void }[] =
    [
      ...here.map((i) => {
        const dot = scene!.dots[i];
        return {
          key: dot.key,
          name: dot.name,
          pic: dot.pic,
          note: dot.genre ?? undefined,
          go: () => onDot(i),
        };
      }),
      ...others.map((a) => ({
        key: `new:${a.name}`,
        name: a.name,
        pic: a.image_url,
        go: () => onArtist!(a.name),
      })),
    ];
  const chosen = Math.min(at, picks.length - 1);

  const take = (n: number) => {
    const pick = picks[n];
    if (!pick) return;
    setWords('');
    setOpen(false);
    pick.go();
  };

  const row = (n: number): ReactNode => {
    const pick = picks[n];
    return (
      <li
        key={pick.key}
        id={`${listId}-${n}`}
        role="option"
        aria-selected={n === chosen}
        className={n === chosen ? `${styles.found} ${styles.foundOn}` : styles.found}
        // before the field loses the focus, or the list is gone when the click lands
        onPointerDown={(e) => {
          e.preventDefault();
          take(n);
        }}
        onPointerEnter={() => setAt(n)}
      >
        <Face name={pick.name} pic={pick.pic} />
        <span className={styles.foundName}>{pick.name}</span>
        {pick.note && <span className={styles.foundNote}>{pick.note}</span>}
      </li>
    );
  };

  return (
    <div className={styles.finder}>
      <svg className={styles.finderIcon} viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="11" cy="11" r="7" />
        <path d="m16.5 16.5 4 4" />
      </svg>
      <input
        ref={inputRef}
        className={styles.finderInput}
        type="search"
        role="combobox"
        aria-expanded={open && picks.length > 0}
        aria-controls={listId}
        aria-activedescendant={open && picks.length ? `${listId}-${chosen}` : undefined}
        aria-label={placeholder}
        placeholder={placeholder}
        autoComplete="off"
        spellCheck={false}
        // eslint-disable-next-line jsx-a11y/no-autofocus -- the explorer opens with nothing else to do
        autoFocus={autoFocus}
        value={words}
        onChange={(e) => {
          setWords(e.target.value);
          setAt(0);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            const by = e.key === 'ArrowDown' ? 1 : -1;
            if (picks.length) setAt((chosen + by + picks.length) % picks.length);
          } else if (e.key === 'Enter') {
            take(chosen);
          } else if (e.key === 'Escape') {
            e.stopPropagation();
            if (words) setWords('');
            else e.currentTarget.blur();
          }
        }}
      />
      {open && typed && (
        <ul className={styles.finds} id={listId} role="listbox" aria-label={placeholder}>
          {here.length > 0 && onArtist && (
            <li className={styles.findsHead} role="presentation">
              {t('discover.map.onThisMap', { defaultValue: 'On this map' })}
            </li>
          )}
          {here.map((_, n) => row(n))}
          {others.length > 0 && (
            <li className={styles.findsHead} role="presentation">
              {t('discover.map.exploreThem', { defaultValue: 'Explore from' })}
            </li>
          )}
          {others.map((_, n) => row(here.length + n))}
          {!picks.length && (
            <li className={styles.findsNone} role="presentation">
              {searching
                ? t('discover.artistMap.searchSearching', { defaultValue: 'Searching…' })
                : t('discover.artistMap.searchEmpty', { defaultValue: 'No artists found' })}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

export function Face({
  name,
  pic,
  size = 32,
}: {
  name: string;
  pic?: string | null;
  size?: number;
}) {
  const [broken, setBroken] = useState<string | null>(null);
  return (
    <span className={styles.face} style={{ width: size, height: size, fontSize: size * 0.42 }}>
      {pic && broken !== pic ? (
        <img
          src={thumb(pic, size > 60 ? 'card' : 'grid')}
          alt=""
          loading="lazy"
          onError={() => setBroken(pic)}
        />
      ) : (
        initial(name)
      )}
    </span>
  );
}
