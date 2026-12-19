/**
 * Whose issues a page shows: the music side's (/issues) or the games
 * side's (/games/issues). One board, one detail view: the side says which
 * api to call, which categories apply and where the page lives.
 */
import { useNavigate, useSearch } from '@tanstack/react-router';
import { createContext, useContext } from 'react';

import type { IssuesSide } from './-issues.api';
import type { IssueEntityType, IssuesSearch } from './-issues.types';

import { issueSearchSchema } from './-issues.types';

export const IssuesSideContext = createContext<IssuesSide>('music');

export function useIssuesSide(): IssuesSide {
  return useContext(IssuesSideContext);
}

/** where each side's board lives */
export function issuesPath(side: IssuesSide): '/issues' | '/games/issues' {
  return side === 'games' ? '/games/issues' : '/issues';
}

/** the item types a side reports on */
export function sideEntities(side: IssuesSide): IssueEntityType[] {
  return side === 'games' ? ['game'] : ['track', 'album', 'artist'];
}

/** the board's search (status, category, entity, issueId) and a way to change
 *  it, on whichever side's page this is */
export function useIssuesRoute(): {
  side: IssuesSide;
  params: IssuesSearch;
  setSearch: (update: (prev: IssuesSearch) => IssuesSearch) => void;
} {
  const side = useIssuesSide();
  const raw = useSearch({ strict: false });
  const params = issueSearchSchema.parse(raw);
  const navigate = useNavigate();
  const setSearch = (update: (prev: IssuesSearch) => IssuesSearch) => {
    void navigate({
      to: issuesPath(side),
      search: update(params) as never,
      replace: true,
    });
  };
  return { side, params, setSearch };
}
