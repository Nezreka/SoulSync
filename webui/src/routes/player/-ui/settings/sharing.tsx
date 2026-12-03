/**
 * Reactions and sharing: whose reactions show while you watch, and whether
 * someone who sent you something hears that you watched it. kept with the
 * profile, the same on every screen.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import type { SocialHome, SocialPrefs, SocialSee } from '../../-player.types';

import { saveSocialPrefs, socialQuery } from '../../-player.api';
import { notifyError } from '../notice';
import { rateEdits, reviewSettingsQuery } from '../ratings/ratings-api';
import { AnimatedEmoji } from '../social/animated-emoji';
import { ATTRIBUTION, QUICK } from '../social/reactions';
import e from '../social/social.module.css';
import { Card, Choices, Row, Switch, useSaved } from './kit';
import p from './settings.module.css';

const SEE: readonly { value: SocialSee; label: string }[] = [
  { value: 'everyone', label: "Everyone's" },
  { value: 'mine', label: 'Only mine' },
  { value: 'off', label: 'Off' },
];

const SEE_HELP: Record<SocialSee, string> = {
  everyone:
    'Reactions float up as you reach the moment, and the seek bar shows where people reacted.',
  mine: 'Only your own reactions show, on the seek bar.',
  off: 'No reactions while you watch. You can still react.',
};

export function SharingSection() {
  const queryClient = useQueryClient();
  const onSaved = useSaved();
  const social = useQuery(socialQuery());
  const save = useMutation({
    mutationFn: (changes: Partial<SocialPrefs>) => saveSocialPrefs(changes),
    onMutate: (changes) => {
      queryClient.setQueryData<SocialHome>(socialQuery().queryKey, (old) =>
        old ? { ...old, prefs: { ...old.prefs, ...changes } } : old,
      );
    },
    onSuccess: (prefs) => {
      queryClient.setQueryData<SocialHome>(socialQuery().queryKey, (old) =>
        old ? { ...old, prefs } : old,
      );
      void queryClient.invalidateQueries({ queryKey: ['player', 'moments'] });
      onSaved();
    },
    onError: (err) => {
      void queryClient.invalidateQueries({ queryKey: socialQuery().queryKey, exact: true });
      notifyError("Couldn't save that setting")(err);
    },
  });

  if (social.isLoading) return <div className={p.card} aria-busy="true" />;
  if (!social.data?.enabled) {
    return (
      <Card>
        <Row
          label="Not for guests"
          help="Reactions and sending are for people with their own profile."
        >
          <span />
        </Row>
      </Card>
    );
  }
  const prefs = social.data.prefs;
  return (
    <>
      <div className={e.settingsHero} aria-hidden="true">
        {QUICK.map((id, i) => (
          <AnimatedEmoji key={id} id={id} size={40} play="once" delay={i * 90} />
        ))}
      </div>
      <Card label="Reactions and sharing">
        <Row stacked label="Reactions while watching" help={SEE_HELP[prefs.see]}>
          <Choices
            label="Reactions while watching"
            options={SEE}
            value={prefs.see}
            disabled={save.isPending}
            onPick={(see) => save.mutate({ see })}
          />
        </Row>
        <Row
          label="Let people know when I've watched what they sent"
          help="Whoever sent it hears that you watched it."
        >
          <Switch
            on={prefs.tell_sender}
            label="Let people know when I've watched what they sent"
            busy={save.isPending}
            onChange={(tell_sender) => save.mutate({ tell_sender })}
          />
        </Row>
        <Row
          label="Ask me to rate what I finish"
          help="A small card in the corner after a film, an episode, a book or an album. Never in the way."
        >
          <Switch
            on={prefs.rate_prompt !== false}
            label="Ask me to rate what I finish"
            busy={save.isPending}
            onChange={(rate_prompt) => save.mutate({ rate_prompt })}
          />
        </Row>
      </Card>
      <KidsReviews />
      <p className={e.attribution}>{social.data.attribution || ATTRIBUTION}</p>
    </>
  );
}

/** the admin's: whether kids write words in reviews, or only give stars */
function KidsReviews() {
  const queryClient = useQueryClient();
  const onSaved = useSaved();
  const q = useQuery(reviewSettingsQuery());
  const save = useMutation({
    mutationFn: (kids_text: boolean) => rateEdits.saveSettings({ kids_text }),
    onSuccess: (got) => {
      queryClient.setQueryData(reviewSettingsQuery().queryKey, (old: typeof q.data) =>
        old ? { ...old, settings: got.settings } : old,
      );
      onSaved();
    },
    onError: notifyError("Couldn't save that setting"),
  });
  if (!q.data?.admin) return null;
  return (
    <Card label="Reviews on this server">
      <Row
        label="Kids can write reviews"
        help="Off: profiles with a rating limit rate with stars only, and don't reply to reviews."
      >
        <Switch
          on={q.data.settings.kids_text}
          label="Kids can write reviews"
          busy={save.isPending}
          onChange={(on) => save.mutate(on)}
        />
      </Row>
    </Card>
  );
}
