/** a source that was never really asked: no key, a refused one, or it is down.
 *  the match windows said "No results" then (#3185) */

import { useTranslation } from '@/i18n';
import { myPermissions } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

type Why = 'not_set_up' | 'refused' | 'busy' | 'unreachable';

/** the message is a whole sentence from the server, in the reader's language */
export class SearchProblem extends Error {
  constructor(
    message: string,
    readonly service: string,
    readonly why: Why,
  ) {
    super(message);
    this.name = 'SearchProblem';
  }
}

/** what /api/library/search-service answers when it has no list to give */
export interface SearchRefusal {
  success?: boolean;
  error?: string;
  why?: string;
  service?: string;
}

export function searchFailure(answer: SearchRefusal, service: string, fallback: string): Error {
  const message = answer.error || fallback;
  return answer.why
    ? new SearchProblem(message, answer.service || service, answer.why as Why)
    : new Error(message);
}

/** the sentence, and for an admin the way to the setting that mends it */
export function SearchProblemText({ problem }: { problem: SearchProblem }) {
  const { t } = useTranslation();
  const mendable = problem.why === 'not_set_up' || problem.why === 'refused';
  return (
    <>
      {problem.message}
      {mendable && myPermissions().isAdmin ? (
        <>
          {' '}
          <a
            href={appURL(`/settings?tab=connections&view=services&open=${problem.service}`)}
            style={{ color: 'var(--accent-ink)', whiteSpace: 'nowrap' }}
          >
            {t('common.matchSearch.openSettings', { defaultValue: 'Open its settings' })}
          </a>
        </>
      ) : null}
    </>
  );
}
