/** the service a playlist comes from won't hand it over any more */

import { useTranslation } from '@/i18n';

import { myPermissions } from '../../platform/shell/my-permissions';
import styles from './source-problem.module.css';

export interface SourceProblem {
  /** gone, private, hidden (one of the two), refused, signed_out */
  kind: string;
  /** "Deleted on YouTube", "Sign in to Tidal again" */
  text: string;
  detail: string;
  since?: string | null;
  next_look?: string | null;
}

/** where this person signs in: an admin in Settings, everyone else in My accounts */
export function signInAgain(): void {
  if (!myPermissions().isAdmin && window.openMyAccountsModal) window.openMyAccountsModal();
  else void window.navigateToPage?.('settings');
}

export function SourceProblemNote({
  problem,
  onRefresh,
}: {
  problem?: SourceProblem | null;
  /** looks again now. left out where there's nothing to press */
  onRefresh?: () => void;
}) {
  const { t } = useTranslation();
  if (!problem) return null;
  const signedOut = problem.kind === 'signed_out';
  const act = signedOut ? signInAgain : onRefresh;
  return (
    <div className={styles.note} role="note">
      <div className={styles.words}>
        <b className={styles.what}>{problem.text}</b>
        <span className={styles.detail}>{problem.detail}</span>
      </div>
      {onRefresh && act ? (
        <button type="button" className={styles.act} onClick={act}>
          {signedOut
            ? t('common.sourceProblem.signIn', { defaultValue: 'Sign in' })
            : t('common.sourceProblem.refresh', { defaultValue: 'Refresh' })}
        </button>
      ) : null}
    </div>
  );
}
