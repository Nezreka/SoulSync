# The player

<a id="player--radio"></a>

SoulSync has its own watch-and-listen app, like a Plex or Jellyfin client, playing straight from your SoulSync server. Open it with **Open the player** at the top of the sidebar, or go to `/player`. It runs in any browser, and the **[SoulSync Player app](https://github.com/Nezreka/soulsync-mobile-app/releases/latest)** brings the same pages to Android phones, tablets and Android TV (Android 8.0 or newer, server on 3.7.0 or newer).

Every page is there: **Home, Movies, TV, Music, YouTube, Audiobooks, Podcasts, Home videos and the Guide**, plus Watchlist, Watching now, a release calendar, Downloads, and pages for people, studios, networks, collections and keywords.

- **Watchlist sync**: keep your watchlist in step with your own Plex watchlist or your Jellyfin or Emby favorites (Settings > Watchlist sync). Each person links their own account; titles match by TMDB id; bring in, send out or both ways; the first sync shows what would change first. Titles you don't own can sit on your watchlist too, and saving one never downloads or requests it.

## Setup & libraries

- **First-run setup**: the first time, an admin names the server, sorts folders into libraries, and sets the sidebar order and what is hidden for everyone. Members see a "being set up" screen until then. It can be run again from the player's settings.
- **Libraries**: a library is a named group of folders. You start with Movies and TV Shows, and can move a drive into a new one (4K, Kids, Anime), rename it and give it its own page in the sidebar.
- **Hidden means hidden**: a library hidden from a profile is gone from its search, rows, the guide and direct links. Rating limits and hidden explicit music apply everywhere too.
- **Your sidebar**: each profile orders and hides the sidebar's places. The server's order is the default.
- **Background work that steps aside**: intros, loudness, song analysis and preview thumbnails are worked out in the background. Instead of stopping whenever anyone plays anything (or never stopping, like Plex), SoulSync watches the machine: a conversion on the CPU or a player that starts buffering pauses the heavy work on the spot, mid-file, and it carries on once there's room again. A song playing or a direct play doesn't stop it. A game streaming from the server does (game mode): the emulator needs its core and the graphics card, so heavy work and loudness wait until the game ends, in every mode but always, and a game that runs slow keeps them off a while longer. Choose Smart, when nobody is playing, nights only or always in setup's **Extras** step, and watch it live at the top of the web UI's notification pane. Song analysis runs in its own process: if a song crashes it, hangs or eats more than 2 GB (`background_work.analysis_memory_mb`), only that song fails and the server keeps going. It takes about 500 MB and waits when that much isn't free (in a container: under the container's own limit).

## Home & rows you arrange

