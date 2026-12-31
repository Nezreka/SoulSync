/**
 * The release notes, in one place (plan 4.7). Two readers:
 *
 *   - What's new in the help sheet (whats-new.tsx): `items`, newest first,
 *     each with Show me when it has a page or an anchor.
 *   - The release modal behind the sidebar's version button
 *     (release-modal.tsx, opened by downloads.js showVersionInfo): the
 *     headline, summary, items as highlights, every feature line, earlier.
 *
 * The vanilla side can read them from window.SoulSyncReleaseNotes, which
 * installReleaseNotes() publishes (and announces with ss:release-notes-ready).
 * rest.ts calls it, with the first thing asked of help.
 *
 * At release time, edit only this file:
 *   1. Replace RELEASES[0] with the new version: its month, headline,
 *      summary and features (the modal), and its items (What's new, one per
 *      shipped thing, from pr.md).
 *   2. Fold the previous release into `earlier` (one line in What's new,
 *      one "Earlier in X.Y.Z" section in the modal). Keep the current
 *      release only, never a growing backlog.
 * A release whose version is above the running build stays hidden until the
 * build catches up, so notes can land before the version bump.
 *
 * No em or en dashes in the copy.
 */

import type { IconName } from './icons';

export interface ReleaseItem {
  title: string;
  desc: string;
  /** the release modal's glyph for it (icons.tsx); a spark when left out */
  icon?: IconName;
  /** a page id (help/page.ts), e.g. 'library', 'video-discover': Show me opens it */
  page?: string;
  /** a data-tour anchor (tours/anchors.ts): Show me spotlights it */
  anchor?: string;
}

export interface Release {
  version: string;
  /** "November 2026" */
  month: string;
  /** one line, sentence case: the What's new header and the modal's title */
  headline: string;
  /** the modal's paragraph under the headline */
  summary: string;
  /** the modal's full list, behind Every change */
  features: string[];
  usage_note?: string;
  /** What's new, one per shipped thing */
  items: ReleaseItem[];
  /** the releases before this one, in a line each place */
  earlier?: {
    /** What's new's last row */
    desc: string;
    /** the modal's last row, "Earlier in 3.6.6" */
    version: string;
    summary: string;
  };
}

