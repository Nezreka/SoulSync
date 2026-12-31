import { Badge } from '@/components/primitives';

import styles from './review.module.css';

/** the way from Kometa to SoulSync, one thing at a time (#2966). each says
 *  what it's for, and whether anything can change by it */
export type Step = 'sources' | 'what' | 'match' | 'move' | 'left';
export const STEPS: [Step, title: string, text: string, changes?: boolean][] = [
  [
    'sources',
    'Files',
    'SoulSync reads what your config.yml reads. Add the files it’s missing, or go on without them.',
  ],
  [
    'what',
    'What’s in it',
    'What SoulSync could take over, and what only Kometa can do. Open one to see why.',
  ],
  [
    'match',
    'Match with Plex',
    'Which collection in Plex each of them is. Your answers stay in this review.',
  ],
  [
    'move',
    'Choose and move',
    '“Check” only looks at what would change. Plex changes when you press “Move”, and only the ones you chose.',
    true,
  ],
  [
    'left',
    'What’s left',
    'How far you are, what to take out of Kometa’s files, and the way back. Only “Put back” changes Plex here.',
    true,
  ],
];
const at = (step: Step) => STEPS.findIndex(([key]) => key === step);
export const after = (step: Step) => STEPS[at(step) + 1];
export const before = (step: Step) => STEPS[at(step) - 1];

/** where you are, and what each step still has open. '✓': nothing */
export function Steps({
  now,
  open,
  go,
}: {
  now: Step;
  open: Record<Step, string>;
  go: (step: Step) => void;
}) {
  const [, title, text, changes] = STEPS[at(now)];
  return (
    <>
      <ol className={styles.steps} aria-label="Steps">
        {STEPS.map(([key, name], i) => (
          <li key={key}>
            <button
              type="button"
              aria-current={key === now ? 'step' : undefined}
              aria-label={[`${i + 1} ${name}`, open[key] === '✓' ? 'done' : open[key]]
                .filter(Boolean)
                .join(', ')}
              onClick={() => go(key)}
            >
              <i data-done={open[key] === '✓' || undefined}>{open[key] === '✓' ? '✓' : i + 1}</i>
              <span>
                {name}
                {open[key] !== '✓' && open[key] && <small>{open[key]}</small>}
              </span>
            </button>
          </li>
        ))}
      </ol>
      <div className={styles.lead}>
        <b>{title}</b>{' '}
        <Badge tone={changes ? 'warning' : 'info'}>
          {changes ? 'Can change Plex' : 'Only reads'}
        </Badge>
        <p className={styles.note}>{text}</p>
      </div>
    </>
  );
}
