/**
 * what's being copied from other servers' links, above the followed playlists.
 * a finished one stays for a day, so you can see how it went.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';

import { refusalText } from '@/app/api-client';
import { usePermOn } from '@/platform/shell/my-permissions';

import { formatBytes } from '../../-lib/downloads';
import {
  COPY_PERMISSION,
  copyWords,
  linkCopiesQuery,
  stopCopy,
  type LinkCopy,
} from '../../-lib/link-copies';
import { hostOf } from '../../-lib/playlist-follows';
import { styles as k } from '../kit';
import { notify } from '../notice';
import f from './link-copies.module.css';

const SHOWN_FOR = 24 * 3600;

function Copy({ copy, auto }: { copy: LinkCopy; auto: boolean }) {
  const queryClient = useQueryClient();
  const running = copy.state === 'running';
  const wanted = copy.total - copy.owned;
  const here = copy.copied + copy.fetched;
  const stop = async () => {
    try {
      await stopCopy(copy.id);
    } catch (e) {
      notify(await refusalText(e, "Couldn't stop it. Try again."));
    }
    await queryClient.invalidateQueries({ queryKey: linkCopiesQuery().queryKey });
  };
  return (
    <li className={f.copy}>
      <div className={f.words}>
        <div className={f.title}>{copy.title}</div>
        <div className={f.dim}>
          {[`From ${hostOf(copy.origin)}`, running ? formatBytes(copy.size) : null]
            .filter(Boolean)
            .join(' · ')}
        </div>
        <div className={f.state}>{copyWords(copy, auto)}</div>
        {running ? (
          <div
            className={f.bar}
            role="progressbar"
            aria-label={`Copying ${copy.title}`}
            aria-valuemin={0}
            aria-valuemax={wanted}
            aria-valuenow={here}
          >
            <span style={{ width: `${wanted ? (here / wanted) * 100 : 100}%` }} />
          </div>
        ) : null}
      </div>
      {running ? (
        <button type="button" className={k.btn} onClick={() => void stop()} data-nav>
          Stop
        </button>
      ) : null}
    </li>
  );
}

export function LinkCopies() {
  const may = usePermOn(COPY_PERMISSION);
  const { data } = useQuery({ ...linkCopiesQuery(), enabled: may });
  const shown = (data?.copies ?? []).filter(
    (c) => c.state === 'running' || (c.finished_at ?? 0) > Date.now() / 1000 - SHOWN_FOR,
  );
  if (!may || !shown.length) return null;
  return (
    <section className={f.copies} aria-label="Copied from links">
      <h2 className={f.heading}>Copied from links</h2>
      <ul className={f.list}>
        {shown.map((c) => (
          <Copy key={c.id} copy={c} auto={data?.auto ?? false} />
        ))}
      </ul>
    </section>
  );
}
