import type { Comparison } from './compare';

import styles from './review.module.css';

/** which Plex section each library is. unmapped ones aren't compared */
export function Libraries({ plex: { libraries, sections, mapping, map } }: { plex: Comparison }) {
  return (
    <details className={styles.box} open={libraries.some((l) => !sections.includes(l))}>
      <summary>
        Library mapping · {libraries.length} {libraries.length === 1 ? 'library' : 'libraries'}
      </summary>
      {libraries.map((l) => (
        <label key={l} className={styles.actions}>
          {l}
          <select
            aria-label={'Plex section for ' + l}
            value={mapping.get(l) ?? (sections.includes(l) ? l : '')}
            onChange={(e) => map(l, e.target.value)}
          >
            <option value="">Unmapped</option>
            {sections.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
      ))}
    </details>
  );
}
