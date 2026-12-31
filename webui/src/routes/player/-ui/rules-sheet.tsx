import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { refusalText } from '@/app/api-client';

import { acceptRules, answerRules, rulesQuery } from '../-lib/rules';
import c from './safety.module.css';
import { Sheet } from './sheet';
import sh from './sheet.module.css';

export default function RulesSheet() {
  const qc = useQueryClient();
  const query = useQuery(rulesQuery());
  const rules = query.data;
  const agree = useMutation({
    mutationFn: async (version: number) => {
      try {
        await acceptRules(version);
      } catch (e) {
        // they changed while this was open: the new ones, then the button again
        void qc.invalidateQueries({ queryKey: rulesQuery().queryKey });
        throw new Error(await refusalText(e, "That wasn't saved. Try again in a moment."));
      }
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: rulesQuery().queryKey });
      answerRules(true);
    },
  });
  return (
    <Sheet
      title={rules?.title ?? 'Before you share'}
      onClose={() => answerRules(false)}
      footer={
        <>
          <button type="button" className={sh.btn} onClick={() => answerRules(false)} data-nav>
            Not now
          </button>
          <button
            type="button"
            className={sh.btnPrimary}
            disabled={!rules || agree.isPending}
            onClick={() => rules && agree.mutate(rules.version)}
            data-nav
          >
            I agree
          </button>
        </>
      }
    >
      {rules ? (
        <>
          <p className={c.lead}>{rules.intro}</p>
          <ul className={c.rules}>
            {rules.rules.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
          <p className={c.lead}>{rules.outro}</p>
          <a className={c.terms} href={rules.terms_url} target="_blank" rel="noopener noreferrer">
            Read the full terms
          </a>
        </>
      ) : (
        <p className={c.lead} role="status">
          {query.isError ? "The rules couldn't be loaded. Try again in a moment." : 'One moment…'}
        </p>
      )}
      {agree.error ? (
        <p className={sh.error} role="alert">
          {agree.error.message}
        </p>
      ) : null}
    </Sheet>
  );
}