- **One row layout per profile** for Home, Movies, TV, Music and YouTube: reorder, hide, pick a style, for this screen or all of them. Arrange a page in a browser and the app follows.
- **Extra rows** that stay off until you want them: new releases, top 10, by decade, studios, quick watches, most played and more. A library's page has its own layout.
- **A home that knows your libraries**: "Recently added in" and "Continue in" rows for any library, a film you have in two libraries shown once with a 4K chip, and **On this day** for home videos filmed on today's date.
- **Card previews**: rest on a movie or show (mouse or remote) and the card opens with its backdrop, year, length, rating and overview. A right-click menu on every card.
- **Home previews on the TV**: rest on a title on the Android TV or Roku home and a muted clip plays in the art: the 30 seconds before where you stopped, the end of the last episode marked **Previously**, or the trailer. Play carries on from the moment shown. Never a random scene from something you haven't seen. Clips play the file as it is; only a Continue Watching title the TV can't play as it is (a 4K AV1 YouTube download) gets a short 720p conversion, and not while a game streams or the converter is busy. Wi-Fi only by default, off in Player settings.
- **Pictures made for each card**: Continue Watching shows the episode's own still, a movie its backdrop, live TV the episode on now, and a poster that's the only picture shows whole over a blur of itself instead of cropped.
- **Soul City screensaver**: leave the player or a TV app idle and it drives through Soul City, a six district town with traffic, a harbour, a steam railway, lit windows, your local daylight and weather, real moon phases and Continue Watching on its billboards. Snow and autumn leaves follow the season, and holidays (the Fourth of July, Halloween, Thanksgiving, Christmas) get two weeks of their own. **Toybox '98** is a pick away: a toy-high ride along the shelves of a handmade bedroom, with a marble run, a puppet duet and a tiny arcade. The TV apps draw Soul City natively from an art pack the server hands them.
- **People pages**: an actor's or director's page has up next for you (their titles you haven't finished), every photo and the scenes they're in in a full screen viewer, the filmography by department with sorts and filters, who they work with most, career at a glance, links out (IMDb, Wikipedia, socials), and Follow for their new work.

## Watching

- **Plays anything**: files a browser can't play are converted on the fly by the server, with seeking. Safari, iPhones and iPads get theirs in pieces (HLS), the only way they play it. Free hardware conversion (NVIDIA, Intel Quick Sync, VA-API for Intel and AMD, Apple, AMD AMF, Raspberry Pi): decoded, scaled and encoded on the GPU, and a GPU that fails hands the stream to the CPU before you notice (a file the card can't decode, like AV1 on a GTX 1080, decodes on the CPU and still encodes on the card, so 4K stays 4K). Only what has to change is converted, and a picked quality caps copied video too.
- **Chapters and skip intro**: a file's own chapter marks show in the chapter menu, and a chapter named intro, recap or credits gets a skip button. Nothing is guessed.
- **Chapter pictures**: every movie and episode with chapters gets a picture per chapter, made in the background while nobody's watching. Never a black frame or a fade: a few moments are tried and the sharpest well-lit one wins. They show in the player's chapter strip, over the seek bar as you scrub, and in a Chapters row on the detail page that plays from any chapter. Kept in the image cache, never beside your files; switch it off per library.
- **Skip intro, recap and credits**: SoulSync finds intros by matching a season's episodes (one new episode works, it uses the season before), credits by the end song and the picture (movies too, with a hint when a scene follows them), and recaps if you want. It also reads Plex's and Jellyfin's markers, Kodi `.edl` files and chapter names, and can save its own as `.edl` beside each video. Each profile picks ask, skip automatically or never for each, and the next episode can count down from the credits. Admins can adjust or remove any marker from the title's page.
- **Auto quality**: the default. Each screen says what it plays and how fast its connection to the server is, and the server picks the copy that plays as it is (another library's 1080p copy before converting the 4K one), or else the least converting. A copy with a better picture wins when only its sound has to be converted, which costs next to nothing, and a copy without your language steps back for one that has it. Keeps stalling, and it steps down a rung at the same spot, converting the file already playing rather than switching to another copy (which could sit on a sleeping drive). Converting a 4K file asks first: convert, play the original, or get a smaller copy, once per movie (a step-down never asks again); admins can set it to always convert or never, and never also covers a 1080p or 720p picked by hand.
- **Preview thumbnails**: a picture every 10 seconds above the seek bar. Made in the background for new videos by default (or new and played, or everything) per library, skipping only B-frames, so a two-hour film takes under a minute and a few MB. They go beside the video in Jellyfin's layout (so each reads the other's) and move with it on a rename, or into SoulSync's folder when a drive is short of room or you'd rather leave your media folders alone. A video Jellyfin already made thumbnails for is left as it is, never redone or overwritten.
- **Find subtitles while you watch** from SoulSync's own subtitle providers, best match first. The one you pick is saved beside the video and switched on at once.
- **AI subtitles, made on your server**: when no provider has a language, SoulSync listens to the audio itself (Whisper, from tiny to large-v3-turbo, on the CPU or an NVIDIA card) and writes proper subtitles: two lines at most, timed to the words, with made-up lines ("thanks for watching", repeats, music) thrown out. Ask for them in the player or on a title, or let it fill gaps on its own after a day of waiting. They're named `Movie.ai.en.srt` so Plex, Jellyfin, Emby and Kodi still read the language, and the first real subtitle that turns up replaces them. Nothing leaves your server.
- **Your language, on every screen**: a film or show starts in the language you pick (Settings, You, Languages; English until you say otherwise, or the one this server downloads its films in), even when the file opens with another one, and skips past commentary tracks. Subtitles come on by themselves when it's spoken in a language that isn't yours, always, or never. Switch a track while you watch and that show remembers it, episode after episode, on the web, phone, TV and Roku.
- **Subtitle timing you set once**: nudge a subtitle earlier or later and it's saved for that subtitle file and your profile, in the browser and the app.
- **The end of a video**: the next episode counts down, what you were in the middle of sits beside it, and a long unattended run asks "are you still watching?". A YouTube video plays on into its channel's next one the same way: after an older upload comes the next newer one, after the newest comes the newest you haven't seen, and finished ones are skipped. Autoplay next off, the card waits for a press. Same on the web, phone and TV.
- **Casting**: Chromecast plays anything, with files the TV can't decode converted on the way.
- **Resume or start over**: a title you're partway through shows **Resume 42:10** and **Start over**, a resume shows "Resumed at 42:10 · Start over" for a few seconds, the player has a Start over button and every card's menu has **Play from beginning**. Start over keeps your old place until you get back to it or watch two minutes, so a quick look doesn't wipe Continue Watching. Turn on **Ask to resume or start over** (Settings, You, Playback) to be asked every time.
- **Info and stats**: an info sheet on every item says what it is and what file it is. **Stats for nerds** shows the stream live: the file, direct play or converted (and why), the tracks in use, dropped frames and buffer.
- **Detail pages** with trailers, title logos, cast, extras (trailers, featurettes and deleted scenes beside a title play in place), and albums that name the songs you don't have yet.
- **Ask for what you don't have**: a profile that may download gets it at once, one that asks files a request, under the server's quotas and rules. **Report issue** works on anything.
- **A seek bar that shows it's playing**: the part of a video you've watched ripples while it plays and lies flat when you pause, hover or drag, so the exact spot reads. Still for anyone who asks their system for less motion. Same on the web and TV.
- **Comments and moments**: leave a comment on a title for others on the server, and mark a moment on the seek bar that others can jump to.

