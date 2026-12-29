/** you, next to everybody else: only shown once there's something to say */

import { useQuery } from '@tanstack/react-query';

import { Panel } from './-profile-parts';
import p from './-profile.module.css';
import { socialOverviewQuery } from './-social.api';

export function YouAndEverybody({ profileId }: { profileId: number }) {
  const telemetry = useQuery(socialOverviewQuery(profileId)).data?.baselines_telemetry;
  const lift = telemetry?.genre_lift ?? [];
  const rare = telemetry?.obscurity_percentile ?? null;
  if (!lift.length && rare === null) return null;
  return (
    <Panel title="You and everybody else" note="only for you" place={p.yours}>
      {rare !== null ? (
        <>
          <span className={p.big}>{Math.round(rare)}%</span>
          <p className={p.text}>of artists are better known than the ones you play most.</p>
        </>
      ) : null}
      {lift.length ? (
        <>
          <h3 className={p.subHead}>Genres you play more than most</h3>
          <dl className={p.lifts}>
            {lift.map((g) => (
              <div key={g.genre}>
                <dt>{g.genre}</dt>
                <dd>{g.lift.toFixed(1)} times</dd>
              </div>
            ))}
          </dl>
        </>
      ) : null}
    </Panel>
  );
}
