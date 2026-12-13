import { Link } from '@tanstack/react-router';

import styles from './games.module.css';

const LINKS = [
  { to: '/games', label: 'Dashboard', exact: true },
  { to: '/games/library', label: 'Library', exact: false },
  { to: '/games/wishlist', label: 'Wishlist', exact: false },
  { to: '/games/watchlist', label: 'Watchlist', exact: false },
  { to: '/games/tools', label: 'Tools', exact: false },
  { to: '/games/settings', label: 'Settings', exact: false },
] as const;

/** The games section's own sub-navigation (dashboard / library / wishlist / watchlist / tools / settings). */
export function GamesNav() {
  return (
    <nav className={styles.nav} aria-label="Games">
      {LINKS.map((link) => (
        <Link
          key={link.to}
          to={link.to}
          className={styles.navLink}
          activeOptions={{ exact: link.exact }}
          activeProps={{ className: `${styles.navLink} ${styles.navLinkActive}` }}
        >
          {link.label}
        </Link>
      ))}
    </nav>
  );
}