## Music, audiobooks & podcasts

- **A music hub** with artists, albums, playlists, your mixes and artist mixes, a full now-playing view with word-by-word karaoke lyrics (multi-source fallback across LRCLIB, Paxsenix, LyricsPlus, BetterLyrics, lrc.red, NetEase and Musixmatch with local Whisper as last resort, duet alignment, background vocals, bilingual translations, optional OpenAI-compatible / Ollama AI translation, romanisation, and a live timing-offset editor that saves to the file and `.lrc`), a queue, and visuals that move to the song.
- **Paste any link, anywhere**: paste a Spotify, Apple Music, Tidal, Qobuz, Deezer, YouTube, SoundCloud, Bandcamp, MusicBrainz, Discogs or song.link URL into the player search bar, the manager search box, or `POST /api/v1/links/resolve`. SoulSync resolves tracks, albums and playlists across catalogs with clear multi-catalog fallback, checks whether it's already in your library, and offers one-click Play now, Add to wishlist, or Download now.
- **The music keeps going**: when your queue is about to run out, songs like the last few you heard are added (a switch in the player's settings). A song you add yourself plays before those.
- **Songs you don't have play too**: an album, playlist or mix plays its missing songs from your own Qobuz, Tidal or Deezer login or the web, in full when title, artist and length fit, else a 30 second clip, with **Get it** beside them. An artist's page lists the releases you don't have, and those play too. Nothing is downloaded, and a switch turns it off.
- **People here**: what someone else on the server plays, as playlists, when they turned that on.
- **Song radio and sonic adventures**: **Start radio** on any song (its menu, or the spark on now playing) plays the songs that sound like it, by artists like its own, weighed by what you play, and never ends. It's the same radio in the sidebar player, stations and music apps. From the song playing, it keeps playing and the radio replaces what was queued after it. **Sonic adventure** picks a song to end on and plays the way there: the songs between sound like the path from one to the other. Same on the web, phone and TV.
- **Volume levelling** from the ReplayGain SoulSync already measures: Off, Track, Album or Smart (album levels while an album plays in order, song levels on shuffle and playlists), a target loudness, a pre-amp and clipping prevention from each song's peak. Songs without ReplayGain are measured in the background, the moment they're played first (a Settings switch turns that off). Set per profile in Settings, You, Music; Subsonic apps get the same gains.
- **Quality chip, 10-band EQ and Play-on**: Now Playing shows the format, bit depth, sample rate, path (Direct or Converted) and ReplayGain gain in a tappable chip that opens Stats for Nerds; includes a live equalizer with per-device profiles (Headphones, Speakers, Car, Studio): ten sliders and bundled AutoEQ presets, or a parametric curve of up to 32 bands: search thousands of headphones measured by AutoEq by name, load an AutoEq, PEQdB, squig.link or Equalizer APO file, or drag the bands yourself, all kept with your profile; effect dials beside it (deep bass, punch, air, width, room and balance) that never clip; a one-tap Devices menu to hand playback to another paired screen; an optional slow moving background (off by default, respects reduced motion); share links on albums and playlists; and "Featured on your playlists" and "You might also like" rails under every album.
- **Every song plays in the browser**: ALAC, AIFF, WMA, APE, WavPack, DSD and anything else Chrome or Firefox won't play is converted once on your server and kept, then plays and seeks like any file. Lossless stays lossless (FLAC at the same sample rate and bit depth), only what a browser can't play is touched (an AAC .m4a, MP3, FLAC, Opus or WAV never is), and the next songs in the queue are got ready ahead so gapless and crossfade still work. The cache sits beside the databases, never in your music folders, and keeps under a size you pick (5 GB to start), songs played longest ago going first. Chromecast gets the same copy. Safari and iPhones get FLAC in an MP4 (the same audio, not encoded), so skipping lands where you tapped.
- **Music quality per browser**: the original file, or a 320, 256 or 128 kbps copy your server makes for a slow or metered connection, with its own choice for mobile data. Now Playing shows what you hear and what it was made from (`AAC 256k · from FLAC 24/96`).
- **Every song analysed**: tempo, key, a waveform and where each song really starts and ends, worked out in the background for the whole library (new songs first, then what people here play, and a song you play jumps the queue). A BPM or key tag already in the file wins (on a test of 400 songs the tags agreed with the providers 98% of the time, the analysis 67%, or 87% allowing half and double tempo); the analysis fills the rest. A confident answer can be written into files missing the tag: new files only by default, never a hand-tagged one.
- **AutoMix and Flow**: sample-accurate gapless playback for albums (consecutive album tracks and continuous live or concept albums never fade over each other), **Smart Fades** that trim dead silence and long quiet outros using each song's analysed cue points, and a **DJ mode** that really mixes: your server lays the next song's beats and bars on this one's (up to 6% of tempo, half and double time too, the pitch stays), lets the bass change hands halfway, and eases back to the new song's own tempo. 16 beats when the keys go together, 8 when they don't, and songs with no steady beat just fade. The seek bar shows the waveform with a subtle pin where the next track mixes in, and **Flow order** in Up Next reorders mixes and radio by sound, key and tempo while keeping the playing song put. A playlist sorts **By sound** the same way, and **Keep this order** saves it.
- **A queue you can change**: drag songs in the player's bar or in full screen (or move them with the keyboard), take one out, or clear everything that's next, each with an undo. One you like is kept as a playlist with a click.
- **Several songs at once**: tick songs in any list, then play them, queue them or put them on a playlist.
- **Playlists in the sidebar**: drag a song, the ticked ones or a whole album onto one to add it, with an undo.
- **Songs that would fit**: under every playlist of yours, with why each one fits. Hear one or add it with a click.
- **A sleep timer that fades**: the last half minute gets quieter and quieter instead of stopping mid-song.
- **Level video loudness**: very quiet films and very loud videos brought to one level, measured in the background (nothing is written into the files).
- **Audiobooks and podcasts** with chapters, resume and progress kept across every screen.
- **YouTube**: a video you downloaded plays in the player with resume and queue; one you haven't plays in YouTube's own embed. Channels work like shows: each video shows where you got to or a watched check, the menu marks it watched or unwatched, a channel marks all its videos at once (it asks first), says how many are left on its card, and its page can show just the unwatched ones.
- **Mark watched or unwatched at every level**: a film, an episode, a season, a whole show, a YouTube video or channel, an audiobook, a podcast episode or a whole podcast, a home video, from its More menu on the web, phone, TV and Roku. Either way it starts from the beginning next time, and Continue Watching lets it go (the media server's resume point too).
- **Endless song**: one more stop on the repeat button. The song never ends: it jumps between moments of itself that sound alike, on the beat, where you can't hear it.
- **Watch an endless song**: the **Endless ring** draws the song as a circle, with an arc for every place it can jump to. It lights up as it plays, you see the next jump coming, and a tap on the ring goes there. Pick it with the other visuals while Endless song is on.
- **Who made it**: an album's page names its performers, writers, producers and engineers from MusicBrainz, what its songs sample and who sampled them. Click a name to see everything they worked on, your own songs and albums first.
- **What people wrote**: reviews of an album or artist from CritiqueBrainz on their pages, with a link to write your own.
- **Explore**: cities, record labels, producers, years and the artists around one you play, closest to your taste first. Every card opens as a mix. What's close is worked out on your own server.
- **Favorites**: a star on any album or artist, in your library or not, and a **Favorites** tab on the Music page. It's the same star your music apps set, and it's yours alone.
- **Coming soon**: an artist's page counts down to releases that are announced but not out, and one click has SoulSync get them on release day. The release calendar can do that for them too.
- **Other editions** of an album are a pick on its page: the standard one, the deluxe, the anniversary reissue, each saying whether you have it.
- **Your other browsers**: music playing in another tab or on another computer of yours shows in the player. Pause it, skip, seek, turn it down and see its queue from here, or move it here at the same moment.
- **Radio from anything**: a song, an album, an artist or a playlist starts one, in both players.
- **Shuffle everything**: the whole library, or whatever you filtered it to, each song once before any repeats.
- **Play when it's ready**: a song or album on its way plays the moment it's in, or goes in the queue when something is on.
- **Pick your output**: headphones or speakers per browser, remembered, back to the default when they're unplugged.
- **Volume from 0 to 150%** in the web player, on a TV, a phone and a Roku, where video and music each keep their own. On a TV Dolby and DTS reach your receiver untouched at 100%, and only the sound is converted at any other volume.
- **Plays count**: a song played in the player is a play in your stats, mixes and scrobbles.
- **MilkDrop**: the Winamp visuals, 470 presets, next to SoulSync's own in the web player and the sidebar player. It moves on by itself on the beat (or with each song, or never), **H** is the next one, and you can keep to your favourites. Nothing of it is downloaded until you pick it.
- **Skins for Now Playing**: 47 looks in the web player, from a turntable, a cassette and a tape machine to level meters, a radio dial, a snow globe or just the cover. Five of them are a whole 1995 desktop, with menus, a pixelated cover and a monitor that plays a maze, pipes or lamps to the music. Five more are a pocket player with a click wheel: your whole library, the volume and the song are under one thumb, and there's a game of bricks. The last five are a stack of hi-fi: a disc deck, an equalizer and an amplifier, where every slider and knob does something to the sound. They're real controls: put the needle somewhere else, wind the tape, turn the dial. Change the colours, letters and background of any of them, save it as a file, or share it with everyone on your server.
- **The manager's sidebar player** is still there for music while you work, and the two share the sound: music goes on when you switch between the manager and the player, and starting something on one side stops the other. It has a Now Playing view with album-colour glow, synced lyrics, visualizers, crossfade, a sleep timer and OS media controls; a reorderable queue that can **auto-download** tracks you don't own yet, volume levelling from each song's measured loudness; and **Radio mode**, **Artist Radio** and **Library Radio** (an endless shuffle of your own collection).

## Live guide

- **Channels from your own library** that run on the server's clock, so every device shows the same thing airing. Tune in at the minute it's on, then channel up and down like a TV (page up / down, a remote's channel keys, or type a channel number).
- **Make channels**: hand-pick exactly what's on it (shows, only some seasons if you like, films and YouTube channels in any mix) and how often each airs, or add everything matching genres, decades, studios, networks, people, a film series, a lowest score, only what's new or kids only, with a keep-off list. Say how it airs: everything taking turns, shuffled or in order, episodes back to back, films only in the evening. A live preview shows the next hours as the guide will air them, and starters (Saturday morning cartoons, movie night, comfort TV, one show start to finish) get you going. Admins make them for everyone, anyone can make their own, and each profile arranges its own lineup.
- **Seasonal channels** come on by themselves around each holiday and go again after it: every Christmas movie you own, every Christmas episode of every show, Hallmark Christmas, Christmas romance, cartoons and classics, a version for kids of each movie channel (PG and under), a channel of nothing but Christmas music, and the same for Halloween, Thanksgiving, Hanukkah, New Year's, Valentine's Day, St. Patrick's Day, Easter and the Fourth of July. An admin can keep them on all year or turn them off.
- **Premieres** are decided by the server, YouTube can be a channel source, and **retro commercial breaks** are an opt-in.
- **Built on the server**: one schedule per profile, cached and the same on every screen to the minute, so a TV with hundreds of channels never builds it itself.
- **Reads like a TV guide**: station logos, Live, New and Premiere marks, category colours, a program preview, group filters with per-profile group access, a channel number column and a column you can resize. Live TV from an HDHomeRun or M3U source plays on the guide's own timeline, with a pick of which sources show and stream stats.
- **Favorite channels**: star a channel and Home gets a **Favorite channels** row under *On Live TV right now*, with what's on each favorite now, on every screen of the profile.
- **Reminders** ring on whichever screen you have open, set on the TV and heard on the phone. Faces on a channel show who else is watching, and you can join them where they are.

## Watch parties & watching now

- **Watching now** shows everyone sharing what they watch on this server, and "watching the same thing" starts a party in one click.
- **Watch parties**: a waiting room with seats, ready checks and lobby music from your library, a synced countdown, live chat and reactions on screen, a break button, scheduled premieres, and everyone steers.
- **Listen together**: the same for music. Everyone hears the same song at the same moment, each on their own device, from one queue. The host says who may add songs and who only suggests them. The host can also make a link (or show its code) that lets anyone in by name, in a browser and with no account: they hear the party's songs, chat and suggest, nothing else, and the link ends with the party. Or make it a **jukebox**: only one device plays, everyone else picks songs on their own phone, and they take turns.

## Reactions & send to

- **React while you watch**: 18 animated reactions (Noto Animated Emoji). Yours bursts up the screen; other people's float up the edge at the moment they made them, and the busy moments are a ridge over the seek bar you can jump to. Everyone's, only yours, or off, per profile.
- **Send to**: send anyone on the server a film, an episode, a song or an album, or one moment in it ("the bank scene, 1:02:05"), with a note and a reaction. It lands in their notifications and on their Home under **Sent to you**, opens straight at the moment, and they can answer with a reaction. You hear when they've watched it, unless they turn that off.
- **Comments** take reactions and replies. A kid's profile sends no free text and never gets something it can't watch; the guest takes no part.
- **Ratings and reviews**: half stars on films, shows, seasons, episodes, albums, songs, audiobooks and podcasts, set with **Rate** beside Watchlist on the title page, **Rate…** in any song's or album's menu, or right in the player: "How was it?" with small stars when a movie's or episode's credits start (or when it ends), beside up next without holding it, and a small "rate it?" card when anything else finishes (turn both off in Settings). Songs and albums share their stars with your music apps. Title pages show **On your server** beside the outside scores and a **Reviews** section: newest, most helpful or friends first, spoilers blurred until tapped, private or shared, with reactions, replies and a Helpful tap. **Your ratings** lists everything you rated, Movies and TV sort by **My rating** or **Server rating**, and Home has a quiet **Reviewed on your server** row. Your high ratings count toward your music mixes. Kids rate with stars only unless the admin allows words; admins can take any review down.
- **Skip intro, recap and credits** in the app and the web player, from the server's markers: a button, skipped on its own with a way back, or never.

## One-time share links

Give someone with no account one film, show, season, episode, album or song. Open the ⋯ menu on it (or **One-time link** on an album's page), pick **Share a one-time link** and send what it makes.

- **It opens once.** The page shows what was shared and a Play button. Whoever presses Play first has it, and nobody else can open it. Looking at the page, or a chat app making a preview of it, doesn't use it up.
- **24 hours to open it, then 24 hours to watch.** As often as they like, for as long as that browser tab stays open. A refresh is fine; closing the tab ends it.
- **It's the same web player with only that in it**, in order: an album's songs, a season's episodes, or a whole show season by season. There is no sidebar, search, library or manager behind it, and the server refuses everything else for that link.
- **It follows the person who made it.** Libraries hidden from them, their age limit and their right to share all count, at the moment it plays. The quality limit for watching away from home counts too. Nothing they play is recorded.
- **An admin decides who can make them**: turn on **Share links** in a person's permissions. Admins always can.
- **Player Settings > Shared links** lists yours, says when one was opened and what's playing, and **End** stops it (admins see everyone's).
- For someone outside your home the server needs an address that works from outside ([remote access](remote-streaming.md#remote-streaming)). The share window says so when it doesn't have one, and warns you when the server doesn't ask anyone to sign in.

### Let them download it

Making a link to a song, an album or a **Play from here** playlist, tick **Let them download the files**. The page then has a Download button on every song and one for all of it as a ZIP: the files as they are, nothing converted. It's off unless you tick it, it needs **Downloads from share links** in your permissions, and **Player Settings > Shared links** switches it off again. What somebody saved stays with them.

Someone with a SoulSync of their own can copy it straight into their library: **Music > Playlists > Shared > Add by link**, paste, **Copy its files here**. The songs land in their Import folder, whole albums at a time, without the ones they have.

Friends' copies and these downloads share one speed limit and the same few places, so a big ZIP doesn't take your whole connection.

### A playlist, for as long as you like

**Share a link** on one of your playlists makes a link that keeps working until you end it. It's in the player, and on the playlist's own window in the manager (**Playlists**). The picture you gave the playlist goes with it. Pick what it gives:

- **List only**: the songs, artists and albums, and nothing plays.
- **Play from here**: they play it from your server. Everyone who opens it gets 24 hours, and can open it again after that.

It shows the playlist as it is now, so a song you add today is there today. In **Player Settings > Shared links**, **New link** swaps the address for a new one: the old address, and whatever was playing from it, stops. Sharing the same playlist again also ends the link before it.

### Publish a playlist to the catalog

With MetaSync connected (a version that has the catalog), a playlist you share can go in a public catalog that every SoulSync server can search. Tick **Publish to the MetaSync catalog** in the share window, and give it tags of your own there (workout, christmas) for people to find it by; its main genres are added for you. Up to 10 playlists of one server can be in it. Everyone who finds it sees its songs, your profile's name, and your server's name and address, and a **Play from here** link lets them listen from your server, so publish a **List only** link if you don't want that. Untick it or end the link and it's taken out.

To find one, open **Social** in the manager's sidebar, or **Playlists** in the player, and pick **Catalog**. The newest are there right away. Search by playlist, person, artist or song, pick a genre or a tag, or put the ones that fit your library first. Open one to see its songs, with a tick on those you have, then:

- **Mirror it**: it becomes a playlist here and changes when they change it. It can download what you don't have, like any mirrored playlist.
- **Copy it**: its songs as they are now, as a playlist of your own.
- **Follow** is there instead of Mirror when it plays from their server.

### Social

**Social** is next to Chat in the manager's sidebar, on the music, video and games side. Your friends, the catalog, the playlists you follow on other servers, the links you gave out and your own profile are all there, the same as in the player.

### Friends on other servers

With MetaSync connected (a version that has profiles), **Friends**, in the player and on the manager's **Social** page, lets people on different SoulSync servers find each other. Make a profile with a name of your own, pick what it shows, and swap friend codes or search. You see what a friend is playing, how close your tastes are and which of their artists you don't have, you can follow the playlists they published, and one button makes a playlist from both of you. Your page wears one of six templates (from a city at night to cream paper) with an accent colour of your choice. Everybody in the house with a profile shows up there too, without MetaSync.

Nothing is shared until you make a profile and switch it on. What you're playing is its own switch, off at first, and a private session is never shown. If a profile has no Last.fm or ListenBrainz of its own, what it plays is counted with the rest of the house, so its top plays aren't sent. Delete the profile and it's taken off MetaSync too. Children's profiles don't have it, and an admin can take the right **Friends on other servers** from any profile.

**Messages.** You can write to a friend, from their card, their page or **Messages** next to your friends. What you write is sealed on your server and opened on theirs, so nobody in between can read it: MetaSync carries a closed box and forgets it once it arrived. It says whether a message was sent, delivered or read (a switch, if you'd rather not say when you've read something), and one that nobody picked up in 30 days says so. Your history stays on your own server and in its backups until you clear it. It arrives within seconds while your friend has SoulSync open, and within a minute or so when they don't. Text only, up to 4,000 characters, between two friends. Both servers need a MetaSync that has messages. A profile you had before starts with them off: **Friends > Messages** turns them on. The phone and TV app has the same under Social, from 1.0.31.

### Follow a playlist from another server

Got a playlist link from someone who runs their own SoulSync? In the player, **Playlists > Add by link** and paste it. SoulSync shows what it is before you follow it.

- **List only** becomes a playlist here. It's matched to your library, refreshes every day with your other mirrored playlists, and can download what you don't have, like any of them.
- **Play from here** keeps nothing on your server. The songs play from theirs, in your own player and queue, for as long as the link works. Your profile needs the right to play songs that aren't in your library, and a profile that hides explicit music can't follow one. The web player only for now.
- **Only for this server** makes yours the only SoulSync that can follow the link. Whoever shared it sees that in **Shared links**, and can open it to everyone again. The link's own page keeps working for anyone who has it.
- If the link ends or their server is off, the card says so. A playlist you copied stays with all its songs, and **Stop following** leaves it as one of your own.
- An admin can also follow a server at home or on the same Tailscale network. Everyone else needs a public address.

## Downloads & offline

- **A Download button on everything**: movie, episode, season, show, album, playlist, audiobook and podcast, saying where it already is (**Waiting**, **60%**, **On Pixel 8**, **Downloaded**).
- **Pick a quality with real sizes**: the original, or a smaller copy the server makes first (1080p / 720p / 480p, or 320 / 256 / 128 kbps), never above the source. Subtitles and chapters come along.
- **An album is one ZIP** on this computer: the songs and the cover in the album's folder, sent as it's made, so there's no wait. A switch goes back to separate files.
- **To this computer or to a phone**: a phone picks the download up the next time the app is online, and keeps going with the app closed, with Wi-Fi only and a storage limit.
- **Smart downloads**: keep the next 1, 3 or 5 episodes ready and delete what's watched, keep a playlist in step, keep a podcast's newest episodes.
- **Offline play** on phones and tablets sends plays, positions and watched marks back when it reconnects. The **Downloads** page manages every device's downloads from any screen, and the TV app sends things to a phone.
- **Admins decide** who may download (Users & Downloads), whether members get smaller copies, how many copies are made at once and how much disk they may use.

## Notifications

- A bell in the player, browser notifications if you allow them, and system notifications in the app, fetched from your own server (nothing goes through Google).
- Outgoing notes to your own services: the video side's **Connections** (Discord, a webhook, Telegram, ntfy, Gotify, Pushbullet) and any automation's Then steps, sent through the same outbox with retries (see [Automations](platform.md#automations)).
- New episodes of shows you watch (one a day per show), well-reviewed films (never more than 3 a week), watchlist titles that arrived, finished requests, season premieres, watch party invites, things people sent you and replies to what you said or sent, and admin messages, plus new albums and home video memories if you like.
- Every kind is a switch per profile, with quiet hours and a daily digest. Hidden libraries and rating limits apply.

## Home videos

Clips from your phone or camera (a Plex "Other videos" or Jellyfin "Home videos" library, or a folder on disk) as a library of their own: On this day, folders as albums, a month-by-month timeline. Never looked up or renamed: named and dated from the clip itself, with your own names, dates, pictures and notes kept through every rescan. Set up from Player setup, and on phones and TVs too.

## Server Activity

What's playing on SoulSync's own player, Plex, Jellyfin and live game streams in one drawer (admins only, options under Settings, Connections):

- The file against what's sent, why a stream is converted in plain words, the transcoder, where a remote viewer is, and chapter and whole-book progress for audiobooks.
- **Stop a stream with a message** on Plex, Jellyfin, SoulSync's player or the app. On SoulSync's own player and app, a message can also go without stopping anything.
- **Game streams** show who plays which game on which system and device, with the game host's own numbers (emulating against the game's frame rate, sending, encoder, GPU). Stopping one runs the game's own Exit, so it saves before it ends.
- SoulSync keeps its own play log (forever by default, with a retention setting and a clear button), so **History** and **Stats** show how long, how well and from where, with Plex's own history filling in the time before.

---

[All guides](README.md) · [Back to the front page](../../README.md)
