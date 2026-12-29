/**
 * the desktop app's mini player beside the clock (/player/mini). an entry of
 * its own: a click on the icon doesn't load all of SoulSync a second time.
 */
import '@vitejs/plugin-react/preamble';
import { createRoot } from 'react-dom/client';

import { MiniPlayer } from './mini-player';

createRoot(document.getElementById('mini-root')!).render(<MiniPlayer />);
