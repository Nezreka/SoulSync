import { t as i18nT } from '@/i18n';

export interface PodcastCategoryDef {
  /** the category id the API is asked for — stays English */
  id: string;
  label: string;
  icon: string;
  description: string;
  /** the grid heading for this category */
  title: string;
  gradient: string;
  isPopularPill?: boolean;
}

export const ALL_PODCAST_CATEGORIES: PodcastCategoryDef[] = [
  {
    id: 'Trending',
    icon: '🔥',
    get label() {
      return i18nT('podcasts.categories.trending.label', { defaultValue: 'Trending' });
    },
    get title() {
      return i18nT('podcasts.categories.trending.title', {
        defaultValue: 'Trending Podcasts',
      });
    },
    get description() {
      return i18nT('podcasts.categories.trending.description', {
        defaultValue: 'The most popular and listened-to shows right now.',
      });
    },
    gradient: 'linear-gradient(135deg, #f97316, #ea580c)',
    isPopularPill: true,
  },
  {
    id: 'Technology',
    icon: '💻',
    get label() {
      return i18nT('podcasts.categories.technology.label', { defaultValue: 'Technology' });
    },
    get title() {
      return i18nT('podcasts.categories.technology.title', {
        defaultValue: 'Technology Podcasts',
      });
    },
    get description() {
      return i18nT('podcasts.categories.technology.description', {
        defaultValue: 'AI, coding, startups, tech news, and software breakthroughs.',
      });
    },
    gradient: 'linear-gradient(135deg, #0ea5e9, #0284c7)',
    isPopularPill: true,
  },
  {
    id: 'News',
    icon: '📰',
    get label() {
      return i18nT('podcasts.categories.news.label', { defaultValue: 'News & Politics' });
    },
    get title() {
      return i18nT('podcasts.categories.news.title', { defaultValue: 'News Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.news.description', {
        defaultValue: 'Global events, investigative journalism, and analysis.',
      });
    },
    gradient: 'linear-gradient(135deg, #ef4444, #dc2626)',
    isPopularPill: true,
  },
  {
    id: 'True Crime',
    icon: '🔍',
    get label() {
      return i18nT('podcasts.categories.trueCrime.label', { defaultValue: 'True Crime' });
    },
    get title() {
      return i18nT('podcasts.categories.trueCrime.title', {
        defaultValue: 'True Crime Podcasts',
      });
    },
    get description() {
      return i18nT('podcasts.categories.trueCrime.description', {
        defaultValue: 'Unsolved mysteries, courtroom drama, and deep criminal investigations.',
      });
    },
    gradient: 'linear-gradient(135deg, #a855f7, #7e22ce)',
    isPopularPill: true,
  },
  {
    id: 'Comedy',
    icon: '🎙️',
    get label() {
      return i18nT('podcasts.categories.comedy.label', { defaultValue: 'Comedy' });
    },
    get title() {
      return i18nT('podcasts.categories.comedy.title', { defaultValue: 'Comedy Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.comedy.description', {
        defaultValue: 'Stand-up comedians, hilarious discussions, and improv.',
      });
    },
    gradient: 'linear-gradient(135deg, #eab308, #ca8a04)',
    isPopularPill: true,
  },
  {
    id: 'Science',
    icon: '🔬',
    get label() {
      return i18nT('podcasts.categories.science.label', { defaultValue: 'Science' });
    },
    get title() {
      return i18nT('podcasts.categories.science.title', { defaultValue: 'Science Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.science.description', {
        defaultValue: 'Physics, biology, space exploration, and neuroscience.',
      });
    },
    gradient: 'linear-gradient(135deg, #10b981, #059669)',
    isPopularPill: true,
  },
  {
    id: 'Business',
    icon: '📈',
    get label() {
      return i18nT('podcasts.categories.business.label', { defaultValue: 'Business & Finance' });
    },
    get title() {
      return i18nT('podcasts.categories.business.title', { defaultValue: 'Business Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.business.description', {
        defaultValue: 'Markets, economics, entrepreneurship, and venture capital.',
      });
    },
    gradient: 'linear-gradient(135deg, #06b6d4, #0891b2)',
    isPopularPill: true,
  },
  {
    id: 'Culture',
    icon: '📚',
    get label() {
      return i18nT('podcasts.categories.culture.label', { defaultValue: 'Culture & History' });
    },
    get title() {
      return i18nT('podcasts.categories.culture.title', { defaultValue: 'Culture Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.culture.description', {
        defaultValue: 'Ancient civilizations, cultural milestones, and world history.',
      });
    },
    gradient: 'linear-gradient(135deg, #f43f5e, #be123c)',
    isPopularPill: true,
  },
  {
    id: 'Music',
    icon: '🎵',
    get label() {
      return i18nT('podcasts.categories.music.label', { defaultValue: 'Music' });
    },
    get title() {
      return i18nT('podcasts.categories.music.title', { defaultValue: 'Music Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.music.description', {
        defaultValue: 'Artist interviews, album history, and genre explorations.',
      });
    },
    gradient: 'linear-gradient(135deg, #8b5cf6, #6d28d9)',
    isPopularPill: true,
  },
  {
    id: 'Health',
    icon: '🏥',
    get label() {
      return i18nT('podcasts.categories.health.label', { defaultValue: 'Health & Fitness' });
    },
    get title() {
      return i18nT('podcasts.categories.health.title', { defaultValue: 'Health Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.health.description', {
        defaultValue: 'Longevity, nutrition, physiology, and strength training.',
      });
    },
    gradient: 'linear-gradient(135deg, #14b8a6, #0f766e)',
    isPopularPill: true,
  },
  {
    id: 'Mental Health',
    icon: '🧠',
    get label() {
      return i18nT('podcasts.categories.mentalHealth.label', {
        defaultValue: 'Mental Health & Psychology',
      });
    },
    get title() {
      return i18nT('podcasts.categories.mentalHealth.title', {
        defaultValue: 'Mental Health Podcasts',
      });
    },
    get description() {
      return i18nT('podcasts.categories.mentalHealth.description', {
        defaultValue: 'Therapy, mindfulness, emotional resilience, and human behavior.',
      });
    },
    gradient: 'linear-gradient(135deg, #6366f1, #4338ca)',
  },
  {
    id: 'Sports',
    icon: '⚽',
    get label() {
      return i18nT('podcasts.categories.sports.label', {
        defaultValue: 'Sports & Recreation',
      });
    },
    get title() {
      return i18nT('podcasts.categories.sports.title', { defaultValue: 'Sports Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.sports.description', {
        defaultValue: 'Game recaps, athlete stories, tactics, and sports analytics.',
      });
    },
    gradient: 'linear-gradient(135deg, #22c55e, #15803d)',
  },
  {
    id: 'Film',
    icon: '🎬',
    get label() {
      return i18nT('podcasts.categories.film.label', { defaultValue: 'Film & TV Reviews' });
    },
    get title() {
      return i18nT('podcasts.categories.film.title', { defaultValue: 'Film Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.film.description', {
        defaultValue: 'Cinema critiques, pop culture deep dives, and director interviews.',
      });
    },
    gradient: 'linear-gradient(135deg, #ec4899, #be185d)',
  },
  {
    id: 'Gaming',
    icon: '🎮',
    get label() {
      return i18nT('podcasts.categories.gaming.label', { defaultValue: 'Gaming & Esports' });
    },
    get title() {
      return i18nT('podcasts.categories.gaming.title', { defaultValue: 'Gaming Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.gaming.description', {
        defaultValue: 'Game design, industry analysis, reviews, and competitive gaming.',
      });
    },
    gradient: 'linear-gradient(135deg, #8b5cf6, #4c1d95)',
  },
  {
    id: 'Education',
    icon: '🎓',
    get label() {
      return i18nT('podcasts.categories.education.label', {
        defaultValue: 'Education & Learning',
      });
    },
    get title() {
      return i18nT('podcasts.categories.education.title', {
        defaultValue: 'Education Podcasts',
      });
    },
    get description() {
      return i18nT('podcasts.categories.education.description', {
        defaultValue: 'Curiosity-driven learning, university lectures, and life skills.',
      });
    },
    gradient: 'linear-gradient(135deg, #3b82f6, #1d4ed8)',
  },
  {
    id: 'Fiction',
    icon: '📖',
    get label() {
      return i18nT('podcasts.categories.fiction.label', {
        defaultValue: 'Fiction & Audio Drama',
      });
    },
    get title() {
      return i18nT('podcasts.categories.fiction.title', { defaultValue: 'Fiction Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.fiction.description', {
        defaultValue: 'Immersive audio storytelling, sci-fi sagas, and scripted thrillers.',
      });
    },
    gradient: 'linear-gradient(135deg, #d946ef, #a21caf)',
  },
  {
    id: 'Kids',
    icon: '👨‍👩‍👧',
    get label() {
      return i18nT('podcasts.categories.kids.label', { defaultValue: 'Kids & Family' });
    },
    get title() {
      return i18nT('podcasts.categories.kids.title', { defaultValue: 'Kids Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.kids.description', {
        defaultValue: 'Bedtime stories, family adventures, and educational fun.',
      });
    },
    gradient: 'linear-gradient(135deg, #f59e0b, #b45309)',
  },
  {
    id: 'Philosophy',
    icon: '🧘',
    get label() {
      return i18nT('podcasts.categories.philosophy.label', {
        defaultValue: 'Philosophy & Spirituality',
      });
    },
    get title() {
      return i18nT('podcasts.categories.philosophy.title', {
        defaultValue: 'Philosophy Podcasts',
      });
    },
    get description() {
      return i18nT('podcasts.categories.philosophy.description', {
        defaultValue: 'Stoicism, existential thought, world religions, and ethics.',
      });
    },
    gradient: 'linear-gradient(135deg, #64748b, #334155)',
  },
  {
    id: 'Arts',
    icon: '🎨',
    get label() {
      return i18nT('podcasts.categories.arts.label', { defaultValue: 'Arts & Design' });
    },
    get title() {
      return i18nT('podcasts.categories.arts.title', { defaultValue: 'Arts Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.arts.description', {
        defaultValue: 'Architecture, visual arts, typography, and creative process.',
      });
    },
    gradient: 'linear-gradient(135deg, #fb7185, #e11d48)',
  },
  {
    id: 'Society',
    icon: '🏛️',
    get label() {
      return i18nT('podcasts.categories.society.label', {
        defaultValue: 'Society & Human Stories',
      });
    },
    get title() {
      return i18nT('podcasts.categories.society.title', { defaultValue: 'Society Podcasts' });
    },
    get description() {
      return i18nT('podcasts.categories.society.description', {
        defaultValue: 'Sociology, personal memoirs, human condition, and public policy.',
      });
    },
    gradient: 'linear-gradient(135deg, #0284c7, #0369a1)',
  },
];

export const POPULAR_PILL_CATEGORIES = ALL_PODCAST_CATEGORIES.filter((c) => c.isPopularPill);

/** the category definition for an id (the API's own spelling, any case) */
export function findPodcastCategory(id: string): PodcastCategoryDef | undefined {
  return ALL_PODCAST_CATEGORIES.find((c) => c.id.toLowerCase() === id.toLowerCase());
}
