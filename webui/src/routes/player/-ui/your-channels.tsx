/**
 * your channels: every channel you made, in one place, to open and change
 * (its name, the shows and movies on it, how it airs) or delete. one with
 * nothing to air right now isn't in the guide, so this is the only way to it.
 */

import type { Channel, SavedChannel } from '../-lib/channels';

import { specBlurb } from '../-lib/channels';
import f from './guide-form.module.css';
import { Sheet } from './sheet';
import sh from './sheet.module.css';

export function YourChannels({
  made,
  channels,
  canEditServer,
  onEdit,
  onRemove,
  onMake,
  onClose,
}: {
  made: SavedChannel[];
  /** the guide's channels: a made one that airs is in here, as made-<id> */
  channels: (Channel & { number?: number })[];
  canEditServer: boolean;
  onEdit: (channel: SavedChannel) => void;
  onRemove: (channel: SavedChannel) => void;
  onMake: () => void;
  onClose: () => void;
}) {
  const airing = new Map(channels.map((c) => [c.id, c]));
  const mine = made.filter((m) => m.scope === 'mine');
  const everyones = made.filter((m) => m.scope === 'server');
  const groups = [
    { label: 'Yours', list: mine, editable: true },
    { label: 'For everyone', list: everyones, editable: canEditServer },
  ].filter((g) => g.list.length && g.editable);
  const count = groups.reduce((n, g) => n + g.list.length, 0);
  return (
    <Sheet
      wide
      title="Your channels"
      subtitle={
        count
          ? 'Edit one to rename it or change what is on it.'
          : 'Channels you make show up here, to change or delete.'
      }
      onClose={onClose}
      footer={
        <>
          <span className={f.count}>
            {count ? `${count} channel${count === 1 ? '' : 's'}` : ''}
          </span>
          <button type="button" className={sh.btn} onClick={onClose} data-nav>
            Done
          </button>
          <button type="button" className={sh.btnPrimary} onClick={onMake} data-nav>
            Make a channel
          </button>
        </>
      }
    >
      {groups.map((group) => (
        <section key={group.label} className={f.group} aria-label={group.label}>
          {groups.length > 1 || group.label !== 'Yours' ? (
            <div className={f.groupHead}>
              <span className={f.groupLabel}>{group.label}</span>
            </div>
          ) : null}
          {group.list.map((m) => {
            const on = airing.get(`made-${m.id}`);
            return (
              <div key={m.id} className={f.line}>
                <span className={f.lineNum}>{on?.number ?? '–'}</span>
                <span>
                  <strong>{m.spec.name}</strong>
                  <br />
                  <span className={f.fieldHint}>
                    {on ? on.blurb || specBlurb(m.spec) : 'Nothing to air right now'}
                  </span>
                </span>
                <span className={f.lineTools}>
                  <button
                    type="button"
                    className={sh.btn}
                    aria-label={`Edit ${m.spec.name}`}
                    onClick={() => onEdit(m)}
                    data-nav
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    className={sh.btn}
                    aria-label={`Delete ${m.spec.name}`}
                    onClick={() => onRemove(m)}
                    data-nav
                  >
                    Delete
                  </button>
                </span>
              </div>
            );
          })}
        </section>
      ))}
    </Sheet>
  );
}
