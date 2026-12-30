/**
 * Library > Folders, "Best copy" (#2679): play the best copy of a recording
 * you already own when it sits on more than one release. Nothing is moved,
 * deleted or retagged. The words under it come from /api/library/best-copy
 * (core/library2/best_copy.py).
 */

import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import { Card, Row, SectionLabel, Switch } from '../ui';

export interface BestCopyStatus {
  enabled: boolean;
  recordings: number;
  tracks: number;
}

const URL = '/api/library/best-copy';

export async function readBestCopy(): Promise<BestCopyStatus | null> {
  try {
    const response = await fetch(URL);
    if (!response.ok) return null;
    const data = (await response.json()) as BestCopyStatus;
    return data && typeof data.enabled === 'boolean' ? data : null;
  } catch {
    return null;
  }
}

async function writeBestCopy(enabled: boolean): Promise<BestCopyStatus | null> {
  try {
    const response = await fetch(URL, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    });
    if (!response.ok) return null;
    return (await response.json()) as BestCopyStatus;
  } catch {
    return null;
  }
}

/** "Found 1,204 songs you have on more than one release." */
export function bestCopyWords(status: BestCopyStatus | null): string {
  if (!status?.enabled) return '';
  if (!status.recordings)
    return i18nT('settings.library.bestCopy.looking', {
      defaultValue: 'Looking for songs you have on more than one release...',
    });
  const n = status.recordings.toLocaleString();
  return i18nT('settings.library.bestCopy.found', {
    count: status.recordings,
    defaultValue_one: 'Found {{formatted}} song you have on more than one release.',
    defaultValue_other: 'Found {{formatted}} songs you have on more than one release.',
    formatted: n,
  });
}

export function BestCopySection() {
  const { t } = useTranslation();
  const [status, setStatus] = useState<BestCopyStatus | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let live = true;
    void readBestCopy().then((next) => {
      if (live && next) setStatus(next);
    });
    return () => {
      live = false;
    };
  }, []);

  const words = bestCopyWords(status);
  return (
    <>
      <SectionLabel
        title={t('settings.library.bestCopy.title', { defaultValue: 'Best copy' })}
        hint={t('settings.library.bestCopy.hint', {
          defaultValue: 'The same recording on two releases plays from the better file',
        })}
      />
      <Card>
        <Row
          label={t('settings.library.bestCopy.rowLabel', {
            defaultValue: 'Play the best copy of a song',
          })}
          htmlFor="best-copy"
          help={t('settings.library.bestCopy.rowHelp', {
            defaultValue:
              'A song you have as an MP3 on a compilation and a FLAC on the album plays the FLAC, here, in music apps and on playlists sent to your media server.',
          })}
          more={
            <>
              {t('settings.library.bestCopy.rowMore', {
                defaultValue:
                  'Both files and their albums stay as they are: nothing is moved, deleted or retagged. Two songs only count as the same recording when they share a MusicBrainz or ISRC id, run within two seconds of each other and have the same version words, so a live take, remix, edit, remaster or clean version is never swapped in. A file you picked by hand keeps playing. A playlist on your media server only changes when the better copy is already there.',
              })}{' '}
              {words}
            </>
          }
        >
          <Switch
            id="best-copy"
            checked={status?.enabled === true}
            disabled={saving || status === null}
            onChange={(event) => {
              const next = event.target.checked;
              setSaving(true);
              void writeBestCopy(next).then((saved) => {
                if (saved) setStatus(saved);
                setSaving(false);
              });
            }}
          />
        </Row>
      </Card>
    </>
  );
}