export const RELEASES: Release[] = [
  {
    version: '3.8.0',
    month: 'December 2026',
    headline:
      'Skins for Now Playing, a jukebox, films in your language, anime as its own library and a way back for every metadata change',
    summary:
      "Now Playing has 47 looks, and fifteen of them are a whole player. One device can be the jukebox while everybody picks, people without an account join by link, and playlists can be shared and followed. Films and shows start in your language. Anime is a library of its own. Every change to your library's metadata is written down and can be taken back, and a source can't turn a song into its remix anymore. The first start cleans up plays that were counted twice, after a backup. Pages, stats, the guide, Plex updates, song analysis and backups are faster and lighter.",
    features: [
      'Skins for Now Playing: 47 looks in the web player, the same ones the phone and the TV have. A desktop from 1995, a pocket player with a click wheel and a stack of hi-fi are whole players. Make your own and share it with everyone on your server.',
      'Jukebox: one phone, TV or computer plays, everybody else picks the songs from their own and takes turns. The host plays, pauses and skips.',
      "Let someone into your listening party by link, without an account: they hear the party's songs, chat and ask for songs, nothing else, until you turn the link off. The link can ask for a PIN, and guests who may add songs can look through your artists and albums (#3121).",
      'Share a playlist for as long as you like, as a list only or to play from here (#3066). If you allow it, its songs can be downloaded, and another SoulSync copies the ones it lacks into its Import folder (#3121).',
      "Follow a playlist from someone else's SoulSync: a list is refreshed every day and can get what you don't have, one that plays from the other server keeps nothing on yours.",
      'A catalog of shared playlists: tick publish when you share one, and other SoulSync servers find it by name, artist, song, genre or your own tags. It opens on the newest with their covers and shows every song first. Mirror one and it stays up to date here, or copy it and it is yours to change. Needs MetaSync 0.4.0 (#3107, #3110).',
      'The picture you gave a playlist goes along with its link: on its page, in the preview a chat shows, in the catalog and for everybody who follows it.',
      "Social, a page beside Chat on the music, video and games side: friends, the catalog, what you follow, the links you gave out and your profile. The phone and TV apps and the Roku get it with their next versions. A playlist's own window on the Playlists page has Share a link.",
      "Songs you don't own count for MetaSync's charts too: plays from ListenBrainz and Last.fm keep which recording they were. Only IDs and counts leave your server, and only when you're connected (#3113).",
      "DJ mode mixes on the beat: the next song's beats and bars lie on the first one's. Gapless no longer plays the first moment of a song twice, and the sleep timer fades out.",
      'An equalizer that finds your headphones by name, loads a parametric curve or takes up to 32 bands of your own (#3059), with effects beside it: Deep bass, Punch, Air, Width, Room and Balance.',
      "Songs you don't have play from your own Qobuz, Tidal or Deezer login, whole and up to CD quality, before the web is asked, on album and artist pages too (#2994).",
      'The queue can be dragged, cleared and undone, playlists sort by sound and show songs that would fit, and each browser picks its sound quality.',
      'Who made an album: its players, writers, producers and engineers, what its songs sample and who sampled them. Click a name for everything they worked on. Reviews from CritiqueBrainz are there too (#3114).',
      'A star for any album or artist, in your library or not, with a Favorites tab, and artist pages count down to what is announced: one click gets it on release day (#3114).',
      "Your playlists are in the player's sidebar: drag a song, several ticked ones or a whole album onto one.",
      'Tick several songs in any list, keep the queue as a playlist, and see which of your playlists an artist is on.',
      'Your own file for a song: drop it in from the computer you are at and listen before you decide. It fills a missing song or takes the place of the file you have, which waits in the recycle bin.',
      'Playlist folders in the player and on the Playlists page, five new looks for covers made from your own album art, and the other editions of an album on its page (#3114).',
      'Keep a playlist out of the library: what it downloads plays from the playlist alone, in the player and in music apps, and comes into the library when you like or add a song. One that left the playlist is deleted a day later (#3121).',
      'From listeners like you: with ListenBrainz connected, a playlist of what people with your taste played last month and you have not heard, saying who they are.',
      'Explore: cities, record labels, producers and years to wander through, closest to what you play first. Every card opens as a mix that plays, and what is close to you is worked out on your own server (#3120).',
      "A friend's music in your own library: for a linked server, their artists, albums and songs you don't have stand between yours with their name on them, also in search, shuffle and music apps. They play from their server and nothing is copied (#3121).",
      'Friends on other servers: make a profile (the phone and TV apps can too), dress your page in one of six looks with your own accent colour, see it the way they do, swap friend codes, see what they are playing and make a playlist from both of you. Off until you make one. Needs MetaSync 0.5.0 (#3133).',
      'Messages between friends, sealed on your server and opened on theirs: nobody in between can read them, MetaSync neither. Sent, delivered and read, unread numbers in every menu, a safety code to compare, and your history stays on your own server. Needs MetaSync 0.5.0 on both sides.',
      "Report, block, and a few rules: a person, messages you tick or a playlist in the catalog can be reported, somebody you block can't see your page, ask to be friends or write, and the first time you share something you are asked to agree to four short rules. In the player, the apps and on the Roku.",
      'Paste a setlist.fm show or tour and it becomes a playlist. Paste driving directions from Google Maps and get music by artists from the towns on the way, as long as the drive (#3114).',
      'The Endless ring draws a song that never ends as a circle, with every place it can jump to (#3114).',
      'MetaSync starts with one command from our Docker compose file (docker compose --profile metasync up -d), and the dashboard then offers to connect it.',
      'Hear: hold your phone up to a song and your server says what it is, from your own library first. Like it or put it on your wishlist right there, on the lock screen too. Needs the Android app 1.0.29 and MetaSync (#3126).',
      "The manager and the player share one sound: a film in the player stops the manager's music, and going back to SoulSync doesn't.",
      'On an iPhone music goes on with the screen locked, with previous and next on the lock screen, thanks to @edy80 (#3071).',
      'Films and shows start in your language, English until you pick another one, with subtitles when you need them. A track you pick is kept for that film or show on every device.',
      "A film that plays as it is stays that way past three minutes and after a skip, and a 1080p copy isn't passed over for a 720p one over its sound.",
      "An album's MusicBrainz ID is never its artist's: an album added from a MusicBrainz search gave its ID to the artist, and Make it perfect wrote that over the right one. IDs stored that way come off at the next start, and a file that names another artist than the library keeps its own (#3172).",
      'Live TV shows in Server Activity, from the apps, the Roku and the browser, and heavy background work steps aside for it.',
      "A program in the web guide opens its details right under its channel, with Watch now, Record and what's up next. Pick the channel's name to tune in at once (#3190).",
      "An advert that's gone no longer stops its guide channel, and old ones aren't deleted while the guide still plans to show them.",
      'A show joined halfway from the guide has its sound on a Roku from the start. With Dolby sound it could play silent until you picked the track again.',
      'Anime is a library of its own: its own quality, sources, tabs, numbers, permissions and approval. It starts with the settings it used before, thanks to @PapaBearDoes (#3015 to #3024).',
      'A season you picked stays just that season (#3082), a whole show can be grabbed as one pack (#3006), and Grab season takes the pack when you prefer packs (#3005).',
      "Packs: a show you don't have yet gets its episode list (#3010), S2 - 05 is an episode, thanks to @alex00010 (#3096), and another numbering moves the files that are in already (#3036).",
      'Continue Watching has one card a show, a title you left in its credits is finished, and an episode you just finished shows as watched when you are back on its list. Plex and Jellyfin hear where you stopped, so their own apps go on from there.',
      "Plex and Jellyfin side by side: connect the second one without switching to it. Both hear about new and deleted files (#3177), comparing what's watched no longer holds up the rest of SoulSync (#3174), and changing the video server makes no second copies and says what stays behind (#3176), thanks to @PapaBearDoes.",
      'Collections move from Kometa to SoulSync in place, step by step, with their poster, title and order, and each one can be put back (#2966).',
      "Christmas and other holidays have a music channel when you own 12 songs for them, and every holiday film channel has one for kids. An artist's tag no longer makes a song holiday music.",
      'A history of every metadata change: what was there before, who changed it and from which source, with Undo for a song, an album, an artist or a whole run, thanks to @nick2000713 (#3056).',
      "A re-tag can't give a song the title and length of its remix or live take, a source can't give anything another name, and Metadata Check puts right what went wrong before (#3056, #3090).",
      'The Metadata Gap Filler no longer proposes the ID of a live take or another song: it goes by ISRC, singer and length, and closes the wrong findings you have, thanks to @nick2000713 (#3166).',
      'One rule everywhere for whether two recordings are the same length, three seconds, and artist pages are matched by their releases, not by the name.',
      "Downloads: artist and length don't make up for another title, a finished Soulseek download says how it ended (#3058), and files AcoustID couldn't be asked about are held when only verified ones may come in.",
      "An album's files are matched to its songs all at once, so a bonus track or another edition no longer moves the others, and a Soulseek folder of silent fake files is passed over (#3112). A switch takes only folders with every song of the album.",
      'When the release of a Usenet album turns out broken, the next one that fits is taken, up to three, and then the next source in your order. A broken one is passed over from then on (#3192).',
      "An automatic upgrade no longer downloads the same Usenet album again for every song of it, only to find out it's no better (#3175), thanks to @PapaBearDoes.",
      "Lidarr imports are settled song by song and never give up a better copy or your only one, thanks to @savemosca (#3097). SABnzbd's history is cleaned up and a shared release is sent once, thanks to @Randomname653 (#3087, #3089).",
      'A song you own goes on the playlist whatever found it, the right song can be picked from its own row, and a refresh keeps your pick.',
      'Import a hundred playlist files at once, or a zip of them, or drop them into a watched folder that takes them in one by one (#3156). Exports from Exportify, TuneMyMusic and Soundiiz find the exact songs.',
      "When Spotify, Tidal, Qobuz or Deezer doesn't answer, you see your last playlists with the reason instead of an empty page (#3157, #3158).",
      'Not downloaded goes away on a playlist as soon as the song arrives (#3155), and lyric timing is saved beside its own song, thanks to @alex00010 (#3154).',
      'Clean up what older imports left in the import folder: SoulSync shows which songs your library has, and only what you tick goes (#3159).',
      'Delete in Review only ever takes its own file, thanks to @Aarpit688 (#3030), approving a song you have by now asks which copy stays (#3040), and hearting an album puts its songs on the Wishlist right away.',
      'On the import page, waiting files can be taken out, one ticked row is enough to start (#3184), and a song no catalogue has goes in with the tags it has (#3183), thanks to @lozog.',
      "A search that couldn't happen says why, with a link to the source's settings, instead of No results (#3185). A new Discogs token counts right away, thanks to @Naveen-chava (#3186, #3191).",
      "The wishlist's artist panel shows whole song titles (#3189) and opens from the name as well as the picture (#3188), and an m3u export never holds a path Navidrome made up (#3187).",
      'In Quarantine, playing or approving a file is quick with hundreds of them held, and the buttons show that they are working (#3182). Delete all opens its dialog right away and counts in it (#3104), and the attempts at a song hang under it with their covers in line (#3105), thanks to @lozog.',
      'Tags: guests and names with brackets or a dot between them are read right, thanks to @dchaudhari7177 (#3033, #3038, #3041, #3042), right MusicBrainz IDs stay, thanks to @lucifer-135 (#3032), the BPM is the real one, thanks to @zuromu (#3034), and an album from a scan has its year, thanks to @ds1s1s1 (#3099).',
      'Artist pictures come from the source you put first (#3027, #3062), and audiobook folders can carry the language with $lang and $language (#3098). A slash in a title no longer makes folders, thanks to @DaniilPak (#3004).',
      "Charts for the whole world or one style of music (#3044), and a decade's card says how many songs its mix opens with (#3061).",
      "The chat shows everybody's face again, yours too: in the messages, the member list, on their card and in the @ list.",
      'Stats: a play counts once, also when Plex scrobbles it too, 7 days is seven whole days (#3065), and Recently Played has its covers.',
      'Stats: a song by several people counts for each of them, a song heard through two sources is one song, and plays from before you had a song are linked to it later (#3119).',
      "Music apps: starting a song you don't own no longer puts it on the Wishlist (#3115), it goes on after a pause (#3116), one you own with a guest isn't listed twice (#3117), and every artist stays on it (#3118).",
      "Music apps: a search goes on past 50 songs (#3124), an album you don't own shows its year (#3122), and Artist Radio on somebody you don't own plays artists like them too (#3125).",
      "Music apps: a big artist's albums have their songs on the next visit (#3129), and an artist nobody has a picture of isn't searched for on every look (#3130).",
      "Music apps: a song you own is recognised when its title names the guest (#3132) or the artists are joined with & (#3137), and a search no longer waits for each song's album in turn (#3136).",
      "Music apps: albums and songs you don't own have their genres and their guests (#3162), and the log says which album or search was slow (#3161).",
      "Five plugins come with SoulSync, one click each: artist news from music magazines, the soundtrack on a movie's page, lights that follow the movie through Home Assistant or a webhook, a picker for movie night, and album birthdays (#3138).",
      'Plugins: small programs that add rows, pages, menu entries, search results, playlists or a download source. An admin puts one in from GitHub or a zip and says what it may do. It runs apart from your keys and is switched off when it keeps breaking, but only add ones from people you trust. Anybody can switch one off just for themselves, or only in some places (#3138).',
      'The desktop app for Windows, Mac and Linux opens the SoulSync you have, at home and away, or runs a whole one right there without Docker or Python. It plays on beside the clock with a small player and a search, and shows your song on Discord by itself (#3141).',
      'An AI client can look after your library over MCP with an admin key: it says what it would do first, never sees a password, and only deletes a file if you allow it, thanks to @nick2000713 (#3086).',
      "A member's API key manages their own Wishlist and Watchlist (#3064).",
      'Turn a whole side off for everyone, Music included, with one switch at the top of Customize (#3051).',
      'Running out of Spotify artist pages for the day no longer stops everything else, a ban is kept across a restart (#3144), and an album Deezer lists twice over has each song once (#3145), thanks to @rafaelcga.',
      'Navidrome only scans the folders that changed, with an optional least time between scans (#3147), and a scan that takes hours is waited for (#3146), thanks to @rogerr90.',
      'Older music backups can be compressed (#3148), a watched single with a name in another script is no longer downloaded again (#3150), and an AcoustID scan lets other jobs in between (#3152), thanks to @rogerr90.',
      "Save and Test can't clear a stored connection any more when they're pressed before the page has loaded (#3173, #3179), and a Jellyfin without music says so (#3178), thanks to @PapaBearDoes and @iAmR4j35h.",
      'The Artist Map and the Artist Web are one page: your library as islands by genre or by sound, who is missing around them, any genre, and outward from one artist, with search, paths between two artists and previews. It opens in under a second, it took 35.',
      'Spotify signs in again after a new app (#3060), a Last.fm key without Pro keeps scrobbling (#3054), and live updates work behind an HTTPS proxy (#3025).',
      'The library upgrade stays finished and one unreadable file no longer fails it (#2542), the managed preset switches its jobs on, thanks to @adityaanikam (#3035), and Fix all safe counts what it takes (#3085).',
      'A settings export without credentials really has none in it, and the diagnostics file hides your location, account names and sign-in links.',
      'Faster pages: from the second one on a page is 64 KB instead of 410, a genre row opens in 0.1 seconds instead of 2 to 5 on 74,000 releases, Continue Watching takes a fifth of its time, playlists only redraw the row that changed, and Hidden Gems no longer waits half a minute after a restart (#2816). Everything SoulSync asks another server, for film pages, artists and pictures, is answered up to 0.4 seconds sooner, and a TV or phone no longer waits a second or two behind a busy database.',
      'A quick start: the first page is 1.3 MB instead of 4.8, what the Movies & TV side runs on stays away while that side is off, and the player shows your music after 1 second on a slow line instead of 2.7, its home in half the time. The next time you open it, everything stands there at once. No page waits for another server any more. Pages stay quick while the server is busy, most of all on Windows.',
      'Faster stats: the numbers are only made again when something was played, not every half hour, counting your file formats takes a second instead of half a minute, genres and listening heatmaps take half their time, and the artists on your server are counted in a tenth of it (#3102, #3103).',
      "Faster guide and music channels: Top Tracks are found 88 times faster, a show's answer is a third of its size, and a channel is made new before it runs out, so nobody waits (#3091, #3094, #3102).",
      'Faster playing: a song that has to be converted starts in seconds on a busy drive instead of half a minute, two devices on one song check it once, a converted show no longer waits 4 to 13 seconds for its next stretch every three minutes, resume and skip are up to 6 seconds quicker on a network drive, and a stream nobody watches is closed right away (#3084, #3094).',
      'Faster games pages: the library opens in half the time on 74,000 titles, and the dashboard, recent imports and IGDB search no longer look up every game one by one (#3109).',
      'Smoother games: an emulated game keeps its speed whatever the server is busy with, a quick tap always counts, and a stream eases off when the network slows down and comes back after. Playing together, one slow guest no longer holds up the others (#3127, #3128, #3143, #3164).',
      'Faster library updates: a Plex update with nothing new read 6,997 songs again and wrote 600 MB, now it reads and writes nothing, thanks to @DCFrost (#3009, #3014). Rescans open each file once, and folder watching waits for a busy server (#3057, #3063).',
      'Faster matching: 2,500 Soulseek results are scored in 1.1 seconds instead of 2.1. That part, like waveforms, tempo, key and skip markers, runs natively in Docker and is optional everywhere else (#3057, #3063, #3072).',
      "Faster song analysis: what's next is found in half a second instead of 5 on 350,000 songs, a waveform in half the time with a ninth of the memory, and the first song after an update takes 4 seconds, not 49 (#2936, #3057, #3103).",
      'Faster skip markers, thumbnails and subtitles: shared intros 5 times, credits 7 times, subtitles 4 times, and the video workers find what is next in a tenth of the time (#3072).',
      'A spare computer can do the heavy work with Processync: song analysis, loudness, intros and credits, preview thumbnails and Hear fingerprints. It goes on while somebody streams. Pair it under Settings, Devices, Workers (#3093, #3108).',
      'Less memory: thirteen checks held 6 GB for days on 312,000 songs and read a few thousand at a time now, the Plex poll no longer takes 2 GB every half hour, and song analysis holds 135 MB between songs instead of up to 440 (#2936).',
      'Less memory: a recap search takes half, the guide keeps eight days a channel, Discover is held to 32 MB, and lists that grew until a restart are let go, thanks to @Randomname653 (#3072, #3076 to #3080, #3094).',
      'Quieter background work: backups run in the background with their progress, and backups, scans and Discover make room for whoever is playing something (#3091, #3094, #3102).',
      'The manager rests while the player is open: its animations, its clocks and the messages about workers and tools nobody can see stop, and its numbers are right again as soon as you are back.',
      'The Android app 1.0.33: Social with messages, reports and your own page, a new Hear page that works on the lock screen too, a new phone player with skins that move, Sonos and DLNA speakers, your whole library in Android Auto, and a PC in up to 4K with HDR on the TV.',
      'The Roku channel 0.3.31: Social with messages, reports and your own page, music by genre and folder, home in 4 seconds, films in your language, HEVC films as they are, volume up to 150 %, 32 skins, and new pages for books and podcasts.',
      'Processync 0.3.2 keeps the computer awake while there is work, and gives films, music and fingerprints a fair turn each.',
      'All of Settings and more pages in Russian, thanks to @fenihx (#3008, #3013, #3070, #3081, #3088, #3092, #3095, #3135, #3153, #3160, #3163, #3168, #3169, #3171), and big libraries keep moving, thanks to @rogerr90 and @DCFrost (#3009, #3011, #3012, #3014).',
    ],
    items: [
      {
        title: 'Skins for Now Playing',
        icon: 'star',
        desc: '47 looks, and fifteen of them are a whole player: a desktop from 1995, a pocket player with a wheel, a stack of hi-fi.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Jukebox and guests',
        icon: 'user',
        desc: 'One device plays, everybody else picks. A link lets people in without an account.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Playlists you can share',
        icon: 'external',
        desc: "A link that lasts as long as you like, as a list or to play from here. And follow one from someone else's SoulSync.",
        page: 'sync',
      },
      {
        title: 'Know your albums',
        icon: 'star',
        desc: 'Who made them, what they sample, reviews, other editions, and a star for the ones you love.',
        anchor: 'shell.open-player',
      },
      {
        title: 'Mixed on the beat',
        icon: 'wave',
        desc: "DJ mode lays the next song's beats on this one's. Find your headphones by name in the equalizer (#3059).",
        anchor: 'shell.open-player',
      },
      {
        title: "Songs you don't have",
        icon: 'music',
        desc: 'They play whole from your own Qobuz, Tidal or Deezer login, on album and artist pages too (#2994).',
        page: 'library',
      },
      {
        title: 'Films in your language',
        icon: 'film',
        desc: 'English until you pick another one, with subtitles when you need them. A track you pick is kept on every device.',
        page: 'video-library',
      },
      {
        title: 'Anime',
        icon: 'folder',
        desc: 'A library of its own once an anime folder is set, with its own quality, tabs and permissions (#3015 to #3024).',
        page: 'video-library',
      },
      {
        title: 'Just that season',
        icon: 'calendar',
        desc: "A season you picked doesn't bring the next ones by itself (#3082), and a whole show can come as one pack (#3006).",
        page: 'video-search',
      },
      {
        title: 'Move from Kometa',
        icon: 'grid',
        desc: 'Your collections change over in place, with their poster and order, and each one can be undone (#2966).',
        page: 'video-tools',
      },
      {
        title: 'A way back',
        icon: 'back',
        desc: 'Every change to a title, year or ID is in the history of its song, album or artist, with Undo (#3056).',
        page: 'library',
      },
      {
        title: 'The right recording',
        icon: 'shield',
        desc: "A source can't turn a song into its remix, and artist and length don't make up for another title (#3090).",
        page: 'tools',
      },
      {
        title: 'Plays count once',
        icon: 'chart',
        desc: 'What Plex and SoulSync both scrobbled is one play, and 7 days is seven whole days (#3065). Jellyfin with its Playback Reporting plugin brings your old plays.',
        page: 'stats',
      },
      {
        title: 'Sides off for everyone',
        icon: 'gear',
        desc: 'Music, movies, games, audiobooks or podcasts: one switch each at the top of Customize (#3051).',
        page: 'settings',
      },
      {
        title: 'On your computer',
        icon: 'music',
        desc: 'A desktop app for Windows, Mac and Linux. It opens your server or runs one right there, no Docker needed (#3141).',
      },
      {
        title: 'Plugins',
        icon: 'gear',
        desc: 'Artist news, lights that follow the movie, a picker for movie night: five are ready to add, and anybody can write more. You say what each one may do (#3138).',
        page: 'settings',
      },
      {
        title: 'Lighter and faster',
        icon: 'pulse',
        desc: 'Genre rows open in 0.1 seconds instead of 2 to 5, a Plex update with nothing new reads no song again, and checks no longer fill the memory (#2936, #3167). The release calendar is there after one request instead of a hundred (#3120).',
        page: 'dashboard',
      },
      {
        title: 'Fixes',
        icon: 'wrench',
        desc: 'Spotify signs in again (#3060), films and shared links that need converting play on an iPhone, a power cut can no longer mix an old album with its upgrade (#3142), a restart no longer loses the rest of a running download (#3140), and a lot more. Thanks to everyone who sent a pull request or a report (#3004 to #3142).',
        page: 'tools',
      },
    ],
    earlier: {
      desc: '3.7.5 brought share links, friend servers, listening together, one radio everywhere, your PC and PS5 on any screen, and one answer for which album a song belongs to.',
      version: '3.7.5',
      summary:
        'A film or an album could be shared with someone who has no account, two servers could be linked, and everyone could listen to the same moment together. Radio, mixes and suggestions learned how your library sounds, playlists on Jellyfin changed the way you asked, a song from any source landed on the album it belongs to, and the server needed far less memory.',
    },
  },
];

