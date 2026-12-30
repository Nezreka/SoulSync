import { ManagerStage, managerStage } from '@/routes/player/-ui/manager-stage';
import { ShareLinkHost } from '@/routes/player/-ui/share-link';

const stage = managerStage();

/** the player's Share a link window over a manager page (share-a-link.tsx) */
export default function ShareLinkOnManager() {
  return <ManagerStage stage={stage} hosts={<ShareLinkHost />} />;
}
