/**
 * Coming from Lidarr: look at a Lidarr setup and bring in its music folders
 * (read-only by default, so Lidarr's files are never touched) and its artists
 * (to the watchlist, by MusicBrainz id). Lidarr is only read, never changed.
 * The server side is core/lidarr_import.py.
 */

import { useState } from 'react';

import { Btn, Card, Row, SectionLabel, Segmented, Switch, TextField } from '../ui';
import s from '../ui/settings.module.css';
import { postJson } from './quality';

type Root = {
  lidarr_path: string;
  name: string;
  artists: number;
  visible: boolean;
  already_added: boolean;
};
type Preview = {
  success?: boolean;
  error?: string;
  roots: Root[];
  artists: { total: number; monitored: number; with_mbid: number; sample: string[] };
  missing_albums: number | null;
};
type Pick = { on: boolean; path: string; readOnly: boolean };
type Result = {
  success?: boolean;
  error?: string;
  folders?: {
    added: { path: string; read_only: boolean; new: boolean }[];
    refused: { path: string; why: string }[];
  };
  artists?: { added?: number; already?: number; skipped?: number; error?: string };
  scan?: boolean;
};

export function LidarrImport() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [picks, setPicks] = useState<Record<string, Pick>>({});
  const [artists, setArtists] = useState('monitored');
  const [result, setResult] = useState<Result | null>(null);

  const look = async () => {
    setBusy(true);
    setError('');
    setResult(null);
    try {
      const got = (await postJson('/api/lidarr-import/preview', {})) as unknown as Preview;
      if (!got.success) {
        setError(got.error || 'Couldn’t read Lidarr.');
        return;
      }
      setPreview(got);
      const next: Record<string, Pick> = {};
      for (const r of got.roots) {
        next[r.lidarr_path] = {
          on: !r.already_added && r.visible,
          path: r.lidarr_path,
          readOnly: true,
        };
      }
      setPicks(next);
    } catch {
      setError('Couldn’t reach SoulSync.');
    } finally {
      setBusy(false);
    }
  };

  const bring = async () => {
    setBusy(true);
    setError('');
    try {
      const folders = Object.values(picks)
        .filter((p) => p.on && p.path.trim())
        .map((p) => ({ path: p.path.trim(), read_only: p.readOnly }));
      const got = (await postJson('/api/lidarr-import/apply', {
        folders,
        artists,
      })) as unknown as Result;
      if (!got.success) setError(got.error || 'Couldn’t bring it in.');
      else setResult(got);
    } catch {
      setError('Couldn’t reach SoulSync.');
    } finally {
      setBusy(false);
    }
  };

  const set = (key: string, change: Partial<Pick>) =>
    setPicks((all) => ({ ...all, [key]: { ...all[key], ...change } }));

  return (
    <>
      <SectionLabel
        title="Coming from Lidarr"
        hint="Bring a Lidarr setup's folders and artists in. Lidarr is only read, never changed."
      />
      <Card>
        <div className={s.cardPad} id="lidarr-import">
          {!preview ? (
            <Row
              label="Look at my Lidarr"
              help="Uses the Lidarr address and API key from Downloads > Lidarr."
            >
              <Btn id="lidarr-import-look" busy={busy} onClick={() => void look()}>
                Look at Lidarr
              </Btn>
            </Row>
          ) : (
            <>
              <p className={s.cardFoot}>
                Lidarr has <strong>{preview.artists.total}</strong> artists (
                {preview.artists.monitored} monitored)
                {preview.missing_albums != null ? (
                  <>
                    {' '}
                    and is missing <strong>{preview.missing_albums}</strong> monitored albums
                  </>
                ) : null}
                .
              </p>
              {preview.roots.map((r) => {
                const p = picks[r.lidarr_path];
                if (!p) return null;
                return (
                  <Row
                    key={r.lidarr_path}
                    label={`${r.name} (${r.artists} artists)`}
                    help={
                      r.already_added
                        ? 'Already one of your music folders.'
                        : r.visible
                          ? 'SoulSync can see this folder.'
                          : 'SoulSync can’t see this path. In Docker, mount it and type the path inside the container.'
                    }
                    wide
                  >
                    <label className={s.inlineSwitch}>
                      Add
                      <Switch
                        data-lidarr-root={r.lidarr_path}
                        aria-label={`Add ${r.name}`}
                        checked={p.on}
                        onChange={(e) => set(r.lidarr_path, { on: e.target.checked })}
                      />
                    </label>
                    <TextField
                      wide
                      mono
                      aria-label={`Where SoulSync sees ${r.name}`}
                      value={p.path}
                      disabled={!p.on}
                      onChange={(e) => set(r.lidarr_path, { path: e.target.value })}
                    />
                    <label className={s.inlineSwitch}>
                      Read-only
                      <Switch
                        aria-label={`Read-only: ${r.name}`}
                        checked={p.readOnly}
                        disabled={!p.on}
                        onChange={(e) => set(r.lidarr_path, { readOnly: e.target.checked })}
                      />
                    </label>
                  </Row>
                );
              })}
              <Row
                label="Artists to your watchlist"
                help="By their MusicBrainz id. The watchlist's discography backfill fills what's missing."
              >
                <Segmented
                  id="lidarr-import-artists"
                  label="Artists to your watchlist"
                  value={artists}
                  onChange={setArtists}
                  options={[
                    { value: 'monitored', label: `Monitored (${preview.artists.monitored})` },
                    { value: 'all', label: `All (${preview.artists.total})` },
                    { value: 'none', label: 'None' },
                  ]}
                />
              </Row>
              <Row label="Bring it in" help="Adds the folders, scans them, and adds the artists.">
                <Btn
                  kind="primary"
                  id="lidarr-import-apply"
                  busy={busy}
                  onClick={() => void bring()}
                >
                  Bring it in
                </Btn>
              </Row>
            </>
          )}
          <div
            className={s.rowSay}
            role="status"
            hidden={!error && !result}
            data-tone={error ? 'error' : 'ok'}
          >
            {error ||
              (result
                ? [
                    result.folders?.added.length
                      ? `${result.folders.added.length} folder(s) added${result.scan ? ', scanning now' : ''}.`
                      : 'No new folders.',
                    ...(result.folders?.refused ?? []).map((r) => `${r.path}: ${r.why}`),
                    result.artists?.error
                      ? result.artists.error
                      : result.artists
                        ? `${result.artists.added ?? 0} artist(s) added to your watchlist${
                            result.artists.already
                              ? `, ${result.artists.already} already there`
                              : ''
                          }.`
                        : '',
                  ]
                    .filter(Boolean)
                    .join(' ')
                : '')}
          </div>
        </div>
      </Card>
    </>
  );
}
