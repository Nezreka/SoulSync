/**
 * Desktop /player Game Detail Page (/player/games/$system/$titleId).
 *
 * Mirrors /player/movies/$movieId with cinema Hero, 1-click Play/Resume using the
 * signed-in profile's saves, Watch Live / Join Co-op if active, USB/Bluetooth
 * controller readiness, Emulator Core & BIOS readiness (with 1-click admin install),
 * per-profile Saves/Save States/Backups, screenshots, and More on <Console>.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute } from '@tanstack/react-router';
import { useMemo, useState } from 'react';

import { appURL } from '@/platform/url-base';
import {
  backupGameSave,
  deleteGameSaveState,
  fetchGameSaves,
  fetchGameTitleDetail,
  gameGetMessage,
  installGamesCore,
  redownloadGame,
  removeGameFromLibrary,
  restoreGameBackup,
  wishlistGameTitle,
} from '@/routes/games/-games.api';
import { ConsoleLogo } from '@/routes/games/-ui/console-logos';

import { remoteImage } from '../-lib/images';
import { type RailCard } from '../-lib/rails';
import { playerGamesCatalogQuery, playTimeText, setGameFavorite } from '../-player.api';
import { ControllerModal } from '../-ui/controller-modal';
import { DetailLayout, InfoPanel, ReadMore, Section } from '../-ui/detail';
import g from '../-ui/games-player.module.css';
import { GamepadIcon, PlayIcon } from '../-ui/icons';
import { Badge, CardRail, Hero, PlayerLink, styles as k } from '../-ui/kit';
import { NotFound, NotPartOfProfile } from '../-ui/not-part';
import { useSections } from '../-ui/sections';
import { ConfirmSheet } from '../-ui/sheet';
import { useGameControllers } from '../-ui/use-game-controllers';

export const Route = createFileRoute('/player/games/$system/$titleId')({
  component: PlayerGameDetailPage,
});

function formatBytes(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatStamp(iso: string | null | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

function PlayerGameDetailPage() {
  const sections = useSections();
  const qc = useQueryClient();
  const { system, titleId } = Route.useParams();
  const [padModalOpen, setPadModalOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const { activeController } = useGameControllers();

  const detailQ = useQuery({
    queryKey: ['player', 'games', 'detail', system, titleId],
    queryFn: () => fetchGameTitleDetail(system, titleId),
    enabled: sections.games,
    retry: false,
  });

  const catalogQ = useQuery({ ...playerGamesCatalogQuery(), enabled: sections.games });
  const gameId =
    detailQ.data?.catalog_game_id ?? (Number.isFinite(Number(titleId)) ? Number(titleId) : null);

  const savesQ = useQuery({
    queryKey: ['player', 'games', 'saves', gameId],
    queryFn: () => fetchGameSaves(gameId!),
    enabled: sections.games && gameId !== null,
    retry: false,
  });

  // a game not in the library: Get it (games.get decides: it's added, or
  // it goes to an admin as a request)
  const getMut = useMutation({
    mutationFn: () =>
      wishlistGameTitle({
        name: detailQ.data?.name ?? '',
        system: detailQ.data?.system ?? system,
        igdb_id: detailQ.data?.igdb_id ?? null,
        search_now: true,
      }),
    onSuccess: (res) => {
      setNotice(gameGetMessage(res, detailQ.data?.name ?? 'this game').text);
      void qc.invalidateQueries({ queryKey: ['games'] });
    },
    onError: (err) => setNotice(err instanceof Error ? err.message : 'That didn’t work.'),
  });

  // admins: delete an owned game, or get a fresh copy. saves are kept
  const [manage, setManage] = useState<'delete' | 'redownload' | null>(null);
  const manageMut = useMutation({
    mutationFn: (action: 'delete' | 'redownload') =>
      (action === 'delete'
        ? removeGameFromLibrary(gameId!, true)
        : redownloadGame(gameId!)) as Promise<unknown>,
    onSuccess: (_r, action) => {
      setManage(null);
      setNotice(
        action === 'delete'
          ? 'Deleted from the library. Your saves are kept.'
          : 'Deleted, and getting a fresh copy. Your saves are kept.',
      );
      void qc.invalidateQueries({ queryKey: ['player', 'games'] });
      void qc.invalidateQueries({ queryKey: ['games'] });
    },
    onError: (err) => {
      setManage(null);
      setNotice(err instanceof Error ? err.message : 'That didn’t work.');
    },
  });

  // this profile's star on the game
  const favoriteMut = useMutation({
    mutationFn: (on: boolean) => setGameFavorite(gameId!, on),
    onSuccess: (_r, on) => {
      setNotice(on ? 'Added to your favorites.' : 'Taken out of your favorites.');
      void qc.invalidateQueries({ queryKey: ['player', 'games', 'catalog'] });
    },
  });

  const installCoreMut = useMutation({
    mutationFn: (coreId: string) => installGamesCore(coreId),
    onSuccess: () => {
      setNotice('Core installed — ready to play.');
      void qc.invalidateQueries({ queryKey: ['player', 'games', 'detail', system, titleId] });
      void qc.invalidateQueries({ queryKey: ['player', 'games', 'catalog'] });
    },
    onError: (err) => setNotice(err instanceof Error ? err.message : 'Core install failed.'),
  });

  const backupMut = useMutation({
    mutationFn: () => backupGameSave(gameId!),
    onSuccess: () => {
      setNotice('Battery save backed up for your profile.');
      void qc.invalidateQueries({ queryKey: ['player', 'games', 'saves', gameId] });
    },
    onError: (err) => setNotice(err instanceof Error ? err.message : 'Backup failed.'),
  });

  const restoreMut = useMutation({
    mutationFn: (backupId: number) => restoreGameBackup(backupId),
    onSuccess: () => {
      setNotice('Save backup restored to your profile.');
      void qc.invalidateQueries({ queryKey: ['player', 'games', 'saves', gameId] });
    },
    onError: (err) => setNotice(err instanceof Error ? err.message : 'Restore failed.'),
  });

  const deleteStateMut = useMutation({
    mutationFn: (stateId: number) => deleteGameSaveState(stateId),
    onSuccess: () => {
      setNotice('Save state removed.');
      void qc.invalidateQueries({ queryKey: ['player', 'games', 'saves', gameId] });
    },
  });

  const moreOnConsole = useMemo<RailCard[]>(() => {
    const all = catalogQ.data?.games ?? [];
    const sys = (detailQ.data?.system ?? system).toLowerCase();
    return all
      .filter((item) => item.system === sys && item.id !== gameId)
      .slice(0, 18)
      .map((item) => ({
        key: `same:${item.id}`,
        title: item.name,
        subtitle: item.year ? String(item.year) : item.system_name,
        art: remoteImage(item.boxart_url),
        href: `/player/games/${encodeURIComponent(item.system)}/${item.id}`,
        shape: 'poster',
        badge: item.rating ? `★ ${Math.round(item.rating)}` : undefined,
      }));
  }, [catalogQ.data, detailQ.data, system, gameId]);

  if (!sections.games) return <NotPartOfProfile what="Games" />;
  if (detailQ.isLoading) {
    return <div className={k.skeleton} style={{ height: '60vh', marginTop: '2rem' }} />;
  }
  const d = detailQ.data;
  if (!d || detailQ.isError) return <NotFound what="Game" />;

  const liveSession =
    (catalogQ.data?.live_sessions ?? []).find((s) => s.game_id === gameId) ?? null;
  const mine = (catalogQ.data?.games ?? []).find((gm) => gm.id === gameId) ?? null;
  const played = playTimeText(mine?.play_seconds);
  const saves = savesQ.data;
  const hasResume = Boolean(
    saves?.sram || saves?.states.some((st) => st.kind === 'instant_resume'),
  );
  const cores = d.cores ?? [];
  const installedCore = cores.find((c) => c.status === 'installed') ?? null;
  const defaultCore = cores[0] ?? null;
  const bios = d.bios ?? null;
  const biosMissing = Boolean(bios && !bios.ready);
  const readyToPlay = Boolean(d.owned && installedCore && !biosMissing);

  const releaseYear = d.release_date?.slice(0, 4);
  const screenshots = [
    ...(d.screenshots ?? []).map((sc) => sc.url ?? sc.thumb_url ?? ''),
    ...(d.art ?? []).filter((a) => a.kind === 'screenshot' && a.url).map((a) => a.url ?? ''),
  ].filter((v, i, arr): v is string => Boolean(v) && arr.indexOf(v) === i);

  const playersSummary = d.coop
    ? `Up to ${d.max_players_offline ?? 2} players · Co-op${d.splitscreen ? ' · Split-screen' : ''}`
    : (d.max_players_offline ?? 1) > 1
      ? `Up to ${d.max_players_offline} players local`
      : 'Single player';

  return (
    <>
      <Hero
        backdrop={remoteImage(d.backdrop_url ?? d.boxart_url ?? d.cover_url)}
        poster={remoteImage(d.boxart_url ?? d.cover_url)}
        title={d.name}
        meta={
          <>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.4rem' }}>
              <ConsoleLogo code={d.system} size={18} />
              {d.system_label}
            </span>
            {releaseYear ? <span>{releaseYear}</span> : null}
            {d.developer ? <span>{d.developer}</span> : null}
            {d.rating ? <span>★ {Math.round(d.rating)}/100</span> : null}
          </>
        }
        badges={
          <div className={k.badges}>
            {d.age_rating ? <Badge>{d.age_rating}</Badge> : null}
            {d.coop ? <Badge tone="yes">Co-op</Badge> : null}
            {d.unchecked ? <Badge>Not checked</Badge> : null}
            {d.owned ? (
              <Badge tone="yes">
                {(d.disc_count ?? 0) > 1
                  ? `In your library · ${d.disc_count} discs`
                  : 'In your library'}
              </Badge>
            ) : (d.disc_count ?? 0) > 1 && (d.discs_owned ?? 0) > 0 ? (
              <Badge>{`${d.discs_owned} of ${d.disc_count} discs`}</Badge>
            ) : (
              <Badge>Not owned</Badge>
            )}
            {hasResume ? <Badge tone="yes">Saved on your profile</Badge> : null}
            {(d.genres ?? []).slice(0, 3).map((gn) => (
              <Badge key={gn}>{gn}</Badge>
            ))}
          </div>
        }
        overview={d.summary}
        actions={
          <>
            {d.owned && gameId !== null ? (
              <PlayerLink href={`/player/games/play/${gameId}`} className={k.btnPrimary} data-nav>
                <PlayIcon />
                {hasResume ? 'Continue playing' : 'Play'}
              </PlayerLink>
            ) : null}
            {!d.owned ? (
              <button
                type="button"
                className={k.btnPrimary}
                disabled={getMut.isPending}
                onClick={() => getMut.mutate()}
                data-nav
              >
                {getMut.isPending ? 'Getting…' : 'Get'}
              </button>
            ) : null}
            {d.owned && gameId !== null ? (
              <button
                type="button"
                className={k.btn}
                onClick={() =>
                  window.SoulSyncIssueDomain?.openReportIssue({
                    entityType: 'game',
                    entityId: gameId,
                    entityName: d.name,
                  })
                }
                data-nav
              >
                Report a problem
              </button>
            ) : null}
            {d.owned && gameId !== null ? (
              <button
                type="button"
                className={k.btn}
                aria-pressed={Boolean(mine?.favorite)}
                disabled={favoriteMut.isPending}
                onClick={() => favoriteMut.mutate(!mine?.favorite)}
                data-nav
              >
                {mine?.favorite ? '★ Favorite' : '☆ Favorite'}
              </button>
            ) : null}
            {sections.isAdmin && d.owned && gameId !== null ? (
              <>
                <button
                  type="button"
                  className={k.btn}
                  onClick={() => setManage('redownload')}
                  data-nav
                >
                  Redownload
                </button>
                <button
                  type="button"
                  className={k.btn}
                  onClick={() => setManage('delete')}
                  data-nav
                >
                  Delete
                </button>
              </>
            ) : null}
            {liveSession ? (
              <PlayerLink
                href={`/player/games/watch/${encodeURIComponent(liveSession.id)}`}
                className={k.btn}
                data-nav
              >
                {liveSession.coop_available ? 'Watch or Join Co-op' : 'Watch Live'}
              </PlayerLink>
            ) : null}
            <button
              type="button"
              className={g.controllerPill}
              data-connected={activeController ? 'true' : undefined}
              onClick={() => setPadModalOpen(true)}
              data-nav
            >
              <span className={g.statusDot} data-live={activeController ? 'true' : undefined} />
              <GamepadIcon />
              <span>{activeController ? activeController.name : 'Controllers'}</span>
            </button>
          </>
        }
      />

      <DetailLayout
        main={
          <>
            {notice ? (
              <div className={g.readinessBar} data-ok="true" role="status">
                <span>{notice}</span>
                <button type="button" className={k.btn} onClick={() => setNotice(null)}>
                  Dismiss
                </button>
              </div>
            ) : null}

            {/* Play readiness (Core + BIOS) */}
            {d.owned ? (
              <div className={g.readinessBar} data-ok={readyToPlay ? 'true' : 'false'}>
                <div className={g.saveMeta}>
                  <b>
                    {readyToPlay
                      ? `Ready to play · ${installedCore?.display_name ?? installedCore?.core_id}`
                      : !installedCore
                        ? `Emulator core needed for ${d.system_label}`
                        : `BIOS required for ${d.system_label}`}
                  </b>
                  <span>
                    {readyToPlay
                      ? 'Core and BIOS verified. Launches with your profile’s battery saves and Instant Resume.'
                      : !installedCore
                        ? `Download ${defaultCore?.display_name ?? 'a libretro core'} to play ${d.system_label} games on this server.`
                        : 'Add your verified BIOS dump to the configured BIOS folder in SoulSync Settings.'}
                  </span>
                </div>
                <div style={{ display: 'flex', gap: 'calc(var(--u) * 0.5)', flexWrap: 'wrap' }}>
                  {!installedCore && defaultCore && sections.isAdmin ? (
                    <button
                      type="button"
                      className={k.btnPrimary}
                      disabled={installCoreMut.isPending}
                      onClick={() => installCoreMut.mutate(defaultCore.core_id)}
                      data-nav
                    >
                      {installCoreMut.isPending
                        ? 'Installing core…'
                        : `Install ${defaultCore.display_name}`}
                    </button>
                  ) : null}
                  {biosMissing && sections.isAdmin ? (
                    <a
                      className={k.btn}
                      href={appURL('/settings?media=games&tab=library&view=emulation')}
                      data-nav
                    >
                      Open BIOS Checklist
                    </a>
                  ) : null}
                </div>
              </div>
            ) : null}

            {/* a multi-disc game is one game: its discs, each in or still missing */}
            {(d.discs?.length ?? 0) > 1 ? (
              <Section title={`Discs · ${d.discs_owned ?? 0} of ${d.disc_count} in your library`}>
                <div className={g.discRow}>
                  {d.discs!.map((disc) => (
                    <div
                      key={disc.game_id}
                      className={g.discCard}
                      data-owned={disc.owned ? 'true' : undefined}
                    >
                      <svg
                        width="28"
                        height="28"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="1.6"
                        aria-hidden="true"
                      >
                        <circle cx="12" cy="12" r="9" />
                        <circle cx="12" cy="12" r="2.5" />
                      </svg>
                      <b>Disc {disc.number}</b>
                      <span>{disc.owned ? 'In your library' : 'Missing'}</span>
                    </div>
                  ))}
                </div>
                <p className={g.discHint}>
                  All discs load together: swap with Next disc on the play screen when the game
                  asks.
                </p>
              </Section>
            ) : null}

            {/* Per-profile saves, save states & backups */}
            {d.owned && gameId !== null ? (
              <Section title="Your saves & save states">
                <div className={g.savesList}>
                  <div className={g.saveRow}>
                    <div className={g.saveMeta}>
                      <b>Battery Save (SRAM)</b>
                      <span>
                        {saves?.sram
                          ? `Last saved ${formatStamp(saves.sram.updated_at)} · ${formatBytes(saves.sram.size)} · Durable across core updates`
                          : 'No battery save yet — starts automatically when you save in-game.'}
                      </span>
                    </div>
                    {saves?.sram ? (
                      <button
                        type="button"
                        className={k.btn}
                        disabled={backupMut.isPending}
                        onClick={() => backupMut.mutate()}
                        data-nav
                      >
                        {backupMut.isPending ? 'Backing up…' : 'Back up now'}
                      </button>
                    ) : null}
                  </div>

                  {(saves?.states ?? []).map((st) => (
                    <div key={st.id} className={g.saveRow}>
                      <div className={g.saveMeta}>
                        <b>
                          {st.kind === 'instant_resume'
                            ? 'Instant Resume'
                            : st.label || `Save State Slot ${st.slot}`}
                        </b>
                        <span>
                          {formatStamp(st.created_at)} · {formatBytes(st.size)} · {st.core_id}{' '}
                          {st.compatible ? '· Compatible' : '· Older core version'}
                        </span>
                      </div>
                      <button
                        type="button"
                        className={k.btn}
                        disabled={deleteStateMut.isPending}
                        onClick={() => deleteStateMut.mutate(st.id)}
                        data-nav
                      >
                        Remove
                      </button>
                    </div>
                  ))}

                  {(saves?.backups ?? []).slice(0, 5).map((bk) => (
                    <div key={bk.id} className={g.saveRow}>
                      <div className={g.saveMeta}>
                        <b>SRAM Backup ({bk.reason})</b>
                        <span>
                          {formatStamp(bk.created_at)} · {formatBytes(bk.size)}
                        </span>
                      </div>
                      <button
                        type="button"
                        className={k.btn}
                        disabled={restoreMut.isPending}
                        onClick={() => restoreMut.mutate(bk.id)}
                        data-nav
                      >
                        Restore
                      </button>
                    </div>
                  ))}
                </div>
              </Section>
            ) : null}

            {d.storyline ? (
              <Section title="Storyline">
                <ReadMore text={d.storyline} />
              </Section>
            ) : null}

            {screenshots.length > 0 ? (
              <Section title="Screenshots">
                <div className={g.screenshotGrid}>
                  {screenshots.slice(0, 8).map((src) => (
                    <img
                      key={src}
                      src={remoteImage(src) ?? src}
                      alt=""
                      className={g.screenshotImg}
                      loading="lazy"
                    />
                  ))}
                </div>
              </Section>
            ) : null}

            {moreOnConsole.length > 0 ? (
              <CardRail title={`More on ${d.system_label}`} cards={moreOnConsole} />
            ) : null}
          </>
        }
        side={
          <InfoPanel title="Game details">
            <dl className={g.infoGrid}>
              <div className={g.infoItem}>
                <dt>Console</dt>
                <dd>{d.system_label}</dd>
              </div>
              {d.developer ? (
                <div className={g.infoItem}>
                  <dt>Developer</dt>
                  <dd>{d.developer}</dd>
                </div>
              ) : null}
              {d.publisher ? (
                <div className={g.infoItem}>
                  <dt>Publisher</dt>
                  <dd>{d.publisher}</dd>
                </div>
              ) : null}
              {d.release_date ? (
                <div className={g.infoItem}>
                  <dt>Release date</dt>
                  <dd>{d.release_date}</dd>
                </div>
              ) : null}
              {played ? (
                <div className={g.infoItem}>
                  <dt>Played</dt>
                  <dd>{played}</dd>
                </div>
              ) : null}
              <div className={g.infoItem}>
                <dt>Players</dt>
                <dd>{playersSummary}</dd>
              </div>
              {d.region ? (
                <div className={g.infoItem}>
                  <dt>Region</dt>
                  <dd>{d.region}</dd>
                </div>
              ) : null}
              {d.revision ? (
                <div className={g.infoItem}>
                  <dt>Revision</dt>
                  <dd>{d.revision}</dd>
                </div>
              ) : null}
              {(d.disc_count ?? 0) > 1 ? (
                <div className={g.infoItem}>
                  <dt>Discs</dt>
                  <dd>
                    {d.discs_owned ?? 0} of {d.disc_count} in the library
                    {d.discs?.some((disc) => !disc.owned)
                      ? ` (missing ${d.discs
                          .filter((disc) => !disc.owned)
                          .map((disc) => disc.number)
                          .join(', ')})`
                      : ''}
                  </dd>
                </div>
              ) : d.roms_total > 0 ? (
                <div className={g.infoItem}>
                  <dt>Verified dumps</dt>
                  <dd>
                    {d.roms_owned} of {d.roms_total} filed
                  </dd>
                </div>
              ) : null}
            </dl>
          </InfoPanel>
        }
      />

      {padModalOpen ? <ControllerModal onClose={() => setPadModalOpen(false)} /> : null}
      {manage ? (
        <ConfirmSheet
          title={manage === 'delete' ? `Delete ${d.name}?` : `Redownload ${d.name}?`}
          confirm={manage === 'delete' ? 'Delete' : 'Redownload'}
          danger={manage === 'delete'}
          busy={manageMut.isPending}
          onConfirm={() => manageMut.mutate(manage)}
          onClose={() => setManage(null)}
        >
          <p>
            {manage === 'delete'
              ? 'It comes out of the library and its files are deleted from disk, every disc of it. Your saves and Instant Resume are kept.'
              : 'Its files are deleted and a fresh verified copy is downloaded. Your saves and Instant Resume are kept.'}
          </p>
        </ConfirmSheet>
      ) : null}
    </>
  );
}