// ── versions ────────────────────────────────────────────────────────────

/** "3.6.7" vs "3.6.10" vs "3.6.7+abc": negative when a is older. Missing parts are 0. */
export function compareVersions(
  a: string | null | undefined,
  b: string | null | undefined,
): number {
  const parse = (s: string | null | undefined) =>
    String(s || '0')
      .replace(/^v/i, '')
      .split('+')[0]
      .split('.')
      .map((n) => parseInt(n, 10) || 0);
  const pa = parse(a);
  const pb = parse(b);
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const diff = (pa[i] || 0) - (pb[i] || 0);
    if (diff !== 0) return diff;
  }
  return 0;
}

/** newest first, without any release still above the running build */
export function releasedNotes(build?: string | null): Release[] {
  const sorted = [...RELEASES].sort((a, b) => compareVersions(b.version, a.version));
  if (!build) return sorted;
  return sorted.filter((r) => compareVersions(r.version, build) <= 0);
}

/** the release the running build should talk about; null only with an empty file */
export function currentRelease(build?: string | null): Release | null {
  return releasedNotes(build)[0] ?? RELEASES[0] ?? null;
}

/** the version the sidebar's button shows, "v3.6.7" → "3.6.7" */
export function buildVersionFromPage(): string | null {
  if (typeof document === 'undefined') return null;
  const text = document.querySelector('.version-button')?.textContent?.trim() ?? '';
  return /^v?\d/.test(text) ? text.replace(/^v/i, '') : null;
}

// ── the window bridge ───────────────────────────────────────────────────

export const RELEASE_NOTES_READY = 'ss:release-notes-ready';

export interface ReleaseNotesBridge {
  releases: Release[];
  /** the newest release at or below the build (the button's version when omitted) */
  latestVersion: (build?: string | null) => string | null;
}

declare global {
  interface Window {
    SoulSyncReleaseNotes?: ReleaseNotesBridge;
  }
}

export function installReleaseNotes(): void {
  if (typeof window === 'undefined') return;
  const build = (b?: string | null) => b ?? buildVersionFromPage();
  window.SoulSyncReleaseNotes = {
    releases: RELEASES,
    latestVersion: (b) => currentRelease(build(b))?.version ?? null,
  };
  window.dispatchEvent(new CustomEvent(RELEASE_NOTES_READY));
}
